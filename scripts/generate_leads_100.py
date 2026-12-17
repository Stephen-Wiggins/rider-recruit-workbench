#!/usr/bin/env python3
"""Generate 100 synthetic leads (80 unique + 20 duplicates) in both CSV and Excel (.xlsx) for AC1."""

from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import Workbook

HEADERS = [
    "name",
    "phone",
    "birth_ym",
    "area_text",
    "job_type",
    "has_ebike",
    "start_text",
    "experience_text",
    "health_cert",
    "source_channel",
    "station_id",
    "intent_score",
]


def build_100_synthetic_rows(phone_prefix: str = "1390018") -> list[dict[str, object]]:
    stations = ["ST-PD-01", "ST-PD-02", "ST-XH-01", "ST-JA-01", "ST-MH-01"]
    areas = ["浦东新区张江镇", "浦东新区金桥镇", "徐汇区漕河泾街道", "静安区大宁路街道", "闵行区莘庄镇"]
    channels = ["douyin_ad", "wechat_miniapp", "qrcode_station", "referral", "boss_channel"]
    surnames = ["王", "李", "张", "刘", "陈", "杨", "黄", "赵", "吴", "周"]

    unique_rows: list[dict[str, object]] = []
    for i in range(80):
        # Intentionally leave every 5th row without station_id so area/round_robin rules also trigger
        sid = "" if i % 5 == 4 else stations[i % len(stations)]
        area = "" if i % 10 == 9 else areas[i % len(areas)]
        unique_rows.append(
            {
                "name": f"{surnames[i % len(surnames)]}合成{i + 1:02d}",
                "phone": f"{phone_prefix}{1000 + i:04d}",
                "birth_ym": f"{1990 + (i % 14)}-{((i % 12) + 1):02d}",
                "area_text": area,
                "job_type": "parttime" if i % 3 == 0 else "fulltime",
                "has_ebike": "true" if i % 4 != 0 else "false",
                "start_text": "明天可到岗" if i % 2 == 0 else "本周内到岗",
                "experience_text": "1年配送经验" if i % 2 == 0 else "无经验新手",
                "health_cert": "holding" if i % 3 != 0 else "processing",
                "source_channel": channels[i % len(channels)],
                "station_id": sid,
                "intent_score": 65 + (i % 35),
            }
        )

    # Append 20 duplicate phone rows (total 100 rows: 80 unique + 20 duplicates)
    return unique_rows + [dict(unique_rows[i]) for i in range(20)]


def main() -> None:
    out_dir = Path(__file__).resolve().parent.parent / "docs" / "fixtures"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = build_100_synthetic_rows()

    csv_path = out_dir / "leads_100_synthetic.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=HEADERS)
        writer.writeheader()
        writer.writerows(rows)

    xlsx_path = out_dir / "leads_100_synthetic.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "leads_100"
    ws.append(HEADERS)
    for r in rows:
        ws.append([r[h] for h in HEADERS])
    wb.save(xlsx_path)

    print(f"Generated {len(rows)} synthetic leads (80 unique + 20 duplicates) -> {csv_path} & {xlsx_path}")


if __name__ == "__main__":
    main()
