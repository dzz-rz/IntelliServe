"""写接口幂等：Redis 保存请求指纹与首次成功响应，支持重放与冲突检测。

键空间为 `idem:{user_id}:{method}:{path}:{key}`；同一用户、同一接口下，
相同幂等键与相同请求体返回首次响应，不同请求体返回 409。
处理中会先写入占位记录，异常退出时删除占位，允许修正后重试。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from app.core.errors import ApiError

IDEMPOTENCY_HEADER = "Idempotency-Key"
"""幂等键请求头名称。"""

IDEMPOTENCY_TTL_SECONDS = 600
"""幂等记录有效期秒数；与 04 §3.8 的默认 10 分钟一致。"""

IDEMPOTENCY_KEY_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,128}")
"""幂等键格式：1–128 个字母、数字、点、下划线、冒号或短横线。"""


@dataclass(frozen=True)
class StoredResponse:
    """首次成功响应快照；用于同键同体重放。"""

    status_code: int
    """首次响应的 HTTP 状态码；成功接口固定为 200。"""
    body: dict[str, Any]
    """首次响应的完整 JSON 响应体。"""


def request_fingerprint(scope: str, payload: Any) -> str:
    """计算请求指纹，用于判断同一幂等键是否对应同一请求体。

    参数:
        scope: 接口范围标识，通常为 `METHOD:path`。
        payload: 可 JSON 序列化的请求体；无请求体时传空字典。
    """
    canonical = json.dumps(
        {"scope": scope, "payload": payload},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class IdempotencyStore:
    """Redis 幂等记录存储；支持占位、查询与保存响应快照。"""

    def __init__(self, redis: Redis, ttl_seconds: int = IDEMPOTENCY_TTL_SECONDS) -> None:
        """绑定 Redis 与记录有效期。

        参数:
            redis: 异步 Redis 客户端。
            ttl_seconds: 幂等记录有效期秒数。
        """
        self._redis = redis
        self._ttl_seconds = ttl_seconds

    @staticmethod
    def _key(user_id: int, scope: str, key: str) -> str:
        """返回幂等记录的 Redis 键。

        参数:
            user_id: 用户内部主键；不同用户的同名键互不影响。
            scope: 接口范围标识，通常为 `METHOD:path`。
            key: 客户端提供的幂等键。
        """
        return f"idem:{user_id}:{scope}:{key}"

    async def begin(
        self, user_id: int, scope: str, key: str, fingerprint: str
    ) -> StoredResponse | None:
        """查询或占用幂等记录。

        参数:
            user_id: 用户内部主键。
            scope: 接口范围标识。
            key: 客户端提供的幂等键。
            fingerprint: 请求指纹。
        返回:
            已有成功响应时返回快照；首次请求返回空并写入占位记录。
        """
        redis_key = self._key(user_id, scope, key)
        raw = await self._redis.get(redis_key)
        if raw is not None:
            return self._parse(raw, fingerprint)

        placeholder = json.dumps(
            {"fingerprint": fingerprint, "response": None}, ensure_ascii=False
        )
        acquired = await self._redis.set(
            redis_key, placeholder, nx=True, ex=self._ttl_seconds
        )
        if acquired:
            return None
        raw = await self._redis.get(redis_key)
        if raw is None:
            raise ApiError(409, "请求正在处理中")
        return self._parse(raw, fingerprint)

    async def save(
        self,
        user_id: int,
        scope: str,
        key: str,
        fingerprint: str,
        response: StoredResponse,
    ) -> None:
        """保存首次成功响应快照。

        参数:
            user_id: 用户内部主键。
            scope: 接口范围标识。
            key: 客户端提供的幂等键。
            fingerprint: 请求指纹。
            response: 需要缓存的响应快照。
        """
        payload = json.dumps(
            {
                "fingerprint": fingerprint,
                "response": {"status_code": response.status_code, "body": response.body},
            },
            ensure_ascii=False,
        )
        await self._redis.set(
            self._key(user_id, scope, key), payload, ex=self._ttl_seconds
        )

    async def release(self, user_id: int, scope: str, key: str) -> None:
        """删除占位记录，允许异常后使用同一幂等键重试。

        参数:
            user_id: 用户内部主键。
            scope: 接口范围标识。
            key: 客户端提供的幂等键。
        """
        await self._redis.delete(self._key(user_id, scope, key))

    @staticmethod
    def _parse(raw: str, fingerprint: str) -> StoredResponse | None:
        """解析已有记录并校验请求指纹。

        参数:
            raw: Redis 中的 JSON 记录。
            fingerprint: 本次请求指纹。
        """
        record = json.loads(raw)
        if record.get("fingerprint") != fingerprint:
            raise ApiError(409, "幂等键重复使用")
        response = record.get("response")
        if response is None:
            raise ApiError(409, "请求正在处理中")
        return StoredResponse(
            status_code=int(response["status_code"]),
            body=response["body"],
        )


class IdempotencyHandle:
    """一次写命令的幂等上下文句柄，供路由查询重放与保存响应。"""

    def __init__(
        self,
        store: IdempotencyStore | None,
        *,
        user_id: int,
        scope: str,
        key: str | None,
        fingerprint: str,
        replay: StoredResponse | None,
    ) -> None:
        """保存本次请求的幂等状态。

        参数:
            store: 幂等存储；请求未携带幂等键时为空。
            user_id: 用户内部主键。
            scope: 接口范围标识。
            key: 客户端幂等键；未携带时为空。
            fingerprint: 请求指纹。
            replay: 首次响应快照；有值时路由直接返回，不再执行业务。
        """
        self._store = store
        self._user_id = user_id
        self._scope = scope
        self._key = key
        self._fingerprint = fingerprint
        self.replay = replay
        self.stored = False

    def replay_response(self) -> JSONResponse:
        """返回首次响应，并标记为重放。"""
        if self.replay is None:
            raise RuntimeError("没有可重放的幂等响应")
        return JSONResponse(
            status_code=self.replay.status_code,
            content=self.replay.body,
            headers={"Idempotent-Replay": "true"},
        )

    async def respond(
        self,
        status_code: int,
        body: dict[str, Any],
        *,
        headers: Sequence[tuple[str, str]] | None = None,
    ) -> JSONResponse:
        """保存响应快照（若启用幂等）并构造 JSON 响应。

        参数:
            status_code: 响应状态码。
            body: 完整 JSON 响应体。
            headers: 可选响应头列表，按原样写入。
        """
        response_headers = dict(headers or ())
        if self._store is not None and self._key is not None:
            await self._store.save(
                self._user_id,
                self._scope,
                self._key,
                self._fingerprint,
                StoredResponse(status_code=status_code, body=body),
            )
            self.stored = True
        return JSONResponse(
            status_code=status_code, content=body, headers=response_headers
        )


def parse_idempotency_key(request: Request) -> str | None:
    """读取并校验幂等键请求头。

    参数:
        request: 当前请求；读取 `Idempotency-Key` 请求头。
    """
    raw = request.headers.get(IDEMPOTENCY_HEADER)
    if raw is None:
        return None
    key = raw.strip()
    if not IDEMPOTENCY_KEY_PATTERN.fullmatch(key):
        raise ApiError(400, "Idempotency-Key 格式不合法")
    return key


@asynccontextmanager
async def idempotent(
    request: Request,
    redis: Redis,
    user_id: int,
    payload: Any,
) -> AsyncIterator[IdempotencyHandle]:
    """构建写命令的幂等上下文。

    参数:
        request: 当前请求；方法、路径与请求头参与幂等键计算。
        redis: 异步 Redis 客户端。
        user_id: 用户内部主键；用于隔离不同用户的同名键。
        payload: 可 JSON 序列化的请求体，用于检测同键不同体。
    """
    key = parse_idempotency_key(request)
    scope = f"{request.method}:{request.url.path}"
    fingerprint = request_fingerprint(scope, payload)
    if key is None:
        yield IdempotencyHandle(
            None,
            user_id=user_id,
            scope=scope,
            key=None,
            fingerprint=fingerprint,
            replay=None,
        )
        return

    store = IdempotencyStore(redis)
    replay = await store.begin(user_id, scope, key, fingerprint)
    handle = IdempotencyHandle(
        store,
        user_id=user_id,
        scope=scope,
        key=key,
        fingerprint=fingerprint,
        replay=replay,
    )
    try:
        yield handle
    except BaseException:
        if not handle.stored:
            await store.release(user_id, scope, key)
        raise
