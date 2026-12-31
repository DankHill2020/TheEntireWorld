"""Bounded process-local performance evidence for model-backed edit stages."""

from __future__ import annotations

from collections import defaultdict, deque
from contextvars import ContextVar
from functools import wraps
import math
import threading
import time
from typing import Any, Mapping


_samples: dict[tuple[str, str], deque[dict[str, Any]]] = defaultdict(
    lambda: deque(maxlen=128)
)
_lock = threading.Lock()
_planning_requests = deque(maxlen=128)
_active_request = ContextVar("tc_planning_timing", default=None)


def measure_planning(method):
    """Observe complete model-backed requests without affecting their deadlines or output."""
    @wraps(method)
    def measured(*args, **kwargs):
        if _active_request.get() is not None:
            return method(*args, **kwargs)
        state = {"scope":method.__name__, "calls":0, "failed_calls":0, "timeouts":0,
                 "queue_ms":0, "input_ms":0, "generation_ms":0, "timed_calls":0,
                 "provider_ms":0, "validation_ms":0, "cached_tokens":0, "output_tokens":0,
                 "counted_outputs":0, "projection_hits":0, "reused_projection_bytes":0,
                 "model_load_ms":0, "load_samples":0, "first_visible_token_ms":None,
                 "processed_tokens":0, "counted_inputs":0, "failed_provider_ms":0,
                 "transport_recovery_ms":0, "schema_decoder_recovery_ms":0}
        token = _active_request.set(state)
        started = time.monotonic()
        try:
            return method(*args, **kwargs)
        finally:
            _active_request.reset(token)
            if state["calls"]:
                elapsed = max(0, time.monotonic()-started)
                state["elapsed_ms"] = round(elapsed*1000, 2)
                # Latency bands are observational. Never cancel, shorten
                # context, bypass review or label a fast response correct.
                with _lock:
                    _planning_requests.append(dict(state))
    return measured


def observe_projection_hit(size):
    """Count controller work separately from provider-reported token reuse."""
    state = _active_request.get()
    if state is not None:
        state["projection_hits"] += 1
        state["reused_projection_bytes"] += size


def inference_measurements(metrics):
    """Map provider counters to common units for both planning and code edits.

    Keep raw provider data intact. Prompt totals can include cached tokens.
    A missing duration or counter never establishes an instantaneous result.
    """
    data = dict(metrics or {})
    for name, alias in (("generation_ms", "predicted_ms"), ("prompt_ingestion_ms", "prompt_ms"),
                        ("output_tokens", "eval_count"), ("input_tokens", "prompt_eval_count"),
                        ("tokens_per_second", "decode_tokens_per_second")):
        if name not in data and alias in data:
            data[name] = data[alias]
    count = data.get("output_tokens")
    if "predicted_n" in data:
        predicted = data["predicted_n"]
        if count and count != predicted:
            data.pop("output_tokens", None)
            data.pop("tokens_per_second", None)
            return data
        data["output_tokens"] = count = predicted
    duration = _number(data.get("generation_ms"))
    if type(count) is int and count > 0 and duration and duration > 0:
        data.setdefault("tokens_per_second", round(count * 1000 / duration, 2))
    return data


def observe_planning_call(*, elapsed, queue_wait, metrics, category, failed=False, timeout=False):
    """Called in the submitting thread once, including failed queue and worker calls."""
    state = _active_request.get()
    if state is None:
        return
    state["calls"] += 1
    state["failed_calls"] += int(failed)
    state["timeouts"] += int(timeout)
    if queue_wait is None:
        queue_wait = elapsed
    state["queue_ms"] += round(max(0, queue_wait)*1000, 2)
    state["provider_ms"] += round(max(0, elapsed-queue_wait)*1000, 2)
    if category == "validation":
        state["validation_ms"] += round(max(0, elapsed-queue_wait)*1000, 2)
    if failed:
        state["failed_provider_ms"] += round(max(0, elapsed-queue_wait)*1000, 2)
    try:
        data = inference_measurements(metrics)
        for key in ("model_load_ms", "transport_recovery_ms", "schema_decoder_recovery_ms"):
            value = _number(data.get(key))
            if value is not None and value >= 0:
                state[key] += value
                if key == "model_load_ms":
                    state["load_samples"] += 1
        if state["calls"] == 1:
            first = _number(data.get("time_to_first_token_ms"))
            if first is not None and first >= 0:
                state["first_visible_token_ms"] = first
        cached = data.get("cached_prompt_tokens")
        if type(cached) is int and cached >= 0:
            state["cached_tokens"] += cached
        prompt = _number(data.get("prompt_ingestion_ms"))
        decode = _number(data.get("generation_ms"))
        if prompt is None or prompt < 0 or not decode or decode < 0:
            return
        # Include only matched token and time samples in throughput, even
        # when a later call times out. Never extrapolate to the missing calls.
        state["timed_calls"] += 1
        state["input_ms"] += prompt
        state["generation_ms"] += decode
        for key, name, counter in (("processed_tokens", "processed_prompt_tokens", "counted_inputs"),
                                   ("output_tokens", "output_tokens", "counted_outputs")):
            value = data.get(name)
            if type(value) is int and value > 0:
                state[key] += value
                state[counter] += 1
    except (TypeError, OverflowError, ValueError, AttributeError):
        pass


def planning_latency_breakdown(elapsed_ms, input_ms, generation_ms, output_tokens, *, target_ms=30000):
    """Estimate the benefit of faster generation with all other costs held fixed.

    Only serial, fully timed requests are comparable. Never use this diagnostic
    to reduce a budget, skip a check, or decide that a result was successful.
    """
    if not all(type(x) in (float, int) and math.isfinite(x) and x >= 0
               for x in (elapsed_ms, input_ms, generation_ms, target_ms)):
        return None
    if (type(output_tokens) is not int or output_tokens <= 0 or target_ms <= 0
            or generation_ms <= 0 or input_ms + generation_ms > elapsed_ms + 1):
        return None
    fixed = elapsed_ms - generation_ms
    return {
        "target_ms":target_ms,
        "non_generation_ms":round(fixed, 2),
        "other_ms":round(max(0, fixed-input_ms), 2),
        "output_tokens_per_second":round(1000*output_tokens/generation_ms, 2),
        "required_tokens_per_second":(round(1000*output_tokens/(target_ms-fixed), 2)
                                      if fixed < target_ms else None),
    }


def _planning_summary(requests):
    """Lower latency bands are aspirations. Include incomplete and slow requests."""
    rows = [r for r in requests if r["timed_calls"] == r["calls"]]
    latest = dict(requests[-1]) if requests else None
    if latest:
        for field, tokens, counter, duration in (
            ("decode_tokens_per_second", "output_tokens", "counted_outputs", "generation_ms"),
            ("prefill_tokens_per_second", "processed_tokens", "counted_inputs", "input_ms"),
        ):
            if latest[counter] == latest["timed_calls"] and latest[duration] > 0:
                latest[field] = round(1000 * latest[tokens] / latest[duration], 2)
        # These costs are disjoint on the serial planner. Provider load,
        # retries and failed calls may overlap them and are shown separately.
        components = {"generation":latest["generation_ms"], "prompt":latest["input_ms"],
                      "queue":latest["queue_ms"]}
        if sum(components.values()) <= latest["elapsed_ms"] + 1:
            for name, cost in components.items():
                if cost > latest["elapsed_ms"] / 2:
                    latest["dominant_stage"] = name
    if (latest and not latest["failed_calls"]
            and latest["queue_ms"] + latest["input_ms"] + latest["generation_ms"] <= latest["elapsed_ms"] + 1
            and latest["timed_calls"] == latest["calls"] == latest["counted_outputs"]):
        latest["breakdown"] = planning_latency_breakdown(
            latest["elapsed_ms"], latest["input_ms"], latest["generation_ms"], latest["output_tokens"])
    return {
        "requests":len(requests), "calls":sum(r["calls"] for r in requests),
        "timed_out_requests":sum(bool(r["timeouts"]) for r in requests),
        "failed_call_requests":sum(bool(r["failed_calls"]) for r in requests),
        "under_seconds":{str(s):sum(r["elapsed_ms"] < 1000*s for r in requests)
                         for s in (1, 5, 15, 30)},
        "p50_ms":_percentile(requests, "elapsed_ms", .50),
        "p95_ms":_percentile(requests, "elapsed_ms", .95),
        "queue_p95_ms":_percentile(requests, "queue_ms", .95),
        "fully_measured":len(rows),
        "input_mean_ms":_average(rows, "input_ms") if rows else None,
        "generation_mean_ms":_average(rows, "generation_ms") if rows else None,
        "latest":latest,
    }


def observe_local_model_stage(timing: Mapping[str, Any]) -> None:
    """Retain one compact inference sample without retaining prompt/source text."""

    model = str(timing.get("model") or "unknown")
    stage = str(timing.get("stage") or "unknown")
    sample = {
        "elapsed_ms": _number(timing.get("elapsed_ms")),
        "first_token_ms": _number(timing.get("time_to_first_token_ms")),
        "prompt_ingestion_ms": _number(timing.get("prompt_ingestion_ms")),
        "generation_ms": _number(timing.get("generation_ms")),
        "input_tokens": _number(timing.get("input_tokens")),
        "output_tokens": _number(timing.get("output_tokens")),
        "tokens_per_second": _number(timing.get("tokens_per_second")) or None,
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
        requests = list(_planning_requests)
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
                "first_token_samples": sum(sample["first_token_ms"] is not None for sample in invoked),
                "rate_samples": sum(sample["tokens_per_second"] is not None for sample in invoked),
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
    wasted = sum(sample["rejected"] or sample["timed_out"]
                 for group in groups.values() for sample in group if not sample["skipped"])
    return {
        "status": "no_evidence" if calls == 0 else ("degraded" if rejected or timed_out else "healthy"),
        "model_calls": calls,
        "rejected_calls": rejected,
        "timed_out_calls": timed_out,
        "wasted_call_rate": round(wasted / max(1, calls), 4),
        "slowest_stages": rows[:20],
        "planning": _planning_summary(requests),
        "stages": rows,
    }


def planning_diagnostic_lines(latest):
    """Explain measured work, including the known part of a timed-out request."""
    if not latest:
        return []
    calls, timed = latest["calls"], latest["timed_calls"]
    parts = [f"{timed}/{calls} calls with input and generation timings",
             f"{latest['elapsed_ms']/1000:.2f}s total", f"{latest['queue_ms']/1000:.2f}s queued"]
    if latest["failed_calls"]:
        parts.append(f"{latest['failed_calls']} failed ({latest['failed_provider_ms']/1000:.2f}s after queue)")
    lines = ["Latest request · " + " · ".join(parts)]
    if timed:
        rates = [f"{latest['input_ms']/1000:.2f}s input", f"{latest['generation_ms']/1000:.2f}s generation"]
        for label, key in (("uncached input", "prefill_tokens_per_second"),
                           ("output", "decode_tokens_per_second")):
            if key in latest:
                rates.append(f"{latest[key]:.1f} {label} tokens/s")
        lines.append("Timed calls only · " + " · ".join(rates))
    details = []
    if latest["load_samples"]:
        details.append(f"load {latest['model_load_ms']/1000:.2f}s across {latest['load_samples']} calls")
    first = latest.get("first_visible_token_ms")
    if first is not None:
        details.append(f"first call to visible text {first/1000:.2f}s")
    for label, key in (("connection recovery", "transport_recovery_ms"),
                       ("schema recovery", "schema_decoder_recovery_ms"),
                       ("validation queue category", "validation_ms")):
        if latest[key]:
            details.append(f"{label} {latest[key]/1000:.2f}s")
    if details:
        lines.append("Included timings (may overlap) · " + " · ".join(details))
    suggestion = {
        "generation": "Generation took over half the time. Check output length, model placement and disk reads.",
        "prompt": "Input processing took over half the time. Check repeated context and prompt cache use.",
        "queue": "Waiting in the queue took over half the time. Check concurrent requests.",
    }.get(latest.get("dominant_stage"))
    if suggestion:
        lines.append(suggestion)
    if timed < calls:
        lines.append("Some provider timings are missing. No whole-request speed estimate is available.")
    return lines


def reset_local_model_performance_samples() -> None:
    with _lock:
        _samples.clear()
        _planning_requests.clear()


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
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
    "inference_measurements",
    "planning_diagnostic_lines",
    "reset_local_model_performance_samples",
]
