"""Headless 3D MEP 'Groove-First, Conduit-Second' disclosure render suite (`forma render-suite --stage mep`).

Builds a carved-groove `.blend` (`carve_mep_grooves=True`), renders bare concrete shell + dark carved trenches +
hollow 86 boxes + 20% translucent ghost furniture/millwork + color-coded filleted/bridged 3D pipes via Cycles.
"""

from __future__ import annotations

import html
import json
import math
import subprocess
import sys
from pathlib import Path


def _poly_area_m2(poly: list[list[float]]) -> float:
    if len(poly) < 3:
        return 0.0
    s = sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1] for i in range(len(poly)))
    return abs(s) * 0.5 / 1e6


def plan_mep_views(rooms_raw: list[dict[str, object]], outer_boundary: list[list[float]], ceil_h_m: float, out_dir: Path) -> list[dict[str, object]]:
    """Plan `mep_00_birdseye` overview plus 2 opposing open-box 3D cutaway views (`SE_to_NW` & `NW_to_SE`) per room."""
    oxs = [float(p[0]) / 1000.0 for p in outer_boundary] or [0.0, 10.0]
    oys = [float(p[1]) / 1000.0 for p in outer_boundary] or [0.0, 10.0]
    ox0, ox1, oy0, oy1 = min(oxs), max(oxs), min(oys), max(oys)
    hcx, hcy, hspan = (ox0 + ox1) / 2.0, (oy0 + oy1) / 2.0, max(ox1 - ox0, oy1 - oy0, 3.5)

    views: list[dict[str, object]] = [{
        "slug": "mep_00_birdseye",
        "room_id": None,
        "kind": "birdseye",
        "label": "全屋隐蔽水电三维开槽排管总览 (Birdseye)",
        "eye_m": [round(hcx + hspan * 0.08, 3), round(hcy - hspan * 0.42, 3), round(hspan * 1.08, 3)],
        "target_m": [round(hcx, 3), round(hcy, 3), 0.55],
        "lens_mm": 35.0,
        "res_x": 2000,
        "res_y": 1300,
        "out_png": str((out_dir / "mep_00_birdseye.png").resolve()),
    }]

    for idx, room in enumerate(rooms_raw, start=1):
        rid, rname = str(room["id"]), str(room.get("name") or room["id"])
        pts = room["polygon"]  # type: ignore[index]
        xs = [float(p[0]) / 1000.0 for p in pts]  # type: ignore[union-attr]
        ys = [float(p[1]) / 1000.0 for p in pts]  # type: ignore[union-attr]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        cx, cy, dx, dy = (x0 + x1) / 2.0, (y0 + y1) / 2.0, max(0.8, x1 - x0), max(0.8, y1 - y0)
        span = max(dx, dy, 2.2)
        dist = span * 0.92 + 1.15
        eye_z = round(min(ceil_h_m + 0.55, 1.45 + span * 0.34), 3)
        r_bbox = [round(x0 - 0.32, 3), round(y0 - 0.32, 3), round(x1 + 0.32, 3), round(y1 + 0.32, 3)]
        inner_box = [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)]

        for tag, lbl_dir, ex, ey, peel_sides in (
            ("A_lookNW", "东南看西北墙槽", cx + dist * 0.66, cy - dist * 0.66, "SE"),
            ("B_lookSE", "西北看东南墙槽", cx - dist * 0.66, cy + dist * 0.66, "NW"),
        ):
            slug = f"mep_{idx:02d}_{rid}_{tag}"
            views.append({
                "slug": slug,
                "room_id": rid,
                "kind": "room_cutaway",
                "peel_sides": peel_sides,
                "room_bbox_xy": r_bbox,
                "inner_xy": inner_box,
                "label": f"{rname} ({lbl_dir})",
                "eye_m": [round(ex, 3), round(ey, 3), eye_z],
                "target_m": [round(cx, 3), round(cy, 3), round(min(1.05, ceil_h_m * 0.38), 3)],
                "lens_mm": 28.0,
                "res_x": 1500,
                "res_y": 960,
                "out_png": str((out_dir / f"{slug}.png").resolve()),
            })
    return views


def _write_mep_gallery_html(out_html: Path, variant_id: str, views: list[dict[str, object]]) -> None:
    cards = "".join(
        f'<article class="card"><a href="{html.escape(Path(str(v["out_png"])).name)}" target="_blank">'
        f'<img src="{html.escape(Path(str(v["out_png"])).name)}" loading="lazy"/></a>'
        f'<div class="cap">{html.escape(str(v["label"]))}</div></article>'
        for v in views
    )
    legend = (
        '<div class="leg">'
        '<span><i style="background:#e0241e"></i>强电动力管 (红)</span>'
        '<span><i style="background:#f28c0f"></i>照明控制管 (橙)</span>'
        '<span><i style="background:#1a6ee6"></i>弱电星形管 (蓝)</span>'
        '<span><i style="background:#0da88c"></i>给水冷水管 (青绿)</span>'
        '<span><i style="background:#d61f80"></i>给水热水管 (品红)</span>'
        '<span><i style="background:#7a8a99"></i>重力排水管 (灰蓝)</span>'
        '<span><i style="background:#3d4047"></i>墙地开槽与86盒 (深灰)</span>'
        '<span><i style="background:#dce3ed"></i>锡箔过桥屏蔽 & 幽灵柜体参考</span>'
        '</div>'
    )
    doc = (
        f"<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'/><title>{html.escape(variant_id)} · 三维水电开槽排管交底画册</title>"
        "<style>body{margin:0;padding:24px;background:#16181c;color:#eef1f5;font:14px/1.5 -apple-system,sans-serif}"
        "header{margin-bottom:18px;border-bottom:1px solid #2b3038;padding-bottom:14px}h1{margin:0 0 10px;font-size:19px}"
        ".leg{display:flex;flex-wrap:wrap;gap:14px;font-size:12.5px;color:#c3cad4}.leg i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:16px}.card{background:#20242b;border:1px solid #303640;border-radius:10px;overflow:hidden}"
        ".card img{width:100%;display:block;background:#262a32}.cap{padding:9px 13px;font-weight:600;font-size:13px}</style></head>"
        f"<body><header><h1>{html.escape(variant_id)} · 三维水电「先开槽、后排管」隐蔽工程交底画册</h1>{legend}</header>"
        f"<section class='grid'>{cards}</section></body></html>\n"
    )
    out_html.write_text(doc, encoding="utf-8")


def run_mep_workbench_suite(
    state_path: Path, out_dir: Path, *, rooms: list[str] | None = None, samples: int = 18, script_only: bool = False,
) -> dict[str, object]:
    """Build carved-groove 3D model and render whole-house + per-room MEP disclosure images."""
    from forma.assets.normalizer import find_blender_binary
    from forma.blender.build_floor import build_floor_via_blender
    from forma.spatial.solver import load_scene, solve_scene

    if not state_path.is_file():
        raise FileNotFoundError(f"Variant state file not found: {state_path}")
    scene = solve_scene(load_scene(state_path))
    room_map = {r.id: r for r in scene.rooms}
    if rooms is not None:
        if unknown := [r for r in rooms if r != "birdseye" and r not in room_map]:
            raise ValueError(f"Unknown room_ids {unknown}; available: {list(room_map)}")
        target = [room_map[r] for r in dict.fromkeys(r for r in rooms if r != "birdseye")]
    else:
        target = [r for r in scene.rooms if _poly_area_m2(r.polygon) >= 1.5]

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    rooms_raw = [{"id": r.id, "name": r.name, "polygon": r.polygon} for r in target]
    views = plan_mep_views(rooms_raw, scene.base_shell.outer_boundary, float(scene.base_shell.ceiling_height_mm) / 1000.0, out_dir)
    if rooms is not None and "birdseye" not in rooms and len(views) > 1:
        views = [v for v in views if v["kind"] != "birdseye"]

    blend_path = out_dir / "mep_scene.blend"
    job_path = out_dir / "mep_job.json"
    gallery_path = out_dir / "mep_gallery.html"
    job_path.write_text(json.dumps({"stage": "mep", "samples": max(8, min(int(samples), 32)), "views": views}, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_mep_gallery_html(gallery_path, scene.variant.variant_id, views)

    blender_bin = find_blender_binary()
    summary: dict[str, object] = {
        "ok": True, "engine": "blender_cycles_mep", "stage": "mep", "blender_executed": False,
        "view_count": len(views), "blend_path": str(blend_path), "job_json": str(job_path),
        "gallery_html": str(gallery_path), "output_images": [str(v["out_png"]) for v in views],
    }
    if script_only or blender_bin is None:
        build_floor_via_blender(state_path, blend_path, script_only=True, carve_mep_grooves=True)
        summary["command"] = f"blender -b {blend_path} -P {Path(__file__).resolve()} -- {job_path}"
        return summary

    build_floor_via_blender(state_path, blend_path, script_only=False, carve_mep_grooves=True)
    log_dir = state_path.parent / ".forma_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([blender_bin, "-b", "--factory-startup", "-Y", "--python-exit-code", "3", str(blend_path), "-P", str(Path(__file__).resolve()), "--", str(job_path)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    (log_dir / "render_mep.log").write_text(f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}\n", encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"Blender MEP render suite failed (rc={proc.returncode}); see {log_dir / 'render_mep.log'}")
    summary["blender_executed"] = True
    return summary


def _make_mat(name: str, rgba: tuple[float, float, float, float], rough: float = 0.85) -> object:
    import bpy

    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out_n = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (rgba[0], rgba[1], rgba[2], 1.0)
    bsdf.inputs["Roughness"].default_value = rough
    if "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = rgba[3]
    nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])
    return mat


def _run_inside_blender(job_path: Path) -> None:
    import bpy
    from mathutils import Vector

    job = json.loads(job_path.read_text(encoding="utf-8"))
    scene = bpy.context.scene
    m_shell = _make_mat("_MepBareWall", (0.86, 0.85, 0.82, 1.0), rough=0.90)
    m_floor = _make_mat("_MepBareFloor", (0.79, 0.78, 0.75, 1.0), rough=0.92)
    m_beam = _make_mat("_MepBeamGhost", (0.72, 0.74, 0.78, 0.32), rough=0.70)
    m_ghost = _make_mat("_MepFurnGhost", (0.68, 0.76, 0.86, 0.18), rough=0.45)

    perm_hidden: set[str] = set()
    bboxes: dict[str, tuple[float, float, float, float]] = {}
    hide_prefixes = (
        "Ceiling_", "WindowGlass", "FoundationPlinth", "Obs_FullSheer", "Obs_SideDrape", "Curtain",
        "Obs_Rug", "Obs_Skirt", "Obs_BathTile", "Obs_DoorLeaf", "Obs_DrLev", "Obs_PartGlass", "Obs_Win",
    )
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        nm = obj.name
        if nm.startswith("Mep_"):
            obj.hide_render = obj.hide_viewport = False
        elif nm.startswith("Ceiling_Beam_"):
            obj.hide_render = False
            obj.data.materials.clear()
            obj.data.materials.append(m_beam)
            if hasattr(obj, "visible_shadow"):
                obj.visible_shadow = False
        elif nm.startswith(hide_prefixes) or nm.endswith("_Tiles") or nm == "Floor_Thresholds":
            obj.hide_render = obj.hide_viewport = True
            perm_hidden.add(nm)
            continue
        elif nm.startswith("Wall_"):
            obj.data.materials.clear()
            obj.data.materials.append(m_shell)
        elif nm.startswith("Floor_"):
            obj.data.materials.clear()
            obj.data.materials.append(m_floor)
        elif nm.startswith("Obs_") and not any(k in nm for k in ("Head", "Jamb", "Slide")):
            obj.data.materials.clear()
            obj.data.materials.append(m_shell)
        else:
            obj.data.materials.clear()
            obj.data.materials.append(m_ghost)
            if hasattr(obj, "visible_shadow"):
                obj.visible_shadow = False
        pts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        bboxes[nm] = (min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))

    world = scene.world or bpy.data.worlds.new("MepStudioWorld")
    scene.world, world.use_nodes = world, True
    world.node_tree.nodes.clear()
    out_w = world.node_tree.nodes.new("ShaderNodeOutputWorld")
    bg = world.node_tree.nodes.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = (0.94, 0.94, 0.93, 1.0)
    bg.inputs["Strength"].default_value = 1.15
    world.node_tree.links.new(bg.outputs["Background"], out_w.inputs["Surface"])

    bpy.ops.object.light_add(type="SUN", location=(0.0, 0.0, 8.0))
    sun = bpy.context.active_object
    sun.rotation_euler, sun.data.energy, sun.data.angle = (math.radians(42.0), math.radians(14.0), math.radians(-36.0)), 1.75, math.radians(8.0)

    scene.render.engine = "CYCLES"
    scene.cycles.samples = int(job.get("samples", 18))
    scene.cycles.max_bounces, scene.cycles.diffuse_bounces, scene.cycles.glossy_bounces = 2, 1, 1
    scene.cycles.transparent_max_bounces = 6
    scene.cycles.use_denoising = False
    scene.view_settings.view_transform, scene.view_settings.exposure = "Standard", 0.05

    cam_obj = scene.camera or bpy.data.objects.new("MepCam", bpy.data.cameras.new("MepCam"))
    if cam_obj.name not in scene.collection.objects:
        scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    for v in job["views"]:
        rb, ib, peel = v.get("room_bbox_xy"), v.get("inner_xy"), v.get("peel_sides", "")
        for obj in bpy.data.objects:
            if obj.type != "MESH" or obj.name in perm_hidden:
                continue
            if rb is None:
                obj.hide_render = False
                continue
            bx0, by0, bx1, by1 = bboxes[obj.name]
            rx0, ry0, rx1, ry1 = rb
            if bx1 < rx0 or bx0 > rx1 or by1 < ry0 or by0 > ry1:
                obj.hide_render = True
                continue
            obj.hide_render = False
            if ib is not None and (obj.name.startswith("Wall_") or obj.name.startswith("Obs_Head") or obj.name.startswith("Obs_Jamb") or obj.name.startswith("Obs_Door")):
                ix0, iy0, ix1, iy1 = ib
                icx, icy, w_dx, w_dy = (ix0 + ix1) * 0.5, (iy0 + iy1) * 0.5, bx1 - bx0, by1 - by0
                is_s = w_dx > w_dy and (by0 + by1) * 0.5 <= icy - 0.16
                is_n = w_dx > w_dy and (by0 + by1) * 0.5 >= icy + 0.16
                is_e = w_dy >= w_dx and (bx0 + bx1) * 0.5 >= icx + 0.16
                is_w = w_dy >= w_dx and (bx0 + bx1) * 0.5 <= icx - 0.16
                if ("S" in peel and is_s) or ("E" in peel and is_e) or ("N" in peel and is_n) or ("W" in peel and is_w):
                    obj.hide_render = True

        eye, tgt = Vector(v["eye_m"]), Vector(v["target_m"])
        cam_obj.location = eye
        cam_obj.rotation_euler = (tgt - eye).to_track_quat("-Z", "Y").to_euler()
        cam_obj.data.lens = float(v["lens_mm"])
        cam_obj.data.clip_start, cam_obj.data.clip_end = 0.10, 120.0
        scene.render.resolution_x, scene.render.resolution_y = int(v["res_x"]), int(v["res_y"])
        scene.render.filepath = str(v["out_png"])
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    _run_inside_blender(Path(argv[0]))
