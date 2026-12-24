"""Capture UI screenshots for the user guide (needs API on :8000 and UI on :3000).

    backend\\.venv\\Scripts\\python docs\\userguide-build\\capture.py
Uses the installed Microsoft Edge through Playwright (pip install playwright; no browser download).
"""
import json
import re
import urllib.request
from pathlib import Path

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

UI, API, KEY = "http://localhost:3000", "http://127.0.0.1:8000", "dev-key-change-me"
OUT = Path(__file__).resolve().parents[1] / "screenshots"
OUT.mkdir(exist_ok=True)


def trim_bottom(path: Path, pad: int = 24) -> None:
    """Cut the empty page background below the last content row (keeps the document figures compact)."""
    im = Image.open(path).convert("RGB")
    bg = Image.new("RGB", im.size, im.getpixel((im.width - 2, im.height - 2)))
    box = ImageChops.difference(im, bg).getbbox()
    if box and box[3] + pad < im.height:
        im.crop((0, 0, im.width, box[3] + pad)).save(path)


def docs_by_name():
    req = urllib.request.Request(f"{API}/api/documents?limit=200", headers={"X-API-Key": KEY})
    data = json.load(urllib.request.urlopen(req))
    items = data.get("items", data)
    return {d["original_filename"]: d["id"] for d in items}


def main():
    ids = docs_by_name()
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        pg = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)

        def shot(name, full=False, wait="networkidle"):
            pg.wait_for_load_state(wait)
            pg.add_style_tag(content="nextjs-portal{display:none!important}")  # hide the dev-mode badge
            pg.wait_for_timeout(800)
            pg.screenshot(path=str(OUT / f"{name}.png"), full_page=full)
            trim_bottom(OUT / f"{name}.png")
            print("saved", name)

        def go(path):
            pg.goto(UI + path)
            pg.wait_for_load_state("networkidle")

        go("/")
        shot("01-dashboard")
        shot("02-dashboard-full", full=True)

        go(f"/documents/{ids['pdf_wrong_total.pdf']}")
        shot("03-document-validation-error", full=True)

        go(f"/documents/{ids['scan_classic_1.pdf']}")
        pg.get_by_role("button", name="Extracted text").click()
        shot("04-document-ocr-text")
        pg.get_by_role("button", name="Processing history").click()
        shot("05-document-history")

        go(f"/documents/{ids['image_minimal_4_poor.jpg']}")
        shot("06-document-poor-image", full=True)

        go(f"/documents/{ids['register_2026.xlsx']}")
        shot("07-document-excel-register")

        go(f"/documents/{ids['bad_corrupted.pdf']}")
        shot("08-document-failed")

        go(f"/documents/{ids['pdf_duplicate_of_classic_1.pdf']}")
        shot("09-document-duplicate", full=True)

        go("/review")
        shot("10-review-queue")

        go("/search")
        pg.get_by_placeholder("e.g. INV-2026-0107").fill("consulting services")
        pg.get_by_role("button", name="Search").click()
        pg.wait_for_selector("text=/result/i", timeout=20000)
        shot("11-search-hybrid")

        go("/crosscheck")
        pg.get_by_role("button", name="Compare whole database").click()
        pg.wait_for_selector("text=/mismatch/i", timeout=30000)
        shot("12-crosscheck", full=True)

        # manual correction: edit a field but do not save (keeps the data unchanged)
        go(f"/documents/{ids['pdf_wrong_total.pdf']}")
        total = pg.locator("label", has_text=re.compile(r"^Total")).locator("input").first
        total.fill("2010.34")
        pg.get_by_placeholder("Correction note (optional)").fill("Total checked against the paper copy")
        shot("13-manual-correction")

        pg.goto(f"{API}/docs")
        pg.wait_for_selector("text=/api\\/documents/", timeout=20000)
        shot("14-api-swagger")
        b.close()


if __name__ == "__main__":
    main()
