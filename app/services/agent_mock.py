from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import AgentSession
from app.services.vault_mock import redact_text_for_llm

SEVEN_FIELDS = [
    "name",
    "phone",
    "birth_ym",
    "area_text",
    "job_type",
    "has_ebike",
    "start_text",
]


def create_agent_session(db: Session, source_channel: str = "qrcode_station") -> AgentSession:
    sess = AgentSession(source_channel=source_channel, collected_json="{}", messages_json="[]")
    db.add(sess)
    db.commit()
    db.refresh(sess)
    return sess


def handle_agent_message(db: Session, session_id: str, raw_text: str) -> dict[str, Any]:
    sess = db.get(AgentSession, session_id)
    if sess is None:
        raise KeyError(f"Agent session not found: {session_id}")

    safe_text = redact_text_for_llm(raw_text)
    collected: dict[str, Any] = json.loads(sess.collected_json or "{}")
    history: list[dict[str, str]] = json.loads(sess.messages_json or "[]")
    history.append({"role": "user", "text": safe_text})

    actions: list[str] = []

    if any(k in safe_text for k in ("人工", "专员", "投诉", "电话")):
        actions.append("handoff")
        reply = "已为你转接招聘专员，请稍候，专员将通过工作台跟进联系你。"
        quick_replies = ["继续 AI 报名"]
    else:
        # Lightweight Contract v1 mock slot extraction
        if "我叫" in raw_text:
            m = re.search(r"我叫([^\s，,。]{1,6})", raw_text)
            if m:
                collected["name"] = m.group(1)
        if re.search(r"1[3-9]\d{9}", raw_text):
            collected["phone"] = "[REDACTED_PHONE]"
        m_ym = re.search(r"(19\d{2}|20\d{2})[-年/.](0?[1-9]|1[0-2])", raw_text)
        if m_ym:
            ym = f"{m_ym.group(1)}-{int(m_ym.group(2)):02d}"
            collected["birth_ym"] = ym
            now = datetime.now(UTC)
            if (now.year - int(m_ym.group(1))) * 12 + (now.month - int(m_ym.group(2))) < 18 * 12:
                actions.append("end_minor")
        for area in ("浦东", "张江", "徐汇", "静安", "闵行", "长宁"):
            if area in raw_text:
                collected["area_text"] = area
                break
        if "全职" in raw_text:
            collected["job_type"] = "fulltime"
        elif "兼职" in raw_text:
            collected["job_type"] = "parttime"
        if "有电动车" in raw_text or "自带" in raw_text:
            collected["has_ebike"] = True
        elif "没车" in raw_text or "无车" in raw_text:
            collected["has_ebike"] = False
        for kw in ("明天", "下周", "随时", "本周"):
            if kw in raw_text:
                collected["start_text"] = kw
                break

        done_fields = [f for f in SEVEN_FIELDS if f in collected]
        if "end_minor" in actions:
            reply = "根据用工合规规定，配送骑手需年满 18 周岁，暂无法办理报名，感谢咨询。"
            quick_replies = []
        elif len(done_fields) >= len(SEVEN_FIELDS):
            actions.append("show_stations")
            reply = "7 项报名信息已全部收集完成，已为你推荐就近可约站点。"
            quick_replies = ["预约张江站点", "转人工"]
        else:
            missing = [f for f in SEVEN_FIELDS if f not in collected]
            reply = f"已收到（脱敏后送入模型），已完成 {len(done_fields)}/7 项，接下来请补充：{missing[0]}。"
            quick_replies = ["浦东张江全职", "有电动车明天到岗", "转人工"]

    history.append({"role": "assistant", "text": reply})
    sess.collected_json = json.dumps(collected, ensure_ascii=False)
    sess.messages_json = json.dumps(history[-20:], ensure_ascii=False)
    db.commit()

    done_fields = [f for f in SEVEN_FIELDS if f in collected]
    return {
        "reply": reply,
        "quick_replies": quick_replies,
        "progress": {
            "done": len(done_fields),
            "total": len(SEVEN_FIELDS),
            "fields": done_fields,
        },
        "actions": actions,
    }


def build_candidate_dialog_summary(
    area_text: str | None,
    job_type: str,
    has_ebike: bool | None,
    start_text: str | None,
    source_channel: str,
) -> str:
    """Generate a PII-free AI conversation summary (mock of Task 1 output)."""
    jt_map = {"fulltime": "全职", "parttime": "兼职", "undecided": "待定"}
    ebike_txt = "自带电动车" if has_ebike is True else ("暂无电动车（可租车）" if has_ebike is False else "车辆待确认")
    raw = (
        f"求职者经【{source_channel}】渠道与 AI 助手完成初筛对话："
        f"意向区域 {area_text or '待补充'}，偏好 {jt_map.get(job_type, '待定')}，"
        f"{ebike_txt}，预计到岗：{start_text or '沟通确认'}；已查阅计酬与健康证政策说明。"
    )
    return redact_text_for_llm(raw)
