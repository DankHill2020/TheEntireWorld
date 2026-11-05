"""Summarize the 204-attempt local edit matrix without hiding failures."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import statistics


def summarize(source: Path, destination: Path) -> None:
    rows = []
    for line in source.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("case"):
            rows.append(row)
    unique = {row["case"]: row for row in rows}
    rows = list(unique.values())
    eligible = [row for row in rows if row.get("eligible") is True]
    false_previews = [
        row for row in rows
        if row.get("preview_ok") is True and row.get("eligible") is not True
    ]
    seconds = [float(row.get("seconds") or 0) for row in rows]
    families = defaultdict(list)
    for row in rows:
        families[str(row.get("family") or row["case"].split("__v")[0])].append(row)
    hashes = Counter(str(row.get("tool_loop_sha256") or "unknown") for row in rows)
    throughput = 3600 * len(eligible) / sum(seconds) if sum(seconds) else 0
    lines = [
        "# Local agentic edit repeatability matrix",
        "",
        "204 planned independent edit attempts: 12 task families × 17 prompt variants. "
        "Each attempt starts from a clean fixture and receives an independent "
        "post-preview behavior check. These are pure-Python coding fixtures, "
        "not live DCC tasks.",
        "",
        f"- Attempted: **{len(rows)}/204**",
        f"- Independently eligible: **{len(eligible)}/{len(rows)}** "
        f"({100 * len(eligible) / len(rows):.1f}% of attempted)" if rows else "- No attempts yet.",
        f"- Preview passed but independent behavior failed: **{len(false_previews)}**",
        f"- Effective serial throughput: **{throughput:.1f} completed attempts/hour**, "
        "including failed-attempt time",
        f"- Median attempt time: **{statistics.median(seconds):.2f}s**" if seconds else "",
        "",
        "## By task family",
        "",
        "| Family | Completed | Attempted | False previews |",
        "| --- | ---: | ---: | ---: |",
    ]
    for family, items in sorted(families.items()):
        lines.append(
            f"| {family} | {sum(item.get('eligible') is True for item in items)} | "
            f"{len(items)} | {sum(item.get('preview_ok') is True and item.get('eligible') is not True for item in items)} |"
        )
    lines.extend([
        "",
        "## Agent loop versions",
        "",
        *[f"- `{key}`: {value} attempts" for key, value in sorted(hashes.items())],
        "",
        "This matrix measures repeated local edit attempts on small fixtures. "
        "Prompt variants share their task family's semantics. A zero in this "
        "finite matrix would not establish zero general error rate or parity "
        "with any other coding agent.",
    ])
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(line for line in lines if line is not None), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    summarize(args.source, args.destination)
