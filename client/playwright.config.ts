import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  use: {
    viewport: { width: 1360, height: 860 },
    trace: "retain-on-failure",
    video: "retain-on-failure",
  },
});
