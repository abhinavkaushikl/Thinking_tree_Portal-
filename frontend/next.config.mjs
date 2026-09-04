/** @type {import('next').NextConfig} */
const API_ORIGIN = process.env.THINK_TREE_API ?? "http://127.0.0.1:8000";

const nextConfig = {
  reactStrictMode: true,
  // The FastAPI service stays exactly as it is; everything under /api/v1
  // is proxied to it, so the browser only ever talks to one origin and
  // there is no CORS story to maintain.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_ORIGIN}/api/:path*` }];
  },
};

export default nextConfig;
