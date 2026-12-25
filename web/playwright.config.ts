import { defineConfig, devices } from "@playwright/test";

// Runs against a server that is already up: the local one, or the live site with SITE=https://...
export default defineConfig({
  testDir: "e2e",
  timeout: 90_000,
  expect: { timeout: 30_000 }, // a free model can take its time
  reporter: "list",
  use: {
    baseURL: process.env.SITE ?? "http://localhost:8000",
    launchOptions: { executablePath: process.env.CHROME },
    trace: "retain-on-failure",
  },
  projects: [{ name: "chrome", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 860 } } }],
});
