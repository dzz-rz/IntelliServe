/**
 * 会话 store：会话列表、当前会话快照、消息与任务状态。
 *
 * 约束：
 * - 会话列表按 last_message_at DESC, conversation_id DESC 排序（与后端一致，
 *   前端再排一次以防御乱序）；
 * - 所有消息/任务按 message_id / task_id 合并去重，SSE 与 HTTP 响应
 *   可能重复携带同一条数据（Task 14 将在 task.store 中继续细化）。
 */
import { defineStore } from "pinia";
import { computed, ref } from "vue";

import type {
  CommandResult,
  ConversationSnapshot,
  ConversationSummary,
  MessagePage,
  MessageView,
  SseEnvelope,
  TaskView,
  WaybillView,
} from "api-types";

import { get, post } from "@/api/http";

const WELCOME_TEXT =
  "您好，我是售后助手。您可以告诉我订单号或商品名称，也可以直接描述您遇到的问题，例如「我要退蓝色卫衣」「订单 1005 到哪了」。";

export const WELCOME_MESSAGE_TEXT = WELCOME_TEXT;

/**
 * 乐观用户消息的占位主键基数。
 *
 * 服务端 message_id 为正整数，前端用负数表示还未落库的本地消息，
 * 避免与真实主键冲突；同一时刻只会有一条待发送消息（发送期间禁止并发）。
 */
const OPTIMISTIC_MESSAGE_ID_OFFSET = -1;

export const useConversationStore = defineStore("conversation", () => {
  const list = ref<ConversationSummary[]>([]);
  const currentId = ref<number | null>(null);
  const messages = ref<MessageView[]>([]);
  const tasks = ref<TaskView[]>([]);
  const hasMoreMessages = ref(false);
  const oldestSeqNo = ref<number | null>(null);
  const loading = ref(false);

  const current = computed<ConversationSummary | null>(
    () => list.value.find((item) => item.conversation_id === currentId.value) ?? null,
  );

  function sortList(): void {
    list.value.sort((a, b) => {
      if (a.last_message_at !== b.last_message_at) {
        return a.last_message_at < b.last_message_at ? 1 : -1;
      }
      return b.conversation_id - a.conversation_id;
    });
  }

  function upsertMessage(message: MessageView): void {
    const index = messages.value.findIndex((m) => m.message_id === message.message_id);
    if (index >= 0) {
      messages.value[index] = message;
    } else {
      messages.value.push(message);
      messages.value.sort((a, b) => a.seq_no - b.seq_no);
    }
  }

  /**
   * 合并一批消息：按主键去重，并按 seq_no 升序排列。
   *
   * @param incoming 待合并的消息列表；可能来自快照或历史分页。
   */
  function mergeMessages(incoming: MessageView[]): void {
    const byId = new Map(messages.value.map((message) => [message.message_id, message]));
    for (const message of incoming) {
      byId.set(message.message_id, message);
    }
    messages.value = [...byId.values()].sort((a, b) => a.seq_no - b.seq_no);
  }

  function upsertTask(task: TaskView): void {
    const index = tasks.value.findIndex((t) => t.task_id === task.task_id);
    if (index >= 0) {
      tasks.value[index] = task;
    } else {
      tasks.value.push(task);
    }
  }

  function applyCommandResult(result: CommandResult): void {
    applySummary(result.conversation);
    for (const message of result.created_messages) {
      upsertMessage(message);
    }
    for (const message of result.updated_messages) {
      upsertMessage(message);
    }
    for (const task of result.tasks) {
      upsertTask(task);
    }
  }

  function applySummary(summary: ConversationSummary): void {
    const index = list.value.findIndex(
      (item) => item.conversation_id === summary.conversation_id,
    );
    if (index >= 0) {
      list.value[index] = summary;
    } else {
      list.value.push(summary);
    }
    sortList();
  }

  async function loadConversations(page = 1, pageSize = 20): Promise<void> {
    const data = await get<{ items: ConversationSummary[] }>(
      `/api/v1/conversations?page=${page}&page_size=${pageSize}`,
    );
    list.value = data.items;
    sortList();
  }

  async function openConversation(conversationId: number): Promise<void> {
    loading.value = true;
    try {
      const snapshot = await get<ConversationSnapshot>(
        `/api/v1/conversations/${conversationId}`,
      );
      currentId.value = conversationId;
      messages.value = [...snapshot.messages];
      tasks.value = [...snapshot.tasks];
      hasMoreMessages.value = snapshot.has_more_messages;
      oldestSeqNo.value = snapshot.oldest_seq_no;
      applySummary(snapshot.conversation);
    } finally {
      loading.value = false;
    }
  }

  async function createConversation(): Promise<number> {
    const snapshot = await post<ConversationSnapshot>("/api/v1/conversations");
    currentId.value = snapshot.conversation.conversation_id;
    messages.value = [];
    tasks.value = [];
    hasMoreMessages.value = false;
    oldestSeqNo.value = null;
    applySummary(snapshot.conversation);
    return snapshot.conversation.conversation_id;
  }

  /**
   * 进入对话页时的会话选择策略：
   * 已有当前会话 → 直接打开；否则有会话列表 → 打开最近的；
   * 全新用户 → 自动新建一个会话（冒烟场景要求）。
   */
  async function ensureInitialConversation(): Promise<number> {
    if (currentId.value !== null) {
      return currentId.value;
    }
    if (list.value.length === 0) {
      await loadConversations();
    }
    if (list.value.length === 0) {
      return createConversation();
    }
    const first = list.value[0]!;
    await openConversation(first.conversation_id);
    return first.conversation_id;
  }

  /**
   * 发送一条文本消息。
   *
   * 先构造一条用户消息直接 push 到 messages 立即上屏；
   * 服务端响应成功后移除该占位消息，应用真实消息；失败时移除并向调用方抛错。
   *
   * @param text 用户输入的文本内容，调用方需保证已去除首尾空白。
   * @returns 后端命令结果；调用方可用 `focus_message_id` 与 `waybill` 做定位或弹窗。
   */
  async function sendText(text: string): Promise<CommandResult> {
    const conversationId = currentId.value;
    if (conversationId === null) {
      throw new Error("尚未打开任何会话");
    }
    const optimistic = buildOptimisticMessage(conversationId, text);
    messages.value.push(optimistic);
    try {
      const result = await post<CommandResult>(
        `/api/v1/conversations/${conversationId}/messages`,
        { text },
      );
      removeMessage(optimistic.message_id);
      applyCommandResult(result);
      return result;
    } catch (error) {
      removeMessage(optimistic.message_id);
      throw error;
    }
  }

  /**
   * 按主键移除本地消息（用于清理乐观占位消息）。
   *
   * @param messageId 待移除消息的主键。
   */
  function removeMessage(messageId: number): void {
    const index = messages.value.findIndex((m) => m.message_id === messageId);
    if (index >= 0) {
      messages.value.splice(index, 1);
    }
  }

  /**
   * 构造一条仅在本地展示的乐观用户消息。
   *
   * @param conversationId 当前会话主键。
   * @param text 用户输入的文本内容。
   * @returns 带负数占位主键、seq_no 排到末尾的 MessageView。
   */
  function buildOptimisticMessage(conversationId: number, text: string): MessageView {
    const now = new Date().toISOString();
    return {
      message_id: OPTIMISTIC_MESSAGE_ID_OFFSET - Date.now(),
      conversation_id: conversationId,
      // 真实 seq_no 由服务端分配；占位值保证乐观消息始终排在已确认消息之后。
      seq_no: Number.MAX_SAFE_INTEGER,
      sender_type: "user",
      message_type: "text",
      card_type: null,
      content_text: text,
      content: null,
      task_id: null,
      created_at: now,
      updated_at: now,
    };
  }

  async function sendSelection(messageId: number, rowId: string): Promise<void> {
    if (currentId.value === null) {
      throw new Error("尚未打开任何会话");
    }
    const result = await post<CommandResult>(
      `/api/v1/conversations/${currentId.value}/selections`,
      { message_id: messageId, row_id: rowId },
    );
    applyCommandResult(result);
  }

  /**
   * 确认退货：提交退货原因，任务进入待寄回并返回面单。
   *
   * @param taskId 退货任务主键。
   * @param reason 退货原因代码，取值来自确认卡的 `return_reason_options`。
   * @returns 后端命令结果，包含进度卡、任务与面单。
   */
  async function confirmReturn(taskId: number, reason: string): Promise<CommandResult> {
    if (currentId.value === null) {
      throw new Error("尚未打开任何会话");
    }
    const result = await post<CommandResult>(
      `/api/v1/conversations/${currentId.value}/tasks/${taskId}/confirm-return`,
      { reason },
    );
    applyCommandResult(result);
    return result;
  }

  /**
   * 确认直接退款：任务直接完成并生成退款进度卡。
   *
   * @param taskId 退款任务主键。
   * @returns 后端命令结果，包含进度卡与任务。
   */
  async function confirmRefund(taskId: number): Promise<CommandResult> {
    if (currentId.value === null) {
      throw new Error("尚未打开任何会话");
    }
    const result = await post<CommandResult>(
      `/api/v1/conversations/${currentId.value}/tasks/${taskId}/confirm-refund`,
      {},
    );
    applyCommandResult(result);
    return result;
  }

  /**
   * 查看退货面单；面单可重复读取，不改变任务状态。
   *
   * @param taskId 退货任务主键。
   * @returns 面单视图。
   */
  async function fetchWaybill(taskId: number): Promise<WaybillView> {
    if (currentId.value === null) {
      throw new Error("尚未打开任何会话");
    }
    const data = await get<{ waybill: WaybillView }>(
      `/api/v1/conversations/${currentId.value}/tasks/${taskId}/waybill`,
    );
    return data.waybill;
  }

  /**
   * 顾客点「我已寄出」：任务进入待商家收货，返回更新后的进度卡。
   *
   * @param taskId 退货任务主键。
   * @returns 后端命令结果，包含更新后的进度卡消息。
   */
  async function shipTask(taskId: number): Promise<CommandResult> {
    if (currentId.value === null) {
      throw new Error("尚未打开任何会话");
    }
    const result = await post<CommandResult>(
      `/api/v1/conversations/${currentId.value}/tasks/${taskId}/ship`,
      {},
    );
    applyCommandResult(result);
    return result;
  }

  /**
   * 应用 SSE `message.created` / `message.updated` 事件。
   *
   * 与 HTTP 响应可能携带同一条消息；`upsertMessage` 按 message_id 去重。
   *
   * @param envelope SSE 事件封装。
   */
  function applyMessageEvent(envelope: SseEnvelope): void {
    if (envelope.conversation_id !== currentId.value) {
      return;
    }
    const message = envelope.payload.message;
    if (message !== undefined) {
      upsertMessage(message);
    }
  }

  /**
   * 应用 SSE `task.updated` 事件。
   *
   * @param envelope SSE 事件封装。
   */
  function applyTaskEvent(envelope: SseEnvelope): void {
    if (envelope.conversation_id !== currentId.value) {
      return;
    }
    const task = envelope.payload.task;
    if (task !== undefined) {
      upsertTask(task);
    }
  }

  /**
   * 应用 SSE `conversation.updated` 事件，更新侧栏排序与会话摘要。
   *
   * @param envelope SSE 事件封装。
   */
  function applyConversationEvent(envelope: SseEnvelope): void {
    if (envelope.conversation_id !== currentId.value) {
      return;
    }
    const summary = envelope.payload.conversation;
    if (summary !== undefined) {
      applySummary(summary);
    }
  }

  /** SSE 重连成功后重新拉取当前会话快照，弥补断线期间丢失的事件。 */
  async function reloadCurrentConversation(): Promise<void> {
    if (currentId.value !== null) {
      await openConversation(currentId.value);
    }
  }

  /**
   * 恢复任务；不传 task_id 时按「回到上一个问题」处理。
   *
   * @param taskId 目标任务主键；为空时由后端按未完成任务数量决定。
   * @returns 后端命令结果，含 `focus_message_id` 与可能的 `waybill`。
   */
  async function resume(taskId?: number): Promise<CommandResult> {
    if (currentId.value === null) {
      throw new Error("尚未打开任何会话");
    }
    const result = await post<CommandResult>(
      `/api/v1/conversations/${currentId.value}/resume`,
      taskId === undefined ? {} : { task_id: taskId },
    );
    applyCommandResult(result);
    return result;
  }

  /**
   * 向前加载一页历史消息并合并到当前列表。
   *
   * @returns true 表示本页确实带回了新消息；没有更多或未打开会话时返回 false。
   */
  async function loadOlderMessages(): Promise<boolean> {
    if (
      currentId.value === null ||
      !hasMoreMessages.value ||
      oldestSeqNo.value === null
    ) {
      return false;
    }
    const data = await get<MessagePage>(
      `/api/v1/conversations/${currentId.value}/messages?before_seq=${oldestSeqNo.value}&limit=100`,
    );
    const before = messages.value.length;
    mergeMessages(data.items);
    hasMoreMessages.value = data.has_more;
    oldestSeqNo.value = data.next_before_seq;
    return messages.value.length > before;
  }

  /**
   * 确保指定消息已加载，用于恢复任务后定位原卡片。
   *
   * 顺序：当前消息 → `message_limit=100` 快照 → 向前翻最多 5 页历史。
   *
   * @param messageId 需要定位的消息主键。
   * @returns true 表示消息已在 `messages` 中；false 表示回溯上限内仍未找到。
   */
  async function ensureMessageLoaded(messageId: number): Promise<boolean> {
    if (messages.value.some((message) => message.message_id === messageId)) {
      return true;
    }
    if (currentId.value === null) {
      return false;
    }
    const snapshot = await get<ConversationSnapshot>(
      `/api/v1/conversations/${currentId.value}?message_limit=100`,
    );
    mergeMessages(snapshot.messages);
    if (messages.value.some((message) => message.message_id === messageId)) {
      return true;
    }
    if (
      oldestSeqNo.value === null ||
      (snapshot.oldest_seq_no !== null &&
        snapshot.oldest_seq_no < oldestSeqNo.value)
    ) {
      oldestSeqNo.value = snapshot.oldest_seq_no;
    }
    hasMoreMessages.value = hasMoreMessages.value || snapshot.has_more_messages;

    for (let page = 0; page < 5; page += 1) {
      if (!hasMoreMessages.value) {
        break;
      }
      const before = messages.value.length;
      await loadOlderMessages();
      if (messages.value.some((message) => message.message_id === messageId)) {
        return true;
      }
      if (messages.value.length === before) {
        break;
      }
    }
    return false;
  }

  /**
   * 清空当前会话状态。
   *
   * 退出登录或切换账号时必须调用，避免上一个账号的会话、消息与任务残留；
   * 不删除服务端数据，只清空内存。
   */
  function reset(): void {
    list.value = [];
    currentId.value = null;
    messages.value = [];
    tasks.value = [];
    hasMoreMessages.value = false;
    oldestSeqNo.value = null;
    loading.value = false;
  }

  return {
    list,
    currentId,
    current,
    messages,
    tasks,
    hasMoreMessages,
    oldestSeqNo,
    loading,
    reset,
    loadConversations,
    openConversation,
    createConversation,
    ensureInitialConversation,
    sendText,
    sendSelection,
    confirmReturn,
    confirmRefund,
    fetchWaybill,
    shipTask,
    applyMessageEvent,
    applyTaskEvent,
    applyConversationEvent,
    reloadCurrentConversation,
    resume,
    loadOlderMessages,
    ensureMessageLoaded,
  };
});

export type ConversationStore = ReturnType<typeof useConversationStore>;
