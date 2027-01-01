"""Unit tests for unified 3D asset license schema covering assets_library and custom_assets."""

from __future__ import annotations

import json
from pathlib import Path

from forma.assets.license_guard import validate_asset_library_manifest, validate_asset_license_entry


def test_real_assets_library_passes_license_guard() -> None:
    res = validate_asset_library_manifest()
    assert res["ok"] is True, f"License guard errors: {res['errors']}"
    assert res["asset_count"] == 44


def test_rejects_old_render_only_and_missing_proxy_and_over_30k() -> None:
    assert validate_asset_license_entry({"license_tier": "render_only", "triangle_count": 100})
    assert validate_asset_license_entry({"license_tier": "cc0_redistributable", "triangle_count": 30001})
    assert validate_asset_license_entry({"license_tier": "licensed_render_only", "triangle_count": 50000})
    assert (
        validate_asset_license_entry({
            "license_tier": "licensed_render_only",
            "triangle_count": 50000,
            "parametric_proxy_generator": "bed_proxy",
        })
        == []
    )


def test_custom_assets_validated_by_same_gate(tmp_path: Path) -> None:
    bad_dir = tmp_path / "custom_assets" / "tripo_sofa"
    bad_dir.mkdir(parents=True)
    (bad_dir / "meta.json").write_text(
        json.dumps({"license_tier": "render_only", "triangle_count": 12000}),
        encoding="utf-8",
    )
    res = validate_asset_library_manifest(custom_assets_dir=tmp_path / "custom_assets")
    assert res["ok"] is False
    assert any("custom_assets:tripo_sofa" in err for err in res["errors"])  # type: ignore[operator]
