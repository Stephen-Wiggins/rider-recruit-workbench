from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import load_settings

DEFAULT_JWT_SECRET = "demo-workbench-jwt-hs256-secret"
DEFAULT_WEBHOOK_SECRET = "demo-contract-v1-hmac-secret"

ALL_WORKBENCH_SCOPES: tuple[str, ...] = (
    "candidates:read",
    "candidates:write",
    "leads:import",
    "stations:read",
    "stations:write",
    "bookings:read",
    "bookings:write",
    "outbox:read",
    "outbox:dispatch",
    "vault:tokenize",
    "vault:detokenize",
    "vault:audits:read",
)

ROLE_DEFAULT_SCOPES: dict[str, tuple[str, ...]] = {
    "recruiter": (
        "candidates:read",
        "candidates:write",
        "leads:import",
        "stations:read",
        "stations:write",
        "bookings:read",
        "bookings:write",
        "outbox:read",
        "outbox:dispatch",
        "vault:tokenize",
        "vault:detokenize",
        "vault:audits:read",
    ),
    "lead": ALL_WORKBENCH_SCOPES,
    "admin": ALL_WORKBENCH_SCOPES,
    "auditor": (
        "candidates:read",
        "stations:read",
        "bookings:read",
        "outbox:read",
        "vault:audits:read",
    ),
}


@dataclass(frozen=True)
class StaffUser:
    user_id: str
    username: str
    name: str
    employee_no: str
    role: str  # recruiter | lead | admin | auditor
    station_ids: tuple[str, ...] = ()
    area_keywords: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ALL_WORKBENCH_SCOPES


# Synthetic demo recruiter accounts (no real PII)
DEMO_STAFF_ACCOUNTS: dict[str, tuple[str, StaffUser]] = {
    "recruiter_zhang": (
        "Demo@2026",
        StaffUser(
            user_id="rec_001",
            username="recruiter_zhang",
            name="张敏",
            employee_no="EMP-1001",
            role="recruiter",
            station_ids=("ST-PD-01", "ST-PD-02"),
            area_keywords=("浦东", "张江", "金桥", "陆家嘴"),
        ),
    ),
    "recruiter_li": (
        "Demo@2026",
        StaffUser(
            user_id="rec_002",
            username="recruiter_li",
            name="李强",
            employee_no="EMP-1002",
            role="recruiter",
            station_ids=("ST-XH-01", "ST-JA-01"),
            area_keywords=("徐汇", "静安", "漕河泾", "徐家汇"),
        ),
    ),
    "recruiter_wang": (
        "Demo@2026",
        StaffUser(
            user_id="rec_003",
            username="recruiter_wang",
            name="王芳",
            employee_no="EMP-1003",
            role="lead",
            station_ids=("ST-MH-01",),
            area_keywords=("闵行", "莘庄", "虹桥", "长宁"),
        ),
    ),
    "admin_chen": (
        "Admin@2026",
        StaffUser(
            user_id="rec_admin",
            username="admin_chen",
            name="陈明",
            employee_no="EMP-0001",
            role="admin",
            station_ids=("ST-PD-01", "ST-PD-02", "ST-XH-01", "ST-JA-01", "ST-MH-01"),
            area_keywords=(),
        ),
    ),
}

RECRUITER_POOL: list[StaffUser] = [
    DEMO_STAFF_ACCOUNTS["recruiter_zhang"][1],
    DEMO_STAFF_ACCOUNTS["recruiter_li"][1],
    DEMO_STAFF_ACCOUNTS["recruiter_wang"][1],
]

STAFF_BY_ID: dict[str, StaffUser] = {u.user_id: u for _, u in DEMO_STAFF_ACCOUNTS.values()}


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def issue_staff_jwt(
    user: StaffUser,
    secret: str | None = None,
    ttl_seconds: int | None = None,
    scopes: tuple[str, ...] | list[str] | None = None,
) -> str:
    cfg = load_settings()
    signing_secret = secret or cfg.staff_jwt_secret
    ttl = ttl_seconds if ttl_seconds is not None else cfg.jwt_ttl_seconds
    now = int(time.time())
    effective_scopes = list(scopes) if scopes is not None else list(user.scopes or ROLE_DEFAULT_SCOPES.get(user.role, ()))
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user.user_id,
        "username": user.username,
        "name": user.name,
        "employee_no": user.employee_no,
        "role": user.role,
        "scopes": effective_scopes,
        "iat": now,
        "exp": now + ttl,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(signing_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def decode_staff_jwt(token: str, secret: str | None = None) -> dict[str, Any]:
    cfg = load_settings()
    signing_secret = secret or cfg.staff_jwt_secret
    if cfg.app_env.strip().lower() == "production" and (
        not signing_secret or signing_secret == DEFAULT_JWT_SECRET
    ):
        raise RuntimeError("Production requires a non-default STAFF_JWT_SECRET")

    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Malformed JWT token")
    h_b64, p_b64, s_b64 = parts
    header = json.loads(_b64url_decode(h_b64).decode("utf-8"))
    if header.get("alg") != "HS256":
        raise ValueError("Only HS256 JWT is supported")

    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    expected_sig = hmac.new(signing_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    actual_sig = _b64url_decode(s_b64)
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise ValueError("Invalid JWT signature")
    payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
    if int(payload.get("exp", 0)) <= int(time.time()):
        raise ValueError("JWT token expired")
    if not str(payload.get("sub") or "").strip():
        raise ValueError("Missing JWT subject")
    return payload


_bearer = HTTPBearer(auto_error=False)


def get_current_staff(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> StaffUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHORIZED", "message": "Missing or invalid Bearer JWT"},
        )
    try:
        payload = decode_staff_jwt(credentials.credentials)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "STAFF_AUTH_MISCONFIGURED", "message": str(exc)},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": f"Invalid staff JWT: {exc}"},
        ) from exc

    uid = str(payload.get("sub", ""))
    role = str(payload.get("role", "recruiter"))
    raw_scopes = payload.get("scopes")
    if isinstance(raw_scopes, list):
        scopes = tuple(str(s) for s in raw_scopes)
    else:
        scopes = ROLE_DEFAULT_SCOPES.get(role, ())

    if uid in STAFF_BY_ID:
        base = STAFF_BY_ID[uid]
        return StaffUser(
            user_id=base.user_id,
            username=base.username,
            name=base.name,
            employee_no=base.employee_no,
            role=base.role,
            station_ids=base.station_ids,
            area_keywords=base.area_keywords,
            scopes=scopes,
        )
    return StaffUser(
        user_id=uid or "rec_custom",
        username=str(payload.get("username", uid)),
        name=str(payload.get("name", "招聘专员")),
        employee_no=str(payload.get("employee_no", "EMP-9999")),
        role=role,
        scopes=scopes,
    )


def require_scope(scope: str):
    def _dep(staff: StaffUser = Depends(get_current_staff)) -> StaffUser:
        if "*" not in staff.scopes and scope not in staff.scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "STAFF_SCOPE_FORBIDDEN",
                    "message": f"Missing required scope: {scope}",
                },
            )
        return staff

    return _dep
