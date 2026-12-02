"""M-04 售后规则引擎的类型定义：规则结果、原因码与结构输入协议。

本模块只描述纯领域数据，不依赖数据库、ORM 或网络；输入协议同时兼容
测试快照 `SampleOrder` / `SampleItem` 与生产只读视图 `OrderView` / `OrderItemView`。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol


class PolicyRoute(StrEnum):
    """售后处理链路。"""

    RETURN = "return"  # 退货退款：已签收且 7 天内，需寄回商品后退款
    REFUND = "refund"  # 直接退款：未发货 / 在途，无需寄回商品
    NONE = "none"  # 不支持售后：由 M-07 按原因码输出兜底话术


class PolicyReasonCode(StrEnum):
    """不支持售后的原因码；仅在 route=none 时有值。"""

    CANCELLED = "cancelled"  # 订单已取消：不能再发起售后
    UNPAID = "unpaid"  # 订单待支付：交易尚未完成
    IN_SERVICE = "in_service"  # 商品售后中：同一商品不能重复发起售后
    REFUNDED = "refunded"  # 商品或订单已退款：不能再次退款
    EXPIRED = "expired"  # 签收超过 7 个自然日：超出退货窗口
    UNSUPPORTED = "unsupported"  # 其他不支持：缺订单、缺商品行或缺签收时间


class PolicyOrder(Protocol):
    """规则引擎所需的订单只读属性；兼容测试快照与生产 `OrderView`。"""

    @property
    def status(self) -> str:
        """订单状态代码，见 `app.core.types.OrderStatus`。"""
        ...

    @property
    def signed_at(self) -> datetime | None:
        """签收时间；用于计算 7 天退货窗口。"""
        ...

    @property
    def total_paid(self) -> Decimal:
        """订单实付金额；直接退款金额口径。"""
        ...


class PolicyItem(Protocol):
    """规则引擎所需的商品行只读属性；兼容测试快照与生产 `OrderItemView`。"""

    @property
    def after_sales_status(self) -> str:
        """商品售后状态代码，见 `app.core.types.ItemAfterSalesStatus`。"""
        ...

    @property
    def paid_amount(self) -> Decimal:
        """商品实付金额；退货退款金额口径。"""
        ...


@dataclass(frozen=True)
class PolicyResult:
    """M-04 规则判断结果。"""

    route: PolicyRoute
    """处理链路：return / refund / none。"""
    reason_code: PolicyReasonCode | None
    """不支持的原因码；route 为 return 或 refund 时为 None。"""
    days: int | None
    """签收至基准日的上海自然日数；仅已签收 / 已完成链路（return、expired）有值。"""
    refund_amount: Decimal | None
    """退款金额；return 取商品实付，refund 取订单实付，none 时为 None。"""
