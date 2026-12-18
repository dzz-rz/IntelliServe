"""数据库结构集成测试：表、约束、索引与任务状态不变式。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {
    "app_user",
    "product_category",
    "product_category_synonym",
    "sales_order",
    "sales_order_item",
    "sales_order_logistics",
    "conversation",
    "after_sales_task",
    "conversation_message",
}

ALLOWED_TASK_STATUSES = ("confirm", "pending_pickup", "merchant", "done", "cancelled")

TASK_DEFAULTS = {
    "user_id": 1,
    "conversation_id": 1,
    "order_id": 1,
    "order_item_id": None,
    "task_type": "refund",
    "status": "confirm",
    "return_reason": None,
    "refund_amount": 10.00,
    "waybill_no": None,
    "waybill_barcode": None,
    "confirmed_at": None,
    "shipped_at": None,
    "refunded_at": None,
    "cancelled_at": None,
    "is_active": True,
    "suspended_at": None,
}


async def _insert_task(session: AsyncSession, **overrides: object) -> None:
    """按默认字段插入一条售后任务，允许覆盖任意列。"""
    values = {**TASK_DEFAULTS, **overrides}
    columns = ", ".join(values)
    placeholders = ", ".join(f":{name}" for name in values)
    await session.execute(
        text(f"INSERT INTO after_sales_task ({columns}) VALUES ({placeholders})"), values
    )


async def _count(session: AsyncSession, sql: str) -> int:
    """执行返回单列计数的查询。"""
    result = await session.execute(text(sql))
    return int(result.scalar_one())


async def test_table_set_and_no_foreign_keys(db_session: AsyncSession) -> None:
    """断言 9 张业务表存在且数据库中没有物理外键。"""
    result = await db_session.execute(
        text(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
            "AND table_name <> 'alembic_version'"
        )
    )
    assert set(result.scalars().all()) == EXPECTED_TABLES

    foreign_keys = await _count(
        db_session,
        "SELECT count(*) FROM information_schema.table_constraints "
        "WHERE table_schema = 'public' AND constraint_type = 'FOREIGN KEY'",
    )
    assert foreign_keys == 0


async def test_constraint_and_partial_index_counts(db_session: AsyncSession) -> None:
    """断言 UNIQUE 13 个、CHECK 39 个、部分唯一索引 3 个。"""
    unique_count = await _count(
        db_session,
        "SELECT count(*) FROM information_schema.table_constraints "
        "WHERE table_schema = 'public' AND constraint_type = 'UNIQUE'",
    )
    # PostgreSQL 会为 NOT NULL 生成形如 ``*_not_null`` 的 CHECK 条目，
    # 这里只统计 schema.sql 中显式命名的 ck_* 业务检查约束。
    check_count = await _count(
        db_session,
        "SELECT count(*) FROM information_schema.table_constraints "
        "WHERE table_schema = 'public' AND constraint_type = 'CHECK' "
        "AND constraint_name LIKE 'ck\\_%'",
    )
    partial_unique = await _count(
        db_session,
        "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public' "
        "AND indexdef LIKE 'CREATE UNIQUE INDEX%' AND indexdef LIKE '%WHERE%'",
    )
    assert unique_count == 13
    assert check_count == 39
    assert partial_unique == 3


async def test_task_status_enum_values(db_session: AsyncSession) -> None:
    """断言任务状态检查约束只允许五个已确认状态。"""
    result = await db_session.execute(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'ck_after_sales_task_status'"
        )
    )
    definition = result.scalar_one()
    for status in ALLOWED_TASK_STATUSES:
        assert status in definition


async def test_cancelled_task_requires_cancelled_at(db_session: AsyncSession) -> None:
    """断言 cancelled 任务缺少 cancelled_at 时被数据库拒绝。"""
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            await _insert_task(
                db_session, status="cancelled", is_active=False, cancelled_at=None
            )


async def test_cancelled_task_rejects_confirmed_at(db_session: AsyncSession) -> None:
    """断言 cancelled 任务携带 confirmed_at 时被数据库拒绝。"""
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            await _insert_task(
                db_session,
                status="cancelled",
                is_active=False,
                cancelled_at=datetime.now(UTC),
                confirmed_at=datetime.now(UTC),
            )


async def test_confirm_task_rejects_confirmed_at(db_session: AsyncSession) -> None:
    """断言 confirm 任务携带 confirmed_at 时被数据库拒绝。"""
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            await _insert_task(db_session, confirmed_at=datetime.now(UTC))


async def test_second_active_return_task_for_same_item_is_rejected(
    db_session: AsyncSession,
) -> None:
    """断言同一商品第二个未完成退货任务被部分唯一索引拒绝。"""
    await _insert_task(
        db_session,
        task_type="return",
        order_item_id=9001,
        conversation_id=11,
    )
    with pytest.raises(IntegrityError) as excinfo:
        async with db_session.begin_nested():
            await _insert_task(
                db_session,
                task_type="return",
                order_item_id=9001,
                conversation_id=12,
            )
    assert "uk_after_sales_task_active_item" in str(excinfo.value.orig)


async def test_cancelled_return_task_does_not_occupy_item(db_session: AsyncSession) -> None:
    """断言已取消退货任务不再占用商品，新的退货任务可以创建。"""
    await _insert_task(
        db_session,
        task_type="return",
        order_item_id=9002,
        conversation_id=13,
        status="cancelled",
        is_active=False,
        cancelled_at=datetime.now(UTC),
    )
    await _insert_task(
        db_session,
        task_type="return",
        order_item_id=9002,
        conversation_id=14,
    )
    count = await _count(
        db_session,
        "SELECT count(*) FROM after_sales_task WHERE order_item_id = 9002",
    )
    assert count == 2


async def test_second_active_task_in_same_conversation_is_rejected(
    db_session: AsyncSession,
) -> None:
    """断言同一会话第二个活动任务被部分唯一索引拒绝。"""
    await _insert_task(
        db_session,
        task_type="return",
        order_item_id=9003,
        conversation_id=15,
    )
    with pytest.raises(IntegrityError) as excinfo:
        async with db_session.begin_nested():
            await _insert_task(
                db_session,
                task_type="return",
                order_item_id=9004,
                conversation_id=15,
            )
    assert "uk_after_sales_task_active_conversation" in str(excinfo.value.orig)
