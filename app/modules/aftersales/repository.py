"""M-05 售后任务数据访问：用户 / 会话隔离的查询、插入与活动任务切换。

本模块不建物理外键，归属一致性由 `TaskService` 在同一事务内校验；
仓储层的所有查询强制带 `user_id`（必要时再加 `conversation_id`），
避免跨用户或跨会话读取任务。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.aftersales.models import AfterSalesTask
from app.modules.aftersales.state_machine import FINISHED_TASK_STATUSES

LIST_STATUS_UNFINISHED = "unfinished"
"""任务列表过滤值：仅未完成（status NOT IN done, cancelled）。"""
LIST_STATUS_ALL = "all"
"""任务列表过滤值：包含已完成与已取消任务。"""
TASK_LIST_STATUS_VALUES: tuple[str, ...] = (LIST_STATUS_UNFINISHED, LIST_STATUS_ALL)
"""任务列表允许的过滤值，供服务层校验。"""


class TaskRepository:
    """售后任务仓储；所有查询必须同时带 user_id 与会话范围。"""

    def __init__(self, session: AsyncSession) -> None:
        """绑定请求级数据库会话。

        参数:
            session: 请求级异步数据库会话。
        """
        self._session = session

    async def get(
        self, user_id: int, conversation_id: int, task_id: int
    ) -> AfterSalesTask | None:
        """按用户、会话与任务主键查询任务；越权或不存在时返回空。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            conversation_id: 会话内部主键；用于会话隔离。
            task_id: 任务内部主键。
        """
        return await self._session.scalar(
            select(AfterSalesTask).where(
                AfterSalesTask.id == task_id,
                AfterSalesTask.user_id == user_id,
                AfterSalesTask.conversation_id == conversation_id,
            )
        )

    async def get_active(self, user_id: int, conversation_id: int) -> AfterSalesTask | None:
        """查询会话内当前活动且未完成的任务；最多返回一条。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            conversation_id: 会话内部主键；同一会话最多一个活动任务。
        """
        return await self._session.scalar(
            select(AfterSalesTask)
            .where(
                AfterSalesTask.user_id == user_id,
                AfterSalesTask.conversation_id == conversation_id,
                AfterSalesTask.is_active.is_(True),
                AfterSalesTask.status.notin_(FINISHED_TASK_STATUSES),
            )
            .order_by(AfterSalesTask.id.desc())
            .limit(1)
        )

    async def list_tasks(
        self, user_id: int, conversation_id: int, status: str
    ) -> list[AfterSalesTask]:
        """按创建时间倒序返回会话任务，可按未完成 / 全部过滤。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            status: 过滤值，unfinished 或 all；其他值抛出 ValueError。
        """
        if status not in TASK_LIST_STATUS_VALUES:
            raise ValueError(f"不支持的任务列表状态：{status}")

        statement = select(AfterSalesTask).where(
            AfterSalesTask.user_id == user_id,
            AfterSalesTask.conversation_id == conversation_id,
        )
        if status == LIST_STATUS_UNFINISHED:
            statement = statement.where(AfterSalesTask.status.notin_(FINISHED_TASK_STATUSES))
        statement = statement.order_by(
            AfterSalesTask.created_at.desc(), AfterSalesTask.id.desc()
        )
        rows = await self._session.scalars(statement)
        return list(rows.all())

    async def insert(self, task: AfterSalesTask) -> AfterSalesTask:
        """插入任务并刷新数据库默认字段（主键、时间戳与触发器维护的字段）。

        参数:
            task: 已装配好的任务 ORM 实体；由调用方负责归属校验。
        """
        self._session.add(task)
        await self._session.flush()
        await self._session.refresh(task)
        return task

    async def suspend(self, task: AfterSalesTask, suspended_at: datetime) -> AfterSalesTask:
        """把活动任务置为挂起并递增乐观锁版本号。

        参数:
            task: 需要挂起的活动任务 ORM 实体。
            suspended_at: 挂起时间；未完成且非活动任务必须非空。
        """
        task.is_active = False
        task.suspended_at = suspended_at
        task.version += 1
        await self._session.flush()
        await self._session.refresh(task)
        return task

    async def activate(self, task: AfterSalesTask) -> AfterSalesTask:
        """把挂起任务恢复为当前会话的活动任务并递增版本号。

        参数:
            task: 需要恢复的未完成挂起任务 ORM 实体。
        """
        task.is_active = True
        task.suspended_at = None
        task.version += 1
        await self._session.flush()
        await self._session.refresh(task)
        return task
