from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

JobType = Literal["fulltime", "parttime", "undecided"]
HealthCertType = Literal["none", "holding", "processing", "unknown"]
CandidateStatusLiteral = Literal[
    "new",
    "collecting",
    "complete",
    "booked",
    "interviewed",
    "hired",
    "rejected",
    "handoff",
]
BookingStatusLiteral = Literal["booked", "cancelled", "done", "no_show"]
AssignmentRuleMode = Literal["auto", "by_station", "by_area", "round_robin"]


class ErrorResponse(BaseModel):
    code: str
    message: str


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class StaffProfile(BaseModel):
    user_id: str
    username: str
    name: str
    employee_no: str
    role: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    user: StaffProfile


class QualificationCheck(BaseModel):
    item: str
    mark: Literal["✓", "!"]
    detail: str


class FieldAuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    candidate_id: str
    field_name: str
    old_value: str | None
    new_value: str | None
    reason: str | None
    operator_id: str
    operator_name: str
    created_at: datetime


class CandidateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    phone: str = Field(..., min_length=7, max_length=32)
    birth_ym: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    area_text: str | None = Field(default=None, max_length=128)
    job_type: JobType = "undecided"
    has_ebike: bool | None = None
    start_text: str | None = Field(default=None, max_length=64)
    experience_text: str | None = Field(default=None, max_length=256)
    health_cert: HealthCertType = "unknown"
    source_channel: str = Field(default="direct", max_length=64)
    station_id: str | None = None
    consent_version: str = Field(default="v2026.1", max_length=32)
    intent_score: int = Field(default=75, ge=0, le=100)
    dialog_summary: str = Field(default="", max_length=2000)
    rule_mode: AssignmentRuleMode = "auto"


class CandidatePatch(BaseModel):
    birth_ym: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    area_text: str | None = Field(default=None, max_length=128)
    job_type: JobType | None = None
    has_ebike: bool | None = None
    start_text: str | None = Field(default=None, max_length=64)
    experience_text: str | None = Field(default=None, max_length=256)
    health_cert: HealthCertType | None = None
    station_id: str | None = None
    intent_score: int | None = Field(default=None, ge=0, le=100)
    assigned_recruiter_id: str | None = None
    edit_reason: str | None = Field(default=None, max_length=256)


class CandidateStatusChange(BaseModel):
    target_status: CandidateStatusLiteral
    reason: str | None = Field(default=None, max_length=500)


class CandidateOut(BaseModel):
    """Contract v1 candidate response. Plaintext phone/name NEVER appear here."""

    id: str
    name_token: str
    phone_token: str
    name_masked: str
    phone_masked: str
    birth_ym: str | None
    area_text: str | None
    job_type: JobType
    has_ebike: bool | None
    start_text: str | None
    experience_text: str | None
    health_cert: HealthCertType
    source_channel: str
    station_id: str | None
    station_name: str | None = None
    status: CandidateStatusLiteral
    consent_version: str
    consent_at: datetime | None
    retention_until: datetime | None
    created_at: datetime
    updated_at: datetime
    assigned_recruiter_id: str
    assigned_recruiter_name: str
    assignment_rule: str
    intent_score: int
    dialog_summary: str
    rejected_reason: str | None
    handoff_note: str | None


class CandidateDetailOut(CandidateOut):
    qualification_checks: list[QualificationCheck]
    field_audits: list[FieldAuditOut]
    bookings: list[BookingOut]


class CandidateListOut(BaseModel):
    total: int
    items: list[CandidateOut]


class LeadImportItem(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    phone: str = Field(..., min_length=7, max_length=32)
    birth_ym: str | None = None
    area_text: str | None = None
    job_type: JobType = "undecided"
    has_ebike: bool | None = None
    start_text: str | None = None
    experience_text: str | None = None
    health_cert: HealthCertType = "unknown"
    source_channel: str = "channel_import"
    station_id: str | None = None
    intent_score: int = Field(default=75, ge=0, le=100)


class LeadBatchImportRequest(BaseModel):
    rule_mode: AssignmentRuleMode = "auto"
    leads: list[LeadImportItem]


class LeadImportSummary(BaseModel):
    rule_mode: AssignmentRuleMode
    total_rows: int
    imported_count: int
    duplicate_count: int
    invalid_count: int
    assigned_breakdown: dict[str, int]
    imported_ids: list[str]
    errors: list[str] = Field(default_factory=list)


class StationCreate(BaseModel):
    id: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    district: str = Field(default="", max_length=64)
    address: str = Field(default="", max_length=256)
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)
    open_quota: int = Field(default=10, ge=0, le=10000)
    owner_recruiter_id: str = "rec_001"
    available_slots: list[str] = Field(default_factory=list)


class StationQuotaPatch(BaseModel):
    open_quota: int = Field(..., ge=0, le=10000)
    total_quota: int | None = Field(default=None, ge=0, le=10000)
    available_slots: list[str] | None = None


class StationOut(BaseModel):
    id: str
    name: str
    district: str
    address: str
    lat: float
    lng: float
    open_quota: int
    total_quota: int
    owner_recruiter_id: str
    available_slots: list[str]


class StationRecommendationOut(StationOut):
    distance_km: float


class BookingCreate(BaseModel):
    candidate_id: str
    station_id: str
    slot_start: datetime
    notes: str | None = Field(default=None, max_length=500)


class BookingReschedule(BaseModel):
    slot_start: datetime
    station_id: str | None = None
    notes: str | None = Field(default=None, max_length=500)


class BookingStatusPatch(BaseModel):
    status: Literal["done", "no_show"]
    notes: str | None = Field(default=None, max_length=500)


class BookingOut(BaseModel):
    id: str
    candidate_id: str
    candidate_name_masked: str = ""
    candidate_phone_masked: str = ""
    station_id: str
    station_name: str = ""
    slot_start: datetime
    status: BookingStatusLiteral
    notes: str | None = None
    created_by: str
    created_at: datetime
    updated_at: datetime


class VaultTokenizeRequest(BaseModel):
    type: Literal["phone", "name"]
    value: str = Field(..., min_length=1, max_length=256)


class VaultTokenizeResponse(BaseModel):
    token: str
    masked: str


class VaultDetokenizeRequest(BaseModel):
    token: str = Field(..., min_length=4, max_length=128)
    reason: str = Field(..., min_length=2, max_length=500)


class VaultDetokenizeResponse(BaseModel):
    token: str
    value: str
    masked: str
    audit_id: str
    display_once_warning: str = "仅本次展示，请勿截屏或在前端缓存"


class VaultAuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    token: str
    action: str
    reason: str
    operator_id: str
    operator_name: str
    created_at: datetime


class WebhookSubscriptionCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    target_url: str = Field(..., min_length=8, max_length=512)
    secret: str | None = Field(default=None, max_length=128)
    events: list[str] = Field(default_factory=lambda: ["*"])


class WebhookSubscriptionOut(BaseModel):
    id: str
    name: str
    target_url: str
    events: list[str]
    active: bool
    created_at: datetime


class OutboxEventOut(BaseModel):
    id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    idempotency_key: str
    payload: dict[str, Any]
    status: str
    attempts: int
    max_attempts: int
    last_error: str | None
    delivered_at: datetime | None
    created_at: datetime


class WebhookDeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    event_id: str
    subscription_id: str
    attempt_no: int
    idempotency_key: str
    signature: str
    http_status: int | None
    response_body: str | None
    succeeded: bool
    created_at: datetime


class AgentSessionCreate(BaseModel):
    source_channel: str = "qrcode_station"


class AgentSessionOut(BaseModel):
    session_id: str


class AgentMessageRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)


class AgentProgress(BaseModel):
    done: int
    total: int
    fields: list[str]


class AgentMessageResponse(BaseModel):
    reply: str
    quick_replies: list[str]
    progress: AgentProgress
    actions: list[Literal["show_stations", "booking_confirmed", "handoff", "end_minor"]]
