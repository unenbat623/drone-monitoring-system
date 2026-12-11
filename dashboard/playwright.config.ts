import { defineConfig, devices } from "@playwright/test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
export default defineConfig({
  testDir: "./tests/e2e",
  workers: 1,
  use: {
    ...devices["Desktop Chrome"],
    baseURL: "http://127.0.0.1:8767",
    launchOptions: process.env.CHROME_BIN ? { executablePath: process.env.CHROME_BIN } : {},
  },
  webServer: {
    command: `${process.env.DASHBOARD_PYTHON ?? "python3"} dashboard/tests/serve_dashboard.py`,
    cwd: root,
    url: "http://127.0.0.1:8767/api/v1/health",
    reuseExistingServer: false,
    timeout: 30000,
  },
});
