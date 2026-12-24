"use client";
import { useEffect, useState } from "react";
import { api, DocumentRow } from "@/lib/api";
import { Badge, ErrorBanner, StatTile } from "@/components/ui";

type Finding = {
  id: number; invoice_number: string; kind: string; field: string | null; left_value: string | null; right_value: string | null;
  severity: string; left_file: string | null; right_file: string | null;
};
type Run = { id: string; matched_pairs: number; mismatches: number; unmatched: number; findings: Finding[] };

export default function CrossCheckPage() {
  const [docs, setDocs] = useState<DocumentRow[]>([]);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showMatches, setShowMatches] = useState(false);

  useEffect(() => {
    api<{ items: DocumentRow[] }>("documents?limit=500")
      .then((r) => setDocs(r.items.filter((d) => d.invoice_count > 0)))
      .catch((e) => setError(e.message));
  }, []);

  const toggle = (id: string) => {
    const n = new Set(picked);
    if (n.has(id)) n.delete(id); else n.add(id);
    setPicked(n);
  };

  async function go(all: boolean) {
    setBusy(true);
    try {
      setRun(await api<Run>("crosscheck", {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ document_ids: all ? [] : Array.from(picked) }),
      }));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const findings = run?.findings.filter((f) => showMatches || f.kind !== "match") ?? [];
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Cross verification</h1>
          <div className="muted">Match the same invoice across documents — PDF against PDF, or PDF against an Excel/CSV register — and list every difference.</div>
        </div>
      </div>
      <ErrorBanner error={error} />
      <div className="split">
        <div className="card">
          <h2>Documents ({picked.size} selected)</h2>
          <div className="table-wrap" style={{ maxHeight: 360 }}>
            <table>
              <thead><tr><th></th><th>File</th><th>Type</th><th className="num">Invoices</th></tr></thead>
              <tbody>
                {docs.map((d) => (
                  <tr key={d.id} onClick={() => toggle(d.id)} style={{ cursor: "pointer" }}>
                    <td><input type="checkbox" checked={picked.has(d.id)} readOnly aria-label={`select ${d.original_filename}`} /></td>
                    <td>{d.original_filename}</td><td className="mono">{d.file_type}</td><td className="num">{d.invoice_count}</td>
                  </tr>
                ))}
                {!docs.length && <tr><td colSpan={4} className="empty">No processed documents with invoices.</td></tr>}
              </tbody>
            </table>
          </div>
          <div className="row" style={{ marginTop: 12 }}>
            <button className="primary" disabled={busy || picked.size < 2} onClick={() => go(false)}>Compare selected</button>
            <button disabled={busy} onClick={() => go(true)}>Compare whole database</button>
          </div>
        </div>
        <div className="card">
          <h2>How matching works</h2>
          <p className="small muted">Invoices are paired by invoice number (ignoring case, spaces and punctuation). For each
            pair the date, supplier, customer, currency, subtotal, tax, total and line-item totals are compared.
            A spreadsheet row is preferred as the compared side, the PDF as the reference.</p>
        </div>
      </div>
      {run && (
        <div className="grid-tiles" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
          <StatTile label="Matched pairs" value={run.matched_pairs} />
          <StatTile label="Pairs with differences" value={run.mismatches} />
          <StatTile label="Invoices with no counterpart" value={run.unmatched} />
        </div>
      )}
      {run && (
        <div className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2>Findings</h2>
            <label className="small row" style={{ gap: 6 }}><input type="checkbox" checked={showMatches} onChange={(e) => setShowMatches(e.target.checked)} /> show matches</label>
          </div>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Invoice</th><th>Result</th><th>Field</th><th>Reference document</th><th>Value</th><th>Compared document</th><th>Value</th></tr></thead>
              <tbody>
                {findings.map((f) => (
                  <tr key={f.id}>
                    <td className="mono">{f.invoice_number}</td>
                    <td><Badge status={f.kind} /></td>
                    <td className="mono">{f.field ?? "—"}</td>
                    <td className="small">{f.left_file ?? "—"}</td>
                    <td className="num">{f.kind === "missing_counterpart" ? "—" : f.left_value ?? "—"}</td>
                    <td className="small">{f.right_file ?? "—"}</td>
                    <td className="num">{f.right_value ?? "—"}</td>
                  </tr>
                ))}
                {!findings.length && <tr><td colSpan={7} className="empty">No differences found.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}
