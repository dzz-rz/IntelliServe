"""订单仓储的 SQLAlchemy 实现；所有查询强制按用户隔离。"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.orders.models import (
    ProductCategory,
    ProductCategorySynonym,
    SalesOrder,
    SalesOrderItem,
    SalesOrderLogistics,
)
from app.modules.orders.repository import (
    DEFAULT_RECENT_ORDER_LIMIT,
    LogisticsView,
    OrderItemMatch,
    OrderItemView,
    OrderView,
)


def _like_pattern(value: str) -> str:
    """把商品名线索转换为安全的 ILIKE 子串模式，转义 `%`、`_` 与反斜杠。"""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _to_item_view(item: SalesOrderItem, category_code: str) -> OrderItemView:
    """把商品行 ORM 实体转换为只读视图。"""
    return OrderItemView(
        item_id=item.id,
        item_no=item.item_no,
        order_id=item.order_id,
        name=item.name,
        spec=item.spec,
        category_code=category_code,
        image_url=item.image_url,
        unit_price=item.unit_price,
        paid_amount=item.paid_amount,
        after_sales_status=item.after_sales_status,
    )


def _to_logistics_view(logistics: SalesOrderLogistics) -> LogisticsView:
    """把物流 ORM 实体转换为只读视图。"""
    return LogisticsView(
        carrier=logistics.carrier,
        tracking_no=logistics.tracking_no,
        latest_node=logistics.latest_node,
        node_updated_at=logistics.node_updated_at,
    )


def _to_order_view(
    order: SalesOrder,
    items: tuple[OrderItemView, ...],
    logistics: LogisticsView | None,
) -> OrderView:
    """把订单 ORM 实体及其关联快照转换为只读视图。"""
    return OrderView(
        order_id=order.id,
        order_no=order.order_no,
        user_id=order.user_id,
        status=order.status,
        has_freight_insurance=order.has_freight_insurance,
        total_paid=order.total_paid,
        created_at=order.created_at,
        paid_at=order.paid_at,
        shipped_at=order.shipped_at,
        signed_at=order.signed_at,
        items=items,
        logistics=logistics,
    )


class SqlAlchemyOrderRepository:
    """基于 SQLAlchemy 异步会话的订单只读仓储。"""

    def __init__(self, session: AsyncSession) -> None:
        """绑定请求级数据库会话。"""
        self._session = session

    async def list_recent_orders(
        self, user_id: int, limit: int = DEFAULT_RECENT_ORDER_LIMIT
    ) -> list[OrderView]:
        """按最近下单时间倒序返回当前用户订单，附带商品行与物流。"""
        statement = (
            select(SalesOrder)
            .where(SalesOrder.user_id == user_id)
            .order_by(SalesOrder.created_at.desc(), SalesOrder.id.desc())
            .limit(limit)
        )
        orders = list((await self._session.scalars(statement)).all())
        return await self._hydrate_orders(orders)

    async def list_orders(
        self, user_id: int, offset: int, limit: int
    ) -> list[OrderView]:
        """分页返回当前用户订单，按最近下单时间倒序并附带商品与物流。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            offset: 跳过的订单数量，从 0 开始。
            limit: 本页最多返回的订单数量。
        """
        statement = (
            select(SalesOrder)
            .where(SalesOrder.user_id == user_id)
            .order_by(SalesOrder.created_at.desc(), SalesOrder.id.desc())
            .offset(offset)
            .limit(limit)
        )
        orders = list((await self._session.scalars(statement)).all())
        return await self._hydrate_orders(orders)

    async def count_orders(self, user_id: int) -> int:
        """返回当前用户订单总数，用于分页。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
        """
        statement = (
            select(func.count())
            .select_from(SalesOrder)
            .where(SalesOrder.user_id == user_id)
        )
        return int(await self._session.scalar(statement) or 0)

    async def find_by_order_no(self, user_id: int, order_no: str) -> OrderView | None:
        """按订单号与用户 ID 精确查询订单；不存在或不属于该用户时返回空。"""
        normalized = order_no.strip()
        if not normalized:
            return None
        order = await self._session.scalar(
            select(SalesOrder).where(
                SalesOrder.user_id == user_id,
                SalesOrder.order_no == normalized,
            )
        )
        if order is None:
            return None
        hydrated = await self._hydrate_orders([order])
        return hydrated[0]

    async def find_by_ids(
        self, user_id: int, order_ids: Sequence[int]
    ) -> dict[int, OrderView]:
        """按订单主键批量查询当前用户订单，返回订单主键到只读视图的映射。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            order_ids: 待查询的订单内部主键集合；空集合直接返回空字典。
        """
        if not order_ids:
            return {}
        orders = list(
            (
                await self._session.scalars(
                    select(SalesOrder).where(
                        SalesOrder.user_id == user_id,
                        SalesOrder.id.in_(list(order_ids)),
                    )
                )
            ).all()
        )
        views = await self._hydrate_orders(orders)
        return {view.order_id: view for view in views}

    async def find_items_by_name(self, user_id: int, hint: str) -> list[OrderItemMatch]:
        """按商品名 ILIKE 子串查询当前用户订单集中的商品行。

        结果按订单下单时间倒序、订单内商品行主键升序排列，保证候选顺序稳定。
        """
        normalized = hint.strip()
        if not normalized:
            return []
        statement = (
            select(SalesOrder, SalesOrderItem, ProductCategory.code)
            .join(SalesOrderItem, SalesOrderItem.order_id == SalesOrder.id)
            .join(ProductCategory, ProductCategory.id == SalesOrderItem.category_id)
            .where(
                SalesOrder.user_id == user_id,
                SalesOrderItem.name.ilike(_like_pattern(normalized), escape="\\"),
            )
            .order_by(
                SalesOrder.created_at.desc(),
                SalesOrder.id.desc(),
                SalesOrderItem.id.asc(),
            )
        )
        rows = (await self._session.execute(statement)).all()
        return [
            _to_match(order, item, category_code)
            for order, item, category_code in rows
        ]

    async def find_items_by_category(
        self, user_id: int, category_code: str
    ) -> list[OrderItemMatch]:
        """按标准品类代码查询当前用户订单集中的商品行，顺序同上。"""
        statement = (
            select(SalesOrder, SalesOrderItem, ProductCategory.code)
            .join(SalesOrderItem, SalesOrderItem.order_id == SalesOrder.id)
            .join(ProductCategory, ProductCategory.id == SalesOrderItem.category_id)
            .where(
                SalesOrder.user_id == user_id,
                ProductCategory.code == category_code,
            )
            .order_by(
                SalesOrder.created_at.desc(),
                SalesOrder.id.desc(),
                SalesOrderItem.id.asc(),
            )
        )
        rows = (await self._session.execute(statement)).all()
        return [
            _to_match(order, item, category_code_value)
            for order, item, category_code_value in rows
        ]

    async def normalize_category(self, user_id: int, text: str) -> str | None:
        """把标准品类名、同义词或品类代码归一化为标准品类代码。

        `user_id` 为接口一致性保留；当前品类字典全局共享，不参与过滤。
        """
        del user_id  # 品类字典全局共享，当前实现无需用户维度。
        value = text.strip()
        if not value:
            return None

        by_name = await self._session.scalar(
            select(ProductCategory.code).where(ProductCategory.name == value)
        )
        if by_name is not None:
            return by_name

        by_code = await self._session.scalar(
            select(ProductCategory.code).where(ProductCategory.code == value.lower())
        )
        if by_code is not None:
            return by_code

        return await self._session.scalar(
            select(ProductCategory.code)
            .join(
                ProductCategorySynonym,
                ProductCategorySynonym.category_id == ProductCategory.id,
            )
            .where(ProductCategorySynonym.synonym == value)
        )

    async def _hydrate_orders(self, orders: list[SalesOrder]) -> list[OrderView]:
        """批量加载订单的商品行与物流，避免逐单查询（N+1）。"""
        if not orders:
            return []
        order_ids = [order.id for order in orders]

        item_rows = (
            await self._session.execute(
                select(SalesOrderItem, ProductCategory.code)
                .join(ProductCategory, ProductCategory.id == SalesOrderItem.category_id)
                .where(SalesOrderItem.order_id.in_(order_ids))
                .order_by(SalesOrderItem.id.asc())
            )
        ).all()
        items_by_order: dict[int, list[OrderItemView]] = {}
        for item, category_code in item_rows:
            items_by_order.setdefault(item.order_id, []).append(
                _to_item_view(item, category_code)
            )

        logistics_rows = (
            await self._session.scalars(
                select(SalesOrderLogistics).where(
                    SalesOrderLogistics.order_id.in_(order_ids)
                )
            )
        ).all()
        logistics_by_order = {
            logistics.order_id: _to_logistics_view(logistics)
            for logistics in logistics_rows
        }

        return [
            _to_order_view(
                order,
                tuple(items_by_order.get(order.id, ())),
                logistics_by_order.get(order.id),
            )
            for order in orders
        ]


def _to_match(
    order: SalesOrder, item: SalesOrderItem, category_code: str
) -> OrderItemMatch:
    """把订单、商品行与品类代码组合为查询命中项。"""
    return OrderItemMatch(
        order_id=order.id,
        order_no=order.order_no,
        order_status=order.status,
        total_paid=order.total_paid,
        item=_to_item_view(item, category_code),
    )
