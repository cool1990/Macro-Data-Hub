#!/usr/bin/env python3
"""Check the committed snapshot without contacting the network."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "public" / "data"


def main() -> int:
    problems = []
    if not (DATA / "dff.json").exists():
        print("没有 public/data，拒绝用空白结果覆盖站点。")
        return 1
    dff = json.loads((DATA / "dff.json").read_text(encoding="utf-8"))["points"]
    target = json.loads((DATA / "target.json").read_text(encoding="utf-8"))
    meetings = json.loads((DATA / "meetings.json").read_text(encoding="utf-8"))
    events = json.loads((DATA / "events.json").read_text(encoding="utf-8"))
    if not dff or dff[0][0] != "1954-07-01" or dff[0][1] is None:
        problems.append("DFF 首条不是 1954-07-01")
    for point in target["reconstructed"] + target["official_point"]:
        if point[0] < "1982-09-27":
            problems.append("1982-09-27 以前出现目标利率")
            break
    if target["lower"][0][0] != "2008-12-16" or abs(target["lower"][0][1]) > 1e-9:
        problems.append("区间下限起点不正确")
    if target["upper"][0][0] != "2008-12-16" or abs(target["upper"][0][1] - 0.25) > 1e-9:
        problems.append("区间上限起点不正确")
    by_id = {item["id"]: item for item in meetings}
    expect = {
        "2022-03-16": ("hike", 25, "cycle_first"),
        "2023-07-26": ("hike", 25, "cycle_last"),
        "2024-07-31": ("hold", 0, None),
        "2024-09-18": ("cut", 50, "cycle_first"),
    }
    for meeting_id, (decision, delta, tag) in expect.items():
        meeting = by_id.get(meeting_id)
        if not meeting:
            problems.append(f"缺少 {meeting_id}")
            continue
        if meeting.get("decision") != decision or meeting.get("delta_bp") != delta:
            problems.append(f"{meeting_id} 为 {meeting.get('decision')} {meeting.get('delta_bp')}")
        labels = [item["id"] for item in meeting.get("cycle_tags") or []]
        if tag and tag not in labels:
            problems.append(f"{meeting_id} 缺少 {tag}")
    switches = [
        event for event in events
        if event.get("effective_date") == "2008-12-16" and event.get("after", {}).get("kind") == "range"
    ]
    if len(switches) != 1 or switches[0].get("delta_bp") is not None:
        problems.append("2008-12-16 区间切换不正确")
    march = [item for item in meetings if item["end"] in {"2020-03-02", "2020-03-15"}]
    if len(march) < 2:
        problems.append("2020 年 3 月临时会议缺失")
    early = next(item for item in march if item["end"] == "2020-03-02")
    if early.get("announcement_date") != "2020-03-03" or "March 15" not in (early.get("minutes_note") or ""):
        problems.append("2020-03-02 的公告日或合并纪要说明不正确")
    fed_path = DATA / "fedfunds.json"
    if not fed_path.exists():
        problems.append("缺少官方月均 fedfunds.json")
    else:
        fed = json.loads(fed_path.read_text(encoding="utf-8"))
        if fed.get("frequency") != "monthly" or fed.get("id") != "FEDFUNDS":
            problems.append("fedfunds.json 不是月度 FEDFUNDS")
        values = {point[0][:7]: point[1] for point in fed.get("points") or []}
        official = {"1954-07": 0.80, "2020-03": 0.65, "2022-03": 0.20, "2024-08": 5.33, "2024-09": 5.13, "2024-10": 4.83}
        for key, expected in official.items():
            got = values.get(key)
            if got is None or abs(float(got) - expected) > 1e-9:
                problems.append(f"FEDFUNDS {key} 为 {got}")
        if any(point[0][:7] == "2026-12" for point in fed.get("points") or []):
            problems.append("未结束的 2026-12 不应有临时月均")
    december = by_id.get("2021-12-15")
    if not december or december.get("decision") != "hold" or december.get("delta_bp") != 0:
        problems.append(f"2021-12-15 维持识别不正确: {None if not december else december.get('decision')}")
    notation = by_id.get("2025-08-22")
    if notation and notation.get("kind") != "notation":
        problems.append("2025-08-22 仍被当成例会")
    for meeting in meetings:
        if meeting.get("summary_status") == "complete":
            doc_path = DATA / "docs" / f"{meeting['id']}.json"
            if not doc_path.exists() or not any(json.loads(doc_path.read_text(encoding="utf-8")).get("texts", {}).values()):
                problems.append(f"{meeting['id']} 标为完整总结但缺少原文")
    if problems:
        print("\n".join(problems))
        return 1
    print(f"快照通过：会议 {len(meetings)}，事件 {len(events)}，DFF {dff[0][0]}–{dff[-1][0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
