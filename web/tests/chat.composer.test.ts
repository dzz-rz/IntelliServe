/**
 * 发送消息的乐观渲染测试（Vitest + jsdom）。
 *
 * 覆盖本次修复：
 * - 点击发送后，不等服务端响应就立即把用户消息展示在消息列表；
 * - 响应成功后移除乐观消息，改用服务端返回的真实消息；
 * - 响应失败时移除乐观消息并向上抛出错误。
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

import type { ApiEnvelope, CommandResult, ConversationSummary } from "api-types";

/** 构造统一响应封装。 */
function envelope<T>(code: number, data: T, message = ""): ApiEnvelope<T> {
  return { code, message, data, request_id: "req_test" };
}

/** 构造会话摘要，供 CommandResult 使用。 */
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

/** 构造「用户消息已落库」的成功响应。 */
function commandResult(conversationId: number, text: string): CommandResult {
  return {
    conversation: summary(conversationId),
    created_messages: [
      {
        message_id: 1001,
        conversation_id: conversationId,
        seq_no: 1,
        sender_type: "user",
        message_type: "text",
        card_type: null,
        content_text: text,
        content: null,
        task_id: null,
        created_at: "2026-12-02T10:00:00Z",
        updated_at: "2026-12-02T10:00:00Z",
      },
    ],
    updated_messages: [],
    tasks: [],
    active_task_id: null,
    focus_message_id: null,
    waybill: null,
  };
}

/** 构造一个由测试手动决定何时结束的 fetch 响应。 */
function deferredResponse() {
  let resolveFn: ((response: Response) => void) | undefined;
  const promise = new Promise<Response>((resolve) => {
    resolveFn = resolve;
  });
  vi.stubGlobal("fetch", vi.fn(() => promise));
  return {
    resolve(body: unknown, status = 200): void {
      resolveFn?.(
        new Response(JSON.stringify(body), {
          status,
          headers: { "Content-Type": "application/json" },
        }),
      );
    },
  };
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.unstubAllGlobals();
});

describe("发送消息的乐观渲染", () => {
  it("响应返回前就展示用户消息，成功后替换为服务端消息", async () => {
    const { useConversationStore } = await import("@/stores/conversation.store");
    const store = useConversationStore();
    store.currentId = 7;
    const deferred = deferredResponse();

    const sending = store.sendText("我要退蓝色卫衣");

    // 关键断言：还没等 fetch 返回，消息已经展示出来
    expect(store.messages).toHaveLength(1);
    expect(store.messages[0]).toMatchObject({
      sender_type: "user",
      content_text: "我要退蓝色卫衣",
    });
    // 乐观消息使用负数 message_id 占位，不能与服务端主键冲突
    expect(store.messages[0]!.message_id).toBeLessThan(0);

    deferred.resolve(envelope(200, commandResult(7, "我要退蓝色卫衣")));
    await sending;

    // 响应后只剩服务端的真实消息
    expect(store.messages).toHaveLength(1);
    expect(store.messages[0]!.message_id).toBe(1001);
    expect(store.messages[0]!.content_text).toBe("我要退蓝色卫衣");
  });

  it("响应失败时移除乐观消息并抛出错误", async () => {
    const { useConversationStore } = await import("@/stores/conversation.store");
    const store = useConversationStore();
    store.currentId = 7;
    const deferred = deferredResponse();

    const sending = store.sendText("我要退货");
    expect(store.messages).toHaveLength(1);

    deferred.resolve(envelope(500, null, "服务暂时不可用"), 500);
    await expect(sending).rejects.toThrow("服务暂时不可用");
    expect(store.messages).toHaveLength(0);
  });
});
