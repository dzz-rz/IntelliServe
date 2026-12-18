"""实时事件基础设施：Redis Pub/Sub 事件总线、SSE ticket 与连接数限制。

事件总线实现 `app.core.events.EventPublisher` 协议；命令服务发布的事件
在 `publish` 时补全事件信封（event_id / occurred_at），SSE 路由按会话
订阅并原样推送。ticket 与连接数均保存在 Redis，支持多实例部署。
"""

from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from redis.asyncio.client import PubSub

from app.core.errors import ApiError

SSE_CHANNEL_PREFIX = "conversation:"
"""Redis Pub/Sub 频道前缀；完整频道为 `conversation:{conversation_id}`。"""

EVENT_SEQUENCE_KEY_PREFIX = "sse:event_seq:"
"""会话事件序号键前缀；使用 Redis INCR 分配连接内去重用的 event_id。"""

TICKET_KEY_PREFIX = "sse:ticket:"
"""SSE ticket 键前缀；值为 JSON `{user_id, conversation_id}`，一次性消费。"""

TICKET_PREFIX = "st_"
"""ticket 明文前缀，便于日志识别与脱敏。"""

CONNECTION_KEY_PREFIX = "sse:connections:"
"""用户 SSE 连接集合键前缀；成员为单次连接的随机标识。"""

MAX_CONNECTIONS_PER_USER = 5
"""每用户允许同时保持的 SSE 连接数。"""

CONNECTION_TTL_SECONDS = 3600
"""连接标识集合的过期时间；防止异常断开后计数永久占用。"""


def _iso_utc(value: datetime) -> str:
    """把带时区时间格式化为 ISO 8601 UTC 字符串（以 Z 结尾）。

    参数:
        value: 需要格式化的时间；必须带时区。
    """
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class EventBus:
    """基于 Redis Pub/Sub 的会话事件总线，实现 `EventPublisher` 协议。"""

    def __init__(self, redis: Redis) -> None:
        """绑定 Redis 客户端。

        参数:
            redis: 异步 Redis 客户端；publish 与 subscribe 共用同一连接池。
        """
        self._redis = redis

    @staticmethod
    def _channel(conversation_id: int) -> str:
        """返回会话事件频道名。

        参数:
            conversation_id: 会话内部主键。
        """
        return f"{SSE_CHANNEL_PREFIX}{conversation_id}"

    @staticmethod
    def _sequence_key(conversation_id: int) -> str:
        """返回会话事件序号键名。

        参数:
            conversation_id: 会话内部主键。
        """
        return f"{EVENT_SEQUENCE_KEY_PREFIX}{conversation_id}"

    async def publish(self, conversation_id: int, event: dict[str, Any]) -> None:
        """发布一条会话事件并补全事件信封。

        参数:
            conversation_id: 事件归属的会话内部主键。
            event: 命令服务产生的事件负载，必须包含 `type` 字段；其余键
                合并进信封的 `data` 对象。
        """
        event_type = str(event["type"])
        sequence = await self._redis.incr(self._sequence_key(conversation_id))
        envelope = {
            "event_id": f"evt_{conversation_id}_{sequence}",
            "event_type": event_type,
            "conversation_id": conversation_id,
            "occurred_at": _iso_utc(datetime.now(UTC)),
            "data": {key: value for key, value in event.items() if key != "type"},
        }
        await self._redis.publish(
            self._channel(conversation_id),
            json.dumps(envelope, ensure_ascii=False),
        )

    @asynccontextmanager
    async def subscribe(self, conversation_id: int) -> AsyncIterator[PubSub]:
        """订阅会话事件频道，退出上下文时自动取消订阅并关闭连接。

        参数:
            conversation_id: 会话内部主键；只接收该会话事件。
        """
        pubsub = self._redis.pubsub(ignore_subscribe_messages=True)
        channel = self._channel(conversation_id)
        await pubsub.subscribe(channel)
        # 消费订阅确认，保证上下文内第一次 get_message 即可读到业务事件。
        await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)
        try:
            yield pubsub
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()


class SSETicketStore:
    """一次性 SSE ticket 存储；ticket 与用户、会话绑定并设置短 TTL。"""

    def __init__(self, redis: Redis, ttl_seconds: int) -> None:
        """绑定 Redis 与 ticket 有效期。

        参数:
            redis: 异步 Redis 客户端。
            ttl_seconds: ticket 有效期秒数，来自 `SSE_TICKET_TTL_SECONDS`。
        """
        self._redis = redis
        self._ttl_seconds = ttl_seconds

    @staticmethod
    def _key(ticket: str) -> str:
        """返回 ticket 对应的 Redis 键。

        参数:
            ticket: ticket 明文。
        """
        return f"{TICKET_KEY_PREFIX}{ticket}"

    async def issue(self, user_id: int, conversation_id: int) -> tuple[str, datetime]:
        """签发一次性 ticket。

        参数:
            user_id: 当前用户内部主键；消费时可用于审计与用户隔离校验。
            conversation_id: ticket 绑定的会话内部主键。
        返回:
            `(ticket 明文, 过期时间)`。
        """
        ticket = f"{TICKET_PREFIX}{secrets.token_urlsafe(32)}"
        payload = json.dumps(
            {"user_id": user_id, "conversation_id": conversation_id},
            ensure_ascii=False,
        )
        await self._redis.set(self._key(ticket), payload, ex=self._ttl_seconds)
        return ticket, datetime.now(UTC) + timedelta(seconds=self._ttl_seconds)

    async def consume(self, ticket: str) -> dict[str, int]:
        """原子读取并删除 ticket；缺失、过期或已使用返回 401。

        参数:
            ticket: ticket 明文；来自 SSE 查询参数。
        """
        raw = await self._redis.getdel(self._key(ticket))
        if raw is None:
            raise ApiError(401, "SSE ticket 无效或已使用")
        record = json.loads(raw)
        return {
            "user_id": int(record["user_id"]),
            "conversation_id": int(record["conversation_id"]),
        }


class SSEConnectionLimiter:
    """按用户限制同时打开的 SSE 连接数。"""

    def __init__(self, redis: Redis) -> None:
        """绑定 Redis 客户端。

        参数:
            redis: 异步 Redis 客户端；使用集合成员表示活跃连接。
        """
        self._redis = redis

    @staticmethod
    def _key(user_id: int) -> str:
        """返回用户连接集合键名。

        参数:
            user_id: 用户内部主键。
        """
        return f"{CONNECTION_KEY_PREFIX}{user_id}"

    async def acquire(self, user_id: int) -> str:
        """登记一条新连接；超过上限时返回 429。

        参数:
            user_id: 用户内部主键。
        返回:
            本次连接的随机标识，供释放时精确删除。
        """
        key = self._key(user_id)
        connection_id = secrets.token_hex(8)
        await self._redis.sadd(key, connection_id)  # type: ignore[misc]
        await self._redis.expire(key, CONNECTION_TTL_SECONDS)
        count = await self._redis.scard(key)  # type: ignore[misc]
        if count > MAX_CONNECTIONS_PER_USER:
            await self._redis.srem(key, connection_id)  # type: ignore[misc]
            raise ApiError(429, "请求过于频繁")
        return connection_id

    async def release(self, user_id: int, connection_id: str) -> None:
        """释放连接标识；重复释放保持幂等。

        参数:
            user_id: 用户内部主键。
            connection_id: `acquire` 返回的连接标识。
        """
        await self._redis.srem(self._key(user_id), connection_id)  # type: ignore[misc]
