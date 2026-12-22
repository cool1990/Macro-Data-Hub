"""Official monthly effective federal funds rate (FRED FEDFUNDS).

FEDFUNDS is the H.15 monthly average. That average covers every calendar day,
so it must not be rebuilt by averaging the business-day series in dff.json.
Values are already in percent: 5.13 is shown as 5.13%, never multiplied by 100.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date

from .core import month_key, parse_iso

DATE_FIELDS = ("observation_date", "date")


class FedFundsError(ValueError):
    pass


def parse_fedfunds_csv(text: str, today: date | None = None) -> list[tuple[str, float | None]]:
    """Parse a FRED-style monthly CSV. Reject HTML, bad dates, and the open month."""
    if text is None:
        raise FedFundsError("空响应")
    stripped = text.lstrip("\ufeff")
    head = stripped[:400].lower()
    if head.startswith("<") or "doctype html" in head or "<html" in head:
        raise FedFundsError("响应是网页而不是月均数据")
    if not stripped.strip():
        raise FedFundsError("月均文件为空")
    reader = csv.DictReader(io.StringIO(stripped))
    if not reader.fieldnames:
        raise FedFundsError("月均文件没有表头")
    fields = {name.strip().lower(): name for name in reader.fieldnames if name}
    date_field = next((fields[name] for name in DATE_FIELDS if name in fields), None)
    if date_field is None:
        raise FedFundsError(f"月均文件缺少日期列: {reader.fieldnames}")
    value_field = None
    for key, original in fields.items():
        if key in {"fedfunds", "value"} or key not in DATE_FIELDS:
            if key not in DATE_FIELDS:
                value_field = original
                break
    if value_field is None:
        raise FedFundsError("月均文件缺少数值列")
    rows: list[tuple[str, float | None]] = []
    seen: set[str] = set()
    previous = None
    for record in reader:
        observed = (record.get(date_field) or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", observed):
            raise FedFundsError(f"月均日期异常: {observed}")
        try:
            parsed = parse_iso(observed)
        except ValueError as exc:
            raise FedFundsError(str(exc)) from exc
        if parsed.day != 1:
            raise FedFundsError(f"月均日期不是月初: {observed}")
        if observed in seen:
            raise FedFundsError(f"月均日期重复: {observed}")
        if previous and observed < previous:
            raise FedFundsError(f"月均日期倒序: {observed}")
        raw = (record.get(value_field) or "").strip()
        if raw in {"", ".", "ND", "NA"}:
            value = None
        else:
            try:
                value = float(raw)
            except ValueError as exc:
                raise FedFundsError(f"月均数值异常: {raw}") from exc
            if value < 0 or value > 30:
                raise FedFundsError(f"月均超出百分比范围: {value}")
        rows.append((observed, value))
        seen.add(observed)
        previous = observed
    if not rows:
        raise FedFundsError("月均文件没有观测")
    return drop_open_month(rows, today or date.today())


def drop_open_month(rows: list[tuple[str, float | None]], today: date) -> list[tuple[str, float | None]]:
    """Do not invent a monthly average for the calendar month still in progress."""
    open_key = f"{today.year:04d}-{today.month:02d}"
    return [item for item in rows if month_key(item[0]) != open_key]


def pending_month(rows: list[tuple[str, float | None]], today: date | None = None) -> str | None:
    """The latest finished month that the official file has not published yet."""
    today = today or date.today()
    published = {month_key(item[0]) for item in rows if item[1] is not None}
    year, month = today.year, today.month
    if month == 1:
        year, month = year - 1, 12
    else:
        month -= 1
    key = f"{year:04d}-{month:02d}"
    if key in published:
        return None
    return key
