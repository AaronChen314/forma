"""2D MEP chase-groove & conduit/pipe routing blueprint renderer (`mep_layout_2d.svg` / `.png`)."""

from __future__ import annotations

import math
from html import escape
from pathlib import Path

from shapely.geometry import Polygon

from forma.dwg.cad_svg import rasterize_svg_to_png
from forma.schema_ext import MepPoint
from forma.spatial.geom import door_swing_polygon, item_polygon, wall_polygon
from forma.spatial.mep_geom import resolve_mep_geometry
from forma.spatial.solver import ResolvedScene

_SYS_STYLE: dict[str, tuple[str, int, str]] = {
    "power": ("#DC2626", 28, "强电动力"),
    "light": ("#D97706", 22, "照明控制"),
    "weak": ("#2563EB", 24, "弱电星形"),
    "cold": ("#0D9488", 26, "给水冷水"),
    "hot": ("#DB2777", 26, "给水热水"),
    "drain": ("#334155", 42, "重力排水"),
}
_LIGHT_KINDS = {"light", "pendant", "downlight", "spot", "wall_lamp", "strip", "track", "linear"}
_SWITCH_KINDS = {"switch1", "switch2", "switch3", "dimmer"}


def _poly_pts(coords, sy) -> str:
    return " ".join(f"{float(x):.1f},{sy(float(y)):.1f}" for x, y in coords)


def _draw_mep_point_svg(pt: MepPoint, sy) -> list[str]:
    x, y = pt.position_mm[0], sy(pt.position_mm[1])
    if pt.kind == "panel":
        return [
            f'<rect x="{x - 160:.1f}" y="{y - 85:.1f}" width="320" height="170" fill="#FEE2E2" stroke="#B91C1C" stroke-width="20"/>',
            f'<line x1="{x - 160:.1f}" y1="{y + 85:.1f}" x2="{x + 160:.1f}" y2="{y - 85:.1f}" stroke="#B91C1C" stroke-width="16"/>',
            f'<text x="{x:.1f}" y="{y - 115:.1f}" fill="#991B1B" font-size="115" font-weight="bold" text-anchor="middle">强电箱</text>',
        ]
    if pt.kind == "weak_panel":
        return [
            f'<rect x="{x - 150:.1f}" y="{y - 80:.1f}" width="300" height="160" fill="#DBEAFE" stroke="#1D4ED8" stroke-width="20"/>',
            f'<text x="{x:.1f}" y="{y - 110:.1f}" fill="#1E40AF" font-size="110" font-weight="bold" text-anchor="middle">弱电箱</text>',
        ]
    if pt.kind in _LIGHT_KINDS:
        return [
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="65" fill="#FEF3C7" stroke="#D97706" stroke-width="18"/>',
            f'<line x1="{x - 90:.1f}" y1="{y:.1f}" x2="{x + 90:.1f}" y2="{y:.1f}" stroke="#D97706" stroke-width="15"/>',
            f'<line x1="{x:.1f}" y1="{y - 90:.1f}" x2="{x:.1f}" y2="{y + 90:.1f}" stroke="#D97706" stroke-width="15"/>',
        ]
    if pt.kind in _SWITCH_KINDS:
        return [
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="48" fill="#F59E0B" stroke="#92400E" stroke-width="16"/>',
            f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{x + 90:.1f}" y2="{y - 90:.1f}" stroke="#92400E" stroke-width="18"/>',
        ]
    if pt.kind in {"net", "tv", "ap", "smoke"}:
        col = "#2563EB" if pt.kind != "smoke" else "#EA580C"
        return [f'<rect x="{x - 48:.1f}" y="{y - 48:.1f}" width="96" height="96" rx="16" fill="#EFF6FF" stroke="{col}" stroke-width="18"/>']
    if pt.kind in {"cold", "water_in"}:
        return [f'<polygon points="{x:.1f},{y - 62:.1f} {x + 62:.1f},{y:.1f} {x:.1f},{y + 62:.1f} {x - 62:.1f},{y:.1f}" fill="#CCFBF1" stroke="#0F766E" stroke-width="18"/>']
    if pt.kind in {"hot", "water_heater"}:
        return [f'<polygon points="{x:.1f},{y - 62:.1f} {x + 62:.1f},{y:.1f} {x:.1f},{y + 62:.1f} {x - 62:.1f},{y:.1f}" fill="#FCE7F3" stroke="#BE185D" stroke-width="18"/>']
    if pt.kind == "drain":
        return [
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="58" fill="#F1F5F9" stroke="#334155" stroke-width="18"/>',
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="24" fill="#334155"/>',
        ]
    if pt.kind == "gas":
        return [
            f'<polygon points="{x:.1f},{y - 75:.1f} {x + 70:.1f},{y + 55:.1f} {x - 70:.1f},{y + 55:.1f}" fill="#FEF08A" stroke="#CA8A04" stroke-width="20"/>',
            f'<text x="{x + 85:.1f}" y="{y + 30:.1f}" fill="#A16207" font-size="100" font-weight="bold">燃气(只读)</text>',
        ]
    return [f'<rect x="{x - 46:.1f}" y="{y - 46:.1f}" width="92" height="92" fill="#FEE2E2" stroke="#DC2626" stroke-width="18"/>']


def render_mep_layout_svg(scene: ResolvedScene, out_svg: Path) -> Path | None:
    """Render dedicated color-coded 2D MEP groove & routing blueprint (`mep_layout_2d.svg` + `.png`)."""
    mep = scene.variant.mep
    if mep is None or (not mep.points and not mep.runs and not mep.grooves):
        return None
    out_svg.parent.mkdir(parents=True, exist_ok=True)
    geom = resolve_mep_geometry(scene)

    xs = [pt[0] for pt in scene.base_shell.outer_boundary]
    ys = [pt[1] for pt in scene.base_shell.outer_boundary]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    pad = 900.0
    vb_x, vb_y = min_x - pad, min_y - pad
    vb_w, vb_h = max(1200.0, max_x - min_x + 2 * pad), max(1200.0, max_y - min_y + 2 * pad + 950.0)
    sy = lambda y: max_y - (y - min_y)  # noqa: E731

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb_x:.1f} {vb_y:.1f} {vb_w:.1f} {vb_h:.1f}" '
        f'width="1600" height="{max(900, int(1600 * vb_h / vb_w))}" style="font-family:sans-serif">',
        f'<rect x="{vb_x:.1f}" y="{vb_y:.1f}" width="{vb_w:.1f}" height="{vb_h:.1f}" fill="#FAFAFA"/>',
    ]

    # 1. Muted architectural base shell + ghost furniture outlines
    for room in scene.rooms:
        rpoly = Polygon(room.polygon)
        parts.append(f'<polygon points="{_poly_pts(room.polygon, sy)}" fill="#F1F5F9" fill-opacity="0.55" stroke="#CBD5E1" stroke-width="10"/>')
        rp = rpoly.representative_point()
        parts.append(f'<text x="{rp.x:.1f}" y="{sy(rp.y):.1f}" fill="#94A3B8" font-size="145" font-weight="bold" text-anchor="middle">{escape(room.name)}</text>')
    for wall in scene.active_walls:
        wfill = "#CBD5E1" if wall.load_bearing else "#E2E8F0"
        parts.append(f'<polygon points="{_poly_pts(list(wall_polygon(wall).exterior.coords)[:-1], sy)}" fill="{wfill}" stroke="#94A3B8" stroke-width="12"/>')
    wmap = {w.id: w for w in scene.active_walls}
    for op in scene.active_openings:
        if op.wall_id in wmap and (sp := door_swing_polygon(op, wmap[op.wall_id])) is not None:
            parts.append(f'<polygon points="{_poly_pts(list(sp.exterior.coords)[:-1], sy)}" fill="none" stroke="#CBD5E1" stroke-width="12" stroke-dasharray="60,50"/>')
    for item in scene.items:
        if item.computed_transform is not None:
            parts.append(f'<polygon points="{_poly_pts(list(item_polygon(item).exterior.coords)[:-1], sy)}" fill="#FFFFFF" fill-opacity="0.42" stroke="#CBD5E1" stroke-width="11" stroke-dasharray="70,45"/>')
    for obs in scene.base_shell.fixed_obstacles:
        ox, oy = obs.center[0] - obs.width_mm / 2.0, sy(obs.center[1] + obs.depth_mm / 2.0)
        if obs.kind in {"pipe", "shaft"}:
            parts.append(f'<rect x="{ox:.1f}" y="{oy:.1f}" width="{obs.width_mm:.1f}" height="{obs.depth_mm:.1f}" fill="#334155" stroke="#0F172A" stroke-width="18"/>')

    # 2. Groove-First Layer: Dark chase trenches on walls & floors
    for wg in geom.wall_grooves:
        parts.append(f'<polygon id="grv_{wg.id}" points="{_poly_pts(wg.trench_poly_2d, sy)}" fill="#1E293B" fill-opacity="0.82" stroke="#0F172A" stroke-width="14"/>')
    for fg in geom.floor_grooves:
        parts.append(f'<polyline id="fgrv_{fg.id}" points="{_poly_pts(fg.pts_mm, sy)}" fill="none" stroke="#475569" stroke-width="{max(42.0, fg.width_mm * 1.1):.1f}" stroke-opacity="0.45" stroke-linecap="square"/>')

    # 3. Conduit & Pipe Runs (dashed for ceiling runs, solid/dash-dot for floor runs)
    for run in mep.runs:
        col, sw, _ = _SYS_STYLE.get(run.system, ("#DC2626", 26, run.system))
        dash = ' stroke-dasharray="130,42,26,42"' if run.system == "weak" else (' stroke-dasharray="95,48"' if run.routing == "ceiling" else "")
        pts2d = [(p[0], p[1]) for p in run.pts_3d_mm]
        dedup = [pts2d[0], *[p for i, p in enumerate(pts2d[1:], 1) if math.hypot(p[0] - pts2d[i - 1][0], p[1] - pts2d[i - 1][1]) > 5.0]]
        if len(dedup) >= 2:
            parts.append(f'<polyline id="run_{run.id}" points="{_poly_pts(dedup, sy)}" fill="none" stroke="{col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"{dash}/>')
            if run.system == "drain":
                ax, ay = dedup[-2][0], sy(dedup[-2][1])
                bx, by = dedup[-1][0], sy(dedup[-1][1])
                dl = math.hypot(bx - ax, by - ay) or 1.0
                ux, uy = (bx - ax) / dl, (by - ay) / dl
                p_l = (bx - ux * 130 - uy * 65, by - uy * 130 + ux * 65)
                p_r = (bx - ux * 130 + uy * 65, by - uy * 130 - ux * 65)
                parts.append(f'<polygon points="{bx:.1f},{by:.1f} {p_l[0]:.1f},{p_l[1]:.1f} {p_r[0]:.1f},{p_r[1]:.1f}" fill="#334155"/>')

    # 4. Switch-to-light subtle control links (when no explicit light run already connects them) + Bridge Crossings
    pt_map = {p.id: p for p in mep.points}
    if not any(r.system == "light" for r in mep.runs):
        for sw_p in [p for p in mep.points if p.kind in _SWITCH_KINDS]:
            for lid in sw_p.links:
                if (tgt := pt_map.get(lid)) is not None:
                    parts.append(f'<line x1="{sw_p.position_mm[0]:.1f}" y1="{sy(sw_p.position_mm[1]):.1f}" x2="{tgt.position_mm[0]:.1f}" y2="{sy(tgt.position_mm[1]):.1f}" stroke="#F59E0B" stroke-width="15" stroke-dasharray="60,55"/>')
    for cx in geom.crossings:
        px, py = cx.point_3d_mm[0], sy(cx.point_3d_mm[1])
        bcol = "#7C3AED" if cx.foil_shield else "#475569"
        parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="72" fill="#FFFFFF" fill-opacity="0.85" stroke="{bcol}" stroke-width="18"/>')

    # 5. Terminal Point Symbols
    for pt in mep.points:
        parts.extend(_draw_mep_point_svg(pt, sy))

    # 6. Legend & Pure Physical Quantity Summary Strip
    grv_m = (sum(g.length_mm for g in geom.wall_grooves) + sum(g.length_mm for g in geom.floor_grooves)) / 1000.0
    pipe_m = sum(geom.run_lengths_mm.values()) / 1000.0
    foil_n = sum(1 for c in geom.crossings if c.foil_shield)
    ly = sy(min_y) + 360.0
    parts.append(
        f'<text x="{min_x:.1f}" y="{ly:.1f}" fill="#0F172A" font-size="185" font-weight="bold">'
        f'{escape(scene.variant.variant_id)} · 水电开槽与三维干支管路总平图 | 回路:{len(mep.circuits)} 点位:{len(mep.points)} '
        f'净开槽:{grv_m:.1f}m 管线总长:{pipe_m:.1f}m 过桥/锡箔屏蔽:{len(geom.crossings)}/{foil_n}处</text>'
    )
    lx = min_x
    for idx_l, (_, (col, _, lbl)) in enumerate(_SYS_STYLE.items()):
        ox = lx + idx_l * 1350.0
        parts.append(f'<line x1="{ox:.1f}" y1="{ly + 235:.1f}" x2="{ox + 300:.1f}" y2="{ly + 235:.1f}" stroke="{col}" stroke-width="34"/>')
        parts.append(f'<text x="{ox + 355:.1f}" y="{ly + 280:.1f}" fill="#334155" font-size="135" font-weight="bold">{lbl}</text>')
    parts.append(
        f'<rect x="{lx:.1f}" y="{ly + 415:.1f}" width="220" height="80" fill="#1E293B" fill-opacity="0.85"/>'
        f'<text x="{lx + 280:.1f}" y="{ly + 485:.1f}" fill="#475569" font-size="128">'
        f'深灰块=墙地开槽  |  实线=走地走廊  |  虚线=走顶吊卡  |  点划线=弱电星形直达  |  紫圈=强弱电正交过桥+300mm锡箔屏蔽</text>'
    )

    parts.append("</svg>")
    out_svg.write_text("\n".join(parts), encoding="utf-8")
    rasterize_svg_to_png(out_svg, width_px=2400)
    return out_svg
