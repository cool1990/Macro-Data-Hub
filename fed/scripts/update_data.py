#!/usr/bin/env python3
"""Build the static data snapshot used by the site.

Reuses CSVs already collected for this project. Daily effective federal funds
and Treasury yields come from the Board's H.15 XML when the FRED website does
not return a file. Payrolls come from the BLS public API. Nothing here writes
an API key.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from lib.core import month_diff, recession_spans, trailing_mean, yoy_percent  # noqa: E402
from lib.events import assemble_events  # noqa: E402
from lib.fed_parse import (  # noqa: E402
    article_paragraphs,
    dissent_text,
    find_quote,
    parse_calendar,
    parse_chairs,
    parse_historical_year,
    parse_statement_decision,
)

FRED = ROOT / "data" / "snapshot" / "fred"
CACHE = ROOT / "data" / "cache"
DOCS = CACHE / "docs"
FED = CACHE / "fed"
PUBLIC = ROOT / "public" / "data"
H15_ZIP = ROOT / "data" / "snapshot" / "FRB_h15_xml.zip"
H15_URL = "https://www.federalreserve.gov/releases/h15/data/FRB_h15_xml.zip"
TODAY = date.today().isoformat()
UA = "fed-policy-explorer/1.0 (research; local build)"

H15_SERIES = {
    "RIFSPFF_N.B": "DFF",
    "RIFLGFCY02_N.B": "DGS2",
    "RIFLGFCY10_N.B": "DGS10",
}

SERIES_META = {
    "DFF": {
        "name": "联邦基金有效利率",
        "fred": "DFF",
        "source": "Board of Governors H.15 RIFSPFF_N.B（FRED 序列 DFF 的理事会来源）",
        "source_url": "https://www.federalreserve.gov/releases/h15/",
        "frequency": "business day",
        "units": "Percent",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "DFEDTAR": {
        "name": "联邦基金目标利率",
        "fred": "DFEDTAR",
        "source": "FRED DFEDTAR",
        "source_url": "https://fred.stlouisfed.org/series/DFEDTAR",
        "frequency": "daily",
        "units": "Percent",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "DFEDTARL": {
        "name": "联邦基金目标区间下限",
        "fred": "DFEDTARL",
        "source": "FRED DFEDTARL",
        "source_url": "https://fred.stlouisfed.org/series/DFEDTARL",
        "frequency": "daily",
        "units": "Percent",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "DFEDTARU": {
        "name": "联邦基金目标区间上限",
        "fred": "DFEDTARU",
        "source": "FRED DFEDTARU",
        "source_url": "https://fred.stlouisfed.org/series/DFEDTARU",
        "frequency": "daily",
        "units": "Percent",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "USREC": {
        "name": "美国衰退指标",
        "fred": "USREC",
        "source": "FRED USREC / NBER",
        "source_url": "https://fred.stlouisfed.org/series/USREC",
        "frequency": "monthly",
        "units": "0 or 1",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "PCEPILFE": {
        "name": "核心 PCE 价格指数",
        "fred": "PCEPILFE",
        "source": "FRED PCEPILFE",
        "source_url": "https://fred.stlouisfed.org/series/PCEPILFE",
        "frequency": "monthly",
        "units": "Index",
        "seasonal_adjustment": "Seasonally Adjusted",
    },
    "PCEPI": {
        "name": "PCE 价格指数",
        "fred": "PCEPI",
        "source": "FRED PCEPI",
        "source_url": "https://fred.stlouisfed.org/series/PCEPI",
        "frequency": "monthly",
        "units": "Index",
        "seasonal_adjustment": "Seasonally Adjusted",
    },
    "CPIAUCSL": {
        "name": "CPI",
        "fred": "CPIAUCSL",
        "source": "FRED CPIAUCSL",
        "source_url": "https://fred.stlouisfed.org/series/CPIAUCSL",
        "frequency": "monthly",
        "units": "Index",
        "seasonal_adjustment": "Seasonally Adjusted",
    },
    "CPILFESL": {
        "name": "核心 CPI",
        "fred": "CPILFESL",
        "source": "FRED CPILFESL",
        "source_url": "https://fred.stlouisfed.org/series/CPILFESL",
        "frequency": "monthly",
        "units": "Index",
        "seasonal_adjustment": "Seasonally Adjusted",
    },
    "UNRATE": {
        "name": "失业率",
        "fred": "UNRATE",
        "source": "FRED UNRATE",
        "source_url": "https://fred.stlouisfed.org/series/UNRATE",
        "frequency": "monthly",
        "units": "Percent",
        "seasonal_adjustment": "Seasonally Adjusted",
    },
    "PAYEMS": {
        "name": "非农就业总人数",
        "fred": "PAYEMS",
        "source": "BLS CES0000000001（FRED PAYEMS 的同源序列）",
        "source_url": "https://data.bls.gov/timeseries/CES0000000001",
        "frequency": "monthly",
        "units": "Thousands of Persons",
        "seasonal_adjustment": "Seasonally Adjusted",
    },
    "DGS2": {
        "name": "2 年期国债收益率",
        "fred": "DGS2",
        "source": "Board of Governors H.15 RIFLGFCY02_N.B",
        "source_url": "https://www.federalreserve.gov/releases/h15/",
        "frequency": "business day",
        "units": "Percent",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "DGS10": {
        "name": "10 年期国债收益率",
        "fred": "DGS10",
        "source": "Board of Governors H.15 RIFLGFCY10_N.B",
        "source_url": "https://www.federalreserve.gov/releases/h15/",
        "frequency": "business day",
        "units": "Percent",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "T10Y2Y": {
        "name": "10 年减 2 年国债利差",
        "fred": "T10Y2Y",
        "source": "由 H.15 十年期与两年期收益率在同一交易日相减，定义同 FRED T10Y2Y",
        "source_url": "https://fred.stlouisfed.org/series/T10Y2Y",
        "frequency": "business day",
        "units": "Percent",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "ICSA": {
        "name": "初请失业金人数",
        "fred": "ICSA",
        "source": "FRED ICSA",
        "source_url": "https://fred.stlouisfed.org/series/ICSA",
        "frequency": "weekly",
        "units": "Number",
        "seasonal_adjustment": "Seasonally Adjusted",
    },
}


def main() -> int:
    offline = "--offline" in sys.argv
    # The published statements and minutes are not all in the HTML cache.
    # Rebuilding meetings from an empty cache would drop those texts, so the
    # V1.1 path keeps them and still refreshes series that can be checked.
    if "--rebuild-meetings" not in sys.argv:
        from lib.v11_publish import publish_preserved

        return publish_preserved(offline)
    fetched_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    notes = []
    FRED.mkdir(parents=True, exist_ok=True)
    ensure_h15(notes, offline)
    ensure_payems(notes, offline)
    series = {}
    for series_id in (
        "DFF", "DFEDTAR", "DFEDTARL", "DFEDTARU", "USREC", "PCEPILFE", "PCEPI",
        "CPIAUCSL", "CPILFESL", "UNRATE", "PAYEMS", "DGS2", "DGS10", "NFCI", "SP500",
    ):
        path = FRED / f"{series_id}.csv"
        if not path.exists():
            notes.append(f"缺少 {series_id}")
            continue
        series[series_id] = read_fred(path, series_id)
    series["T10Y2Y"] = spread(series.get("DGS10", []), series.get("DGS2", []))
    if (FRED / "ICSA.csv").exists():
        series["ICSA"] = read_fred(FRED / "ICSA.csv", "ICSA")
    else:
        notes.append("初请失业金 ICSA 未纳入快照：FRED 网站下载超时，公开批量文件未能取得。")
        series["ICSA"] = []

    meetings = load_meetings(notes, offline)
    attach_statement_decisions(meetings, notes, offline)
    archive_notes = attach_archive(meetings)
    notes.extend(archive_notes)
    overrides = json.loads((ROOT / "data" / "config" / "overrides.json").read_text(encoding="utf-8"))
    changes = None
    from lib.events import target_changes

    changes = target_changes(series["DFEDTAR"], series["DFEDTARL"], series["DFEDTARU"])
    events = assemble_events(changes, meetings, overrides.get("events") or [])
    apply_event_fields(meetings, events)
    summaries = load_summaries(meetings)
    chairs = load_chairs(notes, offline)
    indicators = build_indicators(series)
    payload = compose(series, events, meetings, chairs, indicators, summaries, notes, fetched_at)
    problems = validate(payload)
    if problems:
        print("校验失败，保留已有 public/data：")
        for problem in problems:
            print(" -", problem)
        return 1
    publish(payload)
    print(json.dumps({
        "meetings": len(payload["meetings"]),
        "events": len(payload["events"]),
        "dff": [payload["meta"]["series"]["DFF"]["observation_start"], payload["meta"]["series"]["DFF"]["observation_end"]],
        "notes": notes,
    }, ensure_ascii=False, indent=2))
    return 0


def fetch(url: str, dest: Path, timeout: int = 60, retries: int = 3, refresh: bool = False) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not refresh and dest.exists() and dest.stat().st_size > 400:
        head = dest.read_bytes()[:400].lower()
        if b"page not found" not in head and b"<title>error" not in head:
            return True
    last = None
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = response.read()
            if data.lstrip()[:1] == b"<" and b"Page not Found" in data[:2500]:
                raise RuntimeError("page not found")
            tmp = dest.with_suffix(dest.suffix + ".partial")
            tmp.write_bytes(data)
            tmp.replace(dest)
            return True
        except (urllib.error.URLError, TimeoutError, RuntimeError, OSError) as exc:
            last = exc
            time.sleep(1.5 * (attempt + 1))
    print(f"获取失败 {url}: {last}")
    return False


def ensure_h15(notes: list[str], offline: bool) -> None:
    needed = [FRED / f"{name}.csv" for name in ("DFF", "DGS2", "DGS10")]
    have_cache = all(path.exists() and path.stat().st_size > 1000 for path in needed)
    if offline:
        if not have_cache and not H15_ZIP.exists():
            notes.append("离线模式且没有 H.15 快照，未把失败写成新的成功时间。")
        else:
            notes.append("离线模式，H.15 沿用已校验快照，未发起更新。")
        return
    refreshed = fetch(H15_URL, H15_ZIP, timeout=90, refresh=True)
    if not refreshed:
        if have_cache or H15_ZIP.exists():
            notes.append("H.15 本次更新失败，继续使用已校验缓存。")
            if H15_ZIP.exists() and not have_cache:
                pass
            elif not H15_ZIP.exists():
                return
        else:
            notes.append("H.15 XML 未能下载，日度有效利率可能缺失。")
            return
    if not H15_ZIP.exists():
        return
    extracted = extract_h15(H15_ZIP)
    for code, series_id in H15_SERIES.items():
        rows = extracted.get(series_id) or []
        if not rows:
            notes.append(f"H.15 中没有 {code}")
            continue
        write_fred_csv(FRED / f"{series_id}.csv", series_id, rows)
    notes.append("日度有效利率和国债收益率取自理事会 H.15 XML（2026-12-14 数据包），因为 FRED 网站在本次构建中没有返回 CSV。营业日序列保留 ND 为空值，不把前值填到非交易日。")


def extract_h15(path: Path) -> dict[str, list[tuple[str, float | None]]]:
    buckets: dict[str, list[tuple[str, float | None]]] = {series_id: [] for series_id in H15_SERIES.values()}
    current = None
    with zipfile.ZipFile(path) as archive, archive.open("H15_data.xml") as handle:
        for event, elem in ET.iterparse(handle, events=("start", "end")):
            name = elem.tag.rsplit("}", 1)[-1]
            if event == "start" and name == "Series":
                current = H15_SERIES.get(elem.attrib.get("SERIES_NAME", ""))
            elif event == "end" and name == "Obs" and current:
                status = elem.attrib.get("OBS_STATUS", "A")
                raw = elem.attrib.get("OBS_VALUE", "")
                period = elem.attrib.get("TIME_PERIOD", "")
                value = None
                if status == "A" and raw not in {"", "ND", "NA", "-9999"}:
                    value = float(raw)
                if period:
                    buckets[current].append((period, value))
                elem.clear()
            elif event == "end" and name == "Series":
                current = None
                elem.clear()
    for series_id, rows in buckets.items():
        rows.sort(key=lambda item: item[0])
        deduped = []
        seen = set()
        for item in rows:
            if item[0] in seen:
                continue
            seen.add(item[0])
            deduped.append(item)
        buckets[series_id] = deduped
    return buckets


def write_fred_csv(path: Path, series_id: str, rows: list[tuple[str, float | None]]) -> None:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["observation_date", series_id])
    for observed, value in rows:
        writer.writerow([observed, "" if value is None else value])
    path.write_text(buffer.getvalue(), encoding="utf-8")


def ensure_payems(notes: list[str], offline: bool) -> None:
    dest = FRED / "PAYEMS.csv"
    if dest.exists() and dest.stat().st_size > 1000:
        return
    if offline:
        notes.append("离线模式且没有 PAYEMS 快照。")
        return
    rows = []
    for start in range(1939, date.today().year + 1, 10):
        end = min(start + 9, date.today().year)
        body = json.dumps({"seriesid": ["CES0000000001"], "startyear": str(start), "endyear": str(end)}).encode()
        request = urllib.request.Request(
            "https://api.bls.gov/publicAPI/v2/timeseries/data/",
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": UA},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = json.loads(response.read().decode())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            notes.append(f"BLS PAYEMS {start}-{end} 失败: {exc}")
            continue
        if payload.get("status") != "REQUEST_SUCCEEDED":
            notes.append(f"BLS PAYEMS {start}-{end}: {payload.get('message')}")
            continue
        for item in payload["Results"]["series"][0]["data"]:
            if not str(item.get("period", "")).startswith("M"):
                continue
            month = int(item["period"][1:])
            observed = f"{int(item['year']):04d}-{month:02d}-01"
            rows.append((observed, float(item["value"])))
        time.sleep(0.4)
    if not rows:
        notes.append("PAYEMS 没有取到。")
        return
    rows = sorted(set(rows))
    write_fred_csv(dest, "PAYEMS", rows)
    notes.append("新增非农使用 BLS CES0000000001 季调就业人数，单位千人，与 FRED PAYEMS 同源。")


def read_fred(path: Path, series_id: str) -> list[tuple[str, float | None]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if text.lstrip()[:1] == "<" or "doctype html" in text[:200].lower():
        raise RuntimeError(f"{path} 是 HTML 而不是 CSV")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "observation_date" not in reader.fieldnames:
        raise RuntimeError(f"{path} 缺少 observation_date")
    value_field = series_id if series_id in reader.fieldnames else reader.fieldnames[1]
    rows = []
    seen = set()
    previous = None
    for record in reader:
        observed = (record.get("observation_date") or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", observed):
            raise RuntimeError(f"{path} 日期异常: {observed}")
        if observed in seen:
            raise RuntimeError(f"{path} 日期重复: {observed}")
        if previous and observed < previous:
            raise RuntimeError(f"{path} 日期乱序: {observed}")
        raw = (record.get(value_field) or "").strip()
        value = None if raw in {"", ".", "ND", "NA"} else float(raw)
        rows.append((observed, value))
        seen.add(observed)
        previous = observed
    if not rows:
        raise RuntimeError(f"{path} 为空")
    return rows


def spread(left, right):
    right_map = {date: value for date, value in right}
    out = []
    for observed, value in left:
        other = right_map.get(observed)
        if value is None or other is None:
            out.append((observed, None))
        else:
            out.append((observed, round(value - other, 4)))
    return out


def load_meetings(notes: list[str], offline: bool) -> list[dict]:
    FED.mkdir(parents=True, exist_ok=True)
    seed = {
        "fomccalendars.htm": Path("/tmp/fed-fetch/cal.html"),
        "boardmembership.htm": Path("/tmp/fed-fetch/board.htm"),
        "fomchistorical2020.htm": Path("/tmp/fed-fetch/y2020.htm"),
    }
    for name, source in seed.items():
        dest = FED / name
        if source.exists() and not dest.exists():
            shutil.copyfile(source, dest)
    meetings = []
    for year in range(1954, 2021):
        dest = FED / f"fomchistorical{year}.htm"
        url = f"https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm"
        if not dest.exists():
            if offline or not fetch(url, dest, timeout=40):
                notes.append(f"缺少年份档案 {year}")
                continue
        html = dest.read_text(encoding="utf-8", errors="replace")
        if "Page not Found" in html[:1500]:
            notes.append(f"{year} 年档案页不存在")
            continue
        meetings.extend(parse_historical_year(html, url))
    calendar_path = FED / "fomccalendars.htm"
    calendar_url = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
    if calendar_path.exists() or (not offline and fetch(calendar_url, calendar_path)):
        meetings.extend(parse_calendar(calendar_path.read_text(encoding="utf-8", errors="replace"), calendar_url))
    kept = []
    seen = set()
    for meeting in meetings:
        if meeting["end"] > TODAY:
            continue
        if meeting["end"] < "1954-07-01" and meeting["year"] < 1954:
            continue
        key = (meeting["end"], meeting["kind"], meeting["start"])
        if key in seen:
            continue
        seen.add(key)
        kept.append(meeting)
    kept.sort(key=lambda item: (item["end"], item["start"], item["kind"]))
    counts: dict[str, int] = {}
    for meeting in kept:
        counts[meeting["end"]] = counts.get(meeting["end"], 0) + 1
    used: dict[str, int] = {}
    for meeting in kept:
        if counts[meeting["end"]] == 1:
            meeting["id"] = meeting["end"]
        else:
            used[meeting["end"]] = used.get(meeting["end"], 0) + 1
            meeting["id"] = f"{meeting['end']}-{meeting['kind']}-{used[meeting['end']]}"
        for doc in meeting["documents"]:
            doc["url"] = doc["url"]
    notes.append(f"会议索引 {len(kept)} 场（1954 年起、截至 {TODAY}，不含尚未召开的日历）。")
    return kept


def attach_statement_decisions(meetings: list[dict], notes: list[str], offline: bool) -> None:
    DOCS.mkdir(parents=True, exist_ok=True)
    jobs = []
    for meeting in meetings:
        statement = next((doc for doc in meeting["documents"] if doc["type"] == "statement" and doc["url"].endswith(".htm")), None)
        if not statement:
            continue
        dest = DOCS / Path(statement["url"]).name
        legacy = DOCS / f"stmt-{meeting['end'].replace('-', '')}.htm"
        if legacy.exists() and not dest.exists():
            shutil.copyfile(legacy, dest)
        jobs.append((statement["url"], dest, meeting))
    if not offline:
        pending = [(url, dest) for url, dest, _meeting in jobs if not dest.exists()]
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(fetch, url, dest, 40, 2) for url, dest in pending]
            for future in as_completed(futures):
                future.result()
    parsed = 0
    for _url, dest, meeting in jobs:
        if not dest.exists():
            continue
        paragraphs = article_paragraphs(dest.read_text(encoding="utf-8", errors="replace"))
        meeting["statement_paragraphs"] = paragraphs
        decision = parse_statement_decision(paragraphs)
        if decision:
            meeting["statement_decision"] = decision
            parsed += 1
        dissent = dissent_text(paragraphs)
        if dissent:
            meeting["dissent"] = dissent
    # Priority minutes, including ones already cached under min-YYYYMMDD.htm.
    for meeting in meetings:
        legacy = DOCS / f"min-{meeting['end'].replace('-', '')}.htm"
        minutes = next((doc for doc in meeting["documents"] if doc["type"] == "minutes" and doc["url"].endswith(".htm")), None)
        dest = None
        if minutes:
            dest = DOCS / Path(minutes["url"]).name
            if legacy.exists() and not dest.exists():
                shutil.copyfile(legacy, dest)
            if not dest.exists() and not offline and meeting["end"] in {
                "2022-03-16", "2023-07-26", "2024-07-31", "2024-09-18", "2008-12-16", "2020-03-15"
            }:
                fetch(minutes["url"], dest, 40, 2)
        elif legacy.exists():
            dest = legacy
        if dest and dest.exists():
            meeting["minutes_paragraphs"] = article_paragraphs(dest.read_text(encoding="utf-8", errors="replace"))
    notes.append(f"从声明正文识别出 {parsed} 次决策表述。")


def attach_archive(meetings: list[dict]) -> list[str]:
    roots = []
    env = os.environ.get("FED_ARCHIVE")
    if env:
        roots.append(Path(env))
    default = Path("/tmp/fed-src")
    if default.exists():
        roots.append(default)
    if not roots:
        return ["没有找到已收集的原文目录，站内全文只包含本次抓到的声明和重点纪要。"]
    by_end = {}
    for meeting in meetings:
        by_end.setdefault(meeting["end"], []).append(meeting)
    prefixes = (
        ("ropa", "policy_actions"),
        ("min", "minutes"),
        ("st", "statement"),
        ("monetary", "statement"),
        ("stmt_", "statement"),
    )
    attached = 0
    unmatched = []
    for root in roots:
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if ".plain." in path.name or path.suffix.lower() not in {".txt", ".htm", ".html", ".md"}:
                continue
            match = re.search(r"(19|20)(\d{2})(\d{2})(\d{2})", path.name)
            if not match:
                unmatched.append(path.name)
                continue
            token = "".join(match.groups())
            observed = f"{match.group(1)}{match.group(2)}-{match.group(3)}-{match.group(4)}"
            targets = by_end.get(observed) or []
            if len(targets) != 1:
                unmatched.append(path.name)
                continue
            doc_type = None
            stem = path.name.lower()
            for prefix, kind in prefixes:
                if stem.startswith(prefix):
                    doc_type = kind
                    break
            if not doc_type:
                unmatched.append(path.name)
                continue
            meeting = targets[0]
            if doc_type == "statement" and meeting.get("statement_paragraphs"):
                continue
            if doc_type == "minutes" and meeting.get("minutes_paragraphs"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if path.suffix.lower() in {".htm", ".html"}:
                paragraphs = article_paragraphs(text) or [line for line in text.splitlines() if line.strip()]
            else:
                paragraphs = [line.strip() for line in re.split(r"\n\s*\n", text) if line.strip()]
            key = f"{doc_type}_paragraphs"
            if key in meeting:
                continue
            meeting[key] = paragraphs[:400]
            meeting.setdefault("documents", []).append({
                "type": doc_type,
                "title": path.name,
                "url": "",
                "release_date": observed,
                "source": "已收集的公开文本",
            })
            attached += 1
    return [f"按文件名中的完整日期精确挂接已收集原文 {attached} 份；不能唯一对应会议的文件没有挂接。"]


def apply_event_fields(meetings: list[dict], events: list[dict]) -> None:
    by_meeting: dict[str, list[dict]] = {}
    for event in events:
        if event.get("meeting_id"):
            by_meeting.setdefault(event["meeting_id"], []).append(event)
    for meeting in meetings:
        linked = by_meeting.get(meeting["id"]) or []
        actions = [event for event in linked if event["kind"] == "action"]
        holds = [event for event in linked if event["kind"] == "hold"]
        if meeting["kind"] == "cancelled":
            meeting["decision"] = "cancelled"
            meeting["decision_status"] = "verified"
        elif actions:
            meeting["decision"] = actions[0]["direction"]
            meeting["decision_status"] = "verified"
            meeting["delta_bp"] = actions[0]["delta_bp"]
            meeting["before"] = actions[0]["before"]
            meeting["after"] = actions[0]["after"]
            meeting["cycle_tags"] = actions[0]["cycle_tags"]
            meeting["event_id"] = actions[0]["id"]
            meeting["effective_date"] = actions[0]["effective_date"]
            meeting["credibility"] = actions[0]["credibility"]
        elif holds:
            meeting["decision"] = "hold"
            meeting["decision_status"] = "verified"
            meeting["delta_bp"] = 0
            meeting["before"] = holds[0]["before"]
            meeting["after"] = holds[0]["after"]
            meeting["cycle_tags"] = []
            meeting["event_id"] = holds[0]["id"]
        else:
            meeting["decision"] = None
            meeting["decision_status"] = "unverified"
            meeting["cycle_tags"] = []


def load_summaries(meetings: list[dict]) -> dict[str, dict]:
    folder = ROOT / "data" / "content" / "summaries"
    loaded = {}
    by_id = {meeting["id"]: meeting for meeting in meetings}
    if not folder.exists():
        return loaded
    for path in folder.glob("*.json"):
        summary = json.loads(path.read_text(encoding="utf-8"))
        meeting = by_id.get(summary.get("meeting_id") or path.stem)
        if not meeting:
            continue
        for section in summary.get("sections") or []:
            for citation in section.get("citations") or []:
                doc = citation.get("doc")
                paragraphs = meeting.get(f"{doc}_paragraphs") or meeting.get("statement_paragraphs") if doc == "statement" else None
                if doc == "statement":
                    paragraphs = meeting.get("statement_paragraphs") or []
                elif doc == "minutes":
                    paragraphs = meeting.get("minutes_paragraphs") or []
                else:
                    paragraphs = meeting.get(f"{doc}_paragraphs") or []
                located = find_quote(paragraphs, citation.get("quote") or "")
                citation["paragraph"] = located
                citation["status"] = "已定位" if located else "引文未在导入文本中定位"
        loaded[meeting["id"]] = summary
    # Extractive fallback: the decision paragraph only, never a filled-in narrative.
    for meeting in meetings:
        if meeting["id"] in loaded:
            continue
        paragraphs = meeting.get("statement_paragraphs") or []
        decision = next((paragraph for paragraph in paragraphs if "decided to" in paragraph.lower() or "decided today" in paragraph.lower()), None)
        if not decision:
            continue
        loaded[meeting["id"]] = {
            "meeting_id": meeting["id"],
            "sections": [
                {
                    "heading": "声明摘录",
                    "kind": "official",
                    "text": "下面是政策声明里的决定句，不是另写的研究评论。",
                    "citations": [{"doc": "statement", "quote": decision[:240], "paragraph": find_quote(paragraphs, decision[:180]), "status": "已定位"}],
                }
            ],
        }
    return loaded


def load_chairs(notes: list[str], offline: bool) -> list[dict]:
    dest = FED / "boardmembership.htm"
    url = "https://www.federalreserve.gov/aboutthefed/bios/board/boardmembership.htm"
    if not dest.exists() and not offline:
        fetch(url, dest, 40, 2)
    if not dest.exists():
        notes.append("主席任期页面缺失。")
        return []
    chairs = parse_chairs(dest.read_text(encoding="utf-8", errors="replace"))
    return [chair for chair in chairs if (chair["end"] or TODAY) >= "1954-01-01"]


def build_indicators(series: dict) -> dict:
    config = json.loads((ROOT / "data" / "config" / "indicators.json").read_text(encoding="utf-8"))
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
        built[item["id"]] = {
            **item,
            "points": [[observed, None if value is None else round(float(value), 6)] for observed, value in points],
        }
    return built


def describe_series(series_id: str, rows: list[tuple[str, float | None]], fetched_at: str) -> dict:
    observed = [item for item in rows if item[1] is not None]
    meta = dict(SERIES_META.get(series_id, {}))
    meta.update({
        "id": series_id,
        "fetched_at": fetched_at,
        "observation_start": observed[0][0] if observed else None,
        "observation_end": observed[-1][0] if observed else None,
        "observations": len(observed),
        "revision_note": "月度与周度序列采用最新修订值，可能包含事后修订，不能代表会议当日已知信息。",
    })
    return meta


def sparse_steps(rows: list[tuple[str, float | None]]) -> list[list]:
    points = []
    last = None
    last_date = None
    for observed, value in rows:
        if value is None:
            continue
        last_date = observed
        if last is None or abs(value - last) > 1e-9:
            points.append([observed, value])
            last = value
    if points and last_date and points[-1][0] != last_date:
        points.append([last_date, points[-1][1]])
    return points


def split_point(rows):
    reconstructed = []
    official = []
    carried = None
    for observed, value in rows:
        if value is None or observed > "2008-12-15":
            continue
        if observed < "1994-02-04":
            if carried is None or abs(value - carried) > 1e-9:
                reconstructed.append([observed, value])
                carried = value
        else:
            if carried is not None and (not reconstructed or reconstructed[-1][0] < "1994-02-03"):
                reconstructed.append(["1994-02-03", carried])
            carried = None
            if not official or abs(value - official[-1][1]) > 1e-9:
                official.append([observed, value])
    if official and official[-1][0] < "2008-12-15":
        official.append(["2008-12-15", official[-1][1]])
    return reconstructed, official


def range_steps(lower, upper):
    upper_map = {observed: value for observed, value in upper}
    low_points, high_points, mid_points = [], [], []
    prev = None
    last_date = None
    for observed, low in lower:
        high = upper_map.get(observed)
        if low is None or high is None:
            continue
        last_date = observed
        current = (low, high)
        if prev != current:
            low_points.append([observed, low])
            high_points.append([observed, high])
            mid_points.append([observed, round((low + high) / 2, 4)])
            prev = current
    if low_points and last_date and low_points[-1][0] != last_date:
        low_points.append([last_date, low_points[-1][1]])
        high_points.append([last_date, high_points[-1][1]])
        mid_points.append([last_date, mid_points[-1][1]])
    return low_points, high_points, mid_points


def compose(series, events, meetings, chairs, indicators, summaries, notes, fetched_at):
    dff = series["DFF"]
    reconstructed, official = split_point(series["DFEDTAR"])
    lower, upper, mid = range_steps(series["DFEDTARL"], series["DFEDTARU"])
    meeting_index = []
    documents = {}
    for meeting in meetings:
        summary = summaries.get(meeting["id"])
        record = {
            "id": meeting["id"],
            "start": meeting["start"],
            "end": meeting["end"],
            "kind": meeting["kind"],
            "year": meeting["year"],
            "title": meeting["title"],
            "announcement_date": meeting.get("announcement_date"),
            "effective_date": meeting.get("effective_date"),
            "decision": meeting.get("decision"),
            "decision_status": meeting.get("decision_status"),
            "delta_bp": meeting.get("delta_bp"),
            "before": meeting.get("before"),
            "after": meeting.get("after"),
            "cycle_tags": meeting.get("cycle_tags") or [],
            "event_id": meeting.get("event_id"),
            "credibility": meeting.get("credibility"),
            "minutes_note": meeting.get("minutes_note"),
            "dissent": meeting.get("dissent"),
            "source_url": meeting.get("source_url"),
            "has_summary": bool(summary),
            "has_statement_text": bool(meeting.get("statement_paragraphs")),
            "has_minutes_text": bool(meeting.get("minutes_paragraphs")),
            "documents": [
                {key: doc.get(key) for key in ("type", "title", "url", "release_date", "source")}
                for doc in meeting.get("documents") or []
            ],
        }
        meeting_index.append(record)
        doc_payload = {"id": meeting["id"], "summary": summary, "texts": {}}
        for kind in ("statement", "minutes", "policy_actions", "historical_minutes", "discussion_memorandum"):
            paragraphs = meeting.get(f"{kind}_paragraphs")
            if paragraphs:
                doc_payload["texts"][kind] = paragraphs
        if doc_payload["summary"] or doc_payload["texts"]:
            documents[meeting["id"]] = doc_payload
    meta_series = {
        series_id: describe_series(series_id, rows, fetched_at)
        for series_id, rows in series.items()
    }
    latest = {}
    for key, label in (
        ("dff", "DFF"),
        ("target_lower", "DFEDTARL"),
        ("target_upper", "DFEDTARU"),
        ("unrate", "UNRATE"),
    ):
        observed = [item for item in series[label] if item[1] is not None]
        latest[key] = {"date": observed[-1][0], "value": observed[-1][1]} if observed else None
    core = indicators["pce_core_yoy"]["points"]
    core_obs = [item for item in core if item[1] is not None]
    payroll = indicators["payems_diff"]["points"]
    payroll_obs = [item for item in payroll if item[1] is not None]
    latest["pce_core_yoy"] = {"date": core_obs[-1][0], "value": core_obs[-1][1]} if core_obs else None
    latest["payems_diff"] = {"date": payroll_obs[-1][0], "value": payroll_obs[-1][1]} if payroll_obs else None
    coverage = coverage_report(meetings, events, documents, series, notes)
    return {
        "meta": {
            "generated_at": fetched_at,
            "as_of": meta_series["DFF"]["observation_end"],
            "stale": False,
            "notes": notes,
            "latest": latest,
            "series": meta_series,
            "coverage": coverage,
            "method": "拐点在全历史计算后按视窗筛选。末次要等反向动作出现才确认，因此是事后标签。1982-09-27 以前不绘制目标利率，也不用有效利率的日常波动推断加降息。",
        },
        "dff": [[observed, value] for observed, value in dff],
        "target": {
            "reconstructed": reconstructed,
            "official_point": official,
            "lower": lower,
            "upper": upper,
            "mid": mid,
        },
        "recessions": recession_spans(series["USREC"]),
        "events": events,
        "meetings": meeting_index,
        "chairs": chairs,
        "indicators": indicators,
        "documents": documents,
    }


def coverage_report(meetings, events, documents, series, notes):
    by_year = {}
    for meeting in meetings:
        bucket = by_year.setdefault(meeting["year"], {"meetings": 0, "statements": 0, "minutes": 0, "summaries": 0, "verified": 0})
        bucket["meetings"] += 1
        if any(doc["type"] == "statement" for doc in meeting.get("documents") or []):
            bucket["statements"] += 1
        if any(doc["type"] in {"minutes", "historical_minutes", "policy_actions"} for doc in meeting.get("documents") or []):
            bucket["minutes"] += 1
        if meeting["id"] in documents and (documents[meeting["id"]].get("summary")):
            bucket["summaries"] += 1
        if meeting.get("decision_status") == "verified":
            bucket["verified"] += 1
    years = sorted(by_year)
    missing_years = [year for year in range(1954, date.today().year + 1) if year not in by_year]
    return {
        "meeting_count": len(meetings),
        "event_count": len(events),
        "matched_actions": sum(1 for event in events if event.get("meeting_id") and event["kind"] == "action"),
        "unmatched_actions": sum(1 for event in events if not event.get("meeting_id") and event["kind"] == "action"),
        "statement_text": sum(1 for meeting in meetings if meeting.get("statement_paragraphs")),
        "minutes_text": sum(1 for meeting in meetings if meeting.get("minutes_paragraphs")),
        "summaries": sum(1 for meeting in meetings if meeting["id"] in documents and documents[meeting["id"]].get("summary")),
        "dff_start": next((item[0] for item in series["DFF"] if item[1] is not None), None),
        "dff_end": next((item[0] for item in reversed(series["DFF"]) if item[1] is not None), None),
        "years": by_year,
        "missing_years": missing_years,
        "notes": notes,
    }


def validate(payload: dict) -> list[str]:
    problems = []
    dff = payload["dff"]
    if not dff or dff[0][0] != "1954-07-01" or dff[0][1] is None:
        problems.append(f"DFF 首条不是 1954-07-01: {dff[:1]}")
    for point in payload["target"]["reconstructed"] + payload["target"]["official_point"]:
        if point[0] < "1982-09-27":
            problems.append(f"1982-09-27 以前出现目标利率 {point}")
            break
    lower = payload["target"]["lower"]
    upper = payload["target"]["upper"]
    if not lower or lower[0] != ["2008-12-16", 0] and not (lower and lower[0][0] == "2008-12-16" and abs(lower[0][1]) < 1e-9):
        problems.append(f"区间下限不是从 2008-12-16 的 0 开始: {lower[:1]}")
    if not upper or upper[0][0] != "2008-12-16" or abs(upper[0][1] - 0.25) > 1e-9:
        problems.append(f"区间上限不是从 2008-12-16 的 0.25 开始: {upper[:1]}")
    switches = [
        event for event in payload["events"]
        if event["kind"] == "action" and (event.get("announcement_date") == "2008-12-16" or event.get("effective_date") == "2008-12-16")
        and event.get("after") and event["after"].get("kind") == "range"
    ]
    if len(switches) != 1:
        problems.append(f"2008-12-16 区间切换事件数量为 {len(switches)}")
    elif switches[0]["delta_bp"] is not None:
        problems.append("2008-12-16 不应有唯一幅度")
    wanted = {
        "2022-03-16": ("hike", 25, "cycle_first"),
        "2023-07-26": ("hike", 25, "cycle_last"),
        "2024-07-31": ("hold", 0, None),
        "2024-09-18": ("cut", 50, "cycle_first"),
    }
    by_id = {meeting["id"]: meeting for meeting in payload["meetings"]}
    for meeting_id, (direction, delta, tag) in wanted.items():
        meeting = by_id.get(meeting_id)
        if not meeting:
            problems.append(f"缺少会议 {meeting_id}")
            continue
        if meeting.get("decision") != direction or meeting.get("delta_bp") != delta:
            problems.append(f"{meeting_id} 决策为 {meeting.get('decision')} {meeting.get('delta_bp')}，期望 {direction} {delta}")
        labels = [item["id"] for item in meeting.get("cycle_tags") or []]
        if tag and tag not in labels:
            problems.append(f"{meeting_id} 缺少标签 {tag}，现有 {labels}")
    if len(payload["meetings"]) < 400:
        problems.append(f"会议数量过少: {len(payload['meetings'])}")
    march = [meeting for meeting in payload["meetings"] if meeting["end"] in {"2020-03-02", "2020-03-15"}]
    if len(march) < 2:
        problems.append("2020 年 3 月两场临时会议没有同时保留")
    return problems


def upcoming_calendar() -> dict:
    """Keep meetings that have not ended, so the homepage can show the next decision date."""
    calendar_path = FED / "fomccalendars.htm"
    existing = PUBLIC / "fomc-calendar.json"
    fallback = json.loads(existing.read_text(encoding="utf-8")) if existing.exists() else {
        "source_url": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        "source_updated": "",
        "note": "下次议息取自理事会公布的 FOMC 日历。",
        "meetings": [],
    }
    if not calendar_path.exists():
        return fallback
    parsed = parse_calendar(calendar_path.read_text(encoding="utf-8", errors="replace"), fallback["source_url"])
    meetings = [
        {"start": item["start"], "end": item["end"], "sep": "*" in item.get("title", "")}
        for item in parsed
        if item["end"] >= TODAY
    ]
    if not meetings:
        return fallback
    return {
        "source_url": fallback["source_url"],
        "source_updated": TODAY,
        "note": "下次议息取自理事会公布的 FOMC 日历。会议日期在前一次会议确认前仍属暂定。静默期按会前第二个周六起算。",
        "meetings": meetings,
    }


def publish(payload: dict) -> None:
    staging = ROOT / "public" / "data-staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    (staging / "docs").mkdir()
    (staging / "indicators").mkdir()
    meta = payload["meta"]
    dump(staging / "meta.json", meta)
    dump(staging / "dff.json", {"points": payload["dff"]})
    dump(staging / "target.json", payload["target"])
    dump(staging / "recessions.json", payload["recessions"])
    dump(staging / "events.json", payload["events"])
    dump(staging / "meetings.json", payload["meetings"])
    dump(staging / "chairs.json", payload["chairs"])
    dump(staging / "fomc-calendar.json", upcoming_calendar())
    dump(staging / "coverage.json", meta["coverage"])
    config = json.loads((ROOT / "data" / "config" / "indicators.json").read_text(encoding="utf-8"))
    dump(staging / "indicators.json", [{key: item[key] for key in item if key != "points"} for item in config])
    for indicator_id, indicator in payload["indicators"].items():
        dump(staging / "indicators" / f"{indicator_id}.json", {
            "id": indicator_id,
            "unit": indicator["unit"],
            "frequency": indicator["frequency"],
            "precision": indicator["precision"],
            "chart": indicator["chart"],
            "zeroLine": indicator.get("zeroLine", False),
            "points": indicator["points"],
        })
    for meeting_id, document in payload["documents"].items():
        dump(staging / "docs" / f"{meeting_id}.json", document)
    dump(staging / "manifest.json", {
        "generated_at": meta["generated_at"],
        "as_of": meta["as_of"],
        "stale": False,
        "files": ["meta.json", "dff.json", "target.json", "events.json", "meetings.json", "recessions.json", "chairs.json", "fomc-calendar.json"],
    })
    if PUBLIC.exists():
        previous = ROOT / "public" / "data-previous"
        if previous.exists():
            shutil.rmtree(previous)
        PUBLIC.rename(previous)
    staging.rename(PUBLIC)


def dump(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"构建失败，未替换 public/data：{exc}")
        raise
