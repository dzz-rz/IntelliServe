"""M-01 会话编排事件：把命令产生的消息与任务变化发布为 SSE 事件。

本模块只负责把已持久化的视图转换为 04 §7.4 定义的事件负载，不负责
事务、去重或连接管理；真实 `EventBus` 由 Task 12 提供，测试可注入
记录型发布器验证事件内容。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.core.events import EventPublisher, NullEventPublisher
from app.modules.conversation.schemas import ConversationSummary, MessageView


class ConversationEventNotifier:
    """会话事件通知器：按会话隔离发布消息、任务与会话摘要事件。"""

    def __init__(self, events: EventPublisher | None = None) -> None:
        """绑定事件发布器；未注入时丢弃事件。

        参数:
            events: 会话事件发布器；为空时使用 `NullEventPublisher`，
                用于未接入 SSE 的运行环境与单元测试。
        """
        self._events: EventPublisher = events or NullEventPublisher()

    async def messages_created(
        self, conversation_id: int, messages: Sequence[MessageView]
    ) -> None:
        """为每条新建消息发布 `message.created` 事件。

        参数:
            conversation_id: 消息所属会话内部主键。
            messages: 本次新建的消息视图；空列表不发布任何事件。
        """
        for message in messages:
            await self._publish(
                conversation_id,
                {"type": "message.created", "message": message.model_dump(mode="json")},
            )

    async def messages_updated(
        self, conversation_id: int, messages: Sequence[MessageView]
    ) -> None:
        """为每条原位更新消息发布 `message.updated` 事件。

        参数:
            conversation_id: 消息所属会话内部主键。
            messages: 本次原位更新的消息视图；空列表不发布任何事件。
        """
        for message in messages:
            await self._publish(
                conversation_id,
                {"type": "message.updated", "message": message.model_dump(mode="json")},
            )

    async def tasks_updated(
        self, conversation_id: int, tasks: Sequence[Any]
    ) -> None:
        """为每个涉及的任务发布 `task.updated` 事件。

        参数:
            conversation_id: 任务所属会话内部主键。
            tasks: 本次新建、状态变化或活动任务切换的任务视图；应为
                `app.modules.aftersales.schemas.TaskView` 实例。
        """
        for task in tasks:
            await self._publish(
                conversation_id,
                {"type": "task.updated", "task": task.model_dump(mode="json")},
            )

    async def conversation_updated(
        self, conversation_id: int, summary: ConversationSummary
    ) -> None:
        """发布 `conversation.updated` 事件，负载为最新会话摘要。

        参数:
            conversation_id: 会话内部主键。
            summary: 命令执行后的会话摘要，含活动任务与未完成任务数。
        """
        await self._publish(
            conversation_id,
            {
                "type": "conversation.updated",
                "conversation": summary.model_dump(mode="json"),
            },
        )

    async def _publish(self, conversation_id: int, event: dict[str, Any]) -> None:
        """向发布器投递单条事件。

        参数:
            conversation_id: 事件归属的会话内部主键。
            event: 事件负载字典，必须包含 `type` 字段。
        """
        await self._events.publish(conversation_id, event)
