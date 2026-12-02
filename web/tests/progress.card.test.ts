/**
 * 售后进度卡组件测试（Vitest + @vue/test-utils）。
 *
 * 覆盖：
 * - 退货变体：时间轴、商品、原因、运单号、查看面单/我已寄出操作；
 * - 退款变体：整单商品、已退款状态、无寄出操作；
 * - 字段异常时安全降级。
 */
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import ProgressCard from "@/components/cards/ProgressCard.vue";

const ITEM = {
  order_no: "1001",
  item_no: "1001-1",
  name: "蓝色卫衣",
  spec: "L / 蓝色",
  image_url: null,
  unit_price: "199.00",
  paid_amount: "199.00",
  after_sales_status: "in_service",
  after_sales_status_label: "售后中",
};

const RETURN_PROGRESS = {
  task_id: 7,
  task_type: "return",
  status: "pending_pickup",
  status_label: "待寄回",
  order_no: "1001",
  item: ITEM,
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
    { code: "pending_pickup", label: "待寄回", state: "current" },
    { code: "merchant", label: "待商家收货", state: "pending" },
    { code: "done", label: "已退款", state: "pending" },
  ],
};

describe("ProgressCard", () => {
  it("退货进度展示时间轴、商品、原因与运单号", () => {
    const wrapper = mount(ProgressCard, { props: { content: RETURN_PROGRESS } });

    const text = wrapper.text();
    expect(text).toContain("售后进度");
    expect(text).toContain("待寄回");
    expect(text).toContain("待商家收货");
    expect(text).toContain("蓝色卫衣");
    expect(text).toContain("L / 蓝色");
    expect(text).toContain("质量问题");
    expect(text).toContain("SF76012345678");
    expect(text).toContain("2026-11-30 06:10");
  });

  it("待寄回时可查看面单与点击我已寄出", async () => {
    const wrapper = mount(ProgressCard, { props: { content: RETURN_PROGRESS } });

    const viewButton = wrapper.get('[data-testid="view-waybill"]');
    const shipButton = wrapper.get('[data-testid="ship-button"]');
    await viewButton.trigger("click");
    await shipButton.trigger("click");

    expect(wrapper.emitted("viewWaybill")).toHaveLength(1);
    expect(wrapper.emitted("ship")).toHaveLength(1);
  });

  it("退款进度展示整单商品与已退款状态，不出现寄出操作", () => {
    const wrapper = mount(ProgressCard, {
      props: {
        content: {
          ...RETURN_PROGRESS,
          task_type: "refund",
          status: "done",
          status_label: "已退款",
          item: null,
          order_items: [
            { ...ITEM, order_no: "1004", item_no: "1004-1", name: "运动鞋" },
          ],
          return_reason: null,
          waybill_no: null,
          refunded_at: "2026-11-30T07:00:05Z",
          timeline: null,
        },
      },
    });

    const text = wrapper.text();
    expect(text).toContain("已退款");
    expect(text).toContain("运动鞋");
    expect(text).toContain("2026-11-30 07:00");
    expect(wrapper.find('[data-testid="ship-button"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="view-waybill"]').exists()).toBe(false);
  });

  it("字段异常时安全降级", () => {
    const wrapper = mount(ProgressCard, {
      props: { content: { item: "bad", order_items: "bad", timeline: "bad" } },
    });

    expect(wrapper.findAll(".progress-item")).toHaveLength(0);
    expect(wrapper.findAll(".progress-step")).toHaveLength(0);
  });
});
