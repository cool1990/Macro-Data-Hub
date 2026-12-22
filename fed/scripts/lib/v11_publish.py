"""Publish V1.1 monthly funds data and meeting-material status.

When the historical HTML cache is not in this workspace, meetings and imported
texts already published under public/data are kept. Decisions are re-read from
those texts. Generated JSON is not edited by hand.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

from .acquire import FetchLedger, dates_regressed, looks_like_html, refresh_bytes
from .core import month_diff, trailing_mean, yoy_percent
from .fedfunds import drop_open_month, parse_fedfunds_csv, pending_month
from .materials import (
    STATUS_LABEL,
    apply_statement_hold,
    classify_summary,
    ensure_hold_event,
    normalize_kind,
)

ROOT = Path(__file__).resolve().parents[2]
PUBLIC = ROOT / "public" / "data"
FRED = ROOT / "data" / "snapshot" / "fred"
LEDGER_PATH = ROOT / "data" / "snapshot" / "fetch-status.json"
UA = "fed-policy-explorer/1.1 (research; local build)"

FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"

FEDFUNDS_META = {
    "id": "FEDFUNDS",
    "name": "联邦基金有效利率 · 月均",
    "fred": "FEDFUNDS",
    "source": "FRED FEDFUNDS（美联储 H.15 月均，覆盖当月每个日历日，不是营业日平均）",
    "source_url": "https://fred.stlouisfed.org/series/FEDFUNDS",
    "frequency": "monthly",
    "units": "Percent",
    "seasonal_adjustment": "Not Seasonally Adjusted",
    "revision_note": "官方月度平均值，单位为百分比。未结束的自然月不生成临时月均。",
}


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".partial")
    temporary.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)


def load_ledger() -> FetchLedger:
    ledger = FetchLedger()
    if not LEDGER_PATH.exists():
        return ledger
    raw = load_json(LEDGER_PATH)
    for series_id, item in (raw.get("series") or {}).items():
        entry = ledger.entry(series_id)
        entry.status = item.get("status") or entry.status
        entry.last_attempt_at = item.get("last_attempt_at")
        entry.last_success_at = item.get("last_success_at")
        entry.last_change_at = item.get("last_change_at")
        entry.note = item.get("note") or ""
    return ledger


def save_ledger(ledger: FetchLedger) -> None:
    dump(
        LEDGER_PATH,
        {
            "series": {series_id: entry.as_dict() for series_id, entry in sorted(ledger.entries.items())},
        },
    )


def _download(url: str, timeout: int = 45) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/csv,*/*"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(str(exc)) from exc


def _accept_csv(series_id: str):
    def accept(payload: bytes, previous: bytes | None) -> str | None:
        if looks_like_html(payload):
            return "错误页"
        try:
            text = payload.decode("utf-8-sig", errors="replace")
            if series_id == "FEDFUNDS":
                rows = parse_fedfunds_csv(text, date.today())
            else:
                rows = _basic_rows(text, series_id)
        except ValueError as exc:
            return str(exc)
        if not rows:
            return "空文件"
        if previous:
            try:
                old_text = previous.decode("utf-8-sig", errors="replace")
                if series_id == "FEDFUNDS":
                    old_rows = parse_fedfunds_csv(old_text, date.today())
                else:
                    old_rows = _basic_rows(old_text, series_id)
            except ValueError:
                old_rows = []
            problem = dates_regressed([item[0] for item in old_rows], [item[0] for item in rows])
            if problem and old_rows:
                return problem
        return None

    return accept


def _basic_rows(text: str, series_id: str) -> list[tuple[str, float | None]]:
    import csv
    import io
    import re

    if looks_like_html(text):
        raise ValueError("错误页")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("空文件")
    fields = {name.strip().lower(): name for name in reader.fieldnames if name}
    date_name = fields.get("observation_date") or fields.get("date")
    if not date_name:
        raise ValueError("缺少日期列")
    value_name = next(original for key, original in fields.items() if key not in {"observation_date", "date"})
    rows = []
    previous = None
    for record in reader:
        observed = (record.get(date_name) or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", observed):
            raise ValueError(f"日期异常 {observed}")
        if previous and observed < previous:
            raise ValueError(f"日期倒序 {observed}")
        raw = (record.get(value_name) or "").strip()
        value = None if raw in {"", ".", "ND", "NA"} else float(raw)
        rows.append((observed, value))
        previous = observed
    return rows


def _fetch_series(series_id: str) -> bytes:
    try:
        payload = _download(FRED_URL.format(series_id=series_id))
        if not looks_like_html(payload):
            return payload
    except RuntimeError:
        if series_id not in ("SP500", "NFCI"):
            raise
    if series_id not in ("SP500", "NFCI"):
        raise RuntimeError("FRED 返回错误页")
    # FRED splits its data table between HTML rows and an extra-rows block.
    import re
    html = _download(f"https://fred.stlouisfed.org/data/{series_id}").decode()
    rows = re.findall(r'<th scope="row" class="pe-5">([\d-]+)</th>\s*<td class="pe-5">([^<]*)</td>', html)
    rows += re.findall(r'#([\d-]{10})\|([^\n]*)', html)
    if len(rows) < 2000:
        raise RuntimeError("FRED 历史表不完整")
    return (f"observation_date,{series_id}\n" + "".join(f"{day},{v.strip()}\n" for day, v in rows)).encode()


def extend_sp500(history: bytes, recent: bytes) -> bytes:
    """Keep the imported closes when FRED rolls its ten-year window."""
    old = dict(_basic_rows(history.decode("utf-8-sig"), "SP500"))
    fresh = dict(_basic_rows(recent.decode("utf-8-sig"), "SP500"))
    if not old or not fresh or min(fresh) > max(old):
        raise ValueError("标普 500 更新缺少重叠区间")
    for day, value in fresh.items():
        if value is not None and value > 0 and day > "2026-12-18":
            old[day] = value
    return ("observation_date,SP500\n" + "".join(
        f"{day},{value:.2f}\n" for day, value in sorted(old.items()) if value is not None
    )).encode()


def refresh_fred_csv(series_id: str, offline: bool, ledger: FetchLedger) -> None:
    dest = FRED / f"{series_id}.csv"

    def fetch():
        payload = _fetch_series(series_id)
        if series_id == "SP500":
            return extend_sp500(dest.read_bytes(), payload)
        return payload

    refresh_bytes(
        series_id=series_id,
        dest=dest,
        offline=offline,
        fetcher=fetch,
        accept=_accept_csv(series_id),
        ledger=ledger,
    )


def read_saved_fedfunds(today: date | None = None) -> list[tuple[str, float | None]]:
    path = FRED / "FEDFUNDS.csv"
    if not path.exists():
        return []
    return parse_fedfunds_csv(path.read_text(encoding="utf-8-sig"), today or date.today())


def fedfunds_document(rows: list[tuple[str, float | None]], entry, today: date | None = None) -> dict:
    today = today or date.today()
    observed = [item for item in rows if item[1] is not None]
    pending = pending_month(rows, today)
    note = entry.note or ""
    open_month = f"{today.year:04d}-{today.month:02d}"
    note = (note + " " if note else "") + f"{open_month} 尚未结束，不生成临时月均。"
    if pending:
        note += f" {pending} 官方月均待公布，不沿用上月，也不用营业日临时平均。"
    return {
        "id": "FEDFUNDS",
        "frequency": "monthly",
        "unit": "percent",
        "source": FEDFUNDS_META["source"],
        "source_url": FEDFUNDS_META["source_url"],
        "observation_start": observed[0][0] if observed else None,
        "observation_end": observed[-1][0] if observed else None,
        "pending_month": pending,
        "status": "待公布" if entry.status == "正常" and pending else entry.status,
        "last_success_at": entry.last_success_at,
        "note": note.strip(),
        "points": [[observed_date, value] for observed_date, value in rows],
    }


def reclassify_published(meetings: list[dict], events: list[dict]) -> tuple[list[dict], list[str], dict]:
    """Update meeting kinds, missed holds, and summary status from published docs."""
    review: list[str] = []
    old_has_summary = sum(1 for meeting in meetings if meeting.get("has_summary"))
    before = _coverage_counts(meetings, _existing_status(meetings))
    before["old_has_summary_flag"] = old_has_summary
    docs = PUBLIC / "docs"
    for meeting in meetings:
        normalize_kind(meeting)
        path = docs / f"{meeting['id']}.json"
        document = load_json(path) if path.exists() else None
        texts = (document or {}).get("texts") or {}
        meeting["_texts"] = texts
        paragraphs = texts.get("statement") or []
        if paragraphs:
            note = apply_statement_hold(meeting, paragraphs)
            if note:
                review.append(note)
        summary = (document or {}).get("summary")
        status = classify_summary(summary, meeting)
        meeting["summary_status"] = status
        meeting["summary_label"] = STATUS_LABEL.get(status, status)
        meeting["has_summary"] = status == "complete"
        meeting.pop("_texts", None)
        ensure_hold_event(events, meeting)
    after = _coverage_counts(meetings, {meeting["id"]: meeting.get("summary_status") for meeting in meetings})
    report = {"before": before, "after": after, "review": review}
    return meetings, review, report


def _existing_status(meetings: list[dict]) -> dict[str, str]:
    """Classify the snapshot as it stands before this run rewrites fields."""
    docs = PUBLIC / "docs"
    found = {}
    for meeting in meetings:
        path = docs / f"{meeting['id']}.json"
        document = load_json(path) if path.exists() else None
        texts = (document or {}).get("texts") or {}
        probe = dict(meeting)
        probe["_texts"] = texts
        found[meeting["id"]] = classify_summary((document or {}).get("summary"), probe)
    return found


def _coverage_counts(meetings: list[dict], status_by_id: dict[str, str]) -> dict:
    years: dict[str, dict] = {}
    totals = {"meetings": 0, "complete": 0, "partial": 0, "excerpt": 0, "source_pending": 0, "link_only": 0, "other": 0}
    for meeting in meetings:
        year = str(meeting.get("year"))
        bucket = years.setdefault(
            year,
            {"meetings": 0, "complete": 0, "partial": 0, "excerpt": 0, "source_pending": 0, "link_only": 0},
        )
        status = status_by_id.get(meeting["id"], "unverified")
        bucket["meetings"] += 1
        totals["meetings"] += 1
        if status in bucket:
            bucket[status] += 1
            totals[status] += 1
        else:
            totals["other"] += 1
    return {"totals": totals, "years": years}


def coverage_markdown(report: dict) -> str:
    before = report["before"]["totals"]
    after = report["after"]["totals"]
    lines = [
        "# 会议资料覆盖（V1.1）",
        "",
        "分母是已发布会议索引中的全部会议，不把历史上没有声明或纪要的年份算成这次导入失败。",
        "完整中文总结只统计站内已有的中文决策、经济与风险判断，并且带可核查引用。声明摘录不再计入总结。",
        "",
        "## 变更前后",
        "",
        "| 状态 | 变更前 | 变更后 |",
        "|---|---:|---:|",
        f"| 会议 | {before['meetings']} | {after['meetings']} |",
        f"| 完整中文总结 | {before['complete']} | {after['complete']} |",
        f"| 部分中文总结 | {before['partial']} | {after['partial']} |",
        f"| 仅声明摘录 | {before['excerpt']} | {after['excerpt']} |",
        f"| 已有原文，待总结 | {before['source_pending']} | {after['source_pending']} |",
        f"| 仅官方链接 | {before['link_only']} | {after['link_only']} |",
        "",
        "上一版页面的 `summaries` 是 155：其中 151 条是声明摘录，4 条是完整中文总结。摘录当时也被写成 summary，所以覆盖率偏高。本版只把完整中文总结计入总结数。",
        "",
        "## 按年（变更后）",
        "",
        "| 年 | 会议 | 完整总结 | 部分 | 摘录 | 有原文待总结 | 仅链接 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for year in sorted(report["after"]["years"]):
        bucket = report["after"]["years"][year]
        lines.append(
            f"| {year} | {bucket['meetings']} | {bucket['complete']} | {bucket['partial']} | {bucket['excerpt']} | {bucket['source_pending']} | {bucket['link_only']} |"
        )
    lines.extend(["", "## 仍需人工复核", ""])
    review = report.get("review") or []
    if not review:
        lines.append("没有新的低置信度维持表述。")
    else:
        lines.extend(f"- {item}" for item in review)
    lines.extend(
        [
            "",
            "## 优先材料",
            "",
            "2022-03-16、2023-07-26、2024-07-31、2024-09-18 仍保留人工中文总结、声明和纪要。",
            "2018 年以来其余会议若只有声明摘录，列表标为「仅声明摘录」，不计入完整总结。",
            "没有把私人文件或未核实正文补进仓库。",
            "",
        ]
    )
    return "\n".join(lines)


def build_indicator_points(series: dict) -> dict[str, list]:
    config = load_json(ROOT / "data" / "config" / "indicators.json")
    built = {}
    for item in config:
        source = series.get(item["series"]) or []
        transform = item["transform"]
        if transform == "yoy":
            points = yoy_percent(source)
        elif transform == "diff":
            points = month_diff(source)
        elif transform == "diff_ma3":
            points = trailing_mean(month_diff(source), 3)
        else:
            points = list(source)
        built[item["id"]] = [[observed, None if value is None else round(float(value), 6)] for observed, value in points]
    return built


def read_series_csv(series_id: str) -> list[tuple[str, float | None]]:
    path = FRED / f"{series_id}.csv"
    if not path.exists():
        return []
    return _basic_rows(path.read_text(encoding="utf-8-sig"), series_id)


def _durable_notes(notes: list[str], today: date) -> list[str]:
    transient = ("离线运行", "使用缓存", "数据包已更新", "日历已核对", "本次更新失败", "FEDFUNDS:", "ICSA:", "尚未结束")
    kept = []
    for note in notes:
        if any(token in note for token in transient):
            continue
        if "ICSA 未纳入" in note:
            continue
        if note not in kept:
            kept.append(note)
    month_note = f"{today.year:04d}-{today.month:02d} 尚未结束，不生成临时月均。"
    if month_note not in kept:
        kept.append(month_note)
    return kept


def patch_meta(meta: dict, fed_doc: dict, ledger: FetchLedger, meetings: list[dict], notes: list[str]) -> dict:
    series = meta.setdefault("series", {})
    entry = ledger.entry("FEDFUNDS")
    observed = [point for point in fed_doc["points"] if point[1] is not None]
    series["FEDFUNDS"] = {
        **FEDFUNDS_META,
        "fetched_at": entry.last_success_at,
        "observation_start": fed_doc["observation_start"],
        "observation_end": fed_doc["observation_end"],
        "observations": len(observed),
        "status": fed_doc["status"],
        "last_attempt_at": entry.last_attempt_at,
        "last_success_at": entry.last_success_at,
        "last_change_at": entry.last_change_at,
        "status_note": fed_doc["note"],
    }
    for series_id, item in series.items():
        logged = ledger.entries.get(series_id)
        if not logged:
            item.setdefault("status", "已归档" if series_id == "DFEDTAR" else "使用缓存")
            item.setdefault("last_success_at", item.get("fetched_at"))
            item.setdefault("status_note", "本次没有重新下载，抓取时间沿用上次成功记录。" if series_id != "DFEDTAR" else "历史目标序列已停更，作为归档保留。")
            if series_id == "DFEDTAR":
                item["status"] = "已归档"
            continue
        item["status"] = logged.status
        item["last_attempt_at"] = logged.last_attempt_at
        item["last_success_at"] = logged.last_success_at or item.get("fetched_at")
        item["last_change_at"] = logged.last_change_at
        item["status_note"] = logged.note
        if logged.last_success_at and logged.status == "正常":
            item["fetched_at"] = logged.last_success_at
    latest = meta.setdefault("latest", {})
    if observed:
        latest["fedfunds"] = {"date": observed[-1][0], "value": observed[-1][1]}
    icsa_points = None
    icsa_path = PUBLIC / "indicators" / "icsa.json"
    if icsa_path.exists():
        icsa_points = [point for point in load_json(icsa_path).get("points") or [] if point[1] is not None]
        if icsa_points:
            latest["icsa"] = {"date": icsa_points[-1][0], "value": icsa_points[-1][1]}
            icsa_series = series.setdefault("ICSA", {})
            icsa_series["observations"] = len(icsa_points)
            icsa_series["observation_start"] = icsa_points[0][0]
            icsa_series["observation_end"] = icsa_points[-1][0]
            icsa_series["status"] = ledger.entry("ICSA").status or "正常"
            icsa_series["status_note"] = ""
    counts = _coverage_counts(meetings, {meeting["id"]: meeting.get("summary_status") for meeting in meetings})
    meta["notes"] = _durable_notes(meta.get("notes") or [], date.today())
    coverage = meta.setdefault("coverage", {})
    coverage["summaries"] = counts["totals"]["complete"]
    coverage["summary_complete"] = counts["totals"]["complete"]
    coverage["summary_partial"] = counts["totals"]["partial"]
    coverage["summary_excerpt"] = counts["totals"]["excerpt"]
    coverage["summary_source_pending"] = counts["totals"]["source_pending"]
    coverage["years_materials"] = counts["years"]
    del notes
    meta["generated_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    meta["stale"] = any(
        (series.get(key) or {}).get("status") in {"更新失败", "暂无数据"}
        for key in ("DFF", "FEDFUNDS")
    )
    meta["method"] = (
        "拐点在全历史计算后按视窗筛选。末次要等反向动作出现才确认，因此是事后标签。"
        "1982-09-27 以前不绘制目标利率，也不用有效利率的日常波动推断加降息。"
        "月均是 FRED FEDFUNDS 官方月度值，覆盖当月每个日历日；日度是 H.15 营业日序列，两者不互相推算。"
    )
    return meta


def _guard_published(meetings: list[dict], rows: list[tuple[str, float | None]]) -> list[str]:
    problems = []
    by_id = {meeting["id"]: meeting for meeting in meetings}
    expect = {
        "2021-12-15": ("hold", 0),
        "2022-03-16": ("hike", 25),
        "2023-07-26": ("hike", 25),
        "2024-07-31": ("hold", 0),
        "2024-09-18": ("cut", 50),
    }
    for meeting_id, (decision, delta) in expect.items():
        meeting = by_id.get(meeting_id)
        if not meeting:
            problems.append(f"缺少 {meeting_id}")
            continue
        if meeting.get("decision") != decision or meeting.get("delta_bp") != delta:
            problems.append(f"{meeting_id} 为 {meeting.get('decision')} {meeting.get('delta_bp')}")
    notation = by_id.get("2025-08-22")
    if notation and notation.get("kind") != "notation":
        problems.append(f"2025-08-22 仍是 {notation.get('kind')}")
    if rows:
        values = {item[0][:7]: item[1] for item in rows}
        official = {"1954-07": 0.80, "2020-03": 0.65, "2022-03": 0.20, "2024-09": 5.13}
        for key, expected in official.items():
            got = values.get(key)
            if got is None or abs(got - expected) > 1e-9:
                problems.append(f"FEDFUNDS {key} 为 {got}，期望 {expected}")
    elif not rows:
        problems.append("没有官方月均")
    return problems


def attempt_h15(offline: bool, ledger: FetchLedger, notes: list[str]) -> None:
    """Online runs must try H.15 even when a large CSV is already on disk."""
    import update_data as job

    entry = ledger.entry("H15")
    if offline:
        entry.status = "使用缓存"
        entry.note = "离线运行，未发起 H.15 更新，成功时间保持上次抓取。"
        for series_id in ("DFF", "DGS2", "DGS10"):
            child = ledger.entry(series_id)
            child.status = "使用缓存"
            child.note = entry.note
        notes.append(entry.note)
        return
    entry.last_attempt_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    ok = job.fetch(job.H15_URL, job.H15_ZIP, timeout=40, retries=1, refresh=True)
    if not ok or not job.H15_ZIP.exists():
        entry.status = "使用缓存"
        entry.note = "H.15 本次更新失败，继续使用已校验缓存。"
        for series_id in ("DFF", "DGS2", "DGS10"):
            child = ledger.entry(series_id)
            child.status = "使用缓存"
            child.note = entry.note
        notes.append(entry.note)
        return
    extracted = job.extract_h15(job.H15_ZIP)
    for _code, series_id in job.H15_SERIES.items():
        rows = extracted.get(series_id) or []
        if not rows:
            ledger.entry(series_id).status = "使用缓存"
            ledger.entry(series_id).note = f"H.15 包中没有 {series_id}，保留原文件。"
            continue
        previous = job.FRED / f"{series_id}.csv"
        old_dates = []
        if previous.exists():
            try:
                old_dates = [item[0] for item in _basic_rows(previous.read_text(encoding="utf-8"), series_id)]
            except ValueError:
                old_dates = []
        problem = dates_regressed(old_dates, [item[0] for item in rows]) if old_dates else None
        if problem:
            ledger.entry(series_id).status = "使用缓存"
            ledger.entry(series_id).note = f"已拒绝覆盖：{problem}"
            notes.append(f"{series_id} {problem}")
            continue
        job.write_fred_csv(previous, series_id, rows)
        stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        child = ledger.entry(series_id)
        child.status = "正常"
        child.last_attempt_at = entry.last_attempt_at
        child.last_success_at = stamp
        child.last_change_at = stamp
        child.note = "来自本次 H.15 数据包。"
    entry.status = "正常"
    entry.last_success_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    entry.note = "H.15 数据包已更新。"
    notes.append(entry.note)


def sync_public_dff(ledger: FetchLedger) -> None:
    """Rewrite the public daily file only after the CSV itself changed."""
    import update_data as job

    rows = job.read_fred(job.FRED / "DFF.csv", "DFF")
    points = [[observed, value] for observed, value in rows]
    current = load_json(PUBLIC / "dff.json")
    if current.get("points") == points:
        return
    dump(PUBLIC / "dff.json", {"points": points})
    meta = load_json(PUBLIC / "meta.json")
    observed = [item for item in rows if item[1] is not None]
    if observed and "DFF" in meta.get("series", {}):
        meta["series"]["DFF"]["observation_end"] = observed[-1][0]
        meta["series"]["DFF"]["observations"] = len(observed)
        meta["latest"]["dff"] = {"date": observed[-1][0], "value": observed[-1][1]}
        meta["as_of"] = observed[-1][0]
        meta["coverage"]["dff_end"] = observed[-1][0]
        logged = ledger.entry("DFF")
        if logged.last_success_at:
            meta["series"]["DFF"]["fetched_at"] = logged.last_success_at
        dump(PUBLIC / "meta.json", meta)


def merge_recent_calendar(meetings: list[dict], offline: bool, ledger: FetchLedger, notes: list[str]) -> None:
    from .fed_parse import parse_calendar

    entry = ledger.entry("FOMC_CALENDAR")
    if offline:
        entry.status = "使用缓存"
        entry.note = "离线运行，未核对近期会议日历。"
        notes.append(entry.note)
        return
    url = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
    entry.last_attempt_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    try:
        payload = _download(url, timeout=40)
    except RuntimeError as exc:
        entry.status = "使用缓存"
        entry.note = f"会议日历更新失败，保留已发布索引：{exc}"
        notes.append(entry.note)
        return
    if looks_like_html(payload) and b"fomc-meeting" not in payload.lower():
        entry.status = "使用缓存"
        entry.note = "会议日历响应不是议息日历，已拒绝覆盖。"
        notes.append(entry.note)
        return
    parsed = parse_calendar(payload.decode("utf-8", errors="replace"), url)
    by_end: dict[str, list] = {}
    for meeting in meetings:
        by_end.setdefault(meeting["end"], []).append(meeting)
    added = 0
    today = date.today().isoformat()
    for item in parsed:
        if item["end"] > today:
            continue
        normalize_kind(item)
        existing = by_end.get(item["end"]) or []
        if not existing:
            item["id"] = item["end"]
            item["decision"] = None
            item["decision_status"] = "unverified"
            item["cycle_tags"] = []
            item["has_summary"] = False
            item["summary_status"] = "link_only"
            meetings.append(item)
            by_end[item["end"]] = [item]
            added += 1
            continue
        if len(existing) != 1:
            continue
        known = {(doc.get("type"), doc.get("url")) for doc in existing[0].get("documents") or []}
        for doc in item.get("documents") or []:
            key = (doc.get("type"), doc.get("url"))
            if doc.get("url") and key not in known:
                existing[0].setdefault("documents", []).append(doc)
                known.add(key)
        if existing[0].get("kind") == "scheduled" and item.get("kind") != "scheduled":
            existing[0]["kind"] = item["kind"]
    entry.status = "正常"
    entry.last_success_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    entry.note = f"近期日历已核对，新会议 {added} 场。"
    notes.append(entry.note)


def publish_preserved(offline: bool) -> int:
    """Refresh official monthly funds and reclassify meetings without dropping texts."""
    if not (PUBLIC / "meetings.json").exists() or not (PUBLIC / "dff.json").exists():
        print("没有已发布快照，无法在缺少会议缓存时安全重建。")
        return 1
    ledger = load_ledger()
    notes: list[str] = []
    for series_id in ("FEDFUNDS", "ICSA", "NFCI", "SP500"):
        refresh_fred_csv(series_id, offline, ledger)
        entry = ledger.entry(series_id)
        if entry.note:
            notes.append(f"{series_id}: {entry.status} {entry.note}".strip())
    try:
        rows = read_saved_fedfunds()
    except ValueError as exc:
        print(f"FEDFUNDS 快照无法解析，不覆盖站点：{exc}")
        return 1
    if not rows:
        notes.append("月均暂不可用。")
    fed_doc = fedfunds_document(rows, ledger.entry("FEDFUNDS"))
    attempt_h15(offline, ledger, notes)
    sync_public_dff(ledger)
    meetings = load_json(PUBLIC / "meetings.json")
    events = load_json(PUBLIC / "events.json")
    merge_recent_calendar(meetings, offline, ledger, notes)
    meetings.sort(key=lambda item: (item.get("end") or "", item.get("start") or "", item.get("kind") or ""))
    meetings, review, report = reclassify_published(meetings, events)
    problems = _guard_published(meetings, rows)
    if problems:
        print("校验失败，不覆盖会议与月均文件：")
        for problem in problems:
            print(" -", problem)
        return 1
    series = {series_id: read_series_csv(series_id) for series_id in (
        "PCEPILFE", "PCEPI", "CPIAUCSL", "CPILFESL", "UNRATE", "PAYEMS", "DGS2", "DGS10", "ICSA", "NFCI", "SP500",
    )}
    indicator_points = build_indicator_points({key: series[key] for key in ("ICSA", "NFCI", "SP500")})
    config = load_json(ROOT / "data" / "config" / "indicators.json")
    for item in config:
        if item["id"] not in ("icsa", "nfci", "sp500"):
            item["available"] = True
            continue
        points = indicator_points.get(item["id"]) or []
        observed = [point for point in points if point[1] is not None]
        item["available"] = bool(observed)
        if observed:
            item.pop("unavailable_reason", None)
            dump(
                PUBLIC / "indicators" / (item["id"] + ".json"),
                {
                    "id": item["id"],
                    "unit": item["unit"],
                    "frequency": item["frequency"],
                    "precision": item["precision"],
                    "chart": item["chart"],
                    "zeroLine": item.get("zeroLine", False),
                    "points": points,
                },
            )
        else:
            item["available"] = False
            item["unavailable_reason"] = ledger.entry(item["series"]).note or "没有可用快照。"
    for series_id in ("PCEPILFE", "PCEPI", "CPIAUCSL", "CPILFESL", "PAYEMS"):
        raw_rows = series.get(series_id) or []
        if raw_rows:
            dump(
                PUBLIC / "raw" / f"{series_id}.json",
                {"id": series_id, "points": [[item[0], item[1]] for item in raw_rows]},
            )
    dump(PUBLIC / "fedfunds.json", fed_doc)
    dump(PUBLIC / "meetings.json", meetings)
    dump(PUBLIC / "events.json", events)
    dump(PUBLIC / "indicators.json", [{key: value for key, value in item.items() if key != "points"} for item in config])
    meta = patch_meta(load_json(PUBLIC / "meta.json"), fed_doc, ledger, meetings, notes)
    for item in config:
        if item["id"] not in ("nfci", "sp500") or not item["available"]:
            continue
        key = item["series"]
        entry = ledger.entry(key)
        valid = [p for p in indicator_points[item["id"]] if p[1] is not None]
        meta["latest"][item["id"]] = dict(zip(("date", "value"), valid[-1]))
        meta["series"][key] = {
            "id": key, "name": item["name"], "source_url": f"https://fred.stlouisfed.org/series/{key}",
            "observations": len(valid), "observation_start": valid[0][0], "observation_end": valid[-1][0],
            "status": entry.status, "last_success_at": entry.last_success_at, "status_note": entry.note,
            "revision_note": item["description"],
        }
    dump(PUBLIC / "meta.json", meta)
    dump(PUBLIC / "coverage.json", meta["coverage"])
    manifest = load_json(PUBLIC / "manifest.json") if (PUBLIC / "manifest.json").exists() else {}
    files = list(dict.fromkeys([*(manifest.get("files") or []), "fedfunds.json"]))
    manifest.update({
        "generated_at": meta["generated_at"],
        "as_of": meta.get("as_of"),
        "stale": meta.get("stale", False),
        "files": files,
    })
    dump(PUBLIC / "manifest.json", manifest)
    report_path = ROOT / "docs" / "coverage-v1.1.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(coverage_markdown({**report, "review": review}), encoding="utf-8")
    save_ledger(ledger)
    print(json.dumps({
        "fedfunds": [fed_doc.get("observation_start"), fed_doc.get("observation_end"), fed_doc.get("status")],
        "pending_month": fed_doc.get("pending_month"),
        "summaries": meta["coverage"].get("summary_complete"),
        "excerpts": meta["coverage"].get("summary_excerpt"),
        "review": len(review),
        "icsa": ledger.entry("ICSA").status,
        "offline": offline,
    }, ensure_ascii=False, indent=2))
    return 0
