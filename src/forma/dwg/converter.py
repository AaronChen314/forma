"""CAD DWG->DXF converter resolution (ODAFileConverter first, dwg2dxf fallback) with MD5 cache."""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


from forma.envelope import DomainRejectionError, is_oda_disabled

MAX_DXF_BYTES = 20 * 1024 * 1024
MAX_DXF_LINES = 4_000_000
MAX_HATCH_POINTS = 50_000
MAX_MINSERT_CELLS = 500
DWG2DXF_TIMEOUT_SEC = 15
_VALID_DWG_HEADERS = {f"AC10{v}".encode("ascii") for v in range(12, 33)}
_LEGACY_DWG_HEADERS = {b"MC0.0", b"AC1.2", b"AC1.4", b"AC1.5", b"AC2.1", b"AC1002", b"AC1003", b"AC1004", b"AC1006", b"AC1009"}


def validate_dwg_header(input_path: Path) -> str:
    """Validate 6-byte DWG version magic (AC1012..AC1032) and reject DRM/legacy files loudly."""
    with input_path.open("rb") as fh:
        magic = fh.read(6)
    if magic in _VALID_DWG_HEADERS:
        return magic.decode("ascii")
    if magic in _LEGACY_DWG_HEADERS or magic[:5] in _LEGACY_DWG_HEADERS:
        raise DomainRejectionError(
            "DWG_LEGACY_UNSUPPORTED",
            f"Unsupported legacy DWG version {magic!r} in {input_path.name}; please re-save as R2013 DXF",
            entity_id=input_path.name,
        )
    raise DomainRejectionError(
        "DWG_DRM_ENCRYPTED",
        f"Invalid or DRM-encrypted DWG header {magic!r} in {input_path.name}",
        entity_id=input_path.name,
    )


def scan_dxf_stream_hazards(dxf_path: Path) -> dict[str, int]:
    """O(1)-memory streaming pre-scan blocking oversized DXFs, giant HATCH loops, and MINSERT bombs."""
    size_bytes = dxf_path.stat().st_size
    if size_bytes > MAX_DXF_BYTES:
        raise DomainRejectionError(
            "DXF_STREAM_OVERSIZE",
            f"DXF size {size_bytes} bytes exceeds limit {MAX_DXF_BYTES} bytes for {dxf_path.name}",
            entity_id=dxf_path.name,
        )
    line_count = 0
    current_ent = ""
    hatch_pts = 0
    ins_rows, ins_cols = 1, 1
    max_hatch_seen, max_minsert_seen = 0, 1

    def _flush_entity() -> None:
        nonlocal max_hatch_seen, max_minsert_seen
        if current_ent == "HATCH":
            if hatch_pts > max_hatch_seen:
                max_hatch_seen = hatch_pts
            if hatch_pts > MAX_HATCH_POINTS:
                raise DomainRejectionError(
                    "DXF_STREAM_OVERSIZE",
                    f"Single HATCH has {hatch_pts} boundary points (limit {MAX_HATCH_POINTS}) in {dxf_path.name}",
                    entity_id=dxf_path.name,
                )
        elif current_ent == "INSERT":
            cells = max(1, ins_rows) * max(1, ins_cols)
            if cells > max_minsert_seen:
                max_minsert_seen = cells
            if cells > MAX_MINSERT_CELLS:
                raise DomainRejectionError(
                    "DXF_STREAM_OVERSIZE",
                    f"MINSERT array {ins_rows}x{ins_cols}={cells} exceeds limit {MAX_MINSERT_CELLS} in {dxf_path.name}",
                    entity_id=dxf_path.name,
                )

    with dxf_path.open("r", encoding="utf-8", errors="replace") as fh:
        while True:
            code_line = fh.readline()
            if not code_line:
                break
            val_line = fh.readline()
            line_count += 2 if val_line else 1
            if line_count > MAX_DXF_LINES:
                raise DomainRejectionError(
                    "DXF_STREAM_OVERSIZE",
                    f"DXF exceeds {MAX_DXF_LINES} lines in {dxf_path.name}",
                    entity_id=dxf_path.name,
                )
            code = code_line.strip()
            val = val_line.strip()
            if code == "0":
                _flush_entity()
                current_ent = val.upper()
                hatch_pts = 0
                ins_rows, ins_cols = 1, 1
            elif current_ent == "HATCH":
                if code == "10":
                    hatch_pts += 1
                elif code == "93" and val.isdigit() and int(val) > MAX_HATCH_POINTS:
                    hatch_pts = int(val)
            elif current_ent == "INSERT":
                if code == "70" and val.isdigit():
                    ins_cols = max(1, int(val))
                elif code == "71" and val.isdigit():
                    ins_rows = max(1, int(val))
        _flush_entity()

    return {"size_bytes": size_bytes, "line_count": line_count, "max_hatch_points": max_hatch_seen, "max_minsert_cells": max_minsert_seen}


def find_oda_converter() -> str | None:
    """Locate ODAFileConverter binary across macOS, Windows, and Linux PATH."""
    if is_oda_disabled():
        return None
    found = shutil.which("ODAFileConverter")
    if found:
        return found
    mac_app = Path("/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter")
    if mac_app.exists():
        return str(mac_app)
    if sys.platform == "win32":
        for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
            root = os.environ.get(env_key)
            if not root:
                continue
            oda_dir = Path(root) / "ODA"
            if oda_dir.exists():
                for exe in sorted(oda_dir.glob("ODAFileConverter*/ODAFileConverter.exe")):
                    return str(exe)
    return None


def oda_install_hint() -> str:
    """Return platform- and architecture-specific ODA File Converter installation guidance."""
    arch = platform.machine().lower()
    url = "https://www.opendesign.com/guestfiles/oda_file_converter"
    if sys.platform == "darwin":
        flavor = "macOS Apple Silicon (arm64)" if "arm" in arch or "aarch64" in arch else "macOS Intel (x64)"
        return f"[{flavor}] Download .dmg from {url} and drag ODAFileConverter.app into /Applications/"
    if sys.platform == "win32":
        return f"[Windows {arch or 'x64'}] Download .msi from {url} and install under C:\\Program Files\\ODA\\"
    return f"[Linux {arch or 'x64'}] Download .deb / .rpm / .AppImage from {url} and add ODAFileConverter to PATH"


def blender_install_hint() -> str:
    """Return platform-specific Blender 4.2 LTS installation guidance."""
    arch = platform.machine().lower()
    url = "https://www.blender.org/download/"
    if sys.platform == "darwin":
        flavor = "macOS Apple Silicon (arm64)" if "arm" in arch else "macOS Intel (x64)"
        return f"[{flavor}] Download Blender 4.2 LTS .dmg from {url} and drag Blender.app into /Applications/"
    if sys.platform == "win32":
        return f"[Windows {arch or 'x64'}] Install Blender 4.2 LTS from {url} and add blender.exe to PATH"
    return f"[Linux {arch or 'x64'}] Install Blender 4.2 LTS from {url} (or snap/apt) and ensure 'blender' is on PATH"


def _file_md5_hex(path: Path) -> str:
    """Compute streaming MD5 hex digest of a file without loading it all into memory."""
    digest = hashlib.md5()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _lookup_dxf_cache(md5_hex: str, tag: str, input_path: Path, work_dir: Path) -> Path | None:
    fname = f"{md5_hex}.{tag}.dxf"
    for cache_dir in (input_path.resolve().parent / "_cache", work_dir / "_cache"):
        cand = cache_dir / fname
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    return None


def _write_to_cache_dir(src_dxf: Path, cache_dir: Path, fname: str) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_dir / f".{fname}.{os.getpid()}.tmp"
    dst_path = cache_dir / fname
    try:
        shutil.copy2(src_dxf, tmp_path)
        os.replace(tmp_path, dst_path)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise
    src_dxf.unlink(missing_ok=True)
    return dst_path


def _store_dxf_cache(src_dxf: Path, md5_hex: str, tag: str, input_path: Path, work_dir: Path) -> Path:
    fname = f"{md5_hex}.{tag}.dxf"
    try:
        return _write_to_cache_dir(src_dxf, input_path.resolve().parent / "_cache", fname)
    except OSError:
        return _write_to_cache_dir(src_dxf, work_dir / "_cache", fname)


def _run_oda_convert(oda_bin: str, input_path: Path, work_dir: Path, log_dir: Path | None) -> Path:
    oda_stage = work_dir / "_oda_stage"
    if oda_stage.exists():
        shutil.rmtree(oda_stage)
    oda_stage.mkdir(parents=True, exist_ok=True)
    staged_dxf = oda_stage / f"{input_path.stem}.dxf"
    final_dxf = work_dir / f"{input_path.stem}.oda.dxf"

    # Audit="0" is mandatory: Audit="1" corrupts GBK Chinese layer names into $TD_AUDIT_GENERATED_(...)
    cmd = [oda_bin, str(input_path.parent), str(oda_stage), "ACAD2018", "DXF", "0", "0", input_path.name]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "oda.log").write_text(
            f"cmd: {' '.join(cmd)}\nrc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}\n",
            encoding="utf-8",
        )
    if proc.returncode != 0 or not staged_dxf.exists():
        raise RuntimeError(f"ODAFileConverter failed on {input_path} (rc={proc.returncode}): {proc.stderr.strip()}")
    if final_dxf.exists():
        final_dxf.unlink()
    shutil.move(str(staged_dxf), str(final_dxf))
    shutil.rmtree(oda_stage, ignore_errors=True)
    return final_dxf


def ensure_dxf(
    input_path: Path,
    work_dir: Path,
    log_dir: Path | None = None,
) -> tuple[Path, str, str | None]:
    """Return `(dxf_path, converter_used, warning)` honoring FORMA_DISABLE_ODA=1 and hazard pre-scans."""
    if not input_path.exists():
        raise FileNotFoundError(f"CAD input file not found: {input_path}")
    ext = input_path.suffix.lower()
    if ext == ".dxf":
        scan_dxf_stream_hazards(input_path)
        return (input_path, "dxf_direct", None)
    if ext != ".dwg":
        raise ValueError(f"Unsupported CAD extension '{input_path.suffix}' for {input_path}")

    validate_dwg_header(input_path)
    md5_hex = _file_md5_hex(input_path)
    oda_disabled = is_oda_disabled()
    if not oda_disabled:
        oda_bin = find_oda_converter()
        if oda_bin:
            cached = _lookup_dxf_cache(md5_hex, "oda", input_path, work_dir)
            if cached is not None:
                return (cached, "oda", None)
            work_dir.mkdir(parents=True, exist_ok=True)
            converted = _run_oda_convert(oda_bin, input_path, work_dir, log_dir)
            return (_store_dxf_cache(converted, md5_hex, "oda", input_path, work_dir), "oda", None)
        cached_oda = _lookup_dxf_cache(md5_hex, "oda", input_path, work_dir)
        if cached_oda is not None:
            return (cached_oda, "oda", None)

    dwg2dxf_bin = shutil.which("dwg2dxf")
    libre_warn = (
        "ODA disabled by FORMA_DISABLE_ODA=1; using dwg2dxf."
        if oda_disabled
        else "ODAFileConverter not found; fell back to dwg2dxf which drops AutoCAD dynamic blocks. " + oda_install_hint()
    )
    cached_libre = _lookup_dxf_cache(md5_hex, "libredwg", input_path, work_dir)
    if cached_libre is not None:
        return (cached_libre, "dwg2dxf", libre_warn)

    if dwg2dxf_bin:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dxf = work_dir / f"{input_path.stem}.libredwg.dxf"
        if out_dxf.exists():
            out_dxf.unlink()
        try:
            proc = subprocess.run(
                [dwg2dxf_bin, "-y", "-o", str(out_dxf), str(input_path)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=DWG2DXF_TIMEOUT_SEC,
            )
        except subprocess.TimeoutExpired as exc:
            raise DomainRejectionError(
                "DWG_CONVERSION_TIMEOUT",
                f"dwg2dxf timed out after {DWG2DXF_TIMEOUT_SEC}s on {input_path.name}",
                entity_id=input_path.name,
            ) from exc
        if log_dir is not None:
            log_dir.mkdir(parents=True, exist_ok=True)
            (log_dir / "dwg2dxf.log").write_text(
                f"cmd: {dwg2dxf_bin} -y -o {out_dxf} {input_path}\n"
                f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}\n",
                encoding="utf-8",
            )
        if proc.returncode == 0 and out_dxf.exists() and out_dxf.stat().st_size > 0:
            return (_store_dxf_cache(out_dxf, md5_hex, "libredwg", input_path, work_dir), "dwg2dxf", libre_warn)
        raise RuntimeError(f"dwg2dxf failed on {input_path} (rc={proc.returncode}): {proc.stderr.strip()}")

    hint = "dwg2dxf is required when FORMA_DISABLE_ODA=1." if oda_disabled else oda_install_hint()
    raise RuntimeError(f"Cannot convert '{input_path}' to DXF: {hint}")
