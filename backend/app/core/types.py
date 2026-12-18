"""业务枚举定义：与数据库状态代码保持一致，供各模块共享。"""

from __future__ import annotations

from enum import StrEnum


class OrderStatus(StrEnum):
    """订单状态代码。"""

    PENDING_PAYMENT = "pending_payment"
    UNSHIPPED = "unshipped"
    IN_TRANSIT = "in_transit"
    SIGNED = "signed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class ItemAfterSalesStatus(StrEnum):
    """商品售后状态代码。"""

    NONE = "none"
    IN_SERVICE = "in_service"
    REFUNDED = "refunded"


class TaskType(StrEnum):
    """售后任务类型代码。"""

    RETURN = "return"
    REFUND = "refund"


class TaskStatus(StrEnum):
    """售后任务状态代码。"""

    CONFIRM = "confirm"
    PENDING_PICKUP = "pending_pickup"
    MERCHANT = "merchant"
    DONE = "done"
    CANCELLED = "cancelled"


class ReturnReason(StrEnum):
    """退货原因代码。"""

    NO_REASON = "no_reason"
    QUALITY_ISSUE = "quality_issue"
    SIZE_MISMATCH = "size_mismatch"
    WRONG_ITEM = "wrong_item"
    OTHER = "other"


class SenderType(StrEnum):
    """消息发送方代码。"""

    USER = "user"
    ASSISTANT = "assistant"


class MessageType(StrEnum):
    """消息类型代码。"""

    TEXT = "text"
    CARD = "card"


class CardType(StrEnum):
    """卡片消息类型代码。"""

    CONFIRM_RETURN = "confirm_return"
    CONFIRM_REFUND = "confirm_refund"
    ORDER = "order"
    CANDIDATE = "candidate"
    TASK_LIST = "task_list"
    PROGRESS = "progress"


class PendingClarification(StrEnum):
    """会话待澄清状态。"""

    CATEGORY = "category"
