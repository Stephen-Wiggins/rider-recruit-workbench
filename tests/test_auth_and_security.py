from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import DEFAULT_JWT_SECRET, StaffUser, issue_staff_jwt
from app.database import init_db


def test_hs256_jwt_validation_and_scope_enforcement(client: TestClient) -> None:
    """Verify HS256 JWT validation (expired/tampered/alg-none) and per-endpoint scope RBAC."""
    readonly_user = StaffUser(
        user_id="aud_01",
        username="auditor_1",
        name="审计员",
        employee_no="EMP-AUD-1",
        role="auditor",
        scopes=("candidates:read", "stations:read"),
    )
    readonly_token = issue_staff_jwt(readonly_user)
    readonly_headers = {"Authorization": f"Bearer {readonly_token}"}

    # Read endpoints allowed with candidates:read / stations:read
    assert client.get("/api/v1/candidates", headers=readonly_headers).status_code == 200
    assert client.get("/api/v1/stations", headers=readonly_headers).status_code == 200

    # Write & detokenize endpoints forbidden (403 STAFF_SCOPE_FORBIDDEN)
    r_write = client.post(
        "/api/v1/candidates",
        headers=readonly_headers,
        json={"name": "越权测试", "phone": "13900880001"},
    )
    assert r_write.status_code == 403
    assert r_write.json()["code"] == "STAFF_SCOPE_FORBIDDEN"

    r_detok = client.post(
        "/api/v1/vault/detokenize",
        headers=readonly_headers,
        json={"token": "tok_ph_dummy", "reason": "越权测试理由"},
    )
    assert r_detok.status_code == 403
    assert r_detok.json()["code"] == "STAFF_SCOPE_FORBIDDEN"

    # Tampered signature -> 401
    parts = readonly_token.split(".")
    tampered = f"{parts[0]}.{parts[1]}.tamperedsig"
    assert client.get("/api/v1/candidates", headers={"Authorization": f"Bearer {tampered}"}).status_code == 401

    # Expired token -> 401
    expired = issue_staff_jwt(readonly_user, ttl_seconds=-10)
    assert client.get("/api/v1/candidates", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    # alg=none token -> 401
    none_hdr = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    assert client.get("/api/v1/candidates", headers={"Authorization": f"Bearer {none_hdr}.{parts[1]}."}).status_code == 401

    # Prefix-only demo token -> 401
    assert client.get("/api/v1/candidates", headers={"Authorization": "Bearer staff-demo-123"}).status_code == 401


def test_production_mode_disables_demo_login_and_default_secret(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """APP_ENV=production forbids demo account login and default JWT secret."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("STAFF_JWT_SECRET", "prod-strong-random-hs256-secret-key-2026")

    r_login = client.post("/api/v1/auth/login", json={"username": "recruiter_zhang", "password": "Demo@2026"})
    assert r_login.status_code == 403
    assert r_login.json()["code"] == "DEMO_AUTH_DISABLED"

    # Production JWT signed with configured strong secret still works on /auth/me and scoped endpoints
    prod_user = StaffUser(
        user_id="prod_rec_1",
        username="prod_rec",
        name="正式专员",
        employee_no="EMP-PROD-1",
        role="recruiter",
        scopes=("candidates:read",),
    )
    prod_jwt = issue_staff_jwt(prod_user, secret="prod-strong-random-hs256-secret-key-2026")
    r_me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {prod_jwt}"})
    assert r_me.status_code == 200
    assert r_me.json()["user_id"] == "prod_rec_1"

    # Production with default demo secret fails fast (500 STAFF_AUTH_MISCONFIGURED)
    monkeypatch.setenv("STAFF_JWT_SECRET", DEFAULT_JWT_SECRET)
    bad_prod = client.get("/api/v1/candidates", headers={"Authorization": f"Bearer {prod_jwt}"})
    assert bad_prod.status_code == 500
    assert bad_prod.json()["code"] == "STAFF_AUTH_MISCONFIGURED"


def test_require_postgres_rejects_sqlite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """REQUIRE_POSTGRES=true prevents silent SQLite fallback."""
    monkeypatch.setenv("REQUIRE_POSTGRES", "true")
    with pytest.raises(RuntimeError, match="REQUIRE_POSTGRES=true"):
        init_db(f"sqlite:///{tmp_path / 'should_fail.db'}")
