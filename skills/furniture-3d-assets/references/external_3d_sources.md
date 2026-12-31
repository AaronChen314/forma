# 免费外部 3D 模型 MCP 与 CLI 扩展检索源 (`external_3d_sources`)

当内置 `forma asset-search`（BlenderKit Free + Poly Haven CC0）未能覆盖目标风格，或需要跨平台聚合检索与离线批量扩库时，按需选用以下免费工具链。

## 一、MCP 服务矩阵（配置于 `~/.gemini/config/mcp_config.json`）

| MCP 名称 | 来源仓库 | 核心能力与适用场景 | 鉴权要求 |
| :--- | :--- | :--- | :--- |
| `3d-assets` | `arielshad/3d-asset-server` | **首选全能聚合**：并行检索 28+ 免费 3D 源，标注 CC0/CC-BY 协议，支持直接下载 `.glb/.gltf` 与 PBR/HDRI 至指定工作区目录 | 免费、零 Key |
| `blender-assets` | `TimotheFCN/blender-assets-mcp` | 专注 Poly Haven + ambientCG + BlenderKit 免费区，自动过滤付费锁定项 | 免费、零 Key |
| `sketchfab` | `gregkop/sketchfab-mcp-server` | 品类最全的免费 `.glb/.gltf` 库，适合现代模块沙发、设计师灯具、洁具与小众摆件 | 免费填 `SKETCHFAB_API_KEY` |
| `blender-mcp` | `ahujasid/mcp-for-blender` | 支持图生 3D（`generate_3d`）及交互式拉取 Poly Haven / Sketchfab 资产 | 开源免费 |

## 二、命令行 CLI 与离线批量拉取工具箱

```bash
# 1. 按内置 10 大高频家具空白品类种子清单批量拉取、净化并注册开源模型（支持 --dry-run 离线预演）
python scripts/sync_open_assets.py --source all --limit-per-cat 2 --register
python scripts/sync_open_assets.py --categories modular_sofa,round_dining_table --dry-run

# 2. 多源聚合 CLI 搜索免费 3D 模型（arielshad/3d-asset-server）
3d-asset-server search "modern armchair" --type model --free --limit 10

# 3. 批量镜像 Poly Haven CC0 模型 / 2K PBR 贴图 / HDRI（polydown）
polydown models -s 2k -mf gltf
polydown hdris -s 2k

# 4. 大体积外部 .glb 网格 Draco 压缩 + WebP 贴图瘦身（>15MB 模型推荐先跑）
gltf-transform optimize raw_furniture.glb opt_furniture.glb --compress draco --texture-compress webp
```

## 三、外部模型与 HDRI 接入五步门禁

1. **下载路径落入工作区**：调用 MCP 下载工具（如 `3d-assets:download_asset`）时显式传入工作区目标目录（如 `<project>/assets/online_cache`），避免落入沙箱外系统缓存导致无头 Blender 读取失败。
2. **大文件先瘦身**：原始 `.glb` 超过 `15 MB` 时先用 `gltf-transform optimize` 压缩。
3. **强制归一化与材质自愈**：运行 `forma asset-prep <file> --id <asset_id> --size W,D,H --align-front <0|90|180|270> [--preserve-xy-aspect] -o <project>/assets`（自定义脚本测算尺寸须基于变换后 `mesh.vertices`，严禁读未刷新的 `obj.bound_box`）。
4. **肉眼双验真**：家具必查 `<asset_id>_quad_preview.png`（`+Y` 朝前、`Z=0` 贴地）与 `hygiene_report.json`；外部 `.hdr/.exr` 环境图挂入 `World` 前须先渲缩略 PNG 确认为真实全景而非纯灰假占位图。
5. **白名单沉淀**：通用优质款执行 `forma asset-library register` 收入共享 `assets_library/`。
