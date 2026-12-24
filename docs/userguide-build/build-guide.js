// Builds docs/DocInt-User-Guide.docx from the screenshots in docs/screenshots.
//   cd docs/userguide-build; npm install; node build-guide.js
// Then update-fields.ps1 refreshes the table of contents with Word and exports a PDF.
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, ImageRun, Table, TableRow, TableCell, WidthType, ShadingType,
  AlignmentType, HeadingLevel, LevelFormat, PageBreak, Header, Footer, PageNumber, TableOfContents,
  BorderStyle, TabStopType,
} = require("docx");

const SHOTS = path.resolve(__dirname, "..", "screenshots");
const OUT = path.resolve(__dirname, "..", "DocInt-User-Guide.docx");

const FONT = "Calibri";
const MONO = "Consolas";
const INK = "1F2328";
const MUTED = "57606A";
const ACCENT = "1F6FEB";
const RULE = "D0D7DE";
const CONTENT_W = 9360; // DXA: A4 width 11906 - 2 x 1273 margins ≈ 9360 (6.5 in)
const MAX_IMG_W = 624;  // px at 96 dpi = 6.5 in
const MAX_IMG_H = 760;  // keeps tall screenshots on one page

// ---------- helpers ----------
function pngSize(file) {
  const b = fs.readFileSync(file);
  return { w: b.readUInt32BE(16), h: b.readUInt32BE(20) };
}

function runs(text, base = {}) {
  // **bold** and `code` inline markup
  const out = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(new TextRun({ text: text.slice(last, m.index), ...base }));
    const t = m[0];
    if (t.startsWith("**")) out.push(new TextRun({ text: t.slice(2, -2), bold: true, ...base }));
    else out.push(new TextRun({ text: t.slice(1, -1), font: MONO, size: 19, color: "24292F", ...base }));
    last = m.index + t.length;
  }
  if (last < text.length) out.push(new TextRun({ text: text.slice(last), ...base }));
  return out;
}

const P = (text, opts = {}) => new Paragraph({ children: runs(text), spacing: { after: 120 }, ...opts });
const H1 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun(text)], pageBreakBefore: true });
const H2 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun(text)] });
const H3 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_3, children: [new TextRun(text)] });
const bullet = (text, level = 0) => new Paragraph({ numbering: { reference: "bullets", level }, children: runs(text), spacing: { after: 60 } });
let stepList = 0;
const steps = (items) => { stepList += 1; const ref = `steps${stepList}`; numberingConfigs.push(stepConfig(ref));
  return items.map((t) => new Paragraph({ numbering: { reference: ref, level: 0 }, children: runs(t), spacing: { after: 80 } })); };

function code(lines) {
  return lines.map((l, i) => new Paragraph({
    children: [new TextRun({ text: l || " ", font: MONO, size: 18, color: "24292F" })],
    shading: { type: ShadingType.CLEAR, fill: "F6F8FA", color: "auto" },
    border: {
      left: { style: BorderStyle.SINGLE, size: 12, color: "D0D7DE", space: 6 },
      ...(i === 0 ? { top: { style: BorderStyle.SINGLE, size: 2, color: "F6F8FA", space: 4 } } : {}),
      ...(i === lines.length - 1 ? { bottom: { style: BorderStyle.SINGLE, size: 2, color: "F6F8FA", space: 4 } } : {}),
    },
    spacing: { after: i === lines.length - 1 ? 160 : 0, line: 260 },
    indent: { left: 120 },
    keepLines: true, keepNext: i < lines.length - 1,
  }));
}

function callout(label, text, color = ACCENT, fill = "EEF4FF") {
  return new Paragraph({
    children: [new TextRun({ text: label + "  ", bold: true, color }), ...runs(text)],
    shading: { type: ShadingType.CLEAR, fill, color: "auto" },
    border: { left: { style: BorderStyle.SINGLE, size: 24, color, space: 8 } },
    indent: { left: 160, right: 80 },
    spacing: { before: 80, after: 200, line: 280 },
  });
}

let figNo = 0;
function figure(file, caption, maxW = MAX_IMG_W) {
  const full = path.join(SHOTS, file);
  const { w, h } = pngSize(full);
  // diagrams are rendered at 2x: their natural size is half the pixel size
  const natW = file.startsWith("diagram") ? w / 2 : w;
  let width = Math.min(maxW, natW);
  let height = Math.round(width * h / w);
  if (height > MAX_IMG_H) { height = MAX_IMG_H; width = Math.round(height * w / h); }
  figNo += 1;
  return [
    new Paragraph({
      children: [new ImageRun({ type: "png", data: fs.readFileSync(full), transformation: { width, height },
        altText: { title: caption, description: caption, name: file } })],
      alignment: AlignmentType.CENTER, spacing: { before: 120, after: 60 }, keepNext: true,
      border: file.startsWith("diagram") ? undefined : {
        top: { style: BorderStyle.SINGLE, size: 4, color: RULE, space: 1 },
        bottom: { style: BorderStyle.SINGLE, size: 4, color: RULE, space: 1 },
        left: { style: BorderStyle.SINGLE, size: 4, color: RULE, space: 1 },
        right: { style: BorderStyle.SINGLE, size: 4, color: RULE, space: 1 },
      },
    }),
    new Paragraph({
      children: [new TextRun({ text: `Figure ${figNo}. `, bold: true, color: MUTED, size: 19 }), ...runs(caption, { color: MUTED, size: 19 })],
      alignment: AlignmentType.CENTER, spacing: { after: 240 },
    }),
  ];
}

function table(headers, rows, widths) {
  const total = widths.reduce((a, b) => a + b, 0);
  const scale = CONTENT_W / total;
  const w = widths.map((x) => Math.round(x * scale));
  w[w.length - 1] += CONTENT_W - w.reduce((a, b) => a + b, 0);
  const border = { style: BorderStyle.SINGLE, size: 4, color: RULE };
  const borders = { top: border, bottom: border, left: border, right: border };
  const cell = (text, i, head) => new TableCell({
    width: { size: w[i], type: WidthType.DXA },
    borders,
    shading: head ? { type: ShadingType.CLEAR, fill: "F0F3F6", color: "auto" } : undefined,
    margins: { top: 60, bottom: 60, left: 100, right: 100 },
    children: String(text).split("\n").map((line) => new Paragraph({
      children: runs(line, head ? { bold: true, size: 20 } : { size: 20 }), spacing: { after: 0 } })),
  });
  return new Table({
    width: { size: CONTENT_W, type: WidthType.DXA },
    columnWidths: w,
    rows: [
      new TableRow({ tableHeader: true, cantSplit: true, children: headers.map((h, i) => cell(h, i, true)) }),
      ...rows.map((r) => new TableRow({ cantSplit: true, children: r.map((c, i) => cell(c, i, false)) })),
    ],
  });
}
const gap = () => new Paragraph({ children: [], spacing: { after: 120 } });

function stepConfig(ref) {
  return { reference: ref, levels: [{ level: 0, format: LevelFormat.DECIMAL, text: "%1.", alignment: AlignmentType.LEFT,
    style: { paragraph: { indent: { left: 400, hanging: 300 } } } }] };
}
const numberingConfigs = [{
  reference: "bullets",
  levels: [
    { level: 0, format: LevelFormat.BULLET, text: "\u2022", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 400, hanging: 260 } } } },
    { level: 1, format: LevelFormat.BULLET, text: "\u2013", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 800, hanging: 260 } } } },
  ],
}];

// ---------- content ----------
const body = [];
const add = (...xs) => xs.flat().forEach((x) => body.push(x));

// Cover
add(
  new Paragraph({ children: [], spacing: { before: 2400 } }),
  new Paragraph({ children: [new TextRun({ text: "DocInt", font: FONT, size: 72, bold: true, color: INK })], spacing: { after: 120 } }),
  new Paragraph({ children: [new TextRun({ text: "AI-Powered Document Intelligence System", size: 36, color: INK })], spacing: { after: 360 } }),
  new Paragraph({
    children: [new TextRun({ text: "Setup guide  ·  Process walkthrough  ·  User guide", size: 26, color: ACCENT })],
    border: { bottom: { style: BorderStyle.SINGLE, size: 8, color: ACCENT, space: 8 } }, spacing: { after: 480 },
  }),
  P("DocInt reads invoices, receipts, scanned PDFs, images, Excel workbooks and CSV files. It extracts the invoice data, checks it and flags problems, and lets you search, correct and cross-check the results in a web app or through a REST API."),
  gap(),
  table(["Item", "Detail"], [
    ["Version", "1.0, 24 December 2026"],
    ["Backend", "Python 3.12, FastAPI, PostgreSQL + pgvector"],
    ["Web app", "Next.js 16 / React 19"],
    ["AI", "OpenAI or Anthropic (API key) → local Ollama → rule-based extractor"],
    ["Repository docs", "README.md, docs/architecture.md, docs/api.md, docs/evaluation-report.md"],
  ], [2200, 7160]),
  new Paragraph({ children: [new PageBreak()] }),
  new Paragraph({ children: [new TextRun({ text: "Contents", size: 32, bold: true, color: INK })], spacing: { after: 200 } }),
  new TableOfContents("Contents", { hyperlink: true, headingStyleRange: "1-2" }),
);

// 1 Overview
add(
  H1("1. Overview"),
  P("DocInt turns business documents into checked, searchable invoice records. You upload files; a background worker reads each one, extracts the invoice fields with AI, verifies every value against the document text, checks the arithmetic, and stores the result. Anything doubtful goes to a review queue, where a person can correct it."),
  figure("diagram-pipeline.png", "The eight steps every document goes through."),
  H2("1.1 What it reads"),
  table(["File type", "How it is read", "Notes"], [
    ["PDF (digital)", "Text layer, page by page", "Multi-page invoices and PDFs that hold several invoices are split automatically."],
    ["PDF (scanned)", "Pages without text are rendered at 220 dpi and read with OCR", "Rotation, blur and noise are handled; a second OCR pass runs if confidence is low."],
    ["JPG, PNG, TIFF", "OCR (RapidOCR)", "Multi-frame TIFFs are read frame by frame."],
    ["XLSX, XLS", "Every sheet is parsed", "Invoice registers are mapped column by column, so their values are exact. Form-style sheets go to AI extraction."],
    ["CSV", "Delimiter and encoding detected (UTF-8 or cp1252)", "Treated like a one-sheet workbook."],
    ["Damaged files", "Rejected or failed with a clear reason", "Corrupted, encrypted, empty and mismatched files never stop the queue."],
  ], [1700, 3600, 4060]),
  gap(),
  H2("1.2 What it extracts"),
  P("For every invoice: invoice number, invoice date, supplier, customer, currency, subtotal, tax, total, and the line items (description, quantity, unit price, amount). Each field has a confidence score. Values the AI returns that cannot be found in the document are discarded, never stored."),
  H2("1.3 Measured results"),
  P("Measured by `eval/evaluate.py` on 35 labeled sample files (43 invoices). Full details are in `docs/evaluation-report.md`."),
  table(["Metric", "Rules only (no AI)", "With local Ollama"], [
    ["Header field accuracy", "99.1%", "98.6%"],
    ["Invoices found", "43 / 43", "43 / 43"],
    ["Line items matched", "97.8%", "97.8%"],
    ["Valid files processed successfully", "100%", "100%"],
    ["Damaged files correctly failed", "5 / 5", "5 / 5"],
    ["Planted errors caught", "5 / 5", "5 / 5"],
    ["Clean documents sent to review", "1 / 25", "6 / 25"],
    ["Time per document (median)", "0.03 s", "26 s (CPU only)"],
    ["1000-page PDF, 500 invoices", "16.5 s, all totals correct", "not run"],
  ], [3800, 2780, 2780]),
  callout("Note:", "The sample documents are synthetic. Real supplier invoices vary more, so expect lower accuracy on them. In the Ollama run, 13 documents fell back to the rule-based extractor after Ollama timed out on this CPU-only PC.", "9A6700", "FFF8E5"),
);

// 2 Setup
add(
  H1("2. Setup guide"),
  P("This section takes a Windows PC from nothing to a running system. No database install is needed for a demo: the API starts its own embedded PostgreSQL with pgvector."),
  H2("2.1 Prerequisites"),
  table(["Component", "Version", "Needed for"], [
    ["Python", "3.12", "API, background worker, OCR, tests"],
    ["Node.js", "20 or later", "Web app"],
    ["Ollama (optional)", "any recent", "Local AI when no cloud API key is set"],
    ["OpenAI or Anthropic API key (optional)", "—", "Cloud AI extraction (most accurate and fastest)"],
    ["PostgreSQL 16 + pgvector (optional)", "16", "Only if you do not want the embedded database"],
  ], [3400, 1600, 4360]),
  gap(),
  H2("2.2 Install"),
  ...steps([
    "Copy or clone the repository, for example to `E:\\Career_Guide\\DocInt`.",
    "Open PowerShell in the repository folder.",
    "Run the setup script. It creates the Python environment, installs the packages, creates `config\\appsettings.json` and `frontend\\.env.local` from their examples, installs the web app packages and generates the labeled sample files.",
  ]),
  ...code(["cd E:\\Career_Guide\\DocInt", ".\\scripts\\setup.ps1"]),
  P("If you prefer to run the steps by hand:"),
  ...code([
    "cd backend",
    "py -3.12 -m venv .venv",
    ".\\.venv\\Scripts\\python -m pip install -r requirements-dev.txt",
    "cd ..\\frontend",
    "npm install",
  ]),
  H2("2.3 Configure"),
  P("All settings are in `config\\appsettings.json`. This file is git-ignored, so your API key never reaches the repository. Any setting can also be set with an environment variable named `DOCINT__<Section>__<Key>`, for example `DOCINT__Llm__ApiKey`."),
  table(["Setting", "Default", "What it does"], [
    ["Llm.Provider", "openai", "Cloud provider: `openai`, `anthropic` or `none`."],
    ["Llm.ApiKey", "(empty)", "Cloud API key. Empty means the cloud is skipped and local Ollama is used."],
    ["Llm.Model", "gpt-4o-mini", "Cloud model name."],
    ["Llm.TimeoutSeconds", "60", "Time limit per AI call. Raise it for slow local hardware."],
    ["Llm.CircuitBreakSeconds", "120", "How long a failing provider is skipped before it is tried again."],
    ["Ollama.Enabled / BaseUrl", "true / localhost:11434", "Local AI fallback."],
    ["Ollama.Model / EmbeddingModel", "llama3.2:3b / nomic-embed-text", "Local extraction and search models."],
    ["Extraction.DateOrder", "MDY", "How to read ambiguous dates such as 03/04/2026 (MDY or DMY)."],
    ["Extraction.LowConfidenceThreshold", "0.7", "Fields below this confidence are flagged for review."],
    ["Security.ApiKeys", "dev-key-change-me", "Keys accepted by the API. Change this before sharing the system."],
    ["Security.MaxUploadMb / MaxFilesPerUpload", "100 / 50", "Upload limits."],
    ["Worker.Concurrency / MaxAttempts", "2 / 3", "Parallel jobs per worker and retries for temporary errors."],
    ["Database.UseEmbedded", "true", "Start the embedded PostgreSQL. Set false and fill `Database.Url` to use your own server."],
  ], [3300, 2300, 3760]),
  gap(),
  P("The web app reads `frontend\\.env.local`: `DOCINT_API_URL` (default `http://127.0.0.1:8000`) and `DOCINT_API_KEY`, which must be one of `Security.ApiKeys`. The web app adds the key on the server side, so the browser never sees it."),
  H2("2.4 Choose the AI provider"),
  figure("diagram-fallback.png", "DocInt tries each provider in order and falls back automatically."),
  table(["You want", "Do this"], [
    ["OpenAI", "Set `Llm.Provider` to `openai`, paste the key into `Llm.ApiKey`, keep or change `Llm.Model`."],
    ["Anthropic (Claude)", "Set `Llm.Provider` to `anthropic`, paste the key, set `Llm.Model` (for example `claude-haiku-5-5`). Anthropic has no embeddings API, so semantic search uses Ollama."],
    ["Local only, no key", "Leave `Llm.ApiKey` empty. Install Ollama and pull the two models below."],
    ["No AI at all", "Leave the key empty and set `Ollama.Enabled` to false. The rule-based extractor handles everything; keyword search still works."],
  ], [2400, 6960]),
  gap(),
  ...code(["ollama pull llama3.2:3b", "ollama pull nomic-embed-text"]),
  H2("2.5 Start"),
  ...code([".\\scripts\\start.ps1"]),
  P("This starts the API with its background worker on port 8000 and the web app on port 3000. To start them separately:"),
  ...code([
    "cd backend",
    ".\\.venv\\Scripts\\python -m uvicorn app.main:app --port 8000",
    "# second window",
    "cd frontend",
    "npm run dev",
  ]),
  P("On first start the API creates the embedded database in `storage\\pgdata` and applies `database\\schema.sql`. Uploaded files are stored in `storage\\uploads`."),
  H2("2.6 Check that it works"),
  ...steps([
    "Open **http://localhost:3000**. The top bar shows a green **DB** badge and the active AI provider (for example `AI: ollama · llama3.2:3b`).",
    "Open **http://127.0.0.1:8000/api/health**. It lists the AI chain, whether Ollama is reachable and which embedding models are in use.",
    "Open **http://127.0.0.1:8000/docs** for the interactive API reference (Figure 3).",
    "Drag the files from `samples\\data` onto the upload area of the dashboard to try the full flow.",
  ]),
  figure("14-api-swagger.png", "Interactive API reference at /docs. Every endpoint except /api/health needs the X-API-Key header."),
  H2("2.7 Use your own PostgreSQL server (optional)"),
  P("Create the database, run the script, then point the config at it. The server needs the pgvector extension."),
  ...code([
    'psql -U postgres -c "CREATE DATABASE docint;"',
    "psql -U postgres -d docint -f database/schema.sql",
  ]),
  ...code(['"Database": { "UseEmbedded": false, "Url": "postgresql://user:password@host:5432/docint" }']),
  H2("2.8 Run the tests and the evaluation"),
  ...code([
    "cd backend",
    ".\\.venv\\Scripts\\python -m pytest                              # 79 tests, about 1 minute",
    ".\\.venv\\Scripts\\python ..\\samples\\generate_samples.py --large  # labeled data + 1000-page PDF",
    ".\\.venv\\Scripts\\python ..\\eval\\evaluate.py --mode rules --large",
    ".\\.venv\\Scripts\\python ..\\eval\\evaluate.py --mode configured",
  ]),
  P("Test results are written to `docs\\test-results.md`; the evaluation writes `docs\\evaluation-report.md`."),
  H2("2.9 Troubleshooting"),
  table(["Symptom", "Cause and fix"], [
    ["Top bar shows **API offline**", "The API is not running or `DOCINT_API_URL` is wrong. Start it and check port 8000."],
    ["Top bar shows `AI: heuristic · rules-v1`", "No AI provider answered. Check the API key, or start Ollama (`ollama serve`) and pull the models."],
    ["Search says semantic search is unavailable", "No embedding model was reachable when the documents were processed. Start Ollama (or set a cloud key) and reprocess the documents."],
    ["Many documents marked `AI_UNAVAILABLE`", "The AI timed out and the circuit breaker opened. Use a cloud key or a GPU, or raise `Llm.TimeoutSeconds` and `Llm.CircuitBreakSeconds`."],
    ["API start is slow after a crash", "The embedded PostgreSQL runs crash recovery first. The API retries for up to a minute; wait and it continues."],
    ["Upload rejected", "The file type is not supported, the file is empty, its content does not match its extension, or it is over the size limit."],
  ], [3200, 6160]),
);

// 3 Walkthrough
add(
  H1("3. Process walkthrough"),
  P("This section follows the sample documents through the system, one step at a time. The screenshots come from a real run on the sample set in `samples\\data`."),
  H2("3.1 Upload"),
  P("Drop one or more files onto the upload area of the **Documents** page, or click it to choose files. Each file is checked before it is accepted: its type is read from the file bytes (not the extension), empty and oversized files are refused, and an exact copy of a file already in the system is detected by its SHA-256 hash. Accepted files are queued at once; the page does not wait for processing."),
  figure("01-dashboard.png", "The Documents page: totals at the top, the upload area, and every document with its status and progress."),
  H2("3.2 Background processing"),
  P("A background worker picks up each queued job. Progress and the current stage (reading, extracting, validating, indexing) are shown on the dashboard and refresh automatically. Temporary errors, such as an AI timeout, are retried up to three times with a growing delay; permanent errors, such as a corrupted file, are not retried."),
  P("The **Processing history** tab of a document shows every stage with its duration, and every job that ran for it."),
  figure("05-document-history.png", "Processing history of a scanned PDF: first processed with the rule-based extractor, then reprocessed with Ollama. Each stage shows how long it took."),
  H2("3.3 Reading and OCR"),
  P("Digital PDFs are read from their text layer. Pages with no usable text, and all images, are read with OCR. The **Extracted text** tab shows exactly what DocInt read from each page, the source (text layer, OCR or sheet) and the OCR confidence."),
  figure("04-document-ocr-text.png", "Extracted text of a scanned invoice, read by OCR with 98% confidence."),
  H2("3.4 AI extraction and the grounding check"),
  P("The page text goes to the AI provider, which returns the invoice fields and line items as JSON with a confidence score per field. DocInt then checks every value against the document text: amounts and dates must appear exactly, names approximately. A value that is not in the document is thrown away and recorded as `UNGROUNDED_VALUE`, and the gap is filled from the rule-based extractor where possible."),
  P("Spreadsheet registers skip the AI: their columns are mapped directly, so the values are exact. One register can contain many invoices."),
  figure("07-document-excel-register.png", "An Excel register with 7 invoices, mapped column by column (\"extracted by structured\"). The percentage next to each field is its confidence."),
  P("Poor-quality images are the hardest case. On the degraded JPG below, the header fields were read correctly, but OCR mangled several line items. The low-confidence tax field is outlined in red and flagged."),
  figure("06-document-poor-image.png", "A deliberately degraded JPG. Header fields are correct; some line items are incomplete. The correction history at the bottom records two manual fixes."),
  callout("Tip:", "Always check the line items on poor scans, even when the invoice shows OK. Validation can only compare line amounts that were actually read.", "9A6700", "FFF8E5"),
  H2("3.5 Validation"),
  P("Every invoice is checked after extraction. Errors send the invoice to the review queue. So do warnings that need a person: low confidence, a discarded AI value, an unusual tax rate, an unreadable date, or the AI and the rules disagreeing. Other warnings are shown but do not hold the invoice. The rules are listed in section 4.6."),
  figure("03-document-validation-error.png", "A total that does not add up: subtotal 1,675.28 + tax 335.06 = 2,010.34, but the printed total is 2,110.34. The field is outlined in red and the error explains the difference."),
  H2("3.6 Duplicates"),
  P("If the same invoice number from the same supplier already exists in another document, the new one is marked **Duplicate** and sent to review. Uploading the exact same file twice is caught earlier, by its hash."),
  figure("09-document-duplicate.png", "Invoice INV-2026-0107 already exists in pdf_classic_1.pdf, so this copy is flagged as a duplicate."),
  H2("3.7 Review and correction"),
  P("Fix any field directly on the document page. Changed fields are counted on the **Save corrections** button. Saving checks the input (dates, ISO currency codes, numbers), stores who changed what in the correction history, and runs validation again. If the fix clears every error, the invoice leaves the review queue."),
  figure("13-manual-correction.png", "Correcting the total to 2010.34 with a note. The button shows one pending change."),
  H2("3.8 Failures and reprocessing"),
  P("A file that cannot be read fails with a plain reason and never blocks the queue. Use **Reprocess** on the document page, or **Reprocess all failed** on the dashboard, after fixing the cause (for example, after starting Ollama or replacing the file)."),
  figure("08-document-failed.png", "A corrupted PDF fails permanently with a clear message. The server's file path is not shown."),
  H2("3.9 Cross verification"),
  P("The **Cross-check** page matches the same invoice across documents, PDF against PDF or PDF against an Excel/CSV register, and lists every difference. Pick two or more documents and click **Compare selected**, or click **Compare whole database**."),
  figure("12-crosscheck.png", "Comparing the whole database: 13 invoices matched, and 1 has a difference. The register shows 2925.79 for INV-2026-0114, the PDF shows 2825.79."),
  H2("3.10 Search"),
  P("The **Search** page finds invoices by keyword (exact words and numbers), by meaning (semantic search with vector embeddings) or by both (hybrid, the default). Filters narrow results by supplier, invoice number, currency, status, file type, date range and total."),
  figure("11-search-hybrid.png", "Hybrid search for \"consulting services\". Matched words are highlighted; each result links to its invoice."),
);

// 4 User guide
add(
  H1("4. User guide"),
  P("A task-by-task reference for day-to-day use."),
  H2("4.1 Screens at a glance"),
  table(["Screen", "Use it to"], [
    ["Documents (home)", "Upload files, follow processing, see totals, filter by status or file name, reprocess failed files."],
    ["Document page", "See the extracted data, the text read from each page and the processing history; correct fields; resolve issues; download the original."],
    ["Review queue", "Work through every invoice that needs attention, in one list."],
    ["Search", "Find invoices by keyword or meaning, with filters."],
    ["Cross-check", "Compare the same invoices across PDFs and spreadsheets."],
  ], [2400, 6960]),
  gap(),
  H2("4.2 Statuses and badges"),
  table(["Badge", "Meaning"], [
    ["Queued", "Waiting for a worker."],
    ["Processing", "Being read, extracted, validated or indexed. The progress bar shows the stage."],
    ["Completed", "Processed and every invoice passed validation."],
    ["Needs review", "At least one invoice has an error or a warning that needs a person (low confidence, discarded AI value, AI and rules disagree)."],
    ["Failed", "The file could not be read. The reason is shown on the document page."],
    ["OK (invoice)", "This invoice passed all checks."],
    ["Duplicate", "The same invoice number and supplier exist in another document."],
    ["Manually corrected", "Someone changed at least one field. The correction history shows the details."],
  ], [2400, 6960]),
  gap(),
  P("Every status uses an icon and a word as well as a colour, so it reads correctly in black-and-white print and for colour-blind users."),
  H2("4.3 Upload and track documents"),
  ...steps([
    "Go to **Documents**.",
    "Drop files onto the upload area, or click it to choose files (up to 50 files and 100 MB each by default).",
    "Watch the progress bars. Use the tabs above the list (All, Processing, Queued, Needs review, Completed, Failed) and the file-name filter to find a document.",
    "Click a file name to open its page.",
  ]),
  H2("4.4 Work through the review queue"),
  ...steps([
    "Go to **Review queue**. It lists every invoice with errors, warnings or a duplicate flag, with the extractor that produced it.",
    "Click an invoice number to open it.",
    "Compare the fields with the original: use **Original** to download the file, or the **Extracted text** tab to see what was read.",
    "Correct wrong fields and line items, add a note if useful, and click **Save corrections**.",
    "For a warning that is acceptable as it is, click **Mark resolved** next to it.",
  ]),
  figure("10-review-queue.png", "The review queue: error and warning counts, flags, and the source document of each invoice."),
  H2("4.5 Correct an invoice"),
  bullet("Edit any header field: invoice number, date, supplier, customer, currency, subtotal, tax or total."),
  bullet("Edit, add (**+ Add line**) or remove line items."),
  bullet("Dates are read using `Extraction.DateOrder`; currencies must be 3-letter ISO codes such as USD, EUR or GBP."),
  bullet("Every change is stored with the old value, the new value, who made it, when, and your note."),
  bullet("Validation runs again on save, so fixed errors disappear and new problems are flagged at once."),
  H2("4.6 Validation rules"),
  table(["Code", "Level", "Meaning"], [
    ["MISSING_FIELD", "Error or warning", "Error when invoice number, date, supplier or total is missing; warning for other fields."],
    ["INVALID_NUMBER / INVALID_DATE / INVALID_CURRENCY", "Error or warning", "A value could not be read as a number, a date or a known currency."],
    ["LINE_ITEM_MATH", "Error", "Quantity × unit price does not equal the line amount."],
    ["SUBTOTAL_MISMATCH", "Error", "The line items do not add up to the subtotal."],
    ["TOTAL_MISMATCH", "Error", "Subtotal + tax does not equal the total."],
    ["LINES_TOTAL_MISMATCH", "Error", "Line items + tax do not equal the total (when there is no subtotal)."],
    ["UNUSUAL_TAX_RATE", "Warning", "Tax is more than 35% of the subtotal."],
    ["DUPLICATE_INVOICE", "Error", "The same invoice number and supplier exist in another document."],
    ["DUPLICATE_FILE", "Warning", "The exact same file was uploaded before (same SHA-256)."],
    ["LOW_CONFIDENCE", "Warning", "A field's confidence is below the threshold (default 0.7)."],
    ["UNGROUNDED_VALUE", "Warning", "The AI returned a value that is not in the document; it was discarded."],
    ["AI_RULES_DISAGREE", "Warning", "The AI and the rule-based extractor read different values for a field."],
    ["AI_UNAVAILABLE", "Warning", "No AI provider answered; the rule-based extractor was used."],
  ], [3500, 1500, 4360]),
  gap(),
  P("Amounts are compared with a tolerance of 0.02 or 0.1%, whichever is larger, so rounding on the printed invoice does not raise false errors."),
  H2("4.7 Search"),
  table(["Mode", "Best for"], [
    ["Keyword", "Exact invoice numbers, amounts, names and words that appear in the document."],
    ["Semantic", "Questions by meaning, such as \"office furniture\" finding \"ergonomic chair\". Needs an embedding model (Ollama or OpenAI)."],
    ["Hybrid (default)", "Both at once, merged into one ranking."],
  ], [2400, 6960]),
  gap(),
  P("Leave the search box empty and use only the filters to list invoices, for example every EUR invoice over 1,000 that needs review."),
  H2("4.8 Cross-check documents"),
  ...steps([
    "Go to **Cross-check**.",
    "Tick two or more documents, for example the PDFs of a month and the Excel register for the same month, and click **Compare selected**. Or click **Compare whole database**.",
    "Read the tiles: matched pairs, pairs with differences, and invoices with no counterpart.",
    "The findings table lists each difference with both values. Tick **show matches** to see the pairs that agree too.",
  ]),
  H2("4.9 Use the REST API"),
  P("Every endpoint except `/api/health` needs the header `X-API-Key`. The full reference is at `/docs` and in `docs\\api.md`. Examples in PowerShell:"),
  ...code([
    '$api = "http://127.0.0.1:8000/api"',
    '$h = @{ "X-API-Key" = "dev-key-change-me" }',
    "",
    "# upload (curl.exe handles multipart forms)",
    'curl.exe -H "X-API-Key: dev-key-change-me" -F "files=@invoice.pdf" $api/documents',
    "",
    "# status and results",
    'Invoke-RestMethod -Headers $h $api/documents/<id>/status',
    'Invoke-RestMethod -Headers $h $api/documents/<id>',
    "",
    "# search",
    'Invoke-RestMethod -Headers $h "$api/search?q=toner&mode=hybrid&currency=USD"',
    "",
    "# correct a field",
    '$body = \'{"total": 2010.34, "note": "checked against paper copy"}\'',
    'Invoke-RestMethod -Method Patch -Headers $h -ContentType "application/json" `',
    '  -Body $body $api/invoices/<invoice-id>',
    "",
    "# reprocess every failed document",
    'Invoke-RestMethod -Method Post -Headers $h $api/jobs/reprocess-failed',
  ]),
  table(["Endpoint", "Purpose"], [
    ["POST /api/documents", "Upload one or more files (form field `files`). Returns document ids at once; processing runs in the background."],
    ["GET /api/documents/{id}/status", "Status, progress and stage."],
    ["GET /api/documents/{id}", "Full result: invoices, line items, issues, pages, events, jobs."],
    ["GET /api/search", "Keyword, semantic or hybrid search with filters."],
    ["PATCH /api/invoices/{id}", "Manual correction (audited, revalidated)."],
    ["POST /api/issues/{id}/resolve", "Mark a validation issue resolved."],
    ["POST /api/documents/{id}/reprocess", "Process a document again."],
    ["POST /api/jobs/reprocess-failed", "Requeue every failed document."],
    ["POST /api/crosscheck", "Cross-check documents (`document_ids`, or empty for all)."],
    ["GET /api/invoices/review", "The review queue."],
    ["GET /api/stats", "Totals shown on the dashboard."],
  ], [3500, 5860]),
);

// 5 Limits
add(
  H1("5. Limits and good practice"),
  bullet("Accuracy was measured on synthetic documents. Before relying on DocInt, label a sample of your own invoices and run `eval\\evaluate.py` on them."),
  bullet("A cloud model is faster and more accurate than the small local model. On a CPU-only PC, Ollama took a median of 26 s per document and timed out on long invoices."),
  bullet("Poor scans can lose line items even when the header is right. Review line items on low-quality images."),
  bullet("Handwriting and non-Latin scripts were not evaluated."),
  bullet("For production: put the API behind HTTPS, replace the static API keys with single sign-on and per-user roles, add rate limiting, and scan uploads for viruses."),
  bullet("Keep `config\\appsettings.json` and `frontend\\.env.local` out of source control; they hold your keys."),
);

// ---------- document ----------
const doc = new Document({
  creator: "DocInt",
  title: "DocInt user guide",
  description: "Setup guide, process walkthrough and user guide for DocInt",
  styles: {
    default: { document: { run: { font: FONT, size: 22, color: INK }, paragraph: { spacing: { line: 276 } } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 36, bold: true, color: INK },
        paragraph: { spacing: { before: 0, after: 200 }, keepNext: true, keepLines: true, outlineLevel: 0,
          border: { bottom: { style: BorderStyle.SINGLE, size: 6, color: ACCENT, space: 6 } } } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 28, bold: true, color: INK },
        paragraph: { spacing: { before: 320, after: 120 }, keepNext: true, keepLines: true, outlineLevel: 1 } },
      { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 24, bold: true, color: INK },
        paragraph: { spacing: { before: 200, after: 80 }, keepNext: true, keepLines: true, outlineLevel: 2 } },
      { id: "TOC1", name: "toc 1", basedOn: "Normal", next: "Normal", run: { font: FONT, size: 22, bold: true },
        paragraph: { spacing: { before: 100, after: 20 } } },
      { id: "TOC2", name: "toc 2", basedOn: "Normal", next: "Normal", run: { font: FONT, size: 20 },
        paragraph: { spacing: { before: 0, after: 0 }, indent: { left: 300 } } },
    ],
  },
  numbering: { config: numberingConfigs },
  sections: [{
    properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 1273, bottom: 1273, left: 1273, right: 1273 } } },
    headers: { default: new Header({ children: [new Paragraph({
      children: [new TextRun({ text: "DocInt  ·  Setup, walkthrough and user guide", size: 17, color: MUTED })],
      alignment: AlignmentType.RIGHT })] }) },
    footers: { default: new Footer({ children: [new Paragraph({
      children: [new TextRun({ text: "Page ", size: 17, color: MUTED }), new TextRun({ children: [PageNumber.CURRENT], size: 17, color: MUTED })],
      alignment: AlignmentType.CENTER })] }) },
    children: body,
  }],
});

Packer.toBuffer(doc).then((buf) => { fs.writeFileSync(OUT, buf); console.log("wrote", OUT, figNo, "figures"); });
