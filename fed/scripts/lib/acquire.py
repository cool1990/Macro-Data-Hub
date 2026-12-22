"""Guarded downloads. A cache is a fallback, not proof that this run refreshed data."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


def looks_like_html(payload: bytes | str) -> bool:
    if isinstance(payload, str):
        raw = payload.encode("utf-8", errors="replace")
    else:
        raw = payload
    head = raw.lstrip()[:500].lower()
    return head.startswith(b"<") or b"<!doctype html" in head or b"<html" in head or b"page not found" in head


def dates_regressed(previous: list[str], proposed: list[str]) -> str | None:
    """Block a file that starts later, ends earlier, or is sharply shorter."""
    if not previous or not proposed:
        return "空文件" if not proposed else None
    if proposed[0] > previous[0]:
        return "覆盖起点变晚"
    if proposed[-1] < previous[-1]:
        return "日期倒退"
    if len(proposed) < int(len(previous) * 0.9):
        return "异常截断"
    return None


def bounds_conflict(lower: list[tuple[str, float]], upper: list[tuple[str, float]]) -> str | None:
    upper_map = {observed: value for observed, value in upper}
    for observed, value in lower:
        other = upper_map.get(observed)
        if other is None:
            continue
        if value > other + 1e-6:
            return f"下限高于上限 {observed}"
    return None


@dataclass
class FetchLedgerEntry:
    status: str = "暂无数据"
    last_attempt_at: str | None = None
    last_success_at: str | None = None
    last_change_at: str | None = None
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "last_attempt_at": self.last_attempt_at,
            "last_success_at": self.last_success_at,
            "last_change_at": self.last_change_at,
            "note": self.note,
        }


@dataclass
class FetchLedger:
    entries: dict[str, FetchLedgerEntry] = field(default_factory=dict)

    def entry(self, series_id: str) -> FetchLedgerEntry:
        if series_id not in self.entries:
            self.entries[series_id] = FetchLedgerEntry()
        return self.entries[series_id]


def utc_now(now: datetime | None = None) -> str:
    current = now or datetime.now(timezone.utc)
    return current.replace(microsecond=0).isoformat()


def refresh_bytes(
    *,
    series_id: str,
    dest: Path,
    offline: bool,
    fetcher,
    accept,
    ledger: FetchLedger,
    now: datetime | None = None,
) -> bytes | None:
    """Try to replace dest. On any rejection, keep the previous bytes.

    fetcher() returns bytes or raises. accept(new, previous) returns an error
    string, or None when the new payload may replace the file.
    Offline never calls fetcher and never writes a new success time.
    """
    entry = ledger.entry(series_id)
    previous = dest.read_bytes() if dest.exists() and dest.stat().st_size > 0 else None
    if offline:
        if previous is None:
            entry.status = "暂无数据"
            entry.note = "离线且没有已校验快照"
        else:
            entry.status = "使用缓存"
            entry.note = "离线运行，未发起更新，成功时间保持上次抓取"
        return previous
    entry.last_attempt_at = utc_now(now)
    try:
        payload = fetcher()
    except Exception as exc:  # noqa: BLE001 - the caller records the failure and keeps cache
        entry.status = "更新失败" if previous is None else "使用缓存"
        entry.note = f"更新失败，保留已有快照：{exc}" if previous is not None else f"更新失败且没有快照：{exc}"
        return previous
    if payload is None:
        entry.status = "更新失败" if previous is None else "使用缓存"
        entry.note = "更新没有返回内容"
        return previous
    if looks_like_html(payload):
        entry.status = "更新失败" if previous is None else "使用缓存"
        entry.note = "响应是错误页，已拒绝覆盖"
        return previous
    problem = accept(payload, previous)
    if problem:
        entry.status = "更新失败" if previous is None else "使用缓存"
        entry.note = f"已拒绝覆盖：{problem}"
        return previous
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_suffix(dest.suffix + ".partial")
    temporary.write_bytes(payload)
    temporary.replace(dest)
    changed = previous != payload
    stamp = utc_now(now)
    entry.last_success_at = stamp
    if changed or entry.last_change_at is None:
        entry.last_change_at = stamp
    entry.status = "正常"
    entry.note = ""
    return payload
