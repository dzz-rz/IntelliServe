"""M-01 会话与消息服务：会话、快照、消息追加、进度卡更新与澄清状态。

本模块同时提供 `ConversationOrchestrator`：把 M-02 意图、M-03 定位、
M-04 规则、M-05 任务状态与 M-07 话术组装为一次命令结果。编排层只负责
分支与持久化，不重新实现资格判断或金额计算。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.events import EventPublisher, NullEventPublisher
from app.core.types import (
    CardType,
    PendingClarification,
    TaskStatus,
    TaskType,
)
from app.infra.config import get_settings
from app.modules.aftersales.models import AfterSalesTask
from app.modules.aftersales.repository import TaskRepository
from app.modules.aftersales.schemas import ProductRef, TaskView
from app.modules.aftersales.state_machine import (
    ITEM_AFTER_SALES_STATUS_LABELS,
    ORDER_STATUS_LABELS,
)
from app.modules.conversation.events import ConversationEventNotifier
from app.modules.conversation.message_repository import MessageRepository
from app.modules.conversation.models import Conversation, ConversationMessage
from app.modules.conversation.repository import (
    EMPTY_TASK_STATS,
    ConversationRepository,
    ConversationTaskStats,
)
from app.modules.conversation.schemas import (
    ClarificationOption,
    CommandResult,
    ConversationSnapshot,
    ConversationSummary,
    MessagePage,
    MessageView,
    Page,
)
from app.modules.conversation.title import make_title
from app.modules.intent.schemas import (
    Intent,
    IntentContextMessage,
    IntentResult,
)
from app.modules.intent.service import IntentService
from app.modules.orders.repository import OrderItemView, OrderView
from app.modules.orders.sqlalchemy_repository import SqlAlchemyOrderRepository
from app.modules.policy.engine import evaluate
from app.modules.policy.types import PolicyReasonCode, PolicyResult, PolicyRoute
from app.modules.resolution.service import (
    ResolutionCandidate,
    ResolutionKind,
    ResolutionMode,
    ResolutionResult,
    ResolutionService,
)
from app.modules.response.service import FallbackContext, ResponseService

if TYPE_CHECKING:
    from app.modules.aftersales.service import TaskService

ALLOWED_CARD_TYPES = frozenset(
    {"confirm_return", "confirm_refund", "order", "candidate", "task_list", "progress"}
)
TASK_REQUIRED_CARD_TYPES = frozenset({"confirm_return", "confirm_refund", "progress"})
PENDING_CLARIFICATION_VALUES = (None, "category")
MAX_PAGE_SIZE = 100
MAX_MESSAGE_LIMIT = 100

CLARIFICATION_OPTIONS: tuple[ClarificationOption, ...] = (
    ClarificationOption(code="apparel", label="服饰"),
    ClarificationOption(code="shoes", label="鞋"),
    ClarificationOption(code="bags", label="箱包"),
    ClarificationOption(code="digital", label="数码"),
    ClarificationOption(code="home", label="家居"),
)


class ConversationService:
    """M-01 会话与消息服务；方法不提交事务，由调用方控制提交边界。"""

    def __init__(self, session: AsyncSession) -> None:
        """绑定会话仓储与消息仓储。"""
        self._session = session
        self._conversations = ConversationRepository(session)
        self._messages = MessageRepository(session)

    async def create_conversation(self, user_id: int) -> ConversationSummary:
        """新建空会话；欢迎语由前端静态渲染，不落库。"""
        conversation = await self._conversations.create(user_id)
        return self._to_summary(conversation, EMPTY_TASK_STATS)

    async def list_conversations(
        self, user_id: int, page: int, page_size: int
    ) -> Page[ConversationSummary]:
        """按最近消息时间倒序分页返回当前用户的会话列表。"""
        self._validate_page(page, page_size)
        rows, total = await self._conversations.list_page(
            user_id, (page - 1) * page_size, page_size
        )
        stats = await self._conversations.task_stats(
            user_id, [conversation.id for conversation in rows]
        )
        items = [
            self._to_summary(conversation, stats.get(conversation.id, EMPTY_TASK_STATS))
            for conversation in rows
        ]
        return Page(items=items, page=page, page_size=page_size, total=total)

    async def get_summary(self, user_id: int, conversation_id: int) -> ConversationSummary:
        """只读返回会话摘要，含活动任务与未完成任务数。

        供 `conversation.updated` 事件复用，避免读取完整快照与消息列表。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            conversation_id: 会话内部主键；不存在或越权返回 404。
        """
        conversation = await self._require_conversation(user_id, conversation_id)
        stats = await self._conversations.task_stats(user_id, [conversation_id])
        return self._to_summary(
            conversation, stats.get(conversation_id, EMPTY_TASK_STATS)
        )

    async def get_snapshot(
        self, user_id: int, conversation_id: int, message_limit: int
    ) -> ConversationSnapshot:
        """返回会话快照：摘要、最新 N 条消息与全部任务。"""
        self._validate_message_limit(message_limit)
        conversation = await self._require_conversation(user_id, conversation_id)
        stats = await self._conversations.task_stats(user_id, [conversation_id])
        messages, has_more = await self._messages.latest_with_more(
            conversation_id, message_limit
        )
        # 延迟导入避免 `conversation` 与 `aftersales` 模块循环依赖。
        from app.modules.aftersales.service import TaskService

        tasks = await TaskService(self._session).snapshot_task_views(
            user_id, conversation_id
        )
        return ConversationSnapshot(
            conversation=self._to_summary(
                conversation, stats.get(conversation_id, EMPTY_TASK_STATS)
            ),
            messages=[self._to_message(message) for message in messages],
            has_more_messages=has_more,
            oldest_seq_no=messages[0].seq_no if messages else None,
            tasks=tasks,
        )

    async def list_messages(
        self,
        user_id: int,
        conversation_id: int,
        before_seq: int | None,
        limit: int,
    ) -> MessagePage:
        """按 seq_no 游标向前分页返回历史消息，items 保持升序。"""
        self._validate_message_limit(limit)
        if before_seq is not None and before_seq < 1:
            raise ApiError(400, "before_seq 必须大于等于 1")
        await self._require_conversation(user_id, conversation_id)

        if before_seq is None:
            messages, has_more = await self._messages.latest_with_more(
                conversation_id, limit
            )
        else:
            messages, has_more = await self._messages.before_with_more(
                conversation_id, before_seq, limit
            )

        return MessagePage(
            items=[self._to_message(message) for message in messages],
            has_more=has_more,
            next_before_seq=messages[0].seq_no if has_more and messages else None,
        )

    async def append_user_text(
        self, user_id: int, conversation_id: int, text: str
    ) -> MessageView:
        """追加用户文本消息；首条用户消息同时生成会话标题。"""
        stripped = text.strip()
        if not stripped:
            raise ApiError(400, "消息内容不能为空")

        conversation = await self._require_conversation_for_update(user_id, conversation_id)
        is_first_user_message = not await self._messages.has_user_message(conversation_id)
        message = await self._messages.insert_text(
            conversation_id=conversation_id,
            seq_no=await self._messages.next_seq_no(conversation_id),
            sender_type="user",
            content_text=text,
        )
        if is_first_user_message:
            conversation.title = make_title(text)
        conversation.last_message_at = datetime.now(UTC)
        await self._session.flush()
        return self._to_message(message)

    async def append_assistant_text(
        self, user_id: int, conversation_id: int, text: str
    ) -> MessageView:
        """追加助手文本消息。"""
        stripped = text.strip()
        if not stripped:
            raise ApiError(400, "消息内容不能为空")

        conversation = await self._require_conversation_for_update(user_id, conversation_id)
        message = await self._messages.insert_text(
            conversation_id=conversation_id,
            seq_no=await self._messages.next_seq_no(conversation_id),
            sender_type="assistant",
            content_text=text,
        )
        conversation.last_message_at = datetime.now(UTC)
        await self._session.flush()
        return self._to_message(message)

    async def append_card(
        self,
        user_id: int,
        conversation_id: int,
        card_type: str,
        content: dict[str, Any],
        task_id: int | None = None,
    ) -> MessageView:
        """追加助手卡片消息；确认卡与进度卡必须绑定同会话任务。"""
        if card_type not in ALLOWED_CARD_TYPES:
            raise ValueError(f"不支持的卡片类型：{card_type}")
        if not isinstance(content, dict):
            raise ValueError("卡片内容必须是 JSON 对象")
        if card_type in TASK_REQUIRED_CARD_TYPES and task_id is None:
            raise ValueError(f"卡片 {card_type} 必须绑定任务")

        conversation = await self._require_conversation_for_update(user_id, conversation_id)
        if task_id is not None:
            await self._ensure_task_belongs(user_id, conversation_id, task_id)

        message = await self._messages.insert_card(
            conversation_id=conversation_id,
            seq_no=await self._messages.next_seq_no(conversation_id),
            card_type=card_type,
            content=content,
            task_id=task_id,
        )
        conversation.last_message_at = datetime.now(UTC)
        await self._session.flush()
        return self._to_message(message)

    async def update_progress_card(
        self,
        user_id: int,
        conversation_id: int,
        message_id: int,
        content: dict[str, Any],
    ) -> MessageView:
        """原位更新进度卡快照；其他类型消息不可修改。"""
        if not isinstance(content, dict):
            raise ValueError("卡片内容必须是 JSON 对象")

        await self._require_conversation_for_update(user_id, conversation_id)
        message = await self._messages.get(conversation_id, message_id)
        if message is None:
            raise ApiError(404, "消息不存在或无权访问")
        if message.message_type != "card" or message.card_type != "progress":
            raise ApiError(400, "仅进度卡支持原位更新")

        updated = await self._messages.update_card(message, content)
        return self._to_message(updated)

    async def set_pending_clarification(
        self, user_id: int, conversation_id: int, value: str | None
    ) -> None:
        """设置会话待澄清状态；当前仅支持 category 或清空。"""
        if value not in PENDING_CLARIFICATION_VALUES:
            raise ValueError(f"不支持的待澄清状态：{value}")
        conversation = await self._require_conversation_for_update(user_id, conversation_id)
        conversation.pending_clarification = value
        await self._session.flush()

    async def _require_conversation(
        self, user_id: int, conversation_id: int
    ) -> Conversation:
        """读取会话；不存在或不属于当前用户时返回 404。"""
        conversation = await self._conversations.get(user_id, conversation_id)
        if conversation is None:
            raise self._not_found()
        return conversation

    async def _require_conversation_for_update(
        self, user_id: int, conversation_id: int
    ) -> Conversation:
        """加锁读取会话；不存在或不属于当前用户时返回 404。"""
        conversation = await self._conversations.get_for_update(user_id, conversation_id)
        if conversation is None:
            raise self._not_found()
        return conversation

    async def _ensure_task_belongs(
        self, user_id: int, conversation_id: int, task_id: int
    ) -> None:
        """校验消息引用的任务属于同一用户与同一会话。"""
        task = await self._session.get(AfterSalesTask, task_id)
        if task is None or task.user_id != user_id or task.conversation_id != conversation_id:
            raise ApiError(404, "任务不存在或无权访问")

    @staticmethod
    def _not_found() -> ApiError:
        """构造会话越权或不存在的 404 异常，不暴露资源存在性。"""
        return ApiError(404, "会话不存在或无权访问")

    @staticmethod
    def _validate_page(page: int, page_size: int) -> None:
        """校验页码与每页数量。"""
        if page < 1:
            raise ApiError(400, "页码必须大于等于 1")
        if not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ApiError(400, f"每页数量必须在 1 到 {MAX_PAGE_SIZE} 之间")

    @staticmethod
    def _validate_message_limit(limit: int) -> None:
        """校验消息条数上限。"""
        if not 1 <= limit <= MAX_MESSAGE_LIMIT:
            raise ApiError(400, f"消息条数必须在 1 到 {MAX_MESSAGE_LIMIT} 之间")

    @staticmethod
    def _to_summary(
        conversation: Conversation, stats: ConversationTaskStats
    ) -> ConversationSummary:
        """把会话实体与派生任务统计转换为摘要视图。"""
        options = (
            list(CLARIFICATION_OPTIONS)
            if conversation.pending_clarification == "category"
            else None
        )
        return ConversationSummary(
            conversation_id=conversation.id,
            title=conversation.title,
            last_message_at=conversation.last_message_at,
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
            pending_clarification=conversation.pending_clarification,
            clarification_options=options,
            active_task_id=stats.active_task_id,
            unfinished_task_count=stats.unfinished_task_count,
        )

    @staticmethod
    def _to_message(message: ConversationMessage) -> MessageView:
        """把消息实体转换为消息视图。"""
        return MessageView(
            message_id=message.id,
            conversation_id=message.conversation_id,
            seq_no=message.seq_no,
            sender_type=message.sender_type,
            message_type=message.message_type,
            card_type=message.card_type,
            content_text=message.content_text,
            content=message.content_json,
            task_id=message.task_id,
            created_at=message.created_at,
            updated_at=message.updated_at,
        )

CATEGORY_QUESTION = "您想退什么类型的商品？"
"""未定位到目标且未提品类时的助手追问文本。"""

CANDIDATE_TITLE = "找到多件商品，先确认是哪一件"
"""售后候选卡标题；候选粒度为商品行。"""

ORDER_CANDIDATE_TITLE = "找到多笔订单，先确认是哪一笔"
"""查询候选卡标题；候选粒度为订单。"""

RECENT_ORDERS_TEXT = "您想查询哪一笔订单？下面是您最近的订单。"
"""订单查询未指定目标时，在最近订单候选卡之前展示的提示文本。"""

SELECTION_QUERY_TEXT = "查询{name}的订单信息"
"""查询候选点选后自动生成的用户消息模板；name 为候选行商品名摘要。"""

SELECTION_AFTER_SALES_TEXT = "我要退{name}"
"""售后候选点选后自动生成的用户消息模板；name 为候选行商品名。"""

CONVERSATION_LOCKS: dict[tuple[int, int], asyncio.Lock] = {}
"""会话级进程内串行锁，键为 `(事件循环 ID, 会话 ID)`。

同一会话的命令必须串行分配 `seq_no` 并完成分支处理；数据库行锁兜底跨进程，
本字典负责同一事件循环内的并发请求排队。演示环境会话数量有限，不主动清理。
"""


def _conversation_lock(conversation_id: int) -> asyncio.Lock:
    """返回当前事件循环下指定会话的串行锁。

    参数:
        conversation_id: 会话内部主键；不同会话使用不同锁，互不阻塞。
    """
    key = (id(asyncio.get_running_loop()), conversation_id)
    lock = CONVERSATION_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        CONVERSATION_LOCKS[key] = lock
    return lock


class ConversationOrchestrator:
    """M-01 会话编排服务：把一次文本或选择命令组装为 CommandResult。

    编排层按 04 §10.1–10.9 分流：意图、定位、资格、任务、话术分别由
    M-02 ~ M-07 提供，本类只做分支选择、消息持久化与事件发布。
    所有写方法不提交事务，由 API 层控制提交边界。
    """

    def __init__(
        self,
        session: AsyncSession,
        *,
        intent_service: IntentService | None = None,
        resolution_service: ResolutionService | None = None,
        task_service: TaskService | None = None,
        response_service: ResponseService | None = None,
        events: EventPublisher | None = None,
        reference_date: date | None = None,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        """绑定各模块服务与会话级依赖。

        参数:
            session: 请求级异步数据库会话。
            intent_service: M-02 意图服务；为空时使用 OpenAI 兼容适配器，
                测试应注入确定性实现，避免访问真实大模型。
            resolution_service: M-03 定位服务；为空时基于当前会话构建。
            task_service: M-05 任务服务；为空时按同一会话、时间源与事件发布器
                惰性构建，避免 `conversation` 与 `aftersales` 模块循环导入。
            response_service: M-07 话术服务；为空时使用无状态默认实现。
            events: 会话事件发布器；为空时丢弃事件，供未接入 SSE 的环境使用。
            reference_date: 签收自然日计算基准日；为空时读取配置 `reference_date`。
            now_provider: 当前时间提供函数；为空时使用 `datetime.now(UTC)`。
        """
        settings = get_settings()
        self._reference_date = (
            reference_date or date.fromisoformat(settings.reference_date)
        )
        self._now_provider = now_provider or (lambda: datetime.now(UTC))
        self._events: EventPublisher = events or NullEventPublisher()
        self._notifier = ConversationEventNotifier(self._events)

        if intent_service is None:
            from app.modules.intent.adapters.openai_compatible import (
                OpenAICompatibleIntentAdapter,
            )

            intent_service = IntentService(OpenAICompatibleIntentAdapter())
        self._intent = intent_service

        if task_service is None:
            from app.modules.aftersales.service import TaskService

            task_service = TaskService(
                session,
                reference_date=self._reference_date,
                now_provider=self._now_provider,
                events=self._events,
            )
        self._task_service = task_service

        self._resolution = resolution_service or ResolutionService(session)
        self._response = response_service or ResponseService()
        self._conversation_service = ConversationService(session)
        self._conversations = ConversationRepository(session)
        self._messages = MessageRepository(session)
        self._orders = SqlAlchemyOrderRepository(session)
        self._tasks_repository = TaskRepository(session)

    async def handle_text(
        self,
        user_id: int,
        conversation_id: int,
        text: str,
        idempotency_key: str | None = None,
    ) -> CommandResult:
        """处理顾客文本：落库用户消息后按意图分流并返回命令结果。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            conversation_id: 会话内部主键；不存在或越权返回 404。
            text: 顾客原始文本；去首尾空格后不能为空。
            idempotency_key: 幂等键；Task 11 只接收不处理，由 Task 12 的
                API 层统一实现同键重放与冲突检测。
        """
        del idempotency_key
        if not text.strip():
            raise ApiError(400, "消息内容不能为空")
        await self._require_conversation(user_id, conversation_id)
        async with _conversation_lock(conversation_id):
            return await self._handle_text_locked(user_id, conversation_id, text)

    async def handle_selection(
        self,
        user_id: int,
        conversation_id: int,
        message_id: int,
        row_id: str,
        idempotency_key: str | None = None,
    ) -> CommandResult:
        """处理候选卡点选：按卡片 `mode` 出订单卡或重新判断售后资格。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            conversation_id: 会话内部主键；不存在或越权返回 404。
            message_id: 候选卡消息主键；必须属于当前会话且类型为 candidate。
            row_id: 候选行标识；必须存在于该卡片 `content.rows[].row_id`。
            idempotency_key: 幂等键；Task 11 只接收不处理，由 Task 12 统一实现。
        """
        del idempotency_key
        await self._require_conversation(user_id, conversation_id)
        async with _conversation_lock(conversation_id):
            return await self._handle_selection_locked(
                user_id, conversation_id, message_id, row_id
            )

    async def resume_conversation(
        self, user_id: int, conversation_id: int, task_id: int | None = None
    ) -> CommandResult:
        """恢复当前会话的售后任务。

        传 `task_id` 时恢复指定任务；不传时按未完成任务数量返回提示文本、
        直接恢复或任务列表卡。恢复范围仅限当前会话，不跨会话查找。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            conversation_id: 会话内部主键；不存在或越权返回 404。
            task_id: 目标售后任务主键；为空表示「回到上一个问题」。
        """
        await self._require_conversation(user_id, conversation_id)
        async with _conversation_lock(conversation_id):
            created: list[MessageView] = []
            updated: list[MessageView] = []
            tasks: list[TaskView] = []
            focus_message_id, waybill = await self._apply_resume(
                user_id, conversation_id, task_id, created, tasks
            )
            return await self._finish(
                user_id,
                conversation_id,
                created,
                updated,
                tasks,
                focus_message_id,
                waybill,
            )

    async def _handle_text_locked(
        self, user_id: int, conversation_id: int, text: str
    ) -> CommandResult:
        """在会话锁内完成一次文本命令。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            text: 顾客原始文本；已在外层校验非空。
        """
        conversation = await self._require_conversation(user_id, conversation_id)
        pending = conversation.pending_clarification
        recent_context = await self._recent_context(user_id, conversation_id)

        created: list[MessageView] = []
        updated: list[MessageView] = []
        tasks: list[TaskView] = []

        user_message = await self._conversation_service.append_user_text(
            user_id, conversation_id, text
        )
        created.append(user_message)

        intent_result = await self._intent.classify(
            text.strip(), pending, recent_context
        )
        category_code: str | None
        if (
            pending == PendingClarification.CATEGORY.value
            and intent_result.intent
            not in (Intent.QUERY_ORDER, Intent.FAQ, Intent.RESUME)
        ):
            category_code = await self._resolution.normalize_category(
                user_id, text.strip()
            )
            if category_code is None:
                category_code = intent_result.category_hint
            if category_code is not None:
                intent_result = intent_result.model_copy(
                    update={
                        "intent": Intent.AFTER_SALES,
                        "category_hint": category_code,
                        "product_hint": None,
                    }
                )
            elif intent_result.product_hint or intent_result.order_id_hint:
                intent_result = intent_result.model_copy(
                    update={"intent": Intent.AFTER_SALES}
                )
            else:
                await self._conversation_service.set_pending_clarification(
                    user_id, conversation_id, PendingClarification.CATEGORY.value
                )
                created.append(
                    await self._conversation_service.append_assistant_text(
                        user_id, conversation_id, CATEGORY_QUESTION
                    )
                )
                return await self._finish(
                    user_id, conversation_id, created, updated, tasks, None, None
                )
        else:
            category_code = intent_result.category_hint

        if intent_result.intent == Intent.AFTER_SALES:
            await self._apply_after_sales(
                user_id,
                conversation_id,
                intent_result,
                category_code,
                created,
                tasks,
            )
        elif intent_result.intent == Intent.QUERY_ORDER:
            await self._apply_query(
                user_id, conversation_id, intent_result, created, tasks
            )
        elif intent_result.intent == Intent.FAQ:
            await self._apply_faq(
                user_id, conversation_id, intent_result, created, tasks
            )
        elif intent_result.intent == Intent.RESUME:
            return await self._finish(
                user_id,
                conversation_id,
                created,
                updated,
                tasks,
                *await self._apply_resume(
                    user_id, conversation_id, None, created, tasks
                ),
            )
        else:
            created.append(
                await self._conversation_service.append_assistant_text(
                    user_id, conversation_id, self._response.fallback("unknown")
                )
            )

        return await self._finish(
            user_id, conversation_id, created, updated, tasks, None, None
        )

    async def _handle_selection_locked(
        self, user_id: int, conversation_id: int, message_id: int, row_id: str
    ) -> CommandResult:
        """在会话锁内完成一次候选卡点选。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            message_id: 候选卡消息主键。
            row_id: 候选行标识。
        """
        message = await self._messages.get(conversation_id, message_id)
        if message is None:
            raise ApiError(404, "消息不存在或无权访问")
        if (
            message.message_type != "card"
            or message.card_type != CardType.CANDIDATE.value
        ):
            raise ApiError(400, "卡片类型不匹配")

        content = message.content_json or {}
        rows = {
            row.get("row_id"): row
            for row in content.get("rows", [])
            if isinstance(row, dict)
        }
        row = rows.get(row_id)
        if row is None:
            raise ApiError(409, "候选已过期")

        created: list[MessageView] = []
        updated: list[MessageView] = []
        tasks: list[TaskView] = []
        mode = content.get("mode")
        order_no = str(row.get("order_no") or "")

        # 点选动作本身没有文本输入，补一条用户消息回显顾客的选择，
        # 保证刷新历史时也能看到“为什么会出现这张卡片”。
        created.append(
            await self._conversation_service.append_user_text(
                user_id,
                conversation_id,
                self._selection_user_text(mode, row),
            )
        )

        if mode == ResolutionMode.QUERY.value:
            active = await self._task_service.suspend_active(
                user_id, conversation_id
            )
            if active is not None:
                tasks.append(active)
            order = await self._orders.find_by_order_no(user_id, order_no)
            if order is None:
                created.append(await self._append_not_found(user_id, conversation_id))
            else:
                created.append(
                    await self._append_order_card(
                        user_id, conversation_id, order
                    )
                )
        else:
            order = await self._orders.find_by_order_no(user_id, order_no)
            item = self._find_order_item(order, row.get("item_no"))
            if order is None or item is None:
                created.append(await self._append_not_found(user_id, conversation_id))
            else:
                await self._apply_policy_for_unique(
                    user_id, conversation_id, order, item, created, tasks
                )

        return await self._finish(
            user_id, conversation_id, created, updated, tasks, None, None
        )

    @staticmethod
    def _selection_user_text(mode: Any, row: dict[str, Any]) -> str:
        """生成候选点选后回显给顾客的用户消息文本。

        参数:
            mode: 候选卡模式；`query` 为查询候选，其余按售后候选处理。
            row: 候选卡行原始 JSON，需包含 `name` 或 `order_no`。
        返回:
            用于追加为用户消息的中文文本；商品名缺失时退化为订单号。
        """
        name = str(row.get("name") or row.get("order_no") or "").strip()
        if mode == ResolutionMode.QUERY.value:
            return SELECTION_QUERY_TEXT.format(name=name)
        return SELECTION_AFTER_SALES_TEXT.format(name=name)

    async def _apply_after_sales(
        self,
        user_id: int,
        conversation_id: int,
        intent_result: IntentResult,
        category_code: str | None,
        created: list[MessageView],
        tasks: list[TaskView],
    ) -> None:
        """售后分支：定位目标并创建任务、出候选卡、追问品类或兜底。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            intent_result: M-02 输出的意图与线索。
            category_code: 由澄清状态或意图归一化得到的标准品类代码。
            created: 本次新建消息列表；本方法向内追加消息。
            tasks: 本次涉及任务列表；本方法向内追加新建任务。
        """
        resolution = await self._resolution.resolve(
            user_id,
            ResolutionMode.AFTER_SALES,
            order_hint=intent_result.order_id_hint,
            product_hint=intent_result.product_hint,
            category_hint=category_code,
        )

        if resolution.kind is ResolutionKind.UNSPECIFIED:
            await self._conversation_service.set_pending_clarification(
                user_id, conversation_id, PendingClarification.CATEGORY.value
            )
            created.append(
                await self._conversation_service.append_assistant_text(
                    user_id, conversation_id, CATEGORY_QUESTION
                )
            )
            return

        if resolution.kind is ResolutionKind.NOT_FOUND:
            await self._conversation_service.set_pending_clarification(
                user_id, conversation_id, None
            )
            created.append(await self._append_not_found(user_id, conversation_id))
            return

        if resolution.kind is ResolutionKind.CANDIDATES:
            await self._conversation_service.set_pending_clarification(
                user_id, conversation_id, None
            )
            created.append(
                await self._conversation_service.append_card(
                    user_id,
                    conversation_id,
                    CardType.CANDIDATE.value,
                    self._candidate_content(resolution, ResolutionMode.AFTER_SALES),
                )
            )
            return

        if resolution.order is None:
            created.append(await self._append_not_found(user_id, conversation_id))
            return
        await self._apply_policy_for_unique(
            user_id,
            conversation_id,
            resolution.order,
            resolution.item,
            created,
            tasks,
        )

    async def _apply_query(
        self,
        user_id: int,
        conversation_id: int,
        intent_result: IntentResult,
        created: list[MessageView],
        tasks: list[TaskView],
    ) -> None:
        """订单查询分支：挂起原活动任务，返回订单卡或候选卡。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            intent_result: M-02 输出的意图与线索。
            created: 本次新建消息列表；本方法向内追加消息。
            tasks: 本次涉及任务列表；本方法向内追加被挂起任务。
        """
        active = await self._task_service.suspend_active(user_id, conversation_id)
        if active is not None:
            tasks.append(active)

        resolution = await self._resolution.resolve(
            user_id,
            ResolutionMode.QUERY,
            order_hint=intent_result.order_id_hint,
            product_hint=intent_result.product_hint,
            category_hint=intent_result.category_hint,
        )
        if resolution.kind is ResolutionKind.UNIQUE and resolution.order is not None:
            created.append(
                await self._append_order_card(
                    user_id, conversation_id, resolution.order
                )
            )
            return
        if resolution.kind is ResolutionKind.CANDIDATES:
            if not (
                intent_result.order_id_hint
                or intent_result.product_hint
                or intent_result.category_hint
            ):
                created.append(
                    await self._conversation_service.append_assistant_text(
                        user_id, conversation_id, RECENT_ORDERS_TEXT
                    )
                )
            created.append(
                await self._conversation_service.append_card(
                    user_id,
                    conversation_id,
                    CardType.CANDIDATE.value,
                    self._candidate_content(resolution, ResolutionMode.QUERY),
                )
            )
            return
        created.append(await self._append_not_found(user_id, conversation_id))

    async def _apply_faq(
        self,
        user_id: int,
        conversation_id: int,
        intent_result: IntentResult,
        created: list[MessageView],
        tasks: list[TaskView],
    ) -> None:
        """FAQ 分支：挂起原活动任务并按主题回答，保留待澄清状态。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            intent_result: M-02 输出的 FAQ 主题与订单线索。
            created: 本次新建消息列表；本方法向内追加消息。
            tasks: 本次涉及任务列表；本方法向内追加被挂起任务。
        """
        active = await self._task_service.suspend_active(user_id, conversation_id)
        if active is not None:
            tasks.append(active)

        order: OrderView | None = None
        if intent_result.order_id_hint is not None:
            resolution = await self._resolution.resolve(
                user_id,
                ResolutionMode.QUERY,
                order_hint=intent_result.order_id_hint,
            )
            if resolution.kind is ResolutionKind.UNIQUE:
                order = resolution.order
        topic = intent_result.faq_topic
        text = (
            self._response.faq(topic, order)
            if topic is not None
            else self._response.faq("unknown")
        )
        created.append(
            await self._conversation_service.append_assistant_text(
                user_id, conversation_id, text
            )
        )

    async def _apply_resume(
        self,
        user_id: int,
        conversation_id: int,
        task_id: int | None,
        created: list[MessageView],
        tasks: list[TaskView],
    ) -> tuple[int | None, Any | None]:
        """恢复任务并把新增消息、涉及任务与面单信息写回结果列表。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            task_id: 目标任务主键；为空表示「回到上一个问题」。
            created: 本次新建消息列表；本方法向内追加消息。
            tasks: 本次涉及任务列表；本方法向内追加任务视图。
        返回:
            `(focus_message_id, waybill)`；无聚焦卡片或面单时对应值为空。
        """
        before = await self._task_service.list_tasks(user_id, conversation_id)
        previous_active_id = next(
            (view.task_id for view in before if view.is_active), None
        )
        result = await self._task_service.resume(user_id, conversation_id, task_id)
        if result.created_message is not None:
            created.append(result.created_message)

        changed: list[TaskView] = list(result.tasks)
        if result.task is not None:
            changed.append(result.task)
        if previous_active_id is not None and all(
            view.task_id != previous_active_id for view in changed
        ):
            fresh = await self._task_service.list_tasks(user_id, conversation_id)
            previous = next(
                (view for view in fresh if view.task_id == previous_active_id), None
            )
            if previous is not None:
                changed.append(previous)
        tasks.extend(changed)

        waybill = await self._resume_waybill(
            user_id, conversation_id, result.task
        )
        return result.focus_message_id, waybill

    async def _resume_waybill(
        self, user_id: int, conversation_id: int, task: TaskView | None
    ) -> Any | None:
        """按恢复后的任务状态返回面单；仅待寄回 / 待商家收货的退货任务适用。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            task: 恢复后的目标任务；任务列表或无任务恢复时为空。
        """
        if task is None or task.task_type != TaskType.RETURN.value:
            return None
        if task.status not in (
            TaskStatus.PENDING_PICKUP.value,
            TaskStatus.MERCHANT.value,
        ):
            return None
        return await self._task_service.get_waybill(
            user_id, conversation_id, task.task_id
        )

    async def _apply_policy_for_unique(
        self,
        user_id: int,
        conversation_id: int,
        order: OrderView,
        item: OrderItemView | None,
        created: list[MessageView],
        tasks: list[TaskView],
    ) -> None:
        """对唯一目标执行 M-04 资格判断并创建任务或输出兜底文本。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            order: 唯一目标订单只读视图。
            item: 唯一目标商品行；直接退款场景可为空。
            created: 本次新建消息列表；本方法向内追加消息。
            tasks: 本次涉及任务列表；本方法向内追加新建任务。
        """
        await self._conversation_service.set_pending_clarification(
            user_id, conversation_id, None
        )
        policy = evaluate(order, item, self._reference_date)

        if policy.route is PolicyRoute.RETURN:
            if item is None:
                await self._append_policy_fallback(
                    user_id, conversation_id, order, item, policy, created
                )
                return
            previous_active_id = await self._current_active_task_id(
                user_id, conversation_id
            )
            task = await self._task_service.create_return_task(
                user_id, conversation_id, order, item
            )
            tasks.append(task)
            await self._append_confirm_card(
                conversation_id, task, CardType.CONFIRM_RETURN.value, created
            )
            await self._append_suspended_task(
                user_id, conversation_id, previous_active_id, task.task_id, tasks
            )
            return

        if policy.route is PolicyRoute.REFUND:
            previous_active_id = await self._current_active_task_id(
                user_id, conversation_id
            )
            task = await self._task_service.create_refund_task(
                user_id, conversation_id, order
            )
            tasks.append(task)
            await self._append_confirm_card(
                conversation_id, task, CardType.CONFIRM_REFUND.value, created
            )
            await self._append_suspended_task(
                user_id, conversation_id, previous_active_id, task.task_id, tasks
            )
            return

        await self._append_policy_fallback(
            user_id, conversation_id, order, item, policy, created
        )

    async def _append_policy_fallback(
        self,
        user_id: int,
        conversation_id: int,
        order: OrderView,
        item: OrderItemView | None,
        policy: PolicyResult,
        created: list[MessageView],
    ) -> None:
        """按 M-04 原因码输出 M-07 兜底文本并追加到结果列表。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            order: 目标订单只读视图。
            item: 目标商品行；为空时使用通用话术。
            policy: M-04 规则结果，提供原因码与签收天数。
            created: 本次新建消息列表；本方法向内追加消息。
        """
        context = await self._fallback_context(
            user_id, conversation_id, order, item, policy
        )
        text = self._response.fallback(
            policy.reason_code or PolicyReasonCode.UNSUPPORTED, context
        )
        created.append(
            await self._conversation_service.append_assistant_text(
                user_id, conversation_id, text
            )
        )

    async def _fallback_context(
        self,
        user_id: int,
        conversation_id: int,
        order: OrderView,
        item: OrderItemView | None,
        policy: PolicyResult,
    ) -> FallbackContext:
        """组装兜底话术上下文，重点区分同会话 / 跨会话售后冲突。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            order: 目标订单只读视图。
            item: 目标商品行；为空时无法判断冲突。
            policy: M-04 规则结果，提供原因码与签收天数。
        """
        conflict_in_current_conversation = False
        if (
            policy.reason_code == PolicyReasonCode.IN_SERVICE
            and item is not None
        ):
            conflict = await self._tasks_repository.find_unfinished_for_item(
                user_id, order.order_id, item.item_id
            )
            conflict_in_current_conversation = (
                conflict is not None
                and conflict.conversation_id == conversation_id
            )
        return FallbackContext(
            order_no=order.order_no,
            item_name=item.name if item is not None else None,
            days=policy.days,
            conflict_in_current_conversation=conflict_in_current_conversation,
        )

    async def _append_confirm_card(
        self,
        conversation_id: int,
        task: TaskView,
        card_type: str,
        created: list[MessageView],
    ) -> None:
        """读取任务创建时持久化的确认卡，并追加到本次新建消息列表。

        参数:
            conversation_id: 会话内部主键。
            task: 刚创建的售后任务视图。
            card_type: 确认卡类型，confirm_return 或 confirm_refund。
            created: 本次新建消息列表；本方法向内追加确认卡消息。
        """
        message = await self._messages.latest_task_card(
            conversation_id, task.task_id, (card_type,)
        )
        if message is not None:
            created.append(ConversationService._to_message(message))

    async def _current_active_task_id(
        self, user_id: int, conversation_id: int
    ) -> int | None:
        """返回会话当前活动任务主键；没有活动任务时为空。

        新建任务前先记录旧活动任务，创建完成后才能把其“被挂起”的状态写回
        命令结果，避免前端只看到新任务而不知道旧任务已变为可恢复。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
        """
        views = await self._task_service.list_tasks(user_id, conversation_id)
        return next((view.task_id for view in views if view.is_active), None)

    async def _append_suspended_task(
        self,
        user_id: int,
        conversation_id: int,
        previous_active_id: int | None,
        new_task_id: int,
        tasks: list[TaskView],
    ) -> None:
        """把被新任务挂起的旧活动任务视图追加到命令结果。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            previous_active_id: 创建新任务前的活动任务主键；为空表示原本没有活动任务。
            new_task_id: 刚创建的任务主键；与旧活动任务相同时不重复追加。
            tasks: 本次涉及任务列表；本方法向内追加旧任务的最新视图。
        """
        if previous_active_id is None or previous_active_id == new_task_id:
            return
        views = await self._task_service.list_tasks(user_id, conversation_id)
        previous = next(
            (view for view in views if view.task_id == previous_active_id), None
        )
        if previous is not None:
            tasks.append(previous)

    async def _append_order_card(
        self, user_id: int, conversation_id: int, order: OrderView
    ) -> MessageView:
        """追加订单卡消息并返回消息视图。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            order: 需要展示的订单只读视图。
        """
        return await self._conversation_service.append_card(
            user_id,
            conversation_id,
            CardType.ORDER.value,
            self._order_content(order),
        )

    async def _append_not_found(
        self, user_id: int, conversation_id: int
    ) -> MessageView:
        """追加「找不到商品或订单」兜底文本并返回消息视图。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
        """
        return await self._conversation_service.append_assistant_text(
            user_id, conversation_id, self._response.fallback("not_found")
        )

    async def _recent_context(
        self, user_id: int, conversation_id: int
    ) -> list[IntentContextMessage]:
        """读取最近若干条文本消息，供 M-02 消解「上一个问题」等指代。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
        """
        page = await self._conversation_service.list_messages(
            user_id, conversation_id, None, 6
        )
        return [
            IntentContextMessage(
                role=message.sender_type,  # type: ignore[arg-type]
                text=message.content_text,
            )
            for message in page.items
            if message.message_type == "text" and message.content_text
        ]

    async def _finish(
        self,
        user_id: int,
        conversation_id: int,
        created: list[MessageView],
        updated: list[MessageView],
        tasks: list[TaskView],
        focus_message_id: int | None,
        waybill: Any | None,
    ) -> CommandResult:
        """组装命令结果并发布本次变化对应的 SSE 事件。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            created: 本次新建消息。
            updated: 本次原位更新消息。
            tasks: 本次涉及任务。
            focus_message_id: 需要高亮的卡片消息主键。
            waybill: 恢复场景的面单信息。
        """
        summary = await self._conversation_service.get_summary(
            user_id, conversation_id
        )
        ordered_created = sorted(created, key=lambda item: item.seq_no)
        await self._notifier.messages_created(conversation_id, ordered_created)
        await self._notifier.messages_updated(conversation_id, updated)
        await self._notifier.tasks_updated(conversation_id, tasks)
        await self._notifier.conversation_updated(conversation_id, summary)
        return CommandResult(
            conversation=summary,
            created_messages=ordered_created,
            updated_messages=updated,
            tasks=tasks,
            active_task_id=summary.active_task_id,
            focus_message_id=focus_message_id,
            waybill=waybill,
        )

    async def _require_conversation(
        self, user_id: int, conversation_id: int
    ) -> Conversation:
        """读取并校验会话归属；不存在或越权返回 404。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
        """
        conversation = await self._conversations.get(user_id, conversation_id)
        if conversation is None:
            raise ApiError(404, "会话不存在或无权访问")
        return conversation

    def _candidate_content(
        self, resolution: ResolutionResult, mode: ResolutionMode
    ) -> dict[str, Any]:
        """把定位候选转换为候选卡内容（04 §9.9.4）。

        参数:
            resolution: M-03 定位结果，`kind=candidates`。
            mode: 候选粒度；售后为商品行，查询为订单。
        """
        title = CANDIDATE_TITLE if mode is ResolutionMode.AFTER_SALES else ORDER_CANDIDATE_TITLE
        return {
            "mode": mode.value,
            "title": title,
            "rows": [self._candidate_row(candidate) for candidate in resolution.candidates],
        }

    def _candidate_row(self, candidate: ResolutionCandidate) -> dict[str, Any]:
        """把单个定位候选转换为候选卡行。

        参数:
            candidate: M-03 输出的候选行。
        """
        return {
            "row_id": candidate.row_id,
            "order_no": candidate.order_no,
            "order_status": candidate.order_status,
            "order_status_label": ORDER_STATUS_LABELS.get(
                candidate.order_status, candidate.order_status
            ),
            "item_no": candidate.item_no,
            "name": candidate.name,
            "spec": candidate.spec,
            "image_url": candidate.image_url,
            "paid_amount": (
                self._format_amount(candidate.paid_amount)
                if candidate.paid_amount is not None
                else None
            ),
            "total_paid": self._format_amount(candidate.total_paid),
            "after_sales_status": candidate.after_sales_status,
            "after_sales_status_label": (
                ITEM_AFTER_SALES_STATUS_LABELS.get(
                    candidate.after_sales_status, candidate.after_sales_status
                )
                if candidate.after_sales_status is not None
                else None
            ),
        }

    def _order_content(self, order: OrderView) -> dict[str, Any]:
        """把订单快照转换为订单卡内容（04 §9.9.3）。

        参数:
            order: 需要展示的订单只读视图。
        """
        return {
            "order_no": order.order_no,
            "order_status": order.status,
            "order_status_label": ORDER_STATUS_LABELS.get(order.status, order.status),
            "total_paid": self._format_amount(order.total_paid),
            "created_at": self._iso_utc(order.created_at),
            "items": [
                self._product_ref(order.order_no, item).model_dump()
                for item in order.items
            ],
            "logistics": (
                {
                    "carrier": order.logistics.carrier,
                    "tracking_no": order.logistics.tracking_no,
                    "latest_node": order.logistics.latest_node,
                    "node_updated_at": self._iso_utc(
                        order.logistics.node_updated_at
                    ),
                }
                if order.logistics is not None
                else None
            ),
        }

    @staticmethod
    def _find_order_item(
        order: OrderView | None, item_no: Any
    ) -> OrderItemView | None:
        """在订单快照中按商品行号查找目标商品。

        参数:
            order: 订单只读视图；为空时直接返回空。
            item_no: 商品行业务编号；为空或不存在时返回空。
        """
        if order is None or not isinstance(item_no, str) or not item_no:
            return None
        return next(
            (item for item in order.items if item.item_no == item_no), None
        )

    @staticmethod
    def _product_ref(order_no: str, item: OrderItemView) -> ProductRef:
        """把订单商品行转换为卡片商品引用。

        参数:
            order_no: 商品所属订单业务编号。
            item: 订单商品行只读视图。
        """
        return ProductRef(
            order_no=order_no,
            item_no=item.item_no,
            name=item.name,
            spec=item.spec,
            image_url=item.image_url,
            unit_price=f"{item.unit_price:.2f}",
            paid_amount=f"{item.paid_amount:.2f}",
            after_sales_status=item.after_sales_status,
            after_sales_status_label=ITEM_AFTER_SALES_STATUS_LABELS.get(
                item.after_sales_status, item.after_sales_status
            ),
        )

    @staticmethod
    def _format_amount(value: Any) -> str:
        """把 Decimal / 数值金额格式化为固定两位小数字符串。

        参数:
            value: 需要格式化的金额，通常为 Decimal。
        """
        return f"{value:.2f}"

    @staticmethod
    def _iso_utc(value: datetime | None) -> str | None:
        """把带时区时间格式化为 ISO 8601 UTC 字符串（以 Z 结尾）。

        参数:
            value: 需要格式化的时间；为空时返回空。
        """
        if value is None:
            return None
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
