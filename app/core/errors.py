"""统一 API 响应封装、业务异常、异常处理器与请求 ID 中间件。"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Mapping
from contextvars import ContextVar
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_LOGGER = logging.getLogger(__name__)

_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}")
_request_id_ctx: ContextVar[str] = ContextVar("request_id", default="")

_FIELD_LABELS = {
    "username": "用户名",
    "password": "密码",
    "text": "消息内容",
    "reason": "退货原因",
    "message_id": "消息 ID",
    "row_id": "候选行",
    "task_id": "任务 ID",
    "conversation_id": "会话 ID",
    "page": "页码",
    "page_size": "每页数量",
    "before_seq": "消息序号",
    "limit": "数量",
    "confirm": "确认参数",
}

_HTTP_MESSAGES = {
    400: "请求参数不合法",
    401: "未认证",
    403: "无权限访问",
    404: "资源不存在",
    405: "请求方法不允许",
    413: "请求体过大",
    415: "不支持的媒体类型",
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


def request_id_of(request: Request) -> str:
    """优先读取中间件写入请求 scope 的 request_id。"""
    state = request.scope.get("state") or {}
    return str(state.get("request_id") or current_request_id())


def success_body(
    data: Any, message: str = "成功", *, request_id: str | None = None
) -> dict[str, Any]:
    """构造统一成功响应体。"""
    return {
        "code": 200,
        "message": message,
        "data": data,
        "request_id": request_id or current_request_id(),
    }


def error_body(
    status_code: int,
    message: str,
    *,
    errors: list[dict[str, str]] | None = None,
    context: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """构造统一失败响应体。"""
    body: dict[str, Any] = {
        "code": status_code,
        "message": message,
        "request_id": request_id or current_request_id(),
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
    if error_type == "greater_than_equal":
        return f"{label}必须大于等于 {error_context.get('ge')}"
    if error_type == "less_than_equal":
        return f"{label}必须小于等于 {error_context.get('le')}"
    if error_type == "literal_error":
        if field == "reason":
            return "退货原因不合法"
        return f"{label}取值不合法"
    if error_type in ("int_parsing", "int_type"):
        return f"{label}必须是整数"
    if error_type == "string_pattern_mismatch":
        return f"{label}格式不正确"
    return str(error.get("msg", "参数不合法"))


def _error_response(
    request: Request,
    status_code: int,
    message: str,
    *,
    errors: list[dict[str, str]] | None = None,
    context: dict[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """构造统一失败响应并同步写入 X-Request-ID。"""
    request_id = request_id_of(request)
    response = JSONResponse(
        status_code=status_code,
        content=error_body(
            status_code,
            message,
            errors=errors,
            context=context,
            request_id=request_id,
        ),
        headers=headers,
    )
    response.headers["X-Request-ID"] = request_id
    return response


async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    """把 ApiError 转换为统一失败响应，并保留 WWW-Authenticate 等响应头。"""
    return _error_response(
        request,
        exc.status_code,
        exc.message,
        errors=exc.errors,
        context=exc.context,
        headers=exc.headers,
    )


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """把请求参数校验失败转换为 400 统一失败响应。"""
    errors: list[dict[str, str]] = []
    for error in exc.errors():
        location = [str(part) for part in error.get("loc", ()) if part != "body"]
        field = ".".join(location) or "body"
        errors.append({"field": field, "message": _validation_message(field, error)})
    return _error_response(request, 400, "请求参数不合法", errors=errors)


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """把 Starlette HTTP 异常（404/405 等）转换为统一失败响应。"""
    message = _HTTP_MESSAGES.get(exc.status_code, str(exc.detail))
    return _error_response(request, exc.status_code, message, headers=exc.headers)


async def service_unavailable_handler(request: Request, exc: Exception) -> JSONResponse:
    """把 Redis / 数据库连接失败映射为统一 503 响应。"""
    return _error_response(request, 503, "服务暂不可用")


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """把未预期异常转换为统一 500 响应，记录日志但不向客户端泄露细节。"""
    _LOGGER.exception(
        "未处理的服务器异常: %s",
        type(exc).__name__,
        extra={"request_id": request_id_of(request)},
    )
    return _error_response(request, 500, "服务端内部错误")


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
