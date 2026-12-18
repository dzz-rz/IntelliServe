"""订单数据访问契约：只读视图 DTO 与订单仓储协议。

M-03 定位服务只依赖本模块的协议；具体 SQLAlchemy 实现见
`app.modules.orders.sqlalchemy_repository`。所有查询强制按 `user_id` 过滤，
保证用户之间订单、商品与物流互不可见。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

DEFAULT_RECENT_ORDER_LIMIT = 10
"""订单查询未指定订单时，候选列表默认展示的最近订单数量。"""


@dataclass(frozen=True)
class OrderItemView:
    """订单商品行只读视图，供定位、资格判断与卡片渲染使用。"""

    item_id: int
    """商品行内部主键 `sales_order_item.id`。"""
    item_no: str
    """业务商品行编号，如 `1001-1`；用于候选行 `row_id`。"""
    order_id: int
    """所属订单内部主键，逻辑关联 `sales_order.id`。"""
    name: str
    """商品名称，如「蓝色卫衣」。"""
    spec: str | None
    """规格描述，如「L / 蓝色」。"""
    category_code: str
    """标准品类代码：apparel/shoes/bags/digital/home。"""
    image_url: str | None
    """商品图片地址，可为空。"""
    unit_price: Decimal
    """商品单价。"""
    paid_amount: Decimal
    """商品实付金额；退货退款金额以此为口径。"""
    after_sales_status: str
    """商品售后状态：none/in_service/refunded。"""


@dataclass(frozen=True)
class LogisticsView:
    """订单物流只读视图；未发货、待支付、已取消订单可能为空。"""

    carrier: str
    """承运商名称。"""
    tracking_no: str
    """运单号。"""
    latest_node: str
    """最新物流节点描述。"""
    node_updated_at: datetime
    """最新物流节点时间。"""


@dataclass(frozen=True)
class OrderView:
    """订单只读视图，包含商品行与物流快照。"""

    order_id: int
    """订单内部主键 `sales_order.id`。"""
    order_no: str
    """业务订单号，如 `1001`。"""
    user_id: int
    """所属用户内部主键。"""
    status: str
    """订单状态代码，见 `app.core.types.OrderStatus`。"""
    has_freight_insurance: bool
    """是否带运费险；决定寄回运费由谁承担。"""
    total_paid: Decimal
    """订单实付金额；直接退款金额以此为口径。"""
    created_at: datetime
    """下单时间。"""
    paid_at: datetime | None
    """支付时间。"""
    shipped_at: datetime | None
    """发货时间。"""
    signed_at: datetime | None
    """签收时间；退货 7 天资格以此为起点。"""
    items: tuple[OrderItemView, ...]
    """订单商品行，按内部主键升序。"""
    logistics: LogisticsView | None
    """物流快照；无物流记录时为空。"""


@dataclass(frozen=True)
class OrderItemMatch:
    """商品名 / 品类查询命中的商品行及其所属订单摘要。

    只携带候选卡与定位所需字段；需要完整订单（含全部商品与物流）时，
    调用方应使用 `find_by_order_no` 重新读取。
    """

    order_id: int
    """所属订单内部主键。"""
    order_no: str
    """所属订单业务编号。"""
    order_status: str
    """所属订单状态代码。"""
    total_paid: Decimal
    """所属订单实付金额。"""
    item: OrderItemView
    """命中的商品行。"""


class OrderRepository(Protocol):
    """订单只读仓储协议；实现必须对每个查询强制按 `user_id` 过滤。"""

    async def list_recent_orders(
        self, user_id: int, limit: int = DEFAULT_RECENT_ORDER_LIMIT
    ) -> list[OrderView]:
        """按最近下单时间倒序返回当前用户的订单（含商品行与物流）。"""
        ...

    async def list_orders(
        self, user_id: int, offset: int, limit: int
    ) -> list[OrderView]:
        """分页返回当前用户订单，按最近下单时间倒序。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
            offset: 跳过的订单数量，从 0 开始。
            limit: 本页最多返回的订单数量。
        """
        ...

    async def count_orders(self, user_id: int) -> int:
        """返回当前用户订单总数，用于分页。

        参数:
            user_id: 当前用户内部主键；用于用户隔离。
        """
        ...

    async def find_by_order_no(self, user_id: int, order_no: str) -> OrderView | None:
        """按订单号与用户 ID 精确查询订单（含商品行与物流）。"""
        ...

    async def find_items_by_name(self, user_id: int, hint: str) -> list[OrderItemMatch]:
        """在当前用户订单集中按商品名子串（ILIKE）查询商品行。"""
        ...

    async def find_items_by_category(
        self, user_id: int, category_code: str
    ) -> list[OrderItemMatch]:
        """在当前用户订单集中按标准品类代码查询商品行。"""
        ...

    async def normalize_category(self, user_id: int, text: str) -> str | None:
        """把标准品类名、同义词或品类代码确定性归一化为标准品类代码。

        `user_id` 为接口一致性保留：当前品类字典全局共享，不按用户区分；
        未来若引入用户级别名，可在同一签名下扩展。
        """
        ...
