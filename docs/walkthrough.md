# Walkthrough recording script (about 8 minutes)

The brief asks for a recorded walkthrough. Record your screen (e.g. Windows **Win+Alt+R** with Xbox Game Bar, or
OBS) while following this script. Everything shown here works on the local machine with the sample files.

**Before recording**

```powershell
.\scripts\start.ps1
```

Then open http://localhost:3000 and http://127.0.0.1:8000/docs. Optionally set a cloud key in
`config/appsettings.json` first, to show the cloud path; restart the API afterwards.

| # | Show | Say |
|---|---|---|
| 1 | README table and `docs/architecture.md` diagram (≈45 s) | Stack, durable PostgreSQL queue, LLM chain cloud → Ollama → rules, grounding check |
| 2 | `config/appsettings.json` `Llm` / `Ollama` sections; top bar badge "AI: …" | API key here; empty or failing means Ollama is used; the badge shows the active provider |
| 3 | Documents page: drag in every file of `samples/data` at once | Multi-upload; `bad_empty.csv` and `bad_fake_image.png` are rejected immediately with a reason |
| 4 | Watch progress bars and stages update | Background workers; status per document; page counter on large files |
| 5 | Open `pdf_three_invoices.pdf` | One PDF, three invoices found by segmentation; fields with confidence; provider used |
| 6 | Open `scan_classic_1.pdf` → "Extracted text" tab | Scanned page went through OCR; OCR confidence per page |
| 7 | Open `image_multipage.tiff` | Multi-frame TIFF → two invoices |
| 8 | Open `register_2026.xlsx` | Three sheets; header and line-item sheets joined; `TOTAL_MISMATCH` on the row with the planted error |
| 9 | Open `pdf_wrong_total.pdf` → change Total to subtotal + tax → note → Save | Manual correction re-runs validation; correction history shows old/new/note |
| 10 | Review queue page | Everything needing a human: duplicates, math errors, low confidence |
| 11 | `pdf_duplicate_of_classic_1.pdf` | Same invoice re-sent in a different layout → `DUPLICATE_INVOICE` |
| 12 | Failed filter: `bad_corrupted.pdf`, `bad_encrypted.pdf` → "Reprocess all failed" | Permanent failures with clear messages; failed-job reprocessing endpoint |
| 13 | Search: `toner` (keyword) → `office furniture` (semantic) → filter currency EUR, min total 1000 | Keyword uses PostgreSQL full-text; semantic uses pgvector; filters combine |
| 14 | Cross-check: select `pdf_classic_1..3` + `register_2026.xlsx` → Compare | PDF↔Excel cross verification finds the planted total difference on one invoice |
| 15 | Swagger `/docs`: run `GET /api/health` and `GET /api/stats` | REST API for integration |
| 16 | Terminal: `python -m pytest` result and `docs/evaluation-report.md` | 79 tests pass; measured accuracy, timings, success/failure rates, 1000-page throughput |
| 17 | Stop Ollama (`taskkill /IM ollama.exe /F`), upload one PDF | Falls back to the rule-based extractor; processing continues |
