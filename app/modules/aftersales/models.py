"""售后任务 ORM 模型。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db import Base

_ACTIVE_STATUSES_SQL = "status NOT IN ('done', 'cancelled')"


class AfterSalesTask(Base):
    """售后任务；退货按商品、直接退款按订单，任务归属用户与会话。"""

    __tablename__ = "after_sales_task"
    __table_args__ = (
        UniqueConstraint("id", "conversation_id", name="uk_after_sales_task_id_conversation"),
        CheckConstraint("task_type IN ('return', 'refund')", name="ck_after_sales_task_type"),
        CheckConstraint(
            "status IN ('confirm', 'pending_pickup', 'merchant', 'done', 'cancelled')",
            name="ck_after_sales_task_status",
        ),
        CheckConstraint(
            "return_reason IS NULL OR return_reason IN "
            "('no_reason', 'quality_issue', 'size_mismatch', 'wrong_item', 'other')",
            name="ck_after_sales_task_return_reason",
        ),
        CheckConstraint(
            "(task_type = 'return' AND order_item_id IS NOT NULL) "
            "OR (task_type = 'refund' AND order_item_id IS NULL)",
            name="ck_after_sales_task_target",
        ),
        CheckConstraint(
            "task_type <> 'refund' OR status IN ('confirm', 'done', 'cancelled')",
            name="ck_after_sales_task_refund_status",
        ),
        CheckConstraint("refund_amount > 0", name="ck_after_sales_task_amount"),
        CheckConstraint("version >= 0", name="ck_after_sales_task_version"),
        CheckConstraint(
            "(NOT is_active OR suspended_at IS NULL) "
            "AND (is_active OR status IN ('done', 'cancelled') "
            "OR suspended_at IS NOT NULL) "
            "AND (status <> 'cancelled' OR suspended_at IS NULL)",
            name="ck_after_sales_task_active",
        ),
        CheckConstraint(
            "status NOT IN ('done', 'cancelled') OR is_active = FALSE",
            name="ck_after_sales_task_active_done",
        ),
        CheckConstraint(
            "(status = 'done') = (refunded_at IS NOT NULL)", name="ck_after_sales_task_done"
        ),
        CheckConstraint(
            "(status = 'cancelled') = (cancelled_at IS NOT NULL)",
            name="ck_after_sales_task_cancelled",
        ),
        CheckConstraint(
            "(status IN ('confirm', 'cancelled') AND confirmed_at IS NULL) "
            "OR (status IN ('pending_pickup', 'merchant', 'done') "
            "AND confirmed_at IS NOT NULL)",
            name="ck_after_sales_task_confirmed",
        ),
        CheckConstraint(
            "task_type <> 'return' OR status IN ('confirm', 'cancelled') "
            "OR return_reason IS NOT NULL",
            name="ck_after_sales_task_reason_required",
        ),
        CheckConstraint(
            "task_type <> 'refund' OR return_reason IS NULL",
            name="ck_after_sales_task_reason_refund",
        ),
        CheckConstraint(
            "(task_type = 'return' AND status IN ('confirm', 'cancelled') "
            "AND waybill_no IS NULL AND waybill_barcode IS NULL) "
            "OR (task_type = 'return' AND status IN ('pending_pickup', 'merchant', 'done') "
            "AND waybill_no IS NOT NULL AND waybill_barcode IS NOT NULL) "
            "OR (task_type = 'refund' AND waybill_no IS NULL AND waybill_barcode IS NULL)",
            name="ck_after_sales_task_waybill",
        ),
        CheckConstraint(
            "(task_type = 'return' AND status IN ('merchant', 'done') "
            "AND shipped_at IS NOT NULL) "
            "OR (task_type = 'return' AND status IN ('confirm', 'pending_pickup', 'cancelled') "
            "AND shipped_at IS NULL) "
            "OR (task_type = 'refund' AND shipped_at IS NULL)",
            name="ck_after_sales_task_shipped",
        ),
        Index(
            "uk_after_sales_task_active_item",
            "order_item_id",
            unique=True,
            postgresql_where=text(
                "task_type = 'return' AND status NOT IN ('done', 'cancelled')"
            ),
        ),
        Index(
            "uk_after_sales_task_active_refund_order",
            "order_id",
            unique=True,
            postgresql_where=text(
                "task_type = 'refund' AND status NOT IN ('done', 'cancelled')"
            ),
        ),
        Index(
            "uk_after_sales_task_active_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("is_active = TRUE AND status NOT IN ('done', 'cancelled')"),
        ),
        Index(
            "idx_after_sales_task_unfinished_conversation",
            "conversation_id",
            "created_at",
            postgresql_where=text(_ACTIVE_STATUSES_SQL),
        ),
        Index("idx_after_sales_task_order_id", "order_id"),
        Index("idx_after_sales_task_order_item_id", "order_item_id"),
        Index(
            "idx_after_sales_task_merchant_updated",
            "updated_at",
            postgresql_where=text("status = 'merchant'"),
        ),
        Index(
            "idx_after_sales_task_confirm_applied",
            "applied_at",
            postgresql_where=text("status = 'confirm'"),
        ),
        {"comment": "售后任务；退货按商品、直接退款按订单"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="所属用户，逻辑关联 app_user.id"
    )
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="归属会话，逻辑关联 conversation.id"
    )
    order_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="关联订单，逻辑关联 sales_order.id"
    )
    order_item_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, comment="关联商品行；退货必填，退款为空"
    )
    task_type: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="任务类型：return/refund"
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, comment="任务状态代码")
    return_reason: Mapped[str | None] = mapped_column(
        String(30), nullable=True, comment="退货原因代码；退款任务为空"
    )
    refund_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, comment="退款金额快照"
    )
    waybill_no: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="退货寄回运单号"
    )
    waybill_barcode: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="面单条码"
    )
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), comment="申请时间"
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="确认时间"
    )
    shipped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="顾客点击我已寄出的时间"
    )
    refunded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="退款完成时间"
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="取消时间"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true"), comment="是否当前会话活动任务"
    )
    suspended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="挂起时间"
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0"), comment="乐观锁版本号"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
