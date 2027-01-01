"""Unit tests for closed-loop 4-rule B-class opening veto gate."""

from __future__ import annotations

from shapely.geometry import box

from forma.dwg.veto_openings import snap_and_veto_vlm_opening


def _dummy_fan(_s, _e, offset_mm: float, width_mm: float, swing: str):
    if "left" in swing:
        return box(offset_mm, 100.0, offset_mm + width_mm, 100.0 + width_mm)
    return box(offset_mm, -100.0 - width_mm, offset_mm + width_mm, -100.0)


def test_narrow_modulus_snap_preserves_1050() -> None:
    res = snap_and_veto_vlm_opening(
        kind="door",
        raw_offset_mm=400.0,
        raw_width_mm=1040.0,
        requested_swing="in_left",
        wall_start=(0.0, 0.0),
        wall_end=(3000.0, 0.0),
        wall_thickness_mm=120.0,
        wall_bearing_class="light_partition",
        has_cad_gap_evidence=False,
        fixed_obstacles=[],
        other_wall_and_door_polys=[],
        build_swing_fan_fn=_dummy_fan,
    )
    assert res.status == "accepted"
    assert res.width_mm == 1050.0


def test_shear_and_thick_walls_are_fail_closed() -> None:
    shear = snap_and_veto_vlm_opening(
        kind="door",
        raw_offset_mm=500.0,
        raw_width_mm=900.0,
        requested_swing="in_left",
        wall_start=(0.0, 0.0),
        wall_end=(3000.0, 0.0),
        wall_thickness_mm=200.0,
        wall_bearing_class="confirmed_shear",
        has_cad_gap_evidence=False,
        fixed_obstacles=[],
        other_wall_and_door_polys=[],
        build_swing_fan_fn=_dummy_fan,
    )
    assert shear.status == "vetoed"
    assert shear.reason_code == "VETO_CONFIRMED_SHEAR_WALL"

    thick = snap_and_veto_vlm_opening(
        kind="door",
        raw_offset_mm=500.0,
        raw_width_mm=900.0,
        requested_swing="in_left",
        wall_start=(0.0, 0.0),
        wall_end=(3000.0, 0.0),
        wall_thickness_mm=200.0,
        wall_bearing_class="uncertain_thick",
        has_cad_gap_evidence=False,
        fixed_obstacles=[],
        other_wall_and_door_polys=[],
        build_swing_fan_fn=_dummy_fan,
    )
    assert thick.status == "needs_g1_confirm"
    assert thick.reason_code == "PENDING_G1_UNCERTAIN_BEARING"


def test_swing_conflict_does_not_mutate_to_sliding() -> None:
    res = snap_and_veto_vlm_opening(
        kind="door",
        raw_offset_mm=500.0,
        raw_width_mm=900.0,
        requested_swing="in_left",
        wall_start=(0.0, 0.0),
        wall_end=(3000.0, 0.0),
        wall_thickness_mm=120.0,
        wall_bearing_class="light_partition",
        has_cad_gap_evidence=True,
        fixed_obstacles=[],
        other_wall_and_door_polys=[box(0.0, 200.0, 3000.0, 900.0), box(0.0, -900.0, 3000.0, -200.0)],
        build_swing_fan_fn=_dummy_fan,
    )
    assert res.status == "needs_g1_confirm"
    assert res.swing == "in_left"
    assert res.reason_code == "CONFLICT_DOOR_SWING_G1_CHOICE"
