"""CAD DWG->DXF converter resolution (ODAFileConverter first, dwg2dxf fallback) with MD5 cache."""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


def find_oda_converter() -> str | None:
    """Locate ODAFileConverter binary across macOS, Windows, and Linux PATH."""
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
    """Return `(dxf_path, converter_used, warning)` preferring ODAFileConverter with persistent MD5 cache."""
    if not input_path.exists():
        raise FileNotFoundError(f"CAD input file not found: {input_path}")
    ext = input_path.suffix.lower()
    if ext == ".dxf":
        return (input_path, "dxf_direct", None)
    if ext != ".dwg":
        raise ValueError(f"Unsupported CAD extension '{input_path.suffix}' for {input_path}")

    md5_hex = _file_md5_hex(input_path)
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
        "ODAFileConverter not found; fell back to dwg2dxf which drops AutoCAD dynamic blocks. "
        + oda_install_hint()
    )
    cached_libre = _lookup_dxf_cache(md5_hex, "libredwg", input_path, work_dir)
    if cached_libre is not None:
        return (cached_libre, "dwg2dxf", libre_warn)

    if dwg2dxf_bin:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dxf = work_dir / f"{input_path.stem}.libredwg.dxf"
        if out_dxf.exists():
            out_dxf.unlink()
        proc = subprocess.run(
            [dwg2dxf_bin, "-y", "-o", str(out_dxf), str(input_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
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

    raise RuntimeError(
        f"Cannot convert '{input_path}' to DXF: neither ODAFileConverter nor dwg2dxf is installed. "
        + oda_install_hint()
    )
