"""FastAPI 应用入口。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from redis.exceptions import RedisError
from sqlalchemy.exc import InterfaceError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routers.auth import router as auth_router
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


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """应用生命周期：校验密钥、创建 Redis 客户端，关闭时释放。"""
    configure_logging()
    validate_jwt_secret()
    app.state.redis = create_redis(get_settings().redis_url)
    try:
        yield
    finally:
        await app.state.redis.aclose()
        app.state.redis = None
        app.state.token_store = None


app = FastAPI(title="After-Sales Chat API", version="0.1.0", lifespan=lifespan)
app.add_middleware(RequestIdMiddleware)
app.add_exception_handler(ApiError, api_error_handler)  # type: ignore[arg-type]
app.add_exception_handler(RequestValidationError, validation_error_handler)  # type: ignore[arg-type]
app.add_exception_handler(StarletteHTTPException, http_exception_handler)  # type: ignore[arg-type]
app.add_exception_handler(RedisError, service_unavailable_handler)  # type: ignore[arg-type]
app.add_exception_handler(OperationalError, service_unavailable_handler)  # type: ignore[arg-type]
app.add_exception_handler(InterfaceError, service_unavailable_handler)  # type: ignore[arg-type]
app.add_exception_handler(Exception, unhandled_exception_handler)  # type: ignore[arg-type]
app.include_router(auth_router)
