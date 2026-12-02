/**
 * auth store 与 http 客户端单元测试（Vitest + jsdom）。
 *
 * 覆盖 Task 13 Step 1 的失败测试要求：
 * - 登录成功保存 access token 到内存，不写 localStorage；
 * - 401 → 只 refresh 一次并重试一次；refresh 失败清空并跳登录；
 * - 会话列表排序、当前会话 URL /c/:id、新建会话；
 * - 恢复会话先 refresh 再 /auth/me。
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

import type { ApiEnvelope } from "api-types";

/** jsdom 无 EventSource，链路里 sse.ts 需要它存在。 */
class MockEventSource {}

function envelope<T>(code: number, data: T, message = ""): ApiEnvelope<T> {
  return { code, message, data, request_id: "req_test" };
}

interface MockCall {
  path: string;
  init?: RequestInit;
}

/** 构造带自定义响应序列的 fetch mock；每次 fetch 从队列按序取响应。 */
function mockFetchSequence(bodies: Array<{ status: number; body: unknown }>) {
  const calls: MockCall[] = [];
  const queue = bodies.map(
    (item) =>
      new Response(JSON.stringify(item.body), {
        status: item.status,
        headers: { "Content-Type": "application/json" },
      }),
  );
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ path: String(input), init });
    const next = queue.shift();
    if (!next) {
      throw new Error("mockFetchSequence: 响应队列已空");
    }
    return next;
  });
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("EventSource", MockEventSource);
  return { fetchMock, calls };
}

const LOGIN_BODY = envelope(200, {
  access_token: "old_token",
  expires_in: 900,
  refresh_expires_at: "2026-12-09T00:00:00Z",
  user: { user_no: "U10001", username: "demo1", display_name: "演示用户一" },
});

beforeEach(() => {
  setActivePinia(createPinia());
  localStorage.clear();
  vi.unstubAllGlobals();
});

describe("auth store 登录", () => {
  it("登录成功保存 access token 到内存，不写 localStorage", async () => {
    const { useAuthStore } = await import("@/stores/auth.store");
    const { fetchMock } = mockFetchSequence([
      { status: 200, body: LOGIN_BODY },
    ]);
    const auth = useAuthStore();

    await auth.login("demo1", "demo1234");

    expect(auth.accessToken).toBe("old_token");
    expect(auth.currentUser?.username).toBe("demo1");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const init = fetchMock.mock.calls[0]![1] as RequestInit;
    expect(init.method).toBe("POST");
    expect(String(init.body)).toContain("demo1");
    // token 不落任何持久化存储
    expect(localStorage.length).toBe(0);
  });
});

describe("http 401 刷新与重试", () => {
  it("401 → 只 refresh 一次并重试一次", async () => {
    const { useAuthStore } = await import("@/stores/auth.store");
    const { get } = await import("@/api/http");
    const { fetchMock, calls } = mockFetchSequence([
      { status: 200, body: LOGIN_BODY },
      // 第一次业务请求 401
      { status: 401, body: envelope(401, null, "未认证") },
      // refresh 成功，返回新 token
      {
        status: 200,
        body: envelope(200, {
          access_token: "new_token",
          expires_in: 900,
          refresh_expires_at: "2026-12-09T00:00:00Z",
        }),
      },
      // 重试成功
      {
        status: 200,
        body: envelope(200, { items: [], page: 1, page_size: 20, total: 0 }),
      },
    ]);

    const auth = useAuthStore();
    await auth.login("demo1", "demo1234");
    expect(auth.accessToken).toBe("old_token");

    const data = await get<{ items: string[] }>("/api/v1/conversations?page=1");

    expect(data.items).toEqual([]);
    expect(auth.accessToken).toBe("new_token");
    // login → 业务请求 → refresh → 业务重试：恰好 4 次，refresh 只发生一次
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(calls.map((call) => call.path)).toEqual([
      "/api/v1/auth/login",
      "/api/v1/conversations?page=1",
      "/api/v1/auth/refresh",
      "/api/v1/conversations?page=1",
    ]);
    // 重试请求携带新 token
    const retryHeaders = new Headers(calls[3]!.init?.headers);
    expect(retryHeaders.get("Authorization")).toBe("Bearer new_token");
  });

  it("refresh 失败清空凭据并触发跳登录回调", async () => {
    const { useAuthStore } = await import("@/stores/auth.store");
    const { get, registerAuthBridge } = await import("@/api/http");
    const { calls } = mockFetchSequence([
      { status: 200, body: LOGIN_BODY },
      { status: 401, body: envelope(401, null, "未认证") },
      { status: 401, body: envelope(401, null, "refresh token 无效或已过期") },
    ]);

    let redirectedToLogin = false;
    const auth = useAuthStore();
    await auth.login("demo1", "demo1234");
    // 覆盖 auth store 注册的桥接，捕获「跳登录」动作
    registerAuthBridge({
      getAccessToken: () => auth.accessToken,
      setAccessToken: (token) => {
        auth.accessToken = token;
      },
      onAuthFailure: () => {
        redirectedToLogin = true;
        auth.accessToken = null;
        auth.currentUser = null;
      },
    });

    await expect(get("/api/v1/conversations")).rejects.toMatchObject({ code: 401 });

    expect(auth.accessToken).toBeNull();
    expect(auth.currentUser).toBeNull();
    expect(redirectedToLogin).toBe(true);
    // login + 业务请求 + refresh = 3 次；refresh 失败后不再重试业务请求
    expect(calls.length).toBe(3);
    expect(calls[2]!.path).toBe("/api/v1/auth/refresh");
  });
});

describe("conversation store", () => {
  const conversation = (
    id: number,
    title: string,
    lastMessageAt: string,
    unfinished = 0,
  ) => ({
    conversation_id: id,
    title,
    last_message_at: lastMessageAt,
    created_at: "2026-11-30T09:00:00Z",
    updated_at: lastMessageAt,
    pending_clarification: null,
    clarification_options: null,
    active_task_id: null,
    unfinished_task_count: unfinished,
  });

  it("会话列表按最近消息时间倒序", async () => {
    const { useAuthStore } = await import("@/stores/auth.store");
    const { useConversationStore } = await import("@/stores/conversation.store");
    mockFetchSequence([
      { status: 200, body: LOGIN_BODY },
      {
        status: 200,
        body: envelope(200, {
          items: [
            conversation(1, "旧会话", "2026-11-30T10:00:00Z"),
            conversation(2, "新会话", "2026-11-30T12:00:00Z", 1),
          ],
          page: 1,
          page_size: 20,
          total: 2,
        }),
      },
    ]);

    const auth = useAuthStore();
    await auth.login("demo1", "demo1234");

    const store = useConversationStore();
    await store.loadConversations();

    expect(store.list.map((item) => item.conversation_id)).toEqual([2, 1]);
    expect(store.list[0]!.unfinished_task_count).toBe(1);
  });

  it("新建会话置为当前会话并清空消息", async () => {
    const { useAuthStore } = await import("@/stores/auth.store");
    const { useConversationStore } = await import("@/stores/conversation.store");
    mockFetchSequence([
      { status: 200, body: LOGIN_BODY },
      {
        status: 200,
        body: envelope(200, {
          conversation: conversation(42, "新会话", "2026-11-30T12:00:00Z"),
          messages: [],
          has_more_messages: false,
          oldest_seq_no: null,
          tasks: [],
        }),
      },
    ]);

    const auth = useAuthStore();
    await auth.login("demo1", "demo1234");

    const store = useConversationStore();
    const conversationId = await store.createConversation();

    expect(conversationId).toBe(42);
    expect(store.currentId).toBe(42);
    expect(store.messages).toEqual([]);
    expect(store.tasks).toEqual([]);
  });

  it("当前会话 URL 为 /c/:id", async () => {
    const { router } = await import("@/router");
    const resolved = router.resolve("/c/42");
    expect(resolved.name).toBe("chat");
    expect(resolved.params.id).toBe("42");
    expect(router.resolve("/login").name).toBe("login");
  });
});

describe("会话恢复顺序", () => {
  const REFRESH_OK = envelope(200, {
    access_token: "restored_token",
    expires_in: 900,
    refresh_expires_at: "2026-12-09T00:00:00Z",
  });
  const ME_OK = envelope(200, {
    user: { user_no: "U10001", username: "demo1", display_name: "演示用户一" },
  });

  it("刷新页面先 refresh 再 /auth/me", async () => {
    const { useAuthStore } = await import("@/stores/auth.store");
    const { fetchMock, calls } = mockFetchSequence([
      { status: 200, body: REFRESH_OK },
      { status: 200, body: ME_OK },
    ]);

    const auth = useAuthStore();
    const restored = await auth.restoreSession();

    expect(restored).toBe(true);
    expect(auth.accessToken).toBe("restored_token");
    expect(auth.currentUser?.username).toBe("demo1");
    expect(calls.map((call) => call.path)).toEqual([
      "/api/v1/auth/refresh",
      "/api/v1/auth/me",
    ]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("restoreSession 单飞：并发调用只触发一次 refresh + me", async () => {
    const { useAuthStore } = await import("@/stores/auth.store");
    const { fetchMock } = mockFetchSequence([
      { status: 200, body: REFRESH_OK },
      { status: 200, body: ME_OK },
    ]);

    const auth = useAuthStore();
    const [first, second] = await Promise.all([
      auth.restoreSession(),
      auth.restoreSession(),
    ]);

    expect(first).toBe(true);
    expect(second).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
