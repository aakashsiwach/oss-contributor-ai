import type { NextConfig } from "next";

const apiProxyTarget = process.env.API_PROXY_TARGET?.trim().replace(/\/+$/, "");

const nextConfig: NextConfig = {
  async rewrites() {
    if (!apiProxyTarget) {
      return [];
    }
    return [
      {
        source: "/api/:path*",
        destination: `${apiProxyTarget}/api/:path*`,
      },
      {
        // OAuth discovery must stay on the same public origin as the MCP endpoint.
        source: "/.well-known/:path*",
        destination: `${apiProxyTarget}/.well-known/:path*`,
      },
      {
        source: "/oauth/:path*",
        destination: `${apiProxyTarget}/oauth/:path*`,
      },
      {
        // Streamable HTTP MCP endpoint for remote IDE/desktop clients.
        source: "/mcp",
        destination: `${apiProxyTarget}/mcp/`,
      },
      {
        source: "/mcp/:path*",
        destination: `${apiProxyTarget}/mcp/:path*`,
      },
      {
        // The readiness client calls /ready (outside the /api namespace).
        source: "/ready",
        destination: `${apiProxyTarget}/ready`,
      },
    ];
  },
};

export default nextConfig;
