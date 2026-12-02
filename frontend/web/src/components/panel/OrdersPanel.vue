<script setup lang="ts">
/**
 * 右栏「我的订单」：展示当前用户订单摘要，点选后由对话页发送查询文本。
 *
 * 组件只负责展示与发事件，不直接请求接口；加载、分页与刷新状态由 orders store 提供。
 */
import { computed } from "vue";

import type { OrderListItem } from "api-types";

const props = defineProps<{
  /** 已加载的订单列表。 */
  items: OrderListItem[];
  /** 当前用户订单总数；用于数量徽标与「已加载/总数」展示。 */
  total: number;
  /** 首屏或加载更多请求进行中。 */
  loading: boolean;
  /** 后台刷新进行中；不展示整块骨架屏。 */
  refreshing: boolean;
  /** 最近一次请求失败的展示文案；空字符串表示无错误。 */
  error: string;
  /** 是否还有下一页。 */
  hasMore: boolean;
  /** 发送中或候选选择中时禁用订单行，避免重复发送。 */
  disabled: boolean;
}>();

const emit = defineEmits<{
  /** 点选一条订单，参数为订单号。 */
  query: [orderNo: string];
  /** 请求加载下一页。 */
  loadMore: [];
  /** 请求重试首屏加载。 */
  retry: [];
}>();

/** 是否展示整块骨架屏：仅首屏无数据时展示。 */
const showSkeleton = computed<boolean>(
  () => props.loading && props.items.length === 0,
);

/**
 * 生成订单商品摘要。
 *
 * 最多展示前 2 个商品名；商品总数超过 2 时追加「等 N 件」。
 *
 * @param order 当前订单。
 * @returns 可直接渲染的摘要文本。
 */
function itemSummary(order: OrderListItem): string {
  const names = order.items.map((item) => item.name);
  if (names.length === 0) {
    return "暂无商品";
  }
  const visible = names.slice(0, 2).join("、");
  return order.item_count > 2 ? `${visible} 等 ${order.item_count} 件` : visible;
}

/**
 * 判断订单是否已全部退款。
 *
 * 订单状态为 refunded，或所有商品售后状态均为 refunded 时视为已退款；
 * 使用接口返回的完整 items，而不是截断后的展示摘要。
 *
 * @param order 当前订单。
 * @returns true 表示订单应置灰/删除线。
 */
function isRefunded(order: OrderListItem): boolean {
  if (order.order_status === "refunded") {
    return true;
  }
  return (
    order.items.length > 0 &&
    order.items.every((item) => item.after_sales_status === "refunded")
  );
}

/**
 * 订单状态样式类。
 *
 * @param order 当前订单。
 * @returns `ok` / `info` / `warn` / `muted` 之一。
 */
function statusKind(order: OrderListItem): string {
  if (order.order_status === "refunded") {
    return "ok";
  }
  if (order.order_status === "cancelled") {
    return "muted";
  }
  if (order.order_status === "pending_payment") {
    return "warn";
  }
  if (order.order_status === "signed" || order.order_status === "completed") {
    return "ok";
  }
  return "info";
}

/**
 * 点选订单行；禁用时忽略。
 *
 * @param orderNo 订单号。
 */
function handleQuery(orderNo: string): void {
  if (props.disabled) {
    return;
  }
  emit("query", orderNo);
}
</script>

<template>
  <section class="orders-panel" data-testid="orders-panel">
    <header class="orders-head">
      <div>
        <h2>我的订单</h2>
        <p class="orders-sub">点一条订单，相当于顾客说「查一下订单 XXXX」</p>
      </div>
      <span class="orders-count">
        {{ items.length }}<template v-if="total > items.length">/{{ total }}</template>
      </span>
    </header>

    <div v-if="showSkeleton" class="orders-skeleton" data-testid="orders-loading">
      <span v-for="index in 5" :key="index" class="orders-skeleton-row" />
    </div>

    <div v-else-if="error && items.length === 0" class="orders-error" data-testid="orders-error">
      <p>{{ error }}</p>
      <button type="button" class="orders-retry" data-testid="orders-retry" @click="emit('retry')">
        重试
      </button>
    </div>

    <p v-else-if="items.length === 0" class="orders-empty">暂无订单</p>

    <div v-else class="orders-list">
      <button
        v-for="order in items"
        :key="order.order_no"
        type="button"
        class="order-row"
        :class="{ 'is-refunded': isRefunded(order) }"
        :disabled="disabled"
        :data-testid="`order-row-${order.order_no}`"
        @click="handleQuery(order.order_no)"
      >
        <span class="order-row-top">
          <span class="order-no">订单 {{ order.order_no }}</span>
          <span class="order-status" :class="statusKind(order)">
            {{ order.order_status_label }}
          </span>
        </span>
        <span class="order-row-main">{{ itemSummary(order) }}</span>
        <span class="order-row-foot">
          <span class="order-paid">¥{{ order.total_paid }}</span>
          <span v-if="refreshing" class="orders-refreshing">刷新中…</span>
        </span>
      </button>

      <p v-if="error" class="orders-error inline" data-testid="orders-error-inline">
        {{ error }}
      </p>

      <button
        v-if="hasMore"
        type="button"
        class="orders-more"
        data-testid="orders-load-more"
        :disabled="loading || refreshing"
        @click="emit('loadMore')"
      >
        {{ loading ? "加载中…" : "加载更多" }}
      </button>
    </div>
  </section>
</template>
