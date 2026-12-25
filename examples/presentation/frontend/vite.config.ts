import { defineConfig } from "vite";
import { resolve } from "node:path";

const viewerTarget = process.env.BAGENTGRAPH_VIEWER_API_URL;
const viewerToken = process.env.BAGENTGRAPH_VIEWER_TOKEN;
if (viewerTarget) {
  const endpoint = new URL(viewerTarget);
  if (endpoint.protocol !== "http:" || endpoint.hostname !== "127.0.0.1" ||
      endpoint.username || endpoint.password || endpoint.pathname !== "/" || endpoint.search || endpoint.hash) {
    throw new Error("BAGENTGRAPH_VIEWER_API_URL must be a loopback HTTP origin.");
  }
}

export default defineConfig(({ mode }) => ({
  build: {
    ...(mode === "package-viewer" ? {
      outDir: resolve(import.meta.dirname, "../../../src/business_graph/_viewer_assets"),
      emptyOutDir: true,
    } : {}),
    rollupOptions: {
      input: {
        ...(mode === "package-viewer" ? {} : { form: resolve(import.meta.dirname, "index.html") }),
        viewer: resolve(import.meta.dirname, "viewer.html"),
      },
    },
  },
  server: {
    proxy: {
      ...(viewerTarget ? {
        "/api/viewer": {
          target: viewerTarget,
          headers: viewerToken ? { Authorization: `Bearer ${viewerToken}` } : undefined,
        },
      } : {}),
      "/api": "http://127.0.0.1:" + (process.env.DEMO_API_PORT ?? "8765"),
    },
  },
}));
