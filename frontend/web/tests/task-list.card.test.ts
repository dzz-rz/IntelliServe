/** 任务列表卡测试：渲染任务摘要、点击继续、空任务。 */
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import TaskListCard from "@/components/cards/TaskListCard.vue";

const TASK = {
  task_id: 7,
  task_type: "return",
  task_type_label: "退货",
  status: "pending_pickup",
  status_label: "待寄回",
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
  is_active: false,
};

describe("TaskListCard", () => {
  it("渲染任务摘要并可点击继续", async () => {
    const wrapper = mount(TaskListCard, {
      props: { content: { tasks: [TASK] } },
    });

    const text = wrapper.text();
    expect(text).toContain("退货");
    expect(text).toContain("待寄回");
    expect(text).toContain("1001");
    expect(text).toContain("蓝色卫衣");
    expect(text).toContain("¥199.00");

    await wrapper.get('[data-testid="task-resume-7"]').trigger("click");
    expect(wrapper.emitted("resume")?.[0]).toEqual([7]);
  });

  it("没有可恢复任务时显示空态", () => {
    const wrapper = mount(TaskListCard, {
      props: { content: { tasks: [] } },
    });

    expect(wrapper.text()).toContain("没有可恢复的任务");
    expect(wrapper.find(".task-list-row").exists()).toBe(false);
  });

  it("禁用时点击不触发 resume", async () => {
    const wrapper = mount(TaskListCard, {
      props: { content: { tasks: [TASK] }, disabled: true },
    });

    await wrapper.get('[data-testid="task-resume-7"]').trigger("click");
    expect(wrapper.emitted("resume")).toBeUndefined();
  });
});
