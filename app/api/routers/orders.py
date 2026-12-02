"""订单路由：当前登录用户的订单分页列表，供正式前端右栏使用。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Security
from fastapi.responses import JSONResponse

from app.api.deps import CurrentUserDep, SessionDep, bearer_scheme
from app.api.schemas import ApiResponse
from app.core.errors import success_body
from app.modules.conversation.schemas import Page
from app.modules.orders.schemas import OrderListItem
from app.modules.orders.service import OrderService

router = APIRouter(
    prefix="/api/v1/orders",
    tags=["订单"],
    dependencies=[Security(bearer_scheme)],
)


@router.get("", response_model=ApiResponse[Page[OrderListItem]])
async def list_orders(
    current_user: CurrentUserDep,
    session: SessionDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> JSONResponse:
    """分页返回当前用户订单摘要，按最近下单时间倒序。

    参数:
        current_user: 当前登录用户；用于用户隔离。
        session: 请求级数据库会话。
        page: 页码，从 1 开始。
        page_size: 每页数量，1–100。
    """
    result = await OrderService(session).list_orders(
        current_user.id, page, page_size
    )
    return JSONResponse(
        status_code=200, content=success_body(result.model_dump(mode="json"))
    )
