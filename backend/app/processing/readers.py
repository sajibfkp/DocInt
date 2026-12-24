"""Turn a file into pages of text (+ structured sheets for spreadsheets).

PDF   : text layer per page; pages with no usable text are rendered and OCR'd.
Image : each TIFF frame / image is OCR'd.
XLSX/XLS/CSV : every sheet becomes a "page" (tab-separated text) and a DataFrame.

Errors that mean the file itself is unreadable raise CorruptFile, which the
worker records as a permanent (non-retryable) failure.
"""
from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

import pandas as pd
from PIL import Image, UnidentifiedImageError

from .layout import boxes_to_lines
from .ocr import ocr_image

log = logging.getLogger("docint.readers")

MIN_TEXT_CHARS = 40          # less than this on a PDF page => treat as scanned
MAX_IMAGE_PIXELS = 120_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS  # decompression-bomb guard


class CorruptFile(Exception):
    """The file cannot be read (truncated, encrypted, malformed). Not retryable."""


_PATH_RE = re.compile(r"""['"]?(?:[A-Za-z]:[\\/]|/)[^'"\s]*['"]?""")


def _reason(exc: Exception) -> str:
    """Library error text without server file paths (it is shown to API clients)."""
    return _PATH_RE.sub("<file>", str(exc)).strip()[:300] or type(exc).__name__


@dataclass
class Page:
    page_no: int
    text: str
    source: str                      # text | ocr | sheet | failed
    sheet_name: str | None = None
    ocr_confidence: float | None = None
    frame: pd.DataFrame | None = field(default=None, repr=False)
    error: str | None = None


ProgressFn = Callable[[int, int], None]


# --------------------------------------------------------------------- PDF
def read_pdf(path: Path, dpi: int = 220, progress: ProgressFn | None = None) -> Iterator[Page]:
    import pymupdf as fitz  # PyMuPDF

    try:
        doc = fitz.open(path)
    except Exception as exc:
        raise CorruptFile(f"PDF cannot be opened: {_reason(exc)}") from exc
    if doc.needs_pass:
        doc.close()
        raise CorruptFile("PDF is password-protected")
    n = doc.page_count
    if n == 0:
        doc.close()
        raise CorruptFile("PDF has no pages")
    try:
        for i in range(n):
            try:
                page = doc.load_page(i)
                words = page.get_text("words")
                text = boxes_to_lines([(w[0], w[1], w[2], w[3], w[4]) for w in words])
                if len(text.strip()) >= MIN_TEXT_CHARS:
                    yield Page(i + 1, text, "text")
                else:
                    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
                    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
                    r = ocr_image(img)
                    # keep any text layer words too (some scans have a partial layer)
                    merged = r.text if len(r.text) >= len(text) else text
                    yield Page(i + 1, merged, "ocr", ocr_confidence=round(r.confidence, 3))
            except CorruptFile:
                raise
            except Exception as exc:  # one broken page must not sink a 1000-page file
                log.warning("page %s of %s failed: %s", i + 1, path.name, exc)
                yield Page(i + 1, "", "failed", error=str(exc)[:500])
            if progress:
                progress(i + 1, n)
    finally:
        doc.close()


def pdf_page_count(path: Path) -> int | None:
    import pymupdf as fitz

    try:
        with fitz.open(path) as d:
            return d.page_count
    except Exception:
        return None


# ------------------------------------------------------------------- images
def read_image(path: Path, progress: ProgressFn | None = None) -> Iterator[Page]:
    try:
        img = Image.open(path)
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise CorruptFile(f"image cannot be decoded: {_reason(exc)}") from exc
    frames = getattr(img, "n_frames", 1)
    for i in range(frames):
        try:
            img.seek(i)
            frame = img.copy()
            r = ocr_image(frame)
            yield Page(i + 1, r.text, "ocr", ocr_confidence=round(r.confidence, 3))
        except Exception as exc:
            log.warning("frame %s of %s failed: %s", i + 1, path.name, exc)
            yield Page(i + 1, "", "failed", error=str(exc)[:500])
        if progress:
            progress(i + 1, frames)


# ------------------------------------------------------------- spreadsheets
def _frame_to_text(name: str, df: pd.DataFrame, max_rows: int = 2000) -> str:
    df = df.dropna(how="all").dropna(axis=1, how="all")
    lines = [f"[Sheet: {name}]"]
    for row in df.head(max_rows).itertuples(index=False):
        cells = ["" if pd.isna(v) else str(v) for v in row]
        if any(cells):
            lines.append("\t".join(cells).rstrip())
    if len(df) > max_rows:
        lines.append(f"... {len(df) - max_rows} more rows")
    return "\n".join(lines)


def read_spreadsheet(path: Path, kind: str, progress: ProgressFn | None = None) -> Iterator[Page]:
    sheets: dict[str, pd.DataFrame]
    try:
        if kind == "csv":
            sheets = {"CSV": _read_csv(path)}
        else:
            engine = "openpyxl" if kind == "xlsx" else "xlrd"
            sheets = pd.read_excel(path, sheet_name=None, header=None, engine=engine, dtype=object)
    except CorruptFile:
        raise
    except Exception as exc:
        raise CorruptFile(f"{kind.upper()} cannot be parsed: {_reason(exc)}") from exc
    if not sheets:
        raise CorruptFile("workbook has no sheets")
    names = list(sheets)
    for i, name in enumerate(names):
        df = sheets[name]
        yield Page(i + 1, _frame_to_text(name, df), "sheet", sheet_name=name, frame=df)
        if progress:
            progress(i + 1, len(names))


def _read_csv(path: Path) -> pd.DataFrame:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - latin-1 always decodes
        raise CorruptFile("CSV encoding not recognised")
    if not text.strip():
        raise CorruptFile("CSV is empty")
    try:
        return pd.read_csv(io.StringIO(text), sep=None, engine="python", header=None, dtype=object,
                           skip_blank_lines=True, on_bad_lines="warn")
    except Exception as exc:
        raise CorruptFile(f"CSV cannot be parsed: {_reason(exc)}") from exc


# ----------------------------------------------------------------- dispatch
def read_pages(path: Path, kind: str, dpi: int = 220, progress: ProgressFn | None = None) -> Iterator[Page]:
    if kind == "pdf":
        return read_pdf(path, dpi, progress)
    if kind == "image":
        return read_image(path, progress)
    if kind in ("xlsx", "xls", "csv"):
        return read_spreadsheet(path, kind, progress)
    raise CorruptFile(f"unsupported kind {kind}")
