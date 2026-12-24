"""Parsers for Federal Reserve HTML. No network access."""

from __future__ import annotations

import re
from html import unescape

from .core import parse_iso

MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

HEADING_RE = re.compile(
    r"^(?P<m1>[A-Za-z]+)\s+(?P<d1>\d{1,2})"
    r"(?:\s*[-–]\s*(?:(?P<m2>[A-Za-z]+)\s+)?(?P<d2>\d{1,2}))?"
    r"(?:\s*\((?P<paren>[^)]*)\))?"
    r"(?:\s+(?P<kind>Meeting|Conference Call))?"
    r"\s*[-–]\s*(?P<year>\d{4})\s*$"
)

DATE_LONG_RE = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(\d{1,2}),\s+(\d{4})",
    re.I,
)

RATE_RE = re.compile(
    r"(?:(\d+)\s*[-–]\s*)?(\d+)\s*/\s*(\d+)|(\d+(?:\.\d+)?)"
)


def strip_tags(value: str) -> str:
    text = re.sub(r"(?is)<script[\s\S]*?</script>", " ", value)
    text = re.sub(r"(?is)<style[\s\S]*?</style>", " ", text)
    text = re.sub(r"(?is)<[^>]+>", " ", text)
    text = unescape(text).replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def article_paragraphs(html: str) -> list[str]:
    """Paragraphs from the Fed article column, in reading order."""
    start = html.find("col-xs-12 col-sm-8 col-md-8")
    if start < 0:
        start = html.find('id="article"')
    if start < 0:
        start = 0
    chunk = html[start:]
    stop = chunk.lower().find("last update:")
    if stop > 0:
        chunk = chunk[:stop]
    paragraphs = []
    for raw in re.findall(r"(?is)<p\b[\s\S]*?</p>", chunk):
        text = strip_tags(raw)
        if not text:
            continue
        if text.startswith("An official website") or text.startswith("Official websites use"):
            continue
        if "Secure .gov websites" in text:
            continue
        text = re.sub(r"\s*Share(?:\s*-->)+\s*", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            paragraphs.append(text)
    return paragraphs


def _month(name: str) -> int:
    value = MONTHS.get(name.lower())
    if not value:
        raise ValueError(f"无法识别月份: {name}")
    return value


def _iso(year: int, month: int, day: int) -> str:
    return f"{year:04d}-{month:02d}-{day:02d}"


def parse_long_date(text: str) -> str | None:
    match = DATE_LONG_RE.search(text or "")
    if not match:
        return None
    return _iso(int(match.group(3)), _month(match.group(1)), int(match.group(2)))


def parse_heading(text: str) -> dict | None:
    cleaned = re.sub(r"\s+", " ", text).strip()
    match = HEADING_RE.match(cleaned)
    if not match:
        return None
    year = int(match.group("year"))
    month1 = _month(match.group("m1"))
    day1 = int(match.group("d1"))
    month2 = _month(match.group("m2")) if match.group("m2") else month1
    day2 = int(match.group("d2")) if match.group("d2") else day1
    start_year = year - 1 if month2 < month1 else year
    paren = (match.group("paren") or "").lower()
    kind_word = (match.group("kind") or "").lower()
    if "cancel" in paren:
        kind = "cancelled"
    elif "notation" in paren:
        kind = "notation"
    elif "unscheduled" in paren or "conference" in kind_word:
        kind = "unscheduled"
    else:
        kind = "scheduled"
    return {
        "start": _iso(start_year, month1, day1),
        "end": _iso(year, month2, day2),
        "kind": kind,
        "title": cleaned,
        "year": year,
    }


DOC_RULES = [
    ("statement", ("statement",), ("monetary", "press/monetary")),
    ("minutes", ("minutes", "minute"), ("fomcminutes", "fomcmoa", "fomchmoa")),
    ("implementation_note", ("implementation note",), ("a1.htm",)),
    ("press_conference", ("press conference",), ("fomcpresconf", "fomcpressconf")),
    ("policy_actions", ("record of policy actions", "policy actions", "minutes of actions"), ("fomcropa", "fomcmoa")),
    ("historical_minutes", ("historical minutes",), ("fomchistmin", "histmin")),
    ("discussion_memorandum", ("memorandum of discussion", "memoranda of discussion"), ("memodisc", "fomcmod")),
    ("transcript", ("transcript",), ("meeting.pdf", "confcall")),
    ("agenda", ("agenda",), ("agenda",)),
    ("beige_book", ("beige book",), ("beigebook",)),
    ("greenbook", ("greenbook",), ("greenbook", "gbpt")),
    ("bluebook", ("bluebook",), ("bluebook",)),
    ("tealbook", ("tealbook",), ("tealbook",)),
    ("sep", ("sep", "projection", "summary of economic projections"), ("fomcproj", "sep")),
    ("presentation", ("presentation",), ("material",)),
    ("staff_memos", ("memos",), ("fomc-memos",)),
    ("press_release", ("press release",), ("pressreleases", "press/")),
]


def classify_document(label: str, href: str) -> str:
    text_label = re.sub(r"\s+", " ", label or "").strip().lower()
    href_l = (href or "").lower()
    if "implementation note" in text_label or re.search(r"monetary\d{8}a1", href_l):
        return "implementation_note"
    if "historical minutes" in text_label or "fomchistmin" in href_l or "histmin" in href_l:
        return "historical_minutes"
    if "record of policy" in text_label or "fomcropa" in href_l:
        return "policy_actions"
    if "memorand" in text_label and "discussion" in text_label:
        return "discussion_memorandum"
    if "fomcminutes" in href_l or text_label == "minutes" or text_label.startswith("minutes"):
        return "minutes"
    if "press conference" in text_label or "fomcpresconf" in href_l or "fomcpressconf" in href_l:
        return "press_conference"
    if "beige book" in text_label or "beigebook" in href_l:
        return "beige_book"
    if "tealbook" in text_label or "tealbook" in href_l:
        return "tealbook"
    if "greenbook" in text_label or "greenbook" in href_l or "gbpt" in href_l:
        return "greenbook"
    if "bluebook" in text_label or "bluebook" in href_l:
        return "bluebook"
    if text_label.startswith("sep") or "fomcproj" in href_l:
        return "sep"
    if "transcript" in text_label or href_l.endswith("meeting.pdf") or "confcall" in href_l:
        return "transcript"
    if "agenda" in text_label:
        return "agenda"
    if "statement" in text_label or re.search(r"monetary\d{8}a\.htm", href_l) or "/press/monetary/" in href_l:
        return "statement"
    if "memo" in text_label:
        return "staff_memos"
    if "presentation" in text_label:
        return "presentation"
    if "press release" in text_label:
        return "press_release"
    return "other"


def absolute_fed(href: str) -> str:
    if href.startswith("http"):
        return href
    if href.startswith("//"):
        return "https:" + href
    if not href.startswith("/"):
        href = "/" + href
    return "https://www.federalreserve.gov" + href


def date_in_href(href: str) -> str | None:
    match = re.search(r"(20\d{2}|19\d{2})(\d{2})(\d{2})", href)
    if not match:
        return None
    try:
        return _iso(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _links(html: str) -> list[tuple[str, str]]:
    return [
        (absolute_fed(href), unescape(re.sub(r"\s+", " ", strip_tags(label))).strip())
        for href, label in re.findall(r'(?is)<a\b[^>]*href="([^"]+)"[^>]*>([\s\S]*?)</a>', html)
    ]


def parse_historical_year(html: str, source_url: str) -> list[dict]:
    parts = re.split(r"(?is)<h5\b[^>]*>", html)
    meetings = []
    for part in parts[1:]:
        end = re.search(r"(?is)</h5>", part)
        if not end:
            continue
        title = strip_tags(part[: end.start()])
        body = part[end.end() :]
        next_panel = re.search(r"(?is)<h5\b", body)
        if next_panel:
            body = body[: next_panel.start()]
        parsed = parse_heading(title)
        if not parsed:
            continue
        meetings.append(_meeting_from_block(parsed, body, source_url))
    return meetings


def _meeting_from_block(parsed: dict, body: str, source_url: str) -> dict:
    documents = []
    seen = set()
    for href, label in _links(body):
        if "/monetarypolicy/" not in href and "/newsevents/" not in href and "/fomc/" not in href:
            continue
        doc_type = classify_document(label, href)
        if doc_type == "other" and not re.search(r"\d{8}", href):
            continue
        key = (doc_type, href)
        if key in seen:
            continue
        seen.add(key)
        documents.append(
            {
                "type": doc_type,
                "title": label or doc_type,
                "url": href,
                "release_date": date_in_href(href),
                "source": "Board of Governors of the Federal Reserve System",
            }
        )
    text = strip_tags(body)
    released = {}
    statement_release = re.search(
        r"Statement(?:\s*\(Released\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})\))?",
        text,
    )
    minutes_release = re.search(r"Minutes\s*\(Released\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})\)", text)
    minutes_ref = re.search(r"Minutes:\s*(See end of minutes of .+? meeting)", text, re.I)
    announcement = None
    for doc in documents:
        if doc["type"] == "statement" and doc.get("release_date"):
            announcement = doc["release_date"]
            break
    if announcement is None and statement_release and statement_release.group(1):
        announcement = parse_long_date(statement_release.group(1))
    if minutes_release:
        released_on = parse_long_date(minutes_release.group(1))
        for doc in documents:
            if doc["type"] == "minutes" and released_on:
                doc["release_date"] = released_on
    return {
        **parsed,
        "announcement_date": announcement,
        "documents": documents,
        "minutes_note": minutes_ref.group(1) if minutes_ref else None,
        "source_url": source_url,
        "decision_status": "unverified",
    }


def parse_calendar(html: str, source_url: str) -> list[dict]:
    """Recent calendars (the 2021–2027 page). Future years are kept for the caller to drop."""
    meetings = []
    sections = re.split(r"(?is)<h4\b[^>]*>", html)
    for section in sections[1:]:
        end = re.search(r"(?is)</h4>", section)
        if not end:
            continue
        heading = strip_tags(section[: end.start()])
        year_match = re.search(r"(20\d{2})", heading)
        if not year_match or "FOMC" not in heading:
            continue
        year = int(year_match.group(1))
        body = section[end.end() :]
        blocks = re.split(r'(?is)<div class="[^"]*fomc-meeting"', body)
        for block in blocks[1:]:
            month_match = re.search(r"(?is)fomc-meeting__month[\s\S]*?<strong>([A-Za-z]+(?:/[A-Za-z]+)?)</strong>", block)
            date_match = re.search(r'(?is)fomc-meeting__date[^>]*>([^<]+)', block)
            if not month_match or not date_match:
                continue
            names = month_match.group(1).split("/")
            months = {**{k[:3]: v for k,v in MONTHS.items()}, **MONTHS}
            month, last = months[names[0].lower()], months[names[-1].lower()]
            raw_date = date_match.group(1).replace("*", "").strip()
            parts = re.split(r"\s*[-–]\s*", raw_date)
            day1 = int(re.search(r"\d+", parts[0]).group(0))
            day2 = int(re.search(r"\d+", parts[1]).group(0)) if len(parts) > 1 else day1
            parsed = {
                "start": _iso(year, month, day1),
                "end": _iso(year + int(last < month), last, day2),
                "kind": "scheduled",
                "title": f"{month_match.group(1)} {raw_date} Meeting - {year}",
                "year": year,
            }
            meeting = _meeting_from_block(parsed, block, source_url)
            release = re.search(r"Released\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})", strip_tags(block))
            if release:
                released_on = parse_long_date(release.group(1))
                for doc in meeting["documents"]:
                    if doc["type"] == "minutes" and released_on:
                        doc["release_date"] = released_on
            meetings.append(meeting)
    return meetings


def parse_chairs(html: str) -> list[dict]:
    marker = "Chairman of the Board of Governors of the Federal Reserve System 1936"
    start = html.find(marker)
    if start < 0:
        raise ValueError("理事会主席表未找到")
    table_end = html.find("Vice Chair of the Board", start)
    chunk = html[start:table_end]
    rows = re.findall(r"(?is)<tr\b[\s\S]*?</tr>", chunk)
    chairs = []
    for row in rows:
        cells = re.findall(r"(?is)<t[dh][^>]*>([\s\S]*?)</t[dh]>", row)
        if len(cells) < 2:
            continue
        term = strip_tags(cells[0])
        name = strip_tags(cells[1])
        if "Date of term" in term or not name:
            continue
        match = re.match(
            r"([A-Za-z]+\.?\s+\d{1,2},\s+\d{4})\s*[-–]\s*(?:([A-Za-z]+\.?\s+\d{1,2},\s+\d{4}))?",
            term,
        )
        if not match:
            continue
        chairs.append(
            {
                "name": name,
                "start": _expand_chair_date(match.group(1)),
                "end": _expand_chair_date(match.group(2)) if match.group(2) else None,
                "official_term": term,
                "source_url": "https://www.federalreserve.gov/aboutthefed/bios/board/boardmembership.htm",
                "note": "美联储理事会主席任期，取自理事会成员表，不含空档填补。",
            }
        )
    if not chairs:
        raise ValueError("主席任期解析结果为空")
    return chairs


def _expand_chair_date(text: str) -> str:
    parsed = parse_long_date(text.replace(".", ""))
    if not parsed:
        # "Feb. 1, 1936" — parse_long_date expects full month. Handle abbrev.
        abbrev = {
            "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
            "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
        }
        match = re.match(r"([A-Za-z]+)\.?\s+(\d{1,2}),\s+(\d{4})", text.strip())
        if not match:
            raise ValueError(text)
        month = abbrev[match.group(1).lower()[:3]]
        return _iso(int(match.group(3)), month, int(match.group(2)))
    return parsed


def parse_rate_token(token: str) -> float | None:
    token = token.strip().lower().replace("percent", "").replace("per cent", "").strip(" .")
    mixed = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)\s*/\s*(\d+)", token)
    if mixed:
        return int(mixed.group(1)) + int(mixed.group(2)) / int(mixed.group(3))
    fraction = re.fullmatch(r"(\d+)\s*/\s*(\d+)", token)
    if fraction:
        return int(fraction.group(1)) / int(fraction.group(2))
    plain = re.fullmatch(r"\d+(?:\.\d+)?", token)
    if plain:
        return float(token)
    return None


def parse_bp_phrase(text: str) -> float | None:
    """A single magnitude. A range such as '75 to 100' is not unique."""
    if re.search(r"\d+\s+to\s+\d+\s+basis", text, re.I):
        return None
    basis = re.search(r"(\d+(?:\.\d+)?)\s+basis\s+points?", text, re.I)
    if basis:
        return float(basis.group(1))
    point = re.search(
        r"(?:by\s+)?(\d+\s*/\s*\d+|\d+(?:\.\d+)?)\s+percentage\s+points?",
        text,
        re.I,
    )
    if point:
        value = parse_rate_token(point.group(1))
        return None if value is None else round(value * 100, 1)
    return None


RANGE_TO_RE = re.compile(
    r"(?:to|at)\s+([0-9]+(?:\s*[-–]\s*[0-9]+\s*/\s*[0-9]+)?|[0-9]+\s*/\s*[0-9]+|\d+(?:\.\d+)?)"
    r"\s*(?:to|–|-)\s*"
    r"([0-9]+(?:\s*[-–]\s*[0-9]+\s*/\s*[0-9]+)?|[0-9]+\s*/\s*[0-9]+|\d+(?:\.\d+)?)\s*percent",
    re.I,
)


def parse_statement_decision(paragraphs: list[str]) -> dict | None:
    text = " ".join(paragraphs)
    window = text
    hold = _parse_hold(window)
    if hold:
        return hold
    lower = re.search(
        r"decided to lower the target range for the federal funds rate\s+(.+?)(?:\.|In addition|The Committee will continue|$)",
        window,
        re.I,
    )
    raise_range = re.search(
        r"decided to raise the target range for the federal funds rate\s+(.+?)(?:\.|In addition|The Committee expects|$)",
        window,
        re.I,
    )
    point = re.search(
        r"decided(?: today)? to (raise|lower) its target for the federal funds rate\s+(.+?)(?:\.|$)",
        window,
        re.I,
    )
    establish = re.search(
        r"establish a target range for the federal funds rate of\s+(.+?percent)",
        window,
        re.I,
    )
    if lower:
        return _move("cut", lower.group(1), lower.group(0))
    if raise_range:
        return _move("hike", raise_range.group(1), raise_range.group(0))
    if point:
        direction = "hike" if point.group(1).lower() == "raise" else "cut"
        return _move(direction, point.group(2), point.group(0), point_target=True)
    if establish:
        levels = _range_from_fragment(establish.group(1))
        return {
            "direction": "cut",
            "delta_bp": None,
            "after": levels,
            "raw": establish.group(0),
            "note": "声明写明建立目标区间，没有给出唯一基点幅度。",
        }
    return None


def _parse_hold(window: str) -> dict | None:
    """A hold must be the decision sentence about the federal funds rate itself.

    keep / maintain / leave unchanged are accepted. Forward guidance
    ("expects ... to maintain"), dissents, the discount rate, and reserve
    rates do not match this pattern.
    """
    match = re.search(
        r"decided(?:\s+today)?\s+to\s+"
        r"(?:maintain|keep|leave(?:\s+unchanged)?)\s+"
        r"(?:the\s+|its\s+)?target(?:\s+range)?\s+for\s+the\s+federal\s+funds\s+rate"
        r"(?:\s+unchanged|\s+at\s+(.+?percent))?",
        window,
        re.I,
    )
    if not match:
        return None
    fragment = match.group(1) or ""
    after = _range_from_fragment(fragment) if fragment else None
    if after is None and fragment and " to " not in fragment.lower():
        token = re.split(r"\s*percent", fragment, maxsplit=1, flags=re.I)[0].strip(" .")
        value = parse_rate_token(token)
        if value is not None:
            after = {"kind": "point", "lower": value, "upper": value}
    result = {
        "direction": "hold",
        "delta_bp": 0 if after else None,
        "after": after,
        "raw": match.group(0),
        "confidence": "high" if after else "low",
    }
    if after is None:
        result["note"] = "声明写了维持联邦基金目标，但没有读出唯一水平。"
    return result


def _move(direction: str, fragment: str, raw: str, point_target: bool = False) -> dict:
    delta = parse_bp_phrase(fragment)
    after = None if point_target else _range_from_fragment(fragment)
    if point_target:
        level = re.search(r"to\s+([0-9][^.]{0,40}?)\s*percent", fragment, re.I)
        if level:
            value = parse_rate_token(level.group(1).split(" to ")[-1])
            if value is not None:
                after = {"kind": "point", "lower": value, "upper": value}
    return {"direction": direction, "delta_bp": delta, "after": after, "raw": raw}


RATE_TOKEN = re.compile(r"\d+\s*-\s*\d+\s*/\s*\d+|\d+\s*/\s*\d+|\d+(?:\.\d+)?")


def _range_from_fragment(fragment: str) -> dict | None:
    head = re.split(r"\bpercent\b", fragment.lower(), maxsplit=1)[0]
    tokens = RATE_TOKEN.findall(head)
    if len(tokens) < 2:
        return None
    lower = parse_rate_token(tokens[-2])
    upper = parse_rate_token(tokens[-1])
    if lower is None or upper is None or lower > upper:
        return None
    return {"kind": "range", "lower": lower, "upper": upper}


def dissent_text(paragraphs: list[str]) -> str | None:
    for paragraph in paragraphs:
        if "voting against" in paragraph.lower():
            return paragraph
    return None


def find_quote(paragraphs: list[str], quote: str) -> int | None:
    needle = re.sub(r"\s+", " ", quote).strip().lower()
    if not needle:
        return None
    for index, paragraph in enumerate(paragraphs, start=1):
        if needle in re.sub(r"\s+", " ", paragraph).lower():
            return index
    return None
