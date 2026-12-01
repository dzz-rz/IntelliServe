"""演示种子集成测试：用户、订单、商品、物流与初始售后状态。"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import AppUser
from app.modules.orders.models import ProductCategory, SalesOrder, SalesOrderItem
from app.modules.orders.seed import seed_demo_data

pytestmark = pytest.mark.integration


async def _seed(session: AsyncSession) -> None:
    """在测试会话内写入演示种子。"""
    await seed_demo_data(session)
    await session.flush()


async def test_seed_creates_two_demo_users(db_session: AsyncSession) -> None:
    """断言种子写入 demo1/demo2 两个用户，密码为 argon2id 哈希。"""
    await _seed(db_session)

    users = (await db_session.execute(select(AppUser).order_by(AppUser.user_no))).scalars().all()

    assert [user.username for user in users] == ["demo1", "demo2"]
    assert [user.user_no for user in users] == ["U10001", "U10002"]
    for user in users:
        assert user.password_hash.startswith("$argon2id$")
        assert "demo1234" not in user.password_hash


async def test_seed_assigns_orders_to_expected_users(db_session: AsyncSession) -> None:
    """断言 U10001 / U10002 各自持有计划中的订单。"""
    await _seed(db_session)

    result = await db_session.execute(
        select(AppUser.user_no, SalesOrder.order_no).join(
            SalesOrder, SalesOrder.user_id == AppUser.id
        )
    )
    grouped: dict[str, list[str]] = {}
    for user_no, order_no in result.all():
        grouped.setdefault(user_no, []).append(order_no)

    assert sorted(grouped["U10001"]) == ["1001", "1002", "1003", "1005", "1010"]
    assert sorted(grouped["U10002"]) == ["1004", "1006", "1007", "1008", "1009"]


async def test_seed_sets_freight_insurance_flags(db_session: AsyncSession) -> None:
    """断言只有 1001、1002 两笔订单带运费险。"""
    await _seed(db_session)

    result = await db_session.execute(
        select(SalesOrder.order_no, SalesOrder.has_freight_insurance)
    )
    insured = sorted(order_no for order_no, flag in result.all() if flag)

    assert insured == ["1001", "1002"]


async def test_seed_restores_initial_after_sales_status(db_session: AsyncSession) -> None:
    """断言 1008 商品为售后中、1009 订单与商品为已退款。"""
    await _seed(db_session)

    order_1009 = (
        await db_session.execute(select(SalesOrder).where(SalesOrder.order_no == "1009"))
    ).scalar_one()
    assert order_1009.status == "refunded"

    item_1008 = (
        await db_session.execute(
            select(SalesOrderItem).where(SalesOrderItem.item_no == "1008-1")
        )
    ).scalar_one()
    assert item_1008.after_sales_status == "in_service"

    item_1009 = (
        await db_session.execute(
            select(SalesOrderItem).where(SalesOrderItem.item_no == "1009-1")
        )
    ).scalar_one()
    assert item_1009.after_sales_status == "refunded"


async def test_seed_every_item_has_category(db_session: AsyncSession) -> None:
    """断言每个商品行都能关联到已种子的标准品类。"""
    await _seed(db_session)

    category_ids = set(
        (await db_session.execute(select(ProductCategory.id))).scalars().all()
    )
    item_category_ids = (
        await db_session.execute(select(SalesOrderItem.category_id))
    ).scalars().all()

    assert len(item_category_ids) == 11
    assert set(item_category_ids) <= category_ids
