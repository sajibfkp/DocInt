"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, DocumentDetail, fmtBytes, fmtDate, fmtMoney, Invoice } from "@/lib/api";
import { Badge, ErrorBanner, Meter } from "@/components/ui";
import { InvoiceEditor } from "@/components/invoice-editor";

export default function DocumentPage() {
  const { id } = useParams<{ id: string }>();
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sel, setSel] = useState(0);
  const [tab, setTab] = useState<"invoices" | "text" | "history">("invoices");
  const [page, setPage] = useState<{ page_no: number; text: string; source: string } | null>(null);

  const load = useCallback(async () => {
    try {
      setDoc(await api<DocumentDetail>(`documents/${id}`));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [id]);

  const active = doc && (doc.status === "queued" || doc.status === "processing");
  useEffect(() => {
    load();
    if (!active && doc) return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load, active]);

  async function reprocess() {
    try {
      await api(`documents/${id}/reprocess`, { method: "POST" });
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function showPage(n: number) {
    setPage(await api(`documents/${id}/pages/${n}`));
  }

  function onSaved(inv: Invoice) {
    setDoc((d) => (d ? { ...d, invoices: d.invoices.map((x) => (x.id === inv.id ? { ...x, ...inv } : x)) } : d));
    load();
  }

  if (!doc) return <><ErrorBanner error={error} /><div className="muted">Loading…</div></>;
  const inv = doc.invoices[sel];
  return (
    <>
      <div className="small"><Link href="/">← Documents</Link></div>
      <div className="page-head">
        <div>
          <h1>{doc.original_filename}</h1>
          <div className="row muted small">
            <Badge status={doc.status} />
            <span className="mono">{doc.file_type}</span>
            <span>{doc.page_count ?? "?"} page(s)</span>
            <span>{fmtBytes(doc.size_bytes)}</span>
            <span>uploaded {fmtDate(doc.created_at)}</span>
            {doc.processed_at && <span>processed {fmtDate(doc.processed_at)}</span>}
          </div>
        </div>
        <div className="row">
          <a className="btn" href={`/api/proxy/documents/${doc.id}/file`}>↓ Original</a>
          <button onClick={reprocess} disabled={!!active}>↻ Reprocess</button>
        </div>
      </div>
      <ErrorBanner error={error} />
      {active && <div className="card"><Meter value={doc.progress} label={doc.stage ?? ""} /></div>}
      {doc.status === "failed" && <div className="banner banner-error"><strong>Processing failed:</strong> {doc.error_message}</div>}
      {doc.document_issues.map((i) => (
        <div key={i.id} className={`banner ${i.severity === "error" ? "banner-error" : "banner-warn"}`}>
          <Badge status={i.severity} /> {i.message} <span className="code">{i.code}</span>
        </div>
      ))}

      <div className="tabs">
        <button className={tab === "invoices" ? "on" : ""} onClick={() => setTab("invoices")}>Extracted data ({doc.invoices.length})</button>
        <button className={tab === "text" ? "on" : ""} onClick={() => { setTab("text"); if (!page && doc.pages.length) showPage(doc.pages[0].page_no); }}>Extracted text ({doc.pages.length})</button>
        <button className={tab === "history" ? "on" : ""} onClick={() => setTab("history")}>Processing history</button>
      </div>

      {tab === "invoices" && (
        doc.invoices.length === 0 ? (
          <div className="card empty">{active ? "Processing…" : "No invoices were extracted from this document."}</div>
        ) : (
          <div className="split">
            <div className="card">{inv && <InvoiceEditor invoice={inv} onSaved={onSaved} />}</div>
            <div className="card">
              <h2>Invoices in this document</h2>
              <table>
                <thead><tr><th>Invoice</th><th className="num">Total</th><th>Status</th></tr></thead>
                <tbody>
                  {doc.invoices.map((x, i) => (
                    <tr key={x.id} onClick={() => setSel(i)} style={{ cursor: "pointer", background: i === sel ? "#f2f8ff" : undefined }}>
                      <td>{x.invoice_number ?? <span className="muted">no number</span>}
                        <div className="muted small">{x.supplier_name ?? ""}</div></td>
                      <td className="num">{fmtMoney(x.total, x.currency)}</td>
                      <td><Badge status={x.status} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )
      )}

      {tab === "text" && (
        <div className="split">
          <div className="card">
            {page ? (
              <>
                <h2>Page {page.page_no} <span className="muted small">· {page.source === "ocr" ? "OCR" : page.source === "sheet" ? "spreadsheet" : "text layer"}</span></h2>
                <div className="pagetext">{page.text || "(no text)"}</div>
              </>
            ) : <div className="muted">Select a page.</div>}
          </div>
          <div className="card">
            <h2>Pages</h2>
            <div className="table-wrap" style={{ maxHeight: 460 }}>
              <table>
                <thead><tr><th>Page</th><th>Source</th><th className="num">OCR conf.</th><th className="num">Chars</th></tr></thead>
                <tbody>
                  {doc.pages.map((p) => (
                    <tr key={p.page_no} onClick={() => showPage(p.page_no)} style={{ cursor: "pointer", background: page?.page_no === p.page_no ? "#f2f8ff" : undefined }}>
                      <td>{p.sheet_name ?? p.page_no}</td>
                      <td>{p.source === "failed" ? <Badge status="failed" label="Unreadable" /> : p.source}</td>
                      <td className="num">{p.ocr_confidence !== null ? `${Math.round(p.ocr_confidence * 100)}%` : "—"}</td>
                      <td className="num">{p.chars.toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === "history" && (
        <div className="split">
          <div className="card">
            <h2>Timeline</h2>
            <ul className="timeline">
              {doc.events.map((e, i) => (
                <li key={i}>
                  <span className="small muted">{new Date(e.created_at).toLocaleTimeString()}</span>
                  <span>
                    {e.level !== "info" && <Badge status={e.level} />} <strong>{e.stage}</strong> — {e.message}
                    {e.duration_ms !== null && <span className="muted small"> · {(e.duration_ms / 1000).toFixed(2)} s</span>}
                  </span>
                </li>
              ))}
            </ul>
          </div>
          <div className="card">
            <h2>Jobs</h2>
            <table>
              <thead><tr><th>#</th><th>Kind</th><th>Status</th><th className="num">Attempts</th></tr></thead>
              <tbody>
                {doc.jobs.map((j) => (
                  <tr key={j.id} title={j.last_error ?? ""}>
                    <td>{j.id}</td><td>{j.kind}</td>
                    <td><Badge status={j.status === "succeeded" ? "ok" : j.status === "running" ? "processing" : j.status} label={j.status} /></td>
                    <td className="num">{j.attempts}/{j.max_attempts}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="small muted" style={{ marginTop: 10 }}>SHA-256 <span className="mono">{doc.sha256?.slice(0, 16)}…</span></div>
          </div>
        </div>
      )}
    </>
  );
}
