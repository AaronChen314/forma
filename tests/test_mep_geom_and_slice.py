"""Tests for deterministic 3D MEP groove/pocket/crossing resolver (`mep_geom.py`) and `room-view` slice."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from forma.spatial.mep_geom import resolve_mep_geometry
from forma.spatial.room_slice import inspect_room_slice
from forma.spatial.solver import load_scene, solve_scene


def _write_two_room_mep(tmp_path: Path, mep_payload: dict[str, object]) -> Path:
    base_dir, var_dir = tmp_path / "base", tmp_path / "variants" / "v_mep_g"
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
            {"id": "w_mid", "start": [5000.0, 100.0], "end": [5000.0, 4100.0], "thickness_mm": 120.0, "load_bearing": False},
        ],
        "openings": [
            {"id": "d_1", "kind": "door", "wall_id": "w_mid", "offset_mm": 500.0, "width_mm": 850.0, "height_mm": 2100.0, "swing": "in_left"}
        ],
        "fixed_obstacles": [
            {"id": "pipe_main", "kind": "pipe", "center": [7800.0, 3800.0], "width_mm": 250.0, "depth_mm": 250.0}
        ],
        "rooms": [
            {"id": "r_liv", "name": "客厅", "polygon": [[200.0, 200.0], [4940.0, 200.0], [4940.0, 4000.0], [200.0, 4000.0]]},
            {"id": "r_bath", "name": "主卫", "polygon": [[5060.0, 200.0], [8000.0, 200.0], [8000.0, 4000.0], [5060.0, 4000.0]]},
        ],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base), encoding="utf-8")
    sp = var_dir / "state.json"
    sp.write_text(json.dumps({"schema_version": "1.0", "variant_id": "v_mep_g", "base_shell_path": "../../base/base_shell.json", "items": [], "mep": mep_payload}), encoding="utf-8")
    return sp


def test_resolve_wall_groove_86box_bends_and_foil_bridge_crossing(tmp_path: Path) -> None:
    mep = {
        "circuits": [
            {"id": "S1", "system": "power", "routing": "floor"},
            {"id": "W1", "system": "weak", "routing": "floor"},
        ],
        "points": [
            {"id": "p_main", "kind": "panel", "room_id": "r_liv", "wall_id": "w_w", "position_mm": [200.0, 3200.0], "z_mm": 1700.0},
            {"id": "p_weak", "kind": "weak_panel", "room_id": "r_liv", "wall_id": "w_w", "position_mm": [200.0, 1200.0], "z_mm": 450.0},
            {"id": "s_tv", "kind": "socket", "room_id": "r_liv", "wall_id": "w_mid", "position_mm": [4940.0, 1200.0], "z_mm": 300.0, "circuit_id": "S1"},
            {"id": "n_tv", "kind": "net", "room_id": "r_liv", "wall_id": "w_mid", "position_mm": [4940.0, 3200.0], "z_mm": 300.0, "circuit_id": "W1"},
        ],
        "grooves": [
            {"id": "g_p", "host": "wall", "room_id": "r_liv", "wall_id": "w_w", "u0_mm": 900.0, "z0_mm": 0.0, "u1_mm": 900.0, "z1_mm": 1700.0, "width_mm": 35.0, "depth_mm": 35.0},
            {"id": "g_tv", "host": "wall", "room_id": "r_liv", "wall_id": "w_mid", "u0_mm": 1100.0, "z0_mm": 0.0, "u1_mm": 1100.0, "z1_mm": 300.0, "width_mm": 70.0, "depth_mm": 35.0},
        ],
        "runs": [
            {
                "id": "run_power",
                "circuit_id": "S1",
                "system": "power",
                "from_id": "p_main",
                "to_id": "s_tv",
                "groove_ids": ["g_p", "g_tv"],
                "pts_3d_mm": [[200.0, 3200.0, 1700.0], [200.0, 3200.0, 15.0], [2500.0, 3200.0, 15.0], [2500.0, 1200.0, 15.0], [4940.0, 1200.0, 15.0], [4940.0, 1200.0, 300.0]],
            },
            {
                "id": "run_weak",
                "circuit_id": "W1",
                "system": "weak",
                "from_id": "p_weak",
                "to_id": "n_tv",
                "wire_count": 1,
                "pts_3d_mm": [[200.0, 1200.0, 450.0], [200.0, 1200.0, 15.0], [1000.0, 2200.0, 15.0], [4000.0, 2200.0, 15.0], [4940.0, 3200.0, 15.0], [4940.0, 3200.0, 300.0]],
            },
        ],
    }
    sp = _write_two_room_mep(tmp_path, mep)
    scene = solve_scene(load_scene(sp))
    geom = resolve_mep_geometry(scene)

    assert len(geom.wall_grooves) == 2
    assert geom.wall_grooves[0].length_mm == 1700.0
    assert geom.wall_grooves[1].width_mm == 70.0
    assert len(geom.box_pockets) == 4
    assert geom.bends_90_by_run["run_power"] == 4
    # Weak run crosses power run at (2500, 2200, 15): weak yields (arches over) & flags foil_shield=True!
    assert len(geom.crossings) == 1
    cx = geom.crossings[0]
    assert cx.over_run_id == "run_weak" and cx.under_run_id == "run_power"
    assert cx.foil_shield is True
    assert cx.point_3d_mm == (2500.0, 2200.0, 15.0)

    rslice = inspect_room_slice(sp, "r_liv")
    assert "mep" in rslice
    assert len(rslice["mep"]["grooves"]) == 2  # type: ignore[index]
    assert len(rslice["mep"]["runs"]) == 2  # type: ignore[index]
    assert "start" in rslice["walls"][0] and "thickness_mm" in rslice["walls"][0]  # type: ignore[index]


def test_mep_geom_fails_loud_on_bad_wall_or_piercing_depth(tmp_path: Path) -> None:
    bad = {
        "points": [],
        "circuits": [],
        "grooves": [{"id": "g_bad", "host": "wall", "room_id": "r_bath", "wall_id": "w_mid", "u0_mm": 500.0, "z0_mm": 0.0, "u1_mm": 500.0, "z1_mm": 600.0, "depth_mm": 115.0}],
        "runs": [],
    }
    sp = _write_two_room_mep(tmp_path, bad)
    scene = solve_scene(load_scene(sp))
    with pytest.raises(ValueError, match="pierces wall"):
        resolve_mep_geometry(scene)
