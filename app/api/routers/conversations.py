"""M-01 会话与消息路由：列表、新建、快照、历史、发消息、选择与恢复。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Security
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from app.api.deps import (
    CurrentUserDep,
    OrchestratorDep,
    RedisDep,
    SessionDep,
    bearer_scheme,
)
from app.api.schemas import ApiResponse
from app.core.errors import success_body
from app.infra.idempotency import idempotent
from app.infra.redis import check_rate_limit
from app.modules.aftersales.service import TaskExpiredError
from app.modules.conversation.schemas import (
    CommandResult,
    ConversationSnapshot,
    ConversationSummary,
    MessagePage,
    Page,
)
from app.modules.conversation.service import ConversationService

router = APIRouter(
    prefix="/api/v1/conversations",
    tags=["会话与消息"],
    dependencies=[Security(bearer_scheme)],
)

CREATE_CONVERSATION_RATE_LIMIT = 10
"""新建会话限流：每用户 10 次/分钟。"""

SEND_MESSAGE_RATE_LIMIT = 30
"""发送消息限流：每用户 30 次/分钟。"""

SEND_MESSAGE_WINDOW_SECONDS = 60
"""发送消息与新建会话的限流窗口秒数。"""


class MessageRequest(BaseModel):
    """发送文本请求体。"""

    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]
    """顾客原始文本；去首尾空格后 1–500 个字符。"""


class SelectionRequest(BaseModel):
    """候选卡点选请求体。"""

    message_id: Annotated[int, Field(gt=0)]
    """候选卡消息主键；必须是当前会话中的 candidate 卡片。"""
    row_id: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    """候选行标识；必须存在于该卡片 `content.rows[].row_id`。"""


class ResumeRequest(BaseModel):
    """恢复任务请求体；请求体为空表示「回到上一个问题」。"""

    task_id: Annotated[int, Field(gt=0)] | None = None
    """目标任务主键；为空时按未完成任务数量恢复或返回任务列表。"""


@router.get("", response_model=ApiResponse[Page[ConversationSummary]])
async def list_conversations(
    current_user: CurrentUserDep,
    session: SessionDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> JSONResponse:
    """分页返回当前用户会话列表，按最近消息时间倒序。

    参数:
        current_user: 当前登录用户；用于用户隔离。
        session: 请求级数据库会话。
        page: 页码，从 1 开始。
        page_size: 每页数量，1–100。
    """
    result = await ConversationService(session).list_conversations(
        current_user.id, page, page_size
    )
    return JSONResponse(
        status_code=200, content=success_body(result.model_dump(mode="json"))
    )


@router.post("", response_model=ApiResponse[ConversationSnapshot])
async def create_conversation(
    request: Request,
    current_user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
) -> JSONResponse:
    """新建会话并返回空快照；欢迎语由前端静态渲染。

    参数:
        request: 当前请求；用于幂等键读取。
        current_user: 当前登录用户。
        session: 请求级数据库会话。
        redis: 请求级 Redis 客户端；用于限流与幂等。
    """
    await check_rate_limit(
        redis,
        key=f"rate:conversations:create:{current_user.id}",
        limit=CREATE_CONVERSATION_RATE_LIMIT,
        window_seconds=SEND_MESSAGE_WINDOW_SECONDS,
        message="请求过于频繁",
    )
    async with idempotent(request, redis, current_user.id, {}) as idem:
        if idem.replay is not None:
            return idem.replay_response()

        summary = await ConversationService(session).create_conversation(current_user.id)
        snapshot = ConversationSnapshot(
            conversation=summary,
            messages=[],
            has_more_messages=False,
            oldest_seq_no=None,
            tasks=[],
        )
        await session.commit()
        return await idem.respond(
            200,
            success_body(snapshot.model_dump(mode="json"), "创建成功"),
        )


@router.get(
    "/{conversation_id}", response_model=ApiResponse[ConversationSnapshot]
)
async def get_conversation_snapshot(
    current_user: CurrentUserDep,
    session: SessionDep,
    conversation_id: Annotated[int, Path(gt=0)],
    message_limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> JSONResponse:
    """返回会话快照：摘要、最新 N 条消息、全部任务与澄清状态。

    参数:
        current_user: 当前登录用户；用于用户隔离。
        session: 请求级数据库会话。
        conversation_id: 会话内部主键；不存在或越权返回 404。
        message_limit: 返回最新消息条数，1–100。
    """
    snapshot = await ConversationService(session).get_snapshot(
        current_user.id, conversation_id, message_limit
    )
    return JSONResponse(
        status_code=200, content=success_body(snapshot.model_dump(mode="json"))
    )


@router.get(
    "/{conversation_id}/messages", response_model=ApiResponse[MessagePage]
)
async def list_messages(
    current_user: CurrentUserDep,
    session: SessionDep,
    conversation_id: Annotated[int, Path(gt=0)],
    before_seq: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> JSONResponse:
    """按 seq_no 游标向前分页返回历史消息。

    参数:
        current_user: 当前登录用户；用于用户隔离。
        session: 请求级数据库会话。
        conversation_id: 会话内部主键。
        before_seq: 只返回 seq_no 小于该值的消息；为空取最新一页。
        limit: 本页消息数量，1–100。
    """
    page = await ConversationService(session).list_messages(
        current_user.id, conversation_id, before_seq, limit
    )
    return JSONResponse(
        status_code=200, content=success_body(page.model_dump(mode="json"))
    )


@router.post(
    "/{conversation_id}/messages", response_model=ApiResponse[CommandResult]
)
async def send_message(
    request: Request,
    payload: MessageRequest,
    current_user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
    orchestrator: OrchestratorDep,
    conversation_id: Annotated[int, Path(gt=0)],
) -> JSONResponse:
    """发送顾客文本，驱动意图识别、定位、资格判断与任务创建。

    参数:
        request: 当前请求；用于幂等键读取。
        payload: 文本消息请求体。
        current_user: 当前登录用户。
        session: 请求级数据库会话。
        redis: 请求级 Redis 客户端；用于限流与幂等。
        orchestrator: 会话编排器；按意图分流并持久化消息。
        conversation_id: 会话内部主键。
    """
    await check_rate_limit(
        redis,
        key=f"rate:messages:{current_user.id}",
        limit=SEND_MESSAGE_RATE_LIMIT,
        window_seconds=SEND_MESSAGE_WINDOW_SECONDS,
        message="请求过于频繁",
    )
    async with idempotent(
        request, redis, current_user.id, payload.model_dump(mode="json")
    ) as idem:
        if idem.replay is not None:
            return idem.replay_response()

        result = await orchestrator.handle_text(
            current_user.id, conversation_id, payload.text
        )
        await session.commit()
        return await idem.respond(200, success_body(result.model_dump(mode="json")))


@router.post(
    "/{conversation_id}/selections", response_model=ApiResponse[CommandResult]
)
async def select_candidate(
    request: Request,
    payload: SelectionRequest,
    current_user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
    orchestrator: OrchestratorDep,
    conversation_id: Annotated[int, Path(gt=0)],
) -> JSONResponse:
    """处理候选卡点选；查询模式出订单卡，售后模式继续资格判断。

    参数:
        request: 当前请求；用于幂等键读取。
        payload: 候选选择请求体。
        current_user: 当前登录用户。
        session: 请求级数据库会话。
        redis: 请求级 Redis 客户端；用于幂等。
        orchestrator: 会话编排器。
        conversation_id: 会话内部主键。
    """
    async with idempotent(
        request, redis, current_user.id, payload.model_dump(mode="json")
    ) as idem:
        if idem.replay is not None:
            return idem.replay_response()

        result = await orchestrator.handle_selection(
            current_user.id, conversation_id, payload.message_id, payload.row_id
        )
        await session.commit()
        return await idem.respond(200, success_body(result.model_dump(mode="json")))


@router.post(
    "/{conversation_id}/resume", response_model=ApiResponse[CommandResult]
)
async def resume_conversation(
    request: Request,
    current_user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
    orchestrator: OrchestratorDep,
    conversation_id: Annotated[int, Path(gt=0)],
    payload: ResumeRequest | None = None,
) -> JSONResponse:
    """恢复会话内的售后任务；不传 task_id 时按「回到上一个问题」处理。

    参数:
        request: 当前请求；用于幂等键读取。
        current_user: 当前登录用户。
        session: 请求级数据库会话。
        redis: 请求级 Redis 客户端；用于幂等。
        orchestrator: 会话编排器。
        conversation_id: 会话内部主键。
        payload: 可选的恢复请求体；为空表示不指定任务。
    """
    task_id = payload.task_id if payload is not None else None
    async with idempotent(
        request, redis, current_user.id, {"task_id": task_id}
    ) as idem:
        if idem.replay is not None:
            return idem.replay_response()

        try:
            result = await orchestrator.resume_conversation(
                current_user.id, conversation_id, task_id
            )
        except TaskExpiredError:
            # 服务已写入取消状态与商品释放；必须先提交，再返回 409。
            await session.commit()
            raise
        await session.commit()
        return await idem.respond(200, success_body(result.model_dump(mode="json")))
