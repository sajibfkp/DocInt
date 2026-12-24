# AI prompts and disclosure of AI-assisted development

## 1. Prompts used by the application

The system makes exactly one kind of LLM call: invoice field extraction. The prompt lives in
`backend/app/extraction/prompts.py` (version `invoice-extract-v1`) and is the same for OpenAI, Anthropic and
Ollama. JSON output is requested with `response_format: json_object` (OpenAI) and `format: "json"` (Ollama); for
Anthropic it is requested in the prompt and parsed defensively. Temperature is 0.

**System prompt**

```text
You extract invoice data from text produced by PDF text extraction or OCR.
Return ONLY one JSON object, no prose, with exactly these keys:

{
  "invoice_number": string or null,
  "invoice_date":   "YYYY-MM-DD" or null,
  "supplier_name":  string or null,
  "customer_name":  string or null,
  "currency":       3-letter ISO 4217 code or null,
  "subtotal":       number or null,
  "tax":            number or null,
  "total":          number or null,
  "line_items": [ {"description": string or null, "quantity": number or null,
                   "unit_price": number or null, "amount": number or null} ],
  "confidence": {"invoice_number": 0-1, "invoice_date": 0-1, "supplier_name": 0-1,
                 "customer_name": 0-1, "currency": 0-1, "subtotal": 0-1, "tax": 0-1, "total": 0-1}
}

Rules:
1. Use only information printed in the text. Never guess, infer from context, or invent a value.
   If a field is absent, cut off or unreadable, return null for it and a low confidence.
2. Do NOT calculate subtotal, tax or total from other numbers. Report only what is printed.
3. Numbers: plain JSON numbers, no currency symbols or thousands separators (1,234.50 -> 1234.5).
4. invoice_date: the issue date (not the due date), converted to YYYY-MM-DD. If day and month
   order is ambiguous (e.g. 03/04/2026), still convert but give it confidence 0.5 or less.
5. currency: only when a code or an unambiguous symbol is printed (EUR/€, GBP/£). A bare "$"
   maps to "USD" with confidence 0.6 or less.
6. supplier_name is the party issuing the invoice (seller/vendor); customer_name is the party
   billed ("Bill To", "Customer"). Use the company name only, not the address.
7. line_items: one entry per printed item row, in order. Do not include subtotal/tax/total rows.
8. confidence: how sure you are that the value is printed and was read correctly.
```

**User message**

```text
Document text (pages {from}-{to} | sheet {name}):
<<<
{text reconstructed line by line from the PDF text layer or OCR}
>>>
Return the JSON object.
```

**Why these rules.** Rules 1–2 target the brief's "without inventing values". Totals in particular must never be
computed by the model, because otherwise the validation step could not catch arithmetic errors on the document.
Rule 4 makes ambiguous dates show up as low confidence, so they are reviewed. The prompt alone is not trusted:
every value is grounded against the text in code (`Grounder` in `extractor.py`), and anything not found there is
discarded.

**Embeddings.** Page chunks (about 1200 characters) are embedded with `text-embedding-3-small` at 768 dimensions
(OpenAI) or `nomic-embed-text` (Ollama). No prompt is involved.

**Data sent to AI providers.** With a cloud key configured, the extracted text of each invoice segment (up to
`MaxCharsPerCall` characters) and the page chunks for embeddings are sent to that provider. With no key, nothing
leaves the machine: Ollama runs locally. Choose the configuration according to the data-protection rules for the
documents you process.

## 2. Disclosure of AI-assisted development

This project was built with an AI coding assistant (**Claude Code**, Anthropic, model Claude Opus 5.5), directed and
reviewed by the candidate.

| Area | What the AI assistant did | What the candidate did |
|---|---|---|
| Requirements | — | Supplied the brief, and chose the stack (FastAPI + Next.js), PostgreSQL + pgvector, the configurable cloud provider with Ollama fallback, and the deliverables (docs + labeled samples) |
| Architecture & code | Proposed the design and wrote the backend, frontend, SQL schema, sample generator, tests and evaluation script | Reviewed design decisions and code; ran the system |
| Debugging | Fixed issues surfaced by running the tests and evaluation (European number format, OCR text without spaces, label/value in another column, pgvector type cast) | Confirmed fixes against the evaluation numbers |
| Documentation | Drafted README, architecture, schema, API docs and this disclosure | Reviewed and edited |
| Evaluation | Wrote the harness; the numbers in `evaluation-report.md` come from actually running it | Checked the runs |

**Main instruction given to the assistant (paraphrased from the session):**
"Build the attached AI Engineer task (document intelligence system) in E:\Career_Guide\DocInt, like our other
projects; have a configuration to set the API key and, if not given or not responding, fall back to local Ollama;
put the SQL script in a file, and include the required documents." After clarifying questions, the choices were:
Python FastAPI + Next.js, PostgreSQL + pgvector, provider choice in config, and both deliverable docs and a
labeled sample dataset.

All sample documents are **synthetic**: fictitious company names, generated by `samples/generate_samples.py`. No
real customer data was used for development, testing or evaluation.
