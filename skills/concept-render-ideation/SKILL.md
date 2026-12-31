---
name: concept-render-ideation
description: "[效果图主链路] 步骤 6~7：以粗模截图锁死透视生成粗糙效果图，精化主视角并提炼轻量 style_spec.json。"
---

# 粗模透视生图发散与主视角风格定调规范 (`concept-render-ideation`)

## 1. 边界声明

- **能做**：对应主链路步骤 6～7。以 `shots_coarse/<view_id>.png` 为刚性空间透视约束生成概念初稿（`fx_rough/`），对 `hero` 主视角及需纠偏视角深化材质光影至 `fx_refined/`，并将视觉决策浓缩为 `< 2KB` 的 `style_spec.json`。
- **严禁**：严禁在生图时挪动承重墙柱、虚构不存在的采光窗或吞没主通道净空；严禁搞“同款白模只改 RGB 染色”的假换风格；严禁不写 `style_spec.json` 就直接进入 Step 8 精模阶段。

## 2. 输入协议

- `variants/<v>/cameras.json`（读取 `"active": true` 机位列表与 `"role": "hero"` 主视角 ID）；
- `variants/<v>/shots_coarse/<view_id>.png` 粗模体块底图；
- 用户审美诉求或 `inputs/` 下的风格参考图。

## 3. 标准作业与 AI 自由发挥区

1. **Step 6 锁粗模透视生成粗糙概念效果图（`fx_rough/`）**：
   - 逐个 `active` 视角以 `shots_coarse/<view_id>.png` 锁死墙顶地透视灭点、门窗洞口与核心体块比例；
   - **AI 美学自由发挥**：结合空间尺度大胆演绎顶面层次（弧顶/平顶/木梁/回光灯槽）、墙地收口分缝、定制柜虚实比例与软装家具器型，输出 `variants/<v>/fx_rough/<view_id>.png`；
   - 运行拼图快速通审全局色调连贯性：
     ```bash
     hd contact-sheet variants/<v>/fx_rough -o variants/<v>/fx_rough/_qa_sheet.jpg
     ```
2. **Step 7 主视角质感精化与 `style_spec.json` 提炼**：
   - **定向精化（`fx_refined/`）**：聚焦 `2~3` 个 `role: "hero"` 主视角（及 `fx_rough` 中透视漂移或材质模糊视角），细化木石织物肌理、自然天光与洗墙光层次，输出 `variants/<v>/fx_refined/<view_id>.png`；
   - **落盘 `< 2KB` `variants/<v>/style_spec.json`**（供 Step 8 与 Step 10 共用）：
     ```json
     {
       "color_temp_k": 3200,
       "channels": {"wall": "...", "ceiling": "...", "floor": "...", "wood": "...", "stone": "...", "metal": "...", "fabric": "..."},
       "custom_hardscape_notes": ["客厅弧形回光灯槽顶", "电视墙木护墙 2mm 分缝"],
       "item_upgrades": [{"item_id": "sofa_main", "query": "curved boucle sofa", "need_custom_3d": false}]
     }
     ```

## 4. 交付目标与验收标准

- 产出全部 `active` 视角的 `variants/<v>/fx_rough/*.png`（含 `_qa_sheet.jpg`）、核心视角的 `variants/<v>/fx_refined/*.png` 以及 `< 2KB` 的 `variants/<v>/style_spec.json`；
- `fx_refined/` 与 `shots_coarse/` 墙体门窗开合及家具主次占位 1:1 吻合，全屋跨视角冷暖色温与七通道主材高度统一。
