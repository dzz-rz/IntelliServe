<script setup lang="ts">
// 「新建会话」按钮；业务动作由父组件注入。
defineProps<{ disabled?: boolean }>();

const emit = defineEmits<{ create: [] }>();
</script>

<template>
  <button
    type="button"
    class="new-conversation-button"
    :disabled="disabled"
    data-testid="new-conversation"
    @click="emit('create')"
  >
    ＋ 新建会话
  </button>
</template>
