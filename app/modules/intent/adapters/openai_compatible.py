"""OpenAI 兼容意图模型适配器：提示构建、JSON 提取、校验与一次修复重试。"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from pydantic import ValidationError

from app.core.types import PendingClarification
from app.infra.llm import LLMClient, OpenAICompatibleLLM
from app.modules.intent.prompt import (
    build_repair_user_prompt,
    build_system_prompt,
    build_user_prompt,
)
from app.modules.intent.schemas import IntentContextMessage, IntentModelError, IntentResult

_FENCED_JSON_PATTERN = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def _extract_json_object(raw: str) -> dict[str, Any]:
    """从模型回复中提取首个 JSON 对象，容忍 Markdown 代码块与前后说明文字。"""
    stripped = raw.strip()
    candidates = [match.group(1).strip() for match in _FENCED_JSON_PATTERN.finditer(raw)]
    candidates.append(stripped)
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        candidates.append(stripped[start : end + 1])

    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    raise IntentModelError("模型输出中未找到合法的 JSON 对象")


def _parse_intent_result(raw: str) -> IntentResult:
    """把模型原始回复解析并校验为 IntentResult；任何非法情况转为 IntentModelError。"""
    payload = _extract_json_object(raw)
    try:
        return IntentResult.model_validate(payload)
    except ValidationError as exc:
        first_error = exc.errors()[0]
        location = ".".join(str(part) for part in first_error["loc"]) or "<root>"
        raise IntentModelError(f"模型输出字段校验失败：{location}: {first_error['msg']}") from exc


class OpenAICompatibleIntentAdapter:
    """把 LLMClient 包装为意图模型端口；非法输出恰好修复重试一次。"""

    def __init__(self, llm: LLMClient | None = None) -> None:
        """注入原始 LLM 客户端；未注入时使用生产 OpenAICompatibleLLM。"""
        self._llm = llm or OpenAICompatibleLLM()

    async def classify(
        self,
        text: str,
        clarification: PendingClarification | str | None = None,
        recent_context: Sequence[IntentContextMessage] | None = None,
    ) -> IntentResult:
        """调用模型并解析结果；首次非法时追加修复提示重试一次，仍失败则抛异常。"""
        system_prompt = build_system_prompt()
        user_prompt = build_user_prompt(text, clarification, recent_context)
        raw = await self._llm.complete(system_prompt, user_prompt)
        try:
            return _parse_intent_result(raw)
        except IntentModelError as error:
            repair_prompt = build_repair_user_prompt(
                text,
                clarification,
                recent_context,
                previous_output=raw,
                error=str(error),
            )
            repaired = await self._llm.complete(system_prompt, repair_prompt)
            return _parse_intent_result(repaired)
