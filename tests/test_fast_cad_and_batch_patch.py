"""Tests for DWG MD5 transcode cache, candidates summary/query, room-view all, and batch-patch."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import ezdxf
import pytest

import forma.dwg.converter as conv_mod
import forma.spatial.room_slice as rs_mod
from forma.dwg.converter import ensure_dxf
from forma.dwg.parser import parse_dwg_sheet
from forma.dwg.query_candidates import parse_bbox_mm, query_candidates
from forma.spatial.batch_patch import batch_patch_items
from forma.spatial.room_slice import inspect_room_slice


def _write_sample_dxf(path: Path) -> Path:
    doc = ezdxf.new("R2018")
    doc.units = ezdxf.units.MM
    for lname, col in [("A-WALL", 7), ("G-FURN", 4), ("A-DOOR", 6), ("A-TEXT", 2), ("A-HATCH", 8)]:
        doc.layers.add(lname, color=col)

    for bname, w, d in [("DYN_CHAIR", 550.0, 520.0), ("DYN_BED", 1800.0, 2000.0)]:
        blk = doc.blocks.new(bname)
        blk.add_lwpolyline([(0, 0), (w, 0), (w, d), (0, d)], close=True)

    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (9000, 0), (9000, 6000), (0, 6000)], close=True, dxfattribs={"layer": "A-WALL"})
    msp.add_line((4500, 0), (4500, 6000), dxfattribs={"layer": "A-WALL"})
    msp.add_lwpolyline([(300, 5200), (2700, 5200), (2700, 5800), (300, 5800)], close=True, dxfattribs={"layer": "G-FURN"})
    msp.add_arc((4500, 1200), radius=900.0, start_angle=0.0, end_angle=90.0, dxfattribs={"layer": "A-DOOR"})
    msp.add_circle((2200, 2500), radius=500.0, dxfattribs={"layer": "G-FURN"})

    hatch = msp.add_hatch(color=8, dxfattribs={"layer": "A-HATCH"})
    hatch.paths.add_polyline_path([(0, 0), (240, 0), (240, 6000), (0, 6000)], is_closed=True)

    for idx in range(5):
        msp.add_blockref("DYN_CHAIR", (800 + idx * 600, 1500), dxfattribs={"layer": "G-FURN"})
    for idx in range(3):
        br = msp.add_blockref("DYN_BED", (5200, 600 + idx * 1800), dxfattribs={"layer": "G-FURN"})
        if idx == 0:
            att = br.add_attrib("MODEL_TAG", "KingSuiteBed", (5200, 600))
            att.dxf.height = 100

    msp.add_text("客厅", height=220, dxfattribs={"layer": "A-TEXT", "insert": (1800, 3000)})
    msp.add_text("主卧 18.5㎡", height=220, dxfattribs={"layer": "A-TEXT", "insert": (6500, 3000)})
    msp.add_text("3500", height=150, dxfattribs={"layer": "A-TEXT", "insert": (1500, 200)})
    msp.add_text("2400mm", height=150, dxfattribs={"layer": "A-TEXT", "insert": (2500, 200)})
    msp.add_text("600*600", height=150, dxfattribs={"layer": "A-TEXT", "insert": (3500, 200)})
    msp.add_text("这是一段超过二十四个字符长度的冗长施工说明备注文本不应进入房间摘要", height=120, dxfattribs={"layer": "A-TEXT", "insert": (500, 500)})

    doc.saveas(str(path))
    return path


def _make_two_room_project(tmp_path: Path) -> Path:
    base_dir = tmp_path / "base"
    var_dir = tmp_path / "variants" / "v1"
    base_dir.mkdir(parents=True)
    var_dir.mkdir(parents=True)

    base_shell = {
        "schema_version": "1.0",
        "unit": "mm",
        "project_name": "batch_demo",
        "ceiling_height_mm": 2800.0,
        "outer_boundary": [[0, 0], [9000, 0], [9000, 5000], [0, 5000]],
        "walls": [
            {"id": "w_s", "start": [0, 0], "end": [9000, 0], "thickness_mm": 200, "load_bearing": True, "room_ids": ["r_liv", "r_bed"]},
            {"id": "w_e", "start": [9000, 0], "end": [9000, 5000], "thickness_mm": 200, "load_bearing": True, "room_ids": ["r_bed"]},
            {"id": "w_n", "start": [9000, 5000], "end": [0, 5000], "thickness_mm": 200, "load_bearing": True, "room_ids": ["r_liv", "r_bed"]},
            {"id": "w_w", "start": [0, 5000], "end": [0, 0], "thickness_mm": 200, "load_bearing": True, "room_ids": ["r_liv"]},
            {"id": "w_mid", "start": [5000, 0], "end": [5000, 5000], "thickness_mm": 120, "load_bearing": False, "room_ids": ["r_liv", "r_bed"]},
        ],
        "openings": [
            {"id": "d_bed", "kind": "door", "wall_id": "w_mid", "offset_mm": 500, "width_mm": 900, "height_mm": 2150, "swing": "in_left"},
        ],
        "fixed_obstacles": [],
        "rooms": [
            {"id": "r_liv", "name": "客厅", "polygon": [[100, 100], [4940, 100], [4940, 4900], [100, 4900]]},
            {"id": "r_bed", "name": "主卧", "polygon": [[5060, 100], [8900, 100], [8900, 4900], [5060, 4900]]},
        ],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base_shell), encoding="utf-8")

    state = {
        "schema_version": "1.0",
        "variant_id": "v1",
        "base_shell_path": "../../base/base_shell.json",
        "items": [
            {
                "id": "sofa_01",
                "name": "三人沙发",
                "category": "sofa",
                "room_id": "r_liv",
                "size_mm": [2400, 950, 820],
                "placement": {"mode": "against_wall", "wall_id": "w_w", "align": "center"},
            },
            {
                "id": "old_chair",
                "name": "待删单椅",
                "category": "chair",
                "room_id": "r_liv",
                "size_mm": [750, 750, 780],
                "placement": {"mode": "center"},
            },
            {
                "id": "bed_01",
                "name": "双人床",
                "category": "bed",
                "room_id": "r_bed",
                "size_mm": [1800, 2000, 1050],
                "placement": {"mode": "against_wall", "wall_id": "w_e", "align": "center"},
            },
        ],
    }
    state_path = var_dir / "state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    return state_path


def test_ensure_dxf_persistent_md5_cache_and_readonly_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(FileNotFoundError):
        ensure_dxf(tmp_path / "missing.dwg", tmp_path / "w")
    bad_ext = tmp_path / "plan.pdf"
    bad_ext.write_bytes(b"%PDF-1.4")
    with pytest.raises(ValueError, match="Unsupported CAD extension"):
        ensure_dxf(bad_ext, tmp_path / "w")

    inp_dir = tmp_path / "inputs"
    inp_dir.mkdir()
    dwg_path = inp_dir / "raw_plan.dwg"
    dwg_path.write_bytes(b"AC1032_FAKE_DWG_PAYLOAD_V1")

    oda_calls: list[list[str]] = []

    def _fake_oda_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        oda_calls.append(list(cmd))
        stage_dir = Path(cmd[2])
        stem = Path(cmd[7]).stem
        (stage_dir / f"{stem}.dxf").write_text("0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(conv_mod, "find_oda_converter", lambda: "/mock/ODAFileConverter")
    monkeypatch.setattr(conv_mod.subprocess, "run", _fake_oda_run)

    dxf1, used1, warn1 = ensure_dxf(dwg_path, tmp_path / "inspect_work", tmp_path / "logs")
    assert used1 == "oda" and warn1 is None
    assert len(oda_calls) == 1
    assert dxf1.parent == inp_dir.resolve() / "_cache"
    assert dxf1.name.endswith(".oda.dxf")

    # Subsequent calls across different work_dirs (parse / overlay) MUST hit cache without subprocess
    dxf2, used2, _ = ensure_dxf(dwg_path, tmp_path / "parse_work")
    dxf3, used3, _ = ensure_dxf(dwg_path, tmp_path / "overlay_work")
    assert dxf2 == dxf1 and dxf3 == dxf1
    assert used2 == "oda" and used3 == "oda"
    assert len(oda_calls) == 1

    # Corrupt empty (0-byte) cache file must trigger re-conversion
    dxf1.write_bytes(b"")
    dxf_rebuilt, _, _ = ensure_dxf(dwg_path, tmp_path / "rebuild_work")
    assert dxf_rebuilt == dxf1 and dxf_rebuilt.stat().st_size > 0
    assert len(oda_calls) == 2

    # Mutating DWG bytes changes MD5 and invalidates old cache entry
    dwg_path.write_bytes(b"AC1032_FAKE_DWG_PAYLOAD_V2_MODIFIED")
    dxf_v2, _, _ = ensure_dxf(dwg_path, tmp_path / "v2_work")
    assert dxf_v2 != dxf1 and dxf_v2.exists()
    assert len(oda_calls) == 3

    # Fallback to work_dir / "_cache" with libredwg tag when input_path.parent is unwritable
    ro_dir = tmp_path / "readonly_inputs"
    ro_dir.mkdir()
    ro_dwg = ro_dir / "locked.dwg"
    ro_dwg.write_bytes(b"AC1027_LOCKED_DWG")
    libre_calls: list[list[str]] = []

    def _fake_libre_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        libre_calls.append(list(cmd))
        out_idx = cmd.index("-o") + 1
        Path(cmd[out_idx]).write_text("0\nEOF\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(conv_mod, "find_oda_converter", lambda: None)
    monkeypatch.setattr(conv_mod.shutil, "which", lambda name: "/mock/dwg2dxf" if name == "dwg2dxf" else None)
    monkeypatch.setattr(conv_mod.subprocess, "run", _fake_libre_run)

    ro_dir.chmod(0o555)
    try:
        if os.access(ro_dir, os.W_OK):
            pytest.skip("Running as root; chmod 0555 does not block writes")
        fb_work = tmp_path / "fb_work"
        fb_dxf, fb_used, fb_warn = ensure_dxf(ro_dwg, fb_work)
        assert fb_used == "dwg2dxf" and fb_warn is not None
        assert fb_dxf.parent == fb_work / "_cache"
        assert fb_dxf.name.endswith(".libredwg.dxf")
        assert len(libre_calls) == 1

        fb_dxf2, _, _ = ensure_dxf(ro_dwg, fb_work)
        assert fb_dxf2 == fb_dxf
        assert len(libre_calls) == 1
    finally:
        ro_dir.chmod(0o755)


def test_parse_dwg_compact_candidates_summary_and_local_query(tmp_path: Path) -> None:
    dxf_path = _write_sample_dxf(tmp_path / "sample.dxf")
    out_dir = tmp_path / "parsed"
    res = parse_dwg_sheet(dxf_path, "sheet_01", out_dir)

    cand_path = Path(str(res["candidates_json"]))
    sum_path = Path(str(res["candidates_summary_json"]))
    assert cand_path.is_file() and sum_path.is_file()

    # Compact candidates.json: single line, no pretty-print indentation
    raw_cand = cand_path.read_text(encoding="utf-8")
    assert "\n" not in raw_cand
    cand_data = json.loads(raw_cand)

    # Summary JSON: indent=2, < 15 KB, all required metadata & aggregated summaries
    raw_sum = sum_path.read_text(encoding="utf-8")
    assert len(raw_sum.encode("utf-8")) < 15 * 1024
    assert "\n  " in raw_sum
    summary = json.loads(raw_sum)
    for req_key in (
        "sheet_id", "title", "converter_used", "converter_warning", "anchor_raw_mm",
        "normalized_bounds_mm", "fidelity_audit", "elevation_hints", "layer_stats",
        "entity_counts", "room_texts", "insert_summary",
    ):
        assert req_key in summary

    assert summary["entity_counts"]["inserts"] == 8
    assert summary["entity_counts"]["circles"] == 1
    assert summary["entity_counts"]["hatches"] >= 1
    rtexts = {t["text"] for t in summary["room_texts"]}
    assert "客厅" in rtexts and "主卧 18.5㎡" in rtexts
    assert "3500" not in rtexts and "2400mm" not in rtexts and "600*600" not in rtexts
    assert all(len(t["text"]) <= 24 for t in summary["room_texts"])

    ins_by_name = {g["block_name"]: g for g in summary["insert_summary"]}
    assert ins_by_name["DYN_CHAIR"]["count"] == 5
    assert ins_by_name["DYN_CHAIR"]["size_mm"] == [550.0, 520.0]
    assert ins_by_name["DYN_BED"]["count"] == 3

    # parse_bbox_mm validation
    assert parse_bbox_mm(" 0 , 100.5 , 4600 , 5900 ") == (0.0, 100.5, 4600.0, 5900.0)
    for bad_bbox in ("0,0,100", "100,0,100,200", "0,300,200,100", "a,0,10,10", "nan,0,10,10"):
        with pytest.raises(ValueError):
            parse_bbox_mm(bad_bbox)

    # query_candidates spatial + layer + type + text + truncation
    q_left = query_candidates(cand_path, bbox=(0.0, 0.0, 4400.0, 6000.0), layers=["g-furn", "A-TEXT"])
    assert q_left["ok"] is True and q_left["truncated"] is False
    left_res = q_left["results"]  # type: ignore[assignment]
    assert len(left_res["inserts"]) == 5  # type: ignore[index]  # only DYN_CHAIRs on left half
    assert any(t["text"] == "客厅" for t in left_res["texts"])  # type: ignore[index]
    assert not any(t["text"].startswith("主卧") for t in left_res["texts"])  # type: ignore[index]

    q_txt = query_candidates(cand_path, text_contains="dyn_bed")
    assert q_txt["total_matched"] == 3
    assert len(q_txt["results"]["inserts"]) == 3  # type: ignore[index]
    assert q_txt["results"]["lines"] == []  # type: ignore[index]

    q_att = query_candidates(cand_path, text_contains="kingsuitebed")
    assert q_att["total_matched"] == 1
    assert len(q_att["results"]["inserts"]) == 1  # type: ignore[index]

    q_door = query_candidates(cand_path, bbox=(4400.0, 1100.0, 5500.0, 2200.0))
    assert len(q_door["results"]["arcs"]) == 1  # type: ignore[index]
    assert len(q_door["results"]["lines"]) >= 1  # type: ignore[index]
    q_circle = query_candidates(cand_path, bbox=(1900.0, 2200.0, 2500.0, 2800.0), types=["circle"])
    assert len(q_circle["results"]["circles"]) == 1  # type: ignore[index]
    q_hatch = query_candidates(cand_path, bbox=(0.0, 100.0, 300.0, 500.0), types=["hatches"])
    assert len(q_hatch["results"]["hatches"]) >= 1  # type: ignore[index]

    q_lim = query_candidates(cand_path, types=["inserts,texts"], limit=4)
    assert q_lim["truncated"] is True
    assert q_lim["total_matched"] > 4
    assert q_lim["returned_count"] == 4

    with pytest.raises(FileNotFoundError):
        query_candidates(tmp_path / "no_such_candidates.json")
    with pytest.raises(ValueError):
        query_candidates(cand_path, types=["invalid_type"])
    with pytest.raises(ValueError):
        query_candidates(cand_path, bbox=(100.0, 100.0, 50.0, 200.0))
    with pytest.raises(ValueError):
        query_candidates(cand_path, limit=0)
    bad_json = tmp_path / "corrupt.json"
    bad_json.write_text("{not_json", encoding="utf-8")
    with pytest.raises(ValueError):
        query_candidates(bad_json)
    assert len(cand_data["inserts"]) == 8


def test_room_slice_transforms_and_single_pass_all_rooms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_path = _make_two_room_project(tmp_path)

    liv = inspect_room_slice(state_path, "r_liv")
    assert liv["room_id"] == "r_liv"
    sofa_entry = next(it for it in liv["items"] if it["id"] == "sofa_01")  # type: ignore[union-attr]
    assert sofa_entry["placement"]["mode"] == "against_wall"
    assert sofa_entry["placement"]["wall_id"] == "w_w"
    assert sofa_entry["computed_transform"]["x_mm"] > 0

    solve_calls = 0
    validate_calls = 0
    orig_solve = rs_mod.solve_scene
    orig_validate = rs_mod.validate_scene

    def _spy_solve(scene):  # type: ignore[no-untyped-def]
        nonlocal solve_calls
        solve_calls += 1
        return orig_solve(scene)

    def _spy_validate(scene):  # type: ignore[no-untyped-def]
        nonlocal validate_calls
        validate_calls += 1
        return orig_validate(scene)

    monkeypatch.setattr(rs_mod, "solve_scene", _spy_solve)
    monkeypatch.setattr(rs_mod, "validate_scene", _spy_validate)

    all_view = inspect_room_slice(state_path, "all")
    assert solve_calls == 1 and validate_calls == 1
    assert all_view["room_id"] == "all"
    assert all_view["room_count"] == 2
    rooms_list = all_view["rooms"]
    assert isinstance(rooms_list, list) and len(rooms_list) == 2
    assert {r["room_id"] for r in rooms_list} == {"r_liv", "r_bed"}
    bed_slice = next(r for r in rooms_list if r["room_id"] == "r_bed")
    assert bed_slice["items"][0]["computed_transform"] is not None

    with pytest.raises(ValueError, match="not found"):
        inspect_room_slice(state_path, "r_unknown")
    with pytest.raises(FileNotFoundError):
        inspect_room_slice(tmp_path / "missing_state.json", "all")


def test_batch_patch_fast_vs_standard_and_atomic_rollback(tmp_path: Path) -> None:
    state_path = _make_two_room_project(tmp_path)

    # 1. Fast mode: batch upsert + patch + delete + style_patch without SVG or snapshots
    res_fast = batch_patch_items(
        state_path,
        [
            {"op": "delete", "id": "old_chair"},
            {"op": "patch", "id": "sofa_01", "set": {"size_mm": [2600, 960, 820]}},
            {
                "op": "upsert",
                "id": "coffee_tbl",
                "set": {
                    "name": "胡桃木茶几",
                    "category": "table",
                    "room_id": "r_liv",
                    "size_mm": [1200, 600, 420],
                    "placement": {"mode": "in_front_of", "target_item_id": "sofa_01", "gap_mm": 450},
                },
            },
            {
                "id": "tray_01",  # default op="upsert"
                "set": {
                    "name": "茶盘摆件",
                    "category": "other",
                    "room_id": "r_liv",
                    "size_mm": [300, 200, 60],
                    "placement": {"mode": "on_top_of", "target_item_id": "coffee_tbl"},
                },
            },
        ],
        style_patch={"palette_name": "french_cream", "color_temp_k": 3200},
        fast=True,
    )
    assert res_fast["fast"] is True
    assert res_fast["deleted_ids"] == ["old_chair"]
    assert res_fast["upserted_ids"] == ["sofa_01", "coffee_tbl", "tray_01"]
    assert res_fast["transforms"]["tray_01"]["z_mm"] == 420.0  # type: ignore[index]
    assert not (state_path.parent / "layout_2d.svg").exists()
    assert not (state_path.parent / ".snapshots").exists()

    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["style"]["palette_name"] == "french_cream"
    assert saved["style"]["color_temp_k"] == 3200
    assert {it["id"] for it in saved["items"]} == {"sofa_01", "bed_01", "coffee_tbl", "tray_01"}
    assert all(it["computed_transform"] is not None for it in saved["items"])

    # 2. Atomicity & error handling: bad op or solver failure leaves state.json strictly unchanged
    before_err = state_path.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="Cannot patch missing item"):
        batch_patch_items(
            state_path,
            [
                {"op": "patch", "id": "sofa_01", "set": {"name": "不应被写入"}},
                {"op": "patch", "id": "ghost_item", "set": {"name": "不存在"}},
            ],
            fast=True,
        )
    assert state_path.read_text(encoding="utf-8") == before_err

    with pytest.raises(ValueError, match="Cannot delete missing item"):
        batch_patch_items(state_path, [{"op": "delete", "id": "old_chair"}], fast=True)
    with pytest.raises(ValueError, match="provide 'category' and 'room_id'"):
        batch_patch_items(state_path, [{"op": "upsert", "id": "incomplete_new", "set": {"name": "缺字段"}}], fast=True)
    with pytest.raises(ValueError, match="Unsupported op"):
        batch_patch_items(state_path, [{"op": "truncate", "id": "sofa_01"}], fast=True)
    with pytest.raises(ValueError, match="valid wall_id"):
        batch_patch_items(
            state_path,
            [{"op": "patch", "id": "sofa_01", "set": {"placement": {"mode": "against_wall", "wall_id": "w_nonexistent"}}}],
            fast=True,
        )
    assert state_path.read_text(encoding="utf-8") == before_err

    with pytest.raises(FileNotFoundError):
        batch_patch_items(tmp_path / "missing.json", [{"op": "delete", "id": "x"}], fast=True)

    # 3. Collision detection in fast mode returns ok=False with non-zero error_count
    res_collide = batch_patch_items(
        state_path,
        [
            {
                "op": "upsert",
                "id": "clash_sofa",
                "set": {
                    "name": "碰撞沙发",
                    "category": "sofa",
                    "room_id": "r_liv",
                    "size_mm": [2400, 950, 820],
                    "placement": {"mode": "against_wall", "wall_id": "w_w", "align": "center"},
                },
            }
        ],
        fast=True,
    )
    assert res_collide["ok"] is False
    assert int(res_collide["error_count"]) >= 1  # type: ignore[arg-type]
    batch_patch_items(state_path, [{"op": "delete", "id": "clash_sofa"}], fast=True)

    # 4. Standard mode (fast=False): refreshes layout_2d.svg and writes .snapshots
    res_std = batch_patch_items(
        state_path,
        [{"op": "patch", "id": "bed_01", "set": {"name": "主卧真皮大床"}}],
        fast=False,
    )
    assert res_std["fast"] is False
    assert "bed_01" in res_std["transforms"]  # type: ignore[operator]
    assert (state_path.parent / "layout_2d.svg").is_file()
    assert (state_path.parent / ".snapshots").is_dir()
    assert list((state_path.parent / ".snapshots").glob("state_*.json"))
