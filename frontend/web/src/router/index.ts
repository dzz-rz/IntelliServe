import { createRouter, createWebHistory } from "vue-router";

import { useAuthStore } from "@/stores/auth.store";
import ChatView from "@/views/ChatView.vue";
import LoginView from "@/views/LoginView.vue";

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: "/login",
      name: "login",
      component: LoginView,
      meta: { public: true },
    },
    {
      path: "/",
      name: "home",
      component: ChatView,
    },
    {
      path: "/c/:id",
      name: "chat",
      component: ChatView,
    },
    {
      path: "/:pathMatch(.*)*",
      redirect: "/",
    },
  ],
});

/**
 * 导航守卫：未携带 access token 时先尝试 refresh + /auth/me 恢复会话；
 * 恢复失败统一跳登录页，并携带 redirect 以便登录后回到原页面。
 */
router.beforeEach(async (to) => {
  if (to.matched.some((record) => record.meta.public)) {
    return true;
  }
  const auth = useAuthStore();
  if (auth.accessToken) {
    return true;
  }
  const restored = await auth.restoreSession();
  if (!restored) {
    return { name: "login", query: { redirect: to.fullPath } };
  }
  return true;
});
