"""Unified camera-locked `shot-suite` for Step 5 coarse massing & Step 9 pixel-aligned refined QA (`coarse` | `textured` | `cycles`)."""
from __future__ import annotations

import json, subprocess
from pathlib import Path
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polylabel, unary_union
from forma.assets.normalizer import find_blender_binary
from forma.blender.auto_render import _hero_weight
from forma.blender.build_floor import build_floor_via_blender
from forma.blender.contact_sheet import build_contact_sheets
from forma.blender.inroom_workbench import _poly_area_m2
from forma.blender.render_suite import (
    BPY_SUITE_RENDER_PATH, _collect_cabinet_wash_lights_m, _collect_downlights_and_bath_features,
    _collect_sconce_and_fireplace_lights_m, _discover_hdri_path, _discover_ies_path, compute_window_portals,
)
from forma.spatial.geom import item_polygon, wall_polygon, wall_unit_vectors
from forma.spatial.solver import ResolvedScene, load_scene, solve_scene

INROOM_WORKBENCH_PATH = Path(__file__).resolve().parent / "inroom_workbench.py"
VALID_SHOT_MODES = {"coarse", "textured", "cycles"}
_CARDINAL_AXES: tuple[tuple[str, float, float], ...] = (("E", 1.0, 0.0), ("W", -1.0, 0.0), ("N", 0.0, 1.0), ("S", 0.0, -1.0))
_SKIP_UTILITY_KEYS = ("储物", "家政", "洗衣", "过道", "走廊", "设备", "干区")
_PUBLIC_ROOM_KEYS = ("客", "餐", "横厅", "起居")


def _find_adjacent_state(blend_path: Path) -> Path | None:
    bp = blend_path.resolve()
    return next((c for c in (bp.parent / "state.json", bp.parent.parent / "state.json") if c.is_file()), None)


def _plan_room_ortho_shots(room, room_poly: Polygon, scene: ResolvedScene, rooms_u, blockers_u, cols_u, win_segs: list[tuple[LineString, float]], count: int) -> list[dict[str, object]]:
    rx0, ry0, rx1, ry1 = room_poly.bounds
    sx, sy = max(600.0, rx1 - rx0), max(600.0, ry1 - ry0)
    ritems = [it for it in scene.items if it.computed_transform is not None and (it.room_id == room.id or room_poly.intersects(item_polygon(it))) and str(it.symbol or "") not in {"curtain", "sheer", "feature_wall"}]
    weighted = sorted([(it, item_polygon(it), hw) for it in ritems if (hw := _hero_weight(it)) > 0.0], key=lambda x: x[2], reverse=True)
    pt_pole = polylabel(room_poly, tolerance=40.0)
    mcx, mcy = float(pt_pole.x), float(pt_pole.y)
    top_w = sum(w for _, _, w in weighted[:3]) if weighted else 0.0
    fcx = (sum(it.computed_transform.x_mm * w for it, _, w in weighted[:3]) / top_w) if top_w > 0 else mcx
    fcy = (sum(it.computed_transform.y_mm * w for it, _, w in weighted[:3]) / top_w) if top_w > 0 else mcy
    room_wins = [(seg, w) for seg, w in win_segs if room_poly.buffer(260.0).intersects(seg)]
    mid_tall = [ip for it, ip, _ in weighted + [(x, item_polygon(x), 0.0) for x in ritems if _hero_weight(x) <= 0.0] if float(it.computed_transform.z_mm) < 1100.0 and float(it.computed_transform.z_mm + it.size_mm[2]) >= 1450.0 and room_poly.exterior.distance(ip) > 320.0]
    mid_tall_u = unary_union(mid_tall) if mid_tall else Polygon()

    scored: list[tuple[float, str, float, float]] = []
    for tag, dx, dy in _CARDINAL_AXES:
        span_d, span_c = (sx, sy) if abs(dx) > 0.5 else (sy, sx)
        bx, by = mcx - dx * (span_d * 0.5 + 550.0), mcy - dy * (span_d * 0.5 + 550.0)
        is_open_back = rooms_u.contains(Point(bx, by)) and not blockers_u.intersects(LineString([(mcx, mcy), (bx, by)]))
        min_proj = -0.68 if is_open_back else -0.22
        sc = 1_350_000.0 if is_open_back else 0.0
        for it, _, hw in weighted:
            proj = ((it.computed_transform.x_mm - mcx) * dx + (it.computed_transform.y_mm - mcy) * dy) / max(400.0, span_d * 0.5)
            if proj >= min_proj:
                sc += hw * (1.0 + max(-0.25, proj))
            if it.category == "bed":
                sc += 2_600_000.0 if proj >= 0.05 else (-2_600_000.0 if proj <= -0.05 else 0.0)
        for seg, ww in room_wins:
            wcx, wcy = seg.centroid.x, seg.centroid.y
            p_al, p_cr = ((wcx - mcx) * dx + (wcy - mcy) * dy) / max(400.0, span_d * 0.5), abs((wcx - mcx) * (-dy) + (wcy - mcy) * dx) / max(400.0, span_c * 0.5)
            sc += 1_850_000.0 if (p_al > 0.55 and ww >= 1500.0) else (950_000.0 if (p_cr > 0.55 and ww >= 900.0) else 0.0)
        if not mid_tall_u.is_empty and mid_tall_u.intersects(LineString([(fcx, fcy), (fcx + dx * span_d * 0.45, fcy + dy * span_d * 0.45)]).buffer(180.0)):
            sc -= 3_500_000.0
        if ("卫" in room.name or min(sx, sy) < 2500.0) and max(sx, sy) > min(sx, sy) * 1.2:
            sc *= 1.35 if span_d >= span_c else 0.72
        scored.append((sc, tag, dx, dy))
    scored.sort(key=lambda x: x[0], reverse=True)

    shots: list[dict[str, object]] = []
    for _, tag, dx, dy in scored[: max(1, count)]:
        horiz, sgn = abs(dx) > 0.5, (dx if abs(dx) > 0.5 else dy)
        base_lat = fcy if horiz else fcx
        lat_lo, lat_hi = (ry0, ry1) if horiz else (rx0, rx1)
        mrg = min(550.0, (lat_hi - lat_lo) * 0.25)
        cand_lats = [min(lat_hi - mrg, max(lat_lo + mrg, base_lat + off)) for off in (0.0, -450.0, 450.0, -850.0, 850.0)]
        best_lat = min(cand_lats, key=lambda lv: (0.0 if cols_u.is_empty else LineString([(fcx, lv) if horiz else (lv, fcy), ((rx1 if dx > 0 else rx0), lv) if horiz else (lv, (ry1 if dy > 0 else ry0))]).buffer(200.0).intersection(cols_u).area, abs(lv - base_lat) * 0.1))

        f_along = fcx if horiz else fcy
        back_p, front_p = ((rx0, rx1) if dx > 0 else (rx1, rx0)) if horiz else ((ry0, ry1) if dy > 0 else (ry1, ry0))
        ray_in = LineString([(-5000.0, best_lat), (35000.0, best_lat)] if horiz else [(best_lat, -5000.0), (best_lat, 35000.0)]).intersection(room_poly)
        segs = [g for g in ([ray_in] if not hasattr(ray_in, "geoms") else ray_in.geoms) if getattr(g, "length", 0.0) > 200.0]
        if segs:
            best_seg = min(segs, key=lambda g: g.distance(Point(fcx, best_lat) if horiz else Point(best_lat, fcy)))
            pts_d = [c[0] if horiz else c[1] for c in best_seg.coords]
            back_p, front_p = (min(pts_d), max(pts_d)) if sgn > 0 else (max(pts_d), min(pts_d))

        axis_span = max(1200.0, abs(front_p - back_p))
        strip = LineString([(back_p - sgn * 300.0, best_lat), (front_p, best_lat)] if horiz else [(best_lat, back_p - sgn * 300.0), (best_lat, front_p)]).buffer(260.0)
        back_tall_d, back_low_d, low_fg, near_hero_d = 0.0, 0.0, False, axis_span
        for it in ritems:
            ip = item_polygon(it)
            if not ip.intersects(strip):
                continue
            top_z, hw_i = float(it.computed_transform.z_mm + it.size_mm[2]), _hero_weight(it)
            ib0, ib1 = (ip.bounds[0], ip.bounds[2]) if horiz else (ip.bounds[1], ip.bounds[3])
            d_from_back, reach = ((ib0 - back_p) if sgn > 0 else (back_p - ib1)), ((ib1 - back_p) if sgn > 0 else (back_p - ib0))
            if reach < (f_along - back_p) * sgn + 150.0 and top_z >= 1350.0 and float(it.computed_transform.z_mm) < 1200.0 and reach < axis_span * 0.55:
                back_tall_d = max(back_tall_d, reach)
            elif d_from_back < 260.0 and reach < axis_span * 0.40 and top_z >= 450.0:
                back_low_d = max(back_low_d, reach)
            elif 150.0 <= d_from_back <= 1550.0 and 650.0 <= top_z < 1300.0:
                low_fg = True
            if hw_i >= 900_000.0 and d_from_back > back_tall_d + 120.0:
                near_hero_d = min(near_hero_d, d_from_back)

        eye_d, clip_m = None, 0.08
        if back_tall_d == 0.0:
            for step_b in (1250.0, 900.0, 550.0):
                cand_d = back_p - sgn * step_b
                pt_b = Point(cand_d, best_lat) if horiz else Point(best_lat, cand_d)
                seg_b = LineString([(back_p + sgn * 260.0, best_lat), (cand_d, best_lat)] if horiz else [(best_lat, back_p + sgn * 260.0), (best_lat, cand_d)])
                if (near_hero_d + step_b >= 1650.0) and rooms_u.contains(pt_b) and (blockers_u.is_empty or not blockers_u.buffer(110.0).intersects(seg_b)):
                    eye_d = cand_d
                    break
        if eye_d is None:
            in_pos = back_p + sgn * (back_tall_d + 320.0)
            if (axis_span - back_tall_d >= 4300.0) and (near_hero_d - (back_tall_d + 320.0) >= 1550.0):
                eye_d = in_pos
            else:
                pull = 1000.0
                eye_d, clip_m = back_p - sgn * pull, round((pull + max(260.0, back_tall_d, back_low_d) + 90.0) / 1000.0, 3)

        tgt_d = front_p - sgn * 200.0
        ex_m, ey_m = (round(eye_d / 1000.0, 3), round(best_lat / 1000.0, 3)) if horiz else (round(best_lat / 1000.0, 3), round(eye_d / 1000.0, 3))
        tx_m, ty_m = (round(tgt_d / 1000.0, 3), round(best_lat / 1000.0, 3)) if horiz else (round(best_lat / 1000.0, 3), round(tgt_d / 1000.0, 3))
        eye_z = (1.18 if low_fg else 1.14) if any(k in room.name for k in ("客", "厅", "卧")) else (1.24 if any(k in room.name for k in ("厨", "卫")) else 1.20)
        eff_m = max(1.5, abs(tgt_d - eye_d) / 1000.0 - clip_m)
        focal = 30.0 if eff_m >= 5.8 else (28.0 if eff_m >= 4.2 else (26.0 if eff_m >= 3.0 else 25.0))
        shots.append({"tag": f"ortho_{tag}", "eye_m": [ex_m, ey_m, eye_z], "target_m": [tx_m, ty_m, eye_z], "focal_mm": focal, "shift_y": -0.025, "clip_start_m": clip_m})
    return shots


def _plan_locked_cameras(scene: ResolvedScene, rooms: list[str] | None) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
    room_map = {r.id: r for r in scene.rooms}
    if rooms is not None:
        if unknown := [r for r in rooms if r not in room_map]:
            raise ValueError(f"Unknown room_ids {unknown}; available: {list(room_map)}")
        target = [room_map[r] for r in dict.fromkeys(rooms)]
    else:
        curated = [r for r in scene.rooms if _poly_area_m2(r.polygon) >= 4.2 and not any(k in r.name for k in _SKIP_UTILITY_KEYS)]
        base_list = curated if len(curated) >= 2 else ([r for r in scene.rooms if _poly_area_m2(r.polygon) >= 1.2] or list(scene.rooms))
        target = sorted(base_list, key=lambda r: (0 if any(k in r.name for k in _PUBLIC_ROOM_KEYS) else 1, -_poly_area_m2(r.polygon)))

    ranked_ids = [r.id for r in sorted(target, key=lambda r: -_poly_area_m2(r.polygon))]
    top3_ids = set(ranked_ids[:3])
    rooms_u = unary_union([Polygon(r.polygon) for r in scene.rooms if len(r.polygon) >= 3])
    walls_u = unary_union([wall_polygon(w) for w in scene.active_walls]) if scene.active_walls else Polygon()
    cols_u = unary_union([box(o.center[0] - o.width_mm / 2.0, o.center[1] - o.depth_mm / 2.0, o.center[0] + o.width_mm / 2.0, o.center[1] + o.depth_mm / 2.0) for o in scene.base_shell.fixed_obstacles if o.soffit_z_mm is None or o.soffit_z_mm < 1900.0]) or Polygon()
    tall_u = unary_union([item_polygon(it) for it in scene.items if it.computed_transform is not None and it.computed_transform.z_mm < 1100.0 and (it.computed_transform.z_mm + it.size_mm[2]) >= 1450.0 and not str(it.symbol or "").startswith("shower") and str(it.symbol or "") not in {"curtain", "sheer", "feature_wall"}]) or Polygon()
    blockers_u = unary_union([g for g in (walls_u, cols_u, tall_u) if not g.is_empty]) or Polygon()
    wmap = {w.id: w for w in scene.active_walls}
    win_segs = [(LineString([(w.start[0] + ux * op.offset_mm, w.start[1] + uy * op.offset_mm), (w.start[0] + ux * (op.offset_mm + op.width_mm), w.start[1] + uy * (op.offset_mm + op.width_mm))]), float(op.width_mm)) for op in scene.active_openings if (w := wmap.get(op.wall_id)) is not None and op.kind in {"window", "sliding_door"} for _, ux, uy, _, _ in (wall_unit_vectors(w),)]

    seen_rooms, room_hero_vid, cam_views, geom_meta = set(), {}, [], {}
    for room in target:
        if rooms is None and len(cam_views) >= 8:
            break
        n_shots = 2 if (rooms is not None or any(k in room.name for k in _PUBLIC_ROOM_KEYS)) else 1
        if rooms is None:
            n_shots = min(n_shots, max(1, 8 - len(cam_views)))
        poly_m = [[round(float(p[0]) / 1000.0, 4), round(float(p[1]) / 1000.0, 4)] for p in room.polygon]
        xs_m, ys_m = [p[0] for p in poly_m], [p[1] for p in poly_m]
        bbox_m = [round(min(xs_m), 3), round(min(ys_m), 3), round(max(xs_m), 3), round(max(ys_m), 3)]
        for s_no, sh in enumerate(_plan_room_ortho_shots(room, Polygon(room.polygon), scene, rooms_u, blockers_u, cols_u, win_segs, n_shots), start=1):
            vid, is_first = f"{len(cam_views) + 1:02d}_{room.id}_v{s_no}", (room.id not in seen_rooms)
            seen_rooms.add(room.id)
            role = "hero" if (is_first and room.id in top3_ids) else "secondary"
            if role == "hero":
                room_hero_vid[room.id] = vid
            cam_views.append({"view_id": vid, "room_id": room.id, "label": f"{room.name} ({sh['tag']})", "active": True, "role": role, "style_anchor_view_id": "", "eye_m": sh["eye_m"], "target_m": sh["target_m"], "focal_mm": sh["focal_mm"], "shift_y": sh["shift_y"], "clip_start_m": sh["clip_start_m"], "hidden_objects": []})
            geom_meta[vid] = {"room_poly_m": poly_m, "room_bbox_m": bbox_m}

    first_hero = room_hero_vid.get(ranked_ids[0], str(cam_views[0]["view_id"])) if cam_views else ""
    for cv in cam_views:
        cv["style_anchor_view_id"] = first_hero if cv["role"] == "hero" else room_hero_vid.get(str(cv["room_id"]), first_hero)
    return {"schema_version": "1.0", "coarse_resolution": [1600, 900], "refined_resolution": [1920, 1080], "views": cam_views}, geom_meta


def _build_cycles_shot_job(active_views: list[dict[str, object]], out_dir: Path, blend_path: Path, state_path: Path | None, scene: ResolvedScene | None, res_xy: list[int], samples: int, geom_meta: dict[str, dict[str, object]]) -> dict[str, object]:
    anchor = state_path if state_path is not None else blend_path
    if scene is not None:
        portals, cab_lights = compute_window_portals(scene), _collect_cabinet_wash_lights_m(scene)
        downlights, bath_centers, bath_washer_count = _collect_downlights_and_bath_features(scene, cab_lights)
        sconce_lights, _ = _collect_sconce_and_fireplace_lights_m(scene)
        room_centers = [[round((pt := polylabel(Polygon(r.polygon), tolerance=40.0)).x / 1000.0, 3), round(pt.y / 1000.0, 3)] for r in scene.rooms if len(r.polygon) >= 3]
        room_poly_map, ctemp = {r.id: [[round(p[0] / 1000.0, 4), round(p[1] / 1000.0, 4)] for p in r.polygon] for r in scene.rooms}, int(scene.variant.style.color_temp_k)
    else:
        portals, cab_lights, downlights, bath_centers, bath_washer_count, sconce_lights = [], [], [], [], 0, []
        room_centers, room_poly_map, ctemp = [[round(float(v["target_m"][0]), 3), round(float(v["target_m"][1]), 3)] for v in active_views], {}, 3000  # type: ignore[index]

    cyc_views: list[dict[str, object]] = []
    for idx, v in enumerate(active_views):
        vid, rid = str(v["view_id"]), str(v.get("room_id") or "")
        cs_m = float(v.get("clip_start_m", v.get("clip_start", 0.05)))  # type: ignore[arg-type]
        cyc_views.append({
            "index": idx, "view": vid, "room_id": rid, "label": str(v.get("label", vid)), "eye_m": v["eye_m"], "target_m": v["target_m"],
            "focal_mm": float(v.get("focal_mm") or v.get("lens_mm", 26.0)), "shift_y": float(v.get("shift_y", 0.0)), "clip_start": cs_m, "clip_start_m": cs_m,  # type: ignore[arg-type]
            "hide_room_ceilings": False, "hidden_objects": list(v.get("hidden_objects", [])),  # type: ignore[arg-type]
            "room_poly_m": geom_meta.get(vid, {}).get("room_poly_m") or room_poly_map.get(rid), "room_light_centers_m": room_centers, "outputs": {"pbr": str((out_dir / f"{vid}.png").resolve())},
        })
    return {
        "stage": "pbr", "samples": int(samples), "resolution": res_xy, "blend_path": str(blend_path), "color_temp_k": ctemp,
        "hdri_path": _discover_hdri_path(anchor), "ies_downlight_path": _discover_ies_path(anchor, "downlight_cob_38deg.ies"),
        "ies_cabinet_path": _discover_ies_path(anchor, "cabinet_washer_fan.ies"), "ies_sconce_path": _discover_ies_path(anchor, "sconce_updown_wash.ies"),
        "window_portals": portals, "downlights_m": downlights, "cabinet_lights_m": cab_lights, "bath_centers_m": bath_centers, "bath_washer_count": bath_washer_count, "sconce_lights_m": sconce_lights, "views": cyc_views,
    }


def _exec_blender(cmd: list[str], log_fp: Path, label: str) -> None:
    log_fp.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    log_fp.write_text(f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}\n", encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"Blender shot-suite ({label}) failed (rc={proc.returncode}); see {log_fp}")


def run_shot_suite(target_path: Path, out_dir: Path, *, mode: str = "coarse", cameras_path: Path | None = None, save_cameras_path: Path | None = None, rooms: list[str] | None = None, samples: int = 16, script_only: bool = False) -> dict[str, object]:
    """Run camera-locked multi-room shot suite (`coarse` | `textured` | `cycles`) on `state.json` or `.blend`."""
    if mode not in VALID_SHOT_MODES:
        raise ValueError(f"Invalid shot-suite mode '{mode}'; expected one of {sorted(VALID_SHOT_MODES)}")
    if samples < 1:
        raise ValueError(f"samples must be >= 1, got {samples}")
    target_path = Path(target_path)
    if not target_path.is_file():
        raise FileNotFoundError(f"Target file not found: {target_path}")
    is_blend, is_json = target_path.suffix.lower() == ".blend", target_path.suffix.lower() == ".json"
    if not (is_blend or is_json):
        raise ValueError(f"Unsupported target_path '{target_path}'; expected state.json or .blend")
    if cameras_path is not None and not Path(cameras_path).is_file():
        raise FileNotFoundError(f"Locked cameras file not found: {cameras_path}")

    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    state_path = target_path.resolve() if is_json else _find_adjacent_state(target_path)
    blend_path = target_path.resolve() if is_blend else (out_dir / ("coarse.blend" if mode == "coarse" else "refined.blend"))
    scene = solve_scene(load_scene(state_path)) if (state_path is not None and state_path.is_file()) else None

    geom_meta: dict[str, dict[str, object]] = {}
    if cameras_path is None:
        if scene is None:
            raise ValueError(f"Initial camera planning for {target_path} requires cameras_path or adjacent state.json")
        cam_out = Path(save_cameras_path).resolve() if save_cameras_path is not None else (out_dir / "cameras.json")
        cam_doc, geom_meta = _plan_locked_cameras(scene, rooms)
        cam_out.parent.mkdir(parents=True, exist_ok=True)
        cam_out.write_text(json.dumps(cam_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        cam_in = Path(cameras_path).resolve()
        cam_doc = json.loads(cam_in.read_text(encoding="utf-8"))
        if not isinstance(cam_doc.get("views"), list):
            raise ValueError(f"Invalid cameras.json at {cam_in}: expected 'views' list")
        cam_out = Path(save_cameras_path).resolve() if save_cameras_path is not None else cam_in
        if cam_out != cam_in:
            cam_out.parent.mkdir(parents=True, exist_ok=True)
            cam_out.write_text(json.dumps(cam_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    active_views = [v for v in cam_doc["views"] if isinstance(v, dict) and v.get("active", True)]  # type: ignore[union-attr]
    if rooms is not None and cameras_path is not None:
        active_views = [v for v in active_views if str(v.get("room_id", "")) in set(rooms)]

    def_res = [1600, 900] if mode == "coarse" else [1920, 1080]
    raw_res = cam_doc.get("coarse_resolution" if mode == "coarse" else "refined_resolution", def_res)
    res_xy = [int(raw_res[0]), int(raw_res[1])] if (isinstance(raw_res, list) and len(raw_res) == 2) else def_res
    expected_images = [str((out_dir / f"{v['view_id']}.png").resolve()) for v in active_views]

    blender_bin = find_blender_binary()
    dry_run = script_only or blender_bin is None
    if is_json and state_path is not None:
        build_floor_via_blender(state_path, blend_path, script_only=dry_run, coarse=(mode == "coarse"))

    wb_views = [{**v, **geom_meta.get(str(v["view_id"]), {}), "out_png": str((out_dir / f"{v['view_id']}.png").resolve())} for v in active_views]
    log_dir = (state_path.parent if state_path is not None else out_dir) / ".forma_logs"
    runner_script = BPY_SUITE_RENDER_PATH if mode == "cycles" else INROOM_WORKBENCH_PATH

    if mode in {"coarse", "textured"}:
        job_path = out_dir / f"shot_{mode}_job.json"
        job_path.write_text(json.dumps({"stage": "shot_suite", "workbench_mode": mode, "lock_visibility": True, "render_images": True, "res_x": res_xy[0], "res_y": res_xy[1], "views": wb_views}, ensure_ascii=False, indent=2), encoding="utf-8")
        if not dry_run:
            _exec_blender([blender_bin, "-b", "--factory-startup", "-Y", "--python-exit-code", "3", str(blend_path), "-P", str(INROOM_WORKBENCH_PATH), "--", str(job_path)], log_dir / f"shot_{mode}.log", mode)
    else:
        job_path = out_dir / "shot_cycles_job.json"
        job_path.write_text(json.dumps(_build_cycles_shot_job(active_views, out_dir, blend_path, state_path, scene, res_xy, samples, geom_meta), ensure_ascii=False, indent=2), encoding="utf-8")
        if not dry_run:
            _exec_blender([blender_bin, "-b", "--factory-startup", "-Y", "--python-exit-code", "3", str(blend_path), "-P", str(BPY_SUITE_RENDER_PATH), "--", str(job_path)], log_dir / "shot_cycles.log", "cycles")

    summary: dict[str, object] = {
        "ok": True, "mode": mode, "blender_executed": not dry_run, "resolution": res_xy, "view_count": len(active_views),
        "hero_view_ids": [str(v["view_id"]) for v in active_views if v.get("role") == "hero"], "blend_path": str(blend_path),
        "cameras_json": str(cam_out), "job_json": str(job_path), "output_images": expected_images, "qa_contact_sheets": [],
    }
    if dry_run:
        return {**summary, "command": f"blender -b --factory-startup {blend_path} -P {runner_script} -- {job_path}"}
    rendered = [Path(p) for p in expected_images if Path(p).is_file()]
    summary["qa_contact_sheets"] = build_contact_sheets(rendered, out_dir)["sheets"] if rendered else []
    return summary
