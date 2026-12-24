import { defineConfig } from "@playwright/test";

const port = process.env.BAGENTGRAPH_VIEWER_PORT ?? "4174";
const baseURL = `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: "./viewer-tests",
  outputDir: "./test-results/viewer",
  use: { baseURL, browserName: "chromium", viewport: { width: 1440, height: 900 } },
  webServer: {
    command: `npm run dev -- --port ${port} --strictPort`,
    url: `${baseURL}/viewer.html`,
    timeout: 30000,
  },
});
