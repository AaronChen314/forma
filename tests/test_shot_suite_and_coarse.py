"""Tests for 3-tier contact sheets, zero-copy `assets_library`, `coarse` massing, Cycles speedup & camera-locked `shot_suite`."""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
from pathlib import Path

import ezdxf
import pytest

from forma.assets.normalizer import find_blender_binary
from forma.blender.build_floor import _attach_asset_paths, build_floor_via_blender
from forma.blender.contact_sheet import build_contact_sheets
from forma.blender.render_suite import run_render_suite
from forma.blender.shot_suite import run_shot_suite
from forma.dwg.overlay import render_alpha_overlay

REPO_ROOT = Path(__file__).resolve().parent.parent
BLENDER_SRC = REPO_ROOT / "src" / "forma" / "blender"

# Minimal valid 1x1 RGB PNG bytes for deterministic contact-sheet tests without Pillow
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _png_dimensions(fp: Path) -> tuple[int, int]:
    raw = fp.read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", raw[16:24])
    return int(w), int(h)


def _make_four_room_project(tmp_path: Path) -> Path:
    """Create a 4-room project (Living 20m², Master 14m², Study 8m², Bath 4m²) with no local `assets/` copy."""
    base_dir = tmp_path / "proj" / "base"
    var_dir = tmp_path / "proj" / "variants" / "v1"
    base_dir.mkdir(parents=True)
    var_dir.mkdir(parents=True)

    base = {
        "schema_version": "1.0",
        "unit": "mm",
        "ceiling_height_mm": 2800.0,
        "outer_boundary": [[0.0, 0.0], [9200.0, 0.0], [9200.0, 6600.0], [0.0, 6600.0]],
        "walls": [
            {"id": "w_s", "start": [100.0, 100.0], "end": [9100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_e", "start": [9100.0, 100.0], "end": [9100.0, 6500.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_n", "start": [9100.0, 6500.0], "end": [100.0, 6500.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_w", "start": [100.0, 6500.0], "end": [100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_v", "start": [5300.0, 100.0], "end": [5300.0, 6500.0], "thickness_mm": 160.0, "load_bearing": False},
            {"id": "w_hl", "start": [100.0, 4200.0], "end": [5300.0, 4200.0], "thickness_mm": 160.0, "load_bearing": False},
            {"id": "w_hr", "start": [5300.0, 3900.0], "end": [9100.0, 3900.0], "thickness_mm": 160.0, "load_bearing": False},
        ],
        "openings": [
            {"id": "win_liv", "kind": "window", "wall_id": "w_s", "offset_mm": 900.0, "width_mm": 2600.0, "height_mm": 1700.0, "sill_mm": 500.0},
            {"id": "win_bed", "kind": "window", "wall_id": "w_s", "offset_mm": 5900.0, "width_mm": 2000.0, "height_mm": 1600.0, "sill_mm": 600.0},
            {"id": "dr_bed", "kind": "door", "wall_id": "w_v", "offset_mm": 1200.0, "width_mm": 850.0, "height_mm": 2150.0, "sill_mm": 0.0},
            {"id": "dr_std", "kind": "door", "wall_id": "w_hl", "offset_mm": 1600.0, "width_mm": 850.0, "height_mm": 2150.0, "sill_mm": 0.0},
            {"id": "dr_bth", "kind": "door", "wall_id": "w_hr", "offset_mm": 1100.0, "width_mm": 800.0, "height_mm": 2150.0, "sill_mm": 0.0},
        ],
        "rooms": [
            # Intentionally place smaller bathroom first in JSON to verify top-3 hero ranking by area!
            {"id": "r_bath", "name": "主卫", "polygon": [[5380.0, 3980.0], [7400.0, 3980.0], [7400.0, 6400.0], [5380.0, 6400.0]]},
            {"id": "r_living", "name": "客厅", "polygon": [[200.0, 200.0], [5220.0, 200.0], [5220.0, 4120.0], [200.0, 4120.0]]},
            {"id": "r_master", "name": "主卧", "polygon": [[5380.0, 200.0], [9000.0, 200.0], [9000.0, 3820.0], [5380.0, 3820.0]]},
            {"id": "r_study", "name": "书房", "polygon": [[200.0, 4280.0], [3800.0, 4280.0], [3800.0, 6400.0], [200.0, 6400.0]]},
        ],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")

    state = {
        "schema_version": "1.0",
        "variant_id": "v1",
        "base_shell_path": "../../base/base_shell.json",
        "style": {"palette_name": "old_money_emerald", "color_temp_k": 2850},
        "items": [
            {
                "id": "sofa_01",
                "name": "三人沙发",
                "category": "sofa",
                "asset_id": "om_sofa_3seat",
                "room_id": "r_living",
                "size_mm": [2200.0, 920.0, 820.0],
                "placement": {"mode": "against_wall", "wall_id": "w_w", "align": "center"},
            },
            {
                "id": "isl_01",
                "name": "西厨中岛台",
                "category": "table",
                "room_id": "r_living",
                "size_mm": [1600.0, 750.0, 900.0],
                "placement": {"mode": "absolute", "position_mm": [3200.0, 2400.0, 0.0]},
            },
            {
                "id": "cab_tall",
                "name": "餐边高柜",
                "category": "cabinet",
                "room_id": "r_living",
                "size_mm": [1600.0, 580.0, 2350.0],
                "placement": {"mode": "against_wall", "wall_id": "w_hl", "align": "end", "offset_mm": 400.0},
                "lod200": {"door_count": 3, "toe_kick_mm": 90.0},
            },
            {
                "id": "bed_m",
                "name": "双人床",
                "category": "bed",
                "room_id": "r_master",
                "size_mm": [1800.0, 2000.0, 1050.0],
                "placement": {"mode": "against_wall", "wall_id": "w_e", "align": "center"},
            },
            {
                "id": "desk_s",
                "name": "书桌",
                "category": "desk",
                "room_id": "r_study",
                "size_mm": [1300.0, 600.0, 750.0],
                "placement": {"mode": "against_wall", "wall_id": "w_n", "align": "start", "offset_mm": 400.0},
            },
            {
                "id": "van_b",
                "name": "浴室柜",
                "category": "sanitary",
                "room_id": "r_bath",
                "size_mm": [1000.0, 520.0, 840.0],
                "placement": {"mode": "against_wall", "wall_id": "w_n", "align": "end", "offset_mm": 2200.0},
            },
        ],
    }
    state_path = var_dir / "state.json"
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    return state_path


def test_contact_sheets_three_tier_fallbacks_and_fail_loud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import forma.blender.contact_sheet as cs_mod

    with pytest.raises(FileNotFoundError):
        build_contact_sheets(tmp_path / "missing_dir")
    with pytest.raises(FileNotFoundError):
        build_contact_sheets([tmp_path / "missing_view.png"], out_dir=tmp_path)

    img_dir = tmp_path / "shots"
    img_dir.mkdir()
    imgs: list[Path] = []
    for k in range(1, 6):
        fp = img_dir / f"0{k}_r_liv_v{k}.png"
        fp.write_bytes(_TINY_PNG)
        imgs.append(fp)

    # 1. Default system tier (PIL or rsvg-convert + sips -> 2 pages for 5 images)
    res_default = build_contact_sheets(imgs, img_dir)
    assert res_default["ok"] is True
    assert res_default["input_count"] == 5
    assert res_default["sheet_count"] == 2
    s1 = Path(res_default["sheets"][0])  # type: ignore[index]
    s2 = Path(res_default["sheets"][1])  # type: ignore[index]
    assert s1.is_file() and s2.is_file()
    if shutil.which("rsvg-convert") and shutil.which("sips"):
        assert s1.name == "_qa_sheet_01.jpg" and s1.read_bytes()[:3] == b"\xff\xd8\xff"

    # Re-running on directory input ignores existing _qa_sheet_* files
    res_dir = build_contact_sheets(img_dir)
    assert res_dir["input_count"] == 5 and res_dir["sheet_count"] == 2

    # 2. rsvg-convert without sips -> retains .png
    if shutil.which("rsvg-convert"):
        rsvg_real = shutil.which("rsvg-convert")
        monkeypatch.setattr(cs_mod, "_has_pil", lambda: False)
        monkeypatch.setattr(cs_mod.shutil, "which", lambda cmd: rsvg_real if cmd == "rsvg-convert" else None)
        png_dir = tmp_path / "png_tier"
        res_png = build_contact_sheets(imgs[:4], png_dir)
        assert res_png["backend"] == "rsvg_png"
        p_sheet = Path(res_png["sheets"][0])  # type: ignore[index]
        assert p_sheet.name == "_qa_sheet_01.png"
        assert _png_dimensions(p_sheet) == (1600, 1000)

    # 3. Minimal CI without PIL and without rsvg-convert -> retains .svg with backend="svg_only"
    monkeypatch.setattr(cs_mod, "_has_pil", lambda: False)
    monkeypatch.setattr(cs_mod.shutil, "which", lambda _cmd: None)
    svg_dir = tmp_path / "svg_tier"
    res_svg = build_contact_sheets(imgs[:4], svg_dir)
    assert res_svg["backend"] == "svg_only"
    svg_fp = Path(res_svg["sheets"][0])  # type: ignore[index]
    assert svg_fp.name == "_qa_sheet_01.svg" and svg_fp.is_file()
    svg_txt = svg_fp.read_text(encoding="utf-8")
    assert 'width="1600" height="1000"' in svg_txt
    assert "01_r_liv_v1" in svg_txt and "04_r_liv_v4" in svg_txt


def test_overlay_emits_qa_contact_sheet(tmp_path: Path) -> None:
    doc = ezdxf.new("R2018")
    doc.units = ezdxf.units.MM
    doc.layers.add("WALL")
    doc.modelspace().add_lwpolyline([(0, 0), (4000, 0), (4000, 3000), (0, 3000)], close=True, dxfattribs={"layer": "WALL"})
    dxf_fp = tmp_path / "raw.dxf"
    doc.saveas(str(dxf_fp))

    base_fp = tmp_path / "base_shell.json"
    base_fp.write_text(json.dumps({
        "schema_version": "1.0", "unit": "mm",
        "outer_boundary": [[0.0, 0.0], [4000.0, 0.0], [4000.0, 3000.0], [0.0, 3000.0]],
        "walls": [{"id": "w1", "start": [100.0, 100.0], "end": [3900.0, 100.0], "thickness_mm": 200.0, "load_bearing": True}],
        "rooms": [{"id": "r1", "name": "客厅", "polygon": [[200.0, 200.0], [3800.0, 200.0], [3800.0, 2800.0], [200.0, 2800.0]]}],
    }), encoding="utf-8")

    out_ovl = tmp_path / "overlay_out"
    res = render_alpha_overlay(dxf_fp, "sheet_01", base_fp, out_ovl)
    assert res["ok"] is True
    assert "quadrants" in res and len(res["quadrants"]) == 4  # type: ignore[arg-type]
    assert res["qa_contact_sheet"] is not None
    qa_fp = Path(str(res["qa_contact_sheet"]))
    assert qa_fp.is_file() and qa_fp.name.startswith("_qa_overlay_01.")


def test_zero_copy_assets_library_coarse_mode_and_sculta_rejection(tmp_path: Path) -> None:
    state_path = _make_four_room_project(tmp_path)
    assert not (state_path.parents[2] / "assets").exists()

    # 1. Zero-copy direct lookup into <repo>/assets_library/<id>/<id>_norm.glb
    payload: dict[str, object] = {"items": [{"id": "s1", "asset_id": "om_sofa_3seat"}, {"id": "x1", "asset_id": "nonexistent_id"}]}
    matched = _attach_asset_paths(payload, state_path)
    assert matched == 1
    expected_glb = (REPO_ROOT / "assets_library" / "om_sofa_3seat" / "om_sofa_3seat_norm.glb").resolve()
    assert payload["items"][0]["asset_glb_path"] == str(expected_glb)  # type: ignore[index]

    # 2. Refined script_only build attaches assets_library GLB & uses variant palette + --factory-startup
    fine_res = build_floor_via_blender(state_path, tmp_path / "fine.blend", script_only=True, coarse=False)
    assert fine_res["asset_mesh_count"] == 1
    assert "--factory-startup" in str(fine_res["command"])
    fine_doc = json.loads(Path(str(fine_res["resolved_scene_json"])).read_text(encoding="utf-8"))
    assert fine_doc["coarse_mode"] is False
    assert fine_doc["palette_spec"]["name"] == "old_money_emerald"

    # 3. Coarse script_only build forces zero external assets + neutral_studio palette + coarse_mode=True
    coarse_res = build_floor_via_blender(state_path, tmp_path / "coarse.blend", script_only=True, coarse=True)
    assert coarse_res["asset_mesh_count"] == 0
    assert "--factory-startup" in str(coarse_res["command"])
    coarse_doc = json.loads(Path(str(coarse_res["resolved_scene_json"])).read_text(encoding="utf-8"))
    assert coarse_doc["coarse_mode"] is True
    assert coarse_doc["palette_spec"]["name"] == "neutral_studio"
    assert all("asset_glb_path" not in it for it in coarse_doc["items"])

    # 4. render_suite rejects engine="sculta" loudly
    with pytest.raises(ValueError, match="sculta"):
        run_render_suite(state_path, tmp_path / "bad_sculta", stage="clay", engine="sculta", script_only=True)


def test_shot_suite_script_only_protocol_and_hero_anchors(tmp_path: Path) -> None:
    state_path = _make_four_room_project(tmp_path)
    out_dir = tmp_path / "shots_coarse_dry"
    res = run_shot_suite(state_path, out_dir, mode="coarse", script_only=True)
    assert res["ok"] is True
    assert res["mode"] == "coarse"
    assert res["resolution"] == [1600, 900]
    assert res["view_count"] == 5  # r_living (2 ortho views) + r_master/r_study/r_bath (1 ortho view each)
    assert Path(str(res["blend_path"])).name == "coarse.blend"

    cam_fp = Path(str(res["cameras_json"]))
    assert cam_fp.is_file()
    cam_doc = json.loads(cam_fp.read_text(encoding="utf-8"))
    assert cam_doc["schema_version"] == "1.0"
    assert cam_doc["coarse_resolution"] == [1600, 900]
    assert cam_doc["refined_resolution"] == [1920, 1080]

    views = cam_doc["views"]
    assert len(views) == 5
    heroes = [v for v in views if v["role"] == "hero"]
    # Top 3 rooms by area are r_living (~19.7m²), r_master (~13.1m²), r_study (~7.6m²); r_bath (~4.9m²) is 4th!
    assert [h["room_id"] for h in heroes] == ["r_living", "r_master", "r_study"]
    hero_by_room = {h["room_id"]: h["view_id"] for h in heroes}
    first_hero_id = heroes[0]["view_id"]

    for v in views:
        assert 1.08 <= float(v["eye_m"][2]) <= 1.28
        assert float(v["eye_m"][2]) == pytest.approx(float(v["target_m"][2]))
        assert 24.0 <= float(v["focal_mm"]) <= 32.0
        # Strict 1-point orthogonal alignment (eye_x == target_x or eye_y == target_y) & zero raycast peeling
        assert float(v["eye_m"][0]) == pytest.approx(float(v["target_m"][0])) or float(v["eye_m"][1]) == pytest.approx(float(v["target_m"][1]))
        assert v["hidden_objects"] == []
        if v["role"] == "secondary" and v["room_id"] in hero_by_room:
            assert v["style_anchor_view_id"] == hero_by_room[v["room_id"]]
        elif v["room_id"] == "r_bath":
            assert v["style_anchor_view_id"] == first_hero_id

    # script_only on existing .blend stub + deactivated cameras.json views must NEVER touch .blend!
    stub_blend = tmp_path / "custom_refined.blend"
    stub_blend.write_bytes(b"BLENDER-v503STUB")
    cam_doc["views"][1]["active"] = False
    locked_cam = tmp_path / "locked_cameras.json"
    locked_cam.write_text(json.dumps(cam_doc), encoding="utf-8")

    tex_dry = run_shot_suite(stub_blend, tmp_path / "shots_tex_dry", mode="textured", cameras_path=locked_cam, script_only=True)
    assert tex_dry["view_count"] == 4
    assert tex_dry["resolution"] == [1920, 1080]
    assert tex_dry["blend_path"] == str(stub_blend.resolve())
    assert stub_blend.read_bytes() == b"BLENDER-v503STUB"


def test_live_blender_coarse_hygiene_cycles_speedup_and_shot_suite_alignment(tmp_path: Path) -> None:
    blender_bin = find_blender_binary()
    if blender_bin is None:
        pytest.skip("Blender binary not installed")

    state_path = _make_four_room_project(tmp_path)

    # A. Build coarse.blend vs refined.blend and probe internal scene hygiene + PBR bevel removal + Cycles light culling
    coarse_blend = tmp_path / "probe_coarse.blend"
    fine_blend = tmp_path / "probe_refined.blend"
    c_build = build_floor_via_blender(state_path, coarse_blend, coarse=True)
    f_build = build_floor_via_blender(state_path, fine_blend, coarse=False)
    assert c_build["blender_executed"] is True and c_build["asset_mesh_count"] == 0
    assert f_build["blender_executed"] is True and f_build["asset_mesh_count"] == 1

    # Inject an AI Step-8 custom mesh into probe_refined.blend to verify shot_suite never overwrites it
    inject_expr = (
        "import bpy; "
        "bpy.ops.mesh.primitive_ico_sphere_add(radius=0.18, location=(2.6, 2.2, 0.98)); "
        "bpy.context.active_object.name = 'AI_Step8_Sculpture'; "
        f"bpy.ops.wm.save_as_mainfile(filepath={str(fine_blend)!r})"
    )
    inj_proc = subprocess.run([blender_bin, "-b", "--factory-startup", "--python-exit-code", "1", str(fine_blend), "--python-expr", inject_expr], capture_output=True, text=True)
    assert inj_proc.returncode == 0, inj_proc.stderr
    fine_sha_before = hashlib.sha256(fine_blend.read_bytes()).hexdigest()

    # Probe coarse vs fine meshes, PBR ShaderNodeBevel removal, and bpy_suite_render light culling + persistent_data
    probe_expr = f"""
import json, sys
from pathlib import Path
sys.path.insert(0, {str(BLENDER_SRC)!r})
import bpy, bpy_suite_render
from mathutils import Vector

bpy.ops.wm.open_mainfile(filepath={str(coarse_blend)!r})
c_names = [o.name for o in bpy.data.objects if o.type == "MESH"]
c_assets = [n for n in c_names if n.startswith("Asset_")]
c_pulls = [n for n in c_names if any(k in n for k in ("Pull", "Knob", "DoorHandle", "StL", "StR", "RlT", "RlB"))]
isl_body_mat = bpy.data.objects["IslBody_isl_01"].data.materials[0].name
isl_top_mat = bpy.data.objects["IslTop_isl_01"].data.materials[0].name

hardscape_mat_names = ("WallMat", "CladColumn", "OakParquet", "TravertineTile", "DoorLacquer", "WoodMillwork", "AccentStone", "WarmCalacatta", "NeroMarquina", "TravertineSill", "CeramicWhite", "AccentMetal", "DarkBronze")
bevel_shader_mats = [
    mn for mn in hardscape_mat_names
    if (m := bpy.data.materials.get(mn)) and m.use_nodes and any(nd.type == "BEVEL" for nd in m.node_tree.nodes)
]

scn = bpy.context.scene
bpy_suite_render._configure_cycles_gpu_and_agx(scn, 16)
col = bpy_suite_render._reset_light_collection(scn)
near_l, _ = bpy_suite_render._add_light(col, "DownIES_0", "POINT", (2.0, 2.0, 2.5))
far_l, _ = bpy_suite_render._add_light(col, "DownIES_1", "POINT", (8.8, 6.2, 2.5))
far_cab, _ = bpy_suite_render._add_light(col, "CabWash_0", "POINT", (8.7, 6.1, 1.6))
bpy_suite_render._cull_distant_lights(Vector((1.2, 1.2, 1.4)), Vector((2.6, 2.4, 1.4)), is_bird=False)
culled_indoor = (not near_l.hide_render) and far_l.hide_render and far_cab.hide_render
bpy_suite_render._cull_distant_lights(Vector((4.5, 1.0, 9.0)), Vector((4.5, 3.3, 0.8)), is_bird=True)
restored_bird = (not near_l.hide_render) and (not far_l.hide_render) and (not far_cab.hide_render)

print("COARSE_SPEED_PROBE=" + json.dumps({{
    "c_assets": c_assets,
    "c_pulls": c_pulls,
    "isl_body_mat": isl_body_mat,
    "isl_top_mat": isl_top_mat,
    "bevel_shader_mats": bevel_shader_mats,
    "persistent_data": bool(scn.render.use_persistent_data),
    "max_bounces": int(scn.cycles.max_bounces),
    "denoise_prefilter": getattr(scn.cycles, "denoising_prefilter", ""),
    "culled_indoor": culled_indoor,
    "restored_bird": restored_bird,
}}))
"""
    p_proc = subprocess.run([blender_bin, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", probe_expr], capture_output=True, text=True)
    assert p_proc.returncode == 0, f"{p_proc.stdout}\n{p_proc.stderr}"
    p_info = json.loads(next(ln.split("=", 1)[1] for ln in p_proc.stdout.splitlines() if ln.startswith("COARSE_SPEED_PROBE=")))
    assert p_info["c_assets"] == []
    assert p_info["c_pulls"] == []
    assert p_info["isl_body_mat"] == "DoorLacquer"
    assert p_info["isl_top_mat"] == "TravertineSill"
    assert p_info["bevel_shader_mats"] == []
    assert p_info["persistent_data"] is True
    assert p_info["max_bounces"] == 5
    assert p_info["denoise_prefilter"] == "FAST"
    assert p_info["culled_indoor"] is True and p_info["restored_bird"] is True

    # B. Step 5 live coarse shot_suite on r_living -> generates coarse.blend, orthogonal cameras.json, 1600x900 PNGs & _qa_sheet
    step5_dir = tmp_path / "step5_coarse"
    s5 = run_shot_suite(state_path, step5_dir, mode="coarse", rooms=["r_living"])
    assert s5["ok"] is True and s5["blender_executed"] is True
    assert len(s5["output_images"]) == 2  # type: ignore[arg-type]
    assert len(s5["qa_contact_sheets"]) == 1  # type: ignore[arg-type]
    assert Path(s5["qa_contact_sheets"][0]).is_file()  # type: ignore[index]
    for img_s in s5["output_images"]:  # type: ignore[union-attr]
        assert _png_dimensions(Path(str(img_s))) == (1600, 900)

    cam_fp = Path(str(s5["cameras_json"]))
    cam_doc = json.loads(cam_fp.read_text(encoding="utf-8"))
    assert len(cam_doc["views"]) == 2
    assert all(v["hidden_objects"] == [] for v in cam_doc["views"]), "Default ortho shots must not destructively peel walls"
    # Deactivate 2nd shot to verify Step 9 only shoots active: true views!
    cam_doc["views"][1]["active"] = False
    cam_fp.write_text(json.dumps(cam_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    # C. Step 9 live textured & cycles shot_suite directly on existing fine_blend + locked cameras.json
    step9_tex_dir = tmp_path / "step9_textured"
    s9_tex = run_shot_suite(fine_blend, step9_tex_dir, mode="textured", cameras_path=cam_fp)
    assert s9_tex["ok"] is True and s9_tex["blender_executed"] is True
    assert s9_tex["view_count"] == 1
    assert _png_dimensions(Path(s9_tex["output_images"][0])) == (1920, 1080)  # type: ignore[index]
    assert Path(s9_tex["qa_contact_sheets"][0]).is_file()  # type: ignore[index]

    step9_cyc_dir = tmp_path / "step9_cycles"
    s9_cyc = run_shot_suite(fine_blend, step9_cyc_dir, mode="cycles", cameras_path=cam_fp, samples=4)
    assert s9_cyc["ok"] is True and s9_cyc["blender_executed"] is True
    assert s9_cyc["view_count"] == 1
    assert _png_dimensions(Path(s9_cyc["output_images"][0])) == (1920, 1080)  # type: ignore[index]
    assert Path(s9_cyc["qa_contact_sheets"][0]).is_file()  # type: ignore[index]

    # Guarantee existing refined.blend was NEVER rebuilt or overwritten (byte-for-byte identical!)
    assert hashlib.sha256(fine_blend.read_bytes()).hexdigest() == fine_sha_before

    # D. Verify 100% normalized pixel-space (u, v) wall-corner projection & hidden_objects mask alignment across coarse vs refined
    v0 = cam_doc["views"][0]
    align_expr = f"""
import json, bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

v = json.loads({json.dumps(v0)!r})
hide_set = set(v["hidden_objects"])
res = {{}}
for tag, fp, rx, ry in (("coarse", {str(Path(s5["blend_path"]))!r}, 1600, 900), ("refined", {str(fine_blend)!r}, 1920, 1080)):
    bpy.ops.wm.open_mainfile(filepath=fp)
    scn = bpy.context.scene
    scn.render.resolution_x, scn.render.resolution_y, scn.render.resolution_percentage = rx, ry, 100
    cd = bpy.data.cameras.new("AlignCam")
    cd.type, cd.sensor_fit, cd.sensor_width = "PERSP", "AUTO", 36.0
    cd.lens, cd.shift_x, cd.shift_y, cd.clip_start, cd.clip_end = float(v["focal_mm"]), 0.0, float(v["shift_y"]), float(v["clip_start_m"]), 200.0
    co = bpy.data.objects.new("AlignCam", cd)
    scn.collection.objects.link(co); scn.camera = co
    eye, tgt = Vector(v["eye_m"]), Vector(v["target_m"])
    co.location, co.rotation_euler = eye, (tgt - eye).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()
    vis_walls = sorted(o.name for o in bpy.data.objects if o.type == "MESH" and o.name.startswith("Wall_") and o.name not in hide_set)
    uvs = []
    for wn in vis_walls:
        wobj = bpy.data.objects[wn]
        for corner in wobj.bound_box:
            uvw = world_to_camera_view(scn, co, wobj.matrix_world @ Vector(corner))
            uvs.append([round(float(uvw.x), 6), round(float(uvw.y), 6)])
    res[tag] = {{"vis_walls": vis_walls, "uvs": uvs, "has_ai_mesh": ("AI_Step8_Sculpture" in bpy.data.objects)}}
print("ALIGN_PROBE=" + json.dumps(res))
"""
    a_proc = subprocess.run([blender_bin, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", align_expr], capture_output=True, text=True)
    assert a_proc.returncode == 0, a_proc.stderr
    a_info = json.loads(next(ln.split("=", 1)[1] for ln in a_proc.stdout.splitlines() if ln.startswith("ALIGN_PROBE=")))
    assert a_info["coarse"]["vis_walls"] == a_info["refined"]["vis_walls"] and len(a_info["coarse"]["vis_walls"]) >= 2
    assert a_info["coarse"]["uvs"] == a_info["refined"]["uvs"]
    assert a_info["refined"]["has_ai_mesh"] is True

