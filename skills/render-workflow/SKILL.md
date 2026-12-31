---
name: render-workflow
description: "[效果图主链路] CAD/户型图到终版效果图 10 步唯一薄路由总纲与独立 3D 素材子管线调度入口。"
---

# 住宅效果图 10 步标准流水线薄路由总纲 (`render-workflow`)

本文件是纯效果图工作流（Profile: `render`）唯一总入口。严格执行**按需单点加载**：当前在哪一步仅读对应单篇 Skill，**严禁预读全仓或跨界读取水电、暖通、拆单、收纳、报价等工程专项 Skill**。

## 一、高信噪比读图与上下文铁律

1. **看图先读拼图**：
   检视叠图、粗精模多机位或效果图色调时，**优先读 `_qa_overlay*.jpg` 与 `_qa_sheet*.jpg` 拼图**；仅对疑点单读原图，禁一次性生吞几十张高清 PNG。
2. **禁读巨型中间文件**：
   禁读全文 `candidates.json` 或整份重写 `state.json`；局部查询用 `hd query-candidates --bbox` 与 `hd room-view --room all`，增量修改用 `hd batch-patch`。
3. **工具保底线、AI 掌审美**：
   `hd` 锁定毫米红线、碰撞门禁与同机位透视；空间布局、风格美学与非标 `bpy` 硬装造型由 AI 自由发挥。

## 二、10 步主链路渐进路由表

| 步骤 | 目标 | 核心产物 | 按需加载 Skill |
| :--- | :--- | :--- | :--- |
| **1–2** | 底图解析对账 | `base/base_shell.json`、`base/overlay/_qa_overlay*.jpg` | DWG 读 [dwg-recognition](../dwg-recognition/SKILL.md)；图/PDF 读 [image-pdf-ingestion](../image-pdf-ingestion/SKILL.md) |
| **3** | 拆改与体量粗排 | `variants/<v>/state.json`（墙洞 + `size_mm/placement/symbol`，`0 errors`） | [spatial-design](../spatial-design/SKILL.md) + [interior-rules](../interior-rules/SKILL.md) |
| **4–5** | 粗模与机位锁定 | `coarse.blend`、`shots_coarse/`（含 `_qa_sheet*.jpg`）、`cameras.json` | [coarse-model-staging](../coarse-model-staging/SKILL.md) |
| **6–7** | 生图与主视角定调 | `fx_rough/`、`fx_refined/`、`<2KB` `style_spec.json` | [concept-render-ideation](../concept-render-ideation/SKILL.md) |
| **8–9** | 精模与同机位截图 | `refined.blend`（含自由 `bpy` 硬装深化）、`shots_refined/` | [refined-model-staging](../refined-model-staging/SKILL.md) + [furniture-3d-assets](../furniture-3d-assets/SKILL.md) |
| **10** | 终版效果图精修 | `variants/<v>/fx_final/<view_id>.png` + `_qa_sheet.jpg` | [final-render-refinement](../final-render-refinement/SKILL.md) |

## 三、独立旁路子管线：单品看图建模与入库（按需触发）

- **触发时机**：
  Step 8 对照 `fx_refined/` 装配精模，若缺决定画面灵魂的焦点家具/灯具且本地 `assets_library/` 与开源库均无匹配款时触发。
- **旁路执行**：
  调用 [asset-from-image](../asset-from-image/SKILL.md)，输入裁切图与 `target_size_mm [W,D,H]`，独立沙盒建模 → `hd asset-prep` 减面净化与 `_quad_preview.png` 核验（`+Y` 朝前、`Z=0` 贴地）→ `hd asset-library register` 入库回填。

## 四、四大里程碑自检门禁

1. **底图与方案还原门禁（Step 2–3）**：
   `hd solve-check` 达成 `0 errors`；DWG 底图及既有方案子图还原均须过 `hd overlay`（`--state`），核验 `_qa_overlay*.jpg` 与 `unmodeled_diff.png` 荧光对准零错位。
2. **机位门禁（Step 5）**：
   `cameras.json` 已剔除贴墙死角（`active: false`），标出 `2~3` 个跨区 `role: "hero"` 主视角。
3. **精模门禁（Step 9）**：
   `refined.blend` 过 `scripts/check_blend_geometry.py`（0 越界、0 共面），`shots_refined/` 同机位对齐。
4. **终版门禁（Step 10）**：
   `fx_final/` 严格锁死 `shots_refined/` 几何暗缝与遮挡，多视角器型色温一致。
