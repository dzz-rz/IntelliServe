"""M-01 会话与消息服务的数据结构。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ClarificationOption(BaseModel):
    """品类澄清选项：品类代码与中文展示名。"""

    model_config = ConfigDict(frozen=True)

    code: str
    label: str


class ConversationSummary(BaseModel):
    """会话摘要，对应 API 的 ConversationSummary。"""

    conversation_id: int
    title: str
    last_message_at: datetime
    created_at: datetime
    updated_at: datetime
    pending_clarification: str | None = None
    clarification_options: list[ClarificationOption] | None = None
    active_task_id: int | None = None
    unfinished_task_count: int = 0


class TaskSummary(BaseModel):
    """会话快照中的任务摘要；完整 Task DTO 由售后任务模块补齐。"""

    task_id: int
    conversation_id: int
    task_type: str
    status: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class MessageView(BaseModel):
    """会话消息视图；content 为卡片快照，文本消息为空。"""

    message_id: int
    conversation_id: int
    seq_no: int
    sender_type: str
    message_type: str
    card_type: str | None = None
    content_text: str | None = None
    content: dict[str, Any] | None = None
    task_id: int | None = None
    created_at: datetime
    updated_at: datetime


class ConversationSnapshot(BaseModel):
    """会话快照：摘要、最新消息、分页标记与全部任务。"""

    conversation: ConversationSummary
    messages: list[MessageView]
    has_more_messages: bool
    oldest_seq_no: int | None
    tasks: list[TaskSummary]


class MessagePage(BaseModel):
    """历史消息游标分页结果。"""

    items: list[MessageView]
    has_more: bool
    next_before_seq: int | None


class Page[T](BaseModel):
    """页码分页结果。"""

    items: list[T]
    page: int
    page_size: int
    total: int


class CommandResult(BaseModel):
    """写命令统一结果，对应 04 §9.8 的 CommandResult。

    字段说明：
    - `conversation`：命令执行后的会话摘要，含活动任务与未完成任务数。
    - `created_messages`：本次新建消息，按 `seq_no` 升序；可能为空。
    - `updated_messages`：本次原位更新的消息（如进度卡）；Task 11 分支通常为空。
    - `tasks`：本次涉及的任务视图（新建、状态变化、活动任务切换）。为避免
      `conversation` 与 `aftersales` 模块循环导入，此处使用 `Any` 承载实际
      `app.modules.aftersales.schemas.TaskView` 实例，序列化行为不变。
    - `active_task_id`：命令执行后的活动任务主键；没有活动任务时为空。
    - `focus_message_id`：需要前端滚动/高亮的卡片消息主键；仅恢复等场景使用。
    - `waybill`：面单视图（`app.modules.orders.waybill.WaybillView`）；仅恢复
      `pending_pickup` / `merchant` 退货任务时非空，其余场景为空。
    """

    conversation: ConversationSummary
    created_messages: list[MessageView] = Field(default_factory=list)
    updated_messages: list[MessageView] = Field(default_factory=list)
    tasks: list[Any] = Field(default_factory=list)
    active_task_id: int | None = None
    focus_message_id: int | None = None
    waybill: Any | None = None
