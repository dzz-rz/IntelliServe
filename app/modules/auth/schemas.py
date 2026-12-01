"""A-01 登录相关请求与响应模型。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints, field_serializer


class LoginRequest(BaseModel):
    """登录请求体；用户名去首尾空格，密码不做 trim。"""

    username: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=50),
    ]
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class UserView(BaseModel):
    """对外暴露的登录用户信息。"""

    model_config = ConfigDict(from_attributes=True)

    user_no: str
    username: str
    display_name: str


class LoginData(BaseModel):
    """登录成功响应数据。"""

    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    refresh_expires_at: datetime
    user: UserView

    @field_serializer("refresh_expires_at")
    def _serialize_refresh_expires_at(self, value: datetime) -> str:
        """把过期时间序列化为带 Z 的 UTC ISO 8601 字符串。"""
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class RefreshData(BaseModel):
    """刷新成功响应数据。"""

    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    refresh_expires_at: datetime

    @field_serializer("refresh_expires_at")
    def _serialize_refresh_expires_at(self, value: datetime) -> str:
        """把过期时间序列化为带 Z 的 UTC ISO 8601 字符串。"""
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class MeData(BaseModel):
    """当前登录用户响应数据。"""

    user: UserView
