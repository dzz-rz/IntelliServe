"""会话与消息 ORM 模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db import Base


class Conversation(Base):
    """对话会话；左侧会话列表按最近消息时间倒序。"""

    __tablename__ = "conversation"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uk_conversation_id_user"),
        CheckConstraint("length(btrim(title)) > 0", name="ck_conversation_title"),
        CheckConstraint(
            "pending_clarification IS NULL OR pending_clarification = 'category'",
            name="ck_conversation_pending_clarification",
        ),
        Index("idx_conversation_user_last_message", "user_id", "last_message_at"),
        {"comment": "对话会话；左侧会话列表按最近消息时间倒序"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="所属用户，逻辑关联 app_user.id"
    )
    title: Mapped[str] = mapped_column(
        String(100), nullable=False, server_default=text("'新会话'"), comment="会话标题"
    )
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="最后一条消息时间（UTC）",
    )
    pending_clarification: Mapped[str | None] = mapped_column(
        String(20), nullable=True, comment="待澄清状态：NULL 或 category"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ConversationMessage(Base):
    """会话消息；文本与卡片事件持久化，进度卡按消息原位更新。"""

    __tablename__ = "conversation_message"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id", "seq_no", name="uk_conversation_message_conversation_seq"
        ),
        CheckConstraint("seq_no > 0", name="ck_conversation_message_seq"),
        CheckConstraint(
            "sender_type IN ('user', 'assistant')", name="ck_conversation_message_sender"
        ),
        CheckConstraint(
            "message_type IN ('text', 'card')", name="ck_conversation_message_type"
        ),
        CheckConstraint(
            "card_type IS NULL OR card_type IN "
            "('confirm_return', 'confirm_refund', 'order', 'candidate', "
            "'task_list', 'progress')",
            name="ck_conversation_message_card_type",
        ),
        CheckConstraint(
            "(message_type = 'text' AND content_text IS NOT NULL "
            "AND length(btrim(content_text)) > 0 AND card_type IS NULL "
            "AND content_json IS NULL AND task_id IS NULL) "
            "OR (message_type = 'card' AND sender_type = 'assistant' "
            "AND content_text IS NULL AND card_type IS NOT NULL "
            "AND content_json IS NOT NULL AND jsonb_typeof(content_json) = 'object')",
            name="ck_conversation_message_shape",
        ),
        CheckConstraint(
            "card_type IS NULL OR card_type NOT IN "
            "('confirm_return', 'confirm_refund', 'progress') OR task_id IS NOT NULL",
            name="ck_conversation_message_task_ref",
        ),
        Index("idx_conversation_message_task_id", "task_id"),
        {"comment": "会话消息；进度卡按消息原位更新，不新增消息"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="所属会话，逻辑关联 conversation.id"
    )
    seq_no: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="会话内递增序号，同一会话唯一"
    )
    sender_type: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="发送方：user/assistant"
    )
    message_type: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="消息类型：text/card"
    )
    card_type: Mapped[str | None] = mapped_column(
        String(30), nullable=True, comment="卡片类型；文本消息为空"
    )
    content_text: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="文本消息内容；卡片消息为空"
    )
    content_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True, comment="卡片消息快照（JSON 对象）"
    )
    task_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, comment="关联售后任务；确认卡/进度卡必填"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
