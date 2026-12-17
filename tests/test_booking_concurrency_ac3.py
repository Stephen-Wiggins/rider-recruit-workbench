from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.database import get_session_factory
from app.services.booking_service import QuotaExhaustedError, create_booking_atomic


def _create_complete_candidate(client: TestClient, auth_headers: dict[str, str], phone: str, name: str) -> str:
    r = client.post(
        "/api/v1/candidates",
        headers=auth_headers,
        json={
            "name": name,
            "phone": phone,
            "birth_ym": "1995-05",
            "area_text": "浦东新区张江镇",
            "job_type": "fulltime",
            "has_ebike": True,
            "start_text": "明天",
            "source_channel": "booking_test",
        },
    )
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    assert client.post(f"/api/v1/candidates/{cid}/status", headers=auth_headers, json={"target_status": "collecting"}).status_code == 200
    assert client.post(f"/api/v1/candidates/{cid}/status", headers=auth_headers, json={"target_status": "complete"}).status_code == 200
    return cid


def test_station_recommendation_reschedule_and_cancel(client: TestClient, auth_headers: dict[str, str]) -> None:
    """Station Haversine recommendation + booking + cross-station reschedule + cancel quota restoration."""
    # Set ST-PD-01 open_quota = 0 and verify it sorts behind stations with open_quota > 0
    assert client.patch("/api/v1/stations/ST-PD-01/quota", headers=auth_headers, json={"open_quota": 0}).status_code == 200
    rec = client.get("/api/v1/stations/recommend?lat=31.2047&lng=121.5986&area=浦东").json()
    assert len(rec) >= 3
    assert rec[0]["id"] == "ST-PD-02"  # ST-PD-01 has 0 quota so ST-PD-02 (nearby Pudong with quota) wins
    assert rec[-1]["id"] == "ST-PD-01"
    assert len(rec[0]["available_slots"]) >= 1

    # Restore ST-PD-01 quota to 3 and ST-PD-02 quota to 5
    client.patch("/api/v1/stations/ST-PD-01/quota", headers=auth_headers, json={"open_quota": 3})
    client.patch("/api/v1/stations/ST-PD-02/quota", headers=auth_headers, json={"open_quota": 5})

    cid = _create_complete_candidate(client, auth_headers, "13900330001", "预约流程骑手")
    slot1 = (datetime.now(UTC) + timedelta(days=1)).replace(minute=0, second=0, microsecond=0).isoformat()
    slot2 = (datetime.now(UTC) + timedelta(days=2)).replace(minute=0, second=0, microsecond=0).isoformat()

    # Book at ST-PD-01 -> quota 3 -> 2
    bk = client.post(
        "/api/v1/bookings",
        headers=auth_headers,
        json={"candidate_id": cid, "station_id": "ST-PD-01", "slot_start": slot1},
    )
    assert bk.status_code == 201, bk.text
    bid = bk.json()["id"]
    sts = {s["id"]: s["open_quota"] for s in client.get("/api/v1/stations", headers=auth_headers).json()}
    assert sts["ST-PD-01"] == 2
    assert sts["ST-PD-02"] == 5

    # Cross-station reschedule to ST-PD-02 -> ST-PD-01 restored to 3, ST-PD-02 decremented to 4
    rs = client.patch(
        f"/api/v1/bookings/{bid}/reschedule",
        headers=auth_headers,
        json={"slot_start": slot2, "station_id": "ST-PD-02", "notes": "改约金桥站"},
    )
    assert rs.status_code == 200, rs.text
    sts = {s["id"]: s["open_quota"] for s in client.get("/api/v1/stations", headers=auth_headers).json()}
    assert sts["ST-PD-01"] == 3
    assert sts["ST-PD-02"] == 4

    # Cancel booking -> ST-PD-02 restored to 5; second cancel returns 409 (no double-restore!)
    cn = client.post(f"/api/v1/bookings/{bid}/cancel?reason=求职者临时有事", headers=auth_headers)
    assert cn.status_code == 200
    assert cn.json()["status"] == "cancelled"
    sts = {s["id"]: s["open_quota"] for s in client.get("/api/v1/stations", headers=auth_headers).json()}
    assert sts["ST-PD-02"] == 5
    cn2 = client.post(f"/api/v1/bookings/{bid}/cancel", headers=auth_headers)
    assert cn2.status_code == 409
    sts = {s["id"]: s["open_quota"] for s in client.get("/api/v1/stations", headers=auth_headers).json()}
    assert sts["ST-PD-02"] == 5


def test_50_concurrent_bookings_for_last_5_seats_no_oversell(client: TestClient, auth_headers: dict[str, str]) -> None:
    """AC3: 50 concurrent booking attempts racing for 5 seats -> exactly 5 succeed, 45 rejected, quota == 0."""
    station_id = "ST-CONC-5"
    slot_dt = (datetime.now(UTC) + timedelta(days=3)).replace(minute=0, second=0, microsecond=0)

    r_st = client.post(
        "/api/v1/stations",
        headers=auth_headers,
        json={
            "id": station_id,
            "name": "并发抢座测试站",
            "district": "浦东新区",
            "address": "测试路 5 号",
            "lat": 31.21,
            "lng": 121.60,
            "open_quota": 5,
            "available_slots": [slot_dt.isoformat()],
        },
    )
    assert r_st.status_code == 201

    candidate_ids = [
        _create_complete_candidate(client, auth_headers, f"1390050{i:04d}", f"并发骑手{i:02d}")
        for i in range(50)
    ]

    session_factory = get_session_factory()

    def attempt(cid: str) -> str:
        db = session_factory()
        try:
            create_booking_atomic(
                db,
                candidate_id=cid,
                station_id=station_id,
                slot_start=slot_dt,
                notes="AC3 50x5",
                operator_id="rec_001",
            )
            return "SUCCESS"
        except QuotaExhaustedError:
            return "QUOTA_EXHAUSTED"
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=25) as pool:
        outcomes = list(pool.map(attempt, candidate_ids))

    assert outcomes.count("SUCCESS") == 5, outcomes
    assert outcomes.count("QUOTA_EXHAUSTED") == 45, outcomes

    sts = {s["id"]: s["open_quota"] for s in client.get("/api/v1/stations", headers=auth_headers).json()}
    assert sts[station_id] == 0

    booked = client.get(f"/api/v1/bookings?station_id={station_id}&status=booked", headers=auth_headers).json()
    assert len(booked) == 5
