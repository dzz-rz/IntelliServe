"""登录用户 ORM 模型。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Identity,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db import Base


class AppUser(Base):
    """登录用户表；演示环境预置账号，不开放注册。"""

    __tablename__ = "app_user"
    __table_args__ = (
        UniqueConstraint("user_no", name="uk_app_user_user_no"),
        UniqueConstraint("username", name="uk_app_user_username"),
        CheckConstraint(
            "username = lower(username) AND length(btrim(username)) > 0",
            name="ck_app_user_username",
        ),
        CheckConstraint("length(btrim(display_name)) > 0", name="ck_app_user_display_name"),
        CheckConstraint(
            "length(btrim(password_hash)) > 0", name="ck_app_user_password_hash"
        ),
        {"comment": "登录用户；演示环境预置账号，不开放注册"},
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True, comment="主键，自增"
    )
    user_no: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="业务用户编号，如 U10001"
    )
    username: Mapped[str] = mapped_column(
        String(50), nullable=False, comment="登录名，统一小写存储，唯一"
    )
    password_hash: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="密码哈希（argon2id），禁止存明文"
    )
    display_name: Mapped[str] = mapped_column(String(50), nullable=False, comment="用户显示名")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="创建时间（UTC）",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="最后更新时间（UTC），由触发器维护",
    )
