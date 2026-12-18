"""Task 12 演示重置接口集成测试：开关、令牌、确认参数、重置与限流。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

import app.api.routers.demo as demo_router
from app.api.routers.demo import RESET_PATH
from app.infra.config import get_settings
from app.modules.auth.models import AppUser
from app.modules.orders.models import ProductCategory, SalesOrder

pytestmark = pytest.mark.integration


async def _reset(
    env: Any,
    *,
    confirm: bool = True,
    token_header: str | None = None,
    idempotency_key: str | None = None,
) -> httpx.Response:
    """调用演示重置接口。

    参数:
        env: 集成测试环境。
        confirm: 请求体 confirm 字段。
        token_header: 可选的 X-Demo-Reset-Token 请求头。
        idempotency_key: 可选幂等键。
    """
    headers = env.auth()
    if token_header is not None:
        headers["X-Demo-Reset-Token"] = token_header
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return await env.client.post(RESET_PATH, headers=headers, json={"confirm": confirm})


async def test_demo_reset_disabled_returns_404(
    api_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DEMO_MODE=false 时接口不可用，返回 404 且不暴露接口存在。"""
    monkeypatch.setattr(
        demo_router, "get_settings", lambda: get_settings().model_copy(update={"demo_mode": False})
    )

    response = await _reset(api_env)

    assert response.status_code == 404
    assert response.json()["message"] == "演示模式未启用"


async def test_demo_reset_requires_matching_token(
    api_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """配置 DEMO_RESET_TOKEN 时，缺失或错误令牌返回 403。"""
    monkeypatch.setattr(
        demo_router,
        "get_settings",
        lambda: get_settings().model_copy(update={"demo_reset_token": "secret-token"}),
    )

    missing = await _reset(api_env)
    wrong = await _reset(api_env, token_header="wrong-token")

    assert missing.status_code == 403
    assert wrong.status_code == 403
    assert wrong.json()["message"] == "演示重置令牌无效"


async def test_demo_reset_requires_confirm_true(api_env: Any) -> None:
    """confirm 不为 true 时返回 400，并给出字段级 errors。"""
    response = await _reset(api_env, confirm=False)

    assert response.status_code == 400
    body = response.json()
    assert any(error["field"] == "confirm" for error in body["errors"])


async def test_demo_reset_restores_seed_and_removes_conversations(api_env: Any) -> None:
    """重置清理会话并恢复 10 笔订单，保留用户与品类。"""
    conversation_id = await api_env.create_conversation()
    sent = await api_env.client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=api_env.auth(),
        json={"text": "今天天气怎么样"},
    )
    assert sent.status_code == 200

    response = await _reset(api_env)

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == "演示数据已重置"
    assert body["data"]["orders_seeded"] == 10
    assert body["data"]["users_kept"] == 2
    assert body["data"]["categories_kept"] == 5
    assert body["data"]["reset_at"].endswith("Z")

    listed = await api_env.client.get("/api/v1/conversations", headers=api_env.auth())
    assert listed.status_code == 200
    assert listed.json()["data"]["total"] == 0

    async with api_env.session_factory() as session:
        orders = await session.scalar(select(func.count()).select_from(SalesOrder))
        users = await session.scalar(select(func.count()).select_from(AppUser))
        categories = await session.scalar(select(func.count()).select_from(ProductCategory))
    assert orders == 10
    assert users == 2
    assert categories == 5


async def test_demo_reset_rate_limit(api_env: Any) -> None:
    """同一用户每分钟只允许重置 1 次。"""
    first = await _reset(api_env)
    second = await _reset(api_env)

    assert first.status_code == 200
    assert second.status_code == 429
    assert int(second.headers["Retry-After"]) >= 1
