/**
 * SSE 事件流客户端。
 *
 * 规则（04 §7.3 / Task 13 接口）：
 * - 先 POST events-ticket 拿一次性 ticket，再 new EventSource(?ticket=...)；
 * - ticket 一次性且 60 秒过期，EventSource 报错时关闭旧连接、
 *   重新申请 ticket 并通过 onReconnect 通知 store 拉快照恢复；
 * - 命名事件（message.created 等）需要 addEventListener 逐个注册。
 */
import type { SseEnvelope } from "api-types";

import { post } from "./http";
import type { EventsTicketData } from "api-types";

export interface ConversationEventHandlers {
  onMessageCreated: (envelope: SseEnvelope) => void;
  onMessageUpdated: (envelope: SseEnvelope) => void;
  onTaskUpdated: (envelope: SseEnvelope) => void;
  onConversationUpdated: (envelope: SseEnvelope) => void;
  /** 重连成功后回调；store 应重新拉取快照以弥补断线期间的事件。 */
  onReconnect: () => void;
}

const EVENT_LISTENERS: Array<Exclude<keyof ConversationEventHandlers, "onReconnect">> = [
  "onMessageCreated",
  "onMessageUpdated",
  "onTaskUpdated",
  "onConversationUpdated",
];

const EVENT_TYPE_BY_HANDLER: Record<
  Exclude<keyof ConversationEventHandlers, "onReconnect">,
  string
> = {
  onMessageCreated: "message.created",
  onMessageUpdated: "message.updated",
  onTaskUpdated: "task.updated",
  onConversationUpdated: "conversation.updated",
};

const RECONNECT_DELAY_MS = 2000;

export class ConversationEventsClient {
  private source: EventSource | null = null;
  private conversationId: number | null = null;
  private stopped = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(private readonly handlers: ConversationEventHandlers) {}

  /** 打开（或切换）指定会话的事件流；重复调用会先关闭旧连接。 */
  async open(conversationId: number): Promise<void> {
    if (this.conversationId === conversationId && this.source !== null) {
      return;
    }
    this.close();
    this.stopped = false;
    this.conversationId = conversationId;
    await this.connect();
  }

  /** 主动关闭事件流；调用后不再自动重连。 */
  close(): void {
    this.stopped = true;
    this.conversationId = null;
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.source !== null) {
      this.source.close();
      this.source = null;
    }
  }

  private async connect(): Promise<void> {
    const conversationId = this.conversationId;
    if (conversationId === null) {
      return;
    }
    // 一次性 ticket：每次（重）连接都要重新申请。
    const ticket = await post<EventsTicketData>(
      `/api/v1/conversations/${conversationId}/events-ticket`,
    );

    // 申请 ticket 期间可能已切换/关闭会话；此时丢弃本次连接，避免泄漏。
    if (this.stopped || this.conversationId !== conversationId) {
      return;
    }

    const source = new EventSource(
      `/api/v1/conversations/${conversationId}/events?ticket=${encodeURIComponent(ticket.ticket)}`,
    );
    this.source = source;
    this.stopped = false;

    for (const handlerName of EVENT_LISTENERS) {
      source.addEventListener(
        EVENT_TYPE_BY_HANDLER[handlerName],
        (event: MessageEvent<string>) => {
          const envelope = this.parseEnvelope(event.data);
          if (envelope) {
            this.handlers[handlerName](envelope);
          }
        },
      );
    }

    source.onerror = () => {
      if (this.stopped || this.conversationId === null) {
        return;
      }
      // 关闭旧连接，稍后重新申请 ticket 并重连；断线期间的事件靠快照恢复。
      source.close();
      this.source = null;
      this.reconnectTimer = setTimeout(() => {
        this.reconnectTimer = null;
        void this.reconnect();
      }, RECONNECT_DELAY_MS);
    };
  }

  private async reconnect(): Promise<void> {
    try {
      await this.connect();
      this.handlers.onReconnect();
    } catch {
      // ticket 申请失败（如登录失效）时不再无限重试；由 http 层统一处理 401。
      this.stopped = true;
      this.conversationId = null;
    }
  }

  private parseEnvelope(raw: string | undefined): SseEnvelope | null {
    if (!raw) {
      return null;
    }
    try {
      return JSON.parse(raw) as SseEnvelope;
    } catch {
      return null;
    }
  }
}
