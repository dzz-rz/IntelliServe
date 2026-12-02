<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import type { CommandResult, MessageView, WaybillView } from "api-types";

import { ConversationEventsClient } from "@/api/sse";

import CandidateCard from "@/components/cards/CandidateCard.vue";
import ConfirmCard from "@/components/cards/ConfirmCard.vue";
import OrderCard from "@/components/cards/OrderCard.vue";
import ProgressCard from "@/components/cards/ProgressCard.vue";
import TaskListCard from "@/components/cards/TaskListCard.vue";
import WaybillModal from "@/components/cards/WaybillModal.vue";
import WorkspaceShell from "@/components/layout/WorkspaceShell.vue";
import OrdersPanel from "@/components/panel/OrdersPanel.vue";
import ConversationSidebar from "@/components/sidebar/ConversationSidebar.vue";
import { useAuthStore } from "@/stores/auth.store";
import { useConversationStore } from "@/stores/conversation.store";
import { useOrdersStore } from "@/stores/orders.store";

const WELCOME_TEXT =
  "您好，我是售后助手。您可以告诉我订单号或商品名称，也可以直接描述您遇到的问题，例如「我要退蓝色卫衣」「订单 1005 到哪了」。";

const route = useRoute();
const router = useRouter();
const store = useConversationStore();
const auth = useAuthStore();
const orders = useOrdersStore();

/** 左栏抽屉是否打开；仅窄屏使用。 */
const sidebarOpen = ref(false);
/** 右栏抽屉是否打开；仅 1100–1279px 使用。 */
const panelOpen = ref(false);
/** 桌面端是否收起右栏；仅 ≥1280px 使用。 */
const panelCollapsed = ref(false);
const draft = ref("");
const sending = ref(false);
const sendError = ref("");
const bootstrapping = ref(true);
/** 是否正在提交候选行选择；仅提交期间临时禁用按钮，避免重复请求。 */
const selecting = ref(false);
/** 正在提交确认请求的任务主键；null 表示没有进行中的任务操作。 */
const confirmingTaskId = ref<number | null>(null);
/** 本次会话中已成功确认的任务主键，用于立即锁定确认卡。 */
const confirmedTaskIds = ref<number[]>([]);
/** 当前打开的面单；null 表示弹窗关闭。 */
const activeWaybill = ref<WaybillView | null>(null);
/** 正在提交「我已寄出」的任务主键。 */
const shippingTaskId = ref<number | null>(null);
/** 等待期间的提示文案；默认思考中，售后请求改为查询具体政策。 */
const pendingHint = ref("正在思考中...");
/** 消息滚动容器；用于新消息与恢复定位后滚到底。 */
const chatLogRef = ref<HTMLElement | null>(null);
/** 需要高亮的恢复目标消息；null 表示没有高亮。 */
const focusMessageId = ref<number | null>(null);
/** 非阻塞提示文案；例如恢复目标超出回溯上限。 */
const notice = ref("");
/** 是否正在提交任务恢复请求；提交期间禁用任务卡按钮。 */
const resuming = ref(false);
let focusTimer: number | null = null;
let noticeTimer: number | null = null;

const currentUserName = computed<string>(
  () =>
    auth.currentUser?.display_name ?? auth.currentUser?.username ?? "当前用户",
);

/** 售后类关键词，仅用于挑选等待提示文案，不参与业务意图判断。 */
const AFTER_SALES_HINT_PATTERN = /退|退款|退货|售后|换货/;

/**
 * 根据用户输入选择等待提示文案。
 *
 * 意图识别仍由服务端负责；这里只决定“正在...”气泡显示什么，
 * 让售后请求在等待资格判断时给顾客“正在查询政策”的预期。
 *
 * @param text 用户提交的文本。
 * @returns 等待提示文案。
 */
function hintForText(text: string): string {
  return AFTER_SALES_HINT_PATTERN.test(text)
    ? "正在查询具体政策..."
    : "正在思考中...";
}

const conversationIdParam = computed<number | null>(() => {
  const raw = route.params.id;
  if (typeof raw !== "string" || raw === "") {
    return null;
  }
  const parsed = Number.parseInt(raw, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
});

/** 尚未实现专用组件的卡片类型渲染占位文本。 */
function cardPlaceholder(message: MessageView): string {
  return `【${message.card_type ?? "卡片"}】`;
}

/**
 * 读取卡片消息绑定的任务主键。
 *
 * @param message 卡片消息。
 * @returns 正整数任务主键；卡片未绑定任务时返回 null。
 */
function cardTaskId(message: MessageView): number | null {
  const raw = message.content?.task_id;
  return typeof raw === "number" && Number.isFinite(raw) ? raw : null;
}

/**
 * 判断确认卡所属任务是否已确认，已确认时不能再提交。
 *
 * 依据依次为：本次本地提交成功、任务快照状态已离开 confirm、
 * 当前会话已存在同任务的进度卡（确认后必然生成）。
 *
 * @param taskId 任务主键。
 * @returns true 表示确认卡应展示为「已确认」。
 */
function isTaskConfirmed(taskId: number | null): boolean {
  if (taskId === null) {
    return false;
  }
  if (confirmedTaskIds.value.includes(taskId)) {
    return true;
  }
  const task = store.tasks.find((item) => item.task_id === taskId);
  if (task !== undefined && task.status !== "confirm") {
    return true;
  }
  return store.messages.some(
    (message) => message.task_id === taskId && message.card_type === "progress",
  );
}

/**
 * 处理确认退货 / 确认退款。
 *
 * 退货卡必须携带原因；请求成功后本地锁定该确认卡，
 * 错误（如任务已超时取消、未激活）展示在输入框上方。
 *
 * @param message 被操作的确认卡消息。
 * @param reason 退货原因代码；退款卡为 null。
 */
async function confirmTask(
  message: MessageView,
  reason: string | null,
): Promise<void> {
  const taskId = cardTaskId(message);
  if (taskId === null || confirmingTaskId.value !== null) {
    return;
  }
  confirmingTaskId.value = taskId;
  sendError.value = "";
  try {
    if (message.card_type === "confirm_return") {
      const result = await store.confirmReturn(taskId, reason ?? "no_reason");
      // 确认退货后立即弹出面单（04 §6.3 业务规则 5）
      if (result.waybill !== null) {
        activeWaybill.value = result.waybill;
      }
    } else {
      await store.confirmRefund(taskId);
      // 直接退款会立即把订单置为已退款，右栏同步刷新。
      void orders.refresh();
    }
    confirmedTaskIds.value = [...confirmedTaskIds.value, taskId];
  } catch (error) {
    sendError.value =
      error instanceof Error ? error.message : "确认失败，请重试";
  } finally {
    confirmingTaskId.value = null;
  }
}

/**
 * 打开指定任务的退货面单。
 *
 * @param taskId 退货任务主键；为空时忽略。
 */
async function openWaybill(taskId: number | null): Promise<void> {
  if (taskId === null) {
    return;
  }
  sendError.value = "";
  try {
    activeWaybill.value = await store.fetchWaybill(taskId);
  } catch (error) {
    sendError.value =
      error instanceof Error ? error.message : "面单加载失败，请重试";
  }
}

/**
 * 顾客点「我已寄出」：任务进入待商家收货，关闭面单弹窗。
 *
 * @param taskId 退货任务主键；为空时忽略。
 */
async function shipTask(taskId: number | null): Promise<void> {
  if (taskId === null || shippingTaskId.value !== null) {
    return;
  }
  shippingTaskId.value = taskId;
  sendError.value = "";
  try {
    await store.shipTask(taskId);
    activeWaybill.value = null;
  } catch (error) {
    sendError.value =
      error instanceof Error ? error.message : "提交失败，请重试";
  } finally {
    shippingTaskId.value = null;
  }
}

/** 当前面单对应任务是否处于待寄回状态；决定面单弹窗是否显示「我已寄出」。 */
const waybillCanShip = computed<boolean>(() => {
  if (activeWaybill.value === null) {
    return false;
  }
  const task = store.tasks.find(
    (item) => item.task_id === activeWaybill.value!.task_id,
  );
  return task?.status === "pending_pickup";
});

/**
 * 处理候选卡行选择。
 *
 * 调用候选选择接口后由后端追加一条回显用户消息以及后续卡片
 * （查询模式出订单卡、售后模式继续建任务）；候选卡选择后仍可再次点击。
 *
 * @param message 被点击行所在的候选卡消息。
 * @param rowId 被点击候选行的稳定标识。
 */
async function selectCandidate(message: MessageView, rowId: string): Promise<void> {
  if (selecting.value) {
    return;
  }
  const mode = message.content?.mode;
  pendingHint.value =
    mode === "after_sales" ? "正在查询具体政策..." : "正在查询订单信息...";
  selecting.value = true;
  sendError.value = "";
  try {
    await store.sendSelection(message.message_id, rowId);
    await scrollToBottom();
  } catch (error) {
    sendError.value =
      error instanceof Error ? error.message : "选择失败，请重试";
  } finally {
    selecting.value = false;
  }
}

/** 会话不存在或越权（404）时回退到当前用户的有效会话，不暴露资源存在性。 */
async function openConversationSafely(conversationId: number): Promise<void> {
  try {
    await store.openConversation(conversationId);
  } catch {
    if (store.currentId !== null && store.currentId !== conversationId) {
      await router.replace(`/c/${store.currentId}`);
    } else {
      const recovered = await store.ensureInitialConversation();
      if (conversationIdParam.value === null || conversationIdParam.value !== recovered) {
        await router.replace(`/c/${recovered}`);
      }
    }
  }
}

async function openTargetConversation(): Promise<void> {
  const target = conversationIdParam.value;
  if (target !== null) {
    if (target !== store.currentId) {
      await openConversationSafely(target);
    }
  } else {
    const created = await store.ensureInitialConversation();
    // 用 replace 对齐 URL，避免产生多余历史记录；watch 会因 id 相同而跳过。
    if (conversationIdParam.value === null) {
      await router.replace(`/c/${created}`);
    }
  }
}

onMounted(async () => {
  try {
    await store.loadConversations();
    // 防御登录/登出切换后残留的 currentId：新账号的列表里没有它时先清空。
    if (
      store.currentId !== null &&
      !store.list.some((item) => item.conversation_id === store.currentId)
    ) {
      store.reset();
    }
    await openTargetConversation();
    await orders.loadFirstPage();
  } finally {
    bootstrapping.value = false;
    await scrollToBottom();
  }
});

watch(conversationIdParam, async (target, previous) => {
  if (target === null || target === previous) {
    return;
  }
  if (target !== store.currentId) {
    await openConversationSafely(target);
  }
});

watch(
  () => store.messages.length,
  () => {
    void scrollToBottom();
  },
);

watch(
  () => store.tasks.map((task) => `${task.task_id}:${task.status}`).join(","),
  (next, previous) => {
    if (!orders.loaded || next === previous) {
      return;
    }
    if (next.includes(":done") || next.includes(":cancelled")) {
      void orders.refresh();
    }
  },
);

/** 当前会话的 SSE 事件流客户端；切换会话时重建。 */
let eventsClient: ConversationEventsClient | null = null;

/**
 * 按当前会话建立事件流。
 *
 * 卡片原地更新（如进度卡自动推进）依赖 SSE；HTTP 响应与 SSE 可能重复，
 * store 按 message_id / task_id 去重。非浏览器环境没有 EventSource 时跳过。
 */
function ensureEventsClient(): void {
  eventsClient?.close();
  eventsClient = null;
  const conversationId = store.currentId;
  if (conversationId === null || typeof EventSource === "undefined") {
    return;
  }
  const client = new ConversationEventsClient({
    onMessageCreated: (envelope) => store.applyMessageEvent(envelope),
    onMessageUpdated: (envelope) => store.applyMessageEvent(envelope),
    onTaskUpdated: (envelope) => store.applyTaskEvent(envelope),
    onConversationUpdated: (envelope) => store.applyConversationEvent(envelope),
    onReconnect: () => {
      void store.reloadCurrentConversation();
      void orders.refresh();
    },
  });
  eventsClient = client;
  void client.open(conversationId).catch(() => {
    // ticket 申请失败（如登录失效）由 http 层统一处理，这里不做无限重试。
  });
}

watch(() => store.currentId, () => ensureEventsClient(), { immediate: true });

onUnmounted(() => {
  eventsClient?.close();
  eventsClient = null;
  orders.reset();
  store.reset();
  if (focusTimer !== null) {
    window.clearTimeout(focusTimer);
  }
  if (noticeTimer !== null) {
    window.clearTimeout(noticeTimer);
  }
});

/**
 * 把消息区滚动到底部。
 *
 * 等待 DOM 更新后再读取 scrollHeight，避免新消息尚未渲染时滚到旧位置。
 */
async function scrollToBottom(): Promise<void> {
  await nextTick();
  const element = chatLogRef.value;
  if (element !== null) {
    element.scrollTop = element.scrollHeight;
  }
}

/**
 * 显示非阻塞提示，并在 4 秒后自动清除。
 *
 * @param text 提示文案。
 */
function showNotice(text: string): void {
  notice.value = text;
  if (noticeTimer !== null) {
    window.clearTimeout(noticeTimer);
  }
  noticeTimer = window.setTimeout(() => {
    notice.value = "";
    noticeTimer = null;
  }, 4000);
}

/**
 * 处理命令结果中的恢复定位与面单。
 *
 * 若 `focus_message_id` 存在，则确保消息已加载并短暂高亮；加载不到时提示可向上滚动。
 *
 * @param result 后端命令结果。
 */
async function applyCommandFocus(result: CommandResult): Promise<void> {
  if (result.waybill !== null) {
    activeWaybill.value = result.waybill;
  }
  const messageId = result.focus_message_id;
  if (messageId === null) {
    return;
  }
  const found = await store.ensureMessageLoaded(messageId);
  if (!found) {
    showNotice("原卡片刻较早，可向上滚动查看");
    return;
  }
  focusMessageId.value = messageId;
  await nextTick();
  const element = chatLogRef.value?.querySelector(
    `[data-testid="message-${messageId}"]`,
  );
  if (element instanceof HTMLElement && typeof element.scrollIntoView === "function") {
    element.scrollIntoView({ block: "center" });
  }
  if (focusTimer !== null) {
    window.clearTimeout(focusTimer);
  }
  focusTimer = window.setTimeout(() => {
    if (focusMessageId.value === messageId) {
      focusMessageId.value = null;
    }
    focusTimer = null;
  }, 1600);
}

/**
 * 恢复指定任务并处理定位/面单。
 *
 * @param taskId 任务主键。
 */
async function handleResumeTask(taskId: number): Promise<void> {
  if (resuming.value) {
    return;
  }
  resuming.value = true;
  sendError.value = "";
  notice.value = "";
  try {
    const result = await store.resume(taskId);
    // 先回到底部，再由 applyCommandFocus 把目标卡片滚到视野中间；
    // 反过来会在定位后又被滚到底部覆盖。
    await scrollToBottom();
    await applyCommandFocus(result);
  } catch (error) {
    sendError.value =
      error instanceof Error ? error.message : "恢复失败，请重试";
  } finally {
    resuming.value = false;
  }
}

/**
 * 提交一条文本消息并维护发送状态。
 *
 * @param text 已去除首尾空白的文本。
 * @returns 后端命令结果；请求失败时返回 null。
 */
async function submitText(text: string): Promise<CommandResult | null> {
  pendingHint.value = hintForText(text);
  sending.value = true;
  sendError.value = "";
  try {
    const result = await store.sendText(text);
    // 先回到底部，再由 applyCommandFocus 把恢复目标卡片滚到视野中间。
    await scrollToBottom();
    await applyCommandFocus(result);
    return result;
  } catch (error) {
    sendError.value = error instanceof Error ? error.message : "发送失败，请重试";
    // 用户没有输入新内容时回填，避免丢失刚发送的文字。
    if (draft.value === "") {
      draft.value = text;
    }
    return null;
  } finally {
    sending.value = false;
  }
}

/**
 * 提交输入框内容。
 *
 * 用户按下 Enter 或点击发送后：立即清空输入框，并由 store 把乐观用户消息
 * 插入消息列表；请求失败时若输入框仍为空，则回填原文方便重试。
 */
async function send(): Promise<void> {
  const text = draft.value.trim();
  if (text === "" || sending.value) {
    return;
  }
  // 先清空输入框，避免等待网络响应期间文字仍留在编辑框里。
  draft.value = "";
  await submitText(text);
}

/**
 * 点击右栏订单：发送「查一下订单 XXXX」。
 *
 * 发送中或候选选择中直接忽略，避免重复请求。
 *
 * @param orderNo 订单号。
 */
async function sendOrderQuery(orderNo: string): Promise<void> {
  if (sending.value || selecting.value) {
    return;
  }
  await submitText(`查一下订单 ${orderNo}`);
}

/** 判断当前是否桌面宽度；无 matchMedia 的测试环境按窄屏处理。 */
function isDesktop(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(min-width: 1280px)").matches;
}

/** 打开/关闭左栏抽屉；打开时关闭右栏。 */
function toggleSidebar(): void {
  sidebarOpen.value = !sidebarOpen.value;
  if (sidebarOpen.value) {
    panelOpen.value = false;
  }
}

/** 桌面端收起/展开右栏；窄屏切换右栏抽屉，并关闭左栏。 */
function togglePanel(): void {
  if (isDesktop()) {
    panelCollapsed.value = !panelCollapsed.value;
    return;
  }
  panelOpen.value = !panelOpen.value;
  if (panelOpen.value) {
    sidebarOpen.value = false;
  }
}

/** 关闭左栏抽屉。 */
function closeSidebar(): void {
  sidebarOpen.value = false;
}

/** 关闭右栏抽屉。 */
function closePanel(): void {
  panelOpen.value = false;
}
</script>

<template>
  <div class="chat-page">
    <WorkspaceShell
      :sidebar-open="sidebarOpen"
      :panel-open="panelOpen"
      :panel-collapsed="panelCollapsed"
      @close-sidebar="closeSidebar"
      @close-panel="closePanel"
    >
      <template #sidebar>
        <ConversationSidebar :creating="false" @close="closeSidebar" />
      </template>

      <main class="chat-main">
        <header class="chat-header">
          <button
            type="button"
            class="ghost-btn icon-only"
            aria-label="会话列表"
            data-testid="sidebar-toggle"
            @click="toggleSidebar"
          >
            会话
          </button>
          <div class="avatar" aria-hidden="true">售</div>
          <div class="who">
            <h1>售后助手</h1>
            <p>
              <span class="online-dot" aria-hidden="true"></span>
              在线 · {{ currentUserName }}
            </p>
          </div>
          <button
            type="button"
            class="ghost-btn panel-toggle"
            data-testid="panel-toggle"
            @click="togglePanel"
          >
            我的订单
          </button>
        </header>

        <section ref="chatLogRef" class="chat-log" data-testid="chat-log">
          <div v-if="bootstrapping" class="chat-welcome">加载中…</div>
          <template v-else>
            <div class="chat-welcome assistant">
              <div class="avatar sm msg-avatar" aria-hidden="true">售</div>
              <div class="bubble assistant-bubble" data-testid="welcome-message">
                {{ WELCOME_TEXT }}
              </div>
            </div>
            <div
              v-for="message in store.messages"
              :key="message.message_id"
              class="chat-row"
              :class="[
                message.sender_type === 'user' ? 'user' : 'assistant',
                { 'is-focused': focusMessageId === message.message_id },
              ]"
              :data-testid="`message-${message.message_id}`"
            >
              <div
                v-if="message.sender_type === 'assistant'"
                class="avatar sm msg-avatar"
                aria-hidden="true"
              >
                售
              </div>
              <div
                v-if="message.message_type === 'text'"
                class="bubble"
                :class="message.sender_type === 'user' ? 'user-bubble' : 'assistant-bubble'"
              >
                {{ message.content_text }}
              </div>
              <div
                v-else
                class="bubble card-bubble"
                :class="{
                  'candidate-bubble': message.card_type === 'candidate',
                  'order-bubble': message.card_type === 'order',
                  'confirm-bubble':
                    message.card_type === 'confirm_return' ||
                    message.card_type === 'confirm_refund',
                  'progress-bubble': message.card_type === 'progress',
                }"
              >
                <CandidateCard
                  v-if="message.card_type === 'candidate'"
                  :content="message.content ?? {}"
                  :disabled="selecting"
                  @select="(rowId) => selectCandidate(message, rowId)"
                />
                <OrderCard
                  v-else-if="message.card_type === 'order'"
                  :content="message.content ?? {}"
                />
                <ConfirmCard
                  v-else-if="
                    message.card_type === 'confirm_return' ||
                    message.card_type === 'confirm_refund'
                  "
                  :card-type="message.card_type"
                  :content="message.content ?? {}"
                  :busy="confirmingTaskId === cardTaskId(message)"
                  :confirmed="isTaskConfirmed(cardTaskId(message))"
                  @confirm="(reason) => confirmTask(message, reason)"
                />
                <ProgressCard
                  v-else-if="message.card_type === 'progress'"
                  :content="message.content ?? {}"
                  :busy="shippingTaskId === cardTaskId(message)"
                  @view-waybill="openWaybill(cardTaskId(message))"
                  @ship="shipTask(cardTaskId(message))"
                />
                <TaskListCard
                  v-else-if="message.card_type === 'task_list'"
                  :content="message.content ?? {}"
                  :disabled="resuming"
                  @resume="handleResumeTask"
                />
                <template v-else>
                  {{ cardPlaceholder(message) }}
                </template>
              </div>
            </div>
            <!-- 等待后端返回期间展示提示气泡，响应返回后由真实消息替换 -->
            <div
              v-if="sending || selecting"
              class="chat-row assistant thinking-row"
              data-testid="thinking-indicator"
            >
              <div class="avatar sm msg-avatar" aria-hidden="true">售</div>
              <div class="bubble assistant-bubble thinking-bubble">{{ pendingHint }}</div>
            </div>
          </template>
        </section>

        <footer class="composer">
          <p v-if="notice" class="chat-notice" data-testid="chat-notice">
            {{ notice }}
          </p>
          <p v-if="sendError" class="composer-error" data-testid="composer-error">
            {{ sendError }}
          </p>
          <form class="composer-form" @submit.prevent="send">
            <input
              v-model="draft"
              type="text"
              class="composer-input"
              placeholder="请描述您的售后问题…"
              maxlength="500"
              data-testid="composer-input"
            />
            <button
              type="submit"
              class="composer-send"
              :disabled="sending || draft.trim() === ''"
              data-testid="composer-send"
            >
              发送
            </button>
          </form>
        </footer>
      </main>

      <template #panel>
        <OrdersPanel
          :items="orders.items"
          :total="orders.total"
          :loading="orders.loading"
          :refreshing="orders.refreshing"
          :error="orders.error"
          :has-more="orders.hasMore"
          :disabled="sending || selecting"
          @query="sendOrderQuery"
          @load-more="orders.loadMore"
          @retry="orders.loadFirstPage"
        />
      </template>
    </WorkspaceShell>

    <WaybillModal
      v-if="activeWaybill"
      :waybill="activeWaybill"
      :can-ship="waybillCanShip"
      :busy="shippingTaskId !== null"
      @close="activeWaybill = null"
      @ship="shipTask(activeWaybill.task_id)"
    />
  </div>
</template>
