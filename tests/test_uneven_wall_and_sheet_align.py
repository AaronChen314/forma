"""Tests for non-orthogonal/uneven-wall polygon millwork collision hygiene and cross-sheet alignment."""

from __future__ import annotations

import json
from pathlib import Path

from forma.dwg.align import compute_sheet_to_base_shift
from forma.schema import BaseShell
from forma.spatial.solver import load_scene, solve_scene
from forma.spatial.validator import validate_scene


def test_non_orthogonal_and_uneven_wall_polygon_cabinet_zero_false_collisions(tmp_path: Path) -> None:
    base_dir = tmp_path / "base"
    var_dir = tmp_path / "variants" / "v1"
    base_dir.mkdir(parents=True)
    var_dir.mkdir(parents=True)

    # Room with uneven east wall (200mm outer-flush wall + two 600x600mm protruding structural columns) + 45-deg angled wall
    base = {
        "schema_version": "1.0",
        "unit": "mm",
        "outer_boundary": [[0.0, 0.0], [6000.0, 0.0], [6000.0, 6000.0], [0.0, 6000.0]],
        "walls": [
            {"id": "w_s", "start": [0.0, 100.0], "end": [6000.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_e", "start": [5900.0, 0.0], "end": [5900.0, 6000.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_n", "start": [6000.0, 5900.0], "end": [0.0, 5900.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_w", "start": [100.0, 6000.0], "end": [100.0, 0.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_diag", "start": [200.0, 4600.0], "end": [1400.0, 5800.0], "thickness_mm": 120.0, "load_bearing": False},
        ],
        "fixed_obstacles": [
            {"id": "col_1", "kind": "column", "room_id": "r1", "center": [5700.0, 1500.0], "width_mm": 600.0, "depth_mm": 600.0},
            {"id": "col_2", "kind": "column", "room_id": "r1", "center": [5700.0, 4500.0], "width_mm": 600.0, "depth_mm": 600.0},
        ],
        "rooms": [{"id": "r1", "name": "客厅", "polygon": [[200.0, 200.0], [5800.0, 200.0], [5800.0, 5800.0], [200.0, 5800.0]]}],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base), encoding="utf-8")

    # 1) Stepped polygon_mm cabinet hugging both 600mm columns & filling the 400mm recess between them (with 1mm CAD touch!)
    stepped_poly = [
        [5200.0, 1200.0], [5401.0, 1200.0], [5401.0, 1800.0],
        [5801.0, 1800.0], [5801.0, 4200.0],
        [5401.0, 4200.0], [5401.0, 4800.0], [5200.0, 4800.0],
    ]
    # 2) Non-orthogonal 45-degree angled cabinet flush against diagonal wall w_diag
    state = {
        "schema_version": "1.0",
        "variant_id": "v1",
        "base_shell_path": "../../base/base_shell.json",
        "items": [
            {
                "id": "cab_uneven_east",
                "name": "东墙兼容非平墙定制柜",
                "category": "cabinet",
                "room_id": "r1",
                "size_mm": [3600.0, 600.0, 2400.0],
                "polygon_mm": stepped_poly,
                "placement": {"mode": "absolute", "position_mm": [0.0, 0.0, 0.0], "rot_deg": 0.0},
            },
            {
                "id": "cab_diag_bar",
                "name": "斜角吧台柜",
                "category": "cabinet",
                "room_id": "r1",
                "size_mm": [1200.0, 400.0, 900.0],
                "placement": {"mode": "against_wall", "wall_id": "w_diag", "align": "center", "gap_mm": -1.5},
            },
        ],
    }
    state_fp = var_dir / "state.json"
    state_fp.write_text(json.dumps(state), encoding="utf-8")

    scene = solve_scene(load_scene(state_fp))
    issues = validate_scene(scene)
    errors = [iss for iss in issues if iss.severity == "error"]
    assert errors == [], f"Expected 0 collision errors on uneven-wall & diagonal cabinets, got: {errors}"


def test_cross_sheet_to_base_shift_aligns_drifted_plan_sheet() -> None:
    base = BaseShell.model_validate({
        "outer_boundary": [[0.0, 0.0], [10000.0, 0.0], [10000.0, 8000.0], [0.0, 8000.0]],
        "fixed_obstacles": [
            {"id": "c1", "kind": "column", "center": [300.0, 300.0], "width_mm": 600.0, "depth_mm": 600.0},
            {"id": "c2", "kind": "column", "center": [9700.0, 300.0], "width_mm": 600.0, "depth_mm": 600.0},
            {"id": "c3", "kind": "column", "center": [9700.0, 7700.0], "width_mm": 600.0, "depth_mm": 600.0},
            {"id": "c4", "kind": "column", "center": [300.0, 7700.0], "width_mm": 600.0, "depth_mm": 600.0},
        ],
    })
    # Secondary CAD sheet shifted by (-120mm, +420mm) relative to BaseShell
    shifted_hatches = [
        ("COL", [[
            (cx - 300.0 + 120.0, cy - 300.0 - 420.0),
            (cx + 300.0 + 120.0, cy - 300.0 - 420.0),
            (cx + 300.0 + 120.0, cy + 300.0 - 420.0),
            (cx - 300.0 + 120.0, cy + 300.0 - 420.0),
        ]])
        for cx, cy in ((300.0, 300.0), (9700.0, 300.0), (9700.0, 7700.0), (300.0, 7700.0))
    ]
    dx, dy = compute_sheet_to_base_shift({"hatches": shifted_hatches, "strokes": []}, base)
    assert dx == -120.0 and dy == 420.0
