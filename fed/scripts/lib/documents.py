"""Import meeting documents from an explicit mapping table.

Files are never attached only because a date in the name is close to a meeting.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path

from .fed_parse import article_paragraphs, strip_tags


def import_documents(inbox: Path, mapping: Path, dest: Path) -> dict:
    inbox = Path(inbox)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    rows = []
    with Path(mapping).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    mapped_names = set()
    report = {"imported": 0, "duplicates": 0, "conflicts": [], "unmapped": [], "skipped": []}
    index_path = dest / "_index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    for row in rows:
        filename = (row.get("filename") or "").strip()
        meeting_id = (row.get("meeting_id") or "").strip()
        doc_type = (row.get("doc_type") or "").strip()
        if not filename or not meeting_id or not doc_type:
            report["skipped"].append(row)
            continue
        mapped_names.add(filename)
        source = (inbox / filename).resolve()
        try:
            source.relative_to(inbox.resolve())
        except ValueError:
            report["conflicts"].append({"filename": filename, "reason": "路径越界"})
            continue
        if not source.is_file():
            report["skipped"].append({"filename": filename, "reason": "文件不存在"})
            continue
        text = _read_text(source)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        key = f"{meeting_id}|{doc_type}"
        previous = index.get(key)
        target_dir = dest / meeting_id
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"{doc_type}.txt"
        meta = target_dir / f"{doc_type}.json"
        if previous and previous.get("sha256") == digest:
            report["duplicates"] += 1
            continue
        if previous and previous.get("sha256") != digest and target.exists():
            report["conflicts"].append(
                {
                    "meeting_id": meeting_id,
                    "doc_type": doc_type,
                    "filename": filename,
                    "kept": previous.get("filename"),
                    "reason": "同一会议同一类型已有不同文本，保留原文件",
                }
            )
            continue
        target.write_text(text, encoding="utf-8")
        record = {
            "meeting_id": meeting_id,
            "doc_type": doc_type,
            "doc_date": (row.get("doc_date") or "").strip(),
            "filename": filename,
            "source_url": (row.get("source_url") or "").strip(),
            "title": (row.get("title") or "").strip(),
            "sha256": digest,
        }
        meta.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        index[key] = record
        report["imported"] += 1
    if inbox.exists():
        for path in sorted(inbox.rglob("*")):
            if path.is_file() and path.name not in mapped_names:
                report["unmapped"].append(str(path.relative_to(inbox)))
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _read_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() in {".htm", ".html"}:
        paragraphs = article_paragraphs(raw)
        if paragraphs:
            return "\n\n".join(paragraphs)
        text = strip_tags(raw)
    else:
        text = raw.replace("\r\n", "\n")
    text = re.sub(r"<[^>]+>", " ", text)
    return text.strip() + "\n"
