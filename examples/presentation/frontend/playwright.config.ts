import { defineConfig } from "@playwright/test";
import { resolve } from "node:path";

const root = resolve(import.meta.dirname, "../../..");
const python = process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python";

export default defineConfig({
  testDir: "./tests",
  use: { baseURL: "http://127.0.0.1:4173", browserName: "chromium" },
  webServer: [
    {
      command: '"' + resolve(root, python) + '" -m uvicorn examples.presentation.app:app --host 127.0.0.1 --port 8765',
      cwd: root,
      env: { BUSINESS_GRAPH_CHAT_PROVIDER: "demo", BUSINESS_GRAPH_INSPECTOR: "1" },
      url: "http://127.0.0.1:8765/openapi.json",
      timeout: 30000,
    },
    {
      command: "npm run dev -- --port 4173 --strictPort",
      url: "http://127.0.0.1:4173",
      timeout: 30000,
    },
  ],
});
