import { defineConfig, devices } from "@playwright/test";

/**
 * Playwright 冒烟测试配置。
 *
 * 前置条件（与实施计划 Task 15 一致）：
 * 1. docker compose up -d postgres redis，且已执行 alembic upgrade head + backend/scripts/seed.py；
 * 2. 若 API 未在 8000 端口运行，Playwright 会自动以 `uv run` 拉起。
 */
export default defineConfig({
  testDir: "tests",
  testMatch: "**/*.spec.ts",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:5173",
    trace: "on-first-retry",
  },
  webServer: [
    {
      // 说明：部分 Windows 环境无全局 pnpm，npm run 可直接复用 pnpm 安装的 .bin。
      command: "npm run dev",
      url: "http://localhost:5173",
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
    {
      command:
        "uv run --project ../../ uvicorn app.main:app --port 8000 --app-dir ../../",
      url: "http://localhost:8000/docs",
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
  ],
});
