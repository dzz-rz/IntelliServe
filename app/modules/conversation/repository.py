"""会话数据访问：用户隔离的会话查询、分页与任务派生统计。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.aftersales.models import AfterSalesTask
from app.modules.conversation.models import Conversation

DEFAULT_CONVERSATION_TITLE = "新会话"
FINISHED_TASK_STATUSES = ("done", "cancelled")


@dataclass(frozen=True)
class ConversationTaskStats:
    """会话维度的任务派生统计：活动任务与未完成任务数。"""

    active_task_id: int | None = None
    unfinished_task_count: int = 0


EMPTY_TASK_STATS = ConversationTaskStats()


class ConversationRepository:
    """会话仓储；所有查询强制带 user_id，避免跨用户访问。"""

    def __init__(self, session: AsyncSession) -> None:
        """绑定请求级数据库会话。"""
        self._session = session

    async def create(
        self,
        user_id: int,
        *,
        title: str = DEFAULT_CONVERSATION_TITLE,
        last_message_at: datetime | None = None,
    ) -> Conversation:
        """创建会话；未指定最后消息时间时使用数据库默认值。"""
        conversation = Conversation(user_id=user_id, title=title)
        if last_message_at is not None:
            conversation.last_message_at = last_message_at
        self._session.add(conversation)
        await self._session.flush()
        await self._session.refresh(conversation)
        return conversation

    async def get(self, user_id: int, conversation_id: int) -> Conversation | None:
        """按会话 ID 与用户 ID 查询会话。"""
        return await self._session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )

    async def get_for_update(self, user_id: int, conversation_id: int) -> Conversation | None:
        """加行锁查询会话，用于串行分配消息序号。"""
        return await self._session.scalar(
            select(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
            .with_for_update()
        )

    async def list_page(
        self, user_id: int, offset: int, limit: int
    ) -> tuple[list[Conversation], int]:
        """按最近消息时间倒序分页查询用户会话，返回当页数据与总数。"""
        total = await self._session.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.user_id == user_id)
        )
        rows = await self._session.scalars(
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.last_message_at.desc(), Conversation.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(rows.all()), int(total or 0)

    async def task_stats(
        self, user_id: int, conversation_ids: Sequence[int]
    ) -> dict[int, ConversationTaskStats]:
        """批量统计会话的活动任务 ID 与未完成任务数。"""
        if not conversation_ids:
            return {}
        unfinished = AfterSalesTask.status.notin_(FINISHED_TASK_STATUSES)
        statement = (
            select(
                AfterSalesTask.conversation_id,
                func.count(AfterSalesTask.id).filter(unfinished).label("unfinished"),
                func.max(
                    case((unfinished & AfterSalesTask.is_active.is_(True), AfterSalesTask.id))
                ).label("active_task_id"),
            )
            .where(
                AfterSalesTask.user_id == user_id,
                AfterSalesTask.conversation_id.in_(list(conversation_ids)),
            )
            .group_by(AfterSalesTask.conversation_id)
        )
        rows = (await self._session.execute(statement)).all()
        return {
            conversation_id: ConversationTaskStats(
                active_task_id=int(active_task_id) if active_task_id is not None else None,
                unfinished_task_count=int(unfinished_count),
            )
            for conversation_id, unfinished_count, active_task_id in rows
        }

    async def list_tasks(self, user_id: int, conversation_id: int) -> list[AfterSalesTask]:
        """按创建时间升序返回会话的全部任务（含已完成与已取消）。"""
        rows = await self._session.scalars(
            select(AfterSalesTask)
            .where(
                AfterSalesTask.user_id == user_id,
                AfterSalesTask.conversation_id == conversation_id,
            )
            .order_by(AfterSalesTask.created_at.asc(), AfterSalesTask.id.asc())
        )
        return list(rows.all())
