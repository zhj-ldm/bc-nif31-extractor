# BC NIF 3.1 Extractor

**A NetImmerse 3.1 `.nif` → glTF 2.0 `.glb` converter for Star Trek: Bridge Commander and its mods (e.g. Bridge Commander Remastered).**

Pure Python, zero dependencies. Converts single files or whole folders in batch mode, embeds textures as PNG inside the GLB, and outputs files that load directly in Blender, Three.js and any glTF viewer.

**简体中文** | [English](README.en.md)

---

## Why this exists

- Bridge Commander models use the **NetImmerse 3.1** format. Modern NifSkope 2.x and Blender's NifTools add-on cannot read 3.1, while the old NifSkope 1.1.3 that can is Windows-only and exports OBJ one file at a time without handling multi-texture materials.
- This project reads the 3.1 NIF binary stream directly and writes meshes, UVs, normals, vertex colors, hierarchy transforms and textures into a standard glTF 2.0 GLB — cross-platform and batch-friendly.

## Features

- Parses NetImmerse 3.0/3.1 NIF (legacy block stream: `Top Level Object`, legacy-id links, `End Of File` terminator) with field layouts driven by the bundled `nif.xml` (from NifSkope 1.1.3);
- Outputs **glTF 2.0 binary GLB** with PNG textures embedded — no external files needed;
- Preserves the full node hierarchy: translation, rotation matrix (row-major semantics matching NifSkope 1.1.3 `Matrix::operator*`), and scale are composed down the tree;
- **Property inheritance**: `NiMaterialProperty` / `NiTextureProperty` / `NiMultiTextureProperty` / `NiVertexColorProperty` / `NiAlphaProperty` inherit down the node tree, with child nodes overriding parents;
- **UVs kept as-is**: v is not flipped; UVs outside 0–1 are left to glTF `REPEAT` wrapping;
- Coordinate conversion: NIF Z-up / Y-forward → glTF Y-up / -Z forward;
- Vertex colors written to `COLOR_0`;
- Material fix-up: BC's common placeholder materials (all-black Diffuse/Ambient with `Alpha=0.01`, or alpha on a 0–100 scale) are detected and converted to normal opaque textured materials, so models no longer export black or nearly invisible;
- Batch mode: `--batch` scans folders like `data/Models/Ships`, `Sets`, `Bases` (one sub-folder per model), skips `*_vox.nif` damage voxel models, and can write a JSON manifest;
- Material `extras` records the BC-side specular map name (`bc_specular`) and other texture names for hooking up specular in your engine later.

## Installation

Requires **Python 3.8+** only — no third-party packages.

```bash
git clone https://github.com/zhj-ldm/bc-nif31-extractor.git
cd bc-nif31-extractor
```

`nif.xml` is bundled (from NifSkope 1.1.3, BSD-3-Clause — see `LICENSE-NifSkope.txt` and `THIRD_PARTY_NOTICES.md`).

## Usage

### Single NIF

```bash
python3 extract_bc.py \
  "/path/to/Bridge Commander/data/Models/Bases/DryDock/DryDock.nif" \
  --root "/path/to/Bridge Commander" \
  --out out \
  --name DryDock
```

### Batch export a whole folder

```bash
# Federation stations (one model per sub-folder under Bases)
python3 extract_bc.py --batch "/path/to/Bridge Commander/data/Models/Bases" \
  --root "/path/to/Bridge Commander" \
  --out out/Bases --manifest out/Bases/manifest.json

# Ships and bridge interiors work the same way
python3 extract_bc.py --batch "/path/to/Bridge Commander/data/Models/Ships" --root "/path/to/Bridge Commander" --out out/Ships
python3 extract_bc.py --batch "/path/to/Bridge Commander/data/Models/Sets"  --root "/path/to/Bridge Commander" --out out/Sets
```

### Options

| Option | Description |
|---|---|
| `nif` | Path to a single `.nif` file |
| `--out DIR` | Output directory (default: `out`) |
| `--name NAME` | Output file name without `.glb` (default: NIF file stem) |
| `--root ROOT` | Game root directory; used as fallback when resolving textures not found next to the NIF |
| `--batch DIR` | Batch mode: every sub-folder of `DIR` is treated as one model |
| `--manifest FILE` | In batch mode, write a JSON manifest (shapes, triangles, shapes missing textures, size) |
| `--xml FILE` | Path to `nif.xml`; otherwise `$NIF_XML`, the script folder, then the working directory are checked |

On success a JSON summary is printed: `glb`, `shapes`, `verts`, `tris`, `textures`, `shapes_without_texture`, `size_mb`.

## Output conventions

- One `.glb` per model; node and shape names follow the NIF names;
- Material names come from the texture file stem (or the material name when there is no texture);
- Texture selection: the first existing texture referenced by `NiTextureProperty` / `NiMultiTextureProperty`; BC community models commonly use `*_glow.tga` as the main texture;
- Material `extras.bc_specular` stores the matching `*_specular.tga` name (not embedded, for your engine to use separately).

## Known limitations

- Targets NetImmerse **3.0/3.1** only (the version used by Bridge Commander and its mods); newer NIF 3.2+/4.x are not supported;
- Animations, skinning, collision, particles and multi-layer `NiMultiTexture` blending are not exported;
- No TXT texture conversion (only image files found on disk are converted; output is always PNG);
- `--root` assumes BC's usual `data/Models/...` layout; for non-standard layouts place the textures next to the NIF;
- The placeholder-material fix targets the common BC pattern (black diffuse + 0.01 alpha). If a legitimate translucent material ever gets clamped, please open an issue.

## Legal notice

- This repository contains **conversion code only** plus the format definition file `nif.xml`; it does **not** include any game models, textures, audio or other game assets.
- Star Trek and related properties belong to Paramount / CBS; Bridge Commander belongs to its respective rights holders.
- Models and textures extracted from the game with this tool are for personal study/research use only. Before publishing, distributing or using them commercially, obtain permission from the game rights holders and the original mod/model authors (for example the creator of Bridge Commander Remastered and the modelers listed in its credits) and follow their terms.
- This project is not affiliated with Paramount, CBS, Totally Games or the NifSkope project.

## Credits

- [NifSkope / NIF File Format Library and Tools](https://github.com/niftools/nifskope): source of `nif.xml`; parser behavior (rotation matrix, UVs, property inheritance) was implemented against its 1.1.3 source code;
- All community authors who keep making mods and tools for old games.

## License

Code is released under the **MIT** License — see `LICENSE`.
`nif.xml` is distributed under NifSkope's BSD-3-Clause license — see `LICENSE-NifSkope.txt` and `THIRD_PARTY_NOTICES.md`.