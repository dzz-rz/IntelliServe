"""确认任务超时巡检：扫描并取消超过 TTL 的 confirm 任务。

cron 与防御性检查共用同一取消逻辑；取消不新增消息，只释放仍为 `in_service`
的商品并发布 `task.updated` / `conversation.updated`。巡检幂等，可重复执行。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.events import EventPublisher, NullEventPublisher
from app.core.types import TaskStatus
from app.infra.config import get_settings
from app.infra.db import async_session_factory
from app.modules.aftersales.repository import TaskRepository
from app.modules.aftersales.service import TaskService


async def cancel_expired_confirm_tasks(
    now: datetime | None = None,
    *,
    session: AsyncSession | None = None,
    events: EventPublisher | None = None,
) -> list[int]:
    """取消所有超过 TTL 的确认任务，返回被取消的任务主键列表。

    传入 `session` 时不提交事务，由调用方控制提交边界；未传入时自行创建
    会话并在取消后提交。重复调用不会重复取消或新增消息。

    参数:
        now: 当前时间；为空时使用 `datetime.now(UTC)`，测试可注入固定时间。
        session: 调用方数据库会话；为空时使用全局会话工厂并自行提交。
        events: 事件发布器；为空时使用丢弃事件的 `NullEventPublisher`。
    """
    current = now or datetime.now(UTC)
    ttl_seconds = get_settings().task_confirm_ttl_seconds
    cutoff = current - timedelta(seconds=ttl_seconds)
    publisher = events or NullEventPublisher()

    if session is None:
        async with async_session_factory() as own_session:
            cancelled = await _cancel_expired(own_session, cutoff, current, publisher)
            await own_session.commit()
            return cancelled
    return await _cancel_expired(session, cutoff, current, publisher)


async def cancel_expired_confirm_tasks_job(ctx: dict[str, Any]) -> list[int]:
    """ARQ cron 入口：从 worker 上下文读取会话工厂与事件发布器并执行巡检。

    参数:
        ctx: ARQ Worker 上下文；可包含 `session_factory` 与 `events`。
    """
    factory = ctx.get("session_factory", async_session_factory)
    events = ctx.get("events")
    async with factory() as session:
        cancelled = await cancel_expired_confirm_tasks(session=session, events=events)
        await session.commit()
    return cancelled


async def _cancel_expired(
    session: AsyncSession,
    cutoff: datetime,
    current: datetime,
    events: EventPublisher,
) -> list[int]:
    """在给定会话内取消申请时间早于截止点的确认任务。

    参数:
        session: 执行取消的数据库会话；不负责提交。
        cutoff: 超时截止时间；`applied_at < cutoff` 视为超时。
        current: 当前时间；作为取消时间写入 `cancelled_at`。
        events: 事件发布器。
    """
    tasks = await TaskRepository(session).list_expired_confirm(cutoff)
    service = TaskService(
        session,
        now_provider=lambda: current,
        events=events,
        confirm_ttl_seconds=get_settings().task_confirm_ttl_seconds,
    )
    cancelled: list[int] = []
    for task in tasks:
        if task.status != TaskStatus.CONFIRM.value:
            continue
        try:
            view = await service.cancel_task(task)
        except ApiError:
            continue
        cancelled.append(view.task_id)
    return cancelled
