"""M-05 任务创建、挂起与恢复集成测试。

覆盖退货 / 直接退款创建、商品售后状态联动、确认卡内容、部分唯一索引防重、
活动任务挂起、恢复（单个 / 多个 / 空）、跨用户隔离与创建事务回滚。
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.modules.aftersales.models import AfterSalesTask
from app.modules.aftersales.service import TaskService
from app.modules.auth.models import AppUser
from app.modules.conversation.models import ConversationMessage
from app.modules.conversation.service import ConversationService
from app.modules.orders.models import SalesOrder, SalesOrderItem
from app.modules.orders.repository import OrderItemView, OrderView
from app.modules.orders.seed import seed_demo_data
from app.modules.orders.sqlalchemy_repository import SqlAlchemyOrderRepository

pytestmark = pytest.mark.integration

REFERENCE_DATE = date(2026, 11, 30)
"""与默认配置一致的基准日，用于固定签收自然日计算结果。"""


@pytest_asyncio.fixture
async def seeded(db_session: AsyncSession) -> dict[str, int]:
    """写入演示数据并返回登录名到内部用户 ID 的映射。"""
    await seed_demo_data(db_session)
    await db_session.flush()
    rows = (await db_session.execute(select(AppUser.username, AppUser.id))).all()
    return {username: user_id for username, user_id in rows}


async def _create_conversation(session: AsyncSession, user_id: int) -> int:
    """新建会话并返回会话 ID。"""
    summary = await ConversationService(session).create_conversation(user_id)
    return summary.conversation_id


async def _load_order(session: AsyncSession, user_id: int, order_no: str) -> OrderView:
    """按用户与订单号读取订单只读视图，缺失时直接失败。"""
    order = await SqlAlchemyOrderRepository(session).find_by_order_no(user_id, order_no)
    assert order is not None
    return order


def _find_item(order: OrderView, item_no: str) -> OrderItemView:
    """在订单商品行中按商品行号定位目标商品。"""
    return next(item for item in order.items if item.item_no == item_no)


async def _latest_card(
    session: AsyncSession, conversation_id: int, card_type: str
) -> ConversationMessage:
    """读取会话内指定类型的最后一张卡片消息。"""
    card = await session.scalar(
        select(ConversationMessage)
        .where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.card_type == card_type,
        )
        .order_by(ConversationMessage.seq_no.desc())
        .limit(1)
    )
    assert card is not None
    return card


async def _task_count(session: AsyncSession, conversation_id: int) -> int:
    """统计会话内任务数量。"""
    count = await session.scalar(
        select(func.count())
        .select_from(AfterSalesTask)
        .where(AfterSalesTask.conversation_id == conversation_id)
    )
    return int(count or 0)


async def test_create_return_task_updates_target_item_and_confirm_card(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """创建退货任务：任务字段正确、目标商品售后中、确认退货卡内容完整。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    item = _find_item(order, "1001-1")
    service = TaskService(db_session, reference_date=REFERENCE_DATE)

    view = await service.create_return_task(user_id, conversation_id, order, item)

    assert view.task_type == "return"
    assert view.task_type_label == "退货"
    assert view.status == "confirm"
    assert view.status_label == "待确认"
    assert view.order_no == "1001"
    assert view.item_no == "1001-1"
    assert view.item is not None
    assert view.item.after_sales_status == "in_service"
    assert view.item.after_sales_status_label == "售后中"
    assert view.refund_amount == "199.00"
    assert view.return_reason is None
    assert view.is_active is True
    assert view.suspended_at is None
    assert view.allowed_actions == ["confirm_return"]
    assert [ref.item_no for ref in view.order_items] == ["1001-1", "1001-2"]

    payload = view.model_dump()
    for forbidden in ("user_id", "order_id", "order_item_id", "version"):
        assert forbidden not in payload

    db_session.expire_all()
    db_item = await db_session.get(SalesOrderItem, item.item_id)
    assert db_item is not None
    assert db_item.after_sales_status == "in_service"

    card = await _latest_card(db_session, conversation_id, "confirm_return")
    assert card.task_id == view.task_id
    content = card.content_json
    assert content is not None
    assert content["task_id"] == view.task_id
    assert content["task_type"] == "return"
    assert content["order_no"] == "1001"
    assert content["order_status"] == "signed"
    assert content["order_status_label"] == "已签收"
    assert content["item"]["after_sales_status"] == "in_service"
    assert content["refund_amount"] == "199.00"
    assert content["days_since_signed"] == 3
    assert content["notice"] == "签收第 3 天，仍在 7 天退货期内；退款按商品实付，运费不退。"
    assert [option["code"] for option in content["return_reason_options"]] == [
        "no_reason",
        "quality_issue",
        "size_mismatch",
        "wrong_item",
        "other",
    ]
    assert [option["label"] for option in content["return_reason_options"]] == [
        "7天无理由",
        "质量问题",
        "尺寸不合适",
        "发错货",
        "其他",
    ]


async def test_create_refund_task_updates_all_items_and_confirm_card(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """创建直接退款任务：整单商品售后中、确认退款卡按订单实付展示。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order_orm = await db_session.scalar(select(SalesOrder).where(SalesOrder.order_no == "1001"))
    assert order_orm is not None
    order_orm.status = "unshipped"
    await db_session.flush()
    order = await _load_order(db_session, user_id, "1001")
    service = TaskService(db_session, reference_date=REFERENCE_DATE)

    view = await service.create_refund_task(user_id, conversation_id, order)

    assert view.task_type == "refund"
    assert view.task_type_label == "直接退款"
    assert view.status == "confirm"
    assert view.order_no == "1001"
    assert view.item is None
    assert view.item_no is None
    assert view.refund_amount == "328.00"
    assert [ref.item_no for ref in view.order_items] == ["1001-1", "1001-2"]
    assert all(ref.after_sales_status == "in_service" for ref in view.order_items)
    assert all(ref.after_sales_status_label == "售后中" for ref in view.order_items)
    assert view.allowed_actions == ["confirm_refund"]

    db_session.expire_all()
    db_items = list(
        (
            await db_session.scalars(
                select(SalesOrderItem)
                .where(SalesOrderItem.order_id == order.order_id)
                .order_by(SalesOrderItem.id.asc())
            )
        ).all()
    )
    assert [item.after_sales_status for item in db_items] == ["in_service", "in_service"]

    card = await _latest_card(db_session, conversation_id, "confirm_refund")
    assert card.task_id == view.task_id
    content = card.content_json
    assert content is not None
    assert content["task_type"] == "refund"
    assert content["order_status"] == "unshipped"
    assert content["order_status_label"] == "未发货"
    assert content["refund_amount"] == "328.00"
    assert [ref["item_no"] for ref in content["items"]] == ["1001-1", "1001-2"]
    assert all(ref["after_sales_status"] == "in_service" for ref in content["items"])
    assert content["notice"] == "订单尚未发货，无需寄回，确认后直接退款。"


async def test_second_unfinished_return_task_for_same_item_is_rejected(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """同一商品第二个未完成退货任务被部分唯一索引拒绝。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    item = _find_item(order, "1001-1")
    service = TaskService(db_session, reference_date=REFERENCE_DATE)
    await service.create_return_task(user_id, conversation_id, order, item)

    with pytest.raises(IntegrityError):
        await service.create_return_task(user_id, conversation_id, order, item)


async def test_second_unfinished_refund_task_for_same_order_is_rejected(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """同一订单第二个未完成直接退款任务被部分唯一索引拒绝。"""
    user_id = seeded["demo2"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1004")
    service = TaskService(db_session, reference_date=REFERENCE_DATE)
    await service.create_refund_task(user_id, conversation_id, order)

    with pytest.raises(IntegrityError):
        await service.create_refund_task(user_id, conversation_id, order)


async def test_new_task_suspends_previous_active_task(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """创建新任务时旧活动任务被挂起：is_active=false、写 suspended_at、版本递增。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = TaskService(db_session, reference_date=REFERENCE_DATE)

    first = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    second = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-2")
    )

    db_session.expire_all()
    old_task = await db_session.get(AfterSalesTask, first.task_id)
    new_task = await db_session.get(AfterSalesTask, second.task_id)
    assert old_task is not None
    assert new_task is not None
    assert old_task.is_active is False
    assert old_task.suspended_at is not None
    assert old_task.version == 1
    assert new_task.is_active is True
    assert new_task.suspended_at is None
    assert new_task.version == 0


async def test_allowed_actions_for_active_and_suspended_confirm_tasks(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """活动确认任务只返回确认动作；挂起后追加 resume，且不再返回确认动作。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = TaskService(db_session, reference_date=REFERENCE_DATE)

    first = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    second = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-2")
    )

    views = await service.list_tasks(user_id, conversation_id)
    by_id = {view.task_id: view for view in views}
    assert [view.task_id for view in views] == [second.task_id, first.task_id]
    assert by_id[first.task_id].is_active is False
    assert by_id[first.task_id].allowed_actions == ["resume"]
    assert by_id[second.task_id].is_active is True
    assert by_id[second.task_id].allowed_actions == ["confirm_return"]


async def test_resume_single_suspended_task_restores_and_appends_text(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """会话内只有一个挂起任务时，resume 恢复它并追加恢复文本。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = TaskService(db_session, reference_date=REFERENCE_DATE)
    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    suspended = await service.suspend_active(user_id, conversation_id)
    assert suspended is not None
    assert suspended.is_active is False
    confirm_card = await _latest_card(db_session, conversation_id, "confirm_return")

    result = await service.resume(user_id, conversation_id, None)

    assert result.kind == "restored"
    assert result.task is not None
    assert result.task.task_id == created.task_id
    assert result.task.is_active is True
    assert result.tasks == []
    assert result.created_message is not None
    assert result.created_message.content_text == "好的，接着刚才的「蓝色卫衣」退货。"
    assert result.focus_message_id == confirm_card.id
    assert result.waybill is None

    db_session.expire_all()
    task = await db_session.get(AfterSalesTask, created.task_id)
    assert task is not None
    assert task.is_active is True
    assert task.suspended_at is None
    assert task.version == 2


async def test_resume_with_no_unfinished_task_returns_empty_text(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """会话内没有可恢复任务时只追加提示文本。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    service = TaskService(db_session, reference_date=REFERENCE_DATE)

    result = await service.resume(user_id, conversation_id, None)

    assert result.kind == "empty"
    assert result.task is None
    assert result.tasks == []
    assert result.created_message is not None
    assert result.created_message.message_type == "text"
    assert result.created_message.content_text == "现在没有可以恢复的任务。"
    assert result.focus_message_id is None


async def test_resume_multiple_tasks_returns_task_list_without_activation(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """多个未完成任务时生成任务列表卡，不切换任何活动任务。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order_1001 = await _load_order(db_session, user_id, "1001")
    order_1005 = await _load_order(db_session, user_id, "1005")
    service = TaskService(db_session, reference_date=REFERENCE_DATE)

    first = await service.create_return_task(
        user_id, conversation_id, order_1001, _find_item(order_1001, "1001-1")
    )
    second = await service.create_return_task(
        user_id, conversation_id, order_1001, _find_item(order_1001, "1001-2")
    )
    third = await service.create_refund_task(user_id, conversation_id, order_1005)

    result = await service.resume(user_id, conversation_id, None)

    assert result.kind == "task_list"
    assert result.task is None
    assert len(result.tasks) == 3
    assert {view.task_id for view in result.tasks} == {first.task_id, second.task_id, third.task_id}
    assert result.created_message is not None
    assert result.created_message.card_type == "task_list"
    assert result.created_message.task_id is None
    content = result.created_message.content
    assert content is not None
    assert len(content["tasks"]) == 3
    assert {row["task_id"] for row in content["tasks"]} == {
        first.task_id,
        second.task_id,
        third.task_id,
    }
    assert all(
        row["task_type_label"] in ("退货", "直接退款") for row in content["tasks"]
    )

    db_session.expire_all()
    active_rows = list(
        (
            await db_session.scalars(
                select(AfterSalesTask).where(
                    AfterSalesTask.conversation_id == conversation_id,
                    AfterSalesTask.is_active.is_(True),
                )
            )
        ).all()
    )
    assert [task.id for task in active_rows] == [third.task_id]

    restored = await service.resume(user_id, conversation_id, first.task_id)
    assert restored.kind == "restored"
    assert restored.task is not None
    assert restored.task.task_id == first.task_id
    assert restored.created_message is not None
    assert restored.created_message.content_text == "好的，接着刚才的「蓝色卫衣」退货。"


async def test_resume_task_from_other_user_returns_404(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """用户 A 不能恢复用户 B 会话中的任务，越权统一返回 404。"""
    owner_id = seeded["demo1"]
    intruder_id = seeded["demo2"]
    owner_conversation = await _create_conversation(db_session, owner_id)
    owner_order = await _load_order(db_session, owner_id, "1001")
    service = TaskService(db_session, reference_date=REFERENCE_DATE)
    owned = await service.create_return_task(
        owner_id,
        owner_conversation,
        owner_order,
        _find_item(owner_order, "1001-1"),
    )

    with pytest.raises(ApiError) as cross_conversation:
        await service.resume(intruder_id, owner_conversation, owned.task_id)
    assert cross_conversation.value.status_code == 404

    intruder_conversation = await _create_conversation(db_session, intruder_id)
    with pytest.raises(ApiError) as cross_task:
        await service.resume(intruder_id, intruder_conversation, owned.task_id)
    assert cross_task.value.status_code == 404


async def test_creation_rolls_back_task_and_item_status_when_card_fails(
    db_session: AsyncSession,
    seeded: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """确认卡写入失败时，同一事务内的任务插入与商品状态一起回滚。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    item = _find_item(order, "1001-1")
    service = TaskService(db_session, reference_date=REFERENCE_DATE)

    async def _fail_append_card(*args: Any, **kwargs: Any) -> None:
        """模拟确认卡写入失败。"""
        raise RuntimeError("card insert failed")

    monkeypatch.setattr(ConversationService, "append_card", _fail_append_card)

    with pytest.raises(RuntimeError):
        async with db_session.begin_nested():
            await service.create_return_task(user_id, conversation_id, order, item)

    db_session.expire_all()
    assert await _task_count(db_session, conversation_id) == 0
    db_item = await db_session.get(SalesOrderItem, item.item_id)
    assert db_item is not None
    assert db_item.after_sales_status == "none"
