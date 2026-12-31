"""Bill of Materials (BOM) exporter for floor/wall quantities, custom millwork, and quotation summary."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from shapely.geometry import Polygon

from forma.blender.hardscape_prep import WET_KEYS, build_hardscape_data
from forma.schema import SceneItem
from forma.spatial.mep_geom import resolve_mep_geometry
from forma.spatial.solver import ResolvedScene

_STONE_TOP_KEYWORDS = ("橱柜", "地柜", "水吧", "岛台", "餐边柜", "西厨", "吧台", "浴室柜", "台盆", "洗手台", "sideboard", "vanity")
_NON_VANITY_SANITARY = ("马桶", "坐便", "淋浴", "花洒", "浴缸", "小便")


def _is_stone_countertop_item(item: SceneItem) -> bool:
    if item.symbol in {"sink_cabinet", "cooktop_cabinet"}:
        return True
    if item.symbol in {"wall_cabinet", "hood_wall_cab", "study_wall_cab", "open_shelf", "shower_3panel", "shower_l", "shower_arc"}:
        return False
    nm = item.name.lower()
    if item.category == "sanitary":
        return not any(k in nm for k in _NON_VANITY_SANITARY)
    return any(k in nm for k in _STONE_TOP_KEYWORDS)


def _compute_quotation_summary(scene: ResolvedScene) -> dict[str, float | int]:
    hs = build_hardscape_data(scene)
    dry_m2, wet_m2 = 0.0, 0.0
    for room in scene.rooms:
        area = Polygon(room.polygon).area / 1_000_000.0
        if any(k in room.name for k in WET_KEYS):
            wet_m2 += area
        else:
            dry_m2 += area

    mw_proj = 0.0
    mw_unfolded = 0.0
    stone_lin_m = 0.0
    for item in scene.items:
        w, d, h = item.size_mm
        if item.category in {"wardrobe", "cabinet"}:
            proj = (w * h) / 1_000_000.0
            mw_proj += proj
            is_wardrobe = item.category == "wardrobe" or item.symbol == "tatami_wardrobe" or "衣柜" in item.name
            factor = 2.85 if (is_wardrobe and d >= 500.0) else (1.95 if d <= 380.0 else 2.45)
            mw_unfolded += factor * proj
        if _is_stone_countertop_item(item):
            stone_lin_m += w / 1000.0

    soffit_m2 = 0.0
    cove_led_m = 0.0
    downlight_cnt = 0
    for c in hs.get("ceilings", []):  # type: ignore[attr-defined]
        soffit_m2 += sum(Polygon(rg).area / 1_000_000.0 for rg in c.get("soffit_rings", []) if len(rg) >= 3)
        led_rings = c.get("led_rings") or c.get("cove_lip_rings") or []
        cove_led_m += sum(0.5 * Polygon(rg).length / 1000.0 for rg in led_rings if len(rg) >= 3)
        downlight_cnt += len(c.get("downlights_mm", []))

    skirting_m = sum(
        max(0.0, (Polygon(sk["ring"]).length - 24.0) / 2.0) / 1000.0
        for sk in hs.get("skirtings", [])  # type: ignore[attr-defined]
        if len(sk.get("ring", [])) >= 3
    )
    door_cnt = sum(1 for op in scene.active_openings if op.kind in {"door", "sliding_door"})

    return {
        "millwork_projection_m2": round(mw_proj, 2),
        "millwork_unfolded_est_m2": round(mw_unfolded, 2),
        "stone_countertop_linear_m": round(stone_lin_m, 2),
        "dry_wood_floor_with_waste_m2": round(dry_m2 * 1.08, 2),
        "wet_tile_floor_with_waste_m2": round(wet_m2 * 1.10, 2),
        "ceiling_soffit_m2": round(soffit_m2, 2),
        "cove_led_strip_linear_m": round(cove_led_m, 2),
        "downlight_count": int(downlight_cnt),
        "skirting_linear_m": round(skirting_m, 2),
        "interior_door_count": int(door_cnt),
    }


def _compute_mep_physical_bom(scene: ResolvedScene) -> tuple[dict[str, float | int], list[tuple[str, str, float | int, str, str]]] | None:
    """Compute region-agnostic physical MEP quantities (grooves, conduits, wires, pipes, boxes, fittings)."""
    mep = scene.variant.mep
    if mep is None or (not mep.points and not mep.grooves and not mep.runs):
        return None
    geom = resolve_mep_geometry(scene)
    cmap = {c.id: c for c in mep.circuits}

    w_single_m = round(sum(g.length_mm for g in geom.wall_grooves if g.width_mm <= 45.0) / 1000.0, 2)
    w_multi_m = round(sum(g.length_mm for g in geom.wall_grooves if g.width_mm > 45.0) / 1000.0, 2)
    f_grv_m = round(sum(g.length_mm for g in geom.floor_grooves) / 1000.0, 2)
    box86_cnt = sum(1 for pk in geom.box_pockets if pk.kind not in {"panel", "weak_panel"})
    panel_cnt = sum(1 for p in mep.points if p.kind in {"panel", "weak_panel"})

    cond_elec_m, cond_weak_m, ppr_cold_m, ppr_hot_m, pvc_drain_m = 0.0, 0.0, 0.0, 0.0, 0.0
    wire_25_m, wire_40_m, cat6_m = 0.0, 0.0, 0.0
    for r in mep.runs:
        lm = geom.run_lengths_mm.get(r.id, 0.0) / 1000.0
        wspec = (cmap[r.circuit_id].wire_spec if r.circuit_id in cmap else "").lower()
        if r.system in {"power", "light"}:
            cond_elec_m += lm
            w_len = lm * max(1, r.wire_count) + 0.6 * max(1, r.wire_count)
            if "4" in wspec or "6" in wspec:
                wire_40_m += w_len
            else:
                wire_25_m += w_len
        elif r.system == "weak":
            cond_weak_m += lm
            cat6_m += lm * max(1, r.wire_count) + 1.5
        elif r.system == "cold":
            ppr_cold_m += lm
        elif r.system == "hot":
            ppr_hot_m += lm
        elif r.system == "drain":
            pvc_drain_m += lm

    b90_cnt = sum(geom.bends_90_by_run.values())
    b45_cnt = sum(geom.bends_45_by_run.values())
    brg_cnt = len(geom.crossings)
    foil_cnt = sum(1 for c in geom.crossings if c.foil_shield)
    outlet_fittings = sum(1 for p in mep.points if p.kind in {"cold", "hot"})

    summary: dict[str, float | int] = {
        "wall_groove_single_m": w_single_m,
        "wall_groove_multi_m": w_multi_m,
        "floor_groove_m": f_grv_m,
        "junction_box_86_count": int(box86_cnt),
        "distribution_panel_count": int(panel_cnt),
        "conduit_power_light_m": round(cond_elec_m, 2),
        "conduit_weak_m": round(cond_weak_m, 2),
        "wire_bv_2_5_m": round(wire_25_m, 2),
        "wire_bv_4_0_m": round(wire_40_m, 2),
        "cable_weak_cat6_m": round(cat6_m, 2),
        "pipe_ppr_cold_m": round(ppr_cold_m, 2),
        "pipe_ppr_hot_m": round(ppr_hot_m, 2),
        "pipe_pvc_drain_m": round(pvc_drain_m, 2),
        "elbow_90_count": int(b90_cnt),
        "elbow_45_count": int(b45_cnt),
        "water_outlet_fitting_count": int(outlet_fittings),
        "bridge_bend_count": int(brg_cnt),
        "foil_shield_crossing_count": int(foil_cnt),
    }
    rows: list[tuple[str, str, float | int, str, str]] = [
        ("墙面单管开槽净长", "wall_groove_single_m", summary["wall_groove_single_m"], "m", "槽宽≤45mm 垂直墙槽实测净长"),
        ("墙面多管共槽宽槽净长", "wall_groove_multi_m", summary["wall_groove_multi_m"], "m", "槽宽>45mm 多管共槽去重净长（严禁按管数重乘）"),
        ("地面开槽净长", "floor_groove_m", summary["floor_groove_m"], "m", "地面暗槽实测净长（垫层管卡明敷时为0）"),
        ("86型开关插座暗盒", "junction_box_86_count", summary["junction_box_86_count"], "个", "墙面切坑暗埋86底盒及锁母"),
        ("强弱电配电箱暗埋", "distribution_panel_count", summary["distribution_panel_count"], "台", "强电配电箱+多媒体弱电箱"),
        ("强电与照明PVC阻燃穿线管", "conduit_power_light_m", summary["conduit_power_light_m"], "m", "三维折线实长（含水平走廊+垂直立管）"),
        ("弱电星形PVC穿线管", "conduit_weak_m", summary["conduit_weak_m"], "m", "弱电箱一对一星形单管直达实长"),
        ("BV 2.5mm² 阻燃铜芯导线", "wire_bv_2_5_m", summary["wire_bv_2_5_m"], "m", "按管长×穿线根数+两端进盒0.3m余量"),
        ("BV 4.0mm² 专线铜芯导线", "wire_bv_4_0_m", summary["wire_bv_4_0_m"], "m", "厨卫与空调大功率回路导线含盒内余量"),
        ("Cat6六类网线/电视同轴线", "cable_weak_cat6_m", summary["cable_weak_cat6_m"], "m", "星形无接头实长+弱电箱端1.5m配线余量"),
        ("PPR 冷水给水管(De25/20)", "pipe_ppr_cold_m", summary["pipe_ppr_cold_m"], "m", "水走顶主干及墙槽下翻冷水实长"),
        ("PPR 热水给水管(De25/20)", "pipe_ppr_hot_m", summary["pipe_ppr_hot_m"], "m", "水走顶主干及墙槽下翻热水实长"),
        ("PVC-U 排水排污管(De110/50)", "pipe_pvc_drain_m", summary["pipe_pvc_drain_m"], "m", "湿区洁具地漏顺坡汇入排污立管实长"),
        ("90°活线大弯/热熔弯头", "elbow_90_count", summary["elbow_90_count"], "个", "三维折线90°转向节点实数"),
        ("45°顺水斜弯/斜三通", "elbow_45_count", summary["elbow_45_count"], "个", "排水45°顺水转向节点实数"),
        ("内丝出水弯头(冷热出水口)", "water_outlet_fitting_count", summary["water_outlet_fitting_count"], "个", "冷热给水终端内丝弯头"),
        ("十字交叉过桥弯", "bridge_bend_count", summary["bridge_bend_count"], "处", "同高程管线交叉拱起过桥配件"),
        ("强弱电交叉300mm锡箔屏蔽", "foil_shield_crossing_count", summary["foil_shield_crossing_count"], "处", "强弱电正交跨越防电磁干扰铝箔包覆"),
    ]
    return summary, rows


def export_bom(scene: ResolvedScene, out_dir: Path) -> dict[str, object]:
    """Compute room floor areas, wall counts, item BOM, and designer quotation summary."""
    out_dir.mkdir(parents=True, exist_ok=True)

    room_rows: list[dict[str, object]] = []
    total_floor_m2 = 0.0
    for room in scene.rooms:
        poly = Polygon(room.polygon)
        area_m2 = round(poly.area / 1_000_000.0, 2)
        perim_m = round(poly.length / 1000.0, 2)
        total_floor_m2 += area_m2
        room_rows.append(
            {
                "room_id": room.id,
                "room_name": room.name,
                "floor_area_m2": area_m2,
                "perimeter_m": perim_m,
                "floor_material": room.floor_material or scene.variant.style.floor_material,
            }
        )

    item_rows: list[dict[str, object]] = []
    cabinet_proj_m2 = 0.0
    for item in scene.items:
        w, d, h = item.size_mm
        proj_m2 = round((w * h) / 1_000_000.0, 2) if item.category in {"wardrobe", "cabinet"} else 0.0
        cabinet_proj_m2 += proj_m2
        item_rows.append(
            {
                "id": item.id,
                "name": item.name,
                "category": item.category,
                "room_id": item.room_id,
                "width_mm": round(w),
                "depth_mm": round(d),
                "height_mm": round(h),
                "cabinet_projection_m2": proj_m2,
                "finish": item.lod200.finish if item.lod200 else "",
                "door_count": item.lod200.door_count if item.lod200 else "",
            }
        )

    quotation_summary = _compute_quotation_summary(scene)
    mep_res = _compute_mep_physical_bom(scene)
    bom_data: dict[str, object] = {
        "variant_id": scene.variant.variant_id,
        "total_room_floor_m2": round(total_floor_m2, 2),
        "total_cabinet_projection_m2": round(cabinet_proj_m2, 2),
        "demolished_wall_count": len(scene.demolished_walls),
        "new_wall_count": len(scene.variant.new_walls),
        "quotation_summary": quotation_summary,
        "rooms": room_rows,
        "items": item_rows,
    }
    if mep_res is not None:
        bom_data["mep_quantities"] = mep_res[0]

    json_path = out_dir / "bom.json"
    json_path.write_text(json.dumps(bom_data, ensure_ascii=False, indent=2), encoding="utf-8")

    csv_path = out_dir / "bom.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Section", "ID", "Name", "Category/Material", "Room", "W_mm", "D_mm", "H_mm", "Area_m2"])
        for rr in room_rows:
            writer.writerow(
                ["ROOM_FLOOR", rr["room_id"], rr["room_name"], rr["floor_material"], rr["room_id"], "", "", "", rr["floor_area_m2"]]
            )
        for ir in item_rows:
            writer.writerow(
                [
                    "ITEM", ir["id"], ir["name"], ir["category"], ir["room_id"],
                    ir["width_mm"], ir["depth_mm"], ir["height_mm"], ir["cabinet_projection_m2"] or "",
                ]
            )

    quot_csv_path = out_dir / "bom_quotation.csv"
    quot_rows = [
        ("定制木作投影面积", "millwork_projection_m2", quotation_summary["millwork_projection_m2"], "㎡", "衣柜+定制柜立面投影"),
        ("定制木作预估展开面积", "millwork_unfolded_est_m2", quotation_summary["millwork_unfolded_est_m2"], "㎡", "深衣柜×2.85 / 常规柜×2.45 / 薄柜×1.95"),
        ("台面石材延米", "stone_countertop_linear_m", quotation_summary["stone_countertop_linear_m"], "m", "橱柜/水吧/餐边柜/浴室柜台面"),
        ("干区木地板含损耗", "dry_wood_floor_with_waste_m2", quotation_summary["dry_wood_floor_with_waste_m2"], "㎡", "净面积×1.08 (8%损耗)"),
        ("湿区地砖含损耗", "wet_tile_floor_with_waste_m2", quotation_summary["wet_tile_floor_with_waste_m2"], "㎡", "净面积×1.10 (10%损耗)"),
        ("石膏板吊顶面积", "ceiling_soffit_m2", quotation_summary["ceiling_soffit_m2"], "㎡", "跌级边吊+平顶投影面积"),
        ("灯槽LED灯带延米", "cove_led_strip_linear_m", quotation_summary["cove_led_strip_linear_m"], "m", "回光灯槽单圈周长"),
        ("全屋防眩筒灯数量", "downlight_count", quotation_summary["downlight_count"], "盏", "按吊顶回路自动排布"),
        ("全屋踢脚线延米", "skirting_linear_m", quotation_summary["skirting_linear_m"], "m", "扣除门洞与落地柜体净长"),
        ("室内门及移门樘数", "interior_door_count", quotation_summary["interior_door_count"], "樘", "含平开门与移门"),
    ]
    with quot_csv_path.open("w", newline="", encoding="utf-8-sig") as qfh:
        qwriter = csv.writer(qfh)
        qwriter.writerow(["Item", "Key", "Quantity", "Unit", "Notes"])
        for r in quot_rows:
            qwriter.writerow(list(r))

    mep_csv_path: Path | None = None
    if mep_res is not None:
        mep_csv_path = out_dir / "bom_mep.csv"
        with mep_csv_path.open("w", newline="", encoding="utf-8-sig") as mfh:
            mwriter = csv.writer(mfh)
            mwriter.writerow(["Item", "Key", "Quantity", "Unit", "Notes"])
            for mr in mep_res[1]:
                mwriter.writerow(list(mr))

    return {
        "bom_json": str(json_path),
        "bom_csv": str(csv_path),
        "bom_quotation_csv": str(quot_csv_path),
        "bom_mep_csv": str(mep_csv_path) if mep_csv_path else None,
        "total_room_floor_m2": bom_data["total_room_floor_m2"],
        "total_cabinet_projection_m2": bom_data["total_cabinet_projection_m2"],
        "quotation_summary": quotation_summary,
        "mep_quantities": mep_res[0] if mep_res is not None else None,
    }
