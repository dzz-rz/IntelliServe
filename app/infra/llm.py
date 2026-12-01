"""LLM 原始补全端口与 OpenAI 兼容客户端实现。"""

from __future__ import annotations

from typing import Protocol

from openai import APITimeoutError, AsyncOpenAI, OpenAIError

from app.infra.config import Settings, get_settings


class LLMError(RuntimeError):
    """LLM 传输/HTTP 失败的领域异常。

    用于把 OpenAI SDK 的连接失败、限流、5xx 等 `OpenAIError` 收敛为领域可识别的
    失败信号，供上层（如意图服务）统一降级，而不是让第三方异常向上传播。
    """


class LLMClient(Protocol):
    """LLM 原始补全端口；适配器依赖该协议，测试可注入脚本化实现而不访问网络。"""

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        """给定系统提示与用户提示，返回模型原始文本回复。"""
        ...


class OpenAICompatibleLLM:
    """基于 AsyncOpenAI 的 OpenAI 兼容 Chat Completions 客户端。"""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: AsyncOpenAI | None = None,
    ) -> None:
        """按配置构建客户端；超时毫秒转换为秒，允许注入 AsyncOpenAI 便于测试。"""
        resolved = settings or get_settings()
        self._model = resolved.llm_model
        self._client = client or AsyncOpenAI(
            base_url=resolved.llm_base_url or None,
            api_key=resolved.llm_api_key or "missing-api-key",
            timeout=resolved.llm_timeout_ms / 1000,
        )

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        """调用聊天补全并返回首条消息文本。

        超时转换为内置 `TimeoutError`；其余 OpenAI 传输/HTTP 失败（连接中断、限流、
        5xx 等）统一转换为领域异常 `LLMError`，避免第三方异常外泄。
        """
        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
        except APITimeoutError as exc:
            raise TimeoutError("LLM 请求超时") from exc
        except OpenAIError as exc:
            raise LLMError("LLM 请求失败") from exc
        return response.choices[0].message.content or ""
