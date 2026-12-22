"""Download published minutes HTML, reject error pages, and store the body.

PDF-only archives are recorded and left untouched. The December 2026 minutes
URL is checked and kept unpublished when it is still a 404.
"""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.request
from pathlib import Path

from lib.fed_parse import article_paragraphs, parse_long_date

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "public" / "data" / "docs"
MEETINGS = ROOT / "public" / "data" / "meetings.json"
EVENTS = ROOT / "public" / "data" / "events.json"
REPORT = ROOT / "public" / "data" / "audit" / "minutes-import.json"

REQUIRED = {
    "2026-01-28": "https://www.federalreserve.gov/monetarypolicy/fomcminutes20260128.htm",
    "2026-03-18": "https://www.federalreserve.gov/monetarypolicy/fomcminutes20260318.htm",
    "2026-04-29": "https://www.federalreserve.gov/monetarypolicy/fomcminutes20260429.htm",
    "2026-06-17": "https://www.federalreserve.gov/monetarypolicy/fomcminutes20260617.htm",
    "2026-07-29": "https://www.federalreserve.gov/monetarypolicy/fomcminutes20260729.htm",
}
UNPUBLISHED = {
    "2026-12-09": "https://www.federalreserve.gov/monetarypolicy/fomcminutes20261209.htm",
}
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
ERROR_PAGE = re.compile(r"page you were looking for|has been moved or no longer exists", re.I)
NAV = re.compile(r"Monetary Policy Principles and Practice|Skip to main content")


def fetch(url: str) -> tuple[int, str]:
    request = urllib.request.Request(url, headers={"User-Agent": "fed-policy-explorer/1.2"})
    try:
        with urllib.request.urlopen(request, timeout=30, context=ssl.create_default_context()) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        return error.code, body


def usable(meeting: dict, status: int, html: str) -> tuple[str, list[str], str | None]:
    if status != 200:
        return f"http_{status}", [], None
    if ERROR_PAGE.search(html) and NAV.search(html):
        return "error_page", [], None
    paragraphs = [item for item in article_paragraphs(html) if len(item) > 40]
    if len(paragraphs) < 8:
        return "thin", [], None
    opening = " ".join(paragraphs[:2])
    year = meeting["end"][:4]
    month = MONTHS[int(meeting["end"][5:7]) - 1]
    if year not in opening or month not in opening:
        return "date_mismatch", [], None
    blob = " ".join(paragraphs)
    if "Federal Open Market Committee" not in blob or "federal funds" not in blob.lower():
        return "structure", [], None
    if NAV.search(opening) and "Minutes of the Federal Open Market Committee" not in opening and "joint meeting" not in opening.lower():
        return "navigation", [], None
    release = None
    match = re.search(r"Last Update:\s*([A-Za-z]+ \d{1,2}, \d{4})", html)
    if match:
        release = parse_long_date(match.group(1))
    return "ok", paragraphs, release


def targets(meetings: list[dict], events: list[dict]) -> list[tuple[dict, str, str]]:
    turn_ids = {
        event["meeting_id"]
        for event in events
        if event.get("meeting_id") and {tag["id"] for tag in event.get("cycle_tags") or []} & {"cycle_first", "cycle_last", "latest"}
    }
    ordered = [meeting for meeting in meetings if meeting.get("kind") != "cancelled"]
    ordered.sort(key=lambda meeting: meeting["end"])
    ids = [meeting["id"] for meeting in ordered]
    wanted = set(turn_ids)
    for index, meeting_id in enumerate(ids):
        if meeting_id not in turn_ids:
            continue
        if index:
            wanted.add(ids[index - 1])
        if index + 1 < len(ids):
            wanted.add(ids[index + 1])
    by_id = {meeting["id"]: meeting for meeting in meetings}
    rows = []
    for meeting_id, url in REQUIRED.items():
        rows.append((by_id[meeting_id], url, "required"))
    for meeting_id in wanted:
        if meeting_id in REQUIRED or meeting_id in UNPUBLISHED:
            continue
        meeting = by_id[meeting_id]
        url = next((item.get("url") or "" for item in meeting.get("documents") or [] if item.get("type") == "minutes" and str(item.get("url") or "").startswith("http")), "")
        if not url or url.lower().endswith(".pdf") or "#" in url:
            continue
        path = DOCS / f"{meeting_id}.json"
        texts = json.loads(path.read_text(encoding="utf-8")).get("texts") or {} if path.exists() else {}
        if texts.get("minutes") or texts.get("historical_minutes"):
            continue
        rows.append((meeting, url, "turn" if meeting_id in turn_ids else "adjacent"))
    return rows


def store(meeting: dict, url: str, paragraphs: list[str], release: str | None) -> None:
    path = DOCS / f"{meeting['id']}.json"
    document = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"id": meeting["id"], "summary": None, "texts": {}}
    document.setdefault("texts", {})["minutes"] = paragraphs
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    meeting["has_minutes_text"] = True
    meeting.pop("minutes_status", None)
    found = False
    for item in meeting.get("documents") or []:
        if item.get("type") == "minutes" and item.get("url") == url:
            found = True
            if release:
                item["release_date"] = release
    if not found:
        meeting.setdefault("documents", []).append({
            "type": "minutes",
            "title": "HTML",
            "url": url,
            "release_date": release,
            "source": "Board of Governors",
        })


def main() -> None:
    meetings = json.loads(MEETINGS.read_text(encoding="utf-8"))
    events = json.loads(EVENTS.read_text(encoding="utf-8"))
    by_id = {meeting["id"]: meeting for meeting in meetings}
    report = []
    for meeting_id, url in UNPUBLISHED.items():
        status, _html = fetch(url)
        report.append({"id": meeting_id, "url": url, "role": "unpublished_check", "status": f"http_{status}", "imported": False})
        if status == 404:
            by_id[meeting_id]["minutes_status"] = "unpublished"
            by_id[meeting_id]["has_minutes_text"] = False
    for meeting, url, role in targets(meetings, events):
        status, html = fetch(url)
        verdict, paragraphs, release = usable(meeting, status, html)
        imported = verdict == "ok"
        if imported:
            store(meeting, url, paragraphs, release)
        report.append({
            "id": meeting["id"],
            "url": url,
            "role": role,
            "status": verdict,
            "release_date": release,
            "paragraphs": len(paragraphs),
            "imported": imported,
        })
        print(meeting["id"], role, verdict, len(paragraphs))
    MEETINGS.write_text(json.dumps(meetings, ensure_ascii=False), encoding="utf-8")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
