"""Closed-loop 4-rule geometric veto gate for B-class VLM opening proposals (fail-closed on thick walls)."""

from __future__ import annotations

from dataclasses import dataclass

from shapely.geometry import LineString, Polygon

STD_MODULI_MM = (
    650.0, 700.0, 750.0, 800.0, 850.0, 900.0, 950.0, 1000.0, 1050.0, 1100.0, 1150.0,
    1200.0, 1500.0, 1600.0, 1800.0, 2100.0, 2400.0, 2700.0, 3000.0,
)
MIN_JAMB_MM = 100.0
SLIDE_STEPS_MM = (0.0, 25.0, -25.0, 50.0, -50.0, 75.0, -75.0, 100.0, -100.0, 125.0, -125.0, 150.0, -150.0)


@dataclass(frozen=True)
class OpeningVetoResult:
    """Result of deterministic 4-rule opening proposal check."""

    status: str  # "accepted" | "needs_g1_confirm" | "vetoed"
    offset_mm: float
    width_mm: float
    swing: str
    reason_code: str | None = None


def snap_and_veto_vlm_opening(
    *,
    kind: str,
    raw_offset_mm: float,
    raw_width_mm: float,
    requested_swing: str,
    wall_start: tuple[float, float],
    wall_end: tuple[float, float],
    wall_thickness_mm: float,
    wall_bearing_class: str,  # "confirmed_shear" | "uncertain_thick" | "light_partition"
    has_cad_gap_evidence: bool,
    fixed_obstacles: list[Polygon],
    other_wall_and_door_polys: list[Polygon],
    build_swing_fan_fn,
) -> OpeningVetoResult:
    """Validate and snap a B-class VLM opening proposal without fail-open or silent door-kind mutation."""
    wall_line = LineString([wall_start, wall_end])
    wall_len = float(wall_line.length)

    # Rule 1: ±35mm narrow modulus snap preserving 1050/1150mm non-standard doors
    nearest = min(STD_MODULI_MM, key=lambda m: abs(raw_width_mm - m))
    width_mm = nearest if abs(raw_width_mm - nearest) <= 35.0 else round(raw_width_mm / 10.0) * 10.0
    if not (500.0 <= width_mm <= wall_len - 2.0 * MIN_JAMB_MM):
        return OpeningVetoResult("vetoed", raw_offset_mm, width_mm, requested_swing, "VETO_JAMB_INSUFFICIENT")

    # Rule 2: 3-state load-bearing safety gate (fail-closed on thick walls >= 180mm)
    eff_bearing = wall_bearing_class
    if eff_bearing == "light_partition" and wall_thickness_mm >= 180.0 and not has_cad_gap_evidence:
        eff_bearing = "uncertain_thick"
    if eff_bearing == "confirmed_shear" and not has_cad_gap_evidence:
        return OpeningVetoResult("vetoed", raw_offset_mm, width_mm, requested_swing, "VETO_CONFIRMED_SHEAR_WALL")

    base_u = round(raw_offset_mm / 10.0) * 10.0
    if 90.0 <= base_u <= 135.0:
        base_u = 100.0
    elif 175.0 <= base_u <= 225.0:
        base_u = 200.0

    # Rules 3 & 4: Closed-loop ±150mm slide re-verifying jamb, obstacle, and swing clearance together
    mirror_swing = (
        requested_swing.replace("left", "TMP").replace("right", "left").replace("TMP", "right")
        if ("left" in requested_swing or "right" in requested_swing)
        else requested_swing
    )
    first_geom_valid_u: float | None = None

    for du in SLIDE_STEPS_MM:
        cand_u = base_u + du
        if cand_u < MIN_JAMB_MM or (cand_u + width_mm) > (wall_len - MIN_JAMB_MM):
            continue
        seg = LineString([wall_line.interpolate(cand_u), wall_line.interpolate(cand_u + width_mm)])
        hole_poly = seg.buffer(wall_thickness_mm * 0.5 + 15.0, cap_style="flat")
        if any(hole_poly.intersection(obs).area > 1.0 for obs in fixed_obstacles):
            continue

        if first_geom_valid_u is None:
            first_geom_valid_u = cand_u

        if kind != "door":
            status = "needs_g1_confirm" if (eff_bearing == "uncertain_thick" and not has_cad_gap_evidence) else "accepted"
            code = "PENDING_G1_UNCERTAIN_BEARING" if status == "needs_g1_confirm" else None
            return OpeningVetoResult(status, cand_u, width_mm, requested_swing, code)

        for sw in (requested_swing, mirror_swing):
            fan_poly = build_swing_fan_fn(wall_start, wall_end, cand_u, width_mm, sw)
            if not any(
                fan_poly.intersection(other).area > fan_poly.area * 0.05
                for other in [*fixed_obstacles, *other_wall_and_door_polys]
            ):
                status = "needs_g1_confirm" if (eff_bearing == "uncertain_thick" and not has_cad_gap_evidence) else "accepted"
                code = "PENDING_G1_UNCERTAIN_BEARING" if status == "needs_g1_confirm" else None
                return OpeningVetoResult(status, cand_u, width_mm, sw, code)

    # Swing conflicted on both sides: never silently convert to sliding_door!
    if first_geom_valid_u is not None:
        return OpeningVetoResult("needs_g1_confirm", first_geom_valid_u, width_mm, requested_swing, "CONFLICT_DOOR_SWING_G1_CHOICE")

    return OpeningVetoResult("vetoed", base_u, width_mm, requested_swing, "VETO_OBSTACLE_OR_JAMB_COLLISION")
