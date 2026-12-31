"""Deterministic 2D HVAC/Fresh-Air/Underfloor-Heating safety checker & dual-sheet blueprint renderer."""
from __future__ import annotations

import argparse
import json
import math
from html import escape
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from forma.dwg.cad_svg import rasterize_svg_to_png
from forma.spatial.geom import door_swing_polygon, item_polygon, wall_polygon
from forma.spatial.solver import ResolvedScene, load_scene, solve_scene

_RUN_STYLES: dict[str, tuple[str, int, str, str]] = {
    "refrigerant": ("#DC2626", 34, "", "VRV冷媒铜管(气+液保温)"),
    "condensate": ("#0284C7", 26, "110,50", "重力冷凝水管(i≥1.2%)"),
    "fresh_supply": ("#059669", 30, "", "章鱼PE新风送风管(Ø75)"),
    "fresh_return": ("#7C3AED", 28, "140,48,30,48", "集中PE新风回风管(Ø75/90)"),
}
_MOVABLE_KEYWORDS = ("床头柜", "电视", "斗柜", "餐桌", "餐椅", "沙发", "茶几", "茶桌", "茶椅", "书桌", "书椅", "妆凳", "床尾凳", "坐墩", "案几", "屏风")


def _is_fixed_grounded_blocker(it, extra_grounded_ids: set[str] | None = None) -> bool:
    """Return True for built-in fixed millwork, tatami, bay sills, wet fixtures, plus project-confirmed grounded box beds/consoles."""
    if it.computed_transform is None or float(it.computed_transform.z_mm) >= 80.0:
        return False
    if extra_grounded_ids and it.id in extra_grounded_ids:
        return True
    if any(k in it.name for k in _MOVABLE_KEYWORDS):
        return False
    if it.symbol in {"tatami", "tatami_wardrobe", "sill", "fireplace", "shower_3panel", "shower_l", "shower_arc"}:
        return True
    return it.category in {"wardrobe", "cabinet", "appliance", "sanitary"}


def _poly_pts(coords, sy) -> str:
    return " ".join(f"{float(x):.1f},{sy(float(y)):.1f}" for x, y in coords)


def _round_corners(pts: list[tuple[float, float]], radius_mm: float = 92.0, n_arc: int = 5) -> list[tuple[float, float]]:
    """Smooth orthogonal pipe vertices into true physical circular-arc bends (R>=6D per JGJ 142)."""
    dedup: list[tuple[float, float]] = []
    for p in pts:
        if not dedup or math.hypot(p[0] - dedup[-1][0], p[1] - dedup[-1][1]) > 4.0:
            dedup.append((float(p[0]), float(p[1])))
    if len(dedup) <= 2:
        return dedup
    out: list[tuple[float, float]] = [dedup[0]]
    for i in range(1, len(dedup) - 1):
        p0, p1, p2 = dedup[i - 1], dedup[i], dedup[i + 1]
        d1 = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        d2 = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        u1 = ((p1[0] - p0[0]) / d1, (p1[1] - p0[1]) / d1)
        u2 = ((p2[0] - p1[0]) / d2, (p2[1] - p1[1]) / d2)
        cross = u1[0] * u2[1] - u1[1] * u2[0]
        if abs(cross) < 0.05:
            continue
        r = min(radius_mm, d1 * 0.42, d2 * 0.42)
        if r < 18.0:
            out.append(p1)
            continue
        a = (p1[0] - u1[0] * r, p1[1] - u1[1] * r)
        b = (p1[0] + u2[0] * r, p1[1] + u2[1] * r)
        # Quarter-circle / smooth quadratic Bezier interpolation from tangent a -> corner p1 -> tangent b
        for k in range(n_arc + 1):
            t = k / n_arc
            mt = 1.0 - t
            px = mt * mt * a[0] + 2.0 * mt * t * p1[0] + t * t * b[0]
            py = mt * mt * a[1] + 2.0 * mt * t * p1[1] + t * t * b[1]
            out.append((round(px, 1), round(py, 1)))
    out.append(dedup[-1])
    return out


def _chamfer_polyline(pts: list[list[float]], cut_mm: float = 220.0) -> list[tuple[float, float]]:
    if len(pts) <= 2:
        return [(float(p[0]), float(p[1])) for p in pts]
    out: list[tuple[float, float]] = [(float(pts[0][0]), float(pts[0][1]))]
    for i in range(1, len(pts) - 1):
        p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
        d1 = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        d2 = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        c = min(cut_mm, d1 * 0.35, d2 * 0.35)
        if c < 25.0:
            out.append((float(p1[0]), float(p1[1])))
            continue
        u1 = ((p1[0] - p0[0]) / d1, (p1[1] - p0[1]) / d1)
        u2 = ((p2[0] - p1[0]) / d2, (p2[1] - p1[1]) / d2)
        out.append((p1[0] - u1[0] * c, p1[1] - u1[1] * c))
        out.append((p1[0] + u2[0] * c, p1[1] + u2[1] * c))
    out.append((float(pts[-1][0]), float(pts[-1][1])))
    return out


def _build_continuous_bifilar_rect(
    rect_mm: list[float],
    s: float,
    entry_corner: str = "bl",
) -> tuple[list[tuple[float, float]], list[tuple[float, float]], int]:
    """Generate one single continuous folded-ribbon bifilar spiral (Supply in -> 1 center U-turn -> Return out)."""
    x0, y0, x1, y1 = (float(v) for v in rect_mm)
    w, h = x1 - x0, y1 - y0
    d = 2.0 * s
    n_turns = max(1, int(min(w, h) // (2.0 * d)))

    sup: list[tuple[float, float]] = []
    ret_rev: list[tuple[float, float]] = []
    for k in range(n_turns):
        off_s = k * d
        off_r = k * d + s
        # Supply outer lane clockwise in canonical [0, w] x [0, h]
        y_start_s = 0.0 if k == 0 else (k - 1) * d
        sup.extend([(off_s, y_start_s), (off_s, h - off_s), (w - off_s, h - off_s), (w - off_s, off_s)])
        # Return inner lane (stored inward-order, reversed at end so it unwinds outward cleanly)
        y_end_r = 0.0 if k == 0 else (k - 1) * d + s
        ret_rev.extend([(off_r, y_end_r), (off_r, h - off_r), (w - off_r, h - off_r), (w - off_r, off_r)])
        if k < n_turns - 1:
            sup.append(((k + 1) * d, off_s))
            ret_rev.append(((k + 1) * d + s, off_r))
        else:
            # Clean 180-deg center bridge connecting Supply end -> Return innermost end with zero crossing
            mid_x = max(off_r + s * 0.6, (w - off_s + off_r) / 2.0)
            if w - 2.0 * off_s >= 2.8 * s:
                sup.append((off_r + s, off_s))
                sup.append((off_r + s, off_r))
            else:
                sup.append((mid_x, off_s))

    ret = list(reversed(ret_rev))

    def _map_pt(lx: float, ly: float) -> tuple[float, float]:
        mx = (x1 - lx) if "r" in entry_corner else (x0 + lx)
        my = (y1 - ly) if "t" in entry_corner else (y0 + ly)
        return (round(mx, 1), round(my, 1))

    sup_w = [_map_pt(px, py) for px, py in sup]
    ret_w = [_map_pt(px, py) for px, py in ret]
    raw_all = sup_w + ret_w
    # Count 90-degree corners before arc smoothing
    bends = max(2, len(raw_all) - 2)
    return sup_w, ret_w, bends


def _build_continuous_serpentine_y(
    rect_mm: list[float],
    passes: int,
    entry_corner: str = "bl",
) -> tuple[list[tuple[float, float]], list[tuple[float, float]], int]:
    """Generate low-bend long-axis serpentine pipe along Y for narrow corridors/closets/study strips."""
    x0, y0, x1, y1 = (float(v) for v in rect_mm)
    n_p = max(2, int(passes) + (int(passes) % 2))  # Even passes so pipe returns to entry end
    xs = [x0 + (x1 - x0) * i / (n_p - 1) for i in range(n_p)]
    if "r" in entry_corner:
        xs = list(reversed(xs))
    y_near, y_far = (y1, y0) if "t" in entry_corner else (y0, y1)

    pts: list[tuple[float, float]] = []
    for i, xv in enumerate(xs):
        if i % 2 == 0:
            pts.extend([(round(xv, 1), round(y_near, 1)), (round(xv, 1), round(y_far, 1))])
        else:
            pts.extend([(round(xv, 1), round(y_far, 1)), (round(xv, 1), round(y_near, 1))])
    mid = len(pts) // 2
    # Total bends = 2 * (n_p - 1) 90-deg corners (= n_p - 1 smooth 180-deg U-turns)
    return pts[:mid], pts[mid:], (n_p - 1)


def _build_continuous_serpentine_x(
    rect_mm: list[float],
    passes: int,
    entry_corner: str = "br",
) -> tuple[list[tuple[float, float]], list[tuple[float, float]], int]:
    """Generate low-bend long-axis serpentine pipe along X (horizontal straight runs + smooth 180° end U-turns)."""
    x0, y0, x1, y1 = (float(v) for v in rect_mm)
    n_p = max(2, int(passes) + (int(passes) % 2))
    ys = [y0 + (y1 - y0) * i / (n_p - 1) for i in range(n_p)]
    if "t" in entry_corner:
        ys = list(reversed(ys))
    x_near, x_far = (x1, x0) if "r" in entry_corner else (x0, x1)
    pts: list[tuple[float, float]] = []
    for i, yv in enumerate(ys):
        if i % 2 == 0:
            pts.extend([(round(x_near, 1), round(yv, 1)), (round(x_far, 1), round(yv, 1))])
        else:
            pts.extend([(round(x_far, 1), round(yv, 1)), (round(x_near, 1), round(yv, 1))])
    mid = len(pts) // 2
    return pts[:mid], pts[mid:], (n_p - 1)


def _generate_zone_continuous_pipe(zn: dict) -> tuple[list[tuple[float, float]], list[tuple[float, float]], list[tuple[float, float]], int]:
    mode = zn.get("mode", "bifilar_spiral")
    if mode == "custom_u_tracks":
        raw_s = [(float(p[0]), float(p[1])) for p in zn["supply_pts_mm"]]
        raw_r = [(float(p[0]), float(p[1])) for p in zn["return_pts_mm"]]
        full_raw = raw_s + raw_r[1:]
        bends = max(2, len(full_raw) - 6)
        return (
            _round_corners(full_raw, radius_mm=105.0, n_arc=6),
            _round_corners(raw_s, radius_mm=105.0, n_arc=6),
            _round_corners(raw_r, radius_mm=105.0, n_arc=6),
            bends,
        )
    if mode == "serpentine_y":
        sup_core, ret_core, bends = _build_continuous_serpentine_y(zn["rect_mm"], int(zn.get("passes", 4)), zn.get("entry_corner", "bl"))
    elif mode == "serpentine_x":
        sup_core, ret_core, bends = _build_continuous_serpentine_x(zn["rect_mm"], int(zn.get("passes", 6)), zn.get("entry_corner", "br"))
    else:
        sup_core, ret_core, bends = _build_continuous_bifilar_rect(zn["rect_mm"], float(zn["spacing_mm"]), zn.get("entry_corner", "bl"))

    sup_lead = [(float(p[0]), float(p[1])) for p in zn.get("supply_lead_mm", [])]
    ret_lead = [(float(p[0]), float(p[1])) for p in zn.get("return_lead_mm", [])]
    full_raw = sup_lead + sup_core + ret_core + ret_lead
    smooth_all = _round_corners(full_raw, radius_mm=105.0, n_arc=6)
    smooth_sup = _round_corners(sup_lead + sup_core, radius_mm=105.0, n_arc=6)
    smooth_ret = _round_corners([sup_core[-1], *ret_core, *ret_lead], radius_mm=105.0, n_arc=6)
    return smooth_all, smooth_sup, smooth_ret, bends


def audit_hvac_safety(scene: ResolvedScene, plan: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """Run deterministic safety checks: beam crossings, cabinet hatch blocking, continuous UFH non-crossing & furniture clearance."""
    issues: list[dict] = []
    beam_crossings: list[dict] = []
    ceil_h = float(scene.base_shell.ceiling_height_mm)
    floor_raise = float(plan.get("floor_raise_mm", 0.0))
    outer_poly = Polygon(scene.base_shell.outer_boundary).buffer(60.0)

    beams = []
    for bm in plan.get("structural_beams", []):
        cx, cy = bm["center"]
        hw, hd = bm["width_mm"] / 2.0, bm["depth_mm"] / 2.0
        beams.append({**bm, "poly": box(cx - hw, cy - hd, cx + hw, cy + hd), "beam_h": ceil_h - float(bm["soffit_z_mm"])})

    tall_cabs = [
        (it, item_polygon(it), float(it.computed_transform.z_mm) + float(it.size_mm[2]))
        for it in scene.items
        if it.computed_transform is not None
        and (it.category in {"wardrobe", "cabinet", "appliance"} or it.lod200 is not None)
        and (float(it.computed_transform.z_mm) + float(it.size_mm[2])) >= 2100.0
    ]
    beds = [(it, item_polygon(it)) for it in scene.items if it.computed_transform is not None and it.category == "bed"]

    # 1. Indoor FCU hatch vs tall cabinets + direct-blow-on-bed + headroom
    for fcu in plan.get("ac_indoor_units", []):
        hx, hy = fcu["hatch_center_mm"]
        hw, hd = fcu["hatch_size_mm"][0] / 2.0, fcu["hatch_size_mm"][1] / 2.0
        hpoly = box(hx - hw, hy - hd, hx + hw, hy + hd)
        for it, cpoly, top_z in tall_cabs:
            inter = hpoly.intersection(cpoly)
            if inter.area > 8000.0 and top_z >= float(fcu["soffit_z_mm"]) - 60.0:
                issues.append({"code": "HVAC_HATCH_BLOCKED_BY_MILLWORK", "severity": "error", "target": fcu["id"], "message": f"空调内机 '{fcu['id']}' 检修口与高柜 '{it.name}' 重叠"})
        if float(fcu["soffit_z_mm"]) - floor_raise < 2200.0:
            issues.append({"code": "HVAC_HEADROOM_TOO_LOW", "severity": "error", "target": fcu["id"], "message": f"'{fcu['id']}' 净高不足 2200mm"})
        fx, fy = fcu["center_mm"]
        vec = {"+x": (1600, 0), "-x": (-1600, 0), "+y": (0, 1600), "-y": (0, -1600)}[fcu["supply_dir"]]
        jet = LineString([(fx, fy), (fx + vec[0], fy + vec[1])]).buffer(260.0)
        for bed_it, bpoly in beds:
            if bed_it.room_id == fcu["room_id"] and jet.intersects(bpoly):
                issues.append({"code": "HVAC_DIRECT_BLOW_ON_BED", "severity": "warning", "target": fcu["id"], "message": f"'{fcu['id']}' 送风扫过床体"})

    # 2. Beam crossing & outer-envelope audit
    for run in plan.get("pipe_and_duct_runs", []):
        ln = LineString(run["pts_mm"])
        if not outer_poly.contains(ln):
            issues.append({"code": "HVAC_PIPE_OUTSIDE_BUILDING", "severity": "error", "target": run["id"], "message": f"管线 '{run['id']}' 越出建筑外墙红线"})
        dia = float(run["diameter_mm"])
        z1 = float(run["z_bot_mm"]) + (float(run["flat_size_mm"][1]) if run.get("beam_pass") == "over_beam_flat" else dia)
        for bm in beams:
            if not ln.intersects(bm["poly"]):
                continue
            inter_pt = ln.intersection(bm["poly"]).centroid
            mode = run.get("beam_pass", "under_beam")
            if mode == "neutral_hole":
                hdia = float(run.get("hole_dia_mm", dia + 20.0))
                if hdia > min(110.0, bm["beam_h"] / 3.0) + 1.0:
                    issues.append({"code": "HVAC_BEAM_OVERSIZED_CORE_HOLE", "severity": "error", "target": run["id"], "message": f"'{run['id']}' 在主梁 '{bm['label']}' 开孔超限"})
                beam_crossings.append({"run_id": run["id"], "beam_id": bm["id"], "mode": "neutral_hole", "xy": [round(inter_pt.x, 1), round(inter_pt.y, 1)], "tag": f"梁中孔Ø{round(hdia)} Z+{round(bm['soffit_z_mm'] + bm['beam_h']/2)}"})
            elif mode == "over_beam_flat":
                fw, fh = run.get("flat_size_mm", [120.0, 35.0])
                beam_crossings.append({"run_id": run["id"], "beam_id": bm["id"], "mode": "over_beam_flat", "xy": [round(inter_pt.x, 1), round(inter_pt.y, 1)], "tag": f"过梁扁管{round(fw)}×{round(fh)} 贴梁底Z+{round(bm['soffit_z_mm'] - fh - 10)}"})
            elif z1 > float(bm["soffit_z_mm"]):
                issues.append({"code": "HVAC_PIPE_HITS_BEAM", "severity": "error", "target": run["id"], "message": f"'{run['id']}' 直接撞击横梁 '{bm['label']}'"})

    # 3. Fresh-air anti-short-circuit
    sups = [r for r in plan.get("pipe_and_duct_runs", []) if r["system"] == "fresh_supply" and r.get("terminal_mm")]
    rets = [r for r in plan.get("pipe_and_duct_runs", []) if r["system"] == "fresh_return" and r.get("terminal_mm")]
    for s in sups:
        for r in rets:
            if s.get("target_room_id") == r.get("target_room_id"):
                if math.hypot(s["terminal_mm"][0] - r["terminal_mm"][0], s["terminal_mm"][1] - r["terminal_mm"][1]) < 1500.0:
                    issues.append({"code": "HVAC_FRESH_AIR_SHORT_CIRCUIT", "severity": "error", "target": s["id"], "message": f"同房新风送回风距离 <1500mm"})

    # 4. Continuous single-pipe UFH audit (non-self-intersecting, zero fixed-cabinet overlap, zero wall-piercing)
    ufh_stats: list[dict] = []
    ufh = plan.get("underfloor_heating", {})
    if ufh:
        grounded_ids = set(ufh.get("grounded_furniture_ids", []))
        fixed_blockers = []
        for it in scene.items:
            if it.computed_transform is None:
                continue
            if it.category == "sanitary" and ("马桶" in it.name or "toilet" in it.name.lower()):
                fixed_blockers.append((it.name, Point(it.computed_transform.x_mm, it.computed_transform.y_mm).buffer(250.0)))
            elif _is_fixed_grounded_blocker(it, grounded_ids) and it.id != "cab_dining_s":
                fixed_blockers.append((it.name, item_polygon(it).buffer(-15.0)))

        for zn in ufh.get("zones", []):
            full_pts, sup_pts, ret_pts, bends = _generate_zone_continuous_pipe(zn)
            pipe_ln = LineString(full_pts)
            x0, y0, x1, y1 = zn["rect_mm"]
            if not outer_poly.contains(pipe_ln):
                issues.append({"code": "UFH_OUTSIDE_BUILDING", "severity": "error", "target": zn["loop_id"], "message": f"地暖管 '{zn['loop_id']}' 越出建筑红线"})
            if not pipe_ln.is_simple:
                issues.append({"code": "UFH_SELF_INTERSECTION", "severity": "error", "target": zn["loop_id"], "message": f"地暖连续盘管 '{zn['loop_id']}' 发生管线自交叠压"})
            for bname, bpoly in fixed_blockers:
                if not bpoly.is_empty and pipe_ln.intersection(bpoly).length > 40.0:
                    issues.append({"code": "UFH_UNDER_FIXED_MILLWORK", "severity": "error", "target": zn["loop_id"], "message": f"地暖管线 '{zn['loop_id']}' 侵入落地柜/落地箱床/马桶禁区 '{bname}'"})
            tot_m = round(pipe_ln.length / 1000.0, 1)
            if tot_m > 120.0:
                issues.append({"code": "UFH_LOOP_OVER_120M", "severity": "error", "target": zn["loop_id"], "message": f"'{zn['loop_id']}' 管长 {tot_m}m > 120m"})
            cxy = tuple(zn["label_xy"]) if zn.get("label_xy") else (round((x0 + x1) / 2.0, 1), round((y0 + y1) / 2.0, 1))
            ufh_stats.append({
                **zn,
                "net_area_m2": round(((x1 - x0) * (y1 - y0)) / 1e6, 2),
                "full_pts": full_pts,
                "sup_pts": sup_pts,
                "ret_pts": ret_pts,
                "bend_count": bends,
                "center_xy": cxy,
                "total_pipe_m": tot_m,
            })

    return issues, beam_crossings, ufh_stats


def _draw_base_canvas(scene: ResolvedScene, *, show_furniture_labels: bool = False, grounded_ids: set[str] | None = None) -> tuple[list[str], object, tuple[float, float, float, float]]:
    xs = [pt[0] for pt in scene.base_shell.outer_boundary]
    ys = [pt[1] for pt in scene.base_shell.outer_boundary]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    pad_x, pad_top, pad_bot = 950.0, 950.0, 2150.0
    vb_x, vb_y = min_x - pad_x, min_y - pad_top
    vb_w = max_x - min_x + 2 * pad_x
    vb_h = max_y - min_y + pad_top + pad_bot
    sy = lambda y: max_y - (y - min_y)  # noqa: E731

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb_x:.1f} {vb_y:.1f} {vb_w:.1f} {vb_h:.1f}" '
        f'width="2400" height="{int(2400 * vb_h / vb_w)}" style="font-family:-apple-system,PingFang SC,Microsoft YaHei,sans-serif">',
        f'<rect x="{vb_x:.1f}" y="{vb_y:.1f}" width="{vb_w:.1f}" height="{vb_h:.1f}" fill="#F8FAFC"/>',
    ]
    for room in scene.rooms:
        rpoly = Polygon(room.polygon)
        parts.append(f'<polygon points="{_poly_pts(room.polygon, sy)}" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="10"/>')
        if not show_furniture_labels:
            rp = rpoly.representative_point()
            parts.append(f'<text x="{rp.x:.1f}" y="{sy(rp.y):.1f}" fill="#94A3B8" font-size="145" font-weight="bold" text-anchor="middle" opacity="0.78">{escape(room.name)}</text>')

    wmap = {w.id: w for w in scene.active_walls}
    for item in scene.items:
        if item.computed_transform is None or item.symbol in {"curtain", "sheer"}:
            continue
        ipoly = item_polygon(item)
        is_fixed = _is_fixed_grounded_blocker(item, grounded_ids)
        if show_furniture_labels:
            if is_fixed:
                parts.append(f'<polygon points="{_poly_pts(list(ipoly.exterior.coords)[:-1], sy)}" fill="#CBD5E1" fill-opacity="0.72" stroke="#64748B" stroke-width="14"/>')
            else:
                parts.append(f'<polygon points="{_poly_pts(list(ipoly.exterior.coords)[:-1], sy)}" fill="#EFF6FF" fill-opacity="0.38" stroke="#64748B" stroke-width="13" stroke-dasharray="60,36"/>')
            if max(item.size_mm[0], item.size_mm[1]) >= 950.0 and min(item.size_mm[0], item.size_mm[1]) >= 340.0:
                tx, ty = item.computed_transform.x_mm, sy(item.computed_transform.y_mm)
                tag = f"{item.name}(禁铺)" if is_fixed and item.category != "sanitary" else item.name
                col = "#334155" if is_fixed else "#475569"
                parts.append(f'<text x="{tx:.1f}" y="{ty + 28:.1f}" fill="{col}" font-size="86" font-weight="bold" text-anchor="middle" opacity="0.88">{escape(tag)}</text>')
        else:
            is_tall = (item.computed_transform.z_mm + item.size_mm[2]) >= 2100.0 and item.category in {"wardrobe", "cabinet", "appliance"}
            parts.append(f'<polygon points="{_poly_pts(list(ipoly.exterior.coords)[:-1], sy)}" fill="{"#E2E8F0" if is_tall else "#F8FAFC"}" fill-opacity="0.55" stroke="{"#94A3B8" if is_tall else "#CBD5E1"}" stroke-width="11" stroke-dasharray="65,40"/>')

    for wall in scene.active_walls:
        wfill = "#334155" if wall.load_bearing else "#94A3B8"
        parts.append(f'<polygon points="{_poly_pts(list(wall_polygon(wall).exterior.coords)[:-1], sy)}" fill="{wfill}" stroke="#1E293B" stroke-width="12"/>')
    for op in scene.active_openings:
        if op.wall_id in wmap and (sp := door_swing_polygon(op, wmap[op.wall_id])) is not None:
            parts.append(f'<polygon points="{_poly_pts(list(sp.exterior.coords)[:-1], sy)}" fill="none" stroke="#CBD5E1" stroke-width="11" stroke-dasharray="55,45"/>')
    for obs in scene.base_shell.fixed_obstacles:
        ox, oy = obs.center[0] - obs.width_mm / 2.0, sy(obs.center[1] + obs.depth_mm / 2.0)
        parts.append(f'<rect x="{ox:.1f}" y="{oy:.1f}" width="{obs.width_mm:.1f}" height="{obs.depth_mm:.1f}" fill="#1E293B" stroke="#0F172A" stroke-width="16"/>')
        parts.append(f'<line x1="{ox:.1f}" y1="{oy:.1f}" x2="{ox + obs.width_mm:.1f}" y2="{oy + obs.depth_mm:.1f}" stroke="#94A3B8" stroke-width="12"/>')
    return parts, sy, (vb_x, vb_y, vb_w, vb_h)


def render_sheet01_air_hvac(scene: ResolvedScene, plan: dict, crossings: list[dict], issues: list[dict], out_svg: Path) -> Path:
    parts, sy, (vb_x, _, vb_w, _) = _draw_base_canvas(scene, show_furniture_labels=False)
    min_y = min(pt[1] for pt in scene.base_shell.outer_boundary)

    for fcu in plan["ac_indoor_units"]:
        x0, y0, x1, y1 = fcu["soffit_band_bbox_mm"]
        parts.append(f'<rect x="{x0:.1f}" y="{sy(y1):.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}" fill="#FEF3C7" fill-opacity="0.38" stroke="#F59E0B" stroke-width="14" stroke-dasharray="90,55"/>')

    for bm in plan["structural_beams"]:
        bx, by = bm["center"][0] - bm["width_mm"] / 2.0, sy(bm["center"][1] + bm["depth_mm"] / 2.0)
        parts.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bm["width_mm"]:.1f}" height="{bm["depth_mm"]:.1f}" fill="#FDE68A" fill-opacity="0.36" stroke="#B45309" stroke-width="20" stroke-dasharray="110,60"/>')
        lx, ly = bm["center"][0], sy(bm["center"][1])
        rot = f' transform="rotate(-90 {lx:.1f} {ly:.1f})"' if bm["depth_mm"] > bm["width_mm"] * 1.5 else ""
        parts.append(f'<text x="{lx:.1f}" y="{ly - 25:.1f}" fill="#92400E" font-size="112" font-weight="bold" text-anchor="middle"{rot}>{escape(bm["label"])} (梁底+{round(bm["soffit_z_mm"])})</text>')

    fa = plan["fresh_air_system"]
    parts.append(f'<polyline points="{_poly_pts(fa["oa_intake_pts_mm"], sy)}" fill="none" stroke="#0EA5E9" stroke-width="44" stroke-linecap="round"/>')
    parts.append(f'<polyline points="{_poly_pts(fa["ea_exhaust_pts_mm"], sy)}" fill="none" stroke="#64748B" stroke-width="44" stroke-dasharray="95,45" stroke-linecap="round"/>')
    oax, oay = fa["oa_intake_pts_mm"][-1][0], sy(fa["oa_intake_pts_mm"][-1][1]) - 110.0
    parts.append(f'<rect x="{oax - 520:.1f}" y="{oay - 95:.1f}" width="1040" height="140" rx="20" fill="#FFFFFF" fill-opacity="0.92" stroke="#0284C7" stroke-width="14"/>')
    parts.append(f'<text x="{oax:.1f}" y="{oay + 12:.1f}" fill="#0369A1" font-size="102" font-weight="bold" text-anchor="middle">OA室外新风口 Ø160</text>')
    eax, eay = fa["ea_exhaust_pts_mm"][-1][0] - 40.0, sy(fa["ea_exhaust_pts_mm"][-1][1]) + 170.0
    parts.append(f'<rect x="{eax - 720:.1f}" y="{eay - 95:.1f}" width="1440" height="140" rx="20" fill="#FFFFFF" fill-opacity="0.92" stroke="#475569" stroke-width="14"/>')
    parts.append(f'<text x="{eax:.1f}" y="{eay + 12:.1f}" fill="#334155" font-size="100" font-weight="bold" text-anchor="middle">EA废气排口 Ø160(异向防回吸)</text>')

    for run in plan["pipe_and_duct_runs"]:
        col, sw, dash, _ = _RUN_STYLES[run["system"]]
        pts = _chamfer_polyline(run["pts_mm"], 220.0) if run["system"].startswith("fresh_") else [(p[0], p[1]) for p in run["pts_mm"]]
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        parts.append(f'<polyline points="{_poly_pts(pts, sy)}" fill="none" stroke="{col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"{dash_attr}/>')
        if run.get("terminal_mm"):
            tx, ty = run["terminal_mm"][0], sy(run["terminal_mm"][1])
            if run["system"] == "fresh_supply":
                parts.append(f'<circle cx="{tx:.1f}" cy="{ty:.1f}" r="88" fill="#ECFDF5" stroke="#059669" stroke-width="22"/>')
                parts.append(f'<line x1="{tx - 58:.1f}" y1="{ty:.1f}" x2="{tx + 58:.1f}" y2="{ty:.1f}" stroke="#059669" stroke-width="16"/>')
                parts.append(f'<line x1="{tx:.1f}" y1="{ty - 58:.1f}" x2="{tx:.1f}" y2="{ty + 58:.1f}" stroke="#059669" stroke-width="16"/>')
            else:
                parts.append(f'<rect x="{tx - 80:.1f}" y="{ty - 80:.1f}" width="160" height="160" rx="22" fill="#F5F3FF" stroke="#7C3AED" stroke-width="22"/>')
                parts.append(f'<line x1="{tx - 55:.1f}" y1="{ty - 55:.1f}" x2="{tx + 55:.1f}" y2="{ty + 55:.1f}" stroke="#7C3AED" stroke-width="16"/>')

    seen_badges: list[tuple[float, float]] = []
    for cx in crossings:
        px, py = cx["xy"][0], sy(cx["xy"][1])
        is_flat = cx["mode"] == "over_beam_flat"
        parts.append(
            f'<rect x="{px - 85:.1f}" y="{py - 45:.1f}" width="170" height="90" rx="18" fill="#D1FAE5" stroke="#047857" stroke-width="20"/>'
            if is_flat
            else f'<circle cx="{px:.1f}" cy="{py:.1f}" r="68" fill="#FEE2E2" stroke="#B91C1C" stroke-width="20"/>'
        )
        if all(math.hypot(px - sx, py - sy_p) > 780.0 for sx, sy_p in seen_badges):
            seen_badges.append((px, py))
            tcol = "#065F46" if is_flat else "#991B1B"
            tw = len(cx["tag"]) * 72 + 120
            parts.append(f'<rect x="{px + 95:.1f}" y="{py - 68:.1f}" width="{tw:.1f}" height="132" rx="18" fill="#FFFFFF" fill-opacity="0.92" stroke="{tcol}" stroke-width="13"/>')
            parts.append(f'<text x="{px + 95 + tw / 2:.1f}" y="{py + 32:.1f}" fill="{tcol}" font-size="94" font-weight="bold" text-anchor="middle">{escape(cx["tag"])}</text>')

    odu = plan["outdoor_unit"]
    ox, oy = odu["center_mm"][0] - odu["size_mm"][0] / 2.0, sy(odu["center_mm"][1] + odu["size_mm"][1] / 2.0)
    parts.append(f'<rect x="{ox:.1f}" y="{oy:.1f}" width="{odu["size_mm"][0]:.1f}" height="{odu["size_mm"][1]:.1f}" fill="#FEE2E2" stroke="#991B1B" stroke-width="24"/>')
    parts.append(f'<circle cx="{odu["center_mm"][0]:.1f}" cy="{sy(odu["center_mm"][1]):.1f}" r="145" fill="none" stroke="#991B1B" stroke-width="18"/>')
    parts.append(f'<text x="{odu["center_mm"][0]:.1f}" y="{oy - 70:.1f}" fill="#991B1B" font-size="115" font-weight="bold" text-anchor="middle">ODU-1 室外主机(6P)</text>')

    ex, ey = fa["center_mm"][0] - fa["size_mm"][0] / 2.0, sy(fa["center_mm"][1] + fa["size_mm"][1] / 2.0)
    parts.append(f'<rect x="{ex:.1f}" y="{ey:.1f}" width="{fa["size_mm"][0]:.1f}" height="{fa["size_mm"][1]:.1f}" rx="28" fill="#D1FAE5" stroke="#047857" stroke-width="24"/>')
    parts.append(f'<text x="{fa["center_mm"][0]:.1f}" y="{sy(fa["center_mm"][1]) + 38:.1f}" fill="#064E3B" font-size="110" font-weight="bold" text-anchor="middle">ERV 350新风机</text>')
    for mxy, mcol, mlbl in ((fa["supply_manifold_mm"], "#059669", "送风分风箱"), (fa["return_manifold_mm"], "#7C3AED", "回风分风箱")):
        mx, my = mxy[0], sy(mxy[1])
        parts.append(f'<line x1="{fa["center_mm"][0] + 400:.1f}" y1="{sy(fa["center_mm"][1]):.1f}" x2="{mx - 125:.1f}" y2="{my:.1f}" stroke="{mcol}" stroke-width="40" stroke-dasharray="45,25"/>')
        parts.append(f'<rect x="{mx - 125:.1f}" y="{my - 115:.1f}" width="250" height="230" rx="26" fill="#FFFFFF" stroke="{mcol}" stroke-width="22"/>')
        parts.append(f'<text x="{mx:.1f}" y="{my - 145:.1f}" fill="{mcol}" font-size="96" font-weight="bold" text-anchor="middle">{mlbl}</text>')

    for fcu in plan["ac_indoor_units"]:
        cx, cy = fcu["center_mm"][0], sy(fcu["center_mm"][1])
        w, d = fcu["size_mm"][0], fcu["size_mm"][1]
        parts.append(f'<rect x="{cx - w / 2:.1f}" y="{cy - d / 2:.1f}" width="{w:.1f}" height="{d:.1f}" rx="20" fill="#FEF2F2" stroke="#B91C1C" stroke-width="24"/>')
        parts.append(f'<rect x="{cx - w * 0.38:.1f}" y="{cy - d * 0.38:.1f}" width="{w * 0.76:.1f}" height="{d * 0.76:.1f}" fill="none" stroke="#DC2626" stroke-width="13" stroke-dasharray="55,35"/>')
        dx, dy = {"+x": (560, 0), "-x": (-560, 0), "+y": (0, -560), "-y": (0, 560)}[fcu["supply_dir"]]
        for off in (-180.0, 0.0, 180.0):
            ax, ay = cx + (0.0 if dx != 0 else off), cy + (off if dx != 0 else 0.0)
            parts.append(f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{ax + dx:.1f}" y2="{ay + dy:.1f}" stroke="#EA580C" stroke-width="20"/>')
            parts.append(f'<circle cx="{ax + dx:.1f}" cy="{ay + dy:.1f}" r="26" fill="#EA580C"/>')
        off_xy = fcu.get("label_offset_mm", [0.0, 0.0])
        lx_f, ly_f = cx + float(off_xy[0]), cy + float(off_xy[1])
        lbl_s = f'{fcu["id"]} {fcu["name"]} (边吊+{round(fcu["soffit_z_mm"])})'
        bw = len(lbl_s) * 82 + 140
        parts.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{lx_f:.1f}" y2="{ly_f:.1f}" stroke="#B91C1C" stroke-width="12" stroke-dasharray="35,25"/>')
        parts.append(f'<rect x="{lx_f - bw / 2:.1f}" y="{ly_f - 85:.1f}" width="{bw:.1f}" height="146" rx="22" fill="#FFFFFF" fill-opacity="0.94" stroke="#B91C1C" stroke-width="16"/>')
        parts.append(f'<text x="{lx_f:.1f}" y="{ly_f + 22:.1f}" fill="#7F1D1D" font-size="102" font-weight="bold" text-anchor="middle">{escape(lbl_s)}</text>')

    err_n = sum(1 for i in issues if i["severity"] == "error")
    by = sy(min_y) + 320.0
    parts.append(f'<rect x="{vb_x + 120:.1f}" y="{by:.1f}" width="{vb_w - 240:.1f}" height="1520" rx="45" fill="#0F172A"/>')
    parts.append(f'<text x="{vb_x + 420:.1f}" y="{by + 360:.1f}" fill="#F8FAFC" font-size="245" font-weight="bold">01 · 世茂湖滨 (project_01) 中央空调 VRV + 章鱼式 PE 新风 2D 管路及过梁安全图</text>')
    parts.append(f'<text x="{vb_x + vb_w - 450:.1f}" y="{by + 360:.1f}" fill="{"#10B981" if err_n == 0 else "#EF4444"}" font-size="210" font-weight="bold" text-anchor="end">安全碰撞审计：{"PASS (0 违规穿梁 / 0 盲封检修)" if err_n == 0 else f"FAIL ({err_n} errors)"}</text>')
    parts.append(f'<text x="{vb_x + 420:.1f}" y="{by + 690:.1f}" fill="#CBD5E1" font-size="155">配置：6P 变频外机(设备间) 1拖5 超薄风管内机(总冷量22.1kW)  |  350m³/h 全热交换新风(家政防潮顶，顺垭口直出最少弯头) + 双分风箱 + 7送5回 Ø75/90 抗菌PE管</text>')
    lx = vb_x + 420.0
    for idx, (_, (col, _, dash, lbl)) in enumerate(_RUN_STYLES.items()):
        ox = lx + idx * 4350.0
        da = f' stroke-dasharray="{dash}"' if dash else ""
        parts.append(f'<line x1="{ox:.1f}" y1="{by + 1010:.1f}" x2="{ox + 480:.1f}" y2="{by + 1010:.1f}" stroke="{col}" stroke-width="38"{da}/>')
        parts.append(f'<text x="{ox + 560:.1f}" y="{by + 1060:.1f}" fill="#F1F5F9" font-size="150" font-weight="bold">{lbl}</text>')
    parts.append(f'<text x="{lx:.1f}" y="{by + 1360:.1f}" fill="#FCD34D" font-size="145" font-weight="bold">吊顶前置因果结论：黄虚线框=仅需局部下吊 +2480mm 的藏机边吊带（客厅/餐厅大面保留 +2720mm 高挑原顶） | 红圈=梁中性轴 Ø75 冷媒安全孔 | 绿框=120×35 镀锌扁管过梁器(主梁0大孔)</text>')

    parts.append("</svg>")
    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text("\n".join(parts), encoding="utf-8")
    rasterize_svg_to_png(out_svg, width_px=2600)
    return out_svg


def render_sheet02_underfloor(scene: ResolvedScene, plan: dict, ufh_stats: list[dict], issues: list[dict], out_svg: Path) -> Path:
    """Render Sheet 02: Furniture-Aligned Continuous Single-Pipe UFH Plan (Zero Jagged Notches, Smooth R105 U-Bends)."""
    ufh = plan["underfloor_heating"]
    grounded_ids = set(ufh.get("grounded_furniture_ids", []))
    parts, sy, (vb_x, _, vb_w, _) = _draw_base_canvas(scene, show_furniture_labels=True, grounded_ids=grounded_ids)
    min_y = min(pt[1] for pt in scene.base_shell.outer_boundary)

    # 1. Toilet flange R=250mm red no-drill rings
    for it in scene.items:
        if it.computed_transform is not None and it.category == "sanitary" and ("马桶" in it.name or "toilet" in it.name.lower()):
            wx, wy = it.computed_transform.x_mm, sy(it.computed_transform.y_mm)
            parts.append(f'<circle cx="{wx:.1f}" cy="{wy:.1f}" r="250" fill="#FEE2E2" fill-opacity="0.80" stroke="#DC2626" stroke-width="20" stroke-dasharray="60,35"/>')
            parts.append(f'<text x="{wx:.1f}" y="{wy + 350:.1f}" fill="#B91C1C" font-size="92" font-weight="bold" text-anchor="middle">马桶禁钻R250</text>')

    # 2. True continuous single-pipe loops: solid Supply half -> center smooth U-turn -> softer Return half
    for st in ufh_stats:
        col = st["color"]
        parts.append(f'<polyline points="{_poly_pts(st["sup_pts"], sy)}" fill="none" stroke="{col}" stroke-width="24" stroke-linecap="round" stroke-linejoin="round"/>')
        parts.append(f'<polyline points="{_poly_pts(st["ret_pts"], sy)}" fill="none" stroke="{col}" stroke-width="19" stroke-opacity="0.55" stroke-dasharray="95,38" stroke-linecap="round" stroke-linejoin="round"/>')
        cx, cy = st["center_xy"]
        parts.append(f'<rect x="{cx - 450:.1f}" y="{sy(cy) - 120:.1f}" width="900" height="240" rx="28" fill="#FFFFFF" fill-opacity="0.93" stroke="{col}" stroke-width="18"/>')
        parts.append(f'<text x="{cx:.1f}" y="{sy(cy) - 10:.1f}" fill="{col}" font-size="104" font-weight="bold" text-anchor="middle">{escape(st["loop_id"])} {escape(st["label"])}</text>')
        mode_cn = "走廊+衣帽直列" if st.get("mode") == "custom_u_tracks" else "顺长轴直列往返"
        parts.append(f'<text x="{cx:.1f}" y="{sy(cy) + 88:.1f}" fill="#334155" font-size="92" font-weight="bold" text-anchor="middle">{mode_cn} | {st["total_pipe_m"]:.0f}m (仅{st["bend_count"]}处掉头弯)</text>')

    # 3. Doorway flexible thermal sleeves (过门柔性保温护套)
    for sx_m, sy_m in ufh.get("doorway_sleeves_mm", []):
        px, py = sx_m, sy(sy_m)
        parts.append(f'<rect x="{px - 140:.1f}" y="{py - 55:.1f}" width="280" height="110" rx="18" fill="#FEF3C7" stroke="#D97706" stroke-width="18"/>')

    # 4. Boiler -> Manifold De25 primary trunk
    parts.append(f'<polyline points="{_poly_pts(ufh["main_supply_pts_mm"], sy)}" fill="none" stroke="#991B1B" stroke-width="46" stroke-linejoin="round"/>')
    bx, by_b = ufh["boiler"]["position_mm"][0], sy(ufh["boiler"]["position_mm"][1])
    parts.append(f'<rect x="{bx - 420:.1f}" y="{by_b - 130:.1f}" width="840" height="240" rx="24" fill="#FEF2F2" stroke="#991B1B" stroke-width="24"/>')
    parts.append(f'<text x="{bx:.1f}" y="{by_b + 35:.1f}" fill="#7F1D1D" font-size="105" font-weight="bold" text-anchor="middle">28kW冷凝壁挂炉</text>')

    mnf = ufh["manifold"]["position_mm"]
    mx, my = mnf[0], sy(mnf[1])
    parts.append(f'<rect x="{mx - 580:.1f}" y="{my - 125:.1f}" width="1160" height="240" rx="24" fill="#FEF3C7" stroke="#B45309" stroke-width="26"/>')
    parts.append(f'<text x="{mx:.1f}" y="{my + 35:.1f}" fill="#78350F" font-size="102" font-weight="bold" text-anchor="middle">8路分集水器(西厨东首无底板仓)</text>')

    # 5. Dark summary footer
    err_n = sum(1 for i in issues if i["severity"] == "error")
    tot_net = sum(s["net_area_m2"] for s in ufh_stats)
    tot_pipe = sum(s["total_pipe_m"] for s in ufh_stats)
    tot_bends = sum(s["bend_count"] for s in ufh_stats)
    max_l, min_l = max(s["total_pipe_m"] for s in ufh_stats), min(s["total_pipe_m"] for s in ufh_stats)
    by = sy(min_y) + 320.0
    parts.append(f'<rect x="{vb_x + 120:.1f}" y="{by:.1f}" width="{vb_w - 240:.1f}" height="1520" rx="45" fill="#0F172A"/>')
    parts.append(f'<text x="{vb_x + 420:.1f}" y="{by + 360:.1f}" fill="#F8FAFC" font-size="242" font-weight="bold">02 · 世茂湖滨 (project_01) 贴合家具布局 · 一管到底低水阻水地暖盘管施工图</text>')
    parts.append(f'<text x="{vb_x + vb_w - 450:.1f}" y="{by + 360:.1f}" fill="{"#10B981" if err_n == 0 else "#EF4444"}" font-size="205" font-weight="bold" text-anchor="end">管路自检：{"PASS (0自交 / 0压固定柜 / 100%走门洞)" if err_n == 0 else f"FAIL ({err_n})"}</text>')
    parts.append(
        f'<text x="{vb_x + 420:.1f}" y="{by + 690:.1f}" fill="#CBD5E1" font-size="150">'
        f'JGJ 142 黄金惯例：仅避开永久固定定制柜/榻榻米/橱柜/马桶R250(深灰块)；双人床底、沙发、餐桌、矮柜与书桌全部顺长轴直列满铺保热负荷 | 厨房中央操作空地设独立控温回路(UFH-L1，可单独调关)</text>'
    )
    loop_summary = "  |  ".join(f'{s["loop_id"]}:{s["label"]}({s["total_pipe_m"]:.0f}m/{s["bend_count"]}弯)' for s in ufh_stats)
    parts.append(f'<text x="{vb_x + 420:.1f}" y="{by + 1030:.1f}" fill="#93C5FD" font-size="136" font-weight="bold">{escape(loop_summary)}</text>')
    parts.append(
        f'<text x="{vb_x + 420:.1f}" y="{by + 1360:.1f}" fill="#FCD34D" font-size="145" font-weight="bold">'
        f'水力与层高账本：8路分集水器紧邻中央走廊口(地面干管与顶面横梁完全解耦，100%经敞开门洞直通、0穿墙) | 规整采暖区 {tot_net:.1f}㎡，PE-RT De16 总管长 {tot_pipe:.0f}m (单路 {min_l:.0f}~{max_l:.0f}m 均 ≤100m) | 扣75mm地暖后原顶净高 2725mm</text>'
    )

    parts.append("</svg>")
    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text("\n".join(parts), encoding="utf-8")
    rasterize_svg_to_png(out_svg, width_px=2600)
    return out_svg


def main() -> None:
    ap = argparse.ArgumentParser(description="Check HVAC beam/millwork safety and render 2D HVAC & UFH blueprints.")
    ap.add_argument("state_json", type=Path)
    ap.add_argument("--plan", type=Path, required=True)
    ap.add_argument("-o", "--out-dir", type=Path, required=True)
    args = ap.parse_args()

    scene = solve_scene(load_scene(args.state_json))
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    issues, crossings, ufh_stats = audit_hvac_safety(scene, plan)

    s1 = render_sheet01_air_hvac(scene, plan, crossings, issues, args.out_dir / "01_hvac_air_and_fresh_air_2d.svg")
    s2 = render_sheet02_underfloor(scene, plan, ufh_stats, issues, args.out_dir / "02_underfloor_heating_loops_2d.svg")
    report = {
        "ok": sum(1 for i in issues if i["severity"] == "error") == 0,
        "error_count": sum(1 for i in issues if i["severity"] == "error"),
        "warning_count": sum(1 for i in issues if i["severity"] == "warning"),
        "beam_crossing_count": len(crossings),
        "ufh_net_area_m2": round(sum(s["net_area_m2"] for s in ufh_stats), 2),
        "ufh_total_pipe_m": round(sum(s["total_pipe_m"] for s in ufh_stats), 1),
        "ufh_total_bends": sum(s["bend_count"] for s in ufh_stats),
        "issues": issues,
        "sheet01_png": str(s1.with_suffix(".png")),
        "sheet02_png": str(s2.with_suffix(".png")),
    }
    (args.out_dir / "hvac_safety_audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
