<script setup lang="ts">
/**
 * 候选卡组件（04 §9.9.4）。
 *
 * 展示后端返回的候选行：每行是一个按钮，主信息为商品名称与商品属性（规格），
 * 辅助信息为订单号与订单状态；点击行向上抛出 `select` 事件，
 * 由对话页调用候选选择接口，组件本身不发起请求。
 */
import { computed } from "vue";

import type { CandidateRow } from "api-types";

const props = defineProps<{
  /** 消息 content 原始对象；字段缺失或类型不符时按空卡片降级。 */
  content: Record<string, unknown>;
  /** 为 true 时禁用所有行按钮（已选择或正在提交）。 */
  disabled?: boolean;
}>();

const emit = defineEmits<{
  /** 用户点击某一候选行；参数为该行的 row_id。 */
  select: [rowId: string];
}>();

/**
 * 从消息 content 中安全解析候选行。
 *
 * 只保留包含字符串 `row_id` 与 `name` 的行，避免后端字段异常时渲染出
 * 无法点击或空白按钮。
 *
 * @param content 消息的 content 原始对象。
 * @returns 合法的候选行数组；无 rows 时返回空数组。
 */
function parseRows(content: Record<string, unknown>): CandidateRow[] {
  const rawRows = content.rows;
  if (!Array.isArray(rawRows)) {
    return [];
  }
  return rawRows.filter((row): row is CandidateRow => {
    if (typeof row !== "object" || row === null) {
      return false;
    }
    const candidate = row as Record<string, unknown>;
    return (
      typeof candidate.row_id === "string" &&
      typeof candidate.name === "string"
    );
  });
}

const title = computed<string>(() =>
  typeof props.content.title === "string" && props.content.title !== ""
    ? props.content.title
    : "请选择一项",
);

const rows = computed<CandidateRow[]>(() => parseRows(props.content));

/**
 * 处理行点击：仅在未禁用时向上抛出 select 事件。
 *
 * @param rowId 被点击候选行的稳定标识。
 */
function handleSelect(rowId: string): void {
  if (props.disabled) {
    return;
  }
  emit("select", rowId);
}
</script>

<template>
  <div class="candidate-card" data-testid="candidate-card">
    <div class="candidate-card-title">{{ title }}</div>
    <div class="candidate-rows">
      <button
        v-for="row in rows"
        :key="row.row_id"
        type="button"
        class="candidate-row"
        :disabled="disabled"
        :data-row-id="row.row_id"
        @click="handleSelect(row.row_id)"
      >
        <span class="candidate-thumb" aria-hidden="true">
          {{ row.name.slice(0, 1) }}
        </span>
        <span class="candidate-row-main">
          <span class="candidate-name">{{ row.name }}</span>
          <span v-if="row.spec" class="candidate-spec">{{ row.spec }}</span>
          <span class="candidate-order">
            订单 {{ row.order_no }}
            <template v-if="row.order_status_label">
              · {{ row.order_status_label }}
            </template>
          </span>
        </span>
        <span class="candidate-arrow" aria-hidden="true">›</span>
      </button>
    </div>
  </div>
</template>
