import { defineConfig } from "vite";

export default defineConfig({
  server: {
    proxy: { "/api": "http://127.0.0.1:" + (process.env.DEMO_API_PORT ?? "8765") },
  },
});
