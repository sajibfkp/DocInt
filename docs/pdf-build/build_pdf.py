"""Render the architecture diagrams to PNG and build docs/DocInt-Technical-Documentation.pdf.

Run from the repository root (needs internet for the Mermaid and marked scripts, and Microsoft Edge):
    backend\\.venv\\Scripts\\python docs\\pdf-build\\build_pdf.py

1. Every docs/diagrams/src/*.mmd file is rendered with Mermaid, and every *.html file is screenshotted, to docs/diagrams/<name>.png.
2. README.md and the docs/*.md files are joined into one HTML page (markdown via marked) and printed to PDF.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
DIAGRAMS = DOCS / "diagrams"
OUT = DOCS / "DocInt-Technical-Documentation.pdf"
MERMAID = "https://cdn.jsdelivr.net/npm/mermaid@11.4.1/dist/mermaid.min.js"
MARKED = "https://cdn.jsdelivr.net/npm/marked@15.0.7/marked.min.js"

SECTIONS = [
    ("Overview and setup", ROOT / "README.md"),
    ("Architecture", DOCS / "architecture.md"),
    ("Database schema", DOCS / "database-schema.md"),
    ("REST API", DOCS / "api.md"),
    ("Evaluation report", DOCS / "evaluation-report.md"),
    ("Test results", DOCS / "test-results.md"),
    ("AI prompts and AI-assistance disclosure", DOCS / "ai-prompts-and-disclosure.md"),
]

CSS = """
@page { size: A4; margin: 18mm 16mm 18mm 16mm; }
body { font-family: "Segoe UI", Calibri, Arial, sans-serif; font-size: 10.5pt; color: #1f2328; line-height: 1.45; }
h1 { font-size: 20pt; color: #0b3d91; border-bottom: 2px solid #0b3d91; padding-bottom: 4px; margin: 0 0 12px; }
h2 { font-size: 14pt; color: #0b3d91; margin: 18px 0 6px; break-after: avoid; }
h3 { font-size: 12pt; margin: 14px 0 4px; break-after: avoid; }
p, li { orphans: 3; widows: 3; }
code { font-family: Consolas, monospace; font-size: 9pt; background: #f3f4f6; padding: 0 3px; border-radius: 3px; }
pre { background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 6px; padding: 8px 10px; white-space: pre-wrap;
      word-break: break-word; font-size: 8.5pt; break-inside: avoid; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 8px 0; font-size: 9pt; break-inside: auto; }
tr { break-inside: avoid; }
th, td { border: 1px solid #d0d7de; padding: 4px 6px; vertical-align: top; text-align: left; }
th { background: #eef2f7; }
img { max-width: 100%; max-height: 225mm; display: block; margin: 8px auto; object-fit: contain; break-inside: avoid; }
sub { color: #57606a; }
a { color: #0b5cd5; text-decoration: none; }
.section { break-before: page; }
img.rot { max-height: 240mm; break-before: page; }
.cover { height: 250mm; display: flex; flex-direction: column; justify-content: center; }
.cover .t { font-size: 32pt; font-weight: 700; color: #0b3d91; }
.cover .s { font-size: 15pt; color: #57606a; margin-top: 6px; }
.cover ol { font-size: 12pt; margin-top: 36px; line-height: 1.9; }
.cover .d { margin-top: 30px; color: #57606a; }
"""


def render_diagrams(browser) -> None:
    page = browser.new_page(device_scale_factor=2, viewport={"width": 1600, "height": 1000})
    for src in sorted((DIAGRAMS / "src").glob("*.mmd")):
        code = src.read_text(encoding="utf-8")
        page.set_content(
            f"""<html><body style="margin:0;background:#fff">
            <div id="d" style="display:inline-block;padding:24px;background:#fff"></div>
            <script src="{MERMAID}"></script>
            <script>
              mermaid.initialize({{startOnLoad:false, theme:'neutral', securityLevel:'strict',
                                   flowchart:{{htmlLabels:true, curve:'basis', useMaxWidth:false}}, er:{{useMaxWidth:false}},
                                   themeVariables:{{fontFamily:'Segoe UI, Arial', fontSize:'15px'}}}});
              mermaid.render('g', {json.dumps(code)}).then(r => {{
                document.getElementById('d').innerHTML = r.svg;
                const s = document.querySelector('#d svg'); s.style.maxWidth = 'none';
                window.done = true; }}).catch(e => {{ window.err = String(e); }});
            </script></body></html>""",
            wait_until="networkidle",
        )
        page.wait_for_function("window.done || window.err", timeout=30000)
        err = page.evaluate("window.err")
        if err:
            raise SystemExit(f"{src.name}: {err}")
        out = DIAGRAMS / f"{src.stem}.png"
        page.locator("#d").screenshot(path=str(out))
        print("diagram", out.relative_to(ROOT))
    for src in sorted((DIAGRAMS / "src").glob("*.html")):  # hand-laid diagrams: screenshot the #fig element
        page.goto(src.as_uri(), wait_until="networkidle")
        out = DIAGRAMS / f"{src.stem}.png"
        page.locator("#fig").screenshot(path=str(out))
        print("diagram", out.relative_to(ROOT))
    page.close()


def build_pdf(browser) -> None:
    parts = []
    for title, path in SECTIONS:
        md = path.read_text(encoding="utf-8")
        if path.parent == ROOT:  # README links are relative to the repo root; the page base is docs/
            md = re.sub(r"\]\((?!https?:|#)(?:docs/)?", "](", md)
        # wide diagrams are rotated a quarter turn in the PDF so they fill a portrait page
        md = re.sub(r"!\[([^\]]*)\]\(diagrams/(database-er)\.png\)", r'<img class="rot" alt="\1" src="pdf-build/_\2-rotated.png">', md)
        parts.append(md)
    toc = "".join(f"<li>{t}</li>" for t, _ in SECTIONS)
    today = dt.date.today().strftime("%d %B %Y")
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><base href="{DOCS.as_uri()}/">
    <title>DocInt technical documentation</title><style>{CSS}</style></head><body>
    <div class="cover"><div class="t">DocInt</div>
      <div class="s">AI-Powered Document Intelligence System: technical documentation</div>
      <ol>{toc}</ol><div class="d">{today}</div></div>
    <div id="content"></div>
    <script src="{MARKED}"></script>
    <script>
      const parts = {json.dumps(parts)};
      document.getElementById('content').innerHTML =
        parts.map(p => '<div class="section">' + marked.parse(p) + '</div>').join('');
      window.done = true;
    </script></body></html>"""
    from PIL import Image
    rotated = DOCS / "pdf-build" / "_database-er-rotated.png"
    Image.open(DIAGRAMS / "database-er.png").rotate(90, expand=True).save(rotated)
    tmp = DOCS / "pdf-build" / "_combined.html"
    tmp.write_text(html, encoding="utf-8")
    page = browser.new_page()
    page.goto(tmp.as_uri(), wait_until="networkidle")
    page.wait_for_function("window.done")
    page.evaluate("Promise.all([...document.images].map(i => i.complete ? 1 : new Promise(r => i.onload = i.onerror = r)))")
    broken = page.evaluate("[...document.images].filter(i => !i.naturalWidth).map(i => i.getAttribute('src'))")
    if broken:
        raise SystemExit(f"missing images: {broken}")
    page.pdf(
        path=str(OUT), format="A4", print_background=True, display_header_footer=True,
        header_template="<div></div>",
        footer_template='<div style="font-size:8px;color:#888;width:100%;text-align:center">'
                        'DocInt technical documentation · page <span class="pageNumber"></span> of '
                        '<span class="totalPages"></span></div>',
        margin={"top": "16mm", "bottom": "18mm", "left": "16mm", "right": "16mm"},
    )
    page.close()
    tmp.unlink()
    rotated.unlink()
    print("pdf", OUT.relative_to(ROOT))


if __name__ == "__main__":
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        render_diagrams(b)
        build_pdf(b)
        b.close()
