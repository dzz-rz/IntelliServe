"""M-01 会话编排集成测试：文本分支、候选选择、恢复、挂起、澄清与并发串行。

测试使用确定性的假意图模型，不访问真实大模型；所有订单来自演示种子，
基准日固定为 2026-11-30，保证签收自然日与资格判断结果稳定。
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.modules.aftersales.models import AfterSalesTask
from app.modules.aftersales.service import TaskService
from app.modules.auth.models import AppUser
from app.modules.conversation.models import ConversationMessage
from app.modules.conversation.schemas import CommandResult
from app.modules.conversation.service import (
    ConversationOrchestrator,
    ConversationService,
)
from app.modules.intent.schemas import FaqTopic, Intent, IntentResult
from app.modules.intent.service import IntentService
from app.modules.orders.models import SalesOrderItem
from app.modules.orders.seed import seed_demo_data

pytestmark = pytest.mark.integration

CATEGORY_WORDS: dict[str, str] = {
    "服饰": "apparel",
    "鞋": "shoes",
    "鞋子": "shoes",
    "箱包": "bags",
    "数码": "digital",
    "家居": "home",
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
    "不存在的商品",
)
"""测试用商品名；假模型按子串匹配抽取 product_hint。"""


class RecordingEventPublisher:
    """记录型事件发布器：把发布的事件按顺序保存在内存中供断言。"""

    def __init__(self) -> None:
        """初始化空事件列表。"""
        self.events: list[tuple[int, dict[str, Any]]] = []

    async def publish(self, conversation_id: int, event: dict[str, Any]) -> None:
        """记录一条事件，不产生外部副作用。

        参数:
            conversation_id: 事件归属会话内部主键。
            event: 事件负载字典，必须包含 `type` 字段。
        """
        self.events.append((conversation_id, event))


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
        if any(keyword in value for keyword in ("到哪", "物流", "查")):
            return IntentResult(intent=Intent.QUERY_ORDER, confidence=0.99)
        if any(keyword in value for keyword in ("退", "退款", "不要了")):
            return IntentResult(
                intent=Intent.AFTER_SALES,
                product_hint=_product_hint(value),
                category_hint=_category_hint(value),
                confidence=0.99,
            )
        if "订单" in value:
            return IntentResult(intent=Intent.QUERY_ORDER, confidence=0.99)
        return IntentResult(intent=Intent.UNKNOWN, confidence=0.1)


def _product_hint(text: str) -> str | None:
    """从文本中抽取测试用商品名；未提到商品时返回空。"""
    for name in PRODUCT_NAMES:
        if name in text:
            return name
    return None


def _category_hint(text: str) -> str | None:
    """仅当整句就是品类中文名时返回标准品类代码，避免误吞商品名。"""
    return CATEGORY_WORDS.get(text.strip())


@pytest_asyncio.fixture
async def seeded(db_session: AsyncSession) -> dict[str, int]:
    """写入演示数据并返回登录名到内部用户 ID 的映射。"""
    await seed_demo_data(db_session)
    await db_session.flush()
    rows = (await db_session.execute(select(AppUser.username, AppUser.id))).all()
    return {username: user_id for username, user_id in rows}


def _orchestrator(session: AsyncSession) -> ConversationOrchestrator:
    """构建使用确定性意图模型、不发布事件的编排器。"""
    return ConversationOrchestrator(
        session, intent_service=IntentService(RuleIntentModel())
    )


async def _create_conversation(session: AsyncSession, user_id: int) -> int:
    """新建会话并返回会话 ID。"""
    summary = await ConversationService(session).create_conversation(user_id)
    return summary.conversation_id


async def _task_count(session: AsyncSession, conversation_id: int) -> int:
    """统计会话内售后任务数量。"""
    count = await session.scalar(
        select(func.count())
        .select_from(AfterSalesTask)
        .where(AfterSalesTask.conversation_id == conversation_id)
    )
    return int(count or 0)


async def _messages(
    session: AsyncSession, conversation_id: int
) -> list[ConversationMessage]:
    """按 seq_no 升序返回会话全部消息。"""
    return list(
        (
            await session.scalars(
                select(ConversationMessage)
                .where(ConversationMessage.conversation_id == conversation_id)
                .order_by(ConversationMessage.seq_no.asc())
            )
        ).all()
    )


async def test_product_hint_with_multiple_matches_returns_candidate_card(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """「我要退蓝色卫衣」命中 1001 与 1010 两件同名商品，只出候选卡不建任务。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)

    result = await _orchestrator(db_session).handle_text(
        user_id, conversation_id, "我要退蓝色卫衣"
    )

    assert isinstance(result, CommandResult)
    assert [message.sender_type for message in result.created_messages] == [
        "user",
        "assistant",
    ]
    user_message, card = result.created_messages
    assert user_message.content_text == "我要退蓝色卫衣"
    assert card.card_type == "candidate"
    content = card.content
    assert content is not None
    assert content["mode"] == "after_sales"
    assert content["title"] == "找到多件商品，先确认是哪一件"
    assert {row["row_id"] for row in content["rows"]} == {
        "1001:1001-1",
        "1010:1010-1",
    }
    assert result.tasks == []
    assert result.active_task_id is None
    assert result.focus_message_id is None
    assert result.conversation.title == "我要退蓝色卫衣"
    assert result.conversation.pending_clarification is None
    assert await _task_count(db_session, conversation_id) == 0


async def test_selection_unique_target_creates_return_task(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """候选卡点选唯一商品后重新判断资格，创建退货任务并生成确认卡。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)
    first = await orchestrator.handle_text(user_id, conversation_id, "我要退蓝色卫衣")
    candidate = first.created_messages[-1]
    assert candidate.message_id is not None

    result = await orchestrator.handle_selection(
        user_id, conversation_id, candidate.message_id, "1001:1001-1"
    )

    # 点选后先追加一条回显用户消息，再返回确认卡
    echo = result.created_messages[0]
    assert echo.sender_type == "user"
    assert echo.content_text == "我要退蓝色卫衣"

    card = result.created_messages[-1]
    assert card.card_type == "confirm_return"
    assert card.task_id is not None
    content = card.content
    assert content is not None
    assert content["task_id"] == card.task_id
    assert content["refund_amount"] == "199.00"

    assert len(result.tasks) == 1
    task = result.tasks[0]
    assert task.task_type == "return"
    assert task.status == "confirm"
    assert task.order_no == "1001"
    assert task.item_no == "1001-1"
    assert task.refund_amount == "199.00"
    assert result.active_task_id == task.task_id

    db_session.expire_all()
    item = await db_session.scalar(
        select(SalesOrderItem).where(SalesOrderItem.item_no == "1001-1")
    )
    assert item is not None
    assert item.after_sales_status == "in_service"


async def test_expired_order_returns_text_without_card(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """1003 签收超过 7 天：返回兜底文本，不创建任务或卡片。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)

    result = await _orchestrator(db_session).handle_text(
        user_id, conversation_id, "我要退保温杯"
    )

    text_message = result.created_messages[-1]
    assert text_message.message_type == "text"
    assert text_message.card_type is None
    assert text_message.content_text is not None
    assert "超过 7 天" in text_message.content_text
    assert result.tasks == []
    assert await _task_count(db_session, conversation_id) == 0


async def test_unshipped_order_creates_direct_refund_task(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """1004 未发货：创建整单直接退款任务，金额取订单实付。"""
    user_id = seeded["demo2"]
    conversation_id = await _create_conversation(db_session, user_id)
    db_session.expire_all()

    result = await _orchestrator(db_session).handle_text(
        user_id, conversation_id, "订单 1004 退款"
    )

    card = result.created_messages[-1]
    assert card.card_type == "confirm_refund"
    content = card.content
    assert content is not None
    assert content["refund_amount"] == "399.00"
    assert content["order_status"] == "unshipped"
    assert [item["item_no"] for item in content["items"]] == ["1004-1"]
    assert all(item["after_sales_status"] == "in_service" for item in content["items"])

    assert len(result.tasks) == 1
    task = result.tasks[0]
    assert task.task_type == "refund"
    assert task.item is None
    assert task.refund_amount == "399.00"
    assert [item.item_no for item in task.order_items] == ["1004-1"]


async def test_in_transit_order_creates_direct_refund_task(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """1005 在途：同样按订单整单直接退款，金额取订单实付。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)

    result = await _orchestrator(db_session).handle_text(
        user_id, conversation_id, "订单 1005 退款"
    )

    card = result.created_messages[-1]
    assert card.card_type == "confirm_refund"
    content = card.content
    assert content is not None
    assert content["refund_amount"] == "159.00"
    assert content["order_status"] == "in_transit"
    assert result.tasks[0].task_type == "refund"


async def test_unspecified_after_sales_asks_category_and_sets_state(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """未提到商品 / 订单 / 品类时追问品类，并写入 pending_clarification。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)

    result = await _orchestrator(db_session).handle_text(
        user_id, conversation_id, "我要退货"
    )

    text_message = result.created_messages[-1]
    assert text_message.message_type == "text"
    assert text_message.content_text == "您想退什么类型的商品？"
    assert result.conversation.pending_clarification == "category"
    assert result.conversation.clarification_options is not None
    assert [option.code for option in result.conversation.clarification_options] == [
        "apparel",
        "shoes",
        "bags",
        "digital",
        "home",
    ]
    assert result.tasks == []


async def test_category_after_clarification_filters_without_asking_again(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """澄清状态下输入品类词：确定性归一化后直接筛选，不再追问。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)
    await orchestrator.handle_text(user_id, conversation_id, "我要退货")

    result = await orchestrator.handle_text(user_id, conversation_id, "服饰")

    card = result.created_messages[-1]
    assert card.card_type == "candidate"
    content = card.content
    assert content is not None
    assert {row["row_id"] for row in content["rows"]} == {
        "1001:1001-1",
        "1001:1001-2",
        "1010:1010-1",
    }
    assert result.conversation.pending_clarification is None


async def test_named_product_not_found_does_not_enter_category_clarification(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """提到具体商品名但未命中：返回「找不到」文本，不进入品类澄清。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)

    result = await _orchestrator(db_session).handle_text(
        user_id, conversation_id, "我要退不存在的商品"
    )

    text_message = result.created_messages[-1]
    assert text_message.message_type == "text"
    assert text_message.content_text is not None
    assert "没有找到" in text_message.content_text
    assert result.conversation.pending_clarification is None
    assert await _task_count(db_session, conversation_id) == 0


async def test_query_order_returns_order_card_and_suspends_active_task(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """查询订单返回订单卡，并挂起当前会话的活动任务。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)
    created = await orchestrator.handle_text(user_id, conversation_id, "退无线耳机")
    active_task = created.tasks[0]
    assert active_task.is_active is True

    result = await orchestrator.handle_text(
        user_id, conversation_id, "订单 1005 到哪了"
    )

    card = result.created_messages[-1]
    assert card.card_type == "order"
    content = card.content
    assert content is not None
    assert content["order_no"] == "1005"
    assert content["order_status"] == "in_transit"
    assert content["total_paid"] == "159.00"
    assert content["logistics"] is not None
    assert content["logistics"]["carrier"] == "京东物流"

    suspended = [task for task in result.tasks if task.task_id == active_task.task_id]
    assert len(suspended) == 1
    assert suspended[0].is_active is False
    assert result.active_task_id is None

    db_session.expire_all()
    db_task = await db_session.get(AfterSalesTask, active_task.task_id)
    assert db_task is not None
    assert db_task.is_active is False
    assert db_task.suspended_at is not None


async def test_faq_and_unknown_branches_return_text(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """运费、退款到账与未知问题分别走 FAQ / 兜底文本分支。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)

    freight = await orchestrator.handle_text(
        user_id, conversation_id, "订单 1001 运费谁出"
    )
    freight_text = freight.created_messages[-1].content_text
    assert freight_text is not None
    assert "有运费险" in freight_text
    assert "商家承担" in freight_text

    arrival = await orchestrator.handle_text(user_id, conversation_id, "多久到账")
    arrival_text = arrival.created_messages[-1].content_text
    assert arrival_text is not None
    assert "原路退回" in arrival_text
    assert "1–3 个工作日" not in arrival_text

    unknown = await orchestrator.handle_text(
        user_id, conversation_id, "今天天气怎么样"
    )
    unknown_text = unknown.created_messages[-1].content_text
    assert unknown_text is not None
    assert "暂时帮不上忙" in unknown_text
    assert await _task_count(db_session, conversation_id) == 0


async def test_handle_text_publishes_messages_and_conversation_events(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """一次文本命令按序发布两条 message.created 与一条 conversation.updated。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    publisher = RecordingEventPublisher()
    orchestrator = ConversationOrchestrator(
        db_session,
        intent_service=IntentService(RuleIntentModel()),
        events=publisher,
    )

    await orchestrator.handle_text(user_id, conversation_id, "今天天气怎么样")

    assert [event["type"] for _, event in publisher.events] == [
        "message.created",
        "message.created",
        "conversation.updated",
    ]
    assert (
        publisher.events[0][1]["message"]["content_text"] == "今天天气怎么样"
    )
    assert publisher.events[1][1]["message"]["sender_type"] == "assistant"
    assert (
        publisher.events[2][1]["conversation"]["conversation_id"]
        == conversation_id
    )
    assert all(item == conversation_id for item, _ in publisher.events)


async def test_resume_intent_restores_suspended_task(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """「回到上一个问题」恢复被查询挂起的任务，并返回聚焦卡片。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)
    created = await orchestrator.handle_text(user_id, conversation_id, "退无线耳机")
    task = created.tasks[0]
    focus_message_id = created.created_messages[-1].message_id
    await orchestrator.handle_text(user_id, conversation_id, "订单 1005 到哪了")

    result = await orchestrator.handle_text(
        user_id, conversation_id, "回到上一个问题"
    )

    assert result.created_messages[0].content_text == "回到上一个问题"
    resume_text = result.created_messages[-1]
    assert resume_text.content_text == "好的，接着刚才的「无线耳机」退货。"
    assert result.active_task_id == task.task_id
    assert result.focus_message_id == focus_message_id
    assert len(result.tasks) == 1
    assert result.tasks[0].task_id == task.task_id
    assert result.tasks[0].is_active is True


async def test_resume_conversation_by_task_id_is_idempotent_when_active(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """显式恢复已是活动任务的 task_id 时幂等返回，不新增恢复文本。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)
    created = await orchestrator.handle_text(user_id, conversation_id, "退无线耳机")
    task = created.tasks[0]

    result = await orchestrator.resume_conversation(
        user_id, conversation_id, task.task_id
    )

    assert result.created_messages == []
    assert result.active_task_id == task.task_id
    assert result.focus_message_id == created.created_messages[-1].message_id


async def test_resume_pending_pickup_task_returns_waybill(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """恢复待寄回退货任务时返回面单，供前端直接打开或展示进度。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)
    created = await orchestrator.handle_text(user_id, conversation_id, "退无线耳机")
    task = created.tasks[0]
    await TaskService(db_session, reference_date=date(2026, 11, 30)).confirm_return(
        user_id, conversation_id, task.task_id, "no_reason"
    )
    await orchestrator.handle_text(user_id, conversation_id, "订单 1005 到哪了")

    result = await orchestrator.resume_conversation(
        user_id, conversation_id, task.task_id
    )

    assert result.waybill is not None
    assert result.waybill.waybill_no.startswith("SF")
    assert result.waybill.order_no == "1002"
    assert result.tasks[0].status == "pending_pickup"
    assert result.tasks[0].is_active is True


async def test_query_candidate_selection_returns_order_card(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """查询模式候选卡点选后生成对应订单卡，不创建售后任务。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)
    first = await orchestrator.handle_text(user_id, conversation_id, "查订单")
    candidate = first.created_messages[-1]
    assert candidate.card_type == "candidate"
    content = candidate.content
    assert content is not None
    assert content["mode"] == "query"
    row = content["rows"][0]

    result = await orchestrator.handle_selection(
        user_id, conversation_id, candidate.message_id, row["row_id"]
    )

    # 点选后先追加一条回显用户消息，再返回订单卡
    echo = result.created_messages[0]
    assert echo.sender_type == "user"
    assert echo.content_text == f"查询{row['name']}的订单信息"

    order_card = result.created_messages[-1]
    assert order_card.card_type == "order"
    order_content = order_card.content
    assert order_content is not None
    assert order_content["order_no"] == row["order_no"]
    assert result.tasks == []
    assert await _task_count(db_session, conversation_id) == 0


async def test_in_service_conflict_uses_current_or_other_conversation_copy(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """售后冲突按冲突任务所在会话区分话术：同会话引导恢复，跨会话固定文案。"""
    user_id = seeded["demo1"]
    conversation_a = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)
    await orchestrator.handle_text(user_id, conversation_a, "退无线耳机")

    same = await orchestrator.handle_text(user_id, conversation_a, "退无线耳机")
    same_text = same.created_messages[-1].content_text
    assert same_text is not None
    assert "回到上一个问题" in same_text

    conversation_b = await _create_conversation(db_session, user_id)
    other = await orchestrator.handle_text(user_id, conversation_b, "退无线耳机")
    other_text = other.created_messages[-1].content_text
    assert other_text == "这件商品正在其他会话办理售后，请回到原会话继续。"

    assert await _task_count(db_session, conversation_b) == 0


async def test_new_task_suspends_previous_active_task(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """创建新任务时原活动任务被挂起，两个任务都出现在命令结果中。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)
    first = await orchestrator.handle_text(user_id, conversation_id, "退灰色短裤")
    first_task = first.tasks[0]

    second = await orchestrator.handle_text(user_id, conversation_id, "退无线耳机")

    assert len(second.tasks) == 2
    by_id = {task.task_id: task for task in second.tasks}
    assert by_id[first_task.task_id].is_active is False
    assert by_id[first_task.task_id].suspended_at is not None
    new_task = next(task for task in second.tasks if task.task_id != first_task.task_id)
    assert new_task.is_active is True
    assert new_task.suspended_at is None
    assert second.active_task_id == new_task.task_id

    db_session.expire_all()
    db_first = await db_session.get(AfterSalesTask, first_task.task_id)
    assert db_first is not None
    assert db_first.is_active is False
    assert db_first.suspended_at is not None


async def test_concurrent_messages_in_same_conversation_are_serialized(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """同一会话并发两条消息被串行处理，消息序号连续且用户/助手不交叉。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)

    await asyncio.gather(
        _orchestrator(db_session).handle_text(
            user_id, conversation_id, "今天天气怎么样"
        ),
        _orchestrator(db_session).handle_text(
            user_id, conversation_id, "今天天气怎么样"
        ),
    )

    messages = await _messages(db_session, conversation_id)
    assert [message.seq_no for message in messages] == [1, 2, 3, 4]
    assert [message.sender_type for message in messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]


async def test_handle_text_rejects_other_users_conversation(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """用户 A 不能向用户 B 的会话发消息，越权统一返回 404。"""
    owner_id = seeded["demo1"]
    intruder_id = seeded["demo2"]
    conversation_id = await _create_conversation(db_session, owner_id)

    with pytest.raises(ApiError) as error:
        await _orchestrator(db_session).handle_text(
            intruder_id, conversation_id, "今天天气怎么样"
        )

    assert error.value.status_code == 404


async def test_selection_rejects_invalid_row_and_non_candidate_message(
    db_session: AsyncSession, seeded: dict[str, int]
) -> None:
    """候选行不存在返回 409；对非候选消息点选返回 400。"""
    user_id = seeded["demo1"]
    conversation_id = await _create_conversation(db_session, user_id)
    orchestrator = _orchestrator(db_session)
    first = await orchestrator.handle_text(user_id, conversation_id, "我要退蓝色卫衣")
    candidate = first.created_messages[-1]
    user_message = first.created_messages[0]

    with pytest.raises(ApiError) as expired:
        await orchestrator.handle_selection(
            user_id, conversation_id, candidate.message_id, "9999:9999-1"
        )
    assert expired.value.status_code == 409

    with pytest.raises(ApiError) as wrong_type:
        await orchestrator.handle_selection(
            user_id, conversation_id, user_message.message_id, "1001:1001-1"
        )
    assert wrong_type.value.status_code == 400
