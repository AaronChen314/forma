"""End-to-end CLI integration tests for v3 pipeline commands and render profile init."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hd.cli import main as cli_main


def _run_cli_json(argv: list[str], capsys) -> tuple[int, dict[str, object]]:
    rc = cli_main(argv)
    captured = capsys.readouterr()
    lines = captured.out.strip().splitlines()
    assert len(lines) < 25, f"CLI output exceeded 25-line budget ({len(lines)} lines)"
    return rc, json.loads(captured.out)


def test_doctor_has_zero_sculta_and_clay_build_removed(capsys) -> None:
    rc, doc = _run_cli_json(["doctor"], capsys)
    assert rc == 0
    assert "sculta" not in doc["binaries"]  # type: ignore[operator]
    assert "sculta" not in doc["install_hints"]  # type: ignore[operator]
    with pytest.raises(SystemExit):
        cli_main(["clay-build", "dummy.json"])


def test_init_render_profile_physically_isolates_engineering_skills(tmp_path: Path, capsys) -> None:
    ws_render = tmp_path / "ws_render"
    rc, res = _run_cli_json(["init", str(ws_render), "--profile", "render"], capsys)
    assert rc == 0 and res["profile"] == "render"
    assert (ws_render / "skills" / "render-workflow" / "SKILL.md").is_file()
    assert (ws_render / "skills" / "coarse-model-staging" / "SKILL.md").is_file()
    assert (ws_render / "skills" / "refined-model-staging" / "SKILL.md").is_file()
    assert (ws_render / "skills" / "asset-from-image" / "SKILL.md").is_file()
    # Unrelated engineering skills are physically absent in render profile workspace
    assert not (ws_render / "skills" / "hvac-climate-design").exists()
    assert not (ws_render / "skills" / "mep-rules").exists()
    assert not (ws_render / "skills" / "millwork-studio").exists()
    assert not (ws_render / "skills" / "project-quotation").exists()

    ws_full = tmp_path / "ws_full"
    rc_f, _ = _run_cli_json(["init", str(ws_full)], capsys)
    assert rc_f == 0
    assert (ws_full / "skills" / "homedesign-master" / "SKILL.md").is_file()
    assert (ws_full / "skills" / "hvac-climate-design" / "SKILL.md").is_file()


def test_cli_batch_patch_room_view_all_query_candidates_and_shot_suite(tmp_path: Path, capsys) -> None:
    base_dir = tmp_path / "base"
    var_dir = tmp_path / "variants" / "v1"
    base_dir.mkdir(parents=True)
    var_dir.mkdir(parents=True)
    base = {
        "schema_version": "1.0",
        "unit": "mm",
        "outer_boundary": [[0.0, 0.0], [5000.0, 0.0], [5000.0, 4000.0], [0.0, 4000.0]],
        "walls": [
            {"id": "w_s", "start": [100.0, 100.0], "end": [4900.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_e", "start": [4900.0, 100.0], "end": [4900.0, 3900.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_n", "start": [4900.0, 3900.0], "end": [100.0, 3900.0], "thickness_mm": 200.0, "load_bearing": True},
            {"id": "w_w", "start": [100.0, 3900.0], "end": [100.0, 100.0], "thickness_mm": 200.0, "load_bearing": True},
        ],
        "openings": [
            {"id": "win1", "kind": "window", "wall_id": "w_n", "offset_mm": 1200.0, "width_mm": 1800.0, "height_mm": 1400.0, "sill_mm": 800.0}
        ],
        "rooms": [{"id": "r_liv", "name": "客厅", "polygon": [[200.0, 200.0], [4800.0, 200.0], [4800.0, 3800.0], [200.0, 3800.0]]}],
    }
    (base_dir / "base_shell.json").write_text(json.dumps(base), encoding="utf-8")
    state_fp = var_dir / "state.json"
    state_fp.write_text(json.dumps({"schema_version": "1.0", "variant_id": "v1", "base_shell_path": "../../base/base_shell.json", "items": []}), encoding="utf-8")

    patches = json.dumps([
        {"id": "it_sofa", "set": {"name": "主沙发", "category": "sofa", "room_id": "r_liv", "size_mm": [2100.0, 900.0, 780.0], "placement": {"mode": "against_wall", "wall_id": "w_s", "align": "center"}}},
        {"id": "it_tv", "set": {"name": "电视柜", "category": "cabinet", "room_id": "r_liv", "size_mm": [2400.0, 400.0, 2400.0], "placement": {"mode": "against_wall", "wall_id": "w_e", "align": "center"}}},
    ])
    rc, bp_res = _run_cli_json(["batch-patch", str(state_fp), "--patches", patches, "--fast"], capsys)
    assert rc == 0 and bp_res["ok"] is True and bp_res["fast"] is True
    assert set(bp_res["upserted_ids"]) == {"it_sofa", "it_tv"}  # type: ignore[arg-type]
    assert not (var_dir / "layout_2d.svg").exists(), "--fast must skip SVG generation"

    rc_rv, rv_res = _run_cli_json(["room-view", str(state_fp), "--room", "all"], capsys)
    assert rc_rv == 0 and rv_res["room_count"] == 1
    r0_items = rv_res["rooms"][0]["items"]  # type: ignore[index]
    assert len(r0_items) == 2 and "placement" in r0_items[0] and "computed_transform" in r0_items[0]

    cams_fp = var_dir / "cameras.json"
    shots_dir = var_dir / "shots_coarse"
    rc_ss, ss_res = _run_cli_json(
        ["shot-suite", str(state_fp), "-o", str(shots_dir), "--mode", "coarse", "--save-cameras", str(cams_fp), "--script-only"],
        capsys,
    )
    assert rc_ss == 0 and cams_fp.is_file()
    assert len(ss_res["hero_view_ids"]) >= 1  # type: ignore[arg-type]

    cand_fp = tmp_path / "candidates.json"
    cand_fp.write_text(json.dumps({"sheet_id": "s1", "texts": [{"id": "T1", "layer": "TEXT", "text": "主卧", "pos": [500.0, 600.0]}], "lines": []}), encoding="utf-8")
    rc_qc, qc_res = _run_cli_json(["query-candidates", str(cand_fp), "--bbox", "0,0,1000,1000", "--text", "主卧"], capsys)
    assert rc_qc == 0 and qc_res["total_matched"] == 1
