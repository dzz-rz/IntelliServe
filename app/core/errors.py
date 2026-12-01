"""统一 API 响应封装、业务异常与请求 ID 中间件。"""

from __future__ import annotations

import re
import secrets
from contextvars import ContextVar
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}")
_request_id_ctx: ContextVar[str] = ContextVar("request_id", default="")

_FIELD_LABELS = {
    "username": "用户名",
    "password": "密码",
}


class ApiError(Exception):
    """业务异常：携带 HTTP 状态码、可展示的 message 与可选字段错误。"""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        errors: list[dict[str, str]] | None = None,
        context: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.errors = errors
        self.context = context
        self.headers = headers or {}


def generate_request_id(candidate: str | None = None) -> str:
    """复用格式合法的客户端 request_id，否则生成新的 `req_` 前缀 ID。"""
    if candidate and _REQUEST_ID_PATTERN.fullmatch(candidate):
        return candidate
    return f"req_{secrets.token_hex(10)}"


def current_request_id() -> str:
    """返回当前请求的 request_id；上下文缺失时兜底生成。"""
    return _request_id_ctx.get() or generate_request_id()


def success_body(data: Any, message: str = "成功") -> dict[str, Any]:
    """构造统一成功响应体。"""
    return {
        "code": 200,
        "message": message,
        "data": data,
        "request_id": current_request_id(),
    }


def error_body(
    status_code: int,
    message: str,
    *,
    errors: list[dict[str, str]] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造统一失败响应体。"""
    body: dict[str, Any] = {
        "code": status_code,
        "message": message,
        "request_id": current_request_id(),
    }
    if errors is not None:
        body["errors"] = errors
    body["context"] = context
    return body


def _validation_message(field: str, error: dict[str, Any]) -> str:
    """把 Pydantic 校验错误转换为可展示的中文提示。"""
    label = _FIELD_LABELS.get(field, field)
    error_type = error.get("type")
    error_context = error.get("ctx") or {}
    if error_type == "missing":
        return f"{label}为必填项"
    if error_type == "string_too_short":
        return f"{label}长度不能少于 {error_context.get('min_length')} 个字符"
    if error_type == "string_too_long":
        return f"{label}长度不能超过 {error_context.get('max_length')} 个字符"
    return str(error.get("msg", "参数不合法"))


async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    """把 ApiError 转换为统一失败响应，并保留 WWW-Authenticate 等响应头。"""
    response = JSONResponse(
        status_code=exc.status_code,
        content=error_body(
            exc.status_code,
            exc.message,
            errors=exc.errors,
            context=exc.context,
        ),
        headers=exc.headers,
    )
    response.headers["X-Request-ID"] = current_request_id()
    return response


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """把请求参数校验失败转换为 400 统一失败响应。"""
    errors: list[dict[str, str]] = []
    for error in exc.errors():
        location = [str(part) for part in error.get("loc", ()) if part != "body"]
        field = ".".join(location) or "body"
        errors.append({"field": field, "message": _validation_message(field, error)})
    response = JSONResponse(
        status_code=400,
        content=error_body(400, "请求参数不合法", errors=errors),
    )
    response.headers["X-Request-ID"] = current_request_id()
    return response


class RequestIdMiddleware:
    """纯 ASGI 中间件：为每个请求生成/透传 request_id 并写入响应头。"""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """处理 ASGI 请求，注入并回写 request_id。"""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = generate_request_id(Headers(scope=scope).get("x-request-id"))
        scope.setdefault("state", {})["request_id"] = request_id
        token = _request_id_ctx.set(request_id)

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self._app(scope, receive, send_with_request_id)
        finally:
            _request_id_ctx.reset(token)
