---
name: dwg-recognition
description: "[效果图主链路] 非标 DWG/DXF 1:1 几何解析、局部切片查询、六大识图陷阱消歧与 _qa_overlay 叠图对账规范。"
---

# 非标 DWG/DXF 识图、消歧与 1:1 还原规范 (`dwg-recognition`)

## 1. 边界声明

- **能做**：调用 `forma inspect-dwg` 与 `forma parse-dwg` 提取 CAD 图元，基于 `candidates_summary.json`、`preview_1to1.png` 与 `hd query-candidates --bbox` 局部切片消歧，构建 `base/base_shell.json` 或还原既有方案并通过叠图荧光对账。
- **严禁**：**严禁全文读取 `candidates.json`**；严禁硬编码图层白名单丢弃图元；严禁用阶梯矩形硬凑斜墙三角形。

## 2. 输入协议

- `inputs/` 下的原始 `.dwg` / `.dxf`；
- `forma inspect-dwg` 选定的 `sheet_id`，及 `forma parse-dwg` 产出的 `preview_1to1.png`、`annotated.png` 与 `candidates_summary.json`。

## 3. 标准作业与 AI 自由发挥区

1. **摘要门禁与局部切片**：
   - 先读 `candidates_summary.json`：核查 `is_1to1_mm == true`、`missing_block_inserts == 0` 及 `elevation_hints`（层高、梁底 `soffit_z_mm`、窗台高）；
   - 局部疑点按框查询：`hd query-candidates <parsed_dir>/candidates.json --bbox xmin,ymin,xmax,ymax`。
2. **六大高频 CAD 消歧要点**：
   - **外挑板 vs 真门窗**：外圈无填充 `240~280mm` 双线常为悬挑百叶，内圈 `80~120mm` 多线才是真门窗；
   - **L/U 转角窗与飘窗台**：多段转角窗墙端点误差 `< 1mm` 且同厚同高；U 型飘窗内沿单线建 `450mm` 高 `symbol: "sill"`；
   - **非闭合折线（`open_line`）**：借墙单根折线结合邻墙闭合成 L/U 地柜（同 `*_counter` `group_id`）或淋浴屏；
   - **斜墙楔形区**：斜墙找平三角/梯形必填精确顶点 `polygon_mm`；
   - **深窗龛与门垛**：内嵌窗帘用 `in_opening`；拐角门核对 `60~100mm` 门垛与开启弧圆心；
   - **顶面与楼梯**：天花密集平行线=竖向弧顶跌级；顺 `UP:N` 箭头推算楼梯升阶。
3. **尺寸链与不确定性**：
   - 录入主干 `dim_chains` 与 `expected_area_m2`；多层分层存 `base/<level>/base_shell.json`；推断承重墙标 `bearing_source: "inferred"`，存疑洞口标 `unsure: true` 并记入 `uncertainties`。
4. **1:1 叠图与荧光对准门禁（底图 & 既有方案还原必跑）**：
   ```bash
   forma overlay <raw.dwg|dxf> --sheet <base_sheet> --base base/base_shell.json -o base/overlay/
   # 还原同 DWG 既有方案子图：加 --align-to-base 统一坐标系，定稿跑 --state 荧光对准
   forma parse-dwg <raw.dwg|dxf> --sheet <plan_sheet> --align-to-base base/base_shell.json -o inputs/parsed_<plan_sheet>
   forma overlay <raw.dwg|dxf> --sheet <plan_sheet> --base base/base_shell.json --state variants/<v>/state.json -o variants/<v>/overlay/
   ```
   - 优先读 `_qa_overlay*.jpg` 与荧光差分图 `unmodeled_diff.png`：还原须遵照原图几何事实，不默认定制柜均为正交矩形，直至荧光漏线清零。

## 4. 交付目标与验收标准

- 落盘 `base/base_shell.json`，运行 `forma solve-check` 尺寸链与标称面积对账闭合；
- `forma overlay` 达成 `wall_hatch_recall >= 0.98`，且 `_qa_overlay*.jpg` 四象限核验承重墙、隔墙与门窗洞口零偏移。
