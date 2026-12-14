import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  /* config options here */
  cacheComponents: true,
  // The dev-only "N" badge covered the open-cases card; errors still show when they happen.
  devIndicators: false,
  partialPrefetching: true,
  experimental: {
    // Ask Klinto can take several model rounds; the default 30 s proxy wait cut answers off.
    proxyTimeout: 120_000,
  },
  // The FastAPI backend (uv run uvicorn api.app:app --port 8000). The live WebSocket connects to it directly.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${process.env.API_URL ?? "http://localhost:8000"}/api/:path*` }];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
