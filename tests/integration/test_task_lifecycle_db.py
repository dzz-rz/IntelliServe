"""M-05 状态流转、超时取消、面单与 ARQ 集成测试。

覆盖确认退货 / 确认退款 / 已寄出 / Worker 自动完成、状态幂等、非法流转、
防御性 TTL 取消、商品释放、cron 巡检与事件发布顺序。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.infra.arq import flush_auto_advance_jobs, pending_auto_advance_task_ids
from app.modules.aftersales.models import AfterSalesTask
from app.modules.aftersales.reconciler import cancel_expired_confirm_tasks
from app.modules.aftersales.repository import TaskRepository
from app.modules.aftersales.schemas import TaskView
from app.modules.aftersales.service import TaskExpiredError, TaskService
from app.modules.auth.models import AppUser
from app.modules.conversation.models import Conversation, ConversationMessage
from app.modules.conversation.service import ConversationService
from app.modules.orders.models import SalesOrder, SalesOrderItem
from app.modules.orders.repository import OrderItemView, OrderView
from app.modules.orders.seed import reset_demo_data, seed_demo_data
from app.modules.orders.sqlalchemy_repository import SqlAlchemyOrderRepository

pytestmark = pytest.mark.integration

REFERENCE_DATE = date(2026, 11, 30)
"""与默认配置一致的签收基准日，用于固定签收自然日计算结果。"""

NOW = datetime(2026, 12, 1, 6, 20, tzinfo=UTC)
"""测试使用的固定当前时间，保证 TTL 与时间戳断言确定。"""

TTL_SECONDS = 86400
"""确认任务 TTL：24 小时，与默认配置一致。"""

AUTO_ADVANCE_MS = 5000
"""自动完成延迟：5 秒，与默认配置一致。"""


class FakePublisher:
    """记录事件发布的测试发布器，按发布顺序保存会话与事件负载。"""

    def __init__(self) -> None:
        """初始化空事件列表。"""
        self.events: list[tuple[int, dict[str, Any]]] = []

    async def publish(self, conversation_id: int, event: dict[str, Any]) -> None:
        """记录一次事件发布。"""
        self.events.append((conversation_id, event))

    @property
    def types(self) -> list[str]:
        """返回已发布事件的类型序列。"""
        return [event["type"] for _conversation_id, event in self.events]


class FakeArqPool:
    """模拟 ARQ 连接池；相同 job_id 重复入队返回空，与 ARQ 行为一致。"""

    def __init__(self) -> None:
        """初始化空任务映射。"""
        self.jobs: dict[str, dict[str, Any]] = {}

    async def enqueue_job(
        self, function: str, *args: Any, **kwargs: Any
    ) -> dict[str, Any] | None:
        """记录入队任务；job_id 已存在时不重复创建。"""
        job_id = kwargs.get("_job_id")
        if job_id is not None and job_id in self.jobs:
            return None
        record = {"function": function, "args": args, "kwargs": kwargs}
        if job_id is not None:
            self.jobs[job_id] = record
        return record


@pytest_asyncio.fixture
async def seeded(db_session: AsyncSession) -> dict[str, int]:
    """写入演示数据并返回登录名到内部用户 ID 的映射。"""
    await seed_demo_data(db_session)
    await db_session.flush()
    rows = (await db_session.execute(select(AppUser.username, AppUser.id))).all()
    return {username: user_id for username, user_id in rows}


def _service(
    session: AsyncSession,
    now_provider: Any,
    events: FakePublisher | None = None,
) -> TaskService:
    """构造使用固定时钟与测试发布器的任务服务。"""
    return TaskService(
        session,
        reference_date=REFERENCE_DATE,
        now_provider=now_provider,
        events=events,
        auto_advance_ms=AUTO_ADVANCE_MS,
        confirm_ttl_seconds=TTL_SECONDS,
    )


def _fixed(value: datetime) -> Any:
    """返回始终返回同一时间的时钟函数。"""
    return lambda: value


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


async def _latest_progress(
    session: AsyncSession, conversation_id: int, task_id: int
) -> ConversationMessage:
    """读取任务最新一张进度卡消息。"""
    card = await session.scalar(
        select(ConversationMessage)
        .where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.task_id == task_id,
            ConversationMessage.card_type == "progress",
        )
        .order_by(ConversationMessage.seq_no.desc())
        .limit(1)
    )
    assert card is not None
    return card


async def _message_count(session: AsyncSession, conversation_id: int) -> int:
    """统计会话消息数量。"""
    count = await session.scalar(
        select(func.count())
        .select_from(ConversationMessage)
        .where(ConversationMessage.conversation_id == conversation_id)
    )
    return int(count or 0)


async def _reload_task(session: AsyncSession, task_id: int) -> AfterSalesTask:
    """清空身份映射后重新读取任务实体。"""
    session.expire_all()
    task = await session.get(AfterSalesTask, task_id)
    assert task is not None
    return task


async def _reset(session: AsyncSession) -> None:
    """清理本测试提交的数据并重新写入演示种子，避免影响后续测试。"""
    session.expunge_all()
    await reset_demo_data(session)
    await session.commit()


async def test_confirm_return_generates_waybill_and_progress_card(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """确认退货：进入待寄回、写原因/运单/确认时间、创建进度卡并发布三类事件。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    item = _find_item(order, "1001-1")
    events = FakePublisher()
    service = _service(db_session, _fixed(NOW), events)

    created = await service.create_return_task(user_id, conversation_id, order, item)
    with pytest.raises(ApiError) as not_ready:
        await service.get_waybill(user_id, conversation_id, created.task_id)
    assert not_ready.value.status_code == 409
    assert not_ready.value.message == "面单尚未生成"

    view = await service.confirm_return(
        user_id, conversation_id, created.task_id, "no_reason"
    )

    assert view.status == "pending_pickup"
    assert view.status_label == "待寄回"
    assert view.return_reason is not None
    assert view.return_reason.code == "no_reason"
    assert view.return_reason.label == "7天无理由"
    assert view.waybill_no is not None
    assert view.waybill_no.startswith("SF")
    assert len(view.waybill_no) == 13
    assert view.waybill_barcode == view.waybill_no
    assert view.confirmed_at == NOW
    assert view.is_active is True
    assert view.suspended_at is None
    assert view.allowed_actions == ["ship", "view_waybill"]

    task = await _reload_task(db_session, created.task_id)
    assert task.status == "pending_pickup"
    assert task.return_reason == "no_reason"
    assert task.waybill_no == view.waybill_no
    assert task.waybill_barcode == view.waybill_no
    assert task.confirmed_at is not None
    db_item = await db_session.get(SalesOrderItem, item.item_id)
    assert db_item is not None
    assert db_item.after_sales_status == "in_service"

    card = await _latest_progress(db_session, conversation_id, created.task_id)
    content = card.content_json
    assert content is not None
    assert content["task_type"] == "return"
    assert content["status"] == "pending_pickup"
    assert content["status_label"] == "待寄回"
    assert content["order_no"] == "1001"
    assert content["item"]["item_no"] == "1001-1"
    assert content["order_items"] == []
    assert content["refund_amount"] == "199.00"
    assert content["return_reason"] == {"code": "no_reason", "label": "7天无理由"}
    assert content["waybill_no"] == view.waybill_no
    assert content["applied_at"] == "2026-12-01T06:20:00Z"
    assert content["confirmed_at"] == "2026-12-01T06:20:00Z"
    assert content["shipped_at"] is None
    assert content["refunded_at"] is None
    assert content["auto_advance_at"] is None
    assert [step["state"] for step in content["timeline"]] == [
        "current",
        "pending",
        "pending",
    ]

    waybill = await service.get_waybill(user_id, conversation_id, created.task_id)
    assert waybill.task_id == created.task_id
    assert waybill.waybill_no == view.waybill_no
    assert waybill.waybill_barcode == view.waybill_no
    assert waybill.carrier == "顺丰速运"
    assert waybill.recipient_name == "售后仓 · 王师傅"
    assert waybill.recipient_phone_masked == "138****6688"
    assert waybill.return_address == "浙江省杭州市余杭区文一西路 969 号 3 号楼"
    assert waybill.item.item_no == "1001-1"
    assert waybill.generated_at == NOW

    assert events.types == ["task.updated", "message.created", "conversation.updated"]
    assert events.events[0][1]["task"]["status"] == "pending_pickup"
    assert events.events[1][1]["message"]["card_type"] == "progress"
    assert events.events[2][1]["conversation"]["active_task_id"] == created.task_id


async def test_confirm_refund_moves_to_done_and_refunds_whole_order(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """确认退款：任务完成、整单商品与订单退款、创建退款进度卡且重复确认幂等。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1005")
    events = FakePublisher()
    service = _service(db_session, _fixed(NOW), events)

    created = await service.create_refund_task(user_id, conversation_id, order)
    view = await service.confirm_refund(user_id, conversation_id, created.task_id)

    assert view.status == "done"
    assert view.status_label == "已退款"
    assert view.confirmed_at == NOW
    assert view.refunded_at == NOW
    assert view.is_active is False
    assert view.allowed_actions == []
    assert all(ref.after_sales_status == "refunded" for ref in view.order_items)
    assert view.refund_amount == "159.00"

    task = await _reload_task(db_session, created.task_id)
    assert task.status == "done"
    assert task.confirmed_at is not None
    assert task.refunded_at is not None
    assert task.is_active is False
    assert task.suspended_at is None

    db_items = list(
        (
            await db_session.scalars(
                select(SalesOrderItem)
                .where(SalesOrderItem.order_id == order.order_id)
                .order_by(SalesOrderItem.id.asc())
            )
        ).all()
    )
    assert [item.after_sales_status for item in db_items] == ["refunded"]
    assert all(item.refunded_at is not None for item in db_items)
    db_order = await db_session.get(SalesOrder, order.order_id)
    assert db_order is not None
    assert db_order.status == "refunded"

    card = await _latest_progress(db_session, conversation_id, created.task_id)
    content = card.content_json
    assert content is not None
    assert content["task_type"] == "refund"
    assert content["status"] == "done"
    assert content["item"] is None
    assert [ref["item_no"] for ref in content["order_items"]] == ["1005-1"]
    assert content["order_items"][0]["after_sales_status"] == "refunded"
    assert content["return_reason"] is None
    assert content["waybill_no"] is None
    assert content["auto_advance_at"] is None
    assert content["timeline"] is None
    assert content["refunded_at"] == "2026-12-01T06:20:00Z"

    assert events.types == ["task.updated", "message.created", "conversation.updated"]

    message_count = await _message_count(db_session, conversation_id)
    again = await service.confirm_refund(user_id, conversation_id, created.task_id)
    assert again.status == "done"
    assert await _message_count(db_session, conversation_id) == message_count
    assert events.types == ["task.updated", "message.created", "conversation.updated"]


async def test_ship_updates_progress_in_place_and_queues_auto_advance(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """已寄出：进度卡原位更新、会话时间刷新、只入队一次，提交后可冲刷队列。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    events = FakePublisher()
    service = _service(db_session, _fixed(NOW), events)

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    await service.confirm_return(user_id, conversation_id, created.task_id, "no_reason")
    progress_before = await _latest_progress(db_session, conversation_id, created.task_id)
    conversation = await db_session.get(Conversation, conversation_id)
    assert conversation is not None
    stale_last_message_at = NOW - timedelta(hours=1)
    conversation.last_message_at = stale_last_message_at
    await db_session.flush()
    before_summary = await ConversationService(db_session).get_summary(
        user_id, conversation_id
    )
    assert before_summary.last_message_at == stale_last_message_at
    await db_session.commit()
    events.events.clear()

    view = await service.ship(user_id, conversation_id, created.task_id)

    assert view.status == "merchant"
    assert view.status_label == "待商家收货"
    assert view.shipped_at == NOW
    assert view.is_active is True
    assert view.allowed_actions == ["view_waybill"]

    progress_after = await _latest_progress(db_session, conversation_id, created.task_id)
    assert progress_after.id == progress_before.id
    assert progress_after.seq_no == progress_before.seq_no
    content = progress_after.content_json
    assert content is not None
    assert content["status"] == "merchant"
    assert content["shipped_at"] == "2026-12-01T06:20:00Z"
    assert content["auto_advance_at"] == "2026-12-01T06:20:05Z"
    assert [step["state"] for step in content["timeline"]] == ["done", "current", "pending"]
    assert pending_auto_advance_task_ids(db_session) == [created.task_id]
    assert events.types == ["task.updated", "message.updated", "conversation.updated"]

    after_summary = await ConversationService(db_session).get_summary(
        user_id, conversation_id
    )
    assert after_summary.last_message_at == NOW
    assert after_summary.updated_at > before_summary.updated_at
    assert (
        events.events[2][1]["conversation"]["last_message_at"]
        == "2026-12-01T06:20:00Z"
    )
    assert (
        events.events[2][1]["conversation"]["updated_at"]
        == after_summary.model_dump(mode="json")["updated_at"]
    )

    message_count = await _message_count(db_session, conversation_id)
    events.events.clear()
    again = await service.ship(user_id, conversation_id, created.task_id)
    assert again.status == "merchant"
    assert pending_auto_advance_task_ids(db_session) == [created.task_id]
    assert await _message_count(db_session, conversation_id) == message_count
    assert events.types == []

    await db_session.commit()
    pool = FakeArqPool()
    assert await flush_auto_advance_jobs(db_session, pool, AUTO_ADVANCE_MS) == 1
    assert pending_auto_advance_task_ids(db_session) == []
    job = pool.jobs[str(created.task_id)]
    assert job["function"] == "complete_merchant_task"
    assert job["args"] == (created.task_id,)
    assert job["kwargs"]["_job_id"] == str(created.task_id)
    assert job["kwargs"]["_defer_by"] == timedelta(milliseconds=AUTO_ADVANCE_MS)
    assert await flush_auto_advance_jobs(db_session, pool, AUTO_ADVANCE_MS) == 0

    await _reset(db_session)


async def test_worker_complete_merchant_is_idempotent(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """Worker 自动完成：商品/订单退款、进度卡原位更新，重复调用无副作用。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1002")
    events = FakePublisher()
    service = _service(db_session, _fixed(NOW), events)

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1002-1")
    )
    await service.confirm_return(user_id, conversation_id, created.task_id, "no_reason")
    await service.ship(user_id, conversation_id, created.task_id)
    progress_before = await _latest_progress(db_session, conversation_id, created.task_id)
    events.events.clear()

    view = await service.complete_merchant(created.task_id)

    assert isinstance(view, TaskView)
    assert view.status == "done"
    assert view.status_label == "已退款"
    assert view.refunded_at == NOW
    assert view.is_active is False
    assert view.allowed_actions == ["view_waybill"]

    task = await _reload_task(db_session, created.task_id)
    assert task.status == "done"
    assert task.refunded_at is not None
    refunded_at = task.refunded_at
    assert task.is_active is False
    assert task.suspended_at is None

    db_item = await db_session.get(SalesOrderItem, _find_item(order, "1002-1").item_id)
    assert db_item is not None
    assert db_item.after_sales_status == "refunded"
    assert db_item.refunded_at is not None
    db_order = await db_session.get(SalesOrder, order.order_id)
    assert db_order is not None
    assert db_order.status == "refunded"

    progress_after = await _latest_progress(db_session, conversation_id, created.task_id)
    assert progress_after.id == progress_before.id
    assert progress_after.seq_no == progress_before.seq_no
    content = progress_after.content_json
    assert content is not None
    assert content["status"] == "done"
    assert content["item"]["after_sales_status"] == "refunded"
    assert content["refunded_at"] == "2026-12-01T06:20:00Z"
    assert [step["state"] for step in content["timeline"]] == ["done", "done", "done"]
    assert events.types == ["task.updated", "message.updated", "conversation.updated"]

    message_count = await _message_count(db_session, conversation_id)
    events.events.clear()
    again = await service.complete_merchant(created.task_id)
    assert again.status == "done"
    assert await _message_count(db_session, conversation_id) == message_count
    reloaded = await _reload_task(db_session, created.task_id)
    assert reloaded.refunded_at == refunded_at
    assert events.types == []


async def test_repeating_confirm_return_is_idempotent_by_reason(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """已完成确认的退货任务：原因一致返回 200 当前状态，原因不同返回 409。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = _service(db_session, _fixed(NOW))

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    await service.confirm_return(user_id, conversation_id, created.task_id, "no_reason")
    message_count = await _message_count(db_session, conversation_id)

    same = await service.confirm_return(
        user_id, conversation_id, created.task_id, "no_reason"
    )
    assert same.status == "pending_pickup"
    assert await _message_count(db_session, conversation_id) == message_count

    with pytest.raises(ApiError) as conflict:
        await service.confirm_return(
            user_id, conversation_id, created.task_id, "quality_issue"
        )
    assert conflict.value.status_code == 409
    assert conflict.value.message == "任务状态冲突"


async def test_confirm_return_on_refund_task_returns_400(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """对直接退款任务确认退货返回 400（任务类型不匹配）。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1005")
    service = _service(db_session, _fixed(NOW))

    created = await service.create_refund_task(user_id, conversation_id, order)

    with pytest.raises(ApiError) as mismatch:
        await service.confirm_return(user_id, conversation_id, created.task_id, "no_reason")
    assert mismatch.value.status_code == 400
    assert mismatch.value.message == "任务类型不匹配"

    with pytest.raises(ApiError) as waybill_mismatch:
        await service.get_waybill(user_id, conversation_id, created.task_id)
    assert waybill_mismatch.value.status_code == 400
    assert waybill_mismatch.value.message == "任务类型不匹配"


async def test_cancelled_task_rejects_confirm_ship_and_resume(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """已取消任务为终态：确认、寄出、恢复均返回 409（任务已超时取消）。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = _service(db_session, _fixed(NOW))

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    task = await _reload_task(db_session, created.task_id)
    cancelled = await service.cancel_task(task)
    assert cancelled.status == "cancelled"

    for command in (
        lambda: service.confirm_return(user_id, conversation_id, created.task_id, "no_reason"),
        lambda: service.ship(user_id, conversation_id, created.task_id),
        lambda: service.resume(user_id, conversation_id, created.task_id),
    ):
        with pytest.raises(ApiError) as expired:
            await command()
        assert expired.value.status_code == 409
        assert expired.value.message == "任务已超时取消"


async def test_confirm_requires_active_task(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """挂起中的确认任务再次确认返回 409（任务未激活）。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = _service(db_session, _fixed(NOW))

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    await service.suspend_active(user_id, conversation_id)

    with pytest.raises(ApiError) as inactive:
        await service.confirm_return(user_id, conversation_id, created.task_id, "no_reason")
    assert inactive.value.status_code == 409
    assert inactive.value.message == "任务未激活"


async def test_ship_requires_active_task(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """已确认但被挂起的退货任务寄出时返回 409（任务未激活）。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = _service(db_session, _fixed(NOW))

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    await service.confirm_return(user_id, conversation_id, created.task_id, "no_reason")
    await service.suspend_active(user_id, conversation_id)

    with pytest.raises(ApiError) as inactive:
        await service.ship(user_id, conversation_id, created.task_id)
    assert inactive.value.status_code == 409
    assert inactive.value.message == "任务未激活"


async def test_cross_user_and_wrong_conversation_return_404(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """跨用户或跨会话访问任务统一返回 404，不暴露资源存在性。"""
    owner_id = seeded["demo1"]
    intruder_id = seeded["demo2"]
    owner_conversation = await _create_conversation(db_session, owner_id)
    intruder_conversation = await _create_conversation(db_session, intruder_id)
    other_owner_conversation = await _create_conversation(db_session, owner_id)
    order = await _load_order(db_session, owner_id, "1001")
    service = _service(db_session, _fixed(NOW))

    created = await service.create_return_task(
        owner_id, owner_conversation, order, _find_item(order, "1001-1")
    )

    with pytest.raises(ApiError) as cross_user:
        await service.confirm_return(
            intruder_id, intruder_conversation, created.task_id, "no_reason"
        )
    assert cross_user.value.status_code == 404

    with pytest.raises(ApiError) as wrong_conversation:
        await service.confirm_return(
            owner_id, other_owner_conversation, created.task_id, "no_reason"
        )
    assert wrong_conversation.value.status_code == 404

    with pytest.raises(ApiError) as waybill_cross_user:
        await service.get_waybill(intruder_id, intruder_conversation, created.task_id)
    assert waybill_cross_user.value.status_code == 404


async def test_confirm_ttl_one_second_before_expiry_succeeds(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """应用时间距今 TTL-1 秒时仍可正常确认。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    clock = [NOW - timedelta(seconds=TTL_SECONDS - 1)]
    service = _service(db_session, lambda: clock[0])

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    clock[0] = NOW

    view = await service.confirm_return(user_id, conversation_id, created.task_id, "no_reason")
    assert view.status == "pending_pickup"


async def test_confirm_ttl_expired_cancels_then_raises_and_caller_commits(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """超过 TTL：同一事务内取消、释放商品并抛出 TaskExpiredError，提交后生效。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    item = _find_item(order, "1001-1")
    clock = [NOW - timedelta(seconds=TTL_SECONDS + 1)]
    events = FakePublisher()
    service = _service(db_session, lambda: clock[0], events)

    created = await service.create_return_task(user_id, conversation_id, order, item)
    clock[0] = NOW

    with pytest.raises(TaskExpiredError) as expired:
        await service.confirm_return(user_id, conversation_id, created.task_id, "no_reason")
    assert expired.value.status_code == 409
    assert expired.value.message == "任务已超时取消"
    assert TaskExpiredError.persist_before_response is True

    await db_session.commit()
    task = await _reload_task(db_session, created.task_id)
    assert task.status == "cancelled"
    assert task.cancelled_at is not None
    assert task.is_active is False
    assert task.suspended_at is None
    assert task.confirmed_at is None
    assert task.refunded_at is None

    db_item = await db_session.get(SalesOrderItem, item.item_id)
    assert db_item is not None
    assert db_item.after_sales_status == "none"
    db_order = await db_session.get(SalesOrder, order.order_id)
    assert db_order is not None
    assert db_order.status == "signed"

    assert events.types == ["task.updated", "conversation.updated"]

    await _reset(db_session)


async def test_cancel_return_releases_only_target_item(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """取消退货任务只释放目标商品，不新增消息，订单状态不变。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    item = _find_item(order, "1001-1")
    events = FakePublisher()
    service = _service(db_session, _fixed(NOW), events)

    created = await service.create_return_task(user_id, conversation_id, order, item)
    message_count = await _message_count(db_session, conversation_id)
    task = await _reload_task(db_session, created.task_id)
    view = await service.cancel_task(task)

    assert view.status == "cancelled"
    assert view.allowed_actions == []

    db_session.expire_all()
    target = await db_session.get(SalesOrderItem, item.item_id)
    assert target is not None
    assert target.after_sales_status == "none"
    other = await db_session.get(
        SalesOrderItem, _find_item(order, "1001-2").item_id
    )
    assert other is not None
    assert other.after_sales_status == "none"
    db_order = await db_session.get(SalesOrder, order.order_id)
    assert db_order is not None
    assert db_order.status == "signed"
    assert await _message_count(db_session, conversation_id) == message_count
    assert events.types == ["task.updated", "conversation.updated"]


async def test_cancel_refund_releases_in_service_and_keeps_refunded_items(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """取消退款任务释放仍为售后中的商品，已退款商品及其时间保持不变。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order_orm = await db_session.scalar(select(SalesOrder).where(SalesOrder.order_no == "1001"))
    assert order_orm is not None
    order_orm.status = "unshipped"
    await db_session.flush()
    order = await _load_order(db_session, user_id, "1001")
    refunded_item = _find_item(order, "1001-2")
    refunded_at = NOW - timedelta(days=1)
    service = _service(db_session, _fixed(NOW))

    created = await service.create_refund_task(user_id, conversation_id, order)
    item_orm = await db_session.get(SalesOrderItem, refunded_item.item_id)
    assert item_orm is not None
    item_orm.after_sales_status = "refunded"
    item_orm.refunded_at = refunded_at
    await db_session.flush()
    task = await _reload_task(db_session, created.task_id)
    view = await service.cancel_task(task)
    assert view.status == "cancelled"

    db_session.expire_all()
    released = await db_session.get(SalesOrderItem, _find_item(order, "1001-1").item_id)
    assert released is not None
    assert released.after_sales_status == "none"
    kept = await db_session.get(SalesOrderItem, refunded_item.item_id)
    assert kept is not None
    assert kept.after_sales_status == "refunded"
    assert kept.refunded_at == refunded_at
    db_order = await db_session.get(SalesOrder, order.order_id)
    assert db_order is not None
    assert db_order.status == "unshipped"


async def test_cron_cancels_only_expired_confirm_tasks_and_is_idempotent(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """cron 只取消超时 confirm 任务；重复扫描幂等且不新增消息。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = _service(db_session, _fixed(NOW))

    expired = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    fresh = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-2")
    )
    expired_task = await _reload_task(db_session, expired.task_id)
    expired_task.applied_at = NOW - timedelta(seconds=TTL_SECONDS + 1)
    await db_session.flush()
    message_count = await _message_count(db_session, conversation_id)
    events = FakePublisher()

    cancelled_ids = await cancel_expired_confirm_tasks(
        now=NOW, session=db_session, events=events
    )

    assert cancelled_ids == [expired.task_id]
    expired_task = await _reload_task(db_session, expired.task_id)
    assert expired_task.status == "cancelled"
    fresh_task = await _reload_task(db_session, fresh.task_id)
    assert fresh_task.status == "confirm"
    assert await _message_count(db_session, conversation_id) == message_count
    assert events.types == ["task.updated", "conversation.updated"]

    events.events.clear()
    assert (
        await cancel_expired_confirm_tasks(now=NOW, session=db_session, events=events) == []
    )
    assert events.types == []


async def test_confirm_refund_ttl_one_second_before_expiry_succeeds(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """直接退款在 TTL-1 秒时仍可确认并进入 done。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1005")
    clock = [NOW - timedelta(seconds=TTL_SECONDS - 1)]
    service = _service(db_session, lambda: clock[0])

    created = await service.create_refund_task(user_id, conversation_id, order)
    clock[0] = NOW

    view = await service.confirm_refund(user_id, conversation_id, created.task_id)
    assert view.status == "done"


async def test_confirm_refund_ttl_expired_cancels_and_releases_items(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """直接退款超过 TTL：取消任务、释放整单商品、订单状态不变，提交后生效。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1005")
    clock = [NOW - timedelta(seconds=TTL_SECONDS + 1)]
    events = FakePublisher()
    service = _service(db_session, lambda: clock[0], events)

    created = await service.create_refund_task(user_id, conversation_id, order)
    clock[0] = NOW

    with pytest.raises(TaskExpiredError) as expired:
        await service.confirm_refund(user_id, conversation_id, created.task_id)
    assert expired.value.status_code == 409
    assert expired.value.message == "任务已超时取消"
    assert TaskExpiredError.persist_before_response is True

    await db_session.commit()
    task = await _reload_task(db_session, created.task_id)
    assert task.status == "cancelled"
    assert task.cancelled_at is not None
    assert task.is_active is False
    assert task.suspended_at is None
    assert task.confirmed_at is None
    assert task.refunded_at is None

    db_item = await db_session.get(
        SalesOrderItem, _find_item(order, "1005-1").item_id
    )
    assert db_item is not None
    assert db_item.after_sales_status == "none"
    db_order = await db_session.get(SalesOrder, order.order_id)
    assert db_order is not None
    assert db_order.status == "in_transit"
    assert events.types == ["task.updated", "conversation.updated"]

    await _reset(db_session)


async def test_resume_task_ttl_one_second_before_expiry_restores(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """带 task_id 的恢复在 TTL-1 秒时仍可把挂起任务恢复为活动任务。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    clock = [NOW - timedelta(seconds=TTL_SECONDS - 1)]
    service = _service(db_session, lambda: clock[0])

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    await service.suspend_active(user_id, conversation_id)
    clock[0] = NOW

    result = await service.resume(user_id, conversation_id, created.task_id)
    assert result.kind == "restored"
    assert result.task is not None
    assert result.task.is_active is True


async def test_resume_task_ttl_expired_cancels_and_does_not_activate(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """带 task_id 的恢复超过 TTL：取消任务、不恢复、不新增消息，提交后生效。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    clock = [NOW - timedelta(seconds=TTL_SECONDS + 1)]
    events = FakePublisher()
    service = _service(db_session, lambda: clock[0], events)

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    await service.suspend_active(user_id, conversation_id)
    message_count = await _message_count(db_session, conversation_id)
    clock[0] = NOW

    with pytest.raises(TaskExpiredError) as expired:
        await service.resume(user_id, conversation_id, created.task_id)
    assert expired.value.status_code == 409
    assert expired.value.message == "任务已超时取消"

    await db_session.commit()
    task = await _reload_task(db_session, created.task_id)
    assert task.status == "cancelled"
    assert task.is_active is False
    assert task.suspended_at is None
    assert task.cancelled_at is not None
    assert task.confirmed_at is None
    assert await _message_count(db_session, conversation_id) == message_count
    assert events.types == ["task.updated", "conversation.updated"]

    await _reset(db_session)


async def test_resume_without_task_id_cancels_expired_then_returns_empty(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """不带 task_id 的恢复先取消超时任务，再按无任务返回提示文本。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    item = _find_item(order, "1001-1")
    clock = [NOW - timedelta(seconds=TTL_SECONDS + 1)]
    events = FakePublisher()
    service = _service(db_session, lambda: clock[0], events)

    created = await service.create_return_task(user_id, conversation_id, order, item)
    message_count = await _message_count(db_session, conversation_id)
    clock[0] = NOW

    result = await service.resume(user_id, conversation_id, None)
    assert result.kind == "empty"
    assert result.created_message is not None
    assert result.created_message.content_text == "现在没有可以恢复的任务。"

    await db_session.commit()
    task = await _reload_task(db_session, created.task_id)
    assert task.status == "cancelled"
    assert task.is_active is False
    assert task.cancelled_at is not None
    db_item = await db_session.get(SalesOrderItem, item.item_id)
    assert db_item is not None
    assert db_item.after_sales_status == "none"
    assert await _message_count(db_session, conversation_id) == message_count + 1
    assert events.types == ["task.updated", "conversation.updated"]

    await _reset(db_session)


async def test_worker_complete_multi_item_return_keeps_order_status(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """多商品订单只退一件时，目标商品退款但订单保持原状态（不是 refunded）。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = _service(db_session, _fixed(NOW))

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    await service.confirm_return(user_id, conversation_id, created.task_id, "no_reason")
    await service.ship(user_id, conversation_id, created.task_id)
    view = await service.complete_merchant(created.task_id)

    assert view.status == "done"
    db_session.expire_all()
    target = await db_session.get(
        SalesOrderItem, _find_item(order, "1001-1").item_id
    )
    assert target is not None
    assert target.after_sales_status == "refunded"
    other = await db_session.get(
        SalesOrderItem, _find_item(order, "1001-2").item_id
    )
    assert other is not None
    assert other.after_sales_status == "none"
    db_order = await db_session.get(SalesOrder, order.order_id)
    assert db_order is not None
    assert db_order.status == "signed"


async def test_task_view_updated_at_is_fresh_after_transition(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """状态流转后 TaskView.updated_at 必须晚于流转前，供 SSE task.updated 合并。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = _service(db_session, _fixed(NOW))

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    created_updated_at = created.updated_at
    await db_session.commit()

    view = await service.confirm_return(
        user_id, conversation_id, created.task_id, "no_reason"
    )
    assert view.updated_at > created_updated_at

    await _reset(db_session)


async def test_apply_transition_version_conflict_does_not_overwrite(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """乐观锁冲突：期望版本已过期时更新 0 行，不覆盖并发写入的状态与版本。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    order = await _load_order(db_session, user_id, "1001")
    service = _service(db_session, _fixed(NOW))

    created = await service.create_return_task(
        user_id, conversation_id, order, _find_item(order, "1001-1")
    )
    repository = TaskRepository(db_session)
    task = await repository.get_for_update(user_id, conversation_id, created.task_id)
    assert task is not None
    stale_version = task.version

    await db_session.execute(
        update(AfterSalesTask)
        .where(AfterSalesTask.id == task.id)
        .values(
            status="cancelled",
            cancelled_at=NOW,
            is_active=False,
            suspended_at=None,
            version=stale_version + 1,
        )
        .execution_options(synchronize_session=False)
    )

    updated = await repository.apply_transition(
        task, {"is_active": False, "suspended_at": NOW}
    )

    assert updated is False
    assert task.version == stale_version + 1
    assert task.status == "cancelled"
    assert task.cancelled_at is not None
