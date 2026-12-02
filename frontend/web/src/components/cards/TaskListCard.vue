<script setup lang="ts">
/**
 * 任务列表卡组件：恢复多个挂起任务时，由后端返回可继续的任务列表。
 *
 * 组件只负责展示与抛事件，实际恢复请求由对话页发起。
 */
import { computed } from "vue";

import type { ProductRef } from "api-types";

/** 任务列表卡中的单个任务；字段与 04 §9.9.5 对齐，缺失时安全降级。 */
interface TaskListItem {
  /** 任务主键；点击「继续」时回传。 */
  task_id: number;
  task_type_label?: string;
  status_label?: string;
  order_no?: string;
  item?: ProductRef | null;
  order_items?: ProductRef[];
  refund_amount?: string;
}

const props = defineProps<{
  /** 消息 content 原始对象；字段缺失时按空卡片降级。 */
  content: Record<string, unknown>;
  /** 恢复请求提交中时禁用「继续」按钮。 */
  disabled?: boolean;
}>();

const emit = defineEmits<{
  /** 点击某个任务的「继续」；参数为任务主键。 */
  resume: [taskId: number];
}>();

/** 解析 `content.tasks`；只保留包含数字 task_id 的任务。 */
const tasks = computed<TaskListItem[]>(() => {
  const raw = props.content.tasks;
  if (!Array.isArray(raw)) {
    return [];
  }
  return raw.filter((task): task is TaskListItem => {
    if (typeof task !== "object" || task === null) {
      return false;
    }
    return typeof (task as Record<string, unknown>).task_id === "number";
  });
});

/**
 * 生成任务商品摘要：退货任务用 item，退款任务用 order_items。
 *
 * @param task 当前任务。
 * @returns 商品名摘要；无商品时返回「整单商品」。
 */
function productLabel(task: TaskListItem): string {
  const names = task.item
    ? [task.item.name]
    : (task.order_items ?? []).map((item) => item.name);
  if (names.length === 0) {
    return "整单商品";
  }
  return names.slice(0, 2).join("、");
}

/**
 * 点击「继续」；禁用时忽略。
 *
 * @param taskId 任务主键。
 */
function handleResume(taskId: number): void {
  if (props.disabled) {
    return;
  }
  emit("resume", taskId);
}
</script>

<template>
  <div class="task-list-card" data-testid="task-list-card">
    <div class="task-list-title">请选择要继续的任务</div>
    <p v-if="tasks.length === 0" class="task-list-empty">没有可恢复的任务</p>
    <div v-else class="task-list-rows">
      <div
        v-for="task in tasks"
        :key="task.task_id"
        class="task-list-row"
      >
        <div class="task-list-main">
          <span class="task-list-head">
            <b>{{ task.task_type_label ?? "售后任务" }}</b>
            <span class="task-list-status">{{ task.status_label ?? "" }}</span>
          </span>
          <span class="task-list-meta">
            订单 {{ task.order_no ?? "—" }} · {{ productLabel(task) }}
          </span>
          <span class="task-list-amount">
            退款金额 ¥{{ task.refund_amount ?? "0.00" }}
          </span>
        </div>
        <button
          type="button"
          class="task-list-resume"
          :disabled="disabled"
          :data-testid="`task-resume-${task.task_id}`"
          @click="handleResume(task.task_id)"
        >
          继续
        </button>
      </div>
    </div>
  </div>
</template>
