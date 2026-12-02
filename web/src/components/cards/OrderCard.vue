<script setup lang="ts">
/**
 * 订单卡组件（04 §9.9.3）。
 *
 * 展示查询候选点选后返回的订单信息：订单号、状态、实付、商品行与物流信息。
 * 组件只负责展示，不发起请求。
 */
import { computed } from "vue";

import type { OrderCardItem, OrderLogistics } from "api-types";

const props = defineProps<{
  /** 消息 content 原始对象；字段缺失或类型不符时按空卡片降级。 */
  content: Record<string, unknown>;
}>();

/**
 * 从原始 content 中安全解析订单商品行。
 *
 * @param content 消息 content 原始对象。
 * @returns 至少包含字符串 `name` 的商品行数组；无 items 时返回空数组。
 */
function parseItems(content: Record<string, unknown>): OrderCardItem[] {
  const rawItems = content.items;
  if (!Array.isArray(rawItems)) {
    return [];
  }
  return rawItems.filter((item): item is OrderCardItem => {
    if (typeof item !== "object" || item === null) {
      return false;
    }
    return typeof (item as Record<string, unknown>).name === "string";
  });
}

/**
 * 从原始 content 中解析物流信息。
 *
 * @param content 消息 content 原始对象。
 * @returns 结构合法的物流对象；无物流时返回 null。
 */
function parseLogistics(
  content: Record<string, unknown>,
): OrderLogistics | null {
  const raw = content.logistics;
  if (typeof raw !== "object" || raw === null) {
    return null;
  }
  const logistics = raw as Record<string, unknown>;
  if (typeof logistics.carrier !== "string") {
    return null;
  }
  return logistics as unknown as OrderLogistics;
}

const orderNo = computed<string>(() =>
  typeof props.content.order_no === "string" ? props.content.order_no : "",
);
const statusLabel = computed<string>(() =>
  typeof props.content.order_status_label === "string"
    ? props.content.order_status_label
    : "",
);
const totalPaid = computed<string>(() =>
  typeof props.content.total_paid === "string" ? props.content.total_paid : "",
);
const createdDate = computed<string>(() => {
  const raw = props.content.created_at;
  return typeof raw === "string" && raw.length >= 10 ? raw.slice(0, 10) : "";
});
const items = computed<OrderCardItem[]>(() => parseItems(props.content));
const logistics = computed<OrderLogistics | null>(() =>
  parseLogistics(props.content),
);
</script>

<template>
  <div class="order-card" data-testid="order-card">
    <div class="order-card-header">
      <span class="order-card-no">订单 {{ orderNo }}</span>
      <span v-if="statusLabel" class="order-card-status">{{ statusLabel }}</span>
    </div>
    <div class="order-card-meta">
      <span v-if="totalPaid">实付 ¥{{ totalPaid }}</span>
      <span v-if="createdDate">下单时间 {{ createdDate }}</span>
    </div>
    <ul class="order-card-items">
      <li v-for="item in items" :key="item.item_no" class="order-card-item">
        <span class="order-item-main">
          <span class="order-item-name">{{ item.name }}</span>
          <span v-if="item.spec" class="order-item-spec">{{ item.spec }}</span>
        </span>
        <span class="order-item-amount">¥{{ item.paid_amount }}</span>
      </li>
    </ul>
    <div v-if="logistics" class="order-card-logistics">
      <div class="order-logistics-line">
        {{ logistics.carrier }} · {{ logistics.tracking_no }}
      </div>
      <div class="order-logistics-node">{{ logistics.latest_node }}</div>
    </div>
    <div v-else class="order-card-logistics empty">暂无物流信息</div>
  </div>
</template>
