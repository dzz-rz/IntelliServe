"""会话消息数据访问：序号分配、插入、分页与进度卡原位更新。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.conversation.models import ConversationMessage


class MessageRepository:
    """消息仓储；消息不可变，仅进度卡允许原位更新展示快照。"""

    def __init__(self, session: AsyncSession) -> None:
        """绑定请求级数据库会话。"""
        self._session = session

    async def has_user_message(self, conversation_id: int) -> bool:
        """判断会话是否已存在用户消息，用于决定是否生成标题。"""
        exists = await self._session.scalar(
            select(ConversationMessage.id)
            .where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.sender_type == "user",
            )
            .limit(1)
        )
        return exists is not None

    async def next_seq_no(self, conversation_id: int) -> int:
        """在已持有会话行锁的前提下分配下一个消息序号。"""
        current = await self._session.scalar(
            select(func.max(ConversationMessage.seq_no)).where(
                ConversationMessage.conversation_id == conversation_id
            )
        )
        return int(current or 0) + 1

    async def insert_text(
        self,
        *,
        conversation_id: int,
        seq_no: int,
        sender_type: str,
        content_text: str,
    ) -> ConversationMessage:
        """插入一条文本消息并返回已读取服务端默认字段的实体。"""
        message = ConversationMessage(
            conversation_id=conversation_id,
            seq_no=seq_no,
            sender_type=sender_type,
            message_type="text",
            content_text=content_text,
        )
        self._session.add(message)
        await self._session.flush()
        await self._session.refresh(message)
        return message

    async def insert_card(
        self,
        *,
        conversation_id: int,
        seq_no: int,
        card_type: str,
        content: dict[str, Any],
        task_id: int | None,
    ) -> ConversationMessage:
        """插入一条助手卡片消息并返回已读取服务端默认字段的实体。"""
        message = ConversationMessage(
            conversation_id=conversation_id,
            seq_no=seq_no,
            sender_type="assistant",
            message_type="card",
            card_type=card_type,
            content_json=content,
            task_id=task_id,
        )
        self._session.add(message)
        await self._session.flush()
        await self._session.refresh(message)
        return message

    async def latest_with_more(
        self, conversation_id: int, limit: int
    ) -> tuple[list[ConversationMessage], bool]:
        """返回最新 limit 条消息（升序）及是否存在更早消息。"""
        rows = list(
            (
                await self._session.scalars(
                    select(ConversationMessage)
                    .where(ConversationMessage.conversation_id == conversation_id)
                    .order_by(ConversationMessage.seq_no.desc())
                    .limit(limit + 1)
                )
            ).all()
        )
        has_more = len(rows) > limit
        return list(reversed(rows[:limit])), has_more

    async def before_with_more(
        self, conversation_id: int, before_seq: int, limit: int
    ) -> tuple[list[ConversationMessage], bool]:
        """返回 seq_no < before_seq 的最新 limit 条消息（升序）及是否还有更早消息。"""
        rows = list(
            (
                await self._session.scalars(
                    select(ConversationMessage)
                    .where(
                        ConversationMessage.conversation_id == conversation_id,
                        ConversationMessage.seq_no < before_seq,
                    )
                    .order_by(ConversationMessage.seq_no.desc())
                    .limit(limit + 1)
                )
            ).all()
        )
        has_more = len(rows) > limit
        return list(reversed(rows[:limit])), has_more

    async def get(
        self, conversation_id: int, message_id: int
    ) -> ConversationMessage | None:
        """按会话 ID 与消息 ID 查询消息。"""
        return await self._session.scalar(
            select(ConversationMessage).where(
                ConversationMessage.id == message_id,
                ConversationMessage.conversation_id == conversation_id,
            )
        )

    async def latest_task_card(
        self, conversation_id: int, task_id: int, card_types: Sequence[str]
    ) -> ConversationMessage | None:
        """查询会话内某任务最新的指定类型卡片消息。

        参数:
            conversation_id: 会话内部主键；保证只在本会话内定位。
            task_id: 卡片绑定的售后任务主键。
            card_types: 允许的卡片类型集合，如确认卡与进度卡。
        """
        return await self._session.scalar(
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.task_id == task_id,
                ConversationMessage.card_type.in_(list(card_types)),
            )
            .order_by(ConversationMessage.seq_no.desc())
            .limit(1)
        )

    async def update_card(
        self, message: ConversationMessage, content: dict[str, Any]
    ) -> ConversationMessage:
        """原位更新卡片快照并刷新 updated_at，不新增消息或序号。"""
        message.content_json = content
        await self._session.flush()
        await self._session.refresh(message)
        return message
