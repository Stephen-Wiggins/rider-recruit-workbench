from __future__ import annotations

import os
from dataclasses import dataclass


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    app_env: str = os.getenv("APP_ENV", "dev")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./workbench_dev.db")
    require_postgres: bool = _as_bool(os.getenv("REQUIRE_POSTGRES"), False)
    redis_url: str = os.getenv("REDIS_URL", "")
    staff_jwt_secret: str = os.getenv("STAFF_JWT_SECRET", "demo-workbench-jwt-hs256-secret")
    jwt_ttl_seconds: int = int(os.getenv("JWT_TTL_SECONDS", "43200"))
    webhook_hmac_secret: str = os.getenv("WEBHOOK_HMAC_SECRET", "demo-contract-v1-hmac-secret")
    llm_base_url: str = os.getenv("LLM_BASE_URL", "http://mock-llm.local/v1")
    llm_model: str = os.getenv("LLM_MODEL", "mock-qwen-2.5-72b")
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    outbox_worker_enabled: bool = _as_bool(os.getenv("OUTBOX_WORKER_ENABLED"), False)
    outbox_poll_interval_sec: float = float(os.getenv("OUTBOX_POLL_INTERVAL_SEC", "2.0"))
    auto_seed_demo: bool = _as_bool(os.getenv("AUTO_SEED_DEMO"), True)


def load_settings() -> Settings:
    return Settings(
        app_env=os.getenv("APP_ENV", "dev"),
        database_url=os.getenv("DATABASE_URL", "sqlite:///./workbench_dev.db"),
        require_postgres=_as_bool(os.getenv("REQUIRE_POSTGRES"), False),
        redis_url=os.getenv("REDIS_URL", ""),
        staff_jwt_secret=os.getenv("STAFF_JWT_SECRET", "demo-workbench-jwt-hs256-secret"),
        jwt_ttl_seconds=int(os.getenv("JWT_TTL_SECONDS", "43200")),
        webhook_hmac_secret=os.getenv("WEBHOOK_HMAC_SECRET", "demo-contract-v1-hmac-secret"),
        llm_base_url=os.getenv("LLM_BASE_URL", "http://mock-llm.local/v1"),
        llm_model=os.getenv("LLM_MODEL", "mock-qwen-2.5-72b"),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        outbox_worker_enabled=_as_bool(os.getenv("OUTBOX_WORKER_ENABLED"), False),
        outbox_poll_interval_sec=float(os.getenv("OUTBOX_POLL_INTERVAL_SEC", "2.0")),
        auto_seed_demo=_as_bool(os.getenv("AUTO_SEED_DEMO"), True),
    )
