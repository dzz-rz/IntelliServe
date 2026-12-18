"""Redis 客户端创建与通用限流辅助。"""

from __future__ import annotations

from fastapi import Request
from redis.asyncio import Redis

from app.core.errors import ApiError


def create_redis(url: str) -> Redis:
    """按连接串创建异步 Redis 客户端（自动解码为字符串）。"""
    return Redis.from_url(url, decode_responses=True)


async def get_redis(request: Request) -> Redis:
    """FastAPI 依赖：返回应用级 Redis 客户端。"""
    client = getattr(request.app.state, "redis", None)
    if client is None:
        raise ApiError(503, "服务暂不可用")
    return client


async def check_rate_limit(
    redis: Redis,
    *,
    key: str,
    limit: int,
    window_seconds: int,
    message: str = "请求过于频繁",
) -> None:
    """固定窗口计数限流；超限抛出 429 并携带 Retry-After。"""
    count = await redis.incr(key)
    if count == 1:
        await redis.expire(key, window_seconds)
    if count > limit:
        ttl = await redis.ttl(key)
        retry_after = max(int(ttl), 1)
        raise ApiError(429, message, headers={"Retry-After": str(retry_after)})
