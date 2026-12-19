from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth import (
    DEFAULT_JWT_SECRET,
    DEFAULT_WEBHOOK_SECRET,
    DEMO_STAFF_ACCOUNTS,
    STAFF_BY_ID,
    StaffUser,
    get_current_staff,
    issue_staff_jwt,
    require_scope,
)
from app.config import load_settings
from app.database import check_db_health, check_redis_health, get_db, get_session_factory, init_db
from app.models import (
    Booking,
    Candidate,
    CandidateFieldAudit,
    OutboxEvent,
    Station,
    VaultAuditLog,
    WebhookDelivery,
    WebhookSubscription,
    utcnow,
)
from app.schemas import (
    AgentMessageRequest,
    AgentMessageResponse,
    AgentSessionCreate,
    AgentSessionOut,
    AssignmentRuleMode,
    BookingCreate,
    BookingOut,
    BookingReschedule,
    BookingStatusPatch,
    CandidateCreate,
    CandidateDetailOut,
    CandidateListOut,
    CandidateOut,
    CandidatePatch,
    CandidateStatusChange,
    FieldAuditOut,
    LeadBatchImportRequest,
    LeadImportSummary,
    LoginRequest,
    LoginResponse,
    OutboxEventOut,
    StaffProfile,
    StationCreate,
    StationOut,
    StationQuotaPatch,
    StationRecommendationOut,
    VaultAuditOut,
    VaultDetokenizeRequest,
    VaultDetokenizeResponse,
    VaultTokenizeRequest,
    VaultTokenizeResponse,
    WebhookDeliveryOut,
    WebhookSubscriptionCreate,
    WebhookSubscriptionOut,
)
from app.seed import seed_demo_data
from app.services.agent_mock import build_candidate_dialog_summary, create_agent_session, handle_agent_message
from app.services.booking_service import (
    BookingConflictError,
    QuotaExhaustedError,
    cancel_booking_atomic,
    create_booking_atomic,
    recommend_stations,
    reschedule_booking_atomic,
    update_booking_outcome,
)
from app.services.leads_service import assign_recruiter, import_leads_batch, parse_leads_file
from app.services.outbox_service import dispatch_pending_events, emit_event, verify_webhook_signature
from app.services.vault_mock import normalize_phone, vault_detokenize, vault_tokenize
from app.state_machine import CandidateStatus, StateTransitionError, assert_transition, evaluate_qualification

# In-memory idempotency set for the built-in demo webhook receiver (AC4 self-check)
_DEMO_RECEIVER_SEEN_KEYS: dict[str, dict[str, Any]] = {}


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _run_outbox_tick() -> None:
    db = get_session_factory()()
    try:
        dispatch_pending_events(db, limit=25)
    finally:
        db.close()


async def _outbox_loop() -> None:
    cfg = load_settings()
    while True:
        await asyncio.sleep(cfg.outbox_poll_interval_sec)
        try:
            await asyncio.to_thread(_run_outbox_tick)
        except Exception:
            pass


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    cfg = load_settings()
    if cfg.app_env.strip().lower() == "production":
        if cfg.staff_jwt_secret == DEFAULT_JWT_SECRET or cfg.webhook_hmac_secret == DEFAULT_WEBHOOK_SECRET:
            raise RuntimeError("APP_ENV=production forbids default STAFF_JWT_SECRET or WEBHOOK_HMAC_SECRET")
    init_db()
    if cfg.auto_seed_demo and cfg.app_env.strip().lower() != "production":
        db = get_session_factory()()
        try:
            seed_demo_data(db)
        finally:
            db.close()
    task: asyncio.Task[None] | None = None
    if cfg.outbox_worker_enabled:
        task = asyncio.create_task(_outbox_loop())
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    title="Rider Recruit Workbench & Business Services (Task 3/5)",
    version="1.0.0",
    description="Contract v1 Recruitment Workbench Backend: candidates, state machine, lead pool & dedup import, concurrency-safe station booking, transactional outbox + HMAC webhooks, and Task 1/5 contract mocks.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(HTTPException)
async def _http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
    if isinstance(exc.detail, dict) and "code" in exc.detail and "message" in exc.detail:
        body = {"code": str(exc.detail["code"]), "message": str(exc.detail["message"])}
    else:
        body = {"code": f"HTTP_{exc.status_code}", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content=body)


@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    msgs = "; ".join(f"{'.'.join(str(p) for p in e.get('loc', []))}: {e.get('msg')}" for e in exc.errors())
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"code": "VALIDATION_ERROR", "message": msgs or "Invalid request payload"},
    )


def _station_name_map(db: Session) -> dict[str, str]:
    return {s.id: s.name for s in db.scalars(select(Station)).all()}


def _to_candidate_out(cand: Candidate, station_names: dict[str, str]) -> CandidateOut:
    rec = STAFF_BY_ID.get(cand.assigned_recruiter_id)
    return CandidateOut(
        id=cand.id,
        name_token=cand.name_token,
        phone_token=cand.phone_token,
        name_masked=cand.name_masked,
        phone_masked=cand.phone_masked,
        birth_ym=cand.birth_ym,
        area_text=cand.area_text,
        job_type=cand.job_type,  # type: ignore[arg-type]
        has_ebike=cand.has_ebike,
        start_text=cand.start_text,
        experience_text=cand.experience_text,
        health_cert=cand.health_cert,  # type: ignore[arg-type]
        source_channel=cand.source_channel,
        station_id=cand.station_id,
        station_name=station_names.get(cand.station_id or ""),
        status=cand.status,  # type: ignore[arg-type]
        consent_version=cand.consent_version,
        consent_at=cand.consent_at,
        retention_until=cand.retention_until,
        created_at=cand.created_at,
        updated_at=cand.updated_at,
        assigned_recruiter_id=cand.assigned_recruiter_id,
        assigned_recruiter_name=rec.name if rec else cand.assigned_recruiter_id,
        assignment_rule=cand.assignment_rule,
        intent_score=cand.intent_score,
        dialog_summary=cand.dialog_summary,
        rejected_reason=cand.rejected_reason,
        handoff_note=cand.handoff_note,
    )


def _to_booking_out(db: Session, bk: Booking, station_names: dict[str, str] | None = None) -> BookingOut:
    smap = station_names if station_names is not None else _station_name_map(db)
    cand = db.get(Candidate, bk.candidate_id)
    return BookingOut(
        id=bk.id,
        candidate_id=bk.candidate_id,
        candidate_name_masked=cand.name_masked if cand else "*",
        candidate_phone_masked=cand.phone_masked if cand else "***",
        station_id=bk.station_id,
        station_name=smap.get(bk.station_id, bk.station_id),
        slot_start=bk.slot_start,
        status=bk.status,  # type: ignore[arg-type]
        notes=bk.notes,
        created_by=bk.created_by,
        created_at=bk.created_at,
        updated_at=bk.updated_at,
    )


def _to_station_out(st: Station) -> StationOut:
    return StationOut(
        id=st.id,
        name=st.name,
        district=st.district,
        address=st.address,
        lat=st.lat,
        lng=st.lng,
        open_quota=st.open_quota,
        total_quota=st.total_quota,
        owner_recruiter_id=st.owner_recruiter_id,
        available_slots=json.loads(st.slots_json or "[]"),
    )


# ---------------------------------------------------------------------------
# Health & Auth
# ---------------------------------------------------------------------------
@app.get("/healthz")
def healthz(db: Session = Depends(get_db)) -> dict[str, Any]:
    db_ok, pg_enabled = check_db_health()
    redis_ok = check_redis_health()
    total_candidates = db.scalar(select(func.count(Candidate.id))) or 0
    total_stations = db.scalar(select(func.count(Station.id))) or 0
    return {
        "status": "ok" if db_ok else "degraded",
        "service": "rider-recruit-workbench",
        "contract_version": "v1",
        "postgres_enabled": pg_enabled,
        "redis_enabled": redis_ok,
        "total_candidates": total_candidates,
        "total_stations": total_stations,
    }


@app.post("/api/v1/auth/login", response_model=LoginResponse)
def login(payload: LoginRequest) -> LoginResponse:
    cfg = load_settings()
    if cfg.app_env.strip().lower() == "production":
        raise _err(
            status.HTTP_403_FORBIDDEN,
            "DEMO_AUTH_DISABLED",
            "生产环境已禁用内置演示账号登录，请使用统一认证签发的 HS256 Staff JWT",
        )
    entry = DEMO_STAFF_ACCOUNTS.get(payload.username.strip())
    if entry is None or entry[0] != payload.password:
        raise _err(status.HTTP_401_UNAUTHORIZED, "INVALID_CREDENTIALS", "用户名或密码错误")
    user = entry[1]
    token = issue_staff_jwt(user)
    return LoginResponse(
        access_token=token,
        user=StaffProfile(
            user_id=user.user_id,
            username=user.username,
            name=user.name,
            employee_no=user.employee_no,
            role=user.role,
        ),
    )


@app.get("/api/v1/auth/me", response_model=StaffProfile)
def me(staff: StaffUser = Depends(get_current_staff)) -> StaffProfile:
    return StaffProfile(
        user_id=staff.user_id,
        username=staff.username,
        name=staff.name,
        employee_no=staff.employee_no,
        role=staff.role,
    )


@app.get("/api/v1/staff/recruiters", response_model=list[StaffProfile])
def list_recruiters(_staff: StaffUser = Depends(get_current_staff)) -> list[StaffProfile]:
    return [
        StaffProfile(
            user_id=u.user_id,
            username=u.username,
            name=u.name,
            employee_no=u.employee_no,
            role=u.role,
        )
        for _, u in DEMO_STAFF_ACCOUNTS.values()
    ]


# ---------------------------------------------------------------------------
# Candidates & State Machine (AC2, AC5)
# ---------------------------------------------------------------------------
@app.get("/api/v1/candidates", response_model=CandidateListOut)
def list_candidates(
    status_filter: str | None = Query(default=None, alias="status"),
    source_channel: str | None = Query(default=None),
    station_id: str | None = Query(default=None),
    assigned_to_me: bool = Query(default=False),
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    staff: StaffUser = Depends(require_scope("candidates:read")),
    db: Session = Depends(get_db),
) -> CandidateListOut:
    stmt = select(Candidate)
    if status_filter:
        stmt = stmt.where(Candidate.status == status_filter)
    if source_channel:
        stmt = stmt.where(Candidate.source_channel == source_channel)
    if station_id:
        stmt = stmt.where(Candidate.station_id == station_id)
    if assigned_to_me:
        stmt = stmt.where(Candidate.assigned_recruiter_id == staff.user_id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Candidate.name_masked.ilike(like),
                Candidate.phone_masked.ilike(like),
                Candidate.area_text.ilike(like),
                Candidate.source_channel.ilike(like),
                Candidate.id.ilike(like),
            )
        )

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.order_by(Candidate.created_at.desc()).offset(offset).limit(limit)).all())
    smap = _station_name_map(db)
    return CandidateListOut(total=total, items=[_to_candidate_out(c, smap) for c in rows])


@app.post("/api/v1/candidates", response_model=CandidateOut, status_code=status.HTTP_201_CREATED)
def create_candidate(
    payload: CandidateCreate,
    staff: StaffUser = Depends(require_scope("candidates:write")),
    db: Session = Depends(get_db),
) -> CandidateOut:
    norm_phone = normalize_phone(payload.phone)
    if len(norm_phone) < 7:
        raise _err(status.HTTP_422_UNPROCESSABLE_ENTITY, "INVALID_PHONE", "手机号格式不正确")

    phone_token, phone_masked = vault_tokenize(db, "phone", norm_phone, operator_id=staff.user_id, operator_name=staff.name)
    dup = db.scalar(select(Candidate).where(Candidate.phone_token == phone_token))
    if dup is not None:
        raise _err(status.HTTP_409_CONFLICT, "DUPLICATE_PHONE_TOKEN", f"候选人手机号令牌已存在（candidate_id={dup.id}）")

    name_token, name_masked = vault_tokenize(db, "name", payload.name, operator_id=staff.user_id, operator_name=staff.name)
    if payload.station_id and db.get(Station, payload.station_id) is None:
        raise _err(status.HTTP_404_NOT_FOUND, "STATION_NOT_FOUND", f"站点不存在：{payload.station_id}")

    rec_id, applied_rule = assign_recruiter(
        db,
        rule_mode=payload.rule_mode,
        station_id=payload.station_id,
        area_text=payload.area_text,
    )
    now = utcnow()
    summary = payload.dialog_summary.strip() or build_candidate_dialog_summary(
        payload.area_text, payload.job_type, payload.has_ebike, payload.start_text, payload.source_channel
    )
    cand = Candidate(
        name_token=name_token,
        phone_token=phone_token,
        name_masked=name_masked,
        phone_masked=phone_masked,
        birth_ym=payload.birth_ym,
        area_text=payload.area_text,
        job_type=payload.job_type,
        has_ebike=payload.has_ebike,
        start_text=payload.start_text,
        experience_text=payload.experience_text,
        health_cert=payload.health_cert,
        source_channel=payload.source_channel,
        station_id=payload.station_id,
        status=CandidateStatus.NEW.value,
        consent_version=payload.consent_version,
        consent_at=now,
        retention_until=now + timedelta(days=90),
        assigned_recruiter_id=rec_id,
        assignment_rule=applied_rule,
        intent_score=payload.intent_score,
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
        },
    )
    db.commit()
    db.refresh(cand)
    return _to_candidate_out(cand, _station_name_map(db))


@app.get("/api/v1/candidates/{candidate_id}", response_model=CandidateDetailOut)
def get_candidate_detail(
    candidate_id: str,
    _staff: StaffUser = Depends(require_scope("candidates:read")),
    db: Session = Depends(get_db),
) -> CandidateDetailOut:
    cand = db.get(Candidate, candidate_id)
    if cand is None:
        raise _err(status.HTTP_404_NOT_FOUND, "CANDIDATE_NOT_FOUND", f"候选人不存在：{candidate_id}")
    smap = _station_name_map(db)
    audits = list(
        db.scalars(
            select(CandidateFieldAudit)
            .where(CandidateFieldAudit.candidate_id == candidate_id)
            .order_by(CandidateFieldAudit.created_at.desc())
        ).all()
    )
    bookings = list(
        db.scalars(
            select(Booking).where(Booking.candidate_id == candidate_id).order_by(Booking.slot_start.desc())
        ).all()
    )
    base = _to_candidate_out(cand, smap)
    return CandidateDetailOut(
        **base.model_dump(),
        qualification_checks=evaluate_qualification(cand),  # type: ignore[arg-type]
        field_audits=[FieldAuditOut.model_validate(a) for a in audits],
        bookings=[_to_booking_out(db, b, smap) for b in bookings],
    )


@app.patch("/api/v1/candidates/{candidate_id}", response_model=CandidateDetailOut)
def patch_candidate_fields(
    candidate_id: str,
    payload: CandidatePatch,
    staff: StaffUser = Depends(require_scope("candidates:write")),
    db: Session = Depends(get_db),
) -> CandidateDetailOut:
    stmt = select(Candidate).where(Candidate.id == candidate_id)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    cand = db.scalar(stmt)
    if cand is None:
        raise _err(status.HTTP_404_NOT_FOUND, "CANDIDATE_NOT_FOUND", f"候选人不存在：{candidate_id}")

    changes = payload.model_dump(exclude_unset=True)
    edit_reason = changes.pop("edit_reason", None)
    if "station_id" in changes and changes["station_id"] is not None:
        if db.get(Station, changes["station_id"]) is None:
            raise _err(status.HTTP_404_NOT_FOUND, "STATION_NOT_FOUND", f"站点不存在：{changes['station_id']}")

    changed_fields: list[str] = []
    for field_name, new_val in changes.items():
        old_val = getattr(cand, field_name)
        if old_val != new_val:
            setattr(cand, field_name, new_val)
            changed_fields.append(field_name)
            db.add(
                CandidateFieldAudit(
                    candidate_id=cand.id,
                    field_name=field_name,
                    old_value=None if old_val is None else str(old_val),
                    new_value=None if new_val is None else str(new_val),
                    reason=edit_reason or "工作台字段修正",
                    operator_id=staff.user_id,
                    operator_name=staff.name,
                )
            )

    if changed_fields:
        cand.updated_at = utcnow()
        emit_event(
            db,
            event_type="candidate.updated",
            aggregate_type="candidate",
            aggregate_id=cand.id,
            payload={
                "candidate_id": cand.id,
                "changed_fields": changed_fields,
                "operator_id": staff.user_id,
            },
        )
        db.commit()
        db.refresh(cand)

    return get_candidate_detail(candidate_id, staff, db)


@app.post("/api/v1/candidates/{candidate_id}/status", response_model=CandidateOut)
def transition_candidate_status(
    candidate_id: str,
    payload: CandidateStatusChange,
    staff: StaffUser = Depends(require_scope("candidates:write")),
    db: Session = Depends(get_db),
) -> CandidateOut:
    stmt = select(Candidate).where(Candidate.id == candidate_id)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    cand = db.scalar(stmt)
    if cand is None:
        raise _err(status.HTTP_404_NOT_FOUND, "CANDIDATE_NOT_FOUND", f"候选人不存在：{candidate_id}")

    try:
        cur, tgt = assert_transition(cand.status, payload.target_status)
    except StateTransitionError as exc:
        raise _err(status.HTTP_409_CONFLICT, "INVALID_STATE_TRANSITION", str(exc)) from exc

    clean_reason = (payload.reason or "").strip()
    if tgt == CandidateStatus.REJECTED and len(clean_reason) < 2:
        raise _err(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "REASON_REQUIRED",
            "标记不合适必须填写明确理由（至少 2 个字）",
        )

    old_status = cur.value
    cand.status = tgt.value
    if tgt == CandidateStatus.REJECTED:
        cand.rejected_reason = clean_reason
    elif tgt == CandidateStatus.HANDOFF:
        cand.handoff_note = clean_reason or "专员主动转入人工跟进"
    cand.updated_at = utcnow()

    db.add(
        CandidateFieldAudit(
            candidate_id=cand.id,
            field_name="status",
            old_value=old_status,
            new_value=tgt.value,
            reason=clean_reason or f"状态流转 {old_status} -> {tgt.value}",
            operator_id=staff.user_id,
            operator_name=staff.name,
        )
    )

    event_type = "candidate.updated"
    if tgt == CandidateStatus.COMPLETE:
        event_type = "candidate.completed"
    elif tgt == CandidateStatus.HANDOFF:
        event_type = "handoff.requested"

    emit_event(
        db,
        event_type=event_type,
        aggregate_type="candidate",
        aggregate_id=cand.id,
        payload={
            "candidate_id": cand.id,
            "from_status": old_status,
            "to_status": tgt.value,
            "reason": clean_reason or None,
            "operator_id": staff.user_id,
        },
    )
    db.commit()
    db.refresh(cand)
    return _to_candidate_out(cand, _station_name_map(db))


# ---------------------------------------------------------------------------
# Lead Pool & Batch Import (CSV / Excel .xlsx / JSON, AC1)
# ---------------------------------------------------------------------------
@app.post("/api/v1/leads/import", response_model=LeadImportSummary)
async def import_leads_file_endpoint(
    file: UploadFile = File(...),
    rule_mode: AssignmentRuleMode = Form(default="auto"),
    staff: StaffUser = Depends(require_scope("leads:import")),
    db: Session = Depends(get_db),
) -> LeadImportSummary:
    content = await file.read()
    if not content:
        raise _err(status.HTTP_400_BAD_REQUEST, "EMPTY_FILE", "上传文件为空")
    try:
        rows = parse_leads_file(file.filename or "leads.csv", content)
    except Exception as exc:
        raise _err(status.HTTP_400_BAD_REQUEST, "INVALID_IMPORT_FILE", f"无法解析导入文件：{exc}") from exc
    return import_leads_batch(db, rows, rule_mode=rule_mode, operator_id=staff.user_id, operator_name=staff.name)


@app.post("/api/v1/leads/import/json", response_model=LeadImportSummary)
def import_leads_json_endpoint(
    payload: LeadBatchImportRequest,
    staff: StaffUser = Depends(require_scope("leads:import")),
    db: Session = Depends(get_db),
) -> LeadImportSummary:
    return import_leads_batch(
        db,
        payload.leads,
        rule_mode=payload.rule_mode,
        operator_id=staff.user_id,
        operator_name=staff.name,
    )


# ---------------------------------------------------------------------------
# Stations & Recommendation (AC3)
# ---------------------------------------------------------------------------
@app.get("/api/v1/stations", response_model=list[StationOut])
def list_stations(
    _staff: StaffUser = Depends(require_scope("stations:read")),
    db: Session = Depends(get_db),
) -> list[StationOut]:
    rows = list(db.scalars(select(Station).order_by(Station.id.asc())).all())
    return [_to_station_out(s) for s in rows]


@app.post("/api/v1/stations", response_model=StationOut, status_code=status.HTTP_201_CREATED)
def create_station(
    payload: StationCreate,
    _staff: StaffUser = Depends(require_scope("stations:write")),
    db: Session = Depends(get_db),
) -> StationOut:
    if db.get(Station, payload.id) is not None:
        raise _err(status.HTTP_409_CONFLICT, "STATION_EXISTS", f"站点已存在：{payload.id}")
    st = Station(
        id=payload.id,
        name=payload.name,
        district=payload.district,
        address=payload.address,
        lat=payload.lat,
        lng=payload.lng,
        open_quota=payload.open_quota,
        total_quota=payload.open_quota,
        owner_recruiter_id=payload.owner_recruiter_id,
        slots_json=json.dumps(payload.available_slots),
    )
    db.add(st)
    db.commit()
    db.refresh(st)
    return _to_station_out(st)


@app.patch("/api/v1/stations/{station_id}/quota", response_model=StationOut)
def patch_station_quota(
    station_id: str,
    payload: StationQuotaPatch,
    _staff: StaffUser = Depends(require_scope("stations:write")),
    db: Session = Depends(get_db),
) -> StationOut:
    stmt = select(Station).where(Station.id == station_id)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    st = db.scalar(stmt)
    if st is None:
        raise _err(status.HTTP_404_NOT_FOUND, "STATION_NOT_FOUND", f"站点不存在：{station_id}")
    st.open_quota = payload.open_quota
    if payload.total_quota is not None:
        st.total_quota = payload.total_quota
    elif payload.open_quota > st.total_quota:
        st.total_quota = payload.open_quota
    if payload.available_slots is not None:
        st.slots_json = json.dumps(payload.available_slots)
    st.updated_at = utcnow()
    db.commit()
    db.refresh(st)
    return _to_station_out(st)


@app.get("/api/v1/stations/recommend", response_model=list[StationRecommendationOut])
def recommend_stations_endpoint(
    lat: float = Query(default=31.205, ge=-90, le=90),
    lng: float = Query(default=121.600, ge=-180, le=180),
    area: str | None = Query(default=None),
    limit: int = Query(default=5, ge=1, le=50),
    db: Session = Depends(get_db),
) -> list[StationRecommendationOut]:
    ranked = recommend_stations(db, lat=lat, lng=lng, area_keyword=area, limit=limit)
    return [StationRecommendationOut(**item) for item in ranked]  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Bookings & Interview Schedule (AC3)
# ---------------------------------------------------------------------------
@app.get("/api/v1/bookings", response_model=list[BookingOut])
def list_bookings(
    station_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    start_from: datetime | None = Query(default=None),
    start_to: datetime | None = Query(default=None),
    _staff: StaffUser = Depends(require_scope("bookings:read")),
    db: Session = Depends(get_db),
) -> list[BookingOut]:
    stmt = select(Booking)
    if station_id:
        stmt = stmt.where(Booking.station_id == station_id)
    if status_filter:
        stmt = stmt.where(Booking.status == status_filter)
    if start_from:
        stmt = stmt.where(Booking.slot_start >= start_from)
    if start_to:
        stmt = stmt.where(Booking.slot_start <= start_to)
    rows = list(db.scalars(stmt.order_by(Booking.slot_start.asc())).all())
    smap = _station_name_map(db)
    return [_to_booking_out(db, b, smap) for b in rows]


@app.post("/api/v1/bookings", response_model=BookingOut, status_code=status.HTTP_201_CREATED)
def create_booking(
    payload: BookingCreate,
    staff: StaffUser = Depends(require_scope("bookings:write")),
    db: Session = Depends(get_db),
) -> BookingOut:
    try:
        bk = create_booking_atomic(
            db,
            candidate_id=payload.candidate_id,
            station_id=payload.station_id,
            slot_start=payload.slot_start,
            notes=payload.notes,
            operator_id=staff.user_id,
        )
    except KeyError as exc:
        raise _err(status.HTTP_404_NOT_FOUND, "NOT_FOUND", str(exc)) from exc
    except QuotaExhaustedError as exc:
        raise _err(status.HTTP_409_CONFLICT, "QUOTA_EXHAUSTED", str(exc)) from exc
    except (BookingConflictError, StateTransitionError) as exc:
        raise _err(status.HTTP_409_CONFLICT, "BOOKING_CONFLICT", str(exc)) from exc
    return _to_booking_out(db, bk)


@app.patch("/api/v1/bookings/{booking_id}/reschedule", response_model=BookingOut)
def reschedule_booking(
    booking_id: str,
    payload: BookingReschedule,
    _staff: StaffUser = Depends(require_scope("bookings:write")),
    db: Session = Depends(get_db),
) -> BookingOut:
    try:
        bk = reschedule_booking_atomic(
            db,
            booking_id=booking_id,
            new_slot_start=payload.slot_start,
            new_station_id=payload.station_id,
            notes=payload.notes,
        )
    except KeyError as exc:
        raise _err(status.HTTP_404_NOT_FOUND, "NOT_FOUND", str(exc)) from exc
    except QuotaExhaustedError as exc:
        raise _err(status.HTTP_409_CONFLICT, "QUOTA_EXHAUSTED", str(exc)) from exc
    except BookingConflictError as exc:
        raise _err(status.HTTP_409_CONFLICT, "BOOKING_CONFLICT", str(exc)) from exc
    return _to_booking_out(db, bk)


@app.post("/api/v1/bookings/{booking_id}/cancel", response_model=BookingOut)
def cancel_booking(
    booking_id: str,
    reason: str | None = Query(default=None),
    _staff: StaffUser = Depends(require_scope("bookings:write")),
    db: Session = Depends(get_db),
) -> BookingOut:
    try:
        bk = cancel_booking_atomic(db, booking_id=booking_id, reason=reason)
    except KeyError as exc:
        raise _err(status.HTTP_404_NOT_FOUND, "BOOKING_NOT_FOUND", str(exc)) from exc
    except BookingConflictError as exc:
        raise _err(status.HTTP_409_CONFLICT, "BOOKING_CONFLICT", str(exc)) from exc
    return _to_booking_out(db, bk)


@app.patch("/api/v1/bookings/{booking_id}/status", response_model=BookingOut)
def patch_booking_status(
    booking_id: str,
    payload: BookingStatusPatch,
    _staff: StaffUser = Depends(require_scope("bookings:write")),
    db: Session = Depends(get_db),
) -> BookingOut:
    try:
        bk = update_booking_outcome(db, booking_id=booking_id, target_status=payload.status, notes=payload.notes)
    except KeyError as exc:
        raise _err(status.HTTP_404_NOT_FOUND, "BOOKING_NOT_FOUND", str(exc)) from exc
    except BookingConflictError as exc:
        raise _err(status.HTTP_409_CONFLICT, "BOOKING_CONFLICT", str(exc)) from exc
    return _to_booking_out(db, bk)


# ---------------------------------------------------------------------------
# Outbox & Webhooks (AC4)
# ---------------------------------------------------------------------------
@app.get("/api/v1/outbox/events", response_model=list[OutboxEventOut])
def list_outbox_events(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    _staff: StaffUser = Depends(require_scope("outbox:read")),
    db: Session = Depends(get_db),
) -> list[OutboxEventOut]:
    stmt = select(OutboxEvent)
    if status_filter:
        stmt = stmt.where(OutboxEvent.status == status_filter)
    rows = list(db.scalars(stmt.order_by(OutboxEvent.created_at.desc()).limit(limit)).all())
    return [
        OutboxEventOut(
            id=r.id,
            event_type=r.event_type,
            aggregate_type=r.aggregate_type,
            aggregate_id=r.aggregate_id,
            idempotency_key=r.idempotency_key,
            payload=json.loads(r.payload_json),
            status=r.status,
            attempts=r.attempts,
            max_attempts=r.max_attempts,
            last_error=r.last_error,
            delivered_at=r.delivered_at,
            created_at=r.created_at,
        )
        for r in rows
    ]


@app.post("/api/v1/outbox/dispatch")
def trigger_outbox_dispatch(
    ignore_schedule: bool = Query(default=True),
    _staff: StaffUser = Depends(require_scope("outbox:dispatch")),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    return dispatch_pending_events(db, limit=100, ignore_schedule=ignore_schedule)


@app.get("/api/v1/webhooks/subscriptions", response_model=list[WebhookSubscriptionOut])
def list_webhook_subscriptions(
    _staff: StaffUser = Depends(require_scope("outbox:read")),
    db: Session = Depends(get_db),
) -> list[WebhookSubscriptionOut]:
    rows = list(db.scalars(select(WebhookSubscription).order_by(WebhookSubscription.created_at.desc())).all())
    return [
        WebhookSubscriptionOut(
            id=s.id,
            name=s.name,
            target_url=s.target_url,
            events=[e.strip() for e in s.events_csv.split(",") if e.strip()],
            active=s.active,
            created_at=s.created_at,
        )
        for s in rows
    ]


@app.post("/api/v1/webhooks/subscriptions", response_model=WebhookSubscriptionOut, status_code=status.HTTP_201_CREATED)
def create_webhook_subscription(
    payload: WebhookSubscriptionCreate,
    _staff: StaffUser = Depends(require_scope("outbox:dispatch")),
    db: Session = Depends(get_db),
) -> WebhookSubscriptionOut:
    cfg = load_settings()
    sub = WebhookSubscription(
        name=payload.name,
        target_url=payload.target_url,
        secret=payload.secret or cfg.webhook_hmac_secret,
        events_csv=",".join(payload.events) if payload.events else "*",
        active=True,
    )
    db.add(sub)
    db.commit()
    db.refresh(sub)
    return WebhookSubscriptionOut(
        id=sub.id,
        name=sub.name,
        target_url=sub.target_url,
        events=[e.strip() for e in sub.events_csv.split(",") if e.strip()],
        active=sub.active,
        created_at=sub.created_at,
    )


@app.get("/api/v1/webhooks/deliveries", response_model=list[WebhookDeliveryOut])
def list_webhook_deliveries(
    limit: int = Query(default=50, ge=1, le=200),
    _staff: StaffUser = Depends(require_scope("outbox:read")),
    db: Session = Depends(get_db),
) -> list[WebhookDeliveryOut]:
    rows = list(db.scalars(select(WebhookDelivery).order_by(WebhookDelivery.created_at.desc()).limit(limit)).all())
    return [WebhookDeliveryOut.model_validate(r) for r in rows]


@app.post("/api/v1/webhooks/demo-receiver")
async def demo_webhook_receiver(request: Request) -> dict[str, Any]:
    """Idempotent HMAC-SHA256 verifying receiver for local demo & smoke tests."""
    raw = await request.body()
    ts = request.headers.get("X-Webhook-Timestamp", "")
    sig = request.headers.get("X-Webhook-Signature", "")
    idem = request.headers.get("X-Idempotency-Key", "")
    cfg = load_settings()
    if not ts or not sig or not verify_webhook_signature(cfg.webhook_hmac_secret, ts, raw, sig):
        raise _err(status.HTTP_401_UNAUTHORIZED, "INVALID_WEBHOOK_SIGNATURE", "HMAC-SHA256 验签失败")
    if not idem:
        raise _err(status.HTTP_400_BAD_REQUEST, "MISSING_IDEMPOTENCY_KEY", "缺少 X-Idempotency-Key")
    if idem in _DEMO_RECEIVER_SEEN_KEYS:
        return {"ok": True, "deduplicated": True, "idempotency_key": idem}
    payload = json.loads(raw.decode("utf-8"))
    _DEMO_RECEIVER_SEEN_KEYS[idem] = {
        "event_type": payload.get("event_type"),
        "received_at": datetime.now(UTC).isoformat(),
    }
    return {"ok": True, "deduplicated": False, "idempotency_key": idem}


# ---------------------------------------------------------------------------
# Task 5 Mock: Vault Tokenize / Detokenize & Audit (Contract v1, AC5)
# ---------------------------------------------------------------------------
@app.post("/api/v1/vault/tokenize", response_model=VaultTokenizeResponse)
def vault_tokenize_endpoint(
    payload: VaultTokenizeRequest,
    staff: StaffUser = Depends(require_scope("vault:tokenize")),
    db: Session = Depends(get_db),
) -> VaultTokenizeResponse:
    try:
        tok, masked = vault_tokenize(db, payload.type, payload.value, operator_id=staff.user_id, operator_name=staff.name)
    except ValueError as exc:
        raise _err(status.HTTP_422_UNPROCESSABLE_ENTITY, "INVALID_VAULT_INPUT", str(exc)) from exc
    db.commit()
    return VaultTokenizeResponse(token=tok, masked=masked)


@app.post("/api/v1/vault/detokenize", response_model=VaultDetokenizeResponse)
def vault_detokenize_endpoint(
    payload: VaultDetokenizeRequest,
    staff: StaffUser = Depends(require_scope("vault:detokenize")),
    db: Session = Depends(get_db),
) -> VaultDetokenizeResponse:
    try:
        plain, masked, audit_id = vault_detokenize(db, payload.token, payload.reason, staff)
    except ValueError as exc:
        raise _err(status.HTTP_422_UNPROCESSABLE_ENTITY, "REASON_REQUIRED", str(exc)) from exc
    except KeyError as exc:
        raise _err(status.HTTP_404_NOT_FOUND, "TOKEN_NOT_FOUND", str(exc)) from exc
    db.commit()
    return VaultDetokenizeResponse(token=payload.token, value=plain, masked=masked, audit_id=audit_id)


@app.get("/api/v1/vault/audits", response_model=list[VaultAuditOut])
def list_vault_audits(
    limit: int = Query(default=50, ge=1, le=200),
    _staff: StaffUser = Depends(require_scope("vault:audits:read")),
    db: Session = Depends(get_db),
) -> list[VaultAuditOut]:
    rows = list(db.scalars(select(VaultAuditLog).order_by(VaultAuditLog.created_at.desc()).limit(limit)).all())
    return [VaultAuditOut.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Task 1 Mock: Agent Sessions & Messages (Contract v1)
# ---------------------------------------------------------------------------
@app.post("/api/v1/agent/sessions", response_model=AgentSessionOut, status_code=status.HTTP_201_CREATED)
def create_agent_session_endpoint(
    payload: AgentSessionCreate | None = None,
    db: Session = Depends(get_db),
) -> AgentSessionOut:
    sess = create_agent_session(db, source_channel=(payload.source_channel if payload else "qrcode_station"))
    return AgentSessionOut(session_id=sess.session_id)


@app.post("/api/v1/agent/sessions/{session_id}/messages", response_model=AgentMessageResponse)
def post_agent_message_endpoint(
    session_id: str,
    payload: AgentMessageRequest,
    db: Session = Depends(get_db),
) -> AgentMessageResponse:
    try:
        res = handle_agent_message(db, session_id, payload.text)
    except KeyError as exc:
        raise _err(status.HTTP_404_NOT_FOUND, "SESSION_NOT_FOUND", str(exc)) from exc
    return AgentMessageResponse(**res)
