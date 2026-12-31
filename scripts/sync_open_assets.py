"""Batch open-source 3D furniture sync & normalization pipeline (Poly Haven + BlenderKit Free)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from forma.assets.catalog import download_catalog_model, search_models  # noqa: E402
from forma.assets.normalizer import prep_asset  # noqa: E402
from forma.assets.registry import default_library_dir, register_verified_asset  # noqa: E402

DEFAULT_SEEDS: list[dict[str, object]] = [
    {"key": "modular_sofa", "label": "现代模块沙发", "query": "modern modular sofa", "registry_category": "sofa", "size_mm": [2800, 1000, 760], "preserve_xy_aspect": False, "tags": ["verified", "open_source", "modular_sofa"]},
    {"key": "cloud_curved_sofa", "label": "云朵弧形沙发", "query": "curved boucle sofa", "registry_category": "sofa", "size_mm": [2600, 1050, 750], "preserve_xy_aspect": False, "tags": ["verified", "open_source", "cloud_sofa"]},
    {"key": "wood_frame_sofa", "label": "实木框沙发", "query": "wooden frame sofa", "registry_category": "sofa", "size_mm": [2200, 900, 780], "preserve_xy_aspect": False, "tags": ["verified", "open_source", "wood_frame_sofa"]},
    {"key": "round_dining_table", "label": "圆餐桌", "query": "round dining table", "registry_category": "table", "size_mm": [1350, 1350, 750], "preserve_xy_aspect": True, "tags": ["verified", "open_source", "round_dining_table"]},
    {"key": "modern_dining_chair", "label": "现代餐椅", "query": "modern dining chair", "registry_category": "chair", "size_mm": [520, 550, 800], "preserve_xy_aspect": False, "tags": ["verified", "open_source", "modern_dining_chair"]},
    {"key": "chandigarh_rattan_chair", "label": "昌迪加尔/藤编单椅", "query": "rattan lounge chair", "registry_category": "chair", "size_mm": [620, 680, 780], "preserve_xy_aspect": False, "tags": ["verified", "open_source", "rattan_chair"]},
    {"key": "double_door_fridge", "label": "双开门冰箱", "query": "double door refrigerator", "registry_category": "appliance", "size_mm": [910, 700, 1850], "preserve_xy_aspect": False, "tags": ["verified", "open_source", "double_door_fridge"]},
    {"key": "washer_dryer_tower", "label": "洗烘一体塔", "query": "washing machine dryer", "registry_category": "appliance", "size_mm": [600, 650, 1700], "preserve_xy_aspect": False, "tags": ["verified", "open_source", "washer_dryer_tower"]},
    {"key": "freestanding_bathtub", "label": "独立浴缸", "query": "freestanding bathtub", "registry_category": "sanitary", "size_mm": [1650, 780, 580], "preserve_xy_aspect": False, "tags": ["verified", "open_source", "freestanding_bathtub"]},
    {"key": "minimalist_lamp", "label": "极简落地灯/吊灯", "query": "minimalist floor lamp", "registry_category": "lighting", "size_mm": [480, 480, 1550], "preserve_xy_aspect": True, "tags": ["verified", "open_source", "minimalist_lamp"]},
]


def load_seeds(manifest_path: Path | None, categories_csv: str | None) -> list[dict[str, object]]:
    """Load default or custom JSON seeds and optionally filter by category keys."""
    if manifest_path is None:
        seeds = [dict(item) for item in DEFAULT_SEEDS]
    else:
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Seed manifest not found: {manifest_path}")
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        items = raw.get("seeds") if isinstance(raw, dict) else raw
        if not isinstance(items, list) or not items:
            raise ValueError(f"Expected non-empty seed list in {manifest_path}")
        seeds = [dict(item) for item in items if isinstance(item, dict)]

    if categories_csv and categories_csv.strip():
        wanted = {tok.strip().lower() for tok in categories_csv.split(",") if tok.strip()}
        seeds = [
            s for s in seeds
            if str(s.get("key", "")).lower() in wanted or str(s.get("registry_category", "")).lower() in wanted
        ]
        if not seeds:
            raise ValueError(f"No seed categories matched '{categories_csv}'")
    return seeds


def _make_asset_id(seed_key: str, hit: dict[str, object], idx: int) -> str:
    src_short = "ph" if str(hit.get("source")) == "polyhaven" else "bk"
    ident = re.sub(r"[^a-z0-9]+", "_", str(hit.get("id") or idx).lower()).strip("_")[:12]
    return f"os_{seed_key}_{src_short}_{ident}"


def sync_assets(
    seeds: list[dict[str, object]],
    *,
    source: str = "all",
    limit_per_cat: int = 2,
    align_front: float = 180.0,
    out_dir: Path | None = None,
    library_dir: Path | None = None,
    register: bool = False,
    dry_run: bool = False,
) -> dict[str, object]:
    """Execute or dry-run open-source 3D asset retrieval, normalization, and registration."""
    if limit_per_cat < 1:
        raise ValueError(f"--limit-per-cat must be >= 1, got {limit_per_cat}")
    lib_dir = (library_dir or default_library_dir(REPO_ROOT)).resolve()
    stage_dir = (out_dir or (lib_dir / "_staging")).resolve()

    plan = [
        {
            "key": str(s["key"]),
            "label": str(s.get("label", s["key"])),
            "query": str(s["query"]),
            "registry_category": str(s.get("registry_category", s["key"])),
            "target_size_mm": list(s["size_mm"]),  # type: ignore[arg-type]
            "align_front_deg": float(s.get("align_front_deg", align_front)),
            "limit": limit_per_cat,
        }
        for s in seeds
    ]
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "source": source,
            "limit_per_cat": limit_per_cat,
            "align_front_deg": align_front,
            "will_register": register,
            "staging_dir": str(stage_dir),
            "library_dir": str(lib_dir),
            "planned_categories": len(plan),
            "planned_max_assets": len(plan) * limit_per_cat,
            "plan": plan,
        }

    synced: list[dict[str, object]] = []
    for s in seeds:
        key = str(s["key"])
        raw_sz = s["size_mm"]
        if not isinstance(raw_sz, (list, tuple)) or len(raw_sz) != 3:
            raise ValueError(f"Invalid size_mm for seed '{key}': {raw_sz}")
        size_tuple = (float(raw_sz[0]), float(raw_sz[1]), float(raw_sz[2]))
        align_deg = float(s.get("align_front_deg", align_front))
        hits = search_models(str(s["query"]), source=source, limit=limit_per_cat)
        for idx, hit in enumerate(hits[:limit_per_cat]):
            aid = _make_asset_id(key, hit, idx)
            raw_file = download_catalog_model(str(hit["ref"]), stage_dir / "_raw" / aid)
            prep_res = prep_asset(
                raw_file, aid, size_tuple, stage_dir, align_front_deg=align_deg,
                preserve_xy_aspect=bool(s.get("preserve_xy_aspect", False)),
            )
            reg_done = False
            if register:
                register_verified_asset(
                    stage_dir / aid, category=str(s.get("registry_category", key)),
                    tags=[str(t) for t in (s.get("tags") or [])],  # type: ignore[union-attr]
                    library_dir=lib_dir, notes=f"{s.get('label', key)} ({hit['ref']})",
                )
                reg_done = True
            synced.append({"asset_id": aid, "ref": hit["ref"], "normalized_glb": prep_res["normalized_glb"], "registered": reg_done})

    return {"ok": True, "dry_run": False, "source": source, "synced_count": len(synced), "synced": synced}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Batch fetch, normalize & register open-source 3D furniture.")
    ap.add_argument("--manifest", type=Path, default=None, help="Optional custom seed manifest JSON")
    ap.add_argument("--source", choices=("polyhaven", "blenderkit", "all"), default="all")
    ap.add_argument("--categories", type=str, default=None, help="Comma-separated seed keys or categories")
    ap.add_argument("--limit-per-cat", type=int, default=2)
    ap.add_argument("--align-front", type=float, default=180.0)
    ap.add_argument("--out-dir", type=Path, default=None)
    ap.add_argument("--library-dir", type=Path, default=None)
    ap.add_argument("--register", action="store_true", help="Register normalized assets into assets_library/")
    ap.add_argument("--dry-run", action="store_true", help="Print sync plan offline without network calls")
    args = ap.parse_args(argv)
    seeds = load_seeds(args.manifest, args.categories)
    result = sync_assets(
        seeds, source=args.source, limit_per_cat=args.limit_per_cat, align_front=args.align_front,
        out_dir=args.out_dir, library_dir=args.library_dir, register=args.register, dry_run=args.dry_run,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
