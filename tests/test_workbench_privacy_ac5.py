from __future__ import annotations

from fastapi.testclient import TestClient

from app.services.vault_mock import mask_name, mask_phone, redact_text_for_llm


def test_masked_default_detokenize_reason_and_reject_reason(client: TestClient, auth_headers: dict[str, str]) -> None:
    """AC5: Masked phone by default, detokenize requires reason + writes vault audit, reject requires reason, edits leave audit trail."""
    raw_phone = "13800138000"
    raw_name = "王明轩"

    created = client.post(
        "/api/v1/candidates",
        headers=auth_headers,
        json={
            "name": raw_name,
            "phone": raw_phone,
            "birth_ym": "1996-08",
            "area_text": "浦东新区张江镇",
            "job_type": "fulltime",
            "has_ebike": False,
            "health_cert": "none",
            "source_channel": "privacy_test",
        },
    )
    assert created.status_code == 201
    cand = created.json()
    cid = cand["id"]

    # Plaintext phone & name must NEVER appear in candidate creation, list, or detail responses
    assert cand["phone_masked"] == "138****8000"
    assert cand["name_masked"] == "王**"
    assert raw_phone not in created.text
    assert raw_name not in created.text

    lst = client.get("/api/v1/candidates", headers=auth_headers)
    assert raw_phone not in lst.text
    assert raw_name not in lst.text

    det = client.get(f"/api/v1/candidates/{cid}", headers=auth_headers)
    assert det.status_code == 200
    assert raw_phone not in det.text
    assert any(chk["mark"] == "✓" for chk in det.json()["qualification_checks"])
    assert any(chk["mark"] == "!" for chk in det.json()["qualification_checks"])

    # Detokenize without reason -> 422
    r_bad_detok = client.post(
        "/api/v1/vault/detokenize",
        headers=auth_headers,
        json={"token": cand["phone_token"], "reason": " "},
    )
    assert r_bad_detok.status_code == 422

    # Detokenize with valid reason -> returns plaintext + writes vault audit log
    r_ok_detok = client.post(
        "/api/v1/vault/detokenize",
        headers=auth_headers,
        json={"token": cand["phone_token"], "reason": "电话确认到站面试时间"},
    )
    assert r_ok_detok.status_code == 200
    dj = r_ok_detok.json()
    assert dj["value"] == raw_phone
    assert dj["audit_id"]

    audits = client.get("/api/v1/vault/audits", headers=auth_headers).json()
    assert any(a["id"] == dj["audit_id"] and a["action"] == "detokenize" and a["reason"] == "电话确认到站面试时间" for a in audits)

    # Field edit leaves field audit trail
    patched = client.patch(
        f"/api/v1/candidates/{cid}",
        headers=auth_headers,
        json={"has_ebike": True, "health_cert": "holding", "edit_reason": "电话复核确认自带电动车与健康证"},
    )
    assert patched.status_code == 200
    fa = patched.json()["field_audits"]
    edited_fields = {a["field_name"] for a in fa}
    assert {"has_ebike", "health_cert"}.issubset(edited_fields)

    # Reject without reason -> 422 REASON_REQUIRED
    r_bad_rej = client.post(
        f"/api/v1/candidates/{cid}/status",
        headers=auth_headers,
        json={"target_status": "rejected", "reason": ""},
    )
    assert r_bad_rej.status_code == 422
    assert r_bad_rej.json()["code"] == "REASON_REQUIRED"

    # Reject with explicit reason -> 200 + persisted reason
    r_ok_rej = client.post(
        f"/api/v1/candidates/{cid}/status",
        headers=auth_headers,
        json={"target_status": "rejected", "reason": "候选人期望跑单城市不在本批次招聘范围内"},
    )
    assert r_ok_rej.status_code == 200
    assert r_ok_rej.json()["status"] == "rejected"
    assert "不在本批次招聘范围内" in r_ok_rej.json()["rejected_reason"]


def test_masking_and_pre_llm_redaction_helpers() -> None:
    assert mask_phone("13800138000") == "138****8000"
    assert mask_name("王小骑") == "王**"
    redacted = redact_text_for_llm("手机号13800138000，身份证110101199501011234，银行卡6222021234567890123")
    assert "13800138000" not in redacted
    assert "138****8000" in redacted
    assert "110101199501011234" not in redacted
    assert "6222021234567890123" not in redacted
