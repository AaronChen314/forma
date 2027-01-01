"""Unit tests for v0.3.0 cross-repo contract: version handshake, envelope file, and JSON Schema export."""

from __future__ import annotations

import json
from pathlib import Path

from forma.cli import main
from forma.envelope import DomainRejectionError, compute_version_info, export_json_schema, extract_envelope_arg


def test_version_json_contract_fields(capsys, monkeypatch) -> None:
    monkeypatch.setenv("FORMA_DISABLE_ODA", "1")
    rc = main(["--version", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["package"] == "forma"
    assert payload["semver"] == [0, 3, 0]
    assert payload["schema_version"] == "1.0"
    assert payload["oda_disabled"] is True
    for k in ("schema_sha256", "bundled_skills_sha256", "assets_manifest_sha"):
        assert isinstance(payload[k], str) and len(payload[k]) == 64
        assert payload[k] == payload[k].lower()

    monkeypatch.setenv("FORMA_DISABLE_ODA", "0")
    assert compute_version_info()["oda_disabled"] is False


def test_export_json_schema_draft_2020_12(capsys) -> None:
    rc = main(["schema", "--export-json-schema"])
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    defs = doc["$defs"]
    assert {"BaseShell", "VariantState", "SolveCheckSummary"}.issubset(defs)

    base_props = defs["BaseShell"]["properties"]
    for f in (
        "schema_version",
        "ceiling_height_mm",
        "outer_ring_mm",
        "outer_area_mm2",
        "room_areas_mm2",
        "wall_footprint_mm2",
        "void_and_shaft_area_mm2",
        "load_bearing_wall_ids",
    ):
        assert f in base_props, f"Missing {f} in BaseShell schema"

    var_props = defs["VariantState"]["properties"]
    for f in (
        "schema_version",
        "variant_id",
        "ceiling_height_mm",
        "outer_ring_mm",
        "outer_area_mm2",
        "room_areas_mm2",
        "wall_footprint_mm2",
        "void_and_shaft_area_mm2",
        "preserved_load_bearing_wall_ids",
        "partition_wall_ids",
    ):
        assert f in var_props, f"Missing {f} in VariantState schema"

    solve_props = defs["SolveCheckSummary"]["properties"]
    assert {"error_count", "warning_count", "blocking_codes"}.issubset(solve_props)


def test_envelope_file_ok_and_crash_and_domain_rejection(tmp_path: Path, monkeypatch) -> None:
    env_ok = tmp_path / "env_ok.json"
    rc = main(["--version", "--json", "--envelope-file", str(env_ok)])
    assert rc == 0
    data = json.loads(env_ok.read_text(encoding="utf-8"))
    assert data["ok"] is True
    assert data["exit_kind"] == "ok"
    assert isinstance(data["elapsed_ms"], int)
    assert data["diagnostics"] == []
    assert data["data"]["package"] == "forma"

    env_crash = tmp_path / "env_crash.json"
    rc_crash = main(["schema", "nonexistent_topic_xyz", "--envelope-file", str(env_crash)])
    assert rc_crash >= 2
    crash_data = json.loads(env_crash.read_text(encoding="utf-8"))
    assert crash_data["ok"] is False
    assert crash_data["exit_kind"] == "operator_crash"
    assert len(crash_data["diagnostics"]) == 1

    def _boom(_args):
        raise DomainRejectionError("DWG_DRM_ENCRYPTED", "Encrypted DWG header", entity_id="raw.dwg")

    monkeypatch.setattr("forma.cli._dispatch", _boom)
    env_rej = tmp_path / "env_rej.json"
    rc_rej = main(["doctor", "--envelope-file", str(env_rej)])
    assert rc_rej == 1
    rej_data = json.loads(env_rej.read_text(encoding="utf-8"))
    assert rej_data["ok"] is False
    assert rej_data["exit_kind"] == "domain_rejection"
    assert rej_data["diagnostics"][0]["code"] == "DWG_DRM_ENCRYPTED"
    assert rej_data["diagnostics"][0]["entity_id"] == "raw.dwg"


def test_extract_envelope_arg_anywhere() -> None:
    cleaned, ep = extract_envelope_arg(["--envelope-file", "/tmp/a.json", "doctor"])
    assert cleaned == ["doctor"] and ep == Path("/tmp/a.json")
    cleaned2, ep2 = extract_envelope_arg(["doctor", "--envelope-file=/tmp/b.json"])
    assert cleaned2 == ["doctor"] and ep2 == Path("/tmp/b.json")
