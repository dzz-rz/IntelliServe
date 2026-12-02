<script setup lang="ts">
/**
 * 退货面单弹窗（04 §6.6 / 原型交互）。
 *
 * 展示寄回地址、收件人、运单号与条码；可关闭，也可在任务待寄回时
 * 直接点击「我已寄出」。组件不发起请求，由对话页处理事件。
 */
import type { WaybillView } from "api-types";

const props = defineProps<{
  /** 面单数据；由确认退货响应或面单接口获取。 */
  waybill: WaybillView;
  /** 是否允许点击「我已寄出」；仅退货任务状态为待寄回时为 true。 */
  canShip?: boolean;
  /** 是否正在提交寄出请求；提交期间禁用按钮。 */
  busy?: boolean;
}>();

const emit = defineEmits<{
  /** 关闭弹窗。 */
  close: [];
  /** 点击「我已寄出」。 */
  ship: [];
}>();

/** 点击「我已寄出」：请求中或不允许寄出时忽略。 */
function handleShip(): void {
  if (props.canShip && !props.busy) {
    emit("ship");
  }
}
</script>

<template>
  <div class="waybill-mask" data-testid="waybill-modal" @click.self="emit('close')">
    <div
      class="waybill-modal"
      role="dialog"
      aria-modal="true"
      aria-label="退货面单"
    >
      <div class="waybill-modal-head">
        <div>
          <h3 class="waybill-modal-title">退货面单</h3>
          <p class="waybill-modal-sub">{{ waybill.carrier }} · 模拟面单</p>
        </div>
        <button
          type="button"
          class="waybill-modal-close"
          aria-label="关闭"
          data-testid="waybill-close"
          @click="emit('close')"
        >
          ✕
        </button>
      </div>

      <div class="waybill-body">
        <div class="waybill-to">
          <span class="waybill-to-label">寄回至</span>
          <b>{{ waybill.recipient_name }}</b>
          <p>{{ waybill.return_address }}</p>
          <p>{{ waybill.recipient_phone_masked }}</p>
        </div>
        <div class="waybill-barcode-visual" aria-hidden="true" />
        <div class="waybill-code">{{ waybill.waybill_barcode }}</div>
        <div class="waybill-meta">
          <template v-if="waybill.item">
            {{ waybill.item.name }}
            <template v-if="waybill.item.spec"> · {{ waybill.item.spec }}</template>
            ·
          </template>
          订单 {{ waybill.order_no }}
        </div>
      </div>

      <p class="waybill-tip">请把商品装好交给快递员，寄出后点下方「我已寄出」。</p>
      <div class="waybill-actions">
        <button type="button" class="waybill-btn ghost" @click="emit('close')">
          稍后寄出
        </button>
        <button
          v-if="canShip"
          type="button"
          class="waybill-btn primary"
          :disabled="busy"
          data-testid="waybill-ship"
          @click="handleShip"
        >
          {{ busy ? "提交中..." : "我已寄出" }}
        </button>
      </div>
    </div>
  </div>
</template>
