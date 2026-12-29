import { defineConfig, devices } from "@playwright/test";

const API_PORT = Number(process.env.E2E_API_PORT ?? 8001);
const FRONTEND_PORT = Number(process.env.E2E_FRONTEND_PORT ?? 4173);
const API_BASE_URL = `http://127.0.0.1:${API_PORT}`;
const FRONTEND_BASE_URL = `http://127.0.0.1:${FRONTEND_PORT}`;

const E2E_AUTH_KEYS = JSON.stringify([
  {
    key_id: "e2e-acme-1",
    key: "era_e2e_acme_key",
    tenant_id: "acme",
    role: "user",
  },
]);

export default defineConfig({
  testDir: "./e2e",
  timeout: 45_000,
  expect: {
    timeout: 15_000,
  },
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: FRONTEND_BASE_URL,
    trace: "on-first-retry",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: [
    {
      command: `uv run python -m uvicorn enterprise_research_agent.api.app:app --host 127.0.0.1 --port ${API_PORT}`,
      cwd: "..",
      url: `${API_BASE_URL}/health`,
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        ...process.env,
        LLM_PROVIDER: "mock",
        WEB_SEARCH_PROVIDER: "stub",
        RETRIEVER_BACKEND: "memory",
        API_AUTH_KEYS: E2E_AUTH_KEYS,
        CORS_ALLOWED_ORIGINS: JSON.stringify([
          FRONTEND_BASE_URL,
          `http://localhost:${FRONTEND_PORT}`,
        ]),
        RUN_STORE_SQLITE_PATH: "",
      },
    },
    {
      command: `npm run dev -- --host 127.0.0.1 --port ${FRONTEND_PORT} --strictPort`,
      url: FRONTEND_BASE_URL,
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        ...process.env,
        VITE_API_BASE_URL: API_BASE_URL,
      },
    },
  ],
});
