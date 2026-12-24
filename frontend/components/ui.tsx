"use client";
import type { ReactNode } from "react";

// Status colours are reserved for state and always paired with an icon + label (never colour alone).
const STATUS: Record<string, { tone: string; icon: string; label: string }> = {
  queued: { tone: "neutral", icon: "○", label: "Queued" },
  processing: { tone: "info", icon: "◐", label: "Processing" },
  completed: { tone: "good", icon: "✓", label: "Completed" },
  ok: { tone: "good", icon: "✓", label: "OK" },
  needs_review: { tone: "warning", icon: "!", label: "Needs review" },
  failed: { tone: "critical", icon: "✕", label: "Failed" },
  error: { tone: "critical", icon: "✕", label: "Error" },
  warning: { tone: "warning", icon: "!", label: "Warning" },
  info: { tone: "neutral", icon: "i", label: "Info" },
  match: { tone: "good", icon: "✓", label: "Match" },
  mismatch: { tone: "critical", icon: "≠", label: "Mismatch" },
  missing_counterpart: { tone: "warning", icon: "?", label: "No counterpart" },
};

export function Badge({ status, label }: { status: string; label?: string }) {
  const s = STATUS[status] ?? { tone: "neutral", icon: "•", label: status };
  return (
    <span className={`badge tone-${s.tone}`}>
      <span className="badge-icon" aria-hidden>{s.icon}</span>
      {label ?? s.label}
    </span>
  );
}

export function Meter({ value, label }: { value: number; label?: string }) {
  const v = Math.max(0, Math.min(100, value));
  return (
    <div className="meter-wrap" title={label ?? `${v}%`}>
      <div className="meter" role="progressbar" aria-valuenow={v} aria-valuemin={0} aria-valuemax={100}>
        <div className="meter-fill" style={{ width: `${v}%` }} />
      </div>
      {label && <span className="meter-label">{label}</span>}
    </div>
  );
}

export function StatTile({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="tile">
      <div className="tile-label">{label}</div>
      <div className="tile-value">{value}</div>
      {hint && <div className="tile-hint">{hint}</div>}
    </div>
  );
}

export function ErrorBanner({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="banner banner-error" role="alert"><span aria-hidden>✕</span> {error}</div>;
}

export function Confidence({ value }: { value: number | undefined }) {
  if (value === undefined) return null;
  const pct = Math.round(value * 100);
  const low = value < 0.7;
  return (
    <span className={`conf ${low ? "conf-low" : ""}`} title="extraction confidence">
      {low && <span aria-hidden>! </span>}
      {pct}%
    </span>
  );
}
