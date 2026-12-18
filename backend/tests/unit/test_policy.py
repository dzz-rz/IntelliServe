"""M-04 纯规则引擎单元测试：链路选择、7 天资格、时区自然日与退款口径。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.modules.policy.engine import days_since_signed, evaluate
from app.modules.policy.types import PolicyReasonCode, PolicyRoute

SHANGHAI = ZoneInfo("Asia/Shanghai")
REFERENCE_DATE = date(2026, 11, 30)


@pytest.mark.parametrize(
    ("order_no", "expected_days", "expected_amount"),
    [
        ("1001", 3, Decimal("199.00")),
        ("1002", 5, Decimal("299.00")),
        ("1010", 6, Decimal("199.00")),
    ],
    ids=["signed_day_3", "completed_day_5", "completed_day_6"],
)
def test_signed_within_7_days_returns(
    sample_orders: dict[str, Any],
    order_no: str,
    expected_days: int,
    expected_amount: Decimal,
) -> None:
    """签收 / 已完成且自然日不超过 7 天时应走退货，金额取商品实付。"""
    order = sample_orders[order_no]
    item = order.items[0]

    result = evaluate(order, item, REFERENCE_DATE)

    assert result.route == "return"
    assert result.route is PolicyRoute.RETURN
    assert result.reason_code is None
    assert result.days == expected_days
    assert result.refund_amount == expected_amount


def test_signed_day_8_expired(sample_orders: dict[str, Any]) -> None:
    """1003 签收已 10 天，应判定超期并返回 days。"""
    order = sample_orders["1003"]
    item = order.items[0]

    result = evaluate(order, item, REFERENCE_DATE)

    assert result.route is PolicyRoute.NONE
    assert result.reason_code is PolicyReasonCode.EXPIRED
    assert result.days == 10
    assert result.refund_amount is None


def test_signed_exactly_7_days_still_returns(sample_orders: dict[str, Any]) -> None:
    """签收自然日恰好 7 天仍在窗口内，允许退货。"""
    order = replace(
        sample_orders["1001"],
        signed_at=datetime(2026, 11, 23, 10, 0, tzinfo=SHANGHAI),
    )
    item = order.items[0]

    result = evaluate(order, item, REFERENCE_DATE)

    assert result.route is PolicyRoute.RETURN
    assert result.reason_code is None
    assert result.days == 7
    assert result.refund_amount == Decimal("199.00")


def test_signed_8_days_expires(sample_orders: dict[str, Any]) -> None:
    """签收自然日第 8 天超期，不允许退货。"""
    order = replace(
        sample_orders["1001"],
        signed_at=datetime(2026, 11, 22, 10, 0, tzinfo=SHANGHAI),
    )
    item = order.items[0]

    result = evaluate(order, item, REFERENCE_DATE)

    assert result.route is PolicyRoute.NONE
    assert result.reason_code is PolicyReasonCode.EXPIRED
    assert result.days == 8
    assert result.refund_amount is None


def test_signed_at_utc_uses_shanghai_calendar_days(sample_orders: dict[str, Any]) -> None:
    """UTC 签收时间跨过上海日期边界时，按上海自然日计算为 6 天而非 7 天。"""
    # 2026-11-23 16:30 UTC == 2026-11-24 00:30 Asia/Shanghai。
    order = replace(
        sample_orders["1001"],
        signed_at=datetime(2026, 11, 23, 16, 30, tzinfo=UTC),
    )
    item = order.items[0]

    result = evaluate(order, item, REFERENCE_DATE)

    assert result.days == 6
    assert result.route is PolicyRoute.RETURN


def test_days_since_signed_treats_naive_as_shanghai_local() -> None:
    """无时区的签收时间按上海本地时间解释。"""
    assert days_since_signed(datetime(2026, 11, 24, 0, 10), REFERENCE_DATE) == 6
    assert days_since_signed(datetime(2026, 11, 27, 23, 59), REFERENCE_DATE) == 3


def test_days_since_signed_returns_none_without_signed_at() -> None:
    """缺少签收时间时无法计算自然日，返回 None。"""
    assert days_since_signed(None, REFERENCE_DATE) is None


@pytest.mark.parametrize(
    ("order_no", "expected_amount"),
    [("1004", Decimal("399.00")), ("1005", Decimal("159.00"))],
    ids=["unshipped", "in_transit"],
)
def test_unshipped_or_in_transit_refunds(
    sample_orders: dict[str, Any], order_no: str, expected_amount: Decimal
) -> None:
    """未发货 / 在途订单直接退款，金额取订单实付且不计算天数。"""
    order = sample_orders[order_no]
    item = order.items[0]

    result = evaluate(order, item, REFERENCE_DATE)

    assert result.route is PolicyRoute.REFUND
    assert result.reason_code is None
    assert result.days is None
    assert result.refund_amount == expected_amount


@pytest.mark.parametrize(
    ("order_no", "expected_reason"),
    [
        ("1006", PolicyReasonCode.CANCELLED),
        ("1007", PolicyReasonCode.UNPAID),
        ("1008", PolicyReasonCode.IN_SERVICE),
        ("1009", PolicyReasonCode.REFUNDED),
    ],
    ids=["cancelled", "unpaid", "in_service", "refunded"],
)
def test_unsupported_order_or_item_states(
    sample_orders: dict[str, Any],
    order_no: str,
    expected_reason: PolicyReasonCode,
) -> None:
    """已取消 / 待支付 / 商品售后中 / 已退款均返回 none 与对应原因码。"""
    order = sample_orders[order_no]
    item = order.items[0]

    result = evaluate(order, item, REFERENCE_DATE)

    assert result.route is PolicyRoute.NONE
    assert result.reason_code is expected_reason
    assert result.days is None
    assert result.refund_amount is None


def test_missing_order_is_unsupported() -> None:
    """订单为空时无法判断资格，返回 unsupported。"""
    result = evaluate(None, None, REFERENCE_DATE)

    assert result.route is PolicyRoute.NONE
    assert result.reason_code is PolicyReasonCode.UNSUPPORTED
    assert result.days is None
    assert result.refund_amount is None


def test_item_none_on_unshipped_still_refunds(sample_orders: dict[str, Any]) -> None:
    """未发货订单不依赖商品行，item 为空仍可直接退款。"""
    order = sample_orders["1004"]

    result = evaluate(order, None, REFERENCE_DATE)

    assert result.route is PolicyRoute.REFUND
    assert result.reason_code is None
    assert result.days is None
    assert result.refund_amount == Decimal("399.00")


def test_item_none_on_signed_is_unsupported(sample_orders: dict[str, Any]) -> None:
    """已签收订单缺少商品行时无法确定退货金额，返回 unsupported。"""
    order = sample_orders["1001"]

    result = evaluate(order, None, REFERENCE_DATE)

    assert result.route is PolicyRoute.NONE
    assert result.reason_code is PolicyReasonCode.UNSUPPORTED
    assert result.days is None
    assert result.refund_amount is None


@pytest.mark.parametrize("order_no", ["1001", "1002"], ids=["signed", "completed"])
def test_missing_signed_at_is_unsupported(
    sample_orders: dict[str, Any], order_no: str
) -> None:
    """签收 / 已完成订单缺少签收时间时返回 unsupported，不能当作未超期。"""
    order = replace(sample_orders[order_no], signed_at=None)
    item = order.items[0]

    result = evaluate(order, item, REFERENCE_DATE)

    assert result.route is PolicyRoute.NONE
    assert result.reason_code is PolicyReasonCode.UNSUPPORTED
    assert result.days is None
    assert result.refund_amount is None


def test_return_amount_uses_item_paid_amount(sample_orders: dict[str, Any]) -> None:
    """退货金额取商品实付，而非订单实付。"""
    order = sample_orders["1001"]
    item = order.items[1]

    result = evaluate(order, item, REFERENCE_DATE)

    assert order.total_paid == Decimal("328.00")
    assert result.refund_amount == Decimal("129.00")


def test_refund_amount_uses_order_total_paid(sample_orders: dict[str, Any]) -> None:
    """直接退款金额取订单实付，而非商品实付。"""
    order = replace(sample_orders["1004"], total_paid=Decimal("500.00"))

    result = evaluate(order, order.items[0], REFERENCE_DATE)

    assert result.route is PolicyRoute.REFUND
    assert result.refund_amount == Decimal("500.00")
