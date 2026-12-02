"""M-05 售后任务数据访问：用户 / 会话隔离的查询、插入与活动任务切换。

本模块不建物理外键，归属一致性由 `TaskService` 在同一事务内校验；
仓储层的所有查询强制带 `user_id`（必要时再加 `conversation_id`），
避免跨用户或跨会话读取任务。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.types import TaskStatus, TaskType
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

    async def get_for_update(
        self, user_id: int, conversation_id: int, task_id: int
    ) -> AfterSalesTask | None:
        """加行锁读取任务，用于状态流转前串行化并发命令。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            conversation_id: 会话内部主键；用于会话隔离。
            task_id: 任务内部主键。
        """
        return await self._session.scalar(
            select(AfterSalesTask)
            .where(
                AfterSalesTask.id == task_id,
                AfterSalesTask.user_id == user_id,
                AfterSalesTask.conversation_id == conversation_id,
            )
            .with_for_update()
        )

    async def find_unfinished_for_item(
        self, user_id: int, order_id: int, order_item_id: int
    ) -> AfterSalesTask | None:
        """查询占用目标商品的最新的未完成任务，用于售后冲突话术判断。

        匹配两类任务：目标商品自己的退货任务，以及该订单整单直接退款任务
        （`order_item_id` 为空、`task_type='refund'`）。只查当前用户，避免越权。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            order_id: 目标商品所属订单主键；用于匹配整单退款任务。
            order_item_id: 目标商品行主键；用于匹配商品级退货任务。
        """
        return await self._session.scalar(
            select(AfterSalesTask)
            .where(
                AfterSalesTask.user_id == user_id,
                AfterSalesTask.status.notin_(FINISHED_TASK_STATUSES),
                or_(
                    AfterSalesTask.order_item_id == order_item_id,
                    and_(
                        AfterSalesTask.task_type == TaskType.REFUND.value,
                        AfterSalesTask.order_id == order_id,
                        AfterSalesTask.order_item_id.is_(None),
                    ),
                ),
            )
            .order_by(AfterSalesTask.id.desc())
            .limit(1)
        )

    async def get_for_update_by_id(self, task_id: int) -> AfterSalesTask | None:
        """按任务主键加行锁读取，供 Worker / cron 全局处理使用。

        参数:
            task_id: 任务内部主键；不按用户过滤，调用方为后台任务。
        """
        return await self._session.scalar(
            select(AfterSalesTask)
            .where(AfterSalesTask.id == task_id)
            .with_for_update()
        )

    async def list_expired_confirm(self, cutoff: datetime) -> list[AfterSalesTask]:
        """扫描申请时间早于截止点的确认任务并加行锁，供 cron 巡检使用。

        参数:
            cutoff: 超时截止时间；`applied_at < cutoff` 视为已超过 TTL。
        """
        rows = await self._session.scalars(
            select(AfterSalesTask)
            .where(
                AfterSalesTask.status == TaskStatus.CONFIRM.value,
                AfterSalesTask.applied_at < cutoff,
            )
            .order_by(AfterSalesTask.id.asc())
            .with_for_update()
        )
        return list(rows.all())

    async def list_confirm_tasks(
        self, user_id: int, conversation_id: int
    ) -> list[AfterSalesTask]:
        """返回会话内全部待确认任务并加行锁，供恢复时做防御性 TTL 检查。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            conversation_id: 会话内部主键；只处理当前会话。
        """
        rows = await self._session.scalars(
            select(AfterSalesTask)
            .where(
                AfterSalesTask.user_id == user_id,
                AfterSalesTask.conversation_id == conversation_id,
                AfterSalesTask.status == TaskStatus.CONFIRM.value,
            )
            .order_by(AfterSalesTask.id.asc())
            .with_for_update()
        )
        return list(rows.all())

    async def apply_transition(
        self, task: AfterSalesTask, values: dict[str, Any]
    ) -> bool:
        """以乐观锁执行条件更新：`WHERE id=? AND version=?` 并递增版本号。

        更新成功后刷新实体，读取数据库触发器维护的最新 `updated_at`。
        影响行数为 0 表示版本已被并发修改，调用方应重新判断当前状态。

        参数:
            task: 已加载的任务实体；读取其主键与当前版本号。
            values: 需要写入的列与目标值；版本号由本方法自动递增。
        """
        current_version = task.version
        statement = (
            update(AfterSalesTask)
            .where(
                AfterSalesTask.id == task.id,
                AfterSalesTask.version == current_version,
            )
            .values(**values, version=current_version + 1)
            .execution_options(synchronize_session=False)
        )
        result = await self._session.execute(statement)
        await self._session.refresh(task)
        return getattr(result, "rowcount", 0) == 1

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
