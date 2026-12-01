"""M-02 意图理解服务：订单号预抽取、模型调用、置信度阈值与降级。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Protocol

from app.core.types import PendingClarification
from app.infra.config import get_settings
from app.infra.llm import LLMError
from app.modules.intent.schemas import (
    Intent,
    IntentContextMessage,
    IntentModelError,
    IntentResult,
)

ORDER_ID_PATTERN = re.compile(r"(?<!\d)\d{4,20}(?!\d)")
"""订单号候选正则：4~20 位 ASCII 数字，且不能是更长数字串的一部分。"""

DEFAULT_CONFIDENCE_THRESHOLD = 0.5
"""默认置信度阈值；低于该值的结果降级为 unknown。"""


class IntentModelPort(Protocol):
    """意图模型端口：服务层只依赖该协议，生产与测试可注入不同实现。"""

    async def classify(
        self,
        text: str,
        clarification: PendingClarification | str | None = None,
        recent_context: Sequence[IntentContextMessage] | None = None,
    ) -> IntentResult:
        """把顾客文本、澄清状态与最近上下文分类为 IntentResult。"""
        ...


def extract_order_id_hint(text: str) -> str | None:
    """从顾客原文中提取第一个 4~20 位独立数字作为订单号候选。"""
    match = ORDER_ID_PATTERN.search(text)
    return match.group(0) if match else None


class IntentService:
    """意图理解服务：调用模型端口，并以确定性规则校正订单号与置信度。"""

    def __init__(
        self,
        model: IntentModelPort,
        *,
        confidence_threshold: float | None = None,
    ) -> None:
        """绑定模型端口；未显式传入阈值时读取配置项 intent_confidence_threshold。"""
        self._model = model
        if confidence_threshold is None:
            confidence_threshold = get_settings().intent_confidence_threshold
        self._confidence_threshold = confidence_threshold

    async def classify(
        self,
        text: str,
        clarification: PendingClarification | str | None = None,
        recent_context: Sequence[IntentContextMessage] | None = None,
    ) -> IntentResult:
        """分类顾客文本；模型失败或低置信度时返回 unknown，不猜测订单号与商品。

        任何模型层失败（输出非法、传输/HTTP 错误、超时）都只降级为 unknown，
        不向调用方抛出，避免打断正在办理的售后任务。
        """
        order_id_hint = extract_order_id_hint(text)
        try:
            result = await self._model.classify(text, clarification, recent_context)
        except (IntentModelError, LLMError, TimeoutError):
            return self._unknown(order_id_hint, confidence=0.0)

        # 模型给出的订单号一律不可信，始终以原文正则抽取结果覆盖。
        result = result.model_copy(update={"order_id_hint": order_id_hint})
        if result.confidence < self._confidence_threshold:
            return self._unknown(order_id_hint, confidence=result.confidence)
        return result

    @staticmethod
    def _unknown(order_id_hint: str | None, *, confidence: float) -> IntentResult:
        """构造不猜测的 unknown 结果；仅保留可确定的正则订单号与原始置信度。"""
        return IntentResult(
            intent=Intent.UNKNOWN,
            faq_topic=None,
            order_id_hint=order_id_hint,
            product_hint=None,
            category_hint=None,
            confidence=confidence,
        )
