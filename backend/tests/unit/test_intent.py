"""M-02 意图理解与适配器单元测试：黄金集、订单号正则、修复重试与置信度降级。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from openai import APIConnectionError, AsyncOpenAI, OpenAIError, RateLimitError

from app.core.types import PendingClarification
from app.infra.config import Settings
from app.infra.llm import LLMError, OpenAICompatibleLLM
from app.modules.intent.adapters.openai_compatible import OpenAICompatibleIntentAdapter
from app.modules.intent.schemas import (
    Intent,
    IntentContextMessage,
    IntentModelError,
    IntentResult,
)
from app.modules.intent.service import IntentService

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
GOLDEN_CASES: list[dict[str, Any]] = json.loads(
    (FIXTURES / "intent_golden.json").read_text(encoding="utf-8")
)["cases"]


class FakeIntentModel:
    """测试用意图模型：记录调用参数并返回预置结果或抛出预置异常，不访问网络。"""

    def __init__(
        self,
        result: IntentResult | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        """保存预置结果或预置异常；二者至少提供一个。"""
        self.result = result
        self.error = error
        self.calls: list[
            tuple[str, PendingClarification | str | None, list[IntentContextMessage] | None]
        ] = []

    async def classify(
        self,
        text: str,
        clarification: PendingClarification | str | None = None,
        recent_context: list[IntentContextMessage] | None = None,
    ) -> IntentResult:
        """记录调用参数后返回预置结果或抛出预置异常。"""
        self.calls.append((text, clarification, recent_context))
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


class ScriptedLLMClient:
    """测试用 LLM 客户端：按顺序返回脚本化原始文本并记录每次调用。"""

    def __init__(self, responses: list[str]) -> None:
        """保存脚本化回复队列。"""
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        """记录系统/用户提示并弹出下一条脚本化回复。"""
        self.calls.append((system_prompt, user_prompt))
        return self.responses.pop(0)


class _FailingCompletions:
    """测试用聊天补全桩：调用时抛出预置的 OpenAI 异常。"""

    def __init__(self, error: OpenAIError) -> None:
        """保存待抛出的异常。"""
        self._error = error

    async def create(self, **kwargs: Any) -> None:
        """抛出预置异常，模拟传输或 HTTP 失败。"""
        raise self._error


class _FailingChat:
    """测试用 chat 资源桩，暴露 completions 属性。"""

    def __init__(self, error: OpenAIError) -> None:
        """按预置异常构建补全桩。"""
        self.completions = _FailingCompletions(error)


class _FailingAsyncOpenAI:
    """测试用 AsyncOpenAI 桩：只实现 chat.completions.create 的失败路径。"""

    def __init__(self, error: OpenAIError) -> None:
        """按预置异常构建 chat 资源桩。"""
        self.chat = _FailingChat(error)


def _transport_errors() -> list[OpenAIError]:
    """构造连接失败与限流两类 OpenAI 传输异常。"""
    request = httpx.Request("POST", "https://llm.example.com/v1/chat/completions")
    return [
        APIConnectionError(request=request),
        RateLimitError("限流", response=httpx.Response(429, request=request), body=None),
    ]


def _build_llm(error: OpenAIError) -> OpenAICompatibleLLM:
    """构建注入了失败 AsyncOpenAI 桩的 LLM 客户端。"""
    client = cast(AsyncOpenAI, _FailingAsyncOpenAI(error))
    return OpenAICompatibleLLM(Settings(_env_file=None), client=client)


def _result(**overrides: Any) -> IntentResult:
    """构造一个默认合法的 IntentResult，并按需覆盖字段。"""
    payload: dict[str, Any] = {
        "intent": "unknown",
        "faq_topic": None,
        "order_id_hint": None,
        "product_hint": None,
        "category_hint": None,
        "confidence": 0.9,
    }
    payload.update(overrides)
    return IntentResult.model_validate(payload)


def _json_result(**overrides: Any) -> str:
    """构造模型原始 JSON 回复，默认是合法的售后意图。"""
    payload: dict[str, Any] = {
        "intent": "after_sales",
        "faq_topic": None,
        "order_id_hint": None,
        "product_hint": "蓝色卫衣",
        "category_hint": "apparel",
        "confidence": 0.9,
    }
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False)


@pytest.mark.parametrize("case", GOLDEN_CASES, ids=[case["name"] for case in GOLDEN_CASES])
async def test_golden_cases(case: dict[str, Any]) -> None:
    """黄金集：给定模型输出，服务层应产出预期的意图结果。"""
    model = FakeIntentModel(IntentResult.model_validate(case["model"]))
    service = IntentService(model)

    result = await service.classify(case["text"], case["clarification"])

    assert result == IntentResult.model_validate(case["expected"])


async def test_service_passes_clarification_and_recent_context() -> None:
    """服务层应把澄清状态与最近上下文原样传给模型端口。"""
    model = FakeIntentModel(_result(intent=Intent.RESUME))
    service = IntentService(model)
    context = [
        IntentContextMessage(role="user", text="我想退货"),
        IntentContextMessage(role="assistant", text="请问是什么品类？"),
    ]

    await service.classify("继续", PendingClarification.CATEGORY, context)

    assert model.calls == [("继续", PendingClarification.CATEGORY, context)]


async def test_service_returns_unknown_on_timeout() -> None:
    """模型超时时服务层返回 unknown，并保留正则抽取的订单号。"""
    model = FakeIntentModel(error=TimeoutError("模型超时"))
    service = IntentService(model)

    result = await service.classify("订单 1005 到哪了")

    assert result.intent == Intent.UNKNOWN
    assert result.order_id_hint == "1005"
    assert result.confidence == 0.0
    assert result.faq_topic is None


@pytest.mark.parametrize(
    "error",
    _transport_errors(),
    ids=["connection_error", "rate_limit"],
)
async def test_service_degrades_on_openai_transport_failures(error: OpenAIError) -> None:
    """连接失败或限流等 OpenAI 传输错误应降级为 unknown，并保留正则订单号。"""
    service = IntentService(OpenAICompatibleIntentAdapter(_build_llm(error)))

    result = await service.classify("订单 1005 到哪了")

    assert result.intent == Intent.UNKNOWN
    assert result.order_id_hint == "1005"
    assert result.confidence == 0.0
    assert result.product_hint is None


async def test_openai_compatible_llm_wraps_transport_error_as_llm_error() -> None:
    """OpenAI 传输错误在 infra 边界转换为领域异常 LLMError。"""
    request = httpx.Request("POST", "https://llm.example.com/v1/chat/completions")
    llm = _build_llm(APIConnectionError(request=request))

    with pytest.raises(LLMError):
        await llm.complete("system", "user")


async def test_service_returns_unknown_on_model_error() -> None:
    """模型输出非法（IntentModelError）时服务层返回 unknown，不猜测。"""
    model = FakeIntentModel(error=IntentModelError("模型输出非法"))
    service = IntentService(model)

    result = await service.classify("我要退蓝色卫衣")

    assert result.intent == Intent.UNKNOWN
    assert result.order_id_hint is None
    assert result.product_hint is None
    assert result.confidence == 0.0


async def test_service_applies_constructor_threshold_override() -> None:
    """构造参数可覆盖默认置信度阈值，低置信结果降级为 unknown。"""
    model = FakeIntentModel(
        _result(intent=Intent.AFTER_SALES, product_hint="蓝色卫衣", confidence=0.6)
    )
    service = IntentService(model, confidence_threshold=0.8)

    result = await service.classify("我要退蓝色卫衣")

    assert result.intent == Intent.UNKNOWN
    assert result.product_hint is None
    assert result.confidence == 0.6


async def test_adapter_invalid_json_twice_raises_after_two_calls() -> None:
    """连续两次非法 JSON：适配器恰好调用 LLM 两次后抛出 IntentModelError。"""
    client = ScriptedLLMClient(["不是 JSON", "仍然不是 JSON"])
    adapter = OpenAICompatibleIntentAdapter(client)

    with pytest.raises(IntentModelError):
        await adapter.classify("订单 1005 到哪了")

    assert len(client.calls) == 2


async def test_service_returns_unknown_when_adapter_cannot_recover() -> None:
    """适配器修复一次仍失败时，服务层返回 unknown 且保留正则订单号。"""
    client = ScriptedLLMClient(["不是 JSON", "仍然不是 JSON"])
    service = IntentService(OpenAICompatibleIntentAdapter(client))

    result = await service.classify("订单 1005 到哪了")

    assert result.intent == Intent.UNKNOWN
    assert result.order_id_hint == "1005"
    assert result.confidence == 0.0
    assert len(client.calls) == 2


async def test_adapter_repairs_once_then_succeeds() -> None:
    """首次输出非法、修复后合法：适配器调用 LLM 两次并返回解析结果。"""
    client = ScriptedLLMClient(["抱歉，我无法输出 JSON", _json_result()])
    adapter = OpenAICompatibleIntentAdapter(client)

    result = await adapter.classify("我要退蓝色卫衣")

    assert result.intent == Intent.AFTER_SALES
    assert result.product_hint == "蓝色卫衣"
    assert len(client.calls) == 2
    assert "上一次输出无效" in client.calls[1][1]


async def test_adapter_extracts_json_from_fence_and_prose() -> None:
    """模型回复带 Markdown 代码块与前后说明文字时仍能提取 JSON。"""
    raw = "好的，结果如下：\n```json\n" + _json_result() + "\n```\n希望有帮助。"
    client = ScriptedLLMClient([raw])
    adapter = OpenAICompatibleIntentAdapter(client)

    result = await adapter.classify("我要退蓝色卫衣")

    assert result.intent == Intent.AFTER_SALES
    assert len(client.calls) == 1


@pytest.mark.parametrize(
    "invalid_payload",
    [
        {"intent": "after_sales", "confidence": 1.5},
        {"intent": "after_sales", "faq_topic": "freight", "confidence": 0.9},
        {"intent": "faq", "faq_topic": None, "confidence": 0.9},
    ],
    ids=["confidence_out_of_range", "faq_topic_on_non_faq", "faq_without_topic"],
)
async def test_adapter_repairs_semantic_validation_failures(
    invalid_payload: dict[str, Any],
) -> None:
    """语义非法组合应进入修复路径，修复成功后返回合法结果。"""
    client = ScriptedLLMClient([json.dumps(invalid_payload, ensure_ascii=False), _json_result()])
    adapter = OpenAICompatibleIntentAdapter(client)

    result = await adapter.classify("我要退蓝色卫衣")

    assert result.intent == Intent.AFTER_SALES
    assert len(client.calls) == 2


async def test_prompt_keeps_user_text_in_delimited_user_prompt() -> None:
    """用户原文只出现在带分隔符的用户提示中，不混入系统指令。"""
    client = ScriptedLLMClient([_json_result()])
    adapter = OpenAICompatibleIntentAdapter(client)

    await adapter.classify("我要退蓝色卫衣")

    system_prompt, user_prompt = client.calls[0]
    assert "我要退蓝色卫衣" in user_prompt
    assert "我要退蓝色卫衣" not in system_prompt
    assert "<<<" in user_prompt
    assert ">>>" in user_prompt


async def test_prompt_includes_clarification_and_recent_context() -> None:
    """用户提示应包含澄清状态与最近对话上下文，供模型消解指代。"""
    client = ScriptedLLMClient([_json_result()])
    adapter = OpenAICompatibleIntentAdapter(client)
    context = [
        IntentContextMessage(role="user", text="我想退货"),
        IntentContextMessage(role="assistant", text="请问是什么品类？"),
    ]

    await adapter.classify("运动鞋", PendingClarification.CATEGORY, context)

    _, user_prompt = client.calls[0]
    assert "category" in user_prompt
    assert "我想退货" in user_prompt
    assert "请问是什么品类？" in user_prompt
