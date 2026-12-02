/** 登录页组件测试：演示账号一键填入与基础字段。 */
import { beforeEach, describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";

import LoginView from "@/views/LoginView.vue";

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/login", name: "login", component: LoginView },
      { path: "/", name: "home", component: { template: "<div />" } },
    ],
  });
}

beforeEach(() => {
  setActivePinia(createPinia());
});

describe("LoginView", () => {
  it("点击演示账号填入用户名和密码", async () => {
    const router = makeRouter();
    await router.push("/login");
    await router.isReady();

    const wrapper = mount(LoginView, {
      global: { plugins: [createPinia(), router] },
    });

    await wrapper.get('[data-testid="demo-fill-demo1"]').trigger("click");

    expect(
      (wrapper.get('[data-testid="login-username"]').element as HTMLInputElement)
        .value,
    ).toBe("demo1");
    expect(
      (wrapper.get('[data-testid="login-password"]').element as HTMLInputElement)
        .value,
    ).toBe("demo1234");
  });
});
