"""ARQ 延迟任务与巡检：自动完成退货任务、确认超时取消。

`ship` 只在 `session.info` 登记待入队任务，调用方必须在数据库事务提交后
调用 `flush_auto_advance_jobs`，避免「任务已入队但事务回滚」导致提前流转。
本模块导入时不创建 Redis 连接；连接池只在 Worker 启动钩子或显式调用时创建。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Protocol

from arq import create_pool, cron
from arq.connections import ArqRedis, RedisSettings
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.sse import EventBus
from app.infra.config import Settings, get_settings
from app.infra.db import async_session_factory
from app.modules.aftersales.reconciler import cancel_expired_confirm_tasks_job
from app.modules.aftersales.worker import complete_merchant_task

PENDING_AUTO_ADVANCE_KEY = "pending_auto_advance_task_ids"
"""`session.info` 中保存待入队自动完成任务主键的键名。"""

AUTO_ADVANCE_JOB_NAME = "complete_merchant_task"
"""自动完成任务的 ARQ 函数名，与 WorkerSettings.functions 保持一致。"""


class JobQueue(Protocol):
    """ARQ 连接池的最小入队协议，便于测试注入假实现。"""

    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> Any:
        """把任务加入队列；相同 `_job_id` 已存在时返回空。"""
        ...


def schedule_auto_advance(session: AsyncSession, task_id: int) -> None:
    """在会话内存队列登记自动完成任务，按任务主键去重。

    只写 `session.info`，不产生数据库或 Redis 副作用；调用方必须在事务
    提交后调用 `flush_auto_advance_jobs` 才会真正入队。

    参数:
        session: 当前请求级数据库会话。
        task_id: 需要自动完成的售后任务主键。
    """
    pending = list(session.info.get(PENDING_AUTO_ADVANCE_KEY, []))
    if task_id not in pending:
        pending.append(task_id)
    session.info[PENDING_AUTO_ADVANCE_KEY] = pending


def pending_auto_advance_task_ids(session: AsyncSession) -> list[int]:
    """返回当前事务内登记的待入队任务主键，保持登记顺序。

    参数:
        session: 当前请求级数据库会话。
    """
    return list(session.info.get(PENDING_AUTO_ADVANCE_KEY, []))


async def enqueue_auto_advance(
    pool: JobQueue, task_id: int, delay_ms: int
) -> bool:
    """把自动完成任务提交到 ARQ，使用任务主键作为 `_job_id` 防重。

    参数:
        pool: ARQ 连接池或测试假实现。
        task_id: 售后任务主键；同时作为 ARQ job_id，重复提交不会创建第二个任务。
        delay_ms: 延迟毫秒数，来自 `AUTO_ADVANCE_MS`。
    """
    job = await pool.enqueue_job(
        AUTO_ADVANCE_JOB_NAME,
        task_id,
        _job_id=str(task_id),
        _defer_by=timedelta(milliseconds=delay_ms),
    )
    return job is not None


async def flush_auto_advance_jobs(
    session: AsyncSession, pool: JobQueue, delay_ms: int
) -> int:
    """清空内存队列并把登记任务提交到 ARQ，返回实际新建的任务数。

    必须在数据库事务提交之后调用；若在提交前调用，事务回滚会留下已入队的
    延迟任务，导致任务被提前推进。

    参数:
        session: 已提交或即将提交的请求级数据库会话。
        pool: ARQ 连接池或测试假实现。
        delay_ms: 延迟毫秒数，来自 `AUTO_ADVANCE_MS`。
    """
    task_ids = pending_auto_advance_task_ids(session)
    session.info[PENDING_AUTO_ADVANCE_KEY] = []
    enqueued = 0
    for task_id in task_ids:
        if await enqueue_auto_advance(pool, task_id, delay_ms):
            enqueued += 1
    return enqueued


async def create_arq_pool(settings: Settings | None = None) -> ArqRedis:
    """按配置创建 ARQ Redis 连接池。

    参数:
        settings: 应用配置；为空时读取全局 `Settings`。
    """
    resolved = settings or get_settings()
    return await create_pool(RedisSettings.from_dsn(resolved.redis_url))


async def startup(ctx: dict[str, Any]) -> None:
    """Worker 启动钩子：注入会话工厂、事件总线并创建 ARQ 连接池。

    Worker 与 API 共享 Redis：延迟完成任务后通过 `EventBus` 发布
    `task.updated` / `message.updated`，持有 SSE 连接的 API 实例负责推送。

    参数:
        ctx: ARQ Worker 上下文；钩子写入的键供任务函数读取。
    """
    pool = ctx.get("arq_pool")
    if pool is None:
        pool = await create_arq_pool()
        ctx["arq_pool"] = pool
    ctx.setdefault("session_factory", async_session_factory)
    ctx.setdefault("events", EventBus(pool))


async def shutdown(ctx: dict[str, Any]) -> None:
    """Worker 关闭钩子：关闭 ARQ 连接池。

    参数:
        ctx: ARQ Worker 上下文；读取启动钩子写入的 `arq_pool`。
    """
    pool = ctx.get("arq_pool")
    if pool is not None:
        await pool.aclose()


class WorkerSettings:
    """ARQ Worker 配置：自动完成函数、每分钟巡检与 Redis 连接参数。"""

    functions = [complete_merchant_task]
    """Worker 可执行的 ARQ 函数列表。"""
    cron_jobs = [cron(cancel_expired_confirm_tasks_job, minute=set(range(60)))]
    """每分钟执行的确认超时巡检任务。"""
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    """Redis 连接参数，来自 `Settings.redis_url`。"""
    on_startup = startup
    """启动钩子：创建连接池与会话工厂。"""
    on_shutdown = shutdown
    """关闭钩子：释放连接池。"""
