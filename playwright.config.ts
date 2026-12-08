import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "@playwright/test";

// The tests run on their own ports, a fresh database and the scripted stub
// model, so they never touch the dev database or call a real model.
const BACKEND = "http://127.0.0.1:8100";
const DASHBOARD = "http://localhost:5273";

export default defineConfig({
  testDir: "e2e",
  outputDir: "e2e/test-results",
  reporter: "list",
  workers: 1,
  use: { baseURL: DASHBOARD },
  webServer: [
    {
      command:
        "uv run -m backend.seed && uv run -m uvicorn backend.main:app --port 8100",
      url: `${BACKEND}/api/health`,
      reuseExistingServer: false,
      env: {
        DATABASE_URL: "",
        UNDERCOVER_DB: join(tmpdir(), "undercover-e2e.db"),
        UNDERCOVER_STUB: "1",
        UNDERCOVER_API: BACKEND,
      },
    },
    {
      command: "npx vite dashboard --port 5273 --strictPort",
      url: DASHBOARD,
      reuseExistingServer: false,
      env: { UNDERCOVER_API: BACKEND },
    },
  ],
});
