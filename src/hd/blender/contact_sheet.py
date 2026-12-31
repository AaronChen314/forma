"""Deterministic 3-tier contact-sheet compositor (PIL -> rsvg-convert/sips -> standalone SVG)."""

from __future__ import annotations

from html import escape
import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

_MIME_BY_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml"}


def _has_pil() -> bool:
    return importlib.util.find_spec("PIL") is not None


def _resolve_inputs(inputs: Path | list[Path], out_dir: Path | None, prefix: str) -> tuple[list[Path], Path]:
    if isinstance(inputs, (str, Path)):
        src = Path(inputs)
        if not src.exists():
            raise FileNotFoundError(f"Contact sheet input path not found: {src}")
        if src.is_dir():
            files = sorted(p for p in src.iterdir() if p.is_file() and p.suffix.lower() in _MIME_BY_EXT and not p.name.startswith((prefix, "_qa_")))
            return files, (Path(out_dir) if out_dir is not None else src)
        return [src], (Path(out_dir) if out_dir is not None else src.parent)
    files: list[Path] = []
    for raw in inputs:
        fp = Path(raw)
        if not fp.is_file():
            raise FileNotFoundError(f"Contact sheet input file not found: {fp}")
        files.append(fp)
    if out_dir is not None:
        return files, Path(out_dir)
    if not files:
        raise ValueError("Cannot infer out_dir from empty contact-sheet inputs")
    return files, files[0].resolve().parent


def _badge_width(label: str, max_w: int) -> int:
    return max(76, min(max_w, int(sum(14.0 if ord(ch) > 127 else 8.2 for ch in label) + 22)))


def _render_sheet_pil(chunk: list[Path], out_jpg: Path, cols: int, rows: int, sw: int, sh: int, quality: int) -> Path:
    from PIL import Image, ImageDraw  # type: ignore[import-not-found]

    canvas, cw, ch = Image.new("RGBA", (sw, sh), (18, 19, 22, 255)), sw // cols, sh // rows
    resamp = getattr(Image, "Resampling", Image).LANCZOS
    for idx, fp in enumerate(chunk):
        cx, cy = (idx % cols) * cw, (idx // cols) * ch
        with Image.open(fp) as im:
            rgba = im.convert("RGBA")
            sc = min((cw - 8) / max(1, rgba.width), (ch - 8) / max(1, rgba.height))
            nw, nh = max(1, int(round(rgba.width * sc))), max(1, int(round(rgba.height * sc)))
            canvas.paste(rgba.resize((nw, nh), resamp), (cx + (cw - nw) // 2, cy + (ch - nh) // 2))
        ov = Image.new("RGBA", (cw, 36), (0, 0, 0, 0))
        dr = ImageDraw.Draw(ov)
        dr.rounded_rectangle((8, 6, 8 + _badge_width(fp.stem, cw - 16), 32), radius=5, fill=(11, 14, 20, 205))
        dr.text((16, 12), fp.stem, fill=(248, 250, 252, 255))
        canvas.alpha_composite(ov, (cx, cy))
    canvas.convert("RGB").save(out_jpg, format="JPEG", quality=quality, optimize=True)
    return out_jpg


def _build_sheet_svg(chunk: list[Path], target_dir: Path, cols: int, rows: int, sw: int, sh: int) -> str:
    cw, ch, base_dir = sw // cols, sh // rows, target_dir.resolve()
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{sw}" height="{sh}" viewBox="0 0 {sw} {sh}">', f'<rect width="{sw}" height="{sh}" fill="#121316"/>']
    for idx, fp in enumerate(chunk):
        cx, cy = (idx % cols) * cw, (idx // cols) * ch
        href = escape(Path(os.path.relpath(fp.resolve(), base_dir)).as_posix())
        bw = _badge_width(fp.stem, cw - 16)
        lines.extend([
            f'<image x="{cx + 4}" y="{cy + 4}" width="{cw - 8}" height="{ch - 8}" preserveAspectRatio="xMidYMid meet" href="{href}"/>',
            f'<rect x="{cx + 2}" y="{cy + 2}" width="{cw - 4}" height="{ch - 4}" fill="none" stroke="#2A2D34" stroke-width="1.5"/>',
            f'<rect x="{cx + 8}" y="{cy + 8}" width="{bw}" height="26" rx="5" fill="#0B0E14" fill-opacity="0.80"/>',
            f'<text x="{cx + 17}" y="{cy + 26}" fill="#F8FAFC" font-family="ui-monospace,Menlo,PingFang SC,sans-serif" font-size="13.5" font-weight="600">{escape(fp.stem)}</text>',
        ])
    lines.append("</svg>")
    return "\n".join(lines)


def build_contact_sheets(
    inputs: Path | list[Path], out_dir: Path | None = None, *,
    grid: tuple[int, int] = (2, 2), size: tuple[int, int] = (1600, 1000), prefix: str = "_qa_sheet", quality: int = 82,
) -> dict[str, object]:
    """Compose `2x2` QA contact sheets (`_qa_sheet_01.jpg`/`.png`/`.svg`) with `<view_id>` corner badges."""
    cols, rows, sw, sh, q = int(grid[0]), int(grid[1]), int(size[0]), int(size[1]), max(1, min(100, int(quality)))
    if cols < 1 or rows < 1 or sw < 64 or sh < 64:
        raise ValueError(f"Invalid contact-sheet grid={grid} or size={size}")
    files, target_dir = _resolve_inputs(inputs, out_dir, prefix)
    target_dir.mkdir(parents=True, exist_ok=True)
    use_pil = _has_pil() and all(f.suffix.lower() != ".svg" for f in files)
    rsvg_bin, sips_bin = shutil.which("rsvg-convert"), shutil.which("sips")
    backend = "pil_jpeg" if use_pil else (("rsvg_sips_jpeg" if sips_bin else "rsvg_png") if rsvg_bin else "svg_only")

    per_page, sheets = cols * rows, []
    for page_idx in range(0, len(files), per_page):
        chunk, stem_p = files[page_idx : page_idx + per_page], f"{prefix}_{page_idx // per_page + 1:02d}"
        if use_pil:
            sheets.append(str(_render_sheet_pil(chunk, target_dir / f"{stem_p}.jpg", cols, rows, sw, sh, q).resolve()))
            continue
        svg_fp = target_dir / f"{stem_p}.svg"
        svg_fp.write_text(_build_sheet_svg(chunk, target_dir, cols, rows, sw, sh), encoding="utf-8")
        if not rsvg_bin:
            sheets.append(str(svg_fp.resolve()))
            continue
        png_fp = target_dir / f"{stem_p}.png"
        r_proc = subprocess.run([rsvg_bin, "-w", str(sw), "-h", str(sh), "-o", str(png_fp), str(svg_fp)], capture_output=True, text=True)
        if r_proc.returncode != 0 or not png_fp.is_file():
            raise RuntimeError(f"rsvg-convert failed on {svg_fp}: {r_proc.stderr}")
        svg_fp.unlink()
        if sips_bin:
            jpg_fp = target_dir / f"{stem_p}.jpg"
            s_proc = subprocess.run([sips_bin, "-s", "format", "jpeg", "-s", "formatOptions", str(q), str(png_fp), "--out", str(jpg_fp)], capture_output=True, text=True)
            if s_proc.returncode != 0 or not jpg_fp.is_file():
                raise RuntimeError(f"sips JPEG conversion failed on {png_fp}: {s_proc.stderr}")
            png_fp.unlink()
            sheets.append(str(jpg_fp.resolve()))
        else:
            sheets.append(str(png_fp.resolve()))
    return {"ok": True, "backend": backend, "grid": [cols, rows], "size": [sw, sh], "input_count": len(files), "sheet_count": len(sheets), "sheets": sheets}
