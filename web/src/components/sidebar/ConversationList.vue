<script setup lang="ts">
import type { ConversationSummary } from "api-types";

defineProps<{
  conversations: ConversationSummary[];
  currentId: number | null;
}>();

const emit = defineEmits<{ select: [conversationId: number] }>();

function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  return `${date.getMonth() + 1}/${date.getDate()} ${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}
</script>

<template>
  <ul class="conversation-list" data-testid="conversation-list">
    <li v-if="conversations.length === 0" class="conversation-empty">暂无会话</li>
    <li v-for="conversation in conversations" :key="conversation.conversation_id">
      <button
        type="button"
        class="conversation-item"
        :class="{ active: conversation.conversation_id === currentId }"
        :data-testid="`conversation-item-${conversation.conversation_id}`"
        @click="emit('select', conversation.conversation_id)"
      >
        <span class="conversation-title">{{ conversation.title }}</span>
        <span class="conversation-meta">
          <span class="conversation-time">{{ formatTime(conversation.last_message_at) }}</span>
          <span
            v-if="conversation.unfinished_task_count > 0"
            class="conversation-badge"
          >{{ conversation.unfinished_task_count }}</span>
        </span>
      </button>
    </li>
  </ul>
</template>
