/** @type {import('next').NextConfig} */
// DOCINT_FRAME_ANCESTORS (build time): origins allowed to show the UI in an iframe, e.g. "https://huggingface.co"
// for the Hugging Face Spaces demo. Unset = the page can't be framed at all.
const frameAncestors = process.env.DOCINT_FRAME_ANCESTORS;

const nextConfig = {
  // DOCINT_STANDALONE=1 (Docker build): self-contained server in .next/standalone, smaller and lighter on memory.
  ...(process.env.DOCINT_STANDALONE ? { output: "standalone" } : {}),
  reactStrictMode: true,
  poweredByHeader: false,
  async headers() {
    const framing = frameAncestors
      ? { key: "Content-Security-Policy", value: `frame-ancestors 'self' ${frameAncestors}` }
      : { key: "X-Frame-Options", value: "DENY" };
    return [{
      source: "/(.*)",
      headers: [
        { key: "X-Content-Type-Options", value: "nosniff" },
        framing,
        { key: "Referrer-Policy", value: "no-referrer" },
      ],
    }];
  },
};
export default nextConfig;
