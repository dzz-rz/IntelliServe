"""会话事件发布协议：命令结果与 SSE 实时事件之间的解耦点。

Task 9 只定义协议与空实现；Task 12 将提供基于 Redis 的真实 EventBus。
事件负载结构见 `docs/design/04.API接口设计.md` §7.4：
`task.updated`、`message.created`、`message.updated`、`conversation.updated`。
"""

from __future__ import annotations

from typing import Any, Protocol


class EventPublisher(Protocol):
    """会话事件发布协议；实现必须按会话隔离投递。"""

    async def publish(self, conversation_id: int, event: dict[str, Any]) -> None:
        """发布一条会话事件。

        参数:
            conversation_id: 事件归属的会话内部主键；SSE 连接按此路由。
            event: 事件负载字典，必须包含 `type` 字段及其对应数据键。
        """
        ...


class NullEventPublisher:
    """空事件发布器：直接丢弃事件，用于未接入 SSE 的运行环境与单元测试。"""

    async def publish(self, conversation_id: int, event: dict[str, Any]) -> None:
        """丢弃事件，不产生任何副作用。

        参数:
            conversation_id: 事件归属的会话内部主键；本实现忽略该参数。
            event: 事件负载字典；本实现忽略该参数。
        """
        del conversation_id, event
