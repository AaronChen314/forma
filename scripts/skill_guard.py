"""Skill specification and boundary guard for homedesign-kit (6 iron rules)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

NUMERIC_PREFIX_RE = re.compile(r"^\d+[-_]")
SCOPE_TAG_RE = re.compile(r"^\[[^\[\]]+\]")
INLINE_CODE_RE = re.compile(r"(`+)([^`]*?)\1")
MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
LEGACY_RE = re.compile(r"sculta|clay-build", re.IGNORECASE)
EXTERNAL_SCHEMES = ("http://", "https://", "mailto:", "file://", "conversation://")
REQUIRED_H2_PREFIXES = (
    "## 1. 边界声明",
    "## 2. 输入协议",
    "## 3. 标准",
    "## 4. 交付目标与验收标准",
)


def _parse_frontmatter(text: str) -> tuple[dict[str, str] | None, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text
    end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end_idx is None:
        return None, text
    meta: dict[str, str] = {}
    for raw in lines[1:end_idx]:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, val = stripped.split(":", 1)
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
            val = val[1:-1]
        meta[key.strip()] = val
    return meta, "\n".join(lines[end_idx + 1 :])


def _iter_non_fenced_lines(text: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append((lineno, line))
    return out


def _check_five_sections(path: Path, body: str) -> list[str]:
    violations: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    for _, line in _iter_non_fenced_lines(body):
        if line.startswith("## ") and not line.startswith("### "):
            sections.append((line.strip(), []))
        elif sections:
            sections[-1][1].append(line)

    headings = [h for h, _ in sections]
    for prefix in REQUIRED_H2_PREFIXES:
        if not any(h.startswith(prefix) for h in headings):
            violations.append(f"{path}: missing required section heading '{prefix}'")

    for h, sec_lines in sections:
        if h.startswith("## 1. 边界声明"):
            sec_text = "\n".join(sec_lines)
            if "能做" not in sec_text or "严禁" not in sec_text:
                violations.append(f"{path}: '## 1. 边界声明' must contain both '能做' and '严禁'")
    return violations


def run_skill_guard(repo_root: Path) -> list[str]:
    """Validate all skills and profiles under `repo_root / 'skills'`."""
    skills_dir = (repo_root / "skills").resolve()
    if not skills_dir.is_dir():
        raise FileNotFoundError(f"Skills directory not found: {skills_dir}")

    violations: list[str] = []
    profiles_dir = skills_dir / "profiles"
    profile_files = sorted(profiles_dir.glob("*.json")) if profiles_dir.is_dir() else []
    if not profile_files:
        violations.append(f"{profiles_dir}: expected at least one profile JSON")

    render_active: set[str] = set()
    render_entry = "render-workflow"
    for pf in profile_files:
        data = json.loads(pf.read_text(encoding="utf-8"))
        entry = str(data.get("entry_skill") or "").strip()
        active = [str(s).strip() for s in data.get("active_skills", []) if str(s).strip()]
        for sname in ([entry] if entry else []) + active:
            if not (skills_dir / sname / "SKILL.md").is_file():
                violations.append(f"{pf}: profile references missing skill '{sname}'")
        if pf.name == "render_workflow.json":
            render_active = set(active)
            render_entry = entry or render_entry

    skill_dirs = sorted(d for d in skills_dir.iterdir() if d.is_dir() and d.name != "profiles" and not d.name.startswith("."))
    for sdir in skill_dirs:
        if NUMERIC_PREFIX_RE.match(sdir.name):
            violations.append(f"{sdir}: numeric prefix forbidden in skill directory '{sdir.name}'")
        skill_md = sdir / "SKILL.md"
        if not skill_md.is_file():
            violations.append(f"{sdir}: missing SKILL.md")
            continue
        text = skill_md.read_text(encoding="utf-8")
        lines = text.splitlines()
        meta, body = _parse_frontmatter(text)
        if meta is None or "name" not in meta or "description" not in meta:
            violations.append(f"{skill_md}: missing YAML frontmatter 'name' or 'description'")
        else:
            name, desc = meta["name"], meta["description"]
            if NUMERIC_PREFIX_RE.match(name):
                violations.append(f"{skill_md}: numeric prefix forbidden in frontmatter name '{name}'")
            if name != sdir.name:
                violations.append(f"{skill_md}: frontmatter name '{name}' != directory '{sdir.name}'")
            if len(desc) > 120:
                violations.append(f"{skill_md}: description length {len(desc)} exceeds 120 chars")
            if not SCOPE_TAG_RE.match(desc):
                violations.append(f"{skill_md}: description must start with '[...]' scope tag")

        if sdir.name in render_active:
            if len(lines) > 80:
                violations.append(f"{skill_md}: active SKILL.md has {len(lines)} lines (limit 80)")
            if len(text) > 2500:
                violations.append(f"{skill_md}: active SKILL.md has {len(text)} chars (limit 2500)")
            if sdir.name != render_entry:
                violations.extend(_check_five_sections(skill_md, body))

    for md_path in sorted(skills_dir.rglob("*.md")):
        rel_parts = md_path.relative_to(skills_dir).parts
        owner_skill = rel_parts[0] if len(rel_parts) > 1 else ""
        raw_text = md_path.read_text(encoding="utf-8")
        raw_lines = raw_text.splitlines()
        if owner_skill in render_active and md_path.name != "SKILL.md" and len(raw_lines) > 100:
            violations.append(f"{md_path}: active reference file has {len(raw_lines)} lines (limit 100)")

        for lineno, line in enumerate(raw_lines, 1):
            for hit in LEGACY_RE.finditer(line):
                violations.append(f"{md_path}:{lineno}: forbidden legacy term '{hit.group(0)}'")

        for lineno, line in _iter_non_fenced_lines(raw_text):
            cleaned = INLINE_CODE_RE.sub("", line)
            for match in MD_LINK_RE.finditer(cleaned):
                target_raw = match.group(1).strip().split()[0] if match.group(1).strip() else ""
                if not target_raw or target_raw.startswith(EXTERNAL_SCHEMES) or target_raw.startswith("#"):
                    continue
                rel_target = target_raw.split("#", 1)[0].strip()
                if not rel_target:
                    continue
                resolved = (md_path.parent / rel_target).resolve()
                if not resolved.exists():
                    violations.append(f"{md_path}:{lineno}: broken relative link '{target_raw}'")
                    continue
                if owner_skill in render_active and resolved.is_relative_to(skills_dir):
                    dst_skill = resolved.relative_to(skills_dir).parts[0]
                    if dst_skill != "profiles" and dst_skill not in render_active:
                        violations.append(
                            f"{md_path}:{lineno}: active skill '{owner_skill}' links to non-active skill '{dst_skill}' ('{target_raw}')"
                        )
    return violations


def main() -> int:
    repo_root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    violations = run_skill_guard(repo_root)
    if violations:
        for item in violations:
            print(f"[SKILL_GUARD FAIL] {item}", file=sys.stderr)
        return 1
    md_count = len(list((repo_root / "skills").rglob("*.md")))
    print(f"[SKILL_GUARD PASS] Checked {md_count} markdown files under {repo_root / 'skills'}: 0 violations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
