"""Calendar dates, series transforms, and the turning-point rules.

Dates are US calendar dates (YYYY-MM-DD). They are never converted through a
timezone, so a date cannot shift by a day.
"""

from __future__ import annotations

import calendar
import datetime as dt
import math
import re
from dataclasses import dataclass, field

ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def parse_iso(value: str) -> dt.date:
    match = ISO_RE.fullmatch(value or "")
    if not match:
        raise ValueError(f"不是日历日期: {value!r}")
    year, month, day = (int(match.group(i)) for i in range(1, 4))
    return dt.date(year, month, day)


def iso(value: dt.date) -> str:
    return value.isoformat()


def add_days(value: str, days: int) -> str:
    return iso(parse_iso(value) + dt.timedelta(days=days))


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def month_key(value: str) -> str:
    parsed = parse_iso(value)
    return f"{parsed.year:04d}-{parsed.month:02d}"


def month_end(value: str) -> str:
    parsed = parse_iso(value)
    last = calendar.monthrange(parsed.year, parsed.month)[1]
    return iso(dt.date(parsed.year, parsed.month, last))


def month_start(value: str) -> str:
    parsed = parse_iso(value)
    return iso(dt.date(parsed.year, parsed.month, 1))


Point = tuple[str, float | None]


def yoy_percent(points: list[Point]) -> list[Point]:
    """(this month / same month last year - 1) * 100. Missing months stay null."""
    by_month: dict[str, float | None] = {}
    for date, value in points:
        by_month[month_key(date)] = value
    out: list[Point] = []
    for date, value in points:
        parsed = parse_iso(date)
        prev = f"{parsed.year - 1:04d}-{parsed.month:02d}"
        base = by_month.get(prev)
        if value is None or base is None or base == 0:
            out.append((date, None))
        else:
            out.append((date, (value / base - 1.0) * 100.0))
    return out


def month_diff(points: list[Point]) -> list[Point]:
    """Difference versus the previous calendar month. A gap is null, not bridged."""
    by_month = {month_key(date): value for date, value in points}
    out: list[Point] = []
    for date, value in points:
        parsed = parse_iso(date)
        year, month = add_months(parsed.year, parsed.month, -1)
        prev = by_month.get(f"{year:04d}-{month:02d}")
        if value is None or prev is None:
            out.append((date, None))
        else:
            out.append((date, value - prev))
    return out


def trailing_mean(points: list[Point], window: int) -> list[Point]:
    """Mean of this month and the previous window-1 calendar months, all required."""
    by_month = {month_key(date): value for date, value in points}
    out: list[Point] = []
    for date, _value in points:
        parsed = parse_iso(date)
        values: list[float] = []
        ok = True
        for step in range(window):
            year, month = add_months(parsed.year, parsed.month, -step)
            item = by_month.get(f"{year:04d}-{month:02d}")
            if item is None:
                ok = False
                break
            values.append(item)
        out.append((date, sum(values) / window if ok else None))
    return out


def recession_spans(points: list[Point]) -> list[dict[str, str]]:
    """Merge consecutive USREC months of 1 into [month start, month end]."""
    spans: list[dict[str, str]] = []
    active: dict[str, str] | None = None
    for date, value in points:
        if value == 1:
            start = month_start(date)
            end = month_end(date)
            if active and add_days(active["end"], 1) == start:
                active["end"] = end
            else:
                if active:
                    spans.append(active)
                active = {"start": start, "end": end}
        elif active:
            spans.append(active)
            active = None
    if active:
        spans.append(active)
    return spans


@dataclass
class TargetLevel:
    kind: str  # point | range
    lower: float
    upper: float

    def as_dict(self) -> dict:
        return {"kind": self.kind, "lower": self.lower, "upper": self.upper}


def point_level(value: float) -> TargetLevel:
    return TargetLevel("point", value, value)


def range_level(lower: float, upper: float) -> TargetLevel:
    return TargetLevel("range", lower, upper)


def _near(left: float, right: float, tol: float = 1e-6) -> bool:
    return abs(left - right) <= tol


def infer_direction(old: TargetLevel, new: TargetLevel) -> str | None:
    if new.lower > old.upper + 1e-6:
        return "hike"
    if new.upper < old.lower - 1e-6:
        return "cut"
    return None


def direction_and_delta(old: TargetLevel, new: TargetLevel) -> tuple[str | None, float | None, str]:
    """Return direction, delta in basis points, and a note.

    A parallel move of a range, or a point-target change, has one magnitude.
    A width change or a switch between a point and a range keeps delta empty.
    The midpoint gap is never used as an official move.
    """
    if old.kind == "point" and new.kind == "point":
        delta = (new.lower - old.lower) * 100.0
        if _near(delta, 0):
            return "hold", 0.0, ""
        return ("hike" if delta > 0 else "cut"), _magnitude(delta), ""
    if old.kind == "range" and new.kind == "range":
        lower_bp = (new.lower - old.lower) * 100.0
        upper_bp = (new.upper - old.upper) * 100.0
        if _near(lower_bp, 0) and _near(upper_bp, 0):
            return "hold", 0.0, ""
        if _near(lower_bp, upper_bp):
            return ("hike" if lower_bp > 0 else "cut"), _magnitude(lower_bp), "上下限同幅移动"
        return infer_direction(old, new), None, "区间宽度变化，没有唯一的官方幅度"
    return (
        infer_direction(old, new),
        None,
        "目标在单一点与区间之间切换，没有唯一的官方幅度",
    )


@dataclass
class PolicyAction:
    id: str
    date: str
    direction: str  # hike | cut
    segment: str = "target"
    delta_bp: float | None = None
    note: str = ""


def label_cycles(actions: list[PolicyAction], mark_latest: bool = True) -> dict[str, list[str]]:
    """Label one continuous, verifiable segment.

    Holds are not in this list. The first action has an unknown prior direction,
    so it is "首个可见动作" and is not called the start of a cycle. A reversal
    opens a new cycle and marks the previous run's last same-direction action
    as 末次. An unfinished run is 最近一次, never 末次.
    """
    tags: dict[str, list[str]] = {action.id: [] for action in actions}
    if not actions:
        return tags
    tags[actions[0].id].append("first_visible")
    anchored = False
    run_start = 0
    count = len(actions)
    while run_start < count:
        cursor = run_start + 1
        while cursor < count and actions[cursor].direction == actions[run_start].direction:
            cursor += 1
        run_end = cursor - 1
        closed = cursor < count
        if anchored:
            _add(tags, actions[run_start].id, "cycle_first")
        if closed:
            _add(tags, actions[run_end].id, "cycle_last")
            anchored = True
            run_start = cursor
        else:
            if mark_latest:
                _add(tags, actions[run_end].id, "latest")
            break
    return tags


def label_actions(actions: list[PolicyAction]) -> dict[str, list[str]]:
    """Label each segment separately. Only the last segment can be 最近一次."""
    groups: list[tuple[str, list[PolicyAction]]] = []
    for action in actions:
        if not groups or groups[-1][0] != action.segment:
            groups.append((action.segment, [action]))
        else:
            groups[-1][1].append(action)
    tags: dict[str, list[str]] = {}
    last = len(groups) - 1
    for index, (_segment, items) in enumerate(groups):
        tags.update(label_cycles(items, mark_latest=index == last))
    return tags


def _add(tags: dict[str, list[str]], key: str, tag: str) -> None:
    if tag not in tags[key]:
        tags[key].append(tag)


TAG_ZH = {
    "first_visible": "首个可见动作",
    "cycle_first": "首次",
    "cycle_last": "末次",
    "latest": "最近一次",
}


def sparse_changes(rows: list[Point]) -> list[tuple[str, float, float]]:
    """(date, old, new) when a numeric series changes. Nulls break continuity."""
    changes: list[tuple[str, float, float]] = []
    previous: float | None = None
    for date, value in rows:
        if value is None:
            previous = None
            continue
        if previous is not None and not _near(value, previous):
            changes.append((date, previous, value))
        previous = value
    return changes


def _magnitude(value: float) -> float:
    rounded = round(abs(value), 1)
    if abs(rounded - round(rounded)) < 1e-9:
        return float(int(round(rounded)))
    return rounded


def round_bp(value: float | None) -> float | None:
    if value is None:
        return None
    rounded = round(value, 1)
    if math.isclose(rounded, round(rounded), abs_tol=1e-9):
        return float(int(round(rounded)))
    return rounded


@dataclass
class BuiltEvent:
    id: str
    date: str
    date_basis: str
    effective_date: str | None
    announcement_date: str | None
    direction: str | None
    delta_bp: float | None
    meeting_id: str | None
    cycle_tags: list[str] = field(default_factory=list)
    credibility: str = "official"
    source: str = ""
    source_url: str = ""
    before: dict | None = None
    after: dict | None = None
    note: str = ""
    unscheduled: bool = False
    kind: str = "action"  # action | hold

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "date": self.date,
            "date_basis": self.date_basis,
            "effective_date": self.effective_date,
            "announcement_date": self.announcement_date,
            "direction": self.direction,
            "delta_bp": self.delta_bp,
            "meeting_id": self.meeting_id,
            "cycle_tags": [
                {"id": tag, "label": TAG_ZH[tag]} for tag in self.cycle_tags if tag in TAG_ZH
            ],
            "credibility": self.credibility,
            "source": self.source,
            "source_url": self.source_url,
            "before": self.before,
            "after": self.after,
            "note": self.note,
            "unscheduled": self.unscheduled,
            "kind": self.kind,
        }
