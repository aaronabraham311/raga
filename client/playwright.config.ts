import { defineConfig } from "@playwright/test";
const baseURL = "http://127.0.0.1:8135";
export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  use: {
    baseURL,
    viewport: { width: 1360, height: 860 },
    trace: "retain-on-failure",
    video: "retain-on-failure",
  },
  webServer: {
    command: "cd .. && uv run --locked python -m scripts.studio_browser",
    url: baseURL + "/api/v1/capabilities",
    reuseExistingServer: false,
    gracefulShutdown: { signal: "SIGTERM", timeout: 5000 },
  },
});
