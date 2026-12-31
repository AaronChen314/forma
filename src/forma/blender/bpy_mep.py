"""Pure Blender (`bpy`/`bmesh`) 3D wall/floor chase grooves, hollow 86 boxes, filleted conduits & bridge bends.

ONLY imports Python stdlib and Blender built-ins (`bpy`, `bmesh`, `mathutils`); NEVER imports `forma`.
"""

from __future__ import annotations

import math

import bmesh  # type: ignore[import-not-found]
import bpy  # type: ignore[import-not-found]
from mathutils import Euler, Matrix, Vector  # type: ignore[import-not-found]

_SYS_COLORS: dict[str, tuple[float, float, float, float, float]] = {
    "groove": (0.24, 0.25, 0.28, 0.0, 0.88),
    "box86": (0.18, 0.20, 0.24, 0.35, 0.55),
    "power": (0.88, 0.14, 0.12, 0.0, 0.32),
    "light": (0.95, 0.55, 0.06, 0.0, 0.32),
    "weak": (0.10, 0.43, 0.92, 0.0, 0.32),
    "cold": (0.05, 0.66, 0.55, 0.0, 0.28),
    "hot": (0.84, 0.12, 0.50, 0.0, 0.28),
    "drain": (0.48, 0.54, 0.60, 0.0, 0.38),
    "foil": (0.86, 0.89, 0.94, 0.88, 0.22),
}


def _make_mep_materials() -> dict[str, object]:
    mats: dict[str, object] = {}
    for key, (r, g, b, met, rough) in _SYS_COLORS.items():
        mname = f"MepMat_{key}"
        mat = bpy.data.materials.get(mname) or bpy.data.materials.new(mname)
        if not mat.use_nodes:
            mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = (r, g, b, 1.0)
            if "Metallic" in bsdf.inputs:
                bsdf.inputs["Metallic"].default_value = met
            if "Roughness" in bsdf.inputs:
                bsdf.inputs["Roughness"].default_value = rough
        mat.diffuse_color = (r, g, b, 1.0)
        mats[key] = mat
    return mats


def _pipe_radius_m(conduit_spec: str, system: str) -> float:
    low = conduit_spec.lower()
    if "110" in low:
        return 0.045
    if "75" in low:
        return 0.032
    if "50" in low or system == "drain":
        return 0.024
    if "25" in low:
        return 0.015
    if "16" in low:
        return 0.011
    return 0.013


def _add_oriented_box(name: str, center_mm: list[float], size_mm: list[float], rot_deg: float, mat) -> object:
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    sx, sy, sz = (max(0.002, float(v) / 1000.0) for v in size_mm)
    bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts[:])
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = (float(center_mm[0]) / 1000.0, float(center_mm[1]) / 1000.0, float(center_mm[2]) / 1000.0)
    obj.rotation_euler = (0.0, 0.0, math.radians(float(rot_deg)))
    obj.data.materials.append(mat)
    bpy.context.collection.objects.link(obj)
    return obj


def _add_open_junction_box(name: str, center_mm: list[float], size_mm: list[float], rot_deg: float, mat) -> object:
    """Build 5-sided open-front 86 junction box or panel housing recessed into the wall."""
    sx, sy, sz = (max(0.012, float(v) / 1000.0) for v in size_mm)
    wall_t = 0.004
    bm = bmesh.new()
    # Outer shell minus inner cavity shifted toward +Y/-Y room opening -> use 5 thin slabs for crisp edges
    parts = [
        ((0.0, 0.0, -sz / 2.0 + wall_t / 2.0), (sx, sy, wall_t)),
        ((0.0, 0.0, sz / 2.0 - wall_t / 2.0), (sx, sy, wall_t)),
        ((-sx / 2.0 + wall_t / 2.0, 0.0, 0.0), (wall_t, sy, sz)),
        ((sx / 2.0 - wall_t / 2.0, 0.0, 0.0), (wall_t, sy, sz)),
        ((0.0, 0.0, 0.0), (sx - wall_t, wall_t, sz - wall_t)),
    ]
    for (ox, oy, oz), (px, py, pz) in parts:
        res = bmesh.ops.create_cube(bm, size=1.0)
        vts = res["verts"]
        bmesh.ops.scale(bm, vec=(max(0.002, px), max(0.002, py), max(0.002, pz)), verts=vts)
        bmesh.ops.translate(bm, vec=(ox, oy, oz), verts=vts)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = (float(center_mm[0]) / 1000.0, float(center_mm[1]) / 1000.0, float(center_mm[2]) / 1000.0)
    obj.rotation_euler = Euler((0.0, 0.0, math.radians(float(rot_deg))), "XYZ")
    obj.data.materials.append(mat)
    bpy.context.collection.objects.link(obj)
    return obj


def _inject_bridge_bumps(pts_mm: list[list[float]], bridge_pts_mm: list[list[float]]) -> list[tuple[float, float, float]]:
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in pts_mm]
    if not bridge_pts_mm:
        return pts
    for bp in bridge_pts_mm:
        bx, by, _ = float(bp[0]), float(bp[1]), float(bp[2])
        updated: list[tuple[float, float, float]] = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            dx, dy, dz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            hlen = math.hypot(dx, dy)
            if abs(dz) <= 40.0 and hlen >= 220.0:
                t = ((bx - a[0]) * dx + (by - a[1]) * dy) / (hlen * hlen)
                px, py = a[0] + t * dx, a[1] + t * dy
                if 0.12 <= t <= 0.88 and math.hypot(bx - px, by - py) <= 45.0:
                    ux, uy = dx / hlen, dy / hlen
                    d_mid = t * hlen
                    z_base = a[2] + t * dz
                    for off, lift in ((-95.0, 0.0), (-45.0, 28.0), (0.0, 30.0), (45.0, 28.0), (95.0, 0.0)):
                        s = max(15.0, min(hlen - 15.0, d_mid + off))
                        updated.append((a[0] + ux * s, a[1] + uy * s, z_base + lift))
            updated.append(b)
        pts = updated
    return pts


def _fillet_3d_polyline_m(pts_mm: list[tuple[float, float, float]], radius_mm: float = 60.0) -> list[tuple[float, float, float]]:
    if len(pts_mm) <= 2:
        return [(p[0] / 1000.0, p[1] / 1000.0, p[2] / 1000.0) for p in pts_mm]
    out: list[tuple[float, float, float]] = [(pts_mm[0][0] / 1000.0, pts_mm[0][1] / 1000.0, pts_mm[0][2] / 1000.0)]
    for i in range(1, len(pts_mm) - 1):
        p0, p1, p2 = Vector(pts_mm[i - 1]), Vector(pts_mm[i]), Vector(pts_mm[i + 1])
        v_in, v_out = p0 - p1, p2 - p1
        l_in, l_out = v_in.length, v_out.length
        if l_in < 25.0 or l_out < 25.0:
            out.append((p1.x / 1000.0, p1.y / 1000.0, p1.z / 1000.0))
            continue
        u_in, u_out = v_in.normalized(), v_out.normalized()
        if u_in.dot(u_out) < -0.98:
            out.append((p1.x / 1000.0, p1.y / 1000.0, p1.z / 1000.0))
            continue
        cut = min(radius_mm, l_in * 0.35, l_out * 0.35)
        a, c = p1 + u_in * cut, p1 + u_out * cut
        for k in range(5):
            t = k / 4.0
            # Quadratic Bezier smooth moon-bend corner
            q = (1.0 - t) ** 2 * a + 2.0 * (1.0 - t) * t * p1 + (t ** 2) * c
            out.append((q.x / 1000.0, q.y / 1000.0, q.z / 1000.0))
    last = pts_mm[-1]
    out.append((last[0] / 1000.0, last[1] / 1000.0, last[2] / 1000.0))
    return out


def _sweep_tube_mesh(name: str, pts_m: list[tuple[float, float, float]], radius_m: float, mat) -> object | None:
    if len(pts_m) < 2:
        return None
    cdata = bpy.data.curves.new(f"_crv_{name}", type="CURVE")
    cdata.dimensions = "3D"
    cdata.bevel_depth = radius_m
    cdata.bevel_resolution = 3
    cdata.use_fill_caps = True
    sp = cdata.splines.new(type="POLY")
    sp.points.add(len(pts_m) - 1)
    for idx, (x, y, z) in enumerate(pts_m):
        sp.points[idx].co = (x, y, z, 1.0)
    tmp_obj = bpy.data.objects.new(f"_tmp_{name}", cdata)
    bpy.context.collection.objects.link(tmp_obj)
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    eval_obj = tmp_obj.evaluated_get(deps)
    mesh = bpy.data.meshes.new_from_object(eval_obj)
    mesh.name = name
    bpy.context.collection.objects.unlink(tmp_obj)
    bpy.data.objects.remove(tmp_obj)
    bpy.data.curves.remove(cdata)

    obj = bpy.data.objects.new(name, mesh)
    obj.data.materials.append(mat)
    bpy.context.collection.objects.link(obj)
    return obj


def build_mep_3d(data: dict[str, object]) -> int:
    """Build 3D wall/floor chase grooves, 86 boxes, filleted color-coded conduits, and foil bridge sleeves."""
    mep_3d = data.get("mep_3d")
    variant = data.get("variant") or {}
    mep_raw = variant.get("mep") if isinstance(variant, dict) else None
    if not isinstance(mep_3d, dict) or not isinstance(mep_raw, dict):
        return 0

    mats = _make_mep_materials()
    created = 0

    # 1. Groove First: Wall trench liners + Floor groove channels + 86 junction boxes
    for wg in mep_3d.get("wall_grooves", []):  # type: ignore[union-attr]
        _add_oriented_box(f"Mep_Groove_{wg['room_id']}_{wg['id']}", wg["liner_center_mm"], wg["liner_size_mm"], wg["rot_deg"], mats["groove"])
        created += 1
    for fg in mep_3d.get("floor_grooves", []):  # type: ignore[union-attr]
        pts = fg.get("pts_mm") or []
        for k, (a, b) in enumerate(zip(pts, pts[1:])):
            dx, dy = float(b[0]) - float(a[0]), float(b[1]) - float(a[1])
            seg = math.hypot(dx, dy)
            if seg >= 15.0:
                ang = math.degrees(math.atan2(dy, dx))
                _add_oriented_box(f"Mep_FloorGroove_{fg['room_id']}_{fg['id']}_{k}", [(a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0, 2.0], [seg, float(fg["width_mm"]), 4.0], ang, mats["groove"])
                created += 1
    for pk in mep_3d.get("box_pockets", []):  # type: ignore[union-attr]
        _add_open_junction_box(f"Mep_Box_{pk['room_id']}_{pk['point_id']}", pk["box_center_mm"], pk["box_size_mm"], pk["rot_deg"], mats["box86"])
        created += 1

    # 2. Conduit/Pipe Second: Live-wire R=60mm filleted tubes + +28mm bridge bends + 300mm foil sleeves
    bridges_by_run: dict[str, list[list[float]]] = {}
    foil_crossings: list[dict[str, object]] = []
    for cx in mep_3d.get("crossings", []):  # type: ignore[union-attr]
        bridges_by_run.setdefault(str(cx["over_run_id"]), []).append(cx["point_3d_mm"])
        if cx.get("foil_shield"):
            foil_crossings.append(cx)

    for run in mep_raw.get("runs", []):  # type: ignore[union-attr]
        rid, sys_k = str(run["id"]), str(run["system"])
        raw_pts = run.get("pts_3d_mm") or []
        if len(raw_pts) < 2:
            continue
        bridged = _inject_bridge_bumps(raw_pts, bridges_by_run.get(rid, []))
        filleted_m = _fillet_3d_polyline_m(bridged, radius_mm=60.0 if sys_k in {"power", "light", "weak"} else 35.0)
        rad_m = _pipe_radius_m(str(run.get("conduit_spec", "")), sys_k)
        if _sweep_tube_mesh(f"Mep_Run_{sys_k}_{rid}", filleted_m, rad_m, mats.get(sys_k, mats["power"])) is not None:
            created += 1

    for idx_f, fcx in enumerate(foil_crossings, start=1):
        px, py, pz = (float(v) for v in fcx["point_3d_mm"])  # type: ignore[union-attr]
        sleeve_pts = [((px - 110.0) / 1000.0, py / 1000.0, (pz + 28.0) / 1000.0), ((px + 110.0) / 1000.0, py / 1000.0, (pz + 28.0) / 1000.0)]
        if _sweep_tube_mesh(f"Mep_Foil_{idx_f}", sleeve_pts, 0.0165, mats["foil"]) is not None:
            created += 1
    vis = bool(data.get("mep_render_visible", False))
    for obj in bpy.data.objects:
        if obj.name.startswith("Mep_"):
            obj.hide_render = not vis
    return created
