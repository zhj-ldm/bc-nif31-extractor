#!/usr/bin/env python3
"""Bridge Commander (NetImmerse 3.1) NIF -> GLB extractor.

Converts NetImmerse 3.0/3.1 NIF models (Star Trek: Bridge Commander and its mods)
into self-contained GLB files (glTF 2.0, PNG textures embedded).

Usage:
  python3 extract_bc.py <file.nif> --out OUT_DIR [--name NAME] [--root BC_ROOT] [--xml nif.xml]
  python3 extract_bc.py --batch <BC_ROOT>/data/Models/Ships --out OUT_DIR [--root BC_ROOT] [--manifest manifest.json]
"""
import sys, os, json, struct, io, math, argparse, traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nif31 import Nif31, Link, link_idx

_HERE = os.path.dirname(os.path.abspath(__file__))

XML_CANDIDATES = [
    os.environ.get("NIF_XML"),
    os.path.join(_HERE, "nif.xml"),
    os.path.join(os.getcwd(), "nif.xml"),
]

_PARSER = None
def get_parser():
    global _PARSER
    if _PARSER is None:
        xml = next((p for p in XML_CANDIDATES if p and os.path.exists(p)), None)
        if not xml:
            raise FileNotFoundError(
                "nif.xml not found. Put nif.xml next to extract_bc.py, or set the NIF_XML environment variable "
                "(e.g. NIF_XML=/path/to/nif.xml). nif.xml ships with NifSkope 1.1.3."
            )
        _PARSER = Nif31(xml)
    return _PARSER


# ---------------------------------------------------------------- math helpers
def mat_mul(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def mat_vec(A, v):
    return [A[i][0] * v[0] + A[i][1] * v[1] + A[i][2] * v[2] for i in range(3)]


def compose(P, L):
    """P, L = (R3x3, t3, scale). Returns parent * local."""
    Rp, tp, sp = P
    Rl, tl, sl = L
    R = mat_mul(Rp, Rl)
    s = sp * sl
    t = [tp[i] + sp * (Rp[i][0] * tl[0] + Rp[i][1] * tl[1] + Rp[i][2] * tl[2]) for i in range(3)]
    return (R, t, s)


def local_xf(f):
    T = f.get("Translation") or {}
    rotation = f.get("Rotation") or {}
    s = f.get("Scale", 1.0)
    if not isinstance(s, (int, float)):
        s = 1.0
    # NetImmerse / NifSkope 1.1.3 Matrix: the 9 serialized floats are used
    # directly as row-major rows (Matrix::operator* in niftypes.h does
    # m[row][col]*v[col]).  Serialized order is m11,m21,m31, m12,m22,m32,
    # m13,m23,m33, so rows are (m11,m21,m31), (m12,m22,m32), (m13,m23,m33).
    # (Verified on DBridge door nodes: local +Y maps to world +Z.)
    M = [
        [rotation.get("m11", 1.0), rotation.get("m21", 0.0), rotation.get("m31", 0.0)],
        [rotation.get("m12", 0.0), rotation.get("m22", 1.0), rotation.get("m32", 0.0)],
        [rotation.get("m13", 0.0), rotation.get("m23", 0.0), rotation.get("m33", 1.0)],
    ]
    return (M, [T.get("x", 0.0), T.get("y", 0.0), T.get("z", 0.0)], s)


def nif_to_gltf(p):
    """NetImmerse Z-up / Y-forward -> glTF Y-up / -Z forward."""
    return (p[0], p[2], -p[1])


def norm3(v):
    l = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if l < 1e-12:
        return [0.0, 0.0, 1.0]
    return [v[0] / l, v[1] / l, v[2] / l]


# ---------------------------------------------------------------- texture lookup
class TexLib:
    def __init__(self, nif_path, root=None, include_embedded=True):
        self.nif_dir = os.path.dirname(nif_path)
        self.root = root
        self.include = include_embedded
        self._dir_cache = {}
        self._png_cache = {}   # abs src path -> {"png": bytes, "w": w, "h": h}
        self._search_dirs = []

    def _names(self, d):
        if d not in self._dir_cache:
            m = {}
            try:
                for n in os.listdir(d):
                    m.setdefault(n.lower(), n)
            except OSError:
                pass
            self._dir_cache[d] = m
        return self._dir_cache[d]

    def find(self, raw_name):
        """Return absolute path of texture file or None."""
        if not raw_name:
            return None
        base = raw_name.replace("\\", "/").split("/")[-1].strip()
        if not base:
            return None
        dirs = [self.nif_dir]
        # In BC, paths like ./../../Data/Models/Ships/X/file.tga are relative to the nif dir
        rel = raw_name.replace("\\", "/")
        if rel.lower().startswith("./"):
            cand = os.path.normpath(os.path.join(self.nif_dir, rel))
            if os.path.exists(cand) and os.path.isfile(cand):
                return cand
            dirs.append(os.path.dirname(cand))
        for d in dirs:
            n = self._names(d).get(base.lower())
            if n:
                return os.path.join(d, n)
        return None

    def load(self, abs_path):
        """Return {"png": bytes, "w", "h", "mode"} or None."""
        if abs_path in self._png_cache:
            return self._png_cache[abs_path]
        info = None
        try:
            from PIL import Image
            im = Image.open(abs_path)
            im.load()
            w, h = im.size
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                im2 = im.convert("RGBA")
            elif im.mode == "L":
                im2 = im
            else:
                im2 = im.convert("RGB")
            bio = io.BytesIO()
            im2.save(bio, "PNG", optimize=False, compress_level=6)
            info = {"png": bio.getvalue(), "w": w, "h": h, "mode": im2.mode}
        except Exception as e:
            print("  [warn] texture decode failed:", os.path.basename(abs_path), e, file=sys.stderr)
        self._png_cache[abs_path] = info
        return info


def basename(p):
    return p.replace("\\", "/").split("/")[-1] if p else p


# ---------------------------------------------------------------- NIF scene extraction
def extract_scene(nif_path, root=None):
    """Parse one NIF into a list of mesh records (world space, NIF axes)."""
    parser = get_parser()
    blocks = parser.load(nif_path)
    if not blocks:
        raise RuntimeError("empty nif")
    texlib = TexLib(nif_path, root)

    # ---- image names
    def img_name_of(image_ref):
        i = link_idx(image_ref) if isinstance(image_ref, Link) else (image_ref if isinstance(image_ref, int) else -1)
        if not isinstance(i, int) or i < 0 or i >= len(blocks):
            return None
        b = blocks[i]
        if b["type"] != "NiImage":
            return None
        f = b["fields"]
        use_ext = f.get("Use External", 1)
        fn = f.get("File Name")
        if isinstance(fn, str) and fn.strip():
            return fn
        return None

    shapes = []

    def material_info(prop_refs):
        info = {
            "diffuse": (1.0, 1.0, 1.0), "ambient": (1.0, 1.0, 1.0),
            "emissive": (0.0, 0.0, 0.0), "specular": (0.0, 0.0, 0.0),
            "glossiness": 0.0, "alpha": 1.0, "mat_name": "", "blend": False,
            "tex_props": [], "multi": [], "vertex_colors_on": False,
        }
        for pr in prop_refs or []:
            i = link_idx(pr) if isinstance(pr, Link) else pr
            if not isinstance(i, int) or i < 0 or i >= len(blocks):
                continue
            b = blocks[i]
            f = b["fields"]
            t = b["type"]
            if t == "NiMaterialProperty":
                d = f.get("Diffuse Color") or {}
                a = f.get("Ambient Color") or {}
                e = f.get("Emissive Color") or {}
                s = f.get("Specular Color") or {}
                info["diffuse"] = (d.get("r", 1.0), d.get("g", 1.0), d.get("b", 1.0))
                info["ambient"] = (a.get("r", 1.0), a.get("g", 1.0), a.get("b", 1.0))
                info["emissive"] = (e.get("r", 0.0), e.get("g", 0.0), e.get("b", 0.0))
                info["specular"] = (s.get("r", 0.0), s.get("g", 0.0), s.get("b", 0.0))
                info["glossiness"] = f.get("Glossiness", 0.0) or 0.0
                info["alpha"] = f.get("Alpha", 1.0)
                info["mat_name"] = f.get("Name", "") or ""
            elif t == "NiTextureProperty":
                img = img_name_of(f.get("Image"))
                if img:
                    info["tex_props"].append(img)
            elif t == "NiMultiTextureProperty":
                els = f.get("Texture Elements") or []
                for si, el in enumerate(els):
                    if not isinstance(el, dict):
                        continue
                    has = el.get("Has Image", 0)
                    if has:
                        img = img_name_of(el.get("Image"))
                        if img:
                            info["multi"].append((si, img))
            elif t == "NiAlphaProperty":
                info["blend"] = True
            elif t == "NiVertexColorProperty":
                info["vertex_colors_on"] = True
        return info

    def resolve_textures(info):
        """Returns (base_abs, spec_abs, extra[]) choosing diffuse-like texture."""
        cand = []
        for raw in info["tex_props"]:
            p = texlib.find(raw)
            cand.append(("tex", raw, p))
        for si, raw in info["multi"]:
            p = texlib.find(raw)
            cand.append((f"multi{si}", raw, p))
        base = None
        for kind, raw, p in cand:
            if p and os.path.exists(p):
                base = p
                break
        extra = []
        for kind, raw, p in cand:
            if p and p != base and os.path.exists(p):
                extra.append(p)
        spec = None
        if base:
            bn = os.path.basename(base)
            low = bn.lower()
            if "_glow." in low:
                for suf in ("_specular",):
                    sname = bn[:low.rindex("_glow.")] + suf + bn[low.rindex("_glow.") + 5:]
                    sp = texlib.find(sname)
                    if sp and os.path.exists(sp):
                        spec = sp
                        break
            if not spec:
                # sibling *_specular.tga referenced by the same stem
                stem = os.path.splitext(bn)[0]
                if stem.lower().endswith("_glow"):
                    stem = stem[:-5]
                sp = texlib.find(stem + "_specular.tga")
                if sp and os.path.exists(sp):
                    spec = sp
        return base, spec, extra

    def handle_shape(bi, P, path_names, merged_props):
        f = blocks[bi]["fields"]
        di = link_idx(f.get("Data")) if "Data" in f else -1
        if not isinstance(di, int) or di < 0 or di >= len(blocks):
            return None
        d = blocks[di]
        if d["type"] not in ("NiTriShapeData", "NiTriShapeData"):
            if d["type"] != "NiTriShapeData":
                return None
        df = d["fields"]
        verts = df.get("Vertices") or []
        nv = len(verts)
        tris = df.get("Triangles") or []
        if nv == 0 or not tris:
            return None
        R, t, s = P
        wv = []
        for v in verts:
            q = [v["x"] * s, v["y"] * s, v["z"] * s]
            w = mat_vec(R, q)
            wv.append([w[0] + t[0], w[1] + t[1], w[2] + t[2]])
        # normals
        nm = df.get("Has Normals", 0)
        nraw = df.get("Normals") or []
        wn = None
        if nm and len(nraw) == nv:
            wn = []
            for n in nraw:
                w = mat_vec(R, [n["x"], n["y"], n["z"]])
                wn.append(norm3(w))
        if wn is None:
            acc = [[0.0, 0.0, 0.0] for _ in range(nv)]
            for tr in tris:
                a, b, c = tr["v1"], tr["v2"], tr["v3"]
                if not (0 <= a < nv and 0 <= b < nv and 0 <= c < nv):
                    continue
                pa, pb, pc = wv[a], wv[b], wv[c]
                e1 = [pb[i] - pa[i] for i in range(3)]
                e2 = [pc[i] - pa[i] for i in range(3)]
                fn = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]]
                for k in (a, b, c):
                    acc[k][0] += fn[0]; acc[k][1] += fn[1]; acc[k][2] += fn[2]
            wn = [norm3(v) for v in acc]
        # vertex colors
        vc = None
        if df.get("Has Vertex Colors", 0):
            cl = df.get("Vertex Colors") or []
            if len(cl) == nv:
                vc = [(c.get("r", 1.0), c.get("g", 1.0), c.get("b", 1.0), c.get("a", 1.0)) for c in cl]
        # UV
        uv_raw = None
        uvsets = df.get("UV Sets") or []
        if uvsets and isinstance(uvsets[0], list) and len(uvsets[0]) == nv:
            uv_raw = uvsets[0]
        info = material_info(merged_props)
        base_abs, spec_abs, extra_abs = resolve_textures(info)
        tex = texlib.load(base_abs) if base_abs else None
        W = tex["w"] if tex else 1
        H = tex["h"] if tex else 1
        # BC/NetImmerse UVs are already final normalized texture coordinates
        # (v=0 = top row, same as glTF); values >1 just mean REPEAT tiling.
        # NifSkope 1.1.3 glmesh.cpp passes coords straight to GL; obj.cpp writes
        # (u, 1-v) only because OBJ is v-up. glTF is v-down, so keep (u, v) raw.
        UV = []
        if uv_raw is not None:
            for q in uv_raw:
                UV.append((q.get("u", 0.0), q.get("v", 0.0)))
        else:
            UV = [(0.0, 0.0)] * nv
        idxs = []
        for tr in tris:
            a, b, c = tr["v1"], tr["v2"], tr["v3"]
            if 0 <= a < nv and 0 <= b < nv and 0 <= c < nv:
                idxs += [a, b, c]
        if not idxs:
            return None
        shape_name = f.get("Name")
        if not isinstance(shape_name, str) or not shape_name.strip():
            parent = path_names[-1] if path_names else "Shape"
            shape_name = "%s #%d" % (parent, len(shapes) + 1)
        rec = {
            "name": shape_name,
            "path": "/".join(path_names + [shape_name]),
            "verts": wv, "normals": wn, "colors": vc, "uvs": UV, "indices": idxs,
            "material": info,
            "tex": tex, "tex_name": os.path.basename(base_abs) if base_abs else None,
            "spec_name": os.path.basename(spec_abs) if spec_abs else None,
            "extras": [os.path.basename(p) for p in extra_abs],
        }
        return rec

    # NetImmerse / NifSkope property inheritance: a node's property set is
    # inherited by all descendants; a child property of the same aspect
    # (material / texture / multi-texture / vertex-color / alpha) overrides it.
    PROP_CATEGORY = {
        "NiMaterialProperty": "mat",
        "NiTextureProperty": "tex",
        "NiMultiTextureProperty": "multi",
        "NiVertexColorProperty": "vcol",
        "NiAlphaProperty": "alpha",
    }

    def merged_state(state, prop_refs):
        st = dict(state) if state else {}
        for pr in prop_refs or []:
            pi = link_idx(pr) if isinstance(pr, Link) else pr
            if not isinstance(pi, int) or pi < 0 or pi >= len(blocks):
                continue
            cat = PROP_CATEGORY.get(blocks[pi]["type"])
            if cat:
                st[cat] = pi
        return st

    def walk(bi, P, path, state, depth=0):
        if depth > 64 or bi < 0 or bi >= len(blocks):
            return
        b = blocks[bi]
        f = b["fields"]
        t = b["type"]
        Q = compose(P, local_xf(f)) if ("Translation" in f or "Rotation" in f or "Scale" in f) else P
        nm = f.get("Name")
        nm = nm if isinstance(nm, str) and nm.strip() else t
        st = merged_state(state, f.get("Properties"))
        if t == "NiTriShape":
            rec = handle_shape(bi, Q, path, [st[k] for k in ("mat", "tex", "multi", "vcol", "alpha") if k in st])
            if rec:
                shapes.append(rec)
            return
        for ch in f.get("Children") or []:
            ci = link_idx(ch) if isinstance(ch, Link) else ch
            if isinstance(ci, int) and ci >= 0:
                walk(ci, Q, path + [nm], st, depth + 1)

    I = ([[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]], [0.0, 0.0, 0.0], 1.0)
    walk(0, I, [], {})
    return shapes


# ---------------------------------------------------------------- GLB writer
class GLBBuilder:
    def __init__(self):
        self.bin = bytearray()
        self.bufferViews = []
        self.accessors = []
        self.images = []
        self.textures = []
        self.samplers = [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}]
        self.materials = []
        self._mat_cache = {}
        self._img_cache = {}

    def _align(self, n=4):
        while len(self.bin) % n:
            self.bin.append(0)

    def add_view(self, data, target=None):
        self._align(4)
        off = len(self.bin)
        self.bin += data
        bv = {"buffer": 0, "byteOffset": off, "byteLength": len(data)}
        if target:
            bv["target"] = target
        self.bufferViews.append(bv)
        return len(self.bufferViews) - 1

    def add_accessor(self, arr, comp_type, type_str, count, target=None, minmax=False, normalized=False):
        bv = self.add_view(arr, target)
        acc = {"bufferView": bv, "componentType": comp_type, "count": count, "type": type_str}
        if normalized:
            acc["normalized"] = True
        self.accessors.append(acc)
        return len(self.accessors) - 1

    def add_image(self, png_bytes, name):
        key = name
        if key in self._img_cache:
            return self._img_cache[key]
        bv = self.add_view(png_bytes)
        self.images.append({"bufferView": bv, "mimeType": "image/png", "name": name})
        self.textures.append({"source": len(self.images) - 1, "sampler": 0})
        r = len(self.textures) - 1
        self._img_cache[key] = r
        return r

    def add_material(self, rec):
        info = rec["material"]
        # BC 里常见占位材质：Diffuse/Ambient 全黑 + Alpha=0.01（或用 0~100 量纲）。
        # 这类材质实际由贴图/顶点色驱动，直接当 PBR 因子会把模型压成几乎全透明/全黑。
        d = tuple(info["diffuse"])
        alpha = float(info["alpha"])
        if rec["tex"] and max(d) < 0.02:
            d = (1.0, 1.0, 1.0)
        if alpha > 1.0:
            alpha = 1.0
        elif alpha < 0.05:
            alpha = 1.0
        key = (rec["tex_name"], d, round(alpha, 3), rec["material"]["emissive"])
        if key in self._mat_cache:
            return self._mat_cache[key]
        m = {"name": os.path.splitext(rec["tex_name"])[0] if rec["tex_name"] else (info.get("mat_name") or "material")}
        pbr = {
            "metallicFactor": 0.0,
            "roughnessFactor": round(min(1.0, max(0.2, 1.0 - info["glossiness"] / 20.0)), 3),
        }
        if any(abs(c - 1.0) > 1e-3 for c in d) or abs(alpha - 1.0) > 1e-3:
            pbr["baseColorFactor"] = [round(d[0], 4), round(d[1], 4), round(d[2], 4), round(alpha, 4)]
        if rec["tex"]:
            ti = self.add_image(rec["tex"]["png"], rec["tex_name"])
            pbr["baseColorTexture"] = {"index": ti}
        m["pbrMetallicRoughness"] = pbr
        if rec.get("spec_name"):
            m["extras"] = {"bc_specular": rec["spec_name"], "bc_extra_textures": rec.get("extras", [])}
        if alpha < 0.999:
            m["alphaMode"] = "BLEND"
        m["doubleSided"] = True
        self.materials.append(m)
        r = len(self.materials) - 1
        self._mat_cache[key] = r
        return r

    def add_mesh(self, rec):
        pos = []
        minv = [1e30, 1e30, 1e30]; maxv = [-1e30, -1e30, -1e30]
        for p in rec["verts"]:
            g = nif_to_gltf(p)
            pos.extend(g)
            for i in range(3):
                if g[i] < minv[i]: minv[i] = g[i]
                if g[i] > maxv[i]: maxv[i] = g[i]
        nverts = len(rec["verts"])
        apos = self.add_accessor(struct.pack("<%df" % len(pos), *pos), 5126, "VEC3", nverts, 34962)
        self.accessors[apos]["min"] = [round(x, 5) for x in minv]
        self.accessors[apos]["max"] = [round(x, 5) for x in maxv]
        nor = []
        for n in rec["normals"]:
            g = nif_to_gltf(n)
            nor.extend(g)
        anor = self.add_accessor(struct.pack("<%df" % len(nor), *nor), 5126, "VEC3", nverts, 34962)
        uvs = []
        for u, v in rec["uvs"]:
            uvs.extend((u, v))
        auv = self.add_accessor(struct.pack("<%df" % len(uvs), *uvs), 5126, "VEC2", nverts, 34962)
        attrs = {"POSITION": apos, "NORMAL": anor, "TEXCOORD_0": auv}
        if rec["colors"]:
            cols = []
            for c in rec["colors"]:
                cols.extend(c)
            acol = self.add_accessor(struct.pack("<%df" % len(cols), *cols), 5126, "VEC4", nverts, 34962)
            attrs["COLOR_0"] = acol
        idx = struct.pack("<%dI" % len(rec["indices"]), *rec["indices"])
        aidx = self.add_accessor(idx, 5125, "SCALAR", len(rec["indices"]), 34963)
        mat = self.add_material(rec)
        prim = {"attributes": attrs, "indices": aidx, "material": mat, "mode": 4}
        return {"name": rec["name"], "primitives": [prim]}


def write_glb(shapes, out_path, scene_name="Scene"):
    b = GLBBuilder()
    nodes = []
    root_node_idx = 0
    nodes.append({"name": scene_name, "children": []})
    # rebuild hierarchy from path strings
    path_to_node = {(): root_node_idx}
    meshes = []
    for rec in shapes:
        parts = rec["path"].split("/") if rec["path"] else [rec["name"]]
        # rec["path"] ends with shape name
        parent_key = tuple(parts[:-1])
        # ensure intermediate nodes exist
        cur_key = ()
        for pname in parts[:-1]:
            nk = cur_key + (pname,)
            if nk not in path_to_node:
                ni = len(nodes)
                nodes.append({"name": pname, "children": []})
                nodes[path_to_node[cur_key]].setdefault("children", []).append(ni)
                path_to_node[nk] = ni
            cur_key = nk
        mesh = b.add_mesh(rec)
        mi = len(meshes) + 1
        meshes.append(mesh)
        ni = len(nodes)
        nodes.append({"name": rec["name"], "mesh": len(meshes) - 1})
        nodes[path_to_node[parent_key]].setdefault("children", []).append(ni)
    # drop empty children arrays
    for n in nodes:
        if "children" in n and not n["children"]:
            del n["children"]

    gltf = {
        "asset": {"version": "2.0", "generator": "bc-nif31-extractor"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": b.materials,
        "accessors": b.accessors,
        "bufferViews": b.bufferViews,
        "buffers": [{"byteLength": 0}],
    }
    if b.images:
        gltf["images"] = b.images
        gltf["textures"] = b.textures
        gltf["samplers"] = b.samplers
    # pad bin
    while len(b.bin) % 4:
        b.bin.append(0)
    gltf["buffers"][0]["byteLength"] = len(b.bin)
    js = json.dumps(gltf, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    while len(js) % 4:
        js += b" "
    out = bytearray()
    out += struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(b.bin))
    out += struct.pack("<I4s", len(js), b"JSON") + js
    out += struct.pack("<I4s", len(b.bin), b"BIN\x00") + bytes(b.bin)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "wb") as fh:
        fh.write(out)
    return out_path


def export_one(nif_path, out_dir, name=None, root=None):
    name = name or os.path.splitext(os.path.basename(nif_path))[0]
    shapes = extract_scene(nif_path, root=root)
    if not shapes:
        raise RuntimeError("no mesh in " + nif_path)
    out_path = os.path.join(out_dir, name + ".glb")
    write_glb(shapes, out_path, scene_name=name)
    return shapes, out_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("nif", nargs="?")
    ap.add_argument("--out", default="out")
    ap.add_argument("--name", default=None)
    ap.add_argument("--root", default=None, help="BC root for texture fallback")
    ap.add_argument("--batch", default=None, help="Models category dir (each subdir containing .nif)")
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--xml", default=None, help="path to nif.xml (default: next to this script, or $NIF_XML)")
    a = ap.parse_args()
    if a.xml:
        os.environ["NIF_XML"] = a.xml
        global _PARSER
        _PARSER = None
    manifest = {}
    if a.batch:
        names = sorted(d for d in os.listdir(a.batch) if os.path.isdir(os.path.join(a.batch, d)))
        for nm in names:
            d = os.path.join(a.batch, nm)
            nifs = [f for f in os.listdir(d) if f.lower().endswith(".nif") and not f.lower().endswith("_vox.nif")]
            if not nifs:
                continue
            # prefer nif with same stem as dir
            pref = [f for f in nifs if os.path.splitext(f)[0].lower() == nm.lower()]
            nf = pref[0] if pref else sorted(nifs)[0]
            try:
                shapes, out_path = export_one(os.path.join(d, nf), a.out, name=nm, root=a.root)
                nv = sum(len(s["verts"]) for s in shapes)
                nt = sum(len(s["indices"]) // 3 for s in shapes)
                missing = sorted({s["name"] for s in shapes if not s["tex"]})
                manifest[nm] = {"nif": nf, "glb": os.path.relpath(out_path, a.out), "shapes": len(shapes),
                                "verts": nv, "tris": nt, "no_texture_shapes": len(missing),
                                "size_mb": round(os.path.getsize(out_path) / 1e6, 2)}
                print(f"[ok] {nm}: shapes={len(shapes)} verts={nv} tris={nt} size={manifest[nm]['size_mb']}MB")
            except Exception as e:
                manifest[nm] = {"nif": nf, "error": str(e)}
                print(f"[FAIL] {nm}: {e}")
                traceback.print_exc(limit=2)
        if a.manifest:
            with open(a.manifest, "w") as fh:
                json.dump(manifest, fh, indent=1, ensure_ascii=False)
    elif a.nif:
        shapes, out_path = export_one(a.nif, a.out, name=a.name, root=a.root)
        nv = sum(len(s["verts"]) for s in shapes)
        nt = sum(len(s["indices"]) // 3 for s in shapes)
        texs = {s["tex_name"] for s in shapes if s["tex_name"]}
        notex = [s["name"] for s in shapes if not s["tex"]]
        print(json.dumps({"glb": out_path, "shapes": len(shapes), "verts": nv, "tris": nt,
                          "textures": sorted(texs), "shapes_without_texture": notex,
                          "size_mb": round(os.path.getsize(out_path) / 1e6, 2)}, indent=1, ensure_ascii=False))
    else:
        ap.print_help()


if __name__ == "__main__":
    main()