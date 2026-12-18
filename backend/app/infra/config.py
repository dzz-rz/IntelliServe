from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# 后端根目录：`.env` 统一放在 backend/，与同目录的 docker-compose.yml 共用，
# 因此这里用基于本文件位置的绝对路径读取，避免因进程工作目录不同而读不到。
BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """应用配置：从环境变量与后端目录 `.env` 读取。

    字段均为 pydantic-settings 自动映射的环境变量（小写字段名对应大写变量名）；
    环境变量优先级高于 `.env`，容器内通过 compose 的 env_file 注入。
    """

    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = ""
    redis_url: str = "redis://localhost:6379/0"

    # Development default only. Production must override via JWT_SECRET (>= 32 bytes).
    jwt_secret: str = "dev-only-insecure-secret-change-me-0123456789abcdef"
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 604800
    cookie_secure: bool = False
    sse_ticket_ttl_seconds: int = 60
    # 允许的前端来源，逗号分隔；用于 CORS 与 refresh/logout 来源校验。
    cors_origins: str = "http://localhost:5173"

    auto_advance_ms: int = 5000
    task_confirm_ttl_seconds: int = 86400
    reference_date: str = "2026-11-30"

    # 模拟退货面单配置；收件人、电话与地址只用于展示，不落库。
    waybill_carrier: str = "顺丰速运"
    waybill_recipient_name: str = "售后仓 · 王师傅"
    waybill_recipient_phone: str = "13800136688"
    waybill_return_address: str = "浙江省杭州市余杭区文一西路 969 号 3 号楼"

    demo_mode: bool = True
    demo_reset_token: str = ""

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_ms: int = 30000
    intent_confidence_threshold: float = 0.5


@lru_cache
def get_settings() -> Settings:
    """返回进程内缓存的配置实例。

    返回:
        Settings: 从环境变量与后端目录 `.env` 解析出的配置对象；同一进程内只构建一次。
    """
    return Settings()
