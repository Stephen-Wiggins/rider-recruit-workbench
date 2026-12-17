from __future__ import annotations

import csv
import io
from datetime import timedelta
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import RECRUITER_POOL, STAFF_BY_ID
from app.models import AssignmentCursor, Candidate, Station, utcnow
from app.schemas import AssignmentRuleMode, LeadImportItem, LeadImportSummary
from app.services.agent_mock import build_candidate_dialog_summary
from app.services.outbox_service import emit_event
from app.services.vault_mock import normalize_phone, vault_tokenize

HEADER_ALIASES: dict[str, str] = {
    "name": "name",
    "姓名": "name",
    "phone": "phone",
    "手机号": "phone",
    "电话": "phone",
    "birth_ym": "birth_ym",
    "出生年月": "birth_ym",
    "area_text": "area_text",
    "意向区域": "area_text",
    "区域": "area_text",
    "job_type": "job_type",
    "工作类型": "job_type",
    "has_ebike": "has_ebike",
    "电动车": "has_ebike",
    "start_text": "start_text",
    "到岗时间": "start_text",
    "experience_text": "experience_text",
    "经验": "experience_text",
    "health_cert": "health_cert",
    "健康证": "health_cert",
    "source_channel": "source_channel",
    "渠道": "source_channel",
    "来源渠道": "source_channel",
    "station_id": "station_id",
    "意向站点": "station_id",
    "站点": "station_id",
    "intent_score": "intent_score",
    "意向度": "intent_score",
}


def _next_round_robin_recruiter(db: Session, cursor_key: str = "lead_pool_rr") -> str:
    stmt = select(AssignmentCursor).where(AssignmentCursor.cursor_key == cursor_key)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    cursor = db.scalar(stmt)
    if cursor is None:
        cursor = AssignmentCursor(cursor_key=cursor_key, next_index=0)
        db.add(cursor)
        db.flush()
    rec = RECRUITER_POOL[cursor.next_index % len(RECRUITER_POOL)]
    cursor.next_index = (cursor.next_index + 1) % len(RECRUITER_POOL)
    db.flush()
    return rec.user_id


def assign_recruiter(
    db: Session,
    *,
    rule_mode: AssignmentRuleMode,
    station_id: str | None,
    area_text: str | None,
) -> tuple[str, str]:
    """Return (recruiter_id, applied_rule) according to station / area / round_robin rules."""
    if rule_mode in ("by_station", "auto") and station_id:
        st = db.get(Station, station_id)
        if st is not None and st.owner_recruiter_id in STAFF_BY_ID:
            return st.owner_recruiter_id, "by_station"
        for rec in RECRUITER_POOL:
            if station_id in rec.station_ids:
                return rec.user_id, "by_station"
        if rule_mode == "by_station":
            return _next_round_robin_recruiter(db), "round_robin_fallback"

    if rule_mode in ("by_area", "auto") and area_text:
        for rec in RECRUITER_POOL:
            if any(kw in area_text for kw in rec.area_keywords):
                return rec.user_id, "by_area"
        if rule_mode == "by_area":
            return _next_round_robin_recruiter(db), "round_robin_fallback"

    return _next_round_robin_recruiter(db), "round_robin"


def _parse_bool(val: Any) -> bool | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ("true", "1", "yes", "y", "有", "自带", "是"):
        return True
    if s in ("false", "0", "no", "n", "无", "没有", "否"):
        return False
    return None


def _normalize_row(raw: dict[str, Any]) -> dict[str, Any]:
    mapped: dict[str, Any] = {}
    for k, v in raw.items():
        if k is None:
            continue
        key = HEADER_ALIASES.get(str(k).strip().lower(), HEADER_ALIASES.get(str(k).strip(), str(k).strip()))
        mapped[key] = v
    return mapped


def parse_leads_file(filename: str, content: bytes) -> list[dict[str, Any]]:
    lower = (filename or "").lower()
    if lower.endswith(".xlsx"):
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        try:
            headers = [str(h).strip() if h is not None else "" for h in next(rows_iter)]
        except StopIteration:
            return []
        result: list[dict[str, Any]] = []
        for row in rows_iter:
            if not any(cell is not None and str(cell).strip() for cell in row):
                continue
            raw_dict = {headers[i]: (row[i] if i < len(row) else None) for i in range(len(headers)) if headers[i]}
            result.append(_normalize_row(raw_dict))
        return result

    text = content.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    return [_normalize_row(r) for r in reader if any(str(v or "").strip() for v in r.values())]


def import_leads_batch(
    db: Session,
    rows: list[dict[str, Any]] | list[LeadImportItem],
    *,
    rule_mode: AssignmentRuleMode = "auto",
    operator_id: str = "system",
    operator_name: str = "系统导入",
) -> LeadImportSummary:
    existing_tokens = set(db.scalars(select(Candidate.phone_token)).all())
    valid_stations = set(db.scalars(select(Station.id)).all())

    imported_ids: list[str] = []
    assigned_breakdown: dict[str, int] = {}
    errors: list[str] = []
    dup_count = 0
    invalid_count = 0
    now = utcnow()

    for idx, item in enumerate(rows, start=1):
        d = item.model_dump() if isinstance(item, LeadImportItem) else dict(item)
        name = str(d.get("name") or "").strip()
        phone = normalize_phone(str(d.get("phone") or ""))
        if not name or len(phone) < 7:
            invalid_count += 1
            errors.append(f"Row {idx}: missing valid name or phone")
            continue

        phone_token, phone_masked = vault_tokenize(db, "phone", phone, operator_id=operator_id, operator_name=operator_name)
        if phone_token in existing_tokens:
            dup_count += 1
            continue

        name_token, name_masked = vault_tokenize(db, "name", name, operator_id=operator_id, operator_name=operator_name)
        existing_tokens.add(phone_token)

        raw_station = str(d.get("station_id") or "").strip() or None
        station_id = raw_station if (raw_station and raw_station in valid_stations) else None
        area_text = str(d.get("area_text") or "").strip() or None
        job_type = str(d.get("job_type") or "undecided").strip().lower()
        if job_type not in ("fulltime", "parttime", "undecided"):
            job_type = "fulltime" if "全" in job_type else ("parttime" if "兼" in job_type else "undecided")
        health_cert = str(d.get("health_cert") or "unknown").strip().lower()
        if health_cert not in ("none", "holding", "processing", "unknown"):
            health_cert = "unknown"
        has_ebike = _parse_bool(d.get("has_ebike"))
        birth_ym = str(d.get("birth_ym") or "").strip() or None
        start_text = str(d.get("start_text") or "").strip() or None
        experience_text = str(d.get("experience_text") or "").strip() or None
        source_channel = str(d.get("source_channel") or "channel_import").strip() or "channel_import"
        try:
            intent_score = max(0, min(100, int(d.get("intent_score") or 75)))
        except (TypeError, ValueError):
            intent_score = 75

        rec_id, applied_rule = assign_recruiter(
            db,
            rule_mode=rule_mode,
            station_id=station_id,
            area_text=area_text,
        )
        summary = build_candidate_dialog_summary(area_text, job_type, has_ebike, start_text, source_channel)

        cand = Candidate(
            name_token=name_token,
            phone_token=phone_token,
            name_masked=name_masked,
            phone_masked=phone_masked,
            birth_ym=birth_ym,
            area_text=area_text,
            job_type=job_type,
            has_ebike=has_ebike,
            start_text=start_text,
            experience_text=experience_text,
            health_cert=health_cert,
            source_channel=source_channel,
            station_id=station_id,
            status="new",
            consent_version="v2026.1",
            consent_at=now,
            retention_until=now + timedelta(days=90),
            assigned_recruiter_id=rec_id,
            assignment_rule=applied_rule,
            intent_score=intent_score,
            dialog_summary=summary,
        )
        db.add(cand)
        db.flush()

        emit_event(
            db,
            event_type="candidate.created",
            aggregate_type="candidate",
            aggregate_id=cand.id,
            payload={
                "candidate_id": cand.id,
                "status": cand.status,
                "source_channel": cand.source_channel,
                "station_id": cand.station_id,
                "assigned_recruiter_id": cand.assigned_recruiter_id,
                "assignment_rule": applied_rule,
            },
        )
        imported_ids.append(cand.id)
        assigned_breakdown[rec_id] = assigned_breakdown.get(rec_id, 0) + 1

    db.commit()
    return LeadImportSummary(
        rule_mode=rule_mode,
        total_rows=len(rows),
        imported_count=len(imported_ids),
        duplicate_count=dup_count,
        invalid_count=invalid_count,
        assigned_breakdown=assigned_breakdown,
        imported_ids=imported_ids,
        errors=errors[:20],
    )
