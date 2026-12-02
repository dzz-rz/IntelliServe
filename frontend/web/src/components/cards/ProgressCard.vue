<script setup lang="ts">
/**
 * 售后进度卡组件（04 §9.9.6）。
 *
 * 支持退货任务与直接退款任务两个变体：
 * - 退货任务展示时间轴、运单号与「查看面单 / 我已寄出」操作；
 * - 退款任务展示整单商品与退款完成状态。
 * 组件只负责展示与按钮状态，实际请求由对话页发起。
 */
import { computed } from "vue";

import type { ProductRef, ProgressTimelineItem } from "api-types";

const props = defineProps<{
  /** 消息 content 原始对象；字段缺失或类型不符时按空内容降级。 */
  content: Record<string, unknown>;
  /** 是否正在提交「我已寄出」；提交期间禁用按钮。 */
  busy?: boolean;
}>();

const emit = defineEmits<{
  /** 点击「查看面单」。 */
  viewWaybill: [];
  /** 点击「我已寄出」。 */
  ship: [];
}>();

/**
 * 从原始 content 中安全解析商品行。
 *
 * 退款任务使用 `order_items`，退货任务使用 `item`。
 *
 * @param content 消息 content 原始对象。
 * @returns 至少包含字符串 `name` 的商品行数组。
 */
function parseItems(content: Record<string, unknown>): ProductRef[] {
  const raw = Array.isArray(content.order_items) && content.order_items.length > 0
    ? content.order_items
    : content.item;
  const candidates = Array.isArray(raw) ? raw : raw === undefined ? [] : [raw];
  return candidates.filter((item): item is ProductRef => {
    if (typeof item !== "object" || item === null) {
      return false;
    }
    return typeof (item as Record<string, unknown>).name === "string";
  });
}

/**
 * 从原始 content 中安全解析时间轴节点。
 *
 * @param content 消息 content 原始对象。
 * @returns 合法的时间轴节点数组；退款任务返回空数组。
 */
function parseTimeline(content: Record<string, unknown>): ProgressTimelineItem[] {
  if (!Array.isArray(content.timeline)) {
    return [];
  }
  return content.timeline.filter((item): item is ProgressTimelineItem => {
    if (typeof item !== "object" || item === null) {
      return false;
    }
    const node = item as Record<string, unknown>;
    return typeof node.label === "string" && typeof node.state === "string";
  });
}

/**
 * 把 ISO 时间格式化为分钟级展示文本。
 *
 * @param value 原始时间字段。
 * @returns 形如 `2026-11-30 06:10`；缺失或非法时返回 `—`。
 */
function formatTime(value: unknown): string {
  if (typeof value !== "string" || value.length < 16) {
    return "—";
  }
  return value.slice(0, 16).replace("T", " ");
}

const status = computed<string>(() =>
  typeof props.content.status === "string" ? props.content.status : "",
);
const statusLabel = computed<string>(() =>
  typeof props.content.status_label === "string"
    ? props.content.status_label
    : "",
);
const taskType = computed<string>(() =>
  typeof props.content.task_type === "string" ? props.content.task_type : "",
);
const orderNo = computed<string>(() =>
  typeof props.content.order_no === "string" ? props.content.order_no : "",
);
const refundAmount = computed<string>(() =>
  typeof props.content.refund_amount === "string"
    ? props.content.refund_amount
    : "",
);
const waybillNo = computed<string>(() =>
  typeof props.content.waybill_no === "string" ? props.content.waybill_no : "",
);
const returnReasonLabel = computed<string>(() => {
  const reason = props.content.return_reason;
  if (typeof reason !== "object" || reason === null) {
    return "—";
  }
  const label = (reason as Record<string, unknown>).label;
  return typeof label === "string" ? label : "—";
});
const items = computed<ProductRef[]>(() => parseItems(props.content));
const timeline = computed<ProgressTimelineItem[]>(() =>
  parseTimeline(props.content),
);

const isReturn = computed<boolean>(() => taskType.value === "return");
const canShip = computed<boolean>(
  () => isReturn.value && status.value === "pending_pickup",
);
const showWaybill = computed<boolean>(
  () => isReturn.value && waybillNo.value !== "",
);
/** 状态样式：已退款为成功、待商家收货为信息、其余为进行中。 */
const statusKind = computed<string>(() => {
  if (status.value === "done") {
    return "ok";
  }
  if (status.value === "merchant") {
    return "info";
  }
  return "warn";
});

/** 点击「我已寄出」：仅在允许状态下抛出事件。 */
function handleShip(): void {
  if (canShip.value && !props.busy) {
    emit("ship");
  }
}
</script>

<template>
  <div class="progress-card" data-testid="progress-card">
    <div class="progress-card-header">
      <span class="progress-card-title">售后进度</span>
      <span class="progress-pill" :class="statusKind">{{ statusLabel }}</span>
    </div>

    <ol v-if="timeline.length > 0" class="progress-timeline">
      <li
        v-for="(node, index) in timeline"
        :key="node.code || index"
        class="progress-step"
        :class="node.state"
      >
        <span class="progress-dot">
          {{ node.state === "done" ? "✓" : index + 1 }}
        </span>
        <span class="progress-step-label">{{ node.label }}</span>
      </li>
    </ol>

    <div v-if="orderNo" class="progress-order">订单 {{ orderNo }}</div>
    <ul class="progress-items">
      <li v-for="item in items" :key="item.item_no" class="progress-item">
        <span class="order-item-main">
          <span class="order-item-name">{{ item.name }}</span>
          <span v-if="item.spec" class="order-item-spec">{{ item.spec }}</span>
        </span>
      </li>
    </ul>

    <dl class="progress-kv">
      <template v-if="isReturn">
        <dt>退货原因</dt>
        <dd>{{ returnReasonLabel }}</dd>
        <dt>运单号</dt>
        <dd>{{ waybillNo || "—" }}</dd>
      </template>
      <template v-else>
        <dt>售后原因</dt>
        <dd>—</dd>
      </template>
      <template v-if="refundAmount">
        <dt>退款金额</dt>
        <dd>¥{{ refundAmount }}</dd>
      </template>
      <dt>申请时间</dt>
      <dd>{{ formatTime(content.applied_at) }}</dd>
      <dt>退款时间</dt>
      <dd>{{ formatTime(content.refunded_at) }}</dd>
    </dl>

    <p v-if="status === 'merchant'" class="progress-auto-tip">
      商家收货后自动退款，请稍候。
    </p>

    <div v-if="showWaybill || canShip" class="progress-actions">
      <button
        v-if="showWaybill"
        type="button"
        class="progress-action ghost"
        data-testid="view-waybill"
        @click="emit('viewWaybill')"
      >
        查看面单
      </button>
      <button
        v-if="canShip"
        type="button"
        class="progress-action"
        :disabled="busy"
        data-testid="ship-button"
        @click="handleShip"
      >
        {{ busy ? "提交中..." : "我已寄出" }}
      </button>
    </div>
  </div>
</template>
