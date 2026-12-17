from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_openapi_and_contract_v1_schema_compliance(client: TestClient, auth_headers: dict[str, str]) -> None:
    """AC7: Verify OpenAPI 3.1 schema, Contract v1 fields, error body {code, message}, and Task 1/5 mock endpoints."""
    schema = app.openapi()
    paths = schema.get("paths", {})

    required_paths = [
        "/api/v1/auth/login",
        "/api/v1/candidates",
        "/api/v1/candidates/{candidate_id}",
        "/api/v1/candidates/{candidate_id}/status",
        "/api/v1/leads/import",
        "/api/v1/leads/import/json",
        "/api/v1/stations",
        "/api/v1/stations/recommend",
        "/api/v1/bookings",
        "/api/v1/bookings/{booking_id}/reschedule",
        "/api/v1/bookings/{booking_id}/cancel",
        "/api/v1/outbox/events",
        "/api/v1/outbox/dispatch",
        "/api/v1/webhooks/subscriptions",
        "/api/v1/vault/tokenize",
        "/api/v1/vault/detokenize",
        "/api/v1/agent/sessions",
        "/api/v1/agent/sessions/{session_id}/messages",
    ]
    for p in required_paths:
        assert p in paths, f"Missing Contract v1 path in OpenAPI: {p}"

    # Verify CandidateOut schema contains ALL 18 Contract v1 fields
    cand_props = schema["components"]["schemas"]["CandidateOut"]["properties"]
    for f in (
        "id",
        "name_token",
        "phone_token",
        "birth_ym",
        "area_text",
        "job_type",
        "has_ebike",
        "start_text",
        "experience_text",
        "health_cert",
        "source_channel",
        "station_id",
        "status",
        "consent_version",
        "consent_at",
        "retention_until",
        "created_at",
        "updated_at",
    ):
        assert f in cand_props, f"Missing Contract v1 candidate field: {f}"

    # Verify Contract v1 error shape {code, message} on 401 and 404
    unauth = client.get("/api/v1/candidates")
    assert unauth.status_code == 401
    assert set(unauth.json().keys()) == {"code", "message"}

    not_found = client.get("/api/v1/candidates/nonexistent-id", headers=auth_headers)
    assert not_found.status_code == 404
    assert set(not_found.json().keys()) == {"code", "message"}

    # Verify Task 1 Agent mock endpoints conform to Contract v1
    s = client.post("/api/v1/agent/sessions", json={"source_channel": "contract_test"})
    assert s.status_code == 201
    sid = s.json()["session_id"]
    m = client.post(
        f"/api/v1/agent/sessions/{sid}/messages",
        json={"text": "我叫王小骑，13800138000，1998-05，浦东全职，有电动车，明天到岗"},
    )
    assert m.status_code == 200
    mj = m.json()
    assert set(mj.keys()) == {"reply", "quick_replies", "progress", "actions"}
    assert mj["progress"]["done"] == 7 and mj["progress"]["total"] == 7
    assert "show_stations" in mj["actions"]

    # Verify Task 5 Vault tokenize mock conforms to Contract v1
    vt = client.post("/api/v1/vault/tokenize", headers=auth_headers, json={"type": "phone", "value": "13800138000"})
    assert vt.status_code == 200
    assert vt.json()["token"].startswith("tok_ph_")
    assert vt.json()["masked"] == "138****8000"
