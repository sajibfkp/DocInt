"""Rebuild reading-order text lines from positioned words/boxes.

Both PDF words (PyMuPDF) and OCR boxes (RapidOCR) arrive as rectangles. Grouping
them by vertical centre gives one line per visual row, so a table row such as
"Widget   2   10.00   20.00" stays on one line — which both the LLM and the
rule-based extractor rely on.
"""
from __future__ import annotations


def boxes_to_lines(boxes: list[tuple[float, float, float, float, str]]) -> str:
    """boxes: (x0, y0, x1, y1, text). Returns newline-joined lines."""
    if not boxes:
        return ""
    items = sorted(boxes, key=lambda b: ((b[1] + b[3]) / 2, b[0]))
    heights = sorted(b[3] - b[1] for b in items)
    median_h = heights[len(heights) // 2] or 1.0
    tol = median_h * 0.55

    rows: list[list[tuple]] = []
    centres: list[float] = []
    for b in items:
        c = (b[1] + b[3]) / 2
        if rows and abs(c - centres[-1]) <= tol:
            rows[-1].append(b)
            centres[-1] = (centres[-1] * (len(rows[-1]) - 1) + c) / len(rows[-1])
        else:
            rows.append([b])
            centres.append(c)

    lines = []
    for row in rows:
        row.sort(key=lambda b: b[0])
        parts = [row[0][4]]
        for prev, cur in zip(row, row[1:]):
            gap = cur[0] - prev[2]
            parts.append("   " if gap > median_h * 1.2 else " ")
            parts.append(cur[4])
        lines.append("".join(parts).strip())
    return "\n".join(l for l in lines if l)
