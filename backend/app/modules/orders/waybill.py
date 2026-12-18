"""模拟退货面单：运单号、条码、收件人、掩码电话与寄回地址。

面单为演示能力：承运商、收件人、电话与地址来自应用配置，不落库；
只有运单号与条码写入 `after_sales_task`。字段口径见 04 §9.7。
"""

from __future__ import annotations

import secrets
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.modules.aftersales.schemas import ProductRef

WAYBILL_PREFIX = "SF"
"""运单号前缀：模拟顺丰速运的面单号。"""

WAYBILL_DIGIT_COUNT = 11
"""运单号数字部分位数；运单号形如 `SF76012345678`。"""

MASK_MIN_LENGTH = 7
"""手机号掩码所需的最短位数；不足时整体掩码以保护隐私。"""


class WaybillView(BaseModel):
    """退货面单对外视图，对应 API 的 Waybill（04 §9.7）。"""

    model_config = ConfigDict(frozen=True)

    task_id: int
    """关联售后任务主键。"""
    carrier: str
    """承运商名称；来自应用配置。"""
    waybill_no: str
    """运单号；退货确认时生成并落库。"""
    waybill_barcode: str
    """面单条码；与运单号一致，供前端渲染条形码。"""
    recipient_name: str
    """收件人名称；来自应用配置。"""
    recipient_phone_masked: str
    """收件人掩码手机号；不返回完整号码。"""
    return_address: str
    """寄回地址；来自应用配置。"""
    order_no: str
    """关联订单业务编号。"""
    item: ProductRef
    """退货目标商品引用。"""
    generated_at: datetime
    """面单生成时间；等于任务确认时间 confirmed_at。"""


def mask_phone(phone: str) -> str:
    """把手机号掩码为保留前 3 位与后 4 位的形式。

    参数:
        phone: 完整手机号；位数不足 7 位时整体掩码。
    """
    value = phone.strip()
    if len(value) < MASK_MIN_LENGTH:
        return "****"
    return f"{value[:3]}****{value[-4:]}"


def make_waybill_no(number: int | None = None) -> str:
    """生成 `SF` 前缀加 11 位数字的运单号。

    参数:
        number: 可选的数字部分；为空时随机生成，用于测试固定号段。
    """
    value = secrets.randbelow(10**WAYBILL_DIGIT_COUNT) if number is None else number
    return f"{WAYBILL_PREFIX}{value:0{WAYBILL_DIGIT_COUNT}d}"


def generate_waybill(
    *,
    task_id: int,
    carrier: str,
    recipient_name: str,
    recipient_phone: str,
    return_address: str,
    order_no: str,
    item: ProductRef,
    generated_at: datetime,
    waybill_no: str | None = None,
) -> WaybillView:
    """组装模拟退货面单；条码与运单号一致，电话按掩码返回。

    参数:
        task_id: 关联售后任务主键。
        carrier: 承运商名称，来自应用配置 `WAYBILL_CARRIER`。
        recipient_name: 收件人名称，来自应用配置 `WAYBILL_RECIPIENT_NAME`。
        recipient_phone: 收件人完整手机号，来自应用配置；输出前掩码。
        return_address: 寄回地址，来自应用配置 `WAYBILL_RETURN_ADDRESS`。
        order_no: 关联订单业务编号。
        item: 退货目标商品引用。
        generated_at: 面单生成时间，通常为任务确认时间 `confirmed_at`。
        waybill_no: 可选的已生成运单号；为空时调用 `make_waybill_no` 随机生成。
    """
    number = waybill_no or make_waybill_no()
    return WaybillView(
        task_id=task_id,
        carrier=carrier,
        waybill_no=number,
        waybill_barcode=number,
        recipient_name=recipient_name,
        recipient_phone_masked=mask_phone(recipient_phone),
        return_address=return_address,
        order_no=order_no,
        item=item,
        generated_at=generated_at,
    )
