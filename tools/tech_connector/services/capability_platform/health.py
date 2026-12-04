from __future__ import annotations

import statistics
from typing import Any

from .registry import CanonicalCapabilityRegistry
from .timeline import CapabilityTimeline


def capability_health(
    registry: CanonicalCapabilityRegistry,
    timeline: CapabilityTimeline,
    *,
    sample_limit: int = 500,
) -> dict[str, Any]:
    events = timeline.events(limit=sample_limit)
    executions = [event for event in events if isinstance(event.get("receipt"), dict)]
    statuses: dict[str, int] = {}
    durations: list[float] = []
    for event in executions:
        receipt = event["receipt"]
        status = str(receipt.get("status") or "unknown")
        statuses[status] = statuses.get(status, 0) + 1
        durations.append(float(receipt.get("duration_ms") or 0.0))
    completed = statuses.get("completed", 0)
    count = len(executions)
    ordered = sorted(durations)
    p95_index = min(len(ordered) - 1, max(0, int(len(ordered) * 0.95) - 1)) if ordered else 0
    recommendations: list[str] = []
    if statuses.get("target_changed", 0):
        recommendations.append("Keep target-lock indicators visible until Apply completes.")
    if statuses.get("missing_binding", 0):
        recommendations.append("Bind the missing host operations during bridge startup.")
    failure_count = count - completed - statuses.get("approval_required", 0)
    if failure_count:
        recommendations.append("Inspect the latest failed timeline receipts and promote only validated repairs.")
    return {
        "schema": "tech_connector.capability_health.v1",
        "registered_capabilities": registry.count(),
        "sampled_executions": count,
        "completed": completed,
        "success_rate": round(completed / count, 4) if count else 1.0,
        "status_counts": statuses,
        "latency_ms": {
            "p50": round(statistics.median(ordered), 3) if ordered else 0.0,
            "p95": round(ordered[p95_index], 3) if ordered else 0.0,
            "max": round(max(ordered), 3) if ordered else 0.0,
        },
        "recommendations": recommendations,
    }
