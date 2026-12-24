"use client";
import { useEffect, useState } from "react";
import { api, fmtDate, Invoice, LineItem } from "@/lib/api";
import { Badge, Confidence } from "./ui";

const FIELDS: { key: keyof Invoice; label: string; type?: string }[] = [
  { key: "invoice_number", label: "Invoice number" },
  { key: "invoice_date", label: "Invoice date", type: "date" },
  { key: "supplier_name", label: "Supplier" },
  { key: "customer_name", label: "Customer" },
  { key: "currency", label: "Currency" },
  { key: "subtotal", label: "Subtotal", type: "number" },
  { key: "tax", label: "Tax", type: "number" },
  { key: "total", label: "Total", type: "number" },
];

type Form = Record<string, string>;

const toForm = (inv: Invoice): Form =>
  Object.fromEntries(FIELDS.map((f) => [f.key, inv[f.key] === null || inv[f.key] === undefined ? "" : String(inv[f.key])]));

export function InvoiceEditor({ invoice, onSaved }: { invoice: Invoice; onSaved: (inv: Invoice) => void }) {
  const [form, setForm] = useState<Form>(toForm(invoice));
  const [items, setItems] = useState<LineItem[]>(invoice.line_items);
  const [itemsDirty, setItemsDirty] = useState(false);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    setForm(toForm(invoice));
    setItems(invoice.line_items);
    setItemsDirty(false);
  }, [invoice]);

  const original = toForm(invoice);
  const dirtyFields = FIELDS.filter((f) => form[f.key] !== original[f.key]).map((f) => f.key);
  const flagged = new Set(invoice.issues.filter((i) => !i.resolved && i.severity !== "info").map((i) => i.field));

  async function save() {
    setSaving(true);
    setMsg(null);
    try {
      const body: Record<string, unknown> = { note: note || undefined };
      for (const k of dirtyFields) {
        const f = FIELDS.find((x) => x.key === k)!;
        const v = form[k].trim();
        body[k] = v === "" ? null : f.type === "number" ? Number(v) : v;
      }
      if (itemsDirty) {
        body.line_items = items.map((li) => ({
          description: li.description || null,
          quantity: li.quantity === null || (li.quantity as unknown) === "" ? null : Number(li.quantity),
          unit_price: li.unit_price === null || (li.unit_price as unknown) === "" ? null : Number(li.unit_price),
          amount: li.amount === null || (li.amount as unknown) === "" ? null : Number(li.amount),
        }));
      }
      const updated = await api<Invoice>(`invoices/${invoice.id}`, {
        method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
      });
      setNote("");
      setMsg({ ok: true, text: "Saved. Validation re-run on the corrected values." });
      onSaved(updated);
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setSaving(false);
    }
  }

  async function resolve(id: number) {
    await api(`issues/${id}/resolve`, { method: "POST" });
    onSaved(await api<Invoice>(`invoices/${invoice.id}`));
  }

  const setItem = (i: number, k: keyof LineItem, v: string) => {
    setItems((prev) => prev.map((li, idx) => (idx === i ? { ...li, [k]: v } : li)));
    setItemsDirty(true);
  };

  const where = invoice.sheet_name ? `sheet “${invoice.sheet_name}”` : invoice.page_from ? `pages ${invoice.page_from}–${invoice.page_to}` : "";
  return (
    <div>
      <div className="row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
        <div className="row">
          <Badge status={invoice.status} />
          {invoice.is_duplicate && <Badge status="failed" label="Duplicate" />}
          {invoice.corrected && <Badge status="info" label="Manually corrected" />}
          <span className="muted small">
            {where} · {invoice.source_kind === "register" ? "spreadsheet row" : "document"} · extracted by{" "}
            <strong>{invoice.extraction_provider}</strong>{invoice.extraction_model ? ` (${invoice.extraction_model})` : ""}
          </span>
        </div>
      </div>

      <div className="fields">
        {FIELDS.map((f) => (
          <label key={f.key} className="field">
            <span className="lbl">{f.label}<Confidence value={invoice.field_confidence?.[f.key]} /></span>
            <input
              type={f.type === "number" ? "number" : f.type === "date" ? "date" : "text"}
              step={f.type === "number" ? "0.01" : undefined}
              maxLength={f.key === "currency" ? 3 : 300}
              value={form[f.key]}
              placeholder="not found"
              className={flagged.has(f.key) ? "input-flag" : ""}
              onChange={(e) => setForm({ ...form, [f.key]: f.key === "currency" ? e.target.value.toUpperCase() : e.target.value })}
            />
          </label>
        ))}
      </div>

      <h3 style={{ marginTop: 18 }}>Line items ({items.length})</h3>
      <div className="table-wrap">
        <table className="items-table">
          <thead><tr><th>#</th><th>Description</th><th className="num">Qty</th><th className="num">Unit price</th><th className="num">Amount</th><th></th></tr></thead>
          <tbody>
            {items.map((li, i) => (
              <tr key={i}>
                <td className="muted small">{i + 1}</td>
                <td><input value={li.description ?? ""} onChange={(e) => setItem(i, "description", e.target.value)} /></td>
                <td style={{ width: 90 }}><input type="number" value={li.quantity ?? ""} onChange={(e) => setItem(i, "quantity", e.target.value)} /></td>
                <td style={{ width: 120 }}><input type="number" step="0.01" value={li.unit_price ?? ""} onChange={(e) => setItem(i, "unit_price", e.target.value)} /></td>
                <td style={{ width: 120 }}><input type="number" step="0.01" value={li.amount ?? ""} onChange={(e) => setItem(i, "amount", e.target.value)} /></td>
                <td><button className="link small" onClick={() => { setItems(items.filter((_, x) => x !== i)); setItemsDirty(true); }}>Remove</button></td>
              </tr>
            ))}
            {!items.length && <tr><td colSpan={6} className="empty">No line items found.</td></tr>}
          </tbody>
        </table>
      </div>
      <button className="link small" style={{ marginTop: 6 }} onClick={() => { setItems([...items, { description: "", quantity: null, unit_price: null, amount: null }]); setItemsDirty(true); }}>+ Add line</button>

      <div className="row" style={{ marginTop: 16 }}>
        <input style={{ flex: 1, minWidth: 220 }} placeholder="Correction note (optional)" value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
        <button className="primary" disabled={saving || (!dirtyFields.length && !itemsDirty)} onClick={save}>
          {saving ? "Saving…" : `Save corrections${dirtyFields.length || itemsDirty ? ` (${dirtyFields.length + (itemsDirty ? 1 : 0)})` : ""}`}
        </button>
      </div>
      {msg && <div className={`banner ${msg.ok ? "banner-ok" : "banner-error"}`} style={{ marginTop: 10 }}>{msg.text}</div>}

      <h3 style={{ marginTop: 20 }}>Validation ({invoice.issues.filter((i) => !i.resolved).length} open)</h3>
      {invoice.issues.length === 0 && <div className="muted small">No issues — all checks passed.</div>}
      {invoice.issues.map((i) => (
        <div key={i.id} className={`issue ${i.resolved ? "resolved" : ""}`}>
          <Badge status={i.severity} />
          <div className="msg">
            <div>{i.message}</div>
            <div className="code">{i.code}{i.field ? ` · ${i.field}` : ""}{i.expected ? ` · expected ${i.expected}` : ""}</div>
          </div>
          {!i.resolved && i.severity !== "info" && <button className="link small" onClick={() => resolve(i.id)}>Mark resolved</button>}
          {i.resolved && <span className="small muted">resolved</span>}
        </div>
      ))}

      {invoice.corrections.length > 0 && (
        <>
          <h3 style={{ marginTop: 20 }}>Correction history</h3>
          <table>
            <thead><tr><th>Field</th><th>Old</th><th>New</th><th>Note</th><th>By</th><th>When</th></tr></thead>
            <tbody>
              {invoice.corrections.map((c, i) => (
                <tr key={i}><td className="mono">{c.field}</td><td>{c.old_value ?? "—"}</td><td>{c.new_value ?? "—"}</td>
                  <td className="small">{c.note ?? ""}</td><td className="small muted">{c.corrected_by}</td><td className="small muted">{fmtDate(c.corrected_at)}</td></tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}
