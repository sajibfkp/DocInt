// Server-side proxy: the browser calls /api/proxy/<path>, this adds the API key and forwards
// to the FastAPI backend. The key never reaches the browser.
import { NextRequest } from "next/server";

const API = process.env.DOCINT_API_URL ?? "http://127.0.0.1:8000";
const KEY = process.env.DOCINT_API_KEY ?? "";
const SAFE = /^[A-Za-z0-9\-_/]+$/;

async function forward(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const joined = path.join("/");
  if (!SAFE.test(joined) || joined.includes("..")) {
    return Response.json({ detail: "bad path" }, { status: 400 });
  }
  const url = `${API}/api/${joined}${req.nextUrl.search}`;
  const headers: Record<string, string> = { "X-API-Key": KEY };
  const ct = req.headers.get("content-type");
  if (ct) headers["content-type"] = ct;

  const init: RequestInit & { duplex?: "half" } = { method: req.method, headers, cache: "no-store" };
  if (req.method !== "GET" && req.method !== "HEAD") {
    init.body = req.body;
    init.duplex = "half";
  }
  let res: Response;
  try {
    res = await fetch(url, init);
  } catch {
    return Response.json({ detail: "backend API is not reachable" }, { status: 502 });
  }
  const out = new Headers();
  for (const h of ["content-type", "content-disposition", "content-length"]) {
    const v = res.headers.get(h);
    if (v) out.set(h, v);
  }
  out.set("cache-control", "no-store");
  return new Response(res.body, { status: res.status, headers: out });
}

export const GET = forward;
export const POST = forward;
export const PATCH = forward;
export const DELETE = forward;
export const dynamic = "force-dynamic";
