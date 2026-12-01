"""密码哈希、JWT 签发与校验工具。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.errors import ApiError
from app.infra.config import get_settings

JWT_ALGORITHM = "HS256"
MIN_JWT_SECRET_BYTES = 32

_hasher = PasswordHasher()


@dataclass(frozen=True)
class TokenClaims:
    """access token 解码后的可信用声明。"""

    user_no: str
    user_id: int
    jti: str
    issued_at: datetime
    expires_at: datetime


def hash_password(password: str) -> str:
    """使用 argon2id 计算密码哈希。"""
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """校验明文密码与 argon2id 哈希是否匹配。"""
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def _jwt_secret() -> bytes:
    """返回校验过的 JWT 密钥字节；不足 32 字节时拒绝签发/校验。"""
    secret = get_settings().jwt_secret.encode("utf-8")
    if len(secret) < MIN_JWT_SECRET_BYTES:
        raise RuntimeError("JWT_SECRET 至少需要 32 字节")
    return secret


def validate_jwt_secret() -> None:
    """启动时校验 JWT 密钥长度，配置不合法时快速失败。"""
    _jwt_secret()


def derive_refresh_token(parent_token: str) -> str:
    """基于服务端密钥确定性地派生下一代 refresh token（明文不落库）。"""
    digest = hmac.new(
        _jwt_secret(),
        f"refresh:{parent_token}".encode(),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _invalid_token() -> ApiError:
    """构造统一的 access token 401 异常。"""
    return ApiError(
        401,
        "access token 无效或过期",
        headers={"WWW-Authenticate": "Bearer"},
    )


def create_access_token(
    user_no: str,
    user_id: int,
    *,
    now: datetime | None = None,
    ttl_seconds: int | None = None,
) -> str:
    """签发 access token（HS256），`sub` 为用户编号。"""
    issued_at = now or datetime.now(UTC)
    ttl = ttl_seconds if ttl_seconds is not None else get_settings().access_token_ttl_seconds
    expires_at = issued_at + timedelta(seconds=ttl)
    payload = {
        "sub": user_no,
        "uid": user_id,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": secrets.token_hex(16),
        "typ": "access",
    }
    return jwt.encode(payload, _jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> TokenClaims:
    """校验并解码 access token；无效、过期或类型不符均抛 401。"""
    try:
        payload = jwt.decode(
            token,
            _jwt_secret(),
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "exp", "iat", "jti"]},
        )
    except jwt.PyJWTError as exc:
        raise _invalid_token() from exc

    if payload.get("typ") != "access" or "uid" not in payload:
        raise _invalid_token()

    return TokenClaims(
        user_no=str(payload["sub"]),
        user_id=int(payload["uid"]),
        jti=str(payload["jti"]),
        issued_at=datetime.fromtimestamp(int(payload["iat"]), UTC),
        expires_at=datetime.fromtimestamp(int(payload["exp"]), UTC),
    )
