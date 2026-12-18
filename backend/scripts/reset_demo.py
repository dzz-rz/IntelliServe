"""独立执行演示数据重置：uv run python scripts/reset_demo.py。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.infra.db import async_session_factory, engine  # noqa: E402
from app.modules.orders.seed import reset_demo_data  # noqa: E402


async def main() -> None:
    """在独立事务内清空业务数据并重新写入演示种子。"""
    async with async_session_factory() as session:
        async with session.begin():
            await reset_demo_data(session)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
