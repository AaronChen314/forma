"""Tests for backward-compatible MEP chase grooves (`MepGroove`), 3D runs (`MepRun`), and `forma schema mep`."""

from __future__ import annotations

import json
import pytest

from forma.cli import main as cli_main
from forma.schema import VariantState
from forma.schema_ext import MepCircuit, MepGroove, MepPoint, MepRun, MepSpec


def test_mep_groove_and_run_roundtrip_and_backward_compat() -> None:
    legacy = VariantState(
        variant_id="v_legacy",
        base_shell_path="../../base/base_shell.json",
        mep=MepSpec(
            points=[MepPoint(id="p1", kind="panel", room_id="r1", position_mm=(200.0, 300.0), z_mm=1700.0)],
            circuits=[MepCircuit(id="S1", system="power")],
        ),
    )
    assert legacy.mep is not None
    assert legacy.mep.grooves == []
    assert legacy.mep.runs == []

    routed = VariantState(
        variant_id="v_routed",
        base_shell_path="../../base/base_shell.json",
        mep=MepSpec(
            points=[
                MepPoint(id="p1", kind="panel", room_id="r1", position_mm=(200.0, 300.0), z_mm=1700.0),
                MepPoint(id="wh1", kind="water_heater", room_id="r1", position_mm=(800.0, 300.0), z_mm=1450.0),
                MepPoint(id="s1", kind="socket", room_id="r1", position_mm=(2200.0, 300.0), z_mm=300.0, circuit_id="S1"),
            ],
            circuits=[MepCircuit(id="S1", system="power", conduit_spec="PVC Φ20", routing="floor")],
            grooves=[
                MepGroove(id="g_p1", host="wall", room_id="r1", wall_id="w_s", u0_mm=200.0, z0_mm=0.0, u1_mm=200.0, z1_mm=1700.0, width_mm=70.0, depth_mm=35.0),
                MepGroove(id="g_s1", host="wall", room_id="r1", wall_id="w_s", u0_mm=2200.0, z0_mm=0.0, u1_mm=2200.0, z1_mm=300.0),
            ],
            runs=[
                MepRun(
                    id="run_s1",
                    circuit_id="S1",
                    system="power",
                    from_id="p1",
                    to_id="s1",
                    routing="floor",
                    conduit_spec="PVC Φ20",
                    wire_count=3,
                    groove_ids=["g_p1", "g_s1"],
                    pts_3d_mm=[(200.0, 300.0, 1700.0), (200.0, 300.0, 15.0), (2200.0, 300.0, 15.0), (2200.0, 300.0, 300.0)],
                )
            ],
        ),
    )
    reloaded = VariantState.model_validate_json(routed.model_dump_json())
    assert reloaded.mep is not None
    assert len(reloaded.mep.grooves) == 2
    assert reloaded.mep.grooves[0].width_mm == 70.0
    assert len(reloaded.mep.runs) == 1
    assert reloaded.mep.runs[0].wire_count == 3
    assert reloaded.mep.points[1].kind == "water_heater"


def test_forma_schema_mep_exposes_groove_and_run_under_25_lines(capsys: pytest.CaptureFixture[str]) -> None:
    rc = cli_main(["schema", "mep"])
    assert rc == 0
    raw = capsys.readouterr().out
    assert len(raw.strip().splitlines()) < 25
    doc = json.loads(raw)
    assert doc["ok"] is True
    models = doc["models"]
    assert "MepGroove" in models and "MepRun" in models
    assert "u0_mm" in models["MepGroove"]
    assert "pts_3d_mm" in models["MepRun"]
