"""Unified camera-locked `shot-suite` for Step 5 coarse massing & Step 9 pixel-aligned refined QA (`coarse` | `textured` | `cycles`)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from shapely.geometry import Polygon
from shapely.ops import polylabel

from hd.assets.normalizer import find_blender_binary
from hd.blender.build_floor import build_floor_via_blender
from hd.blender.contact_sheet import build_contact_sheets
from hd.blender.inroom_workbench import _poly_area_m2, plan_inroom_views
from hd.blender.render_suite import (
    BPY_SUITE_RENDER_PATH, _collect_cabinet_wash_lights_m, _collect_downlights_and_bath_features,
    _collect_sconce_and_fireplace_lights_m, _discover_hdri_path, _discover_ies_path, compute_window_portals,
)
from hd.spatial.solver import ResolvedScene, load_scene, solve_scene

INROOM_WORKBENCH_PATH = Path(__file__).resolve().parent / "inroom_workbench.py"
VALID_SHOT_MODES = {"coarse", "textured", "cycles"}


def _find_adjacent_state(blend_path: Path) -> Path | None:
    bp = blend_path.resolve()
    return next((c for c in (bp.parent / "state.json", bp.parent.parent / "state.json") if c.is_file()), None)


def _plan_locked_cameras(scene: ResolvedScene, out_dir: Path, rooms: list[str] | None) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
    room_map = {r.id: r for r in scene.rooms}
    if rooms is not None:
        if unknown := [r for r in rooms if r not in room_map]:
            raise ValueError(f"Unknown room_ids {unknown}; available: {list(room_map)}")
        target = [room_map[r] for r in dict.fromkeys(rooms)]
    else:
        cand = [r for r in scene.rooms if _poly_area_m2(r.polygon) >= 1.2] or list(scene.rooms)
        target = sorted(cand, key=lambda r: -_poly_area_m2(r.polygon))

    ranked_ids = [r.id for r in sorted(target, key=lambda r: -_poly_area_m2(r.polygon))]
    top3_ids = set(ranked_ids[:3])
    raw_views = plan_inroom_views([{"id": r.id, "name": r.name, "polygon": r.polygon} for r in target], out_dir, float(scene.base_shell.ceiling_height_mm) / 1000.0)

    seen_rooms: set[str] = set()
    room_shot_idx: dict[str, int] = {}
    room_hero_vid: dict[str, str] = {}
    cam_views: list[dict[str, object]] = []
    geom_meta: dict[str, dict[str, object]] = {}
    for idx, rv in enumerate(raw_views, start=1):
        rid = str(rv["room_id"])
        s_no = room_shot_idx.get(rid, 0) + 1
        room_shot_idx[rid] = s_no
        vid, is_first = f"{idx:02d}_{rid}_v{s_no}", (rid not in seen_rooms)
        seen_rooms.add(rid)
        role = "hero" if (is_first and rid in top3_ids) else "secondary"
        if role == "hero":
            room_hero_vid[rid] = vid
        cam_views.append({
            "view_id": vid, "room_id": rid, "label": str(rv["label"]), "active": True, "role": role,
            "style_anchor_view_id": "", "eye_m": list(rv["eye_m"]), "target_m": list(rv["target_m"]),  # type: ignore[arg-type]
            "focal_mm": float(rv["focal_mm"]), "shift_y": float(rv.get("shift_y", 0.0)),  # type: ignore[arg-type]
            "clip_start_m": float(rv.get("clip_start_m", 0.05)), "hidden_objects": [],  # type: ignore[arg-type]
        })
        geom_meta[vid] = {"room_poly_m": rv["room_poly_m"], "room_bbox_m": rv["room_bbox_m"]}

    first_hero = room_hero_vid.get(ranked_ids[0], str(cam_views[0]["view_id"])) if cam_views else ""
    for cv in cam_views:
        rid = str(cv["room_id"])
        cv["style_anchor_view_id"] = first_hero if cv["role"] == "hero" else room_hero_vid.get(rid, first_hero)
    return {"schema_version": "1.0", "coarse_resolution": [1440, 960], "refined_resolution": [1920, 1280], "views": cam_views}, geom_meta


def _build_cycles_shot_job(
    active_views: list[dict[str, object]], out_dir: Path, blend_path: Path, state_path: Path | None,
    scene: ResolvedScene | None, res_xy: list[int], samples: int, geom_meta: dict[str, dict[str, object]],
) -> dict[str, object]:
    anchor = state_path if state_path is not None else blend_path
    if scene is not None:
        portals, cab_lights = compute_window_portals(scene), _collect_cabinet_wash_lights_m(scene)
        downlights, bath_centers, bath_washer_count = _collect_downlights_and_bath_features(scene, cab_lights)
        sconce_lights, _ = _collect_sconce_and_fireplace_lights_m(scene)
        room_centers = [[round((pt := polylabel(Polygon(r.polygon), tolerance=40.0)).x / 1000.0, 3), round(pt.y / 1000.0, 3)] for r in scene.rooms if len(r.polygon) >= 3]
        room_poly_map = {r.id: [[round(p[0] / 1000.0, 4), round(p[1] / 1000.0, 4)] for p in r.polygon] for r in scene.rooms}
        ctemp = int(scene.variant.style.color_temp_k)
    else:
        portals, cab_lights, downlights, bath_centers, bath_washer_count, sconce_lights = [], [], [], [], 0, []
        room_centers = [[round(float(v["target_m"][0]), 3), round(float(v["target_m"][1]), 3)] for v in active_views]  # type: ignore[index]
        room_poly_map, ctemp = {}, 3000

    cyc_views: list[dict[str, object]] = []
    for idx, v in enumerate(active_views):
        vid, rid = str(v["view_id"]), str(v.get("room_id") or "")
        out_png = str((out_dir / f"{vid}.png").resolve())
        rpoly = geom_meta.get(vid, {}).get("room_poly_m") or room_poly_map.get(rid)
        cs_m = float(v.get("clip_start_m", 0.05))  # type: ignore[arg-type]
        cyc_views.append({
            "index": idx, "view": vid, "room_id": rid, "label": str(v.get("label", vid)),
            "eye_m": v["eye_m"], "target_m": v["target_m"], "focal_mm": float(v.get("focal_mm") or v.get("lens_mm", 24.0)),  # type: ignore[arg-type]
            "shift_y": float(v.get("shift_y", 0.0)), "clip_start": cs_m, "clip_start_m": cs_m,  # type: ignore[arg-type]
            "hide_room_ceilings": False, "hidden_objects": list(v.get("hidden_objects", [])),  # type: ignore[arg-type]
            "room_poly_m": rpoly, "room_light_centers_m": room_centers, "outputs": {"pbr": out_png},
        })
    return {
        "stage": "pbr", "samples": int(samples), "resolution": res_xy, "blend_path": str(blend_path),
        "color_temp_k": ctemp, "hdri_path": _discover_hdri_path(anchor),
        "ies_downlight_path": _discover_ies_path(anchor, "downlight_cob_38deg.ies"),
        "ies_cabinet_path": _discover_ies_path(anchor, "cabinet_washer_fan.ies"),
        "ies_sconce_path": _discover_ies_path(anchor, "sconce_updown_wash.ies"),
        "window_portals": portals, "downlights_m": downlights, "cabinet_lights_m": cab_lights,
        "bath_centers_m": bath_centers, "bath_washer_count": bath_washer_count, "sconce_lights_m": sconce_lights, "views": cyc_views,
    }


def _exec_blender(cmd: list[str], log_fp: Path, label: str) -> None:
    log_fp.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    log_fp.write_text(f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}\n", encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"Blender shot-suite ({label}) failed (rc={proc.returncode}); see {log_fp}")


def run_shot_suite(
    target_path: Path, out_dir: Path, *, mode: str = "coarse",
    cameras_path: Path | None = None, save_cameras_path: Path | None = None,
    rooms: list[str] | None = None, samples: int = 16, script_only: bool = False,
) -> dict[str, object]:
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
        cam_doc, geom_meta = _plan_locked_cameras(scene, out_dir, rooms)
        cam_out.parent.mkdir(parents=True, exist_ok=True)
        cam_out.write_text(json.dumps(cam_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        lock_vis = False
    else:
        cam_in = Path(cameras_path).resolve()
        cam_doc = json.loads(cam_in.read_text(encoding="utf-8"))
        if not isinstance(cam_doc.get("views"), list):
            raise ValueError(f"Invalid cameras.json at {cam_in}: expected 'views' list")
        cam_out = Path(save_cameras_path).resolve() if save_cameras_path is not None else cam_in
        if cam_out != cam_in:
            cam_out.parent.mkdir(parents=True, exist_ok=True)
            cam_out.write_text(json.dumps(cam_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        lock_vis = True

    active_views = [v for v in cam_doc["views"] if isinstance(v, dict) and v.get("active", True)]  # type: ignore[union-attr]
    if rooms is not None and lock_vis:
        active_views = [v for v in active_views if str(v.get("room_id", "")) in set(rooms)]

    def_res = [1440, 960] if mode == "coarse" else [1920, 1280]
    raw_res = cam_doc.get("coarse_resolution" if mode == "coarse" else "refined_resolution", def_res)
    res_xy = [int(raw_res[0]), int(raw_res[1])] if (isinstance(raw_res, list) and len(raw_res) == 2) else def_res
    expected_images = [str((out_dir / f"{v['view_id']}.png").resolve()) for v in active_views]

    blender_bin = find_blender_binary()
    dry_run = script_only or blender_bin is None
    if is_json and state_path is not None:
        build_floor_via_blender(state_path, blend_path, script_only=dry_run, coarse=(mode == "coarse"))

    wb_views = [{**v, **geom_meta.get(str(v["view_id"]), {}), "out_png": str((out_dir / f"{v['view_id']}.png").resolve())} for v in active_views]
    log_dir = (state_path.parent if state_path is not None else out_dir) / ".hd_logs"
    runner_script = BPY_SUITE_RENDER_PATH if mode == "cycles" else INROOM_WORKBENCH_PATH

    if mode in {"coarse", "textured"}:
        job_path = out_dir / f"shot_{mode}_job.json"
        wb_job: dict[str, object] = {"stage": "shot_suite", "workbench_mode": mode, "lock_visibility": lock_vis, "render_images": True, "res_x": res_xy[0], "res_y": res_xy[1], "views": wb_views}
        if not lock_vis:
            wb_job["cameras_out"], wb_job["cameras_doc"] = str(cam_out), cam_doc
        job_path.write_text(json.dumps(wb_job, ensure_ascii=False, indent=2), encoding="utf-8")
        if not dry_run:
            _exec_blender([blender_bin, "-b", "--factory-startup", "--python-exit-code", "1", str(blend_path), "-P", str(INROOM_WORKBENCH_PATH), "--", str(job_path)], log_dir / f"shot_{mode}.log", mode)
    else:
        if not lock_vis and not dry_run:
            probe_job = out_dir / "shot_raycast_probe.json"
            probe_job.write_text(json.dumps({"stage": "shot_probe", "workbench_mode": "coarse", "lock_visibility": False, "render_images": False, "res_x": res_xy[0], "res_y": res_xy[1], "views": wb_views, "cameras_out": str(cam_out), "cameras_doc": cam_doc}, ensure_ascii=False, indent=2), encoding="utf-8")
            _exec_blender([blender_bin, "-b", "--factory-startup", "--python-exit-code", "1", str(blend_path), "-P", str(INROOM_WORKBENCH_PATH), "--", str(probe_job)], log_dir / "shot_raycast.log", "raycast")
            cam_doc = json.loads(cam_out.read_text(encoding="utf-8"))
            active_views = [v for v in cam_doc["views"] if isinstance(v, dict) and v.get("active", True)]  # type: ignore[union-attr]
        job_path = out_dir / "shot_cycles_job.json"
        job_path.write_text(json.dumps(_build_cycles_shot_job(active_views, out_dir, blend_path, state_path, scene, res_xy, samples, geom_meta), ensure_ascii=False, indent=2), encoding="utf-8")
        if not dry_run:
            _exec_blender([blender_bin, "-b", "--factory-startup", "--python-exit-code", "1", str(blend_path), "-P", str(BPY_SUITE_RENDER_PATH), "--", str(job_path)], log_dir / "shot_cycles.log", "cycles")

    summary: dict[str, object] = {
        "ok": True, "mode": mode, "blender_executed": not dry_run, "resolution": res_xy, "view_count": len(active_views),
        "hero_view_ids": [str(v["view_id"]) for v in active_views if v.get("role") == "hero"],
        "blend_path": str(blend_path), "cameras_json": str(cam_out), "job_json": str(job_path),
        "output_images": expected_images, "qa_contact_sheets": [],
    }
    if dry_run:
        return {**summary, "command": f"blender -b --factory-startup {blend_path} -P {runner_script} -- {job_path}"}
    rendered = [Path(p) for p in expected_images if Path(p).is_file()]
    summary["qa_contact_sheets"] = build_contact_sheets(rendered, out_dir)["sheets"] if rendered else []
    return summary
