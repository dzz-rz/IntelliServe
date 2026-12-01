"""API 依赖：当前登录用户、来源校验与 TokenStore 注入。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.infra.config import get_settings
from app.infra.db import get_session
from app.infra.redis import get_redis
from app.modules.auth.repository import AuthRepository, TokenStore
from app.modules.auth.security import decode_access_token


@dataclass(frozen=True)
class CurrentUser:
    """当前登录用户的最小视图。"""

    id: int
    user_no: str
    username: str
    display_name: str


SessionDep = Annotated[AsyncSession, Depends(get_session)]
RedisDep = Annotated[Redis, Depends(get_redis)]


def _unauthorized() -> ApiError:
    """构造统一的 access token 401 异常。"""
    return ApiError(
        401,
        "access token 无效或过期",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(request: Request, session: SessionDep) -> CurrentUser:
    """解析 Bearer access token 并加载当前用户；缺失/无效/过期返回 401。"""
    authorization = request.headers.get("Authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized()

    claims = decode_access_token(token.strip())
    user = await AuthRepository(session).find_by_user_no(claims.user_no)
    if user is None:
        raise _unauthorized()

    return CurrentUser(
        id=user.id,
        user_no=user.user_no,
        username=user.username,
        display_name=user.display_name,
    )


def _origin_of(value: str) -> str:
    """从 Origin / Referer 中提取 scheme://host[:port]。"""
    parts = urlsplit(value)
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def _allowed_origins(request: Request) -> set[str]:
    """返回同源及配置项允许的前端来源集合。"""
    allowed = {_origin_of(str(request.base_url))}
    for item in get_settings().cors_origins.split(","):
        origin = _origin_of(item.strip())
        if origin:
            allowed.add(origin)
    return allowed


async def require_same_origin(request: Request) -> None:
    """校验 refresh / logout 的 Origin 或 Referer 与允许来源一致，否则 403。"""
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source or _origin_of(source) not in _allowed_origins(request):
        raise ApiError(403, "来源校验失败")


def get_token_store(request: Request, redis: RedisDep) -> TokenStore:
    """返回应用级 TokenStore；测试可通过 app.state.token_store 注入。"""
    store = getattr(request.app.state, "token_store", None)
    if store is None:
        store = TokenStore(redis)
        request.app.state.token_store = store
    return store


TokenStoreDep = Annotated[TokenStore, Depends(get_token_store)]
CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
