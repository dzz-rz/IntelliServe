"""导出 FastAPI OpenAPI 契约到后端目录的 `openapi.json`（`backend/openapi.json`）。

用于前后端契约检查与 `frontend/packages/api-types` 类型生成；不启动服务器，
直接读取应用路由与 Pydantic 模型。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    # 直接执行 scripts/export_openapi.py 时，sys.path[0] 是 scripts 目录。
    sys.path.insert(0, str(PROJECT_ROOT))

from app.main import app  # noqa: E402

OUTPUT_PATH = PROJECT_ROOT / "openapi.json"


def main() -> Path:
    """生成并写入 OpenAPI JSON，返回输出路径。"""
    schema = app.openapi()
    OUTPUT_PATH.write_text(
        json.dumps(schema, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return OUTPUT_PATH


if __name__ == "__main__":
    print(main())
