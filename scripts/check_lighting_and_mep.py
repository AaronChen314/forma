"""Deterministic residential daylight/illuminance simulator & no-main-light / MEP crossing construction auditor."""
from __future__ import annotations

import argparse, json, math, re
from html import escape
from pathlib import Path
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from forma.blender.hardscape_prep import build_hardscape_data
from forma.spatial.geom import item_polygon, wall_polygon, wall_unit_vectors
from forma.spatial.mep_geom import resolve_mep_geometry
from forma.spatial.solver import ResolvedScene, load_scene, room_target_soffit_mm, solve_scene

_ROOM_STD: dict[str, tuple[float, float, float, int, float]] = {
    "living": (0.75, 100.0, 300.0, 3500, 1.0 / 7.0), "dining": (0.75, 150.0, 350.0, 3000, 0.0),
    "bed": (0.75, 75.0, 180.0, 3000, 1.0 / 7.0), "study": (0.75, 300.0, 500.0, 4000, 1.0 / 7.0),
    "kitchen": (0.85, 200.0, 350.0, 4000, 1.0 / 8.0), "bath": (0.85, 100.0, 220.0, 3500, 0.0),
    "hall": (0.0, 75.0, 180.0, 3000, 0.0), "other": (0.75, 100.0, 250.0, 3500, 0.0),
}
_FIXTURE_OPTICS: dict[str, tuple[float, float, bool, bool]] = {
    "downlight": (580.0, 55.0, False, False), "spot": (560.0, 36.0, False, False),
    "light": (1600.0, 110.0, False, False), "pendant": (1500.0, 85.0, False, False),
    "wall_lamp": (420.0, 95.0, False, False), "track": (1100.0, 48.0, False, True),
    "linear": (950.0, 80.0, False, True), "strip_m": (850.0, 115.0, True, True),
}
_LIGHT_KINDS = {"light", "pendant", "downlight", "spot", "wall_lamp", "strip", "track", "linear"}


def _classify_room(name: str) -> str:
    low = name.lower()
    for kind, toks in (("bath", ("卫", "浴", "厕", "bath", "wc")), ("study", ("书", "工作", "办公", "study")), ("bed", ("卧", "儿童", "老人", "bed")), ("dining", ("餐", "dining")), ("living", ("客", "起居", "茶", "living")), ("hall", ("玄关", "门厅", "走廊", "过道", "衣帽", "foyer", "hall"))):
        if any(k in low for k in toks): return kind
    return "kitchen" if (any(k in low for k in ("厨", "水吧", "kitchen", "pantry")) and "过道" not in low) else "other"

def _alert(alerts: list[dict[str, object]], code: str, sev: str, room: str | None, msg: str, fix: str, items: list[str] | None = None, coord_mm: list[float] | None = None) -> None:
    alerts.append({"code": code, "severity": sev, "room": room, "items": items or [], "coord_mm": coord_mm, "message": msg, "fix": fix})


def _collect_room_lights(scene: ResolvedScene, hs: dict[str, object]) -> dict[str, list[dict[str, object]]]:
    by_room: dict[str, list[dict[str, object]]] = {r.id: [] for r in scene.rooms}
    soffits = {r.id: room_target_soffit_mm(r.name, r.id, scene.base_shell) for r in scene.rooms}
    mep_pts = scene.variant.mep.points if scene.variant.mep else []
    explicit_ceil = {p.room_id for p in mep_pts if p.kind in {"downlight", "spot", "light", "track", "linear"}}

    for p in mep_pts:
        if p.kind not in _LIGHT_KINDS or p.room_id not in by_room:
            continue
        z_u = p.z_mm if p.z_mm >= 900.0 else (soffits[p.room_id] if p.kind not in {"wall_lamp", "strip"} else p.z_mm)
        if p.kind == "strip" and p.pts_mm and len(p.pts_mm) >= 2:
            ln = LineString(p.pts_mm)
            len_m, n_s = max(0.3, ln.length / 1000.0), max(2, int(math.ceil(ln.length / 400.0)))
            lm_per_m = _FIXTURE_OPTICS["strip_m"][0] if z_u >= 1900.0 else 380.0
            tot_lm = round(lm_per_m * len_m, 1)
            ems = [(ln.interpolate((i + 0.5) / n_s, normalized=True).x, ln.interpolate((i + 0.5) / n_s, normalized=True).y, z_u if z_u >= 150.0 else soffits[p.room_id], (tot_lm * (0.45 if z_u >= 2100.0 else 0.75)) / n_s, 115.0) for i in range(n_s)]
            by_room[p.room_id].append({"id": p.id, "kind": "strip", "label": p.label or "", "pts_mm": p.pts_mm, "x_mm": p.position_mm[0], "y_mm": p.position_mm[1], "z_mm": ems[0][2], "length_mm": round(ln.length, 1), "lumen": tot_lm, "is_cove": z_u >= 2100.0, "is_24v": True, "emitters": ems})
        else:
            lm, bdeg, icove, i24 = (1700.0, 115.0, True, True) if p.kind == "strip" else _FIXTURE_OPTICS.get(p.kind, (600.0, 45.0, False, False))
            if (mw := re.search(r"(\d+(?:\.\d+)?)W", p.label or "")) and p.kind in {"downlight", "spot", "light", "pendant"}:
                lm = round(lm * (float(mw.group(1)) / (24.0 if p.kind == "light" else (20.0 if p.kind == "pendant" else 7.0))), 1)
            by_room[p.room_id].append({"id": p.id, "kind": p.kind, "label": p.label or "", "pts_mm": p.pts_mm, "x_mm": p.position_mm[0], "y_mm": p.position_mm[1], "z_mm": z_u, "length_mm": 0.0, "lumen": lm, "is_cove": icove, "is_24v": i24, "emitters": [(p.position_mm[0], p.position_mm[1], z_u, lm, bdeg)]})

    for ce in hs.get("ceilings", []):  # type: ignore[union-attr]
        if (rid := str(ce["room_id"])) not in by_room or rid in explicit_ceil: continue
        z_sof = float(ce["soffit_z_mm"])
        for idx, (dx, dy) in enumerate(ce.get("downlights_mm", [])):
            by_room[rid].append({"id": f"auto_dl_{rid}_{idx + 1}", "kind": "spot", "label": "", "pts_mm": None, "x_mm": float(dx), "y_mm": float(dy), "z_mm": z_sof, "length_mm": 0.0, "lumen": 560.0, "is_cove": False, "is_24v": False, "emitters": [(float(dx), float(dy), z_sof, 560.0, 38.0)]})
        led_rings = ce.get("led_rings") or []
        cove_mm = sum(0.5 * Polygon(rg).length for rg in led_rings if len(rg) >= 3)
        if cove_mm >= 800.0:
            cp, n_s, tot_lm = Polygon(led_rings[0]), max(4, int(math.ceil(cove_mm / 600.0))), round((cove_mm / 1000.0) * 820.0, 1)
            ems = [(cp.exterior.interpolate(i / n_s, normalized=True).x, cp.exterior.interpolate(i / n_s, normalized=True).y, z_sof + 35.0, tot_lm * 0.42 / n_s, 115.0) for i in range(n_s)]
            by_room[rid].append({"id": f"auto_cove_{rid}", "kind": "strip", "label": "", "pts_mm": None, "x_mm": round(cp.centroid.x, 1), "y_mm": round(cp.centroid.y, 1), "z_mm": z_sof + 35.0, "length_mm": round(cove_mm, 1), "lumen": tot_lm, "is_cove": True, "is_24v": True, "emitters": ems})

    for it in scene.items:
        if (tf := it.computed_transform) is None or it.room_id not in by_room or any(k in (low := f"{it.name} {it.asset_id or ''}".lower()) for k in ("台灯", "落地灯", "desk_lamp", "lamp_desk", "floor_lamp")):
            continue
        if (is_pd := any(k in low for k in ("吊灯", "chandelier", "pendant"))) or any(k in low for k in ("壁灯", "sconce")):
            ku, lm, ze = ("pendant", 1650.0, max(1500.0, tf.z_mm + it.size_mm[2] * 0.35)) if is_pd else ("wall_lamp", 450.0, max(850.0, tf.z_mm + it.size_mm[2] * 0.6))
            by_room[it.room_id].append({"id": f"item_lt_{it.id}", "kind": ku, "label": it.name, "pts_mm": None, "x_mm": tf.x_mm, "y_mm": tf.y_mm, "z_mm": ze, "length_mm": 0.0, "lumen": lm, "is_cove": False, "is_24v": False, "emitters": [(tf.x_mm, tf.y_mm, ze, lm, 90.0)]})
    return by_room


def _audit_strong_weak_routing(scene: ResolvedScene, alerts: list[dict[str, object]]) -> list[dict[str, object]]:
    mep = scene.variant.mep
    if mep is None:
        return []
    crossings_out, strong_segs, weak_segs = [], [], []
    if mep.runs:
        geom, rmap = resolve_mep_geometry(scene), {r.id: r for r in mep.runs}
        for r in mep.runs:
            if r.system in {"power", "light", "weak"}:
                for a, b in zip(r.pts_3d_mm, r.pts_3d_mm[1:]):
                    if abs(a[2] - b[2]) <= 45.0 and math.hypot(b[0] - a[0], b[1] - a[1]) >= 80.0:
                        (weak_segs if r.system == "weak" else strong_segs).append((r.id, LineString([(a[0], a[1]), (b[0], b[1])]), (a[2] + b[2]) / 2.0))
        for cx in [c for c in geom.crossings if c.foil_shield]:
            px, py, pz = cx.point_3d_mm
            ra, rb = rmap.get(cx.over_run_id), rmap.get(cx.under_run_id)
            ang = 90.0
            if ra and rb:
                pt_c = Point(px, py)
                sa = min((LineString([(a[0], a[1]), (b[0], b[1])]) for a, b in zip(ra.pts_3d_mm, ra.pts_3d_mm[1:]) if math.hypot(b[0] - a[0], b[1] - a[1]) > 10.0), key=lambda s: s.distance(pt_c))
                sb = min((LineString([(a[0], a[1]), (b[0], b[1])]) for a, b in zip(rb.pts_3d_mm, rb.pts_3d_mm[1:]) if math.hypot(b[0] - a[0], b[1] - a[1]) > 10.0), key=lambda s: s.distance(pt_c))
                va, vb = (sa.coords[-1][0] - sa.coords[0][0], sa.coords[-1][1] - sa.coords[0][1]), (sb.coords[-1][0] - sb.coords[0][0], sb.coords[-1][1] - sb.coords[0][1])
                ang = round(math.degrees(math.acos(min(1.0, abs(va[0] * vb[0] + va[1] * vb[1]) / max(1.0, math.hypot(*va) * math.hypot(*vb))))), 1)
            s_id, w_id = (rb.id, ra.id) if (ra and ra.system == "weak" and rb) else (cx.over_run_id, cx.under_run_id)
            crossings_out.append({"strong_id": s_id, "weak_id": w_id, "coord_mm": [px, py, pz], "angle_deg": ang})
            if ang < 75.0:
                _alert(alerts, "MEP_STRONG_WEAK_OBLIQUE_CROSSING", "error", None, f"强电管 '{s_id}' 与弱电管 '{w_id}' 在 ({round(px)}, {round(py)}) 以 {ang}° 斜交跨越", "改为 90° 垂直正交跨越，起过桥弯并在交叉两侧各包 ≥180mm（总长 ≥360mm）锡箔纸屏蔽", [s_id, w_id], [px, py])
            else:
                _alert(alerts, "MEP_STRONG_WEAK_CROSSING_SHIELD", "warning", None, f"【施工强提醒】强电管 '{s_id}' 与弱电管 '{w_id}' 在 ({round(px)}, {round(py)}, z={round(pz)}) 同层正交跨越", "须保持 90° 正交（过桥弯防找平空鼓），并在交叉点两侧各延伸 180mm（总长 360mm）包裹导电锡箔纸屏蔽层防 50Hz 工频干扰", [s_id, w_id], [px, py])
    else:
        panels, wpanels = [p for p in mep.points if p.kind == "panel"], [p for p in mep.points if p.kind == "weak_panel"]
        cmap = {c.id: c for c in mep.circuits}
        if panels and wpanels:
            pn, wpn = panels[0], wpanels[0]
            for wp in [p for p in mep.points if p.kind in {"net", "tv", "ap"}]:
                mid = (wp.position_mm[0], wpn.position_mm[1])
                weak_segs.extend((f"weak_{wp.id}", LineString([a, b]), 15.0) for a, b in ((wpn.position_mm, mid), (mid, wp.position_mm)) if math.hypot(b[0] - a[0], b[1] - a[1]) >= 120.0)
            by_cir: dict[str, list] = {}
            for p in [q for q in mep.points if q.kind.startswith("socket") and (not q.circuit_id or q.circuit_id not in cmap or cmap[q.circuit_id].routing == "floor")]:
                by_cir.setdefault(p.circuit_id or "S_auto", []).append(p)
            for cid, cpts in by_cir.items():
                cur, rem = pn.position_mm, list(cpts)
                while rem:
                    nxt = min(rem, key=lambda q: abs(q.position_mm[0] - cur[0]) + abs(q.position_mm[1] - cur[1]))
                    rem.remove(nxt)
                    mid = (cur[0], nxt.position_mm[1])
                    strong_segs.extend((f"pwr_{cid}", LineString([a, b]), 15.0) for a, b in ((cur, mid), (mid, nxt.position_mm)) if math.hypot(b[0] - a[0], b[1] - a[1]) >= 120.0)
                    cur = nxt.position_mm
            for sid, ss, _ in strong_segs:
                for wid, ws, _ in weak_segs:
                    if ss.crosses(ws) and (ip := ss.intersection(ws)).geom_type == "Point":
                        px, py = round(ip.x, 1), round(ip.y, 1)
                        crossings_out.append({"over_id": sid, "under_id": wid, "coord_mm": [px, py, 15.0], "angle_deg": 90.0})
                        _alert(alerts, "MEP_STRONG_WEAK_CROSSING_SHIELD", "warning", None, f"【施工强提醒】地面强电干线 '{sid}' 预计在 ({round(px)}, {round(py)}) 越过弱电专线 '{wid}'", "须 90° 正交跨越、加过桥弯并包裹 360mm 锡箔纸屏蔽（建议补充 MepRun 精确锁死走廊）", [sid, wid], [px, py])

    seen_par: set[tuple[str, str]] = set()
    for sid, ss, sz in strong_segs:
        for wid, ws, wz in weak_segs:
            if (sid, wid) not in seen_par and abs(sz - wz) <= 80.0:
                va, vb = (ss.coords[-1][0] - ss.coords[0][0], ss.coords[-1][1] - ss.coords[0][1]), (ws.coords[-1][0] - ws.coords[0][0], ws.coords[-1][1] - ws.coords[0][1])
                if abs(va[0] * vb[0] + va[1] * vb[1]) / max(1.0, ss.length * ws.length) >= 0.95 and (d := ss.distance(ws)) < 295.0 and ss.intersection(ws.buffer(305.0)).length >= 450.0:
                    seen_par.add((sid, wid))
                    _alert(alerts, "MEP_STRONG_WEAK_PARALLEL_CLOSE", "error", None, f"强电管 '{sid}' 与弱电管 '{wid}' 同层平行净距 {round(d)}mm < 300mm（违反 GB 51348）", "干区强电距墙 180mm、弱电距墙 500mm，确保平行净距 ≥300mm", [sid, wid])
    return crossings_out


def _simulate_and_audit_rooms(scene: ResolvedScene, hs: dict[str, object], room_lights: dict[str, list[dict[str, object]]], alerts: list[dict[str, object]]) -> tuple[list[dict[str, object]], list[tuple[float, float, float]]]:
    wmap, wall_polys = {w.id: w for w in scene.active_walls}, [wall_polygon(w) for w in scene.active_walls]
    beams = [box(o.center[0] - o.width_mm / 2, o.center[1] - o.depth_mm / 2, o.center[0] + o.width_mm / 2, o.center[1] + o.depth_mm / 2) for o in scene.base_shell.fixed_obstacles if o.kind == "beam"]
    ceils = {str(c["room_id"]): c for c in hs.get("ceilings", [])}  # type: ignore[union-attr]
    curt_rooms = {str(sp["room_id"]) for sp in hs.get("curtain_spans", [])}  # type: ignore[union-attr]
    room_reports, heat_cells = [], []

    for room in scene.rooms:
        rpoly = Polygon(room.polygon)
        if (area_m2 := round(rpoly.area / 1e6, 2)) < 1.2:
            continue
        rkind = _classify_room(room.name)
        wp_m, t_min, t_max, rec_k, req_wfr = _ROOM_STD[rkind]
        soffit_mm = room_target_soffit_mm(room.name, room.id, scene.base_shell)
        r_items = [it for it in scene.items if it.room_id == room.id and it.computed_transform is not None]
        lights = room_lights.get(room.id, [])

        win_m2, max_lintel_m = 0.0, 2.2
        for op in scene.active_openings:
            if op.kind in {"window", "sliding_door"} and (w := wmap.get(op.wall_id)) is not None:
                _, ux, uy, _, _ = wall_unit_vectors(w)
                if rpoly.distance(Point(w.start[0] + ux * (op.offset_mm + op.width_mm / 2), w.start[1] + uy * (op.offset_mm + op.width_mm / 2))) <= w.thickness_mm + 120.0:
                    win_m2 += (op.width_mm * op.height_mm) / 1e6
                    max_lintel_m = max(max_lintel_m, (op.sill_mm + op.height_mm) / 1000.0)
        wfr = round(win_m2 / max(area_m2, 0.1), 3)
        bx0, by0, bx1, by1 = rpoly.bounds
        if req_wfr > 0.0 and wfr < req_wfr - 0.01:
            _alert(alerts, "DAYLIGHT_WFR_BELOW_GB50033", "warning", room.name, f"房间 '{room.name}' 窗地比 {wfr:.2f} < GB 50033 建议值 {req_wfr:.2f}", "白天需开启环境回光灯带或提高墙顶浅色反射率补光", [room.id])
        elif win_m2 > 0.1 and (span_m := round(max(bx1 - bx0, by1 - by0) / 1000.0, 2)) > max_lintel_m * 2.5:
            _alert(alerts, "DAYLIGHT_DEEP_ROOM_FALLOFF", "warning", room.name, f"房间 '{room.name}' 纵深 {span_m}m > 2.5倍窗顶高，远窗区白天采光衰减显著", "将内侧远窗灯组设为独立日间补光回路", [room.id])

        talls = [(it, item_polygon(it)) for it in r_items if it.category in {"wardrobe", "cabinet"} and (it.computed_transform.z_mm + it.size_mm[2]) >= soffit_mm - 80.0]  # type: ignore[union-attr]
        tex_walls = [item_polygon(it).buffer(320.0) for it in r_items if it.symbol in {"feature_wall", "fireplace"} or any(k in it.name for k in ("格栅", "护墙", "洞石"))]
        showers = [item_polygon(it) for it in r_items if (it.symbol or "").startswith("shower") or "淋浴" in it.name]
        wall_cabs = [it for it in r_items if it.symbol == "wall_cabinet" or (it.category == "cabinet" and it.computed_transform.z_mm >= 1350.0 and "烟机" not in it.name)]  # type: ignore[union-attr]
        mid_u = unary_union([item_polygon(it).buffer(220.0) for it in r_items if (it.category in {"cabinet", "wardrobe"} and (it.computed_transform.z_mm + it.size_mm[2]) >= 1250.0) or it.category == "sanitary"])  # type: ignore[union-attr]
        counters = [(it, item_polygon(it)) for it in r_items if it.size_mm[2] <= 1050.0 and (it.symbol in {"sink_cabinet", "cooktop_cabinet"} or any(k in it.name for k in ("水槽", "灶", "洗护台")))]

        has_24v, has_low_strip, room_ks = False, False, set()
        for lt in lights:
            pt, lid, lk, lbl = Point(float(lt["x_mm"]), float(lt["y_mm"])), str(lt["id"]), str(lt["kind"]), str(lt.get("label", ""))
            has_24v, has_low_strip = has_24v or bool(lt.get("is_24v")), has_low_strip or (lk == "strip" and float(lt["z_mm"]) < 1900.0)
            if float(lt["z_mm"]) >= 500.0: room_ks.update(int(m) for m in re.findall(r"(2700|3000|3500|4000|5000)K", lbl))
            if any(k in lbl for k in ("台灯", "落地灯", "书桌阅读", "书桌RG0")):
                _alert(alerts, "LIGHT_SOFT_FURNISHING_SCOPE", "error", room.name, f"照明点位 '{lid}' ({lbl}) 属软装移动台灯/书桌阅读范畴，越界混入硬装照明图", "移除该硬装照明点位；书桌台灯/角落落地灯仅在《插座图》预留五孔插座", [lid])
            if lk == "strip" and 1050.0 <= float(lt["z_mm"]) <= 1900.0 and lt.get("pts_mm") and ((sln := LineString(lt["pts_mm"])).length - (sln.intersection(mid_u).length if not mid_u.is_empty else 0.0)) > 350.0:  # type: ignore[arg-type]
                _alert(alerts, "LIGHT_STRIP_WITHOUT_CABINET_HOST", "error", room.name, f"中位柜底灯带 '{lid}' 存在 >350mm 悬空段无吊柜/高柜中空龛/镜柜载体（如横跨窗户）", "仅在真实有吊柜或高柜中空龛处嵌灯带；无吊柜窗前水槽改用距墙 D=350mm 顶面防眩射灯", [lid])
            if lk == "strip" and (lm_s := round(float(lt.get("length_mm", 0.0)) / 1000.0, 2)) > 5.0:
                _alert(alerts, "LIGHT_STRIP_VOLTAGE_DROP", "warning", room.name, f"24V 灯带 '{lid}' 连续长 {lm_s}m（>5m 单端压降超 10% 尾端变暗）", "采用 1.5~2.5mm² 铜线首尾双端环供" if lm_s <= 10.0 else "拆分为 2 台独立 24V 变压器分段并联", [lid])
            if lk == "pendant": _alert(alerts, "LIGHT_HEAVY_PENDANT_ANCHOR", "warning", room.name, f"【施工强提醒】主吊灯 '{lid}' 承重锚固（GB 50303：>3kg 严禁挂石膏板/轻钢龙骨）", "穿透吊顶打入原结构混凝土顶板金属膨胀螺栓/预埋吊钩（4倍静载+双螺帽防松）", [lid])
            if lk in {"downlight", "spot"}:
                if any(bm.contains(pt) for bm in beams): _alert(alerts, "LIGHT_COLLIDES_BEAM", "error", room.name, f"顶面射灯 '{lid}' 撞上结构主梁无法开孔", "移出梁宽范围 ≥150mm", [lid])
                for it_c, cp in counters:
                    if not any(c2.contains(pt) for _, c2 in counters) and 150.0 <= (dc := cp.distance(pt)) <= 620.0: _alert(alerts, "LIGHT_COUNTER_BODY_SHADOW", "error", room.name, f"顶灯 '{lid}' 位于操作台 '{it_c.name}' 外沿后方 {round(dc)}mm（人站台前身体挡光投下大黑影）", "有吊柜处嵌吊柜底前口手扫灯带；无吊柜处将射灯前移至台面正上方距墙 D=330~380mm（人额头前上方）", [lid, it_c.id])
                for it_t, tp in talls:
                    if tp.contains(pt): _alert(alerts, "LIGHT_COLLIDES_TALL_CABINET", "error", room.name, f"顶面射灯 '{lid}' 穿入通顶高柜 '{it_t.name}'", "外移至距柜正面 350~420mm", [lid, it_t.id])
                    elif tp.distance(pt) < 240.0 and (not it_t.lod200 or it_t.lod200.front_style == "solid_doors"): _alert(alerts, "LIGHT_CABINET_DOOR_SHADOW", "warning", room.name, f"顶灯 '{lid}' 距高柜 '{it_t.name}' 仅 {round(tp.distance(pt))}mm（平开门挡光）", "外移至距柜面 350~450mm", [lid, it_t.id])
                for bd in [it for it in r_items if it.category == "bed"]:
                    tf_b, rz = bd.computed_transform, math.radians(bd.computed_transform.rot_deg)  # type: ignore[union-attr]
                    if Point(tf_b.x_mm - (-bd.size_mm[1] / 2 + 450.0) * math.sin(rz), tf_b.y_mm + (-bd.size_mm[1] / 2 + 450.0) * math.cos(rz)).buffer(min(bd.size_mm[0] * 0.48, 850.0)).contains(pt):
                        _alert(alerts, "LIGHT_BED_SUPINE_GLARE", "error", room.name, f"顶灯 '{lid}' 位于床 '{bd.name}' 枕头正上方仰视眩光禁区", "移至床尾通道，床头改用壁灯或暗藏反光灯带", [lid, bd.id])
                if (dw := min((wp.distance(pt) for wp in wall_polys), default=999.0)) < 150.0 and not any(tw.contains(pt) for tw in tex_walls):
                    _alert(alerts, "LIGHT_WALL_WASH_TOO_CLOSE", "warning", room.name, f"射灯 '{lid}' 距平墙仅 {round(dw)}mm（<150mm 三角过曝且显腻子波浪）", "常规洗墙调至距墙圆心 300~400mm", [lid])
                if rkind == "bath" and any(sp.buffer(150.0).contains(pt) for sp in showers):
                    _alert(alerts, "LIGHT_BATH_SHOWER_ZONE_IP", "warning", room.name, f"【施工强提醒】淋浴区顶灯 '{lid}' 处喷淋潮气区（JGJ 242）", "须用 IP65/IP54 密封防雾防溅灯具（避开花洒喷头正上方）", [lid])
        if len(room_ks) >= 2 and (max(room_ks) - min(room_ks)) >= 500:
            _alert(alerts, "LIGHT_COLOR_TEMP_MISMATCH", "error", room.name, f"房间 '{room.name}' 同一空间混装不同色温 {sorted(room_ks)}K（光色冷暖割裂）", "同一空间主照明色温须 100% 统一（如公区统一 3000K、厨房统一 4000K）", [room.id])

        if rkind == "kitchen" and wall_cabs and not has_low_strip:
            _alert(alerts, "LIGHT_KITCHEN_COUNTER_DARK", "warning", room.name, f"厨房 '{room.name}' 有吊柜但缺底板切配灯带（背光切菜黑影）", "在吊柜底前口内退 60~80mm 嵌 24V 防眩 COB 灯带", [w.id for w in wall_cabs])
        hatch = "无 24V 低压驱动"
        if has_24v:
            hatch = "中央空调风口检修舱" if ceils.get(room.id, {}).get("linear_slot") else ("隐形窗帘盒侧槽" if room.id in curt_rooms else ("高柜顶活动检修仓" if talls else ""))
            if not hatch:
                _alert(alerts, "LIGHT_DRIVER_NEEDS_HATCH", "warning", room.name, f"房间 '{room.name}' 含 24V 灯带/轨道但无空调口、窗帘盒或高柜藏变压器", "严禁封死在石膏板顶内！须设 350×350mm 同色磁吸隐形检修口（引线 ≤2.5m）", [room.id])
                hatch = "需设 350×350mm 磁吸隐形检修口"

        mf = 0.75 if rkind == "kitchen" else 0.80
        e_ind = ((sum(float(x["lumen"]) for x in lights if not x["is_cove"]) * 0.16 + sum(float(x["lumen"]) for x in lights if x["is_cove"]) * 0.34) * mf) / max(area_m2, 0.5)
        pre_em = [(float(ex) / 1000.0, float(ey) / 1000.0, max(wp_m + 0.35, float(ez) / 1000.0), (float(elm) * ((m_e := -math.log(2.0) / min(-1e-4, math.log(math.cos(math.radians(max(8.0, min(80.0, float(eb) / 2.0))))))) + 1.0)) / (2.0 * math.pi), m_e) for lt in lights for ex, ey, ez, elm, eb in lt["emitters"]]  # type: ignore[union-attr]
        vals, step = [], 300.0
        for ix in range(int((bx1 - bx0) // step) + 1):
            gx = bx0 + step * (ix + 0.5)
            for iy in range(int((by1 - by0) // step) + 1):
                gy = by0 + step * (iy + 0.5)
                if rpoly.contains(Point(gx, gy)):
                    px_m, py_m = gx / 1000.0, gy / 1000.0
                    e_d = sum((i0 * (((lz - wp_m) / (r := math.sqrt(r2))) ** (me + 1.0)) / r2) * mf for lx, ly, lz, i0, me in pre_em if (r2 := (px_m - lx) ** 2 + (py_m - ly) ** 2 + (lz - wp_m) ** 2) > 0.0)
                    vals.append(tot := round(e_d + e_ind, 1))
                    heat_cells.append((gx, gy, tot))
        vals = vals or [round(e_ind, 1)]
        avg_lx, min_lx, max_lx = round(sum(vals) / len(vals), 1), round(min(vals), 1), round(max(vals), 1)
        status = "UNDER_LIT" if avg_lx < t_min * 0.85 else ("OVER_LIT" if avg_lx > t_max * 1.45 else "PASS")
        if status == "UNDER_LIT":
            _alert(alerts, "LIGHT_LUX_UNDER_TARGET", "warning", room.name, f"房间 '{room.name}' 模拟均照度 {avg_lx} lx < GB/T 50034 目标 [{int(t_min)}~{int(t_max)} lx]", f"建议补 {max(1, int(round((t_min - avg_lx) * area_m2 / 320.0)))} 盏 7W 防眩射灯或增加灯带", [room.id])
        elif status == "OVER_LIT":
            _alert(alerts, "LIGHT_LUX_OVER_TARGET", "warning", room.name, f"房间 '{room.name}' 模拟均照度 {avg_lx} lx 超出舒适上限 {int(t_max)} lx", "减少开孔灯数或拆分为分键/调光场景回路", [room.id])
        room_reports.append({"room_id": room.id, "room_name": room.name, "room_kind": rkind, "area_m2": area_m2, "window_floor_ratio": wfr, "workplane_m": wp_m, "target_lux_range": [t_min, t_max], "recommended_kelvin_k": rec_k, "avg_lux": avg_lx, "min_lux": min_lx, "max_lux": max_lx, "uniformity_u0": round(min_lx / max(avg_lx, 1.0), 2), "lux_status": status, "fixture_count": len(lights), "driver_24v_hatch": hatch})
    return room_reports, heat_cells


def _write_outputs(out_dir: Path, scene: ResolvedScene, report: dict[str, object], room_lights: dict[str, list[dict[str, object]]], crossings: list[dict[str, object]], heat_cells: list[tuple[float, float, float]]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "lighting_construction_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    xs, ys = [p[0] for p in scene.base_shell.outer_boundary], [p[1] for p in scene.base_shell.outer_boundary]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    sy = lambda y: max_y - (y - min_y)  # noqa: E731
    vb_w, vb_h = max_x - min_x + 1600.0, max_y - min_y + 2000.0
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{min_x - 800:.1f} {min_y - 800:.1f} {vb_w:.1f} {vb_h:.1f}" width="1500" style="font-family:sans-serif">', f'<rect x="{min_x - 800:.1f}" y="{min_y - 800:.1f}" width="{vb_w:.1f}" height="{vb_h:.1f}" fill="#0F172A"/>']
    for gx, gy, lx in heat_cells:
        col = "#1E3A8A" if lx < 75 else ("#0284C7" if lx < 150 else ("#16A34A" if lx < 260 else ("#F59E0B" if lx < 420 else "#DC2626")))
        svg.append(f'<rect x="{gx - 148:.1f}" y="{sy(gy) - 148:.1f}" width="296" height="296" fill="{col}" fill-opacity="0.52"/>')
    for w in scene.active_walls:
        svg.append(f'<polygon points="{" ".join(f"{x:.1f},{sy(y):.1f}" for x, y in list(wall_polygon(w).exterior.coords)[:-1])}" fill="#CBD5E1" stroke="#F8FAFC" stroke-width="10"/>')
    for lt in [x for lts in room_lights.values() for x in lts]:
        svg.append(f'<circle cx="{float(lt["x_mm"]):.1f}" cy="{sy(float(lt["y_mm"])):.1f}" r="62" fill="#FEF08A" stroke="#CA8A04" stroke-width="16"/>')
    for cx in crossings:
        px, py = float(cx["coord_mm"][0]), sy(float(cx["coord_mm"][1]))  # type: ignore[index]
        svg.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="125" fill="#FEE2E2" stroke="#DC2626" stroke-width="26"/><text x="{px + 150:.1f}" y="{py + 45:.1f}" fill="#FCA5A5" font-size="130" font-weight="bold">⊗强跨弱:锡箔360mm+90°过桥</text>')
    for rr in report["rooms"]:  # type: ignore[union-attr]
        rp = Polygon(next(r for r in scene.rooms if r.id == rr["room_id"]).polygon).representative_point()
        svg.append(f'<text x="{rp.x:.1f}" y="{sy(rp.y):.1f}" fill="#FFFFFF" font-size="135" font-weight="bold" text-anchor="middle">{escape(str(rr["room_name"]))} {rr["avg_lux"]}lx (U0={rr["uniformity_u0"]})</text>')
    (out_dir / "illuminance_and_mep_audit.svg").write_text("\n".join([*svg, "</svg>"]), encoding="utf-8")

    md = [f"# 房屋光照物理模拟与无主灯·强弱电施工设计方案 (`{scene.variant.variant_id}`)\n\n## 一、分空间采光（GB 50033）与照度模拟表（GB/T 50034-2024）\n\n| 房间 | 面积(㎡) | 窗地比 | 工作面(m) | 国标目标(lx) | 模拟均照度(lx) | 均匀度 U0 | 色温 | 24V变压器检修仓位 | 状态 |\n| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: |"]
    for rr in report["rooms"]:  # type: ignore[union-attr]
        md.append(f"| {rr['room_name']} | {rr['area_m2']} | {rr['window_floor_ratio']} | {rr['workplane_m']} | {int(rr['target_lux_range'][0])}~{int(rr['target_lux_range'][1])} | **{rr['avg_lux']}** | {rr['uniformity_u0']} | {rr['recommended_kelvin_k']}K | {rr['driver_24v_hatch']} | `{rr['lux_status']}` |")
    md.append("\n## 二、无主灯光学与强弱电隐蔽工程核查告警清单\n")
    for idx, al in enumerate(report["alerts"], 1):  # type: ignore[arg-type]
        md.append(f"{idx}. **[{al['severity'].upper()}] `{al['code']}`**（{al['room'] or '全屋干线'}）：{al['message']}  \n   - **施工落地措施**：{al['fix']}")
    (out_dir / "lighting_construction_plan.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def run_lighting_and_mep_audit(state_path: Path, out_dir: Path | None = None) -> dict[str, object]:
    if not state_path.is_file(): raise FileNotFoundError(f"Variant state file not found: {state_path}")
    scene = solve_scene(load_scene(state_path))
    hs, alerts = build_hardscape_data(scene), []
    room_lights, crossings = _collect_room_lights(scene, hs), _audit_strong_weak_routing(scene, alerts)
    room_reports, heat_cells = _simulate_and_audit_rooms(scene, hs, room_lights, alerts)
    errors, warnings = [a for a in alerts if a["severity"] == "error"], [a for a in alerts if a["severity"] == "warning"]
    rep: dict[str, object] = {"ok": len(errors) == 0, "variant_id": scene.variant.variant_id, "error_count": len(errors), "warning_count": len(warnings), "strong_weak_crossing_count": len(crossings), "rooms": room_reports, "alerts": alerts}
    if out_dir is not None: _write_outputs(out_dir, scene, rep, room_lights, crossings, heat_cells)
    return rep

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Simulate room illuminance and audit lighting & MEP rules."); p.add_argument("state_path", type=Path); p.add_argument("-o", "--out-dir", type=Path, default=None); p.add_argument("--strict", action="store_true")
    args = p.parse_args(argv); rep = run_lighting_and_mep_audit(args.state_path, args.out_dir)
    print(json.dumps({"ok": rep["ok"], "variant_id": rep["variant_id"], "error_count": rep["error_count"], "warning_count": rep["warning_count"], "strong_weak_crossing_count": rep["strong_weak_crossing_count"], "room_lux_summary": {r["room_id"]: f"{r['avg_lux']}lx ({r['lux_status']})" for r in rep["rooms"]}, "out_dir": str(args.out_dir) if args.out_dir else None}, ensure_ascii=False, indent=2))  # type: ignore[union-attr]
    return 0 if rep["ok"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
