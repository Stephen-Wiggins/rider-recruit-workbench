from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.database import get_session_factory
from app.models import OutboxEvent, WebhookSubscription
from app.services.outbox_service import dispatch_pending_events, sign_webhook_payload, verify_webhook_signature


def test_outbox_events_hmac_retry_and_idempotency(client: TestClient, auth_headers: dict[str, str]) -> None:
    """AC4: State changes emit outbox events; webhook signs with HMAC-SHA256, retries on failure, and is idempotent."""
    db = get_session_factory()()
    db.execute(delete(OutboxEvent))
    db.execute(delete(WebhookSubscription))
    db.commit()
    db.close()

    secret = "ac4-test-hmac-secret-2026"
    sub = client.post(
        "/api/v1/webhooks/subscriptions",
        headers=auth_headers,
        json={"name": "AC4 Mock Receiver", "target_url": "https://receiver.local/hook", "secret": secret, "events": ["*"]},
    )
    assert sub.status_code == 201

    # Trigger all 6 Contract v1 events
    c = client.post(
        "/api/v1/candidates",
        headers=auth_headers,
        json={"name": "事件流骑手", "phone": "13900440001", "area_text": "浦东张江", "source_channel": "ac4_test"},
    ).json()
    cid = c["id"]
    client.post(f"/api/v1/candidates/{cid}/status", headers=auth_headers, json={"target_status": "collecting"})
    client.post(f"/api/v1/candidates/{cid}/status", headers=auth_headers, json={"target_status": "complete"})
    slot = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    bk = client.post(
        "/api/v1/bookings",
        headers=auth_headers,
        json={"candidate_id": cid, "station_id": "ST-PD-01", "slot_start": slot},
    ).json()
    client.post(f"/api/v1/bookings/{bk['id']}/cancel?reason=改期重约", headers=auth_headers)
    client.post(f"/api/v1/candidates/{cid}/status", headers=auth_headers, json={"target_status": "handoff", "reason": "人工跟进"})

    events = client.get("/api/v1/outbox/events?limit=50", headers=auth_headers).json()
    emitted_types = {e["event_type"] for e in events}
    expected_all_6 = {
        "candidate.created",
        "candidate.updated",
        "candidate.completed",
        "booking.created",
        "booking.cancelled",
        "handoff.requested",
    }
    assert expected_all_6.issubset(emitted_types), emitted_types

    attempt_counter: dict[str, int] = {}
    processed_keys: set[str] = set()
    verified_signatures = 0

    def mock_sender(_url: str, raw_body: bytes, headers: dict[str, str], _timeout: float) -> tuple[int, str]:
        nonlocal verified_signatures
        ts = headers.get("X-Webhook-Timestamp", "")
        sig = headers.get("X-Webhook-Signature", "")
        idem = headers.get("X-Idempotency-Key", "")
        assert ts and sig and idem
        assert verify_webhook_signature(secret, ts, raw_body, sig), "HMAC-SHA256 verification failed!"
        verified_signatures += 1

        attempt_counter[idem] = attempt_counter.get(idem, 0) + 1
        if attempt_counter[idem] <= 2:
            return 500, '{"error":"transient downstream error"}'
        if idem in processed_keys:
            return 200, '{"ok":true,"deduplicated":true}'
        processed_keys.add(idem)
        return 200, '{"ok":true,"deduplicated":false}'

    db = get_session_factory()()
    try:
        # Attempt 1 -> fail with 500
        s1 = dispatch_pending_events(db, ignore_schedule=True, sender=mock_sender)
        assert s1["failed"] == len(events) and s1["delivered"] == 0

        # Attempt 2 -> fail with 500
        s2 = dispatch_pending_events(db, ignore_schedule=True, sender=mock_sender)
        assert s2["failed"] == len(events) and s2["delivered"] == 0

        # Attempt 3 -> succeed with 200
        s3 = dispatch_pending_events(db, ignore_schedule=True, sender=mock_sender)
        assert s3["delivered"] == len(events) and s3["failed"] == 0
    finally:
        db.close()

    assert verified_signatures == len(events) * 3
    assert len(processed_keys) == len(events)

    # Verify demo-receiver endpoint signature validation & duplicate delivery idempotency
    sample_ev = events[0]
    raw_body = json.dumps(sample_ev["payload"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ts_str = "1797400000"
    good_sig = sign_webhook_payload("test-workbench-hmac-secret", ts_str, raw_body)

    bad_resp = client.post(
        "/api/v1/webhooks/demo-receiver",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": ts_str,
            "X-Webhook-Signature": "sha256=deadbeef",
            "X-Idempotency-Key": sample_ev["idempotency_key"],
        },
    )
    assert bad_resp.status_code == 401
    assert bad_resp.json()["code"] == "INVALID_WEBHOOK_SIGNATURE"

    ok1 = client.post(
        "/api/v1/webhooks/demo-receiver",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": ts_str,
            "X-Webhook-Signature": good_sig,
            "X-Idempotency-Key": sample_ev["idempotency_key"],
        },
    )
    assert ok1.status_code == 200 and ok1.json()["deduplicated"] is False

    ok2 = client.post(
        "/api/v1/webhooks/demo-receiver",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": ts_str,
            "X-Webhook-Signature": good_sig,
            "X-Idempotency-Key": sample_ev["idempotency_key"],
        },
    )
    assert ok2.status_code == 200 and ok2.json()["deduplicated"] is True
