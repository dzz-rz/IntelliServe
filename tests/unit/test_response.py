"""M-07 兜底与 FAQ 应答的单元测试。"""

from __future__ import annotations

import pytest

from app.modules.response.service import FallbackContext, ResponseService


@pytest.fixture(scope="module")
def service() -> ResponseService:
    """返回无状态的话术服务实例。"""
    return ResponseService()


@pytest.mark.parametrize(
    "reason_code",
    ["cancelled", "unpaid", "in_service", "refunded", "expired", "unsupported", "not_found"],
)
def test_each_reason_code_has_non_empty_copy(service: ResponseService, reason_code: str) -> None:
    """七种兜底原因码都能生成非空话术。"""
    context = FallbackContext(order_no="1001", item_name="蓝色卫衣", days=3)
    text = service.fallback(reason_code, context)
    assert isinstance(text, str)
    assert text.strip()


def test_cancelled_mentions_order_number(service: ResponseService) -> None:
    """已取消订单话术包含具体订单号。"""
    text = service.fallback("cancelled", FallbackContext(order_no="1006"))
    assert "1006" in text
    assert "取消" in text


def test_unpaid_asks_customer_to_pay(service: ResponseService) -> None:
    """待支付订单话术提示完成支付后再申请售后。"""
    text = service.fallback("unpaid", FallbackContext(order_no="1007"))
    assert "1007" in text
    assert "支付" in text


def test_in_service_other_conversation_uses_fixed_sentence(service: ResponseService) -> None:
    """跨会话售后冲突使用固定引导话术，不暴露原会话标题。"""
    text = service.fallback(
        "in_service",
        FallbackContext(item_name="蓝色卫衣", conflict_in_current_conversation=False),
    )
    assert text == "这件商品正在其他会话办理售后，请回到原会话继续。"


def test_in_service_current_conversation_points_to_previous_question(
    service: ResponseService,
) -> None:
    """同会话售后冲突提示使用「回到上一个问题」继续。"""
    text = service.fallback(
        "in_service",
        FallbackContext(item_name="蓝色卫衣", conflict_in_current_conversation=True),
    )
    assert "回到上一个问题" in text


def test_refunded_copy_mentions_item_name(service: ResponseService) -> None:
    """已退款商品的兜底话术包含商品名。"""
    text = service.fallback("refunded", FallbackContext(order_no="1009", item_name="羽绒服"))
    assert "羽绒服" in text
    assert "退款" in text


def test_expired_copy_mentions_days(service: ResponseService) -> None:
    """超期话术包含签收天数与 7 天口径。"""
    text = service.fallback(
        "expired",
        FallbackContext(order_no="1003", item_name="牛仔裤", days=8),
    )
    assert "8" in text
    assert "7 天" in text


def test_not_found_copy_guides_with_examples(service: ResponseService) -> None:
    """找不到商品时给出可操作的示例说法。"""
    text = service.fallback("not_found")
    assert "没有找到" in text
    assert "订单" in text


@pytest.mark.parametrize("order_no", ["1001", "1002"])
def test_freight_with_insurance_is_borne_by_merchant(
    service: ResponseService, sample_orders: dict[str, object], order_no: str
) -> None:
    """有运费险的订单（1001 / 1002），寄回运费由商家承担。"""
    text = service.faq("freight", order=sample_orders[order_no])
    assert order_no in text
    assert "商家承担" in text
    assert "运费" in text


def test_freight_without_insurance_is_borne_by_customer(
    service: ResponseService, sample_orders: dict[str, object]
) -> None:
    """无运费险的订单，寄回运费由顾客承担。"""
    text = service.faq("freight", order=sample_orders["1003"])
    assert "1003" in text
    assert "您承担" in text
    assert "运费" in text


def test_freight_without_order_returns_general_rule(service: ResponseService) -> None:
    """未指明订单时回答通用运费规则。"""
    text = service.faq("freight")
    assert "商家承担" in text
    assert "顾客承担" in text


def test_refund_arrival_uses_conservative_copy(service: ResponseService) -> None:
    """退款到账话术采用保守口径，不承诺具体工作日。"""
    text = service.faq("refund_arrival")
    assert "原路退回" in text
    assert "1–3 个工作日" not in text
    assert "1-3 个工作日" not in text


def test_return_address_points_to_waybill(service: ResponseService) -> None:
    """寄回地址话术指向面单中的寄回地址与收件人。"""
    text = service.faq("return_address")
    assert "面单" in text
    assert "寄回地址" in text
    assert "收件人" in text


def test_unknown_faq_topic_asks_for_clarification(service: ResponseService) -> None:
    """无法识别 FAQ 主题时追问具体问题，不猜测答案。"""
    text = service.faq("unknown")  # type: ignore[arg-type]
    assert "运费" in text
    assert "到账" in text
    assert "寄回" in text
