"""Unit tests for ODA kill-switch, DWG header checks, and O(1) DXF streaming hazard pre-scan."""

from __future__ import annotations

from pathlib import Path

import pytest

from forma.dwg.converter import ensure_dxf, find_oda_converter, scan_dxf_stream_hazards, validate_dwg_header
from forma.envelope import DomainRejectionError


def test_oda_disabled_env_short_circuits(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FORMA_DISABLE_ODA", "1")
    assert find_oda_converter() is None

    fake_dwg = tmp_path / "sample.dwg"
    fake_dwg.write_bytes(b"AC1027" + b"\x00" * 64)
    # Create a poisoned .oda cache entry; ensure_dxf must NOT return it
    import hashlib
    md5 = hashlib.md5(fake_dwg.read_bytes()).hexdigest()
    cache_dir = tmp_path / "_cache"
    cache_dir.mkdir()
    (cache_dir / f"{md5}.oda.dxf").write_text("0\nEOF\n", encoding="utf-8")

    monkeypatch.setattr("forma.dwg.converter.shutil.which", lambda name: None)
    with pytest.raises(RuntimeError, match="dwg2dxf"):
        ensure_dxf(fake_dwg, tmp_path / "work")


def test_validate_dwg_header_accepts_valid_and_rejects_drm_and_legacy(tmp_path: Path) -> None:
    ok_dwg = tmp_path / "ok.dwg"
    ok_dwg.write_bytes(b"AC1032" + b"\x00" * 16)
    assert validate_dwg_header(ok_dwg) == "AC1032"

    drm_dwg = tmp_path / "drm.dwg"
    drm_dwg.write_bytes(b"\x89PNG\r\n" + b"\x00" * 16)
    with pytest.raises(DomainRejectionError) as exc_drm:
        validate_dwg_header(drm_dwg)
    assert exc_drm.value.code == "DWG_DRM_ENCRYPTED"

    old_dwg = tmp_path / "old.dwg"
    old_dwg.write_bytes(b"AC1009" + b"\x00" * 16)
    with pytest.raises(DomainRejectionError) as exc_old:
        validate_dwg_header(old_dwg)
    assert exc_old.value.code == "DWG_LEGACY_UNSUPPORTED"


def test_scan_dxf_stream_hazards_blocks_minsert_and_hatch_bombs(tmp_path: Path) -> None:
    clean = tmp_path / "clean.dxf"
    clean.write_text("0\nSECTION\n2\nENTITIES\n0\nLINE\n10\n0.0\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
    stats = scan_dxf_stream_hazards(clean)
    assert stats["max_minsert_cells"] == 1 and stats["max_hatch_points"] == 0

    bomb_minsert = tmp_path / "minsert.dxf"
    bomb_minsert.write_text("0\nINSERT\n70\n30\n71\n30\n0\nEOF\n", encoding="utf-8")
    with pytest.raises(DomainRejectionError) as exc_m:
        scan_dxf_stream_hazards(bomb_minsert)
    assert exc_m.value.code == "DXF_STREAM_OVERSIZE"

    bomb_hatch = tmp_path / "hatch.dxf"
    bomb_hatch.write_text("0\nHATCH\n93\n50001\n0\nEOF\n", encoding="utf-8")
    with pytest.raises(DomainRejectionError) as exc_h:
        scan_dxf_stream_hazards(bomb_hatch)
    assert exc_h.value.code == "DXF_STREAM_OVERSIZE"
