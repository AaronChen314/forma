---
name: coarse-model-staging
description: "[效果图主链路] 步骤 4~5：构建零风格中性粗模、输出粗模截图拼图并筛选锁定 cameras.json 机位。"
---

# 粗模构建与多机位导演锁定规范 (`coarse-model-staging`)

## 1. 边界声明

- **能做**：对应主链路步骤 4～5。将 `state.json` 编译为零风格偏见的素白/浅灰几何粗模（`coarse.blend`），批量生成各空间人视透视截图与 `_qa_sheet*.jpg` 拼图，筛除废片、微调构图并固化唯一机位契约 `cameras.json`。
- **严禁**：严禁挂载任何具体风格 `.glb` 软装高模；严禁生成拉手、雕花线脚、浮雕门板或有色 PBR 贴图；严禁逐张生吞全部高清单图而不先读 `_qa_sheet*.jpg`；严禁未锁定 `cameras.json` 就跳步生图。

## 2. 输入协议

- 只读建筑物理红线：`base/base_shell.json`（含准确层高、梁底 `soffit_z_mm` 与门窗标高）；
- 通过 `hd solve-check`（`0 errors`）的平面粗排状态：`variants/<v>/state.json`（已完成墙洞拆改及家具 `size_mm + placement + 基础 symbol` 体块占位）。

## 3. 标准工具与 AI 自由发挥区

1. **一键生成粗模、初始机位与粗模截图拼图**：
   ```bash
   hd shot-suite variants/<v>/state.json \
     -o variants/<v>/shots_coarse \
     --mode coarse \
     --save-cameras variants/<v>/cameras.json
   ```
   - 自动产出中性体块场景（或同步保存 `variants/<v>/coarse.blend`）、单机位 PNG、剥墙隐藏掩码及 `shots_coarse/_qa_sheet*.jpg` 汇总拼图。
2. **AI 机位导演与构图微调（自由发挥区）**：
   - **读拼图筛废片**：读取 `shots_coarse/_qa_sheet*.jpg`，将贴墙死角、过窄暗廊或被高柜严重遮挡的无效镜头在 `variants/<v>/cameras.json` 中标为 `"active": false`；
   - **精调构图与焦段**：对保留视角自由调整相机位置、视线目标点及焦距（室内推荐 `20~32mm` 水平两点透视，人眼高 `1.35~1.45m`），确保主墙面、采光窗与通道留白舒展；
   - **钦定跨区主镜头**：在 `cameras.json` 中挑选 **2～3 个**能串联多个相邻功能区（如客餐厨通轴、主卧套房纵深）的核心机位标为 `"role": "hero"`：
     ```json
     {"view_id": "living_hero_01", "active": true, "role": "hero", "focal_mm": 24.0}
     ```
   - **复跑确认**：微调 `cameras.json` 后传 `--cameras variants/<v>/cameras.json` 复跑 `hd shot-suite --mode coarse`，读新拼图确认构图到位。

## 4. 交付目标与验收标准

- 落盘粗模场景、`variants/<v>/shots_coarse/`（含 `_qa_sheet*.jpg`）以及锁定的 `variants/<v>/cameras.json`；
- 全部 `"active": true` 机位画面中建筑门窗洞口、梁位吊顶与家具占位体块清晰纯净（0 有色贴图、0 风格高模干扰）；
- 零穿墙黑边、零前景腰斩遮挡，且 `cameras.json` 中明确标出 `2~3` 个 `"role": "hero"` 主视角。
