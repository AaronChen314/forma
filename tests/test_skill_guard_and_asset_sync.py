"""Tests for scripts/skill_guard.py (6 iron rules) and scripts/sync_open_assets.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_script_module(name: str, rel_path: str) -> ModuleType:
    script_path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_minimal_skill_repo(root: Path) -> None:
    """Create a minimal compliant skills/ tree under `root` for mutation testing."""
    prof_dir = root / "skills" / "profiles"
    prof_dir.mkdir(parents=True, exist_ok=True)
    (prof_dir / "render_workflow.json").write_text(
        json.dumps(
            {
                "profile": "render",
                "entry_skill": "render-workflow",
                "active_skills": ["render-workflow", "coarse-model-staging"],
            }
        ),
        encoding="utf-8",
    )

    rw_dir = root / "skills" / "render-workflow"
    rw_dir.mkdir(parents=True, exist_ok=True)
    (rw_dir / "SKILL.md").write_text(
        "---\n"
        "name: render-workflow\n"
        'description: "[效果图主链路] 10 步薄路由总纲。"\n'
        "---\n\n"
        "# Render Workflow\n"
        "读 [coarse-model-staging](../coarse-model-staging/SKILL.md)。\n",
        encoding="utf-8",
    )

    cm_dir = root / "skills" / "coarse-model-staging"
    (cm_dir / "references").mkdir(parents=True, exist_ok=True)
    (cm_dir / "references" / "cam_notes.md").write_text("# Camera Notes\n短小参考文件。\n", encoding="utf-8")
    (cm_dir / "SKILL.md").write_text(
        "---\n"
        "name: coarse-model-staging\n"
        'description: "[效果图主链路] 粗模与机位锁定规范。"\n'
        "---\n\n"
        "# Coarse Model Staging\n\n"
        "## 1. 边界声明\n- 能做：生成粗模。\n- 严禁：挂载高模。\n\n"
        "## 2. 输入协议\n- `state.json`\n\n"
        "## 3. 标准工具与 AI 自由发挥区\n- `forma shot-suite --mode coarse`\n\n"
        "## 4. 交付目标与验收标准\n- `cameras.json`\n\n"
        "## 5. 按需参考\n- [cam_notes.md](references/cam_notes.md)\n",
        encoding="utf-8",
    )

    eng_dir = root / "skills" / "mep-rules"
    eng_dir.mkdir(parents=True, exist_ok=True)
    (eng_dir / "SKILL.md").write_text(
        "---\n"
        "name: mep-rules\n"
        'description: "[工程深化专项·纯效果图流禁读] 水电深化规范。"\n'
        "---\n\n"
        "# MEP Rules\n",
        encoding="utf-8",
    )


def test_repo_passes_skill_guard_and_script_line_limits() -> None:
    guard_script = REPO_ROOT / "scripts" / "skill_guard.py"
    sync_script = REPO_ROOT / "scripts" / "sync_open_assets.py"
    assert len(guard_script.read_text(encoding="utf-8").splitlines()) <= 190
    assert len(sync_script.read_text(encoding="utf-8").splitlines()) <= 165

    proc = subprocess.run(
        [sys.executable, str(guard_script), str(REPO_ROOT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"skill_guard failed:\n{proc.stderr}\n{proc.stdout}"
    assert "[SKILL_GUARD PASS]" in proc.stdout


def test_skill_guard_rejects_numeric_prefix_and_bad_frontmatter(tmp_path: Path) -> None:
    _write_minimal_skill_repo(tmp_path)
    sg = _load_script_module("skill_guard_mod", "scripts/skill_guard.py")
    assert sg.run_skill_guard(tmp_path) == []

    bad_dir = tmp_path / "skills" / "01-foo"
    bad_dir.mkdir(parents=True)
    (bad_dir / "SKILL.md").write_text(
        "---\nname: 01-foo\ndescription: 无作用域前缀且带数字序号的违规技能\n---\n# Bad\n",
        encoding="utf-8",
    )
    violations = sg.run_skill_guard(tmp_path)
    joined = "\n".join(violations)
    assert "numeric prefix forbidden" in joined
    assert "scope tag" in joined


def test_skill_guard_rejects_over_80_lines_and_over_100_line_ref(tmp_path: Path) -> None:
    _write_minimal_skill_repo(tmp_path)
    sg = _load_script_module("skill_guard_mod", "scripts/skill_guard.py")

    cm_md = tmp_path / "skills" / "coarse-model-staging" / "SKILL.md"
    cm_md.write_text(cm_md.read_text(encoding="utf-8") + ("\n- 填充行" * 70), encoding="utf-8")
    ref_md = tmp_path / "skills" / "coarse-model-staging" / "references" / "cam_notes.md"
    ref_md.write_text("\n".join(f"line {i}" for i in range(105)), encoding="utf-8")

    joined = "\n".join(sg.run_skill_guard(tmp_path))
    assert "limit 80" in joined
    assert "limit 100" in joined


def test_skill_guard_rejects_missing_sections_and_missing_boundary_keywords(tmp_path: Path) -> None:
    _write_minimal_skill_repo(tmp_path)
    sg = _load_script_module("skill_guard_mod", "scripts/skill_guard.py")

    cm_md = tmp_path / "skills" / "coarse-model-staging" / "SKILL.md"
    cm_md.write_text(
        "---\n"
        "name: coarse-model-staging\n"
        'description: "[效果图主链路] 缺章节测试。"\n'
        "---\n\n"
        "## 1. 边界声明\n- 只有能做，没有禁止词。\n\n"
        "## 2. 输入协议\n- 输入\n\n"
        "## 3. 标准作业\n- 作业\n",
        encoding="utf-8",
    )
    joined = "\n".join(sg.run_skill_guard(tmp_path))
    assert "missing required section heading '## 4. 交付目标与验收标准'" in joined
    assert "must contain both '能做' and '严禁'" in joined


def test_skill_guard_rejects_cross_boundary_links_dead_links_and_legacy_sculta(tmp_path: Path) -> None:
    _write_minimal_skill_repo(tmp_path)
    sg = _load_script_module("skill_guard_mod", "scripts/skill_guard.py")

    rw_md = tmp_path / "skills" / "render-workflow" / "SKILL.md"
    rw_md.write_text(
        rw_md.read_text(encoding="utf-8")
        + "\n跨界误链 [mep](../mep-rules/SKILL.md) 与死链 [ghost](references/not_here.md)。\n",
        encoding="utf-8",
    )
    eng_md = tmp_path / "skills" / "mep-rules" / "SKILL.md"
    eng_md.write_text(eng_md.read_text(encoding="utf-8") + "\n旧命令 forma clay-build 与 Sculta 残留。\n", encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "skill_guard.py"), str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "links to non-active skill 'mep-rules'" in proc.stderr
    assert "broken relative link 'references/not_here.md'" in proc.stderr
    assert "forbidden legacy term 'clay-build'" in proc.stderr
    assert "forbidden legacy term 'Sculta'" in proc.stderr


def test_skill_guard_rejects_missing_profile_skill(tmp_path: Path) -> None:
    _write_minimal_skill_repo(tmp_path)
    sg = _load_script_module("skill_guard_mod", "scripts/skill_guard.py")
    pf = tmp_path / "skills" / "profiles" / "render_workflow.json"
    pf.write_text(
        json.dumps({"profile": "render", "entry_skill": "render-workflow", "active_skills": ["render-workflow", "ghost-skill"]}),
        encoding="utf-8",
    )
    joined = "\n".join(sg.run_skill_guard(tmp_path))
    assert "profile references missing skill 'ghost-skill'" in joined


def test_sync_open_assets_dry_run_and_mocked_pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sync_script = REPO_ROOT / "scripts" / "sync_open_assets.py"
    proc = subprocess.run(
        [sys.executable, str(sync_script), "--dry-run", "--source", "polyhaven", "--limit-per-cat", "2", "--register"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["dry_run"] is True
    assert payload["planned_categories"] == 10
    assert payload["planned_max_assets"] == 20
    assert payload["will_register"] is True

    mod = _load_script_module("sync_open_assets_mod", "scripts/sync_open_assets.py")
    custom_manifest = tmp_path / "seeds.json"
    custom_manifest.write_text(
        json.dumps([{"key": "round_dining_table", "label": "圆餐桌", "query": "round table", "registry_category": "table", "size_mm": [1300, 1300, 750], "preserve_xy_aspect": True, "tags": ["verified"]}]),
        encoding="utf-8",
    )
    registered_calls: list[str] = []

    monkeypatch.setattr(mod, "search_models", lambda q, source="all", limit=2: [{"ref": "polyhaven:wooden_table_01", "source": "polyhaven", "id": "wooden_table_01"}])

    def _fake_dl(ref: str, dest: Path) -> Path:
        dest.mkdir(parents=True, exist_ok=True)
        p = dest / "raw.glb"
        p.write_bytes(b"glTF")
        return p

    def _fake_prep(src: Path, aid: str, size_mm: tuple[float, float, float], out_dir: Path, **kw: object) -> dict[str, object]:
        adir = out_dir / aid
        adir.mkdir(parents=True, exist_ok=True)
        glb = adir / f"{aid}_norm.glb"
        glb.write_bytes(b"glTF")
        return {"ok": True, "normalized_glb": str(glb)}

    def _fake_reg(adir: Path, *, category: str, **kw: object) -> dict[str, object]:
        registered_calls.append(f"{adir.name}:{category}")
        return {"ok": True}

    monkeypatch.setattr(mod, "download_catalog_model", _fake_dl)
    monkeypatch.setattr(mod, "prep_asset", _fake_prep)
    monkeypatch.setattr(mod, "register_verified_asset", _fake_reg)

    seeds = mod.load_seeds(custom_manifest, "round_dining_table")
    res = mod.sync_assets(seeds, source="polyhaven", limit_per_cat=1, out_dir=tmp_path / "stage", library_dir=tmp_path / "lib", register=True, dry_run=False)
    assert res["ok"] is True
    assert res["synced_count"] == 1
    assert registered_calls == ["os_round_dining_table_ph_wooden_table:table"]
