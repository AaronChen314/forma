"""Thin CLI entrypoint (`forma`) emitting compact JSON summaries (< 25 lines)."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

from forma.assets.catalog import download_catalog_model, search_models
from forma.assets.normalizer import find_blender_binary, parse_size_mm, prep_asset
from forma.assets.registry import register_verified_asset, search_verified_library, use_verified_asset
from forma.blender.auto_render import render_blend_view
from forma.blender.build_floor import build_floor_via_blender
from forma.blender.contact_sheet import build_contact_sheets
from forma.blender.palettes import list_palettes
from forma.blender.render_suite import run_render_suite
from forma.blender.shot_suite import run_shot_suite
from forma.cli_parser import build_parser as _build_parser
from forma.dwg.converter import blender_install_hint, find_oda_converter, oda_install_hint
from forma.dwg.elevation_svg import render_elevation_map
from forma.dwg.millwork_elevation_svg import render_millwork_elevations
from forma.dwg.overlay import render_alpha_overlay
from forma.dwg.parser import parse_dwg_sheet
from forma.dwg.query_candidates import parse_bbox_mm, query_candidates
from forma.dwg.splitter import inspect_dwg
from forma.exporters.to_bom import export_bom
from forma.exporters.to_bundle import export_project_bundle, verify_bundle_integrity
from forma.exporters.to_dwg import export_layered_dxf
from forma.exporters.to_skp import export_skp_bridge, find_sketchup_binary
from forma.ingest.prep import prep_non_cad_input
from forma.millwork.pipeline import run_millwork_studio
from forma.quotation.engine import run_shanghai_quotation
from forma.schema_inspect import inspect_schema_topic
from forma.spatial.batch_patch import batch_patch_items
from forma.spatial.room_slice import inspect_room_slice, patch_scene_item
from forma.spatial.solver import load_scene, solve_scene
from forma.spatial.validator import run_solve_check


def _emit(payload: dict[str, object]) -> None:
    """Print compact JSON guaranteed to stay under 25 lines for Harness context hygiene."""
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if len(text.splitlines()) > 22:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ": "))
    print(text)


def _cmd_doctor() -> int:
    deps = {pkg: (importlib.util.find_spec(pkg) is not None) for pkg in ("pydantic", "shapely", "ezdxf")}
    opt_ingest = {pkg: (importlib.util.find_spec(pkg) is not None) for pkg in ("PIL", "fitz")}
    oda_bin, blender_bin = find_oda_converter(), find_blender_binary()
    hints: dict[str, str] = {}
    if oda_bin is None:
        hints["oda_converter"] = oda_install_hint()
    if blender_bin is None:
        hints["blender"] = blender_install_hint()
    payload: dict[str, object] = {
        "ok": all(deps.values()), "python": sys.version.split()[0], "packages": deps, "optional_ingest": opt_ingest,
        "binaries": {"oda_converter": oda_bin, "dwg2dxf": shutil.which("dwg2dxf"), "rsvg_convert": shutil.which("rsvg-convert"), "blender": blender_bin, "sketchup": find_sketchup_binary()},
        "install_hints": hints,
    }
    _emit(payload)
    return 0 if payload["ok"] else 1


def _bundled_kit_root() -> Path | None:
    """Locate bundled skills/scripts/AGENTS.md from installed package data or repo checkout."""
    for cand in (Path(__file__).resolve().parent / "_bundled", Path(__file__).resolve().parents[2]):
        if (cand / "skills").is_dir() and (cand / "scripts").is_dir():
            return cand
    return None


def _cmd_init(project_dir: Path, *, profile: str = "full") -> int:
    for sub in ("inputs", "base", "variants/v1_default/exports", "assets", ".forma_logs"):
        (project_dir / sub).mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    ign = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
    if (kit_root := _bundled_kit_root()) is not None:
        for name in ("skills", "scripts", "AGENTS.md"):
            src, dst = kit_root / name, project_dir / name
            if not src.exists() or src.resolve() == dst.resolve():
                continue
            if name == "skills" and profile == "render":
                prof_fp = src / "profiles" / "render_workflow.json"
                if not prof_fp.is_file():
                    raise FileNotFoundError(f"Render skill profile manifest missing: {prof_fp}")
                prof_doc = json.loads(prof_fp.read_text(encoding="utf-8"))
                (dst / "profiles").mkdir(parents=True, exist_ok=True)
                shutil.copy2(prof_fp, dst / "profiles" / "render_workflow.json")
                for sname in prof_doc.get("active_skills", []):
                    s_src = src / str(sname)
                    if not s_src.is_dir():
                        raise FileNotFoundError(f"Active skill '{sname}' in render profile not found at {s_src}")
                    shutil.copytree(s_src, dst / str(sname), dirs_exist_ok=True, ignore=ign)
            elif src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True, ignore=ign)
            else:
                shutil.copy2(src, dst)
            copied.append(name)
    _emit({"ok": True, "project_dir": str(project_dir.resolve()), "profile": profile, "created": ["inputs", "base", "variants/v1_default", "assets"], "bundled_copied": copied})
    return 0


def _parse_int_pair(raw: str, label: str) -> tuple[int, int]:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2:
        raise ValueError(f"Expected 'A,B' integer pair for {label}, got '{raw}'")
    return (int(parts[0]), int(parts[1]))


def _run_batch_patch_cli(args) -> int:
    ops: list[dict[str, object]] = []
    style_patch: dict[str, object] | None = json.loads(args.style_json) if args.style_json else None
    if args.ops_file is not None:
        if not args.ops_file.is_file():
            raise FileNotFoundError(f"Batch-patch file not found: {args.ops_file}")
        doc = json.loads(args.ops_file.read_text(encoding="utf-8"))
        if isinstance(doc, list):
            ops.extend(doc)
        elif isinstance(doc, dict):
            ops.extend(doc.get("ops") or doc.get("patches") or [])
            if isinstance(doc.get("style"), dict) and style_patch is None:
                style_patch = doc["style"]
        else:
            raise ValueError(f"Expected JSON list or object in {args.ops_file}")
    if args.ops_json is not None:
        parsed = json.loads(args.ops_json)
        if not isinstance(parsed, list):
            raise ValueError("--patches / --ops must be a JSON array of operation objects")
        ops.extend(parsed)
    res = batch_patch_items(args.state_path, ops, style_patch=style_patch, fast=args.fast)
    _emit(res)
    return 0 if res["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    """CLI main entrypoint."""
    args = _build_parser().parse_args(argv)
    if args.cmd == "doctor":
        return _cmd_doctor()
    if args.cmd == "init":
        return _cmd_init(args.project_dir, profile=args.profile)
    if args.cmd == "inspect-dwg":
        _emit(inspect_dwg(args.input_path, args.out_dir, gap_mm=args.gap))
        return 0
    if args.cmd == "parse-dwg":
        res = parse_dwg_sheet(args.input_path, args.sheet, args.out_dir, gap_mm=args.gap, align_to_base=args.align_to_base)
        audit = res["fidelity_audit"]  # type: ignore[index]
        _emit({"ok": True, "sheet_id": res["sheet_id"], "converter_used": res["converter_used"], "converter_warning": res["converter_warning"], "anchor_raw_mm": res["anchor_raw_mm"], "layer_count": res["layer_count"], "scale_audit": audit["scale_audit"], "completeness_audit": audit["completeness_audit"], "elevation_hints": res.get("elevation_hints"), "candidates_summary_json": res.get("candidates_summary_json"), "candidates_json": res["candidates_json"], "preview_1to1_svg": res["preview_1to1_svg"], "preview_1to1_png": res["preview_1to1_png"], "annotated_svg": res["annotated_svg"], "annotated_png": res["annotated_png"]})  # type: ignore[index]
        return 0
    if args.cmd == "query-candidates":
        bbox = parse_bbox_mm(args.bbox) if args.bbox else None
        layers = [s.strip() for s in args.layers.split(",") if s.strip()] if args.layers else None
        types = [s.strip() for s in args.types.split(",") if s.strip()] if args.types else None
        _emit(query_candidates(args.candidates_path, bbox=bbox, layers=layers, types=types, text_contains=args.text_contains, limit=args.limit))
        return 0
    if args.cmd == "overlay":
        _emit(render_alpha_overlay(args.input_path, args.sheet, args.base, args.out_dir, state_path=args.state, gap_mm=args.gap))
        return 0
    if args.cmd == "elevation-map":
        _emit(render_elevation_map(args.base_path, args.out_dir))
        return 0
    if args.cmd == "solve-check":
        report = run_solve_check(args.state_path, write_state=(not args.no_write))
        _emit(report.model_dump())
        return 0 if report.ok else 1
    if args.cmd == "asset-search":
        hits = search_models(args.query, source=args.source, limit=args.limit)
        _emit({"ok": True, "query": args.query, "count": len(hits), "results": hits})
        return 0
    if args.cmd == "asset-fetch":
        raw_path = download_catalog_model(args.source_ref, args.out_dir / args.asset_id)
        _emit(prep_asset(raw_path, args.asset_id, parse_size_mm(args.size), args.out_dir, args.align_front, preserve_xy_aspect=args.preserve_xy_aspect))
        return 0
    if args.cmd == "asset-prep":
        _emit(prep_asset(args.source_path, args.asset_id, parse_size_mm(args.size), args.out_dir, args.align_front, preserve_xy_aspect=args.preserve_xy_aspect))
        return 0
    if args.cmd == "blender-build":
        _emit(build_floor_via_blender(args.state_path, args.out_blend, script_only=args.script_only, coarse=args.coarse))
        return 0
    if args.cmd == "blender-render":
        _emit(render_blend_view(args.blend_path, args.resolved, args.view, args.mode, args.out_image, script_only=args.script_only, angle=args.angle))
        return 0
    if args.cmd == "shot-suite":
        rooms = [r.strip() for r in args.rooms.split(",") if r.strip()] if args.rooms else None
        _emit(run_shot_suite(args.target_path, args.out_dir, mode=args.mode, cameras_path=args.cameras_path, save_cameras_path=args.save_cameras_path, rooms=rooms, samples=args.samples, script_only=args.script_only))
        return 0
    if args.cmd == "contact-sheet":
        out_dir, prefix = args.out_path, args.prefix
        if out_dir is not None and out_dir.suffix.lower() in {".jpg", ".jpeg", ".png", ".svg"}:
            prefix, out_dir = out_dir.stem, out_dir.parent
        _emit(build_contact_sheets(args.input_path, out_dir, grid=_parse_int_pair(args.grid, "--grid"), size=_parse_int_pair(args.size, "--size"), prefix=prefix, quality=args.quality))
        return 0
    if args.cmd == "export":
        scene, out_dir = solve_scene(load_scene(args.state_path)), args.out_dir or (args.state_path.parent / "exports")
        fmts = {"dwg", "skp", "bom"} if args.format == "all" else {f.strip().lower() for f in args.format.split(",")}
        out: dict[str, object] = {"ok": True, "variant_id": scene.variant.variant_id, "out_dir": str(out_dir)}
        if "dwg" in fmts:
            out["dwg"] = export_layered_dxf(scene, out_dir)
        if "skp" in fmts:
            out["skp"] = export_skp_bridge(scene, out_dir, open_skp=args.open_skp, engine=args.engine)
        if "bom" in fmts:
            out["bom"] = export_bom(scene, out_dir)
        if "quote" in fmts:
            out["quote"] = run_shanghai_quotation(args.state_path, out_dir / "quotation")
        _emit(out)
        return 0
    if args.cmd == "room-view":
        _emit({"ok": True, **inspect_room_slice(args.state_path, args.room)})
        return 0
    if args.cmd == "item-patch":
        res = patch_scene_item(args.state_path, args.item_id, json.loads(args.patch_json))
        _emit(res)
        return 0 if res["ok"] else 1
    if args.cmd == "batch-patch":
        return _run_batch_patch_cli(args)
    if args.cmd == "millwork-elevations":
        scene = solve_scene(load_scene(args.state_path))
        out_dir = args.out_dir or (args.state_path.parent / "elevations")
        out_dir.mkdir(parents=True, exist_ok=True)
        _emit(render_millwork_elevations(scene, out_dir, room_id=args.room))
        return 0
    if args.cmd == "palettes":
        _emit({"ok": True, "palettes": list_palettes(args.project)})
        return 0
    if args.cmd == "schema":
        _emit(inspect_schema_topic(args.topic))
        return 0
    if args.cmd == "render-suite":
        out_dir = args.out_dir or (args.state_path.parent / f"renders_{args.stage}")
        rooms = [r.strip() for r in args.rooms.split(",") if r.strip()] if args.rooms else None
        _emit(run_render_suite(args.state_path, out_dir, stage=args.stage, rooms=rooms, samples=args.samples, camera_style=args.camera_style, angles_per_room=args.angles_per_room, script_only=args.script_only, engine=args.engine))
        return 0
    if args.cmd == "asset-library":
        if args.action == "list":
            hits = search_verified_library(args.query, category=args.category, library_dir=args.lib)
            _emit({"ok": True, "count": len(hits), "results": hits})
        elif args.action == "register":
            if not args.asset_dir or not args.category:
                raise ValueError("asset-library register requires --asset-dir and --category")
            tags = [t.strip() for t in args.tags.split(",") if t.strip()]
            _emit(register_verified_asset(args.asset_dir, category=args.category, tags=tags, library_dir=args.lib, notes=args.notes))
        else:
            if not args.asset_id:
                raise ValueError("asset-library use requires --id")
            sz = parse_size_mm(args.size) if args.size else None
            _emit(use_verified_asset(args.asset_id, args.out_dir, size_mm=sz, library_dir=args.lib))
        return 0
    if args.cmd == "millwork-studio":
        _emit(run_millwork_studio(args.out_dir, state_path=args.state, spec_path=args.spec, unit_filter=args.unit, samples=args.samples, script_only=args.script_only, drawings_only=args.drawings_only, experimental_cnc_panels=args.experimental_cnc_panels, engine=args.engine))
        return 0
    if args.cmd == "bundle":
        if args.verify_only is not None:
            res_v = verify_bundle_integrity(args.verify_only)
            _emit(res_v)
            return 0 if res_v["ok"] else 1
        if args.state_path is None:
            raise ValueError("forma bundle requires state_path unless --verify-only <bundle_dir> is given")
        _emit(export_project_bundle(args.state_path, args.out_dir))
        return 0
    if args.cmd == "quote":
        out_dir = args.out_dir or (args.state_path.parent / "quotation")
        _emit(run_shanghai_quotation(args.state_path, out_dir, tier=args.tier, custom_rates_json=args.rates, profile_json=args.profile, management_fee_pct=args.mgmt_pct, tax_pct=args.tax_pct))
        return 0
    if args.cmd == "ingest":
        _emit(prep_non_cad_input(args.input_path, args.out_dir, page=args.page, dpi=args.dpi, corners=args.corners, aspect=args.aspect, grade=args.grade))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
