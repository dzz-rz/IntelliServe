"""M-05 任务生命周期纯函数单元测试：TTL 边界、面单与进度时间线。

本模块不依赖数据库与网络，只验证状态机纯函数、运单号格式与手机号掩码。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from app.modules.aftersales.schemas import ProductRef
from app.modules.aftersales.state_machine import build_return_timeline, check_confirm_ttl
from app.modules.orders.waybill import generate_waybill, make_waybill_no, mask_phone

TTL_SECONDS = 86400
"""测试使用的确认任务 TTL：24 小时，与默认配置一致。"""

APPLIED_AT = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
"""任务申请时间基准，用于构造 TTL 边界。"""


def _product_ref() -> ProductRef:
    """构造面单测试所需的商品引用，字段取值与演示订单一致。"""
    return ProductRef(
        order_no="1001",
        item_no="1001-1",
        name="蓝色卫衣",
        spec="L / 蓝色",
        image_url="/mock/images/hoodie-blue.png",
        unit_price="199.00",
        paid_amount="199.00",
        after_sales_status="in_service",
        after_sales_status_label="售后中",
    )


def test_confirm_ttl_one_second_before_expiry_is_still_confirmable() -> None:
    """距 TTL 到期还有 1 秒时仍可确认。"""
    now = APPLIED_AT + timedelta(seconds=TTL_SECONDS - 1)

    assert check_confirm_ttl(APPLIED_AT, now, TTL_SECONDS) is False


def test_confirm_ttl_exact_boundary_is_still_confirmable() -> None:
    """恰好等于 TTL 时不算超时，严格大于才过期。"""
    now = APPLIED_AT + timedelta(seconds=TTL_SECONDS)

    assert check_confirm_ttl(APPLIED_AT, now, TTL_SECONDS) is False


def test_confirm_ttl_one_second_after_expiry_is_expired() -> None:
    """超过 TTL 1 秒即判定为超时。"""
    now = APPLIED_AT + timedelta(seconds=TTL_SECONDS + 1)

    assert check_confirm_ttl(APPLIED_AT, now, TTL_SECONDS) is True


def test_make_waybill_no_uses_sf_prefix_and_eleven_digits() -> None:
    """运单号固定为 SF 前缀加 11 位数字。"""
    number = make_waybill_no()

    assert re.fullmatch(r"SF\d{11}", number) is not None
    assert make_waybill_no(76012345678) == "SF76012345678"


def test_mask_phone_keeps_first_three_and_last_four_digits() -> None:
    """手机号掩码保留前 3 位与后 4 位，中间四位用星号代替。"""
    assert mask_phone("13800136688") == "138****6688"
    assert mask_phone("123") == "****"


def test_generate_waybill_builds_masked_view_and_matching_barcode() -> None:
    """面单包含配置化承运商、掩码电话，且条码与运单号一致。"""
    generated_at = datetime(2026, 12, 1, 6, 20, tzinfo=UTC)

    waybill = generate_waybill(
        task_id=7,
        carrier="顺丰速运",
        recipient_name="售后仓 · 王师傅",
        recipient_phone="13800136688",
        return_address="浙江省杭州市余杭区文一西路 969 号 3 号楼",
        order_no="1001",
        item=_product_ref(),
        generated_at=generated_at,
        waybill_no="SF76012345678",
    )

    assert waybill.task_id == 7
    assert waybill.carrier == "顺丰速运"
    assert waybill.waybill_no == "SF76012345678"
    assert waybill.waybill_barcode == waybill.waybill_no
    assert waybill.recipient_name == "售后仓 · 王师傅"
    assert waybill.recipient_phone_masked == "138****6688"
    assert waybill.return_address == "浙江省杭州市余杭区文一西路 969 号 3 号楼"
    assert waybill.order_no == "1001"
    assert waybill.item.item_no == "1001-1"
    assert waybill.generated_at == generated_at


def test_return_timeline_states_pending_pickup() -> None:
    """待寄回阶段：第一节点 current，其余 pending。"""
    timeline = build_return_timeline("pending_pickup")

    assert [step["code"] for step in timeline] == ["pending_pickup", "merchant", "done"]
    assert [step["state"] for step in timeline] == ["current", "pending", "pending"]


def test_return_timeline_states_merchant() -> None:
    """待商家收货阶段：第一节点 done，第二节点 current。"""
    timeline = build_return_timeline("merchant")

    assert [step["state"] for step in timeline] == ["done", "current", "pending"]


def test_return_timeline_states_done_all_finished() -> None:
    """已退款阶段：全部节点 done。"""
    timeline = build_return_timeline("done")

    assert [step["state"] for step in timeline] == ["done", "done", "done"]
    assert [step["label"] for step in timeline] == ["待寄回", "待商家收货", "已退款"]
