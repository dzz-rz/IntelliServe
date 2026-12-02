"""M-05 售后任务路由：列表、详情、确认退货、确认退款、寄出与面单。"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Query, Request, Security
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.deps import (
    CurrentUserDep,
    RedisDep,
    SessionDep,
    TaskServiceDep,
    bearer_scheme,
)
from app.api.schemas import ApiResponse, TaskData, WaybillData
from app.core.errors import ApiError, success_body
from app.infra.idempotency import idempotent
from app.infra.redis import check_rate_limit
from app.modules.aftersales.schemas import TaskView
from app.modules.aftersales.service import TaskExpiredError, TaskService
from app.modules.conversation.schemas import CommandResult, Page
from app.modules.conversation.service import ConversationService

router = APIRouter(
    prefix="/api/v1/conversations",
    tags=["售后任务"],
    dependencies=[Security(bearer_scheme)],
)

COMMAND_RATE_LIMIT = 60
"""任务写命令限流：每用户 60 次/分钟。"""

COMMAND_WINDOW_SECONDS = 60
"""任务写命令限流窗口秒数。"""

ReturnReasonCode = Literal[
    "no_reason", "quality_issue", "size_mismatch", "wrong_item", "other"
]
"""退货原因枚举；与 `app.core.types.ReturnReason` 保持一致。"""


class ConfirmReturnRequest(BaseModel):
    """确认退货请求体。"""

    reason: ReturnReasonCode
    """退货原因代码；必填，取值为五个固定原因之一。"""


async def _attach_current_task(
    exc: ApiError,
    service: TaskService,
    user_id: int,
    conversation_id: int,
    task_id: int,
) -> None:
    """为 409 状态冲突补充 `context.current_task`，供前端刷新卡片。

    参数:
        exc: 服务层抛出的业务异常。
        service: 售后任务服务；用于读取任务最新状态。
        user_id: 当前用户内部主键。
        conversation_id: 会话内部主键。
        task_id: 目标任务主键。
    """
    if exc.status_code != 409 or exc.context is not None:
        return
    try:
        view = await service.get_task(user_id, conversation_id, task_id)
    except ApiError:
        return
    exc.context = {
        "current_task": {
            "task_id": view.task_id,
            "status": view.status,
            "status_label": view.status_label,
        }
    }


def _command_data(
    summary: Any,
    *,
    created_messages: list[Any] | None = None,
    updated_messages: list[Any] | None = None,
    tasks: list[TaskView] | None = None,
    active_task_id: int | None = None,
    waybill: Any | None = None,
) -> dict[str, Any]:
    """组装任务命令的 CommandResult 响应数据。

    参数:
        summary: 命令执行后的会话摘要。
        created_messages: 本次新建消息视图列表。
        updated_messages: 本次原位更新消息视图列表。
        tasks: 本次涉及的任务视图列表。
        active_task_id: 命令执行后的活动任务主键。
        waybill: 确认退货场景的面单视图；其他命令为空。
    """
    data: dict[str, Any] = {
        "conversation": summary.model_dump(mode="json"),
        "created_messages": [
            message.model_dump(mode="json") for message in created_messages or []
        ],
        "updated_messages": [
            message.model_dump(mode="json") for message in updated_messages or []
        ],
        "tasks": [task.model_dump(mode="json") for task in tasks or []],
        "active_task_id": active_task_id,
        "focus_message_id": None,
    }
    if waybill is not None:
        data["waybill"] = waybill.model_dump(mode="json")
    return data


@router.get(
    "/{conversation_id}/tasks", response_model=ApiResponse[Page[TaskView]]
)
async def list_tasks(
    current_user: CurrentUserDep,
    task_service: TaskServiceDep,
    conversation_id: Annotated[int, Path(gt=0)],
    status: Annotated[str, Query()] = "unfinished",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> JSONResponse:
    """分页返回当前会话任务列表。

    参数:
        current_user: 当前登录用户；用于用户隔离。
        task_service: 售后任务服务。
        conversation_id: 会话内部主键。
        status: unfinished（默认，未完成）或 all（含已完成与已取消）。
        page: 页码，从 1 开始。
        page_size: 每页数量，1–100。
    """
    views = await task_service.list_tasks(current_user.id, conversation_id, status)
    offset = (page - 1) * page_size
    items = views[offset : offset + page_size]
    return JSONResponse(
        status_code=200,
        content=success_body(
            {
                "items": [view.model_dump(mode="json") for view in items],
                "page": page,
                "page_size": page_size,
                "total": len(views),
            }
        ),
    )


@router.get(
    "/{conversation_id}/tasks/{task_id}", response_model=ApiResponse[TaskData]
)
async def get_task(
    current_user: CurrentUserDep,
    task_service: TaskServiceDep,
    conversation_id: Annotated[int, Path(gt=0)],
    task_id: Annotated[int, Path(gt=0)],
) -> JSONResponse:
    """返回单个任务详情，用于进度卡刷新与断线恢复。

    参数:
        current_user: 当前登录用户；用于用户隔离。
        task_service: 售后任务服务。
        conversation_id: 会话内部主键。
        task_id: 任务内部主键。
    """
    view = await task_service.get_task(current_user.id, conversation_id, task_id)
    return JSONResponse(
        status_code=200, content=success_body({"task": view.model_dump(mode="json")})
    )


@router.post(
    "/{conversation_id}/tasks/{task_id}/confirm-return",
    response_model=ApiResponse[CommandResult],
)
async def confirm_return(
    request: Request,
    payload: ConfirmReturnRequest,
    current_user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
    task_service: TaskServiceDep,
    conversation_id: Annotated[int, Path(gt=0)],
    task_id: Annotated[int, Path(gt=0)],
) -> JSONResponse:
    """确认退货：生成运单、进入待寄回并返回面单。

    参数:
        request: 当前请求；用于幂等键读取。
        payload: 确认退货请求体；包含必选退货原因。
        current_user: 当前登录用户。
        session: 请求级数据库会话。
        redis: 请求级 Redis 客户端；用于限流与幂等。
        task_service: 售后任务服务。
        conversation_id: 会话内部主键。
        task_id: 任务内部主键。
    """
    await check_rate_limit(
        redis,
        key=f"rate:commands:{current_user.id}",
        limit=COMMAND_RATE_LIMIT,
        window_seconds=COMMAND_WINDOW_SECONDS,
        message="请求过于频繁",
    )
    async with idempotent(
        request, redis, current_user.id, payload.model_dump(mode="json")
    ) as idem:
        if idem.replay is not None:
            return idem.replay_response()

        try:
            task = await task_service.confirm_return(
                current_user.id, conversation_id, task_id, payload.reason
            )
        except (TaskExpiredError, ApiError) as exc:
            if isinstance(exc, TaskExpiredError):
                await session.commit()
            await _attach_current_task(
                exc, task_service, current_user.id, conversation_id, task_id
            )
            raise

        summary = await ConversationService(session).get_summary(
            current_user.id, conversation_id
        )
        progress = await task_service.latest_progress_message(
            current_user.id, conversation_id, task_id
        )
        waybill = await task_service.get_waybill(
            current_user.id, conversation_id, task_id
        )
        data = _command_data(
            summary,
            created_messages=[progress] if progress is not None else [],
            tasks=[task],
            active_task_id=summary.active_task_id,
            waybill=waybill,
        )
        await session.commit()
        return await idem.respond(200, success_body(data))


@router.post(
    "/{conversation_id}/tasks/{task_id}/confirm-refund",
    response_model=ApiResponse[CommandResult],
)
async def confirm_refund(
    request: Request,
    current_user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
    task_service: TaskServiceDep,
    conversation_id: Annotated[int, Path(gt=0)],
    task_id: Annotated[int, Path(gt=0)],
) -> JSONResponse:
    """确认直接退款：任务完成、整单退款并创建退款进度卡。

    参数:
        request: 当前请求；用于幂等键读取。
        current_user: 当前登录用户。
        session: 请求级数据库会话。
        redis: 请求级 Redis 客户端；用于限流与幂等。
        task_service: 售后任务服务。
        conversation_id: 会话内部主键。
        task_id: 任务内部主键。
    """
    await check_rate_limit(
        redis,
        key=f"rate:commands:{current_user.id}",
        limit=COMMAND_RATE_LIMIT,
        window_seconds=COMMAND_WINDOW_SECONDS,
        message="请求过于频繁",
    )
    async with idempotent(request, redis, current_user.id, {}) as idem:
        if idem.replay is not None:
            return idem.replay_response()

        try:
            task = await task_service.confirm_refund(
                current_user.id, conversation_id, task_id
            )
        except (TaskExpiredError, ApiError) as exc:
            if isinstance(exc, TaskExpiredError):
                await session.commit()
            await _attach_current_task(
                exc, task_service, current_user.id, conversation_id, task_id
            )
            raise

        summary = await ConversationService(session).get_summary(
            current_user.id, conversation_id
        )
        progress = await task_service.latest_progress_message(
            current_user.id, conversation_id, task_id
        )
        data = _command_data(
            summary,
            created_messages=[progress] if progress is not None else [],
            tasks=[task],
            active_task_id=summary.active_task_id,
        )
        await session.commit()
        return await idem.respond(200, success_body(data))


@router.post(
    "/{conversation_id}/tasks/{task_id}/ship",
    response_model=ApiResponse[CommandResult],
)
async def ship(
    request: Request,
    current_user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
    task_service: TaskServiceDep,
    conversation_id: Annotated[int, Path(gt=0)],
    task_id: Annotated[int, Path(gt=0)],
) -> JSONResponse:
    """「我已寄出」：退货任务进入待商家收货并登记自动完成。

    参数:
        request: 当前请求；用于幂等键读取。
        current_user: 当前登录用户。
        session: 请求级数据库会话。
        redis: 请求级 Redis 客户端；用于限流与幂等。
        task_service: 售后任务服务。
        conversation_id: 会话内部主键。
        task_id: 任务内部主键。
    """
    await check_rate_limit(
        redis,
        key=f"rate:commands:{current_user.id}",
        limit=COMMAND_RATE_LIMIT,
        window_seconds=COMMAND_WINDOW_SECONDS,
        message="请求过于频繁",
    )
    async with idempotent(request, redis, current_user.id, {}) as idem:
        if idem.replay is not None:
            return idem.replay_response()

        try:
            task = await task_service.ship(current_user.id, conversation_id, task_id)
        except (TaskExpiredError, ApiError) as exc:
            if isinstance(exc, TaskExpiredError):
                await session.commit()
            await _attach_current_task(
                exc, task_service, current_user.id, conversation_id, task_id
            )
            raise

        summary = await ConversationService(session).get_summary(
            current_user.id, conversation_id
        )
        progress = await task_service.latest_progress_message(
            current_user.id, conversation_id, task_id
        )
        data = _command_data(
            summary,
            updated_messages=[progress] if progress is not None else [],
            tasks=[task],
            active_task_id=summary.active_task_id,
        )
        # 延迟任务登记在 session.info；提交后才能安全入队。
        from app.infra.arq import flush_auto_advance_jobs, pending_auto_advance_task_ids

        pending = pending_auto_advance_task_ids(session)
        await session.commit()
        pool = getattr(request.app.state, "arq_pool", None)
        if pending and pool is not None:
            await flush_auto_advance_jobs(session, pool, task_service.auto_advance_ms)
        return await idem.respond(200, success_body(data))


@router.get(
    "/{conversation_id}/tasks/{task_id}/waybill",
    response_model=ApiResponse[WaybillData],
)
async def get_waybill(
    current_user: CurrentUserDep,
    task_service: TaskServiceDep,
    conversation_id: Annotated[int, Path(gt=0)],
    task_id: Annotated[int, Path(gt=0)],
) -> JSONResponse:
    """返回退货面单；退款任务或尚未确认的退货任务返回 4xx。

    参数:
        current_user: 当前登录用户；用于用户隔离。
        task_service: 售后任务服务。
        conversation_id: 会话内部主键。
        task_id: 任务内部主键。
    """
    waybill = await task_service.get_waybill(
        current_user.id, conversation_id, task_id
    )
    return JSONResponse(
        status_code=200,
        content=success_body({"waybill": waybill.model_dump(mode="json")}),
    )
