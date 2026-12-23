import { PHASE_DEVELOPMENT_SERVER } from "next/constants.js";
export default (phase) => ({
  devIndicators: false,
  agentRules: false,
  ...(phase === PHASE_DEVELOPMENT_SERVER
    ? {
        experimental: { agentUpgrade: false, proxyClientMaxBodySize: "304mb" },
        async rewrites() {
          return [
            {
              source: "/api/:path*",
              destination: "http://127.0.0.1:8000/api/:path*",
            },
          ];
        },
      }
    : { output: "export" }),
});
