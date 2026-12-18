"""Task 12 API 集成测试：会话、消息、候选选择、任务命令、幂等、隔离与限流。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.main import app

pytestmark = pytest.mark.integration


def _data(response: httpx.Response) -> Any:
    """返回统一响应体中的 data 字段。

    参数:
        response: 已完成的 HTTP 响应。
    """
    return response.json()["data"]


async def _send(
    env: Any,
    conversation_id: int,
    text: str,
    *,
    token: str | None = None,
    idempotency_key: str | None = None,
) -> httpx.Response:
    """发送一条顾客文本。

    参数:
        env: 集成测试环境。
        conversation_id: 目标会话主键。
        text: 顾客输入文本。
        token: 可选访问令牌；为空时使用 demo1。
        idempotency_key: 可选幂等键。
    """
    headers = env.auth(token)
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return await env.client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=headers,
        json={"text": text},
    )


def _last_card(messages: list[dict[str, Any]], card_type: str) -> dict[str, Any]:
    """返回消息列表中最后一张指定类型的卡片消息。

    参数:
        messages: 消息视图列表。
        card_type: 目标卡片类型。
    """
    cards = [
        message
        for message in messages
        if message.get("message_type") == "card" and message.get("card_type") == card_type
    ]
    assert cards, f"未找到 {card_type} 卡片"
    return cards[-1]


async def _create_return_task(env: Any, conversation_id: int) -> tuple[int, dict[str, Any]]:
    """通过「我要退蓝色卫衣 → 选择 1001-1」创建退货任务。

    参数:
        env: 集成测试环境。
        conversation_id: 目标会话主键。
    返回:
        `(task_id, confirm_return_card_message)`。
    """
    candidate_response = await _send(env, conversation_id, "我要退蓝色卫衣")
    assert candidate_response.status_code == 200, candidate_response.text
    candidate = _last_card(_data(candidate_response)["created_messages"], "candidate")
    row = next(
        row for row in candidate["content"]["rows"] if row["order_no"] == "1001"
    )

    selection = await env.client.post(
        f"/api/v1/conversations/{conversation_id}/selections",
        headers={**env.auth(), "Idempotency-Key": "select-1001-1"},
        json={"message_id": candidate["message_id"], "row_id": row["row_id"]},
    )
    assert selection.status_code == 200, selection.text
    data = _data(selection)
    confirm_card = _last_card(data["created_messages"], "confirm_return")
    assert data["tasks"], "选择候选后应返回新建任务"
    return int(data["tasks"][0]["task_id"]), confirm_card


async def test_business_endpoints_require_auth(api_env: Any) -> None:
    """未登录访问业务接口统一返回 401。"""
    requests = [
        ("GET", "/api/v1/conversations"),
        ("POST", "/api/v1/conversations"),
        ("GET", "/api/v1/conversations/1"),
        ("GET", "/api/v1/conversations/1/messages"),
        ("POST", "/api/v1/conversations/1/messages"),
        ("POST", "/api/v1/conversations/1/resume"),
        ("GET", "/api/v1/conversations/1/tasks"),
        ("GET", "/api/v1/conversations/1/tasks/1"),
        ("POST", "/api/v1/conversations/1/tasks/1/confirm-refund"),
        ("GET", "/api/v1/conversations/1/tasks/1/waybill"),
    ]

    for method, path in requests:
        kwargs: dict[str, Any] = {"json": {}} if method == "POST" else {}
        response = await api_env.client.request(method, path, **kwargs)
        assert response.status_code == 401, f"{method} {path} -> {response.status_code}"
        assert response.json()["code"] == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_conversation_list_create_snapshot_and_history(api_env: Any) -> None:
    """会话新建、列表、快照、历史消息与标题更新。"""
    created = await api_env.client.post(
        "/api/v1/conversations", headers=api_env.auth(), json={}
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["message"] == "创建成功"
    conversation = body["data"]["conversation"]
    conversation_id = conversation["conversation_id"]
    assert conversation["title"] == "新会话"
    assert body["data"]["messages"] == []
    assert body["data"]["tasks"] == []

    listed = await api_env.client.get("/api/v1/conversations", headers=api_env.auth())
    assert listed.status_code == 200
    ids = [item["conversation_id"] for item in _data(listed)["items"]]
    assert conversation_id in ids

    sent = await _send(api_env, conversation_id, "今天天气怎么样")
    assert sent.status_code == 200, sent.text
    assert [message["sender_type"] for message in _data(sent)["created_messages"]] == [
        "user",
        "assistant",
    ]

    snapshot = await api_env.client.get(
        f"/api/v1/conversations/{conversation_id}",
        headers=api_env.auth(),
        params={"message_limit": 50},
    )
    assert snapshot.status_code == 200
    snapshot_data = _data(snapshot)
    assert snapshot_data["conversation"]["title"] == "今天天气怎么样"
    assert [message["seq_no"] for message in snapshot_data["messages"]] == [1, 2]

    history = await api_env.client.get(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=api_env.auth(),
        params={"limit": 1, "before_seq": 2},
    )
    assert history.status_code == 200
    page = _data(history)
    assert [item["seq_no"] for item in page["items"]] == [1]
    assert page["has_more"] is False


async def test_after_sales_candidate_selection_confirm_ship_and_waybill(
    api_env: Any,
) -> None:
    """退货主流程：候选卡 → 确认退货 → 面单 → 我已寄出。"""
    conversation_id = await api_env.create_conversation()
    task_id, confirm_card = await _create_return_task(api_env, conversation_id)
    assert confirm_card["task_id"] == task_id
    assert confirm_card["content"]["item"]["item_no"] == "1001-1"
    assert confirm_card["content"]["refund_amount"] == "199.00"

    task_list = await api_env.client.get(
        f"/api/v1/conversations/{conversation_id}/tasks",
        headers=api_env.auth(),
        params={"status": "unfinished"},
    )
    assert task_list.status_code == 200
    listed = _data(task_list)
    assert listed["total"] == 1
    assert listed["items"][0]["status"] == "confirm"
    assert listed["items"][0]["allowed_actions"] == ["confirm_return"]

    detail = await api_env.client.get(
        f"/api/v1/conversations/{conversation_id}/tasks/{task_id}",
        headers=api_env.auth(),
    )
    assert detail.status_code == 200
    assert _data(detail)["task"]["task_id"] == task_id

    confirmed = await api_env.client.post(
        f"/api/v1/conversations/{conversation_id}/tasks/{task_id}/confirm-return",
        headers=api_env.auth(),
        json={"reason": "no_reason"},
    )
    assert confirmed.status_code == 200, confirmed.text
    confirmed_data = _data(confirmed)
    assert confirmed_data["tasks"][0]["status"] == "pending_pickup"
    assert confirmed_data["tasks"][0]["allowed_actions"] == ["ship", "view_waybill"]
    assert confirmed_data["waybill"]["waybill_no"].startswith("SF")
    assert confirmed_data["waybill"]["recipient_phone_masked"] == "138****6688"
    progress = _last_card(confirmed_data["created_messages"], "progress")
    assert progress["content"]["status"] == "pending_pickup"

    waybill = await api_env.client.get(
        f"/api/v1/conversations/{conversation_id}/tasks/{task_id}/waybill",
        headers=api_env.auth(),
    )
    assert waybill.status_code == 200
    assert _data(waybill)["waybill"]["item"]["item_no"] == "1001-1"

    shipped = await api_env.client.post(
        f"/api/v1/conversations/{conversation_id}/tasks/{task_id}/ship",
        headers=api_env.auth(),
        json={},
    )
    assert shipped.status_code == 200, shipped.text
    shipped_data = _data(shipped)
    assert shipped_data["tasks"][0]["status"] == "merchant"
    assert shipped_data["updated_messages"][0]["message_id"] == progress["message_id"]
    assert shipped_data["updated_messages"][0]["content"]["status"] == "merchant"


async def test_direct_refund_flow(api_env: Any) -> None:
    """未发货 / 在途订单走直接退款，确认后整单退款。"""
    conversation_id = await api_env.create_conversation()

    candidate = await _send(api_env, conversation_id, "订单 1005 退款")
    assert candidate.status_code == 200, candidate.text
    confirm_card = _last_card(_data(candidate)["created_messages"], "confirm_refund")
    task_id = int(confirm_card["task_id"])
    assert confirm_card["content"]["refund_amount"] == "159.00"

    confirmed = await api_env.client.post(
        f"/api/v1/conversations/{conversation_id}/tasks/{task_id}/confirm-refund",
        headers=api_env.auth(),
        json={},
    )
    assert confirmed.status_code == 200, confirmed.text
    data = _data(confirmed)
    assert data["tasks"][0]["status"] == "done"
    assert data["tasks"][0]["allowed_actions"] == []
    assert all(
        item["after_sales_status"] == "refunded"
        for item in data["tasks"][0]["order_items"]
    )
    assert _last_card(data["created_messages"], "progress")["content"]["status"] == "done"


async def test_query_faq_and_unknown_branches(api_env: Any) -> None:
    """订单查询、FAQ 与未知意图均返回 200 与助手消息。"""
    conversation_id = await api_env.create_conversation()

    query = await _send(api_env, conversation_id, "订单 1005 到哪了")
    assert query.status_code == 200
    order_card = _last_card(_data(query)["created_messages"], "order")
    assert order_card["content"]["order_no"] == "1005"

    faq = await _send(api_env, conversation_id, "运费谁出")
    assert faq.status_code == 200
    faq_message = _data(faq)["created_messages"][-1]
    assert faq_message["message_type"] == "text"
    assert faq_message["content_text"]

    unknown = await _send(api_env, conversation_id, "今天天气怎么样")
    assert unknown.status_code == 200
    unknown_message = _data(unknown)["created_messages"][-1]
    assert unknown_message["message_type"] == "text"
    assert unknown_message["content_text"]


async def test_user_isolation_returns_404(api_env: Any) -> None:
    """其他用户不能读取会话、任务或消息，统一返回 404。"""
    conversation_id = await api_env.create_conversation()
    task_id, _card = await _create_return_task(api_env, conversation_id)
    demo2_token = await api_env.login("demo2")

    snapshot = await api_env.client.get(
        f"/api/v1/conversations/{conversation_id}",
        headers=api_env.auth(demo2_token),
    )
    messages = await api_env.client.get(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=api_env.auth(demo2_token),
    )
    task = await api_env.client.get(
        f"/api/v1/conversations/{conversation_id}/tasks/{task_id}",
        headers=api_env.auth(demo2_token),
    )
    confirm = await api_env.client.post(
        f"/api/v1/conversations/{conversation_id}/tasks/{task_id}/confirm-refund",
        headers=api_env.auth(demo2_token),
        json={},
    )

    assert snapshot.status_code == 404
    assert messages.status_code == 404
    assert task.status_code == 404
    assert confirm.status_code == 404
    assert snapshot.json()["message"] == "会话不存在或无权访问"


async def test_idempotency_replay_and_conflict(api_env: Any) -> None:
    """同 key 同 body 重放首次响应；同 key 不同 body 返回 409。"""
    headers = {**api_env.auth(), "Idempotency-Key": "idem-conversation-1"}
    first = await api_env.client.post("/api/v1/conversations", headers=headers, json={})
    second = await api_env.client.post("/api/v1/conversations", headers=headers, json={})

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.headers.get("Idempotent-Replay") == "true"
    assert _data(first)["conversation"]["conversation_id"] == _data(second)[
        "conversation"
    ]["conversation_id"]

    conversation_id = int(_data(first)["conversation"]["conversation_id"])
    message_key = "idem-message-1"
    message_headers = {**api_env.auth(), "Idempotency-Key": message_key}
    message_first = await api_env.client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=message_headers,
        json={"text": "今天天气怎么样"},
    )
    message_replay = await api_env.client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=message_headers,
        json={"text": "今天天气怎么样"},
    )
    assert message_first.status_code == 200
    assert message_replay.status_code == 200
    assert message_replay.headers.get("Idempotent-Replay") == "true"
    assert _data(message_first) == _data(message_replay)

    conflict = await api_env.client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=message_headers,
        json={"text": "运费谁出"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["message"] == "幂等键重复使用"


async def test_invalid_idempotency_key_returns_400(api_env: Any) -> None:
    """非法 Idempotency-Key 格式返回 400，不执行写操作。"""
    response = await api_env.client.post(
        "/api/v1/conversations",
        headers={**api_env.auth(), "Idempotency-Key": "bad key with spaces"},
        json={},
    )

    assert response.status_code == 400
    assert response.json()["message"] == "Idempotency-Key 格式不合法"


async def test_validation_error_contains_field(api_env: Any) -> None:
    """空白文本返回 400，并包含字段级 errors。"""
    conversation_id = await api_env.create_conversation()

    response = await _send(api_env, conversation_id, "   ")

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == 400
    assert any(error["field"] == "text" for error in body["errors"])
    assert body["request_id"]


async def test_status_conflict_contains_current_task(api_env: Any) -> None:
    """重复确认且原因不同返回 409，context.current_task 提供最新状态。"""
    conversation_id = await api_env.create_conversation()
    task_id, _card = await _create_return_task(api_env, conversation_id)

    first = await api_env.client.post(
        f"/api/v1/conversations/{conversation_id}/tasks/{task_id}/confirm-return",
        headers=api_env.auth(),
        json={"reason": "no_reason"},
    )
    assert first.status_code == 200

    conflict = await api_env.client.post(
        f"/api/v1/conversations/{conversation_id}/tasks/{task_id}/confirm-return",
        headers=api_env.auth(),
        json={"reason": "quality_issue"},
    )
    assert conflict.status_code == 409
    current_task = conflict.json()["context"]["current_task"]
    assert current_task["task_id"] == task_id
    assert current_task["status"] == "pending_pickup"
    assert current_task["status_label"] == "待寄回"


async def test_send_message_rate_limit(api_env: Any) -> None:
    """发送消息超过 30 次/分钟返回 429 与 Retry-After。"""
    conversation_id = await api_env.create_conversation()

    for index in range(30):
        response = await _send(api_env, conversation_id, f"今天天气怎么样 {index}")
        assert response.status_code == 200, response.text

    blocked = await _send(api_env, conversation_id, "今天天气怎么样 31")

    assert blocked.status_code == 429
    assert blocked.json()["message"] == "请求过于频繁"
    assert int(blocked.headers["Retry-After"]) >= 1


async def test_cors_allows_configured_origin_and_headers(api_env: Any) -> None:
    """CORS 仅允许配置来源，并放行鉴权与幂等相关请求头。"""
    allowed = await api_env.client.options(
        "/api/v1/conversations",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": (
                "authorization,content-type,idempotency-key,x-request-id,x-demo-reset-token"
            ),
        },
    )
    denied = await api_env.client.options(
        "/api/v1/conversations",
        headers={
            "Origin": "http://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    allowed_headers = allowed.headers["access-control-allow-headers"].lower()
    for header in (
        "authorization",
        "content-type",
        "idempotency-key",
        "x-request-id",
        "x-demo-reset-token",
    ):
        assert header in allowed_headers
    assert "access-control-allow-origin" not in denied.headers


def test_openapi_declares_bearer_security_and_response_schemas() -> None:
    """OpenAPI 声明 BearerAuth 安全方案与响应 DTO。"""
    schema = app.openapi()

    assert schema["components"]["securitySchemes"]["BearerAuth"]["scheme"] == "bearer"
    conversation_list = schema["paths"]["/api/v1/conversations"]["get"]
    assert {"BearerAuth": []} in conversation_list.get("security", [])
    schemas = schema["components"]["schemas"]
    assert "ConversationSnapshot" in schemas
    assert "CommandResult" in schemas
    assert "TaskView" in schemas
    response_schema = conversation_list["responses"]["200"]["content"][
        "application/json"
    ]["schema"]
    assert response_schema["$ref"].startswith("#/components/schemas/")
