"""Thin deterministic 3D geometry resolver for MEP wall/floor grooves, 86-box pockets, and pipe crossings."""

from __future__ import annotations

import math

from pydantic import BaseModel
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, Polygon, box

from forma.schema_ext import MepGroove, MepPoint, MepRun
from forma.spatial.geom import _wall_normal_bounds, inward_wall_normal, wall_polygon, wall_unit_vectors
from forma.spatial.solver import ResolvedScene

_WALL_BOX_KINDS = {
    "switch1", "switch2", "switch3", "dimmer",
    "socket", "socket_usb", "socket_wp", "socket_16a", "socket_ac", "socket_hood", "socket_ev",
    "net", "tv", "panel", "weak_panel",
}
_SYS_PRIORITY = {"drain": 0, "cold": 1, "hot": 1, "power": 2, "light": 2, "weak": 3}


class ResolvedWallGroove(BaseModel):
    """3D wall chase cut box, recessed liner, and Shapely 2D footprint resolved from 1D `(wall_id, u, z)`."""

    id: str
    wall_id: str
    room_id: str
    u_min_mm: float
    u_max_mm: float
    z_min_mm: float
    z_max_mm: float
    width_mm: float
    depth_mm: float
    length_mm: float
    horiz_span_mm: float
    face_sign: float
    rot_deg: float
    cut_center_mm: tuple[float, float, float]
    cut_size_mm: tuple[float, float, float]
    liner_center_mm: tuple[float, float, float]
    liner_size_mm: tuple[float, float, float]
    cut_poly_2d: list[tuple[float, float]]
    trench_poly_2d: list[tuple[float, float]]


class ResolvedFloorGroove(BaseModel):
    """Resolved floor chase polyline and net length."""

    id: str
    room_id: str
    pts_mm: list[tuple[float, float]]
    width_mm: float
    depth_mm: float
    length_mm: float


class ResolvedBoxPocket(BaseModel):
    """Resolved 3D wall recess pocket for 86-type junction boxes and distribution panels."""

    point_id: str
    kind: str
    wall_id: str
    room_id: str
    z_min_mm: float
    z_max_mm: float
    rot_deg: float
    cut_center_mm: tuple[float, float, float]
    cut_size_mm: tuple[float, float, float]
    box_center_mm: tuple[float, float, float]
    box_size_mm: tuple[float, float, float]
    cut_poly_2d: list[tuple[float, float]]


class BridgeCrossing(BaseModel):
    """Same-level conduit/pipe intersection where `over_run_id` arches +24mm over `under_run_id`."""

    over_run_id: str
    under_run_id: str
    point_3d_mm: tuple[float, float, float]
    foil_shield: bool = False


class ResolvedMepGeometry(BaseModel):
    """Complete deterministic geometric breakdown of `VariantState.mep`."""

    wall_grooves: list[ResolvedWallGroove]
    floor_grooves: list[ResolvedFloorGroove]
    box_pockets: list[ResolvedBoxPocket]
    crossings: list[BridgeCrossing]
    run_lengths_mm: dict[str, float]
    bends_90_by_run: dict[str, int]
    bends_45_by_run: dict[str, int]


def _oriented_rect_coords(cx: float, cy: float, sx: float, sy: float, rot_deg: float) -> list[tuple[float, float]]:
    rect = translate(rotate(box(-sx / 2.0, -sy / 2.0, sx / 2.0, sy / 2.0), rot_deg, origin=(0.0, 0.0)), xoff=cx, yoff=cy)
    return [(round(float(x), 2), round(float(y), 2)) for x, y in list(rect.exterior.coords)[:-1]]


def _wall_skin_frame(wall, room_poly: Polygon) -> tuple[float, float, float, float, float, float, float]:
    wlen, ux, uy, lnx, lny = wall_unit_vectors(wall)
    inx, iny = inward_wall_normal(wall, room_poly)
    face_sign = 1.0 if (inx * lnx + iny * lny) >= 0.0 else -1.0
    pos_n, neg_n = _wall_normal_bounds(wall)
    face_off = pos_n if face_sign > 0.0 else (-neg_n)
    rot_deg = math.degrees(math.atan2(uy, ux))
    return wlen, ux, uy, inx, iny, face_sign, face_off if abs(rot_deg) >= 0.0 else face_off


def _resolve_one_wall_groove(g: MepGroove, wmap: dict, rpolys: dict[str, Polygon]) -> ResolvedWallGroove:
    if not g.wall_id or g.wall_id not in wmap:
        raise ValueError(f"MepGroove '{g.id}' (host='wall') requires valid active wall_id, got '{g.wall_id}'")
    if g.u0_mm is None or g.u1_mm is None:
        raise ValueError(f"MepGroove '{g.id}' (host='wall') requires u0_mm and u1_mm along wall '{g.wall_id}'")
    wall, rpoly = wmap[g.wall_id], rpolys[g.room_id]
    wlen, ux, uy, inx, iny, face_sign, face_off = _wall_skin_frame(wall, rpoly)
    rot_deg = round(math.degrees(math.atan2(uy, ux)), 3)
    if max(g.u0_mm, g.u1_mm) > wlen + 5.0:
        raise ValueError(f"MepGroove '{g.id}' u-range [{g.u0_mm}, {g.u1_mm}] exceeds wall '{wall.id}' length {wlen:.1f}mm")
    if g.depth_mm >= wall.thickness_mm - 10.0:
        raise ValueError(f"MepGroove '{g.id}' depth {g.depth_mm}mm pierces wall '{wall.id}' thickness {wall.thickness_mm}mm")

    du, dz = abs(g.u1_mm - g.u0_mm), abs(g.z1_mm - g.z0_mm)
    length_mm = round(math.hypot(du, dz), 2)
    if length_mm < 10.0:
        raise ValueError(f"MepGroove '{g.id}' has degenerate length {length_mm}mm")
    u_mid, z_mid = (g.u0_mm + g.u1_mm) / 2.0, (g.z0_mm + g.z1_mm) / 2.0
    u_span, z_span = round(max(g.width_mm, du), 2), round(max(g.width_mm, dz), 2)
    u_min = round(max(0.0, u_mid - u_span / 2.0), 2)
    u_max = round(min(wlen, u_mid + u_span / 2.0), 2)
    z_min, z_max = round(max(0.0, z_mid - z_span / 2.0), 2), round(z_mid + z_span / 2.0, 2)

    bx, by = wall.start[0] + ux * u_mid, wall.start[1] + uy * u_mid
    cut_n = face_off - g.depth_mm / 2.0 + 3.0
    lin_n = face_off - g.depth_mm + 2.0
    cut_cx, cut_cy = round(bx + inx * cut_n, 2), round(by + iny * cut_n, 2)
    lin_cx, lin_cy = round(bx + inx * lin_n, 2), round(by + iny * lin_n, 2)
    trench_n = face_off - g.depth_mm / 2.0
    tr_cx, tr_cy = bx + inx * trench_n, by + iny * trench_n

    return ResolvedWallGroove(
        id=g.id, wall_id=wall.id, room_id=g.room_id, u_min_mm=u_min, u_max_mm=u_max,
        z_min_mm=z_min, z_max_mm=z_max, width_mm=g.width_mm, depth_mm=g.depth_mm,
        length_mm=length_mm, horiz_span_mm=round(du, 2), face_sign=face_sign, rot_deg=rot_deg,
        cut_center_mm=(cut_cx, cut_cy, round((z_min + z_max) / 2.0, 2)),
        cut_size_mm=(u_span, round(g.depth_mm + 6.0, 2), round(z_max - z_min, 2)),
        liner_center_mm=(lin_cx, lin_cy, round((z_min + z_max) / 2.0, 2)),
        liner_size_mm=(round(max(12.0, u_span - 2.0), 2), 4.0, round(max(12.0, z_max - z_min - 2.0), 2)),
        cut_poly_2d=_oriented_rect_coords(cut_cx, cut_cy, u_span, g.depth_mm + 6.0, rot_deg),
        trench_poly_2d=_oriented_rect_coords(tr_cx, tr_cy, u_span + 24.0, g.depth_mm + 36.0, rot_deg),
    )


def _resolve_box_pocket(pt: MepPoint, walls: list, wmap: dict, rpolys: dict[str, Polygon]) -> ResolvedBoxPocket | None:
    if pt.kind not in _WALL_BOX_KINDS or pt.room_id not in rpolys:
        return None
    p_geom = Point(pt.position_mm[0], pt.position_mm[1])
    wall = wmap.get(pt.wall_id) if pt.wall_id else None
    if wall is None:
        near = [(wall_polygon(w).distance(p_geom), w) for w in walls]
        if not near:
            return None
        dist, cand = min(near, key=lambda t: t[0])
        if dist > 90.0:
            return None
        wall = cand
    wlen, ux, uy, inx, iny, _, face_off = _wall_skin_frame(wall, rpolys[pt.room_id])
    rot_deg = round(math.degrees(math.atan2(uy, ux)), 3)
    u_proj = max(45.0, min(wlen - 45.0, (pt.position_mm[0] - wall.start[0]) * ux + (pt.position_mm[1] - wall.start[1]) * uy))
    is_panel = pt.kind in {"panel", "weak_panel"}
    bw, bh, bd = (320.0, 220.0, min(80.0, wall.thickness_mm * 0.6)) if is_panel else (86.0, 86.0, min(50.0, wall.thickness_mm * 0.55))
    bx, by = wall.start[0] + ux * u_proj, wall.start[1] + uy * u_proj
    cut_cx, cut_cy = round(bx + inx * (face_off - bd / 2.0 + 3.0), 2), round(by + iny * (face_off - bd / 2.0 + 3.0), 2)
    box_cx, box_cy = round(bx + inx * (face_off - bd / 2.0 + 1.0), 2), round(by + iny * (face_off - bd / 2.0 + 1.0), 2)
    z0, z1 = round(max(0.0, pt.z_mm - bh / 2.0), 2), round(pt.z_mm + bh / 2.0, 2)
    return ResolvedBoxPocket(
        point_id=pt.id, kind=pt.kind, wall_id=wall.id, room_id=pt.room_id, z_min_mm=z0, z_max_mm=z1, rot_deg=rot_deg,
        cut_center_mm=(cut_cx, cut_cy, round((z0 + z1) / 2.0, 2)), cut_size_mm=(bw + 4.0, round(bd + 6.0, 2), bh + 4.0),
        box_center_mm=(box_cx, box_cy, round((z0 + z1) / 2.0, 2)), box_size_mm=(bw, round(bd, 2), bh),
        cut_poly_2d=_oriented_rect_coords(cut_cx, cut_cy, bw + 4.0, bd + 6.0, rot_deg),
    )


def _count_run_bends(pts: list[tuple[float, float, float]]) -> tuple[float, int, int]:
    total, b90, b45 = 0.0, 0, 0
    vecs: list[tuple[float, float, float]] = []
    for a, b in zip(pts, pts[1:]):
        dx, dy, dz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        seg = math.sqrt(dx * dx + dy * dy + dz * dz)
        total += seg
        if seg > 5.0:
            vecs.append((dx / seg, dy / seg, dz / seg))
    for v1, v2 in zip(vecs, vecs[1:]):
        dot = max(-1.0, min(1.0, v1[0] * v2[0] + v1[1] * v2[1] + v1[2] * v2[2]))
        ang = math.degrees(math.acos(dot))
        if ang >= 72.0:
            b90 += 1
        elif 22.0 <= ang < 72.0:
            b45 += 1
    return round(total, 2), b90, b45


def _detect_crossings(runs: list[MepRun]) -> list[BridgeCrossing]:
    horiz_segs: list[tuple[int, MepRun, LineString, float]] = []
    for idx, r in enumerate(runs):
        for a, b in zip(r.pts_3d_mm, r.pts_3d_mm[1:]):
            if abs(a[2] - b[2]) <= 40.0 and math.hypot(b[0] - a[0], b[1] - a[1]) >= 80.0:
                horiz_segs.append((idx, r, LineString([(a[0], a[1]), (b[0], b[1])]), (a[2] + b[2]) / 2.0))
    out: list[BridgeCrossing] = []
    seen: set[tuple[str, str, int, int]] = set()
    for i, (idx_a, ra, la, za) in enumerate(horiz_segs):
        for idx_b, rb, lb, zb in horiz_segs[i + 1 :]:
            if ra.id == rb.id or abs(za - zb) > 35.0 or not la.crosses(lb):
                continue
            inter = la.intersection(lb)
            pts = [inter] if inter.geom_type == "Point" else [g for g in getattr(inter, "geoms", []) if g.geom_type == "Point"]
            for p in pts:
                if min(p.distance(Point(la.coords[0])), p.distance(Point(la.coords[-1])), p.distance(Point(lb.coords[0])), p.distance(Point(lb.coords[-1]))) < 35.0:
                    continue
                pa, pb = (_SYS_PRIORITY.get(ra.system, 2), idx_a), (_SYS_PRIORITY.get(rb.system, 2), idx_b)
                under, over = (ra, rb) if pa <= pb else (rb, ra)
                key = (over.id, under.id, int(round(p.x / 50.0)), int(round(p.y / 50.0)))
                if key in seen:
                    continue
                seen.add(key)
                is_em = ({ra.system, rb.system} & {"power", "light"}) and ("weak" in {ra.system, rb.system})
                out.append(BridgeCrossing(over_run_id=over.id, under_run_id=under.id, point_3d_mm=(round(p.x, 2), round(p.y, 2), round((za + zb) / 2.0, 2)), foil_shield=bool(is_em)))
    return out


def resolve_mep_geometry(scene: ResolvedScene) -> ResolvedMepGeometry:
    """Validate and deterministically resolve all MEP grooves, 86-box pockets, run lengths, bends, and crossings."""
    mep = scene.variant.mep
    if mep is None:
        return ResolvedMepGeometry(wall_grooves=[], floor_grooves=[], box_pockets=[], crossings=[], run_lengths_mm={}, bends_90_by_run={}, bends_45_by_run={})

    wmap = {w.id: w for w in scene.active_walls}
    rpolys = {r.id: Polygon(r.polygon) for r in scene.rooms}
    valid_nodes = {p.id for p in mep.points} | {o.id for o in scene.base_shell.fixed_obstacles}

    w_grooves: list[ResolvedWallGroove] = []
    f_grooves: list[ResolvedFloorGroove] = []
    for g in mep.grooves:
        if g.room_id not in rpolys:
            raise ValueError(f"MepGroove '{g.id}' references unknown room_id '{g.room_id}'")
        if g.host == "wall":
            w_grooves.append(_resolve_one_wall_groove(g, wmap, rpolys))
        else:
            if not g.pts_mm or len(g.pts_mm) < 2:
                raise ValueError(f"MepGroove '{g.id}' (host='floor') requires pts_mm with >= 2 points")
            flen = round(float(LineString(g.pts_mm).length), 2)
            if flen < 10.0:
                raise ValueError(f"MepGroove '{g.id}' (host='floor') has degenerate length {flen}mm")
            f_grooves.append(ResolvedFloorGroove(id=g.id, room_id=g.room_id, pts_mm=list(g.pts_mm), width_mm=g.width_mm, depth_mm=g.depth_mm, length_mm=flen))

    g_ids = {g.id for g in mep.grooves}
    c_ids = {c.id for c in mep.circuits}
    run_lens: dict[str, float] = {}
    b90_map: dict[str, int] = {}
    b45_map: dict[str, int] = {}
    for r in mep.runs:
        if c_ids and r.circuit_id not in c_ids:
            raise ValueError(f"MepRun '{r.id}' references unknown circuit_id '{r.circuit_id}'")
        for endpoint_lbl, nid in (("from_id", r.from_id), ("to_id", r.to_id)):
            if nid is not None and nid not in valid_nodes:
                raise ValueError(f"MepRun '{r.id}'.{endpoint_lbl} references unknown point/obstacle '{nid}'")
        for gid in r.groove_ids:
            if gid not in g_ids:
                raise ValueError(f"MepRun '{r.id}' references unknown groove_id '{gid}'")
        rlen, b90, b45 = _count_run_bends(r.pts_3d_mm)
        if rlen < 10.0:
            raise ValueError(f"MepRun '{r.id}' has degenerate 3D polyline length {rlen}mm")
        run_lens[r.id], b90_map[r.id], b45_map[r.id] = rlen, b90, b45

    pockets = [pk for pt in mep.points if (pk := _resolve_box_pocket(pt, scene.active_walls, wmap, rpolys)) is not None]
    return ResolvedMepGeometry(
        wall_grooves=w_grooves, floor_grooves=f_grooves, box_pockets=pockets,
        crossings=_detect_crossings(mep.runs), run_lengths_mm=run_lens,
        bends_90_by_run=b90_map, bends_45_by_run=b45_map,
    )
