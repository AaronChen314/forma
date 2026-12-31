---
name: refined-model-staging
description: "[效果图主链路] 步骤 8~9：回填柜门分格与预验 3D 资产，自由 bpy 深化非标硬装并复现同机位精模截图。"
---

# 精模硬软装深化与同机位复刻截图规范 (`refined-model-staging`)

## 1. 边界声明

- **能做**：对应主链路步骤 8～9。对照 `fx_refined/` 与 `style_spec.json` 批量回填 `lod200` 柜门分格、色板与高还原 `.glb` 资产，由 AI 自由编写增量 `bpy` 脚本雕刻非标硬装与重点布光产出 `refined.blend`，并在只读保护下 100% 复现 `cameras.json` 同机位输出 `shots_refined/`。
- **严禁**：严禁在 Step 9 出图时传 `state.json` 重建覆盖已手工深化的 `refined.blend`；严禁三维网格飞出建筑外框（`exterior_outlier_count > 0`）或硬装共面闪烁；严禁用简陋几何方块顶替焦点活动家具。

## 2. 输入协议

- `variants/<v>/state.json`、`variants/<v>/cameras.json`、`variants/<v>/style_spec.json`、`variants/<v>/fx_refined/*.png` 及 `base/base_shell.json`。

## 3. 标准工具与 AI 自由发挥区

1. **常规柜门分格、色板与预验 3D 资产零拷贝回填**：
   - 按 `style_spec.json` 写入项目七通道色板，并用 `hd batch-patch` 批量回填定制柜 `lod200`（`front_style`、`align_top: "soffit"`、`bays` 分舱）及匹配 `asset_id`：
     ```bash
     hd batch-patch variants/<v>/state.json --patches '[{"id":"tv_cab","set":{"lod200":{"front_style":"middle_open","align_top":"soffit"}}}]'
     forma blender-build variants/<v>/state.json -o variants/<v>/refined.blend
     ```
   - 资产优先检索本地 `assets_library/` 与开源库（见 [furniture-3d-assets](../furniture-3d-assets/SKILL.md)）；缺焦点灵魂单品时旁路触发 [asset-from-image](../asset-from-image/SKILL.md) 建模入库后挂接。
2. **非标硬装造型与局部布光（AI 自由增量 `bpy` 发挥区）**：
   - 针对 `style_spec.json["custom_hardscape_notes"]` 中的非标弧形吊顶、回光灯槽、木护墙分缝、`2mm` 柜门暗缝、异形岛台咬柱及局部洗墙射灯，**完全开放给 AI 读取 `base_shell.json` / `state.json` 确定性毫米坐标，在 `variants/<v>/` 下编写增量 `bpy` 脚本直接打开并深化 `refined.blend`**；
   - 保存 `refined.blend` 后**必跑几何底线门禁**（验 0 越界、0 硬装共面）：
     ```bash
     blender -b variants/<v>/refined.blend --python-exit-code 1 -P scripts/check_blend_geometry.py -- --base base/base_shell.json
     ```
3. **Step 9 同机位同剥墙掩码精模截图（绝不覆盖 `refined.blend`）**：
   ```bash
   forma shot-suite variants/<v>/refined.blend \
     --cameras variants/<v>/cameras.json \
     -o variants/<v>/shots_refined --mode textured
   # 需真实反射/软阴影质感时可选：--mode cycles --samples 16
   ```

## 4. 交付目标与验收标准

- `variants/<v>/refined.blend` 通过 `check_blend_geometry.py`（`exterior_outlier_count == 0` 且 `coplanar_conflict_count == 0`）；
- `variants/<v>/shots_refined/`（含 `_qa_sheet*.jpg`）与 `shots_coarse/` 在全部 `active` 机位及剥墙掩码上 100% 像素级对齐，且手工 `bpy` 深化细节完好无损。

## 5. 按需参考

- 本地白名单与开源家具检索净化：[furniture-3d-assets](../furniture-3d-assets/SKILL.md)
- 焦点单品看图生成与入库：[asset-from-image](../asset-from-image/SKILL.md)
