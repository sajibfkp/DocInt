"use client";
import Link from "next/link";
import { FormEvent, useState } from "react";
import { api, fmtMoney } from "@/lib/api";
import { Badge, ErrorBanner } from "@/components/ui";

type Hit = {
  invoice_id: string; document_id: string; original_filename: string; file_type: string; invoice_number: string | null;
  invoice_date: string | null; supplier_name: string | null; customer_name: string | null; currency: string | null;
  total: number | null; status: string; score: number; snippet: string | null; source_kind: string;
};

const EMPTY = { supplier: "", invoice_number: "", currency: "", status: "", file_type: "", date_from: "", date_to: "", min_total: "", max_total: "" };

function Snippet({ text }: { text: string | null }) {
  if (!text) return null;
  // keyword snippets mark matches with « »; render them as <mark> without injecting HTML
  const parts = text.split(/(«[^»]*»)/g);
  return (
    <div className="small muted" style={{ marginTop: 3 }}>
      {parts.map((p, i) => (p.startsWith("«") ? <mark key={i}>{p.slice(1, -1)}</mark> : <span key={i}>{p}</span>))}
    </div>
  );
}

export default function SearchPage() {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [f, setF] = useState(EMPTY);
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function run(e?: FormEvent) {
    e?.preventDefault();
    setLoading(true);
    try {
      const p = new URLSearchParams({ mode });
      if (q.trim()) p.set("q", q.trim());
      Object.entries(f).forEach(([k, v]) => v && p.set(k, v));
      const r = await api<{ items: Hit[]; notes: string[] }>(`search?${p}`);
      setHits(r.items);
      setNotes(r.notes);
      setError(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }

  const set = (k: keyof typeof EMPTY) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Search</h1>
          <div className="muted">Keyword search over extracted text and fields, semantic search by meaning, or both.</div>
        </div>
      </div>
      <form className="card" onSubmit={run}>
        <div className="row">
          <input style={{ flex: 1, minWidth: 260 }} placeholder="e.g. INV-2026-0107, toner cartridges, consulting invoices from Northwind"
            value={q} onChange={(e) => setQ(e.target.value)} maxLength={500} />
          <select value={mode} onChange={(e) => setMode(e.target.value)} aria-label="search mode">
            <option value="hybrid">Hybrid</option>
            <option value="keyword">Keyword</option>
            <option value="semantic">Semantic</option>
          </select>
          <button className="primary" type="submit" disabled={loading}>{loading ? "Searching…" : "Search"}</button>
          <button type="button" onClick={() => { setF(EMPTY); setQ(""); setHits(null); }}>Clear</button>
        </div>
        <div className="filters">
          <label className="field">Supplier<input value={f.supplier} onChange={set("supplier")} /></label>
          <label className="field">Invoice number<input value={f.invoice_number} onChange={set("invoice_number")} /></label>
          <label className="field">Currency<input value={f.currency} maxLength={3} onChange={set("currency")} /></label>
          <label className="field">Status
            <select value={f.status} onChange={set("status")}><option value="">Any</option><option value="ok">OK</option><option value="needs_review">Needs review</option></select>
          </label>
          <label className="field">File type
            <select value={f.file_type} onChange={set("file_type")}><option value="">Any</option>{["pdf", "image", "xlsx", "xls", "csv"].map((t) => <option key={t}>{t}</option>)}</select>
          </label>
          <label className="field">Date from<input type="date" value={f.date_from} onChange={set("date_from")} /></label>
          <label className="field">Date to<input type="date" value={f.date_to} onChange={set("date_to")} /></label>
          <label className="field">Min total<input type="number" value={f.min_total} onChange={set("min_total")} /></label>
          <label className="field">Max total<input type="number" value={f.max_total} onChange={set("max_total")} /></label>
        </div>
      </form>
      <ErrorBanner error={error} />
      {notes.map((n, i) => <div key={i} className="banner banner-warn">{n}</div>)}
      {hits && (
        <div className="card">
          <h2>{hits.length} result(s)</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Invoice</th><th>Date</th><th>Supplier → Customer</th><th className="num">Total</th><th>Status</th><th>Source</th><th className="num">Score</th></tr></thead>
              <tbody>
                {hits.map((h) => (
                  <tr key={h.invoice_id}>
                    <td><Link href={`/documents/${h.document_id}`}>{h.invoice_number ?? "no number"}</Link><Snippet text={h.snippet} /></td>
                    <td className="small">{h.invoice_date ?? "—"}</td>
                    <td className="small">{h.supplier_name ?? "—"} → {h.customer_name ?? "—"}</td>
                    <td className="num">{fmtMoney(h.total, h.currency)}</td>
                    <td><Badge status={h.status} /></td>
                    <td className="small">{h.original_filename}<div className="muted">{h.source_kind === "register" ? "spreadsheet row" : h.file_type}</div></td>
                    <td className="num small muted">{h.score ? h.score.toFixed(3) : "—"}</td>
                  </tr>
                ))}
                {!hits.length && <tr><td colSpan={7} className="empty">Nothing found.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}
