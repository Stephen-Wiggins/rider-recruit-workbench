from __future__ import annotations

from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import load_settings


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def is_postgres_url(url: str) -> bool:
    return url.startswith("postgresql") or url.startswith("postgres://")


def build_engine(database_url: str) -> Engine:
    if database_url.startswith("sqlite"):
        kwargs: dict[str, Any] = {
            "connect_args": {"check_same_thread": False, "timeout": 30},
            "future": True,
        }
        if ":memory:" in database_url:
            kwargs["poolclass"] = StaticPool
        eng = create_engine(database_url, **kwargs)

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_conn: Any, _rec: Any) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            if ":memory:" not in database_url:
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA busy_timeout=30000")
            cur.close()

        return eng

    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=25,
        max_overflow=40,
        future=True,
    )


def init_db(database_url: str | None = None) -> Engine:
    global _engine, _session_factory
    cfg = load_settings()
    url = database_url or cfg.database_url
    if cfg.require_postgres and not is_postgres_url(url):
        raise RuntimeError(f"REQUIRE_POSTGRES=true but DATABASE_URL is not PostgreSQL: {url}")
    _engine = build_engine(url)
    _session_factory = sessionmaker(bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    import app.models  # noqa: F401

    Base.metadata.create_all(bind=_engine)
    return _engine


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        return init_db()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        init_db()
    assert _session_factory is not None
    return _session_factory


def get_db() -> Generator[Session, None, None]:
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()


def check_db_health() -> tuple[bool, bool]:
    eng = get_engine()
    is_pg = is_postgres_url(str(eng.url))
    with eng.connect() as conn:
        conn.execute(text("SELECT 1"))
    return True, is_pg


def check_redis_health() -> bool:
    cfg = load_settings()
    if not cfg.redis_url:
        return False
    try:
        import redis

        client = redis.from_url(cfg.redis_url, socket_connect_timeout=1, socket_timeout=1)
        return bool(client.ping())
    except Exception:
        return False
