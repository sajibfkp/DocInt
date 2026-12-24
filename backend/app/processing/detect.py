"""File type detection by magic bytes (never trust the extension alone)."""
from __future__ import annotations

import zipfile
from pathlib import Path

ALLOWED_EXTENSIONS = {
    ".pdf": "pdf", ".jpg": "image", ".jpeg": "image", ".png": "image", ".tif": "image", ".tiff": "image",
    ".xlsx": "xlsx", ".xls": "xls", ".csv": "csv",
}
MIME = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "xls": "application/vnd.ms-excel", "csv": "text/csv"}


class UnsupportedFile(Exception):
    pass


def sniff(head: bytes, filename: str, path: Path | None = None) -> tuple[str, str]:
    """Return (file_type, mime). Raises UnsupportedFile for unknown/mismatched content."""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UnsupportedFile(f"extension '{ext or '(none)'}' is not supported")
    if not head:
        raise UnsupportedFile("file is empty")
    expected = ALLOWED_EXTENSIONS[ext]

    if head.startswith(b"%PDF") or (b"%PDF" in head[:1024] and expected == "pdf"):
        kind, mime = "pdf", MIME["pdf"]
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        kind, mime = "image", "image/png"
    elif head.startswith(b"\xff\xd8\xff"):
        kind, mime = "image", "image/jpeg"
    elif head.startswith((b"II*\x00", b"MM\x00*")):
        kind, mime = "image", "image/tiff"
    elif head.startswith(b"PK\x03\x04"):
        kind, mime = "xlsx", MIME["xlsx"]
        if path is not None:
            try:
                with zipfile.ZipFile(path) as z:
                    if not any(n.startswith("xl/") for n in z.namelist()):
                        raise UnsupportedFile("zip archive is not an Excel workbook")
            except zipfile.BadZipFile:
                pass  # truncated workbook: let the parser report it as corrupted
    elif head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        kind, mime = "xls", MIME["xls"]
    elif expected == "csv" and _looks_like_text(head):
        kind, mime = "csv", MIME["csv"]
    else:
        raise UnsupportedFile(f"content does not match a supported {expected.upper()} file (corrupted or wrong extension)")

    if kind != expected:
        raise UnsupportedFile(f"file content is {kind.upper()} but extension is '{ext}'")
    return kind, mime


def _looks_like_text(head: bytes) -> bool:
    if b"\x00" in head[:4096]:
        return False
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            head[:4096].decode(enc)
            return True
        except UnicodeDecodeError:
            continue
    return False
