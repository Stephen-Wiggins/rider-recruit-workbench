from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.state_machine import (
    ALL_CANDIDATE_STATUSES,
    ALLOWED_TRANSITIONS,
    CandidateStatus,
    StateTransitionError,
    assert_transition,
    can_transition,
)

# Build all 8x8 = 64 ordered (source, target) state pairs
ALL_64_PAIRS = [(src, dst) for src in ALL_CANDIDATE_STATUSES for dst in ALL_CANDIDATE_STATUSES]

# Valid shortest paths from 'new' to reach every state cleanly via API
PATH_FROM_NEW: dict[CandidateStatus, list[CandidateStatus]] = {
    CandidateStatus.NEW: [],
    CandidateStatus.COLLECTING: [CandidateStatus.COLLECTING],
    CandidateStatus.COMPLETE: [CandidateStatus.COLLECTING, CandidateStatus.COMPLETE],
    CandidateStatus.BOOKED: [CandidateStatus.COLLECTING, CandidateStatus.COMPLETE, CandidateStatus.BOOKED],
    CandidateStatus.INTERVIEWED: [
        CandidateStatus.COLLECTING,
        CandidateStatus.COMPLETE,
        CandidateStatus.BOOKED,
        CandidateStatus.INTERVIEWED,
    ],
    CandidateStatus.HIRED: [
        CandidateStatus.COLLECTING,
        CandidateStatus.COMPLETE,
        CandidateStatus.BOOKED,
        CandidateStatus.INTERVIEWED,
        CandidateStatus.HIRED,
    ],
    CandidateStatus.REJECTED: [CandidateStatus.REJECTED],
    CandidateStatus.HANDOFF: [CandidateStatus.HANDOFF],
}


def test_total_state_pair_count_is_64() -> None:
    assert len(ALL_CANDIDATE_STATUSES) == 8
    assert len(ALL_64_PAIRS) == 64


@pytest.mark.parametrize("src,dst", ALL_64_PAIRS, ids=[f"{s.value}_to_{d.value}" for s, d in ALL_64_PAIRS])
def test_state_machine_unit_all_64_pairs(src: CandidateStatus, dst: CandidateStatus) -> None:
    """AC2: Exhaustive unit verification of all 64 (src, dst) candidate status transitions."""
    expected_allowed = dst in ALLOWED_TRANSITIONS[src]
    assert can_transition(src, dst) is expected_allowed

    if expected_allowed:
        cur, tgt = assert_transition(src, dst)
        assert (cur, tgt) == (src, dst)
    else:
        with pytest.raises(StateTransitionError) as exc_info:
            assert_transition(src, dst)
        assert src.value in str(exc_info.value)
        assert dst.value in str(exc_info.value)


def test_state_machine_http_api_all_64_pairs(client: TestClient, auth_headers: dict[str, str]) -> None:
    """AC2: Exhaustive HTTP API verification across all 64 ordered state pairs."""
    checked = 0
    for idx, (src, dst) in enumerate(ALL_64_PAIRS):
        c_resp = client.post(
            "/api/v1/candidates",
            headers=auth_headers,
            json={
                "name": f"状态机测{idx:02d}",
                "phone": f"1390064{idx:04d}",
                "area_text": "浦东新区张江镇",
                "job_type": "fulltime",
                "source_channel": "state_machine_test",
            },
        )
        assert c_resp.status_code == 201, c_resp.text
        cid = c_resp.json()["id"]

        # Move candidate from 'new' to 'src' along a legal path
        for step in PATH_FROM_NEW[src]:
            r_step = client.post(
                f"/api/v1/candidates/{cid}/status",
                headers=auth_headers,
                json={"target_status": step.value, "reason": "状态准备理由"},
            )
            assert r_step.status_code == 200, f"Setup {step.value} failed: {r_step.text}"

        # Now attempt src -> dst
        r = client.post(
            f"/api/v1/candidates/{cid}/status",
            headers=auth_headers,
            json={"target_status": dst.value, "reason": "符合流转测试理由"},
        )
        expected_allowed = dst in ALLOWED_TRANSITIONS[src]
        if expected_allowed:
            assert r.status_code == 200, f"Expected legal {src.value}->{dst.value} to pass, got {r.status_code}: {r.text}"
            assert r.json()["status"] == dst.value
        else:
            assert r.status_code == 409, f"Expected illegal {src.value}->{dst.value} to be 409, got {r.status_code}: {r.text}"
            body = r.json()
            assert body["code"] == "INVALID_STATE_TRANSITION"
            assert "message" in body
        checked += 1

    assert checked == 64
