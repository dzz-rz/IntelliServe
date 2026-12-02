"""M-01 会话与消息服务：会话、快照、消息追加、进度卡更新与澄清状态。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.modules.aftersales.models import AfterSalesTask
from app.modules.conversation.message_repository import MessageRepository
from app.modules.conversation.models import Conversation, ConversationMessage
from app.modules.conversation.repository import (
    EMPTY_TASK_STATS,
    ConversationRepository,
    ConversationTaskStats,
)
from app.modules.conversation.schemas import (
    ClarificationOption,
    ConversationSnapshot,
    ConversationSummary,
    MessagePage,
    MessageView,
    Page,
    TaskSummary,
)
from app.modules.conversation.title import make_title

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
        tasks = await self._conversations.list_tasks(user_id, conversation_id)
        return ConversationSnapshot(
            conversation=self._to_summary(
                conversation, stats.get(conversation_id, EMPTY_TASK_STATS)
            ),
            messages=[self._to_message(message) for message in messages],
            has_more_messages=has_more,
            oldest_seq_no=messages[0].seq_no if messages else None,
            tasks=[self._to_task_summary(task) for task in tasks],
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

    @staticmethod
    def _to_task_summary(task: AfterSalesTask) -> TaskSummary:
        """把任务实体转换为快照中的任务摘要。"""
        return TaskSummary(
            task_id=task.id,
            conversation_id=task.conversation_id,
            task_type=task.task_type,
            status=task.status,
            is_active=task.is_active,
            created_at=task.created_at,
            updated_at=task.updated_at,
        )
