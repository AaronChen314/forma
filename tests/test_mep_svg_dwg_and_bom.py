"""Tests for 2D `mep_layout_2d.svg`, CAD Sheets 06 & 07 split, and region-agnostic physical `bom_mep.csv`."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import ezdxf

from forma.exporters.dwg_mep_sheet import MEP_ELEC_SHEET_TITLE, MEP_PLUMB_SHEET_TITLE
from forma.exporters.to_bom import export_bom
from forma.exporters.to_bundle import export_project_bundle
from forma.exporters.to_dwg import export_layered_dxf
from forma.spatial.solver import load_scene, solve_scene
from forma.spatial.validator import run_solve_check


def test_mep_svg_dual_dxf_sheets_physical_bom_and_bundle(tmp_path: Path) -> None:
    base_dir, var_dir = tmp_path / "base", tmp_path / "variants" / "v_qto"
    base_dir.mkdir(parents=True)
    var_dir.mkdir(parents=True)
    base = {
        "schema_version": "1.0",
        "unit": "mm",
        "outer_boundary": [[0.0, 0.0], [8200.0, 0.0], [8200.0, 4200.0], [0.0, 4200.0]],
        "walls": [
            {"id": "w_s", "start": [100.0, 100.0], "end": [8100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_e", "start": [8100.0, 100.0], "end": [8100.0, 4100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_n", "start": [8100.0, 4100.0], "end": [100.0, 4100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_w", "start": [100.0, 4100.0], "end": [100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_mid", "start": [5100.0, 100.0], "end": [5100.0, 4100.0], "thickness_mm": 140.0, "load_bearing": False},
        ],
        "openings": [
            {"id": "d_entry", "kind": "door", "wall_id": "w_s", "offset_mm": 400.0, "width_mm": 900.0, "height_mm": 2100.0, "swing": "in_left"},
            {"id": "d_bath", "kind": "door", "wall_id": "w_mid", "offset_mm": 500.0, "width_mm": 800.0, "height_mm": 2100.0, "swing": "in_left"},
        ],
        "fixed_obstacles": [
            {"id": "pipe_b", "kind": "pipe", "center": [7820.0, 3820.0], "width_mm": 220.0, "depth_mm": 220.0}
        ],
        "rooms": [
            {"id": "r_liv", "name": "客厅", "polygon": [[200.0, 200.0], [5030.0, 200.0], [5030.0, 4000.0], [200.0, 4000.0]]},
            {"id": "r_bath", "name": "主卫", "polygon": [[5170.0, 200.0], [8000.0, 200.0], [8000.0, 4000.0], [5170.0, 4000.0]]},
        ],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base), encoding="utf-8")
    state = {
        "schema_version": "1.0",
        "variant_id": "v_qto",
        "base_shell_path": "../../base/base_shell.json",
        "items": [
            {"id": "wc_1", "name": "智能马桶", "category": "sanitary", "room_id": "r_bath", "size_mm": [400.0, 680.0, 740.0], "placement": {"mode": "absolute", "position_mm": [7500.0, 3100.0, 0.0]}},
        ],
        "mep": {
            "circuits": [
                {"id": "L1", "system": "light", "wire_spec": "BV 2.5mm²", "routing": "ceiling"},
                {"id": "S1", "system": "power", "wire_spec": "BV 2.5mm²", "routing": "floor"},
                {"id": "B1", "system": "power", "wire_spec": "BV 4mm²", "routing": "ceiling"},
                {"id": "W1", "system": "weak", "wire_spec": "Cat6", "routing": "floor"},
                {"id": "C1", "system": "cold", "conduit_spec": "PPR De25", "routing": "ceiling"},
                {"id": "D1", "system": "drain", "conduit_spec": "PVC-U De110", "routing": "floor"},
            ],
            "points": [
                {"id": "p_main", "kind": "panel", "room_id": "r_liv", "wall_id": "w_w", "position_mm": [200.0, 3400.0], "z_mm": 1700.0},
                {"id": "p_weak", "kind": "weak_panel", "room_id": "r_liv", "wall_id": "w_w", "position_mm": [200.0, 2600.0], "z_mm": 450.0},
                {"id": "l_liv", "kind": "light", "room_id": "r_liv", "position_mm": [2600.0, 2100.0], "z_mm": 2550.0, "circuit_id": "L1"},
                {"id": "l_bath", "kind": "downlight", "room_id": "r_bath", "position_mm": [6500.0, 2100.0], "z_mm": 2480.0, "circuit_id": "L1"},
                {"id": "sw_liv", "kind": "switch1", "room_id": "r_liv", "wall_id": "w_s", "position_mm": [1650.0, 200.0], "z_mm": 1300.0, "links": ["l_liv"], "circuit_id": "L1"},
                {"id": "sw_bath", "kind": "switch1", "room_id": "r_liv", "wall_id": "w_mid", "position_mm": [5030.0, 350.0], "z_mm": 1300.0, "links": ["l_bath"], "circuit_id": "L1"},
                {"id": "s1", "kind": "socket", "room_id": "r_liv", "wall_id": "w_n", "position_mm": [2200.0, 4000.0], "z_mm": 300.0, "circuit_id": "S1"},
                {"id": "s2", "kind": "socket", "room_id": "r_liv", "wall_id": "w_n", "position_mm": [2400.0, 4000.0], "z_mm": 300.0, "circuit_id": "S1"},
                {"id": "s3", "kind": "socket", "room_id": "r_liv", "wall_id": "w_s", "position_mm": [2600.0, 200.0], "z_mm": 300.0, "circuit_id": "S1"},
                {"id": "s4", "kind": "socket_usb", "room_id": "r_liv", "wall_id": "w_s", "position_mm": [3600.0, 200.0], "z_mm": 300.0, "circuit_id": "S1"},
                {"id": "n1", "kind": "net", "room_id": "r_liv", "wall_id": "w_n", "position_mm": [2500.0, 4000.0], "z_mm": 300.0, "circuit_id": "W1"},
                {"id": "sb1", "kind": "socket_wp", "room_id": "r_bath", "wall_id": "w_e", "position_mm": [8000.0, 2500.0], "z_mm": 1200.0, "circuit_id": "B1"},
                {"id": "w_in", "kind": "water_in", "room_id": "r_bath", "wall_id": "w_n", "position_mm": [7200.0, 4000.0], "z_mm": 600.0, "circuit_id": "C1"},
                {"id": "c_wc", "kind": "cold", "room_id": "r_bath", "wall_id": "w_e", "position_mm": [8000.0, 3200.0], "z_mm": 250.0, "circuit_id": "C1"},
                {"id": "dr_wc", "kind": "drain", "room_id": "r_bath", "position_mm": [7500.0, 3100.0], "z_mm": 0.0, "circuit_id": "D1"},
            ],
            "grooves": [
                {"id": "g_pm", "host": "wall", "room_id": "r_liv", "wall_id": "w_w", "u0_mm": 700.0, "z0_mm": 0.0, "u1_mm": 700.0, "z1_mm": 2550.0, "width_mm": 70.0, "depth_mm": 35.0},
                {"id": "g_pw", "host": "wall", "room_id": "r_liv", "wall_id": "w_w", "u0_mm": 1500.0, "z0_mm": 0.0, "u1_mm": 1500.0, "z1_mm": 450.0, "width_mm": 35.0, "depth_mm": 35.0},
                # 75mm shared wide groove hosting BOTH s1 and n1 risers -> groove length counted ONCE!
                {"id": "g_tv_wide", "host": "wall", "room_id": "r_liv", "wall_id": "w_n", "u0_mm": 5750.0, "z0_mm": 0.0, "u1_mm": 5750.0, "z1_mm": 350.0, "width_mm": 75.0, "depth_mm": 35.0},
                {"id": "g_s_south", "host": "wall", "room_id": "r_liv", "wall_id": "w_s", "u0_mm": 2500.0, "z0_mm": 0.0, "u1_mm": 2500.0, "z1_mm": 320.0, "width_mm": 35.0, "depth_mm": 35.0},
                {"id": "g_sb1", "host": "wall", "room_id": "r_bath", "wall_id": "w_e", "u0_mm": 2400.0, "z0_mm": 1200.0, "u1_mm": 2400.0, "z1_mm": 2500.0, "width_mm": 35.0, "depth_mm": 35.0},
                {"id": "g_win", "host": "wall", "room_id": "r_bath", "wall_id": "w_n", "u0_mm": 900.0, "z0_mm": 600.0, "u1_mm": 900.0, "z1_mm": 2500.0, "width_mm": 40.0, "depth_mm": 40.0},
                {"id": "g_cwc", "host": "wall", "room_id": "r_bath", "wall_id": "w_e", "u0_mm": 3100.0, "z0_mm": 250.0, "u1_mm": 3100.0, "z1_mm": 2500.0, "width_mm": 35.0, "depth_mm": 35.0},
            ],
            "runs": [
                {"id": "r_s1_n", "circuit_id": "S1", "system": "power", "from_id": "p_main", "to_id": "s1", "groove_ids": ["g_pm", "g_tv_wide"], "pts_3d_mm": [[200.0, 3400.0, 1700.0], [200.0, 3400.0, 15.0], [380.0, 3820.0, 15.0], [2300.0, 3820.0, 15.0], [2300.0, 4000.0, 15.0], [2300.0, 4000.0, 300.0]]},
                {"id": "r_s1_s", "circuit_id": "S1", "system": "power", "from_id": "p_main", "to_id": "s3", "groove_ids": ["g_pm", "g_s_south"], "pts_3d_mm": [[200.0, 3400.0, 15.0], [380.0, 380.0, 15.0], [2600.0, 380.0, 15.0], [2600.0, 200.0, 15.0], [2600.0, 200.0, 300.0]]},
                {"id": "r_w1", "circuit_id": "W1", "system": "weak", "from_id": "p_weak", "to_id": "n1", "wire_count": 1, "groove_ids": ["g_pw", "g_tv_wide"], "pts_3d_mm": [[200.0, 2600.0, 450.0], [200.0, 2600.0, 15.0], [700.0, 2600.0, 15.0], [700.0, 3500.0, 15.0], [2400.0, 3500.0, 15.0], [2400.0, 4000.0, 15.0], [2400.0, 4000.0, 300.0]]},
                {"id": "r_b1", "circuit_id": "B1", "system": "power", "from_id": "p_main", "to_id": "sb1", "routing": "ceiling", "groove_ids": ["g_pm", "g_sb1"], "pts_3d_mm": [[200.0, 3400.0, 1700.0], [200.0, 3400.0, 2500.0], [8000.0, 3400.0, 2500.0], [8000.0, 2500.0, 2500.0], [8000.0, 2500.0, 1200.0]]},
                {"id": "r_c1", "circuit_id": "C1", "system": "cold", "from_id": "w_in", "to_id": "c_wc", "routing": "ceiling", "conduit_spec": "PPR De25", "wire_count": 0, "groove_ids": ["g_win", "g_cwc"], "pts_3d_mm": [[7200.0, 4000.0, 600.0], [7200.0, 4000.0, 2500.0], [8000.0, 4000.0, 2500.0], [8000.0, 3200.0, 2500.0], [8000.0, 3200.0, 250.0]]},
                {"id": "r_d1", "circuit_id": "D1", "system": "drain", "from_id": "dr_wc", "to_id": "pipe_b", "routing": "floor", "conduit_spec": "PVC-U De110", "wire_count": 0, "pts_3d_mm": [[7500.0, 3100.0, 0.0], [7820.0, 3820.0, -35.0]]},
            ],
        },
    }
    sp = var_dir / "state.json"
    sp.write_text(json.dumps(state), encoding="utf-8")

    rep = run_solve_check(sp)
    assert rep.ok, f"Unexpected issues: {[i.model_dump() for i in rep.issues]}"
    assert rep.mep_svg_path is not None and Path(rep.mep_svg_path).is_file()
    assert "水电开槽与三维干支管路总平图" in Path(rep.mep_svg_path).read_text(encoding="utf-8")

    scene = solve_scene(load_scene(sp))
    dxf_res = export_layered_dxf(scene, tmp_path / "exports")
    assert MEP_ELEC_SHEET_TITLE in dxf_res["sheet_titles"]  # type: ignore[operator]
    assert MEP_PLUMB_SHEET_TITLE in dxf_res["sheet_titles"]  # type: ignore[operator]
    doc = ezdxf.readfile(str(dxf_res["five_sheet_dxf_path"]))
    layers = {lay.dxf.name for lay in doc.layers}
    assert "E-MEP-GROOVE" in layers

    bom_res = export_bom(scene, tmp_path / "exports")
    assert bom_res["bom_mep_csv"] is not None
    mq = bom_res["mep_quantities"]
    assert isinstance(mq, dict)
    # Multi-pipe wide grooves (g_pm=2.55m + g_tv_wide=0.35m = 2.90m) counted ONCE without multiplying by pipe count!
    assert mq["wall_groove_multi_m"] == 2.9
    assert mq["conduit_power_light_m"] > 12.0
    assert mq["wire_bv_4_0_m"] > 10.0
    assert mq["pipe_ppr_cold_m"] > 4.0
    assert mq["pipe_pvc_drain_m"] > 0.7
    with Path(str(bom_res["bom_mep_csv"])).open("r", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == ["Item", "Key", "Quantity", "Unit", "Notes"] and len(rows) == 19

    bnd = export_project_bundle(sp, tmp_path / "bundle_out")
    assert bnd["ok"] is True
    assert bnd["integrity"]["broken_links"] == []  # type: ignore[index]
