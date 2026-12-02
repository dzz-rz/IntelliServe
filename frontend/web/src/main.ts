import { createApp } from "vue";
import { createPinia } from "pinia";

import App from "./App.vue";
import { router } from "./router";
import "./styles/tokens.css";
import "./styles/main.css";
import "./styles/workspace.css";
import "./styles/cards.css";

const app = createApp(App);

// Pinia 必须先于 router 安装：路由守卫里会使用 auth store 做会话恢复。
app.use(createPinia());
app.use(router);

app.mount("#app");
