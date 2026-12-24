"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, fmtMoney } from "@/lib/api";
import { Badge, ErrorBanner } from "@/components/ui";

type Row = {
  id: string; document_id: string; original_filename: string; invoice_number: string | null; invoice_date: string | null;
  supplier_name: string | null; currency: string | null; total: number | null; is_duplicate: boolean;
  extraction_provider: string; open_errors: number; open_warnings: number;
};

export default function ReviewPage() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Row[]>("invoices/review").then(setRows).catch((e) => setError(e.message));
  }, []);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Review queue</h1>
          <div className="muted">Invoices with validation errors, low-confidence or discarded values, or duplicates. Open one to correct it.</div>
        </div>
      </div>
      <ErrorBanner error={error} />
      <div className="card">
        <div className="table-wrap">
          <table>
            <thead><tr><th>Invoice</th><th>Supplier</th><th>Date</th><th className="num">Total</th><th className="num">Errors</th><th className="num">Warnings</th><th>Flags</th><th>Document</th></tr></thead>
            <tbody>
              {rows?.map((r) => (
                <tr key={r.id}>
                  <td><Link href={`/documents/${r.document_id}`}>{r.invoice_number ?? "no number"}</Link></td>
                  <td>{r.supplier_name ?? "—"}</td>
                  <td className="small">{r.invoice_date ?? "—"}</td>
                  <td className="num">{fmtMoney(r.total, r.currency)}</td>
                  <td className="num">{r.open_errors || "—"}</td>
                  <td className="num">{r.open_warnings || "—"}</td>
                  <td>{r.is_duplicate && <Badge status="failed" label="Duplicate" />} <span className="small muted">{r.extraction_provider}</span></td>
                  <td className="small muted">{r.original_filename}</td>
                </tr>
              ))}
              {rows && !rows.length && <tr><td colSpan={8} className="empty">Nothing to review.</td></tr>}
              {!rows && !error && <tr><td colSpan={8} className="empty">Loading…</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
