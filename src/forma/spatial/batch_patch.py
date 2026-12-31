"""Atomic multi-item batch patcher with `--fast` in-memory solve/validate mode."""

from __future__ import annotations

from pathlib import Path

from forma.schema import DiagnosticIssue, SceneItem, StyleSpec, VariantState
from forma.spatial.room_slice import _deep_merge
from forma.spatial.solver import load_scene, solve_scene
from forma.spatial.validator import run_solve_check, validate_scene


def _apply_single_op(
    variant: VariantState,
    entry: dict[str, object],
    state_path: Path,
    upserted_ids: list[str],
    deleted_ids: list[str],
) -> None:
    if not isinstance(entry, dict):
        raise ValueError(f"Each operation in 'ops' must be a JSON object, got {type(entry).__name__}")
    op_kind = str(entry.get("op", "upsert")).strip().lower()
    if op_kind not in {"upsert", "patch", "delete"}:
        raise ValueError(f"Unsupported op '{op_kind}' in {state_path} (expected 'upsert', 'patch', or 'delete')")
    raw_id = entry.get("id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise ValueError(f"Operation '{op_kind}' in {state_path} requires non-empty string 'id'")
    item_id = raw_id.strip()
    idx = next((i for i, it in enumerate(variant.items) if it.id == item_id), None)

    if op_kind == "delete":
        if idx is None:
            existing = [it.id for it in variant.items]
            raise ValueError(f"Cannot delete missing item '{item_id}' in {state_path}. Existing: {existing}")
        variant.items.pop(idx)
        if item_id in upserted_ids:
            upserted_ids.remove(item_id)
        if item_id not in deleted_ids:
            deleted_ids.append(item_id)
        return

    patch_data = entry.get("set")
    if not isinstance(patch_data, dict):
        raise ValueError(f"Operation '{op_kind}' for item '{item_id}' in {state_path} requires dict 'set'")

    if idx is not None:
        merged = _deep_merge(variant.items[idx].model_dump(), patch_data)
        merged["id"] = item_id
        variant.items[idx] = SceneItem.model_validate(merged)
    elif op_kind == "patch":
        existing = [it.id for it in variant.items]
        raise ValueError(f"Cannot patch missing item '{item_id}' in {state_path}. Existing: {existing}")
    elif "category" in patch_data and "room_id" in patch_data:
        raw_new = dict(patch_data)
        raw_new["id"] = item_id
        raw_new.setdefault("name", item_id)
        variant.items.append(SceneItem.model_validate(raw_new))
    else:
        existing = [it.id for it in variant.items]
        raise ValueError(
            f"Item '{item_id}' not found in {state_path} "
            f"(provide 'category' and 'room_id' to create via upsert). Existing: {existing}"
        )

    if item_id in deleted_ids:
        deleted_ids.remove(item_id)
    if item_id not in upserted_ids:
        upserted_ids.append(item_id)


def batch_patch_items(
    state_path: Path,
    ops: list[dict[str, object]],
    *,
    style_patch: dict[str, object] | None = None,
    fast: bool = False,
) -> dict[str, object]:
    """Atomically apply multiple upsert/patch/delete ops (+ optional style_patch) and solve/validate."""
    if not state_path.exists():
        raise FileNotFoundError(f"Variant state file not found: {state_path}")
    if not isinstance(ops, list):
        raise ValueError(f"'ops' must be a list of operation dicts, got {type(ops).__name__}")
    if not ops and style_patch is None:
        raise ValueError("batch_patch_items requires at least one operation in 'ops' or a 'style_patch'")

    original_text = state_path.read_text(encoding="utf-8")
    variant = VariantState.model_validate_json(original_text)

    upserted_ids: list[str] = []
    deleted_ids: list[str] = []
    for entry in ops:
        _apply_single_op(variant, entry, state_path, upserted_ids, deleted_ids)

    if style_patch is not None:
        if not isinstance(style_patch, dict):
            raise ValueError(f"'style_patch' must be a dict, got {type(style_patch).__name__}")
        variant.style = StyleSpec.model_validate(_deep_merge(variant.style.model_dump(), style_patch))

    variant = VariantState.model_validate(variant.model_dump())

    try:
        state_path.write_text(variant.model_dump_json(indent=2), encoding="utf-8")
        if fast:
            solved_scene = solve_scene(load_scene(state_path))
            state_path.write_text(solved_scene.variant.model_dump_json(indent=2), encoding="utf-8")
            issues: list[DiagnosticIssue] = validate_scene(solved_scene)
            solved_items = solved_scene.variant.items
        else:
            report = run_solve_check(state_path, write_state=True)
            issues = report.issues
            solved_items = VariantState.model_validate_json(state_path.read_text(encoding="utf-8")).items
    except Exception:
        state_path.write_text(original_text, encoding="utf-8")
        raise

    errors = [iss for iss in issues if iss.severity == "error"]
    warnings = [iss for iss in issues if iss.severity == "warning"]
    item_map = {it.id: it for it in solved_items}
    transforms = {
        uid: (item_map[uid].computed_transform.model_dump() if item_map[uid].computed_transform is not None else None)
        for uid in upserted_ids
        if uid in item_map
    }

    return {
        "ok": len(errors) == 0,
        "fast": bool(fast),
        "upserted_ids": upserted_ids,
        "deleted_ids": deleted_ids,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "issues": [iss.model_dump() for iss in issues],
        "transforms": transforms,
    }
