"""Tests for MEP groove & 3D routing construction-code rules (`mep_routing_rules.py`)."""

from __future__ import annotations

import json
from pathlib import Path

from forma.spatial.validator import run_solve_check


def _build_routing_test_project(tmp_path: Path, mep_payload: dict[str, object]) -> Path:
    base_dir, var_dir = tmp_path / "base", tmp_path / "variants" / "v_rt"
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
            {"id": "w_thin", "start": [5000.0, 100.0], "end": [5000.0, 4100.0], "thickness_mm": 100.0, "load_bearing": False},
        ],
        "openings": [
            {"id": "d_bath", "kind": "door", "wall_id": "w_thin", "offset_mm": 400.0, "width_mm": 800.0, "height_mm": 2100.0, "swing": "in_left"}
        ],
        "fixed_obstacles": [
            {"id": "pipe_1", "kind": "pipe", "center": [7850.0, 3850.0], "width_mm": 220.0, "depth_mm": 220.0}
        ],
        "rooms": [
            {"id": "r_liv", "name": "客厅", "polygon": [[200.0, 200.0], [4950.0, 200.0], [4950.0, 4000.0], [200.0, 4000.0]]},
            {"id": "r_bath", "name": "主卫", "polygon": [[5050.0, 200.0], [8000.0, 200.0], [8000.0, 4000.0], [5050.0, 4000.0]]},
        ],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base), encoding="utf-8")
    sp = var_dir / "state.json"
    sp.write_text(json.dumps({"schema_version": "1.0", "variant_id": "v_rt", "base_shell_path": "../../base/base_shell.json", "items": [], "mep": mep_payload}), encoding="utf-8")
    return sp


def test_routing_rules_catch_grooving_and_pipe_violations(tmp_path: Path) -> None:
    bad_mep = {
        "circuits": [
            {"id": "S1", "system": "power"},
            {"id": "B1", "system": "power", "routing": "floor"},
            {"id": "W1", "system": "weak"},
            {"id": "D1", "system": "drain"},
        ],
        "points": [
            {"id": "p_main", "kind": "panel", "room_id": "r_liv", "wall_id": "w_thin", "position_mm": [4950.0, 3400.0], "z_mm": 1700.0},
            {"id": "p_weak", "kind": "weak_panel", "room_id": "r_liv", "position_mm": [220.0, 2700.0], "z_mm": 450.0},
            {"id": "n_1", "kind": "net", "room_id": "r_liv", "position_mm": [2200.0, 220.0], "z_mm": 300.0, "circuit_id": "W1"},
            {"id": "n_2", "kind": "tv", "room_id": "r_liv", "position_mm": [3200.0, 220.0], "z_mm": 300.0, "circuit_id": "W1"},
            {"id": "sb_1", "kind": "socket_wp", "room_id": "r_bath", "position_mm": [7980.0, 2000.0], "z_mm": 1200.0, "circuit_id": "B1"},
            {"id": "dr_1", "kind": "drain", "room_id": "r_bath", "position_mm": [6200.0, 2000.0], "z_mm": 0.0, "circuit_id": "D1"},
        ],
        "grooves": [
            # 1) Long horizontal groove (1200mm > 300mm) on load-bearing wall w_s
            {"id": "g_bear_h", "host": "wall", "room_id": "r_liv", "wall_id": "w_s", "u0_mm": 1500.0, "z0_mm": 300.0, "u1_mm": 2700.0, "z1_mm": 300.0, "width_mm": 35.0, "depth_mm": 35.0},
            # 2) Double-sided opposing grooves at same u=2200 on 100mm thin wall w_thin (remaining 100-35-35 = 30mm < 40mm)
            {"id": "g_thin_l", "host": "wall", "room_id": "r_liv", "wall_id": "w_thin", "u0_mm": 2200.0, "z0_mm": 0.0, "u1_mm": 2200.0, "z1_mm": 1200.0, "width_mm": 35.0, "depth_mm": 35.0},
            {"id": "g_thin_r", "host": "wall", "room_id": "r_bath", "wall_id": "w_thin", "u0_mm": 2200.0, "z0_mm": 0.0, "u1_mm": 2200.0, "z1_mm": 1200.0, "width_mm": 35.0, "depth_mm": 35.0},
        ],
        "runs": [
            # 3) Electric run across wet bathroom floor (z=15mm) + vertical riser on w_e with NO groove!
            {"id": "run_bath_floor", "circuit_id": "B1", "system": "power", "from_id": "p_main", "to_id": "sb_1", "pts_3d_mm": [[5200.0, 2000.0, 15.0], [7990.0, 2000.0, 15.0], [7990.0, 2000.0, 1200.0]]},
            # 4) Parallel strong & weak runs only 100mm apart (< 300mm) over 2500mm
            {"id": "run_s_par", "circuit_id": "S1", "system": "power", "pts_3d_mm": [[500.0, 380.0, 15.0], [3500.0, 380.0, 15.0]]},
            {"id": "run_w_par", "circuit_id": "W1", "system": "weak", "from_id": "p_weak", "to_id": "n_1", "wire_count": 1, "pts_3d_mm": [[500.0, 480.0, 15.0], [3500.0, 480.0, 15.0]]},
            # 5) Weak daisy-chain from n_1 -> n_2 (not from weak_panel!)
            {"id": "run_w_daisy", "circuit_id": "W1", "system": "weak", "from_id": "n_1", "to_id": "n_2", "wire_count": 1, "pts_3d_mm": [[2200.0, 480.0, 15.0], [3200.0, 480.0, 15.0]]},
            # 6) Drain crossing dry living room + reverse slope (z0=-40 -> z1=0)
            {"id": "run_drain_bad", "circuit_id": "D1", "system": "drain", "from_id": "dr_1", "to_id": "pipe_1", "conduit_spec": "PVC-U De50", "wire_count": 0, "pts_3d_mm": [[4000.0, 2000.0, -40.0], [7850.0, 3850.0, 0.0]]},
            # 7) Run flying outside building outer_boundary
            {"id": "run_out_env", "circuit_id": "S1", "system": "power", "pts_3d_mm": [[500.0, 500.0, 2500.0], [500.0, -600.0, 2500.0]]},
        ],
    }
    rep = run_solve_check(_build_routing_test_project(tmp_path, bad_mep))
    codes = {i.code for i in rep.issues}
    assert not rep.ok
    assert "MEP_BEARING_WALL_HORIZONTAL_GROOVE" in codes
    assert "MEP_THIN_WALL_DOUBLE_SIDED_GROOVE" in codes
    assert "MEP_WET_ROOM_FLOOR_ELECTRIC" in codes
    assert "MEP_STRONG_WEAK_PARALLEL_TOO_CLOSE" in codes
    assert "MEP_WEAK_DAISY_CHAIN_FORBIDDEN" in codes
    assert "MEP_DRAIN_SLOPE_OR_THRESHOLD_HAZARD" in codes
    assert "MEP_PIPE_OUTSIDE_WALL_GROOVE" in codes
    assert "MEP_RUN_OUTSIDE_ENVELOPE" in codes
    assert "MEP_EMPTY_GROOVE_WITHOUT_PIPE" in codes
    assert "MEP_PANEL_ON_THIN_OR_WET_WALL" in codes
