"""Pure-Python zero-Blender architectural white-model COLLADA (.dae) + 4-level SketchUp hierarchy exporter."""

from __future__ import annotations
import json, math, re
from html import escape
from pathlib import Path
from pydantic import BaseModel
from shapely.geometry import Polygon
from forma.blender.build_floor import build_fused_wall_data
from forma.blender.hardscape_prep import build_hardscape_data
from forma.schema import SceneItem
from forma.spatial.geom import wall_unit_vectors
from forma.spatial.solver import ResolvedScene

MILLWORK_SYMS = {"feature_wall", "sill", "sink_cabinet", "cooktop_cabinet", "fireplace", "screen", "tatami", "open_shelf", "wall_cabinet", "hood_wall_cab", "study_wall_cab", "tatami_wardrobe", "integrated_study_desk"}
CLAY_TONES: dict[str, tuple[tuple[float, float, float], float]] = {
    "wall_ext": ((0.88, 0.86, 0.83), 0.75), "wall_int": ((0.92, 0.90, 0.87), 0.78), "floor": ((0.82, 0.79, 0.75), 0.82), "ceiling": ((0.95, 0.94, 0.92), 0.85),
    "frame": ((0.42, 0.40, 0.38), 0.45), "glass": ((0.84, 0.91, 0.94), 0.15), "door_leaf": ((0.86, 0.82, 0.76), 0.55), "obstacle": ((0.64, 0.62, 0.60), 0.70),
    "carcass": ((0.76, 0.71, 0.65), 0.62), "fronts": ((0.90, 0.87, 0.82), 0.50), "furniture": ((0.85, 0.83, 0.79), 0.68), "sanitary": ((0.95, 0.95, 0.94), 0.30),
}
_QUAD_FACES = ([0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7])


class ClayBoxPart(BaseModel):
    """Deterministic oriented 3D box or polygon prism primitive for COLLADA white-model export."""
    display_name: str; center_mm: tuple[float, float, float]; size_mm: tuple[float, float, float]; group_path: list[str]; skp_tag: str
    rot_deg: float = 0.0; tone: str = "furniture"; room_id: str | None = None; ring_xy_mm: list[tuple[float, float]] | None = None

def _safe_id(raw: str) -> str: return re.sub(r"[^A-Za-z0-9_.-]+", "_", raw) or "id"
def clean_label(raw: str) -> str: return re.sub(r"[\s/\\:|]+", "_", raw.strip()).strip("_") or "Unassigned"
def _wpos(px: float, py: float, pz: float, rot_deg: float, lx: float, ly: float, lz: float) -> tuple[float, float, float]:
    c, s = math.cos(math.radians(rot_deg)), math.sin(math.radians(rot_deg))
    return (round(px + lx * c - ly * s, 2), round(py + lx * s + ly * c, 2), round(pz + lz, 2))


def _ear_clip_ccw(ring_xy: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
    n = len(ring_xy)
    if n <= 3: return [(0, 1, 2)] if n == 3 else []
    cross = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    in_tri = lambda p, a, b, c: cross(a, b, p) >= -1e-6 and cross(b, c, p) >= -1e-6 and cross(c, a, p) >= -1e-6
    idxs, tris, guard = list(range(n)), [], n * n
    while len(idxs) > 3 and guard > 0:
        guard, clipped, m = guard - 1, False, len(idxs)
        for k in range(m):
            ia, ib, ic = idxs[(k - 1) % m], idxs[k], idxs[(k + 1) % m]
            a, b, c = ring_xy[ia], ring_xy[ib], ring_xy[ic]
            if cross(a, b, c) > 1e-6 and not any(in_tri(ring_xy[j], a, b, c) for j in idxs if j not in (ia, ib, ic)):
                tris.append((ia, ib, ic)); idxs.pop(k); clipped = True; break
        if not clipped: break
    return ([*tris, (idxs[0], idxs[1], idxs[2])] if len(idxs) == 3 else tris) or [(0, i, i + 1) for i in range(1, n - 1)]


def _mesh_geom_xml(gid: str, pts: list[tuple[float, float, float]], faces: list[list[int]], mat_sym: str) -> str:
    pos_s, vc_s, p_s, eg = " ".join(f"{x:.2f} {y:.2f} {z:.2f}" for x, y, z in pts), " ".join(str(len(f)) for f in faces), " ".join(str(vi) for f in faces for vi in f), escape(gid)
    return f'    <geometry id="{eg}" name="{eg}"><mesh><source id="{eg}-pos"><float_array id="{eg}-pos-arr" count="{len(pts) * 3}">{pos_s}</float_array><technique_common><accessor source="#{eg}-pos-arr" count="{len(pts)}" stride="3"><param name="X" type="float"/><param name="Y" type="float"/><param name="Z" type="float"/></accessor></technique_common></source><vertices id="{eg}-vtx"><input semantic="POSITION" source="#{eg}-pos"/></vertices><polylist material="{escape(mat_sym)}" count="{len(faces)}"><input semantic="VERTEX" source="#{eg}-vtx" offset="0"/><vcount>{vc_s}</vcount><p>{p_s}</p></polylist></mesh></geometry>'

def _prism_geom_xml(gid: str, ring_xy: list[tuple[float, float]], z0: float, z1: float, mat_sym: str) -> str:
    area2 = sum(ring_xy[i][0] * ring_xy[(i + 1) % len(ring_xy)][1] - ring_xy[(i + 1) % len(ring_xy)][0] * ring_xy[i][1] for i in range(len(ring_xy)))
    ccw = list(ring_xy) if area2 >= 0.0 else list(reversed(ring_xy))
    n, tris = len(ccw), _ear_clip_ccw(ccw)
    faces = [*([c, b, a] for a, b, c in tris), *([n + a, n + b, n + c] for a, b, c in tris), *([i, (i + 1) % n, n + ((i + 1) % n), n + i] for i in range(n))]
    return _mesh_geom_xml(gid, [(x, y, z0) for x, y in ccw] + [(x, y, z1) for x, y in ccw], faces, mat_sym)

def _part_geom_xml(gid: str, part: ClayBoxPart, mat_sym: str) -> str:
    if part.ring_xy_mm and len(part.ring_xy_mm) >= 3:
        z0 = part.center_mm[2] - part.size_mm[2] / 2.0
        return _prism_geom_xml(gid, part.ring_xy_mm, z0, z0 + part.size_mm[2], mat_sym)
    (cx, cy, cz), (hx, hy, hz) = part.center_mm, (part.size_mm[0] / 2.0, part.size_mm[1] / 2.0, part.size_mm[2] / 2.0)
    c, s = math.cos(math.radians(part.rot_deg)), math.sin(math.radians(part.rot_deg))
    pts = [(cx + lx * c - ly * s, cy + lx * s + ly * c, cz + dz) for dz in (-hz, hz) for lx, ly in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy))]
    return _mesh_geom_xml(gid, pts, list(_QUAD_FACES), mat_sym)


def compile_item_clay_parts(it: SceneItem, rlbl: str) -> list[ClayBoxPart]:
    """Compile one `SceneItem` into orientation-aware (+Y front) parts with split Carcass/Doors for millwork."""
    if it.computed_transform is None: return []
    tf, (w, d, h) = it.computed_transform, (float(v) for v in it.size_mm)
    px, py, pz, rot = float(tf.x_mm), float(tf.y_mm), float(tf.z_mm), float(tf.rot_deg)
    iid, nm, cat, sym, rid = it.id, clean_label(it.name or it.id), it.category, str(it.symbol or ""), it.room_id
    ulbl, out = f"Item_{iid}_{nm}", []
    box = lambda sub, lx, ly, lz, sx, sy, sz, tone, gp, tag: out.append(ClayBoxPart(display_name=f"{sub}_{iid}", center_mm=_wpos(px, py, pz, rot, lx, ly, lz), size_mm=(round(max(4.0, sx), 2), round(max(4.0, sy), 2), round(max(4.0, sz), 2)), rot_deg=round(rot, 2), tone=tone, room_id=rid, group_path=gp, skp_tag=tag))
    boxes = lambda gp, tag, specs: [box(sub, lx, ly, lz, sx, sy, sz, tone, gp, tag) for sub, lx, ly, lz, sx, sy, sz, tone in specs]

    if sym in {"curtain", "sheer"}:
        box("CurtainMass", 0.0, 0.0, h / 2.0, w, max(35.0, d), h, "ceiling", ["06_灯具五金软装_Fixtures_Decor", rlbl, "01_窗帘纱帘_Curtains"], "06a_窗帘布艺_Curtains")
    elif cat in {"wardrobe", "cabinet"} or it.lod200 is not None or sym in MILLWORK_SYMS:
        lod, gp_c, gp_d = it.lod200, ["04_定制木作_Custom_Millwork", rlbl, ulbl, "01_Carcass_柜体骨架与台面"], ["04_定制木作_Custom_Millwork", rlbl, ulbl, "02_Fronts_门板抽面"]
        if it.polygon_mm and len(it.polygon_mm) >= 3:
            ring = [(round(float(p[0]), 2), round(float(p[1]), 2)) for p in it.polygon_mm]
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            return [ClayBoxPart(display_name=f"Carcass_Poly_{iid}", center_mm=(round((min(xs) + max(xs)) / 2.0, 2), round((min(ys) + max(ys)) / 2.0, 2), round(pz + h / 2.0, 2)), size_mm=(round(max(20.0, max(xs) - min(xs)), 2), round(max(20.0, max(ys) - min(ys)), 2), round(h, 2)), tone="carcass", room_id=rid, group_path=gp_c, skp_tag="04a_木作柜体骨架_Carcass", ring_xy_mm=ring)]
        toe = float(lod.toe_kick_mm if lod is not None else 85.0) if (pz < 200.0 and h >= 550.0) else 0.0
        cnt, fstyle, body_h, door_t = max(1, int(lod.door_count if (lod and lod.door_count) else max(2, round(w / 480.0)))), str(lod.front_style if lod is not None else "solid_doors"), max(40.0, h - toe), 18.0
        if toe >= 20.0: box("Carcass_Toe", 0.0, -20.0, toe / 2.0, w, max(50.0, d - 40.0), toe, "frame", gp_c, "04a_木作柜体骨架_Carcass")
        box("Carcass_Body", 0.0, -door_t / 2.0, toe + body_h / 2.0, w, max(40.0, d - door_t), body_h, "carcass", gp_c, "04a_木作柜体骨架_Carcass")
        if fstyle == "open_shelf" or sym == "open_shelf":
            n_sh = max(2, min(6, round(body_h / 380.0) - 1))
            boxes(gp_c, "04a_木作柜体骨架_Carcass", [(f"Carcass_Shelf_{k}", 0.0, -10.0, toe + 22.0 + (body_h - 44.0) * k / (n_sh + 1), max(80.0, w - 40.0), max(40.0, d - 32.0), 20.0, "carcass") for k in range(1, n_sh + 1)])
        elif sym not in {"feature_wall", "sill"}:
            bays = list(lod.bays) if (lod and lod.bays) else []
            if ("斗柜" in nm) or (bool(bays) and all(b.kind == "drawers" for b in bays) and lod is not None and lod.door_count == 1):
                n_drw = len(bays) if len(bays) >= 3 else max(4, min(6, round(body_h / 200.0)))
                dh, dw = max(45.0, (body_h - 8.0 * (n_drw + 1)) / n_drw), max(60.0, w - 6.0)
                for k in range(n_drw):
                    lz = toe + 8.0 + dh / 2.0 + k * (dh + 8.0)
                    boxes(gp_d, "04b_木作门板抽面_Doors", [(f"Drawer_{k}", 0.0, d / 2.0 - 8.0, lz, dw, door_t + 2.0, dh, "fronts"), (f"Drawer_Pull_{k}", 0.0, d / 2.0 + 6.0, lz + dh * 0.14, min(220.0, dw * 0.28), 10.0, 12.0, "frame")])
            else:
                dw = max(60.0, (w - 2.0 * (cnt + 1)) / cnt)
                for k in range(cnt):
                    lx = -w / 2.0 + 2.0 + dw / 2.0 + k * (dw + 2.0)
                    specs = [(f"Door_Low_{k}", lx, d / 2.0 - 9.0, toe + (870.0 - toe) / 2.0, dw, door_t, max(80.0, 868.0 - toe), "fronts"), (f"Door_Up_{k}", lx, d / 2.0 - 9.0, 1490.0 + (h - 1490.0) / 2.0, dw, door_t, max(80.0, h - 1492.0), "fronts")] if (fstyle == "middle_open" and h >= 1800.0) else [(f"Door_{k}", lx, d / 2.0 - 9.0, toe + body_h / 2.0, dw, door_t, max(60.0, body_h - 4.0), "fronts")]
                    boxes(gp_d, "04b_木作门板抽面_Doors", specs)
    elif cat == "sanitary":
        gp_s = ["06_灯具五金软装_Fixtures_Decor", rlbl, f"04_卫浴洁具_{ulbl}"]
        if "马桶" in nm or max(w, d) <= 820.0:
            boxes(gp_s, "06d_卫浴洁具_Sanitary", [("WC_Tank", 0.0, -d / 2.0 + 95.0, min(h, 760.0) / 2.0, w * 0.88, 190.0, min(h, 760.0), "sanitary"), ("WC_Bowl", 0.0, 80.0, 200.0, w * 0.84, max(240.0, d - 190.0), 400.0, "sanitary")])
        elif "淋浴" in nm or sym.startswith("shower"):
            boxes(gp_s, "06d_卫浴洁具_Sanitary", [("Shower_Curb", 0.0, d / 2.0 - 30.0, 25.0, w, 60.0, 50.0, "obstacle"), ("Shower_Glass", 0.0, d / 2.0 - 30.0, h / 2.0, max(120.0, w - 20.0), 12.0, max(200.0, h - 50.0), "glass")])
        else:
            box("Vanity_Body", 0.0, 0.0, h / 2.0, w, d, h, "carcass", ["04_定制木作_Custom_Millwork", rlbl, ulbl, "01_Carcass_柜体骨架与台面"], "04a_木作柜体骨架_Carcass")
    else:
        gp_f, tag_f = ["05_活动家具_Loose_Furniture", rlbl, ulbl], "05_活动家具_Loose_Furniture"
        if cat == "sofa":
            sh, arm_w, bk_d, ah = min(430.0, h * 0.52), min(180.0, w * 0.12), min(210.0, d * 0.24), min(h * 0.78, 620.0)
            boxes(gp_f, tag_f, [("Sofa_Seat", 0.0, bk_d / 2.0, sh / 2.0, max(120.0, w - arm_w * 2), max(120.0, d - bk_d), sh, "furniture"), ("Sofa_Back", 0.0, -d / 2.0 + bk_d / 2.0, h / 2.0, w, bk_d, h, "furniture"), ("Sofa_ArmL", -(w / 2.0 - arm_w / 2.0), bk_d / 2.0, ah / 2.0, arm_w, max(120.0, d - bk_d), ah, "furniture"), ("Sofa_ArmR", w / 2.0 - arm_w / 2.0, bk_d / 2.0, ah / 2.0, arm_w, max(120.0, d - bk_d), ah, "furniture")])
        elif cat == "bed":
            mh, hb_d = min(460.0, h * 0.44), min(110.0, d * 0.06)
            boxes(gp_f, tag_f, [("Bed_Base", 0.0, hb_d / 2.0, mh / 2.0, w, max(200.0, d - hb_d), mh, "furniture"), ("Bed_Headboard", 0.0, -d / 2.0 + hb_d / 2.0, h / 2.0, w, hb_d, h, "carcass")])
        elif cat in {"chair", "table", "desk"}:
            sh = min(450.0, h * 0.54)
            top_specs = [("Chair_Seat", 0.0, 25.0, sh - 22.0, w, max(100.0, d - 50.0), 44.0, "furniture"), ("Chair_Back", 0.0, -d / 2.0 + 25.0, sh + (h - sh) / 2.0, w, 46.0, max(80.0, h - sh), "furniture")] if cat == "chair" else [("Table_Top", 0.0, 0.0, h - 22.0, w, d, 44.0, "carcass")]
            leg_h, ls, pad, pfx = (max(80.0, sh - 44.0), 34.0, 42.0, "Chair") if cat == "chair" else (max(80.0, h - 44.0), 48.0, 55.0, "Table")
            boxes(gp_f, tag_f, [*top_specs, *((f"{pfx}_Leg{lt}", sx_s * max(20.0, w / 2.0 - pad), sy_s * max(20.0, d / 2.0 - pad), leg_h / 2.0, ls, ls, leg_h, "frame") for sx_s, sy_s, lt in ((-1, -1, "BL"), (-1, 1, "FL"), (1, -1, "BR"), (1, 1, "FR")))])
        elif cat == "appliance":
            if any(k in nm for k in ("洗", "烘")) or sym in {"washer", "dryer", "washer_dryer"}:
                drums = [h * 0.28, h * 0.72] if h >= 1250.0 else [h * 0.48]
                boxes(gp_f, tag_f, [("App_Body", 0.0, -8.0, h / 2.0, w, max(120.0, d - 16.0), h, "sanitary"), *((f"App_Drum_{i}", 0.0, d / 2.0 - 8.0, dz, min(420.0, w * 0.64), 22.0, min(420.0, h * (0.30 if len(drums) > 1 else 0.52)), "frame") for i, dz in enumerate(drums))])
            else:
                doors = [(f"App_Door{dt}", sgn * ((w - 6.0) / 4.0 + 1.5), d / 2.0 - 12.0, h / 2.0, (w - 6.0) / 2.0, 24.0, max(100.0, h - 8.0), "sanitary") for sgn, dt in ((-1.0, "L"), (1.0, "R"))] if w >= 720.0 else ([("App_DoorLow", 0.0, d / 2.0 - 12.0, h * 0.24, max(100.0, w - 4.0), 24.0, h * 0.46, "sanitary"), ("App_DoorUp", 0.0, d / 2.0 - 12.0, h * 0.74, max(100.0, w - 4.0), 24.0, h * 0.50, "sanitary")] if h >= 1300.0 else [("App_Door", 0.0, d / 2.0 - 12.0, h / 2.0, max(100.0, w - 4.0), 24.0, max(100.0, h - 8.0), "sanitary")])
                boxes(gp_f, tag_f, [("App_Body", 0.0, -14.0, h / 2.0, w, max(120.0, d - 28.0), h, "carcass"), *doors])
        else:
            box("Mass_Block", 0.0, 0.0, h / 2.0, w, d, h, "furniture", gp_f, tag_f)
    return out


def compile_floor_clay_parts(scene: ResolvedScene, *, include_ceilings: bool = True) -> list[ClayBoxPart]:
    """Compile doors, windows, beams/obstacles, room slabs, and items into `ClayBoxPart` primitives."""
    parts, rooms, walls_by_id = [], {r.id: f"Room_{r.id}_{clean_label(r.name or r.id)}" for r in scene.rooms}, {w.id: w for w in scene.active_walls}
    for op in scene.active_openings:
        wall = walls_by_id.get(op.wall_id)
        if wall is None: continue
        wlen, ux, uy, _, _ = wall_unit_vectors(wall)
        if wlen < 10.0: continue
        ang, thk, omid, ow, oh, osill = math.degrees(math.atan2(uy, ux)), float(wall.thickness_mm), float(op.offset_mm) + float(op.width_mm) / 2.0, float(op.width_mm), float(op.height_mm), float(op.sill_mm)
        ox, oy, oz = wall.start[0] + ux * omid, wall.start[1] + uy * omid, osill + oh / 2.0
        if op.kind in {"window", "sliding_door"}:
            gp_w = ["02_墙体门窗_Walls_Openings", "03_窗户系统_Windows", f"Window_{op.id}"]
            parts.extend([ClayBoxPart(display_name=f"WindowGlass_{op.id}", center_mm=(round(ox, 2), round(oy, 2), round(oz, 2)), size_mm=(round(max(40.0, ow - 50.0), 2), 16.0, round(max(40.0, oh - 50.0), 2)), rot_deg=round(ang, 2), tone="glass", group_path=gp_w, skp_tag="02c_门窗隔断_Openings"), *(ClayBoxPart(display_name=f"Obs_Win{ftag}_{op.id}", center_mm=(round(ox, 2), round(oy, 2), round(oz + dz, 2)), size_mm=(round(ow, 2), 58.0, 36.0), rot_deg=round(ang, 2), tone="frame", group_path=gp_w, skp_tag="02c_门窗隔断_Openings") for ftag, dz in (("Top", oh / 2.0 - 18.0), ("Bot", -oh / 2.0 + 18.0)))])
        elif op.kind == "door":
            gp_d, lw, sw = ["02_墙体门窗_Walls_Openings", "04_室内门总成_Doors", f"Door_{op.id}"], max(80.0, ow - 24.0), str(op.swing or "in_left")
            is_in, is_left = sw.startswith("in_"), sw.endswith("_left")
            h_off, l_ang = (-(ow / 2.0 - 14.0) if is_left else (ow / 2.0 - 14.0)), math.radians((ang if is_left else (ang + 180.0)) + (1.0 if is_in else -1.0) * (1.0 if is_left else -1.0) * 12.0)
            parts.extend([ClayBoxPart(display_name=f"Obs_DoorHead_{op.id}", center_mm=(round(ox, 2), round(oy, 2), round(osill + oh + 20.0, 2)), size_mm=(round(ow + 90.0, 2), round(thk + 28.0, 2), 40.0), rot_deg=round(ang, 2), tone="frame", group_path=gp_d, skp_tag="02c_门窗隔断_Openings"), ClayBoxPart(display_name=f"Obs_DoorLeaf_{op.id}", center_mm=(round(ox + ux * h_off + math.cos(l_ang) * lw / 2.0, 2), round(oy + uy * h_off + math.sin(l_ang) * lw / 2.0, 2), round(oz, 2)), size_mm=(round(lw, 2), 44.0, round(max(100.0, oh - 12.0), 2)), rot_deg=round(math.degrees(l_ang), 2), tone="door_leaf", group_path=gp_d, skp_tag="02c_门窗隔断_Openings")])
    ceil_h = float(scene.base_shell.ceiling_height_mm)
    for obs in scene.base_shell.fixed_obstacles:
        is_beam = obs.kind == "beam"
        z0 = float(obs.soffit_z_mm) if (is_beam and obs.soffit_z_mm is not None) else 0.0
        oh = (min(float(obs.height_mm), max(20.0, ceil_h - z0)) if obs.height_mm is not None else max(20.0, ceil_h - z0)) if (is_beam and obs.soffit_z_mm is not None) else float(obs.height_mm or ceil_h)
        bw, bd = float(obs.width_mm), float(obs.depth_mm)
        bw, bd = ((bw - 24.0, bd) if bw >= bd else (bw, bd - 24.0)) if (is_beam and max(bw, bd) > 100.0) else (bw, bd)
        parts.append(ClayBoxPart(display_name=f"{'Ceiling_Beam' if is_beam else 'Obs'}_{obs.id}", center_mm=(round(obs.center[0], 2), round(obs.center[1], 2), round(z0 + oh / 2.0, 2)), size_mm=(round(max(20.0, bw), 2), round(max(20.0, bd), 2), round(max(20.0, oh), 2)), tone="ceiling" if is_beam else "obstacle", room_id=obs.room_id, group_path=["01_吊顶系统_Ceilings", "Structure_Beams"] if is_beam else ["02_墙体门窗_Walls_Openings", "Structure"], skp_tag="01_吊顶系统_Ceilings" if is_beam else "02_墙体门窗_Walls_Openings"))
    hs_ceils = {str(c["room_id"]): float(c["soffit_z_mm"]) for c in build_hardscape_data(scene).get("ceilings", [])} if include_ceilings else {}  # type: ignore[union-attr]
    for room in scene.rooms:
        poly = Polygon(room.polygon)
        if poly.area < 10_000.0: continue
        minx, miny, maxx, maxy = poly.bounds
        rlbl, ring = rooms[room.id], [(round(float(p[0]), 2), round(float(p[1]), 2)) for p in list(poly.exterior.coords)[:-1]]
        parts.append(ClayBoxPart(display_name=f"Floor_{room.id}", center_mm=(round((minx + maxx) / 2.0, 2), round((miny + maxy) / 2.0, 2), -10.0), size_mm=(round(maxx - minx, 2), round(maxy - miny, 2), 20.0), tone="floor", room_id=room.id, group_path=["03_地面铺装_Floors_Rugs", rlbl, "Floors"], skp_tag="03_地面铺装_Floors_Rugs", ring_xy_mm=ring))
        if include_ceilings:
            sof_z, ch = hs_ceils.get(room.id, ceil_h), max(24.0, ceil_h - hs_ceils.get(room.id, ceil_h) + 20.0)
            parts.append(ClayBoxPart(display_name=f"Ceiling_{room.id}", center_mm=(round((minx + maxx) / 2.0, 2), round((miny + maxy) / 2.0, 2), round(sof_z + ch / 2.0, 2)), size_mm=(round(maxx - minx, 2), round(maxy - miny, 2), round(ch, 2)), tone="ceiling", room_id=room.id, group_path=["01_吊顶系统_Ceilings", rlbl, "Ceilings"], skp_tag="01_吊顶系统_Ceilings", ring_xy_mm=ring))
    for it in scene.items:
        parts.extend(compile_item_clay_parts(it, rooms.get(it.room_id or "", f"Room_{it.room_id or 'global'}")))
    return parts


def export_clay_dae_and_hierarchy(scene: ResolvedScene, dae_path: Path, hier_path: Path, *, include_ceilings: bool = True) -> int:
    """Write opening-cut segmented-wall + orientation-aware clay `.dae` and 4-level `skp_hierarchy.json` without Blender."""
    dae_path.parent.mkdir(parents=True, exist_ok=True); hier_path.parent.mkdir(parents=True, exist_ok=True)
    effects_xml, mats_xml, geoms_xml, nodes_xml, leaves, seq = [], [], [], [], {}, 0
    for tone, ((r, g, b), _) in CLAY_TONES.items():
        tr = '<transparent opaque="A_ONE"><color>1 1 1 1</color></transparent><transparency><float>0.28</float></transparency>' if tone == "glass" else ""
        effects_xml.append(f'    <effect id="fx_{tone}"><profile_COMMON><technique sid="common"><lambert><diffuse><color>{r:.3f} {g:.3f} {b:.3f} 1</color></diffuse>{tr}</lambert></technique></profile_COMMON></effect>')
        mats_xml.append(f'    <material id="mat_{tone}" name="Clay_{tone}"><instance_effect url="#fx_{tone}"/></material>')

    def _emit(dname: str, geom_fn, tone: str, gpath: list[str], skp_tag: str) -> None:
        nonlocal seq
        seq += 1
        leaf_id, msym, gid = f"HDLEAF_{seq:04d}", f"msym_{tone}", f"HDLEAF_{seq:04d}__{_safe_id(dname)}"
        geoms_xml.append(geom_fn(gid, msym))
        nodes_xml.append(f'      <node id="n_{escape(gid)}" name="{escape(gid)}"><instance_geometry url="#{escape(gid)}"><bind_material><technique_common><instance_material symbol="{msym}" target="#mat_{tone}"/></technique_common></bind_material></instance_geometry></node>')
        leaves[leaf_id] = {"leaf_key": gid, "display_name": dname, "group_path": gpath, "skp_tag": skp_tag}

    wall_shells, _ = build_fused_wall_data(scene)
    for idx_w, sh in enumerate(wall_shells):
        ring = [(float(pt[0]), float(pt[1])) for pt in sh["outer"]]  # type: ignore[index]
        if len(ring) >= 3:
            wid, is_ext, z0, h_mm = str(sh.get("wall_id") or "main"), bool(sh.get("is_exterior", True)), float(sh.get("z_min_mm", 0.0)), float(sh["height_mm"])  # type: ignore[arg-type]
            sub = "01_外围承重墙_Exterior_Walls" if is_ext else "02_室内隔墙_Interior_Walls"
            _emit(f"Wall_{'Ext' if is_ext else 'Int'}_{wid}_b{idx_w}", lambda g, ms, r=ring, za=z0, zb=z0 + h_mm: _prism_geom_xml(g, r, za, zb, ms), "wall_ext" if is_ext else "wall_int", ["02_墙体门窗_Walls_Openings", sub, f"Wall_{wid}"], "02a_外围承重墙_Exterior_Walls" if is_ext else "02b_室内隔墙_Interior_Walls")
    for p in compile_floor_clay_parts(scene, include_ceilings=include_ceilings):
        _emit(p.display_name, lambda g, ms, pt=p: _part_geom_xml(g, pt, ms), p.tone if p.tone in CLAY_TONES else "furniture", p.group_path, p.skp_tag)
    dae_path.write_text("\n".join(['<?xml version="1.0" encoding="utf-8"?>', '<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">', '  <asset><unit name="millimeter" meter="0.001"/><up_axis>Z_UP</up_axis></asset>', "  <library_effects>", *effects_xml, "  </library_effects>", "  <library_materials>", *mats_xml, "  </library_materials>", "  <library_geometries>", *geoms_xml, "  </library_geometries>", '  <library_visual_scenes><visual_scene id="Scene" name="Scene">', *nodes_xml, "  </visual_scene></library_visual_scenes>", '  <scene><instance_visual_scene url="#Scene"/></scene>', "</COLLADA>"]), encoding="utf-8")
    hier_path.write_text(json.dumps({"schema": "forma_skp_hierarchy_v1", "leaf_count": seq, "leaves": leaves}, ensure_ascii=False, indent=2), encoding="utf-8")
    return seq
