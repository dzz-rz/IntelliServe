<script setup lang="ts">
import { storeToRefs } from "pinia";
import { useRouter } from "vue-router";

import ConversationList from "./ConversationList.vue";
import NewConversationButton from "./NewConversationButton.vue";
import { useAuthStore } from "@/stores/auth.store";
import { useConversationStore } from "@/stores/conversation.store";

const emit = defineEmits<{ close: [] }>();

const router = useRouter();
const auth = useAuthStore();
const store = useConversationStore();
const { list, currentId, loading } = storeToRefs(store);

async function goConversation(conversationId: number): Promise<void> {
  emit("close");
  if (conversationId !== store.currentId) {
    await router.push(`/c/${conversationId}`);
  }
}

async function handleCreate(): Promise<void> {
  emit("close");
  const conversationId = await store.createConversation();
  await router.push(`/c/${conversationId}`);
}

function handleSelect(conversationId: number): void {
  void goConversation(conversationId);
}

async function handleLogout(): Promise<void> {
  emit("close");
  store.reset();
  await auth.logout();
  await router.push({ name: "login" });
}
</script>

<template>
  <aside class="conversation-sidebar" data-testid="conversation-sidebar">
    <div class="sidebar-brand">
      <div class="avatar sm" aria-hidden="true">售</div>
      <div class="sidebar-who">
        <strong>售后助手</strong>
        <span data-testid="sidebar-user">
          {{ auth.currentUser?.display_name ?? auth.currentUser?.username ?? "" }}
        </span>
      </div>
    </div>

    <NewConversationButton :disabled="loading" @create="handleCreate" />
    <ConversationList
      :conversations="list"
      :current-id="currentId"
      @select="handleSelect"
    />

    <div class="sidebar-footer">
      <span class="sidebar-user">
        {{ auth.currentUser?.display_name ?? auth.currentUser?.username ?? "" }}
      </span>
      <button
        type="button"
        class="sidebar-logout"
        data-testid="logout-button"
        @click="handleLogout"
      >
        退出登录
      </button>
    </div>
  </aside>
</template>
