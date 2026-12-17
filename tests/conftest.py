from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import DEMO_STAFF_ACCOUNTS, issue_staff_jwt
from app.database import init_db
from app.main import _DEMO_RECEIVER_SEEN_KEYS, app
from app.seed import seed_demo_data


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_file = tmp_path / "test_workbench.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("REQUIRE_POSTGRES", "false")
    monkeypatch.setenv("OUTBOX_WORKER_ENABLED", "false")
    monkeypatch.setenv("AUTO_SEED_DEMO", "true")
    monkeypatch.setenv("STAFF_JWT_SECRET", "test-workbench-jwt-secret")
    monkeypatch.setenv("WEBHOOK_HMAC_SECRET", "test-workbench-hmac-secret")

    _DEMO_RECEIVER_SEEN_KEYS.clear()
    init_db(f"sqlite:///{db_file}")
    with TestClient(app) as tc:
        yield tc


@pytest.fixture()
def auth_headers(client: TestClient) -> dict[str, str]:
    user = DEMO_STAFF_ACCOUNTS["recruiter_zhang"][1]
    token = issue_staff_jwt(user)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def seeded_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "unit_workbench.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("REQUIRE_POSTGRES", "false")
    monkeypatch.setenv("STAFF_JWT_SECRET", "test-workbench-jwt-secret")
    monkeypatch.setenv("WEBHOOK_HMAC_SECRET", "test-workbench-hmac-secret")
    init_db(f"sqlite:///{db_file}")
    from app.database import get_session_factory

    db = get_session_factory()()
    seed_demo_data(db)
    try:
        yield db
    finally:
        db.close()
