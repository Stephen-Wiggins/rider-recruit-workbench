from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import load_settings
from app.models import Booking, Candidate, Station, WebhookSubscription, utcnow
from app.services.agent_mock import build_candidate_dialog_summary
from app.services.outbox_service import emit_event
from app.services.vault_mock import vault_tokenize


def _future_slot(days_ahead: int, hour: int) -> datetime:
    base = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    return base + timedelta(days=days_ahead, hours=hour - base.hour)


def seed_demo_data(db: Session) -> dict[str, int]:
    """Idempotently populate synthetic demo stations, candidates, bookings, and webhook subscription."""
    existing_stations = db.scalar(select(func.count(Station.id))) or 0
    if existing_stations > 0:
        return {"seeded": 0}

    now = utcnow()
    slot_days = [
        _future_slot(0, 10).isoformat(),
        _future_slot(0, 14).isoformat(),
        _future_slot(1, 10).isoformat(),
        _future_slot(1, 15).isoformat(),
        _future_slot(2, 10).isoformat(),
        _future_slot(2, 16).isoformat(),
    ]

    stations_data = [
        ("ST-PD-01", "示范市浦东张江集散站", "浦东新区", "示范市浦东新区科苑路 88 号（合成地址）", 31.2047, 121.5986, 12, "rec_001"),
        ("ST-PD-02", "示范市浦东金桥直营站", "浦东新区", "示范市浦东新区金桥路 260 号（合成地址）", 31.2580, 121.6080, 8, "rec_001"),
        ("ST-XH-01", "示范市徐汇漕河泾中心站", "徐汇区", "示范市徐汇区宜山路 700 号（合成地址）", 31.1704, 121.4085, 10, "rec_002"),
        ("ST-JA-01", "示范市静安大宁服务站", "静安区", "示范市静安区共和新路 1988 号（合成地址）", 31.2798, 121.4520, 6, "rec_002"),
        ("ST-MH-01", "示范市闵行莘庄枢纽站", "闵行区", "示范市闵行区莘建东路 150 号（合成地址）", 31.1125, 121.3852, 9, "rec_003"),
    ]
    for sid, name, district, addr, lat, lng, quota, owner in stations_data:
        db.add(
            Station(
                id=sid,
                name=name,
                district=district,
                address=addr,
                lat=lat,
                lng=lng,
                open_quota=quota,
                total_quota=quota,
                owner_recruiter_id=owner,
                slots_json=json.dumps(slot_days),
            )
        )
    db.flush()

    # 100% synthetic candidates (fictional names & 1390000xxxx numbers)
    demo_candidates = [
        ("王小骑", "13900001001", "1996-04", "浦东新区张江镇", "fulltime", True, "明天可到岗", "1年同城闪送经验", "holding", "qrcode_station", "ST-PD-01", "booked", "rec_001", "by_station", 94),
        ("赵晨光", "13900001002", "1994-11", "浦东新区金桥镇", "fulltime", True, "本周内到岗", "2年外卖配送经验", "holding", "wechat_miniapp", "ST-PD-02", "complete", "rec_001", "by_station", 89),
        ("孙晓峰", "13900001003", "1999-07", "徐汇区漕河泾街道", "parttime", False, "周末可跑单", "无经验新手", "processing", "douyin_ad", "ST-XH-01", "booked", "rec_002", "by_area", 78),
        ("周志远", "13900001004", "1992-02", "静安区大宁路街道", "fulltime", True, "随时到岗", "3年快递分拣与派送", "holding", "referral", "ST-JA-01", "interviewed", "rec_002", "by_station", 92),
        ("吴海涛", "13900001005", "2001-08", "闵行区莘庄镇", "fulltime", False, "下周一到岗", "半年商超配送", "none", "boss_channel", "ST-MH-01", "complete", "rec_003", "by_area", 82),
        ("郑雅婷", "13900001006", "1997-05", "浦东新区陆家嘴街道", "parttime", True, "晚高峰兼职", "1年鲜花配送", "holding", "qrcode_station", "ST-PD-01", "handoff", "rec_001", "by_area", 85),
        ("冯建国", "13900001007", "1989-12", "徐汇区徐家汇街道", "fulltime", True, "随时上岗", "4年专送骑手", "holding", "referral", "ST-XH-01", "booked", "rec_002", "by_station", 96),
        ("陈思宇", "13900001008", "2003-03", "闵行区虹桥镇", "undecided", None, "待沟通", "在校兼职意向", "unknown", "douyin_ad", "ST-MH-01", "collecting", "rec_003", "round_robin", 61),
    ]

    created_cands: list[Candidate] = []
    for name, phone, bym, area, jt, eb, stxt, exp, hc, ch, sid, st, rec, rule, score in demo_candidates:
        ntok, nmask = vault_tokenize(db, "name", name)
        ptok, pmask = vault_tokenize(db, "phone", phone)
        cand = Candidate(
            name_token=ntok,
            phone_token=ptok,
            name_masked=nmask,
            phone_masked=pmask,
            birth_ym=bym,
            area_text=area,
            job_type=jt,
            has_ebike=eb,
            start_text=stxt,
            experience_text=exp,
            health_cert=hc,
            source_channel=ch,
            station_id=sid,
            status=st,
            consent_version="v2026.1",
            consent_at=now - timedelta(hours=6),
            retention_until=now + timedelta(days=90),
            assigned_recruiter_id=rec,
            assignment_rule=rule,
            intent_score=score,
            dialog_summary=build_candidate_dialog_summary(area, jt, eb, stxt, ch),
            handoff_note="求职者询问站点租车月付细则，请求专员人工解答" if st == "handoff" else None,
        )
        db.add(cand)
        db.flush()
        created_cands.append(cand)
        emit_event(
            db,
            event_type="handoff.requested" if st == "handoff" else "candidate.created",
            aggregate_type="candidate",
            aggregate_id=cand.id,
            payload={"candidate_id": cand.id, "status": st, "source_channel": ch},
        )

    # Seed bookings for the 'booked' candidates
    booked_offsets = [(0, 10), (0, 14), (1, 10)]
    b_idx = 0
    for cand in created_cands:
        if cand.status == "booked" and cand.station_id:
            d_off, hr = booked_offsets[b_idx % len(booked_offsets)]
            b_idx += 1
            bk = Booking(
                candidate_id=cand.id,
                station_id=cand.station_id,
                slot_start=_future_slot(d_off, hr),
                status="booked",
                notes="AI 初筛完成，预约到站复试与验车",
                created_by=cand.assigned_recruiter_id,
            )
            db.add(bk)
            st_obj = db.get(Station, cand.station_id)
            if st_obj and st_obj.open_quota > 0:
                st_obj.open_quota -= 1

    # Seed a default internal self-test webhook subscription pointing to our own idempotent receiver
    cfg = load_settings()
    db.add(
        WebhookSubscription(
            name="Contract v1 Demo Receiver (Self-Echo)",
            target_url="http://127.0.0.1:8000/api/v1/webhooks/demo-receiver",
            secret=cfg.webhook_hmac_secret,
            events_csv="*",
            active=True,
        )
    )
    db.commit()
    return {"seeded": 1, "stations": len(stations_data), "candidates": len(created_cands)}
