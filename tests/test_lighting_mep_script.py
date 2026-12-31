"""Tests for scripts/check_lighting_and_mep.py (illuminance grid simulation, no-main-light & strong/weak crossing audit)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path


def _load_audit_module():
    repo_root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("forma_light_mep_audit", repo_root / "scripts" / "check_lighting_and_mep.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_lighting_simulation_and_strong_weak_crossing_alerts(tmp_path: Path) -> None:
    mod = _load_audit_module()
    repo_root = Path(__file__).resolve().parent.parent
    guard_spec = importlib.util.spec_from_file_location("arch_guard", repo_root / "scripts" / "arch_guard.py")
    assert guard_spec and guard_spec.loader
    guard = importlib.util.module_from_spec(guard_spec)
    guard_spec.loader.exec_module(guard)
    assert guard.check_file(repo_root / "scripts" / "check_lighting_and_mep.py", check_line_limit=True) == []

    base_dir, var_dir = tmp_path / "base", tmp_path / "variants" / "v1"
    base_dir.mkdir(parents=True)
    var_dir.mkdir(parents=True)
    base = {
        "schema_version": "1.0",
        "unit": "mm",
        "project_name": "LightAuditDemo",
        "ceiling_height_mm": 2800.0,
        "outer_boundary": [[0.0, 0.0], [8200.0, 0.0], [8200.0, 4400.0], [0.0, 4400.0]],
        "walls": [
            {"id": "w_s", "start": [100.0, 100.0], "end": [8100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_e", "start": [8100.0, 100.0], "end": [8100.0, 4300.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_n", "start": [8100.0, 4300.0], "end": [100.0, 4300.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_w", "start": [100.0, 4300.0], "end": [100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_mid", "start": [4600.0, 100.0], "end": [4600.0, 4300.0], "thickness_mm": 120.0, "load_bearing": False},
        ],
        "openings": [
            {"id": "win_bed", "kind": "window", "wall_id": "w_n", "offset_mm": 4800.0, "width_mm": 1800.0, "height_mm": 1500.0, "sill_mm": 600.0},
        ],
        "fixed_obstacles": [],
        "rooms": [
            {"id": "r_bed", "name": "主卧", "polygon": [[200.0, 200.0], [4540.0, 200.0], [4540.0, 4200.0], [200.0, 4200.0]]},
            {"id": "r_kit", "name": "厨房", "polygon": [[4660.0, 200.0], [8000.0, 200.0], [8000.0, 4200.0], [4660.0, 4200.0]]},
        ],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base), encoding="utf-8")

    state = {
        "schema_version": "1.0",
        "variant_id": "v1",
        "base_shell_path": "../../base/base_shell.json",
        "items": [
            {
                "id": "bed_m",
                "name": "主卧双人床",
                "category": "bed",
                "room_id": "r_bed",
                "size_mm": [1800.0, 2000.0, 1050.0],
                "placement": {"mode": "against_wall", "wall_id": "w_w", "align": "center"},
            },
            {
                "id": "kit_sink",
                "name": "厨房水槽柜",
                "category": "cabinet",
                "symbol": "sink_cabinet",
                "room_id": "r_kit",
                "size_mm": [1600.0, 600.0, 850.0],
                "placement": {"mode": "against_wall", "wall_id": "w_n", "align": "start", "offset_mm": 1000.0},
            },
            {
                "id": "kit_wcab",
                "name": "厨房吊柜",
                "category": "cabinet",
                "symbol": "wall_cabinet",
                "room_id": "r_kit",
                "size_mm": [2200.0, 350.0, 800.0],
                "placement": {"mode": "against_wall", "wall_id": "w_e", "align": "center"},
                "computed_transform": {"x_mm": 7825.0, "y_mm": 2200.0, "z_mm": 1600.0, "rot_deg": 90.0},
            },
        ],
        "mep": {
            "circuits": [
                {"id": "L1", "system": "light", "routing": "ceiling"},
                {"id": "S1", "system": "power", "routing": "floor"},
                {"id": "W1", "system": "weak", "routing": "floor"},
            ],
            "points": [
                {"id": "p_main", "kind": "panel", "room_id": "r_bed", "position_mm": [300.0, 400.0], "z_mm": 1700.0},
                {"id": "p_weak", "kind": "weak_panel", "room_id": "r_bed", "position_mm": [300.0, 1000.0], "z_mm": 400.0},
                # Spot placed right above pillow zone of bed_m + desk lamp scope error + mixed kelvin!
                {"id": "sp_bad_pillow", "kind": "spot", "room_id": "r_bed", "position_mm": [650.0, 2200.0], "z_mm": 2600.0, "circuit_id": "L1", "label": "3000K"},
                {"id": "sp_bad_desk", "kind": "spot", "room_id": "r_bed", "position_mm": [3800.0, 3600.0], "z_mm": 2600.0, "circuit_id": "L1", "label": "书桌阅读台灯 4000K"},
                # Pendant requiring GB 50303 slab anchor reminder
                {"id": "pd_bed", "kind": "pendant", "room_id": "r_bed", "position_mm": [3200.0, 2200.0], "z_mm": 1800.0, "circuit_id": "L1"},
                # Downlight placed 350mm behind person standing at kit_sink (y=3600..4200 -> y=3250)!
                {"id": "dl_kit_shadow", "kind": "downlight", "room_id": "r_kit", "position_mm": [6330.0, 3250.0], "z_mm": 2600.0, "circuit_id": "L1"},
                # Unhosted mid-height cabinet strip floating across bare south wall with no wall cabinet!
                {"id": "st_kit_floating", "kind": "strip", "room_id": "r_kit", "position_mm": [6000.0, 350.0], "z_mm": 1550.0, "pts_mm": [[5000.0, 350.0], [7000.0, 350.0]], "circuit_id": "L1"},
                # Long 24V strip (>5m = 6.8m) in kitchen without AC/curtain/tall-cabinet hatch
                {
                    "id": "st_kit_long",
                    "kind": "strip",
                    "room_id": "r_kit",
                    "position_mm": [6000.0, 2200.0],
                    "z_mm": 2550.0,
                    "pts_mm": [[4900.0, 500.0], [7800.0, 500.0], [7800.0, 3900.0], [7300.0, 3900.0]],
                    "circuit_id": "L1",
                },
                {"id": "sock_bed", "kind": "socket", "room_id": "r_bed", "position_mm": [4100.0, 3600.0], "z_mm": 300.0, "circuit_id": "S1"},
                {"id": "net_bed", "kind": "net", "room_id": "r_bed", "position_mm": [4100.0, 600.0], "z_mm": 300.0, "circuit_id": "W1"},
            ],
            "runs": [
                # Strong-current floor run (x=2000 from y=300 to y=3600) crosses weak-current floor run (y=1800 from x=400 to x=4100) at (2000, 1800)!
                {
                    "id": "run_pwr_s1",
                    "circuit_id": "S1",
                    "system": "power",
                    "from_id": "p_main",
                    "to_id": "sock_bed",
                    "routing": "floor",
                    "pts_3d_mm": [[300.0, 400.0, 15.0], [2000.0, 400.0, 15.0], [2000.0, 3600.0, 15.0], [4100.0, 3600.0, 15.0]],
                },
                {
                    "id": "run_weak_n1",
                    "circuit_id": "W1",
                    "system": "weak",
                    "from_id": "p_weak",
                    "to_id": "net_bed",
                    "routing": "floor",
                    "pts_3d_mm": [[300.0, 1000.0, 15.0], [300.0, 1800.0, 15.0], [4100.0, 1800.0, 15.0], [4100.0, 600.0, 15.0]],
                },
            ],
        },
    }
    sp = var_dir / "state.json"
    sp.write_text(json.dumps(state), encoding="utf-8")

    out_dir = tmp_path / "lighting_audit"
    rep = mod.run_lighting_and_mep_audit(sp, out_dir)
    codes = {a["code"] for a in rep["alerts"]}

    assert rep["strong_weak_crossing_count"] == 1
    assert "MEP_STRONG_WEAK_CROSSING_SHIELD" in codes
    assert "LIGHT_BED_SUPINE_GLARE" in codes
    assert "LIGHT_SOFT_FURNISHING_SCOPE" in codes
    assert "LIGHT_COLOR_TEMP_MISMATCH" in codes
    assert "LIGHT_COUNTER_BODY_SHADOW" in codes
    assert "LIGHT_STRIP_WITHOUT_CABINET_HOST" in codes
    assert "LIGHT_STRIP_VOLTAGE_DROP" in codes
    assert "LIGHT_DRIVER_NEEDS_HATCH" in codes
    assert "LIGHT_HEAVY_PENDANT_ANCHOR" in codes
    assert len(rep["rooms"]) == 2
    assert all(r["avg_lux"] > 0.0 for r in rep["rooms"])
    assert (out_dir / "illuminance_and_mep_audit.svg").is_file()
    assert "⊗强跨弱:锡箔360mm+90°过桥" in (out_dir / "illuminance_and_mep_audit.svg").read_text(encoding="utf-8")
    assert (out_dir / "lighting_construction_plan.md").is_file()
