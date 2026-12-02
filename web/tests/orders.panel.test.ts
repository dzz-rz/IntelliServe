/** 订单右栏组件测试：渲染、点选、空态、错误重试与加载更多。 */
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import type { OrderListItem } from "api-types";

import OrdersPanel from "@/components/panel/OrdersPanel.vue";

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

function mountPanel(overrides: Record<string, unknown> = {}) {
  return mount(OrdersPanel, {
    props: {
      items: [order("1005")],
      total: 1,
      loading: false,
      refreshing: false,
      error: "",
      hasMore: false,
      disabled: false,
      ...overrides,
    },
  });
}

describe("OrdersPanel", () => {
  it("渲染订单行并显示商品摘要与实付金额", () => {
    const wrapper = mountPanel();

    const row = wrapper.get('[data-testid="order-row-1005"]');
    expect(row.text()).toContain("1005");
    expect(row.text()).toContain("蓝色卫衣");
    expect(row.text()).toContain("¥199.00");
    expect(row.text()).toContain("已签收");
  });

  it("点击订单行 emits query", async () => {
    const wrapper = mountPanel();

    await wrapper.get('[data-testid="order-row-1005"]').trigger("click");

    expect(wrapper.emitted("query")?.[0]).toEqual(["1005"]);
  });

  it("禁用时点击订单行不 emits query", async () => {
    const wrapper = mountPanel({ disabled: true });

    await wrapper.get('[data-testid="order-row-1005"]').trigger("click");

    expect(wrapper.emitted("query")).toBeUndefined();
  });

  it("全部商品已退款时加 is-refunded 类", () => {
    const refunded = order("1005", {
      order_status: "refunded",
      order_status_label: "已退款",
      items: [
        {
          item_no: "1005-1",
          name: "双肩包",
          spec: "黑色 / 20L",
          after_sales_status: "refunded",
          after_sales_status_label: "已退款",
        },
      ],
    });
    const wrapper = mountPanel({ items: [refunded] });

    expect(wrapper.get('[data-testid="order-row-1005"]').classes()).toContain(
      "is-refunded",
    );
  });

  it("空列表显示暂无订单", () => {
    const wrapper = mountPanel({ items: [] });

    expect(wrapper.text()).toContain("暂无订单");
  });

  it("错误时显示重试并 emits retry", async () => {
    const wrapper = mountPanel({ items: [], error: "订单加载失败" });

    expect(wrapper.get('[data-testid="orders-error"]').text()).toContain(
      "订单加载失败",
    );
    await wrapper.get('[data-testid="orders-retry"]').trigger("click");

    expect(wrapper.emitted("retry")).toHaveLength(1);
  });

  it("还有更多时显示加载更多并 emits loadMore", async () => {
    const wrapper = mountPanel({ hasMore: true });

    await wrapper.get('[data-testid="orders-load-more"]').trigger("click");

    expect(wrapper.emitted("loadMore")).toHaveLength(1);
  });
});
