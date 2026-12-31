"""Sheet 06 / 07 MEP (electrical, weak-current, chase grooves & plumbing/drainage) DXF exporter."""

from __future__ import annotations

import math

import ezdxf

from forma.schema import MepPoint
from forma.spatial.mep_geom import resolve_mep_geometry
from forma.spatial.solver import ResolvedScene

MEP_SHEET_TITLE = "06_水电点位与回路图"
MEP_ELEC_SHEET_TITLE = "06_强弱电配线与开槽图"
MEP_PLUMB_SHEET_TITLE = "07_给排水冷热与排污走向图"

_MEP_LAYERS: dict[str, tuple[int, str | None, int]] = {
    "E-MEP-GROOVE": (8, None, 35),
    "E-MEP-POWER": (1, None, 25),
    "E-MEP-LIGHT": (30, "DASHED", 18),
    "E-MEP-WEAK": (5, None, 18),
    "P-MEP-COLD": (4, None, 25),
    "P-MEP-HOT": (6, None, 25),
    "P-MEP-DRAIN": (34, "DASHED", 35),
}
_LIGHT_KINDS = {"light", "pendant", "downlight", "spot", "wall_lamp", "strip", "track", "linear"}
_SWITCH_KINDS = {"switch1", "switch2", "switch3", "dimmer"}
_WEAK_KINDS = {"net", "tv", "ap", "smoke", "weak_panel"}
_PLUMB_POINT_KINDS = {"water_in", "water_heater", "cold", "hot", "drain", "gas"}
_RUN_LAYERS = {
    "power": "E-MEP-POWER",
    "light": "E-MEP-LIGHT",
    "weak": "E-MEP-WEAK",
    "cold": "P-MEP-COLD",
    "hot": "P-MEP-HOT",
    "drain": "P-MEP-DRAIN",
}
_KIND_TAGS: dict[str, str] = {
    "light": "主灯", "pendant": "吊灯", "downlight": "筒灯", "spot": "射灯", "wall_lamp": "壁灯",
    "strip": "灯带", "track": "轨道灯", "linear": "线性灯", "switch1": "单开", "switch2": "双控",
    "switch3": "三开", "dimmer": "调光", "socket": "五孔", "socket_usb": "USB插", "socket_wp": "防水插",
    "socket_16a": "16A", "socket_ac": "空调插", "socket_hood": "烟机插", "socket_floor": "地插",
    "socket_ev": "充电桩", "net": "网口", "tv": "电视", "ap": "无线AP", "smoke": "烟感", "panel": "强电箱",
    "weak_panel": "弱电箱", "water_in": "总水阀", "water_heater": "热水器", "cold": "冷水", "hot": "热水",
    "drain": "地漏", "gas": "燃气(只读)",
}


def mep_sheet_titles(scene: ResolvedScene) -> list[str]:
    """Return `[]` when no MEP, `[06]` for point-only MEP, or `[06_强弱电, 07_给排水]` when routed."""
    mep = scene.variant.mep
    if mep is None or (not mep.points and not mep.circuits and not mep.runs and not mep.grooves):
        return []
    if mep.runs:
        return [MEP_ELEC_SHEET_TITLE, MEP_PLUMB_SHEET_TITLE]
    return [MEP_SHEET_TITLE]


def setup_mep_layers(doc: ezdxf.document.Drawing) -> None:
    """Register standard MEP DXF layers with system colors and lineweights."""
    for lname, (col, lt, lw) in _MEP_LAYERS.items():
        if lname not in doc.layers:
            attrs: dict[str, object] = {"color": col, "lineweight": lw}
            if lt:
                attrs["linetype"] = lt
            doc.layers.add(lname, **attrs)


def _layer_for_point(pt: MepPoint) -> str:
    if pt.kind in _LIGHT_KINDS or pt.kind in _SWITCH_KINDS:
        return "E-MEP-LIGHT"
    if pt.kind in _WEAK_KINDS:
        return "E-MEP-WEAK"
    if pt.kind in {"cold", "water_in"}:
        return "P-MEP-COLD"
    if pt.kind in {"hot", "water_heater", "gas"}:
        return "P-MEP-HOT"
    if pt.kind == "drain":
        return "P-MEP-DRAIN"
    return "E-MEP-POWER"


def _draw_point_symbol(msp, pt: MepPoint, dx: float) -> None:
    lay = _layer_for_point(pt)
    x, y = pt.position_mm[0] + dx, pt.position_mm[1]
    if pt.pts_mm and len(pt.pts_mm) >= 2:
        msp.add_lwpolyline([(p[0] + dx, p[1]) for p in pt.pts_mm], close=False, dxfattribs={"layer": lay})
    elif pt.kind in _LIGHT_KINDS:
        msp.add_circle((x, y), radius=55.0, dxfattribs={"layer": lay})
        msp.add_line((x - 75.0, y), (x + 75.0, y), dxfattribs={"layer": lay})
        msp.add_line((x, y - 75.0), (x, y + 75.0), dxfattribs={"layer": lay})
    elif pt.kind in _SWITCH_KINDS:
        msp.add_circle((x, y), radius=42.0, dxfattribs={"layer": lay})
        msp.add_line((x, y), (x + 95.0, y + 95.0), dxfattribs={"layer": lay})
    elif pt.kind in {"panel", "weak_panel"}:
        hw, hh = 180.0, 90.0
        box_pts = [(x - hw, y - hh), (x + hw, y - hh), (x + hw, y + hh), (x - hw, y + hh)]
        msp.add_lwpolyline(box_pts, close=True, dxfattribs={"layer": lay})
        msp.add_line(box_pts[0], box_pts[2], dxfattribs={"layer": lay})
    elif pt.kind in _PLUMB_POINT_KINDS:
        r = 55.0
        msp.add_lwpolyline([(x, y - r), (x + r, y), (x, y + r), (x - r, y)], close=True, dxfattribs={"layer": lay})
    else:
        r = 50.0
        msp.add_lwpolyline([(x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r)], close=True, dxfattribs={"layer": lay})
        msp.add_line((x - r, y), (x + r, y), dxfattribs={"layer": lay})

    tag = pt.label or _KIND_TAGS.get(pt.kind, pt.kind)
    cid = f"[{pt.circuit_id}]" if pt.circuit_id else ""
    h_tag = f" H+{round(pt.z_mm)}" if pt.kind not in _LIGHT_KINDS else ""
    msp.add_text(f"{tag}{cid}{h_tag}", height=82.0, dxfattribs={"layer": "A-ANNO", "insert": (x + 70.0, y + 40.0)})


def _draw_circuit_table(msp, scene: ResolvedScene, bbox: tuple[float, float, float, float], dx: float, systems: set[str], heading: str) -> None:
    mep = scene.variant.mep
    assert mep is not None
    _, _, max_x, max_y = bbox
    tx, ty, row_h = dx + max_x + 480.0, max_y, 260.0
    msp.add_text(heading, height=170.0, dxfattribs={"layer": "A-ANNO", "insert": (tx, ty + 60.0)})
    msp.add_text("回路  系统    规格/管径      断路器       走法  点位", height=110.0, dxfattribs={"layer": "A-ANNO", "insert": (tx, ty - row_h)})
    rows = [c for c in mep.circuits if c.system in systems]
    for idx, cir in enumerate(rows, start=2):
        cnt = sum(1 for p in mep.points if p.circuit_id == cir.id)
        route_cn = "走顶" if cir.routing == "ceiling" else "走地"
        spec_s = cir.conduit_spec or cir.wire_spec
        row_txt = f"{cir.id:<5} {cir.system:<7} {spec_s:<14} {cir.breaker_spec:<12} {route_cn}  {cnt:>2}"
        msp.add_text(row_txt, height=105.0, dxfattribs={"layer": "A-ANNO", "insert": (tx, ty - idx * row_h)})


def draw_mep_sheet(msp, scene: ResolvedScene, bbox: tuple[float, float, float, float], dx: float) -> None:
    """Render legacy single-sheet MEP point symbols, switch links, and circuit table when `mep.runs` is empty."""
    mep = scene.variant.mep
    if mep is None:
        return
    pt_map = {p.id: p for p in mep.points}
    for pt in mep.points:
        _draw_point_symbol(msp, pt, dx)
    for pt in mep.points:
        if pt.kind not in _SWITCH_KINDS:
            continue
        sx, sy = pt.position_mm[0] + dx, pt.position_mm[1]
        for lid in pt.links:
            if (target := pt_map.get(lid)) is not None:
                msp.add_line((sx, sy), (target.position_mm[0] + dx, target.position_mm[1]), dxfattribs={"layer": "E-MEP-LIGHT"})
    _draw_circuit_table(msp, scene, bbox, dx, {"power", "light", "weak", "cold", "hot", "drain"}, "配电与水路回路表")


def draw_routed_mep_sheets(msp, scene: ResolvedScene, bbox: tuple[float, float, float, float], dx_elec: float, dx_plumb: float) -> None:
    """Render Sheet 06 (Strong/Weak Electrical + Chase Grooves) and Sheet 07 (Hot/Cold Supply + Sloped Drainage)."""
    mep = scene.variant.mep
    if mep is None:
        return
    geom = resolve_mep_geometry(scene)
    elec_sys = {"power", "light", "weak"}
    plumb_sys = {"cold", "hot", "drain"}

    # Grooves on Sheet 06 (and plumbing wall grooves on Sheet 07)
    plumb_gids = {gid for r in mep.runs if r.system in plumb_sys for gid in r.groove_ids}
    elec_gids = {gid for r in mep.runs if r.system in elec_sys for gid in r.groove_ids}
    for wg in geom.wall_grooves:
        if wg.id in elec_gids or wg.id not in plumb_gids:
            msp.add_lwpolyline([(x + dx_elec, y) for x, y in wg.trench_poly_2d], close=True, dxfattribs={"layer": "E-MEP-GROOVE"})
        if wg.id in plumb_gids:
            msp.add_lwpolyline([(x + dx_plumb, y) for x, y in wg.trench_poly_2d], close=True, dxfattribs={"layer": "E-MEP-GROOVE"})
    for fg in geom.floor_grooves:
        msp.add_lwpolyline([(x + dx_elec, y) for x, y in fg.pts_mm], close=False, dxfattribs={"layer": "E-MEP-GROOVE"})

    # Pipe shafts on Sheet 07
    for obs in scene.base_shell.fixed_obstacles:
        if obs.kind in {"pipe", "shaft"}:
            cx, cy = obs.center[0] + dx_plumb, obs.center[1]
            hw, hd = obs.width_mm / 2.0, obs.depth_mm / 2.0
            msp.add_lwpolyline([(cx - hw, cy - hd), (cx + hw, cy - hd), (cx + hw, cy + hd), (cx - hw, cy + hd)], close=True, dxfattribs={"layer": "P-MEP-DRAIN"})
            msp.add_text(f"立管:{obs.id}", height=90.0, dxfattribs={"layer": "A-ANNO", "insert": (cx + hw + 40.0, cy)})

    for pt in mep.points:
        _draw_point_symbol(msp, pt, dx_plumb if pt.kind in _PLUMB_POINT_KINDS else dx_elec)

    for run in mep.runs:
        dx = dx_elec if run.system in elec_sys else dx_plumb
        lay = _RUN_LAYERS.get(run.system, "E-MEP-POWER")
        pts2d = [(p[0] + dx, p[1]) for p in run.pts_3d_mm]
        dedup = [pts2d[0], *[p for i, p in enumerate(pts2d[1:], 1) if math.hypot(p[0] - pts2d[i - 1][0], p[1] - pts2d[i - 1][1]) > 5.0]]
        if len(dedup) >= 2:
            msp.add_lwpolyline(dedup, close=False, dxfattribs={"layer": lay})
            mx, my = (dedup[0][0] + dedup[-1][0]) / 2.0, (dedup[0][1] + dedup[-1][1]) / 2.0
            tag = f"{run.circuit_id}:{run.conduit_spec}" + (" i>=2.6%" if run.system == "drain" else "")
            msp.add_text(tag, height=78.0, dxfattribs={"layer": "A-ANNO", "insert": (mx + 45.0, my + 45.0)})

    for cx in geom.crossings:
        msp.add_circle((cx.point_3d_mm[0] + dx_elec, cx.point_3d_mm[1]), radius=75.0, dxfattribs={"layer": "E-MEP-WEAK"})

    _draw_circuit_table(msp, scene, bbox, dx_elec, elec_sys, "强弱电配电与开槽回路表")
    _draw_circuit_table(msp, scene, bbox, dx_plumb, plumb_sys, "给排水冷热与排污回路表")
