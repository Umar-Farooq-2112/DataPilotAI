import type { NextConfig } from "next";

// SPEC-003 R5: the browser only ever talks to the web origin; this rewrite forwards /api/* to the
// api service so cookies stay first-party and the api sets no CORS headers at all.
const API_INTERNAL_URL = process.env.API_INTERNAL_URL ?? "http://api:8000";

const nextConfig: NextConfig = {
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${API_INTERNAL_URL}/:path*` },
    ];
  },
};

export default nextConfig;
