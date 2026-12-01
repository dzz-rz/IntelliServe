"""M-03 订单与商品定位服务。

在当前用户订单集中按订单号、商品名、品类定位目标，输出四类结果：
唯一目标、候选列表、未找到、未指定。定位只做确定性查询，不做资格判断，
也不计算退款金额。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.orders.repository import (
    OrderItemMatch,
    OrderItemView,
    OrderView,
)
from app.modules.orders.sqlalchemy_repository import SqlAlchemyOrderRepository


class ResolutionKind(StrEnum):
    """定位结果类型。"""

    UNIQUE = "unique"  # 唯一目标：可直接进入资格判断或订单卡
    CANDIDATES = "candidates"  # 多个候选：需要顾客在候选卡中点选
    NOT_FOUND = "not_found"  # 明确提到订单/商品名但未命中，走「找不到」兜底
    UNSPECIFIED = "unspecified"  # 没有任何定位线索，由 M-01 进入品类澄清


class ResolutionMode(StrEnum):
    """定位模式，决定多匹配时返回商品候选还是订单候选。"""

    AFTER_SALES = "after_sales"  # 售后模式：候选粒度为商品行
    QUERY = "query"  # 查询模式：候选粒度为订单


@dataclass(frozen=True)
class ResolutionCandidate:
    """候选行，字段与候选卡 `content.rows` 对齐。"""

    row_id: str
    """稳定行标识：售后为 `{order_no}:{item_no}`，查询为 `{order_no}:`。"""
    mode: ResolutionMode
    """该候选行所属的定位模式，前端点击时以卡片 mode 为准。"""
    order_id: int
    """订单内部主键。"""
    order_no: str
    """订单业务编号。"""
    order_status: str
    """订单状态代码。"""
    item_id: int | None
    """商品行内部主键；查询模式的订单行为空。"""
    item_no: str | None
    """商品行业务编号；查询模式的订单行为空。"""
    name: str
    """展示名称：售后候选为商品名，查询候选为该订单商品名摘要。"""
    spec: str | None
    """商品规格；查询模式的订单行为空。"""
    image_url: str | None
    """商品图片；查询模式的订单行为空。"""
    paid_amount: Decimal | None
    """商品实付；查询模式的订单行为空。"""
    total_paid: Decimal
    """订单实付。"""
    after_sales_status: str | None
    """商品售后状态；查询模式的订单行为空。"""
    category_code: str | None
    """标准品类代码；查询模式的订单行为空。"""


@dataclass(frozen=True)
class ResolutionResult:
    """M-03 定位结果。"""

    kind: ResolutionKind
    """结果类型，决定 M-01 是直接继续、出候选卡还是走兜底。"""
    order: OrderView | None
    """唯一目标时的订单；候选 / 未找到 / 未指定时为空。"""
    item: OrderItemView | None
    """唯一目标时的商品行；查询模式与候选 / 未找到 / 未指定时为空。"""
    candidates: tuple[ResolutionCandidate, ...]
    """候选列表；仅 kind=candidates 时非空。"""
    mode: ResolutionMode
    """本次定位使用的模式。"""


def _clean_hint(value: str | None) -> str | None:
    """去掉线索首尾空白；空字符串视为无线索。"""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


class ResolutionService:
    """M-03 定位服务；只读数据库，不提交事务。"""

    def __init__(self, session: AsyncSession) -> None:
        """绑定订单只读仓储。"""
        self._orders = SqlAlchemyOrderRepository(session)

    async def normalize_category(self, user_id: int, text: str) -> str | None:
        """把品类标准名、同义词或代码归一化为标准品类代码；无法识别时返回空。"""
        return await self._orders.normalize_category(user_id, text)

    async def resolve(
        self,
        user_id: int,
        mode: ResolutionMode | str,
        *,
        order_hint: str | None = None,
        product_hint: str | None = None,
        category_hint: str | None = None,
    ) -> ResolutionResult:
        """按线索定位当前用户的目标订单与商品行。

        线索优先级：订单号 > 商品名 > 品类；均无时，售后模式返回未指定，
        查询模式返回最近订单候选。同类线索多命中时按模式返回候选。
        """
        resolution_mode = ResolutionMode(mode)
        order_no = _clean_hint(order_hint)
        product_name = _clean_hint(product_hint)
        category_code: str | None = None
        if category_hint is not None:
            category_code = await self.normalize_category(user_id, category_hint)

        if order_no is not None:
            return await self._resolve_by_order(
                user_id,
                resolution_mode,
                order_no,
                product_name,
                category_code,
            )
        if product_name is not None:
            matches = await self._orders.find_items_by_name(user_id, product_name)
            return await self._resolve_matches(user_id, resolution_mode, matches)
        if category_code is not None:
            matches = await self._orders.find_items_by_category(user_id, category_code)
            return await self._resolve_matches(user_id, resolution_mode, matches)

        return await self._resolve_without_hint(user_id, resolution_mode)

    async def _resolve_by_order(
        self,
        user_id: int,
        mode: ResolutionMode,
        order_no: str,
        product_name: str | None,
        category_code: str | None,
    ) -> ResolutionResult:
        """按订单号定位；查询模式直接返回订单，售后模式继续定位商品行。"""
        order = await self._orders.find_by_order_no(user_id, order_no)
        if order is None:
            return self._not_found(mode)
        if mode is ResolutionMode.QUERY:
            return self._unique(order, None, mode)

        if product_name is not None:
            matches = await self._orders.find_items_by_name(user_id, product_name)
            scoped_items = [
                match.item for match in matches if match.order_id == order.order_id
            ]
            return self._result_for_order_items(order, scoped_items, mode)
        if category_code is not None:
            matches = await self._orders.find_items_by_category(user_id, category_code)
            scoped_items = [
                match.item for match in matches if match.order_id == order.order_id
            ]
            return self._result_for_order_items(order, scoped_items, mode)
        return self._result_for_order_items(order, list(order.items), mode)

    async def _resolve_matches(
        self,
        user_id: int,
        mode: ResolutionMode,
        matches: list[OrderItemMatch],
    ) -> ResolutionResult:
        """把商品名 / 品类命中的商品行按模式收敛为唯一目标或候选。"""
        if not matches:
            return self._not_found(mode)

        if mode is ResolutionMode.QUERY:
            return await self._resolve_query_matches(user_id, matches)

        if len(matches) == 1:
            match = matches[0]
            order = await self._orders.find_by_order_no(user_id, match.order_no)
            if order is None:
                return self._not_found(mode)
            return self._unique(order, match.item, mode)

        return ResolutionResult(
            kind=ResolutionKind.CANDIDATES,
            order=None,
            item=None,
            candidates=tuple(self._candidate_from_match(match) for match in matches),
            mode=mode,
        )

    async def _resolve_query_matches(
        self, user_id: int, matches: list[OrderItemMatch]
    ) -> ResolutionResult:
        """查询模式按订单去重：唯一订单直接返回，多订单返回订单候选。"""
        order_nos: dict[int, str] = {}
        for match in matches:
            order_nos.setdefault(match.order_id, match.order_no)

        orders = [
            order
            for order_no in order_nos.values()
            if (order := await self._orders.find_by_order_no(user_id, order_no))
            is not None
        ]
        if not orders:
            return self._not_found(ResolutionMode.QUERY)
        if len(orders) == 1:
            return self._unique(orders[0], None, ResolutionMode.QUERY)
        return self._order_candidates(orders, ResolutionMode.QUERY)

    async def _resolve_without_hint(
        self, user_id: int, mode: ResolutionMode
    ) -> ResolutionResult:
        """没有任何线索时：售后返回未指定，查询返回最近订单候选。"""
        if mode is ResolutionMode.AFTER_SALES:
            return ResolutionResult(
                kind=ResolutionKind.UNSPECIFIED,
                order=None,
                item=None,
                candidates=(),
                mode=mode,
            )

        orders = await self._orders.list_recent_orders(user_id)
        if not orders:
            return self._not_found(mode)
        return self._order_candidates(orders, mode)

    def _result_for_order_items(
        self,
        order: OrderView,
        items: list[OrderItemView],
        mode: ResolutionMode,
    ) -> ResolutionResult:
        """根据订单内命中的商品行数量，返回唯一目标或商品候选。"""
        if not items:
            return self._not_found(mode)
        if len(items) == 1:
            return self._unique(order, items[0], mode)
        return ResolutionResult(
            kind=ResolutionKind.CANDIDATES,
            order=None,
            item=None,
            candidates=tuple(
                self._candidate_from_order_item(order, item) for item in items
            ),
            mode=mode,
        )

    def _unique(
        self, order: OrderView, item: OrderItemView | None, mode: ResolutionMode
    ) -> ResolutionResult:
        """构造唯一目标结果。"""
        return ResolutionResult(
            kind=ResolutionKind.UNIQUE,
            order=order,
            item=item,
            candidates=(),
            mode=mode,
        )

    def _not_found(self, mode: ResolutionMode) -> ResolutionResult:
        """构造未找到结果。"""
        return ResolutionResult(
            kind=ResolutionKind.NOT_FOUND,
            order=None,
            item=None,
            candidates=(),
            mode=mode,
        )

    def _order_candidates(
        self, orders: list[OrderView], mode: ResolutionMode
    ) -> ResolutionResult:
        """把订单列表转换为订单粒度候选结果。"""
        return ResolutionResult(
            kind=ResolutionKind.CANDIDATES,
            order=None,
            item=None,
            candidates=tuple(
                self._candidate_from_order(order, mode) for order in orders
            ),
            mode=mode,
        )

    def _candidate_from_match(self, match: OrderItemMatch) -> ResolutionCandidate:
        """把商品行命中项转换为售后候选行。"""
        item = match.item
        return ResolutionCandidate(
            row_id=f"{match.order_no}:{item.item_no}",
            mode=ResolutionMode.AFTER_SALES,
            order_id=match.order_id,
            order_no=match.order_no,
            order_status=match.order_status,
            item_id=item.item_id,
            item_no=item.item_no,
            name=item.name,
            spec=item.spec,
            image_url=item.image_url,
            paid_amount=item.paid_amount,
            total_paid=match.total_paid,
            after_sales_status=item.after_sales_status,
            category_code=item.category_code,
        )

    def _candidate_from_order_item(
        self, order: OrderView, item: OrderItemView
    ) -> ResolutionCandidate:
        """把订单内的商品行转换为售后候选行。"""
        return ResolutionCandidate(
            row_id=f"{order.order_no}:{item.item_no}",
            mode=ResolutionMode.AFTER_SALES,
            order_id=order.order_id,
            order_no=order.order_no,
            order_status=order.status,
            item_id=item.item_id,
            item_no=item.item_no,
            name=item.name,
            spec=item.spec,
            image_url=item.image_url,
            paid_amount=item.paid_amount,
            total_paid=order.total_paid,
            after_sales_status=item.after_sales_status,
            category_code=item.category_code,
        )

    def _candidate_from_order(
        self, order: OrderView, mode: ResolutionMode
    ) -> ResolutionCandidate:
        """把订单转换为订单粒度候选行，名称取该订单商品名摘要。"""
        return ResolutionCandidate(
            row_id=f"{order.order_no}:",
            mode=mode,
            order_id=order.order_id,
            order_no=order.order_no,
            order_status=order.status,
            item_id=None,
            item_no=None,
            name="、".join(item.name for item in order.items),
            spec=None,
            image_url=None,
            paid_amount=None,
            total_paid=order.total_paid,
            after_sales_status=None,
            category_code=None,
        )
