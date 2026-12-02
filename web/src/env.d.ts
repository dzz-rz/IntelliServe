/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** 是否在登录页展示演示账号快捷填入；默认仅在开发环境展示。 */
  readonly VITE_DEMO_MODE?: string;
}

declare module "*.vue" {
  import type { DefineComponent } from "vue";

  const component: DefineComponent<Record<string, unknown>, Record<string, unknown>, unknown>;
  export default component;
}
