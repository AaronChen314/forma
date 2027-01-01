"""Unit tests for Group-310 proxy unpacker, mirror/OCS fixes, 4-unit inference, and PII scrubbing."""

from __future__ import annotations

import ezdxf

from forma.dwg.proxy_unpacker import (
    UnpackContext,
    infer_unit_scale_to_mm,
    lwpolyline_wcs_points,
    normalize_wcs_arc_or_circle,
    scrub_pii_text,
    unpack_entities_raw,
)


def test_pii_scrubbing_preserves_room_names_and_dims() -> None:
    assert scrub_pii_text("主卧室 3600x4200") == "主卧室 3600x4200"
    assert scrub_pii_text("次卧 12㎡") == "次卧 12㎡"
    scrubbed = scrub_pii_text("业主: 张三 手机: 13812345678 身份证 310101199001011234")
    assert "张三" not in scrubbed
    assert "13812345678" not in scrubbed
    assert "310101199001011234" not in scrubbed


def test_full_360_arc_becomes_circle() -> None:
    doc = ezdxf.new("R2013")
    msp = doc.modelspace()
    arc = msp.add_arc(center=(100.0, 200.0), radius=250.0, start_angle=0.0, end_angle=360.0)
    ctx = UnpackContext(doc=doc)
    res = normalize_wcs_arc_or_circle(arc, ctx)
    assert res is not None and res[0] == "circle"
    assert res[1]["radius_raw"] == 250.0


def test_lwpolyline_mirror_ocs_negates_bulge() -> None:
    doc = ezdxf.new("R2013")
    msp = doc.modelspace()
    poly = msp.add_lwpolyline([(0, 0, 0, 0, 0.5), (100, 0, 0, 0, 0.0)], format="xyseb", dxfattribs={"extrusion": (0, 0, -1)})
    ctx = UnpackContext(doc=doc)
    pts, mirrored = lwpolyline_wcs_points(poly, ctx)
    assert mirrored is True
    assert ctx.mirrored_fixed == 1
    assert pts[0][2] == -0.5


def test_unpack_blocks_cycle_case_insensitive_and_minsert_bomb() -> None:
    doc = ezdxf.new("R2013")
    blk_a = doc.blocks.new("DoorBlk")
    blk_a.add_line((0, 0), (100, 0))
    blk_a.add_blockref("DOORBLK", (0, 0))  # Self-cycle with different case

    msp = doc.modelspace()
    msp.add_blockref("DoorBlk", (0, 0))
    # MINSERT bomb 30 x 30 = 900 > 500
    msp.add_blockref("DoorBlk", (500, 0), dxfattribs={"row_count": 30, "column_count": 30})
    ctx = UnpackContext(doc=doc)
    out = unpack_entities_raw(list(msp), ctx)
    assert len(out) == 1
    assert out[0].dxftype() == "LINE"
    assert ctx.clipped_bombs >= 2


def test_infer_unit_scale_four_units() -> None:
    assert infer_unit_scale_to_mm(dim_ratios=[1.0, 1.0, 1.0], dim_geom_spans=[3000.0, 2400.0, 900.0]) == ("mm", 1.0, False)
    assert infer_unit_scale_to_mm(dim_ratios=[10.0, 10.0, 10.0], dim_geom_spans=[300.0, 240.0, 90.0]) == ("cm", 10.0, True)
    assert infer_unit_scale_to_mm(dim_ratios=[1000.0, 1000.0, 1000.0], dim_geom_spans=[3.0, 2.4, 0.9]) == ("m", 1000.0, True)
    assert infer_unit_scale_to_mm(door_arc_radii=[36.0, 32.0], insunits=1) == ("inch", 25.4, True)
