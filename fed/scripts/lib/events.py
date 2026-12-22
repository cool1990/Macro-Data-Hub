"""Build policy events from target-rate changes and parsed meetings."""

from __future__ import annotations

from .core import (
    BuiltEvent,
    PolicyAction,
    TargetLevel,
    direction_and_delta,
    label_actions,
    parse_iso,
    point_level,
    range_level,
)

RECONSTRUCTED_BEFORE = "1994-02-04"


def target_changes(point_rows, lower_rows, upper_rows) -> list[dict]:
    changes = []
    previous: TargetLevel | None = None
    for date, value in point_rows:
        if value is None:
            continue
        level = point_level(float(value))
        if previous is not None and not _same(previous, level):
            changes.append({"date": date, "old": previous, "new": level, "source": "DFEDTAR"})
        previous = level
    lower_map = {date: value for date, value in lower_rows if value is not None}
    upper_map = {date: value for date, value in upper_rows if value is not None}
    for date in sorted(set(lower_map) & set(upper_map)):
        if float(lower_map[date]) > float(upper_map[date]) + 1e-6:
            raise ValueError(f"区间下限高于上限: {date}")
        level = range_level(float(lower_map[date]), float(upper_map[date]))
        if previous is None:
            previous = level
            continue
        if not _same(previous, level):
            changes.append(
                {"date": date, "old": previous, "new": level, "source": "DFEDTARL/DFEDTARU"}
            )
        previous = level
    return changes


def _same(left: TargetLevel, right: TargetLevel) -> bool:
    return (
        left.kind == right.kind
        and abs(left.lower - right.lower) <= 1e-6
        and abs(left.upper - right.upper) <= 1e-6
    )


def _levels_match(parsed: dict | None, level: TargetLevel) -> bool:
    if not parsed or not parsed.get("after"):
        return False
    after = parsed["after"]
    return abs(float(after["lower"]) - level.lower) <= 0.02 and abs(float(after["upper"]) - level.upper) <= 0.02


def assemble_events(changes: list[dict], meetings: list[dict], overrides: list[dict] | None = None) -> list[dict]:
    """Merge each target change with at most one meeting. Holds come only from statements."""
    overrides = overrides or []
    consumed_meetings: set[str] = set()
    actions_for_cycles: list[PolicyAction] = []
    drafted: list[BuiltEvent] = []

    ordered = sorted(changes, key=lambda item: item["date"])
    for change in ordered:
        meeting = _match_meeting(change, meetings, consumed_meetings)
        decision = (meeting or {}).get("statement_decision")
        direction, delta, note = direction_and_delta(change["old"], change["new"])
        if decision and decision.get("direction") in {"hike", "cut", "hold"}:
            # A statement that says hold cannot override an observed target change.
            if not (decision["direction"] == "hold" and direction in {"hike", "cut"}):
                if decision.get("delta_bp") is not None and direction == decision["direction"]:
                    delta = decision["delta_bp"]
                elif decision.get("delta_bp") is None and "没有给出唯一" in (decision.get("note") or ""):
                    delta = None
                    note = decision["note"]
        announcement = None
        meeting_id = None
        unscheduled = False
        if meeting and direction in {"hike", "cut"}:
            meeting_id = meeting["id"]
            announcement = meeting.get("announcement_date") or meeting["end"]
            unscheduled = meeting["kind"] == "unscheduled"
            consumed_meetings.add(meeting_id)
        event_date = announcement or change["date"]
        date_basis = "announcement" if announcement else "effective"
        credibility = "reconstructed" if change["date"] < RECONSTRUCTED_BEFORE and not announcement else "official"
        if credibility == "reconstructed":
            note = (note + " " if note else "") + "1994-02-04 以前的目标利率是历史重建序列。"
        event_id = f"act-{event_date}-{direction or 'ambiguous'}-{change['date']}"
        event = BuiltEvent(
            id=event_id,
            date=event_date,
            date_basis=date_basis,
            effective_date=change["date"],
            announcement_date=announcement,
            direction=direction,
            delta_bp=delta,
            meeting_id=meeting_id,
            credibility=credibility,
            source=change["source"],
            before=change["old"].as_dict(),
            after=change["new"].as_dict(),
            note=note.strip(),
            unscheduled=unscheduled,
            kind="action",
        )
        if not announcement:
            event.note = (event.note + " " if event.note else "") + "缺少公告日，标记按生效日。"
        drafted.append(event)
        if direction in {"hike", "cut"}:
            actions_for_cycles.append(
                PolicyAction(
                    id=event.id,
                    date=event_date,
                    direction=direction,
                    segment="target",
                    delta_bp=delta,
                )
            )

    tags = label_actions(actions_for_cycles)
    for event in drafted:
        event.cycle_tags = tags.get(event.id, [])
        _apply_override(event, overrides)

    holds = []
    for meeting in meetings:
        decision = meeting.get("statement_decision")
        if not decision or decision.get("direction") != "hold":
            continue
        if meeting["id"] in consumed_meetings:
            continue
        after = decision.get("after")
        holds.append(
            BuiltEvent(
                id=f"hold-{meeting['id']}",
                date=meeting.get("announcement_date") or meeting["end"],
                date_basis="announcement",
                effective_date=meeting.get("announcement_date") or meeting["end"],
                announcement_date=meeting.get("announcement_date") or meeting["end"],
                direction="hold",
                delta_bp=0,
                meeting_id=meeting["id"],
                credibility="official",
                source="FOMC statement",
                source_url=_statement_url(meeting),
                before=after,
                after=after,
                note="声明写明维持目标区间。",
                unscheduled=meeting["kind"] == "unscheduled",
                kind="hold",
            ).as_dict()
        )
    return [event.as_dict() for event in drafted] + holds


def _statement_url(meeting: dict) -> str:
    for doc in meeting.get("documents") or []:
        if doc["type"] == "statement":
            return doc["url"]
    return meeting.get("source_url") or ""


def _match_meeting(change: dict, meetings: list[dict], consumed: set[str]) -> dict | None:
    candidates = []
    change_date = parse_iso(change["date"])
    for meeting in meetings:
        if meeting["id"] in consumed or meeting["kind"] == "cancelled":
            continue
        announcement = meeting.get("announcement_date") or meeting.get("end")
        if not announcement:
            continue
        announced = parse_iso(announcement)
        gap = (change_date - announced).days
        if 0 <= gap <= 3:
            decision = meeting.get("statement_decision")
            score = 0
            if _levels_match(decision, change["new"]):
                score += 5
            if decision and decision.get("direction") in {"hike", "cut"}:
                score += 2
            if gap == 0:
                score += 1
            candidates.append((score, -gap, meeting))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    best = candidates[0]
    if len(candidates) > 1 and candidates[1][0] == best[0] and candidates[1][1] == best[1]:
        return None
    return best[2]


def _apply_override(event: BuiltEvent, overrides: list[dict]) -> None:
    for override in overrides:
        if override.get("match_announcement_date") and event.announcement_date != override["match_announcement_date"]:
            if event.effective_date != override["match_announcement_date"]:
                continue
        elif override.get("match_effective_date") and event.effective_date != override["match_effective_date"]:
            continue
        elif not override.get("match_announcement_date") and not override.get("match_effective_date"):
            continue
        if "direction" in override and override["direction"]:
            event.direction = override["direction"]
        if "delta_bp" in override:
            event.delta_bp = override["delta_bp"]
        if override.get("reason"):
            event.note = override["reason"]
        if override.get("source_url"):
            event.source_url = override["source_url"]
        if override.get("credibility"):
            event.credibility = override["credibility"]
