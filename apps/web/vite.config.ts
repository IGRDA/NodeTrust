import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

import { apiGatewayPrefix, rewriteApiGatewayPath } from "./gateway-rules.mjs";

const apiProxy = {
  target: process.env.NODETRUST_API_ORIGIN ?? "http://127.0.0.1:8000",
  changeOrigin: true,
  rewrite: (path: string) => rewriteApiGatewayPath(new URL(path, "http://localhost")),
};

export default defineConfig({
  plugins: [react()],
  build: { rollupOptions: { output: { manualChunks: { graph: ["cytoscape"] } } } },
  server: { proxy: { [apiGatewayPrefix]: apiProxy } },
  preview: { proxy: { [apiGatewayPrefix]: apiProxy } },
});
