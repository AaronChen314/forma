"""Cross-repo contract helpers: v0.3.0 version handshake, envelope I/O, and JSON Schema export."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from forma import __version__
from forma.schema import BaseShell, VariantState

ExitKind = Literal["ok", "domain_rejection", "operator_crash"]


class DomainRejectionError(Exception):
    """Expected business/input validation rejection mapped to exit code 1."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        entity_id: str | None = None,
        diagnostics: list[dict[str, object]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.entity_id = entity_id
        self.diagnostics = diagnostics or [
            {"code": code, "entity_id": entity_id, "message": message}
        ]


class SolveCheckSummarySchema(BaseModel):
    """Thin JSON Schema model consumed by domus::FormaCliEnvelope<SolveCheckSummary>."""

    error_count: int
    warning_count: int
    blocking_codes: list[str]


def is_oda_disabled() -> bool:
    """Return True when FORMA_DISABLE_ODA=1 is enforced in the current environment."""
    return os.environ.get("FORMA_DISABLE_ODA", "").strip() == "1"


def _repo_or_bundled_root() -> Path:
    bundled = Path(__file__).resolve().parent / "_bundled"
    if (bundled / "skills").is_dir():
        return bundled
    return Path(__file__).resolve().parents[2]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_dir(root: Path) -> str:
    if not root.is_dir():
        return _sha256_bytes(b"")
    h = hashlib.sha256()
    files = sorted(
        p for p in root.rglob("*")
        if p.is_file()
        and "__pycache__" not in p.parts
        and p.name != ".DS_Store"
        and p.suffix != ".pyc"
    )
    for fp in files:
        rel = fp.relative_to(root).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(fp.read_bytes())
        h.update(b"\x00")
    return h.hexdigest()


def _parse_semver(ver: str) -> list[int]:
    parts = [p.split("-", 1)[0].split("+", 1)[0] for p in ver.strip().split(".")]
    nums: list[int] = []
    for p in parts[:3]:
        nums.append(int(p) if p.isdigit() else 0)
    while len(nums) < 3:
        nums.append(0)
    return nums


def export_json_schema() -> dict[str, object]:
    """Export JSON Schema (draft 2020-12) covering BaseShell, VariantState, and SolveCheckSummary."""
    base_schema = BaseShell.model_json_schema()
    var_schema = VariantState.model_json_schema()
    solve_schema = SolveCheckSummarySchema.model_json_schema()

    defs: dict[str, object] = {}
    for src in (base_schema, var_schema, solve_schema):
        if isinstance(src.get("$defs"), dict):
            defs.update(src.pop("$defs"))

    point_pair = {
        "type": "array",
        "prefixItems": [{"type": "number"}, {"type": "number"}],
        "items": False,
        "minItems": 2,
        "maxItems": 2,
    }
    common_thin_props: dict[str, object] = {
        "outer_ring_mm": {"type": "array", "items": point_pair},
        "outer_area_mm2": {"type": "number"},
        "room_areas_mm2": {"type": "array", "items": {"type": "number"}},
        "wall_footprint_mm2": {"type": "number"},
        "void_and_shaft_area_mm2": {"type": "number", "default": 0.0},
    }

    base_props = base_schema.setdefault("properties", {})
    assert isinstance(base_props, dict)
    base_props.update({
        **common_thin_props,
        "load_bearing_wall_ids": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
    })
    base_schema["title"] = "BaseShell"

    var_props = var_schema.setdefault("properties", {})
    assert isinstance(var_props, dict)
    var_props.update({
        "ceiling_height_mm": {"type": "number"},
        **common_thin_props,
        "preserved_load_bearing_wall_ids": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
        "partition_wall_ids": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
    })
    var_schema["title"] = "VariantState"

    solve_schema["title"] = "SolveCheckSummary"
    defs["BaseShell"] = base_schema
    defs["VariantState"] = var_schema
    defs["SolveCheckSummary"] = solve_schema

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://forma.local/schema/v0.3.0.json",
        "title": "FormaContractSchemas",
        "schema_version": "1.0",
        "$defs": defs,
    }


def compute_version_info() -> dict[str, object]:
    """Compute FormaCliVersionInfo handshake payload matching domus::FormaCliVersionInfo."""
    root = _repo_or_bundled_root()
    schema_bytes = json.dumps(
        export_json_schema(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    skills_sha = _sha256_dir(root / "skills")

    assets_idx = root / "assets_library" / "index.json"
    if not assets_idx.is_file():
        env_lib = os.environ.get("FORMA_ASSETS_LIBRARY")
        if env_lib:
            assets_idx = Path(env_lib).expanduser() / "index.json"
    assets_sha = _sha256_bytes(assets_idx.read_bytes()) if assets_idx.is_file() else _sha256_bytes(b"")

    return {
        "package": "forma",
        "semver": _parse_semver(__version__),
        "schema_version": "1.0",
        "schema_sha256": _sha256_bytes(schema_bytes),
        "bundled_skills_sha256": skills_sha,
        "assets_manifest_sha": assets_sha,
        "oda_disabled": is_oda_disabled(),
    }


def build_envelope(
    *,
    ok: bool,
    exit_kind: ExitKind,
    data: dict[str, object] | None,
    diagnostics: list[dict[str, object]] | None,
    started_monotonic: float,
) -> dict[str, object]:
    """Construct canonical FormaCliEnvelope JSON object."""
    elapsed_ms = max(0, int(round((time.monotonic() - started_monotonic) * 1000.0)))
    return {
        "ok": ok,
        "exit_kind": exit_kind,
        "data": data,
        "diagnostics": diagnostics or [],
        "elapsed_ms": elapsed_ms,
    }


def write_envelope(envelope_path: Path | None, envelope: dict[str, object]) -> None:
    """Persist envelope JSON atomically to `--envelope-file` path if provided."""
    if envelope_path is None:
        return
    envelope_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = envelope_path.with_name(f".{envelope_path.name}.{os.getpid()}.tmp")
    tmp_path.write_text(json.dumps(envelope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, envelope_path)


def extract_envelope_arg(argv: list[str]) -> tuple[list[str], Path | None]:
    """Strip `--envelope-file <path>` (or `=<path>`) from argv regardless of position."""
    cleaned: list[str] = []
    env_path: Path | None = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--envelope-file":
            if i + 1 >= len(argv):
                raise ValueError("--envelope-file requires a file path argument")
            env_path = Path(argv[i + 1])
            i += 2
            continue
        if tok.startswith("--envelope-file="):
            env_path = Path(tok.split("=", 1)[1])
            i += 1
            continue
        cleaned.append(tok)
        i += 1
    return cleaned, env_path
