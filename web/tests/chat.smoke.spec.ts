/**
 * 登录与会话侧栏冒烟测试（Playwright）。
 *
 * 前置条件：
 * - postgres + redis 已启动（docker compose up -d postgres redis）；
 * - 已执行 alembic upgrade head 与 scripts/seed.py（demo1/demo2 + 10 笔订单）；
 * - API（8000）与前端 dev server（5173）由 playwright.config.ts webServer 自动拉起。
 */
import { expect, test, type Page } from "@playwright/test";

const DEMO1 = { username: "demo1", password: "demo1234" };
const DEMO2 = { username: "demo2", password: "demo1234" };

async function login(page: Page, username: string, password: string): Promise<void> {
  await page.goto("/login");
  await page.getByTestId("login-username").fill(username);
  await page.getByTestId("login-password").fill(password);
  await page.getByTestId("login-submit").click();
  await expect(page.getByTestId("conversation-sidebar")).toBeVisible();
}

test("demo1 登录后进入对话页并显示欢迎语", async ({ page }) => {
  await login(page, DEMO1.username, DEMO1.password);

  // 登录成功跳转到 / 或 /c/:id
  await expect(page.getByTestId("chat-log")).toBeVisible();
  // 无会话时自动新建并显示欢迎语（首屏只有欢迎语，无快捷按钮/订单列表）
  await expect(page.getByTestId("welcome-message")).toContainText("售后助手");
  await expect(page).toHaveURL(/\/c\/\d+/);
});

test("新建会话与切换会话", async ({ page }) => {
  await login(page, DEMO1.username, DEMO1.password);
  await expect(page).toHaveURL(/\/c\/\d+/);

  const firstUrl = page.url();
  await page.getByTestId("new-conversation").click();
  // 新建会话会跳转到新的 /c/:id
  await expect(page).not.toHaveURL(firstUrl);
  await expect(page).toHaveURL(/\/c\/\d+/);
  await expect(page.getByTestId("welcome-message")).toBeVisible();

  // 点击进入时的会话，确认能切回原会话（不依赖列表里其他历史会话的数量）
  const firstConversationId = firstUrl.match(/\/c\/(\d+)/)?.[1];
  expect(firstConversationId).toBeDefined();
  await page.getByTestId(`conversation-item-${firstConversationId}`).click();
  await expect(page).toHaveURL(firstUrl.replace(/\/$/, ""));
});

test("刷新页面恢复当前会话（refresh → /auth/me → 会话快照）", async ({ page }) => {
  await login(page, DEMO1.username, DEMO1.password);
  await expect(page).toHaveURL(/\/c\/\d+/);
  const urlBeforeReload = page.url();

  const meCalls: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/auth/me")) {
      meCalls.push(request.url());
    }
  });

  await page.reload();

  // 刷新后仍在当前会话
  await expect(page).toHaveURL(urlBeforeReload);
  await expect(page.getByTestId("welcome-message")).toBeVisible();
  expect(meCalls.length).toBeGreaterThan(0);
  // access token 只存内存：localStorage 不应包含任何 token
  const stored = await page.evaluate(() => JSON.stringify(window.localStorage));
  expect(stored).not.toContain("token");
});

test("右栏我的订单可点选并发送查询", async ({ page }) => {
  await login(page, DEMO1.username, DEMO1.password);

  await expect(page.getByTestId("conversation-sidebar")).toBeVisible();
  await expect(page.getByTestId("orders-panel")).toBeVisible();
  await expect(page.getByTestId("order-row-1005")).toBeVisible();

  await page.getByTestId("order-row-1005").click();
  await expect(page.getByTestId("chat-log")).toContainText("查一下订单 1005");
  await expect(page.getByTestId("order-card")).toBeVisible();
});

test("demo2 看不到 demo1 的会话", async ({ browser }) => {
  const page1 = await browser.newPage();
  await login(page1, DEMO1.username, DEMO1.password);
  await expect(page1).toHaveURL(/\/c\/\d+/);
  const demo1ConversationId = page1.url().match(/\/c\/(\d+)/)?.[1];
  expect(demo1ConversationId).toBeDefined();
  await page1.close();

  const page2 = await browser.newPage();
  await login(page2, DEMO2.username, DEMO2.password);
  await expect(page2).toHaveURL(/\/c\/\d+/);
  const demo2ConversationId = page2.url().match(/\/c\/(\d+)/)?.[1];
  // 两个用户各自新建了会话，ID 必然不同
  expect(demo2ConversationId).not.toBe(demo1ConversationId);

  // demo2 直接访问 demo1 的会话 URL：快照 404 → 回到自己的会话
  await page2.goto(`/c/${demo1ConversationId}`);
  await expect(page2).toHaveURL(new RegExp(`/c/${demo2ConversationId}`));
  await expect(page2.getByTestId("welcome-message")).toBeVisible();
  await page2.close();
});
