"""M-05 售后任务对外数据结构：任务视图、商品引用与恢复结果。

本模块只定义 API 层可序列化的 Pydantic 模型，不访问数据库；字段口径
与 `docs/design/04.API接口设计.md` §9.5 / §9.6 保持一致，不对外暴露
`user_id`、`order_id`、`order_item_id` 与 `version`。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.conversation.schemas import MessageView


class ProductRef(BaseModel):
    """卡片的商品引用，对应 API 的 ProductRef。"""

    model_config = ConfigDict(frozen=True)

    order_no: str
    """所属订单业务编号，如 `1001`。"""
    item_no: str
    """商品行业务编号，如 `1001-1`。"""
    name: str
    """商品名称。"""
    spec: str | None = None
    """规格描述；无规格时为空。"""
    image_url: str | None = None
    """商品图片地址；无图片时为空。"""
    unit_price: str
    """商品单价，固定两位小数字符串。"""
    paid_amount: str
    """商品实付金额，固定两位小数字符串。"""
    after_sales_status: str
    """商品售后状态代码：none / in_service / refunded。"""
    after_sales_status_label: str
    """商品售后状态中文展示名。"""


class ReturnReasonRef(BaseModel):
    """退货原因代码与中文展示名。"""

    model_config = ConfigDict(frozen=True)

    code: str
    """退货原因代码，见 `app.core.types.ReturnReason`。"""
    label: str
    """退货原因中文展示名。"""


class TaskView(BaseModel):
    """售后任务对外视图；派生字段由 TaskService 组装。"""

    task_id: int
    """任务主键，对外暴露为 task_id。"""
    conversation_id: int
    """任务所属会话主键。"""
    task_type: str
    """任务类型代码：return 退货 / refund 直接退款。"""
    task_type_label: str
    """任务类型中文展示名：退货 / 直接退款。"""
    status: str
    """任务状态代码：confirm / pending_pickup / merchant / done / cancelled。"""
    status_label: str
    """任务状态中文展示名。"""
    order_no: str
    """所属订单业务编号。"""
    item_no: str | None = None
    """退货任务的目标商品行号；直接退款任务为空。"""
    item: ProductRef | None = None
    """退货任务的目标商品；直接退款任务为空。"""
    order_items: list[ProductRef] = Field(default_factory=list)
    """订单全部商品行，用于任务列表卡与进度卡展示整单。"""
    refund_amount: str
    """任务创建时快照的退款金额，固定两位小数字符串。"""
    return_reason: ReturnReasonRef | None = None
    """退货原因；直接退款任务为空。"""
    waybill_no: str | None = None
    """退货寄回运单号；未生成面单时为空。"""
    waybill_barcode: str | None = None
    """退货面单条码；未生成面单时为空。"""
    applied_at: datetime
    """任务申请（创建）时间。"""
    confirmed_at: datetime | None = None
    """任务确认时间；confirm / cancelled 状态为空。"""
    shipped_at: datetime | None = None
    """顾客点击「我已寄出」的时间；仅退货任务可能非空。"""
    refunded_at: datetime | None = None
    """退款完成时间；done 状态必填。"""
    cancelled_at: datetime | None = None
    """取消时间；cancelled 状态必填。"""
    is_active: bool
    """是否当前会话的活动任务；同一会话最多一个为 true。"""
    suspended_at: datetime | None = None
    """挂起时间；未完成且非活动任务必填，活动任务为空。"""
    updated_at: datetime
    """任务更新时间，用于 SSE task.updated 合并去重。"""
    allowed_actions: list[str] = Field(default_factory=list)
    """派生动作列表，前端按钮显隐以此为准；规则见 §9.6.1。"""


class ResumeResult(BaseModel):
    """恢复任务结果；`kind` 决定前端如何呈现本次恢复。"""

    kind: Literal["restored", "already_active", "task_list", "empty"]
    """恢复结果类型：单个恢复 / 已是活动任务 / 任务列表 / 无任务。"""
    task: TaskView | None = None
    """单个恢复或已是活动任务时的目标任务；任务列表与空结果为空。"""
    tasks: list[TaskView] = Field(default_factory=list)
    """任务列表卡对应的未完成任务；仅 kind=task_list 时非空。"""
    created_message: MessageView | None = None
    """本次新建的消息（恢复文本或任务列表卡）；无新消息时为空。"""
    focus_message_id: int | None = None
    """需要前端滚动/高亮的卡片消息 ID；仅恢复场景使用。"""
    waybill: dict[str, Any] | None = None
    """面单信息，预留给 Task 9；Task 8 恒为 None。"""
