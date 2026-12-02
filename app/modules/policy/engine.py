"""M-04 售后规则引擎：纯函数判断链路、7 天资格与退款金额。

无 IO、无数据库访问；订单与商品行由 M-01 读取后传入。判定顺序与
`frontend/prototype/js/engine.js` 的 `evaluate` / `daysSinceSigned` 保持一致。
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.core.types import ItemAfterSalesStatus, OrderStatus
from app.modules.policy.types import (
    PolicyItem,
    PolicyOrder,
    PolicyReasonCode,
    PolicyResult,
    PolicyRoute,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
"""签收自然日计算使用的业务时区。"""

RETURN_WINDOW_DAYS = 7
"""无理由退货窗口：签收自然日不超过该值仍可退货（第 7 天含当天）。"""


def days_since_signed(signed_at: datetime | None, reference_date: date) -> int | None:
    """计算签收日至基准日之间的 Asia/Shanghai 自然日数。

    带时区的时间先转换到 Asia/Shanghai；无时区的时间按上海本地时间解释。
    缺少签收时间时返回 None。结果可能为负数（签收日晚于基准日），
    是否允许由 `evaluate` 按 7 天窗口规则决定。
    """
    if signed_at is None:
        return None
    if signed_at.tzinfo is None:
        signed_date = signed_at.date()
    else:
        signed_date = signed_at.astimezone(SHANGHAI).date()
    return (reference_date - signed_date).days


def _unsupported(reason_code: PolicyReasonCode) -> PolicyResult:
    """构造不支持售后的结果（route=none，退款金额为空）。"""
    return PolicyResult(
        route=PolicyRoute.NONE,
        reason_code=reason_code,
        days=None,
        refund_amount=None,
    )


def evaluate(
    order: PolicyOrder | None,
    item: PolicyItem | None,
    reference_date: date,
) -> PolicyResult:
    """按固定规则顺序判断售后链路与退款金额。

    规则顺序：订单为空 → 已取消 → 待支付 → 已退款 → 商品售后中 →
    商品已退款 → 未发货 / 在途直接退款 → 已签收 / 已完成判断 7 天窗口 →
    其他不支持。退货金额取商品实付，直接退款金额取订单实付。
    """
    if order is None:
        return _unsupported(PolicyReasonCode.UNSUPPORTED)
    if order.status == OrderStatus.CANCELLED:
        return _unsupported(PolicyReasonCode.CANCELLED)
    if order.status == OrderStatus.PENDING_PAYMENT:
        return _unsupported(PolicyReasonCode.UNPAID)
    if order.status == OrderStatus.REFUNDED:
        return _unsupported(PolicyReasonCode.REFUNDED)
    if item is not None and item.after_sales_status == ItemAfterSalesStatus.IN_SERVICE:
        return _unsupported(PolicyReasonCode.IN_SERVICE)
    if item is not None and item.after_sales_status == ItemAfterSalesStatus.REFUNDED:
        return _unsupported(PolicyReasonCode.REFUNDED)
    if order.status in (OrderStatus.UNSHIPPED, OrderStatus.IN_TRANSIT):
        return PolicyResult(
            route=PolicyRoute.REFUND,
            reason_code=None,
            days=None,
            refund_amount=order.total_paid,
        )
    if order.status in (OrderStatus.SIGNED, OrderStatus.COMPLETED):
        if item is None:
            return _unsupported(PolicyReasonCode.UNSUPPORTED)
        days = days_since_signed(order.signed_at, reference_date)
        if days is None:
            return _unsupported(PolicyReasonCode.UNSUPPORTED)
        if days > RETURN_WINDOW_DAYS:
            return PolicyResult(
                route=PolicyRoute.NONE,
                reason_code=PolicyReasonCode.EXPIRED,
                days=days,
                refund_amount=None,
            )
        return PolicyResult(
            route=PolicyRoute.RETURN,
            reason_code=None,
            days=days,
            refund_amount=item.paid_amount,
        )
    return _unsupported(PolicyReasonCode.UNSUPPORTED)
