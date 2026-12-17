from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


class CandidateStatus(StrEnum):
    NEW = "new"
    COLLECTING = "collecting"
    COMPLETE = "complete"
    BOOKED = "booked"
    INTERVIEWED = "interviewed"
    HIRED = "hired"
    REJECTED = "rejected"
    HANDOFF = "handoff"


ALL_CANDIDATE_STATUSES: tuple[CandidateStatus, ...] = tuple(CandidateStatus)

# Strict Contract v1 candidate status transition matrix (8x8 = 64 ordered pairs).
# Terminal states: hired, rejected.
ALLOWED_TRANSITIONS: dict[CandidateStatus, frozenset[CandidateStatus]] = {
    CandidateStatus.NEW: frozenset({
        CandidateStatus.COLLECTING,
        CandidateStatus.HANDOFF,
        CandidateStatus.REJECTED,
    }),
    CandidateStatus.COLLECTING: frozenset({
        CandidateStatus.COMPLETE,
        CandidateStatus.HANDOFF,
        CandidateStatus.REJECTED,
    }),
    CandidateStatus.COMPLETE: frozenset({
        CandidateStatus.BOOKED,
        CandidateStatus.HANDOFF,
        CandidateStatus.REJECTED,
    }),
    CandidateStatus.BOOKED: frozenset({
        CandidateStatus.INTERVIEWED,
        CandidateStatus.HANDOFF,
        CandidateStatus.REJECTED,
    }),
    CandidateStatus.INTERVIEWED: frozenset({
        CandidateStatus.HIRED,
        CandidateStatus.HANDOFF,
        CandidateStatus.REJECTED,
    }),
    CandidateStatus.HANDOFF: frozenset({
        CandidateStatus.COLLECTING,
        CandidateStatus.COMPLETE,
        CandidateStatus.BOOKED,
        CandidateStatus.INTERVIEWED,
        CandidateStatus.HIRED,
        CandidateStatus.REJECTED,
    }),
    CandidateStatus.HIRED: frozenset(),
    CandidateStatus.REJECTED: frozenset(),
}


class StateTransitionError(ValueError):
    def __init__(self, current: CandidateStatus, target: CandidateStatus) -> None:
        self.current = current
        self.target = target
        allowed = sorted(s.value for s in ALLOWED_TRANSITIONS[current])
        super().__init__(
            f"Illegal candidate status transition: {current.value} -> {target.value} (allowed: {allowed})"
        )


def can_transition(current: CandidateStatus | str, target: CandidateStatus | str) -> bool:
    cur = CandidateStatus(current)
    tgt = CandidateStatus(target)
    return tgt in ALLOWED_TRANSITIONS[cur]


def assert_transition(current: CandidateStatus | str, target: CandidateStatus | str) -> tuple[CandidateStatus, CandidateStatus]:
    cur = CandidateStatus(current)
    tgt = CandidateStatus(target)
    if tgt not in ALLOWED_TRANSITIONS[cur]:
        raise StateTransitionError(cur, tgt)
    return cur, tgt


def evaluate_qualification(candidate: Any) -> list[dict[str, str]]:
    """Compute advisory screening checklist (✓ pass / ! attention). Final decision always remains human."""
    checks: list[dict[str, str]] = []

    # 1. Age >= 18 verification from birth_ym (YYYY-MM)
    birth_ym = getattr(candidate, "birth_ym", None)
    if birth_ym and len(birth_ym) == 7 and birth_ym[4] == "-":
        try:
            by, bm = int(birth_ym[:4]), int(birth_ym[5:7])
            now = datetime.now(UTC)
            age_months = (now.year - by) * 12 + (now.month - bm)
            if age_months >= 18 * 12:
                checks.append({"item": "年龄核验（满18周岁）", "mark": "✓", "detail": f"出生年月 {birth_ym}，符合法定用工年龄"})
            else:
                checks.append({"item": "年龄核验（满18周岁）", "mark": "!", "detail": f"出生年月 {birth_ym}，疑似未满 18 周岁，需人工复核拦截"})
        except ValueError:
            checks.append({"item": "年龄核验（满18周岁）", "mark": "!", "detail": f"出生年月格式待核对（{birth_ym}）"})
    else:
        checks.append({"item": "年龄核验（满18周岁）", "mark": "!", "detail": "尚未填写出生年月"})

    # 2. Vehicle / e-bike readiness
    has_ebike = getattr(candidate, "has_ebike", None)
    if has_ebike is True:
        checks.append({"item": "配送车辆", "mark": "✓", "detail": "自带合规电动自行车"})
    elif has_ebike is False:
        checks.append({"item": "配送车辆", "mark": "!", "detail": "暂无车辆，需在面试时说明合规自愿租车方案"})
    else:
        checks.append({"item": "配送车辆", "mark": "!", "detail": "未确认是否自带电动车"})

    # 3. Health certificate
    hc = getattr(candidate, "health_cert", "unknown") or "unknown"
    if hc == "holding":
        checks.append({"item": "食品健康证", "mark": "✓", "detail": "已持有有效健康证"})
    elif hc == "processing":
        checks.append({"item": "食品健康证", "mark": "✓", "detail": "办理中，可安排到站面试"})
    else:
        checks.append({"item": "食品健康证", "mark": "!", "detail": "尚未办理健康证，面试时需告知合规办理指引"})

    # 4. Area & Job Type completeness
    area_text = getattr(candidate, "area_text", None)
    job_type = getattr(candidate, "job_type", "undecided")
    if area_text and job_type in ("fulltime", "parttime"):
        label = "全职" if job_type == "fulltime" else "兼职"
        checks.append({"item": "区域与工时意向", "mark": "✓", "detail": f"{area_text} · {label}"})
    else:
        checks.append({"item": "区域与工时意向", "mark": "!", "detail": "意向区域或全职/兼职类型待进一步确认"})

    # 5. Consent compliance
    consent_version = getattr(candidate, "consent_version", None)
    if consent_version:
        checks.append({"item": "隐私授权同意", "mark": "✓", "detail": f"已签署告知版本 {consent_version}"})
    else:
        checks.append({"item": "隐私授权同意", "mark": "!", "detail": "缺少隐私同意记录，需补签告知"})

    return checks
