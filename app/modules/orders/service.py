"""订单查询服务：为正式前端右栏组装当前用户的订单分页摘要。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.aftersales.state_machine import (
    ITEM_AFTER_SALES_STATUS_LABELS,
    ORDER_STATUS_LABELS,
)
from app.modules.conversation.schemas import Page
from app.modules.orders.repository import OrderItemView, OrderView
from app.modules.orders.schemas import OrderItemSummary, OrderListItem
from app.modules.orders.sqlalchemy_repository import SqlAlchemyOrderRepository


class OrderService:
    """订单只读查询服务；所有查询按当前用户隔离。"""

    def __init__(self, session: AsyncSession) -> None:
        """绑定请求级数据库会话与订单仓储。

        参数:
            session: 请求级 SQLAlchemy 异步会话；由路由依赖注入。
        """
        self._orders = SqlAlchemyOrderRepository(session)

    async def list_orders(
        self, user_id: int, page: int, page_size: int
    ) -> Page[OrderListItem]:
        """分页返回当前用户的订单摘要，按最近下单时间倒序。

        参数:
            user_id: 当前登录用户内部主键；用于用户隔离。
            page: 页码，从 1 开始。
            page_size: 每页数量，调用方需保证在 1–100 之间。
        """
        offset = (page - 1) * page_size
        total = await self._orders.count_orders(user_id)
        orders = await self._orders.list_orders(user_id, offset, page_size)
        return Page(
            items=[self._to_order_item(order) for order in orders],
            page=page,
            page_size=page_size,
            total=total,
        )

    @staticmethod
    def _to_order_item(order: OrderView) -> OrderListItem:
        """把订单只读视图转换为右栏订单摘要。

        参数:
            order: 订单仓储返回的完整只读视图。
        """
        return OrderListItem(
            order_no=order.order_no,
            order_status=order.status,
            order_status_label=ORDER_STATUS_LABELS.get(order.status, order.status),
            total_paid=f"{order.total_paid:.2f}",
            created_at=order.created_at,
            item_count=len(order.items),
            items=[OrderService._to_item_summary(item) for item in order.items],
        )

    @staticmethod
    def _to_item_summary(item: OrderItemView) -> OrderItemSummary:
        """把订单商品行转换为右栏商品摘要。

        参数:
            item: 订单仓储返回的商品行只读视图。
        """
        return OrderItemSummary(
            item_no=item.item_no,
            name=item.name,
            spec=item.spec,
            after_sales_status=item.after_sales_status,
            after_sales_status_label=ITEM_AFTER_SALES_STATUS_LABELS.get(
                item.after_sales_status, item.after_sales_status
            ),
        )
