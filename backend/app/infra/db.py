"""数据库基础设施：声明基类、异步引擎、会话工厂与 FastAPI 依赖。"""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.infra.config import get_settings


class Base(DeclarativeBase):
    """所有 ORM 模型的声明基类。"""


_settings = get_settings()

engine = create_async_engine(_settings.database_url, pool_pre_ping=True)

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：提供请求级数据库会话，请求结束后自动关闭。"""
    async with async_session_factory() as session:
        yield session
