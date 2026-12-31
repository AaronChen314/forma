---
name: final-render-refinement
description: "[效果图主链路] 步骤 10：以精模截图为第一几何强锚点、精化概念图为光影肌理锚点，受控精修终版效果图。"
---

# 双锚点受控精修终版效果图规范 (`final-render-refinement`)

## 1. 边界声明

- **能做**：对应主链路步骤 10。逐个 `active` 机位以 `shots_refined/<view_id>.png` 强锁三维几何结构与多视角遮挡，以 `fx_refined/` + `style_spec.json` 锚定材质肌理与冷暖光影，受控中低重绘产出终版效果图 `fx_final/<view_id>.png`。
- **严禁**：严禁脱离 `shots_refined` 结构锚点做高重绘“自由飞”，导致 `2mm` 柜门暗缝涂抹消失、吊顶灯槽变形或同一房间正反视角家具造型打架；严禁不查原寸局部伪影就盲目收工。

## 2. 输入协议

- **第一结构强锚点**：
  `variants/<v>/shots_refined/<view_id>.png` 及 `variants/<v>/cameras.json`（遍历全部 `"active": true` 机位）；
- **第二光影肌理锚点**：
  `variants/<v>/fx_refined/<style_anchor_view_id>.png`（同空间或相邻 `hero` 主视角定调图）+ `variants/<v>/style_spec.json`。

## 3. 标准作业与 AI 自由发挥区

1. **双锚点受控中低重绘精修（逐个 `active` 视角执行）**：
   - **第一锚点锁死三维几何（零变形底线）**：
     严格贴合 `shots_refined/<view_id>.png` 中的墙顶地折线、门窗框套、定制柜 `2mm` 暗缝与分格比例、非标弧顶/护墙收口以及真实 3D 家具前后遮挡关系，保证全屋多角度绝对空间一致性；
   - **第二锚点升维照片级质感（AI 审美精雕区）**：
     以对应 `fx_refined/<style_anchor_view_id>.png` 与 `style_spec.json`（`color_temp_k` + 七通道材质）为光色基准，采用**受控中低重绘强度**消除 CG 生硬边缘，补足织物微绒感、天然木皮与洞石凹凸漫反射、床品窗纱自然垂褶及柔和接触阴影（AO），输出至 `variants/<v>/fx_final/<view_id>.png`。
2. **全屋拼图通审与原寸四项抽检**：
   ```bash
   hd contact-sheet variants/<v>/fx_final -o variants/<v>/fx_final/_qa_sheet.jpg
   ```
   - 先读 `fx_final/_qa_sheet.jpg` 核对全屋跨镜头曝光、白平衡及同一件家具在不同机位下的颜色材质一致性；
   - 对 `hero` 主视角做原寸细节四项抽检：
     ① 吊顶跌级与灯槽交接无涂抹断裂；
     ② 定制柜 `2mm` 门缝笔直清晰；
     ③ 活动家具接地阴影自然不悬浮；
     ④ 窗纱与窗外景致柔和不过曝；发现瑕疵仅针对该 `view_id` 定向重修。

## 4. 交付目标与验收标准

- `variants/<v>/fx_final/<view_id>.png` 100% 覆盖 `cameras.json` 全部 `"active": true` 机位，并产出 `variants/<v>/fx_final/_qa_sheet.jpg`；
- 终版成片与 `shots_refined/` 三维几何分格、门洞收口及家具器型零漂移，多角度跨镜头完全自洽，达到商业汇报级照片真实感。
