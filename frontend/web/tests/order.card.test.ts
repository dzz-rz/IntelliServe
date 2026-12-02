/**
 * 订单卡组件测试（Vitest + @vue/test-utils）。
 *
 * 覆盖：
 * - 回显订单号、状态、实付与商品名称/属性；
 * - 展示物流信息；无物流时展示占位；
 * - content 字段异常时安全降级。
 */
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import OrderCard from "@/components/cards/OrderCard.vue";

const CONTENT = {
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
};

describe("OrderCard", () => {
  it("回显订单信息、商品名称与属性、物流信息", () => {
    const wrapper = mount(OrderCard, { props: { content: CONTENT } });

    const text = wrapper.text();
    expect(text).toContain("订单 1005");
    expect(text).toContain("在途");
    expect(text).toContain("实付 ¥159.00");
    expect(text).toContain("双肩包");
    expect(text).toContain("黑色 / 20L");
    expect(text).toContain("京东物流");
    expect(text).toContain("杭州转运中心");
  });

  it("无物流时展示暂无物流信息", () => {
    const wrapper = mount(OrderCard, {
      props: { content: { ...CONTENT, logistics: null } },
    });

    expect(wrapper.text()).toContain("暂无物流信息");
  });

  it("content 字段异常时安全降级", () => {
    const wrapper = mount(OrderCard, {
      props: { content: { items: "bad", logistics: "bad" } },
    });

    expect(wrapper.findAll(".order-card-item")).toHaveLength(0);
    expect(wrapper.text()).toContain("暂无物流信息");
  });
});
