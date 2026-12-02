"""ARQ Worker 入口：把待商家收货任务自动推进为已退款。

Worker 不按用户过滤任务，按任务主键加锁后执行状态流转；重复投递或重复
执行时 `complete_merchant` 幂等返回当前任务，不重复退款或新增消息。
"""

from __future__ import annotations

from typing import Any

from app.core.events import EventPublisher
from app.infra.db import async_session_factory
from app.modules.aftersales.service import TaskService


async def complete_merchant_task(ctx: dict[str, Any], task_id: int) -> dict[str, Any]:
    """ARQ 任务：完成待商家收货任务并提交事务。

    参数:
        ctx: ARQ Worker 上下文；可包含 `session_factory` 与 `events`。
        task_id: 需要自动完成的售后任务主键。
    """
    factory = ctx.get("session_factory", async_session_factory)
    events: EventPublisher | None = ctx.get("events")
    async with factory() as session:
        service = TaskService(session, events=events)
        view = await service.complete_merchant(task_id)
        await session.commit()
        return view.model_dump(mode="json")
