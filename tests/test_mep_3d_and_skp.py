"""Tests for 3D MEP groove carving, filleted/bridged conduits (`--stage mep`), and SketchUp Tag 07 export."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from forma.assets.normalizer import find_blender_binary
from forma.blender.render_suite import run_render_suite
from forma.exporters.to_skp import export_skp_bridge
from forma.spatial.solver import load_scene, solve_scene


def _make_3d_mep_project(tmp_path: Path) -> Path:
    base_dir, var_dir = tmp_path / "base", tmp_path / "variants" / "v_mep3d"
    base_dir.mkdir(parents=True)
    var_dir.mkdir(parents=True)
    base = {
        "schema_version": "1.0",
        "unit": "mm",
        "ceiling_height_mm": 2800.0,
        "outer_boundary": [[0.0, 0.0], [5200.0, 0.0], [5200.0, 4200.0], [0.0, 4200.0]],
        "walls": [
            {"id": "w_s", "start": [100.0, 100.0], "end": [5100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_e", "start": [5100.0, 100.0], "end": [5100.0, 4100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_n", "start": [5100.0, 4100.0], "end": [100.0, 4100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_w", "start": [100.0, 4100.0], "end": [100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
        ],
        "openings": [
            {"id": "d_in", "kind": "door", "wall_id": "w_s", "offset_mm": 400.0, "width_mm": 900.0, "height_mm": 2150.0, "swing": "in_left"}
        ],
        "rooms": [
            {"id": "r_liv", "name": "客厅", "polygon": [[200.0, 200.0], [5000.0, 200.0], [5000.0, 4000.0], [200.0, 4000.0]]}
        ],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base), encoding="utf-8")
    state = {
        "schema_version": "1.0",
        "variant_id": "v_mep3d",
        "base_shell_path": "../../base/base_shell.json",
        "items": [
            {"id": "tv_cab", "name": "电视柜", "category": "cabinet", "room_id": "r_liv", "size_mm": [2000.0, 420.0, 480.0], "placement": {"mode": "against_wall", "wall_id": "w_n", "align": "center"}},
        ],
        "mep": {
            "circuits": [
                {"id": "S1", "system": "power", "routing": "floor"},
                {"id": "W1", "system": "weak", "routing": "floor"},
            ],
            "points": [
                {"id": "p_main", "kind": "panel", "room_id": "r_liv", "wall_id": "w_w", "position_mm": [200.0, 3200.0], "z_mm": 1700.0},
                {"id": "p_weak", "kind": "weak_panel", "room_id": "r_liv", "wall_id": "w_w", "position_mm": [200.0, 1200.0], "z_mm": 450.0},
                {"id": "sock_tv", "kind": "socket", "room_id": "r_liv", "wall_id": "w_n", "position_mm": [2600.0, 4000.0], "z_mm": 650.0, "circuit_id": "S1"},
                {"id": "net_tv", "kind": "net", "room_id": "r_liv", "wall_id": "w_n", "position_mm": [2800.0, 4000.0], "z_mm": 650.0, "circuit_id": "W1"},
            ],
            "grooves": [
                {"id": "g_p", "host": "wall", "room_id": "r_liv", "wall_id": "w_w", "u0_mm": 900.0, "z0_mm": 0.0, "u1_mm": 900.0, "z1_mm": 1700.0, "width_mm": 35.0, "depth_mm": 35.0},
                {"id": "g_w", "host": "wall", "room_id": "r_liv", "wall_id": "w_w", "u0_mm": 2900.0, "z0_mm": 0.0, "u1_mm": 2900.0, "z1_mm": 450.0, "width_mm": 35.0, "depth_mm": 35.0},
                {"id": "g_tv", "host": "wall", "room_id": "r_liv", "wall_id": "w_n", "u0_mm": 2400.0, "z0_mm": 0.0, "u1_mm": 2400.0, "z1_mm": 680.0, "width_mm": 75.0, "depth_mm": 35.0},
            ],
            "runs": [
                {"id": "run_s1", "circuit_id": "S1", "system": "power", "from_id": "p_main", "to_id": "sock_tv", "groove_ids": ["g_p", "g_tv"], "pts_3d_mm": [[200.0, 3200.0, 1700.0], [200.0, 3200.0, 15.0], [2600.0, 3200.0, 15.0], [2600.0, 4000.0, 15.0], [2600.0, 4000.0, 650.0]]},
                {"id": "run_w1", "circuit_id": "W1", "system": "weak", "from_id": "p_weak", "to_id": "net_tv", "wire_count": 1, "groove_ids": ["g_w", "g_tv"], "pts_3d_mm": [[200.0, 1200.0, 450.0], [200.0, 1200.0, 15.0], [1600.0, 1200.0, 15.0], [1600.0, 3600.0, 15.0], [2800.0, 3600.0, 15.0], [2800.0, 4000.0, 15.0], [2800.0, 4000.0, 650.0]]},
            ],
        },
    }
    sp = var_dir / "state.json"
    sp.write_text(json.dumps(state), encoding="utf-8")
    return sp


def test_mep_3d_render_suite_and_skp_layer07(tmp_path: Path) -> None:
    sp = _make_3d_mep_project(tmp_path)
    out_mep = tmp_path / "renders_mep"
    blender_bin = find_blender_binary()

    res = run_render_suite(sp, out_mep, stage="mep", samples=10, script_only=(blender_bin is None))
    assert res["ok"] is True
    assert res["stage"] == "mep"
    assert res["view_count"] == 3  # birdseye + 2 opposing cutaway shots for r_liv
    assert Path(str(res["gallery_html"])).is_file()

    if blender_bin is not None:
        assert res["blender_executed"] is True
        for img in res["output_images"]:  # type: ignore[union-attr]
            assert Path(str(img)).is_file() and Path(str(img)).stat().st_size > 2000

        scene = solve_scene(load_scene(sp))
        skp_res = export_skp_bridge(scene, tmp_path / "skp_mep")
        hier = json.loads(Path(str(skp_res["hierarchy_json"])).read_text(encoding="utf-8"))
        tags = {lv["skp_tag"] for lv in hier["leaves"].values()}
        assert "07a_墙地开槽与底盒_Grooves_Boxes" in tags
        assert "07b_强弱电穿线管_Electrical_Runs" in tags
        rb_txt = Path(str(skp_res["skp_ruby_bridge"])).read_text(encoding="utf-8")
        assert "07_隐蔽水电开槽与管线_MEP" in rb_txt
        assert "00d_隐蔽水电开槽与管线" in rb_txt
