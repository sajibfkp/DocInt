"""OCR for scanned pages and images (RapidOCR / ONNX Runtime — pip only, no system install).

Poor-quality input handling:
  * EXIF orientation, grayscale, upscale small images, autocontrast
  * the engine's angle classifier handles rotated text
  * if mean confidence is low, retry once on a denoised + binarised variant and keep the better result
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from .layout import boxes_to_lines

log = logging.getLogger("docint.ocr")
_local = threading.local()

MIN_WIDTH = 1600
RETRY_BELOW = 0.80


@dataclass
class OcrResult:
    text: str
    confidence: float  # mean box confidence 0..1 (0 when nothing was read)
    variant: str


def _engine():
    eng = getattr(_local, "engine", None)
    if eng is None:
        from rapidocr_onnxruntime import RapidOCR

        eng = RapidOCR()
        _local.engine = eng
    return eng


def _prepare(img: Image.Image) -> Image.Image:
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("L", "RGB"):
        img = img.convert("RGB")
    g = img.convert("L")
    if g.width < MIN_WIDTH:
        scale = MIN_WIDTH / g.width
        g = g.resize((int(g.width * scale), int(g.height * scale)), Image.LANCZOS)
    return ImageOps.autocontrast(g, cutoff=1)


def _clean_variant(g: Image.Image) -> Image.Image:
    g = g.filter(ImageFilter.MedianFilter(3))
    g = g.filter(ImageFilter.SHARPEN)
    arr = np.asarray(g)
    try:
        import cv2

        arr = cv2.adaptiveThreshold(arr, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 15)
    except Exception:  # opencv optional
        thr = arr.mean() * 0.85
        arr = np.where(arr > thr, 255, 0).astype(np.uint8)
    return Image.fromarray(arr)


def _run(img: Image.Image, variant: str) -> OcrResult:
    arr = np.asarray(img.convert("RGB"))
    result, _ = _engine()(arr)
    if not result:
        return OcrResult("", 0.0, variant)
    boxes, confs = [], []
    for poly, text, conf in result:
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        boxes.append((min(xs), min(ys), max(xs), max(ys), text))
        confs.append(float(conf))
    return OcrResult(boxes_to_lines(boxes), sum(confs) / len(confs), variant)


def ocr_image(img: Image.Image) -> OcrResult:
    base = _prepare(img)
    first = _run(base, "base")
    if first.confidence >= RETRY_BELOW and len(first.text) > 20:
        return first
    second = _run(_clean_variant(base), "cleaned")
    # prefer the variant that reads more text with decent confidence
    score = lambda r: r.confidence * min(len(r.text), 2000)
    best = second if score(second) > score(first) else first
    log.debug("OCR retry: base=%.2f/%d cleaned=%.2f/%d -> %s", first.confidence, len(first.text),
              second.confidence, len(second.text), best.variant)
    return best
