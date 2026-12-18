"""M-05 售后任务服务：创建、挂起、恢复、状态流转、取消与面单。

所有写方法在调用方事务内完成，不提交事务；状态流转使用 `version` 乐观锁。
本模块不重新判断售后资格与金额，链路和退款金额由 M-04 规则层决定。
ARQ 延迟任务只在内存队列登记，由调用方在事务提交后冲刷入队。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.events import EventPublisher, NullEventPublisher
from app.core.types import (
    CardType,
    ItemAfterSalesStatus,
    OrderStatus,
    TaskStatus,
    TaskType,
)
from app.infra.config import get_settings
from app.modules.aftersales.models import AfterSalesTask
from app.modules.aftersales.repository import (
    LIST_STATUS_UNFINISHED,
    TASK_LIST_STATUS_VALUES,
    TaskRepository,
)
from app.modules.aftersales.schemas import (
    ProductRef,
    ResumeResult,
    ReturnReasonRef,
    TaskView,
)
from app.modules.aftersales.state_machine import (
    FINISHED_TASK_STATUSES,
    ITEM_AFTER_SALES_STATUS_LABELS,
    ORDER_STATUS_LABELS,
    RETURN_REASON_LABELS,
    RETURN_REASON_OPTIONS,
    TASK_STATUS_LABELS,
    TASK_TYPE_LABELS,
    allowed_actions,
    build_return_timeline,
    check_confirm_ttl,
)
from app.modules.conversation.message_repository import MessageRepository
from app.modules.conversation.repository import ConversationRepository
from app.modules.conversation.schemas import MessageView
from app.modules.conversation.service import ConversationService
from app.modules.orders.models import SalesOrder, SalesOrderItem
from app.modules.orders.repository import OrderItemView, OrderView
from app.modules.orders.sqlalchemy_repository import SqlAlchemyOrderRepository
from app.modules.orders.waybill import WaybillView, generate_waybill
from app.modules.policy.engine import days_since_signed

FOCUS_CARD_TYPES: tuple[str, ...] = (
    CardType.CONFIRM_RETURN.value,
    CardType.CONFIRM_REFUND.value,
    CardType.PROGRESS.value,
)
"""恢复时用于定位高亮卡片的类型：确认卡与进度卡。"""

RETURN_NOTICE_TEMPLATE = "签收第 {days} 天，仍在 7 天退货期内；退款按商品实付，运费不退。"
"""确认退货卡提示模板；days 为签收日至基准日的上海自然日数。"""

REFUND_NOTICES: dict[str, str] = {
    "unshipped": "订单尚未发货，无需寄回，确认后直接退款。",  # 未发货：直接退款无需寄回
    "in_transit": "订单在途，无需寄回，确认后直接退款。",  # 在途：直接退款无需寄回
}
"""确认退款卡提示，按订单状态区分话术。"""

RESUME_EMPTY_TEXT = "现在没有可以恢复的任务。"
"""会话内没有未完成任务时的恢复提示。"""


class TaskExpiredError(ApiError):
    """确认任务已超时取消；调用方必须先提交事务再返回该错误。

    `persist_before_response=True` 表示异常抛出前，当前事务内已经写入取消
    状态与商品释放；若调用方直接回滚或未提交就返回 409，取消将不会生效。
    """

    persist_before_response = True
    """标记调用方需先提交当前事务，再向客户端返回 409。"""

    def __init__(self) -> None:
        """构造固定的 409（任务已超时取消）业务异常。"""
        super().__init__(409, "任务已超时取消")


class TaskService:
    """M-05 售后任务服务；所有写方法不提交事务，由调用方控制提交边界。"""

    def __init__(
        self,
        session: AsyncSession,
        reference_date: date | None = None,
        *,
        now_provider: Callable[[], datetime] | None = None,
        events: EventPublisher | None = None,
        auto_advance_ms: int | None = None,
        confirm_ttl_seconds: int | None = None,
    ) -> None:
        """绑定仓储、时间源、事件发布器与业务参数。

        参数:
            session: 请求级异步数据库会话。
            reference_date: 签收自然日计算的基准日；为空时读取配置
                `Settings.reference_date`（默认 2026-11-30），与 M-04 保持一致。
            now_provider: 当前时间提供函数；为空时使用 `datetime.now(UTC)`，
                测试可注入固定时钟以验证 TTL 边界与时间戳。
            events: 会话事件发布器；为空时使用丢弃事件的 `NullEventPublisher`。
            auto_advance_ms: 「我已寄出」后自动完成延迟毫秒数；为空时读取
                `Settings.auto_advance_ms`（默认 5000）。
            confirm_ttl_seconds: 确认任务有效期秒数；为空时读取
                `Settings.task_confirm_ttl_seconds`（默认 86400）。
        """
        settings = get_settings()
        self._session = session
        self._settings = settings
        self._reference_date = (
            reference_date or date.fromisoformat(settings.reference_date)
        )
        self._now_provider = now_provider or (lambda: datetime.now(UTC))
        self._events: EventPublisher = events or NullEventPublisher()
        self._auto_advance_ms = (
            settings.auto_advance_ms if auto_advance_ms is None else auto_advance_ms
        )
        self._confirm_ttl_seconds = (
            settings.task_confirm_ttl_seconds
            if confirm_ttl_seconds is None
            else confirm_ttl_seconds
        )
        self._conversations = ConversationRepository(session)
        self._messages = MessageRepository(session)
        self._tasks = TaskRepository(session)
        self._orders = SqlAlchemyOrderRepository(session)
        self._conversation_service = ConversationService(session)

    @property
    def auto_advance_ms(self) -> int:
        """返回「我已寄出」后的自动完成延迟毫秒数。"""
        return self._auto_advance_ms

    async def create_return_task(
        self,
        user_id: int,
        conversation_id: int,
        order: OrderView,
        item: OrderItemView,
    ) -> TaskView:
        """创建退货任务，并把目标商品置为售后中。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 任务归属会话内部主键。
            order: 目标订单只读视图；用于校验归属与读取金额/签收时间。
            item: 目标商品行只读视图；必须属于该订单。
        """
        fresh_order = await self._lock_and_validate_order(user_id, conversation_id, order)
        target = self._find_order_item(fresh_order, item.item_id)
        if target is None or item.order_id != fresh_order.order_id:
            raise self._not_found("商品不存在或无权访问")

        now = self._now()
        await self._suspend_active_task(user_id, conversation_id, now)
        task = await self._tasks.insert(
            AfterSalesTask(
                user_id=user_id,
                conversation_id=conversation_id,
                order_id=fresh_order.order_id,
                order_item_id=target.item_id,
                task_type=TaskType.RETURN.value,
                status=TaskStatus.CONFIRM.value,
                refund_amount=target.paid_amount,
                is_active=True,
                suspended_at=None,
                applied_at=now,
            )
        )
        await self._mark_items_in_service(fresh_order, target.item_id)
        updated_order = await self._reload_order(user_id, fresh_order.order_no)
        card_content = self._build_confirm_return_content(task, updated_order)
        await self._conversation_service.append_card(
            user_id,
            conversation_id,
            CardType.CONFIRM_RETURN.value,
            card_content,
            task_id=task.id,
        )
        return self._to_task_view(task, updated_order)

    async def create_refund_task(
        self, user_id: int, conversation_id: int, order: OrderView
    ) -> TaskView:
        """创建直接退款任务，并把订单全部商品置为售后中。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 任务归属会话内部主键。
            order: 目标订单只读视图；退款金额取订单实付。
        """
        fresh_order = await self._lock_and_validate_order(user_id, conversation_id, order)

        now = self._now()
        await self._suspend_active_task(user_id, conversation_id, now)
        task = await self._tasks.insert(
            AfterSalesTask(
                user_id=user_id,
                conversation_id=conversation_id,
                order_id=fresh_order.order_id,
                order_item_id=None,
                task_type=TaskType.REFUND.value,
                status=TaskStatus.CONFIRM.value,
                refund_amount=fresh_order.total_paid,
                is_active=True,
                suspended_at=None,
                applied_at=now,
            )
        )
        await self._mark_items_in_service(fresh_order, None)
        updated_order = await self._reload_order(user_id, fresh_order.order_no)
        card_content = self._build_confirm_refund_content(task, updated_order)
        await self._conversation_service.append_card(
            user_id,
            conversation_id,
            CardType.CONFIRM_REFUND.value,
            card_content,
            task_id=task.id,
        )
        return self._to_task_view(task, updated_order)

    async def suspend_active(
        self, user_id: int, conversation_id: int
    ) -> TaskView | None:
        """挂起当前会话的活动任务；没有活动任务时返回空。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
        """
        conversation = await self._conversations.get_for_update(user_id, conversation_id)
        if conversation is None:
            raise self._not_found("会话不存在或无权访问")
        task = await self._suspend_active_task(user_id, conversation_id, self._now())
        if task is None:
            return None
        order = await self._require_order_for_task(user_id, task)
        return self._to_task_view(task, order)

    async def list_tasks(
        self, user_id: int, conversation_id: int, status: str = LIST_STATUS_UNFINISHED
    ) -> list[TaskView]:
        """返回会话任务列表，默认仅未完成任务，按创建时间倒序。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            status: unfinished（默认）或 all；其他值返回 400。
        """
        if status not in TASK_LIST_STATUS_VALUES:
            raise ApiError(400, "status 仅支持 unfinished 或 all")
        conversation = await self._conversations.get(user_id, conversation_id)
        if conversation is None:
            raise self._not_found("会话不存在或无权访问")
        tasks = await self._tasks.list_tasks(user_id, conversation_id, status)
        return await self._views_for_tasks(user_id, tasks)

    async def get_task(
        self, user_id: int, conversation_id: int, task_id: int
    ) -> TaskView:
        """读取单个任务详情；任务不存在、越权或跨会话返回 404。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键；任务必须属于该会话。
            task_id: 任务内部主键。
        """
        task = await self._tasks.get(user_id, conversation_id, task_id)
        if task is None:
            raise self._not_found("任务不存在或无权访问")
        order = await self._require_order_for_task(user_id, task)
        return self._to_task_view(task, order)

    async def snapshot_task_views(
        self, user_id: int, conversation_id: int
    ) -> list[TaskView]:
        """按创建时间升序返回会话全部任务视图，供会话快照使用。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            conversation_id: 会话内部主键。
        """
        conversation = await self._conversations.get(user_id, conversation_id)
        if conversation is None:
            raise self._not_found("会话不存在或无权访问")
        tasks = await self._conversations.list_tasks(user_id, conversation_id)
        return await self._views_for_tasks(user_id, tasks)

    async def latest_progress_message(
        self, user_id: int, conversation_id: int, task_id: int
    ) -> MessageView | None:
        """返回任务最近一张进度卡消息视图；不存在时返回空。

        参数:
            user_id: 当前用户内部主键；用于会话归属校验。
            conversation_id: 会话内部主键。
            task_id: 售后任务主键。
        """
        conversation = await self._conversations.get(user_id, conversation_id)
        if conversation is None:
            raise self._not_found("会话不存在或无权访问")
        message = await self._messages.latest_task_card(
            conversation_id, task_id, (CardType.PROGRESS.value,)
        )
        if message is None:
            return None
        return ConversationService._to_message(message)

    async def resume(
        self, user_id: int, conversation_id: int, task_id: int | None
    ) -> ResumeResult:
        """恢复会话内的售后任务。

        传 `task_id` 时恢复指定任务；不传时先取消当前会话所有确认超时任务，
        再按剩余未完成任务数量决定：0 个返回提示文本、1 个直接恢复、多个生成
        任务列表卡且不切换活动任务。恢复范围仅限当前会话，不跨会话查找。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            task_id: 目标任务主键；为空表示「回到上一个问题」。
        """
        conversation = await self._conversations.get_for_update(user_id, conversation_id)
        if conversation is None:
            raise self._not_found("会话不存在或无权访问")

        if task_id is not None:
            return await self._resume_one(user_id, conversation_id, task_id)

        await self._cancel_expired_confirm_in_conversation(user_id, conversation_id)
        tasks = await self._tasks.list_tasks(
            user_id, conversation_id, LIST_STATUS_UNFINISHED
        )
        views = await self._views_for_tasks(user_id, tasks)
        if not views:
            message = await self._conversation_service.append_assistant_text(
                user_id, conversation_id, RESUME_EMPTY_TEXT
            )
            return ResumeResult(kind="empty", created_message=message)
        if len(views) == 1:
            return await self._resume_one(user_id, conversation_id, views[0].task_id)

        card = await self._conversation_service.append_card(
            user_id,
            conversation_id,
            CardType.TASK_LIST.value,
            {"tasks": [self._task_list_row(view) for view in views]},
        )
        return ResumeResult(
            kind="task_list",
            tasks=views,
            created_message=card,
            focus_message_id=card.message_id,
        )

    async def _resume_one(
        self, user_id: int, conversation_id: int, task_id: int
    ) -> ResumeResult:
        """恢复单个任务；已是活动任务时幂等返回且不新增消息。

        恢复前对 `confirm` 任务做防御性 TTL 检查：已超时则先取消并抛
        `TaskExpiredError`，由调用方提交事务后返回 409。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            task_id: 需要恢复的任务主键。
        """
        task = await self._tasks.get_for_update(user_id, conversation_id, task_id)
        if task is None:
            raise self._not_found("任务不存在或无权访问")
        if task.status == TaskStatus.CANCELLED.value:
            raise ApiError(409, "任务已超时取消")
        if (
            task.status == TaskStatus.CONFIRM.value
            and check_confirm_ttl(task.applied_at, self._now(), self._confirm_ttl_seconds)
        ):
            await self.cancel_task(task)
            raise TaskExpiredError()
        if task.status in FINISHED_TASK_STATUSES:
            raise ApiError(409, "任务状态冲突")
        order = await self._require_order_for_task(user_id, task)
        focus_message_id = await self._latest_focus_message_id(conversation_id, task.id)

        if task.is_active:
            return ResumeResult(
                kind="already_active",
                task=self._to_task_view(task, order),
                focus_message_id=focus_message_id,
            )

        await self._suspend_active_task(user_id, conversation_id, self._now())
        task = await self._tasks.activate(task)
        message = await self._conversation_service.append_assistant_text(
            user_id, conversation_id, self._resume_text(task, order)
        )
        return ResumeResult(
            kind="restored",
            task=self._to_task_view(task, order),
            created_message=message,
            focus_message_id=focus_message_id,
        )

    async def confirm_return(
        self, user_id: int, conversation_id: int, task_id: int, reason: str
    ) -> TaskView:
        """确认退货：生成运单、进入待寄回并创建进度卡。

        状态幂等：已离开 `confirm` 且原因为相同原因时返回当前任务，不重复
        生成运单或消息；原因不同返回 409。`cancelled` 为终态。防御性 TTL
        超时时，先在当前事务内取消任务并抛出 `TaskExpiredError`。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            task_id: 需要确认的退货任务主键。
            reason: 退货原因代码，必须属于 `RETURN_REASON_LABELS`。
        """
        if reason not in RETURN_REASON_LABELS:
            raise ApiError(400, "退货原因不合法")

        task = await self._tasks.get_for_update(user_id, conversation_id, task_id)
        if task is None:
            raise self._not_found("任务不存在或无权访问")
        if task.task_type != TaskType.RETURN.value:
            raise ApiError(400, "任务类型不匹配")
        if task.status == TaskStatus.CANCELLED.value:
            raise ApiError(409, "任务已超时取消")

        now = self._now()
        if task.status == TaskStatus.CONFIRM.value:
            if check_confirm_ttl(task.applied_at, now, self._confirm_ttl_seconds):
                await self.cancel_task(task)
                raise TaskExpiredError()
        elif task.status in (
            TaskStatus.PENDING_PICKUP.value,
            TaskStatus.MERCHANT.value,
            TaskStatus.DONE.value,
        ):
            order = await self._require_order_for_task(user_id, task)
            if task.return_reason == reason:
                return self._to_task_view(task, order)
            raise ApiError(409, "任务状态冲突")
        else:
            raise ApiError(409, "任务状态冲突")

        if not task.is_active:
            raise ApiError(409, "任务未激活")

        order = await self._require_order_for_task(user_id, task)
        target = self._find_order_item_by_id(order, task.order_item_id)
        if target is None:
            raise ApiError(409, "退货商品不存在")

        waybill = generate_waybill(
            task_id=task.id,
            carrier=self._settings.waybill_carrier,
            recipient_name=self._settings.waybill_recipient_name,
            recipient_phone=self._settings.waybill_recipient_phone,
            return_address=self._settings.waybill_return_address,
            order_no=order.order_no,
            item=self._to_product_ref(order.order_no, target),
            generated_at=now,
        )
        updated = await self._tasks.apply_transition(
            task,
            {
                "status": TaskStatus.PENDING_PICKUP.value,
                "return_reason": reason,
                "confirmed_at": now,
                "waybill_no": waybill.waybill_no,
                "waybill_barcode": waybill.waybill_barcode,
                "is_active": True,
                "suspended_at": None,
            },
        )
        if not updated:
            raise ApiError(409, "任务状态冲突")

        fresh_order = await self._reload_order(user_id, order.order_no)
        message = await self._conversation_service.append_card(
            user_id,
            conversation_id,
            CardType.PROGRESS.value,
            self._build_progress_content(task, fresh_order),
            task_id=task.id,
        )
        await self._publish_task_updated(task, fresh_order)
        await self._publish_message(conversation_id, "message.created", message)
        await self._publish_conversation_updated(user_id, conversation_id)
        return self._to_task_view(task, fresh_order)

    async def confirm_refund(
        self, user_id: int, conversation_id: int, task_id: int
    ) -> TaskView:
        """确认直接退款：任务完成、整单退款并创建退款进度卡。

        `done` 状态幂等返回当前任务；`cancelled` 终态返回 409；防御性 TTL
        超时时先取消并抛出 `TaskExpiredError`。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            task_id: 需要确认的直接退款任务主键。
        """
        task = await self._tasks.get_for_update(user_id, conversation_id, task_id)
        if task is None:
            raise self._not_found("任务不存在或无权访问")
        if task.task_type != TaskType.REFUND.value:
            raise ApiError(400, "任务类型不匹配")
        if task.status == TaskStatus.CANCELLED.value:
            raise ApiError(409, "任务已超时取消")

        now = self._now()
        if task.status == TaskStatus.CONFIRM.value:
            if check_confirm_ttl(task.applied_at, now, self._confirm_ttl_seconds):
                await self.cancel_task(task)
                raise TaskExpiredError()
        elif task.status == TaskStatus.DONE.value:
            order = await self._require_order_for_task(user_id, task)
            return self._to_task_view(task, order)
        else:
            raise ApiError(409, "任务状态冲突")

        if not task.is_active:
            raise ApiError(409, "任务未激活")

        order = await self._require_order_for_task(user_id, task)
        updated = await self._tasks.apply_transition(
            task,
            {
                "status": TaskStatus.DONE.value,
                "confirmed_at": now,
                "refunded_at": now,
                "is_active": False,
                "suspended_at": None,
            },
        )
        if not updated:
            raise ApiError(409, "任务状态冲突")

        await self._refund_all_order_items(order.order_id, now)
        await self._set_order_status(order.order_id, OrderStatus.REFUNDED.value)
        fresh_order = await self._reload_order(user_id, order.order_no)
        message = await self._conversation_service.append_card(
            user_id,
            conversation_id,
            CardType.PROGRESS.value,
            self._build_progress_content(task, fresh_order),
            task_id=task.id,
        )
        await self._publish_task_updated(task, fresh_order)
        await self._publish_message(conversation_id, "message.created", message)
        await self._publish_conversation_updated(user_id, conversation_id)
        return self._to_task_view(task, fresh_order)

    async def ship(self, user_id: int, conversation_id: int, task_id: int) -> TaskView:
        """「我已寄出」：退货任务进入待商家收货并登记自动完成延迟任务。

        `merchant` / `done` 状态幂等返回当前任务，不重复更新进度卡或入队。
        延迟任务只在 `session.info` 登记，由调用方在事务提交后冲刷入队。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            task_id: 需要寄出的退货任务主键。
        """
        task = await self._tasks.get_for_update(user_id, conversation_id, task_id)
        if task is None:
            raise self._not_found("任务不存在或无权访问")
        if task.task_type != TaskType.RETURN.value:
            raise ApiError(400, "任务类型不匹配")
        if task.status == TaskStatus.CANCELLED.value:
            raise ApiError(409, "任务已超时取消")
        if task.status in (TaskStatus.MERCHANT.value, TaskStatus.DONE.value):
            order = await self._require_order_for_task(user_id, task)
            return self._to_task_view(task, order)
        if (
            task.status
            in (TaskStatus.CONFIRM.value, TaskStatus.PENDING_PICKUP.value)
            and not task.is_active
        ):
            raise ApiError(409, "任务未激活")
        if task.status != TaskStatus.PENDING_PICKUP.value:
            raise ApiError(409, "任务状态冲突")

        order = await self._require_order_for_task(user_id, task)
        now = self._now()
        updated = await self._tasks.apply_transition(
            task,
            {
                "status": TaskStatus.MERCHANT.value,
                "shipped_at": now,
            },
        )
        if not updated:
            raise ApiError(409, "任务状态冲突")

        progress = await self._messages.latest_task_card(
            conversation_id, task.id, (CardType.PROGRESS.value,)
        )
        if progress is None:
            raise ApiError(409, "任务状态冲突")
        fresh_order = await self._reload_order(user_id, order.order_no)
        message = await self._conversation_service.update_progress_card(
            user_id,
            conversation_id,
            progress.id,
            self._build_progress_content(task, fresh_order),
        )
        conversation = await self._conversations.get_for_update(user_id, conversation_id)
        if conversation is None:
            raise self._not_found("会话不存在或无权访问")
        conversation.last_message_at = now
        await self._session.flush()
        await self._session.refresh(conversation)
        self._schedule_auto_advance(task.id)
        await self._publish_task_updated(task, fresh_order)
        await self._publish_message(conversation_id, "message.updated", message)
        await self._publish_conversation_updated(user_id, conversation_id)
        return self._to_task_view(task, fresh_order)

    async def get_waybill(
        self, user_id: int, conversation_id: int, task_id: int
    ) -> WaybillView:
        """返回退货面单；退款任务返回 400，未生成面单返回 409。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            task_id: 需要读取面单的退货任务主键。
        """
        task = await self._tasks.get(user_id, conversation_id, task_id)
        if task is None:
            raise self._not_found("任务不存在或无权访问")
        if task.task_type != TaskType.RETURN.value:
            raise ApiError(400, "任务类型不匹配")
        if (
            task.status
            not in (
                TaskStatus.PENDING_PICKUP.value,
                TaskStatus.MERCHANT.value,
                TaskStatus.DONE.value,
            )
            or task.confirmed_at is None
            or task.waybill_no is None
            or task.waybill_barcode is None
        ):
            raise ApiError(409, "面单尚未生成")

        order = await self._require_order_for_task(user_id, task)
        target = self._find_order_item_by_id(order, task.order_item_id)
        if target is None:
            raise ApiError(409, "退货商品不存在")
        return generate_waybill(
            task_id=task.id,
            carrier=self._settings.waybill_carrier,
            recipient_name=self._settings.waybill_recipient_name,
            recipient_phone=self._settings.waybill_recipient_phone,
            return_address=self._settings.waybill_return_address,
            order_no=order.order_no,
            item=self._to_product_ref(order.order_no, target),
            generated_at=task.confirmed_at,
            waybill_no=task.waybill_no,
        )

    async def complete_merchant(self, task_id: int) -> TaskView:
        """Worker 入口：把待商家收货任务推进为已退款，并联动商品与订单。

        非 `merchant` 状态（含 `done`）幂等返回当前任务，不重复退款、不重复
        更新进度卡或发布事件。调用方负责提交事务。

        参数:
            task_id: 需要自动完成的退货任务主键；后台任务不按用户过滤。
        """
        task = await self._tasks.get_for_update_by_id(task_id)
        if task is None:
            raise ApiError(404, "任务不存在")
        order = await self._require_order_for_task(task.user_id, task)
        if task.status != TaskStatus.MERCHANT.value:
            return self._to_task_view(task, order)

        now = self._now()
        updated = await self._tasks.apply_transition(
            task,
            {
                "status": TaskStatus.DONE.value,
                "refunded_at": now,
                "is_active": False,
                "suspended_at": None,
            },
        )
        if not updated:
            fresh_order = await self._require_order_for_task(task.user_id, task)
            return self._to_task_view(task, fresh_order)

        await self._refund_target_item(task.order_item_id, now)
        if await self._all_order_items_refunded(task.order_id):
            await self._set_order_status(task.order_id, OrderStatus.REFUNDED.value)
        fresh_order = await self._reload_order(task.user_id, order.order_no)
        progress = await self._messages.latest_task_card(
            task.conversation_id, task.id, (CardType.PROGRESS.value,)
        )
        message = None
        if progress is not None:
            message = await self._conversation_service.update_progress_card(
                task.user_id,
                task.conversation_id,
                progress.id,
                self._build_progress_content(task, fresh_order),
            )
        await self._publish_task_updated(task, fresh_order)
        if message is not None:
            await self._publish_message(
                task.conversation_id, "message.updated", message
            )
        await self._publish_conversation_updated(task.user_id, task.conversation_id)
        return self._to_task_view(task, fresh_order)

    async def cancel_task(self, task: AfterSalesTask) -> TaskView:
        """取消确认任务并释放仍为售后中的商品；不新增消息。

        已取消任务幂等返回当前任务；非 `confirm` 状态返回 409。取消只释放
        `in_service` 商品，已 `refunded` 商品及其时间不变，订单状态不变。
        发布 `task.updated` 与 `conversation.updated`。

        参数:
            task: 已通过归属校验并加锁的确认任务实体；调用方负责事务边界。
        """
        order = await self._require_order_for_task(task.user_id, task)
        if task.status == TaskStatus.CANCELLED.value:
            return self._to_task_view(task, order)
        if task.status != TaskStatus.CONFIRM.value:
            raise ApiError(409, "任务状态冲突")

        now = self._now()
        updated = await self._tasks.apply_transition(
            task,
            {
                "status": TaskStatus.CANCELLED.value,
                "cancelled_at": now,
                "is_active": False,
                "suspended_at": None,
            },
        )
        if not updated:
            fresh_order = await self._require_order_for_task(task.user_id, task)
            return self._to_task_view(task, fresh_order)

        await self._release_items(task)
        fresh_order = await self._reload_order(task.user_id, order.order_no)
        await self._publish_task_updated(task, fresh_order)
        await self._publish_conversation_updated(task.user_id, task.conversation_id)
        return self._to_task_view(task, fresh_order)

    def _now(self) -> datetime:
        """返回当前时间；统一经由 `now_provider`，便于测试注入固定时钟。"""
        return self._now_provider()

    def _schedule_auto_advance(self, task_id: int) -> None:
        """在会话内存队列登记自动完成任务，不直接入队。

        延迟导入避免 `app.infra.arq` 与 Worker 之间的模块循环依赖。

        参数:
            task_id: 需要自动完成的售后任务主键；重复登记自动去重。
        """
        from app.infra.arq import schedule_auto_advance

        schedule_auto_advance(self._session, task_id)

    async def _cancel_expired_confirm_in_conversation(
        self, user_id: int, conversation_id: int
    ) -> None:
        """取消当前会话内所有已超过 TTL 的确认任务。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键；只处理当前会话。
        """
        tasks = await self._tasks.list_confirm_tasks(user_id, conversation_id)
        now = self._now()
        for task in tasks:
            if check_confirm_ttl(task.applied_at, now, self._confirm_ttl_seconds):
                await self.cancel_task(task)

    async def _refund_all_order_items(self, order_id: int, refunded_at: datetime) -> None:
        """把订单全部商品置为已退款并写入退款时间。

        参数:
            order_id: 订单内部主键。
            refunded_at: 退款完成时间。
        """
        await self._session.execute(
            update(SalesOrderItem)
            .where(SalesOrderItem.order_id == order_id)
            .values(
                after_sales_status=ItemAfterSalesStatus.REFUNDED.value,
                refunded_at=refunded_at,
            )
            .execution_options(synchronize_session=False)
        )

    async def _refund_target_item(
        self, order_item_id: int | None, refunded_at: datetime
    ) -> None:
        """把退货任务目标商品置为已退款；已退款商品不覆盖退款时间。

        参数:
            order_item_id: 目标商品行主键；退货任务必填。
            refunded_at: 退款完成时间。
        """
        if order_item_id is None:
            return
        await self._session.execute(
            update(SalesOrderItem)
            .where(
                SalesOrderItem.id == order_item_id,
                SalesOrderItem.after_sales_status
                != ItemAfterSalesStatus.REFUNDED.value,
            )
            .values(
                after_sales_status=ItemAfterSalesStatus.REFUNDED.value,
                refunded_at=refunded_at,
            )
            .execution_options(synchronize_session=False)
        )

    async def _set_order_status(self, order_id: int, status: str) -> None:
        """更新订单状态，不触碰其他订单字段。

        参数:
            order_id: 订单内部主键。
            status: 目标订单状态代码，如 refunded。
        """
        await self._session.execute(
            update(SalesOrder)
            .where(SalesOrder.id == order_id)
            .values(status=status)
            .execution_options(synchronize_session=False)
        )

    async def _all_order_items_refunded(self, order_id: int) -> bool:
        """判断订单是否已不存在非退款状态的商品。

        参数:
            order_id: 订单内部主键。
        """
        remaining = await self._session.scalar(
            select(func.count())
            .select_from(SalesOrderItem)
            .where(
                SalesOrderItem.order_id == order_id,
                SalesOrderItem.after_sales_status
                != ItemAfterSalesStatus.REFUNDED.value,
            )
        )
        return int(remaining or 0) == 0

    async def _release_items(self, task: AfterSalesTask) -> None:
        """取消任务时释放仍为售后中的商品；已退款商品不回收。

        退货任务只释放目标商品；直接退款任务释放整单仍在售后的商品。

        参数:
            task: 已取消的售后任务实体。
        """
        statement = update(SalesOrderItem).where(
            SalesOrderItem.after_sales_status
            == ItemAfterSalesStatus.IN_SERVICE.value
        )
        if task.task_type == TaskType.RETURN.value:
            statement = statement.where(SalesOrderItem.id == task.order_item_id)
        else:
            statement = statement.where(SalesOrderItem.order_id == task.order_id)
        await self._session.execute(
            statement.values(
                after_sales_status=ItemAfterSalesStatus.NONE.value
            ).execution_options(synchronize_session=False)
        )

    def _build_progress_content(
        self, task: AfterSalesTask, order: OrderView
    ) -> dict[str, Any]:
        """组装售后进度卡内容（04 §9.9.6）；进度卡只在任务确认后创建。

        退货变体展示目标商品、原因、运单与三段时间线；退款变体展示整单
        商品、无原因/运单/时间线。时间统一为 ISO 8601 UTC 字符串。

        参数:
            task: 当前售后任务实体，状态已更新。
            order: 回写商品状态后重新读取的订单视图。
        """
        content: dict[str, Any] = {
            "task_id": task.id,
            "task_type": task.task_type,
            "status": task.status,
            "status_label": TASK_STATUS_LABELS.get(task.status, task.status),
            "order_no": order.order_no,
            "refund_amount": self._format_amount(task.refund_amount),
            "applied_at": self._iso_utc(task.applied_at),
            "confirmed_at": self._iso_utc(task.confirmed_at),
            "shipped_at": self._iso_utc(task.shipped_at),
            "refunded_at": self._iso_utc(task.refunded_at),
        }
        if task.task_type == TaskType.RETURN.value:
            target = self._find_order_item_by_id(order, task.order_item_id)
            if target is None:
                raise ApiError(409, "退货商品不存在")
            reason: dict[str, str] | None = None
            if task.return_reason is not None:
                reason = {
                    "code": task.return_reason,
                    "label": RETURN_REASON_LABELS.get(
                        task.return_reason, task.return_reason
                    ),
                }
            auto_advance_at: str | None = None
            if (
                task.status == TaskStatus.MERCHANT.value
                and task.shipped_at is not None
            ):
                auto_advance_at = self._iso_utc(
                    task.shipped_at
                    + timedelta(milliseconds=self._auto_advance_ms)
                )
            content.update(
                {
                    "item": self._to_product_ref(order.order_no, target).model_dump(),
                    "order_items": [],
                    "return_reason": reason,
                    "waybill_no": task.waybill_no,
                    "auto_advance_at": auto_advance_at,
                    "timeline": build_return_timeline(task.status),
                }
            )
        else:
            content.update(
                {
                    "item": None,
                    "order_items": [
                        self._to_product_ref(order.order_no, item).model_dump()
                        for item in order.items
                    ],
                    "return_reason": None,
                    "waybill_no": None,
                    "auto_advance_at": None,
                    "timeline": None,
                }
            )
        return content

    @staticmethod
    def _iso_utc(value: datetime | None) -> str | None:
        """把带时区时间格式化为 ISO 8601 UTC 字符串（以 Z 结尾）。

        参数:
            value: 需要格式化的时间；为空时返回空。
        """
        if value is None:
            return None
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")

    async def _publish_task_updated(
        self, task: AfterSalesTask, order: OrderView
    ) -> None:
        """发布 `task.updated` 事件，负载为最新任务视图。

        参数:
            task: 状态已更新的任务实体。
            order: 任务关联订单的最新只读视图。
        """
        view = self._to_task_view(task, order)
        await self._events.publish(
            task.conversation_id,
            {"type": "task.updated", "task": view.model_dump(mode="json")},
        )

    async def _publish_message(
        self, conversation_id: int, event_type: str, message: MessageView
    ) -> None:
        """发布 `message.created` 或 `message.updated` 事件。

        参数:
            conversation_id: 消息所属会话内部主键。
            event_type: 事件类型，创建消息用 message.created，原位更新用 message.updated。
            message: 最新消息视图。
        """
        await self._events.publish(
            conversation_id,
            {"type": event_type, "message": message.model_dump(mode="json")},
        )

    async def _publish_conversation_updated(
        self, user_id: int, conversation_id: int
    ) -> None:
        """发布 `conversation.updated` 事件，负载为最新会话摘要。

        参数:
            user_id: 当前用户内部主键；用于会话隔离。
            conversation_id: 会话内部主键。
        """
        summary = await self._conversation_service.get_summary(user_id, conversation_id)
        await self._events.publish(
            conversation_id,
            {
                "type": "conversation.updated",
                "conversation": summary.model_dump(mode="json"),
            },
        )

    async def _lock_and_validate_order(
        self, user_id: int, conversation_id: int, order: OrderView
    ) -> OrderView:
        """锁定会话并校验订单归属，返回重新读取的订单视图。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 任务归属会话内部主键。
            order: 调用方传入的订单只读视图；用于校验订单归属。
        """
        conversation = await self._conversations.get_for_update(user_id, conversation_id)
        if conversation is None:
            raise self._not_found("会话不存在或无权访问")
        if order.user_id != user_id:
            raise self._not_found("订单不存在或无权访问")
        fresh_order = await self._orders.find_by_order_no(user_id, order.order_no)
        if fresh_order is None or fresh_order.order_id != order.order_id:
            raise self._not_found("订单不存在或无权访问")
        return fresh_order

    async def _reload_order(self, user_id: int, order_no: str) -> OrderView:
        """回写商品状态后重新读取订单，保证卡片展示最新售后状态。

        参数:
            user_id: 当前用户内部主键。
            order_no: 订单业务编号。
        """
        order = await self._orders.find_by_order_no(user_id, order_no)
        if order is None:
            raise self._not_found("订单不存在或无权访问")
        return order

    async def _require_order_for_task(self, user_id: int, task: AfterSalesTask) -> OrderView:
        """按任务关联的订单主键读取订单；订单不存在或越权时返回 404。

        参数:
            user_id: 当前用户内部主键。
            task: 需要读取订单的售后任务实体。
        """
        orders = await self._orders.find_by_ids(user_id, [task.order_id])
        order = orders.get(task.order_id)
        if order is None:
            raise self._not_found("任务关联订单不存在")
        return order

    async def _mark_items_in_service(
        self, order: OrderView, target_item_id: int | None
    ) -> None:
        """把目标商品（target_item_id 为空时整单商品）置为售后中。

        参数:
            order: 已通过归属校验的订单只读视图。
            target_item_id: 退货目标商品主键；为空表示直接退款整单处理。
        """
        items = list(
            (
                await self._session.scalars(
                    select(SalesOrderItem).where(SalesOrderItem.order_id == order.order_id)
                )
            ).all()
        )
        for item in items:
            if target_item_id is None or item.id == target_item_id:
                item.after_sales_status = ItemAfterSalesStatus.IN_SERVICE.value
        await self._session.flush()

    async def _suspend_active_task(
        self, user_id: int, conversation_id: int, suspended_at: datetime
    ) -> AfterSalesTask | None:
        """挂起会话内当前活动任务；没有活动任务时返回空。

        参数:
            user_id: 当前用户内部主键。
            conversation_id: 会话内部主键。
            suspended_at: 挂起时间，写入 suspended_at。
        """
        active = await self._tasks.get_active(user_id, conversation_id)
        if active is None:
            return None
        return await self._tasks.suspend(active, suspended_at)

    async def _latest_focus_message_id(
        self, conversation_id: int, task_id: int
    ) -> int | None:
        """读取任务最近一张确认卡或进度卡的消息 ID，供前端高亮。

        参数:
            conversation_id: 会话内部主键；只在当前会话内查找。
            task_id: 需要定位卡片的消息绑定的任务主键。
        """
        message = await self._messages.latest_task_card(
            conversation_id, task_id, FOCUS_CARD_TYPES
        )
        return message.id if message is not None else None

    async def _views_for_tasks(
        self, user_id: int, tasks: list[AfterSalesTask]
    ) -> list[TaskView]:
        """批量组装任务视图；关联订单缺失的任务被跳过（无物理外键兜底）。

        参数:
            user_id: 当前用户内部主键。
            tasks: 同一会话内需要转换的任务实体列表。
        """
        if not tasks:
            return []
        orders = await self._orders.find_by_ids(
            user_id, sorted({task.order_id for task in tasks})
        )
        return [
            self._to_task_view(task, orders[task.order_id])
            for task in tasks
            if task.order_id in orders
        ]

    def _build_confirm_return_content(
        self, task: AfterSalesTask, order: OrderView
    ) -> dict[str, Any]:
        """组装确认退货卡内容（04 §9.9.1）。

        参数:
            task: 新建的退货任务实体。
            order: 回写商品售后状态后的订单只读视图。
        """
        target = self._find_order_item_by_id(order, task.order_item_id)
        if target is None:
            raise ApiError(409, "退货商品不存在")
        days = days_since_signed(order.signed_at, self._reference_date)
        if days is None:
            raise ApiError(409, "订单缺少签收时间，无法创建退货任务")
        return {
            "task_id": task.id,
            "task_type": task.task_type,
            "order_no": order.order_no,
            "order_status": order.status,
            "order_status_label": ORDER_STATUS_LABELS.get(order.status, order.status),
            "item": self._to_product_ref(order.order_no, target).model_dump(),
            "refund_amount": self._format_amount(task.refund_amount),
            "days_since_signed": days,
            "return_reason_options": [
                {"code": code, "label": label}
                for code, label in RETURN_REASON_OPTIONS
            ],
            "notice": RETURN_NOTICE_TEMPLATE.format(days=days),
        }

    def _build_confirm_refund_content(
        self, task: AfterSalesTask, order: OrderView
    ) -> dict[str, Any]:
        """组装确认退款卡内容（04 §9.9.2）；退款按订单实付整单退。

        参数:
            task: 新建的直接退款任务实体。
            order: 回写商品售后状态后的订单只读视图。
        """
        notice = REFUND_NOTICES.get(order.status)
        if notice is None:
            raise ApiError(409, "当前订单状态不支持直接退款")
        return {
            "task_id": task.id,
            "task_type": task.task_type,
            "order_no": order.order_no,
            "order_status": order.status,
            "order_status_label": ORDER_STATUS_LABELS.get(order.status, order.status),
            "items": [
                self._to_product_ref(order.order_no, item).model_dump()
                for item in order.items
            ],
            "refund_amount": self._format_amount(task.refund_amount),
            "notice": notice,
        }

    def _to_task_view(self, task: AfterSalesTask, order: OrderView) -> TaskView:
        """把任务实体与订单快照组装为对外任务视图。

        参数:
            task: 需要转换的售后任务实体。
            order: 任务关联订单的只读视图。
        """
        target = self._find_order_item_by_id(order, task.order_item_id)
        reason: ReturnReasonRef | None = None
        if task.return_reason is not None:
            reason = ReturnReasonRef(
                code=task.return_reason,
                label=RETURN_REASON_LABELS.get(task.return_reason, task.return_reason),
            )
        return TaskView(
            task_id=task.id,
            conversation_id=task.conversation_id,
            task_type=task.task_type,
            task_type_label=TASK_TYPE_LABELS.get(task.task_type, task.task_type),
            status=task.status,
            status_label=TASK_STATUS_LABELS.get(task.status, task.status),
            order_no=order.order_no,
            item_no=target.item_no if target is not None else None,
            item=self._to_product_ref(order.order_no, target) if target is not None else None,
            order_items=[self._to_product_ref(order.order_no, item) for item in order.items],
            refund_amount=self._format_amount(task.refund_amount),
            return_reason=reason,
            waybill_no=task.waybill_no,
            waybill_barcode=task.waybill_barcode,
            applied_at=task.applied_at,
            confirmed_at=task.confirmed_at,
            shipped_at=task.shipped_at,
            refunded_at=task.refunded_at,
            cancelled_at=task.cancelled_at,
            is_active=task.is_active,
            suspended_at=task.suspended_at,
            updated_at=task.updated_at,
            allowed_actions=allowed_actions(task.task_type, task.status, task.is_active),
        )

    def _to_product_ref(self, order_no: str, item: OrderItemView) -> ProductRef:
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
            unit_price=self._format_amount(item.unit_price),
            paid_amount=self._format_amount(item.paid_amount),
            after_sales_status=item.after_sales_status,
            after_sales_status_label=ITEM_AFTER_SALES_STATUS_LABELS.get(
                item.after_sales_status, item.after_sales_status
            ),
        )

    def _task_list_row(self, view: TaskView) -> dict[str, Any]:
        """把任务视图转换为任务列表卡的一行（04 §9.9.5）。

        参数:
            view: 需要写入任务列表卡的单个任务视图。
        """
        return {
            "task_id": view.task_id,
            "task_type": view.task_type,
            "task_type_label": view.task_type_label,
            "status": view.status,
            "status_label": view.status_label,
            "order_no": view.order_no,
            "item": view.item.model_dump() if view.item is not None else None,
            "order_items": [item.model_dump() for item in view.order_items],
            "refund_amount": view.refund_amount,
            "is_active": view.is_active,
        }

    @staticmethod
    def _resume_text(task: AfterSalesTask, order: OrderView) -> str:
        """生成恢复单个任务的助手文本；退货需带商品名。

        参数:
            task: 被恢复的售后任务实体。
            order: 任务关联订单的只读视图。
        """
        if task.task_type == TaskType.RETURN.value:
            target = TaskService._find_order_item_by_id(order, task.order_item_id)
            if target is None:
                raise ApiError(404, "退货商品不存在")
            return f"好的，接着刚才的「{target.name}」退货。"
        return f"好的，接着刚才的订单 {order.order_no} 直接退款。"

    @staticmethod
    def _find_order_item(order: OrderView, item_id: int) -> OrderItemView | None:
        """按商品行主键在订单快照中查找商品。

        参数:
            order: 订单只读视图。
            item_id: 商品行内部主键。
        """
        return next((item for item in order.items if item.item_id == item_id), None)

    @staticmethod
    def _find_order_item_by_id(
        order: OrderView, item_id: int | None
    ) -> OrderItemView | None:
        """按商品行主键查找商品；item_id 为空时返回空。

        参数:
            order: 订单只读视图。
            item_id: 商品行内部主键；直接退款任务为空。
        """
        if item_id is None:
            return None
        return next((item for item in order.items if item.item_id == item_id), None)

    @staticmethod
    def _format_amount(value: Any) -> str:
        """把 Decimal / 数值金额格式化为固定两位小数字符串。

        参数:
            value: 需要格式化的金额，通常为 Decimal。
        """
        return f"{value:.2f}"

    @staticmethod
    def _not_found(message: str) -> ApiError:
        """构造越权或不存在的 404 异常，不暴露资源存在性。

        参数:
            message: 对外展示的错误信息，不含资源存在性细节。
        """
        return ApiError(404, message)
