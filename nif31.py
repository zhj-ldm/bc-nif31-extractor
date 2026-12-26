"""
Minimal reader for NetImmerse NIF version 3.0/3.1 files (Star Trek: Bridge Commander).

The layout follows the old (pre-3.3.0.13) "NifSkope 1.x" stream:
  header line + 3 copyright lines
  repeated blocks:  [u32 len][type name]  [i32 legacy id]
                    (root blocks are prefixed by the string "Top Level Object")
  links are stored as 32-bit legacy ids (mapped to block indices at the end)
  terminator block: "End Of File"

Field layouts are driven by the nif.xml that ships with NifSkope 1.1.3.
"""
import re
import struct
import xml.etree.ElementTree as ET

_LITTLE = "<"


def _ver_tuple(s):
    parts = [int(x) for x in str(s).split(".")]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


class Link:
    """A reference to another block; .raw is the legacy id minus one, .idx the block index."""
    __slots__ = ("raw", "idx")

    def __init__(self, raw):
        self.raw = raw
        self.idx = -1

    def __repr__(self):
        return "Link(%d)" % self.idx


class Nif31:
    def __init__(self, xml_path, version=(3, 1, 0, 0)):
        self.version = version
        self.basic = {}
        self.compound = {}
        self.enum = {}
        self.niobject = {}
        root = ET.parse(xml_path).getroot()
        # Bridge Commander's 3.1 exporter wrote the fields that the XML attributes to 3.03,
        # so treat 3.03 as 3.1 for our purposes (verified against real BC files).
        for el in root.iter("add"):
            if el.get("ver1") == "3.03":
                el.set("ver1", "3.1")
        for el in root:
            tag = el.tag
            name = el.get("name")
            if tag == "basic":
                self.basic[name] = el.get("nifskopetype")
            elif tag == "compound":
                self.compound[name] = [(c.get("name"), c.attrib) for c in el if c.tag == "add"]
            elif tag in ("enum", "bitflags"):
                self.enum[name] = el.get("storage", "uint")
            elif tag == "niobject":
                kids = [(c.get("name"), c.attrib) for c in el if c.tag == "add"]
                if name == "NiTextureProperty":
                    # BC 3.1 files end right after the Image link (no trailing ints)
                    kids = [k for k in kids if k[0] != "Unknown Ints 2"]
                self.niobject[name] = (el.get("inherit"), kids)

    # ---------- helpers ----------
    def _active(self, attrs, env):
        v = self.version
        ver1 = attrs.get("ver1")
        if ver1 is not None and v < _ver_tuple(ver1):
            return False
        ver2 = attrs.get("ver2")
        if ver2 is not None and v > _ver_tuple(ver2):
            return False
        uv = attrs.get("userver")
        if uv is not None and int(uv) != 0:
            return False  # BC files have no User Version field (treated as 0)
        for key in ("vercond", "cond"):
            cond = attrs.get(key)
            if cond and not self._eval(cond, env):
                return False
        return True

    @staticmethod
    def _eval(expr, env):
        py = expr
        names = {}
        # 1) version literals like 20.2.0.7 -> numeric version constants
        def _verlit(m):
            parts = [int(x) for x in m.group(0).split(".")]
            while len(parts) < 4:
                parts.append(0)
            ph = "_k%d" % len(names)
            names[ph] = (parts[0] << 24) | (parts[1] << 16) | (parts[2] << 8) | parts[3]
            return ph
        py = re.sub(r"\b\d+\.\d+(?:\.\d+){0,2}\b", _verlit, py)
        # 2) known field names (may contain spaces) -> placeholders, longest first
        for k in sorted(env.keys(), key=len, reverse=True):
            ph = "_f%d" % len(names)
            nv = py
            nv = re.sub(r"(?<![A-Za-z0-9_])" + re.escape(k) + r"(?![A-Za-z0-9_])", ph, nv)
            if nv != py or True:
                names[ph] = env[k]
                py = nv
        # 3) C operators -> python
        py = py.replace("&&", " and ").replace("||", " or ")
        py = re.sub(r"!(?!=)", " not ", py)
        # 4) any remaining identifier (enum constant, unknown field, possibly multi-word) evaluates to 0
        py = re.sub(r"(?<![A-Za-z0-9_])(?!(?:_f\d+|_k\d+|and|or|not)\b)[A-Za-z_][A-Za-z0-9_]*(?:\s+[A-Za-z_][A-Za-z0-9_]*)*", "0", py)
        try:
            return eval(py, {"__builtins__": {}}, names)
        except Exception as exc:
            raise RuntimeError("cond failed: %r -> %r (%s)" % (expr, py, exc))

    def _fields_of(self, name):
        inh, fields = self.niobject[name]
        out = []
        if inh and inh in self.niobject:
            out.extend(self._fields_of(inh))
        out.extend(fields)
        return out

    # ---------- primitive readers ----------
    def _read_prim(self, sk, data, pos):
        if sk == "bool":
            return struct.unpack_from(_LITTLE + "I", data, pos)[0], pos + 4
        if sk in ("byte", "char"):
            return data[pos], pos + 1
        if sk == "ushort":
            return struct.unpack_from(_LITTLE + "H", data, pos)[0], pos + 2
        if sk == "short":
            return struct.unpack_from(_LITTLE + "h", data, pos)[0], pos + 2
        if sk in ("flags", "blocktypeindex"):
            return struct.unpack_from(_LITTLE + "H", data, pos)[0], pos + 2
        if sk in ("uint", "stringoffset", "stringindex", "fileversion", "link", "uplink"):
            return struct.unpack_from(_LITTLE + "I", data, pos)[0], pos + 4
        if sk == "int":
            return struct.unpack_from(_LITTLE + "i", data, pos)[0], pos + 4
        if sk == "float":
            return struct.unpack_from(_LITTLE + "f", data, pos)[0], pos + 4
        if sk == "sizedstring":
            n = struct.unpack_from(_LITTLE + "I", data, pos)[0]
            pos += 4
            s = data[pos:pos + n].split(b"\x00")[0].decode("latin-1")
            return s, pos + n
        if sk in ("linestring", "headerstring"):
            end = data.find(b"\n", pos)
            if end < 0:
                end = len(data)
            return data[pos:end].decode("latin-1"), end + 1
        if sk == "color3" or sk == "vector3":
            return struct.unpack_from(_LITTLE + "3f", data, pos), pos + 12
        if sk == "color4" or sk == "vector4":
            return struct.unpack_from(_LITTLE + "4f", data, pos), pos + 16
        if sk == "matrix33":
            return struct.unpack_from(_LITTLE + "9f", data, pos), pos + 36
        raise RuntimeError("unknown basic type %r" % sk)

    def _resolve_kind(self, tname):
        if tname in self.basic:
            return "basic", self.basic[tname]
        if tname in self.compound:
            return "compound", tname
        if tname in self.enum:
            return "enum", self.enum[tname]
        if tname in self.niobject:
            return "niobject", tname
        raise RuntimeError("unknown type %r" % tname)

    # ---------- recursive reader ----------
    def _read_record(self, fields, data, pos, env, rec):
        for name, attrs in fields:
            if not self._active(attrs, env):
                continue
            tname = attrs.get("type")
            old_tmpl = env.get("__TEMPLATE__")
            if attrs.get("template") and attrs["template"] != "TEMPLATE":
                env["__TEMPLATE__"] = attrs["template"]
            if tname == "TEMPLATE":
                tname = env.get("__TEMPLATE__") or "float"
            had_arg = False
            old_arg = None
            if attrs.get("arg") is not None:
                had_arg = True
                old_arg = env.get("ARG")
                env["ARG"] = self._count_int(attrs["arg"], env)
            if attrs.get("arr1") is None:
                val, pos = self._read_type(tname, data, pos, env)
            else:
                val, pos = self._read_array(tname, attrs, data, pos, env)
            if had_arg:
                env["ARG"] = old_arg
            if old_tmpl is None:
                env.pop("__TEMPLATE__", None)
            else:
                env["__TEMPLATE__"] = old_tmpl
            rec[name] = val
            env[name] = val
        return rec, pos

    def _read_type(self, tname, data, pos, env):
        kind, info = self._resolve_kind(tname)
        if kind == "basic":
            if info in ("link", "uplink"):
                v = struct.unpack_from(_LITTLE + "i", data, pos)[0]
                return Link(v - 1), pos + 4   # version < 3.3.0.13: legacy ids are 1-based
            return self._read_prim(info, data, pos)
        if kind == "compound":
            rec, pos = self._read_record(self.compound[info], data, pos, env, {})
            if info == "SizedString":
                return bytes(rec["Value"]).decode("latin-1"), pos
            if info in ("string", "FilePath"):
                return rec.get("String", ""), pos
            return rec, pos
        if kind == "enum":
            sk = {"uint": "uint", "ushort": "ushort", "byte": "byte", "ulong": "uint", "int": "int"}[info]
            return self._read_prim(sk, data, pos)
        raise RuntimeError("inline niobject %r" % tname)

    def _read_array(self, tname, attrs, data, pos, env):
        arr1 = attrs.get("arr1")
        arr2 = attrs.get("arr2")
        n1 = self._count_int(arr1, env)
        vals = []
        if arr2 is None:
            for _ in range(n1):
                v, pos = self._read_type(tname, data, pos, env)
                vals.append(v)
            return vals, pos
        # two-dimensional array: n1 rows; inner count is a constant, a field value,
        # or (when arr2 names an array field) that array's i-th element
        arr2_is_list = isinstance(env.get(arr2), list)
        const_inner = None if arr2_is_list else self._count_int(arr2, env)
        for i in range(n1):
            inner = env[arr2][i] if arr2_is_list else const_inner
            row = []
            for _ in range(inner):
                v, pos = self._read_type(tname, data, pos, env)
                row.append(v)
            vals.append(row)
        return vals, pos

    def _count_int(self, expr, env):
        if expr.isdigit():
            return int(expr)
        if expr in env and isinstance(env[expr], int):
            return env[expr]
        return int(self._eval(expr, env))

    # ---------- whole file ----------
    def load(self, path):
        data = open(path, "rb").read()
        pos = 0

        def line():
            nonlocal pos
            end = data.find(b"\n", pos)
            s = data[pos:end].decode("latin-1")
            pos = end + 1
            return s

        header = line()
        vstr = header.rsplit("Version", 1)[-1].strip().lstrip("v").strip()
        self.version = _ver_tuple(vstr)
        for _ in range(3):
            line()  # copyright block (ver2="3.1")

        blocks = []
        linkmap = {}
        all_links = []
        idx = 0
        while True:
            n = struct.unpack_from(_LITTLE + "I", data, pos)[0]
            pos += 4
            tname = data[pos:pos + n].decode("latin-1")
            pos += n
            if tname == "End Of File":
                break
            if tname == "Top Level Object":
                n = struct.unpack_from(_LITTLE + "I", data, pos)[0]
                pos += 4
                tname = data[pos:pos + n].decode("latin-1")
                pos += n
            p = struct.unpack_from(_LITTLE + "i", data, pos)[0]
            pos += 4
            p -= 1
            if p != idx:
                linkmap[p] = idx
            start = pos
            env = {
                "User Version": 0,
                "User Version 2": 0,
                "Version": (self.version[0] << 24) | (self.version[1] << 16) | (self.version[2] << 8) | self.version[3],
                "BSVER": 0,
            }
            rec = {}
            # collect every Link created while reading this block
            before = len(all_links)

            class _Collector:
                pass

            # monkey-patch style: read and record
            links_here = []
            pos = self._read_block_fields(tname, data, pos, env, rec, links_here)
            all_links.extend(links_here)

            blocks.append({"type": tname, "fields": rec, "offset": start, "size": pos - start})
            idx += 1

        nblocks = len(blocks)
        for lk in all_links:
            if lk.raw < 0:
                lk.idx = -1
            else:
                idx2 = linkmap.get(lk.raw, lk.raw)   # unmapped values are already block indices
                lk.idx = idx2 if 0 <= idx2 < nblocks else -1

        self.blocks = blocks
        self.end_pos = pos
        self.file_size = len(data)
        self.data = data
        return blocks

    def _read_block_fields(self, tname, data, pos, env, rec, links_here):
        fields = self._fields_of(tname)
        for name, attrs in fields:
            if not self._active(attrs, env):
                continue
            ft = attrs.get("type")
            old_tmpl = env.get("__TEMPLATE__")
            if attrs.get("template") and attrs["template"] != "TEMPLATE":
                env["__TEMPLATE__"] = attrs["template"]
            if ft == "TEMPLATE":
                ft = env.get("__TEMPLATE__") or "float"
            had_arg = False
            old_arg = None
            if attrs.get("arg") is not None:
                had_arg = True
                old_arg = env.get("ARG")
                env["ARG"] = self._count_int(attrs["arg"], env)
            n_before = len(links_here)
            if attrs.get("arr1") is None:
                val, pos = self._read_type(ft, data, pos, env)
            else:
                val, pos = self._read_array(ft, attrs, data, pos, env)
            if had_arg:
                env["ARG"] = old_arg
            # collect Link objects created (walk val)
            self._harvest_links(val, links_here)
            rec[name] = val
            env[name] = val
        return pos

    @staticmethod
    def _harvest_links(val, out):
        if isinstance(val, Link):
            out.append(val)
        elif isinstance(val, list):
            for v in val:
                Nif31._harvest_links(v, out)
        elif isinstance(val, dict):
            for v in val.values():
                Nif31._harvest_links(v, out)


def link_idx(v):
    """Return block index of a Link/dict field value (or -1)."""
    if isinstance(v, Link):
        return v.idx
    return -1