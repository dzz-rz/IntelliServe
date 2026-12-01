"""测试公共 fixture：容器、数据库迁移、会话与演示数据快照。"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from alembic import command

# 本机 Docker 镜像源无法拉取 Ryuk；容器仍由 with 上下文负责启动、停止与清理。
os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SHANGHAI = ZoneInfo("Asia/Shanghai")

ORDER_STATUS_CODES = {
    "待支付": "pending_payment",
    "未发货": "unshipped",
    "在途": "in_transit",
    "已签收": "signed",
    "已完成": "completed",
    "已取消": "cancelled",
    "已退款": "refunded",
}

ITEM_STATUS_CODES = {
    "无": "none",
    "售后中": "in_service",
    "已退款": "refunded",
}

CATEGORY_CODES = {
    "服饰": "apparel",
    "鞋": "shoes",
    "箱包": "bags",
    "数码": "digital",
    "家居": "home",
}


@dataclass(frozen=True)
class SampleItem:
    """演示订单中的商品行快照，供纯规则测试使用，不依赖数据库。"""

    item_no: str
    name: str
    spec: str | None
    category: str
    category_code: str
    unit_price: Decimal
    paid_amount: Decimal
    after_sales_status: str


@dataclass(frozen=True)
class SampleOrder:
    """演示订单快照，供纯规则测试使用，不依赖数据库。"""

    order_no: str
    user_no: str
    status: str
    has_freight_insurance: bool
    total_paid: Decimal
    created_at: datetime
    paid_at: datetime | None
    shipped_at: datetime | None
    signed_at: datetime | None
    items: tuple[SampleItem, ...]


def _parse_shanghai(value: str | None) -> datetime | None:
    """把 mock 数据中的上海本地时间字符串解析为带时区的时间。"""
    if not value:
        return None
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=SHANGHAI)


def _load_sample_orders() -> dict[str, SampleOrder]:
    """从 data/mock-orders.json 构建以订单号为键的演示订单快照。"""
    raw: dict[str, Any] = json.loads(
        (PROJECT_ROOT / "data" / "mock-orders.json").read_text(encoding="utf-8")
    )
    orders: dict[str, SampleOrder] = {}
    for order in raw["orders"]:
        items = tuple(
            SampleItem(
                item_no=item["item_id"],
                name=item["name"],
                spec=item.get("spec"),
                category=item["category"],
                category_code=CATEGORY_CODES[item["category"]],
                unit_price=Decimal(str(item["unit_price"])),
                paid_amount=Decimal(str(item["paid_amount"])),
                after_sales_status=ITEM_STATUS_CODES[item["after_sales_status"]],
            )
            for item in order["items"]
        )
        orders[order["order_id"]] = SampleOrder(
            order_no=order["order_id"],
            user_no=order["user_id"],
            status=ORDER_STATUS_CODES[order["status"]],
            has_freight_insurance=order["has_freight_insurance"],
            total_paid=Decimal(str(order["total_paid"])),
            created_at=_parse_shanghai(order["created_at"]),  # type: ignore[arg-type]
            paid_at=_parse_shanghai(order.get("paid_at")),
            shipped_at=_parse_shanghai(order.get("shipped_at")),
            signed_at=_parse_shanghai(order.get("signed_at")),
            items=items,
        )
    return orders


@pytest.fixture(scope="session")
def postgres_container() -> Iterator[PostgresContainer]:
    """启动一次性的 PostgreSQL 16 容器，供集成测试复用。"""
    with PostgresContainer("postgres:16-alpine", driver="asyncpg") as container:
        yield container


@pytest.fixture(scope="session")
def redis_container() -> Iterator[RedisContainer]:
    """启动一次性的 Redis 6 容器，供后续需要 Redis 的集成测试复用。"""
    with RedisContainer("redis:6-alpine") as container:
        yield container


@pytest.fixture(scope="session")
def migrated_database(postgres_container: PostgresContainer) -> str:
    """对测试容器执行 Alembic 升级，返回异步数据库连接串。"""
    url = postgres_container.get_connection_url()
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    return url


@pytest_asyncio.fixture
async def db_session(migrated_database: str) -> AsyncIterator[AsyncSession]:
    """提供绑定到已迁移测试数据库的异步会话，测试结束后回滚。"""
    engine = create_async_engine(migrated_database)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        try:
            yield session
        finally:
            await session.rollback()
    await engine.dispose()


@pytest.fixture(scope="session")
def sample_orders() -> dict[str, SampleOrder]:
    """返回 data/mock-orders.json 的纯内存快照，供规则类单元测试使用。"""
    return _load_sample_orders()
