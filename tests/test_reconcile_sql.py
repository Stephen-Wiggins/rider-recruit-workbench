from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.auth import StaffUser, issue_staff_jwt
from scripts.generate_leads_100 import build_100_synthetic_rows
from scripts.reconcile_sql import reconcile


def _seed_100_leads(client: TestClient, auth_headers: dict[str, str]) -> None:
    rows = build_100_synthetic_rows(phone_prefix="1390077")
    resp = client.post(
        "/api/v1/leads/import/json",
        headers=auth_headers,
        json={"rule_mode": "auto", "leads": rows},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["imported_count"] == 80


def test_reconcile_sql_paginated_full_match(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reconciler paginates across multiple pages and matches SQL exact counts and station set."""
    _seed_100_leads(client, auth_headers)
    # Use the active sqlite DB configured by client fixture
    import os

    db_url = os.environ["DATABASE_URL"]
    auditor_token = issue_staff_jwt(
        StaffUser(
            user_id="aud_recon",
            username="aud_recon",
            name="审计员",
            employee_no="EMP-AUD",
            role="auditor",
        )
    )
    hdrs = {"Authorization": f"Bearer {auditor_token}"}

    def _fetch(path: str) -> Any:
        r = client.get(path, headers=hdrs)
        assert r.status_code == 200, r.text
        return r.json()

    report = reconcile(db_url, page_limit=25, fetch_json=_fetch)
    assert report["status"] == "RECONCILED_EXACT_MATCH"
    assert report["sql_total_candidates"] == 88
    assert report["sql_unique_phone_tokens"] == 88
    assert report["stations_verified"] == 5


def test_reconcile_sql_fails_on_missing_or_duplicate_station(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    """Reconciler must fail when API omits a station or returns duplicate station IDs."""
    import os

    db_url = os.environ["DATABASE_URL"]
    auditor_token = issue_staff_jwt(
        StaffUser(
            user_id="aud_recon",
            username="aud_recon",
            name="审计员",
            employee_no="EMP-AUD",
            role="auditor",
        )
    )
    hdrs = {"Authorization": f"Bearer {auditor_token}"}

    def _fetch_missing_station(path: str) -> Any:
        r = client.get(path, headers=hdrs)
        assert r.status_code == 200, r.text
        data = r.json()
        if path == "/api/v1/stations":
            return data[:-1]
        return data

    with pytest.raises(AssertionError, match="Station ID set mismatch"):
        reconcile(db_url, fetch_json=_fetch_missing_station)

    def _fetch_duplicate_station(path: str) -> Any:
        r = client.get(path, headers=hdrs)
        assert r.status_code == 200, r.text
        data = r.json()
        if path == "/api/v1/stations":
            return [*data, dict(data[0])]
        return data

    with pytest.raises(AssertionError, match="Duplicate station IDs"):
        reconcile(db_url, fetch_json=_fetch_duplicate_station)


def test_reconcile_sql_fails_on_cross_page_recruiter_mismatch(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    """Reconciler must detect recruiter distribution mismatches on later pages when paginating."""
    import os

    _seed_100_leads(client, auth_headers)
    db_url = os.environ["DATABASE_URL"]
    auditor_token = issue_staff_jwt(
        StaffUser(
            user_id="aud_recon",
            username="aud_recon",
            name="审计员",
            employee_no="EMP-AUD",
            role="auditor",
        )
    )
    hdrs = {"Authorization": f"Bearer {auditor_token}"}

    def _fetch_corrupt_page2(path: str) -> Any:
        r = client.get(path, headers=hdrs)
        assert r.status_code == 200, r.text
        data = r.json()
        if path.startswith("/api/v1/candidates") and "offset=25" in path:
            data["items"][0]["assigned_recruiter_id"] = "rec_tampered"
        return data

    with pytest.raises(AssertionError, match="Recruiter breakdown mismatch"):
        reconcile(db_url, page_limit=25, fetch_json=_fetch_corrupt_page2)
