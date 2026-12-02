/**
 * 前端共享 API 类型。
 *
 * `openapi.d.ts` 由 `scripts/generate-api-types.sh` 从后端 OpenAPI 契约生成，
 * 仅作契约对照；前端运行时使用这里的手写 DTO（与 04.API接口设计.md §9 一致）。
 */
import type { components } from "./openapi";

/** OpenAPI 生成的 schema 命名空间，供需要契约类型的调用方使用。 */
export type Schemas = components["schemas"];

/** 统一响应封装：code 等于 HTTP 状态，成功固定 200。 */
export interface ApiEnvelope<T = unknown> {
  code: number;
  message: string;
  data?: T;
  request_id?: string;
  errors?: ApiFieldError[];
  context?: Record<string, unknown> | null;
}

export interface ApiFieldError {
  field: string;
  message: string;
}

export interface UserView {
  user_no: string;
  username: string;
  display_name: string;
}

export interface LoginData {
  access_token: string;
  expires_in: number;
  refresh_expires_at: string;
  user: UserView;
}

export interface RefreshData {
  access_token: string;
  expires_in: number;
  refresh_expires_at: string;
}

export interface ClarificationOption {
  code: string;
  label: string;
}

export interface ConversationSummary {
  conversation_id: number;
  title: string;
  last_message_at: string;
  created_at: string;
  updated_at: string;
  pending_clarification: string | null;
  clarification_options: ClarificationOption[] | null;
  active_task_id: number | null;
  unfinished_task_count: number;
}

export interface MessageView {
  message_id: number;
  conversation_id: number;
  seq_no: number;
  sender_type: string;
  message_type: string;
  card_type: string | null;
  content_text: string | null;
  content: Record<string, unknown> | null;
  task_id: number | null;
  created_at: string;
  updated_at: string;
}

/**
 * 候选卡单行数据，对应 04 §9.9.4。
 *
 * 查询模式（mode=query）的订单行为订单粒度：`item_no`、`spec`、`paid_amount`
 * 可能为 null，`name` 是该订单商品名摘要；售后模式为具体商品行。
 */
export interface CandidateRow {
  row_id: string;
  order_no: string;
  order_status: string;
  order_status_label: string;
  item_no: string | null;
  name: string;
  spec: string | null;
  image_url: string | null;
  paid_amount: string | null;
  total_paid: string;
  after_sales_status: string | null;
  after_sales_status_label: string | null;
}

/** 候选卡内容，对应 04 §9.9.4；`mode` 决定行点击后的后续链路。 */
export interface CandidateCardContent {
  mode: "query" | "after_sales";
  title: string;
  rows: CandidateRow[];
}

/** 订单卡中的商品行，对应 04 §9.9.3。 */
export interface OrderCardItem {
  order_no: string;
  item_no: string;
  name: string;
  spec: string | null;
  image_url: string | null;
  unit_price: string;
  paid_amount: string;
  after_sales_status: string;
  after_sales_status_label: string;
}

/** 订单卡物流信息；未发货/待支付/已取消等场景为 null。 */
export interface OrderLogistics {
  carrier: string;
  tracking_no: string;
  latest_node: string;
  node_updated_at: string;
}

/** 订单卡内容，对应 04 §9.9.3。 */
export interface OrderCardContent {
  order_no: string;
  order_status: string;
  order_status_label: string;
  total_paid: string;
  created_at: string;
  items: OrderCardItem[];
  logistics: OrderLogistics | null;
}

/** 右栏订单商品摘要，对应 04 §9.12。 */
export interface OrderItemSummary {
  item_no: string;
  name: string;
  spec: string | null;
  after_sales_status: string;
  after_sales_status_label: string;
}

/** 右栏订单列表项，对应 04 §9.12；分页外层复用 Page<T>。 */
export interface OrderListItem {
  order_no: string;
  order_status: string;
  order_status_label: string;
  total_paid: string;
  created_at: string;
  item_count: number;
  items: OrderItemSummary[];
}

/** 退货原因选项，对应 04 §9.9.1。 */
export interface ReturnReasonOption {
  code: string;
  label: string;
}

/** 确认退货卡内容，对应 04 §9.9.1；`notice` 为资格与退款口径说明。 */
export interface ConfirmReturnContent {
  task_id: number;
  task_type: string;
  order_no: string;
  order_status: string;
  order_status_label: string;
  item: ProductRef;
  refund_amount: string;
  days_since_signed: number | null;
  return_reason_options: ReturnReasonOption[];
  notice: string;
}

/** 确认退款卡内容，对应 04 §9.9.2；`notice` 为退款口径说明。 */
export interface ConfirmRefundContent {
  task_id: number;
  task_type: string;
  order_no: string;
  order_status: string;
  order_status_label: string;
  items: ProductRef[];
  refund_amount: string;
  notice: string;
}

export interface ProductRef {
  order_no: string;
  item_no: string;
  name: string;
  spec: string | null;
  image_url: string | null;
  unit_price: string;
  paid_amount: string;
  after_sales_status: string;
  after_sales_status_label: string;
}

export interface ReturnReasonRef {
  code: string;
  label: string;
}

export interface TaskView {
  task_id: number;
  conversation_id: number;
  task_type: string;
  task_type_label: string;
  status: string;
  status_label: string;
  order_no: string;
  item_no: string | null;
  item: ProductRef | null;
  order_items: ProductRef[];
  refund_amount: string;
  return_reason: ReturnReasonRef | null;
  waybill_no: string | null;
  waybill_barcode: string | null;
  applied_at: string;
  confirmed_at: string | null;
  shipped_at: string | null;
  refunded_at: string | null;
  cancelled_at: string | null;
  is_active: boolean;
  suspended_at: string | null;
  updated_at: string;
  allowed_actions: string[];
}

/** 退货面单视图，对应 04 §9.7。 */
export interface WaybillView {
  task_id: number;
  carrier: string;
  waybill_no: string;
  waybill_barcode: string;
  recipient_name: string;
  recipient_phone_masked: string;
  return_address: string;
  order_no: string;
  item: ProductRef | null;
  generated_at: string;
}

/** 进度卡时间轴节点；`state` 用于渲染已完成/当前/未开始。 */
export interface ProgressTimelineItem {
  code: string;
  label: string;
  state: "done" | "current" | "pending";
}

/** 售后进度卡内容，对应 04 §9.9.6；退款任务没有 timeline 与运单号。 */
export interface ProgressCardContent {
  task_id: number;
  task_type: string;
  status: string;
  status_label: string;
  order_no: string;
  item: ProductRef | null;
  order_items: ProductRef[];
  refund_amount: string;
  return_reason: ReturnReasonRef | null;
  waybill_no: string | null;
  applied_at: string;
  confirmed_at: string | null;
  shipped_at: string | null;
  refunded_at: string | null;
  auto_advance_at: string | null;
  timeline: ProgressTimelineItem[] | null;
}

export interface ConversationSnapshot {
  conversation: ConversationSummary;
  messages: MessageView[];
  has_more_messages: boolean;
  oldest_seq_no: number | null;
  tasks: TaskView[];
}

export interface MessagePage {
  items: MessageView[];
  has_more: boolean;
  next_before_seq: number | null;
}

export interface Page<T> {
  items: T[];
  page: number;
  page_size: number;
  total: number;
}

export interface CommandResult {
  conversation: ConversationSummary;
  created_messages: MessageView[];
  updated_messages: MessageView[];
  tasks: TaskView[];
  active_task_id: number | null;
  focus_message_id: number | null;
  waybill: WaybillView | null;
}

export interface EventsTicketData {
  ticket: string;
  conversation_id: number;
  expires_at: string;
}

/** SSE 事件类型：与 04 §7.3 一致。 */
export type SseEventType =
  | "message.created"
  | "message.updated"
  | "task.updated"
  | "conversation.updated";

export interface SseEnvelope {
  event_id: string;
  event_type: SseEventType;
  conversation_id: number;
  occurred_at: string;
  payload: {
    message?: MessageView;
    task?: TaskView;
    conversation?: ConversationSummary;
  };
}
