"""Minimal OCR: Netpbm image IO, binarisation, line/character segmentation,
and template matching against the 5x7 font in font.py.

This is a real (if small) OCR pipeline — projection-profile segmentation
followed by nearest-template classification — specialised for clean printed
text. For arbitrary photos, scan_image() falls back to a locally installed
tesseract binary when one is available.
"""

import shutil
import subprocess
from pathlib import Path

from font import FONT, GLYPH_H, GLYPH_W, glyph_bitmap


# ------------------------------------------------------------------ Netpbm IO

def read_pgm(path) -> list[list[int]]:
    """Read a binary PGM (P5) file into a grayscale matrix."""
    data = Path(path).read_bytes()
    if not data.startswith(b"P5"):
        raise ValueError("only binary PGM (P5) images are supported by the built-in OCR")
    # Parse the header: magic, width, height, maxval, single whitespace.
    parts = []
    idx = 0
    while len(parts) < 4:
        while idx < len(data) and data[idx:idx + 1].isspace():
            idx += 1
        if data[idx:idx + 1] == b"#":  # comment
            while idx < len(data) and data[idx:idx + 1] != b"\n":
                idx += 1
            continue
        start = idx
        while idx < len(data) and not data[idx:idx + 1].isspace():
            idx += 1
        parts.append(data[start:idx])
    idx += 1  # the single whitespace separator before the raster
    width, height = int(parts[1]), int(parts[2])
    maxval = int(parts[3])
    raster = data[idx:idx + width * height]
    if len(raster) < width * height:
        raise ValueError("truncated PGM raster")
    scale = 255.0 / maxval if maxval else 1.0
    return [[int(raster[y * width + x] * scale) for x in range(width)] for y in range(height)]


def write_pgm(path, image: list[list[int]]):
    height = len(image)
    width = len(image[0]) if height else 0
    header = f"P5\n{width} {height}\n255\n".encode()
    raster = bytes(max(0, min(255, px)) for row in image for px in row)
    Path(path).write_bytes(header + raster)


# ------------------------------------------------------------------ OCR core

def binarize(image: list[list[int]], threshold: int = 128) -> list[list[int]]:
    return [[1 if px < threshold else 0 for px in row] for row in image]


def _ink_runs(flags: list[bool]) -> list[tuple[int, int]]:
    """(start, end_exclusive) runs of True."""
    runs = []
    start = None
    for i, flag in enumerate(flags):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            runs.append((start, i))
            start = None
    if start is not None:
        runs.append((start, len(flags)))
    return runs


def segment_lines(bitmap: list[list[int]]) -> list[tuple[int, int]]:
    row_has_ink = [any(row) for row in bitmap]
    return _ink_runs(row_has_ink)


def segment_chars_in_line(bitmap, y0, y1) -> list[tuple[int, int]]:
    width = len(bitmap[0]) if bitmap else 0
    col_has_ink = [any(bitmap[y][x] for y in range(y0, y1)) for x in range(width)]
    return _ink_runs(col_has_ink)


def _crop(bitmap, x0, x1, y0, y1):
    return [row[x0:x1] for row in bitmap[y0:y1]]


def _resize(bitmap, out_w=GLYPH_W, out_h=GLYPH_H):
    h = len(bitmap)
    w = len(bitmap[0]) if h else 0
    if h == 0 or w == 0:
        return [[0] * out_w for _ in range(out_h)]
    return [[bitmap[min(h - 1, (y * h) // out_h)][min(w - 1, (x * w) // out_w)]
             for x in range(out_w)] for y in range(out_h)]


def _hamming(a, b) -> int:
    return sum(1 for y in range(GLYPH_H) for x in range(GLYPH_W) if a[y][x] != b[y][x])


_TEMPLATES = None


def _templates():
    global _TEMPLATES
    if _TEMPLATES is None:
        _TEMPLATES = {}
        for ch in FONT:
            if ch == " ":
                continue
            glyph = glyph_bitmap(ch)
            # Crop template to ink bbox, then resize to the canonical 5x7.
            rows = [y for y in range(GLYPH_H) if any(glyph[y])]
            cols = [x for x in range(GLYPH_W) if any(glyph[y][x] for y in range(GLYPH_H))]
            if not rows or not cols:
                continue
            cropped = _crop(glyph, min(cols), max(cols) + 1, min(rows), max(rows) + 1)
            _TEMPLATES[ch] = _resize(cropped)
    return _TEMPLATES


def classify_glyph(bitmap) -> tuple[str, int]:
    """Nearest template by Hamming distance. Returns (char, distance)."""
    rows = [y for y in range(len(bitmap)) if any(bitmap[y])]
    cols = [x for x in range(len(bitmap[0])) if any(bitmap[y][x] for y in range(len(bitmap)))]
    if not rows or not cols:
        return " ", 0
    cropped = _crop(bitmap, min(cols), max(cols) + 1, min(rows), max(rows) + 1)
    normalized = _resize(cropped)
    best_char, best_dist = "?", 10 ** 9
    for ch, template in _templates().items():
        dist = _hamming(normalized, template)
        if dist < best_dist:
            best_char, best_dist = ch, dist
    return best_char, best_dist


def ocr_image(image: list[list[int]]) -> str:
    bitmap = binarize(image)
    lines = []
    for (y0, y1) in segment_lines(bitmap):
        char_runs = segment_chars_in_line(bitmap, y0, y1)
        if not char_runs:
            lines.append("")
            continue
        text_parts = []
        prev_end = None
        # Estimate the render scale from the line height (7 font rows), then
        # treat any ink gap wider than ~1.5 character cells as word spacing.
        # Within-word gaps are tracking (1 cell) plus glyph padding (<=2
        # cells each side); a space adds a full 6-cell advance on top.
        scale_est = max(1.0, (y1 - y0) / 7.0)
        pitch = 6.0 * scale_est
        for (x0, x1) in char_runs:
            if prev_end is not None:
                gap = x0 - prev_end
                if gap > 4.5 * scale_est:
                    spaces = max(1, round(gap / pitch))
                    text_parts.append(" " * spaces)
            glyph = _crop(bitmap, x0, x1, y0, y1)
            ch, _dist = classify_glyph(glyph)
            text_parts.append(ch)
            prev_end = x1
        lines.append("".join(text_parts).rstrip())
    # Drop blank lines produced by margins.
    cleaned = [line for line in lines if line.strip()]
    return "\n".join(cleaned)


def ocr_file(path) -> str:
    path = Path(path)
    if path.suffix.lower() in (".pgm", ".ppm"):
        return ocr_image(read_pgm(path))
    tesseract = shutil.which("tesseract")
    if tesseract:
        proc = subprocess.run([tesseract, str(path), "stdout"],
                              capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise RuntimeError(f"tesseract failed: {proc.stderr.strip()}")
        return proc.stdout
    raise RuntimeError(
        f"cannot OCR {path.suffix} files: install tesseract, or convert the "
        "image to binary PGM (.pgm) for the built-in OCR"
    )
