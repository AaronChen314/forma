"""Extracted CLI helper subcommands to keep `cli.py` concise (<= 300 lines)."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

from forma.assets.normalizer import find_blender_binary
from forma.dwg.converter import blender_install_hint, find_oda_converter, oda_install_hint
from forma.envelope import is_oda_disabled
from forma.exporters.to_skp import find_sketchup_binary
from forma.spatial.batch_patch import batch_patch_items


def run_doctor() -> dict[str, object]:
    """Check Python core/optional deps, ODA lock state, and external binaries."""
    deps = {pkg: (importlib.util.find_spec(pkg) is not None) for pkg in ("pydantic", "shapely", "ezdxf")}
    opt_ingest = {pkg: (importlib.util.find_spec(pkg) is not None) for pkg in ("PIL", "pypdfium2")}
    oda_disabled = is_oda_disabled()
    oda_bin, blender_bin = (None if oda_disabled else find_oda_converter()), find_blender_binary()
    hints: dict[str, str] = {}
    if oda_bin is None and not oda_disabled:
        hints["oda_converter"] = oda_install_hint()
    if blender_bin is None:
        hints["blender"] = blender_install_hint()
    return {
        "ok": all(deps.values()),
        "python": sys.version.split()[0],
        "packages": deps,
        "optional_ingest": opt_ingest,
        "oda_disabled": oda_disabled,
        "binaries": {
            "oda_converter": oda_bin,
            "dwg2dxf": shutil.which("dwg2dxf"),
            "rsvg_convert": shutil.which("rsvg-convert"),
            "blender": blender_bin,
            "sketchup": find_sketchup_binary(),
        },
        "install_hints": hints,
    }


def _bundled_kit_root() -> Path | None:
    """Locate bundled skills/scripts/AGENTS.md from installed package data or repo checkout."""
    for cand in (Path(__file__).resolve().parent / "_bundled", Path(__file__).resolve().parents[2]):
        if (cand / "skills").is_dir() and (cand / "scripts").is_dir():
            return cand
    return None


def run_init(project_dir: Path, *, profile: str = "full") -> dict[str, object]:
    """Initialize multi-variant home design workspace directory tree."""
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
    return {
        "ok": True,
        "project_dir": str(project_dir.resolve()),
        "profile": profile,
        "created": ["inputs", "base", "variants/v1_default", "assets"],
        "bundled_copied": copied,
    }


def parse_int_pair(raw: str, label: str) -> tuple[int, int]:
    """Parse 'A,B' comma-separated integer pair."""
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2:
        raise ValueError(f"Expected 'A,B' integer pair for {label}, got '{raw}'")
    return (int(parts[0]), int(parts[1]))


def run_batch_patch_cli(args) -> dict[str, object]:
    """Load batch-patch ops from --file / --patches and execute atomic patch."""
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
    return batch_patch_items(args.state_path, ops, style_patch=style_patch, fast=args.fast)


def normalize_diagnostics(payload: dict[str, object] | None) -> list[dict[str, object]]:
    """Normalize DiagnosticIssue dicts into strict FormaDiagnostic shape."""
    if not isinstance(payload, dict):
        return []
    raw_issues = payload.get("issues")
    if not isinstance(raw_issues, list):
        return []
    out: list[dict[str, object]] = []
    for item in raw_issues:
        if not isinstance(item, dict):
            continue
        ent_list = item.get("items")
        entity_id = str(ent_list[0]) if (isinstance(ent_list, list) and ent_list) else item.get("entity_id")
        out.append({
            "code": str(item.get("code", "DIAGNOSTIC")),
            "entity_id": str(entity_id) if entity_id is not None else None,
            "message": str(item.get("message", "")),
        })
    return out
