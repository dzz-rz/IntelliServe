"""订单列表对外数据结构：右栏「我的订单」使用的摘要视图。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class OrderItemSummary(BaseModel):
    """订单商品摘要；只包含右栏展示需要的字段，不暴露金额明细。"""

    model_config = ConfigDict(frozen=True)

    item_no: str
    """商品行业务编号，如 `1001-1`。"""
    name: str
    """商品名称，如「蓝色卫衣」。"""
    spec: str | None = None
    """规格描述；无规格时为空。"""
    after_sales_status: str
    """商品售后状态代码：none / in_service / refunded。"""
    after_sales_status_label: str
    """商品售后状态中文展示名。"""


class OrderListItem(BaseModel):
    """当前用户的一笔订单摘要；用于订单右栏列表。"""

    model_config = ConfigDict(frozen=True)

    order_no: str
    """业务订单号，如 `1001`。"""
    order_status: str
    """订单状态代码，见 `app.core.types.OrderStatus`。"""
    order_status_label: str
    """订单状态中文展示名。"""
    total_paid: str
    """订单实付金额，固定两位小数字符串。"""
    created_at: datetime
    """下单时间，ISO 8601 UTC。"""
    item_count: int
    """订单商品行数量。"""
    items: list[OrderItemSummary] = Field(default_factory=list)
    """订单商品摘要，按商品行主键升序。"""
