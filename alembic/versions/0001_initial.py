"""0001 初始数据库结构。

按 docs/design/03.数据库设计.md §4 与 scripts/sql/schema.sql v0.5 创建 9 张业务表、
13 个 UNIQUE、39 个 CHECK、3 个部分唯一索引、巡检索引与 updated_at 触发器。

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-01
"""

from __future__ import annotations

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

_SCHEMA_SQL = r'''
-- =============================================================================
-- 售后对话页 · 数据库建表脚本
-- 目标数据库：PostgreSQL 16
-- 版本：v0.5（2026-12-01 评审定稿：移除全部物理外键；新增确认任务超时取消 cancelled 状态与 cancelled_at 字段）
--
-- 说明：
--   1. 本脚本仅包含 DDL（表、约束、索引、触发器、注释），不含演示数据。
--   2. 演示用户、订单、商品、物流、品类与同义词由 scripts/seed 写入。
--   3. 所有时间字段使用 TIMESTAMPTZ，按 UTC 存储；展示与 7 天规则按 Asia/Shanghai 计算。
--   4. 业务枚举使用稳定的英文代码，中文文案由应用层映射，映射见 docs/design/03.数据库设计.md。
--   5. 表名统一使用单数 snake_case；避免使用 PostgreSQL 保留字（user、order 等）。
--   6. 按项目约束不创建物理外键；关联完整性由应用层在同一事务内校验；业务上不提供删除操作，演示重置走受控物理清理。
-- =============================================================================

BEGIN;

SET search_path TO public;

-- -----------------------------------------------------------------------------
-- 0. 通用触发器函数：更新 updated_at
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION fn_set_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$;

COMMENT ON FUNCTION fn_set_updated_at() IS '通用触发器函数：在 UPDATE 时刷新 updated_at';

-- -----------------------------------------------------------------------------
-- 1. app_user 登录用户
-- -----------------------------------------------------------------------------
CREATE TABLE app_user (
    id            BIGINT       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_no       VARCHAR(20)  NOT NULL,
    username      VARCHAR(50)  NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    display_name  VARCHAR(50)  NOT NULL,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uk_app_user_user_no  UNIQUE (user_no),
    CONSTRAINT uk_app_user_username UNIQUE (username),
    CONSTRAINT ck_app_user_username CHECK (username = lower(username) AND length(btrim(username)) > 0),
    CONSTRAINT ck_app_user_display_name CHECK (length(btrim(display_name)) > 0),
    CONSTRAINT ck_app_user_password_hash CHECK (length(btrim(password_hash)) > 0)
);

COMMENT ON TABLE  app_user IS '登录用户；演示环境预置账号，不开放注册';
COMMENT ON COLUMN app_user.id IS '主键，自增';
COMMENT ON COLUMN app_user.user_no IS '业务用户编号，如 U10001；对外展示与种子关联';
COMMENT ON COLUMN app_user.username IS '登录名，统一小写存储，唯一';
COMMENT ON COLUMN app_user.password_hash IS '密码哈希（argon2id）；禁止存明文，禁止写入日志或接口响应';
COMMENT ON COLUMN app_user.display_name IS '用户显示名';
COMMENT ON COLUMN app_user.created_at IS '创建时间（UTC）';
COMMENT ON COLUMN app_user.updated_at IS '最后更新时间（UTC），由触发器维护';

-- -----------------------------------------------------------------------------
-- 2. product_category 商品品类
-- -----------------------------------------------------------------------------
CREATE TABLE product_category (
    id         BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code       VARCHAR(20) NOT NULL,
    name       VARCHAR(20) NOT NULL,
    sort_no    SMALLINT    NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uk_product_category_code UNIQUE (code),
    CONSTRAINT uk_product_category_name UNIQUE (name),
    CONSTRAINT ck_product_category_code CHECK (code = lower(code) AND length(btrim(code)) > 0),
    CONSTRAINT ck_product_category_name CHECK (length(btrim(name)) > 0)
);

COMMENT ON TABLE  product_category IS '商品品类字典，对应 Q8 的五个标准品类';
COMMENT ON COLUMN product_category.id IS '主键，自增';
COMMENT ON COLUMN product_category.code IS '品类代码：apparel/shoes/bags/digital/home';
COMMENT ON COLUMN product_category.name IS '品类中文名：服饰/鞋/箱包/数码/家居，唯一';
COMMENT ON COLUMN product_category.sort_no IS '展示排序号，越小越靠前';
COMMENT ON COLUMN product_category.created_at IS '创建时间（UTC）';
COMMENT ON COLUMN product_category.updated_at IS '最后更新时间（UTC），由触发器维护';

-- -----------------------------------------------------------------------------
-- 3. product_category_synonym 品类同义词
-- -----------------------------------------------------------------------------
CREATE TABLE product_category_synonym (
    id          BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    category_id BIGINT      NOT NULL,
    synonym     VARCHAR(20) NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uk_product_category_synonym_synonym UNIQUE (synonym),
    CONSTRAINT ck_product_category_synonym_synonym CHECK (length(btrim(synonym)) > 0)
);

CREATE INDEX idx_product_category_synonym_category_id
    ON product_category_synonym (category_id);

COMMENT ON TABLE  product_category_synonym IS '品类同义词映射，用于 Q8 的自然语言品类归一化';
COMMENT ON COLUMN product_category_synonym.id IS '主键，自增';
COMMENT ON COLUMN product_category_synonym.category_id IS '所属品类，逻辑关联 product_category.id';
COMMENT ON COLUMN product_category_synonym.synonym IS '同义词，如 衣服/服装/鞋子/背包，唯一';
COMMENT ON COLUMN product_category_synonym.created_at IS '创建时间（UTC）';
COMMENT ON COLUMN product_category_synonym.updated_at IS '最后更新时间（UTC），由触发器维护';

-- -----------------------------------------------------------------------------
-- 4. sales_order 订单
-- -----------------------------------------------------------------------------
CREATE TABLE sales_order (
    id                    BIGINT        GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_no              VARCHAR(32)   NOT NULL,
    user_id               BIGINT        NOT NULL,
    status                VARCHAR(20)   NOT NULL,
    has_freight_insurance BOOLEAN       NOT NULL DEFAULT FALSE,
    total_paid            NUMERIC(12,2) NOT NULL DEFAULT 0.00,
    created_at            TIMESTAMPTZ   NOT NULL DEFAULT now(),
    paid_at               TIMESTAMPTZ   NULL,
    shipped_at            TIMESTAMPTZ   NULL,
    signed_at             TIMESTAMPTZ   NULL,
    updated_at            TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT uk_sales_order_order_no UNIQUE (order_no),
    CONSTRAINT uk_sales_order_id_user  UNIQUE (id, user_id),
    CONSTRAINT ck_sales_order_status CHECK (
        status IN ('pending_payment', 'unshipped', 'in_transit', 'signed', 'completed', 'cancelled', 'refunded')
    ),
    CONSTRAINT ck_sales_order_total_paid CHECK (total_paid >= 0),
    CONSTRAINT ck_sales_order_signed_at CHECK (
        status NOT IN ('signed', 'completed') OR signed_at IS NOT NULL
    ),
    CONSTRAINT ck_sales_order_shipped_at CHECK (
        status NOT IN ('signed', 'completed') OR shipped_at IS NOT NULL
    )
);

CREATE INDEX idx_sales_order_user_created
    ON sales_order (user_id, created_at DESC);

COMMENT ON TABLE  sales_order IS '订单主数据；演示数据由 mock-orders.json 种子化';
COMMENT ON COLUMN sales_order.id IS '主键，自增';
COMMENT ON COLUMN sales_order.order_no IS '业务订单号，如 1001，唯一';
COMMENT ON COLUMN sales_order.user_id IS '所属用户，逻辑关联 app_user.id；所有订单查询必须带 user_id';
COMMENT ON COLUMN sales_order.status IS '订单状态：pending_payment 待支付；unshipped 未发货；in_transit 在途；signed 已签收；completed 已完成；cancelled 已取消；refunded 已退款（Q6 新增）';
COMMENT ON COLUMN sales_order.has_freight_insurance IS '是否有运费险；用于 Q5 寄回运费 FAQ 口径';
COMMENT ON COLUMN sales_order.total_paid IS '订单实付金额；直接退款按此金额整单退（Q1），不含运费';
COMMENT ON COLUMN sales_order.created_at IS '下单时间（UTC）';
COMMENT ON COLUMN sales_order.paid_at IS '支付时间（UTC）；待支付订单为空';
COMMENT ON COLUMN sales_order.shipped_at IS '发货时间（UTC）；未发货/待支付/已取消订单为空';
COMMENT ON COLUMN sales_order.signed_at IS '签收时间（UTC）；7 天退货资格按此时间的 Asia/Shanghai 自然日计算';
COMMENT ON COLUMN sales_order.updated_at IS '最后更新时间（UTC），由触发器维护';

-- -----------------------------------------------------------------------------
-- 5. sales_order_item 订单商品行
-- -----------------------------------------------------------------------------
CREATE TABLE sales_order_item (
    id                 BIGINT        GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    item_no            VARCHAR(40)   NOT NULL,
    order_id           BIGINT        NOT NULL,
    name               VARCHAR(100)  NOT NULL,
    spec               VARCHAR(100)  NULL,
    category_id        BIGINT        NOT NULL,
    image_url          VARCHAR(255)  NULL,
    unit_price         NUMERIC(12,2) NOT NULL,
    paid_amount        NUMERIC(12,2) NOT NULL,
    after_sales_status VARCHAR(20)   NOT NULL DEFAULT 'none',
    refunded_at        TIMESTAMPTZ   NULL,
    created_at         TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT uk_sales_order_item_item_no UNIQUE (item_no),
    CONSTRAINT uk_sales_order_item_id_order UNIQUE (id, order_id),
    CONSTRAINT ck_sales_order_item_name CHECK (length(btrim(name)) > 0),
    CONSTRAINT ck_sales_order_item_prices CHECK (unit_price >= 0 AND paid_amount >= 0),
    CONSTRAINT ck_sales_order_item_after_sales_status CHECK (
        after_sales_status IN ('none', 'in_service', 'refunded')
    ),
    CONSTRAINT ck_sales_order_item_refunded_at CHECK (
        after_sales_status = 'refunded' OR refunded_at IS NULL
    )
);

CREATE INDEX idx_sales_order_item_order_id
    ON sales_order_item (order_id);

CREATE INDEX idx_sales_order_item_category_id
    ON sales_order_item (category_id);

CREATE INDEX idx_sales_order_item_name
    ON sales_order_item (name);

COMMENT ON TABLE  sales_order_item IS '订单商品行；商品售后状态为全局状态，跨会话共享（Q2、Q12）';
COMMENT ON COLUMN sales_order_item.id IS '主键，自增';
COMMENT ON COLUMN sales_order_item.item_no IS '业务商品行编号，如 1001-1，唯一';
COMMENT ON COLUMN sales_order_item.order_id IS '所属订单，逻辑关联 sales_order.id';
COMMENT ON COLUMN sales_order_item.name IS '商品名称';
COMMENT ON COLUMN sales_order_item.spec IS '规格描述，可为空';
COMMENT ON COLUMN sales_order_item.category_id IS '商品品类，逻辑关联 product_category.id；用于 Q8 品类候选筛选';
COMMENT ON COLUMN sales_order_item.image_url IS '商品图片地址；演示环境为模拟路径';
COMMENT ON COLUMN sales_order_item.unit_price IS '商品单价';
COMMENT ON COLUMN sales_order_item.paid_amount IS '商品实付金额；退货按此金额退款（Q1）';
COMMENT ON COLUMN sales_order_item.after_sales_status IS '商品售后状态：none 无；in_service 售后中；refunded 已退款';
COMMENT ON COLUMN sales_order_item.refunded_at IS '商品退款完成时间（UTC）；仅售后状态为 refunded 时允许有值';
COMMENT ON COLUMN sales_order_item.created_at IS '创建时间（UTC）';
COMMENT ON COLUMN sales_order_item.updated_at IS '最后更新时间（UTC），由触发器维护';

-- -----------------------------------------------------------------------------
-- 6. sales_order_logistics 订单物流
-- -----------------------------------------------------------------------------
CREATE TABLE sales_order_logistics (
    id              BIGINT       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id        BIGINT       NOT NULL,
    carrier         VARCHAR(50)  NOT NULL,
    tracking_no     VARCHAR(50)  NOT NULL,
    latest_node     VARCHAR(255) NOT NULL,
    node_updated_at TIMESTAMPTZ  NOT NULL,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uk_sales_order_logistics_order UNIQUE (order_id),
    CONSTRAINT ck_sales_order_logistics_tracking_no CHECK (length(btrim(tracking_no)) > 0)
);

CREATE INDEX idx_sales_order_logistics_tracking_no
    ON sales_order_logistics (tracking_no);

COMMENT ON TABLE  sales_order_logistics IS '订单物流信息；本期一单一条，未发货/待支付/已取消订单可无记录';
COMMENT ON COLUMN sales_order_logistics.id IS '主键，自增';
COMMENT ON COLUMN sales_order_logistics.order_id IS '所属订单，逻辑关联 sales_order.id，唯一';
COMMENT ON COLUMN sales_order_logistics.carrier IS '承运商，如顺丰速运、京东物流';
COMMENT ON COLUMN sales_order_logistics.tracking_no IS '运单号';
COMMENT ON COLUMN sales_order_logistics.latest_node IS '最新物流节点描述';
COMMENT ON COLUMN sales_order_logistics.node_updated_at IS '最新物流节点时间（UTC），业务时间，不由触发器覆盖';
COMMENT ON COLUMN sales_order_logistics.created_at IS '创建时间（UTC）';
COMMENT ON COLUMN sales_order_logistics.updated_at IS '最后更新时间（UTC），由触发器维护';

-- -----------------------------------------------------------------------------
-- 7. conversation 会话
-- -----------------------------------------------------------------------------
CREATE TABLE conversation (
    id                    BIGINT       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id               BIGINT       NOT NULL,
    title                 VARCHAR(100) NOT NULL DEFAULT '新会话',
    last_message_at       TIMESTAMPTZ  NOT NULL DEFAULT now(),
    pending_clarification VARCHAR(20)  NULL,
    created_at            TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at            TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uk_conversation_id_user UNIQUE (id, user_id),
    CONSTRAINT ck_conversation_title CHECK (length(btrim(title)) > 0),
    CONSTRAINT ck_conversation_pending_clarification CHECK (
        pending_clarification IS NULL OR pending_clarification = 'category'
    )
);

CREATE INDEX idx_conversation_user_last_message
    ON conversation (user_id, last_message_at DESC);

COMMENT ON TABLE  conversation IS '对话会话；左侧会话列表按最近消息时间倒序（Q11）';
COMMENT ON COLUMN conversation.id IS '主键，自增；API 中以 conversation_id 暴露';
COMMENT ON COLUMN conversation.user_id IS '所属用户，逻辑关联 app_user.id；会话列表按此过滤';
COMMENT ON COLUMN conversation.title IS '会话标题；默认“新会话”，首条用户消息后由应用截取更新';
COMMENT ON COLUMN conversation.last_message_at IS '最后一条消息时间（UTC）；用于会话列表排序';
COMMENT ON COLUMN conversation.pending_clarification IS '待澄清状态：NULL 无；category 等待顾客回答商品品类（Q8）';
COMMENT ON COLUMN conversation.created_at IS '创建时间（UTC）';
COMMENT ON COLUMN conversation.updated_at IS '最后更新时间（UTC），由触发器维护';

-- -----------------------------------------------------------------------------
-- 8. after_sales_task 售后任务
-- -----------------------------------------------------------------------------
CREATE TABLE after_sales_task (
    id              BIGINT        GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id         BIGINT        NOT NULL,
    conversation_id BIGINT        NOT NULL,
    order_id        BIGINT        NOT NULL,
    order_item_id   BIGINT        NULL,
    task_type       VARCHAR(20)   NOT NULL,
    status          VARCHAR(20)   NOT NULL,
    return_reason   VARCHAR(30)   NULL,
    refund_amount   NUMERIC(12,2) NOT NULL,
    waybill_no      VARCHAR(50)   NULL,
    waybill_barcode VARCHAR(100)  NULL,
    applied_at      TIMESTAMPTZ   NOT NULL DEFAULT now(),
    confirmed_at    TIMESTAMPTZ   NULL,
    shipped_at      TIMESTAMPTZ   NULL,
    refunded_at     TIMESTAMPTZ   NULL,
    cancelled_at    TIMESTAMPTZ   NULL,
    is_active       BOOLEAN       NOT NULL DEFAULT TRUE,
    suspended_at    TIMESTAMPTZ   NULL,
    version         INTEGER       NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT uk_after_sales_task_id_conversation UNIQUE (id, conversation_id),
    CONSTRAINT ck_after_sales_task_type CHECK (task_type IN ('return', 'refund')),
    CONSTRAINT ck_after_sales_task_status CHECK (
        status IN ('confirm', 'pending_pickup', 'merchant', 'done', 'cancelled')
    ),
    CONSTRAINT ck_after_sales_task_return_reason CHECK (
        return_reason IS NULL
        OR return_reason IN ('no_reason', 'quality_issue', 'size_mismatch', 'wrong_item', 'other')
    ),
    CONSTRAINT ck_after_sales_task_target CHECK (
        (task_type = 'return' AND order_item_id IS NOT NULL)
        OR (task_type = 'refund' AND order_item_id IS NULL)
    ),
    CONSTRAINT ck_after_sales_task_refund_status CHECK (
        task_type <> 'refund' OR status IN ('confirm', 'done', 'cancelled')
    ),
    CONSTRAINT ck_after_sales_task_amount CHECK (refund_amount > 0),
    CONSTRAINT ck_after_sales_task_version CHECK (version >= 0),
    CONSTRAINT ck_after_sales_task_active CHECK (
        (NOT is_active OR suspended_at IS NULL)
        AND (is_active OR status IN ('done', 'cancelled') OR suspended_at IS NOT NULL)
        AND (status <> 'cancelled' OR suspended_at IS NULL)
    ),
    CONSTRAINT ck_after_sales_task_active_done CHECK (
        status NOT IN ('done', 'cancelled') OR is_active = FALSE
    ),
    CONSTRAINT ck_after_sales_task_done CHECK (
        (status = 'done') = (refunded_at IS NOT NULL)
    ),
    CONSTRAINT ck_after_sales_task_cancelled CHECK (
        (status = 'cancelled') = (cancelled_at IS NOT NULL)
    ),
    CONSTRAINT ck_after_sales_task_confirmed CHECK (
        (status IN ('confirm', 'cancelled') AND confirmed_at IS NULL)
        OR (status IN ('pending_pickup', 'merchant', 'done') AND confirmed_at IS NOT NULL)
    ),
    CONSTRAINT ck_after_sales_task_reason_required CHECK (
        task_type <> 'return' OR status IN ('confirm', 'cancelled') OR return_reason IS NOT NULL
    ),
    CONSTRAINT ck_after_sales_task_reason_refund CHECK (
        task_type <> 'refund' OR return_reason IS NULL
    ),
    CONSTRAINT ck_after_sales_task_waybill CHECK (
        (task_type = 'return' AND status IN ('confirm', 'cancelled')
            AND waybill_no IS NULL AND waybill_barcode IS NULL)
        OR (task_type = 'return' AND status IN ('pending_pickup', 'merchant', 'done')
            AND waybill_no IS NOT NULL AND waybill_barcode IS NOT NULL)
        OR (task_type = 'refund' AND waybill_no IS NULL AND waybill_barcode IS NULL)
    ),
    CONSTRAINT ck_after_sales_task_shipped CHECK (
        (task_type = 'return' AND status IN ('merchant', 'done') AND shipped_at IS NOT NULL)
        OR (task_type = 'return' AND status IN ('confirm', 'pending_pickup', 'cancelled') AND shipped_at IS NULL)
        OR (task_type = 'refund' AND shipped_at IS NULL)
    )
);

-- 同一商品仅允许一个未完成的退货任务（Q2）；已取消视为结束，不再占用商品
CREATE UNIQUE INDEX uk_after_sales_task_active_item
    ON after_sales_task (order_item_id)
    WHERE task_type = 'return' AND status NOT IN ('done', 'cancelled');

-- 同一订单仅允许一个未完成的直接退款任务（Q1）；已取消视为结束
CREATE UNIQUE INDEX uk_after_sales_task_active_refund_order
    ON after_sales_task (order_id)
    WHERE task_type = 'refund' AND status NOT IN ('done', 'cancelled');

-- 同一会话最多只有一个活动任务；其他未完成任务必须处于挂起状态（Q12）
CREATE UNIQUE INDEX uk_after_sales_task_active_conversation
    ON after_sales_task (conversation_id)
    WHERE is_active = TRUE AND status NOT IN ('done', 'cancelled');

-- 当前会话未完成任务列表（“回到上一个问题”）；已取消不列为未完成
CREATE INDEX idx_after_sales_task_unfinished_conversation
    ON after_sales_task (conversation_id, created_at)
    WHERE status NOT IN ('done', 'cancelled');

-- 订单维度的售后历史
CREATE INDEX idx_after_sales_task_order_id
    ON after_sales_task (order_id);

-- 商品维度的售后历史
CREATE INDEX idx_after_sales_task_order_item_id
    ON after_sales_task (order_item_id);

-- ARQ cron 巡检：扫描待商家收货且超时的任务
CREATE INDEX idx_after_sales_task_merchant_updated
    ON after_sales_task (updated_at)
    WHERE status = 'merchant';

-- ARQ cron 巡检：扫描待确认且超过 TTL 的任务，自动取消并释放商品
CREATE INDEX idx_after_sales_task_confirm_applied
    ON after_sales_task (applied_at)
    WHERE status = 'confirm';

COMMENT ON TABLE  after_sales_task IS '售后任务；退货按商品、直接退款按订单；任务归属用户与会话；确认任务超时自动取消（Q1、Q2、Q12、Q13、P2）';
COMMENT ON COLUMN after_sales_task.id IS '主键，自增；API 中以 task_id 暴露';
COMMENT ON COLUMN after_sales_task.user_id IS '所属用户，逻辑关联 app_user.id；所有任务查询必须带 user_id';
COMMENT ON COLUMN after_sales_task.conversation_id IS '归属会话，逻辑关联 conversation.id；任务列表与恢复只查当前会话（Q12）';
COMMENT ON COLUMN after_sales_task.order_id IS '关联订单，逻辑关联 sales_order.id';
COMMENT ON COLUMN after_sales_task.order_item_id IS '关联商品行，逻辑关联 sales_order_item.id；退货任务必填，直接退款任务为空';
COMMENT ON COLUMN after_sales_task.task_type IS '任务类型：return 退货（商品级）；refund 直接退款（订单级）';
COMMENT ON COLUMN after_sales_task.status IS '任务状态：confirm 待确认；pending_pickup 待寄回；merchant 待商家收货；done 已退款；cancelled 已取消（确认超时）';
COMMENT ON COLUMN after_sales_task.return_reason IS '退货原因代码：no_reason/quality_issue/size_mismatch/wrong_item/other；退款任务为空';
COMMENT ON COLUMN after_sales_task.refund_amount IS '退款金额：退货取商品实付，直接退款取订单实付（Q1、Q5），不含运费';
COMMENT ON COLUMN after_sales_task.waybill_no IS '退货寄回运单号；退货确认后生成，退款任务为空';
COMMENT ON COLUMN after_sales_task.waybill_barcode IS '面单条码；退货确认后生成，退款任务为空';
COMMENT ON COLUMN after_sales_task.applied_at IS '申请时间（UTC），任务创建时间';
COMMENT ON COLUMN after_sales_task.confirmed_at IS '确认时间（UTC）；退货确认/直接退款确认时写入';
COMMENT ON COLUMN after_sales_task.shipped_at IS '顾客点击“我已寄出”的时间（UTC）；仅退货任务';
COMMENT ON COLUMN after_sales_task.refunded_at IS '退款完成时间（UTC）；状态为 done 时有值';
COMMENT ON COLUMN after_sales_task.cancelled_at IS '取消时间（UTC）；状态为 cancelled 时有值，确认任务超时取消时写入';
COMMENT ON COLUMN after_sales_task.is_active IS '是否当前会话的活动任务；同一会话最多一个未完成活动任务';
COMMENT ON COLUMN after_sales_task.suspended_at IS '挂起时间（UTC）；未完成任务不活动时必须挂起';
COMMENT ON COLUMN after_sales_task.version IS '乐观锁版本号；状态流转时递增，防并发覆盖';
COMMENT ON COLUMN after_sales_task.created_at IS '创建时间（UTC）';
COMMENT ON COLUMN after_sales_task.updated_at IS '最后更新时间（UTC），由触发器维护';

-- -----------------------------------------------------------------------------
-- 9. conversation_message 会话消息
-- -----------------------------------------------------------------------------
CREATE TABLE conversation_message (
    id              BIGINT       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id BIGINT       NOT NULL,
    seq_no          BIGINT       NOT NULL,
    sender_type     VARCHAR(20)  NOT NULL,
    message_type    VARCHAR(20)  NOT NULL,
    card_type       VARCHAR(30)  NULL,
    content_text    TEXT         NULL,
    content_json    JSONB        NULL,
    task_id         BIGINT       NULL,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uk_conversation_message_conversation_seq UNIQUE (conversation_id, seq_no),
    CONSTRAINT ck_conversation_message_seq CHECK (seq_no > 0),
    CONSTRAINT ck_conversation_message_sender CHECK (sender_type IN ('user', 'assistant')),
    CONSTRAINT ck_conversation_message_type CHECK (message_type IN ('text', 'card')),
    CONSTRAINT ck_conversation_message_card_type CHECK (
        card_type IS NULL
        OR card_type IN ('confirm_return', 'confirm_refund', 'order', 'candidate', 'task_list', 'progress')
    ),
    CONSTRAINT ck_conversation_message_shape CHECK (
        (message_type = 'text'
            AND content_text IS NOT NULL
            AND length(btrim(content_text)) > 0
            AND card_type IS NULL
            AND content_json IS NULL
            AND task_id IS NULL)
        OR (message_type = 'card'
            AND sender_type = 'assistant'
            AND content_text IS NULL
            AND card_type IS NOT NULL
            AND content_json IS NOT NULL
            AND jsonb_typeof(content_json) = 'object')
    ),
    CONSTRAINT ck_conversation_message_task_ref CHECK (
        card_type IS NULL
        OR card_type NOT IN ('confirm_return', 'confirm_refund', 'progress')
        OR task_id IS NOT NULL
    )
);

CREATE INDEX idx_conversation_message_task_id
    ON conversation_message (task_id);

COMMENT ON TABLE  conversation_message IS '会话消息；文本与卡片事件持久化，进度卡按消息原位更新，不新增消息';
COMMENT ON COLUMN conversation_message.id IS '主键，自增；API 中以 message_id 暴露';
COMMENT ON COLUMN conversation_message.conversation_id IS '所属会话，逻辑关联 conversation.id';
COMMENT ON COLUMN conversation_message.seq_no IS '会话内递增序号，用于消息顺序与分页；同一会话唯一；SSE eventId 由服务端另行分配且不持久化';
COMMENT ON COLUMN conversation_message.sender_type IS '发送方：user 顾客；assistant 助手';
COMMENT ON COLUMN conversation_message.message_type IS '消息类型：text 文本；card 卡片';
COMMENT ON COLUMN conversation_message.card_type IS '卡片类型：confirm_return 确认退货；confirm_refund 确认退款；order 订单卡；candidate 候选卡；task_list 任务列表；progress 进度卡';
COMMENT ON COLUMN conversation_message.content_text IS '文本消息内容；卡片消息为空';
COMMENT ON COLUMN conversation_message.content_json IS '卡片消息快照（JSON 对象）；进度卡更新时原位重写；业务事实以 after_sales_task 为准';
COMMENT ON COLUMN conversation_message.task_id IS '关联售后任务；确认退货/确认退款/进度卡必填，其他卡片可为空';
COMMENT ON COLUMN conversation_message.created_at IS '创建时间（UTC）';
COMMENT ON COLUMN conversation_message.updated_at IS '最后更新时间（UTC）；进度卡原位更新时刷新';

-- -----------------------------------------------------------------------------
-- 10. updated_at 触发器
-- -----------------------------------------------------------------------------
CREATE TRIGGER trg_app_user_updated_at
    BEFORE UPDATE ON app_user
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

CREATE TRIGGER trg_product_category_updated_at
    BEFORE UPDATE ON product_category
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

CREATE TRIGGER trg_product_category_synonym_updated_at
    BEFORE UPDATE ON product_category_synonym
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

CREATE TRIGGER trg_sales_order_updated_at
    BEFORE UPDATE ON sales_order
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

CREATE TRIGGER trg_sales_order_item_updated_at
    BEFORE UPDATE ON sales_order_item
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

CREATE TRIGGER trg_sales_order_logistics_updated_at
    BEFORE UPDATE ON sales_order_logistics
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

CREATE TRIGGER trg_conversation_updated_at
    BEFORE UPDATE ON conversation
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

CREATE TRIGGER trg_after_sales_task_updated_at
    BEFORE UPDATE ON after_sales_task
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

CREATE TRIGGER trg_conversation_message_updated_at
    BEFORE UPDATE ON conversation_message
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

COMMIT;
'''


def _is_transaction_control(statement: str) -> bool:
    """判断语句是否仅为 BEGIN / COMMIT，避免干扰 Alembic 事务。"""
    lines = [line.split("--", 1)[0] for line in statement.splitlines()]
    body = " ".join(line.strip() for line in lines if line.strip())
    return body.rstrip(";").strip().upper() in {"BEGIN", "COMMIT"}


def _split_statements(sql: str) -> list[str]:
    """按分号拆分 SQL，跳过注释、字符串与 $$ 函数体中的分号。"""
    statements: list[str] = []
    buffer: list[str] = []
    index = 0
    length = len(sql)
    in_single = False
    in_double = False
    in_line_comment = False
    in_block_comment = False
    in_dollar_quote = False
    while index < length:
        char = sql[index]
        pair = sql[index : index + 2]
        if in_line_comment:
            buffer.append(char)
            if char == "\n":
                in_line_comment = False
            index += 1
            continue
        if in_block_comment:
            buffer.append(char)
            if pair == "*/":
                buffer.append("/")
                index += 2
                in_block_comment = False
                continue
            index += 1
            continue
        if in_dollar_quote:
            if pair == "$$":
                buffer.append("$$")
                index += 2
                in_dollar_quote = False
                continue
            buffer.append(char)
            index += 1
            continue
        if pair == "--":
            in_line_comment = True
            buffer.append("--")
            index += 2
            continue
        if pair == "/*":
            in_block_comment = True
            buffer.append("/*")
            index += 2
            continue
        if pair == "$$":
            in_dollar_quote = True
            buffer.append("$$")
            index += 2
            continue
        if char == "'":
            in_single = not in_single
            buffer.append(char)
            index += 1
            continue
        if char == '"':
            in_double = not in_double
            buffer.append(char)
            index += 1
            continue
        if char == ";" and not in_single and not in_double:
            buffer.append(char)
            statements.append("".join(buffer).strip())
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    return [statement for statement in statements if statement.strip(" ;\n\t")]


def upgrade() -> None:
    """创建全部表、约束、索引、触发器与注释。"""
    for statement in _split_statements(_SCHEMA_SQL):
        if _is_transaction_control(statement):
            continue
        op.execute(statement)


def downgrade() -> None:
    """删除全部业务表与触发器函数。"""
    for table in (
        "conversation_message",
        "after_sales_task",
        "conversation",
        "sales_order_logistics",
        "sales_order_item",
        "sales_order",
        "product_category_synonym",
        "product_category",
        "app_user",
    ):
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS fn_set_updated_at()")
