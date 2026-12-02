/**
 * 候选卡组件测试（Vitest + @vue/test-utils）。
 *
 * 覆盖：
 * - 每行渲染为按钮，展示商品名称与商品属性（规格）；
 * - 点击行向上抛出 select 事件并携带 row_id；
 * - disabled 时不触发选择。
 */
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import CandidateCard from "@/components/cards/CandidateCard.vue";

const CONTENT = {
  mode: "after_sales",
  title: "找到多件商品，先确认是哪一件",
  rows: [
    {
      row_id: "1001:1001-1",
      order_no: "1001",
      order_status: "signed",
      order_status_label: "已签收",
      item_no: "1001-1",
      name: "蓝色卫衣",
      spec: "L / 蓝色",
      image_url: null,
      paid_amount: "199.00",
      total_paid: "328.00",
      after_sales_status: "none",
      after_sales_status_label: "无",
    },
    {
      row_id: "1001:1001-2",
      order_no: "1001",
      order_status: "signed",
      order_status_label: "已签收",
      item_no: "1001-2",
      name: "灰色短裤",
      spec: "M / 灰色",
      image_url: null,
      paid_amount: "129.00",
      total_paid: "328.00",
      after_sales_status: "none",
      after_sales_status_label: "无",
    },
  ],
};

describe("CandidateCard", () => {
  it("每行是按钮，展示商品名称与商品属性", () => {
    const wrapper = mount(CandidateCard, { props: { content: CONTENT } });

    const rows = wrapper.findAll("button.candidate-row");
    expect(rows).toHaveLength(2);
    expect(rows[0]!.text()).toContain("蓝色卫衣");
    expect(rows[0]!.text()).toContain("L / 蓝色");
    expect(rows[1]!.text()).toContain("灰色短裤");
    expect(rows[1]!.text()).toContain("M / 灰色");
    expect(wrapper.text()).toContain("找到多件商品");
  });

  it("每行显示商品名首字缩略块", () => {
    const wrapper = mount(CandidateCard, { props: { content: CONTENT } });

    const thumbs = wrapper.findAll(".candidate-thumb");
    expect(thumbs).toHaveLength(2);
    expect(thumbs[0]!.text()).toBe("蓝");
    expect(thumbs[1]!.text()).toBe("灰");
  });

  it("点击行抛出 select 事件并携带 row_id", async () => {
    const wrapper = mount(CandidateCard, { props: { content: CONTENT } });

    await wrapper.findAll("button.candidate-row")[1]!.trigger("click");

    expect(wrapper.emitted("select")).toEqual([["1001:1001-2"]]);
  });

  it("disabled 时行按钮不可点击", async () => {
    const wrapper = mount(CandidateCard, {
      props: { content: CONTENT, disabled: true },
    });

    const rows = wrapper.findAll("button.candidate-row");
    expect(rows[0]!.attributes("disabled")).toBeDefined();
    await rows[0]!.trigger("click");
    expect(wrapper.emitted("select")).toBeUndefined();
  });

  it("content 字段异常时降级为空卡片", () => {
    const wrapper = mount(CandidateCard, { props: { content: { rows: "bad" } } });

    expect(wrapper.findAll("button.candidate-row")).toHaveLength(0);
  });
});
