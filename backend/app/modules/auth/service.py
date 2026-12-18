"""A-01 登录、刷新与登出服务。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.infra.config import get_settings
from app.modules.auth.models import AppUser
from app.modules.auth.repository import AuthRepository, TokenStore
from app.modules.auth.security import create_access_token, hash_password, verify_password

# 用户不存在时也执行一次哈希校验，避免通过响应时间区分用户是否存在。
_DUMMY_PASSWORD_HASH = hash_password("dummy-password-for-timing-safety")


@dataclass(frozen=True)
class LoginResult:
    """登录成功结果。"""

    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_at: datetime
    user: AppUser


@dataclass(frozen=True)
class RefreshResult:
    """刷新成功结果。"""

    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_at: datetime


class AuthService:
    """A-01：校验登录凭据、签发 access token 并管理 refresh token。"""

    def __init__(self, session: AsyncSession, token_store: TokenStore) -> None:
        self._repository = AuthRepository(session)
        self._token_store = token_store

    async def login(self, username: str, password: str) -> LoginResult:
        """校验用户名密码，签发 access token 与 refresh token。"""
        normalized = username.strip().lower()
        user = await self._repository.find_by_username(normalized)
        if user is None:
            verify_password(password, _DUMMY_PASSWORD_HASH)
            raise ApiError(401, "用户名或密码错误")
        if not verify_password(password, user.password_hash):
            raise ApiError(401, "用户名或密码错误")

        settings = get_settings()
        refresh_token, _family_id = await self._token_store.create_refresh(user.id)
        return LoginResult(
            access_token=create_access_token(user.user_no, user.id),
            expires_in=settings.access_token_ttl_seconds,
            refresh_token=refresh_token,
            refresh_expires_at=datetime.now(UTC)
            + timedelta(seconds=settings.refresh_token_ttl_seconds),
            user=user,
        )

    async def refresh(self, refresh_token: str) -> RefreshResult:
        """轮换 refresh token 并签发新的 access token。"""
        new_refresh, user_id = await self._token_store.rotate(refresh_token)
        user = await self._repository.find_by_id(user_id)
        if user is None:
            await self._token_store.revoke(new_refresh)
            raise ApiError(401, "refresh token 无效或已过期")

        settings = get_settings()
        return RefreshResult(
            access_token=create_access_token(user.user_no, user.id),
            expires_in=settings.access_token_ttl_seconds,
            refresh_token=new_refresh,
            refresh_expires_at=datetime.now(UTC)
            + timedelta(seconds=settings.refresh_token_ttl_seconds),
        )

    async def logout(self, refresh_token: str | None) -> None:
        """撤销 refresh token；不存在时保持幂等。"""
        if refresh_token:
            await self._token_store.revoke(refresh_token)
