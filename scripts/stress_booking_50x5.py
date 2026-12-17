#!/usr/bin/env python3
"""AC3 Stress Test: 50 concurrent booking requests competing for the last 5 seats on one station.

Uses Python stdlib urllib + ThreadPoolExecutor + threading.Barrier so it runs both locally
and directly inside the production Docker Compose container (zero extra dependencies).

Asserts:
- Exactly 5 HTTP 201 Created responses
- Exactly 45 HTTP 409 Conflict (QUOTA_EXHAUSTED) responses
- Final station open_quota == 0 (zero overselling)
- Exactly 5 active bookings persisted for the stress station
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            body = json.loads(raw) if raw else {"detail": str(exc)}
        except Exception:
            body = {"raw": raw}
        return int(exc.code), body


def run_stress(api_base: str, username: str, password: str, concurrency: int, quota: int) -> dict[str, object]:
    base = api_base.rstrip("/")
    st, login = _http_json("POST", f"{base}/api/v1/auth/login", {"username": username, "password": password})
    assert st == 200, f"Login failed ({st}): {login}"
    headers = {"Authorization": f"Bearer {login['access_token']}"}

    station_id = f"ST-STRESS-{uuid.uuid4().hex[:8].upper()}"
    slot_start = (datetime.now(UTC) + timedelta(days=2)).replace(minute=0, second=0, microsecond=0).isoformat()
    st, st_body = _http_json(
        "POST",
        f"{base}/api/v1/stations",
        {
            "id": station_id,
            "name": f"并发压测站点 {station_id}",
            "district": "浦东新区",
            "address": "压测合成地址 1 号",
            "lat": 31.2100,
            "lng": 121.6000,
            "open_quota": quota,
            "owner_recruiter_id": "rec_001",
            "available_slots": [slot_start],
        },
        headers,
    )
    assert st == 201, f"Create station failed ({st}): {st_body}"

    run_tag = int(time.time()) % 10000
    candidate_ids: list[str] = []
    for i in range(concurrency):
        phone = f"139{run_tag:04d}{i:04d}"
        st, c_body = _http_json(
            "POST",
            f"{base}/api/v1/candidates",
            {
                "name": f"压测骑手{i:02d}",
                "phone": phone,
                "birth_ym": "1995-06",
                "area_text": "浦东新区张江镇",
                "job_type": "fulltime",
                "has_ebike": True,
                "start_text": "明天到岗",
                "health_cert": "holding",
                "source_channel": "stress_test",
                "station_id": station_id,
            },
            headers,
        )
        assert st == 201, f"Create candidate {i} failed ({st}): {c_body}"
        cid = c_body["id"]
        st1, b1 = _http_json("POST", f"{base}/api/v1/candidates/{cid}/status", {"target_status": "collecting"}, headers)
        assert st1 == 200, b1
        st2, b2 = _http_json("POST", f"{base}/api/v1/candidates/{cid}/status", {"target_status": "complete"}, headers)
        assert st2 == 200, b2
        candidate_ids.append(cid)

    barrier = threading.Barrier(concurrency)

    def fire_one(cid: str) -> tuple[int, str]:
        barrier.wait(timeout=15)
        code_http, body = _http_json(
            "POST",
            f"{base}/api/v1/bookings",
            {
                "candidate_id": cid,
                "station_id": station_id,
                "slot_start": slot_start,
                "notes": "AC3 50x5 concurrency stress",
            },
            headers,
        )
        err_code = body.get("code", "OK") if isinstance(body, dict) else "RAW"
        return code_http, str(err_code)

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(fire_one, candidate_ids))
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

    successes = sum(1 for code_http, _ in results if code_http == 201)
    conflicts = sum(1 for code_http, _ in results if code_http == 409)
    others = [(code_http, code_str) for code_http, code_str in results if code_http not in (201, 409)]

    _, stations_after = _http_json("GET", f"{base}/api/v1/stations", None, headers)
    st_after = next(s for s in stations_after if s["id"] == station_id)
    _, bookings_after = _http_json("GET", f"{base}/api/v1/bookings?station_id={station_id}&status=booked", None, headers)

    summary = {
        "station_id": station_id,
        "concurrency": concurrency,
        "initial_quota": quota,
        "http_201_created": successes,
        "http_409_conflict": conflicts,
        "unexpected_responses": others,
        "final_open_quota": st_after["open_quota"],
        "persisted_booked_rows": len(bookings_after),
        "elapsed_ms": elapsed_ms,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    assert successes == quota, f"Expected exactly {quota} successes, got {successes}"
    assert conflicts == concurrency - quota, f"Expected {concurrency - quota} conflicts, got {conflicts}"
    assert not others, f"Unexpected HTTP responses: {others}"
    assert st_after["open_quota"] == 0, f"Oversell detected! final_open_quota={st_after['open_quota']}"
    assert len(bookings_after) == quota, f"Persisted bookings mismatch: {len(bookings_after)} != {quota}"
    print(f"PASS: AC3 zero-oversell verified ({successes} won, {conflicts} rejected 409, final quota=0, {elapsed_ms}ms)")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="AC3 50-way concurrent booking stress test for last 5 seats.")
    parser.add_argument("--api-base", default="http://127.0.0.1:8000")
    parser.add_argument("--username", default="recruiter_zhang")
    parser.add_argument("--password", default="Demo@2026")
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--quota", type=int, default=5)
    args = parser.parse_args()

    run_stress(args.api_base, args.username, args.password, args.concurrency, args.quota)
    return 0


if __name__ == "__main__":
    sys.exit(main())
