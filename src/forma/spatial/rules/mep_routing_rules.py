"""Deterministic construction-code guardrails for MEP chase grooves (`MepGroove`) and 3D runs (`MepRun`)."""

from __future__ import annotations

import math

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from forma.schema import DiagnosticIssue
from forma.spatial.geom import wall_polygon
from forma.spatial.mep_geom import ResolvedMepGeometry, resolve_mep_geometry
from forma.spatial.solver import ResolvedScene

_WET_STRICT_TOKENS = ("厨", "卫", "浴", "厕", "淋浴", "kitchen", "bath", "wc")
_BATH_TOKENS = ("卫", "浴", "厕", "淋浴", "bath", "wc")
_DRAIN_ALLOWED_TOKENS = (*_WET_STRICT_TOKENS, "阳", "洗", "宠", "家政", "设备", "balcony", "laundry", "pet")


def _iss(
    code: str, sev: str, msg: str, fix: str, *,
    room: str | None = None, items: list[str] | None = None, actual: float | None = None, req: float | None = None,
) -> DiagnosticIssue:
    return DiagnosticIssue(
        code=code, severity="error" if sev == "error" else "warning",
        room=room, items=items or [], actual_mm=actual, required_mm=req,
        message=msg, fix_suggestions=[fix],
    )


def _check_panel_wall_safety(scene: ResolvedScene, rnames: dict[str, str]) -> list[DiagnosticIssue]:
    out: list[DiagnosticIssue] = []
    mep = scene.variant.mep
    if mep is None:
        return out
    wmap = {w.id: w for w in scene.active_walls}
    bath_polys = [Polygon(r.polygon).buffer(35.0) for r in scene.rooms if any(k in r.name.lower() for k in _BATH_TOKENS)]
    for pt in mep.points:
        if pt.kind not in {"panel", "weak_panel"} or not pt.wall_id or pt.wall_id not in wmap:
            continue
        if pt.label and "明装" in pt.label:
            continue
        wall = wmap[pt.wall_id]
        wpoly = wall_polygon(wall)
        backs_bath = any(wpoly.intersects(bp) for bp in bath_polys)
        if wall.thickness_mm < 180.0 or backs_bath:
            why = f"卫浴湿区背墙且墙厚仅 {round(wall.thickness_mm)}mm" if (backs_bath and wall.thickness_mm < 180.0) else ("紧贴卫生间湿区背墙" if backs_bath else f"薄隔墙仅 {round(wall.thickness_mm)}mm (<180mm)")
            out.append(_iss(
                "MEP_PANEL_ON_THIN_OR_WET_WALL", "error",
                f"配电箱 '{pt.id}'（{pt.kind}）暗装于墙 '{wall.id}'（{why}），违反 GB 51348 防潮与暗埋保护层强条",
                "[L0/L1 配电箱红线] 强弱电箱位置属土建既有红线，原图未标时须先向用户确认；严禁盲放于 <180mm 薄墙或卫浴背墙，应装于 ≥200mm 干燥入户楼道墙或设备间",
                room=rnames.get(pt.room_id, pt.room_id), items=[pt.id, wall.id], actual=round(wall.thickness_mm, 1), req=180.0,
            ))
    return out


def _check_groove_structure_rules(scene: ResolvedScene, geom: ResolvedMepGeometry, rnames: dict[str, str]) -> list[DiagnosticIssue]:
    out: list[DiagnosticIssue] = []
    wmap = {w.id: w for w in scene.active_walls}
    gases = [p for p in (scene.variant.mep.points if scene.variant.mep else []) if p.kind == "gas"]

    for wg in geom.wall_grooves:
        wall = wmap[wg.wall_id]
        rn = rnames.get(wg.room_id, wg.room_id)
        if wall.load_bearing and wg.horiz_span_mm > 300.0:
            out.append(_iss(
                "MEP_BEARING_WALL_HORIZONTAL_GROOVE", "error",
                f"承重墙 '{wall.id}' 上的墙槽 '{wg.id}' 水平开槽跨度 {round(wg.horiz_span_mm)}mm（超过 300mm 红线）",
                f"[L0 结构红线] 依据 GB 50327，将管线改为沿地面走廊或吊顶层水平敷设，承重墙 '{wall.id}' 仅开纯垂直立槽（u0_mm == u1_mm）",
                room=rn, items=[wg.id, wall.id], actual=round(wg.horiz_span_mm, 1), req=300.0,
            ))
        g_poly = Polygon(wg.cut_poly_2d)
        for gp in gases:
            d_gas = g_poly.distance(Point(gp.position_mm[0], gp.position_mm[1]))
            if d_gas < 300.0:
                out.append(_iss(
                    "MEP_GAS_GROOVE_HAZARD", "error",
                    f"墙槽 '{wg.id}' 距只读燃气点 '{gp.id}' 仅 {round(d_gas)}mm（GB 55009 要求 ≥300mm）",
                    f"[L0 燃气红线] 原燃气设施默认零改动，请将槽道 '{wg.id}' 平移至距 '{gp.id}' ≥300mm 外",
                    room=rn, items=[wg.id, gp.id], actual=round(d_gas, 1), req=300.0,
                ))

    by_wall: dict[str, list] = {}
    for wg in geom.wall_grooves:
        by_wall.setdefault(wg.wall_id, []).append(wg)
    for wid, wgs in by_wall.items():
        wall = wmap[wid]
        if wall.thickness_mm > 130.0 or len(wgs) < 2:
            continue
        for i, ga in enumerate(wgs):
            for gb in wgs[i + 1 :]:
                if ga.face_sign * gb.face_sign >= 0.0:
                    continue
                u_ov = min(ga.u_max_mm, gb.u_max_mm) - max(ga.u_min_mm, gb.u_min_mm)
                z_ov = min(ga.z_max_mm, gb.z_max_mm) - max(ga.z_min_mm, gb.z_min_mm)
                rem = wall.thickness_mm - ga.depth_mm - gb.depth_mm
                if u_ov > 5.0 and z_ov > 5.0 and rem < 40.0:
                    out.append(_iss(
                        "MEP_THIN_WALL_DOUBLE_SIDED_GROOVE", "error",
                        f"{round(wall.thickness_mm)}mm 薄隔墙 '{wid}' 正反两面槽 '{ga.id}' 与 '{gb.id}' 同位对穿重叠（剩余墙芯仅 {round(rem)}mm < 40mm）",
                        f"[L1 构造强条] 将 '{ga.id}' 或 '{gb.id}' 沿墙错开 ≥300mm，严禁薄隔墙正反同位对穿开槽",
                        room=rnames.get(ga.room_id, ga.room_id), items=[ga.id, gb.id, wid], actual=round(rem, 1), req=40.0,
                    ))
    return out


def _check_electric_and_weak_runs(scene: ResolvedScene, geom: ResolvedMepGeometry, rnames: dict[str, str]) -> list[DiagnosticIssue]:
    out: list[DiagnosticIssue] = []
    mep = scene.variant.mep
    assert mep is not None
    pt_map = {p.id: p for p in mep.points}
    wet_zones = [
        (r, Polygon(r.polygon).buffer(-45.0))
        for r in scene.rooms
        if any(k in r.name.lower() for k in _WET_STRICT_TOKENS)
    ]

    strong_segs: list[tuple[str, LineString, float]] = []
    weak_segs: list[tuple[str, LineString, float]] = []
    for run in mep.runs:
        if "gas" in run.conduit_spec.lower() or run.circuit_id.lower().startswith("gas"):
            out.append(_iss(
                "MEP_GAS_MODIFICATION_FORBIDDEN", "error",
                f"管线 '{run.id}' 试图规划或改动燃气管路（默认严禁改动燃气管道）",
                "[L0 市政红线] 移除燃气管路排布，仅保留原燃气点位作为 ≥300mm 只读避让约束",
                items=[run.id],
            ))
        if run.system == "weak" and run.from_id and run.from_id in pt_map and pt_map[run.from_id].kind != "weak_panel":
            out.append(_iss(
                "MEP_WEAK_DAISY_CHAIN_FORBIDDEN", "error",
                f"弱电管 '{run.id}' 从非弱电箱点位 '{run.from_id}' 串接引出（违反 GB 50311 星形拓扑）",
                f"[L1 国标强条] 将 '{run.id}' 改为从 weak_panel 一对一星形独立直达 '{run.to_id or '终端'}'",
                items=[run.id, run.from_id],
            ))
        if run.system in {"power", "light", "weak"}:
            if geom.bends_90_by_run.get(run.id, 0) > 4:
                b_cnt = geom.bends_90_by_run[run.id]
                out.append(_iss(
                    "MEP_CONDUIT_EXCESS_BENDS", "warning",
                    f"穿线管 '{run.id}' 连续 90° 弯头达 {b_cnt} 个（活线抽换工艺建议单段 ≤4 个含上下翻）",
                    f"[L2 活线工艺] 简化 '{run.id}' 水平折弯路径或在中间增设过路分线盒",
                    items=[run.id], actual=float(b_cnt), req=4.0,
                ))
            flagged_wet = False
            for a, b in zip(run.pts_3d_mm, run.pts_3d_mm[1:]):
                hlen = math.hypot(b[0] - a[0], b[1] - a[1])
                if hlen < 120.0 or abs(a[2] - b[2]) > 45.0:
                    continue
                seg = LineString([(a[0], a[1]), (b[0], b[1])])
                z_avg = (a[2] + b[2]) / 2.0
                if run.system == "weak":
                    weak_segs.append((run.id, seg, z_avg))
                else:
                    strong_segs.append((run.id, seg, z_avg))
                if not flagged_wet and max(a[2], b[2]) <= 60.0:
                    for wr, wpoly in wet_zones:
                        if not wpoly.is_empty and seg.intersection(wpoly).length >= 120.0:
                            out.append(_iss(
                                "MEP_WET_ROOM_FLOOR_ELECTRIC", "error",
                                f"电管 '{run.id}' 在厨卫湿区 '{wr.name}' 走地面层（z={round(z_avg)}mm），破坏防水且有漏电隐患",
                                f"[L1 国标安全强条] 将回路 '{run.circuit_id}' 及管段 '{run.id}' 改为走顶（z = soffit_z + 50mm）后沿墙垂直下翻",
                                room=wr.name, items=[run.id, wr.id],
                            ))
                            flagged_wet = True
                            break

    reported_pairs: set[tuple[str, str]] = set()
    for sid, s_seg, sz in strong_segs:
        for wid, w_seg, wz in weak_segs:
            if (sid, wid) in reported_pairs or abs(sz - wz) > 80.0:
                continue
            sa, sb = s_seg.coords[0], s_seg.coords[-1]
            wa, wb = w_seg.coords[0], w_seg.coords[-1]
            ls, lw = s_seg.length, w_seg.length
            dot = abs(((sb[0] - sa[0]) * (wb[0] - wa[0]) + (sb[1] - sa[1]) * (wb[1] - wa[1])) / max(1.0, ls * lw))
            if dot < 0.95:
                continue
            dist = s_seg.distance(w_seg)
            if dist < 295.0 and s_seg.intersection(w_seg.buffer(305.0)).length >= 500.0:
                reported_pairs.add((sid, wid))
                out.append(_iss(
                    "MEP_STRONG_WEAK_PARALLEL_TOO_CLOSE", "warning",
                    f"强电管 '{sid}' 与弱电管 '{wid}' 同高程平行净距仅 {round(dist)}mm（GB 51348 要求 ≥300mm）",
                    f"[L1 抗干扰规范] 将弱电管 '{wid}' 退至距墙 500mm 内圈走廊，与强电 180mm 走廊拉开 ≥300mm 间距",
                    items=[sid, wid], actual=round(dist, 1), req=300.0,
                ))
    return out


def _check_drain_and_wall_groove_enclosure(scene: ResolvedScene, geom: ResolvedMepGeometry, rnames: dict[str, str]) -> list[DiagnosticIssue]:
    out: list[DiagnosticIssue] = []
    mep = scene.variant.mep
    assert mep is not None
    env_poly = Polygon(scene.base_shell.outer_boundary).buffer(160.0) if len(scene.base_shell.outer_boundary) >= 3 else Polygon()
    dry_zones = [(r, Polygon(r.polygon).buffer(-45.0)) for r in scene.rooms if not any(k in r.name.lower() for k in _DRAIN_ALLOWED_TOKENS)]
    wall_u = unary_union([wall_polygon(w).buffer(-8.0) for w in scene.active_walls]) if scene.active_walls else Polygon()
    shaft_pts = [Point(o.center[0], o.center[1]).buffer(max(o.width_mm, o.depth_mm) * 0.75) for o in scene.base_shell.fixed_obstacles if o.kind in {"pipe", "shaft"}]
    trench_polys = [(wg, Polygon(wg.trench_poly_2d)) for wg in geom.wall_grooves]
    all_run_segs = [
        Point(a[0], a[1]) if math.hypot(b[0] - a[0], b[1] - a[1]) < 1.0 else LineString([(a[0], a[1]), (b[0], b[1])])
        for r in mep.runs
        for a, b in zip(r.pts_3d_mm, r.pts_3d_mm[1:])
    ]

    for run in mep.runs:
        for a, b in zip(run.pts_3d_mm, run.pts_3d_mm[1:]):
            seg2d = LineString([(a[0], a[1]), (b[0], b[1])])
            if not env_poly.is_empty and (out_len := seg2d.difference(env_poly).length) >= 50.0:
                out.append(_iss(
                    "MEP_RUN_OUTSIDE_ENVELOPE", "error",
                    f"管线 '{run.id}' 有 {round(out_len)}mm 越出建筑外墙轮廓悬空穿室外（({round(a[0])},{round(a[1])})→({round(b[0])},{round(b[1])})）",
                    f"[L0 建筑红线] 将 '{run.id}' 改为沿室内走廊/房间正交折弯绕行，严禁飞越天井或外墙红线",
                    items=[run.id], actual=round(out_len, 1), req=0.0,
                ))
                break

        if run.system == "drain":
            for a, b in zip(run.pts_3d_mm, run.pts_3d_mm[1:]):
                seg = LineString([(a[0], a[1]), (b[0], b[1])])
                for dr, dpoly in dry_zones:
                    if not dpoly.is_empty and seg.intersection(dpoly).length >= 100.0:
                        out.append(_iss(
                            "MEP_DRAIN_SLOPE_OR_THRESHOLD_HAZARD", "error",
                            f"排水管 '{run.id}' 穿越干区房间 '{dr.name}'（禁止跨门槛/跨干区排污）",
                            f"[L1 给排水强条] 排水管 '{run.id}' 必须就近汇入本湿区排污立管，严禁穿越 '{dr.name}'",
                            room=dr.name, items=[run.id, dr.id],
                        ))
                        break
            z0, z1 = run.pts_3d_mm[0][2], run.pts_3d_mm[-1][2]
            hlen = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(run.pts_3d_mm, run.pts_3d_mm[1:]))
            req_i = 0.015 if "110" in run.conduit_spec else 0.026
            if z1 > z0 + 1.0:
                out.append(_iss("MEP_DRAIN_SLOPE_OR_THRESHOLD_HAZARD", "error", f"排水管 '{run.id}' 出现逆坡（起点 z={round(z0)}mm 低于终点 z={round(z1)}mm）", f"[L1 重力流铁律] 调整 '{run.id}' 标高使终点低于起点至少 {round(hlen * req_i, 1)}mm", items=[run.id]))
            elif hlen >= 400.0 and (z0 - z1) + 1.5 < hlen * req_i:
                req_drop = round(hlen * req_i, 1)
                out.append(_iss("MEP_DRAIN_SLOPE_OR_THRESHOLD_HAZARD", "warning", f"排水管 '{run.id}' 水平长 {round(hlen)}mm 但落差仅 {round(z0 - z1, 1)}mm（坡度不足 {req_i * 100:.1f}%，需落差 ≥{req_drop}mm）", f"[L2 排水坡度] 增大 '{run.id}' 起止点高差至 ≥{req_drop}mm 或缩短移位距离", items=[run.id], actual=round(z0 - z1, 1), req=req_drop))

        if mep.grooves and run.system != "drain":
            for a, b in zip(run.pts_3d_mm, run.pts_3d_mm[1:]):
                if abs(b[2] - a[2]) < 200.0 or math.hypot(b[0] - a[0], b[1] - a[1]) > 60.0:
                    continue
                pt_xy = Point((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
                if any(sp.contains(pt_xy) for sp in shaft_pts) or wall_u.is_empty or pt_xy.distance(wall_u) > 35.0:
                    continue
                za, zb = min(a[2], b[2]), max(a[2], b[2])
                covered = any(tp.distance(pt_xy) <= 35.0 and wg.z_min_mm <= za + 60.0 and wg.z_max_mm >= zb - 60.0 for wg, tp in trench_polys)
                if not covered:
                    out.append(_iss(
                        "MEP_PIPE_OUTSIDE_WALL_GROOVE", "warning",
                        f"墙面立管 '{run.id}'（({round(pt_xy.x)},{round(pt_xy.y)}), z={round(za)}~{round(zb)}mm）未声明对应的墙槽 MepGroove",
                        f"[L2 先开槽后排管] 在 mep.grooves 中为 '{run.id}' 所在墙面补充垂直墙槽并填入 groove_ids",
                        items=[run.id],
                    ))
                    break

    if mep.runs and all_run_segs:
        for wg, tp in trench_polys:
            if not any(tp.distance(seg) <= 95.0 for seg in all_run_segs):
                out.append(_iss(
                    "MEP_EMPTY_GROOVE_WITHOUT_PIPE", "warning",
                    f"墙槽 '{wg.id}'（墙 '{wg.wall_id}'）已开槽但无任何管线接入槽内（空槽）",
                    f"[L2 先开槽后排管] 为墙槽 '{wg.id}' 补充对应的干/支管上下翻段，或移除冗余空槽",
                    room=rnames.get(wg.room_id, wg.room_id), items=[wg.id],
                ))
    return out


def check_mep_routing_rules(scene: ResolvedScene) -> list[DiagnosticIssue]:
    """Validate MEP panels, chase grooves, and 3D conduit/pipe runs against structural and GB codes."""
    mep = scene.variant.mep
    if mep is None:
        return []
    rnames = {r.id: r.name for r in scene.rooms}
    panel_issues = _check_panel_wall_safety(scene, rnames)
    if not mep.grooves and not mep.runs:
        return panel_issues
    geom = resolve_mep_geometry(scene)
    return [
        *panel_issues,
        *_check_groove_structure_rules(scene, geom, rnames),
        *_check_electric_and_weak_runs(scene, geom, rnames),
        *_check_drain_and_wall_groove_enclosure(scene, geom, rnames),
    ]
