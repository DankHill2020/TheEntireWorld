"""Bounded process-local performance evidence for model-backed edit stages."""

from __future__ import annotations

from collections import defaultdict, deque
import math
import threading
from typing import Any, Mapping


_samples: dict[tuple[str, str], deque[dict[str, Any]]] = defaultdict(
    lambda: deque(maxlen=128)
)
_lock = threading.Lock()


def observe_local_model_stage(timing: Mapping[str, Any]) -> None:
    """Retain one compact inference sample without retaining prompt/source text."""

    model = str(timing.get("model") or "unknown")
    stage = str(timing.get("stage") or "unknown")
    sample = {
        "elapsed_ms": _number(timing.get("elapsed_ms")),
        "first_token_ms": _number(timing.get("time_to_first_token_ms")),
        "prompt_ingestion_ms": _number(timing.get("prompt_ingestion_ms")),
        "generation_ms": _number(timing.get("generation_ms")),
        "input_tokens": int(timing.get("input_tokens") or 0),
        "output_tokens": int(timing.get("output_tokens") or 0),
        "tokens_per_second": _number(timing.get("tokens_per_second")),
        "prompt_chars": int(timing.get("prompt_chars") or 0),
        "response_chars": int(timing.get("response_chars") or 0),
        "timed_out": bool(timing.get("timed_out")),
        "rejected": bool(timing.get("response_rejected")),
        "skipped": bool(timing.get("model_call_skipped")),
    }
    with _lock:
        _samples[model, stage].append(sample)


def local_model_performance_health() -> dict[str, Any]:
    """Return actionable latency and wasted-call statistics by model stage."""

    with _lock:
        groups = {key: list(samples) for key, samples in _samples.items()}
    rows: list[dict[str, Any]] = []
    for (model, stage), samples in groups.items():
        invoked = [sample for sample in samples if not sample["skipped"]]
        rows.append(
            {
                "model": model,
                "stage": stage,
                "samples": len(samples),
                "model_calls": len(invoked),
                "skipped_calls": sum(bool(sample["skipped"]) for sample in samples),
                "rejected_calls": sum(bool(sample["rejected"]) for sample in invoked),
                "timed_out_calls": sum(bool(sample["timed_out"]) for sample in invoked),
                "elapsed_p50_ms": _percentile(invoked, "elapsed_ms", 0.50),
                "elapsed_p95_ms": _percentile(invoked, "elapsed_ms", 0.95),
                "first_token_p95_ms": _percentile(invoked, "first_token_ms", 0.95),
                "prompt_ingestion_p95_ms": _percentile(
                    invoked, "prompt_ingestion_ms", 0.95
                ),
                "generation_p95_ms": _percentile(invoked, "generation_ms", 0.95),
                "tokens_per_second_p50": _percentile(
                    invoked, "tokens_per_second", 0.50
                ),
                "average_input_tokens": _average(invoked, "input_tokens"),
                "average_output_tokens": _average(invoked, "output_tokens"),
            }
        )
    rows.sort(
        key=lambda row: (
            -float(row["elapsed_p95_ms"] or 0.0),
            str(row["model"]),
            str(row["stage"]),
        )
    )
    calls = sum(int(row["model_calls"]) for row in rows)
    rejected = sum(int(row["rejected_calls"]) for row in rows)
    timed_out = sum(int(row["timed_out_calls"]) for row in rows)
    return {
        "status": "no_evidence" if calls == 0 else ("degraded" if rejected or timed_out else "healthy"),
        "model_calls": calls,
        "rejected_calls": rejected,
        "timed_out_calls": timed_out,
        "wasted_call_rate": round((rejected + timed_out) / max(1, calls), 4),
        "slowest_stages": rows[:20],
        "stages": rows,
    }


def reset_local_model_performance_samples() -> None:
    with _lock:
        _samples.clear()


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _values(samples: list[dict[str, Any]], key: str) -> list[float]:
    return sorted(
        value
        for sample in samples
        if (value := _number(sample.get(key))) is not None
    )


def _percentile(samples: list[dict[str, Any]], key: str, percentile: float) -> float:
    values = _values(samples, key)
    if not values:
        return 0.0
    index = min(len(values) - 1, max(0, math.ceil(len(values) * percentile) - 1))
    return round(values[index], 2)


def _average(samples: list[dict[str, Any]], key: str) -> float:
    values = _values(samples, key)
    return round(sum(values) / len(values), 2) if values else 0.0


__all__ = [
    "local_model_performance_health",
    "observe_local_model_stage",
    "reset_local_model_performance_samples",
]
