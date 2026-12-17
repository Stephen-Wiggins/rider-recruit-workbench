from __future__ import annotations

import hashlib
import hmac
import re

from sqlalchemy.orm import Session

from app.auth import StaffUser
from app.config import load_settings
from app.models import VaultAuditLog, VaultToken

PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)")
IDCARD_RE = re.compile(r"(?<!\d)(\d{17}[\dXx])(?!\d)")
BANKCARD_RE = re.compile(r"(?<!\d)(\d{16,19})(?!\d)")


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D+", "", raw or "")
    if len(digits) == 13 and digits.startswith("86"):
        digits = digits[2:]
    return digits


def mask_phone(raw: str) -> str:
    digits = normalize_phone(raw)
    if len(digits) == 11:
        return f"{digits[:3]}****{digits[-4:]}"
    if len(digits) >= 7:
        return f"{digits[:3]}****{digits[-2:]}"
    return "***"


def mask_name(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return "*"
    if len(s) == 1:
        return f"{s}*"
    return f"{s[0]}{'*' * (len(s) - 1)}"


def redact_text_for_llm(text: str) -> str:
    """Redact phones, national IDs, and bank card numbers before any LLM call."""
    out = PHONE_RE.sub(lambda m: mask_phone(m.group(1)), text)
    out = IDCARD_RE.sub("[ID_REDACTED]", out)
    out = BANKCARD_RE.sub("[CARD_REDACTED]", out)
    return out


def compute_deterministic_token(pii_type: str, raw_value: str) -> str:
    """Deterministic HMAC-SHA256 vault token per type+normalized value so phone_token dedup works reliably."""
    cfg = load_settings()
    norm = normalize_phone(raw_value) if pii_type == "phone" else (raw_value or "").strip()
    digest = hmac.new(
        cfg.staff_jwt_secret.encode("utf-8"),
        f"vault:{pii_type}:{norm}".encode(),
        hashlib.sha256,
    ).hexdigest()[:24]
    prefix = "tok_ph_" if pii_type == "phone" else "tok_nm_"
    return f"{prefix}{digest}"


def vault_tokenize(
    db: Session,
    pii_type: str,
    raw_value: str,
    operator_id: str = "system",
    operator_name: str = "系统",
) -> tuple[str, str]:
    norm = normalize_phone(raw_value) if pii_type == "phone" else (raw_value or "").strip()
    if not norm:
        raise ValueError(f"Empty {pii_type} value cannot be tokenized")
    token = compute_deterministic_token(pii_type, norm)
    masked = mask_phone(norm) if pii_type == "phone" else mask_name(norm)

    existing = db.get(VaultToken, token)
    if existing is None:
        db.add(
            VaultToken(
                token=token,
                pii_type=pii_type,
                plaintext_value=norm,
                masked_value=masked,
            )
        )
        db.add(
            VaultAuditLog(
                token=token,
                action="tokenize",
                reason="intake_tokenization",
                operator_id=operator_id,
                operator_name=operator_name,
            )
        )
        db.flush()
    return token, masked


def vault_detokenize(
    db: Session,
    token: str,
    reason: str,
    operator: StaffUser,
) -> tuple[str, str, str]:
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 2:
        raise ValueError("查看完整敏感信息必须填写具体理由（至少 2 个字）")
    record = db.get(VaultToken, token)
    if record is None:
        raise KeyError(f"Vault token not found: {token}")
    audit = VaultAuditLog(
        token=token,
        action="detokenize",
        reason=clean_reason,
        operator_id=operator.user_id,
        operator_name=operator.name,
    )
    db.add(audit)
    db.flush()
    return record.plaintext_value, record.masked_value, audit.id
