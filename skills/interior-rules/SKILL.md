---
name: interior-rules
description: "[效果图主链路] 相对摆放与表面吸附原语、Step 3 体量粗排与 Step 8 lod200 分阶段回填及三维碰撞校验规范。"
---

# 室内空间强排原语与构件分阶建模规范 (`interior-rules`)

## 1. 边界声明

- **能做**：以毫米（`mm`）为单位使用确定性摆放原语构建与增量修补 `variants/<v>/state.json`；在 Step 3 快速锁定体块强排与通道净距，在 Step 8 精确回填 `lod200` 柜门分舱与 `asset_id`。
- **严禁**：严禁在 Step 3 粗排阶段过早编写繁琐 `lod200.bays` 分格或绑定具体风格 `asset_id`；严禁整份覆写大型 `state.json` 导致构件误删（局部查看与修补一律用 `room-view` / `batch-patch`）。

## 2. 输入协议

- 只读底图 `base/base_shell.json`（含房间轮廓、门窗标高及梁底 `FixedObstacle.soffit_z_mm`）；
- 按需用 `forma schema variant_state`、`forma schema placement`、`forma schema millwork_lod200` 查询精确字段契约。

## 3. 标准工具与 AI 自由发挥区

1. **Step 3 粗排 vs Step 8 精模分阶段纪律**：
   - **Step 3（体量强排）**：只填 `size_mm + placement + 基础 symbol`（`curtain / sheer / feature_wall / sill / screen / fireplace / sink_cabinet / cooktop_cabinet / wall_cabinet / hood_wall_cab / study_wall_cab / open_shelf / tatami / tatami_wardrobe / integrated_study_desk / shower_3panel / shower_l / shower_arc`）；用低上下文命令极速闭环：
     ```bash
     forma room-view variants/<v>/state.json --room all
     hd batch-patch variants/<v>/state.json --patches '[{"id":"...","set":{...}}]' --fast
     ```
   - **Step 8（精模回填）**：待 `fx_refined/` 与 `style_spec.json` 定稿后，用 `hd batch-patch` 集中回填 `asset_id` 与 `lod200`（`front_style: solid_doors | open_shelf | glass_doors | middle_open | curio_grid`；高柜/吊柜设 `align_top: "soffit"` 自动齐边吊；`bays` 定义 `base_doors / drawers / open_niche / upper_doors / appliance_slot / mirror_cabinet` 及退台 `depth_mm`）。
2. **相对摆放与表面吸附原语（`PlacementSpec.mode`）**：
   - `against_wall / fill_wall / corner`：贴墙、满墙或转角落位（局部 `+Y` 朝室内，`-Y` 贴墙）；
   - `in_front_of / behind / beside_left / beside_right`：主从家具成组联动；
   - `on_top_of`：摆件/灯具自动吸附宿主顶面（`bed` 自动吸附床垫面防悬空）；`in_opening`：深窗龛窗帘/坐垫自动嵌入窗洞。
3. **非平墙面兼容、原图事实还原与默认柜体准则**：
   - **兼容非平墙面与非正交轮廓**：自主设计时，定制柜应兼容非平墙面（利用柱位凹龛或 `polygon_mm` 多边形顺平墙面错台）；**还原既有方案须遵照原图事实，不假设定制柜均为标准正交矩形**，遇斜向、圆弧或贴凹凸墙柱构造按真实顶点 `polygon_mm` / `rot_deg` 建模，并跑 `forma overlay --state` 对照 `unmodeled_diff.png` 荧光对准尺寸；
   - **自主设计默认项**：客厅默认通顶高柜（`middle_open`）；卧室区分多门**床尾半高矮柜**（高 `750~820`）与**单列横抽斗柜**（高 `960~1150`）；厨房非窗实墙地柜配齐 `z_mm=1550~1600` 吊柜；相邻矮柜同 `*_counter` `group_id` 融合台面。

## 4. 交付目标与验收标准

- `forma solve-check variants/<v>/state.json` 达成 `0 errors`，无 `VERTICAL_3D_OVERLAP` 与开门扇形碰撞；
- 清零 `CABINET_NEAR_SOFFIT_GAP`、挡窗挡推拉门挡窗帘、`ROOM_AREA_MISMATCH` 与 `COUNT_DROP_WARNING`。

## 5. 按需参考

- 通道净宽、家具前方预留净距与柜深模数表：[ergonomics_core.md](ergonomics_core.md)
