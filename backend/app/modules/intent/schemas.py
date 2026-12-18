"""M-02 意图理解模块的数据结构：意图枚举、模型端口消息与意图结果。"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Intent(StrEnum):
    """意图分类代码；M-02 只输出这五类，售后路由由后续模块决定。"""

    AFTER_SALES = "after_sales"
    QUERY_ORDER = "query_order"
    RESUME = "resume"
    FAQ = "faq"
    UNKNOWN = "unknown"


class FaqTopic(StrEnum):
    """常见问题主题代码；仅在 intent 为 faq 时有值。"""

    FREIGHT = "freight"
    REFUND_ARRIVAL = "refund_arrival"
    RETURN_ADDRESS = "return_address"


class IntentModelError(RuntimeError):
    """模型输出非法时抛出的专用异常。

    覆盖 JSON 解析失败、字段类型不合法以及语义组合非法（如 faq 缺少主题）等情况；
    服务层捕获后统一降级为 unknown，不向用户暴露模型原始输出。
    """


class IntentContextMessage(BaseModel):
    """传给意图模型的最近一轮对话上下文消息。"""

    model_config = ConfigDict(frozen=True)

    role: Literal["user", "assistant"]
    """消息发送方，仅允许 user / assistant；卡片内容不进入上下文。"""
    text: str
    """消息文本，用于消解「上一个问题」「继续」等指代。"""


class IntentResult(BaseModel):
    """M-02 意图理解结果，同时作为模型输出契约与服务层输出。

    字段说明：
    - `order_id_hint`：订单号候选（4~20 位 ASCII 数字字符串）。服务层始终以原文正则
      抽取结果覆盖该字段，模型返回值不可信，可为空。
    - `product_hint`：顾客原文提到的商品名候选，可为空。
    - `category_hint`：顾客原文暗示的品类代码候选（apparel/shoes/bags/digital/home），
      可为空。
    - `confidence`：模型自评置信度，取值范围 0~1；服务层在低于阈值时降级为 unknown，
      但保留该原始置信度值以便观测。
    """

    intent: Intent
    faq_topic: FaqTopic | None = None
    order_id_hint: str | None = None
    product_hint: str | None = None
    category_hint: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_faq_topic(self) -> IntentResult:
        """校验 faq_topic 与 intent 的一致性：仅 faq 可带主题，且 faq 必须有主题。"""
        if self.intent == Intent.FAQ and self.faq_topic is None:
            raise ValueError("intent=faq 时 faq_topic 不能为空")
        if self.intent != Intent.FAQ and self.faq_topic is not None:
            raise ValueError("faq_topic 仅在 intent=faq 时允许")
        return self
