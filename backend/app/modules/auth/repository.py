"""鉴权数据访问：登录用户查询与 Redis refresh token 存储。"""

from __future__ import annotations

import hashlib
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.infra.config import get_settings
from app.modules.auth.models import AppUser
from app.modules.auth.security import derive_refresh_token

DEFAULT_REPLAY_GRACE_SECONDS = 30


class AuthRepository:
    """登录用户的数据访问对象。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find_by_username(self, username: str) -> AppUser | None:
        """按登录名（统一小写）查询用户。"""
        return await self._session.scalar(select(AppUser).where(AppUser.username == username))

    async def find_by_user_no(self, user_no: str) -> AppUser | None:
        """按业务用户编号查询用户。"""
        return await self._session.scalar(select(AppUser).where(AppUser.user_no == user_no))

    async def find_by_id(self, user_id: int) -> AppUser | None:
        """按内部主键查询用户。"""
        return await self._session.get(AppUser, user_id)


@dataclass(frozen=True)
class RefreshRecord:
    """Redis 中保存的 refresh token 记录。"""

    user_id: int
    family_id: str
    expires_at: float
    revoked: bool = False
    rotated_at: float | None = None


class TokenStore:
    """Redis refresh token 存储：只保存 SHA-256 哈希，支持轮换与重放检测。"""

    def __init__(
        self,
        redis: Redis,
        *,
        refresh_ttl_seconds: int | None = None,
        replay_grace_seconds: int | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        settings = get_settings()
        self._redis = redis
        self._refresh_ttl_seconds = (
            refresh_ttl_seconds
            if refresh_ttl_seconds is not None
            else settings.refresh_token_ttl_seconds
        )
        self._replay_grace_seconds = (
            replay_grace_seconds
            if replay_grace_seconds is not None
            else DEFAULT_REPLAY_GRACE_SECONDS
        )
        self._clock = clock

    @staticmethod
    def _hash(token: str) -> str:
        """计算 refresh token 的 SHA-256 十六进制摘要。"""
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _record_key(digest: str) -> str:
        """Redis 中单条 refresh token 记录的键。"""
        return f"refresh:{digest}"

    @staticmethod
    def _family_key(family_id: str) -> str:
        """Redis 中同一 family 的 token 摘要集合键。"""
        return f"refresh_family:{family_id}"

    @staticmethod
    def _invalid_refresh() -> ApiError:
        """构造统一的 refresh token 401 异常。"""
        return ApiError(401, "refresh token 无效或已过期")

    async def create_refresh(self, user_id: int) -> tuple[str, str]:
        """创建新的 refresh token 与 family，返回（明文, family_id）。"""
        plain_token = secrets.token_urlsafe(48)
        family_id = secrets.token_hex(16)
        await self._issue(plain_token, user_id, family_id)
        return plain_token, family_id

    async def validate(self, plain_token: str) -> RefreshRecord:
        """校验 refresh token 是否仍然有效，并返回对应记录。"""
        record = await self._load(plain_token)
        if record is None or record.revoked or record.rotated_at is not None:
            raise self._invalid_refresh()
        if record.expires_at <= self._clock():
            raise self._invalid_refresh()
        return record

    async def rotate(self, plain_token: str) -> tuple[str, int]:
        """轮换 refresh token：返回新明文与用户 ID；重放则撤销整个 family。"""
        digest = self._hash(plain_token)
        record = await self._load(plain_token)
        if record is None or record.revoked:
            raise self._invalid_refresh()

        now = self._clock()
        if record.expires_at <= now:
            await self._redis.delete(self._record_key(digest))
            raise self._invalid_refresh()

        # 子 token 由父 token 确定性派生：并发刷新得到同一个新 token，
        # 既满足 30 秒宽限期「返回同一新 token」，又保证一个 family 只有一个活动令牌。
        child_plain = derive_refresh_token(plain_token)

        if record.rotated_at is not None:
            if now - record.rotated_at > self._replay_grace_seconds:
                await self.revoke_family(record.family_id)
                raise self._invalid_refresh()
            if await self._load(child_plain) is None:
                raise self._invalid_refresh()
            return child_plain, record.user_id

        await self._issue(child_plain, record.user_id, record.family_id)
        key = self._record_key(digest)
        await self._redis.hset(key, mapping={"rotated_at": repr(now)})  # type: ignore[misc]
        await self._redis.expireat(key, int(record.expires_at))
        return child_plain, record.user_id

    async def revoke(self, plain_token: str) -> None:
        """撤销单个 refresh token；不存在时保持幂等。"""
        digest = self._hash(plain_token)
        record = await self._load(plain_token)
        if record is not None:
            await self._redis.srem(self._family_key(record.family_id), digest)  # type: ignore[misc]
        await self._redis.delete(self._record_key(digest))

    async def revoke_family(self, family_id: str) -> None:
        """撤销同一 family 下的全部 refresh token。"""
        family_key = self._family_key(family_id)
        digests = await self._redis.smembers(family_key)  # type: ignore[misc]
        if digests:
            await self._redis.delete(*(self._record_key(digest) for digest in digests))
        await self._redis.delete(family_key)

    async def _issue(self, plain_token: str, user_id: int, family_id: str) -> None:
        """写入一条新的 refresh token 记录与 family 索引。"""
        digest = self._hash(plain_token)
        expires_at = self._clock() + self._refresh_ttl_seconds
        key = self._record_key(digest)
        await self._redis.hset(  # type: ignore[misc]
            key,
            mapping={
                "user_id": str(user_id),
                "family_id": family_id,
                "expires_at": repr(expires_at),
                "revoked": "0",
            },
        )
        await self._redis.expireat(key, int(expires_at))
        family_key = self._family_key(family_id)
        await self._redis.sadd(family_key, digest)  # type: ignore[misc]
        await self._redis.expireat(family_key, int(expires_at))

    async def _load(self, plain_token: str) -> RefreshRecord | None:
        """按明文 token 的哈希读取记录。"""
        data = await self._redis.hgetall(  # type: ignore[misc]
            self._record_key(self._hash(plain_token))
        )
        if not data:
            return None
        rotated_at = data.get("rotated_at")
        return RefreshRecord(
            user_id=int(data["user_id"]),
            family_id=data["family_id"],
            expires_at=float(data["expires_at"]),
            revoked=data.get("revoked") == "1",
            rotated_at=float(rotated_at) if rotated_at else None,
        )
