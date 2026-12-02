/**
 * 鉴权 store：登录、刷新、登出与会话恢复。
 *
 * 约束（Global Constraints / Task 13）：
 * - access token 只存内存（Pinia state），绝不写 localStorage；
 * - 页面刷新后通过 refresh Cookie（HttpOnly）恢复会话；
 * - restoreSession 单飞：并发导航守卫只触发一次 refresh + /auth/me 流程。
 */
import { defineStore } from "pinia";
import { ref } from "vue";

import type { LoginData, RefreshData, UserView } from "api-types";

import { post, get, refreshAccessToken, registerAuthBridge } from "@/api/http";

export const useAuthStore = defineStore("auth", () => {
  const accessToken = ref<string | null>(null);
  const currentUser = ref<UserView | null>(null);
  let restorePromise: Promise<boolean> | null = null;

  // 向 http 层注入 token 桥接：刷新成功写入新 token，刷新失败清空凭据。
  registerAuthBridge({
    getAccessToken: () => accessToken.value,
    setAccessToken: (token) => {
      accessToken.value = token;
    },
    onAuthFailure: () => {
      accessToken.value = null;
      currentUser.value = null;
    },
  });

  async function login(username: string, password: string): Promise<void> {
    const data = await post<LoginData>("/api/v1/auth/login", { username, password });
    accessToken.value = data.access_token;
    currentUser.value = data.user;
  }

  /** 使用 refresh Cookie 换取新 access token；成功返回 true。 */
  async function refresh(): Promise<boolean> {
    return refreshAccessToken();
  }

  async function fetchMe(): Promise<void> {
    const data = await get<{ user: UserView }>("/api/v1/auth/me");
    currentUser.value = data.user;
  }

  async function logout(): Promise<void> {
    try {
      await post<null>("/api/v1/auth/logout", undefined);
    } finally {
      accessToken.value = null;
      currentUser.value = null;
    }
  }

  /** 页面刷新后的会话恢复：refresh → /auth/me；任一步失败即视为未登录。 */
  async function restoreSession(): Promise<boolean> {
    if (!restorePromise) {
      restorePromise = (async () => {
        const refreshed = await refreshAccessToken();
        if (!refreshed) {
          accessToken.value = null;
          currentUser.value = null;
          return false;
        }
        try {
          await fetchMe();
          return true;
        } catch {
          accessToken.value = null;
          currentUser.value = null;
          return false;
        }
      })().finally(() => {
        restorePromise = null;
      });
    }
    return restorePromise;
  }

  return {
    accessToken,
    currentUser,
    login,
    refresh,
    fetchMe,
    logout,
    restoreSession,
  };
});

export type AuthStore = ReturnType<typeof useAuthStore>;
export type { RefreshData };
