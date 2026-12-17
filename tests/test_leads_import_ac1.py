from __future__ import annotations

import csv
import io

from fastapi.testclient import TestClient
from openpyxl import Workbook

from scripts.generate_leads_100 import HEADERS, build_100_synthetic_rows


def _rows_to_csv_bytes(rows: list[dict[str, object]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=HEADERS)
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _rows_to_xlsx_bytes(rows: list[dict[str, object]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(HEADERS)
    for r in rows:
        ws.append([r[h] for h in HEADERS])
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def test_import_100_synthetic_csv_dedup_and_assignment_rules(client: TestClient, auth_headers: dict[str, str]) -> None:
    """AC1: Import 100 synthetic CSV leads (80 unique + 20 duplicates) -> 80 imported, 20 deduplicated, rules applied."""
    rows = build_100_synthetic_rows(phone_prefix="1390021")
    assert len(rows) == 100
    csv_bytes = _rows_to_csv_bytes(rows)

    resp = client.post(
        "/api/v1/leads/import",
        headers=auth_headers,
        data={"rule_mode": "auto"},
        files={"file": ("leads_100.csv", csv_bytes, "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    summary = resp.json()
    assert summary["total_rows"] == 100
    assert summary["imported_count"] == 80
    assert summary["duplicate_count"] == 20
    assert summary["invalid_count"] == 0
    assert sum(summary["assigned_breakdown"].values()) == 80
    # All 3 demo recruiters must receive leads via station / area / round_robin
    assert set(summary["assigned_breakdown"].keys()) == {"rec_001", "rec_002", "rec_003"}

    # Re-importing the exact same 100 rows must deduplicate 100/100 against DB phone_token
    resp2 = client.post(
        "/api/v1/leads/import",
        headers=auth_headers,
        data={"rule_mode": "auto"},
        files={"file": ("leads_100_repeat.csv", csv_bytes, "text/csv")},
    )
    assert resp2.status_code == 200
    s2 = resp2.json()
    assert s2["imported_count"] == 0
    assert s2["duplicate_count"] == 100


def test_import_100_synthetic_xlsx_and_explicit_rules(client: TestClient, auth_headers: dict[str, str]) -> None:
    """AC1: Excel (.xlsx) import + explicit by_station / by_area / round_robin assignment rules."""
    rows = build_100_synthetic_rows(phone_prefix="1390022")
    xlsx_bytes = _rows_to_xlsx_bytes(rows)

    resp = client.post(
        "/api/v1/leads/import",
        headers=auth_headers,
        data={"rule_mode": "round_robin"},
        files={
            "file": (
                "leads_100.xlsx",
                xlsx_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert resp.status_code == 200, resp.text
    s = resp.json()
    assert s["total_rows"] == 100
    assert s["imported_count"] == 80
    assert s["duplicate_count"] == 20
    # Round-robin over 3 recruiters for 80 leads => counts must be balanced (26 or 27 each)
    counts = sorted(s["assigned_breakdown"].values())
    assert counts == [26, 27, 27], counts

    # Verify explicit by_station and by_area via JSON batch endpoint
    json_resp = client.post(
        "/api/v1/leads/import/json",
        headers=auth_headers,
        json={
            "rule_mode": "by_station",
            "leads": [
                {"name": "测试站点分配", "phone": "13900990001", "station_id": "ST-XH-01"},
                {"name": "测试站点去重", "phone": "13900990001", "station_id": "ST-PD-01"},
            ],
        },
    )
    assert json_resp.status_code == 200
    js = json_resp.json()
    assert js["imported_count"] == 1
    assert js["duplicate_count"] == 1
    assert js["assigned_breakdown"] == {"rec_002": 1}  # ST-XH-01 belongs to rec_002

    area_resp = client.post(
        "/api/v1/leads/import/json",
        headers=auth_headers,
        json={
            "rule_mode": "by_area",
            "leads": [
                {"name": "测试区域分配", "phone": "13900990002", "area_text": "闵行区莘庄镇"},
            ],
        },
    )
    assert area_resp.status_code == 200
    assert area_resp.json()["assigned_breakdown"] == {"rec_003": 1}  # 闵行 belongs to rec_003
