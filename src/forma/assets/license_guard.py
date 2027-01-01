"""Unified 3D asset license gate for assets_library/index.json and custom_assets/."""

from __future__ import annotations

import json
from pathlib import Path

from forma.assets.registry import _load_index_map, default_library_dir

ALLOWED_LICENSE_TIERS = {"cc0_redistributable", "licensed_render_only"}
MAX_EXPORT_TRIANGLES = 30_000


def validate_asset_license_entry(entry: dict[str, object], *, context: str = "asset") -> list[str]:
    """Validate license_tier, triangle_count, and parametric_proxy_generator contract rules."""
    errs: list[str] = []
    tier = entry.get("license_tier")
    if tier not in ALLOWED_LICENSE_TIERS:
        errs.append(f"{context}: invalid license_tier {tier!r} (expected one of {sorted(ALLOWED_LICENSE_TIERS)})")
    tris = entry.get("triangle_count")
    if not isinstance(tris, int) or isinstance(tris, bool) or tris < 0:
        errs.append(f"{context}: triangle_count must be a non-negative int, got {tris!r}")
    elif tier == "cc0_redistributable" and tris > MAX_EXPORT_TRIANGLES:
        errs.append(f"{context}: cc0_redistributable triangle_count {tris} exceeds export limit {MAX_EXPORT_TRIANGLES}")
    if tier == "licensed_render_only":
        gen = entry.get("parametric_proxy_generator")
        if not isinstance(gen, str) or not gen.strip():
            errs.append(f"{context}: licensed_render_only requires non-empty parametric_proxy_generator")
    return errs


def validate_asset_library_manifest(
    library_dir: Path | None = None,
    *,
    custom_assets_dir: Path | None = None,
) -> dict[str, object]:
    """Audit assets_library/index.json and optional custom_assets/ against the unified license schema."""
    lib_root = (library_dir if library_dir is not None else default_library_dir()).resolve()
    index_path = lib_root / "index.json"
    if not index_path.is_file():
        raise FileNotFoundError(f"Verified asset library index not found: {index_path}")
    assets_map = _load_index_map(index_path)
    errors: list[str] = []
    for aid, entry in sorted(assets_map.items()):
        errors.extend(validate_asset_license_entry(entry, context=f"assets_library:{aid}"))
    if custom_assets_dir is not None and custom_assets_dir.is_dir():
        for meta_fp in sorted(custom_assets_dir.glob("*/meta.json")):
            meta = json.loads(meta_fp.read_text(encoding="utf-8"))
            if isinstance(meta, dict):
                errors.extend(validate_asset_license_entry(meta, context=f"custom_assets:{meta_fp.parent.name}"))
    return {"ok": len(errors) == 0, "asset_count": len(assets_map), "errors": errors}
