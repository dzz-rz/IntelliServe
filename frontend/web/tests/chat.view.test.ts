/**
 * 对话页发送流程测试（Vitest + jsdom + @vue/test-utils）。
 *
 * 覆盖本次修复：
 * - 提交后输入框立即清空，用户消息立即上屏；
 * - 等待后端响应期间显示「正在思考中...」占位气泡；
 * - 响应返回后占位气泡消失，展示后端真实消息。
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";

import type {
  ApiEnvelope,
  CommandResult,
  ConversationSnapshot,
  ConversationSummary,
  MessageView,
  OrderListItem,
  TaskView,
} from "api-types";

import { useConversationStore } from "@/stores/conversation.store";

/** 构造统一响应封装。 */
function envelope<T>(code: number, data: T, message = ""): ApiEnvelope<T> {
  return { code, message, data, request_id: "req_test" };
}

/** 构造会话摘要。 */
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

/** 构造一条消息。 */
function message(
  id: number,
  seqNo: number,
  sender: "user" | "assistant",
  text: string,
): MessageView {
  return {
    message_id: id,
    conversation_id: 7,
    seq_no: seqNo,
    sender_type: sender,
    message_type: "text",
    card_type: null,
    content_text: text,
    content: null,
    task_id: null,
    created_at: "2026-12-02T10:00:00Z",
    updated_at: "2026-12-02T10:00:00Z",
  };
}

/** 构造空会话快照。 */
function snapshot(id: number): ConversationSnapshot {
  return {
    conversation: summary(id),
    messages: [],
    has_more_messages: false,
    oldest_seq_no: null,
    tasks: [],
  };
}

/** 构造右栏订单列表项。 */
function orderListItem(orderNo: string): OrderListItem {
  return {
    order_no: orderNo,
    order_status: "in_transit",
    order_status_label: "在途",
    total_paid: "159.00",
    created_at: "2026-11-28T07:00:00Z",
    item_count: 1,
    items: [
      {
        item_no: `${orderNo}-1`,
        name: "双肩包",
        spec: "黑色 / 20L",
        after_sales_status: "none",
        after_sales_status_label: "无",
      },
    ],
  };
}

/** 构造订单右栏的首次加载响应。 */
function ordersResponse(): Response {
  return response(
    envelope(200, {
      items: [orderListItem("1005")],
      page: 1,
      page_size: 20,
      total: 1,
    }),
  );
}

/** 构造售后资格通过后的 CommandResult：用户消息 + 确认退货卡。 */
function confirmReturnResult(text: string): CommandResult {
  return {
    conversation: summary(7),
    created_messages: [
      message(1001, 1, "user", text),
      {
        ...message(1002, 2, "assistant", ""),
        message_type: "card",
        card_type: "confirm_return",
        content_text: null,
        content: {
          task_id: 7,
          task_type: "return",
          order_no: "1001",
          order_status: "signed",
          order_status_label: "已签收",
          item: {
            order_no: "1001",
            item_no: "1001-1",
            name: "蓝色卫衣",
            spec: "L / 蓝色",
            image_url: null,
            unit_price: "199.00",
            paid_amount: "199.00",
            after_sales_status: "in_service",
            after_sales_status_label: "售后中",
          },
          refund_amount: "199.00",
          days_since_signed: 3,
          return_reason_options: [
            { code: "no_reason", label: "7天无理由" },
            { code: "quality_issue", label: "质量问题" },
            { code: "size_mismatch", label: "尺寸不合适" },
            { code: "wrong_item", label: "发错货" },
            { code: "other", label: "其他" },
          ],
          notice: "签收第 3 天，仍在 7 天退货期内；退款按商品实付，运费不退。",
        },
      },
    ],
    updated_messages: [],
    tasks: [],
    active_task_id: null,
    focus_message_id: null,
    waybill: null,
  };
}

/** 把业务数据包装成 fetch 的 Response。 */
function response(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  vi.unstubAllGlobals();
  // jsdom 无 EventSource；显式置空，让对话页跳过 SSE 建连，避免额外请求。
  vi.stubGlobal("EventSource", undefined);
});

describe("对话页发送流程", () => {
  it("发送后立即清空输入并显示思考中，响应后展示后端消息", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);

    let resolveSend: ((result: Response) => void) | undefined;
    const sendResponse = new Promise<Response>((resolve) => {
      resolveSend = resolve;
    });
    // 首次进入页面：先拉会话列表，再拉当前会话快照；发送请求单独挂起。
    const getResponses = [
      response(envelope(200, { items: [summary(7)], page: 1, page_size: 20, total: 1 })),
      response(envelope(200, snapshot(7))),
      ordersResponse(),
    ];
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const progressContent = (status: string, statusLabel: string) => ({
      task_id: 7,
      task_type: "return",
      status,
      status_label: statusLabel,
      order_no: "1001",
      item: {
        order_no: "1001",
        item_no: "1001-1",
        name: "蓝色卫衣",
        spec: "L / 蓝色",
        image_url: null,
        unit_price: "199.00",
        paid_amount: "199.00",
        after_sales_status: "in_service",
        after_sales_status_label: "售后中",
      },
      order_items: [],
      refund_amount: "199.00",
      return_reason: { code: "quality_issue", label: "质量问题" },
      waybill_no: "SF76012345678",
      applied_at: "2026-11-30T06:10:00Z",
      confirmed_at: "2026-11-30T06:20:00Z",
      shipped_at: null,
      refunded_at: null,
      auto_advance_at: null,
      timeline: [
        {
          code: "pending_pickup",
          label: "待寄回",
          state: status === "pending_pickup" ? "current" : "done",
        },
        {
          code: "merchant",
          label: "待商家收货",
          state:
            status === "merchant"
              ? "current"
              : status === "done"
                ? "done"
                : "pending",
        },
        { code: "done", label: "已退款", state: "pending" },
      ],
    });
    const waybill = {
      task_id: 7,
      carrier: "顺丰速运",
      waybill_no: "SF76012345678",
      waybill_barcode: "SF76012345678",
      recipient_name: "售后仓 · 王师傅",
      recipient_phone_masked: "138****6688",
      return_address: "浙江省杭州市余杭区文一西路 969 号 3 号楼",
      order_no: "1001",
      item: null,
      generated_at: "2026-11-30T06:20:00Z",
    };
    const confirmResponse = response(
      envelope(200, {
        conversation: summary(7),
        created_messages: [
          {
            ...message(1003, 3, "assistant", ""),
            message_type: "card",
            card_type: "progress",
            content_text: null,
            content: progressContent("pending_pickup", "待寄回"),
            task_id: 7,
          },
        ],
        updated_messages: [],
        tasks: [{ task_id: 7, status: "pending_pickup" }],
        active_task_id: 7,
        focus_message_id: null,
        waybill,
      }),
    );
    const shipResponse = response(
      envelope(200, {
        conversation: summary(7),
        created_messages: [],
        updated_messages: [
          {
            ...message(1003, 3, "assistant", ""),
            message_type: "card",
            card_type: "progress",
            content_text: null,
            content: progressContent("merchant", "待商家收货"),
            task_id: 7,
          },
        ],
        tasks: [{ task_id: 7, status: "merchant" }],
        active_task_id: 7,
        focus_message_id: null,
        waybill: null,
      }),
    );
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        calls.push({ url, init });
        if (init?.method === "POST" && url.endsWith("/confirm-return")) {
          return Promise.resolve(confirmResponse);
        }
        if (init?.method === "POST" && url.endsWith("/ship")) {
          return Promise.resolve(shipResponse);
        }
        if (init?.method === "GET" && url.endsWith("/tasks/7/waybill")) {
          return Promise.resolve(response(envelope(200, { waybill })));
        }
        if (init?.method === "POST") {
          return sendResponse;
        }
        const next = getResponses.shift();
        if (!next) {
          throw new Error("mock fetch: 响应队列已空");
        }
        return Promise.resolve(next);
      }),
    );

    const ChatView = (await import("@/views/ChatView.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/c/:id", name: "chat", component: ChatView }],
    });
    await router.push("/c/7");
    await router.isReady();

    const wrapper = mount(ChatView, {
      global: {
        plugins: [pinia, router],
        stubs: { ConversationSidebar: true },
      },
    });
    await flushPromises();

    const input = wrapper.get('[data-testid="composer-input"]');
    await input.setValue("我要退蓝色卫衣");
    await wrapper.get("form.composer-form").trigger("submit");
    await flushPromises();

    // 输入框立即清空，用户消息立即上屏
    expect((input.element as HTMLInputElement).value).toBe("");
    expect(wrapper.text()).toContain("我要退蓝色卫衣");
    // 售后类输入在等待期间显示“正在查询具体政策”
    expect(wrapper.get('[data-testid="thinking-indicator"]').text()).toContain(
      "正在查询具体政策...",
    );

    resolveSend?.(response(envelope(200, confirmReturnResult("我要退蓝色卫衣"))));
    await flushPromises();

    // 等待提示消失，确认卡展示资格结论与商品信息
    expect(wrapper.find('[data-testid="thinking-indicator"]').exists()).toBe(false);
    const confirmCard = wrapper.get('[data-testid="confirm-card"]');
    expect(confirmCard.text()).toContain("确认退货");
    expect(confirmCard.text()).toContain("蓝色卫衣");
    expect(confirmCard.text()).toContain("L / 蓝色");
    expect(confirmCard.text()).toContain("199.00");
    expect(confirmCard.text()).toContain("仍在 7 天退货期内");

    // 未选原因前确认按钮不可用；选择原因后提交确认退货
    expect(
      wrapper.get('[data-testid="confirm-button"]').attributes("disabled"),
    ).toBeDefined();
    await wrapper.findAll(".reason-option")[1]!.trigger("click");
    await wrapper.get('[data-testid="confirm-button"]').trigger("click");
    await flushPromises();

    const confirmCall = calls.find((call) =>
      call.url.endsWith("/tasks/7/confirm-return"),
    );
    expect(confirmCall).toBeDefined();
    expect(JSON.parse(String(confirmCall!.init!.body))).toEqual({
      reason: "quality_issue",
    });
    // 确认后自动弹出退货面单
    const modal = wrapper.get('[data-testid="waybill-modal"]');
    expect(modal.text()).toContain("退货面单");
    expect(modal.text()).toContain("顺丰速运");
    expect(modal.text()).toContain("SF76012345678");
    // 进度卡展示待寄回，确认卡变为已确认
    expect(wrapper.get('[data-testid="progress-card"]').text()).toContain("待寄回");
    expect(wrapper.get('[data-testid="confirm-done"]').text()).toContain("已确认");

    // 点「我已寄出」→ 调用 ship，进度变为待商家收货，弹窗关闭
    await wrapper.get('[data-testid="waybill-ship"]').trigger("click");
    await flushPromises();
    const shipCall = calls.find((call) => call.url.endsWith("/tasks/7/ship"));
    expect(shipCall).toBeDefined();
    expect(JSON.parse(String(shipCall!.init!.body))).toEqual({});
    expect(wrapper.find('[data-testid="waybill-modal"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="progress-card"]').text()).toContain(
      "待商家收货",
    );

    // 进度卡「查看面单」重新读取面单；待商家收货时不再提供「我已寄出」
    await wrapper.get('[data-testid="view-waybill"]').trigger("click");
    await flushPromises();
    expect(wrapper.get('[data-testid="waybill-modal"]').text()).toContain(
      "SF76012345678",
    );
    expect(wrapper.find('[data-testid="waybill-ship"]').exists()).toBe(false);
  });

  it("点选候选后回显用户消息、展示订单卡，且候选卡仍可再次点击", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);

    const getResponses = [
      response(envelope(200, { items: [summary(7)], page: 1, page_size: 20, total: 1 })),
      response(envelope(200, snapshot(7))),
      ordersResponse(),
    ];
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const candidate: MessageView = {
      ...message(2001, 2, "assistant", ""),
      message_type: "card",
      card_type: "candidate",
      content_text: null,
      content: {
        mode: "query",
        title: "找到多笔订单，先确认是哪一笔",
        rows: [
          {
            row_id: "1005:",
            order_no: "1005",
            order_status: "in_transit",
            order_status_label: "在途",
            item_no: null,
            name: "双肩包",
            spec: null,
            image_url: null,
            paid_amount: null,
            total_paid: "159.00",
            after_sales_status: null,
            after_sales_status_label: null,
          },
        ],
      },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        calls.push({ url, init });
        if (init?.method === "POST" && url.endsWith("/selections")) {
          return Promise.resolve(
            response(
              envelope(200, {
                conversation: summary(7),
                created_messages: [
                  message(2002, 3, "user", "查询双肩包的订单信息"),
                  {
                    ...message(2003, 4, "assistant", ""),
                    message_type: "card",
                    card_type: "order",
                    content_text: null,
                    content: {
                      order_no: "1005",
                      order_status: "in_transit",
                      order_status_label: "在途",
                      total_paid: "159.00",
                      created_at: "2026-11-28T07:00:00Z",
                      items: [
                        {
                          order_no: "1005",
                          item_no: "1005-1",
                          name: "双肩包",
                          spec: "黑色 / 20L",
                          image_url: null,
                          unit_price: "159.00",
                          paid_amount: "159.00",
                          after_sales_status: "none",
                          after_sales_status_label: "无",
                        },
                      ],
                      logistics: {
                        carrier: "京东物流",
                        tracking_no: "JD12345678901005",
                        latest_node: "运输中，已到达【杭州转运中心】",
                        node_updated_at: "2026-11-29T23:30:00Z",
                      },
                    },
                  },
                ],
                updated_messages: [],
                tasks: [],
                active_task_id: null,
                focus_message_id: null,
                waybill: null,
              }),
            ),
          );
        }
        if (init?.method === "POST") {
          return Promise.resolve(
            response(
              envelope(200, {
                conversation: summary(7),
                created_messages: [candidate],
                updated_messages: [],
                tasks: [],
                active_task_id: null,
                focus_message_id: null,
                waybill: null,
              }),
            ),
          );
        }
        const next = getResponses.shift();
        if (!next) {
          throw new Error("mock fetch: 响应队列已空");
        }
        return Promise.resolve(next);
      }),
    );

    const ChatView = (await import("@/views/ChatView.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/c/:id", name: "chat", component: ChatView }],
    });
    await router.push("/c/7");
    await router.isReady();
    const wrapper = mount(ChatView, {
      global: {
        plugins: [pinia, router],
        stubs: { ConversationSidebar: true },
      },
    });
    await flushPromises();

    await wrapper.get('[data-testid="composer-input"]').setValue("查订单");
    await wrapper.get("form.composer-form").trigger("submit");
    await flushPromises();

    const card = wrapper.get('[data-testid="candidate-card"]');
    const rows = card.findAll("button.candidate-row");
    expect(rows).toHaveLength(1);
    expect(rows[0]!.text()).toContain("双肩包");

    await rows[0]!.trigger("click");
    await flushPromises();

    const selectionCall = calls.find((call) => call.url.endsWith("/selections"));
    expect(selectionCall).toBeDefined();
    expect(JSON.parse(String(selectionCall!.init!.body))).toEqual({
      message_id: 2001,
      row_id: "1005:",
    });
    // 后端追加的回显用户消息
    expect(wrapper.text()).toContain("查询双肩包的订单信息");
    // 订单卡回显订单信息
    const orderCard = wrapper.get('[data-testid="order-card"]');
    expect(orderCard.text()).toContain("订单 1005");
    expect(orderCard.text()).toContain("双肩包");
    expect(orderCard.text()).toContain("黑色 / 20L");
    expect(orderCard.text()).toContain("京东物流");
    // 候选卡选择后仍可再次点击
    expect(
      wrapper
        .get('[data-testid="candidate-card"]')
        .findAll("button.candidate-row")[0]!
        .attributes("disabled"),
    ).toBeUndefined();
  });

  it("确认退款卡直接提交退款接口", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);

    const getResponses = [
      response(envelope(200, { items: [summary(7)], page: 1, page_size: 20, total: 1 })),
      response(envelope(200, snapshot(7))),
      ordersResponse(),
      ordersResponse(),
    ];
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const refundCard: MessageView = {
      ...message(3001, 2, "assistant", ""),
      message_type: "card",
      card_type: "confirm_refund",
      content_text: null,
      content: {
        task_id: 9,
        order_no: "1004",
        order_status_label: "未发货",
        items: [
          {
            order_no: "1004",
            item_no: "1004-1",
            name: "运动鞋",
            spec: "42 码 / 黑色",
            image_url: null,
            unit_price: "399.00",
            paid_amount: "399.00",
            after_sales_status: "in_service",
            after_sales_status_label: "售后中",
          },
        ],
        refund_amount: "399.00",
        notice: "订单尚未发货，无需寄回，确认后直接退款。",
      },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        calls.push({ url, init });
        if (init?.method === "POST" && url.endsWith("/confirm-refund")) {
          return Promise.resolve(
            response(
              envelope(200, {
                conversation: summary(7),
                created_messages: [
                  {
                    ...message(3002, 3, "assistant", ""),
                    message_type: "card",
                    card_type: "progress",
                    content_text: null,
                    content: {},
                    task_id: 9,
                  },
                ],
                updated_messages: [],
                tasks: [],
                active_task_id: null,
                focus_message_id: null,
                waybill: null,
              }),
            ),
          );
        }
        if (init?.method === "POST") {
          return Promise.resolve(
            response(
              envelope(200, {
                conversation: summary(7),
                created_messages: [refundCard],
                updated_messages: [],
                tasks: [],
                active_task_id: null,
                focus_message_id: null,
                waybill: null,
              }),
            ),
          );
        }
        const next = getResponses.shift();
        if (!next) {
          throw new Error("mock fetch: 响应队列已空");
        }
        return Promise.resolve(next);
      }),
    );

    const ChatView = (await import("@/views/ChatView.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/c/:id", name: "chat", component: ChatView }],
    });
    await router.push("/c/7");
    await router.isReady();
    const wrapper = mount(ChatView, {
      global: {
        plugins: [pinia, router],
        stubs: { ConversationSidebar: true },
      },
    });
    await flushPromises();

    await wrapper.get('[data-testid="composer-input"]').setValue("我要退款");
    await wrapper.get("form.composer-form").trigger("submit");
    await flushPromises();

    const confirmButton = wrapper.get('[data-testid="confirm-button"]');
    expect(confirmButton.attributes("disabled")).toBeUndefined();
    await confirmButton.trigger("click");
    await flushPromises();

    const refundCall = calls.find((call) =>
      call.url.endsWith("/tasks/9/confirm-refund"),
    );
    expect(refundCall).toBeDefined();
    expect(JSON.parse(String(refundCall!.init!.body))).toEqual({});
    expect(wrapper.get('[data-testid="confirm-done"]').text()).toContain("已确认");
  });

  it("点击我的订单发送查订单文本", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const getResponses = [
      response(envelope(200, { items: [summary(7)], page: 1, page_size: 20, total: 1 })),
      response(envelope(200, snapshot(7))),
      ordersResponse(),
    ];
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        calls.push({ url, init });
        if (init?.method === "POST") {
          return Promise.resolve(
            response(
              envelope(200, {
                conversation: summary(7),
                created_messages: [
                  message(4001, 1, "user", "查一下订单 1005"),
                  message(4002, 2, "assistant", "订单 1005 在途。"),
                ],
                updated_messages: [],
                tasks: [],
                active_task_id: null,
                focus_message_id: null,
                waybill: null,
              }),
            ),
          );
        }
        return Promise.resolve(getResponses.shift()!);
      }),
    );

    const ChatView = (await import("@/views/ChatView.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/c/:id", name: "chat", component: ChatView }],
    });
    await router.push("/c/7");
    await router.isReady();
    const wrapper = mount(ChatView, {
      global: {
        plugins: [pinia, router],
        stubs: { ConversationSidebar: true },
      },
    });
    await flushPromises();

    await wrapper.get('[data-testid="order-row-1005"]').trigger("click");
    await flushPromises();

    const sendCall = calls.find((call) => call.url.endsWith("/messages"));
    expect(sendCall).toBeDefined();
    expect(JSON.parse(String(sendCall!.init!.body))).toEqual({
      text: "查一下订单 1005",
    });
  });

  it("发送挂起时重复点击订单只发送一次", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    let resolveSend: ((result: Response) => void) | undefined;
    const sendResponse = new Promise<Response>((resolve) => {
      resolveSend = resolve;
    });
    const getResponses = [
      response(envelope(200, { items: [summary(7)], page: 1, page_size: 20, total: 1 })),
      response(envelope(200, snapshot(7))),
      ordersResponse(),
    ];
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        calls.push({ url, init });
        if (init?.method === "POST") {
          return sendResponse;
        }
        return Promise.resolve(getResponses.shift()!);
      }),
    );

    const ChatView = (await import("@/views/ChatView.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/c/:id", name: "chat", component: ChatView }],
    });
    await router.push("/c/7");
    await router.isReady();
    const wrapper = mount(ChatView, {
      global: {
        plugins: [pinia, router],
        stubs: { ConversationSidebar: true },
      },
    });
    await flushPromises();

    await wrapper.get('[data-testid="order-row-1005"]').trigger("click");
    await wrapper.get('[data-testid="order-row-1005"]').trigger("click");

    expect(
      calls.filter((call) => call.url.endsWith("/messages")),
    ).toHaveLength(1);

    resolveSend?.(
      response(
        envelope(200, {
          conversation: summary(7),
          created_messages: [message(4003, 1, "user", "查一下订单 1005")],
          updated_messages: [],
          tasks: [],
          active_task_id: null,
          focus_message_id: null,
          waybill: null,
        }),
      ),
    );
    await flushPromises();
  });

  it("窄屏下左右抽屉互斥并只渲染一个遮罩", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const getResponses = [
      response(envelope(200, { items: [summary(7)], page: 1, page_size: 20, total: 1 })),
      response(envelope(200, snapshot(7))),
      ordersResponse(),
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        void input;
        return Promise.resolve(getResponses.shift()!);
      }),
    );

    const ChatView = (await import("@/views/ChatView.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/c/:id", name: "chat", component: ChatView }],
    });
    await router.push("/c/7");
    await router.isReady();
    const wrapper = mount(ChatView, {
      global: {
        plugins: [pinia, router],
        stubs: { ConversationSidebar: true },
      },
    });
    await flushPromises();

    await wrapper.get('[data-testid="sidebar-toggle"]').trigger("click");
    expect(wrapper.get(".workspace").classes()).toContain("sidebar-open");

    await wrapper.get('[data-testid="panel-toggle"]').trigger("click");
    expect(wrapper.get(".workspace").classes()).toContain("panel-open");
    expect(wrapper.get(".workspace").classes()).not.toContain("sidebar-open");
    expect(wrapper.findAll(".drawer-mask")).toHaveLength(1);
  });

  it("任务列表卡点击继续调用恢复接口并高亮原卡片", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const taskListCard: MessageView = {
      ...message(500, 1, "assistant", ""),
      message_type: "card",
      card_type: "task_list",
      content_text: null,
      content: {
        tasks: [
          {
            task_id: 7,
            task_type: "return",
            task_type_label: "退货",
            status: "pending_pickup",
            status_label: "待寄回",
            order_no: "1001",
            item: null,
            order_items: [],
            refund_amount: "199.00",
            is_active: false,
          },
        ],
      },
    };
    const focusMessage = message(501, 2, "assistant", "接着刚才的退货");
    const initialSnapshot = {
      ...snapshot(7),
      messages: [taskListCard, focusMessage],
      has_more_messages: false,
      oldest_seq_no: 1,
    };
    const getResponses = [
      response(envelope(200, { items: [summary(7)], page: 1, page_size: 20, total: 1 })),
      response(envelope(200, initialSnapshot)),
      ordersResponse(),
    ];
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        calls.push({ url, init });
        if (init?.method === "POST" && url.endsWith("/resume")) {
          return Promise.resolve(
            response(
              envelope(200, {
                conversation: summary(7),
                created_messages: [],
                updated_messages: [],
                tasks: [],
                active_task_id: 7,
                focus_message_id: 501,
                waybill: null,
              }),
            ),
          );
        }
        return Promise.resolve(getResponses.shift()!);
      }),
    );

    const ChatView = (await import("@/views/ChatView.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/c/:id", name: "chat", component: ChatView }],
    });
    await router.push("/c/7");
    await router.isReady();
    const wrapper = mount(ChatView, {
      global: {
        plugins: [pinia, router],
        stubs: { ConversationSidebar: true },
      },
    });
    await flushPromises();

    await wrapper.get('[data-testid="task-resume-7"]').trigger("click");
    await flushPromises();

    const resumeCall = calls.find((call) => call.url.endsWith("/resume"));
    expect(resumeCall).toBeDefined();
    expect(JSON.parse(String(resumeCall!.init!.body))).toEqual({ task_id: 7 });
    expect(wrapper.get('[data-testid="message-501"]').classes()).toContain(
      "is-focused",
    );
  });

  it("恢复后找不到原卡片时显示提示", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const taskListCard: MessageView = {
      ...message(600, 1, "assistant", ""),
      message_type: "card",
      card_type: "task_list",
      content_text: null,
      content: {
        tasks: [
          {
            task_id: 8,
            task_type: "return",
            task_type_label: "退货",
            status: "pending_pickup",
            status_label: "待寄回",
            order_no: "1001",
            item: null,
            order_items: [],
            refund_amount: "199.00",
            is_active: false,
          },
        ],
      },
    };
    const initialSnapshot = {
      ...snapshot(7),
      messages: [taskListCard],
      has_more_messages: false,
      oldest_seq_no: 1,
    };
    const getResponses = [
      response(envelope(200, { items: [summary(7)], page: 1, page_size: 20, total: 1 })),
      response(envelope(200, initialSnapshot)),
      ordersResponse(),
      response(envelope(200, initialSnapshot)),
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (init?.method === "POST" && url.endsWith("/resume")) {
          return Promise.resolve(
            response(
              envelope(200, {
                conversation: summary(7),
                created_messages: [],
                updated_messages: [],
                tasks: [],
                active_task_id: 8,
                focus_message_id: 999,
                waybill: null,
              }),
            ),
          );
        }
        return Promise.resolve(getResponses.shift()!);
      }),
    );

    const ChatView = (await import("@/views/ChatView.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/c/:id", name: "chat", component: ChatView }],
    });
    await router.push("/c/7");
    await router.isReady();
    const wrapper = mount(ChatView, {
      global: {
        plugins: [pinia, router],
        stubs: { ConversationSidebar: true },
      },
    });
    await flushPromises();

    await wrapper.get('[data-testid="task-resume-8"]').trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("原卡片刻较早，可向上滚动查看");
  });

  it("卸载对话页时清空会话与订单状态", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const getResponses = [
      response(envelope(200, { items: [summary(7)], page: 1, page_size: 20, total: 1 })),
      response(envelope(200, snapshot(7))),
      ordersResponse(),
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(getResponses.shift()!)),
    );

    const ChatView = (await import("@/views/ChatView.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/c/:id", name: "chat", component: ChatView }],
    });
    await router.push("/c/7");
    await router.isReady();
    const wrapper = mount(ChatView, {
      global: {
        plugins: [pinia, router],
        stubs: { ConversationSidebar: true },
      },
    });
    await flushPromises();

    const store = useConversationStore();
    expect(store.currentId).toBe(7);
    wrapper.unmount();

    expect(store.currentId).toBeNull();
    expect(store.messages).toEqual([]);
  });

  it("任务完成后刷新右栏订单", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const getResponses = [
      response(envelope(200, { items: [summary(7)], page: 1, page_size: 20, total: 1 })),
      response(envelope(200, snapshot(7))),
      ordersResponse(),
      ordersResponse(),
    ];
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        calls.push({ url });
        return Promise.resolve(getResponses.shift()!);
      }),
    );

    const ChatView = (await import("@/views/ChatView.vue")).default;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: "/c/:id", name: "chat", component: ChatView }],
    });
    await router.push("/c/7");
    await router.isReady();
    mount(ChatView, {
      global: {
        plugins: [pinia, router],
        stubs: { ConversationSidebar: true },
      },
    });
    await flushPromises();

    const doneTask: TaskView = {
      task_id: 7,
      conversation_id: 7,
      task_type: "return",
      task_type_label: "退货",
      status: "done",
      status_label: "已退款",
      order_no: "1001",
      item_no: "1001-1",
      item: null,
      order_items: [],
      refund_amount: "199.00",
      return_reason: null,
      waybill_no: null,
      waybill_barcode: null,
      applied_at: "2026-11-30T06:10:00Z",
      confirmed_at: "2026-11-30T06:20:00Z",
      shipped_at: "2026-11-30T06:30:00Z",
      refunded_at: "2026-11-30T06:30:05Z",
      cancelled_at: null,
      is_active: true,
      suspended_at: null,
      updated_at: "2026-11-30T06:30:05Z",
      allowed_actions: [],
    };
    const store = useConversationStore();
    store.applyTaskEvent({
      event_id: "evt_1",
      event_type: "task.updated",
      conversation_id: 7,
      occurred_at: "2026-11-30T06:30:05Z",
      payload: { task: doneTask },
    });
    await flushPromises();

    expect(
      calls.filter((call) => call.url.startsWith("/api/v1/orders")),
    ).toHaveLength(2);
  });
});
