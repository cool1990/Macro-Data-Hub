"""Separate official excerpts from Chinese summaries, and recover missed holds."""

from __future__ import annotations

import re

from .fed_parse import parse_statement_decision

COMPLETE_HEADINGS = ("决策", "通胀", "就业", "增长")


def has_cjk(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def classify_summary(summary: dict | None, meeting: dict) -> str:
    """Return a material-status code. Excerpts are not Chinese summaries."""
    if summary and summary.get("sections"):
        sections = summary.get("sections") or []
        headings = [section.get("heading") or "" for section in sections]
        body = "\n".join((section.get("text") or "") for section in sections)
        if any(heading == "声明摘录" for heading in headings) or "不是另写的研究评论" in body:
            return "excerpt"
        cited = any(section.get("citations") for section in sections)
        joined = " ".join(headings)
        has_decision = "决策" in joined
        has_context = any(token in joined for token in ("通胀", "就业", "增长", "风险"))
        if has_cjk(body) and has_decision and has_context and cited:
            return "complete"
        if has_cjk(body) and (has_decision or has_context):
            return "partial"
        if body.strip():
            return "excerpt"
    texts = meeting.get("_texts") or {}
    if any(texts.get(kind) for kind in ("statement", "minutes", "historical_minutes", "policy_actions")):
        return "source_pending"
    documents = meeting.get("documents") or []
    if any(doc.get("url") for doc in documents):
        return "link_only"
    if meeting.get("kind") == "cancelled":
        return "unpublished"
    return "unverified"


STATUS_LABEL = {
    "complete": "完整中文总结",
    "partial": "部分中文总结",
    "excerpt": "仅声明摘录",
    "source_pending": "已有原文，待总结",
    "link_only": "仅官方链接",
    "unpublished": "未公开",
    "import_pending": "待导入",
    "unverified": "待核实",
}


def normalize_kind(meeting: dict) -> None:
    title = (meeting.get("title") or "").lower()
    if "notation" in title:
        meeting["kind"] = "notation"
    elif "cancel" in title:
        meeting["kind"] = "cancelled"
    elif meeting.get("kind") == "scheduled" and ("unscheduled" in title or "conference call" in title):
        meeting["kind"] = "unscheduled"


def apply_statement_hold(meeting: dict, paragraphs: list[str]) -> str | None:
    """Fill a missed hold when the statement names the federal funds rate.

    Verified actions are left untouched. A hold whose level cannot be read
    stays unverified and is returned for the review list.
    """
    if meeting.get("decision_status") == "verified" and meeting.get("decision") in {"hike", "cut", "hold", "cancelled"}:
        return None
    if meeting.get("kind") in {"cancelled", "notation"}:
        return None
    decision = parse_statement_decision(paragraphs)
    if not decision or decision.get("direction") != "hold":
        if _mentions_funds_decision(paragraphs):
            return f"{meeting.get('id')} 声明提到联邦基金利率决定，但未能可靠解析"
        return None
    if decision.get("confidence") == "low" or not decision.get("after"):
        return f"{meeting.get('id')} 维持表述置信度不足，保持未核实"
    after = decision["after"]
    meeting["decision"] = "hold"
    meeting["decision_status"] = "verified"
    meeting["delta_bp"] = 0
    meeting["before"] = after
    meeting["after"] = after
    meeting["cycle_tags"] = meeting.get("cycle_tags") or []
    meeting["credibility"] = "official"
    if not meeting.get("effective_date"):
        meeting["effective_date"] = meeting.get("announcement_date") or meeting.get("end")
    meeting["event_id"] = meeting.get("event_id") or f"hold-{meeting['id']}"
    return None


def _mentions_funds_decision(paragraphs: list[str]) -> bool:
    text = " ".join(paragraphs)
    return bool(
        re.search(
            r"decided(?: today)? to .{0,80}federal funds rate",
            text,
            re.I,
        )
    )


def hold_event(meeting: dict) -> dict:
    level = meeting.get("after")
    when = meeting.get("announcement_date") or meeting.get("end")
    return {
        "id": f"hold-{meeting['id']}",
        "date": when,
        "date_basis": "announcement",
        "effective_date": meeting.get("effective_date") or when,
        "announcement_date": when,
        "direction": "hold",
        "delta_bp": 0,
        "meeting_id": meeting["id"],
        "cycle_tags": [],
        "credibility": "official",
        "source": "FOMC statement",
        "source_url": _statement_url(meeting),
        "before": level,
        "after": level,
        "note": "声明写明维持联邦基金目标。",
        "unscheduled": meeting.get("kind") == "unscheduled",
        "kind": "hold",
    }


def _statement_url(meeting: dict) -> str:
    for doc in meeting.get("documents") or []:
        if doc.get("type") == "statement" and doc.get("url"):
            return doc["url"]
    return meeting.get("source_url") or ""


def ensure_hold_event(events: list[dict], meeting: dict) -> None:
    if meeting.get("decision") != "hold" or meeting.get("decision_status") != "verified":
        return
    if any(event.get("meeting_id") == meeting["id"] and event.get("kind") == "hold" for event in events):
        return
    if any(event.get("meeting_id") == meeting["id"] and event.get("kind") == "action" for event in events):
        return
    events.append(hold_event(meeting))
