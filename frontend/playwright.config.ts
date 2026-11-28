import { defineConfig } from "@playwright/test";
import { randomUUID } from "node:crypto";

const directory = `/tmp/agent360-e2e-${randomUUID()}`;

export default defineConfig({
  testDir: "./tests",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45_000,
  use: {
    baseURL: "http://localhost:15173",
    channel: "chrome",
    trace: "retain-on-failure",
    reducedMotion: "reduce",
  },
  webServer: [
    {
      command:
        "../.venv/bin/python -m uvicorn app.main:app --app-dir ../backend --host 127.0.0.1 --port 18000",
      url: "http://127.0.0.1:18000/api/v1/health",
      env: {
        DATABASE_URL: `sqlite:///${directory}/app.db`,
        CHECKPOINT_PATH: `${directory}/checkpoints.db`,
        CHECKPOINT_DATABASE_URL: "",
        DOCUMENT_ROOT: `${directory}/documents`,
        VECTOR_DB_PATH: `${directory}/chroma`,
        FRONTEND_ORIGIN: "http://localhost:15173",
        LLM_ENABLED: "false",
        GROQ_API_KEY: "",
        GEMINI_API_KEY: "",
      },
      reuseExistingServer: false,
    },
    {
      command: "npm run dev -- --port 15173 --strictPort",
      url: "http://localhost:15173",
      env: { API_PROXY_TARGET: "http://127.0.0.1:18000" },
      reuseExistingServer: false,
    },
  ],
});
