"""Rigid 2D translation alignment (`dx_mm, dy_mm`) registering secondary CAD sheets onto `BaseShell`."""

from __future__ import annotations

from shapely.geometry import Polygon

from forma.schema import BaseShell
from forma.spatial.geom import wall_polygon


def _extract_base_anchors(base: BaseShell) -> tuple[list[tuple[float, float, float, float]], list[float], list[float]]:
    """Extract structural column boxes and long axis-aligned wall coordinates from `BaseShell`."""
    cols: list[tuple[float, float, float, float]] = []
    for obs in base.fixed_obstacles:
        if obs.kind in {"column", "shaft"} and obs.width_mm >= 250.0 and obs.depth_mm >= 250.0:
            cols.append((obs.center[0], obs.center[1], obs.width_mm, obs.depth_mm))

    xs: list[float] = []
    ys: list[float] = []
    for w in base.walls:
        if not w.load_bearing and w.thickness_mm < 180.0:
            continue
        b = wall_polygon(w).bounds
        if (b[2] - b[0]) >= 1800.0 and (b[3] - b[1]) <= 450.0:
            ys.extend([b[1], b[3]])
        elif (b[3] - b[1]) >= 1800.0 and (b[2] - b[0]) <= 450.0:
            xs.extend([b[0], b[2]])
    if not xs or not ys:
        ob = Polygon(base.outer_boundary).bounds
        xs.extend([ob[0], ob[2]])
        ys.extend([ob[1], ob[3]])
    return cols, xs, ys


def _vote_1d_shift(src_vals: list[float], dst_vals: list[float], max_shift: float = 8000.0, bin_mm: float = 20.0) -> float | None:
    if not src_vals or not dst_vals:
        return None
    bins: dict[int, list[float]] = {}
    for s in src_vals:
        for d in dst_vals:
            diff = d - s
            if abs(diff) <= max_shift:
                k = int(round(diff / bin_mm))
                for nk in (k - 1, k, k + 1):
                    bins.setdefault(nk, []).append(diff)
    if not bins:
        return None
    best_diffs = max(bins.values(), key=len)
    if len(best_diffs) < 2:
        return None
    best_diffs.sort()
    return round(best_diffs[len(best_diffs) // 2], 2)


def compute_sheet_to_base_shift(geom: dict[str, object], base: BaseShell) -> tuple[float, float]:
    """Return `(dx_mm, dy_mm)` to add to normalized sheet geometry so it aligns 1:1 with `base`."""
    cols, base_xs, base_ys = _extract_base_anchors(base)

    # 1. Primary registration: structural column HATCH blocks (300..1200mm square-ish hatches)
    cad_cols: list[tuple[float, float, float, float]] = []
    for _, loops in geom.get("hatches", []):  # type: ignore[union-attr]
        for pts in loops:
            if len(pts) < 3:
                continue
            xs_p, ys_p = [float(p[0]) for p in pts], [float(p[1]) for p in pts]
            w, h = max(xs_p) - min(xs_p), max(ys_p) - min(ys_p)
            if 240.0 <= w <= 1300.0 and 240.0 <= h <= 1300.0:
                cad_cols.append(((min(xs_p) + max(xs_p)) / 2.0, (min(ys_p) + max(ys_p)) / 2.0, w, h))

    if len(cols) >= 3 and len(cad_cols) >= 3:
        pair_bins: dict[tuple[int, int], list[tuple[float, float]]] = {}
        for cx, cy, cw, ch in cad_cols:
            for bx, by, bw, bh in cols:
                if abs(cw - bw) > 160.0 or abs(ch - bh) > 160.0:
                    continue
                dx, dy = bx - cx, by - cy
                if abs(dx) <= 8000.0 and abs(dy) <= 8000.0:
                    kx, ky = int(round(dx / 25.0)), int(round(dy / 25.0))
                    pair_bins.setdefault((kx, ky), []).append((dx, dy))
        if pair_bins:
            best = max(pair_bins.values(), key=len)
            if len(best) >= 3:
                dxs = sorted(p[0] for p in best)
                dys = sorted(p[1] for p in best)
                return (round(dxs[len(dxs) // 2], 2), round(dys[len(dys) // 2], 2))

    # 2. Fallback registration: long axis-aligned structural wall lines
    cad_xs: list[float] = []
    cad_ys: list[float] = []
    for lay, _, _, pts, _ in geom.get("strokes", []):  # type: ignore[union-attr]
        lay_u = str(lay).upper()
        if any(k in lay_u for k in ("DIM", "标注", "FURN", "家具")):
            continue
        for i in range(len(pts) - 1):
            x0, y0 = float(pts[i][0]), float(pts[i][1])
            x1, y1 = float(pts[i + 1][0]), float(pts[i + 1][1])
            if abs(y1 - y0) <= 5.0 and abs(x1 - x0) >= 1800.0:
                cad_ys.append((y0 + y1) / 2.0)
            elif abs(x1 - x0) <= 5.0 and abs(y1 - y0) >= 1800.0:
                cad_xs.append((x0 + x1) / 2.0)

    dx_v = _vote_1d_shift(cad_xs, base_xs) or 0.0
    dy_v = _vote_1d_shift(cad_ys, base_ys) or 0.0
    return (dx_v, dy_v)
