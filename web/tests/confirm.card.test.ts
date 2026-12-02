/**
 * 确认卡组件测试（Vitest + @vue/test-utils）。
 *
 * 覆盖：
 * - 确认退货卡展示商品名称/属性、退款金额与资格结论（notice）；
 * - 确认退款卡展示订单全部商品与退款口径；
 * - content 字段异常时安全降级。
 */
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import ConfirmCard from "@/components/cards/ConfirmCard.vue";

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

const REASONS = [
  { code: "no_reason", label: "7天无理由" },
  { code: "quality_issue", label: "质量问题" },
  { code: "size_mismatch", label: "尺寸不合适" },
  { code: "wrong_item", label: "发错货" },
  { code: "other", label: "其他" },
];

const RETURN_CONTENT = {
  task_id: 7,
  order_no: "1001",
  order_status_label: "已签收",
  item: ITEM,
  refund_amount: "199.00",
  return_reason_options: REASONS,
  notice: "签收第 3 天，仍在 7 天退货期内；退款按商品实付，运费不退。",
};

describe("ConfirmCard", () => {
  it("确认退货卡展示资格结论与商品信息", () => {
    const wrapper = mount(ConfirmCard, {
      props: {
        cardType: "confirm_return",
        content: {
          task_id: 7,
          order_no: "1001",
          order_status_label: "已签收",
          item: ITEM,
          refund_amount: "199.00",
          notice: "签收第 3 天，仍在 7 天退货期内；退款按商品实付，运费不退。",
        },
      },
    });

    const text = wrapper.text();
    expect(text).toContain("确认退货");
    expect(text).toContain("订单 1001");
    expect(text).toContain("蓝色卫衣");
    expect(text).toContain("L / 蓝色");
    expect(text).toContain("199.00");
    expect(text).toContain("仍在 7 天退货期内");
  });

  it("确认退款卡展示订单全部商品与退款口径", () => {
    const wrapper = mount(ConfirmCard, {
      props: {
        cardType: "confirm_refund",
        content: {
          task_id: 8,
          order_no: "1004",
          order_status_label: "未发货",
          items: [
            {
              ...ITEM,
              order_no: "1004",
              item_no: "1004-1",
              name: "运动鞋",
              spec: "42 码 / 黑色",
              paid_amount: "399.00",
            },
          ],
          refund_amount: "399.00",
          notice: "订单尚未发货，无需寄回，确认后直接退款。",
        },
      },
    });

    const text = wrapper.text();
    expect(text).toContain("确认退款");
    expect(text).toContain("运动鞋");
    expect(text).toContain("42 码 / 黑色");
    expect(text).toContain("399.00");
    expect(text).toContain("确认后直接退款");
  });

  it("退货卡选择原因后才能确认，确认时抛出原因代码", async () => {
    const wrapper = mount(ConfirmCard, {
      props: { cardType: "confirm_return", content: RETURN_CONTENT },
    });

    const confirmButton = wrapper.get('[data-testid="confirm-button"]');
    expect(confirmButton.attributes("disabled")).toBeDefined();

    await wrapper.findAll(".reason-option")[1]!.trigger("click");
    expect(confirmButton.attributes("disabled")).toBeUndefined();

    await confirmButton.trigger("click");
    expect(wrapper.emitted("confirm")).toEqual([["quality_issue"]]);
  });

  it("退款卡无需原因，点击确认抛出 null", async () => {
    const wrapper = mount(ConfirmCard, {
      props: {
        cardType: "confirm_refund",
        content: {
          task_id: 8,
          order_no: "1004",
          items: [ITEM],
          refund_amount: "199.00",
          notice: "订单尚未发货，无需寄回，确认后直接退款。",
        },
      },
    });

    const confirmButton = wrapper.get('[data-testid="confirm-button"]');
    expect(confirmButton.attributes("disabled")).toBeUndefined();
    await confirmButton.trigger("click");
    expect(wrapper.emitted("confirm")).toEqual([[null]]);
  });

  it("已确认时展示已确认，不再提供确认按钮", () => {
    const wrapper = mount(ConfirmCard, {
      props: {
        cardType: "confirm_return",
        content: RETURN_CONTENT,
        confirmed: true,
      },
    });

    expect(wrapper.get('[data-testid="confirm-done"]').text()).toContain("已确认");
    expect(wrapper.find('[data-testid="confirm-button"]').exists()).toBe(false);
  });

  it("content 字段异常时安全降级", () => {
    const wrapper = mount(ConfirmCard, {
      props: { cardType: "confirm_return", content: { item: "bad" } },
    });

    expect(wrapper.findAll(".confirm-card-item")).toHaveLength(0);
  });
});
