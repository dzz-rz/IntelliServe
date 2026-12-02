/** 会话 store 测试：发送返回结果、恢复返回结果、历史回溯与消息定位。 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

import type {
  ApiEnvelope,
  CommandResult,
  ConversationSnapshot,
  ConversationSummary,
  MessageView,
} from "api-types";

import { useConversationStore } from "@/stores/conversation.store";

function envelope<T>(data: T): ApiEnvelope<T> {
  return { code: 200, message: "成功", data, request_id: "req_test" };
}

function response(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function summary(id: number): ConversationSummary {
  return {
    conversation_id: id,
    title: "测试会话",
    last_message_at: "2026-12-02T10:00:00Z",
    created_at: "2026-12-02T09:00:00Z",
    updated_at: "2026-12-02T10:00:00Z",
    pending_clarification: null,
    clarification_options: null,
    active_task_id: null,
    unfinished_task_count: 0,
  };
}

function message(
  id: number,
  seqNo: number,
  sender: "user" | "assistant" = "assistant",
): MessageView {
  return {
    message_id: id,
    conversation_id: 7,
    seq_no: seqNo,
    sender_type: sender,
    message_type: "text",
    card_type: null,
    content_text: "消息",
    content: null,
    task_id: null,
    created_at: "2026-12-02T10:00:00Z",
    updated_at: "2026-12-02T10:00:00Z",
  };
}

function snapshot(
  messages: MessageView[] = [],
  overrides: Partial<ConversationSnapshot> = {},
): ConversationSnapshot {
  return {
    conversation: summary(7),
    messages,
    has_more_messages: false,
    oldest_seq_no: messages.length > 0 ? messages[0]!.seq_no : null,
    tasks: [],
    ...overrides,
  };
}

function commandResult(
  overrides: Partial<CommandResult> = {},
): CommandResult {
  return {
    conversation: summary(7),
    created_messages: [],
    updated_messages: [],
    tasks: [],
    active_task_id: null,
    focus_message_id: null,
    waybill: null,
    ...overrides,
  };
}

function stubFetch(
  responses: Array<Response | (() => Response)>,
): Array<{ url: string; init?: RequestInit }> {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const queue = [...responses];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      calls.push({ url, init });
      const next = queue.shift();
      if (!next) {
        return Promise.reject(new Error("mock fetch: 响应队列已空"));
      }
      return Promise.resolve(typeof next === "function" ? next() : next);
    }),
  );
  return calls;
}

beforeEach(() => {
  vi.unstubAllGlobals();
  setActivePinia(createPinia());
});

describe("conversation store 恢复与定位", () => {
  it("sendText 返回 CommandResult", async () => {
    const result = commandResult({ focus_message_id: 99 });
    stubFetch([
      response(envelope(snapshot())),
      response(envelope(result)),
    ]);
    const store = useConversationStore();
    await store.openConversation(7);

    const returned = await store.sendText("你好");

    expect(returned.focus_message_id).toBe(99);
  });

  it("resume 传 task_id 并返回 CommandResult", async () => {
    const result = commandResult({ focus_message_id: 100 });
    const calls = stubFetch([
      response(envelope(snapshot())),
      response(envelope(result)),
    ]);
    const store = useConversationStore();
    await store.openConversation(7);

    const returned = await store.resume(7);

    expect(returned.focus_message_id).toBe(100);
    expect(calls[1]?.url).toBe("/api/v1/conversations/7/resume");
    expect(JSON.parse(String(calls[1]?.init?.body))).toEqual({ task_id: 7 });
  });

  it("ensureMessageLoaded 在当前消息中直接返回 true", async () => {
    const calls = stubFetch([response(envelope(snapshot([message(100, 1)])))]);
    const store = useConversationStore();
    await store.openConversation(7);

    const found = await store.ensureMessageLoaded(100);

    expect(found).toBe(true);
    expect(calls).toHaveLength(1);
  });

  it("ensureMessageLoaded 未命中时用 message_limit=100 重拉快照", async () => {
    const calls = stubFetch([
      response(envelope(snapshot([], { has_more_messages: true, oldest_seq_no: 50 }))),
      response(
        envelope(
          snapshot([message(500, 60)], {
            has_more_messages: true,
            oldest_seq_no: 60,
          }),
        ),
      ),
    ]);
    const store = useConversationStore();
    await store.openConversation(7);

    const found = await store.ensureMessageLoaded(500);

    expect(found).toBe(true);
    expect(calls[1]?.url).toBe(
      "/api/v1/conversations/7?message_limit=100",
    );
    expect(store.messages.some((item) => item.message_id === 500)).toBe(true);
  });

  it("ensureMessageLoaded 仍找不到时向前翻历史", async () => {
    const calls = stubFetch([
      response(envelope(snapshot([], { has_more_messages: true, oldest_seq_no: 50 }))),
      response(envelope(snapshot([], { has_more_messages: true, oldest_seq_no: 50 }))),
      response(
        envelope({
          items: [message(200, 20)],
          has_more: false,
          next_before_seq: null,
        }),
      ),
    ]);
    const store = useConversationStore();
    await store.openConversation(7);

    const found = await store.ensureMessageLoaded(200);

    expect(found).toBe(true);
    expect(calls[2]?.url).toBe(
      "/api/v1/conversations/7/messages?before_seq=50&limit=100",
    );
  });

  it("ensureMessageLoaded 没有更多历史时返回 false", async () => {
    stubFetch([
      response(envelope(snapshot())),
      response(envelope(snapshot())),
    ]);
    const store = useConversationStore();
    await store.openConversation(7);

    expect(await store.ensureMessageLoaded(999)).toBe(false);
  });

  it("reset 清空当前会话、消息与任务，防止退出登录后残留", async () => {
    stubFetch([
      response(envelope(snapshot([message(300, 30)]))),
    ]);
    const store = useConversationStore();
    await store.openConversation(7);

    store.reset();

    expect(store.currentId).toBeNull();
    expect(store.list).toEqual([]);
    expect(store.messages).toEqual([]);
    expect(store.tasks).toEqual([]);
    expect(store.hasMoreMessages).toBe(false);
    expect(store.oldestSeqNo).toBeNull();
  });

  it("loadOlderMessages 合并历史并更新游标", async () => {
    stubFetch([
      response(
        envelope(
          snapshot([message(300, 30)], {
            has_more_messages: true,
            oldest_seq_no: 30,
          }),
        ),
      ),
      response(
        envelope({
          items: [message(200, 20)],
          has_more: false,
          next_before_seq: null,
        }),
      ),
    ]);
    const store = useConversationStore();
    await store.openConversation(7);

    const loaded = await store.loadOlderMessages();

    expect(loaded).toBe(true);
    expect(store.messages.map((item) => item.message_id)).toEqual([200, 300]);
    expect(store.hasMoreMessages).toBe(false);
  });
});
