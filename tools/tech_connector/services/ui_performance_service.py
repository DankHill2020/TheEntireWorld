"""Small, process-local UI latency tracker with explicit interaction budgets."""

from __future__ import annotations

from collections import defaultdict, deque
from contextlib import contextmanager
import threading
import time
from typing import Iterator


UI_BUDGETS_MS = {
    "autocomplete.query": 350,
    "history.refresh": 180,
    "prompt_context.refresh": 50,
    "editor.cursor_status": 8,
    "editor.first_interaction": 50,
    "workspace.tab_switch": 50,
    "garden.interaction": 50,
    "pie.snapshot": 40,
    "pie.request": 60,
    "pie.first_frame": 1500,
    "shutdown.visible": 100,
    "startup.stage": 250,
}

_samples: dict[str, deque[tuple[float, float]]] = defaultdict(lambda: deque(maxlen=128))
_lock = threading.Lock()


def observe_ui_latency(name: str, duration_ms: float, *, budget_ms: float | None = None) -> dict:
    """Record a bounded latency sample and return its budget result."""
    value = max(0.0, float(duration_ms))
    budget = float(budget_ms if budget_ms is not None else UI_BUDGETS_MS.get(name, 250))
    with _lock:
        _samples[str(name)].append((value, budget))
    return {
        "name": str(name),
        "duration_ms": round(value, 2),
        "budget_ms": round(budget, 2),
        "within_budget": value <= budget,
    }


@contextmanager
def measure_ui_latency(name: str, *, budget_ms: float | None = None) -> Iterator[None]:
    """Measure one block without allowing diagnostics to affect UI behavior."""
    started = time.perf_counter()
    try:
        yield
    finally:
        observe_ui_latency(name, (time.perf_counter() - started) * 1000, budget_ms=budget_ms)


def ui_performance_snapshot() -> dict:
    """Return compact p50/p95/max statistics for recent UI work."""
    result = {}
    with _lock:
        items = {name: list(values) for name, values in _samples.items()}
    for name, samples in items.items():
        ordered = sorted(value for value, _budget in samples)
        if not ordered:
            continue
        p50 = ordered[int((len(ordered) - 1) * 0.50)]
        p95 = ordered[int((len(ordered) - 1) * 0.95)]
        budgets = [budget for _value, budget in samples]
        budget = min(budgets) if budgets else float(UI_BUDGETS_MS.get(name, 250))
        result[name] = {
            "samples": len(ordered),
            "p50_ms": round(p50, 2),
            "p95_ms": round(p95, 2),
            "max_ms": round(ordered[-1], 2),
            "budget_ms": budget,
            "violations": sum(value > sample_budget for value, sample_budget in samples),
            "status": "passed" if all(value <= sample_budget for value, sample_budget in samples) else "over_budget",
        }
    return result


def ui_performance_health() -> dict:
    """Return a release-friendly summary ordered by worst relative latency."""

    snapshot = ui_performance_snapshot()
    rows = [
        {
            "name": name,
            **values,
            "p95_budget_ratio": round(
                float(values["p95_ms"]) / max(0.001, float(values["budget_ms"])), 3,
            ),
        }
        for name, values in snapshot.items()
    ]
    rows.sort(key=lambda row: (-float(row["p95_budget_ratio"]), str(row["name"])))
    return {
        "status": (
            "no_evidence" if not rows else
            ("passed" if all(row["status"] == "passed" for row in rows) else "over_budget")
        ),
        "interaction_count": sum(int(row["samples"]) for row in rows),
        "violating_interaction_count": sum(int(row["violations"]) for row in rows),
        "slowest": rows[:20],
        "interactions": snapshot,
    }


def reset_ui_performance_samples() -> None:
    with _lock:
        _samples.clear()


__all__ = [
    "UI_BUDGETS_MS",
    "measure_ui_latency",
    "observe_ui_latency",
    "reset_ui_performance_samples",
    "ui_performance_snapshot",
    "ui_performance_health",
]
