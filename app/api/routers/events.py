"""实时事件路由：签发一次性 SSE ticket 与建立事件流。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC
from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Security
from fastapi.responses import JSONResponse
from sse_starlette.sse import EventSourceResponse

from app.api.deps import (
    CurrentUserDep,
    EventBusDep,
    RedisDep,
    SessionDep,
    bearer_scheme,
)
from app.api.schemas import ApiResponse, EventsTicketData
from app.api.sse import SSEConnectionLimiter, SSETicketStore
from app.core.errors import ApiError, success_body
from app.infra.config import get_settings
from app.infra.redis import check_rate_limit
from app.modules.conversation.repository import ConversationRepository

router = APIRouter(prefix="/api/v1/conversations", tags=["实时事件"])

TICKET_RATE_LIMIT = 10
"""SSE ticket 限流：每用户 10 次/分钟。"""

TICKET_RATE_WINDOW_SECONDS = 60
"""SSE ticket 限流窗口秒数。"""


def _iso_utc(value: Any) -> str:
    """把带时区时间格式化为 ISO 8601 UTC 字符串（以 Z 结尾）。

    参数:
        value: 需要格式化的时间；必须带时区。
    """
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


@router.post(
    "/{conversation_id}/events-ticket",
    dependencies=[Security(bearer_scheme)],
    response_model=ApiResponse[EventsTicketData],
)
async def create_events_ticket(
    current_user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
    conversation_id: Annotated[int, Path(gt=0)],
) -> JSONResponse:
    """校验会话归属并签发一次性 SSE ticket。

    参数:
        current_user: 当前登录用户；ticket 与会话归属均按该用户校验。
        session: 请求级数据库会话。
        redis: 请求级 Redis 客户端；用于限流与 ticket 存储。
        conversation_id: 会话内部主键；不存在或越权返回 404。
    """
    await check_rate_limit(
        redis,
        key=f"rate:sse_ticket:{current_user.id}",
        limit=TICKET_RATE_LIMIT,
        window_seconds=TICKET_RATE_WINDOW_SECONDS,
        message="请求过于频繁",
    )
    conversation = await ConversationRepository(session).get(
        current_user.id, conversation_id
    )
    if conversation is None:
        raise ApiError(404, "会话不存在或无权访问")

    settings = get_settings()
    store = SSETicketStore(redis, settings.sse_ticket_ttl_seconds)
    ticket, expires_at = await store.issue(current_user.id, conversation_id)
    response = JSONResponse(
        status_code=200,
        content=success_body(
            {
                "ticket": ticket,
                "conversation_id": conversation_id,
                "expires_at": _iso_utc(expires_at),
            }
        ),
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get(
    "/{conversation_id}/events",
    responses={
        200: {
            "description": "SSE 事件流；事件格式见 04 §7.3",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def stream_events(
    redis: RedisDep,
    event_bus: EventBusDep,
    conversation_id: Annotated[int, Path(gt=0)],
    ticket: Annotated[str | None, Query()] = None,
) -> EventSourceResponse:
    """使用一次性 ticket 建立会话事件流。

    参数:
        redis: 请求级 Redis 客户端；用于 ticket 消费与连接计数。
        event_bus: 事件总线；订阅会话频道并转发事件。
        conversation_id: 会话内部主键；必须与 ticket 记录一致。
        ticket: 一次性 ticket 明文；缺失、过期或已使用返回 401。
    """
    if not ticket:
        raise ApiError(401, "SSE ticket 无效或已使用")

    settings = get_settings()
    record = await SSETicketStore(redis, settings.sse_ticket_ttl_seconds).consume(
        ticket
    )
    if record["conversation_id"] != conversation_id:
        raise ApiError(401, "SSE ticket 无效或已使用")

    user_id = record["user_id"]
    limiter = SSEConnectionLimiter(redis)
    connection_id = await limiter.acquire(user_id)

    async def event_stream() -> AsyncIterator[dict[str, str]]:
        """订阅会话频道并逐条生成 SSE 事件。

        生成器退出（客户端断开、服务关闭）时释放连接计数。
        """
        try:
            async with event_bus.subscribe(conversation_id) as pubsub:
                while True:
                    message = await pubsub.get_message(
                        ignore_subscribe_messages=True, timeout=15.0
                    )
                    if message is None:
                        continue
                    envelope = json.loads(message["data"])
                    yield {
                        "id": envelope["event_id"],
                        "event": envelope["event_type"],
                        "data": json.dumps(envelope, ensure_ascii=False),
                    }
        finally:
            await limiter.release(user_id, connection_id)

    return EventSourceResponse(event_stream(), ping=15)
