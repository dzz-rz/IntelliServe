/** 订单 store 测试：首页加载、追加分页、刷新已加载页、错误与重置。 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

import type { ApiEnvelope, OrderListItem } from "api-types";

import { useOrdersStore } from "@/stores/orders.store";

function envelope<T>(data: T): ApiEnvelope<T> {
  return { code: 200, message: "成功", data, request_id: "req_test" };
}

function response(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function failure(code: number, message: string): Response {
  return new Response(
    JSON.stringify({ code, message, data: null, request_id: "req_test" }),
    { status: code, headers: { "Content-Type": "application/json" } },
  );
}

function order(orderNo: string, overrides: Partial<OrderListItem> = {}): OrderListItem {
  return {
    order_no: orderNo,
    order_status: "signed",
    order_status_label: "已签收",
    total_paid: "199.00",
    created_at: "2026-11-30T10:00:00Z",
    item_count: 1,
    items: [
      {
        item_no: `${orderNo}-1`,
        name: "蓝色卫衣",
        spec: "L / 蓝色",
        after_sales_status: "none",
        after_sales_status_label: "无",
      },
    ],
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

describe("orders store", () => {
  it("loadFirstPage 请求第一页并写入列表", async () => {
    const calls = stubFetch([
      response(envelope({ items: [order("1005")], page: 1, page_size: 20, total: 1 })),
    ]);
    const store = useOrdersStore();

    await store.loadFirstPage();

    expect(store.items.map((item) => item.order_no)).toEqual(["1005"]);
    expect(store.total).toBe(1);
    expect(store.loaded).toBe(true);
    expect(calls[0]?.url).toBe("/api/v1/orders?page=1&page_size=20");
    expect(calls[0]?.init?.method).toBe("GET");
  });

  it("loadMore 追加下一页并更新页码", async () => {
    const calls = stubFetch([
      response(
        envelope({
          items: [order("1005"), order("1001")],
          page: 1,
          page_size: 2,
          total: 3,
        }),
      ),
      response(
        envelope({
          items: [order("1002")],
          page: 2,
          page_size: 2,
          total: 3,
        }),
      ),
    ]);
    const store = useOrdersStore();

    await store.loadFirstPage();
    await store.loadMore();

    expect(store.items.map((item) => item.order_no)).toEqual([
      "1005",
      "1001",
      "1002",
    ]);
    expect(store.page).toBe(2);
    expect(calls[1]?.url).toBe("/api/v1/orders?page=2&page_size=20");
  });

  it("refresh 重拉已加载的所有页并更新状态", async () => {
    const calls = stubFetch([
      response(
        envelope({ items: [order("1005")], page: 1, page_size: 20, total: 40 }),
      ),
      response(
        envelope({ items: [order("1001")], page: 2, page_size: 20, total: 40 }),
      ),
      response(
        envelope({
          items: [order("1005", { order_status: "refunded", order_status_label: "已退款" })],
          page: 1,
          page_size: 20,
          total: 40,
        }),
      ),
      response(
        envelope({
          items: [order("1001", { order_status: "refunded", order_status_label: "已退款" })],
          page: 2,
          page_size: 20,
          total: 40,
        }),
      ),
    ]);
    const store = useOrdersStore();

    await store.loadFirstPage();
    await store.loadMore();
    await store.refresh();

    expect(calls.slice(2).map((call) => call.url)).toEqual([
      "/api/v1/orders?page=1&page_size=20",
      "/api/v1/orders?page=2&page_size=20",
    ]);
    expect(store.items).toHaveLength(2);
    expect(store.items[0]?.order_status_label).toBe("已退款");
    expect(store.items[1]?.order_status_label).toBe("已退款");
    expect(store.page).toBe(2);
    expect(store.refreshing).toBe(false);
  });

  it("加载失败设置 error 并保留已有列表", async () => {
    stubFetch([failure(500, "服务异常")]);
    const store = useOrdersStore();

    await store.loadFirstPage();

    expect(store.error).toBe("服务异常");
    expect(store.items).toEqual([]);
    expect(store.loaded).toBe(false);
  });

  it("reset 后旧的首页响应不能写回", async () => {
    let resolveResponse!: (value: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      resolveResponse = resolve;
    });
    vi.stubGlobal("fetch", vi.fn(() => pending));
    const store = useOrdersStore();

    const loading = store.loadFirstPage();
    store.reset();
    resolveResponse(
      response(envelope({ items: [order("1005")], page: 1, page_size: 20, total: 1 })),
    );
    await loading;

    expect(store.items).toEqual([]);
    expect(store.loaded).toBe(false);
  });

  it("reset 后旧的刷新响应不能覆盖新账号订单", async () => {
    stubFetch([
      response(
        envelope({ items: [order("1005")], page: 1, page_size: 20, total: 40 }),
      ),
      response(
        envelope({ items: [order("1001")], page: 2, page_size: 20, total: 40 }),
      ),
    ]);
    const store = useOrdersStore();
    await store.loadFirstPage();
    await store.loadMore();

    let resolveResponse!: (value: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      resolveResponse = resolve;
    });
    vi.stubGlobal("fetch", vi.fn(() => pending));
    const refreshing = store.refresh();
    store.reset();
    resolveResponse(
      response(envelope({ items: [order("1005")], page: 1, page_size: 20, total: 40 })),
    );
    await refreshing;

    expect(store.items).toEqual([]);
    expect(store.page).toBe(1);
  });

  it("reset 清空全部状态", async () => {
    stubFetch([
      response(envelope({ items: [order("1005")], page: 1, page_size: 20, total: 1 })),
    ]);
    const store = useOrdersStore();
    await store.loadFirstPage();

    store.reset();

    expect(store.items).toEqual([]);
    expect(store.total).toBe(0);
    expect(store.page).toBe(1);
    expect(store.error).toBe("");
    expect(store.loaded).toBe(false);
  });
});
