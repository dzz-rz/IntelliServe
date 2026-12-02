<script setup lang="ts">
/**
 * 三栏工作区骨架：会话侧栏 ｜ 对话 ｜ 我的订单。
 *
 * 桌面端三栏并排；窄屏时左右两栏变为抽屉。左右抽屉互斥，遮罩只渲染一个。
 */
import { computed, onMounted, onUnmounted } from "vue";

const props = defineProps<{
  /** 左栏抽屉是否打开；桌面端该状态不影响布局。 */
  sidebarOpen: boolean;
  /** 右栏抽屉是否打开；仅 1100–1279px 使用。 */
  panelOpen: boolean;
  /** 桌面端是否收起右栏；≥1280px 生效。 */
  panelCollapsed: boolean;
}>();

const emit = defineEmits<{
  /** 请求关闭左栏抽屉。 */
  closeSidebar: [];
  /** 请求关闭右栏抽屉。 */
  closePanel: [];
}>();

/** 是否渲染遮罩：任一侧抽屉打开时只渲染一个。 */
const showMask = computed<boolean>(() => props.sidebarOpen || props.panelOpen);

/** 点击遮罩：优先关闭当前打开的抽屉。 */
function handleMaskClick(): void {
  if (props.sidebarOpen) {
    emit("closeSidebar");
    return;
  }
  if (props.panelOpen) {
    emit("closePanel");
  }
}

/**
 * Esc 关闭当前抽屉。
 *
 * @param event 键盘事件。
 */
function handleKeydown(event: KeyboardEvent): void {
  if (event.key !== "Escape") {
    return;
  }
  if (props.sidebarOpen) {
    emit("closeSidebar");
  } else if (props.panelOpen) {
    emit("closePanel");
  }
}

onMounted(() => {
  window.addEventListener("keydown", handleKeydown);
});

onUnmounted(() => {
  window.removeEventListener("keydown", handleKeydown);
});
</script>

<template>
  <div
    class="workspace"
    :class="{
      'sidebar-open': sidebarOpen,
      'panel-open': panelOpen,
      'panel-collapsed': panelCollapsed,
    }"
  >
    <div class="sidebar-layer">
      <slot name="sidebar" />
    </div>

    <slot />

    <aside class="panel-layer">
      <slot name="panel" />
    </aside>

    <div
      v-if="showMask"
      class="drawer-mask"
      data-testid="drawer-mask"
      @click="handleMaskClick"
    />
  </div>
</template>
