"""FastAPI 应用入口。"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from redis.exceptions import RedisError
from sqlalchemy.exc import InterfaceError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routers.auth import router as auth_router
from app.api.routers.conversations import router as conversations_router
from app.api.routers.demo import router as demo_router
from app.api.routers.events import router as events_router
from app.api.routers.orders import router as orders_router
from app.api.routers.tasks import router as tasks_router
from app.api.sse import EventBus
from app.core.errors import (
    ApiError,
    RequestIdMiddleware,
    api_error_handler,
    http_exception_handler,
    service_unavailable_handler,
    unhandled_exception_handler,
    validation_error_handler,
)
from app.infra.config import get_settings
from app.infra.logging import configure_logging
from app.infra.redis import create_redis
from app.modules.auth.security import validate_jwt_secret

_LOGGER = logging.getLogger(__name__)

CORS_ALLOW_HEADERS = [
    "Authorization",
    "Content-Type",
    "Idempotency-Key",
    "X-Request-ID",
    "X-Demo-Reset-Token",
]
"""允许跨域携带的请求头；与 04 §3.7 一致。"""


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """应用生命周期：校验密钥、创建 Redis/事件总线/ARQ 连接，关闭时释放。

    参数:
        app: FastAPI 实例；启动时把 Redis、事件总线与 ARQ 连接池写入应用状态。
    """
    configure_logging()
    validate_jwt_secret()
    app.state.redis = create_redis(get_settings().redis_url)
    app.state.event_bus = EventBus(app.state.redis)
    app.state.arq_pool = None
    try:
        from app.infra.arq import create_arq_pool

        try:
            app.state.arq_pool = await create_arq_pool()
        except Exception:  # noqa: BLE001 - Redis 暂不可用不阻塞 API 启动
            _LOGGER.warning("ARQ 连接池创建失败，自动流转将依赖巡检兜底")
        yield
    finally:
        if app.state.arq_pool is not None:
            await app.state.arq_pool.aclose()
        await app.state.redis.aclose()
        app.state.redis = None
        app.state.token_store = None
        app.state.event_bus = None
        app.state.arq_pool = None


settings = get_settings()
app = FastAPI(title="After-Sales Chat API", version="0.1.0", lifespan=lifespan)
app.add_middleware(RequestIdMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=CORS_ALLOW_HEADERS,
)
app.add_exception_handler(ApiError, api_error_handler)  # type: ignore[arg-type]
app.add_exception_handler(RequestValidationError, validation_error_handler)  # type: ignore[arg-type]
app.add_exception_handler(StarletteHTTPException, http_exception_handler)  # type: ignore[arg-type]
app.add_exception_handler(RedisError, service_unavailable_handler)  # type: ignore[arg-type]
app.add_exception_handler(OperationalError, service_unavailable_handler)  # type: ignore[arg-type]
app.add_exception_handler(InterfaceError, service_unavailable_handler)  # type: ignore[arg-type]
app.add_exception_handler(Exception, unhandled_exception_handler)  # type: ignore[arg-type]
app.include_router(auth_router)
app.include_router(conversations_router)
app.include_router(orders_router)
app.include_router(tasks_router)
app.include_router(events_router)
app.include_router(demo_router)
