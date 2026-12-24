"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

type Health = {
  status: string;
  database: boolean;
  llm_chain: { provider: string; model: string; available: boolean; last_error?: string | null }[];
  ollama_reachable: boolean;
  cloud_llm_configured: boolean;
};

const LINKS = [
  { href: "/", label: "Documents" },
  { href: "/review", label: "Review queue" },
  { href: "/search", label: "Search" },
  { href: "/crosscheck", label: "Cross-check" },
];

export function Nav() {
  const path = usePathname();
  const [health, setHealth] = useState<Health | null>(null);
  const [down, setDown] = useState(false);

  useEffect(() => {
    const load = () => api<Health>("health").then((h) => { setHealth(h); setDown(false); }).catch(() => setDown(true));
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, []);

  const active = health?.llm_chain.find((p) => p.available && (p.provider !== "ollama" || health.ollama_reachable));
  return (
    <header className="topbar">
      <div className="container topbar-inner">
        <Link href="/" className="brand">DocInt<span>Document intelligence</span></Link>
        <nav>
          {LINKS.map((l) => (
            <Link key={l.href} href={l.href} className={(l.href === "/" ? path === "/" || path.startsWith("/documents") : path.startsWith(l.href)) ? "active" : ""}>
              {l.label}
            </Link>
          ))}
        </nav>
        <div className="health" title={health ? health.llm_chain.map((p) => `${p.provider} (${p.model}): ${p.available ? "available" : "circuit open"}`).join("\n") : ""}>
          {down ? (
            <span className="badge tone-critical"><span className="badge-icon">✕</span>API offline</span>
          ) : health ? (
            <>
              <span className={`badge ${health.database ? "tone-good" : "tone-critical"}`}><span className="badge-icon">{health.database ? "✓" : "✕"}</span>DB</span>
              <span className="badge tone-neutral"><span className="badge-icon">⚙</span>AI: {active ? `${active.provider} · ${active.model}` : "rules only"}</span>
            </>
          ) : null}
        </div>
      </div>
    </header>
  );
}
