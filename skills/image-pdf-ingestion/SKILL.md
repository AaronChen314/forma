---
name: image-pdf-ingestion
description: "[效果图主链路] 非 DWG 户型输入（彩图/PDF/手机斜拍/手绘草图）极薄预处理与直落 BaseShell 规范。"
---

# 非标准户型输入极薄预处理与落盘规范 (`image-pdf-ingestion`)

## 1. 边界声明

- **能做**：在无 `.dwg/.dxf` 源文件时，通过 `forma ingest` 完成图片 EXIF 摆正、标尺网格叠加、可选四角点轻拉平或 PDF 高清转图，由多模态 AI 直读空间拓扑与尺寸标注落盘 `base/base_shell.json`。
- **严禁**：严禁依赖黑盒 OCR/CV 自动猜墙；严禁在斜拍/折皱图上按变形像素硬量墙长而无视标注数字；严禁对缺失尺寸、承重属性或窗台标高静默假装确定。

## 2. 输入协议

- `inputs/` 下的房产平台户型彩图、手机实拍图、`.pdf` 户型页或手绘量房草图；
- 用户补充的套内面积、核心开间或层高线索（无标注糊图必问 `1~2` 个真实基准尺度）。

## 3. 标准作业与 AI 自由发挥区

1. **运行极薄预处理 `forma ingest`**：
   ```bash
   # 图片自动 EXIF 摆正 + 生成坐标标尺图 grid_ref.png（PDF 加 --page 0）
   forma ingest inputs/raw_photo.jpg -o inputs/ingest/ --grade photo_ref
   # 仅当斜拍透视严重干扰识图时，读 grid_ref.png 取外框 4 角点轻量拉平：
   forma ingest inputs/raw_photo.jpg -o inputs/ingest/ --corners x1,y1,x2,y2,x3,y3,x4,y4 --aspect 12000:9000 --grade photo_ref
   ```
2. **四类非标输入的分级落盘策略（AI 多模态判读区）**：

| 输入形态 | `quality_grade` | AI 建模与落盘准则（写入 `base/base_shell.json`） | 对账方式 |
| :--- | :--- | :--- | :--- |
| **清晰彩图 / PDF** | `"photo_ref"` | 直读分段尺寸、房间名、标称面积与门窗开向；按毫米数建墙并录入 `dim_chains` 与 `expected_area_m2` | `forma solve-check` 尺寸链与面积闭合 |
| **手机斜拍图** | `"photo_ref"` | 可选 `--corners` 拉平辅助看图；**严格以标注数字建墙，禁按像素量尺**，录入 `dim_chains` | 同上，数字冲突记入 `uncertainties` |
| **手绘量房草图** | `"sketch_dim_driven"` | 放弃像素比例，纯提取墙体连接拓扑 + 手写毫米数建壳；前后矛盾记 `category="dim_conflict"` | 跳过叠图，严查 `dim_chains` 闭合 |
| **无尺寸网图/糊图** | `"estimated_scale"` | 先向用户追问套内面积或主厅开间；无果则按入户门 `950`/卫门 `700`/双人床 `1800` 定标并记 `category="scale"` | 下游自动附“估算比例须现场复尺”提示 |

3. **不确定性显式沉淀**：
   - 按墙厚/涂黑推断的承重墙一律标 `Wall.bearing_source: "inferred"`；
   - 窗台高或开向不明的门窗标 `Opening.unsure: true`；未标层高/梁高统一写入 `BaseShell.uncertainties`。

## 4. 交付目标与验收标准

- 落盘完整 `base/base_shell.json`（含 `underlay_meta`、`dim_chains`、`uncertainties`）与 `base/base.svg`；
- 通过 `forma solve-check` 核查 `DIM_CHAIN_MISMATCH` / `DIM_CHAIN_CONFLICT` / `ROOM_AREA_MISMATCH`，连同「待确认清单」交用户确认。
