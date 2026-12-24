export type DocStatus = "queued" | "processing" | "completed" | "needs_review" | "failed";

export interface DocumentRow {
  id: string;
  original_filename: string;
  file_type: string;
  size_bytes: number;
  page_count: number | null;
  status: DocStatus;
  progress: number;
  stage: string | null;
  error_message: string | null;
  duplicate_of: string | null;
  created_at: string;
  processed_at: string | null;
  invoice_count: number;
  open_errors: number;
}

export interface Issue {
  id: number;
  code: string;
  severity: "error" | "warning" | "info";
  field: string | null;
  message: string;
  expected: string | null;
  actual: string | null;
  resolved: boolean;
}

export interface LineItem {
  line_no?: number;
  description: string | null;
  quantity: number | null;
  unit_price: number | null;
  amount: number | null;
}

export interface Invoice {
  id: string;
  document_id: string;
  segment_no: number;
  page_from: number | null;
  page_to: number | null;
  sheet_name: string | null;
  source_kind: "document" | "register";
  invoice_number: string | null;
  invoice_date: string | null;
  supplier_name: string | null;
  customer_name: string | null;
  currency: string | null;
  subtotal: number | null;
  tax: number | null;
  total: number | null;
  field_confidence: Record<string, number>;
  extraction_provider: string | null;
  extraction_model: string | null;
  status: "ok" | "needs_review";
  is_duplicate: boolean;
  corrected: boolean;
  line_items: LineItem[];
  issues: Issue[];
  corrections: { field: string; old_value: string | null; new_value: string | null; note: string | null; corrected_by: string; corrected_at: string }[];
}

export interface DocumentDetail extends DocumentRow {
  mime_type: string;
  sha256: string;
  invoices: Invoice[];
  document_issues: Issue[];
  events: { stage: string; level: string; message: string; duration_ms: number | null; created_at: string }[];
  jobs: { id: number; kind: string; status: string; attempts: number; max_attempts: number; last_error: string | null; created_at: string; finished_at: string | null }[];
  pages: { page_no: number; source: string; sheet_name: string | null; ocr_confidence: number | null; chars: number }[];
}

export async function api<T = unknown>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/proxy/${path}`, { cache: "no-store", ...init });
  const text = await res.text();
  const body = text ? JSON.parse(text) : null;
  if (!res.ok) {
    const d = body?.detail;
    throw new Error(typeof d === "string" ? d : d ? JSON.stringify(d) : `HTTP ${res.status}`);
  }
  return body as T;
}

export const fmtMoney = (v: number | null | undefined, cur?: string | null) =>
  v === null || v === undefined ? "—" : `${cur ? cur + " " : ""}${v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export const fmtDate = (s: string | null | undefined) => (s ? new Date(s).toLocaleString() : "—");

export const fmtBytes = (n: number) =>
  n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`;

export const compact = (n: number) => (n >= 10000 ? new Intl.NumberFormat(undefined, { notation: "compact" }).format(n) : n.toLocaleString());
