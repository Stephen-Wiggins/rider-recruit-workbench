from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from datetime import UTC, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import load_settings
from app.models import OutboxEvent, WebhookDelivery, WebhookSubscription, utcnow

CONTRACT_V1_EVENTS = frozenset({
    "candidate.created",
    "candidate.updated",
    "candidate.completed",
    "booking.created",
    "booking.cancelled",
    "handoff.requested",
})

# Callable signature: (url, raw_body, headers, timeout_sec) -> (http_status, response_text)
WebhookSender = Callable[[str, bytes, dict[str, str], float], tuple[int, str]]


def sign_webhook_payload(secret: str, timestamp: str, raw_body: bytes) -> str:
    msg = timestamp.encode("ascii") + b"." + raw_body
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(secret: str, timestamp: str, raw_body: bytes, signature: str) -> bool:
    expected = sign_webhook_payload(secret, timestamp, raw_body)
    return hmac.compare_digest(expected, signature)


def _stdlib_http_post(url: str, raw_body: bytes, headers: dict[str, str], timeout_sec: float) -> tuple[int, str]:
    req = urllib.request.Request(url, data=raw_body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")[:500]
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500] if exc.fp else str(exc)
        return int(exc.code), body


def emit_event(
    db: Session,
    event_type: str,
    aggregate_type: str,
    aggregate_id: str,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
) -> OutboxEvent:
    """Write an outbox event inside the caller's active database transaction."""
    ev_id = str(uuid.uuid4())
    idem_key = idempotency_key or f"{event_type}:{aggregate_id}:{ev_id}"
    envelope = {
        "event_id": ev_id,
        "event_type": event_type,
        "idempotency_key": idem_key,
        "occurred_at": utcnow().isoformat(),
        "aggregate_type": aggregate_type,
        "aggregate_id": aggregate_id,
        "data": payload,
    }
    ev = OutboxEvent(
        id=ev_id,
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        idempotency_key=idem_key,
        payload_json=json.dumps(envelope, ensure_ascii=False, separators=(",", ":")),
        status="pending",
        attempts=0,
        max_attempts=5,
        next_retry_at=utcnow(),
    )
    db.add(ev)
    db.flush()
    return ev


def _matches_subscription(sub: WebhookSubscription, event_type: str) -> bool:
    raw = [x.strip() for x in (sub.events_csv or "*").split(",") if x.strip()]
    return "*" in raw or event_type in raw


def dispatch_pending_events(
    db: Session,
    *,
    limit: int = 50,
    ignore_schedule: bool = False,
    sender: WebhookSender | None = None,
    timeout_sec: float = 5.0,
) -> dict[str, int]:
    """Deliver pending/failed outbox events to active webhook subscriptions with HMAC-SHA256 & backoff."""
    now = utcnow()
    stmt = (
        select(OutboxEvent)
        .where(OutboxEvent.status.in_(["pending", "failed"]))
        .order_by(OutboxEvent.created_at.asc())
        .limit(limit)
    )
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    events = list(db.scalars(stmt).all())
    subs = list(db.scalars(select(WebhookSubscription).where(WebhookSubscription.active.is_(True))).all())

    stats = {"processed": 0, "delivered": 0, "failed": 0, "dead_letter": 0, "skipped_backoff": 0}
    if not events:
        return stats

    post_fn = sender or _stdlib_http_post
    for ev in events:
        next_at = ev.next_retry_at
        if next_at.tzinfo is None:
            next_at = next_at.replace(tzinfo=UTC)
        if not ignore_schedule and next_at > now:
            stats["skipped_backoff"] += 1
            continue

        matching_subs = [s for s in subs if _matches_subscription(s, ev.event_type)]
        stats["processed"] += 1
        if not matching_subs:
            ev.status = "delivered"
            ev.delivered_at = utcnow()
            stats["delivered"] += 1
            continue

        ev.attempts += 1
        raw_body = ev.payload_json.encode("utf-8")
        ts = str(int(time.time()))
        all_ok = True
        last_err: str | None = None

        for sub in matching_subs:
            secret = sub.secret or load_settings().webhook_hmac_secret
            sig = sign_webhook_payload(secret, ts, raw_body)
            headers = {
                "Content-Type": "application/json",
                "X-Webhook-Event": ev.event_type,
                "X-Webhook-Timestamp": ts,
                "X-Webhook-Signature": sig,
                "X-Idempotency-Key": ev.idempotency_key,
            }
            http_status: int | None = None
            resp_text: str | None = None
            ok = False
            try:
                http_status, resp_text = post_fn(sub.target_url, raw_body, headers, timeout_sec)
                ok = 200 <= http_status < 300
                if not ok:
                    last_err = f"HTTP {http_status}: {resp_text}"
            except Exception as exc:
                last_err = str(exc)[:500]
                resp_text = last_err
                ok = False

            db.add(
                WebhookDelivery(
                    event_id=ev.id,
                    subscription_id=sub.id,
                    attempt_no=ev.attempts,
                    idempotency_key=ev.idempotency_key,
                    signature=sig,
                    http_status=http_status,
                    response_body=resp_text,
                    succeeded=ok,
                )
            )
            if not ok:
                all_ok = False

        if all_ok:
            ev.status = "delivered"
            ev.delivered_at = utcnow()
            ev.last_error = None
            stats["delivered"] += 1
        elif ev.attempts >= ev.max_attempts:
            ev.status = "dead_letter"
            ev.last_error = last_err
            stats["dead_letter"] += 1
        else:
            ev.status = "failed"
            ev.last_error = last_err
            backoff_sec = min(60, 2 ** ev.attempts)
            ev.next_retry_at = utcnow() + timedelta(seconds=backoff_sec)
            stats["failed"] += 1

    db.commit()
    return stats
