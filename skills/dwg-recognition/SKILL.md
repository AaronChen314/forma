---
name: dwg-recognition
description: "[效果图主链路] 非标 DWG/DXF 1:1 几何解析、局部切片查询、六大识图陷阱消歧与 _qa_overlay 叠图对账规范。"
---

# 非标 DWG/DXF 识图、消歧与 1:1 还原规范 (`dwg-recognition`)

## 1. 边界声明

- **能做**：调用 `hd inspect-dwg` 与 `hd parse-dwg` 提取非标 CAD 图元，基于 `candidates_summary.json`、`preview_1to1.png` 与 `hd query-candidates --bbox` 局部切片完成复杂语义消歧，构建 `base/base_shell.json`（或还原原方案骨架）并通过叠图对账。
- **严禁**：**严禁直接全文读取动辄数万行的 `candidates.json`**；严禁用硬编码图层白名单静默丢弃图元；严禁用阶梯状多段矩形硬凑斜墙三角形找平区。

## 2. 输入协议

- `inputs/` 下的原始 `.dwg` / `.dxf` 文件；
- `hd inspect-dwg <raw> -o inputs/` 拆图选定的 `sheet_id`，以及 `hd parse-dwg` 产出的 `preview_1to1.png`、`annotated.png` 与轻量摘要 `candidates_summary.json`。

## 3. 标准作业与 AI 自由发挥区

1. **摘要门禁与按需空间切片（零上下文爆炸）**：
   - 先读 `candidates_summary.json`：确认 `fidelity_audit` 中 `is_1to1_mm == true` 且 `missing_block_inserts == 0`，读取 `elevation_hints`（层高、梁底 `soffit_z_mm`、窗台高与块属性 `block_attrib_hints`）；
   - 对局部复杂构件/文字标注，一律按包围盒切片查询：
     ```bash
     hd query-candidates <parsed_dir>/candidates.json --bbox xmin,ymin,xmax,ymax
     ```
2. **六大高频非标 CAD 陷阱消歧法则**：
   - **外挑空调板 vs 真门窗**：外圈无填充 `240~280mm` 双线常为悬挑梁板/百叶，内圈 `80~120mm` 多线才是真推拉门/转角窗，勿误建实墙封死采光；
   - **L/U 转角窗与飘窗地台**：多段转角/弧形窗墙中心线端点误差须 `< 1mm` 且同厚同高；U 型飘窗内沿封闭单线建为高 `450mm` 的 `symbol: "sill"` 石材地台；
   - **非闭合折线（`open_line`）**：借墙画出的单根台面/淋浴折线须结合邻墙闭合成完整 L/U 地柜（同 `*_counter` `group_id`）或淋浴屏；
   - **斜墙找平楔形区**：水平基准线与斜墙围成的直角三角/梯形必填精确顶点 `Wall.polygon_mm` 或 `SceneItem.polygon_mm`；
   - **厚墙深窗龛与拐角门垛**：内嵌窗帘用 `placement.mode = "in_opening"`；拐角房门核对 `60~100mm` 门垛与开启弧圆心定宿主墙；
   - **顶面剖面、墙身终饰与楼梯**：天花图密集平行线簇=竖向弧顶/拱梁跌级（联动周边吊顶剖面提窗帘盒与风口）；读墙身终饰引线材质标高区间；顺 `UP:N` 箭头推算楼梯真实升阶。
3. **尺寸链、多层物理校验与不确定性打标**：
   - 录入外围主干 `dim_chains`（`center` / `face`）与房间 `expected_area_m2`；多层别墅分层存 `base/<level>/base_shell.json` + `base/building_levels.json`（交叉核验柱网、管井/电梯竖向贯通与踏步层高）；
   - 推断承重墙标 `bearing_source: "inferred"`，存疑洞口标 `unsure: true`，矛盾项记入 `BaseShell.uncertainties`。
4. **1:1 叠图对账门禁**：
   ```bash
   hd overlay <raw.dwg|dxf> --sheet <id> --base base/base_shell.json -o base/overlay/
   ```
   - **优先读取 `base/overlay/_qa_overlay*.jpg` 拼图**（辅以 `unmodeled_diff.png`）逐区核查漏墙、错位与符号退化。

## 4. 交付目标与验收标准

- 落盘 `base/base_shell.json`，运行 `hd solve-check` 尺寸链与标称面积对账闭合；
- `hd overlay` 达成 `wall_hatch_recall >= 0.98`，且 `_qa_overlay*.jpg` 四象限核验承重墙、隔墙与门窗洞口零偏移。
