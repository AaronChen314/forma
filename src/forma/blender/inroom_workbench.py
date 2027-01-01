"""Full-frame inside-room human eye-level Blender Workbench suite (`--stage inroom` & `shot_suite` runner).

Stands at human eye height (`z=1.32~1.42m`, 20-21mm architectural 2-point perspective) and either peels/hides
obstructing back walls + attached trims via raycast OR replays a locked `cameras.json` `hidden_objects` mask.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

_WB_GLASS_TOKENS = ("PartGlass", "ShowerDoor", "Shower_Glass", "GlassLeft", "GlassRight", "GlassL", "GlassR", "GlassFront", "GlassSide", "GlassMain", "GlassFixed", "GlassArc")
_WALL_ATTACH_PREFIXES = ("Obs_Win", "Obs_Door", "Obs_Head", "Obs_Jamb", "Obs_Slide", "Obs_PartGlass", "Obs_DrLev", "Obs_FullSheer", "Obs_SideDrape", "Switch", "Socket", "Curtain", "Sheer")


def _poly_area_m2(poly: list[list[float]]) -> float:
    if len(poly) < 3:
        return 0.0
    s = sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1] for i in range(len(poly)))
    return abs(s) * 0.5 / 1e6


def plan_inroom_views(rooms_raw: list[dict[str, object]], out_dir: Path, ceil_h_m: float = 2.7) -> list[dict[str, object]]:
    """Plan 2 natural full-frame human eye-level 2-point perspectives per room (`eye_z` in `1.32~1.42m`)."""
    views: list[dict[str, object]] = []
    eye_z = round(max(1.32, min(1.42, ceil_h_m * 0.51)), 3)
    for idx, room in enumerate(rooms_raw, start=1):
        rid, rname = str(room["id"]), str(room.get("name") or room["id"])
        poly = [[round(float(p[0]) / 1000.0, 4), round(float(p[1]) / 1000.0, 4)] for p in room["polygon"]]  # type: ignore[union-attr]
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        cx, cy, dx, dy = (x0 + x1) / 2.0, (y0 + y1) / 2.0, max(0.5, x1 - x0), max(0.5, y1 - y0)

        if min(dx, dy) < 2.2:
            if dy >= dx:
                shots = [("V1_walk", [cx, y0 - 0.75, eye_z], [cx + 0.10, y1, eye_z], 20.0), ("V2_wide", [x0 - 1.35, cy - 0.30, eye_z], [x1, cy + 0.20, eye_z], 20.0)]
            else:
                shots = [("V1_walk", [x0 - 0.75, cy, eye_z], [x1, cy + 0.10, eye_z], 20.0), ("V2_wide", [cx - 0.30, y0 - 1.35, eye_z], [cx + 0.20, y1, eye_z], 20.0)]
        else:
            d1x, d1y = cx - (x0 + 0.25), cy - (y0 + 0.25)
            l1 = (d1x * d1x + d1y * d1y) ** 0.5 or 1.0
            d2x, d2y = cx - (x1 - 0.25), cy - (y1 - 0.25)
            l2 = (d2x * d2x + d2y * d2y) ** 0.5 or 1.0
            shots = [
                ("V1_cornerA", [x0 + 0.25 - d1x / l1 * 0.65, y0 + 0.25 - d1y / l1 * 0.65, eye_z], [cx, cy, eye_z], 21.0),
                ("V2_cornerB", [x1 - 0.25 - d2x / l2 * 0.65, y1 - 0.25 - d2y / l2 * 0.65, eye_z], [cx, cy, eye_z], 21.0),
            ]
        for tag, eye, tgt, lens in shots:
            slug = f"in_{idx:02d}_{rid}_{tag}"
            views.append({
                "slug": slug, "room_id": rid, "label": f"{rname} ({tag})", "kind": "inroom",
                "eye_m": [round(v, 3) for v in eye], "target_m": [round(v, 3) for v in tgt], "lens_mm": lens, "focal_mm": lens,
                "shift_y": 0.0, "clip_start_m": 0.05, "room_poly_m": poly,
                "room_bbox_m": [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)],
                "out_png": str((out_dir / f"{slug}.png").resolve()),
            })
    return views


def run_inroom_workbench_suite(state_path: Path, out_dir: Path, *, rooms: list[str] | None = None, script_only: bool = False) -> dict[str, object]:
    """Run headless Blender Workbench `inroom` full-frame eye-level suite with automatic back-wall obstruction hiding."""
    from forma.assets.normalizer import find_blender_binary
    from forma.blender.build_floor import build_floor_via_blender
    from forma.blender.contact_sheet import build_contact_sheets
    from forma.spatial.solver import load_scene, solve_scene

    if not state_path.is_file():
        raise FileNotFoundError(f"Variant state file not found: {state_path}")
    scene = solve_scene(load_scene(state_path))
    room_map = {r.id: r for r in scene.rooms}
    if rooms is not None:
        if unknown := [r for r in rooms if r not in room_map]:
            raise ValueError(f"Unknown room_ids {unknown}; available: {list(room_map)}")
        target = [room_map[r] for r in dict.fromkeys(rooms)]
    else:
        target = [r for r in scene.rooms if _poly_area_m2(r.polygon) >= 1.2]

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    views = plan_inroom_views([{"id": r.id, "name": r.name, "polygon": r.polygon} for r in target], out_dir, float(scene.base_shell.ceiling_height_mm) / 1000.0)
    blend_path, sibling = out_dir / "scene.blend", state_path.parent / "renders_clay" / "scene.blend"
    if not blend_path.is_file() and sibling.is_file() and sibling.stat().st_mtime >= state_path.stat().st_mtime:
        blend_path = sibling

    job_path = out_dir / "inroom_job.json"
    job_path.write_text(json.dumps({"stage": "inroom", "workbench_mode": "coarse", "res_x": 1440, "res_y": 900, "views": views}, ensure_ascii=False, indent=2), encoding="utf-8")
    blender_bin = find_blender_binary()
    summary: dict[str, object] = {
        "ok": True, "engine": "blender_workbench", "stage": "inroom", "blender_executed": False,
        "view_count": len(views), "blend_path": str(blend_path.resolve()), "job_json": str(job_path),
        "output_images": [str(v["out_png"]) for v in views], "qa_contact_sheets": [],
    }
    if script_only or blender_bin is None:
        if not blend_path.is_file():
            build_floor_via_blender(state_path, blend_path, script_only=True)
        summary["command"] = f"blender -b --factory-startup {blend_path} -P {Path(__file__).resolve()} -- {job_path}"
        return summary
    if not blend_path.is_file() or blend_path.stat().st_mtime < state_path.stat().st_mtime:
        build_floor_via_blender(state_path, blend_path, script_only=False)

    log_dir = state_path.parent / ".forma_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([blender_bin, "-b", "--factory-startup", "-Y", "--python-exit-code", "3", str(blend_path), "-P", str(Path(__file__).resolve()), "--", str(job_path)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    (log_dir / "render_inroom.log").write_text(f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}\n", encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"Blender Workbench 'inroom' failed (rc={proc.returncode}); see {log_dir / 'render_inroom.log'}")
    rendered = [Path(str(v["out_png"])) for v in views if Path(str(v["out_png"])).is_file()]
    summary["blender_executed"] = True
    summary["qa_contact_sheets"] = build_contact_sheets(rendered, out_dir)["sheets"] if rendered else []
    return summary


def _pt_in_poly_xy(x: float, y: float, poly: list[list[float]]) -> bool:
    inside, n = False, len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1):
            inside = not inside
    return inside


def _activate_workbench_textures(bpy_mod) -> None:
    for mat in bpy_mod.data.materials:
        if not mat or not mat.use_nodes or not mat.node_tree:
            continue
        nt, bsdf = mat.node_tree, mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None and "Base Color" in bsdf.inputs and not bsdf.inputs["Base Color"].is_linked:
            mat.diffuse_color = tuple(bsdf.inputs["Base Color"].default_value)
        tex_nodes = [n for n in nt.nodes if n.type == "TEX_IMAGE" and getattr(n, "image", None) is not None]
        if not tex_nodes:
            continue
        best = next((n for n in tex_nodes if n.label == "BaseColorTex"), None)
        if best is None:
            best = next((n for n in tex_nodes if not n.image.name.lower().endswith(("_nor.jpg", "_nor.png", "_rough.jpg", "_rough.png"))), tex_nodes[0])
        nt.nodes.active = best


def _configure_workbench_shading(bpy_mod, scene, wb_mode: str) -> None:
    sh = scene.display.shading
    valid_ct = {e.identifier for e in sh.bl_rna.properties["color_type"].enum_items}
    sh.light, sh.studio_light = "STUDIO", "Default"
    sh.show_cavity, sh.cavity_type, sh.show_backface_culling = True, "BOTH", False
    if wb_mode == "textured":
        _activate_workbench_textures(bpy_mod)
        sh.color_type = "TEXTURE" if "TEXTURE" in valid_ct else "MATERIAL"
        sh.cavity_ridge_factor, sh.cavity_valley_factor = 0.70, 1.45
        sh.curvature_ridge_factor, sh.curvature_valley_factor = 0.55, 0.95
        sh.show_shadows, sh.shadow_intensity, sh.show_object_outline = True, 0.24, False
        scene.view_settings.view_transform, scene.view_settings.exposure = "Standard", 0.08
    else:
        sh.color_type, sh.single_color = "SINGLE", (0.96, 0.96, 0.95)
        sh.cavity_ridge_factor, sh.cavity_valley_factor = 0.95, 1.65
        sh.curvature_ridge_factor, sh.curvature_valley_factor = 0.80, 1.25
        sh.show_shadows, sh.shadow_intensity = True, 0.14
        sh.show_object_outline, sh.object_outline_color = True, (0.12, 0.12, 0.12)
        scene.view_settings.view_transform, scene.view_settings.exposure = "Standard", 0.52
    scene.world = scene.world or bpy_mod.data.worlds.new("InRoomWorld")
    scene.world.color = (0.95, 0.95, 0.95)


def _run_inside_blender(job_path: Path) -> None:
    import bpy
    from mathutils import Vector

    job = json.loads(job_path.read_text(encoding="utf-8"))
    scene, wb_mode = bpy.context.scene, str(job.get("workbench_mode", "coarse"))
    lock_vis, do_render = bool(job.get("lock_visibility", False)), bool(job.get("render_images", True))
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = int(job["res_x"]), int(job["res_y"]), 100
    scene.render.image_settings.file_format, scene.render.image_settings.color_mode = "PNG", "RGB"
    _configure_workbench_shading(bpy, scene, wb_mode)

    id_re = re.compile(r"(?:it|op)_[A-Za-z0-9_]+")
    base_hidden: set[str] = set()
    obj_bboxes: dict[str, tuple[float, float, float, float]] = {}
    for obj in bpy.data.objects:
        nm = obj.name
        if nm.startswith(("GoboCanopy", "WinPortal", "Portal", "Backdrop")) or nm == "WindowGlass" or any(k in nm for k in _WB_GLASS_TOKENS):
            obj.hide_render = obj.hide_viewport = True
            base_hidden.add(nm)
        elif obj.type == "MESH":
            wpts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            obj_bboxes[nm] = (min(p.x for p in wpts), min(p.y for p in wpts), max(p.x for p in wpts), max(p.y for p in wpts))

    cam_obj = scene.camera or bpy.data.objects.new("InRoomCam", bpy.data.cameras.new("InRoomCam"))
    if cam_obj.name not in scene.collection.objects:
        scene.collection.objects.link(cam_obj)
    scene.camera, cam = cam_obj, cam_obj.data
    cam.type, cam.sensor_fit, cam.sensor_width = "PERSP", "AUTO", 36.0

    discovered_by_vid: dict[str, list[str]] = {}
    for v in job["views"]:
        eye, tgt = Vector(v["eye_m"]), Vector(v["target_m"])
        if lock_vis:
            hide_set = {str(x) for x in v.get("hidden_objects", [])}
            for obj in bpy.data.objects:
                if obj.name in base_hidden or obj.type != "MESH":
                    continue
                obj.hide_render = obj.hide_viewport = (obj.name in hide_set)
        else:
            fwd = Vector((tgt.x - eye.x, tgt.y - eye.y, 0.0)).normalized()
            right, up = fwd.cross(Vector((0.0, 0.0, 1.0))).normalized(), Vector((0.0, 0.0, 1.0))
            poly, (x0, y0, x1, y1) = v["room_poly_m"], v["room_bbox_m"]
            e2, f2 = Vector((eye.x, eye.y)), Vector((fwd.x, fwd.y))
            room_enter_d = min((Vector((p[0], p[1])) - e2).dot(f2) for p in poly)
            hidden: set[object] = set()
            for obj in bpy.data.objects:
                if obj.name in base_hidden or obj.type != "MESH":
                    continue
                obj.hide_render = obj.hide_viewport = False
                if obj.name.startswith(("Ceiling", "Floor")):
                    continue
                bx0, by0, bx1, by1 = obj_bboxes[obj.name]
                ocx, ocy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
                if (Vector((ocx, ocy)) - e2).dot(f2) <= max(0.20, room_enter_d + 0.10) and not _pt_in_poly_xy(ocx, ocy, poly):
                    obj.hide_render = obj.hide_viewport = True
                    hidden.add(obj)
            for _ in range(6):
                bpy.context.view_layer.update()
                deps = bpy.context.evaluated_depsgraph_get()
                to_hide: set[object] = set()
                for u in (-0.82, -0.55, -0.28, 0.0, 0.28, 0.55, 0.82):
                    for vv in (-0.38, -0.19, 0.0, 0.19, 0.36):
                        hit, loc, _, _, obj, _ = scene.ray_cast(deps, eye, (fwd + right * u + up * vv).normalized(), distance=8.0)
                        if not hit or obj is None or obj.name in base_hidden or obj.name.startswith(("Ceiling", "Floor")):
                            continue
                        in_inner = _pt_in_poly_xy(loc.x, loc.y, poly) and (x0 + 0.16 < loc.x < x1 - 0.16) and (y0 + 0.16 < loc.y < y1 - 0.16)
                        if not in_inner and (loc - eye).length < 2.3:
                            to_hide.add(obj)
                if not to_hide:
                    break
                for obj in to_hide:
                    obj.hide_render = obj.hide_viewport = True
                    hidden.add(obj)
            hidden_ids = {m.group(0) for o in hidden if (m := id_re.search(o.name))}
            wall_boxes = [obj_bboxes[o.name] for o in hidden if o.name.startswith("Wall") and o.name in obj_bboxes]
            for obj in bpy.data.objects:
                if obj.name in base_hidden or obj.type != "MESH" or obj.hide_render or obj.name.startswith(("Ceiling", "Floor")):
                    continue
                if (m := id_re.search(obj.name)) and m.group(0) in hidden_ids:
                    obj.hide_render = obj.hide_viewport = True
                elif obj.name.startswith(_WALL_ATTACH_PREFIXES):
                    bx0, by0, bx1, by1 = obj_bboxes[obj.name]
                    if any(bx1 >= wx0 - 0.16 and bx0 <= wx1 + 0.16 and by1 >= wy0 - 0.16 and by0 <= wy1 + 0.16 for wx0, wy0, wx1, wy1 in wall_boxes):
                        obj.hide_render = obj.hide_viewport = True
            h_names = sorted(o.name for o in bpy.data.objects if o.type == "MESH" and o.name not in base_hidden and o.hide_render)
            if "WindowGlass" in bpy.data.objects and not _pt_in_poly_xy(eye.x, eye.y, poly) and any(n.startswith("Wall_Ext_") for n in h_names):
                h_names = sorted({*h_names, "WindowGlass"})
            if vid := str(v.get("view_id") or v.get("slug") or ""):
                discovered_by_vid[vid] = h_names

        cam_obj.location, cam_obj.rotation_euler = eye, (tgt - eye).to_track_quat("-Z", "Y").to_euler()
        cam.lens = float(v.get("focal_mm", v.get("lens_mm", 21.0)))
        cam.shift_x, cam.shift_y = 0.0, float(v.get("shift_y", 0.0))
        cam.clip_start, cam.clip_end = float(v.get("clip_start_m", v.get("clip_start", 0.05))), 200.0
        if do_render:
            Path(str(v["out_png"])).parent.mkdir(parents=True, exist_ok=True)
            scene.render.filepath = str(v["out_png"])
            bpy.ops.render.render(write_still=True)

    if not lock_vis and (cam_out := job.get("cameras_out")) and isinstance(cam_doc := job.get("cameras_doc"), dict):
        for cv in cam_doc.get("views", []):
            if isinstance(cv, dict) and str(cv.get("view_id", "")) in discovered_by_vid:
                cv["hidden_objects"] = discovered_by_vid[str(cv["view_id"])]
        out_p = Path(str(cam_out))
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(cam_doc, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    _run_inside_blender(Path(argv[0]))
