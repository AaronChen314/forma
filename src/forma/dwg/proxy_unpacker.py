"""Zero-double-transform CAD proxy/block unpacker, 4-unit inference, and PII scrubber."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from statistics import median

import ezdxf
from ezdxf import path as ez_path
from ezdxf.entities import DXFEntity
from ezdxf.math import InsertTransformationError, Vec3

ezdxf.options.load_proxy_graphics = True

CONTAINERS = {"INSERT", "ACAD_PROXY_ENTITY", "DIMENSION", "LEADER"}
MAX_DEPTH = 8
MAX_MINSERT_CELLS = 500
MAX_VIRTUAL_BUDGET = 250_000
_CURVE_FALLBACK_TYPES = {"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"}

_PII_MOBILE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_PII_LANDLINE_RE = re.compile(r"(?<!\d)0\d{2,3}[-\s]?\d{7,8}(?!\d)")
_PII_IDCARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_PII_LABEL_RE = re.compile(r"((?:业主|客户|联系人|姓名|地址|项目名称|电话|手机)\s*[:：]\s*)[^\n,;，；]{1,64}")


@dataclass
class UnpackContext:
    """Mutable safety counters accumulated during raw-unit CAD unfolding."""

    doc: ezdxf.document.Drawing
    budget: int = MAX_VIRTUAL_BUDGET
    proxy_count: int = 0
    mirrored_fixed: int = 0
    clipped_bombs: int = 0
    unresolved_xrefs: int = 0
    fallback_errors: int = 0


def scrub_pii_text(text: str) -> str:
    """Erase owner phone/ID and colon-prefixed PII labels without touching room names or dimensions."""
    if not text:
        return text
    out = _PII_LABEL_RE.sub(r"\1[REDACTED]", text)
    out = _PII_IDCARD_RE.sub("[REDACTED_ID]", out)
    out = _PII_MOBILE_RE.sub("[REDACTED_PHONE]", out)
    out = _PII_LANDLINE_RE.sub("[REDACTED_TEL]", out)
    return out


def normalize_wcs_arc_or_circle(arc_ent: DXFEntity, ctx: UnpackContext) -> tuple[str, dict[str, object]] | None:
    """Project an already-virtualized ARC/CIRCLE from its own OCS to 2D WCS without M^2 double transform."""
    r = float(arc_ent.dxf.radius)
    if not (math.isfinite(r) and r > 1e-6):
        return None
    ocs = arc_ent.ocs()
    c_wcs = ocs.to_wcs(Vec3(arc_ent.dxf.center))
    if arc_ent.dxftype() == "CIRCLE":
        return ("circle", {"center_raw": (c_wcs.x, c_wcs.y), "radius_raw": r})

    a0, a1 = float(arc_ent.dxf.start_angle), float(arc_ent.dxf.end_angle)
    if abs(a1 - a0) >= 359.99:
        return ("circle", {"center_raw": (c_wcs.x, c_wcs.y), "radius_raw": r})

    sweep = (a1 - a0) % 360.0
    if sweep <= 0.1:
        return None
    amid = a0 + sweep * 0.5

    def _pt(deg: float) -> Vec3:
        rad = math.radians(deg)
        return ocs.to_wcs(Vec3(arc_ent.dxf.center.x + r * math.cos(rad), arc_ent.dxf.center.y + r * math.sin(rad), 0.0))

    p0, pm, p1 = _pt(a0), _pt(amid), _pt(a1)
    ang0 = math.degrees(math.atan2(p0.y - c_wcs.y, p0.x - c_wcs.x)) % 360.0
    angm = math.degrees(math.atan2(pm.y - c_wcs.y, pm.x - c_wcs.x)) % 360.0
    ang1 = math.degrees(math.atan2(p1.y - c_wcs.y, p1.x - c_wcs.x)) % 360.0

    if ((angm - ang0) % 360.0) > ((ang1 - ang0) % 360.0) + 1e-3:
        ang0, ang1 = ang1, ang0
        ctx.mirrored_fixed += 1

    return (
        "arc",
        {
            "center_raw": (c_wcs.x, c_wcs.y),
            "radius_raw": r,
            "start_angle": round(ang0, 2) % 360.0,
            "end_angle": round(ang1, 2) % 360.0,
            "sweep_deg": round((ang1 - ang0) % 360.0, 2),
        },
    )


def lwpolyline_wcs_points(ent: DXFEntity, ctx: UnpackContext | None = None) -> tuple[list[tuple[float, float, float]], bool]:
    """Return `(x, y, bulge)` WCS points for LWPOLYLINE, flipping bulge on mirrored OCS (`uz < -0.5`)."""
    ocs = ent.ocs()
    mirrored = ocs.uz.z < -0.5
    elev = float(getattr(ent.dxf, "elevation", 0.0) or 0.0)
    raw_pts = list(ent.get_points("xyseb"))
    out: list[tuple[float, float, float]] = []
    for x, y, _sw, _ew, bulge in raw_pts:
        pw = ocs.to_wcs(Vec3(float(x), float(y), elev))
        b = -float(bulge) if mirrored else float(bulge)
        out.append((pw.x, pw.y, b))
    if mirrored and ctx is not None:
        ctx.mirrored_fixed += 1
    return out, mirrored


def unpack_entities_raw(
    entities: list[DXFEntity],
    ctx: UnpackContext,
    *,
    depth: int = 0,
    ancestors_upper: frozenset[str] = frozenset(),
) -> list[DXFEntity]:
    """Flatten nested blocks & Group 310 proxies into raw-unit primitives before unit scaling."""
    out: list[DXFEntity] = []
    for ent in entities:
        if ctx.budget <= 0:
            ctx.clipped_bombs += 1
            break
        if int(getattr(ent.dxf, "invisible", 0) or 0) != 0:
            continue
        dt = ent.dxftype()
        if dt not in CONTAINERS:
            ctx.budget -= 1  # HATCH counts as 1 entity; boundary loops extracted downstream
            out.append(ent)
            continue

        if depth >= MAX_DEPTH:
            ctx.clipped_bombs += 1
            continue

        next_anc = ancestors_upper
        if dt == "INSERT":
            rows = max(1, int(getattr(ent.dxf, "row_count", 1) or 1))
            cols = max(1, int(getattr(ent.dxf, "column_count", getattr(ent.dxf, "col_count", 1)) or 1))
            if rows * cols > MAX_MINSERT_CELLS:
                ctx.clipped_bombs += 1
                continue
            raw_bname = str(getattr(ent.dxf, "name", "")).strip()
            bkey = raw_bname.upper()
            if bkey in ancestors_upper:
                ctx.clipped_bombs += 1
                continue
            blk = ctx.doc.blocks.get(raw_bname)
            if blk is None or getattr(blk, "is_xref", False):
                ctx.unresolved_xrefs += 1
                continue
            next_anc = ancestors_upper | {bkey}
        elif dt == "ACAD_PROXY_ENTITY":
            ctx.proxy_count += 1

        try:
            children = list(ent.virtual_entities())
            out.extend(unpack_entities_raw(children, ctx, depth=depth + 1, ancestors_upper=next_anc))
        except InsertTransformationError:
            if dt == "INSERT" and (blk := ctx.doc.blocks.get(str(ent.dxf.name))) is not None:
                mat = ent.matrix44()
                for raw_child in blk:
                    if raw_child.dxftype() not in _CURVE_FALLBACK_TYPES:
                        continue
                    try:
                        p_wcs = ez_path.make_path(raw_child).transform(mat)
                        out.extend(ez_path.to_lwpolylines([p_wcs], distance=0.2))
                    except (ezdxf.DXFError, ValueError, TypeError):
                        ctx.fallback_errors += 1
        except (ezdxf.DXFError, ValueError, TypeError):
            ctx.fallback_errors += 1
    return out


def infer_unit_scale_to_mm(
    *,
    insunits: int = 0,
    dim_ratios: list[float] | None = None,
    dim_geom_spans: list[float] | None = None,
    door_arc_radii: list[float] | None = None,
    wall_spacings: list[float] | None = None,
    has_cm_text: bool = False,
    has_inch_text: bool = False,
) -> tuple[str, float, bool]:
    """Infer `(unit_name, scale_to_mm, scale_inferred)` across mm/cm/m/inch using P1/P2/P3 signals."""
    # P1: DIMENSION text / geometry ratio (>= 3 valid samples)
    if dim_ratios and len(dim_ratios) >= 3:
        rho = median(dim_ratios)
        med_span = median(dim_geom_spans) if dim_geom_spans else 0.0
        if 980.0 <= rho <= 1020.0:
            return ("m", 1000.0, True)
        if 9.8 <= rho <= 10.2:
            return ("cm", 10.0, True)
        if 0.98 <= rho <= 1.02:
            if med_span >= 300.0:
                return ("mm", 1.0, False)
            if 30.0 <= med_span <= 290.0 or has_cm_text:
                return ("cm", 10.0, True)
            if 0.3 <= med_span <= 25.0:
                return ("m", 1000.0, True)

    # P2: 90-deg door arc radius and parallel wall spacing bimodal clusters
    if door_arc_radii:
        r_med = median(door_arc_radii)
        d_med = median(wall_spacings) if wall_spacings else None
        if 600.0 <= r_med <= 1150.0 and (d_med is None or 100.0 <= d_med <= 320.0):
            return ("mm", 1.0, False)
        if 60.0 <= r_med <= 115.0 and (d_med is None or 10.0 <= d_med <= 32.0):
            return ("cm", 10.0, True)
        if 0.60 <= r_med <= 1.15 and (d_med is None or 0.10 <= d_med <= 0.32):
            return ("m", 1000.0, True)
        if 24.0 <= r_med <= 45.0 and (insunits in {1, 2} or has_inch_text):
            return ("inch", 25.4, True)

    # P3: $INSUNITS fallback
    unit_map = {1: ("inch", 25.4, True), 2: ("inch", 25.4, True), 4: ("mm", 1.0, False), 5: ("cm", 10.0, True), 6: ("m", 1000.0, True)}
    if insunits in unit_map:
        return unit_map[insunits]
    return ("mm", 1.0, True)
