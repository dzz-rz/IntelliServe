"""订单领域 ORM 模型：品类、订单、商品行与物流。"""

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
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db import Base


class ProductCategory(Base):
    """商品品类字典，对应五个标准品类。"""

    __tablename__ = "product_category"
    __table_args__ = (
        UniqueConstraint("code", name="uk_product_category_code"),
        UniqueConstraint("name", name="uk_product_category_name"),
        CheckConstraint(
            "code = lower(code) AND length(btrim(code)) > 0", name="ck_product_category_code"
        ),
        CheckConstraint("length(btrim(name)) > 0", name="ck_product_category_name"),
        {"comment": "商品品类字典，对应五个标准品类"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    code: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="品类代码：apparel/shoes/bags/digital/home"
    )
    name: Mapped[str] = mapped_column(String(20), nullable=False, comment="品类中文名")
    sort_no: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0"), comment="展示排序号"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProductCategorySynonym(Base):
    """品类同义词映射，用于自然语言品类归一化。"""

    __tablename__ = "product_category_synonym"
    __table_args__ = (
        UniqueConstraint("synonym", name="uk_product_category_synonym_synonym"),
        CheckConstraint(
            "length(btrim(synonym)) > 0", name="ck_product_category_synonym_synonym"
        ),
        Index("idx_product_category_synonym_category_id", "category_id"),
        {"comment": "品类同义词映射，用于自然语言品类归一化"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    category_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="所属品类，逻辑关联 product_category.id"
    )
    synonym: Mapped[str] = mapped_column(String(20), nullable=False, comment="同义词")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SalesOrder(Base):
    """订单主数据；演示数据由 mock-orders.json 种子化。"""

    __tablename__ = "sales_order"
    __table_args__ = (
        UniqueConstraint("order_no", name="uk_sales_order_order_no"),
        UniqueConstraint("id", "user_id", name="uk_sales_order_id_user"),
        CheckConstraint(
            "status IN ('pending_payment', 'unshipped', 'in_transit', "
            "'signed', 'completed', 'cancelled', 'refunded')",
            name="ck_sales_order_status",
        ),
        CheckConstraint("total_paid >= 0", name="ck_sales_order_total_paid"),
        CheckConstraint(
            "status NOT IN ('signed', 'completed') OR signed_at IS NOT NULL",
            name="ck_sales_order_signed_at",
        ),
        CheckConstraint(
            "status NOT IN ('signed', 'completed') OR shipped_at IS NOT NULL",
            name="ck_sales_order_shipped_at",
        ),
        Index("idx_sales_order_user_created", "user_id", "created_at"),
        {"comment": "订单主数据；演示数据由 mock-orders.json 种子化"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    order_no: Mapped[str] = mapped_column(
        String(32), nullable=False, comment="业务订单号，如 1001，唯一"
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="所属用户，逻辑关联 app_user.id"
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, comment="订单状态代码")
    has_freight_insurance: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false"), comment="是否有运费险"
    )
    total_paid: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default=text("0.00"), comment="订单实付金额"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), comment="下单时间"
    )
    paid_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="支付时间"
    )
    shipped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="发货时间"
    )
    signed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="签收时间"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SalesOrderItem(Base):
    """订单商品行；商品售后状态为全局状态，跨会话共享。"""

    __tablename__ = "sales_order_item"
    __table_args__ = (
        UniqueConstraint("item_no", name="uk_sales_order_item_item_no"),
        UniqueConstraint("id", "order_id", name="uk_sales_order_item_id_order"),
        CheckConstraint("length(btrim(name)) > 0", name="ck_sales_order_item_name"),
        CheckConstraint(
            "unit_price >= 0 AND paid_amount >= 0", name="ck_sales_order_item_prices"
        ),
        CheckConstraint(
            "after_sales_status IN ('none', 'in_service', 'refunded')",
            name="ck_sales_order_item_after_sales_status",
        ),
        CheckConstraint(
            "after_sales_status = 'refunded' OR refunded_at IS NULL",
            name="ck_sales_order_item_refunded_at",
        ),
        Index("idx_sales_order_item_order_id", "order_id"),
        Index("idx_sales_order_item_category_id", "category_id"),
        Index("idx_sales_order_item_name", "name"),
        {"comment": "订单商品行；商品售后状态跨会话共享"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    item_no: Mapped[str] = mapped_column(
        String(40), nullable=False, comment="业务商品行编号，如 1001-1，唯一"
    )
    order_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="所属订单，逻辑关联 sales_order.id"
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="商品名称")
    spec: Mapped[str | None] = mapped_column(String(100), nullable=True, comment="规格描述")
    category_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="商品品类，逻辑关联 product_category.id"
    )
    image_url: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="商品图片地址"
    )
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, comment="商品单价")
    paid_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, comment="商品实付金额"
    )
    after_sales_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'none'"),
        comment="商品售后状态：none/in_service/refunded",
    )
    refunded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="商品退款完成时间"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SalesOrderLogistics(Base):
    """订单物流信息；本期一单一条。"""

    __tablename__ = "sales_order_logistics"
    __table_args__ = (
        UniqueConstraint("order_id", name="uk_sales_order_logistics_order"),
        CheckConstraint(
            "length(btrim(tracking_no)) > 0", name="ck_sales_order_logistics_tracking_no"
        ),
        Index("idx_sales_order_logistics_tracking_no", "tracking_no"),
        {"comment": "订单物流信息；本期一单一条"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="所属订单，逻辑关联 sales_order.id，唯一"
    )
    carrier: Mapped[str] = mapped_column(String(50), nullable=False, comment="承运商")
    tracking_no: Mapped[str] = mapped_column(String(50), nullable=False, comment="运单号")
    latest_node: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="最新物流节点描述"
    )
    node_updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, comment="最新物流节点时间（业务时间）"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
