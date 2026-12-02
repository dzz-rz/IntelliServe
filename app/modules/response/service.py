"""M-07 兜底与 FAQ 话术服务。

服务只做模板选择与上下文填充：按原因码生成兜底文本，按 FAQ 主题生成
政策答复。资格判断、金额计算与任务状态推进均不在此模块，避免话术层
承担业务规则。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.modules.intent.schemas import FaqTopic
from app.modules.policy.types import PolicyReasonCode
from app.modules.response import templates


@dataclass(frozen=True)
class FallbackContext:
    """兜底话术渲染上下文；字段缺失时使用对应的通用文案。

    属性：
    - order_no：订单业务编号，如 `1001`；用于已取消、待支付、超期话术。
    - item_name：商品名称，如「蓝色卫衣」；用于已退款、超期、同会话售后中话术。
    - days：签收至基准日的上海自然日数；仅超期话术使用。
    - conflict_in_current_conversation：冲突售后任务是否位于当前会话；
      True 时引导「回到上一个问题」，False 时使用跨会话固定话术。
    """

    order_no: str | None = None
    """订单业务编号；缺失时使用通用文案。"""
    item_name: str | None = None
    """商品名称；缺失时使用通用文案。"""
    days: int | None = None
    """签收自然日数；仅 `expired` 原因码使用。"""
    conflict_in_current_conversation: bool = False
    """冲突任务是否在当前会话；仅 `in_service` 原因码使用。"""


class FreightOrder(Protocol):
    """运费 FAQ 所需的订单只读属性；兼容 `OrderView` 与测试快照。"""

    @property
    def order_no(self) -> str:
        """订单业务编号，如 `1001`。"""
        ...

    @property
    def has_freight_insurance(self) -> bool:
        """订单是否投保运费险；决定寄回运费由谁承担。"""
        ...


class ResponseService:
    """M-07 兜底与 FAQ 应答服务；无状态、无 IO。"""

    def fallback(
        self,
        reason_code: str | PolicyReasonCode,
        context: FallbackContext | None = None,
    ) -> str:
        """按原因码生成兜底话术。

        参数：
        - reason_code：兜底原因码，取值见 `PolicyReasonCode`，另加 `not_found`
          与 `unknown`（与售后无关）。
        - context：话术渲染上下文；为空时使用通用文案。

        返回：
        - 可直接作为助手文本消息展示的中文话术。

        未识别的原因码按「与售后无关」处理，避免向顾客暴露内部代码。
        """
        ctx = context or FallbackContext()
        code = reason_code.value if isinstance(reason_code, PolicyReasonCode) else str(reason_code)

        if code == PolicyReasonCode.CANCELLED:
            return self._render(
                templates.CANCELLED_WITH_ORDER if ctx.order_no else templates.CANCELLED_GENERIC,
                ctx,
            )
        if code == PolicyReasonCode.UNPAID:
            return self._render(
                templates.UNPAID_WITH_ORDER if ctx.order_no else templates.UNPAID_GENERIC,
                ctx,
            )
        if code == PolicyReasonCode.IN_SERVICE:
            return self._in_service_copy(ctx)
        if code == PolicyReasonCode.REFUNDED:
            return self._render(
                templates.REFUNDED_WITH_ITEM if ctx.item_name else templates.REFUNDED_GENERIC,
                ctx,
            )
        if code == PolicyReasonCode.EXPIRED:
            return self._expired_copy(ctx)
        if code == PolicyReasonCode.UNSUPPORTED:
            return templates.UNSUPPORTED
        if code == "not_found":
            return templates.NOT_FOUND
        return templates.UNKNOWN

    def faq(self, topic: str | FaqTopic, order: FreightOrder | None = None) -> str:
        """按 FAQ 主题生成售后政策答复。

        参数：
        - topic：FAQ 主题代码，见 `FaqTopic`；未知主题会追问具体问题。
        - order：运费问题关联的订单；为空时回答通用运费规则。

        返回：
        - 可直接作为助手文本消息展示的中文答复。
        """
        topic_code = topic.value if isinstance(topic, FaqTopic) else str(topic)

        if topic_code == FaqTopic.FREIGHT:
            return self._freight_copy(order)
        if topic_code == FaqTopic.REFUND_ARRIVAL:
            return templates.REFUND_ARRIVAL
        if topic_code == FaqTopic.RETURN_ADDRESS:
            return templates.RETURN_ADDRESS
        return templates.FAQ_TOPIC_UNKNOWN

    def _in_service_copy(self, context: FallbackContext) -> str:
        """生成售后冲突话术；区分跨会话与同会话两种引导。

        参数：
        - context：包含冲突任务所在会话与商品名的渲染上下文。

        返回：
        - 跨会话时返回固定话术；同会话时返回含「回到上一个问题」的提示。
        """
        if not context.conflict_in_current_conversation:
            return templates.IN_SERVICE_OTHER_CONVERSATION
        template = (
            templates.IN_SERVICE_CURRENT_CONVERSATION
            if context.item_name
            else templates.IN_SERVICE_CURRENT_CONVERSATION_GENERIC
        )
        return self._render(template, context)

    def _expired_copy(self, context: FallbackContext) -> str:
        """生成超期话术；按订单号、商品名、签收天数是否齐全选择模板。

        参数：
        - context：包含订单号、商品名与签收天数的渲染上下文。

        返回：
        - 超期兜底话术。
        """
        if context.order_no and context.item_name and context.days is not None:
            return self._render(templates.EXPIRED_WITH_ORDER_AND_ITEM, context)
        if context.item_name and context.days is not None:
            return self._render(templates.EXPIRED_WITH_ITEM, context)
        return templates.EXPIRED_GENERIC

    def _freight_copy(self, order: FreightOrder | None) -> str:
        """生成运费话术；按订单运费险与订单号选择模板。

        参数：
        - order：关联订单；为空时回答通用规则。

        返回：
        - 运费由谁承担的答复。
        """
        if order is None:
            return templates.FREIGHT_GENERIC
        template = (
            templates.FREIGHT_INSURED_WITH_ORDER
            if order.has_freight_insurance
            else templates.FREIGHT_UNINSURED_WITH_ORDER
        )
        return template.format(order_no=order.order_no)

    @staticmethod
    def _render(template: str, context: FallbackContext) -> str:
        """用上下文填充模板中的订单号、商品名与签收天数。

        参数：
        - template：含 `{order_no}`、`{item_name}`、`{days}` 占位符的文案。
        - context：提供占位符取值的渲染上下文。

        返回：
        - 填充后的中文话术。
        """
        return template.format(
            order_no=context.order_no or "",
            item_name=context.item_name or "",
            days=context.days if context.days is not None else "",
        )
