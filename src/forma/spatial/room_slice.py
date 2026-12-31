"""Context-saving single-room / all-room slice inspector and single-item state patcher."""

from __future__ import annotations

from pathlib import Path

from shapely.geometry import Polygon

from forma.schema import DiagnosticIssue, RoomPoly, SceneItem, VariantState
from forma.spatial.geom import wall_polygon, wall_unit_vectors
from forma.spatial.solver import ResolvedScene, load_scene, room_target_soffit_mm, solve_scene
from forma.spatial.validator import run_solve_check, validate_scene


def _deep_merge(base: dict[str, object], patch: dict[str, object]) -> dict[str, object]:
    merged = dict(base)
    for key, val in patch.items():
        cur = merged.get(key)
        if isinstance(val, dict) and isinstance(cur, dict):
            merged[key] = _deep_merge(cur, val)
        else:
            merged[key] = val
    return merged


def _issue_belongs_to_room(
    iss: DiagnosticIssue,
    room_id: str,
    room_name: str,
    item_room_map: dict[str, str],
    room_struct_ids: set[str],
) -> bool:
    referenced_items = [eid for eid in iss.items if eid in item_room_map]
    if referenced_items:
        return any(item_room_map[eid] == room_id for eid in referenced_items)
    if iss.items and (set(iss.items) & room_struct_ids):
        return True
    return iss.room in {room_id, room_name}


def _build_single_room_slice(
    scene: ResolvedScene,
    room: RoomPoly,
    all_issues: list[DiagnosticIssue],
    ops_by_wall: dict[str, list[dict[str, object]]],
    item_room_map: dict[str, str],
) -> dict[str, object]:
    room_id = room.id
    rpoly = Polygon(room.polygon)
    soffit_z = room_target_soffit_mm(room.name, room_id, scene.base_shell)
    ceil_h = round(float(scene.base_shell.ceiling_height_mm), 1)
    floor_area_m2 = round(rpoly.area / 1_000_000.0, 2)

    walls_out: list[dict[str, object]] = []
    room_struct_ids: set[str] = set()
    for w in scene.active_walls:
        if room_id in w.room_ids or wall_polygon(w).distance(rpoly) <= 120.0:
            w_len = round(wall_unit_vectors(w)[0], 1)
            w_ops = ops_by_wall.get(w.id, [])
            walls_out.append(
                {
                    "id": w.id,
                    "start": [round(float(w.start[0]), 1), round(float(w.start[1]), 1)],
                    "end": [round(float(w.end[0]), 1), round(float(w.end[1]), 1)],
                    "length_mm": w_len,
                    "thickness_mm": round(float(w.thickness_mm), 1),
                    "load_bearing": w.load_bearing,
                    "openings": w_ops,
                }
            )
            room_struct_ids.add(w.id)
            room_struct_ids.update(str(o["id"]) for o in w_ops)

    items_out: list[dict[str, object]] = []
    for it in scene.items:
        if it.room_id != room_id:
            continue
        z0 = round(float(it.computed_transform.z_mm), 1) if it.computed_transform else 0.0
        items_out.append(
            {
                "id": it.id,
                "name": it.name,
                "category": it.category,
                "size_mm": [round(float(x), 1) for x in it.size_mm],
                "z_mm": z0,
                "top_z_mm": round(z0 + float(it.size_mm[2]), 1),
                "placement": it.placement.model_dump(exclude_none=True),
                "computed_transform": (
                    it.computed_transform.model_dump()
                    if it.computed_transform is not None
                    else None
                ),
                "symbol": it.symbol,
                "asset_id": it.asset_id,
                "align_top": it.lod200.align_top if it.lod200 else None,
            }
        )

    mep_out: dict[str, object] | None = None
    if scene.variant.mep is not None:
        mep = scene.variant.mep
        r_pts = [
            {"id": p.id, "kind": p.kind, "position_mm": [round(p.position_mm[0], 1), round(p.position_mm[1], 1)], "z_mm": round(p.z_mm, 1), "circuit_id": p.circuit_id}
            for p in mep.points
            if p.room_id == room_id
        ]
        r_grvs = [
            {"id": g.id, "host": g.host, "wall_id": g.wall_id, "u0_mm": g.u0_mm, "u1_mm": g.u1_mm, "z0_mm": g.z0_mm, "z1_mm": g.z1_mm, "width_mm": g.width_mm}
            for g in mep.grooves
            if g.room_id == room_id
        ]
        local_ids = {p["id"] for p in r_pts} | {g["id"] for g in r_grvs}
        r_runs = [
            {"id": r.id, "circuit_id": r.circuit_id, "system": r.system, "routing": r.routing, "conduit_spec": r.conduit_spec}
            for r in mep.runs
            if r.from_id in local_ids or r.to_id in local_ids or bool(set(r.groove_ids) & local_ids)
        ]
        mep_out = {"points": r_pts, "grooves": r_grvs, "runs": r_runs}

    room_issues = [
        iss.model_dump()
        for iss in all_issues
        if _issue_belongs_to_room(iss, room_id, room.name, item_room_map, room_struct_ids)
    ]

    out_slice: dict[str, object] = {
        "room_id": room_id,
        "room_name": room.name,
        "soffit_z_mm": soffit_z,
        "ceiling_height_mm": ceil_h,
        "floor_area_m2": floor_area_m2,
        "walls": walls_out,
        "items": items_out,
        "room_issues": room_issues,
    }
    if mep_out is not None:
        out_slice["mep"] = mep_out
    return out_slice


def inspect_room_slice(state_path: Path, room_id: str) -> dict[str, object]:
    """Load and solve scene once, returning single-room slice or full-house `'all'` slices."""
    scene: ResolvedScene = solve_scene(load_scene(state_path))
    ops_by_wall: dict[str, list[dict[str, object]]] = {}
    for op in scene.active_openings:
        ops_by_wall.setdefault(op.wall_id, []).append(
            {
                "id": op.id,
                "kind": op.kind,
                "offset_mm": round(float(op.offset_mm), 1),
                "width_mm": round(float(op.width_mm), 1),
                "sill_mm": round(float(op.sill_mm), 1),
                "top_mm": round(float(op.sill_mm + op.height_mm), 1),
            }
        )

    item_room_map = {it.id: it.room_id for it in scene.items}
    if scene.variant.mep is not None:
        for p in scene.variant.mep.points:
            item_room_map[p.id] = p.room_id
        for g in scene.variant.mep.grooves:
            item_room_map[g.id] = g.room_id

    all_issues = validate_scene(scene)
    if room_id == "all":
        return {
            "room_id": "all",
            "room_count": len(scene.rooms),
            "rooms": [
                _build_single_room_slice(scene, r, all_issues, ops_by_wall, item_room_map)
                for r in scene.rooms
            ],
        }

    room = next((r for r in scene.rooms if r.id == room_id), None)
    if room is None:
        avail = [r.id for r in scene.rooms]
        raise ValueError(
            f"Room '{room_id}' not found in {state_path}. Available room IDs: {avail}"
        )
    return _build_single_room_slice(scene, room, all_issues, ops_by_wall, item_room_map)


def patch_scene_item(
    state_path: Path,
    item_id: str,
    patch_data: dict[str, object],
) -> dict[str, object]:
    """Deep-patch or insert a single SceneItem, save VariantState, and run solve-check."""
    if not state_path.exists():
        raise FileNotFoundError(f"Variant state file not found: {state_path}")
    variant = VariantState.model_validate_json(state_path.read_text(encoding="utf-8"))

    idx = next((i for i, it in enumerate(variant.items) if it.id == item_id), None)
    if idx is not None:
        merged = _deep_merge(variant.items[idx].model_dump(), patch_data)
        merged["id"] = item_id
        variant.items[idx] = SceneItem.model_validate(merged)
    elif "category" in patch_data and "room_id" in patch_data:
        raw_new = dict(patch_data)
        raw_new["id"] = item_id
        raw_new.setdefault("name", item_id)
        variant.items.append(SceneItem.model_validate(raw_new))
    else:
        existing = [it.id for it in variant.items]
        raise ValueError(
            f"Item '{item_id}' not found in {state_path} "
            f"(provide 'category' and 'room_id' to create a new item). Existing: {existing}"
        )

    variant = VariantState.model_validate(variant.model_dump())
    state_path.write_text(variant.model_dump_json(indent=2), encoding="utf-8")

    report = run_solve_check(state_path)
    solved_variant = VariantState.model_validate_json(state_path.read_text(encoding="utf-8"))
    solved_item = next(it for it in solved_variant.items if it.id == item_id)

    return {
        "ok": report.ok,
        "item_id": item_id,
        "computed_transform": (
            solved_item.computed_transform.model_dump()
            if solved_item.computed_transform is not None
            else None
        ),
        "size_mm": [round(float(x), 1) for x in solved_item.size_mm],
        "error_count": report.error_count,
        "warning_count": report.warning_count,
        "item_issues": [iss.model_dump() for iss in report.issues if item_id in iss.items],
    }
