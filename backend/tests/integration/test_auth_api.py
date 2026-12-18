"""A-01 登录与令牌接口的集成测试：登录、刷新、登出、当前用户与限流。"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
import pytest_asyncio
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.infra.db import get_session
from app.main import app
from app.modules.auth.repository import TokenStore
from app.modules.auth.service import AuthService
from app.modules.orders.seed import seed_demo_data

pytestmark = pytest.mark.integration

SAME_ORIGIN = {"Origin": "http://testserver"}


class FakeClock:
    """可手动推进的时钟，用于验证 refresh token 宽限期与重放。"""

    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        """返回当前假时间（epoch 秒）。"""
        return self.now

    def advance(self, seconds: float) -> None:
        """把假时间向前推进指定秒数。"""
        self.now += seconds


@dataclass
class AuthEnv:
    """集成测试环境：ASGI 客户端与可控时钟。"""

    client: httpx.AsyncClient
    clock: FakeClock


@pytest_asyncio.fixture
async def auth_env(migrated_database: str, redis_container: object) -> AsyncIterator[AuthEnv]:
    """准备已种子化的数据库、独立 Redis 与应用依赖覆盖，返回测试客户端。"""
    engine = create_async_engine(migrated_database)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        await seed_demo_data(session)
        await session.commit()

    redis_url = (
        f"redis://{redis_container.get_container_host_ip()}:"
        f"{redis_container.get_exposed_port(6379)}/0"
    )
    redis_client = Redis.from_url(redis_url, decode_responses=True)
    await redis_client.flushdb()

    clock = FakeClock()
    app.state.redis = redis_client
    app.state.token_store = TokenStore(redis_client, replay_grace_seconds=30, clock=clock)

    async def override_session() -> AsyncIterator[object]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    # Starlette 的 ServerErrorMiddleware 在发送 500 响应后仍会重抛异常；关闭 raise_app_exceptions
    # 才能在测试里断言统一 500 响应体。
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield AuthEnv(client=client, clock=clock)

    app.dependency_overrides.pop(get_session, None)
    app.state.redis = None
    app.state.token_store = None
    await redis_client.aclose()
    await engine.dispose()


async def _login(
    env: AuthEnv, username: str = "demo1", password: str = "demo1234"
) -> httpx.Response:
    """调用登录接口。"""
    return await env.client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )


async def test_login_returns_access_token_and_http_only_cookie(auth_env: AuthEnv) -> None:
    """登录成功返回统一响应、access token 与 HttpOnly refresh Cookie。"""
    response = await _login(auth_env)

    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200
    assert body["message"] == "成功"
    assert body["data"]["token_type"] == "Bearer"
    assert body["data"]["expires_in"] == 900
    assert body["data"]["refresh_expires_at"].endswith("Z")
    assert body["data"]["access_token"].count(".") == 2
    assert body["data"]["user"] == {
        "user_no": "U10001",
        "username": "demo1",
        "display_name": "演示用户一",
    }
    assert body["request_id"].startswith("req_")
    assert response.headers["X-Request-ID"] == body["request_id"]

    cookie = response.headers["set-cookie"].lower()
    assert "refresh_token=" in cookie
    assert "httponly" in cookie
    assert "path=/api/v1/auth" in cookie
    assert "samesite=strict" in cookie


async def test_login_trims_and_lowercases_username(auth_env: AuthEnv) -> None:
    """用户名去首尾空格并转小写后比对，仍可登录成功。"""
    response = await _login(auth_env, username=" DEMO1 ")

    assert response.status_code == 200
    assert response.json()["data"]["user"]["username"] == "demo1"


async def test_login_rejects_bad_credentials_without_leaking(auth_env: AuthEnv) -> None:
    """错误密码与不存在用户都返回 401，且提示语一致。"""
    wrong_password = await _login(auth_env, password="wrong-password")
    unknown_user = await _login(auth_env, username="ghost", password="demo1234")

    assert wrong_password.status_code == 401
    assert unknown_user.status_code == 401
    assert wrong_password.json()["message"] == "用户名或密码错误"
    assert unknown_user.json()["message"] == wrong_password.json()["message"]


async def test_login_validation_returns_400_with_field_errors(auth_env: AuthEnv) -> None:
    """缺少密码返回 400，并给出字段级 errors。"""
    response = await auth_env.client.post("/api/v1/auth/login", json={"username": "demo1"})

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == 400
    assert any(error["field"] == "password" for error in body["errors"])


async def test_login_rate_limit_returns_429(auth_env: AuthEnv) -> None:
    """同一用户名 + IP 每分钟 5 次失败后第 6 次返回 429。"""
    for _ in range(5):
        response = await _login(auth_env, password="wrong-password")
        assert response.status_code == 401

    blocked = await _login(auth_env, password="wrong-password")

    assert blocked.status_code == 429
    assert blocked.json()["message"] == "登录尝试过多"
    assert int(blocked.headers["Retry-After"]) >= 1


async def test_refresh_rotates_access_and_refresh_tokens(auth_env: AuthEnv) -> None:
    """刷新返回新的 access token，并轮换 refresh Cookie。"""
    login = await _login(auth_env)
    old_refresh = login.cookies["refresh_token"]

    refreshed = await auth_env.client.post("/api/v1/auth/refresh", headers=SAME_ORIGIN)

    assert refreshed.status_code == 200
    body = refreshed.json()
    assert body["code"] == 200
    assert body["data"]["access_token"] != login.json()["data"]["access_token"]
    assert refreshed.cookies["refresh_token"] != old_refresh


async def test_refresh_without_cookie_returns_401(auth_env: AuthEnv) -> None:
    """缺少 refresh Cookie 时刷新返回 401。"""
    response = await auth_env.client.post("/api/v1/auth/refresh", headers=SAME_ORIGIN)

    assert response.status_code == 401
    assert response.json()["message"] == "refresh token 无效或已过期"


async def test_refresh_replay_after_grace_revokes_family(auth_env: AuthEnv) -> None:
    """旧 refresh token 在 30 秒宽限期后重放，撤销整个 family。"""
    login = await _login(auth_env)
    old_refresh = login.cookies["refresh_token"]

    rotated = await auth_env.client.post("/api/v1/auth/refresh", headers=SAME_ORIGIN)
    assert rotated.status_code == 200
    new_refresh = rotated.cookies["refresh_token"]

    auth_env.clock.advance(31)
    auth_env.client.cookies.set("refresh_token", old_refresh)
    replay = await auth_env.client.post("/api/v1/auth/refresh", headers=SAME_ORIGIN)

    assert replay.status_code == 401

    auth_env.client.cookies.set("refresh_token", new_refresh)
    family_revoked = await auth_env.client.post("/api/v1/auth/refresh", headers=SAME_ORIGIN)

    assert family_revoked.status_code == 401


async def test_refresh_within_grace_allows_concurrent_refresh(auth_env: AuthEnv) -> None:
    """轮换后 30 秒宽限期内并发刷新不触发 family 撤销。"""
    login = await _login(auth_env)
    old_refresh = login.cookies["refresh_token"]

    first = await auth_env.client.post("/api/v1/auth/refresh", headers=SAME_ORIGIN)
    assert first.status_code == 200

    auth_env.client.cookies.set("refresh_token", old_refresh)
    concurrent = await auth_env.client.post("/api/v1/auth/refresh", headers=SAME_ORIGIN)

    assert concurrent.status_code == 200
    assert concurrent.json()["code"] == 200
    # 宽限期内并发刷新返回与首次轮换相同的 token，确保一个 family 只有一个活动令牌。
    assert concurrent.cookies["refresh_token"] == first.cookies["refresh_token"]


async def test_logout_is_idempotent_and_revokes_refresh_token(auth_env: AuthEnv) -> None:
    """登出撤销 refresh token、清除 Cookie，重复调用仍返回 200。"""
    login = await _login(auth_env)
    refresh_token = login.cookies["refresh_token"]

    logout = await auth_env.client.post("/api/v1/auth/logout", headers=SAME_ORIGIN)

    assert logout.status_code == 200
    assert logout.json()["message"] == "已退出登录"
    assert logout.json()["data"] is None
    assert "max-age=0" in logout.headers["set-cookie"].lower()

    again = await auth_env.client.post("/api/v1/auth/logout", headers=SAME_ORIGIN)
    assert again.status_code == 200

    auth_env.client.cookies.set("refresh_token", refresh_token)
    refresh = await auth_env.client.post("/api/v1/auth/refresh", headers=SAME_ORIGIN)
    assert refresh.status_code == 401


async def test_me_requires_valid_bearer(auth_env: AuthEnv) -> None:
    """当前用户接口要求有效 Bearer，缺失/非法返回 401，有效返回用户。"""
    missing = await auth_env.client.get("/api/v1/auth/me")

    assert missing.status_code == 401
    assert missing.headers["WWW-Authenticate"] == "Bearer"
    assert missing.json()["code"] == 401

    invalid = await auth_env.client.get(
        "/api/v1/auth/me", headers={"Authorization": "Bearer not-a-token"}
    )
    assert invalid.status_code == 401

    login = await _login(auth_env)
    token = login.json()["data"]["access_token"]
    me = await auth_env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert me.status_code == 200
    assert me.json()["data"]["user"]["user_no"] == "U10001"
    assert me.json()["data"]["user"]["display_name"] == "演示用户一"


async def test_refresh_and_logout_reject_cross_origin(auth_env: AuthEnv) -> None:
    """refresh / logout 携带非同源 Origin 或缺失来源时返回 403。"""
    await _login(auth_env)

    cross_origin_refresh = await auth_env.client.post(
        "/api/v1/auth/refresh", headers={"Origin": "http://evil.example.com"}
    )
    cross_origin_logout = await auth_env.client.post(
        "/api/v1/auth/logout", headers={"Origin": "http://evil.example.com"}
    )
    missing_origin = await auth_env.client.post("/api/v1/auth/refresh")

    assert cross_origin_refresh.status_code == 403
    assert cross_origin_logout.status_code == 403
    assert missing_origin.status_code == 403
    assert cross_origin_refresh.json()["message"] == "来源校验失败"


async def test_unknown_route_returns_unified_envelope(auth_env: AuthEnv) -> None:
    """未匹配路由返回统一 404 响应体与 X-Request-ID。"""
    response = await auth_env.client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    body = response.json()
    assert body["code"] == 404
    assert body["message"] == "资源不存在"
    assert response.headers["X-Request-ID"] == body["request_id"]


async def test_method_not_allowed_returns_unified_envelope(auth_env: AuthEnv) -> None:
    """方法不允许返回统一 405 响应体。"""
    response = await auth_env.client.get("/api/v1/auth/login")

    assert response.status_code == 405
    assert response.json()["code"] == 405


async def test_unhandled_error_returns_500_envelope(
    auth_env: AuthEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未预期异常返回统一 500 响应体，且不泄露内部细节。"""

    async def boom(self: AuthService, username: str, password: str) -> object:
        raise RuntimeError("boom-internal-detail")

    monkeypatch.setattr(AuthService, "login", boom)

    response = await _login(auth_env)

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == 500
    assert body["message"] == "服务端内部错误"
    assert "boom-internal-detail" not in response.text
    assert response.headers["X-Request-ID"] == body["request_id"]


async def test_redis_unavailable_returns_503_envelope(auth_env: AuthEnv) -> None:
    """Redis 不可用时登录返回统一 503 响应体。"""
    dead_redis = Redis.from_url(
        "redis://127.0.0.1:1/0",
        socket_connect_timeout=0.2,
        socket_timeout=0.2,
    )
    live_redis, live_store = app.state.redis, app.state.token_store
    app.state.redis = dead_redis
    try:
        response = await _login(auth_env)
    finally:
        app.state.redis, app.state.token_store = live_redis, live_store
        await dead_redis.aclose()

    assert response.status_code == 503
    assert response.json()["code"] == 503
    assert response.json()["message"] == "服务暂不可用"


async def test_logout_clears_cookie_when_redis_unavailable(auth_env: AuthEnv) -> None:
    """Redis 不可用时登出仍返回 503 并清除 refresh Cookie。"""
    login = await _login(auth_env)
    refresh_token = login.cookies["refresh_token"]
    dead_redis = Redis.from_url(
        "redis://127.0.0.1:1/0",
        socket_connect_timeout=0.2,
        socket_timeout=0.2,
    )
    live_redis, live_store = app.state.redis, app.state.token_store
    app.state.redis = dead_redis
    app.state.token_store = TokenStore(dead_redis)
    auth_env.client.cookies.set("refresh_token", refresh_token)
    try:
        response = await auth_env.client.post("/api/v1/auth/logout", headers=SAME_ORIGIN)
    finally:
        app.state.redis, app.state.token_store = live_redis, live_store
        await dead_redis.aclose()

    assert response.status_code == 503
    assert "max-age=0" in response.headers["set-cookie"].lower()


async def test_client_request_id_is_passed_through(auth_env: AuthEnv) -> None:
    """客户端提供合法 X-Request-ID 时，响应体与响应头复用同一值。"""
    response = await auth_env.client.get(
        "/api/v1/auth/me",
        headers={"X-Request-ID": "req_client_12345"},
    )

    assert response.status_code == 401
    assert response.headers["X-Request-ID"] == "req_client_12345"
    assert response.json()["request_id"] == "req_client_12345"
