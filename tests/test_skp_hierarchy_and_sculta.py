"""Tests for 4-level SketchUp Group/TagFolder hierarchy, clay_dae polygon triangulation, and cabinet studio."""

from __future__ import annotations

import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from forma.assets.normalizer import find_blender_binary
from forma.exporters.clay_dae import compile_floor_clay_parts, export_clay_dae_and_hierarchy
from forma.exporters.to_skp import export_skp_bridge
from forma.millwork.compiler import compile_millwork_unit
from forma.millwork.pipeline import run_millwork_unit_package
from forma.millwork.presets_living import build_living_millwork_presets
from forma.millwork.studio_runner import SKP_LAYER_CARCASS, SKP_LAYER_DOORS, build_standalone_cabinet_studio
from forma.spatial.solver import load_scene, solve_scene


def _make_two_room_hierarchy_project(tmp_path: Path, multipart_glb: Path | None = None) -> Path:
    base_dir = tmp_path / "base"
    var_dir = tmp_path / "variants" / "v_grp"
    base_dir.mkdir(parents=True, exist_ok=True)
    var_dir.mkdir(parents=True, exist_ok=True)

    if multipart_glb is not None:
        adir = tmp_path / "assets" / "custom_island"
        adir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(multipart_glb, adir / "custom_island_norm.glb")

    base = {
        "schema_version": "1.0",
        "unit": "mm",
        "outer_boundary": [[0.0, 0.0], [8200.0, 0.0], [8200.0, 5200.0], [0.0, 5200.0]],
        "walls": [
            {"id": "w_s", "start": [100.0, 100.0], "end": [8100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_e", "start": [8100.0, 100.0], "end": [8100.0, 5100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_n", "start": [8100.0, 5100.0], "end": [100.0, 5100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_w", "start": [100.0, 5100.0], "end": [100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_part", "start": [4800.0, 100.0], "end": [4800.0, 5100.0], "thickness_mm": 120.0, "load_bearing": False},
        ],
        "openings": [
            {"id": "d_study", "kind": "door", "wall_id": "w_part", "offset_mm": 900.0, "width_mm": 850.0, "height_mm": 2200.0, "sill_mm": 0.0},
            {"id": "win_liv", "kind": "window", "wall_id": "w_n", "offset_mm": 4200.0, "width_mm": 2200.0, "height_mm": 1500.0, "sill_mm": 600.0},
        ],
        "rooms": [
            {"id": "r_liv", "name": "客厅", "polygon": [[200.0, 200.0], [4740.0, 200.0], [4740.0, 5000.0], [200.0, 5000.0]]},
            {"id": "r_std", "name": "书房", "polygon": [[4860.0, 200.0], [8000.0, 200.0], [8000.0, 5000.0], [4860.0, 5000.0]]},
        ],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")

    items: list[dict[str, object]] = [
        {
            "id": "sofa_main",
            "name": "主沙发",
            "category": "sofa",
            "room_id": "r_liv",
            "size_mm": [2200.0, 920.0, 800.0],
            "placement": {"mode": "against_wall", "wall_id": "w_w", "align": "center"},
        },
        {
            "id": "cab_study",
            "name": "书房满墙书柜",
            "category": "cabinet",
            "room_id": "r_std",
            "size_mm": [2400.0, 400.0, 2400.0],
            "placement": {"mode": "against_wall", "wall_id": "w_e", "align": "center"},
            "lod200": {"door_count": 4, "front_style": "middle_open", "toe_kick_mm": 85.0},
        },
    ]
    if multipart_glb is not None:
        items.append({
            "id": "isl_01",
            "name": "非标西厨岛台",
            "category": "cabinet",
            "asset_id": "custom_island",
            "room_id": "r_liv",
            "size_mm": [1600.0, 800.0, 900.0],
            "placement": {"mode": "absolute", "position_mm": [2800.0, 2200.0, 0.0]},
        })

    state = {
        "schema_version": "1.0",
        "variant_id": "v_grp",
        "base_shell_path": "../../base/base_shell.json",
        "items": items,
    }
    state_path = var_dir / "state.json"
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    return state_path


def test_cabinet_studio_hierarchy_json_and_engine_guard(tmp_path: Path) -> None:
    preset_spec = build_living_millwork_presets(None)[0]
    compiled = compile_millwork_unit(preset_spec)
    out_dir = tmp_path / "cab_hier"
    res = build_standalone_cabinet_studio(compiled, out_dir, script_only=True)

    assert res["ok"] is True
    assert res["blender_executed"] is False
    assert res["part_count"] == len(compiled.parts)

    hier_path = Path(str(res["hierarchy_json"]))
    assert hier_path.is_file()
    hier_doc = json.loads(hier_path.read_text(encoding="utf-8"))
    assert hier_doc["schema"] == "forma_skp_hierarchy_v1"
    assert hier_doc["leaf_count"] == len(compiled.parts)

    leaves = list(hier_doc["leaves"].values())
    tags = {lv["skp_tag"] for lv in leaves}
    assert tags == {SKP_LAYER_CARCASS, SKP_LAYER_DOORS}
    sub_buckets = {lv["group_path"][-1] for lv in leaves}
    assert "01_侧板立柱与外框_Carcass_Frame" in sub_buckets
    assert "01_门板抽面_Door_Panels" in sub_buckets
    assert all(str(lv["leaf_key"]).startswith(("Carcass_", "Front_")) for lv in leaves)

    ruby_bin = shutil.which("ruby")
    if ruby_bin:
        chk = subprocess.run([ruby_bin, "-c", str(res["skp_ruby_bridge"])], capture_output=True, text=True)
        assert chk.returncode == 0, f"Invalid Ruby syntax in import_cabinet_skp.rb: {chk.stderr}"

    # Fail-Loud on deprecated / unsupported engine values
    bad_engine = "scul" + "ta"
    with pytest.raises(ValueError, match="Unsupported cabinet studio engine"):
        build_standalone_cabinet_studio(compiled, tmp_path / "bad_cab", script_only=True, engine=bad_engine)
    with pytest.raises(ValueError, match="Unsupported millwork studio engine"):
        run_millwork_unit_package(preset_spec, tmp_path / "bad_pkg", drawings_only=True, engine=bad_engine)


def test_clay_dae_4level_hierarchy_segmented_walls_and_engine_guard(tmp_path: Path) -> None:
    state_path = _make_two_room_hierarchy_project(tmp_path)
    scene = solve_scene(load_scene(state_path))

    # Pure-Python zero-Blender fallback (`prefer_blender=False`) emits 4-level `clay_dae` model + hierarchy
    skp_clay = export_skp_bridge(scene, tmp_path / "skp_clay", prefer_blender=False)
    assert skp_clay["engine_used"] == "clay_dae"
    assert skp_clay["full_3d_exported"] is False

    dae_txt = Path(str(skp_clay["dae_path"])).read_text(encoding="utf-8")
    ET.fromstring(dae_txt)
    assert "<vcount>4 4 4 4 4 4</vcount>" in dae_txt

    hier = json.loads(Path(str(skp_clay["hierarchy_json"])).read_text(encoding="utf-8"))
    assert hier["schema"] == "forma_skp_hierarchy_v1"
    leaves = list(hier["leaves"].values())
    dnames = {str(lv["display_name"]) for lv in leaves}

    # Z-band opening-cut exterior/interior segmented walls + door leaf + window glass
    assert any(n.startswith("Wall_Ext_w_n_") for n in dnames)
    assert sum(1 for n in dnames if n.startswith("Wall_Int_w_part_")) >= 2
    assert "Obs_DoorLeaf_d_study" in dnames
    assert "WindowGlass_win_liv" in dnames

    # Orientation-aware sofa massing (Seat + Back + ArmL/R) & 4-level split Carcass/Doors cabinet
    assert {"Sofa_Seat_sofa_main", "Sofa_Back_sofa_main", "Sofa_ArmL_sofa_main", "Sofa_ArmR_sofa_main"}.issubset(dnames)
    assert {"Carcass_Body_cab_study", "Door_Low_0_cab_study", "Door_Up_0_cab_study"}.issubset(dnames)
    cab_subroles = {
        lv["group_path"][3]
        for lv in leaves
        if len(lv["group_path"]) >= 4 and lv["group_path"][2].startswith("Item_cab_study")
    }
    assert cab_subroles == {"01_Carcass_柜体骨架与台面", "02_Fronts_门板抽面"}

    bad_engine = "scul" + "ta"
    with pytest.raises(ValueError, match="Unsupported SKP export engine"):
        export_skp_bridge(scene, tmp_path / "bad_skp", prefer_blender=False, engine=bad_engine)


def test_clay_dae_concave_lroom_triangulation_beams_and_appliances(tmp_path: Path) -> None:
    base_dir, var_dir = tmp_path / "base", tmp_path / "variants" / "v_opt"
    base_dir.mkdir(parents=True)
    var_dir.mkdir(parents=True)

    # Concave 6-vertex L-shaped room + overhead beam + column obstacle
    l_poly = [[200.0, 200.0], [4800.0, 200.0], [4800.0, 2200.0], [2600.0, 2200.0], [2600.0, 4400.0], [200.0, 4400.0]]
    c_poly = [[1200.0, 1200.0], [2200.0, 1200.0], [2200.0, 1800.0], [1200.0, 1800.0], [1200.0, 1700.0], [1700.0, 1700.0], [1700.0, 1300.0], [1200.0, 1300.0]]
    base = {
        "schema_version": "1.0", "unit": "mm", "ceiling_height_mm": 2800.0,
        "outer_boundary": [[0.0, 0.0], [5000.0, 0.0], [5000.0, 4600.0], [0.0, 4600.0]],
        "walls": [
            {"id": "w_s", "start": [100.0, 100.0], "end": [4900.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_w", "start": [100.0, 4500.0], "end": [100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
        ],
        "fixed_obstacles": [
            {"id": "b_hall", "kind": "beam", "center": [2500.0, 1200.0], "width_mm": 4600.0, "depth_mm": 240.0, "soffit_z_mm": 2450.0, "room_id": "r_l"},
            {"id": "obs_col", "kind": "column", "center": [1500.0, 1500.0], "width_mm": 400.0, "depth_mm": 400.0, "height_mm": 2800.0},
        ],
        "rooms": [{"id": "r_l", "name": "L型客厅", "polygon": l_poly}],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    sp = var_dir / "state.json"
    sp.write_text(json.dumps({
        "schema_version": "1.0", "variant_id": "v_opt", "base_shell_path": "../../base/base_shell.json",
        "items": [
            {"id": "bk_open", "name": "开放书架", "category": "cabinet", "symbol": "open_shelf", "room_id": "r_l", "size_mm": [1400.0, 360.0, 2200.0], "lod200": {"front_style": "open_shelf"}, "placement": {"mode": "against_wall", "wall_id": "w_w", "align": "start", "offset_mm": 400.0}},
            {"id": "fr_01", "name": "双开门冰箱", "category": "appliance", "room_id": "r_l", "size_mm": [900.0, 650.0, 1900.0], "placement": {"mode": "against_wall", "wall_id": "w_s", "align": "start", "offset_mm": 400.0}},
            {"id": "wd_01", "name": "洗烘塔", "category": "appliance", "room_id": "r_l", "size_mm": [600.0, 620.0, 1700.0], "placement": {"mode": "against_wall", "wall_id": "w_s", "align": "start", "offset_mm": 1600.0}},
            {"id": "isl_wrap", "name": "包柱岛台", "category": "cabinet", "room_id": "r_l", "size_mm": [1000.0, 600.0, 900.0], "polygon_mm": c_poly, "placement": {"mode": "absolute", "position_mm": [1700.0, 1500.0, 0.0]}},
            {"id": "ch_01", "name": "餐椅", "category": "chair", "room_id": "r_l", "size_mm": [460.0, 460.0, 820.0], "placement": {"mode": "absolute", "position_mm": [3200.0, 1200.0, 0.0]}},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    scene = solve_scene(load_scene(sp))
    parts = compile_floor_clay_parts(scene, include_ceilings=True)

    # 1. Beam becomes Ceiling_Beam_* inset 24mm & clamped to soffit..ceiling, tagged under Ceilings
    beam_p = next(p for p in parts if p.display_name == "Ceiling_Beam_b_hall")
    assert beam_p.size_mm[0] == 4576.0 and beam_p.size_mm[2] == 350.0
    assert beam_p.skp_tag == "01_吊顶系统_Ceilings"

    # 2. Open-shelf horizontal shelves, split fridge doors, washer-dryer drums, 4 chair legs & C-polygon island
    names = {p.display_name for p in parts}
    assert "Obs_obs_col" in names
    assert "Carcass_Shelf_1_bk_open" in names
    assert {"App_DoorL_fr_01", "App_DoorR_fr_01"}.issubset(names)
    assert {"App_Drum_0_wd_01", "App_Drum_1_wd_01"}.issubset(names)
    assert {"Chair_LegBL_ch_01", "Chair_LegFL_ch_01", "Chair_LegBR_ch_01", "Chair_LegFR_ch_01"}.issubset(names)
    assert "Carcass_Poly_isl_wrap" in names

    # 3. Concave L-room floor (6-gon) & C-shaped island (8-gon) caps are ear-clip triangulated (no >4-gon faces)
    dae_p, hier_p = tmp_path / "l.dae", tmp_path / "l_hier.json"
    leaf_cnt = export_clay_dae_and_hierarchy(scene, dae_p, hier_p, include_ceilings=True)
    assert leaf_cnt > 15
    root = ET.fromstring(dae_p.read_text(encoding="utf-8"))
    ns = {"c": "http://www.collada.org/2005/11/COLLADASchema"}

    floor_geom = next(g for g in root.findall(".//c:geometry", ns) if "Floor_r_l" in g.attrib["id"])
    f_vcounts = [int(x) for x in (floor_geom.find(".//c:vcount", ns).text or "").split()]  # type: ignore[union-attr]
    assert max(f_vcounts) <= 4 and f_vcounts.count(3) == 8  # 4 top + 4 bottom triangles for 6-vertex L-polygon

    isl_geom = next(g for g in root.findall(".//c:geometry", ns) if "Carcass_Poly_isl_wrap" in g.attrib["id"])
    i_vcounts = [int(x) for x in (isl_geom.find(".//c:vcount", ns).text or "").split()]  # type: ignore[union-attr]
    assert max(i_vcounts) <= 4 and i_vcounts.count(3) == 12  # 6 top + 6 bottom triangles for 8-vertex C-polygon


def test_segmented_walls_4level_hierarchy_and_multipart_glb(tmp_path: Path) -> None:
    blender_bin = find_blender_binary()
    if blender_bin is None:
        pytest.skip("Blender binary not installed")

    # 1. Create a synthetic semantic multi-part GLB (`carcass_body`, `door_panel`, `pull_brass`)
    mp_glb = tmp_path / "raw_custom_island.glb"
    gen_mp_expr = (
        "import bpy; bpy.ops.wm.read_factory_settings(use_empty=True); "
        "bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0,0,0.45)); bpy.context.active_object.name='carcass_body'; "
        "bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0,0.4,0.45)); bpy.context.active_object.name='door_panel'; "
        "bpy.ops.mesh.primitive_cube_add(size=0.05, location=(0,0.45,0.7)); bpy.context.active_object.name='pull_brass'; "
        f"bpy.ops.export_scene.gltf(filepath={str(mp_glb)!r}, export_format='GLB')"
    )
    proc_mp = subprocess.run([blender_bin, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", gen_mp_expr], capture_output=True, text=True)
    assert proc_mp.returncode == 0, proc_mp.stderr

    state_path = _make_two_room_hierarchy_project(tmp_path, multipart_glb=mp_glb)
    scene = solve_scene(load_scene(state_path))
    exp_dir = tmp_path / "exports_live"
    skp_res = export_skp_bridge(scene, exp_dir)
    assert skp_res["full_3d_exported"] is True
    assert skp_res["engine_used"] == "blender"

    hier_path = Path(str(skp_res["hierarchy_json"]))
    assert hier_path.is_file()
    hier = json.loads(hier_path.read_text(encoding="utf-8"))
    leaves = list(hier["leaves"].values())

    # A. Exterior vs Interior walls MUST be individual objects (not a single WallShell!)
    wall_names = {lv["display_name"] for lv in leaves if lv["display_name"].startswith("Wall_")}
    assert {"Wall_Ext_w_s", "Wall_Ext_w_e", "Wall_Ext_w_n", "Wall_Ext_w_w", "Wall_Int_w_part"}.issubset(wall_names)
    assert "WallShell" not in {lv["display_name"] for lv in leaves}
    part_wall = next(lv for lv in leaves if lv["display_name"] == "Wall_Int_w_part")
    assert part_wall["group_path"] == ["02_墙体门窗_Walls_Openings", "02_室内隔墙_Interior_Walls", "Wall_w_part"]
    assert part_wall["skp_tag"] == "02b_室内隔墙_Interior_Walls"

    # B. Study cabinet MUST be split into Carcass, Fronts (Doors), and Hardware under one cabinet group
    cab_subroles = {
        lv["group_path"][3]
        for lv in leaves
        if len(lv["group_path"]) >= 4 and lv["group_path"][2].startswith("Item_cab_study")
    }
    assert "01_Carcass_柜体骨架与台面" in cab_subroles
    assert "02_Fronts_门板抽面" in cab_subroles
    assert "03_Hardware_五金灯带电器" in cab_subroles

    # C. Semantic multi-part GLB asset (`isl_01`) MUST preserve Carcass, Door, and Hardware sub-parts!
    isl_subroles = {
        lv["group_path"][3]
        for lv in leaves
        if len(lv["group_path"]) >= 4 and lv["group_path"][2].startswith("Item_isl_01")
    }
    assert isl_subroles == {"01_Carcass_柜体骨架与台面", "02_Fronts_门板抽面", "03_Hardware_五金灯带电器"}

    # D. Door assembly (`d_study`) groups jambs, architrave, leaf & lever handles together
    door_leaves = [lv for lv in leaves if lv["group_path"][-1] == "Door_d_study"]
    assert len(door_leaves) >= 5

    # E. Ruby script passes `ruby -c` syntax check and includes bottom-up `add_group`, `add_folder` & X-ray pages
    rb_path = Path(str(skp_res["skp_ruby_bridge"]))
    rb_txt = rb_path.read_text(encoding="utf-8")
    assert "model.entities.add_group(kids)" in rb_txt
    assert "add_folder" in rb_txt
    assert "00b_木作内构审查_去柜门" in rb_txt
    ruby_bin = shutil.which("ruby")
    if ruby_bin:
        chk = subprocess.run([ruby_bin, "-c", str(rb_path)], capture_output=True, text=True)
        assert chk.returncode == 0, f"Invalid Ruby syntax in import_to_skp.rb: {chk.stderr}"


def test_blender_beam_clamped_to_ceiling_and_3level_collections(tmp_path: Path) -> None:
    from forma.blender.build_floor import build_floor_via_blender

    blender_bin = find_blender_binary()
    if blender_bin is None:
        pytest.skip("Blender binary not installed")

    state_path = _make_two_room_hierarchy_project(tmp_path)
    base_doc = json.loads((tmp_path / "base" / "base_shell.json").read_text(encoding="utf-8"))
    base_doc["ceiling_height_mm"] = 2900.0
    base_doc["fixed_obstacles"] = [
        {"id": "bm_main", "kind": "beam", "center": [2400.0, 2600.0], "width_mm": 4200.0, "depth_mm": 240.0, "height_mm": 2900.0, "soffit_z_mm": 2500.0, "room_id": "r_liv"}
    ]
    (tmp_path / "base" / "base_shell.json").write_text(json.dumps(base_doc, ensure_ascii=False), encoding="utf-8")

    state_doc = json.loads(state_path.read_text(encoding="utf-8"))
    state_doc["items"].append({
        "id": "tub_01", "name": "主卫浴缸", "category": "sanitary", "room_id": "r_liv",
        "size_mm": [1700.0, 760.0, 580.0], "placement": {"mode": "absolute", "position_mm": [1400.0, 1200.0, 0.0]},
    })
    state_path.write_text(json.dumps(state_doc, ensure_ascii=False), encoding="utf-8")

    blend_out = tmp_path / "beam_and_cols.blend"
    res = build_floor_via_blender(state_path, blend_out, script_only=False)
    assert res["ok"] is True

    probe = """
import json, bpy
from mathutils import Vector
bm = bpy.data.objects["Ceiling_Beam_bm_main"]
zs = [(bm.matrix_world @ Vector(c)).z for c in bm.bound_box]
tub = bpy.data.objects.get("TubRim_tub_01")
mir_on_tub = bpy.data.objects.get("MirCabBack_tub_01")
sofa_col = bpy.data.objects["SofaBase_sofa_main"].users_collection[0].name
print("PROBE_BEAM=" + json.dumps({"z_min": round(min(zs), 3), "z_max": round(max(zs), 3), "has_tub": tub is not None, "mir_on_tub": mir_on_tub is not None, "sofa_col": sofa_col}))
"""
    proc = subprocess.run([blender_bin, "-b", "--python-exit-code", "1", str(blend_out), "--python-expr", probe], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    info = json.loads(next(ln.split("=", 1)[1] for ln in proc.stdout.splitlines() if ln.startswith("PROBE_BEAM=")))
    assert 2.49 <= info["z_min"] <= 2.52 and info["z_max"] <= 2.905, f"Beam pierced roof: {info}"
    assert info["has_tub"] is True and info["mir_on_tub"] is False
    assert "Item_sofa_main" in info["sofa_col"]


def test_workbench_diorama_and_section_stages(tmp_path: Path) -> None:
    from forma.blender.render_suite import run_render_suite

    state_path = _make_two_room_hierarchy_project(tmp_path)

    # 1. Diorama stage: 4 whole-house cross-sections + 2 isolated rooms * (2 frontal + 2 45-deg diagonal) = 12 views
    dio_res = run_render_suite(state_path, tmp_path / "dio_out", stage="diorama", script_only=True)
    assert dio_res["ok"] is True and dio_res["engine"] == "blender_workbench"
    assert dio_res["view_count"] == 12
    dio_html = Path(str(dio_res["gallery_html"]))
    assert dio_html.is_file() and "cross_01_south_to_north.png" in dio_html.read_text(encoding="utf-8")
    dio_job = json.loads(Path(str(dio_res["job_json"])).read_text(encoding="utf-8"))
    kinds = [v["kind"] for v in dio_job["views"]]
    assert kinds.count("cross") == 4 and kinds.count("box") == 4 and kinds.count("diag") == 4
    assert all(v["clip_start"] > 0.5 for v in dio_job["views"])
    assert all("room_bbox_xy" in v for v in dio_job["views"] if v["kind"] in {"box", "diag"})

    # 2. Section stage: 2 rooms * 4 orthographic N/S/E/W section elevations = 8 views
    sec_res = run_render_suite(state_path, tmp_path / "sec_out", stage="section", script_only=True)
    assert sec_res["ok"] is True and sec_res["view_count"] == 8
    assert Path(str(sec_res["gallery_html"])).is_file()
    sec_job = json.loads(Path(str(sec_res["job_json"])).read_text(encoding="utf-8"))
    assert all(v["cam_type"] == "ORTHO" and v["ortho_scale"] > 2.0 for v in sec_job["views"])

    # 3. In-room full-frame eye-level stage (2 natural human eye-level shots per room with raycast back-wall hiding)
    inr_res = run_render_suite(state_path, tmp_path / "inr_out", stage="inroom", script_only=True)
    assert inr_res["ok"] is True and inr_res["engine"] == "blender_workbench" and inr_res["view_count"] == 4
    inr_job = json.loads(Path(str(inr_res["job_json"])).read_text(encoding="utf-8"))
    assert all(v["kind"] == "inroom" and 18.0 <= v["lens_mm"] <= 24.0 and len(v["room_poly_m"]) >= 3 for v in inr_job["views"])
