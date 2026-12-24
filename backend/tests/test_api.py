"""API end to end against a real (embedded) PostgreSQL: upload -> background job -> results -> review."""
import pytest

from app.worker import drain


def upload(client, data_dir, *names):
    files = [("files", (n, (data_dir / n).read_bytes())) for n in names]
    r = client.post("/api/documents", files=files)
    assert r.status_code == 202, r.text
    return r.json()


def by_name(resp):
    return {f["filename"]: f for f in resp["files"]}


def test_auth_required(client):
    r = client.get("/api/documents", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401
    assert client.get("/api/health").status_code == 200  # health is public


def test_upload_rejects_unsupported_and_empty(client, data_dir, clean_db):
    res = by_name(upload(client, data_dir, "bad_fake_image.png", "bad_empty.csv", "pdf_classic_1.pdf"))
    assert res["bad_fake_image.png"]["accepted"] is False
    assert res["bad_empty.csv"]["accepted"] is False
    assert res["pdf_classic_1.pdf"]["accepted"] is True


def test_upload_too_large(client, tmp_path, clean_db):
    big = b"%PDF-1.4\n" + b"0" * (6 * 1024 * 1024)
    r = client.post("/api/documents", files=[("files", ("big.pdf", big))])
    assert r.json()["files"][0]["accepted"] is False
    assert "exceeds" in r.json()["files"][0]["error"]


def test_full_pipeline_and_results(client, data_dir, samples, clean_db):
    res = by_name(upload(client, data_dir, "pdf_classic_1.pdf", "pdf_wrong_total.pdf", "register_2026.xlsx",
                         "scan_classic_1.pdf", "image_multipage.tiff", "payables_export.csv"))
    ids = {k: v["document_id"] for k, v in res.items()}
    st = client.get(f"/api/documents/{ids['pdf_classic_1.pdf']}/status").json()
    assert st["status"] == "queued"
    assert drain() == 6

    # digital PDF: completed, fields correct
    d = client.get(f"/api/documents/{ids['pdf_classic_1.pdf']}").json()
    exp = samples["files"]["pdf_classic_1.pdf"]["invoices"][0]
    inv = d["invoices"][0]
    assert d["status"] in ("completed", "needs_review") and d["progress"] == 100
    assert inv["invoice_number"] == exp["invoice_number"] and inv["total"] == float(exp["total"])
    assert d["events"] and {e["stage"] for e in d["events"]} >= {"read", "extract", "validate", "finish"}

    # wrong total -> flagged for review
    d = client.get(f"/api/documents/{ids['pdf_wrong_total.pdf']}").json()
    assert d["status"] == "needs_review"
    assert "TOTAL_MISMATCH" in {i["code"] for i in d["invoices"][0]["issues"]}

    # spreadsheet register: one invoice per row
    d = client.get(f"/api/documents/{ids['register_2026.xlsx']}").json()
    assert len(d["invoices"]) == len(samples["files"]["register_2026.xlsx"]["invoices"])

    # multi-frame TIFF: two invoices
    d = client.get(f"/api/documents/{ids['image_multipage.tiff']}").json()
    assert len(d["invoices"]) == 2

    # page text endpoint
    p = client.get(f"/api/documents/{ids['scan_classic_1.pdf']}/pages/1").json()
    assert p["source"] == "ocr" and len(p["text"]) > 50

    # list + stats
    lst = client.get("/api/documents").json()
    assert lst["total"] == 6
    assert client.get("/api/stats").json()["invoices"] >= 10


def test_corrupted_file_fails_and_can_be_reprocessed(client, data_dir, clean_db):
    res = by_name(upload(client, data_dir, "bad_corrupted.pdf", "bad_encrypted.pdf"))
    drain()
    for name in res:
        d = client.get(f"/api/documents/{res[name]['document_id']}").json()
        assert d["status"] == "failed" and d["error_message"]
        assert d["jobs"][0]["attempts"] == 1  # permanent errors are not retried
    r = client.post("/api/jobs/reprocess-failed")
    assert r.status_code == 202 and r.json()["queued"] == 2
    assert client.post(f"/api/documents/{res['bad_corrupted.pdf']['document_id']}/reprocess").status_code == 409
    drain()
    d = client.get(f"/api/documents/{res['bad_corrupted.pdf']['document_id']}").json()
    assert d["status"] == "failed" and len(d["jobs"]) == 2


def test_transient_error_is_retried(client, data_dir, clean_db, monkeypatch):
    import app.worker as w

    calls = {"n": 0}
    real = w.process_document

    def flaky(doc_id, job_id=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("simulated network blip")
        return real(doc_id, job_id)

    monkeypatch.setattr(w, "process_document", flaky)
    res = upload(client, data_dir, "pdf_classic_2.pdf")
    doc_id = res["files"][0]["document_id"]
    from app.db import connection

    drain()
    with connection() as conn:  # make the retry due now instead of in 5 s
        conn.execute("UPDATE processing_job SET run_after = now() WHERE status='queued'")
    drain()
    d = client.get(f"/api/documents/{doc_id}").json()
    assert calls["n"] == 2
    assert d["status"] in ("completed", "needs_review")
    assert d["jobs"][0]["attempts"] == 2


def test_duplicate_invoice_detected(client, data_dir, clean_db):
    upload(client, data_dir, "pdf_classic_1.pdf")
    drain()
    res = upload(client, data_dir, "pdf_duplicate_of_classic_1.pdf")
    drain()
    d = client.get(f"/api/documents/{res['files'][0]['document_id']}").json()
    assert d["invoices"][0]["is_duplicate"] is True
    assert "DUPLICATE_INVOICE" in {i["code"] for i in d["invoices"][0]["issues"]}


def test_identical_file_flagged(client, data_dir, clean_db):
    upload(client, data_dir, "pdf_classic_3.pdf")
    res = upload(client, data_dir, "pdf_classic_3.pdf")
    assert res["files"][0]["duplicate_of"] is not None
    drain()
    d = client.get(f"/api/documents/{res['files'][0]['document_id']}").json()
    assert "DUPLICATE_FILE" in {i["code"] for i in d["document_issues"]}


def test_manual_correction_revalidates_and_audits(client, data_dir, samples, clean_db):
    res = upload(client, data_dir, "pdf_wrong_total.pdf")
    drain()
    doc = client.get(f"/api/documents/{res['files'][0]['document_id']}").json()
    inv = doc["invoices"][0]
    correct_total = inv["subtotal"] + inv["tax"]
    r = client.patch(f"/api/invoices/{inv['id']}", json={"total": correct_total, "note": "checked with supplier"})
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["total"] == pytest.approx(correct_total)
    assert after["corrected"] is True
    assert "TOTAL_MISMATCH" not in {i["code"] for i in after["issues"]}
    assert after["corrections"][0]["field"] == "total" and after["corrections"][0]["note"] == "checked with supplier"
    assert client.patch(f"/api/invoices/{inv['id']}", json={"currency": "ZZZ"}).status_code == 422
    assert client.patch(f"/api/invoices/{inv['id']}", json={"invoice_date": "not a date"}).status_code == 422


def test_search_keyword_semantic_and_filters(client, data_dir, samples, clean_db):
    upload(client, data_dir, "pdf_classic_1.pdf", "pdf_twocol_1.pdf", "pdf_minimal_1.pdf", "register_2026.xlsx")
    drain()
    exp = samples["files"]["pdf_twocol_1.pdf"]["invoices"][0]

    r = client.get("/api/search", params={"q": exp["invoice_number"], "mode": "keyword"}).json()
    assert r["count"] >= 1 and r["items"][0]["invoice_number"] == exp["invoice_number"]

    r = client.get("/api/search", params={"q": exp["line_items"][0]["description"], "mode": "keyword"}).json()
    assert any(i["invoice_number"] == exp["invoice_number"] for i in r["items"])

    r = client.get("/api/search", params={"q": exp["supplier_name"] + " invoice", "mode": "semantic"}).json()
    assert r["count"] >= 1 and not r["notes"]

    r = client.get("/api/search", params={"currency": "EUR"}).json()
    assert r["count"] >= 1 and all(i["currency"] == "EUR" for i in r["items"])

    r = client.get("/api/search", params={"min_total": 1_000_000}).json()
    assert r["count"] == 0

    r = client.get("/api/search", params={"q": "' OR 1=1 --", "mode": "hybrid"})
    assert r.status_code == 200


def test_crosscheck_pdf_vs_excel(client, data_dir, samples, clean_db):
    names = ["pdf_classic_1.pdf", "pdf_classic_2.pdf", "pdf_classic_3.pdf", "register_2026.xlsx"]
    res = by_name(upload(client, data_dir, *names))
    drain()
    r = client.post("/api/crosscheck", json={"document_ids": [v["document_id"] for v in res.values()]})
    assert r.status_code == 200
    run = r.json()
    assert run["matched_pairs"] == 3
    mismatch_numbers = {f["invoice_number"] for f in run["findings"] if f["kind"] == "mismatch"}
    assert mismatch_numbers == set(samples["files"]["register_2026.xlsx"]["crosscheck_mismatch"])
    assert client.get(f"/api/crosscheck/{run['id']}").status_code == 200


def test_unknown_ids_are_404(client):
    assert client.get("/api/documents/not-a-uuid").status_code == 404
    assert client.get("/api/documents/00000000-0000-0000-0000-000000000000").status_code == 404
    assert client.get("/api/invoices/00000000-0000-0000-0000-000000000000").status_code == 404


def test_resolving_issues_updates_status(client, data_dir, clean_db):
    res = upload(client, data_dir, "pdf_line_math_error.pdf")
    drain()
    doc = client.get(f"/api/documents/{res['files'][0]['document_id']}").json()
    inv = doc["invoices"][0]
    assert inv["status"] == "needs_review"
    for issue in inv["issues"]:
        if issue["severity"] in ("error", "warning"):
            assert client.post(f"/api/issues/{issue['id']}/resolve").status_code == 200
    after = client.get(f"/api/invoices/{inv['id']}").json()
    assert after["status"] == "ok"
    assert client.get(f"/api/documents/{doc['id']}").json()["status"] == "completed"
