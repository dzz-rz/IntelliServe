<script setup lang="ts">
/**
 * 确认卡组件，同时支持 confirm_return（04 §9.9.1）与 confirm_refund（04 §9.9.2）。
 *
 * 展示订单与商品信息、退款金额、资格结论（notice）；退货卡提供原因选择和确认按钮，
 * 退款卡提供确认按钮。组件只负责选择与按钮状态，实际请求由对话页发起。
 */
import { computed, ref } from "vue";

import type { ProductRef, ReturnReasonOption } from "api-types";

const props = defineProps<{
  /** 卡片类型：confirm_return 确认退货 / confirm_refund 确认退款。 */
  cardType: string;
  /** 消息 content 原始对象；字段缺失或类型不符时按空内容降级。 */
  content: Record<string, unknown>;
  /** 是否正在提交确认请求；提交期间禁用原因与确认按钮。 */
  busy?: boolean;
  /** 任务是否已确认（依据任务状态或本地提交结果）；已确认时只展示结果。 */
  confirmed?: boolean;
}>();

const emit = defineEmits<{
  /**
   * 用户点击确认按钮。
   *
   * 退货卡携带所选原因代码；退款卡为 null。
   */
  confirm: [reason: string | null];
}>();

/**
 * 从原始 content 中安全解析需要展示的商品行。
 *
 * 确认退货卡的 `item` 是单个商品；确认退款卡的 `items` 是订单全部商品。
 *
 * @param content 消息 content 原始对象。
 * @param cardType 卡片类型。
 * @returns 至少包含字符串 `name` 的商品行数组。
 */
function parseItems(content: Record<string, unknown>, cardType: string): ProductRef[] {
  const raw = cardType === "confirm_return" ? content.item : content.items;
  const candidates = Array.isArray(raw) ? raw : raw === undefined ? [] : [raw];
  return candidates.filter((item): item is ProductRef => {
    if (typeof item !== "object" || item === null) {
      return false;
    }
    return typeof (item as Record<string, unknown>).name === "string";
  });
}

/**
 * 从原始 content 中安全解析退货原因选项。
 *
 * @param content 消息 content 原始对象。
 * @returns 至少包含字符串 `code` 与 `label` 的原因选项数组。
 */
function parseReasons(content: Record<string, unknown>): ReturnReasonOption[] {
  const raw = content.return_reason_options;
  if (!Array.isArray(raw)) {
    return [];
  }
  return raw.filter((option): option is ReturnReasonOption => {
    if (typeof option !== "object" || option === null) {
      return false;
    }
    const item = option as Record<string, unknown>;
    return typeof item.code === "string" && typeof item.label === "string";
  });
}

/** 当前选中的退货原因代码；空字符串表示尚未选择。 */
const selectedReason = ref("");

const title = computed<string>(() =>
  props.cardType === "confirm_refund" ? "确认退款" : "确认退货",
);
const orderNo = computed<string>(() =>
  typeof props.content.order_no === "string" ? props.content.order_no : "",
);
const statusLabel = computed<string>(() =>
  typeof props.content.order_status_label === "string"
    ? props.content.order_status_label
    : "",
);
const refundAmount = computed<string>(() =>
  typeof props.content.refund_amount === "string"
    ? props.content.refund_amount
    : "",
);
const notice = computed<string>(() =>
  typeof props.content.notice === "string" ? props.content.notice : "",
);
const items = computed<ProductRef[]>(() =>
  parseItems(props.content, props.cardType),
);
const returnReasons = computed<ReturnReasonOption[]>(() =>
  props.cardType === "confirm_return" ? parseReasons(props.content) : [],
);

/** 是否允许提交：已确认/提交中禁用；退货卡必须选择原因（无选项时按无理由处理）。 */
const canConfirm = computed<boolean>(() => {
  if (props.busy || props.confirmed) {
    return false;
  }
  if (
    props.cardType === "confirm_return" &&
    returnReasons.value.length > 0 &&
    selectedReason.value === ""
  ) {
    return false;
  }
  return true;
});

/** 点击确认：退货卡传所选原因（缺省 no_reason），退款卡传 null。 */
function handleConfirm(): void {
  if (!canConfirm.value) {
    return;
  }
  emit(
    "confirm",
    props.cardType === "confirm_return"
      ? selectedReason.value || "no_reason"
      : null,
  );
}
</script>

<template>
  <div class="confirm-card" data-testid="confirm-card">
    <div class="confirm-card-header">
      <span class="confirm-card-title">{{ title }}</span>
      <span v-if="statusLabel" class="confirm-card-status">{{ statusLabel }}</span>
    </div>
    <div v-if="orderNo" class="confirm-card-order">订单 {{ orderNo }}</div>
    <ul class="confirm-card-items">
      <li v-for="item in items" :key="item.item_no" class="confirm-card-item">
        <span class="order-item-main">
          <span class="order-item-name">{{ item.name }}</span>
          <span v-if="item.spec" class="order-item-spec">{{ item.spec }}</span>
        </span>
      </li>
    </ul>
    <div v-if="refundAmount" class="confirm-card-amount">
      退款金额 <b>¥{{ refundAmount }}</b>
    </div>
    <div v-if="notice" class="confirm-card-notice">{{ notice }}</div>

    <div v-if="returnReasons.length > 0" class="confirm-card-reasons">
      <div class="confirm-card-reasons-label">请选择退货原因</div>
      <div class="confirm-card-reason-options">
        <button
          v-for="option in returnReasons"
          :key="option.code"
          type="button"
          class="reason-option"
          :class="{ selected: selectedReason === option.code }"
          :disabled="busy || confirmed"
          @click="selectedReason = option.code"
        >
          {{ option.label }}
        </button>
      </div>
    </div>

    <div class="confirm-card-actions">
      <span v-if="confirmed" class="confirm-card-done" data-testid="confirm-done">
        ✓ 已确认
      </span>
      <button
        v-else
        type="button"
        class="confirm-button"
        :disabled="!canConfirm"
        data-testid="confirm-button"
        @click="handleConfirm"
      >
        {{ busy ? "提交中..." : title }}
      </button>
    </div>
  </div>
</template>
