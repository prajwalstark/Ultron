import { defineConfig, devices } from "@playwright/test";
import { APP, LOG, MODEL } from "./e2e/places";

const state = "test-results/state.json";

/** The built interface on the real server, with a fresh database and a scripted model. */
export default defineConfig({
  testDir: "e2e",
  outputDir: "test-results/run",
  fullyParallel: true,
  forbidOnly: Boolean(process.env["CI"]),
  retries: 0,
  workers: 4,
  timeout: 30_000,
  expect: { timeout: 8_000 },
  reporter: process.env["CI"] ? [["github"], ["list"]] : [["list"]],
  use: {
    baseURL: APP,
    trace: "retain-on-failure",
    actionTimeout: 6_000,
    // The full motion is for people. Tests check the same pages without waiting for it.
    contextOptions: { reducedMotion: "reduce" },
  },
  webServer: [
    {
      command: "node e2e/model.mjs",
      url: `${MODEL}/api/version`,
      env: { PORT: new URL(MODEL).port },
    },
    {
      command: "node e2e/server.mjs",
      url: `${APP}/api/health`,
      env: { APP, MODEL, LOG },
      timeout: 60_000,
      gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 },
    },
  ],
  projects: [
    { name: "setup", testMatch: "setup.spec.ts", teardown: "log" },
    { name: "log", testMatch: "log.spec.ts" },
    {
      name: "desktop",
      testMatch: ["journeys.spec.ts", "pages.spec.ts"],
      dependencies: ["setup"],
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1280, height: 800 },
        storageState: state,
      },
    },
    {
      name: "phone",
      testMatch: ["phone.spec.ts", "pages.spec.ts"],
      dependencies: ["setup"],
      use: { ...devices["Pixel 7"], viewport: { width: 375, height: 740 }, storageState: state },
    },
  ],
});
