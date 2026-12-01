"""演示数据种子：用户、品类、订单、商品行与物流。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import AppUser
from app.modules.auth.security import hash_password
from app.modules.orders.models import (
    ProductCategory,
    ProductCategorySynonym,
    SalesOrder,
    SalesOrderItem,
    SalesOrderLogistics,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MOCK_ORDERS_PATH = PROJECT_ROOT / "data" / "mock-orders.json"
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

CATEGORY_DEFINITIONS: tuple[tuple[str, str, int, tuple[str, ...]], ...] = (
    ("apparel", "服饰", 1, ("衣服", "服装")),
    ("shoes", "鞋", 2, ("鞋子",)),
    ("bags", "箱包", 3, ("背包", "包")),
    ("digital", "数码", 4, ("电子",)),
    ("home", "家居", 5, ("生活用品",)),
)

CATEGORY_CODES = {name: code for code, name, _sort_no, _synonyms in CATEGORY_DEFINITIONS}

RESET_TABLES = (
    "conversation_message",
    "after_sales_task",
    "conversation",
    "sales_order_logistics",
    "sales_order_item",
    "sales_order",
)


def _load_mock_data() -> dict[str, Any]:
    """读取并解析 data/mock-orders.json。"""
    return json.loads(MOCK_ORDERS_PATH.read_text(encoding="utf-8"))


def _parse_time(value: str | None) -> datetime | None:
    """把 mock 中的上海本地时间字符串转换为 UTC 时间。"""
    if not value:
        return None
    local_time = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=SHANGHAI)
    return local_time.astimezone(UTC)


def _to_decimal(value: Any) -> Decimal:
    """把 JSON 数值转换为两位小数的定点金额。"""
    return Decimal(str(value)).quantize(Decimal("0.01"))


async def _seed_categories(session: AsyncSession) -> dict[str, int]:
    """写入或更新五个标准品类及其同义词，返回品类代码到主键的映射。"""
    category_ids: dict[str, int] = {}
    for code, name, sort_no, synonyms in CATEGORY_DEFINITIONS:
        category = await session.scalar(
            select(ProductCategory).where(ProductCategory.code == code)
        )
        if category is None:
            category = ProductCategory(code=code, name=name, sort_no=sort_no)
            session.add(category)
            await session.flush()
        else:
            category.name = name
            category.sort_no = sort_no
        category_ids[code] = category.id

        for synonym_text in synonyms:
            synonym = await session.scalar(
                select(ProductCategorySynonym).where(
                    ProductCategorySynonym.synonym == synonym_text
                )
            )
            if synonym is None:
                session.add(
                    ProductCategorySynonym(
                        category_id=category.id,
                        synonym=synonym_text,
                    )
                )
    await session.flush()
    return category_ids


async def _seed_users(
    session: AsyncSession, users: list[dict[str, Any]]
) -> dict[str, int]:
    """写入或更新演示用户，返回业务用户编号到主键的映射。"""
    user_ids: dict[str, int] = {}
    for user_data in users:
        user = await session.scalar(
            select(AppUser).where(AppUser.user_no == user_data["user_id"])
        )
        if user is None:
            user = AppUser(
                user_no=user_data["user_id"],
                username=user_data["username"].strip().lower(),
                password_hash=hash_password(user_data["password"]),
                display_name=user_data["name"],
            )
            session.add(user)
            await session.flush()
        else:
            user.username = user_data["username"].strip().lower()
            user.display_name = user_data["name"]
        user_ids[user.user_no] = user.id
    await session.flush()
    return user_ids


async def _seed_order(
    session: AsyncSession,
    order_data: dict[str, Any],
    user_ids: dict[str, int],
    category_ids: dict[str, int],
) -> SalesOrder:
    """写入或更新单笔订单及其商品行、物流记录。"""
    order = await session.scalar(
        select(SalesOrder).where(SalesOrder.order_no == order_data["order_id"])
    )
    if order is None:
        order = SalesOrder(order_no=order_data["order_id"])
        session.add(order)
    order.user_id = user_ids[order_data["user_id"]]
    order.status = ORDER_STATUS_CODES[order_data["status"]]
    order.has_freight_insurance = bool(order_data["has_freight_insurance"])
    order.total_paid = _to_decimal(order_data["total_paid"])
    order.created_at = _parse_time(order_data["created_at"])  # type: ignore[assignment]
    order.paid_at = _parse_time(order_data.get("paid_at"))
    order.shipped_at = _parse_time(order_data.get("shipped_at"))
    order.signed_at = _parse_time(order_data.get("signed_at"))
    await session.flush()

    for item_data in order_data["items"]:
        item = await session.scalar(
            select(SalesOrderItem).where(SalesOrderItem.item_no == item_data["item_id"])
        )
        if item is None:
            item = SalesOrderItem(item_no=item_data["item_id"])
            session.add(item)
        item.order_id = order.id
        item.name = item_data["name"]
        item.spec = item_data.get("spec")
        item.category_id = category_ids[CATEGORY_CODES[item_data["category"]]]
        item.image_url = item_data.get("image")
        item.unit_price = _to_decimal(item_data["unit_price"])
        item.paid_amount = _to_decimal(item_data["paid_amount"])
        item.after_sales_status = ITEM_STATUS_CODES[item_data["after_sales_status"]]
        item.refunded_at = None

    logistics_data = order_data.get("logistics")
    if logistics_data:
        logistics = await session.scalar(
            select(SalesOrderLogistics).where(SalesOrderLogistics.order_id == order.id)
        )
        if logistics is None:
            logistics = SalesOrderLogistics(order_id=order.id)
            session.add(logistics)
        logistics.carrier = logistics_data["carrier"]
        logistics.tracking_no = logistics_data["tracking_no"]
        logistics.latest_node = logistics_data["latest_node"]
        logistics.node_updated_at = _parse_time(  # type: ignore[assignment]
            logistics_data["updated_at"]
        )

    await session.flush()
    return order


async def seed_demo_data(session: AsyncSession) -> None:
    """写入演示用户、品类、订单、商品与物流；不提交事务，由调用方控制。"""
    data = _load_mock_data()
    category_ids = await _seed_categories(session)
    user_ids = await _seed_users(session, data["users"])
    for order_data in data["orders"]:
        await _seed_order(session, order_data, user_ids, category_ids)
    await session.flush()


async def reset_demo_data(session: AsyncSession) -> None:
    """清空业务数据并重新写入演示种子，保留用户与品类字典。"""
    tables = ", ".join(RESET_TABLES)
    await session.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY"))
    await seed_demo_data(session)
