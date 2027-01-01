"""Thin CLI entrypoint (`forma`) emitting compact JSON summaries (< 25 lines)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from forma import __version__
from forma.assets.catalog import download_catalog_model, search_models
from forma.assets.normalizer import parse_size_mm, prep_asset
from forma.assets.registry import register_verified_asset, search_verified_library, use_verified_asset
from forma.blender.auto_render import render_blend_view
from forma.blender.build_floor import build_floor_via_blender
from forma.blender.contact_sheet import build_contact_sheets
from forma.blender.palettes import list_palettes
from forma.blender.render_suite import run_render_suite
from forma.blender.shot_suite import run_shot_suite
from forma.cli_helpers import normalize_diagnostics, parse_int_pair, run_batch_patch_cli, run_doctor, run_init
from forma.cli_parser import build_parser as _build_parser
from forma.dwg.elevation_svg import render_elevation_map
from forma.dwg.millwork_elevation_svg import render_millwork_elevations
from forma.dwg.overlay import render_alpha_overlay
from forma.dwg.parser import parse_dwg_sheet
from forma.dwg.query_candidates import parse_bbox_mm, query_candidates
from forma.dwg.splitter import inspect_dwg
from forma.envelope import (
    DomainRejectionError,
    build_envelope,
    compute_version_info,
    export_json_schema,
    extract_envelope_arg,
    write_envelope,
)
from forma.exporters.to_bom import export_bom
from forma.exporters.to_bundle import export_project_bundle, verify_bundle_integrity
from forma.exporters.to_dwg import export_layered_dxf
from forma.exporters.to_skp import export_skp_bridge
from forma.ingest.prep import prep_non_cad_input
from forma.millwork.pipeline import run_millwork_studio
from forma.quotation.engine import run_shanghai_quotation
from forma.schema_inspect import inspect_schema_topic
from forma.spatial.room_slice import inspect_room_slice, patch_scene_item
from forma.spatial.solver import load_scene, solve_scene
from forma.spatial.validator import run_solve_check


_LAST_PAYLOAD: dict[str, object] | None = None


def _emit(payload: dict[str, object]) -> None:
    """Print compact JSON guaranteed to stay under 25 lines for Harness context hygiene."""
    global _LAST_PAYLOAD
    _LAST_PAYLOAD = payload
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if len(text.splitlines()) > 22:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ": "))
    print(text)


def _dispatch(args) -> int:
    """Execute parsed CLI subcommand and return exit code (0=ok, 1=domain_rejection)."""
    if args.cmd == "doctor":
        payload = run_doctor()
        _emit(payload)
        return 0 if payload["ok"] else 1
    if args.cmd == "init":
        _emit(run_init(args.project_dir, profile=args.profile))
        return 0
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
        _emit(build_contact_sheets(args.input_path, out_dir, grid=parse_int_pair(args.grid, "--grid"), size=parse_int_pair(args.size, "--size"), prefix=prefix, quality=args.quality))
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
        res = run_batch_patch_cli(args)
        _emit(res)
        return 0 if res["ok"] else 1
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
        if args.export_json_schema:
            global _LAST_PAYLOAD
            _LAST_PAYLOAD = export_json_schema()
            print(json.dumps(_LAST_PAYLOAD, ensure_ascii=False, indent=2))
            return 0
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


def main(argv: list[str] | None = None) -> int:
    """CLI main entrypoint supporting `--version --json` and `--envelope-file <path>`."""
    global _LAST_PAYLOAD
    _LAST_PAYLOAD, started = None, time.monotonic()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    env_path: Path | None = None
    try:
        cleaned, env_path = extract_envelope_arg(raw_argv)
        args = _build_parser().parse_args(cleaned)
        if args.version:
            info = compute_version_info()
            _LAST_PAYLOAD = info
            print(json.dumps(info, ensure_ascii=False, indent=2) if args.json else f"forma {__version__}")
            write_envelope(env_path, build_envelope(ok=True, exit_kind="ok", data=info, diagnostics=[], started_monotonic=started))
            return 0
        if not args.cmd:
            raise ValueError("Missing subcommand (use --help or --version --json)")
        rc = _dispatch(args)
        ek = "ok" if rc == 0 else "domain_rejection"
        diags = normalize_diagnostics(_LAST_PAYLOAD) if rc != 0 else []
        write_envelope(env_path, build_envelope(ok=(rc == 0), exit_kind=ek, data=_LAST_PAYLOAD, diagnostics=diags, started_monotonic=started))
        return rc
    except DomainRejectionError as exc:
        write_envelope(env_path, build_envelope(ok=False, exit_kind="domain_rejection", data=None, diagnostics=exc.diagnostics, started_monotonic=started))
        _emit({"ok": False, "exit_kind": "domain_rejection", "code": exc.code, "message": str(exc), "diagnostics": exc.diagnostics})
        return 1
    except Exception as exc:
        diags = [{"code": type(exc).__name__.upper(), "entity_id": None, "message": str(exc)}]
        write_envelope(env_path, build_envelope(ok=False, exit_kind="operator_crash", data=None, diagnostics=diags, started_monotonic=started))
        _emit({"ok": False, "exit_kind": "operator_crash", "error": type(exc).__name__, "message": str(exc)})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
