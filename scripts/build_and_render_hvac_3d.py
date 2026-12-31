"""Build a brand-new 3D bare-ceiling HVAC + Structural Beams + Underfloor Heating composite `.blend`
model and render a 16-view X-ray disclosure preview suite.

Dual-mode execution:
1. Host Python CLI (`.venv/bin/python scripts/build_and_render_hvac_3d.py <state.json> --plan <hvac_plan.json> -o <out_dir>`):
   - Solves architectural scene, computes 3D beam/pipe/over-beam-flat-adapter/UFH geometry payload,
     invokes `build_floor_via_blender` for a clean base shell if needed, then launches headless Blender.
2. Inside Headless Blender (`blender -b _base_arch_shell.blend -P scripts/build_and_render_hvac_3d.py -- --blender-job <payload.json>`):
   - Strips pre-baked decorative gypsum ceilings (`Ceiling_*`) to expose the true `+2800mm` bare concrete soffit,
   - Builds 5 semantic `HVAC_01..05` 3D collections, saves `hvac_3d_composite.blend`, and renders all 16 preview views.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import subprocess
import sys
from pathlib import Path


# ---------------------------------------------------------------------------
# Host-side 3D Geometry Payload Preparation (runs in .venv Python with Shapely)
# ---------------------------------------------------------------------------

def _hex_to_rgb(hex_col: str) -> list[float]:
    h = hex_col.lstrip("#")
    if len(h) != 6:
        return [0.85, 0.35, 0.15]
    # Convert sRGB hex -> linear-ish RGB for Blender Principled/Diffuse shaders
    vals = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    return [round(v ** 2.1, 4) for v in vals]


def _seg_box_interval(
    ax: float, ay: float, bx: float, by: float, rx0: float, ry0: float, rx1: float, ry1: float,
) -> tuple[float, float] | None:
    """Liang-Barsky 2D segment-AABB intersection returning (dist_enter_mm, dist_exit_mm) along A->B."""
    dx, dy = bx - ax, by - ay
    seg_len = math.hypot(dx, dy)
    if seg_len < 1.0:
        return None
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - rx0), (dx, rx1 - ax), (-dy, ay - ry0), (dy, ry1 - ay)):
        if abs(p) < 1e-9:
            if q < 0.0:
                return None
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return None
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return None
                if r < t1:
                    t1 = r
    if t1 <= t0 + 1e-6:
        return None
    return (t0 * seg_len, t1 * seg_len)


def _offset_2d_polyline_rack(pts: list[tuple[float, float]], lat_off_mm: float) -> list[tuple[float, float]]:
    """Apply a gentle lateral rack offset to interior trunk vertices (tapering to 0 at final terminal)."""
    if abs(lat_off_mm) < 1.0 or len(pts) < 3:
        return list(pts)
    n = len(pts)
    out: list[tuple[float, float]] = []
    for i, (px, py) in enumerate(pts):
        if i >= n - 2:
            # Final room leg & diffuser terminal stay on exact design coordinates
            out.append((px, py))
            continue
        p_prev = pts[max(0, i - 1)]
        p_next = pts[min(n - 1, i + 1)]
        tx, ty = p_next[0] - p_prev[0], p_next[1] - p_prev[1]
        tl = math.hypot(tx, ty)
        if tl < 1.0:
            out.append((px, py))
            continue
        nx, ny = -ty / tl, tx / tl
        taper = 0.45 if i == 0 else (0.55 if i == n - 3 else 1.0)
        out.append((round(px + nx * lat_off_mm * taper, 1), round(py + ny * lat_off_mm * taper, 1)))
    return out


def _plan_16_preview_views(
    scene, out_dir: Path, ceil_h_m: float,
) -> list[dict[str, object]]:
    """Plan 4 whole-house birdseye/cross-section views + 12 room cutaway/upward views."""
    oxs = [float(p[0]) / 1000.0 for p in scene.base_shell.outer_boundary]
    oys = [float(p[1]) / 1000.0 for p in scene.base_shell.outer_boundary]
    ox0, ox1, oy0, oy1 = min(oxs), max(oxs), min(oys), max(oys)
    ocx, ocy = (ox0 + ox1) / 2.0, (oy0 + oy1) / 2.0

    def _p(slug: str) -> str:
        return str((out_dir / f"{slug}.png").resolve())

    return [
        # --- Group 1: Whole-House Overview & Cross-Sections (4 shots) ---
        {
            "slug": "00_birdseye_full_composite",
            "group": "overview",
            "space": "全屋总览",
            "kind": "birdseye",
            "show_roof_slab": False,
            "label": "全屋裸顶承重梁 + 中央空调/新风 + 一管到底水地暖 3D 复合总览",
            "note": "去顶斜俯瞰：同屏展示 4 道承重主梁、1拖5风管内机(+2480金色边吊包络框)、章鱼PE新风与过梁扁管、壁挂炉/8路分集水器及 8 回路低弯折地暖",
            "eye_m": [round(ocx + 1.8, 3), round(oy0 - 8.6, 3), 21.8],
            "target_m": [round(ocx + 0.15, 3), round(ocy + 0.35, 3), 0.9],
            "lens_mm": 35.0,
            "res_x": 2400,
            "res_y": 1520,
            "samples": 26,
            "out_png": _p("00_birdseye_full_composite"),
        },
        {
            "slug": "01_birdseye_west_east_spine",
            "group": "overview",
            "space": "西东机电主干",
            "kind": "birdseye",
            "show_roof_slab": False,
            "label": "西东向机电主动脉俯瞰（外机/新风机 → 穿B1/B2梁 → 餐廊B3/B4双梁枢纽）",
            "note": "聚焦设备间→家政→厨房→餐厅→中央走廊：看清冷媒干管穿梁中性轴孔、新风多路扁管贴梁底绕行与地面分集水器出管解耦关系",
            "eye_m": [14.8, 2.2, 13.4],
            "target_m": [14.9, 10.7, 1.15],
            "lens_mm": 34.0,
            "res_x": 2100,
            "res_y": 1320,
            "samples": 24,
            "out_png": _p("01_birdseye_west_east_spine"),
        },
        {
            "slug": "02_cross_west_to_east_beams",
            "group": "overview",
            "space": "东西贯通大剖面",
            "kind": "cross",
            "show_roof_slab": True,
            "label": "东西向贯通横剖面（南看北 · 厨房B2→餐厅→走廊B3/B4双主梁→客厅层高对比）",
            "note": "保留 +2800mm 原始顶板真剖切：直观对比走廊梁下过管最低点(+2353mm)与餐厅/客厅中央无梁无管高挑原顶(+2800mm)",
            "eye_m": [19.4, -9.0, 1.48],
            "target_m": [19.4, 12.0, 1.48],
            "lens_mm": 54.0,
            "clip_start": 19.22,
            "clip_end": 32.0,
            "res_x": 2200,
            "res_y": 980,
            "samples": 24,
            "out_png": _p("02_cross_west_to_east_beams"),
        },
        {
            "slug": "03_cross_corridor_north_south",
            "group": "overview",
            "space": "南北贯通大剖面",
            "kind": "cross",
            "show_roof_slab": True,
            "label": "南北向贯通大剖面（西看东 · 同屏剖开主卧+大客厅+东南次卧三区顶地层高）",
            "note": "沿 X=21.05m 向东剖视：左为主卧门头 FCU_3 与床底地暖，中为大客厅 +2800 高挑裸顶与双沙发地暖，右为东南榻榻米书房",
            "eye_m": [1.0, 12.65, 1.48],
            "target_m": [23.5, 12.65, 1.48],
            "lens_mm": 56.0,
            "clip_start": 20.05,
            "clip_end": 32.0,
            "res_x": 2200,
            "res_y": 980,
            "samples": 24,
            "out_png": _p("03_cross_corridor_north_south"),
        },

        # --- Group 2: Per-Space Dual Views (Cutaway + In-Room Upward Composite) ---
        # 1) Central Corridor & B3/B4 Twin Beams Hub
        {
            "slug": "04_corridor_hub_cutaway",
            "group": "room",
            "space": "中央走廊与 B3/B4 双梁枢纽",
            "kind": "room_cutaway",
            "show_roof_slab": False,
            "room_bbox_xy": [16.8, 9.6, 21.4, 16.0],
            "peel_walls_below_y": 10.12,
            "peel_walls_below_x": 17.05,
            "label": "中央走廊双主梁枢纽 · 盒中盒 45° 剖视",
            "note": "B3/B4 双承重梁同框：上部红管穿梁中性轴 Ø75 钢套管(Z+2605)，下部 5 组银灰镀锌扁管(120×35)贴梁底绕行(Z+2370)，地面 UFH-L7 直通",
            "eye_m": [16.35, 7.35, 3.85],
            "target_m": [19.25, 12.15, 1.65],
            "lens_mm": 28.0,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("04_corridor_hub_cutaway"),
        },
        {
            "slug": "05_corridor_hub_upward",
            "group": "room",
            "space": "中央走廊与 B3/B4 双梁枢纽",
            "kind": "inroom_upward",
            "show_roof_slab": True,
            "room_bbox_xy": [15.5, 9.8, 24.0, 16.8],
            "peel_walls_below_y": 10.12,
            "label": "中央走廊双主梁枢纽 · 室内实景微仰视（吊顶标高推导基准视角）",
            "note": "站在走廊南口仰视：左右 B3/B4 主梁夹持过道，5 道镀锌扁管紧贴梁底齐平排布，直接锁定过道平顶只需下吊至 +2340mm（完成净高 2265mm）",
            "eye_m": [19.10, 10.04, 1.18],
            "target_m": [19.10, 13.95, 2.08],
            "lens_mm": 19.5,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("05_corridor_hub_upward"),
        },

        # 2) Living Room
        {
            "slug": "06_living_cutaway",
            "group": "room",
            "space": "客厅（单侧边吊保大平顶）",
            "kind": "room_cutaway",
            "show_roof_slab": False,
            "room_bbox_xy": [19.90, 9.38, 27.70, 14.55],
            "peel_walls_below_y": 9.95,
            "peel_walls_above_x": 26.85,
            "label": "大客厅 · 盒中盒 45° 顶地机电全景剖视",
            "note": "西侧 FCU_1(2.5P) 紧贴 B4 梁收拢于 680mm 宽 +2480 金色边吊包络框内；北侧避让通顶满墙书柜；地面 UFH-L3/L4 顺长轴穿过幽灵沙发与茶席",
            "eye_m": [28.2, 5.9, 6.1],
            "target_m": [23.3, 11.9, 1.25],
            "lens_mm": 29.0,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("06_living_cutaway"),
        },
        {
            "slug": "07_living_inroom_upward",
            "group": "room",
            "space": "客厅（单侧边吊保大平顶）",
            "kind": "inroom_upward",
            "show_roof_slab": True,
            "room_bbox_xy": [18.0, 9.38, 27.7, 14.6],
            "peel_walls_above_x": 26.35,
            "label": "大客厅 · 东窗回望西侧单边风管机与 +2800mm 裸顶仰视",
            "note": "人眼微仰视：整个客厅核心活动区顶面零横梁、零横穿风管，后期可 100% 保留 +2725mm 最大净高（仅西侧走廊口做 680mm 单边吊顶藏 FCU_1）",
            "eye_m": [26.25, 11.35, 1.24],
            "target_m": [20.55, 12.15, 1.88],
            "lens_mm": 19.5,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("07_living_inroom_upward"),
        },

        # 3) Dining Room & West Pantry UFH Manifold
        {
            "slug": "08_dining_cutaway",
            "group": "room",
            "space": "餐厅与西厨 8 路分集水器枢纽",
            "kind": "room_cutaway",
            "show_roof_slab": False,
            "room_bbox_xy": [13.8, 9.6, 18.6, 14.6],
            "peel_walls_below_x": 14.32,
            "peel_walls_below_y": 10.08,
            "label": "餐厅与西厨餐边柜分集水器 · 盒中盒 45° 剖视",
            "note": "北侧 FCU_2(1.8P) 居餐边矮柜上方朝南侧送风(避餐桌直吹)；南侧西厨东首无底板仓内置 8 路黄铜分集水器，UFH-L2 直列穿过幽灵餐桌椅下方",
            "eye_m": [11.6, 7.6, 4.65],
            "target_m": [16.3, 12.0, 1.25],
            "lens_mm": 29.0,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("08_dining_cutaway"),
        },
        {
            "slug": "09_dining_inroom_upward",
            "group": "room",
            "space": "餐厅与西厨 8 路分集水器枢纽",
            "kind": "inroom_upward",
            "show_roof_slab": True,
            "room_bbox_xy": [13.8, 9.6, 20.5, 14.6],
            "peel_walls_below_x": 14.30,
            "label": "餐厅 · 室内微仰视（北侧局部边吊包络框 + 东侧 B3 主梁穿/过梁同框）",
            "note": "左上方为 FCU_2 +2480 局部边吊框，餐桌正上方保留 +2800 裸顶；右侧 B3 主梁清晰展示红管穿梁中孔与绿/紫新风扁管贴梁底绕行",
            "eye_m": [14.55, 10.55, 1.22],
            "target_m": [17.35, 13.20, 1.86],
            "lens_mm": 19.5,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("09_dining_inroom_upward"),
        },

        # 4) Gear / Pet / Laundry ERV Host & Kitchen Boiler + UFH-L1
        {
            "slug": "10_utility_kitchen_cutaway",
            "group": "room",
            "space": "设备间·家政新风机房·厨房壁挂炉与独立地暖",
            "kind": "room_cutaway",
            "show_roof_slab": False,
            "room_bbox_xy": [6.4, 7.0, 15.6, 11.2],
            "peel_walls_below_y": 7.60,
            "label": "设备外机 → 家政新风双分风箱 → 厨房壁挂炉与 UFH-L1 · 联排盒中盒剖视",
            "note": "左起 6P 空调外机、350m³/h 全热新风机+送/回双分风箱，经 B1 连梁多通道镀锌过梁扁管进入厨房；厨房北墙挂 28kW 壁挂炉，中央操作区独立铺设 UFH-L1(严避U型橱柜底)",
            "eye_m": [11.2, 2.5, 6.2],
            "target_m": [11.1, 9.2, 1.2],
            "lens_mm": 30.0,
            "res_x": 1760,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("10_utility_kitchen_cutaway"),
        },
        {
            "slug": "11_kitchen_erv_upward",
            "group": "room",
            "space": "设备间·家政新风机房·厨房壁挂炉与独立地暖",
            "kind": "inroom_upward",
            "show_roof_slab": True,
            "room_bbox_xy": [7.5, 7.1, 15.3, 11.2],
            "label": "厨房向西微仰视 · B1 连梁双排镀锌过梁扁管、穿梁铜管与家政新风机同框",
            "note": "站在厨房中央过道仰视家政门洞：顶面 B1 承重梁底紧贴紫/绿双组银色多孔镀锌过梁扁管桥，右侧红管穿梁中性轴钢套管，与地面 UFH-L1 完全解耦",
            "eye_m": [12.77, 9.45, 1.28],
            "target_m": [10.85, 8.50, 2.05],
            "lens_mm": 19.5,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("11_kitchen_erv_upward"),
        },

        # 5) Master Suite + Walk-in Closet
        {
            "slug": "12_master_suite_cutaway",
            "group": "room",
            "space": "主卧套间与步入式衣帽间",
            "kind": "room_cutaway",
            "show_roof_slab": False,
            "room_bbox_xy": [20.1, 14.52, 27.0, 19.4],
            "peel_walls_below_y": 14.92,
            "peel_walls_above_x": 26.55,
            "label": "主卧 + 步入衣帽间 · 盒中盒 45° 剖视（门头藏机 + 床底全满铺地暖）",
            "note": "FCU_3(1.5P) 吊装于进门过道顶朝床尾平行送风(零吹头、零挡通顶衣柜门)；新风东窗双送→衣帽间排风微正压防潮；UFH-L8 连续直列满铺双人床底(仅避固定大衣柜)",
            "eye_m": [28.2, 11.5, 5.4],
            "target_m": [23.3, 16.8, 1.2],
            "lens_mm": 29.0,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("12_master_suite_cutaway"),
        },
        {
            "slug": "13_master_inroom_upward",
            "group": "room",
            "space": "主卧套间与步入式衣帽间",
            "kind": "inroom_upward",
            "show_roof_slab": True,
            "room_bbox_xy": [20.1, 14.52, 27.0, 19.4],
            "peel_walls_above_x": 26.45,
            "peel_walls_above_y": 18.72,
            "label": "主卧 · 窗角回望门头风管机边吊与幽灵大床底满铺地暖",
            "note": "睡眠区大床正上方保留 +2800 裸顶零压抑；门头局部 +2480 边吊包络 FCU_3 且与右侧通顶衣柜严丝错开；透过半透明床体清晰可见 UFH-L8 蓝色直列盘管",
            "eye_m": [26.05, 18.25, 1.24],
            "target_m": [21.65, 15.35, 1.72],
            "lens_mm": 19.5,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("13_master_inroom_upward"),
        },

        # 6) NW Secondary Bedroom vs SE Tatami Study Bedroom
        {
            "slug": "14_bed_nw_cutaway",
            "group": "room",
            "space": "西北次卧 vs 东南榻榻米次卧对比",
            "kind": "room_cutaway",
            "show_roof_slab": False,
            "room_bbox_xy": [10.8, 14.52, 18.25, 17.95],
            "peel_walls_below_y": 14.82,
            "peel_walls_below_x": 11.75,
            "label": "西北次卧 · 盒中盒剖视（门头藏机 + 5.1m 对角新风 + 床底直列满铺地暖）",
            "note": "FCU_4(1.2P) 藏于东侧进门过道顶；新风飘窗远端送风、门边回风(相距 5.1m 零短路)；UFH-L6 紫色直列盘管完整穿过幽灵次卧床底，仅避开衣柜与西飘窗坐榻",
            "eye_m": [11.6, 10.7, 5.5],
            "target_m": [14.7, 16.1, 1.15],
            "lens_mm": 29.0,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("14_bed_nw_cutaway"),
        },
        {
            "slug": "15_bed_se_tatami_cutaway",
            "group": "room",
            "space": "西北次卧 vs 东南榻榻米次卧对比",
            "kind": "room_cutaway",
            "show_roof_slab": False,
            "room_bbox_xy": [20.0, 6.0, 26.0, 9.32],
            "peel_walls_below_y": 6.45,
            "peel_walls_above_x": 25.45,
            "label": "东南榻榻米书房卧 · 盒中盒剖视（实心落地榻榻米严禁铺地暖对比验证）",
            "note": "与主卧/西北卧架空床不同，东南卧东侧为封闭落地榻榻米箱体+衣柜，UFH-L5 品红盘管严格仅敷设于中央书桌与走道净区，杜绝板材烘烤变形与闷热积聚",
            "eye_m": [25.3, 2.7, 5.2],
            "target_m": [22.9, 7.7, 1.10],
            "lens_mm": 29.0,
            "res_x": 1680,
            "res_y": 1080,
            "samples": 22,
            "out_png": _p("15_bed_se_tatami_cutaway"),
        },
    ]


def _prepare_3d_payload(state_path: Path, plan_path: Path, out_dir: Path) -> dict[str, object]:
    """Compute exact 3D mesh specifications for Blender using Shapely + deterministic 2D HVAC/UFH generators."""
    from shapely.geometry import Polygon
    from shapely.ops import triangulate

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from check_and_render_hvac_2d import _chamfer_polyline, _generate_zone_continuous_pipe, _is_fixed_grounded_blocker
    from forma.spatial.solver import load_scene, solve_scene

    scene = solve_scene(load_scene(state_path))
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    ceil_h = float(scene.base_shell.ceiling_height_mm)

    # 1. Concave-safe triangulation of outer_boundary for Hvac_BareSlab (Z = +2.803 .. +2.865m)
    outer_poly = Polygon(scene.base_shell.outer_boundary)
    slab_tris_m: list[list[list[float]]] = []
    for tri in triangulate(outer_poly):
        # Note: shapely.ops.triangulate builds Delaunay over vertices; split/clip by outer_poly for exact concave boundary
        clipped = tri.intersection(outer_poly)
        geoms = [clipped] if clipped.geom_type == "Polygon" else list(getattr(clipped, "geoms", []))
        for g in geoms:
            if g.geom_type != "Polygon" or g.area < 100.0:
                continue
            coords = list(g.exterior.coords)[:-1]
            if len(coords) == 3:
                slab_tris_m.append([[round(x / 1000.0, 4), round(y / 1000.0, 4)] for x, y in coords])
            elif len(coords) > 3:
                p0 = coords[0]
                for k in range(1, len(coords) - 1):
                    slab_tris_m.append([
                        [round(p0[0] / 1000.0, 4), round(p0[1] / 1000.0, 4)],
                        [round(coords[k][0] / 1000.0, 4), round(coords[k][1] / 1000.0, 4)],
                        [round(coords[k + 1][0] / 1000.0, 4), round(coords[k + 1][1] / 1000.0, 4)],
                    ])

    # 2. Item ID classification: fixed cabinets/wardrobes/tatami/appliances vs movable beds/sofas/tables/chairs
    grounded_ids = set(plan.get("underfloor_heating", {}).get("grounded_furniture_ids", []))
    fixed_item_ids: list[str] = []
    movable_item_ids: list[str] = []
    toilet_centers_mm: list[list[float]] = []
    for it in scene.items:
        if it.computed_transform is None:
            continue
        if it.category == "sanitary" and ("马桶" in it.name or "toilet" in it.name.lower()):
            toilet_centers_mm.append([float(it.computed_transform.x_mm), float(it.computed_transform.y_mm)])
        if _is_fixed_grounded_blocker(it, grounded_ids) or it.category in {"wardrobe", "cabinet", "appliance", "sanitary"}:
            fixed_item_ids.append(it.id)
        else:
            movable_item_ids.append(it.id)

    # 3. Structural load-bearing beams (with +4mm anti-coplanar offset relative to 240mm walls)
    beams_3d: list[dict[str, object]] = []
    for bm in plan.get("structural_beams", []):
        cx, cy = float(bm["center"][0]), float(bm["center"][1])
        w, d = float(bm["width_mm"]), float(bm["depth_mm"])
        sz_bot = float(bm["soffit_z_mm"])
        sz_top = ceil_h - 1.0
        beams_3d.append({
            "id": bm["id"],
            "label": bm["label"],
            "center_mm": [cx, cy, (sz_bot + sz_top) * 0.5],
            "size_mm": [w + 4.0, d + 4.0, sz_top - sz_bot],
            "bbox_xy": [cx - w * 0.5, cy - d * 0.5, cx + w * 0.5, cy + d * 0.5],
            "soffit_z_mm": sz_bot,
            "raw_w_mm": w,
            "raw_d_mm": d,
        })

    # 4. Build 3D ceiling pipe runs, neutral-axis beam core sleeves, and galvanized over-beam flat bridges
    pipes_3d: list[dict[str, object]] = []
    core_sleeves_3d: list[dict[str, object]] = []
    raw_flat_adapters: list[dict[str, object]] = []
    diffusers_3d: list[dict[str, object]] = []

    sup_runs = [r for r in plan.get("pipe_and_duct_runs", []) if r["system"] == "fresh_supply"]
    ret_runs = [r for r in plan.get("pipe_and_duct_runs", []) if r["system"] == "fresh_return"]
    sup_idx_map = {r["id"]: idx for idx, r in enumerate(sup_runs)}
    ret_idx_map = {r["id"]: idx for idx, r in enumerate(ret_runs)}
    sup_lat_slots = [-66.0, -22.0, 22.0, 66.0, -44.0, 0.0, 44.0]
    sup_z_slots = [0.0, 0.0, 0.0, 0.0, 56.0, 56.0, 56.0]
    ret_lat_slots = [-54.0, -18.0, 18.0, 54.0, 0.0]
    ret_z_slots = [0.0, 0.0, 0.0, 0.0, 58.0]

    odu = plan["outdoor_unit"]
    for run in plan.get("pipe_and_duct_runs", []):
        rid, sys_k = str(run["id"]), str(run["system"])
        rad_mm = float(run["diameter_mm"]) * 0.5

        if sys_k == "refrigerant":
            z_c = 2605.0
            pts_3d: list[list[float]] = []
            raw_xy = [[float(p[0]), float(p[1])] for p in run["pts_mm"]]
            if rid == "ref_main_trunk":
                # Add vertical riser emerging from ODU_1 top valve port up to Z=2605mm
                pts_3d.append([raw_xy[0][0], raw_xy[0][1], 1380.0])
            for px, py in raw_xy:
                pts_3d.append([px, py, z_c])
            pipes_3d.append({"id": rid, "system": sys_k, "radius_mm": rad_mm * 0.62, "fillet_mm": 75.0, "pts_3d_mm": pts_3d})

            # Record neutral-axis core sleeve rings wherever refrigerant pierces a beam
            for (ax, ay), (bx, by) in zip(raw_xy, raw_xy[1:]):
                for bm in beams_3d:
                    rx0, ry0, rx1, ry1 = bm["bbox_xy"]  # type: ignore[misc]
                    hit = _seg_box_interval(ax, ay, bx, by, rx0, ry0, rx1, ry1)
                    if hit is not None:
                        L = math.hypot(bx - ax, by - ay)
                        tm = 0.5 * (hit[0] + hit[1]) / L
                        axis = "X" if abs(bx - ax) >= abs(by - ay) else "Y"
                        core_sleeves_3d.append({
                            "center_mm": [round(ax + (bx - ax) * tm, 1), round(ay + (by - ay) * tm, 1), z_c],
                            "axis": axis,
                            "span_mm": float(bm["raw_w_mm"] if axis == "X" else bm["raw_d_mm"]) + 20.0,
                            "hole_dia_mm": float(run.get("hole_dia_mm", 75.0)),
                        })

        elif sys_k == "condensate":
            raw_xy = [[float(p[0]), float(p[1])] for p in run["pts_mm"]]
            z_start = 2530.0 if run.get("beam_pass") == "neutral_hole" else 2512.0
            pts_3d = [[raw_xy[0][0], raw_xy[0][1], z_start]]
            cum_m = 0.0
            for (ax, ay), (bx, by) in zip(raw_xy, raw_xy[1:]):
                seg_len = math.hypot(bx - ax, by - ay)
                if run.get("beam_pass") == "neutral_hole":
                    for bm in beams_3d:
                        rx0, ry0, rx1, ry1 = bm["bbox_xy"]  # type: ignore[misc]
                        hit = _seg_box_interval(ax, ay, bx, by, rx0, ry0, rx1, ry1)
                        if hit is not None:
                            tm = 0.5 * (hit[0] + hit[1]) / seg_len
                            z_hit = max(2435.0, z_start - (cum_m + (hit[0] + hit[1]) * 0.5 / 1000.0) * 12.0)
                            axis = "X" if abs(bx - ax) >= abs(by - ay) else "Y"
                            core_sleeves_3d.append({
                                "center_mm": [round(ax + (bx - ax) * tm, 1), round(ay + (by - ay) * tm, 1), round(z_hit, 1)],
                                "axis": axis,
                                "span_mm": float(bm["raw_w_mm"] if axis == "X" else bm["raw_d_mm"]) + 20.0,
                                "hole_dia_mm": float(run.get("hole_dia_mm", 50.0)),
                            })
                cum_m += seg_len / 1000.0
                pts_3d.append([bx, by, round(max(2425.0, z_start - cum_m * 12.5), 1)])
            # Add vertical drop + air-break elbow into plumbing standpipe
            lx, ly, lz = pts_3d[-1]
            pts_3d.append([lx, ly, lz - 190.0])
            pipes_3d.append({"id": rid, "system": sys_k, "radius_mm": rad_mm * 0.58, "fillet_mm": 55.0, "pts_3d_mm": pts_3d})

        elif sys_k in {"fresh_supply", "fresh_return"}:
            if sys_k == "fresh_supply":
                slot = sup_idx_map[rid]
                lat_off, z_off = sup_lat_slots[slot % len(sup_lat_slots)], sup_z_slots[slot % len(sup_z_slots)]
            else:
                slot = ret_idx_map[rid]
                lat_off, z_off = ret_lat_slots[slot % len(ret_lat_slots)], ret_z_slots[slot % len(ret_z_slots)]

            chamfered = _chamfer_polyline(run["pts_mm"], 180.0)
            racked_xy = _offset_2d_polyline_rack(chamfered, lat_off)
            z_norm = 2575.0 + z_off
            fw, fh = (float(run.get("flat_size_mm", [120.0, 35.0])[0]), float(run.get("flat_size_mm", [120.0, 35.0])[1]))

            # Split polyline wherever a segment crosses a beam so the round PE tube dips into the flat over-beam adapter
            cur_seg_pts: list[list[float]] = [[racked_xy[0][0], racked_xy[0][1], z_norm]]
            sub_idx = 0
            for (ax, ay), (bx, by) in zip(racked_xy, racked_xy[1:]):
                seg_len = math.hypot(bx - ax, by - ay)
                if seg_len < 5.0:
                    continue
                ux, uy = (bx - ax) / seg_len, (by - ay) / seg_len
                hits: list[tuple[float, float, dict[str, object]]] = []
                for bm in beams_3d:
                    rx0, ry0, rx1, ry1 = bm["bbox_xy"]  # type: ignore[misc]
                    iv = _seg_box_interval(ax, ay, bx, by, rx0 - 8.0, ry0 - 8.0, rx1 + 8.0, ry1 + 8.0)
                    if iv is not None:
                        hits.append((iv[0], iv[1], bm))
                hits.sort(key=lambda h: h[0])

                if not hits or run.get("beam_pass") != "over_beam_flat":
                    cur_seg_pts.append([bx, by, z_norm])
                    continue

                cursor = 0.0
                for s_in, s_out, bm in hits:
                    z_flat = float(bm["soffit_z_mm"]) - 12.0 - fh * 0.5
                    pad_f, ramp = 85.0, 175.0
                    d_flat0 = max(cursor + 20.0, s_in - pad_f)
                    d_ramp0 = max(cursor, d_flat0 - ramp)
                    d_flat1 = min(seg_len - 20.0, s_out + pad_f)
                    d_ramp1 = min(seg_len, d_flat1 + ramp)

                    if d_ramp0 > cursor + 12.0:
                        cur_seg_pts.append([round(ax + ux * d_ramp0, 1), round(ay + uy * d_ramp0, 1), z_norm])
                    cur_seg_pts.append([round(ax + ux * d_flat0, 1), round(ay + uy * d_flat0, 1), z_flat])
                    if len(cur_seg_pts) >= 2:
                        pipes_3d.append({
                            "id": f"{rid}_s{sub_idx}", "system": sys_k,
                            "radius_mm": rad_mm * 0.52, "fillet_mm": 65.0, "pts_3d_mm": cur_seg_pts,
                        })
                        sub_idx += 1

                    # Record galvanized flat over-beam adapter segment
                    mcx = ax + ux * (d_flat0 + d_flat1) * 0.5
                    mcy = ay + uy * (d_flat0 + d_flat1) * 0.5
                    raw_flat_adapters.append({
                        "beam_id": str(bm["id"]),
                        "center_mm": [round(mcx, 1), round(mcy, 1), round(z_flat, 1)],
                        "len_mm": round(max(240.0, d_flat1 - d_flat0), 1),
                        "width_mm": fw,
                        "height_mm": fh,
                        "rot_deg": round(math.degrees(math.atan2(uy, ux)), 2),
                        "ux": ux,
                        "uy": uy,
                    })

                    cur_seg_pts = [[round(ax + ux * d_flat1, 1), round(ay + uy * d_flat1, 1), z_flat]]
                    if d_ramp1 > d_flat1 + 12.0:
                        cur_seg_pts.append([round(ax + ux * d_ramp1, 1), round(ay + uy * d_ramp1, 1), z_norm])
                    cursor = d_ramp1

                if seg_len > cursor + 12.0:
                    cur_seg_pts.append([bx, by, z_norm])

            if run.get("terminal_mm"):
                tx, ty = float(run["terminal_mm"][0]), float(run["terminal_mm"][1])
                cur_seg_pts[-1] = [tx, ty, z_norm]
                cur_seg_pts.append([tx, ty, 2492.0])
                diffusers_3d.append({"id": f"diff_{rid}", "system": sys_k, "center_mm": [tx, ty, 2486.0]})

            if len(cur_seg_pts) >= 2:
                pipes_3d.append({
                    "id": f"{rid}_s{sub_idx}", "system": sys_k,
                    "radius_mm": rad_mm * 0.52, "fillet_mm": 65.0, "pts_3d_mm": cur_seg_pts,
                })

    # Merge closely-packed parallel over-beam flat adapters on the same beam (e.g., B1 & B2 multi-pipe rack)
    merged_flat_adapters: list[dict[str, object]] = []
    used = [False] * len(raw_flat_adapters)
    for i, a in enumerate(raw_flat_adapters):
        if used[i]:
            continue
        cluster = [a]
        used[i] = True
        ux, uy = float(a["ux"]), float(a["uy"])
        nx, ny = -uy, ux
        for j in range(i + 1, len(raw_flat_adapters)):
            b = raw_flat_adapters[j]
            if used[j] or b["beam_id"] != a["beam_id"]:
                continue
            dist = math.hypot(a["center_mm"][0] - b["center_mm"][0], a["center_mm"][1] - b["center_mm"][1])  # type: ignore[index]
            if dist <= 135.0 and abs(float(a["rot_deg"]) - float(b["rot_deg"])) <= 12.0:
                cluster.append(b)
                used[j] = True
        if len(cluster) == 1:
            merged_flat_adapters.append(a)
        else:
            projs_n = [c["center_mm"][0] * nx + c["center_mm"][1] * ny for c in cluster]  # type: ignore[index]
            projs_u = [c["center_mm"][0] * ux + c["center_mm"][1] * uy for c in cluster]  # type: ignore[index]
            mid_n = 0.5 * (min(projs_n) + max(projs_n))
            mid_u = 0.5 * (min(projs_u) + max(projs_u))
            span_w = (max(projs_n) - min(projs_n)) + max(float(c["width_mm"]) for c in cluster)
            merged_flat_adapters.append({
                "beam_id": a["beam_id"],
                "center_mm": [round(ux * mid_u + nx * mid_n, 1), round(uy * mid_u + ny * mid_n, 1), a["center_mm"][2]],  # type: ignore[index]
                "len_mm": max(float(c["len_mm"]) for c in cluster),
                "width_mm": round(min(460.0, span_w), 1),
                "height_mm": max(float(c["height_mm"]) for c in cluster),
                "rot_deg": a["rot_deg"],
                "port_count": len(cluster),
            })

    # OA / EA exterior intake & exhaust ducts for ERV_1 (strictly inside outer_boundary)
    fa = plan["fresh_air_system"]
    pipes_3d.append({
        "id": "erv_oa_intake", "system": "oa_intake", "radius_mm": 62.0, "fillet_mm": 90.0,
        "pts_3d_mm": [[float(p[0]), float(p[1]), 2625.0] for p in fa["oa_intake_pts_mm"]],
    })
    pipes_3d.append({
        "id": "erv_ea_exhaust", "system": "ea_exhaust", "radius_mm": 62.0, "fillet_mm": 90.0,
        "pts_3d_mm": [[float(p[0]), float(p[1]), 2625.0] for p in fa["ea_exhaust_pts_mm"]],
    })
    # Acoustic silencer short trunks between ERV_1 and Supply/Return manifolds
    ex, ey = float(fa["center_mm"][0]), float(fa["center_mm"][1])
    for m_id, m_xy, sys_m in (
        ("erv_to_sup_box", fa["supply_manifold_mm"], "fresh_supply"),
        ("erv_to_ret_box", fa["return_manifold_mm"], "fresh_return"),
    ):
        pipes_3d.append({
            "id": m_id, "system": sys_m, "radius_mm": 66.0, "fillet_mm": 75.0,
            "pts_3d_mm": [[ex + 360.0, ey + (110.0 if sys_m == "fresh_supply" else -110.0), 2610.0], [float(m_xy[0]), float(m_xy[1]), 2610.0]],
        })

    # 5. Hydronic Underfloor Heating 3D Payload
    ufh = plan["underfloor_heating"]
    ufh_loops_3d: list[dict[str, object]] = []
    for zn in ufh.get("zones", []):
        full_pts, _, _, bends = _generate_zone_continuous_pipe(zn)
        ufh_loops_3d.append({
            "loop_id": zn["loop_id"],
            "label": zn["label"],
            "rect_mm": zn["rect_mm"],
            "rgb": _hex_to_rgb(str(zn.get("color", "#EA580C"))),
            "bends": bends,
            "pts_3d_mm": [[float(px), float(py), 20.0] for px, py in full_pts],
        })

    views = _plan_16_preview_views(scene, out_dir, ceil_h / 1000.0)
    return {
        "variant_id": scene.variant.variant_id,
        "ceiling_height_mm": ceil_h,
        "slab_tris_m": slab_tris_m,
        "fixed_item_ids": fixed_item_ids,
        "movable_item_ids": movable_item_ids,
        "toilet_centers_mm": toilet_centers_mm,
        "beams_3d": beams_3d,
        "outdoor_unit": odu,
        "ac_indoor_units": plan["ac_indoor_units"],
        "fresh_air_system": fa,
        "pipes_3d": pipes_3d,
        "core_sleeves_3d": core_sleeves_3d,
        "flat_adapters_3d": merged_flat_adapters,
        "diffusers_3d": diffusers_3d,
        "boiler": ufh["boiler"],
        "manifold": ufh["manifold"],
        "ufh_main_trunk_mm": ufh["main_supply_pts_mm"],
        "ufh_loops_3d": ufh_loops_3d,
        "views": views,
    }


def _write_hvac_3d_gallery_html(out_html: Path, variant_id: str, views: list[dict[str, object]]) -> None:
    """Generate a self-contained dark architectural HTML gallery with color legend and keyboard lightbox."""
    ov_views = [v for v in views if v["group"] == "overview"]
    rm_views = [v for v in views if v["group"] == "room"]

    def _cards(vs: list[dict[str, object]], offset: int) -> str:
        items = []
        for idx, v in enumerate(vs):
            fn = html.escape(Path(str(v["out_png"])).name)
            lbl = html.escape(str(v["label"]))
            note = html.escape(str(v.get("note", "")))
            badge = html.escape(str(v["space"]))
            items.append(
                f'<article class="card" onclick="openLb({offset + idx})">'
                f'<div class="img-wrap"><img src="{fn}" loading="lazy" alt="{lbl}"/><span class="badge">{badge}</span></div>'
                f'<div class="meta"><div class="ttl">{lbl}</div><div class="note">{note}</div></div></article>'
            )
        return "".join(items)

    all_js = json.dumps(
        [{"img": Path(str(v["out_png"])).name, "label": v["label"], "note": v.get("note", "")} for v in views],
        ensure_ascii=False,
    )
    legend = (
        '<div class="leg">'
        '<span><i style="background:#d9a45b"></i>原始承重横梁 B1~B4 (+2400/+2420)</span>'
        '<span><i style="background:#dc2626"></i>VRV 冷媒铜管 (穿梁中性轴 Ø75 钢套管)</span>'
        '<span><i style="background:#0284c7"></i>重力冷凝水管 (i≥1.2% 顺坡入管井)</span>'
        '<span><i style="background:#059669"></i>章鱼 PE 新风送风管 (Ø75)</span>'
        '<span><i style="background:#7c3aed"></i>集中 PE 新风回风管 (Ø75/90)</span>'
        '<span><i style="background:#94a3b8;border:1px solid #e2e8f0"></i>镀锌铁皮过梁扁管 (120×35 贴梁底绕行)</span>'
        '<span><i style="background:#f59e0b"></i>局部 +2480mm 藏机边吊预留包络线框</span>'
        '<span><i style="background:#ea580c"></i>水地暖连续盘管 (床底满铺 / 严避固定柜与榻榻米)</span>'
        '</div>'
    )
    doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>{html.escape(variant_id)} · 3D 裸顶暖通新风·承重梁·水地暖复合预览画册</title>
<style>
body{{margin:0;background:#0f1319;color:#eef2f7;font:14px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}}
header{{position:sticky;top:0;z-index:20;background:rgba(15,19,25,.94);backdrop-filter:blur(12px);border-bottom:1px solid #232a36;padding:16px 28px}}
h1{{margin:0 0 10px;font-size:19px;letter-spacing:.2px}}
.sub{{font-size:12.5px;color:#94a3b8;margin-bottom:10px}}
.leg{{display:flex;flex-wrap:wrap;gap:14px;font-size:12.5px;color:#cbd5e1}}
.leg i{{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-2px}}
main{{max-width:1760px;margin:0 auto;padding:22px 28px 64px}}
h2{{margin:24px 0 14px;font-size:16px;color:#f8fafc;border-left:4px solid #f59e0b;padding-left:10px}}
.grid-ov{{display:grid;grid-template-columns:repeat(auto-fill,minmax(520px,1fr));gap:18px}}
.grid-rm{{display:grid;grid-template-columns:repeat(auto-fill,minmax(460px,1fr));gap:16px}}
.card{{background:#181e27;border:1px solid #283140;border-radius:12px;overflow:hidden;cursor:zoom-in;transition:transform .15s,border-color .15s}}
.card:hover{{transform:translateY(-2px);border-color:#f59e0b}}
.img-wrap{{position:relative;background:#12161d}}
.card img{{width:100%;display:block}}
.badge{{position:absolute;top:10px;left:10px;background:rgba(15,23,42,.85);border:1px solid rgba(248,250,252,.18);color:#fcd34d;font-size:11.5px;font-weight:600;padding:3px 9px;border-radius:999px}}
.meta{{padding:11px 14px}}
.ttl{{font-weight:700;font-size:13.5px;color:#f8fafc;margin-bottom:5px}}
.note{{font-size:12px;color:#94a3b8;line-height:1.48}}
.lb{{position:fixed;inset:0;z-index:99;background:rgba(8,11,16,.94);display:none;flex-direction:column;align-items:center;justify-content:center;padding:20px}}
.lb.open{{display:flex}}
.lb img{{max-width:94vw;max-height:82vh;border-radius:8px;box-shadow:0 18px 50px rgba(0,0,0,.6)}}
.lb-cap{{max-width:1100px;text-align:center;margin-bottom:12px}}
.lb-t{{font-size:15px;font-weight:700;color:#fff}}
.lb-n{{font-size:12.5px;color:#cbd5e1;margin-top:4px}}
</style>
</head>
<body>
<header>
  <h1>世茂湖滨 (project_01 · {html.escape(variant_id)}) — 3D 裸顶结构横梁 × 中央空调/新风 × 水地暖复合沙盘</h1>
  <div class="sub">吊顶深化前置三维验证模型（共 {len(views)} 张全景/大剖面/分室微仰视成片 · 点击任意图片全屏查看，支持键盘 ← / → 切换、Esc 退出）</div>
  {legend}
</header>
<main>
  <h2>一、全屋三维裸顶复合总览与东西/南北贯通大剖面（{len(ov_views)} 视角）</h2>
  <section class="grid-ov">{_cards(ov_views, 0)}</section>
  <h2>二、六大核心空间「盒中盒 45° 剖视 + 室内实景微仰视梁管」成对详图（{len(rm_views)} 视角）</h2>
  <section class="grid-rm">{_cards(rm_views, len(ov_views))}</section>
</main>
<div class="lb" id="lb" onclick="if(event.target===this)closeLb()">
  <div class="lb-cap"><div class="lb-t" id="lbt"></div><div class="lb-n" id="lbn"></div></div>
  <img id="lbi" alt=""/>
</div>
<script>
const V={all_js};let ci=0;
function openLb(i){{ci=(i+V.length)%V.length;document.getElementById("lbi").src=V[ci].img;document.getElementById("lbt").textContent=V[ci].label+" ("+(ci+1)+"/"+V.length+")";document.getElementById("lbn").textContent=V[ci].note;document.getElementById("lb").classList.add("open");}}
function closeLb(){{document.getElementById("lb").classList.remove("open");}}
document.addEventListener("keydown",e=>{{if(!document.getElementById("lb").classList.contains("open"))return;if(e.key==="Escape")closeLb();if(e.key==="ArrowRight")openLb(ci+1);if(e.key==="ArrowLeft")openLb(ci-1);}});
</script>
</body>
</html>
"""
    out_html.write_text(doc, encoding="utf-8")


# ---------------------------------------------------------------------------
# Headless Blender 3D Composite Assembly & Multi-Angle Renderer (`bpy` runtime)
# ---------------------------------------------------------------------------

def _run_inside_blender(payload_path: Path, out_blend_path: Path, only_slugs: set[str] | None = None) -> None:
    import bmesh  # type: ignore[import-not-found]
    import bpy  # type: ignore[import-not-found]
    from mathutils import Euler, Vector  # type: ignore[import-not-found]

    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    scene = bpy.context.scene

    def _ensure_collection(cname: str):
        col = bpy.data.collections.get(cname)
        if col is None:
            col = bpy.data.collections.new(cname)
            scene.collection.children.link(col)
        return col

    c_beams = _ensure_collection("HVAC_01_Structural_Beams")
    c_equip = _ensure_collection("HVAC_02_Equipment_Units")
    c_pipes = _ensure_collection("HVAC_03_Ceiling_Pipes_Ducts")
    c_soffit = _ensure_collection("HVAC_04_Soffit_Envelopes")
    c_ufh = _ensure_collection("HVAC_05_Underfloor_Heating")

    def _mk_solid_mat(name: str, rgb: tuple[float, float, float], rough: float = 0.42, met: float = 0.0, emit: float = 0.0):
        mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
        nt = mat.node_tree
        nt.nodes.clear()
        out_n = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Base Color"].default_value = (rgb[0], rgb[1], rgb[2], 1.0)
        bsdf.inputs["Roughness"].default_value = rough
        if "Metallic" in bsdf.inputs:
            bsdf.inputs["Metallic"].default_value = met
        if emit > 0.0 and "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = (rgb[0], rgb[1], rgb[2], 1.0)
            bsdf.inputs["Emission Strength"].default_value = emit
        nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])
        mat.diffuse_color = (rgb[0], rgb[1], rgb[2], 1.0)
        return mat

    def _mk_ghost_mat(name: str, rgb: tuple[float, float, float], alpha: float):
        mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
        nt = mat.node_tree
        nt.nodes.clear()
        out_n = nt.nodes.new("ShaderNodeOutputMaterial")
        mix_n = nt.nodes.new("ShaderNodeMixShader")
        tr_n = nt.nodes.new("ShaderNodeBsdfTransparent")
        df_n = nt.nodes.new("ShaderNodeBsdfDiffuse")
        df_n.inputs["Color"].default_value = (rgb[0], rgb[1], rgb[2], 1.0)
        mix_n.inputs["Fac"].default_value = alpha
        nt.links.new(tr_n.outputs["BSDF"], mix_n.inputs[1])
        nt.links.new(df_n.outputs["BSDF"], mix_n.inputs[2])
        nt.links.new(mix_n.outputs["Shader"], out_n.inputs["Surface"])
        mat.diffuse_color = (rgb[0], rgb[1], rgb[2], alpha)
        return mat

    # Core architectural + HVAC material library (subtle ambient self-fill eliminates pitch-black cross-section shadows)
    m_wall = _mk_solid_mat("HvacMat_BareWall", (0.84, 0.83, 0.80), rough=0.92, emit=0.22)
    m_floor = _mk_solid_mat("HvacMat_BareFloor", (0.76, 0.75, 0.72), rough=0.94, emit=0.20)
    # Bare roof slab is 100% solid to camera rays but transparent to overhead studio shadow rays (zero dark cave!)
    m_slab = bpy.data.materials.get("HvacMat_BareSlab") or bpy.data.materials.new("HvacMat_BareSlab")
    snt = m_slab.node_tree
    snt.nodes.clear()
    s_out = snt.nodes.new("ShaderNodeOutputMaterial")
    s_mix = snt.nodes.new("ShaderNodeMixShader")
    s_lp = snt.nodes.new("ShaderNodeLightPath")
    s_tr = snt.nodes.new("ShaderNodeBsdfTransparent")
    s_df = snt.nodes.new("ShaderNodeBsdfDiffuse")
    s_df.inputs["Color"].default_value = (0.84, 0.83, 0.80, 1.0)
    snt.links.new(s_lp.outputs["Is Shadow Ray"], s_mix.inputs["Fac"])
    snt.links.new(s_df.outputs["BSDF"], s_mix.inputs[1])
    snt.links.new(s_tr.outputs["BSDF"], s_mix.inputs[2])
    snt.links.new(s_mix.outputs["Shader"], s_out.inputs["Surface"])
    m_slab.diffuse_color = (0.84, 0.83, 0.80, 1.0)
    m_beam = _mk_solid_mat("HvacMat_StructBeam", (0.78, 0.56, 0.27), rough=0.68)
    m_sleeve = _mk_solid_mat("HvacMat_SteelSleeve", (0.14, 0.16, 0.20), rough=0.35, met=0.75)
    m_ghost_cab = _mk_ghost_mat("HvacMat_GhostMillwork", (0.34, 0.50, 0.68), alpha=0.32)
    m_ghost_mov = _mk_ghost_mat("HvacMat_GhostMovable", (0.56, 0.72, 0.88), alpha=0.17)

    m_fcu_body = _mk_solid_mat("HvacMat_FcuBody", (0.15, 0.20, 0.29), rough=0.36, met=0.45)
    m_fcu_supply = _mk_solid_mat("HvacMat_FcuSupply", (0.90, 0.34, 0.04), rough=0.28, met=0.15)
    m_fcu_hatch = _mk_solid_mat("HvacMat_FcuHatch", (0.16, 0.52, 0.78), rough=0.35, met=0.20)
    m_odu_body = _mk_solid_mat("HvacMat_OduBody", (0.78, 0.80, 0.83), rough=0.40, met=0.25)
    m_erv_body = _mk_solid_mat("HvacMat_ErvBody", (0.04, 0.38, 0.28), rough=0.36, met=0.35)
    m_galv_flat = _mk_solid_mat("HvacMat_GalvFlatDuct", (0.72, 0.78, 0.84), rough=0.26, met=0.82)
    m_soffit_wire = _mk_solid_mat("HvacMat_SoffitWire", (0.92, 0.60, 0.05), rough=0.30, met=0.25)

    m_ref = _mk_solid_mat("HvacMat_PipeRef", (0.84, 0.09, 0.09), rough=0.26)
    m_cond = _mk_solid_mat("HvacMat_PipeCond", (0.02, 0.46, 0.82), rough=0.26)
    m_fa_sup = _mk_solid_mat("HvacMat_PipeFaSup", (0.02, 0.56, 0.36), rough=0.28)
    m_fa_ret = _mk_solid_mat("HvacMat_PipeFaRet", (0.44, 0.16, 0.84), rough=0.28)
    m_oa = _mk_solid_mat("HvacMat_PipeOA", (0.05, 0.60, 0.88), rough=0.32)
    m_ea = _mk_solid_mat("HvacMat_PipeEA", (0.36, 0.42, 0.50), rough=0.38)
    m_diff_white = _mk_solid_mat("HvacMat_DiffuserWhite", (0.94, 0.95, 0.96), rough=0.35)

    m_boiler = _mk_solid_mat("HvacMat_Boiler", (0.92, 0.93, 0.95), rough=0.30, met=0.15)
    m_brass = _mk_solid_mat("HvacMat_BrassManifold", (0.82, 0.58, 0.14), rough=0.25, met=0.85)
    m_ufh_trunk = _mk_solid_mat("HvacMat_UfhPrimary", (0.56, 0.08, 0.10), rough=0.30)
    m_ufh_pad = _mk_solid_mat("HvacMat_UfhFoilPad", (0.85, 0.81, 0.72), rough=0.88)

    # 1. Clean out decorative gypsum ceilings, electrical conduits, glass, curtains & rugs from base model
    drop_prefixes = (
        "Ceiling_", "Mep_", "WindowGlass", "FoundationPlinth", "Obs_FullSheer", "Obs_SideDrape",
        "Curtain", "Obs_Rug", "Obs_Skirt", "Obs_BathTile", "Obs_DoorLeaf", "Obs_DrLev",
        "Obs_PartGlass", "Obs_Win", "Glass", "GoboCanopy", "WinPortal", "Portal", "Backdrop",
    )
    to_remove = [
        o for o in list(bpy.data.objects)
        if o.type == "LIGHT"
        or (o.type == "MESH" and (o.name.startswith(drop_prefixes) or o.name.endswith("_Tiles") or o.name == "Floor_Thresholds"))
    ]
    for obj in to_remove:
        bpy.data.objects.remove(obj, do_unlink=True)

    fixed_ids = tuple(payload["fixed_item_ids"])
    movable_ids = tuple(payload["movable_item_ids"])
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        nm = obj.name
        obj.hide_render = obj.hide_viewport = False
        if nm.startswith(("KitBasBot_", "VanBasBot_")):
            obj.scale = (0.96, 0.96, 0.96)
            obj.location.z += 0.002
        if nm.startswith("Wall_"):
            obj.data.materials.clear()
            obj.data.materials.append(m_wall)
        elif nm.startswith("Floor_"):
            obj.data.materials.clear()
            obj.data.materials.append(m_floor)
        elif nm.startswith("Obs_") and not any(k in nm for k in ("Head", "Jamb", "Slide")):
            obj.data.materials.clear()
            obj.data.materials.append(m_wall)
        elif any(mid in nm for mid in movable_ids) and not any(fid in nm for fid in fixed_ids):
            obj.data.materials.clear()
            obj.data.materials.append(m_ghost_mov)
            if hasattr(obj, "visible_shadow"):
                obj.visible_shadow = False
        else:
            obj.data.materials.clear()
            obj.data.materials.append(m_ghost_cab)
            if hasattr(obj, "visible_shadow"):
                obj.visible_shadow = False

    # Geometry helper builders
    def _add_box(name: str, center_mm: list[float], size_mm: list[float], mat, col, rot_z_deg: float = 0.0):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(max(0.002, size_mm[0] / 1000.0), max(0.002, size_mm[1] / 1000.0), max(0.002, size_mm[2] / 1000.0)), verts=bm.verts[:])
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(name, mesh)
        obj.location = (center_mm[0] / 1000.0, center_mm[1] / 1000.0, center_mm[2] / 1000.0)
        if abs(rot_z_deg) > 1e-4:
            obj.rotation_euler = Euler((0.0, 0.0, math.radians(rot_z_deg)), "XYZ")
        obj.data.materials.append(mat)
        col.objects.link(obj)
        return obj

    def _add_cyl(name: str, center_mm: list[float], radius_mm: float, depth_mm: float, mat, col, rot_euler=(0.0, 0.0, 0.0), segs: int = 20):
        bm = bmesh.new()
        bmesh.ops.create_cone(
            bm, cap_ends=True, cap_tris=False, segments=segs,
            radius1=max(0.002, radius_mm / 1000.0), radius2=max(0.002, radius_mm / 1000.0),
            depth=max(0.002, depth_mm / 1000.0),
        )
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(name, mesh)
        obj.location = (center_mm[0] / 1000.0, center_mm[1] / 1000.0, center_mm[2] / 1000.0)
        obj.rotation_euler = Euler(rot_euler, "XYZ")
        obj.data.materials.append(mat)
        col.objects.link(obj)
        return obj

    def _fillet_3d_m(pts_mm: list[list[float]], rad_mm: float) -> list[tuple[float, float, float]]:
        dedup: list[Vector] = []
        for p in pts_mm:
            v = Vector((float(p[0]), float(p[1]), float(p[2])))
            if not dedup or (v - dedup[-1]).length > 4.0:
                dedup.append(v)
        if len(dedup) <= 2 or rad_mm <= 2.0:
            return [(v.x / 1000.0, v.y / 1000.0, v.z / 1000.0) for v in dedup]
        out = [(dedup[0].x / 1000.0, dedup[0].y / 1000.0, dedup[0].z / 1000.0)]
        for i in range(1, len(dedup) - 1):
            p0, p1, p2 = dedup[i - 1], dedup[i], dedup[i + 1]
            vin, vout = p0 - p1, p2 - p1
            lin, lout = vin.length, vout.length
            if lin < 20.0 or lout < 20.0:
                out.append((p1.x / 1000.0, p1.y / 1000.0, p1.z / 1000.0))
                continue
            uin, uout = vin.normalized(), vout.normalized()
            if uin.dot(uout) < -0.985:
                out.append((p1.x / 1000.0, p1.y / 1000.0, p1.z / 1000.0))
                continue
            cut = min(rad_mm, lin * 0.38, lout * 0.38)
            a, c = p1 + uin * cut, p1 + uout * cut
            for k in range(5):
                t = k / 4.0
                q = ((1.0 - t) ** 2) * a + 2.0 * (1.0 - t) * t * p1 + (t ** 2) * c
                out.append((q.x / 1000.0, q.y / 1000.0, q.z / 1000.0))
        last = dedup[-1]
        out.append((last.x / 1000.0, last.y / 1000.0, last.z / 1000.0))
        return out

    def _sweep_tube(name: str, pts_m: list[tuple[float, float, float]], radius_m: float, mat, col, res: int = 4):
        if len(pts_m) < 2:
            return None
        cdata = bpy.data.curves.new(f"_crv_{name}", type="CURVE")
        cdata.dimensions = "3D"
        cdata.bevel_depth = radius_m
        cdata.bevel_resolution = res
        cdata.use_fill_caps = True
        sp = cdata.splines.new(type="POLY")
        sp.points.add(len(pts_m) - 1)
        for idx, (x, y, z) in enumerate(pts_m):
            sp.points[idx].co = (x, y, z, 1.0)
        tmp = bpy.data.objects.new(f"_tmp_{name}", cdata)
        scene.collection.objects.link(tmp)
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        ev = tmp.evaluated_get(dg)
        mesh = bpy.data.meshes.new_from_object(ev)
        mesh.name = name
        scene.collection.objects.unlink(tmp)
        bpy.data.objects.remove(tmp)
        bpy.data.curves.remove(cdata)
        obj = bpy.data.objects.new(name, mesh)
        obj.data.materials.append(mat)
        col.objects.link(obj)
        return obj

    def _add_wire_box(name: str, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float, rad_mm: float, mat, col):
        bm = bmesh.new()
        corners = [
            (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
            (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
        ]
        edges = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]
        r_m = rad_mm / 1000.0
        for ia, ib in edges:
            pa, pb = Vector(corners[ia]) / 1000.0, Vector(corners[ib]) / 1000.0
            mid = (pa + pb) * 0.5
            d = pb - pa
            ln = d.length
            if ln < 0.01:
                continue
            res = bmesh.ops.create_cube(bm, size=1.0)
            vts = res["verts"]
            if abs(d.x) >= max(abs(d.y), abs(d.z)):
                sc = (ln, r_m * 2.0, r_m * 2.0)
            elif abs(d.y) >= abs(d.z):
                sc = (r_m * 2.0, ln, r_m * 2.0)
            else:
                sc = (r_m * 2.0, r_m * 2.0, ln)
            bmesh.ops.scale(bm, vec=sc, verts=vts)
            bmesh.ops.translate(bm, vec=mid, verts=vts)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(name, mesh)
        obj.data.materials.append(mat)
        if hasattr(obj, "visible_shadow"):
            obj.visible_shadow = False
        col.objects.link(obj)
        return obj

    # 2. Build Hvac_BareSlab (+2.803 .. +2.865m) and 4 Structural Beams + Neutral-Axis Core Sleeves
    ceil_h = float(payload["ceiling_height_mm"])
    bm_slab = bmesh.new()
    z_b, z_t = (ceil_h + 3.0) / 1000.0, (ceil_h + 65.0) / 1000.0
    for tri in payload["slab_tris_m"]:
        vb = [bm_slab.verts.new((pt[0], pt[1], z_b)) for pt in tri]
        vt = [bm_slab.verts.new((pt[0], pt[1], z_t)) for pt in tri]
        bm_slab.faces.new((vb[2], vb[1], vb[0]))
        bm_slab.faces.new((vt[0], vt[1], vt[2]))
        for k in range(3):
            nk = (k + 1) % 3
            bm_slab.faces.new((vb[k], vb[nk], vt[nk], vt[k]))
    bmesh.ops.remove_doubles(bm_slab, verts=bm_slab.verts[:], dist=1e-4)
    bmesh.ops.recalc_face_normals(bm_slab, faces=bm_slab.faces[:])
    msh_slab = bpy.data.meshes.new("Hvac_BareSlab")
    bm_slab.to_mesh(msh_slab)
    bm_slab.free()
    bare_slab_obj = bpy.data.objects.new("Hvac_BareSlab", msh_slab)
    bare_slab_obj.data.materials.append(m_slab)
    if hasattr(bare_slab_obj, "visible_shadow"):
        bare_slab_obj.visible_shadow = False
    c_beams.objects.link(bare_slab_obj)

    for bm_info in payload["beams_3d"]:
        _add_box(f"Hvac_StructBeam_{bm_info['id']}", bm_info["center_mm"], bm_info["size_mm"], m_beam, c_beams)
    for idx_s, sl in enumerate(payload["core_sleeves_3d"], start=1):
        rot = (0.0, math.pi * 0.5, 0.0) if sl["axis"] == "X" else (math.pi * 0.5, 0.0, 0.0)
        _add_cyl(f"Hvac_CoreSleeve_{idx_s:02d}", sl["center_mm"], float(sl["hole_dia_mm"]) * 0.62, float(sl["span_mm"]), m_sleeve, c_beams, rot_euler=rot)

    # 3. Build Outdoor VRV Host, 5 Ducted Indoor FCUs (+2480mm Soffit Wireframes), and ERV Fresh-Air System
    odu = payload["outdoor_unit"]
    ox, oy = float(odu["center_mm"][0]), float(odu["center_mm"][1])
    ow, od, oh = (float(v) for v in odu["size_mm"])
    _add_box("Hvac_ODU_Curb", [ox, oy, 50.0], [ow + 60.0, od + 60.0, 100.0], m_wall, c_equip)
    _add_box("Hvac_ODU_1", [ox, oy, 100.0 + oh * 0.5], [ow, od, oh], m_odu_body, c_equip)
    _add_cyl("Hvac_ODU_Fan1", [ox + ow * 0.5 + 8.0, oy - od * 0.22, 100.0 + oh * 0.68], 195.0, 18.0, m_sleeve, c_equip, rot_euler=(0.0, math.pi * 0.5, 0.0))
    _add_cyl("Hvac_ODU_Fan2", [ox + ow * 0.5 + 8.0, oy + od * 0.22, 100.0 + oh * 0.68], 195.0, 18.0, m_sleeve, c_equip, rot_euler=(0.0, math.pi * 0.5, 0.0))

    for fcu in payload["ac_indoor_units"]:
        fid = str(fcu["id"])
        fx, fy = float(fcu["center_mm"][0]), float(fcu["center_mm"][1])
        fw, fd, fh = (float(v) for v in fcu["size_mm"])
        fz_bot = float(fcu["z_bot_mm"])
        fz_mid = fz_bot + fh * 0.5
        _add_box(f"Hvac_{fid}_Chassis", [fx, fy, fz_mid], [fw, fd, fh], m_fcu_body, c_equip)
        # 4 steel suspension hanger rods up to +2800mm concrete soffit
        rod_h = ceil_h - (fz_bot + fh)
        if rod_h > 20.0:
            for sx in (-0.42, 0.42):
                for sy_f in (-0.42, 0.42):
                    _add_cyl(f"Hvac_{fid}_Rod_{sx}_{sy_f}", [fx + fw * sx, fy + fd * sy_f, fz_bot + fh + rod_h * 0.5], 6.0, rod_h, m_sleeve, c_equip, segs=8)
        # Directional orange supply nozzle plenum + linear slot bar
        sdir = str(fcu["supply_dir"])
        dlen = min(float(fcu.get("diffuser_len_mm", max(fw, fd))), max(fw, fd) * 1.32)
        if sdir in {"+x", "-x"}:
            sgn = 1.0 if sdir == "+x" else -1.0
            _add_box(f"Hvac_{fid}_Plenum", [fx + sgn * (fw * 0.5 + 85.0), fy, fz_mid - 15.0], [170.0, dlen, 125.0], m_fcu_supply, c_equip)
        else:
            sgn = 1.0 if sdir == "+y" else -1.0
            _add_box(f"Hvac_{fid}_Plenum", [fx, fy + sgn * (fd * 0.5 + 85.0), fz_mid - 15.0], [dlen, 170.0, 125.0], m_fcu_supply, c_equip)
        # Bottom combined return grille & service hatch plate at soffit elevation +2486mm
        hx, hy = float(fcu["hatch_center_mm"][0]), float(fcu["hatch_center_mm"][1])
        hw, hd = float(fcu["hatch_size_mm"][0]), float(fcu["hatch_size_mm"][1])
        _add_box(f"Hvac_{fid}_Hatch", [hx, hy, float(fcu["soffit_z_mm"]) + 10.0], [hw, hd, 16.0], m_fcu_hatch, c_equip)
        # Local +2480mm soffit golden wireframe envelope
        sb0, sb1, sb2, sb3 = (float(v) for v in fcu["soffit_band_bbox_mm"])
        _add_wire_box(f"Hvac_SoffitWire_{fid}", sb0, sb1, float(fcu["soffit_z_mm"]), sb2, sb3, ceil_h - 4.0, 7.5, m_soffit_wire, c_soffit)

    fa = payload["fresh_air_system"]
    ex, ey = float(fa["center_mm"][0]), float(fa["center_mm"][1])
    ew, ed, eh = (float(v) for v in fa["size_mm"])
    ez_bot = float(fa["z_bot_mm"])
    _add_box("Hvac_ERV_1_Host", [ex, ey, ez_bot + eh * 0.5], [ew, ed, eh], m_erv_body, c_equip)
    _add_box("Hvac_ERV_1_Hatch", [ex, ey, ez_bot - 14.0], [float(fa["hatch_size_mm"][0]), float(fa["hatch_size_mm"][1]), 14.0], m_fcu_hatch, c_equip)
    _add_box("Hvac_ERV_SupplyManifold", [float(fa["supply_manifold_mm"][0]), float(fa["supply_manifold_mm"][1]), 2595.0], [270.0, 290.0, 175.0], m_fa_sup, c_equip)
    _add_box("Hvac_ERV_ReturnManifold", [float(fa["return_manifold_mm"][0]), float(fa["return_manifold_mm"][1]), 2595.0], [270.0, 290.0, 175.0], m_fa_ret, c_equip)

    # 4. Build 3D Ceiling Pipes, Galvanized Flat Over-Beam Adapters, and Ceiling Diffusers
    sys_mat_map = {
        "refrigerant": m_ref,
        "condensate": m_cond,
        "fresh_supply": m_fa_sup,
        "fresh_return": m_fa_ret,
        "oa_intake": m_oa,
        "ea_exhaust": m_ea,
    }
    for pinfo in payload["pipes_3d"]:
        pts_m = _fillet_3d_m(pinfo["pts_3d_mm"], float(pinfo.get("fillet_mm", 65.0)))
        _sweep_tube(
            f"Hvac_Pipe_{pinfo['id']}", pts_m, float(pinfo["radius_mm"]) / 1000.0,
            sys_mat_map.get(str(pinfo["system"]), m_ref), c_pipes, res=4,
        )

    for idx_f, fa_box in enumerate(payload["flat_adapters_3d"], start=1):
        # Galvanized sheet-metal rectangular flat over-beam bridge + slightly wider end flange collars
        cx, cy, cz = (float(v) for v in fa_box["center_mm"])
        ln, wd, ht = float(fa_box["len_mm"]), float(fa_box["width_mm"]), float(fa_box["height_mm"])
        rot_d = float(fa_box["rot_deg"])
        _add_box(f"Hvac_FlatBridge_{idx_f:02d}", [cx, cy, cz], [ln, wd, ht], m_galv_flat, c_pipes, rot_z_deg=rot_d)
        ang = math.radians(rot_d)
        for sgn, tag in ((-1.0, "A"), (1.0, "B")):
            fx_c = cx + math.cos(ang) * sgn * (ln * 0.5 - 22.0)
            fy_c = cy + math.sin(ang) * sgn * (ln * 0.5 - 22.0)
            _add_box(f"Hvac_FlatCollar_{idx_f:02d}_{tag}", [fx_c, fy_c, cz], [44.0, wd + 22.0, ht + 18.0], m_sleeve, c_pipes, rot_z_deg=rot_d)

    for df in payload["diffusers_3d"]:
        dx, dy, dz = (float(v) for v in df["center_mm"])
        if df["system"] == "fresh_supply":
            _add_cyl(f"Hvac_{df['id']}_Rim", [dx, dy, dz], 105.0, 18.0, m_fa_sup, c_pipes)
            _add_cyl(f"Hvac_{df['id']}_Core", [dx, dy, dz - 5.0], 72.0, 16.0, m_diff_white, c_pipes)
        else:
            _add_box(f"Hvac_{df['id']}_Rim", [dx, dy, dz], [195.0, 195.0, 18.0], m_fa_ret, c_pipes)
            _add_box(f"Hvac_{df['id']}_Core", [dx, dy, dz - 5.0], [138.0, 138.0, 16.0], m_diff_white, c_pipes)

    # 5. Build 3D Hydronic Underfloor Heating Layer (Boiler + 8-Way Brass Manifold + Primary Trunk + 8 Coils)
    blr = payload["boiler"]
    bx, by = float(blr["position_mm"][0]), float(blr["position_mm"][1])
    _add_box("Hvac_UFH_Boiler", [bx, by, 1740.0], [430.0, 330.0, 720.0], m_boiler, c_ufh)
    _add_box("Hvac_UFH_BoilerScreen", [bx, by - 168.0, 1560.0], [180.0, 12.0, 95.0], m_fcu_body, c_ufh)
    _add_cyl("Hvac_UFH_BoilerFlue", [bx, by, 2240.0], 50.0, 280.0, m_odu_body, c_ufh)

    mnf = payload["manifold"]
    mx, my = float(mnf["position_mm"][0]), float(mnf["position_mm"][1])
    _add_box("Hvac_UFH_ManifoldCabinetFrame", [mx, my, 430.0], [640.0, 130.0, 440.0], m_odu_body, c_ufh)
    _add_cyl("Hvac_UFH_ManifoldBarSup", [mx, my - 32.0, 510.0], 22.0, 540.0, m_brass, c_ufh, rot_euler=(0.0, math.pi * 0.5, 0.0))
    _add_cyl("Hvac_UFH_ManifoldBarRet", [mx, my - 32.0, 355.0], 22.0, 540.0, m_brass, c_ufh, rot_euler=(0.0, math.pi * 0.5, 0.0))
    for k in range(8):
        vx = mx - 210.0 + k * 60.0
        _add_cyl(f"Hvac_UFH_Meter_{k+1}", [vx, my - 32.0, 550.0], 11.0, 42.0, m_ref, c_ufh, segs=12)
        _add_cyl(f"Hvac_UFH_Actuator_{k+1}", [vx, my - 32.0, 395.0], 12.0, 44.0, m_cond, c_ufh, segs=12)
        _add_cyl(f"Hvac_UFH_Drop_{k+1}", [vx, my - 32.0, 185.0], 8.5, 335.0, m_brass, c_ufh, segs=10)

    trunk_xy = payload["ufh_main_trunk_mm"]
    trunk_3d = [[bx, by, 1380.0], *[ [float(p[0]), float(p[1]), 28.0] for p in trunk_xy ], [mx - 265.0, my - 32.0, 430.0]]
    _sweep_tube("Hvac_UFH_PrimaryTrunk", _fillet_3d_m(trunk_3d, 80.0), 0.017, m_ufh_trunk, c_ufh, res=4)

    for idx_t, (tx, ty) in enumerate(payload["toilet_centers_mm"], start=1):
        _add_cyl(f"Hvac_UFH_ToiletNoDrill_{idx_t}", [tx, ty, 7.0], 250.0, 6.0, m_ref, c_ufh, segs=28)
        _add_cyl(f"Hvac_UFH_ToiletNoDrillInner_{idx_t}", [tx, ty, 10.5], 215.0, 6.0, m_floor, c_ufh, segs=28)

    for lp in payload["ufh_loops_3d"]:
        lid = str(lp["loop_id"])
        rx0, ry0, rx1, ry1 = (float(v) for v in lp["rect_mm"])
        _add_box(f"Hvac_UFH_Pad_{lid}", [(rx0 + rx1) * 0.5, (ry0 + ry1) * 0.5, 4.0], [rx1 - rx0 + 90.0, ry1 - ry0 + 90.0, 3.0], m_ufh_pad, c_ufh)
        m_loop = _mk_solid_mat(f"HvacMat_{lid}", tuple(lp["rgb"]), rough=0.24)  # type: ignore[arg-type]
        pts_m = [(float(p[0]) / 1000.0, float(p[1]) / 1000.0, float(p[2]) / 1000.0) for p in lp["pts_3d_mm"]]
        _sweep_tube(f"Hvac_UFH_{lid}", pts_m, 0.0115, m_loop, c_ufh, res=3)

    # 6. Configure Zero-Noise Cycles Studio X-Ray Lighting & Camera
    world = scene.world or bpy.data.worlds.new("HvacCompositeWorld")
    scene.world = world
    wnt = world.node_tree
    wnt.nodes.clear()
    out_w = wnt.nodes.new("ShaderNodeOutputWorld")
    mix_w = wnt.nodes.new("ShaderNodeMixShader")
    lp_w = wnt.nodes.new("ShaderNodeLightPath")
    bg_lit = wnt.nodes.new("ShaderNodeBackground")
    bg_lit.inputs["Color"].default_value = (0.88, 0.90, 0.94, 1.0)
    bg_lit.inputs["Strength"].default_value = 0.60
    bg_cam = wnt.nodes.new("ShaderNodeBackground")
    bg_cam.inputs["Color"].default_value = (0.09, 0.11, 0.15, 1.0)
    bg_cam.inputs["Strength"].default_value = 1.0
    wnt.links.new(lp_w.outputs["Is Camera Ray"], mix_w.inputs["Fac"])
    wnt.links.new(bg_lit.outputs["Background"], mix_w.inputs[1])
    wnt.links.new(bg_cam.outputs["Background"], mix_w.inputs[2])
    wnt.links.new(mix_w.outputs["Shader"], out_w.inputs["Surface"])

    # 3 crisp multi-directional suns (including upward bounce fill so ceiling undersides & beams are evenly lit!)
    for idx_l, (rot_deg, energy, ang_deg) in enumerate((
        ((40.0, 14.0, -36.0), 0.88, 1.3),
        ((52.0, -18.0, 144.0), 0.42, 1.6),
        ((138.0, 0.0, 38.0), 0.62, 1.6),
    ), start=1):
        ldata = bpy.data.lights.new(f"HvacSun_{idx_l}", type="SUN")
        ldata.energy = energy
        ldata.angle = math.radians(ang_deg)
        lobj = bpy.data.objects.new(f"HvacSun_{idx_l}", ldata)
        lobj.rotation_euler = Euler(tuple(math.radians(a) for a in rot_deg), "XYZ")
        scene.collection.objects.link(lobj)

    cam_data = bpy.data.cameras.new("HvacPreviewCam")
    cam_obj = bpy.data.objects.new("HvacPreviewCam", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    scene.render.engine = "CYCLES"
    scene.cycles.max_bounces = 2
    scene.cycles.diffuse_bounces = 0
    scene.cycles.glossy_bounces = 1
    scene.cycles.transparent_max_bounces = 48
    scene.cycles.use_denoising = False
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.exposure = -0.10
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"

    # Save brand-new full composite `.blend` BEFORE per-view cutaway hiding!
    out_blend_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend_path.resolve()))

    # 7. Precompute world XY bounding boxes for fast per-view isolation & foreground wall peeling
    bpy.context.view_layer.update()
    bboxes: dict[str, tuple[float, float, float, float]] = {}
    for obj in bpy.data.objects:
        if obj.type == "MESH":
            wpts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            bboxes[obj.name] = (min(p.x for p in wpts), min(p.y for p in wpts), max(p.x for p in wpts), max(p.y for p in wpts))

    def _is_peelable_arch(nm: str) -> bool:
        return nm.startswith(("Wall_", "Obs_"))

    for v in payload["views"]:
        if only_slugs and str(v["slug"]) not in only_slugs:
            continue
        bare_slab_obj.hide_render = not bool(v.get("show_roof_slab", False))
        rb = v.get("room_bbox_xy")
        py_lt = v.get("peel_walls_below_y")
        py_gt = v.get("peel_walls_above_y")
        px_lt = v.get("peel_walls_below_x")
        px_gt = v.get("peel_walls_above_x")

        for obj in bpy.data.objects:
            if obj.type != "MESH" or obj is bare_slab_obj:
                continue
            bx0, by0, bx1, by1 = bboxes[obj.name]
            if rb is not None:
                rx0, ry0, rx1, ry1 = (float(x) for x in rb)
                # Keep Hvac_Pipe / UFH trunks slightly more generously if they cross the room bbox
                if bx1 < rx0 or bx0 > rx1 or by1 < ry0 or by0 > ry1:
                    obj.hide_render = True
                    continue
            obj.hide_render = False
            if _is_peelable_arch(obj.name):
                w_dx, w_dy = bx1 - bx0, by1 - by0
                mcx, mcy = (bx0 + bx1) * 0.5, (by0 + by1) * 0.5
                if py_lt is not None and w_dx >= w_dy * 0.8 and mcy <= float(py_lt):
                    obj.hide_render = True
                elif py_gt is not None and w_dx >= w_dy * 0.8 and mcy >= float(py_gt):
                    obj.hide_render = True
                elif px_lt is not None and w_dy >= w_dx * 0.8 and mcx <= float(px_lt):
                    obj.hide_render = True
                elif px_gt is not None and w_dy >= w_dx * 0.8 and mcx >= float(px_gt):
                    obj.hide_render = True

        eye, tgt = Vector(v["eye_m"]), Vector(v["target_m"])
        cam_obj.location = eye
        cam_obj.rotation_euler = (tgt - eye).to_track_quat("-Z", "Y").to_euler()
        cam_data.type = "PERSP"
        cam_data.lens = float(v["lens_mm"])
        cam_data.clip_start = float(v.get("clip_start", 0.12))
        cam_data.clip_end = float(v.get("clip_end", 120.0))

        # For in-room upward views, auto-hide any camera-back Wall_/Obs_ within 0.95m of the lens
        if v["kind"] == "inroom_upward":
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            fwd = (tgt - eye).normalized()
            right = fwd.cross(Vector((0.0, 0.0, 1.0))).normalized()
            up = right.cross(fwd).normalized()
            for u in (-0.65, -0.32, 0.0, 0.32, 0.65):
                for w_off in (-0.45, 0.0, 0.45):
                    ray_dir = (fwd + right * u + up * w_off).normalized()
                    hit, _, _, _, hit_obj, _ = scene.ray_cast(dg, eye, ray_dir, distance=1.05)
                    if hit and hit_obj is not None and _is_peelable_arch(hit_obj.name):
                        hit_obj.hide_render = True

        scene.cycles.samples = int(v.get("samples", 22))
        scene.render.resolution_x = int(v["res_x"])
        scene.render.resolution_y = int(v["res_y"])
        scene.render.filepath = str(v["out_png"])
        bpy.ops.render.render(write_still=True)


# ---------------------------------------------------------------------------
# Entrypoint Router
# ---------------------------------------------------------------------------

def _main_host() -> None:
    ap = argparse.ArgumentParser(description="Build 3D bare-ceiling HVAC + UFH composite model and render 16-view preview.")
    ap.add_argument("state_json", type=Path)
    ap.add_argument("--plan", type=Path, required=True)
    ap.add_argument("-o", "--out-dir", type=Path, required=True)
    ap.add_argument("--blend-out", type=Path, default=None)
    ap.add_argument("--only-views", type=str, default="")
    args = ap.parse_args()

    from forma.assets.normalizer import find_blender_binary
    from forma.blender.build_floor import build_floor_via_blender

    state_path = args.state_json.resolve()
    plan_path = args.plan.resolve()
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    variant_dir = state_path.parent
    blend_out = (args.blend_out or (variant_dir / "hvac_3d_composite.blend")).resolve()
    base_blend = variant_dir / "_base_arch_shell.blend"

    if not base_blend.is_file() or base_blend.stat().st_mtime < state_path.stat().st_mtime:
        build_floor_via_blender(state_path, base_blend, script_only=False, carve_mep_grooves=False)

    payload = _prepare_3d_payload(state_path, plan_path, out_dir)
    payload_path = out_dir / "hvac_3d_payload.json"
    payload_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    gallery_path = out_dir / "hvac_3d_gallery.html"
    _write_hvac_3d_gallery_html(gallery_path, str(payload["variant_id"]), payload["views"])  # type: ignore[arg-type]

    blender_bin = find_blender_binary()
    if blender_bin is None:
        raise FileNotFoundError("Headless Blender binary not found via find_blender_binary()")

    log_dir = variant_dir / ".forma_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "hvac_3d_build_render.log"

    cmd = [
        blender_bin, "-b", "--python-exit-code", "1", str(base_blend),
        "-P", str(Path(__file__).resolve()), "--",
        "--blender-job", str(payload_path), str(blend_out), args.only_views,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    log_file.write_text(f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}\n", encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"Blender 3D HVAC composite build/render failed (rc={proc.returncode}); see {log_file}")

    summary = {
        "ok": True,
        "variant_id": payload["variant_id"],
        "blend_path": str(blend_out),
        "gallery_html": str(gallery_path),
        "view_count": len(payload["views"]),  # type: ignore[arg-type]
        "beam_count": len(payload["beams_3d"]),  # type: ignore[arg-type]
        "fcu_count": len(payload["ac_indoor_units"]),  # type: ignore[arg-type]
        "pipe_segment_count": len(payload["pipes_3d"]),  # type: ignore[arg-type]
        "over_beam_flat_bridge_count": len(payload["flat_adapters_3d"]),  # type: ignore[arg-type]
        "ufh_loop_count": len(payload["ufh_loops_3d"]),  # type: ignore[arg-type]
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if "--" in sys.argv:
        sub_argv = sys.argv[sys.argv.index("--") + 1 :]
        if len(sub_argv) >= 3 and sub_argv[0] == "--blender-job":
            slugs = {s.strip() for s in sub_argv[3].split(",") if s.strip()} if len(sub_argv) >= 4 and sub_argv[3] else None
            _run_inside_blender(Path(sub_argv[1]), Path(sub_argv[2]), slugs)
            raise SystemExit(0)
    _main_host()
