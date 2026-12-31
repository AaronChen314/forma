---
name: furniture-3d-assets
description: "[3D素材独立管线] 共享白名单库 assets_library 离线复用、开源 3D 模型拉取自动净化与四向正交朝向核验规范。"
---

# 活动家具 3D 资产检索、自动净化与朝向核验规范 (`furniture-3d-assets`)

## 1. 边界声明

- **能做**：在 Step 8 精模阶段检索复用仓库共享白名单库 `assets_library/`，或从开源免费 3D 源拉取活动家具、厨电、洁具、灯具与布艺绿植软装（`.glb / .blend`），完成自动减面材质净化、四向正交朝向核验与白名单注册。
- **严禁**：严禁在 Step 4 粗模阶段提前挂入具体风格高模；严禁用简陋几何方块拼凑沙发/椅子/灯具/植物；严禁拿风格不符的本地旧模型凑数；严禁未经 `_quad_preview.png` 核验直接将外部模型盲挂入场景。

## 2. 输入协议

- `style_spec.json["item_upgrades"]` 或 `fx_refined/` 画面确定的目标家具/灯具器型特征；
- `state.json` 中对应构件的 `item_id` 与目标包围盒毫米尺寸 `W,D,H`。

## 3. 标准工具与 AI 自由发挥区

1. **选型铁律：「器型还原度第一、同还原度本地优先」**：
   - **第一步查本地白名单库（`assets_library/index.json`，零网络延迟）**：
     ```bash
     forma asset-library list --query "sofa"
     forma asset-library use --id om_sofa_3seat --size 2100,900,800 -o <project>/assets
     ```
     （本地与公网器型还原度相当时优先用本地；`bpy_asset_loader` 亦支持直接从仓库 `assets_library/` 自动回退加载并保留原生木纹织物色彩。）
   - **第二步搜开源免费 3D 库并自动净化（本地无匹配器型时必选）**：
     ```bash
     forma asset-search "curved boucle sofa" --source all --limit 6
     forma asset-fetch blenderkit:<uuid> --id modern_sofa_01 --size 2400,980,760 -o <project>/assets --align-front 180
     ```
     - `forma` 约定家具局部 **`+Y` 为正面**（背靠墙面在 `-Y`），社区模型常需 `--align-front 180`；圆餐桌/圆几必加 `--preserve-xy-aspect`；
     - 内置无头 Blender 自动剥离毛发粒子与杂散曲线、修复错误 `Alpha=0` 透明破面、自愈贴图缺失纯黑 `(0,0,0)` 材质并控面 `<= 18,000`，产出 `hygiene_report.json`。
   - **第三步焦点单品看图生成**：当本地与开源库均无匹配的灵魂单品时，转入 [asset-from-image](../asset-from-image/SKILL.md) 独立看图建模后执行 `forma asset-prep` 归一化。
2. **复合资产防共面叠面**：在成品床架 `.glb` 上叠放独立高模褶皱床品套件时，装配脚本须剥离床架自带平板床垫与硬块枕头面片，杜绝 Z-Fighting 黑斑。

## 4. 交付目标与验收标准

- **必查四向正交体检图 `<asset_id>_quad_preview.png`（`400×400`）与 `hygiene_report.json`**：
  - 左上（`TL`）须正对带红色指示条的 **`+Y` 正面**（坐面/柜门面朝前），右上（`TR`）为 `-Y` 背面，左下（`BL`）绿条侧核查底部 **`Z=0` 贴地无悬空**；朝向偏转时改 `--align-front` 跑 `forma asset-prep` 秒级重出；
- 验证通过的优质通用资产运行 `forma asset-library register --asset-dir <project>/assets/<id> --category <cat> --tags "verified,..."` 沉淀回 `assets_library/`，并在 `state.json` 绑定 `"asset_id"`。

## 5. 按需参考

- 免费外部 3D 模型 MCP 服务、CLI 工具箱与批量同步脚本：[references/external_3d_sources.md](references/external_3d_sources.md)
- 单品看图生成与独立沙盒建模 SOP：[asset-from-image](../asset-from-image/SKILL.md)
