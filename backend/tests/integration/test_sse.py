"""Task 12 SSE 集成测试：一次性 ticket、事件信封与实时推送。"""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from typing import Any

import httpx
import pytest

from app.main import app

pytestmark = pytest.mark.integration


async def _issue_ticket(env: Any, conversation_id: int) -> httpx.Response:
    """为指定会话申请一次性 SSE ticket。

    参数:
        env: 集成测试环境。
        conversation_id: 会话内部主键。
    """
    return await env.client.post(
        f"/api/v1/conversations/{conversation_id}/events-ticket",
        headers=env.auth(),
    )


async def _collect_sse(
    env: Any,
    conversation_id: int,
    ticket: str,
    publish_event: Any,
    *,
    marker: bytes = b"event: task.updated",
    wait_seconds: float = 5.0,
) -> tuple[dict[str, Any], bytes]:
    """直接驱动 ASGI 应用读取 SSE，并在收到目标事件后模拟客户端断开。

    httpx 的 ASGI 传输不会主动发送 `http.disconnect`，而 `EventSourceResponse`
    会等待该消息才结束；因此这里使用受控的 receive/send 调用应用。

    参数:
        env: 集成测试环境。
        conversation_id: 会话内部主键。
        ticket: 一次性 SSE ticket。
        publish_event: 无参异步函数；在连接建立后发布事件。
        marker: 命中后触发客户端断开的响应片段。
        wait_seconds: 等待应用结束的秒数。
    返回:
        `(http.response.start 消息, 全部响应体字节)`。
    """
    path = f"/api/v1/conversations/{conversation_id}/events"
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": f"ticket={ticket}".encode(),
        "root_path": "",
        "headers": [(b"host", b"testserver"), (b"accept", b"text/event-stream")],
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 43210),
    }
    start: dict[str, Any] = {}
    chunks: list[bytes] = []
    disconnected = asyncio.Event()

    async def receive() -> dict[str, str]:
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            start.update(message)
            return
        if message["type"] != "http.response.body":
            return
        body = message.get("body", b"")
        chunks.append(body)
        if marker in body:
            disconnected.set()

    async def publish_after_subscribe() -> None:
        await asyncio.sleep(0.2)
        await publish_event()

    app_task = asyncio.create_task(app(scope, receive, send))
    publisher = asyncio.create_task(publish_after_subscribe())
    try:
        await asyncio.wait_for(app_task, timeout=wait_seconds)
    finally:
        disconnected.set()
        publisher.cancel()
        if not app_task.done():
            app_task.cancel()
            with suppress(asyncio.CancelledError):
                await app_task
    return start, b"".join(chunks)


async def test_ticket_is_one_time_and_bound_to_conversation(api_env: Any) -> None:
    """ticket 一次性、与会话绑定；错会话或重复使用均返回 401。"""
    conversation_a = await api_env.create_conversation()
    conversation_b = await api_env.create_conversation()

    issued = await _issue_ticket(api_env, conversation_a)
    assert issued.status_code == 200
    body = issued.json()
    assert body["code"] == 200
    assert body["data"]["conversation_id"] == conversation_a
    assert body["data"]["ticket"].startswith("st_")
    assert issued.headers["Cache-Control"] == "no-store"
    ticket = body["data"]["ticket"]

    wrong_conversation = await api_env.client.get(
        f"/api/v1/conversations/{conversation_b}/events",
        params={"ticket": ticket},
    )
    reused = await api_env.client.get(
        f"/api/v1/conversations/{conversation_a}/events",
        params={"ticket": ticket},
    )

    assert wrong_conversation.status_code == 401
    assert wrong_conversation.json()["message"] == "SSE ticket 无效或已使用"
    assert reused.status_code == 401


async def test_ticket_rate_limit(api_env: Any) -> None:
    """同一用户每分钟申请 ticket 超过 10 次返回 429。"""
    conversation_id = await api_env.create_conversation()

    for _ in range(10):
        response = await _issue_ticket(api_env, conversation_id)
        assert response.status_code == 200, response.text

    blocked = await _issue_ticket(api_env, conversation_id)

    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1


async def test_stream_delivers_task_updated_with_updated_at(api_env: Any) -> None:
    """SSE 流按信封推送 task.updated，且负载包含 Task.updated_at。"""
    conversation_id = await api_env.create_conversation()
    issued = await _issue_ticket(api_env, conversation_id)
    ticket = issued.json()["data"]["ticket"]

    task_payload = {
        "task_id": 7,
        "conversation_id": conversation_id,
        "task_type": "return",
        "status": "merchant",
        "updated_at": "2026-11-30T06:25:00Z",
        "allowed_actions": ["view_waybill"],
    }

    async def publish_event() -> None:
        """连接建立后发布一条 task.updated 事件。"""
        await api_env.event_bus.publish(
            conversation_id,
            {"type": "task.updated", "task": task_payload},
        )

    start, body = await _collect_sse(
        api_env, conversation_id, ticket, publish_event
    )

    assert start["status"] == 200
    headers = dict(start["headers"])
    assert headers[b"content-type"].startswith(b"text/event-stream")

    text = body.decode("utf-8")
    assert "event: task.updated" in text
    data_line = next(
        line for line in text.splitlines() if line.startswith("data:")
    )
    envelope = json.loads(data_line.removeprefix("data: ").strip())
    assert envelope["event_type"] == "task.updated"
    assert envelope["conversation_id"] == conversation_id
    assert envelope["event_id"].startswith(f"evt_{conversation_id}_")
    assert envelope["data"]["task"]["updated_at"] == "2026-11-30T06:25:00Z"


async def test_connection_limit_per_user(api_env: Any) -> None:
    """同一用户最多同时保持 5 条 SSE 连接，超过返回 429。"""
    from app.api.sse import MAX_CONNECTIONS_PER_USER, SSEConnectionLimiter
    from app.core.errors import ApiError

    limiter = SSEConnectionLimiter(api_env.redis)
    connections = [
        await limiter.acquire(999) for _ in range(MAX_CONNECTIONS_PER_USER)
    ]

    with pytest.raises(ApiError) as exc_info:
        await limiter.acquire(999)

    assert exc_info.value.status_code == 429
    for connection_id in connections:
        await limiter.release(999, connection_id)


async def test_event_bus_assigns_incrementing_event_ids(api_env: Any) -> None:
    """EventBus 按会话递增分配 event_id，并保留事件负载。"""
    conversation_id = await api_env.create_conversation()

    async with api_env.event_bus.subscribe(conversation_id) as pubsub:
        await api_env.event_bus.publish(
            conversation_id,
            {"type": "conversation.updated", "conversation": {"conversation_id": conversation_id}},
        )
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2.0)
        assert message is not None
        envelope = json.loads(message["data"])
        assert envelope["event_id"] == f"evt_{conversation_id}_1"
        assert envelope["data"]["conversation"]["conversation_id"] == conversation_id
