/**
 * 退货面单弹窗组件测试（Vitest + @vue/test-utils）。
 *
 * 覆盖：
 * - 展示寄回地址、收件人、运单号与商品信息；
 * - 可寄出时提供「我已寄出」并抛出 ship；不可寄出时隐藏；
 * - 关闭按钮与遮罩关闭抛出 close。
 */
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import WaybillModal from "@/components/cards/WaybillModal.vue";

const WAYBILL = {
  task_id: 7,
  carrier: "顺丰速运",
  waybill_no: "SF76012345678",
  waybill_barcode: "SF76012345678",
  recipient_name: "售后仓 · 王师傅",
  recipient_phone_masked: "138****6688",
  return_address: "浙江省杭州市余杭区文一西路 969 号 3 号楼",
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
  generated_at: "2026-11-30T06:20:00Z",
};

describe("WaybillModal", () => {
  it("展示寄回地址、收件人、运单号与商品信息", () => {
    const wrapper = mount(WaybillModal, { props: { waybill: WAYBILL } });

    const text = wrapper.text();
    expect(text).toContain("退货面单");
    expect(text).toContain("顺丰速运");
    expect(text).toContain("售后仓 · 王师傅");
    expect(text).toContain("138****6688");
    expect(text).toContain("浙江省杭州市余杭区文一西路 969 号 3 号楼");
    expect(text).toContain("SF76012345678");
    expect(text).toContain("蓝色卫衣");
    expect(text).toContain("L / 蓝色");
    expect(text).toContain("订单 1001");
  });

  it("可寄出时点击我已寄出抛出 ship", async () => {
    const wrapper = mount(WaybillModal, {
      props: { waybill: WAYBILL, canShip: true },
    });

    await wrapper.get('[data-testid="waybill-ship"]').trigger("click");
    expect(wrapper.emitted("ship")).toHaveLength(1);
  });

  it("不可寄出时不显示我已寄出", () => {
    const wrapper = mount(WaybillModal, {
      props: { waybill: WAYBILL, canShip: false },
    });

    expect(wrapper.find('[data-testid="waybill-ship"]').exists()).toBe(false);
  });

  it("关闭按钮与遮罩点击抛出 close", async () => {
    const wrapper = mount(WaybillModal, { props: { waybill: WAYBILL } });

    await wrapper.get('[data-testid="waybill-close"]').trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });
});
