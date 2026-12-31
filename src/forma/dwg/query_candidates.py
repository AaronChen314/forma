"""Spatial/layer/type/text local filter over normalized DWG `candidates.json`."""

from __future__ import annotations

import json
import math
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon, box

ENTITY_TYPES = ("lines", "polylines", "arcs", "circles", "inserts", "hatches", "texts")
_PRIORITY_ORDER = ("texts", "inserts", "polylines", "arcs", "circles", "hatches", "lines")
_TYPE_ALIASES = {t: t for t in ENTITY_TYPES} | {t[:-1]: t for t in ENTITY_TYPES}


def parse_bbox_mm(raw: str) -> tuple[float, float, float, float]:
    """Parse `'x0,y0,x1,y1'` in mm and validate `x1 > x0` and `y1 > y0`."""
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        raise ValueError(f"Expected bbox 'x0,y0,x1,y1' with 4 numbers, got '{raw}'")
    try:
        x0, y0, x1, y1 = (float(p) for p in parts)
    except ValueError as exc:
        raise ValueError(f"Non-numeric coordinate in bbox '{raw}'") from exc
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)) or x1 <= x0 or y1 <= y0:
        raise ValueError(f"Invalid bbox '{raw}': require finite coords with x1 > x0 and y1 > y0")
    return (x0, y0, x1, y1)


def _normalize_types(types: list[str] | None) -> list[str]:
    if not types:
        return list(ENTITY_TYPES)
    resolved: list[str] = []
    for tok in (s.strip().lower() for raw in types for s in raw.split(",") if s.strip()):
        canon = _TYPE_ALIASES.get(tok)
        if canon is None:
            raise ValueError(f"Unsupported candidate entity type '{tok}'; valid={list(ENTITY_TYPES)}")
        if canon not in resolved:
            resolved.append(canon)
    return resolved or list(ENTITY_TYPES)


def _entity_hits_bbox(etype: str, item: dict[str, object], bbox: tuple[float, float, float, float], qbox: Polygon) -> bool:
    bx0, by0, bx1, by1 = bbox
    if etype == "lines":
        s, e = item["start"], item["end"]  # type: ignore[index]
        return bool((Point(s) if s == e else LineString([s, e])).intersects(qbox))  # type: ignore[arg-type]
    if etype == "polylines":
        pts = item["points"]  # type: ignore[index]
        if bool(item.get("closed")) and len(pts) >= 3:  # type: ignore[arg-type]
            return bool(Polygon(pts).intersects(qbox))  # type: ignore[arg-type]
        return len(pts) >= 2 and bool(LineString(pts).intersects(qbox))  # type: ignore[arg-type]
    if etype == "arcs":
        cx, cy = item["center"]  # type: ignore[misc]
        r, a0, a1 = float(item["radius_mm"]), float(item["start_angle"]), float(item["end_angle"])  # type: ignore[arg-type]
        span = (a1 - a0) % 360.0 or 360.0
        pts = [(cx + r * math.cos(math.radians(a0 + span * i / 16.0)), cy + r * math.sin(math.radians(a0 + span * i / 16.0))) for i in range(17)]
        return bool(LineString(pts).intersects(qbox))
    if etype == "circles":
        cx, cy = item["center"]  # type: ignore[misc]
        r = float(item["diameter_mm"]) / 2.0  # type: ignore[arg-type]
        dx, dy = max(bx0 - float(cx), 0.0, float(cx) - bx1), max(by0 - float(cy), 0.0, float(cy) - by1)
        return (dx * dx + dy * dy) <= (r * r)
    if etype in {"inserts", "hatches"} and isinstance(eb := item.get("bbox_mm"), list) and len(eb) == 4:
        return not (float(eb[2]) < bx0 or float(eb[0]) > bx1 or float(eb[3]) < by0 or float(eb[1]) > by1)
    if isinstance(pos := item.get("pos"), list) and len(pos) >= 2:
        return bx0 <= float(pos[0]) <= bx1 and by0 <= float(pos[1]) <= by1
    return False


def _entity_hits_text(etype: str, item: dict[str, object], needle: str) -> bool:
    if etype == "texts":
        return needle in str(item.get("text", "")).lower()
    if etype == "inserts":
        if needle in str(item.get("block_name", "")).lower():
            return True
        attribs = item.get("attribs")
        return isinstance(attribs, list) and any(
            needle in str(a.get("text", "")).lower() or needle in str(a.get("tag", "")).lower()
            for a in attribs if isinstance(a, dict)
        )
    return False


def query_candidates(
    candidates_path: Path,
    *,
    bbox: tuple[float, float, float, float] | None = None,
    layers: list[str] | None = None,
    types: list[str] | None = None,
    text_contains: str | None = None,
    limit: int = 150,
) -> dict[str, object]:
    """Filter normalized CAD entities in `candidates.json` by bbox, layers, types, and text."""
    if not candidates_path.exists():
        raise FileNotFoundError(f"Candidates JSON not found: {candidates_path}")
    if limit <= 0:
        raise ValueError(f"Query limit must be > 0, got {limit}")
    if bbox is not None and (len(bbox) != 4 or not all(math.isfinite(v) for v in bbox) or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]):
        raise ValueError(f"Invalid bbox {bbox}: require finite (x0, y0, x1, y1) with x1 > x0 and y1 > y0")
    try:
        data = json.loads(candidates_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {candidates_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {candidates_path}")

    active_types = _normalize_types(types)
    layer_set = {s.strip().lower() for raw in layers for s in raw.split(",") if s.strip()} if layers else None
    needle = text_contains.strip().lower() if text_contains and text_contains.strip() else None
    qbox = box(*bbox) if bbox is not None else None

    matched: dict[str, list[dict[str, object]]] = {}
    for etype in active_types:
        pool = data.get(etype, [])
        matched[etype] = [
            it for it in (pool if isinstance(pool, list) else [])
            if isinstance(it, dict)
            and (layer_set is None or str(it.get("layer", "")).lower() in layer_set)
            and (needle is None or _entity_hits_text(etype, it, needle))
            and (bbox is None or qbox is None or _entity_hits_bbox(etype, it, bbox, qbox))
        ]

    total_matched = sum(len(v) for v in matched.values())
    rem = limit
    results: dict[str, list[dict[str, object]]] = {etype: [] for etype in active_types}
    for etype in [t for t in _PRIORITY_ORDER if t in matched]:
        results[etype] = matched[etype][:rem]
        rem -= len(results[etype])

    return {
        "ok": True, "sheet_id": data.get("sheet_id"), "total_matched": total_matched,
        "returned_count": limit - rem, "truncated": total_matched > limit,
        "matched_counts": {k: len(v) for k, v in matched.items()}, "results": results,
    }
