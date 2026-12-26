# BC NIF 3.1 Extractor

**Star Trek: Bridge Commander（及各类 Mod，如 Bridge Commander Remastered）的 NetImmerse 3.1 `.nif` → glTF 2.0 `.glb` 转换器。**

纯 Python 零依赖，支持单文件与整目录批量导出，贴图以 PNG 内嵌进 GLB，可直接被 Blender、Three.js、各类 glTF 查看器加载。

[English](README.en.md) | **简体中文**

---

## 为什么需要它

- Bridge Commander 的模型是 **NetImmerse 3.1** 格式；现代 NifSkope 2.x 与 Blender 的 NifTools 插件都不支持 3.1，能读的老版 NifSkope 1.1.3 只有 Windows 版，且只能逐个导出 OBJ、不处理多贴图；
- 这个仓库直接读取 3.1 的 NIF 二进制流，把网格、UV、法线、顶点色、层级变换和贴图一起写成标准的 glTF 2.0 GLB，跨平台、可批量。

## 特性

- 解析 NetImmerse 3.0/3.1 NIF（旧式 block 流：`Top Level Object`、legacy id 链接、`End Of File` 终止块），字段布局由随仓库附带的 `nif.xml`（来自 NifSkope 1.1.3）驱动；
- 输出 **glTF 2.0 二进制 GLB**，PNG 贴图内嵌，无外部依赖；
- 层级变换完整保留：节点平移、旋转矩阵（按 NifSkope 1.1.3 `Matrix::operator*` 的行主序语义）、缩放逐级相乘；
- **属性继承**：`NiMaterialProperty` / `NiTextureProperty` / `NiMultiTextureProperty` / `NiVertexColorProperty` / `NiAlphaProperty` 沿节点树向下继承，子节点可覆盖父节点；
- **UV 原样保留**：不翻转 v，超出 0–1 的 UV 交给 glTF `REPEAT` 平铺；
- 坐标转换：NIF 的 Z-up / Y-forward 转为 glTF 的 Y-up / -Z 前；
- 顶点色写入 `COLOR_0`；
- 材质修正：BC 模型里常见的占位材质（Diffuse/Ambient 全黑 + `Alpha=0.01`，或 alpha 用 0–100 量纲）会被识别并修正为正常的不透明贴图材质，避免导出的模型发黑/几乎透明；
- 批量模式：`--batch` 扫描 `data/Models/Ships`、`Sets`、`Bases` 这类“每个子目录一个模型”的目录，自动跳过 `*_vox.nif`（损伤体素模型），可选输出 JSON manifest；
- 材质 `extras` 里记录 BC 侧的高光贴图名（`bc_specular`）和其它贴图名，方便后续在游戏引擎里接高光。

## 安装

只需要 **Python 3.8+**，无第三方依赖。

```bash
git clone https://github.com/zhj-ldm/bc-nif31-extractor.git
cd bc-nif31-extractor
```

`nif.xml` 已随仓库提供（来自 NifSkope 1.1.3，BSD-3-Clause，见 `LICENSE-NifSkope.txt` 与 `THIRD_PARTY_NOTICES.md`）。

## 用法

### 单个 NIF

```bash
python3 extract_bc.py \
  "/path/to/Bridge Commander/data/Models/Bases/DryDock/DryDock.nif" \
  --root "/path/to/Bridge Commander" \
  --out out \
  --name DryDock
```

### 批量导出整个目录

```bash
# 导出联邦空间站（Bases 下每个子目录一个模型）
python3 extract_bc.py --batch "/path/to/Bridge Commander/data/Models/Bases" \
  --root "/path/to/Bridge Commander" \
  --out out/Bases --manifest out/Bases/manifest.json

# 导出飞船、舰桥内景同理
python3 extract_bc.py --batch "/path/to/Bridge Commander/data/Models/Ships" --root "/path/to/Bridge Commander" --out out/Ships
python3 extract_bc.py --batch "/path/to/Bridge Commander/data/Models/Sets"  --root "/path/to/Bridge Commander" --out out/Sets
```

### 参数

| 参数 | 说明 |
|---|---|
| `nif` | 单个 `.nif` 文件路径 |
| `--out DIR` | 输出目录（默认 `out`） |
| `--name NAME` | 输出文件名（不含 `.glb`），默认取 NIF 文件名 |
| `--root ROOT` | 游戏根目录，贴图在同目录找不到时按 BC 的目录规则回退查找 |
| `--batch DIR` | 批量模式：`DIR` 下每个子目录视为一个模型 |
| `--manifest FILE` | 批量模式下写出 JSON 清单（面片数、三角数、缺贴图面片、体积） |
| `--xml FILE` | 指定 `nif.xml` 路径；不传则依次查 `$NIF_XML`、脚本同目录、当前目录的 `nif.xml` |

成功时打印 JSON 摘要：`glb`、`shapes`、`verts`、`tris`、`textures`、`shapes_without_texture`、`size_mb`。

## 输出约定

- 每个模型一个 `.glb`，节点名、面片名沿用 NIF 名称；
- 材质名取贴图文件名去掉扩展名（无贴图时取材质名）；
- 贴图选择规则：优先 `NiTextureProperty` / `NiMultiTextureProperty` 中存在的贴图文件；BC 社区常用的 `*_glow.tga` 即主贴图；
- 材质 `extras.bc_specular` 记录配套的 `*_specular.tga` 文件名（不内嵌，供引擎另接高光）。

## 已知限制

- 只面向 NetImmerse **3.0/3.1**（Bridge Commander 及其模组使用的版本），不支持更新的 NIF 3.2+/4.x；
- 不导出动画、蒙皮、碰撞体、粒子、NiMultiTexture 的多层混合效果；
- 不做 TXT 贴图转换（只处理能在磁盘找到的 TGA/PNG 等图像文件，输出统一为 PNG）；
- `--root` 只覆盖 BC 的常见贴图目录 `data/Models/...` 布局，非标准目录结构时需自行把贴图放到 NIF 同目录；
- 占位材质修正针对 BC 常见写法（黑色 diffuse + 0.01 alpha）；如果遇到合法的半透明材质被误判，欢迎提 issue。

## 法律与免责声明

- 本仓库只包含**转换代码**与格式定义文件 `nif.xml`，**不包含**任何游戏模型、贴图、音效或其它游戏素材；
- Star Trek 及相关设定版权归 Paramount / CBS 所有；Bridge Commander 归其权利人所有；
- 使用本工具从游戏中导出的模型、贴图，仅限个人学习/研究/自用，公开发布、分发或商用前请自行取得游戏与相关模型/Mod 原作者（例如 Bridge Commander Remastered 的制作者与 credits 中的各位模型师）的许可，并遵守其授权条款；
- 本项目与 Paramount、CBS、Totally Games、NifSkope 项目均无隶属关系。

## 致谢

- [NifSkope / NIF File Format Library and Tools](https://github.com/niftools/nifskope)：`nif.xml` 的来源；解析逻辑（旋转矩阵、UV、属性继承）对照其 1.1.3 源码实现；
- 所有坚持为旧游戏制作 Mod 和工具的社区作者。

## 许可证

代码以 **MIT** 许可证发布，见 `LICENSE`。
`nif.xml` 按 NifSkope 的 BSD-3-Clause 许可证分发，见 `LICENSE-NifSkope.txt` 与 `THIRD_PARTY_NOTICES.md`。