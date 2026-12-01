"""A-01 登录与令牌的单元测试：密码哈希、JWT 签发与校验。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.errors import ApiError
from app.modules.auth.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_hash_password_differs_from_plaintext() -> None:
    """密码哈希不得等于明文，且使用 argon2id。"""
    hashed = hash_password("demo1234")

    assert hashed != "demo1234"
    assert hashed.startswith("$argon2id$")


def test_verify_password_accepts_correct_and_rejects_wrong() -> None:
    """verify_password 仅对正确密码返回 True。"""
    hashed = hash_password("demo1234")

    assert verify_password("demo1234", hashed) is True
    assert verify_password("wrong-password", hashed) is False


def test_access_token_round_trip() -> None:
    """签发的 access token 可解码出用户编号、内部 ID 与 JWT 声明。"""
    token = create_access_token("U10001", 7)

    claims = decode_access_token(token)

    assert claims.user_no == "U10001"
    assert claims.user_id == 7
    assert claims.jti
    assert claims.expires_at > datetime.now(UTC)


def test_expired_access_token_raises_401() -> None:
    """过期 access token 解码时抛出 401 业务异常。"""
    token = create_access_token(
        "U10001",
        7,
        now=datetime.now(UTC) - timedelta(hours=1),
        ttl_seconds=60,
    )

    with pytest.raises(ApiError) as exc_info:
        decode_access_token(token)

    assert exc_info.value.status_code == 401
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


@pytest.mark.parametrize("token", ["not-a-jwt", ""])
def test_invalid_access_token_raises_401(token: str) -> None:
    """非法或空 access token 统一按 401 处理。"""
    with pytest.raises(ApiError) as exc_info:
        decode_access_token(token)

    assert exc_info.value.status_code == 401


def test_short_jwt_secret_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """JWT 密钥不足 32 字节时拒绝签发令牌。"""
    from app.modules.auth import security

    class _ShortSettings:
        jwt_secret = "too-short"

    monkeypatch.setattr(security, "get_settings", lambda: _ShortSettings())

    with pytest.raises(RuntimeError):
        security.create_access_token("U10001", 1, ttl_seconds=60)
