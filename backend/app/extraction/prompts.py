"""Prompts used for AI extraction (also reproduced in docs/ai-prompts-and-disclosure.md)."""

PROMPT_VERSION = "invoice-extract-v1"

SYSTEM_PROMPT = """You extract invoice data from text produced by PDF text extraction or OCR.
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
"""

USER_TEMPLATE = """Document text ({where}):
<<<
{text}
>>>
Return the JSON object."""
