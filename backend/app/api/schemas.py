"""API 统一响应信封与数据类型；仅用于 OpenAPI 契约声明。

路由仍直接构造 `JSONResponse` 以支持幂等重放与自定义响应头；`response_model`
只影响 OpenAPI 文档，不改变运行时序列化。字段口径见 04 §3.2 与 §9。
"""

from __future__ import annotations

from pydantic import BaseModel

from app.modules.aftersales.schemas import TaskView
from app.modules.orders.waybill import WaybillView


class ApiResponse[T](BaseModel):
    """统一响应信封：成功与失败的顶层结构。"""

    code: int
    """数字状态码；成功固定 200，失败等于 HTTP 状态码。"""
    message: str
    """可展示的响应说明；失败时前端直接展示。"""
    data: T | None = None
    """业务数据；无返回数据时为 null。"""
    request_id: str
    """本次请求 ID；同时写入 X-Request-ID 响应头。"""


class TaskData(BaseModel):
    """任务详情响应数据。"""

    task: TaskView
    """任务完整视图。"""


class WaybillData(BaseModel):
    """面单响应数据。"""

    waybill: WaybillView
    """退货面单视图；仅退货任务在确认后可用。"""


class EventsTicketData(BaseModel):
    """SSE ticket 响应数据。"""

    ticket: str
    """一次性 ticket 明文；用于建立 EventSource 连接。"""
    conversation_id: int
    """ticket 绑定的会话内部主键。"""
    expires_at: str
    """ticket 过期时间，ISO 8601 UTC 字符串。"""


class DemoResetData(BaseModel):
    """演示重置响应数据。"""

    reset_at: str
    """重置完成时间，ISO 8601 UTC 字符串。"""
    orders_seeded: int
    """重置后写入的演示订单数量。"""
    users_kept: int
    """保留的演示用户数量。"""
    categories_kept: int
    """保留的商品品类数量。"""
