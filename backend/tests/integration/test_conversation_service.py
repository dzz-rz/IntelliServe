"""M-01 会话与消息服务集成测试：会话、消息、快照、分页与用户隔离。"""

from __future__ import annotations

from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.modules.aftersales.models import AfterSalesTask
from app.modules.auth.models import AppUser
from app.modules.conversation.models import ConversationMessage
from app.modules.conversation.service import ConversationService
from app.modules.conversation.title import make_title
from app.modules.orders.seed import seed_demo_data

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def seeded(db_session: AsyncSession) -> dict[str, int]:
    """写入演示数据并返回登录名到内部用户 ID 的映射。"""
    await seed_demo_data(db_session)
    await db_session.flush()
    rows = (await db_session.execute(select(AppUser.username, AppUser.id))).all()
    return {username: user_id for username, user_id in rows}


async def _insert_task(
    session: AsyncSession,
    *,
    user_id: int,
    conversation_id: int,
    status: str = "confirm",
    is_active: bool = True,
) -> AfterSalesTask:
    """插入一条满足检查约束的退款任务，供卡片与派生字段测试使用。"""
    task = AfterSalesTask(
        user_id=user_id,
        conversation_id=conversation_id,
        order_id=999,
        task_type="refund",
        status=status,
        refund_amount=Decimal("10.00"),
        is_active=is_active,
        refunded_at=None if status != "done" else func.now(),
    )
    session.add(task)
    await session.flush()
    return task


def test_make_title_trims_and_truncates() -> None:
    """标题生成：去首尾空格；超过 30 个字符截止并追加省略号。"""
    assert make_title("  退蓝色卫衣  ") == "退蓝色卫衣"
    assert make_title("短标题") == "短标题"

    long_text = "一二三四五六七八九十" * 3 + "再加五字"
    title = make_title(long_text)
    assert title == long_text[:30] + "…"
    assert len(title) == 31


async def test_create_conversation_defaults(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """新建会话：标题「新会话」、空消息、空任务、无澄清状态。"""
    service = ConversationService(db_session)

    summary = await service.create_conversation(seeded["demo1"])

    assert summary.title == "新会话"
    assert summary.pending_clarification is None
    assert summary.clarification_options is None
    assert summary.active_task_id is None
    assert summary.unfinished_task_count == 0

    snapshot = await service.get_snapshot(seeded["demo1"], summary.conversation_id, 50)
    assert snapshot.messages == []
    assert snapshot.tasks == []
    assert snapshot.has_more_messages is False
    assert snapshot.oldest_seq_no is None


async def test_welcome_message_not_persisted(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """欢迎语由前端静态渲染，新建会话不写入任何消息。"""
    service = ConversationService(db_session)
    summary = await service.create_conversation(seeded["demo1"])

    count = await db_session.scalar(
        select(func.count())
        .select_from(ConversationMessage)
        .where(ConversationMessage.conversation_id == summary.conversation_id)
    )

    assert count == 0


async def test_seq_no_increments_and_is_independent_per_conversation(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """同一会话 seq_no 从 1 递增且唯一；不同会话各自独立计数。"""
    service = ConversationService(db_session)
    user_id = seeded["demo1"]
    conversation_a = await service.create_conversation(user_id)
    conversation_b = await service.create_conversation(user_id)

    for text in ("第一条", "第二条", "第三条"):
        await service.append_user_text(user_id, conversation_a.conversation_id, text)
    for text in ("一", "二"):
        await service.append_user_text(user_id, conversation_b.conversation_id, text)

    page_a = await service.list_messages(user_id, conversation_a.conversation_id, None, 30)
    page_b = await service.list_messages(user_id, conversation_b.conversation_id, None, 30)

    assert [message.seq_no for message in page_a.items] == [1, 2, 3]
    assert [message.seq_no for message in page_b.items] == [1, 2]
    assert len({message.seq_no for message in page_a.items}) == 3


async def test_first_user_message_sets_title(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """首条用户消息把默认标题替换为前 30 个字符摘要。"""
    service = ConversationService(db_session)
    user_id = seeded["demo1"]
    summary = await service.create_conversation(user_id)
    long_text = "一二三四五六七八九十" * 3 + "再加五字"

    message = await service.append_user_text(user_id, summary.conversation_id, long_text)
    snapshot = await service.get_snapshot(user_id, summary.conversation_id, 50)
    second = await service.append_user_text(user_id, summary.conversation_id, "第二条消息")

    assert message.content_text == long_text
    assert snapshot.conversation.title == long_text[:30] + "…"
    assert second.seq_no == 2
    # 后续消息不再改写标题
    refreshed = await service.get_snapshot(user_id, summary.conversation_id, 50)
    assert refreshed.conversation.title == long_text[:30] + "…"


async def test_list_conversations_orders_by_last_message_and_isolates_user(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """会话列表按最近消息倒序，只返回当前用户的会话。"""
    service = ConversationService(db_session)
    user_id = seeded["demo1"]
    first = await service.create_conversation(user_id)
    second = await service.create_conversation(user_id)
    other = await service.create_conversation(seeded["demo2"])

    await service.append_user_text(user_id, first.conversation_id, "先发一条")
    await service.append_user_text(user_id, second.conversation_id, "后发一条")

    page = await service.list_conversations(user_id, 1, 20)

    assert [item.conversation_id for item in page.items] == [
        second.conversation_id,
        first.conversation_id,
    ]
    assert other.conversation_id not in {item.conversation_id for item in page.items}
    assert page.total == 2
    assert page.page == 1
    assert page.page_size == 20


async def test_get_snapshot_returns_latest_messages_in_ascending_order(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """快照返回最新 N 条消息升序，并给出更早消息标记与最小序号。"""
    service = ConversationService(db_session)
    user_id = seeded["demo1"]
    summary = await service.create_conversation(user_id)
    for index in range(1, 6):
        await service.append_user_text(user_id, summary.conversation_id, f"消息{index}")

    limited = await service.get_snapshot(user_id, summary.conversation_id, 3)
    complete = await service.get_snapshot(user_id, summary.conversation_id, 10)

    assert [message.seq_no for message in limited.messages] == [3, 4, 5]
    assert limited.has_more_messages is True
    assert limited.oldest_seq_no == 3
    assert [message.seq_no for message in complete.messages] == [1, 2, 3, 4, 5]
    assert complete.has_more_messages is False
    assert complete.oldest_seq_no == 1


async def test_list_messages_cursor_pagination(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """历史消息按 before_seq 游标向前翻页，items 保持升序。"""
    service = ConversationService(db_session)
    user_id = seeded["demo1"]
    summary = await service.create_conversation(user_id)
    for index in range(1, 6):
        await service.append_user_text(user_id, summary.conversation_id, f"消息{index}")

    page = await service.list_messages(user_id, summary.conversation_id, 5, 2)

    assert [message.seq_no for message in page.items] == [3, 4]
    assert page.has_more is True
    assert page.next_before_seq == 3

    older = await service.list_messages(user_id, summary.conversation_id, 3, 2)
    assert [message.seq_no for message in older.items] == [1, 2]
    assert older.has_more is False
    assert older.next_before_seq is None


async def test_cross_user_conversation_returns_404(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """用户 A 访问用户 B 的会话、消息与写入均返回 404。"""
    service = ConversationService(db_session)
    owner = seeded["demo1"]
    intruder = seeded["demo2"]
    summary = await service.create_conversation(owner)
    await service.append_user_text(owner, summary.conversation_id, "仅本人可见")

    with pytest.raises(ApiError) as snapshot_error:
        await service.get_snapshot(intruder, summary.conversation_id, 50)
    assert snapshot_error.value.status_code == 404

    with pytest.raises(ApiError) as messages_error:
        await service.list_messages(intruder, summary.conversation_id, None, 30)
    assert messages_error.value.status_code == 404

    with pytest.raises(ApiError) as append_error:
        await service.append_user_text(intruder, summary.conversation_id, "越权写入")
    assert append_error.value.status_code == 404


async def test_card_message_shape_and_task_binding(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """卡片消息发送方为 assistant、携带 card_type/content，并可绑定同会话任务。"""
    service = ConversationService(db_session)
    user_id = seeded["demo1"]
    summary = await service.create_conversation(user_id)
    task = await _insert_task(
        db_session, user_id=user_id, conversation_id=summary.conversation_id
    )

    candidate = await service.append_card(
        user_id,
        summary.conversation_id,
        "candidate",
        {"rows": [{"row_id": 1}]},
    )
    progress = await service.append_card(
        user_id,
        summary.conversation_id,
        "progress",
        {"status": "confirm"},
        task_id=task.id,
    )

    assert candidate.sender_type == "assistant"
    assert candidate.message_type == "card"
    assert candidate.card_type == "candidate"
    assert candidate.content == {"rows": [{"row_id": 1}]}
    assert candidate.content_text is None
    assert candidate.task_id is None
    assert progress.card_type == "progress"
    assert progress.task_id == task.id


async def test_card_cannot_reference_task_from_other_conversation(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """消息不能引用其他会话的任务，判定为 404。"""
    service = ConversationService(db_session)
    user_id = seeded["demo1"]
    conversation_a = await service.create_conversation(user_id)
    conversation_b = await service.create_conversation(user_id)
    task = await _insert_task(
        db_session, user_id=user_id, conversation_id=conversation_b.conversation_id
    )

    with pytest.raises(ApiError) as error:
        await service.append_card(
            user_id,
            conversation_a.conversation_id,
            "progress",
            {"status": "confirm"},
            task_id=task.id,
        )

    assert error.value.status_code == 404


async def test_progress_card_updates_in_place(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """进度卡更新只改原消息 content 与 updated_at，不新增消息或序号。"""
    service = ConversationService(db_session)
    user_id = seeded["demo1"]
    summary = await service.create_conversation(user_id)
    task = await _insert_task(
        db_session, user_id=user_id, conversation_id=summary.conversation_id
    )
    card = await service.append_card(
        user_id,
        summary.conversation_id,
        "progress",
        {"status": "confirm"},
        task_id=task.id,
    )

    updated = await service.update_progress_card(
        user_id, summary.conversation_id, card.message_id, {"status": "done"}
    )

    assert updated.message_id == card.message_id
    assert updated.seq_no == card.seq_no
    assert updated.content == {"status": "done"}
    # 同一测试事务内 now() 固定在事务开始时间，updated_at 不早于原值即可。
    assert updated.updated_at >= card.updated_at
    count = await db_session.scalar(
        select(func.count())
        .select_from(ConversationMessage)
        .where(ConversationMessage.conversation_id == summary.conversation_id)
    )
    assert count == 1


async def test_text_message_is_immutable(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """文本消息不可原位更新；update_progress_card 拒绝文本消息。"""
    service = ConversationService(db_session)
    user_id = seeded["demo1"]
    summary = await service.create_conversation(user_id)
    message = await service.append_user_text(
        user_id, summary.conversation_id, "这是一条文本"
    )

    with pytest.raises(ApiError) as error:
        await service.update_progress_card(
            user_id, summary.conversation_id, message.message_id, {"status": "done"}
        )

    assert error.value.status_code == 400


async def test_clarification_options_and_derived_task_fields(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """待澄清为 category 时返回五个品类；列表派生活动任务与未完成数。"""
    service = ConversationService(db_session)
    user_id = seeded["demo1"]
    summary = await service.create_conversation(user_id)

    await service.set_pending_clarification(
        user_id, summary.conversation_id, "category"
    )
    await _insert_task(db_session, user_id=user_id, conversation_id=summary.conversation_id)

    page = await service.list_conversations(user_id, 1, 20)
    item = page.items[0]

    assert item.pending_clarification == "category"
    assert [option.code for option in item.clarification_options] == [
        "apparel",
        "shoes",
        "bags",
        "digital",
        "home",
    ]
    assert item.active_task_id is not None
    assert item.unfinished_task_count == 1

    await service.set_pending_clarification(user_id, summary.conversation_id, None)
    cleared = await service.list_conversations(user_id, 1, 20)
    assert cleared.items[0].pending_clarification is None
    assert cleared.items[0].clarification_options is None
