"""M-03 订单与商品定位集成测试：唯一 / 候选 / 未找到 / 未指定与用户隔离。"""

from __future__ import annotations

from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import AppUser
from app.modules.orders.seed import seed_demo_data
from app.modules.orders.sqlalchemy_repository import SqlAlchemyOrderRepository
from app.modules.resolution.service import ResolutionKind, ResolutionMode, ResolutionService

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def seeded(db_session: AsyncSession) -> dict[str, int]:
    """写入演示数据并返回登录名到内部用户 ID 的映射。"""
    await seed_demo_data(db_session)
    await db_session.flush()
    rows = (await db_session.execute(select(AppUser.username, AppUser.id))).all()
    return {username: user_id for username, user_id in rows}


def _order_nos(result) -> list[str]:
    """提取候选结果中的订单号，便于断言候选顺序。"""
    return [candidate.order_no for candidate in result.candidates]


def _item_nos(result) -> list[str | None]:
    """提取候选结果中的商品行编号，便于断言候选顺序。"""
    return [candidate.item_no for candidate in result.candidates]


async def test_query_by_order_no_returns_unique_order(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """查询模式下按订单号命中唯一订单，商品行为空。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo1"], ResolutionMode.QUERY, order_hint="1005"
    )

    assert result.kind == ResolutionKind.UNIQUE
    assert result.mode == ResolutionMode.QUERY
    assert result.order is not None
    assert result.order.order_no == "1005"
    assert result.order.status == "in_transit"
    assert result.order.total_paid == Decimal("159.00")
    assert result.item is None
    assert result.candidates == ()


async def test_product_name_same_in_two_orders_returns_candidates(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """「蓝色卫衣」在 1001 与 1010 各一件，返回两个按订单时间倒序的候选。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo1"], ResolutionMode.AFTER_SALES, product_hint="蓝色卫衣"
    )

    assert result.kind == ResolutionKind.CANDIDATES
    assert result.order is None
    assert result.item is None
    assert _item_nos(result) == ["1001-1", "1010-1"]
    assert _order_nos(result) == ["1001", "1010"]
    assert result.candidates[0].row_id == "1001:1001-1"
    assert result.candidates[0].paid_amount == Decimal("199.00")
    assert result.candidates[0].total_paid == Decimal("328.00")
    assert result.candidates[0].after_sales_status == "none"


async def test_category_filter_returns_user_category_candidates(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """品类「服饰」筛选出 U10001 的 1001-1、1001-2、1010-1 三个候选。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo1"], ResolutionMode.AFTER_SALES, category_hint="服饰"
    )

    assert result.kind == ResolutionKind.CANDIDATES
    assert _item_nos(result) == ["1001-1", "1001-2", "1010-1"]


async def test_category_candidates_are_user_scoped(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """U10002 按品类「服饰」筛选只能看到自己的 1008-1 与 1009-1。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo2"], ResolutionMode.AFTER_SALES, category_hint="服饰"
    )

    assert result.kind == ResolutionKind.CANDIDATES
    assert _item_nos(result) == ["1008-1", "1009-1"]


async def test_other_user_order_is_not_found(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """U10002 查询 U10001 的订单 1001 时返回未找到，不暴露订单存在性。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo2"], ResolutionMode.QUERY, order_hint="1001"
    )

    assert result.kind == ResolutionKind.NOT_FOUND
    assert result.order is None
    assert result.item is None
    assert result.candidates == ()


async def test_missing_product_name_is_not_found(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """明确提出不存在的商品名时返回未找到，不降级为未指定。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo1"], ResolutionMode.AFTER_SALES, product_hint="红色连衣裙"
    )

    assert result.kind == ResolutionKind.NOT_FOUND


async def test_no_hint_in_after_sales_mode_is_unspecified(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """售后模式完全没有线索时返回未指定，由 M-01 进入品类澄清。"""
    service = ResolutionService(db_session)

    result = await service.resolve(seeded["demo1"], ResolutionMode.AFTER_SALES)

    assert result.kind == ResolutionKind.UNSPECIFIED
    assert result.order is None
    assert result.item is None
    assert result.candidates == ()


async def test_query_without_hint_returns_recent_order_candidates(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """查询模式未指定订单时按最近下单时间返回订单候选。"""
    service = ResolutionService(db_session)

    result = await service.resolve(seeded["demo1"], ResolutionMode.QUERY)

    assert result.kind == ResolutionKind.CANDIDATES
    assert _order_nos(result) == ["1005", "1001", "1002", "1010", "1003"]
    assert all(candidate.item_no is None for candidate in result.candidates)
    assert all(candidate.row_id.endswith(":") for candidate in result.candidates)
    # 查询模式的订单行用商品名摘要展示。
    assert "蓝色卫衣" in result.candidates[1].name
    assert result.candidates[1].paid_amount is None
    assert result.candidates[1].total_paid == Decimal("328.00")


async def test_unique_product_name_returns_unique_item(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """商品名全库唯一时直接带入订单与商品行。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo1"], ResolutionMode.AFTER_SALES, product_hint="无线耳机"
    )

    assert result.kind == ResolutionKind.UNIQUE
    assert result.order is not None
    assert result.order.order_no == "1002"
    assert result.item is not None
    assert result.item.item_no == "1002-1"
    assert result.item.paid_amount == Decimal("299.00")


async def test_order_hint_with_product_hint_resolves_item_in_order(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """订单号与商品名同时给出时，在该订单内定位商品行。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo1"],
        ResolutionMode.AFTER_SALES,
        order_hint="1001",
        product_hint="灰色短裤",
    )

    assert result.kind == ResolutionKind.UNIQUE
    assert result.order is not None
    assert result.order.order_no == "1001"
    assert result.item is not None
    assert result.item.item_no == "1001-2"


async def test_product_not_in_given_order_is_not_found(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """订单存在但商品名不在该订单内时返回未找到。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo1"],
        ResolutionMode.AFTER_SALES,
        order_hint="1001",
        product_hint="无线耳机",
    )

    assert result.kind == ResolutionKind.NOT_FOUND


async def test_order_hint_only_lists_order_items_when_multiple(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """只给订单号且订单含多件商品时，返回该订单内的商品候选。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo1"], ResolutionMode.AFTER_SALES, order_hint="1001"
    )

    assert result.kind == ResolutionKind.CANDIDATES
    assert _item_nos(result) == ["1001-1", "1001-2"]


async def test_query_by_product_hint_resolves_order(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """查询模式下按商品名反查订单，唯一订单时直接返回订单。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo1"], ResolutionMode.QUERY, product_hint="双肩包"
    )

    assert result.kind == ResolutionKind.UNIQUE
    assert result.order is not None
    assert result.order.order_no == "1005"
    assert result.item is None


async def test_query_category_across_orders_returns_order_candidates(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """查询模式按品类命中多个订单时，按订单去重返回订单候选。"""
    service = ResolutionService(db_session)

    result = await service.resolve(
        seeded["demo1"], ResolutionMode.QUERY, category_hint="服饰"
    )

    assert result.kind == ResolutionKind.CANDIDATES
    assert _order_nos(result) == ["1001", "1010"]
    assert all(candidate.item_no is None for candidate in result.candidates)


async def test_category_synonym_normalization(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """品类归一化同时支持标准名、口语同义词与代码。"""
    service = ResolutionService(db_session)

    assert await service.normalize_category(seeded["demo1"], "服饰") == "apparel"
    assert await service.normalize_category(seeded["demo1"], "衣服") == "apparel"
    assert await service.normalize_category(seeded["demo1"], "鞋子") == "shoes"
    assert await service.normalize_category(seeded["demo1"], "背包") == "bags"
    assert await service.normalize_category(seeded["demo1"], "digital") == "digital"
    assert await service.normalize_category(seeded["demo1"], "  衣服  ") == "apparel"
    assert await service.normalize_category(seeded["demo1"], "文具") is None


async def test_service_accepts_plain_string_mode(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """模式参数允许传入字符串，服务内部统一归一化为枚举。"""
    service = ResolutionService(db_session)

    result = await service.resolve(seeded["demo1"], "query", order_hint="1002")

    assert result.kind == ResolutionKind.UNIQUE
    assert result.mode == ResolutionMode.QUERY


async def test_repository_queries_are_deterministic(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """仓储原语：最近订单倒序、订单号查询、商品名与品类查询均可用。"""
    repository = SqlAlchemyOrderRepository(db_session)

    recent = await repository.list_recent_orders(seeded["demo1"])
    assert [order.order_no for order in recent] == [
        "1005",
        "1001",
        "1002",
        "1010",
        "1003",
    ]

    order = await repository.find_by_order_no(seeded["demo1"], "1001")
    assert order is not None
    assert [item.item_no for item in order.items] == ["1001-1", "1001-2"]

    by_name = await repository.find_items_by_name(seeded["demo1"], "卫衣")
    assert [match.item.item_no for match in by_name] == ["1001-1", "1010-1"]

    by_category = await repository.find_items_by_category(seeded["demo1"], "apparel")
    assert [match.item.item_no for match in by_category] == [
        "1001-1",
        "1001-2",
        "1010-1",
    ]
