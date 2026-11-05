"""Candidate-blind artifacts and paired reliability metrics for agent evaluations."""

from __future__ import annotations

import difflib
import hashlib
import hmac
import json
from pathlib import Path
import random
from typing import Any


def blind_candidate_id(
    secret: str,
    *,
    case_id: str,
    agent: str,
    model: str,
    repetition: int,
    lane: str,
) -> str:
    """Return an opaque stable identifier that does not reveal the candidate owner."""

    identity = json.dumps(
        [case_id, agent, model, int(repetition), lane],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), identity, hashlib.sha256).hexdigest()
    return f"candidate_{digest[:16]}"


def candidate_patch(before: dict[str, str], after: dict[str, str]) -> str:
    """Render a deterministic unified patch without agent or model metadata."""

    sections: list[str] = []
    for relative_path in sorted(set(before) | set(after)):
        old = before.get(relative_path, "").splitlines(keepends=True)
        new = after.get(relative_path, "").splitlines(keepends=True)
        if old == new:
            continue
        sections.extend(
            difflib.unified_diff(
                old,
                new,
                fromfile=f"a/{relative_path}",
                tofile=f"b/{relative_path}",
            )
        )
    return "".join(sections)


def build_blind_packet(
    *,
    candidate_id: str,
    case_id: str,
    category: str,
    allowed_paths: tuple[str, ...],
    before: dict[str, str],
    after: dict[str, str],
    lane: str,
) -> dict[str, Any]:
    """Build an identity-free packet suitable for deterministic or human judging."""

    changed_paths = sorted(
        path for path in set(before) | set(after) if before.get(path) != after.get(path)
    )
    return {
        "candidate_id": candidate_id,
        "case_id": case_id,
        "category": category,
        "evaluation_lane": lane,
        "allowed_paths": list(allowed_paths),
        "changed_paths": changed_paths,
        "patch": candidate_patch(before, after),
    }


def completed_attempt(record: dict[str, Any]) -> bool:
    """Apply the benchmark's strict completion contract to one scored record."""

    score = dict(record.get("score") or {})
    return bool(
        record.get("status") in {"ok", "preview_ok"}
        and record.get("eligible", True)
        and int(score.get("assertions_passed") or 0)
        == int(score.get("assertions_total") or 0)
        and score.get("changed_files")
        and not score.get("out_of_scope_files")
        and not score.get("quality_issues")
    )


def paired_recovery_summary(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare fresh first-pass and repair-enabled lanes on identical run keys."""

    pairs: dict[tuple[str, str, str, int], dict[str, dict[str, Any]]] = {}
    for run in runs:
        key = (
            str(run.get("case_id") or ""),
            str(run.get("agent") or ""),
            str(run.get("model") or ""),
            int(run.get("repetition") or 0),
        )
        pairs.setdefault(key, {})[str(run.get("evaluation_lane") or "standard")] = run
    grouped: dict[tuple[str, str], list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for (_case, agent, model, _repetition), lanes in pairs.items():
        first = lanes.get("first_pass")
        full = lanes.get("standard")
        if first is not None and full is not None:
            grouped.setdefault((agent, model), []).append((first, full))
    summary: list[dict[str, Any]] = []
    for (agent, model), items in sorted(grouped.items()):
        first_failures = [pair for pair in items if not completed_attempt(pair[0])]
        recovered = [pair for pair in first_failures if completed_attempt(pair[1])]
        uplifts = [
            float(full["score"]["total_points"])
            - float(first["score"]["total_points"])
            for first, full in items
        ]
        summary.append(
            {
                "agent": agent,
                "model": model,
                "paired_attempts": len(items),
                "first_pass_completed": sum(completed_attempt(first) for first, _ in items),
                "standard_completed": sum(completed_attempt(full) for _, full in items),
                "first_pass_failures": len(first_failures),
                "recovered_after_first_pass_failure": len(recovered),
                "recovery_rate": round(
                    len(recovered) / len(first_failures), 4
                ) if first_failures else 0.0,
                "mean_score_uplift": round(sum(uplifts) / len(uplifts), 3),
            }
        )
    return summary


def write_blind_artifacts(
    output_dir: Path,
    *,
    packets: list[dict[str, Any]],
    results: list[dict[str, Any]],
    private_mapping: list[dict[str, Any]],
    secret: str,
) -> dict[str, Any]:
    """Persist randomized public packets and a separate private identity map."""

    blind_dir = output_dir / "blind_evaluation"
    packet_dir = blind_dir / "judge_packets"
    packet_dir.mkdir(parents=True, exist_ok=True)
    for packet in packets:
        (packet_dir / f"{packet['candidate_id']}.json").write_text(
            json.dumps(packet, indent=2), encoding="utf-8"
        )
    order = [str(packet["candidate_id"]) for packet in packets]
    random.Random(hashlib.sha256(secret.encode("utf-8")).digest()).shuffle(order)
    public_index = {
        "protocol": "candidate_blind_v1",
        "candidate_order": order,
        "results": sorted(results, key=lambda row: str(row["candidate_id"])),
    }
    (blind_dir / "public_results.json").write_text(
        json.dumps(public_index, indent=2), encoding="utf-8"
    )
    private_index = {
        "warning": "Private unblinding map; do not provide to judges before verdicts are locked.",
        "candidates": sorted(private_mapping, key=lambda row: str(row["candidate_id"])),
    }
    (blind_dir / "PRIVATE_UNBLINDING_MAP.json").write_text(
        json.dumps(private_index, indent=2), encoding="utf-8"
    )
    return {
        "enabled": True,
        "protocol": "candidate_blind_v1",
        "candidate_count": len(packets),
        "public_results": str(blind_dir / "public_results.json"),
        "private_mapping": str(blind_dir / "PRIVATE_UNBLINDING_MAP.json"),
    }
