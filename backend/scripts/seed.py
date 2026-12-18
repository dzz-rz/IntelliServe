"""独立执行演示种子写入：uv run python scripts/seed.py。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.infra.db import async_session_factory, engine  # noqa: E402
from app.modules.orders.seed import seed_demo_data  # noqa: E402


async def main() -> None:
    """在独立事务内写入演示种子并释放连接。"""
    async with async_session_factory() as session:
        async with session.begin():
            await seed_demo_data(session)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
