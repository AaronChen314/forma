---
name: asset-from-image
description: "[3D素材独立管线] 独立单品看图建模、自动减面净化、四向正交核验（+Y朝前/Z=0贴地）与白名单入库 SOP。"
---

# 单品看图建模、净化核验与白名单入库规范 (`asset-from-image`)

## 1. 边界声明

- **能做**：作为可独立调用或由主链路 Step 8 旁路触发的 3D 素材管线，输入单品图片与目标毫米尺寸，按器型选择 Image-to-3D 或独立沙盒轻量 `bpy` 脚本生成 `.glb`，执行网格材质自动净化、四向正交核验并注册入 `assets_library/`。
- **严禁**：严禁直接在全屋主场景 `.blend` 内编写单品试验脚本污染主文件；严禁跳过 `forma asset-prep` 自动净化与 `_quad_preview.png` 肉眼核验直接将原始生成模型盲挂入场景。

## 2. 输入协议

- 单品参考原图或 `fx_refined/<view_id>.png` 中的焦点家具/灯具/摆件高清裁切图；
- 规范命名 `asset_id`、所属品类 `category` 及确定性目标包围盒 `target_size_mm: [W, D, H]`（单位 `mm`）。

## 3. 标准工具与 AI 自由发挥区

1. **按器型特征自由选路生成原始单品（`.glb / .obj`）**：
   - **有机曲面与软包织物（云朵沙发、异形单椅、褶皱床品、雕塑绿植）**：优先调用多模态 Image-to-3D 工具（如 `blender-mcp:generate_3d` 等图生 3D 服务）生成高还原原始网格；
   - **规则几何与硬质结构（茶几、中古边柜、餐桌、极简落地灯/吊灯）**：在**全新独立空 `.blend` 沙盒**（如 `<project>/assets/_sandbox/<asset_id>_raw.py`）中自由编写 `< 120` 行单品 `bpy` 脚本构建倒角结构与 PBR 材质，导出原始 `.glb`。
2. **强制执行自动减面净化与四向正交朝向体检**：
   ```bash
   forma asset-prep <raw_model.glb> --id <asset_id> --size W,D,H \
     --align-front <0|90|180|270> [--preserve-xy-aspect] -o <project>/assets
   ```
   - 自动剥离杂散毛发曲线、修复错误 `Alpha=0` 透明破面、自愈贴图丢失纯黑 `(0,0,0)` 材质并减面至 `<= 18,000` 面，输出 `hygiene_report.json`；
   - **必读 `<asset_id>_quad_preview.png`（`400×400` 四象限正交图）**：
     - 左上（`TL`）：须正对带红色指示条的 **`+Y` 正面**（坐面/柜门抽屉面朝 `+Y`）；
     - 右上（`TR`）：`-Y` 靠墙背面无多余杂板；
     - 左下（`BL`）与右下（`BR`）：左右侧立面核查底部 **`Z=0` 严密贴地无悬空**；
     - 若朝向偏转，调整 `--align-front` 毫秒级重跑修正；正圆茶几/灯具必加 `--preserve-xy-aspect`。
3. **永久注册沉淀至跨项目共享白名单库**：
   ```bash
   forma asset-library register --asset-dir <project>/assets/<asset_id> \
     --category <cat> --tags "verified,<style>,<cat>" --notes "<器型简述>"
   ```

## 4. 交付目标与验收标准

- 落盘 `<project>/assets/<asset_id>/<asset_id>_norm.glb`、`hygiene_report.json` 与 `<asset_id>_quad_preview.png`，并注册进 `assets_library/`；
- `_quad_preview.png` 验证 `+Y` 朝前、`Z=0` 贴地、无黑块/透明破面，实测包围盒与 `target_size_mm` 误差 `< 1mm`。

## 5. 按需参考

- 既有白名单检索与开源模型库拉取：[furniture-3d-assets](../furniture-3d-assets/SKILL.md)
