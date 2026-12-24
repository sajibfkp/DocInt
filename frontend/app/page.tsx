"use client";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, compact, DocumentRow, fmtBytes, fmtDate } from "@/lib/api";
import { Badge, ErrorBanner, Meter, StatTile } from "@/components/ui";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv";
const FILTERS = [
  { key: "", label: "All" },
  { key: "processing", label: "Processing" },
  { key: "queued", label: "Queued" },
  { key: "needs_review", label: "Needs review" },
  { key: "completed", label: "Completed" },
  { key: "failed", label: "Failed" },
];

type UploadResult = { filename: string; accepted: boolean; error?: string; document_id?: string; duplicate_of?: string | null };
type Stats = { documents: Record<string, number>; invoices: number; invoices_needing_review: number; duplicate_invoices: number };

export default function DocumentsPage() {
  const [docs, setDocs] = useState<DocumentRow[]>([]);
  const [total, setTotal] = useState(0);
  const [stats, setStats] = useState<Stats | null>(null);
  const [filter, setFilter] = useState("");
  const [q, setQ] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [results, setResults] = useState<UploadResult[]>([]);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const params = new URLSearchParams({ limit: "200" });
      if (filter) params.set("status", filter);
      if (q) params.set("q", q);
      const [list, st] = await Promise.all([api<{ total: number; items: DocumentRow[] }>(`documents?${params}`), api<Stats>("stats")]);
      setDocs(list.items);
      setTotal(list.total);
      setStats(st);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [filter, q]);

  const busy = docs.some((d) => d.status === "queued" || d.status === "processing");
  useEffect(() => {
    load();
    const t = setInterval(load, busy ? 1500 : 8000);
    return () => clearInterval(t);
  }, [load, busy]);

  async function upload(files: FileList | File[]) {
    const list = Array.from(files);
    if (!list.length) return;
    setUploading(true);
    setResults([]);
    try {
      const fd = new FormData();
      list.forEach((f) => fd.append("files", f));
      const r = await api<{ files: UploadResult[] }>("documents", { method: "POST", body: fd });
      setResults(r.files);
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setUploading(false);
      if (input.current) input.current.value = "";
    }
  }

  async function reprocess(id: string) {
    try {
      await api(`documents/${id}/reprocess`, { method: "POST" });
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function reprocessFailed() {
    try {
      const r = await api<{ queued: number }>("jobs/reprocess-failed", { method: "POST" });
      setResults([{ filename: `${r.queued} failed document(s) queued again`, accepted: true }]);
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const s = stats?.documents ?? {};
  const allDocs = Object.values(s).reduce((a, b) => a + b, 0);
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Documents</h1>
          <div className="muted">Upload invoices, receipts, scans and spreadsheets. Processing runs in the background.</div>
        </div>
        {(s.failed ?? 0) > 0 && <button onClick={reprocessFailed}>↻ Reprocess all failed ({s.failed})</button>}
      </div>
      <ErrorBanner error={error} />

      <div className="grid-tiles">
        <StatTile label="Documents" value={compact(allDocs)} hint={`${compact((s.queued ?? 0) + (s.processing ?? 0))} in progress`} />
        <StatTile label="Completed" value={compact(s.completed ?? 0)} />
        <StatTile label="Needs review" value={compact(s.needs_review ?? 0)} hint={`${compact(stats?.invoices_needing_review ?? 0)} invoice(s)`} />
        <StatTile label="Failed" value={compact(s.failed ?? 0)} />
        <StatTile label="Invoices extracted" value={compact(stats?.invoices ?? 0)} hint={`${compact(stats?.duplicate_invoices ?? 0)} duplicate(s)`} />
      </div>

      <div className="card">
        <div
          className={`drop ${over ? "over" : ""}`}
          onClick={() => input.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); upload(e.dataTransfer.files); }}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
        >
          <strong>{uploading ? "Uploading…" : "Drop files here or click to choose"}</strong>
          <span className="muted small">PDF, JPG, PNG, TIFF, XLSX, XLS, CSV — several at once</span>
          <input ref={input} type="file" multiple accept={ACCEPT} hidden onChange={(e) => e.target.files && upload(e.target.files)} />
        </div>
        {results.length > 0 && (
          <div className="upload-results">
            {results.map((r, i) => (
              <div key={i} className="row small">
                <Badge status={r.accepted ? "ok" : "failed"} label={r.accepted ? "Accepted" : "Rejected"} />
                <span>{r.filename}</span>
                {r.error && <span className="muted">— {r.error}</span>}
                {r.duplicate_of && <span className="muted">— identical file uploaded before</span>}
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="card">
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
          <div className="tabs" style={{ marginBottom: 0, borderBottom: "none" }}>
            {FILTERS.map((f) => (
              <button key={f.key} className={filter === f.key ? "on" : ""} onClick={() => setFilter(f.key)}>
                {f.label}{f.key && s[f.key] ? ` · ${s[f.key]}` : ""}
              </button>
            ))}
          </div>
          <input placeholder="Filter by file name" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 220 }} />
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>File</th><th>Type</th><th className="num">Pages</th><th>Status</th><th>Progress</th>
                <th className="num">Invoices</th><th className="num">Open errors</th><th>Uploaded</th><th></th>
              </tr>
            </thead>
            <tbody>
              {docs.map((d) => (
                <tr key={d.id}>
                  <td>
                    <Link href={`/documents/${d.id}`}>{d.original_filename}</Link>
                    <div className="muted small">{fmtBytes(d.size_bytes)}{d.duplicate_of ? " · duplicate file" : ""}</div>
                  </td>
                  <td className="mono">{d.file_type}</td>
                  <td className="num">{d.page_count ?? "—"}</td>
                  <td><Badge status={d.status} /></td>
                  <td>
                    {d.status === "failed"
                      ? <span className="small muted" title={d.error_message ?? ""}>{(d.error_message ?? "").slice(0, 60)}</span>
                      : <Meter value={d.progress} label={d.stage ?? ""} />}
                  </td>
                  <td className="num">{d.invoice_count}</td>
                  <td className="num">{d.open_errors || "—"}</td>
                  <td className="small muted">{fmtDate(d.created_at)}</td>
                  <td>{(d.status === "failed" || d.status === "needs_review" || d.status === "completed") &&
                    <button className="link small" onClick={() => reprocess(d.id)}>Reprocess</button>}</td>
                </tr>
              ))}
              {!docs.length && <tr><td colSpan={9} className="empty">No documents yet.</td></tr>}
            </tbody>
          </table>
        </div>
        {total > docs.length && <div className="muted small" style={{ marginTop: 8 }}>Showing {docs.length} of {total}</div>}
      </div>
    </>
  );
}
