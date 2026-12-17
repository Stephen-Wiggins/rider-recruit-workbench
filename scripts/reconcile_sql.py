#!/usr/bin/env python3
"""Independent SQL reconciliation script for AC1 & AC3:
Verifies deduplicated lead counts, recruiter assignment rules, zero-oversell booking quotas,
and vault audit integrity by comparing raw SQL queries directly against API responses.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.auth import StaffUser, issue_staff_jwt  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.services.outbox_service import CONTRACT_V1_EVENTS  # noqa: E402


def _api_get(base_url: str, path: str, token: str) -> Any:
    url = f"{base_url.rstrip('/')}{path}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _bootstrap_local_dataset(database_url: str) -> None:
    """Populate a fresh local database with demo stations + 100 synthetic CSV leads (80 unique + 20 dup)."""
    from fastapi.testclient import TestClient

    from app.auth import DEMO_STAFF_ACCOUNTS
    from app.database import init_db
    from app.main import app
    from app.seed import seed_demo_data

    init_db(database_url)
    from app.database import get_session_factory

    db = get_session_factory()()
    try:
        seed_demo_data(db)
    finally:
        db.close()

    token = issue_staff_jwt(DEMO_STAFF_ACCOUNTS["recruiter_zhang"][1])
    headers = {"Authorization": f"Bearer {token}"}
    csv_path = ROOT / "docs" / "fixtures" / "leads_100_synthetic.csv"
    with TestClient(app) as tc:
        r = tc.post(
            "/api/v1/leads/import",
            headers=headers,
            data={"rule_mode": "auto"},
            files={"file": ("leads_100_synthetic.csv", csv_path.read_bytes(), "text/csv")},
        )
        assert r.status_code == 200, r.text
        summary = r.json()
        assert summary["total_rows"] == 100
        assert summary["imported_count"] == 80
        assert summary["duplicate_count"] == 20


def reconcile(database_url: str, api_base_url: str = "") -> dict[str, Any]:
    cfg = load_settings()
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    eng = create_engine(database_url, connect_args=connect_args)

    auditor = StaffUser(
        user_id="sql_reconciler",
        username="sql_reconciler",
        name="SQL对账审计员",
        employee_no="EMP-AUDIT",
        role="auditor",
    )
    token = issue_staff_jwt(auditor, secret=cfg.staff_jwt_secret)

    with eng.connect() as conn:
        cand_counts = conn.execute(
            text(
                """
                SELECT
                    COUNT(*) AS total_candidates,
                    COUNT(DISTINCT phone_token) AS unique_phone_tokens
                FROM candidates
                """
            )
        ).fetchone()
        assert cand_counts is not None
        sql_total_candidates = int(cand_counts[0] or 0)
        sql_unique_phones = int(cand_counts[1] or 0)

        recruiter_rows = conn.execute(
            text(
                """
                SELECT assigned_recruiter_id, COUNT(*) AS cnt
                FROM candidates
                GROUP BY assigned_recruiter_id
                ORDER BY assigned_recruiter_id
                """
            )
        ).fetchall()
        sql_by_recruiter = {str(r[0]): int(r[1]) for r in recruiter_rows}

        rule_rows = conn.execute(
            text(
                """
                SELECT assignment_rule, COUNT(*) AS cnt
                FROM candidates
                GROUP BY assignment_rule
                ORDER BY assignment_rule
                """
            )
        ).fetchall()
        sql_by_rule = {str(r[0]): int(r[1]) for r in rule_rows}

        station_rows = conn.execute(
            text(
                """
                SELECT
                    s.id,
                    s.open_quota,
                    s.total_quota,
                    COUNT(b.id) AS active_booked
                FROM stations s
                LEFT JOIN bookings b
                    ON b.station_id = s.id AND b.status = 'booked'
                GROUP BY s.id, s.open_quota, s.total_quota
                ORDER BY s.id
                """
            )
        ).fetchall()

        bad_detok = conn.execute(
            text(
                """
                SELECT COUNT(*)
                FROM vault_audit_logs
                WHERE action = 'detokenize' AND LENGTH(TRIM(reason)) < 2
                """
            )
        ).scalar_one()

        event_types = [
            str(r[0])
            for r in conn.execute(text("SELECT DISTINCT event_type FROM outbox_events")).fetchall()
        ]

    # Assert SQL invariants
    assert sql_total_candidates > 0, "No candidates found in database"
    assert sql_total_candidates == sql_unique_phones, (
        f"Duplicate phone_token detected! total={sql_total_candidates}, distinct={sql_unique_phones}"
    )
    assert int(bad_detok or 0) == 0, f"Found {bad_detok} detokenize audit rows without valid reason"
    unknown_events = set(event_types) - set(CONTRACT_V1_EVENTS)
    assert not unknown_events, f"Non-Contract-v1 event types found in outbox: {unknown_events}"

    sql_station_map: dict[str, dict[str, int]] = {}
    for sid, open_q, total_q, active_b in station_rows:
        oq, tq, ab = int(open_q), int(total_q), int(active_b)
        assert oq >= 0, f"Station {sid} oversold! open_quota={oq}"
        assert ab <= tq, f"Station {sid} active_booked ({ab}) > total_quota ({tq})"
        if str(sid).startswith("ST-STRESS-") or str(sid).startswith("ST-CONC-"):
            assert oq == 0, f"Stress station {sid} expected open_quota=0, got {oq}"
            assert ab == tq, f"Stress station {sid} expected active_booked={tq}, got {ab}"
        sql_station_map[str(sid)] = {"open_quota": oq, "total_quota": tq, "active_booked": ab}

    # Fetch API data and cross-check every metric against raw SQL
    if api_base_url:
        api_cands = _api_get(api_base_url, "/api/v1/candidates?limit=200&offset=0", token)
        api_stations = _api_get(api_base_url, "/api/v1/stations", token)
        api_bookings = _api_get(api_base_url, "/api/v1/bookings?status=booked", token)
    else:
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as tc:
            headers = {"Authorization": f"Bearer {token}"}
            r1 = tc.get("/api/v1/candidates?limit=200&offset=0", headers=headers)
            assert r1.status_code == 200, r1.text
            api_cands = r1.json()
            r2 = tc.get("/api/v1/stations", headers=headers)
            assert r2.status_code == 200, r2.text
            api_stations = r2.json()
            r3 = tc.get("/api/v1/bookings?status=booked", headers=headers)
            assert r3.status_code == 200, r3.text
            api_bookings = r3.json()

    assert api_cands["total"] == sql_total_candidates, (
        f"Candidate count mismatch: api={api_cands['total']} vs sql={sql_total_candidates}"
    )

    # Verify recruiter distribution matches SQL if all rows fit in page
    if api_cands["total"] <= len(api_cands["items"]):
        api_by_rec: dict[str, int] = {}
        for item in api_cands["items"]:
            rid = str(item["assigned_recruiter_id"])
            api_by_rec[rid] = api_by_rec.get(rid, 0) + 1
        assert api_by_rec == sql_by_recruiter, (
            f"Recruiter breakdown mismatch: api={api_by_rec} vs sql={sql_by_recruiter}"
        )

    api_booked_by_station: dict[str, int] = {}
    for bk in api_bookings:
        sid = str(bk["station_id"])
        api_booked_by_station[sid] = api_booked_by_station.get(sid, 0) + 1

    for st in api_stations:
        sid = str(st["id"])
        assert sid in sql_station_map, f"API station {sid} missing from SQL"
        assert int(st["open_quota"]) == sql_station_map[sid]["open_quota"], f"Quota mismatch on {sid}"
        assert api_booked_by_station.get(sid, 0) == sql_station_map[sid]["active_booked"], (
            f"Booked count mismatch on {sid}: api={api_booked_by_station.get(sid, 0)} vs sql={sql_station_map[sid]['active_booked']}"
        )

    return {
        "status": "RECONCILED_EXACT_MATCH",
        "sql_total_candidates": sql_total_candidates,
        "sql_unique_phone_tokens": sql_unique_phones,
        "sql_by_recruiter": sql_by_recruiter,
        "sql_by_assignment_rule": sql_by_rule,
        "stations_verified": len(sql_station_map),
        "active_bookings_verified": sum(v["active_booked"] for v in sql_station_map.values()),
        "contract_v1_event_types": sorted(event_types),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Independent SQL reconciliation for Rider Recruit Workbench.")
    parser.add_argument("--database-url", default=load_settings().database_url)
    parser.add_argument("--api-base-url", default="")
    parser.add_argument("--bootstrap-local", action="store_true")
    args = parser.parse_args()

    if args.bootstrap_local:
        _bootstrap_local_dataset(args.database_url)

    report = reconcile(args.database_url, args.api_base_url)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
