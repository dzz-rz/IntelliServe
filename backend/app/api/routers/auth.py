"""A-01 认证路由：登录、刷新、登出与当前用户。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Security
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError

from app.api.deps import (
    CurrentUserDep,
    RedisDep,
    SessionDep,
    TokenStoreDep,
    bearer_scheme,
    require_same_origin,
)
from app.api.schemas import ApiResponse
from app.core.errors import ApiError, error_body, request_id_of, success_body
from app.infra.config import get_settings
from app.infra.redis import check_rate_limit
from app.modules.auth.schemas import (
    LoginData,
    LoginRequest,
    MeData,
    RefreshData,
    UserView,
)
from app.modules.auth.service import AuthService

router = APIRouter(prefix="/api/v1/auth", tags=["认证"])

REFRESH_COOKIE_NAME = "refresh_token"
REFRESH_COOKIE_PATH = "/api/v1/auth"
LOGIN_RATE_LIMIT = 5
LOGIN_RATE_WINDOW_SECONDS = 60


def _set_refresh_cookie(response: JSONResponse, token: str) -> None:
    """写入 HttpOnly refresh Cookie。"""
    settings = get_settings()
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        token,
        max_age=settings.refresh_token_ttl_seconds,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
    )


def _clear_refresh_cookie(response: JSONResponse) -> None:
    """清除 refresh Cookie（Max-Age=0）。"""
    settings = get_settings()
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        "",
        max_age=0,
        expires=0,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
    )


def _client_ip(request: Request) -> str:
    """返回登录限流使用的客户端 IP。"""
    return request.client.host if request.client else "unknown"


@router.post("/login", response_model=ApiResponse[LoginData])
async def login(
    payload: LoginRequest,
    request: Request,
    session: SessionDep,
    token_store: TokenStoreDep,
    redis: RedisDep,
) -> JSONResponse:
    """用户名 + 密码登录，返回 access token 并设置 refresh Cookie。"""
    await check_rate_limit(
        redis,
        key=f"rate:login:{_client_ip(request)}:{payload.username.lower()}",
        limit=LOGIN_RATE_LIMIT,
        window_seconds=LOGIN_RATE_WINDOW_SECONDS,
        message="登录尝试过多",
    )
    result = await AuthService(session, token_store).login(payload.username, payload.password)
    response = JSONResponse(
        status_code=200,
        content=success_body(
            LoginData(
                access_token=result.access_token,
                expires_in=result.expires_in,
                refresh_expires_at=result.refresh_expires_at,
                user=UserView.model_validate(result.user),
            ).model_dump(mode="json")
        ),
    )
    _set_refresh_cookie(response, result.refresh_token)
    return response


@router.post(
    "/refresh",
    dependencies=[Depends(require_same_origin)],
    response_model=ApiResponse[RefreshData],
)
async def refresh(
    request: Request,
    session: SessionDep,
    token_store: TokenStoreDep,
) -> JSONResponse:
    """使用 refresh Cookie 换取新的 access token，并轮换 refresh token。"""
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if not refresh_token:
        raise ApiError(401, "refresh token 无效或已过期")

    result = await AuthService(session, token_store).refresh(refresh_token)
    response = JSONResponse(
        status_code=200,
        content=success_body(
            RefreshData(
                access_token=result.access_token,
                expires_in=result.expires_in,
                refresh_expires_at=result.refresh_expires_at,
            ).model_dump(mode="json")
        ),
    )
    _set_refresh_cookie(response, result.refresh_token)
    return response


@router.post("/logout", dependencies=[Depends(require_same_origin)])
async def logout(
    request: Request,
    session: SessionDep,
    token_store: TokenStoreDep,
) -> JSONResponse:
    """撤销 refresh token 并清除 Cookie；未登录调用也返回 200。"""
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    try:
        await AuthService(session, token_store).logout(refresh_token)
    except RedisError:
        # Redis 不可用时仍要清除浏览器 Cookie，避免用户停留在带失效凭据的状态。
        response = JSONResponse(
            status_code=503,
            content=error_body(
                503,
                "服务暂不可用",
                request_id=request_id_of(request),
            ),
        )
        _clear_refresh_cookie(response)
        return response
    response = JSONResponse(status_code=200, content=success_body(None, "已退出登录"))
    _clear_refresh_cookie(response)
    return response


@router.get(
    "/me",
    dependencies=[Security(bearer_scheme)],
    response_model=ApiResponse[MeData],
)
async def me(current_user: CurrentUserDep) -> JSONResponse:
    """返回当前登录用户信息。"""
    return JSONResponse(
        status_code=200,
        content=success_body(
            MeData(
                user=UserView(
                    user_no=current_user.user_no,
                    username=current_user.username,
                    display_name=current_user.display_name,
                )
            ).model_dump(mode="json")
        ),
    )
