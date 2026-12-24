"""Evaluate DocInt on the labeled dataset and report measured metrics.

    python eval/evaluate.py --mode rules        # no AI: rule-based extraction only
    python eval/evaluate.py --mode configured   # whatever config/appsettings.json says (cloud key -> Ollama -> rules)
    python eval/evaluate.py --mode rules --large   # + the 1000-page PDF throughput test
    python eval/evaluate.py --report-only       # rebuild docs/evaluation-report.md from saved results

Runs the real system: files go through the REST API (TestClient), the background
worker pipeline and a fresh PostgreSQL database (embedded, `docint_eval_<mode>`).
Results: eval/results-<mode>.json and docs/evaluation-report.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
SAMPLES = ROOT / "samples"
FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]


def setup_env(mode: str, tmp: Path) -> None:
    os.environ["DOCINT_NO_WORKER"] = "1"
    os.environ["DOCINT__Storage__Root"] = str(tmp / "storage")
    os.environ["DOCINT__Database__UseEmbedded"] = "false"
    os.environ["DOCINT__Security__ApiKeys"] = '["eval-key"]'
    os.environ["DOCINT__Security__MaxUploadMb"] = "200"
    if mode == "rules":
        os.environ["DOCINT__Llm__ApiKey"] = ""
        os.environ["DOCINT__Ollama__Enabled"] = "false"
    sys.path.insert(0, str(BACKEND))


def fresh_db(mode: str) -> str:
    import pgserver

    sys.path.insert(0, str(BACKEND))
    from app.config import get_settings

    # reuse the app's embedded server, separate database per mode
    data = Path(get_settings().storage_root) / "pgdata"
    srv = pgserver.get_server(str(data), cleanup_mode=None)
    name = f"docint_eval_{mode}"
    srv.psql(f"DROP DATABASE IF EXISTS {name} WITH (FORCE);")
    srv.psql(f"CREATE DATABASE {name};")
    return srv.get_uri().rsplit("/", 1)[0] + "/" + name


def norm(field, v):
    from app.extraction.normalize import norm_key, norm_party

    if v is None or v == "":
        return None
    if field in ("subtotal", "tax", "total"):
        return Decimal(str(v)).quantize(Decimal("0.01"))
    if field == "invoice_number":
        return norm_key(str(v))
    if field in ("supplier_name", "customer_name"):
        return norm_party(str(v))
    return str(v).strip().upper()


def compare_invoice(exp: dict, got: dict | None) -> dict:
    res = {}
    for f in FIELDS:
        e = norm(f, exp.get(f))
        g = norm(f, got.get(f)) if got else None
        res[f] = e == g
    exp_lines = exp.get("line_items") or []
    got_lines = (got or {}).get("line_items") or []
    if exp_lines:
        ea = sorted(Decimal(l["amount"]) for l in exp_lines)
        ga = sorted(Decimal(str(l["amount"])) for l in got_lines if l.get("amount") is not None)
        matched = 0
        pool = list(ga)
        for a in ea:
            if a in pool:
                pool.remove(a)
                matched += 1
        res["_lines_expected"] = len(ea)
        res["_lines_matched"] = matched
        res["_lines_extra"] = max(0, len(got_lines) - matched)
        res["_lines_count_exact"] = len(got_lines) == len(ea)
    return res


def run(mode: str, large: bool) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix=f"docint-eval-{mode}-"))
    setup_env(mode, tmp)
    url = fresh_db(mode)
    os.environ["DOCINT__Database__Url"] = url
    from app import db
    from app.config import get_settings

    get_settings.cache_clear()
    db.reset_for_tests(url)
    from fastapi.testclient import TestClient

    from app.extraction.normalize import norm_key
    from app.llm.router import get_router
    from app.main import app
    from app.worker import drain

    labels = json.loads((SAMPLES / "labels.json").read_text(encoding="utf-8"))["files"]
    data = SAMPLES / "data"
    order = sorted(labels, key=lambda n: (bool(labels[n].get("requires")), n))
    chain = get_router().chain_description()

    out: dict = {"mode": mode, "run_at": dt.datetime.now().isoformat(timespec="seconds"),
                 "machine": f"{platform.system()} {platform.release()}, {platform.processor() or platform.machine()}, "
                            f"{os.cpu_count()} logical CPUs",
                 "llm_chain": chain, "files": {}}
    with TestClient(app) as client:
        client.headers.update({"X-API-Key": "eval-key"})
        ids = {}
        t_wall = time.perf_counter()
        for name in order:   # one upload per file so processing order is deterministic
            r = client.post("/api/documents", files=[("files", (name, (data / name).read_bytes()))]).json()
            f = r["files"][0]
            ids[name] = f.get("document_id")
            out["files"][name] = {"accepted": f["accepted"], "upload_error": f.get("error")}
            if f["accepted"]:
                drain()
        wall = time.perf_counter() - t_wall

        for name, lab in labels.items():
            rec = out["files"][name]
            rec["category"], rec["expect"] = lab["category"], lab["expect"]
            if not rec["accepted"]:
                rec["outcome"] = "rejected"
                continue
            d = client.get(f"/api/documents/{ids[name]}").json()
            rec["outcome"] = d["status"]
            rec["error"] = d.get("error_message")
            rec["pages"] = d.get("page_count")
            fin = [e for e in d["events"] if e["stage"] == "finish"]
            rec["seconds"] = round(fin[-1]["duration_ms"] / 1000, 3) if fin else None
            rec["providers"] = sorted({i["extraction_provider"] for i in d["invoices"]})
            got = d["invoices"]
            found_codes = {i["code"] for inv in got for i in inv["issues"]} | {i["code"] for i in d["document_issues"]}
            rec["issue_codes"] = sorted(found_codes)
            rec["expected_issues"] = lab.get("expect_issues", [])
            rec["review"] = [inv["status"] for inv in got]
            if lab["expect"] != "success":
                continue
            by_num = {norm_key(i["invoice_number"]): i for i in got if i["invoice_number"]}
            comps = []
            for k, exp in enumerate(lab["invoices"]):
                g = by_num.get(norm_key(exp["invoice_number"])) or (got[k] if k < len(got) and not got[k]["invoice_number"] else None)
                comps.append(compare_invoice(exp, g))
            rec["comparisons"] = comps
            rec["invoices_expected"], rec["invoices_found"] = len(lab["invoices"]), len(got)

        # cross verification over the whole database
        cc = client.post("/api/crosscheck", json={"document_ids": []}).json()
        mismatch_numbers = sorted({f["invoice_number"] for f in cc["findings"] if f["kind"] == "mismatch"})
        expected_mm = sorted({n for lab in labels.values() for n in lab.get("crosscheck_mismatch", [])})
        out["crosscheck"] = {"matched_pairs": cc["matched_pairs"], "mismatch_invoices": mismatch_numbers,
                             "expected_mismatch_invoices": expected_mm}

        if large:
            lp = SAMPLES / "large" / "invoices_1000_pages.pdf"
            if not lp.exists():
                sys.path.insert(0, str(SAMPLES))
                import generate_samples

                generate_samples.generate_large()
            llab = json.loads((SAMPLES / "large" / "labels_large.json").read_text())
            t0 = time.perf_counter()
            r = client.post("/api/documents", files=[("files", (lp.name, lp.read_bytes()))]).json()
            did = r["files"][0]["document_id"]
            drain()
            secs = time.perf_counter() - t0
            d = client.get(f"/api/documents/{did}").json()
            exp_nums = {norm_key(i["invoice_number"]): i for i in llab["invoices"]}
            got_nums = {norm_key(i["invoice_number"]): i for i in d["invoices"]}
            total_ok = sum(1 for k, e in exp_nums.items() if k in got_nums and
                           got_nums[k]["total"] is not None and Decimal(str(got_nums[k]["total"])) == Decimal(e["total"]))
            out["large"] = {"file": lp.name, "pages": d["page_count"], "seconds_end_to_end": round(secs, 1),
                            "pages_per_second": round(d["page_count"] / secs, 2), "status": d["status"],
                            "invoices_expected": len(exp_nums), "invoices_found": len(got_nums),
                            "invoice_numbers_matched": len(set(exp_nums) & set(got_nums)), "totals_correct": total_ok,
                            "stage_seconds": {e["stage"]: round((e["duration_ms"] or 0) / 1000, 1) for e in d["events"]
                                              if e["duration_ms"] is not None}}
    out["wall_seconds"] = round(wall, 1)
    out["summary"] = summarize(out)
    path = ROOT / "eval" / f"results-{mode}.json"
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(f"saved {path}")
    return out


def summarize(out: dict) -> dict:
    files = out["files"]
    exp_ok = [f for f in files.values() if f["expect"] == "success"]
    exp_bad = [f for f in files.values() if f["expect"] in ("fail", "reject")]
    processed_ok = [f for f in exp_ok if f["outcome"] in ("completed", "needs_review")]
    field_hits = defaultdict(lambda: [0, 0])
    cat_hits = defaultdict(lambda: [0, 0])
    lines_exp = lines_matched = lines_extra = 0
    inv_exp = inv_found_matched = 0
    for f in exp_ok:
        for c in f.get("comparisons", []):
            inv_exp += 1
            inv_found_matched += c["invoice_number"]
            for fld in FIELDS:
                field_hits[fld][0] += c[fld]
                field_hits[fld][1] += 1
                cat_hits[f["category"]][0] += c[fld]
                cat_hits[f["category"]][1] += 1
            lines_exp += c.get("_lines_expected", 0)
            lines_matched += c.get("_lines_matched", 0)
            lines_extra += c.get("_lines_extra", 0)
    total_hits = sum(v[0] for v in field_hits.values())
    total_n = sum(v[1] for v in field_hits.values())
    times = [f["seconds"] for f in files.values() if f.get("seconds") is not None]
    by_type = defaultdict(list)
    for f in files.values():
        if f.get("seconds") is not None and f["expect"] == "success":
            by_type[f["category"]].append(f["seconds"])
    exp_issue = [(f, code) for f in exp_ok for code in f.get("expected_issues", [])]
    clean = [f for f in exp_ok if not f.get("expected_issues")]
    clean_flagged = [f for f in clean if "needs_review" in f.get("review", [])]
    providers = defaultdict(int)
    for f in files.values():
        for p in f.get("providers", []) or []:
            providers[p] += 1
    cc = out.get("crosscheck", {})
    return {
        "documents": len(files),
        "expected_success": len(exp_ok),
        "success_rate": round(len(processed_ok) / len(exp_ok), 4) if exp_ok else None,
        "failure_rate": round(1 - len(processed_ok) / len(exp_ok), 4) if exp_ok else None,
        "bad_files": len(exp_bad),
        "bad_files_correctly_failed_or_rejected": sum(1 for f in exp_bad if f["outcome"] in ("failed", "rejected")),
        "field_accuracy_overall": round(total_hits / total_n, 4) if total_n else None,
        "field_accuracy": {k: round(v[0] / v[1], 4) for k, v in field_hits.items()},
        "field_accuracy_by_category": {k: round(v[0] / v[1], 4) for k, v in sorted(cat_hits.items())},
        "invoices_expected": inv_exp,
        "invoices_found_by_number": inv_found_matched,
        "line_items_expected": lines_exp,
        "line_item_recall": round(lines_matched / lines_exp, 4) if lines_exp else None,
        "line_items_extra": lines_extra,
        "expected_issues": len(exp_issue),
        "expected_issues_detected": sum(1 for f, code in exp_issue if code in f.get("issue_codes", [])),
        "clean_docs": len(clean),
        "clean_docs_flagged_for_review": len(clean_flagged),
        "clean_docs_flagged_names": [n for n, f in files.items() if f in clean_flagged],
        "seconds_per_doc_mean": round(statistics.mean(times), 3) if times else None,
        "seconds_per_doc_median": round(statistics.median(times), 3) if times else None,
        "seconds_per_doc_max": round(max(times), 3) if times else None,
        "seconds_by_category_mean": {k: round(statistics.mean(v), 3) for k, v in sorted(by_type.items())},
        "providers": dict(providers),
        "crosscheck_expected_mismatches_found": all(n in cc.get("mismatch_invoices", [])
                                                    for n in cc.get("expected_mismatch_invoices", [])),
        "crosscheck_false_mismatches": [n for n in cc.get("mismatch_invoices", [])
                                        if n not in cc.get("expected_mismatch_invoices", [])],
    }


# ------------------------------------------------------------------ report
def pct(v):
    return "—" if v is None else f"{v * 100:.1f}%"


def report() -> Path:
    results = {}
    for mode in ("rules", "configured"):
        p = ROOT / "eval" / f"results-{mode}.json"
        if p.exists():
            results[mode] = json.loads(p.read_text(encoding="utf-8"))
    if not results:
        raise SystemExit("no results yet: run eval/evaluate.py first")
    L = ["# Evaluation report", "",
         "All numbers below were **measured** by `eval/evaluate.py` on the labeled dataset in `samples/` "
         "(generated by `samples/generate_samples.py`, seed 2026). The run pushes every file through the REST API, "
         "the background worker and PostgreSQL, then compares stored results with `samples/labels.json`.", "",
         "Dataset: 35 files: 12 digital PDFs in 4 layouts, a 34-line multi-page PDF, a 3-invoice PDF, "
         "4 validation-case PDFs, 3 scanned PDFs, 2 PNG, 2 JPG (one deliberately degraded), a 2-frame TIFF, "
         "an XLSX register (3 sheets), a form-style XLSX, an XLS ledger, a semicolon/cp1252 CSV, and 5 bad files "
         "(corrupted PDF, encrypted PDF, corrupted XLSX, empty CSV, text renamed to .png).", "",
         "**Caveat:** the documents are synthetic (rendered by reportlab, with scans simulated by rotation, blur and "
         "noise). Real supplier invoices vary much more, so expect lower accuracy on them. The dataset proves "
         "the pipeline end to end and gives repeatable numbers; it is not a benchmark of real-world accuracy.", ""]
    cfg = results.get("configured")
    if cfg:
        fl = cfg["files"].values() if isinstance(cfg["files"], dict) else cfg["files"]
        fb = [f for f in fl if "AI_UNAVAILABLE" in (f.get("issue_codes") or [])]
        if fb:
            L += [f"**About the configured run:** the local model (Ollama on CPU) was slow, and after timeouts the circuit "
                  f"breaker stopped calling it for a while, so {len(fb)} documents were extracted by the rule-based "
                  "fallback instead (marked `AI_UNAVAILABLE`). The configured column therefore mixes AI and rule "
                  "results. A cloud key or a GPU-backed Ollama avoids this; raise `Llm.TimeoutSeconds` / "
                  "`Llm.CircuitBreakSeconds` for slow hardware.", ""]
    names = {"rules": "Rule-based only (no AI)", "configured": "Configured AI chain"}
    L += ["## Headline metrics", "", "| Metric | " + " | ".join(names[m] for m in results) + " |",
          "|---|" + "---|" * len(results)]

    def row(label, fn):
        L.append(f"| {label} | " + " | ".join(fn(r["summary"], r) for r in results.values()) + " |")

    row("AI provider(s) used", lambda s, r: ", ".join(f"{k} ({v})" for k, v in s["providers"].items()) or "—")
    row("Field extraction accuracy (8 header fields)", lambda s, r: pct(s["field_accuracy_overall"]))
    row("Invoices found (by invoice number)", lambda s, r: f"{s['invoices_found_by_number']} / {s['invoices_expected']}")
    row("Line-item recall (amount matched)", lambda s, r: pct(s["line_item_recall"]))
    row("Document success rate (valid files processed)", lambda s, r: pct(s["success_rate"]))
    row("Document failure rate (valid files)", lambda s, r: pct(s["failure_rate"]))
    row("Bad files correctly failed / rejected", lambda s, r: f"{s['bad_files_correctly_failed_or_rejected']} / {s['bad_files']}")
    row("Planted validation errors detected", lambda s, r: f"{s['expected_issues_detected']} / {s['expected_issues']}")
    row("Clean documents sent to review (false alarms)", lambda s, r: f"{s['clean_docs_flagged_for_review']} / {s['clean_docs']}")
    row("Cross-check: planted PDF↔Excel mismatch found", lambda s, r: "yes" if s["crosscheck_expected_mismatches_found"] else "no")
    row("Cross-check: false mismatches", lambda s, r: str(len(s["crosscheck_false_mismatches"])))
    row("Processing time per document: mean / median / max",
        lambda s, r: f"{s['seconds_per_doc_mean']} s / {s['seconds_per_doc_median']} s / {s['seconds_per_doc_max']} s")
    row("Wall time, whole dataset (sequential)", lambda s, r: f"{r['wall_seconds']} s")
    L.append("")

    L += ["## Accuracy per field", "", "| Field | " + " | ".join(names[m] for m in results) + " |",
          "|---|" + "---|" * len(results)]
    for f in FIELDS:
        L.append(f"| {f} | " + " | ".join(pct(r["summary"]["field_accuracy"].get(f)) for r in results.values()) + " |")
    L += ["", "## Accuracy and time per document category", "",
          "| Category | " + " | ".join(f"{names[m]}: accuracy | time (s)" for m in results) + " |",
          "|---|" + "---|---|" * len(results)]
    cats = sorted({c for r in results.values() for c in r["summary"]["field_accuracy_by_category"]})
    for c in cats:
        L.append(f"| {c} | " + " | ".join(
            f"{pct(r['summary']['field_accuracy_by_category'].get(c))} | {r['summary']['seconds_by_category_mean'].get(c, '—')}"
            for r in results.values()) + " |")
    for m, r in results.items():
        if "large" in r:
            lg = r["large"]
            L += ["", f"## 1000-page PDF throughput ({names[m]})", "",
                  f"- File: `samples/large/{lg['file']}`: {lg['pages']} pages, {lg['invoices_expected']} two-page invoices",
                  f"- End to end (upload → read → segment → extract → validate → index): **{lg['seconds_end_to_end']} s** "
                  f"(**{lg['pages_per_second']} pages/s**) on one worker",
                  f"- Invoices segmented: {lg['invoices_found']} / {lg['invoices_expected']}; invoice numbers matched "
                  f"{lg['invoice_numbers_matched']}; totals correct {lg['totals_correct']}",
                  f"- Time per stage (s): {lg['stage_seconds']}"]
    L += ["", "## Per-file results", ""]
    for m, r in results.items():
        L += [f"### {names[m]}", "", "| File | Expected | Outcome | Time (s) | Fields correct | Issues found |", "|---|---|---|---|---|---|"]
        for n, f in sorted(r["files"].items()):
            comps = f.get("comparisons", [])
            fc = sum(sum(c[x] for x in FIELDS) for c in comps)
            tot = len(comps) * len(FIELDS)
            L.append(f"| {n} | {f['expect']} | {f['outcome']}{' — ' + (f.get('error') or f.get('upload_error') or '') if f['outcome'] in ('failed', 'rejected') else ''} "
                     f"| {f.get('seconds') or '—'} | {f'{fc}/{tot}' if tot else '—'} | {', '.join(f.get('issue_codes', [])) or '—'} |")
        L.append("")
    for m, r in results.items():
        L += [f"Run `{m}`: {r['run_at']} on {r['machine']}. LLM chain: "
              + ", ".join(f"{p['provider']} ({p['model']})" for p in r["llm_chain"]) + (" + rules" if r["llm_chain"] else "rules only"), ""]
    L += ["## How to reproduce", "", "```powershell", "cd backend", ".venv\\Scripts\\python ..\\samples\\generate_samples.py --large",
          ".venv\\Scripts\\python ..\\eval\\evaluate.py --mode rules --large", ".venv\\Scripts\\python ..\\eval\\evaluate.py --mode configured",
          "```", ""]
    path = ROOT / "docs" / "evaluation-report.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(L), encoding="utf-8")
    print(f"wrote {path}")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["rules", "configured"], default="rules")
    ap.add_argument("--large", action="store_true")
    ap.add_argument("--report-only", action="store_true")
    a = ap.parse_args()
    if not a.report_only:
        run(a.mode, a.large)
    report()
