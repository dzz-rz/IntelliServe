<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute, useRouter } from "vue-router";

import { useAuthStore } from "@/stores/auth.store";

const auth = useAuthStore();
const router = useRouter();
const route = useRoute();

/** 是否展示演示账号快捷填入；生产环境默认关闭，避免暴露演示凭据。 */
const SHOW_DEMO_ACCOUNTS =
  import.meta.env.DEV || import.meta.env.VITE_DEMO_MODE === "true";

const username = ref("");
const password = ref("");
const errorMessage = ref("");
const submitting = ref(false);

const redirectTarget = computed(() => {
  const target = route.query.redirect;
  return typeof target === "string" && target.startsWith("/") ? target : "/";
});

/**
 * 填入演示账号，便于本地与演示环境快速登录。
 *
 * @param name 演示账号登录名，如 demo1。
 */
function fillDemo(name: string): void {
  username.value = name;
  password.value = "demo1234";
  errorMessage.value = "";
}

async function submit(): Promise<void> {
  if (submitting.value) {
    return;
  }
  errorMessage.value = "";
  submitting.value = true;
  try {
    await auth.login(username.value.trim(), password.value);
    await router.replace(redirectTarget.value);
  } catch (error) {
    errorMessage.value =
      error instanceof Error ? error.message : "登录失败，请重试";
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-card">
      <div class="login-brand">
        <div class="login-avatar" aria-hidden="true">售</div>
        <div>
          <h1 class="login-title">售后助手</h1>
          <p class="login-subtitle">演示环境 · 请登录</p>
        </div>
      </div>

      <form class="login-form" @submit.prevent="submit">
        <label class="field">
          <span class="field-label">用户名</span>
          <input
            v-model="username"
            type="text"
            name="username"
            autocomplete="username"
            placeholder="demo1"
            data-testid="login-username"
          />
        </label>
        <label class="field">
          <span class="field-label">密码</span>
          <input
            v-model="password"
            type="password"
            name="password"
            autocomplete="current-password"
            placeholder="demo1234"
            data-testid="login-password"
          />
        </label>
        <p v-if="errorMessage" class="login-error" data-testid="login-error">
          {{ errorMessage }}
        </p>
        <button
          type="submit"
          class="login-submit"
          :disabled="submitting || !username || !password"
          data-testid="login-submit"
        >
          {{ submitting ? "登录中…" : "登录" }}
        </button>
      </form>

      <div v-if="SHOW_DEMO_ACCOUNTS" class="login-quick">
        <span class="login-quick-title">演示账号（不开放注册）</span>
        <button
          type="button"
          class="login-quick-btn"
          data-testid="demo-fill-demo1"
          @click="fillDemo('demo1')"
        >
          填入 demo1
        </button>
        <button
          type="button"
          class="login-quick-btn"
          data-testid="demo-fill-demo2"
          @click="fillDemo('demo2')"
        >
          填入 demo2
        </button>
      </div>

      <p class="login-note">
        demo1 可见订单 1001 / 1002 / 1003 / 1005 / 1010；demo2 可见
        1004 / 1006 / 1007 / 1008 / 1009。
      </p>
    </div>
  </div>
</template>
