"""Task 12 集成测试公共环境：已种子化数据库、独立 Redis 与确定性意图模型。

真实大模型通过 `app.state.intent_service` 注入确定性的 `RuleIntentModel`，
测试不访问网络；所有订单来自演示种子，基准日固定为 2026-11-30。
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest_asyncio
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.sse import EventBus
from app.infra.db import get_session
from app.main import app
from app.modules.auth.models import AppUser
from app.modules.auth.repository import TokenStore
from app.modules.intent.schemas import FaqTopic, Intent, IntentResult
from app.modules.intent.service import IntentService
from app.modules.orders.seed import reset_demo_data

CATEGORY_WORDS: dict[str, str] = {
    "服饰": "apparel",
    "衣服": "apparel",
    "服装": "apparel",
    "鞋": "shoes",
    "鞋子": "shoes",
    "箱包": "bags",
    "背包": "bags",
    "包": "bags",
    "数码": "digital",
    "电子": "digital",
    "家居": "home",
    "生活用品": "home",
}
"""测试中可直接命中的品类中文名到标准品类代码的映射。"""

PRODUCT_NAMES: tuple[str, ...] = (
    "蓝色卫衣",
    "灰色短裤",
    "保温杯",
    "运动鞋",
    "双肩包",
    "无线耳机",
    "台灯",
    "机械键盘",
    "条纹衬衫",
    "棒球帽",
)
"""测试用商品名；假模型按子串匹配抽取 product_hint。"""

ORDER_NO_PATTERN = re.compile(r"(\d{4})")
"""测试用订单号正则：演示订单号均为四位数字。"""


def _product_hint(text: str) -> str | None:
    """从文本中抽取测试用商品名；未提到商品时返回空。

    参数:
        text: 顾客输入文本。
    """
    for name in PRODUCT_NAMES:
        if name in text:
            return name
    return None


def _order_hint(text: str) -> str | None:
    """从文本中抽取四位订单号；未提到订单号时返回空。

    参数:
        text: 顾客输入文本。
    """
    match = ORDER_NO_PATTERN.search(text)
    return match.group(1) if match else None


class RuleIntentModel:
    """测试用确定性意图模型：按关键词归类，不访问网络。"""

    async def classify(
        self,
        text: str,
        clarification: str | None = None,
        recent_context: list[object] | None = None,
    ) -> IntentResult:
        """按固定关键词把顾客文本分类为意图结果。

        参数:
            text: 顾客本次输入文本。
            clarification: 会话当前待澄清状态；本实现不区分。
            recent_context: 最近对话上下文；本实现不区分。
        """
        del clarification, recent_context
        value = text.strip()
        if value in ("回到上一个问题", "继续刚才的", "继续"):
            return IntentResult(intent=Intent.RESUME, confidence=0.99)
        if "运费" in value:
            return IntentResult(
                intent=Intent.FAQ, faq_topic=FaqTopic.FREIGHT, confidence=0.99
            )
        if "到账" in value:
            return IntentResult(
                intent=Intent.FAQ, faq_topic=FaqTopic.REFUND_ARRIVAL, confidence=0.99
            )
        if "寄回地址" in value or "寄到哪里" in value:
            return IntentResult(
                intent=Intent.FAQ, faq_topic=FaqTopic.RETURN_ADDRESS, confidence=0.99
            )
        if any(keyword in value for keyword in ("到哪", "物流", "查询", "查")):
            return IntentResult(
                intent=Intent.QUERY_ORDER,
                order_id_hint=_order_hint(value),
                confidence=0.99,
            )
        if any(keyword in value for keyword in ("退", "退款", "不要了")):
            return IntentResult(
                intent=Intent.AFTER_SALES,
                order_id_hint=_order_hint(value),
                product_hint=_product_hint(value),
                category_hint=CATEGORY_WORDS.get(value),
                confidence=0.99,
            )
        if "订单" in value:
            return IntentResult(
                intent=Intent.QUERY_ORDER,
                order_id_hint=_order_hint(value),
                confidence=0.99,
            )
        return IntentResult(intent=Intent.UNKNOWN, confidence=0.1)


@dataclass
class ApiEnv:
    """集成测试环境：ASGI 客户端、Redis、会话工厂与登录用户。"""

    client: httpx.AsyncClient
    redis: Redis
    session_factory: async_sessionmaker[AsyncSession]
    access_token: str
    user_ids: dict[str, int]
    event_bus: EventBus

    def auth(self, token: str | None = None) -> dict[str, str]:
        """返回携带 access token 的请求头。

        参数:
            token: 可选的访问令牌；为空时使用默认登录用户 demo1 的令牌。
        """
        return {"Authorization": f"Bearer {token or self.access_token}"}

    async def login(self, username: str, password: str = "demo1234") -> str:
        """登录指定演示账号并返回 access token。

        参数:
            username: 演示账号登录名，如 demo1 / demo2。
            password: 演示账号密码，默认 demo1234。
        """
        response = await self.client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": password},
        )
        assert response.status_code == 200, response.text
        return str(response.json()["data"]["access_token"])

    async def create_conversation(self, token: str | None = None) -> int:
        """通过接口新建会话并返回会话主键。

        参数:
            token: 可选的访问令牌；为空时使用 demo1。
        """
        response = await self.client.post(
            "/api/v1/conversations", headers=self.auth(token), json={}
        )
        assert response.status_code == 200, response.text
        return int(response.json()["data"]["conversation"]["conversation_id"])


@pytest_asyncio.fixture
async def api_env(migrated_database: str, redis_container: object) -> AsyncIterator[ApiEnv]:
    """准备已种子化数据库、独立 Redis、确定性意图模型与已登录客户端。

    参数:
        migrated_database: 已执行 Alembic 迁移的异步数据库连接串。
        redis_container: 一次性 Redis 容器，提供独立 Redis 端口。
    """
    engine = create_async_engine(migrated_database)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        # 每个用例从演示基线开始，避免前一个用例遗留的未完成任务占用商品。
        await reset_demo_data(session)
        await session.commit()
        rows = (await session.execute(select(AppUser.username, AppUser.id))).all()
        user_ids = {username: user_id for username, user_id in rows}

    redis_url = (
        f"redis://{redis_container.get_container_host_ip()}:"
        f"{redis_container.get_exposed_port(6379)}/0"
    )
    redis_client = Redis.from_url(redis_url, decode_responses=True)
    await redis_client.flushdb()

    event_bus = EventBus(redis_client)
    app.state.redis = redis_client
    app.state.token_store = TokenStore(redis_client)
    app.state.event_bus = event_bus
    app.state.intent_service = IntentService(RuleIntentModel())
    app.state.orchestrator_factory = None
    app.state.task_service_factory = None
    app.state.arq_pool = None

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": "demo1", "password": "demo1234"},
        )
        assert login.status_code == 200, login.text
        access_token = str(login.json()["data"]["access_token"])
        yield ApiEnv(
            client=client,
            redis=redis_client,
            session_factory=session_factory,
            access_token=access_token,
            user_ids=user_ids,
            event_bus=event_bus,
        )

    app.dependency_overrides.pop(get_session, None)
    app.state.redis = None
    app.state.token_store = None
    app.state.event_bus = None
    app.state.intent_service = None
    app.state.orchestrator_factory = None
    app.state.task_service_factory = None
    app.state.arq_pool = None
    await redis_client.aclose()
    await engine.dispose()


def json_data(response: httpx.Response) -> Any:
    """返回统一响应体中的 data 字段。

    参数:
        response: 已完成的 HTTP 响应。
    """
    return response.json()["data"]
