"""M-02 意图模型提示词构建：系统指令与带数据分隔符的用户提示。"""

from __future__ import annotations

from collections.abc import Sequence

from app.core.types import PendingClarification
from app.modules.intent.schemas import IntentContextMessage

_CLARIFICATION_LABELS: dict[str, str] = {
    "category": "category（正在澄清商品品类）",
}

_SYSTEM_PROMPT = """你是售后客服对话的意图分类器。请只输出一个 JSON 对象，不要输出解释、
Markdown 代码块之外的内容或多余文字。

意图 intent 只能是以下之一：
- after_sales：顾客提出退货、退款等售后请求
- query_order：查询订单状态、物流或订单信息
- resume：回到上一个问题、继续之前的任务
- faq：咨询售后政策（运费、退款到账、寄回地址）
- unknown：无法归入上述四类

faq_topic 仅在 intent=faq 时填写，取值 freight（运费）、refund_arrival（退款到账）、
return_address（寄回地址）；其他意图必须为 null，faq 时必须非空。

请严格输出如下字段的 JSON 对象：
{"intent": "unknown", "faq_topic": null, "order_id_hint": null,
 "product_hint": null, "category_hint": null, "confidence": 0.0}

字段约束：
- order_id_hint：仅当顾客原文出现订单号时填写为字符串，不要臆造或补全订单号。
- product_hint：顾客原文提到的商品名称，可为 null。
- category_hint：取 apparel（服饰）、shoes（鞋）、bags（箱包）、digital（数码）、
  home（家居）之一，无法判断时填 null。
- confidence：0 到 1 之间的小数，表示你对本次分类的置信度。
- 所有字段都必须出现，无法判断的字段填 null。
"""


def build_system_prompt() -> str:
    """返回固定的系统指令，约束输出意图枚举、FAQ 主题与 JSON 字段。"""
    return _SYSTEM_PROMPT


def _format_clarification(clarification: PendingClarification | str | None) -> str:
    """把澄清状态格式化为提示中的可读说明。"""
    if clarification is None:
        return "无"
    value = str(clarification)
    return _CLARIFICATION_LABELS.get(value, value)


def _format_recent_context(
    recent_context: Sequence[IntentContextMessage] | None,
) -> str:
    """把最近对话上下文格式化为逐行文本；无上下文时返回“无”。"""
    if not recent_context:
        return "无"
    return "\n".join(f"{message.role}: {message.text}" for message in recent_context)


def build_user_prompt(
    text: str,
    clarification: PendingClarification | str | None = None,
    recent_context: Sequence[IntentContextMessage] | None = None,
) -> str:
    """构建用户提示：用明确分隔符包裹顾客原文与上下文，避免与系统指令混淆。"""
    return (
        "请根据以下数据判断顾客意图。\n"
        "【当前澄清状态】\n"
        f"{_format_clarification(clarification)}\n"
        "【最近对话上下文】\n"
        f"{_format_recent_context(recent_context)}\n"
        "【顾客本次输入】\n"
        "<<<\n"
        f"{text}\n"
        ">>>\n"
        "请只输出 JSON。"
    )


def build_repair_user_prompt(
    text: str,
    clarification: PendingClarification | str | None,
    recent_context: Sequence[IntentContextMessage] | None,
    previous_output: str,
    error: str,
) -> str:
    """在原始用户提示后追加修复说明，要求模型仅输出合法 JSON 对象。"""
    return (
        f"{build_user_prompt(text, clarification, recent_context)}\n\n"
        f"上一次输出无效：{error}\n"
        "上一次输出：\n"
        "<<<\n"
        f"{previous_output}\n"
        ">>>\n"
        "请重新只输出一个符合字段约束的 JSON 对象，不要输出任何解释。"
    )
