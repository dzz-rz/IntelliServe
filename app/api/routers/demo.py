"""演示运维路由：仅演示环境可用的数据重置接口。"""

from __future__ import annotations

import hmac
from datetime import UTC, datetime

from fastapi import APIRouter, Request, Security
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import CurrentUserDep, RedisDep, SessionDep, bearer_scheme
from app.api.schemas import ApiResponse, DemoResetData
from app.core.errors import ApiError, success_body
from app.infra.config import get_settings
from app.infra.idempotency import idempotent
from app.infra.redis import check_rate_limit
from app.modules.auth.models import AppUser
from app.modules.orders.models import ProductCategory, SalesOrder
from app.modules.orders.seed import reset_demo_data

RESET_PATH = "/api/v1/demo/reset"
"""演示重置接口路径；测试与文档共用该常量。"""

DEMO_RESET_HEADER = "X-Demo-Reset-Token"
"""演示重置令牌请求头名称。"""

RESET_RATE_LIMIT = 1
"""演示重置限流：每用户 1 次/分钟。"""

RESET_RATE_WINDOW_SECONDS = 60
"""演示重置限流窗口秒数。"""


class DemoResetRequest(BaseModel):
    """演示重置请求体。"""

    confirm: bool
    """必须为 true；为 false 时返回 400，避免误触。"""


router = APIRouter(prefix="/api/v1/demo", tags=["演示运维"])


@router.post(
    "/reset",
    dependencies=[Security(bearer_scheme)],
    summary="重置演示数据",
    response_model=ApiResponse[DemoResetData],
)
async def reset_demo(
    request: Request,
    payload: DemoResetRequest,
    current_user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
) -> JSONResponse:
    """重置演示订单、会话、消息与任务，保留用户和品类字典。

    参数:
        request: 当前请求；读取演示重置令牌请求头。
        payload: 重置请求体；confirm 必须为 true。
        current_user: 当前登录用户；重置接口要求登录且用于限流。
        session: 请求级数据库会话；重置在单事务内完成。
        redis: 请求级 Redis 客户端；用于限流与幂等。
    """
    settings = get_settings()
    if not settings.demo_mode:
        raise ApiError(404, "演示模式未启用")
    if settings.demo_reset_token:
        provided = request.headers.get(DEMO_RESET_HEADER, "")
        if not hmac.compare_digest(provided, settings.demo_reset_token):
            raise ApiError(403, "演示重置令牌无效")
    if not payload.confirm:
        raise ApiError(
            400,
            "confirm 必须为 true",
            errors=[{"field": "confirm", "message": "confirm 必须为 true"}],
        )

    await check_rate_limit(
        redis,
        key=f"rate:demo_reset:{current_user.id}",
        limit=RESET_RATE_LIMIT,
        window_seconds=RESET_RATE_WINDOW_SECONDS,
        message="请求过于频繁",
    )
    async with idempotent(
        request, redis, current_user.id, payload.model_dump(mode="json")
    ) as idem:
        if idem.replay is not None:
            return idem.replay_response()

        await reset_demo_data(session)
        orders = await session.scalar(select(func.count()).select_from(SalesOrder))
        users = await session.scalar(select(func.count()).select_from(AppUser))
        categories = await session.scalar(
            select(func.count()).select_from(ProductCategory)
        )
        reset_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        await session.commit()
        return await idem.respond(
            200,
            success_body(
                {
                    "reset_at": reset_at,
                    "orders_seeded": int(orders or 0),
                    "users_kept": int(users or 0),
                    "categories_kept": int(categories or 0),
                },
                "演示数据已重置",
            ),
        )
