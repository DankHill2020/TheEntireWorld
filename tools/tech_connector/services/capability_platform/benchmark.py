from __future__ import annotations

from dataclasses import asdict, dataclass
import statistics
import time
import tracemalloc
from typing import Any, Mapping

from .service import CapabilityPlatform


@dataclass(frozen=True)
class CapabilityBenchmarkResult:
    iterations: int
    p50_ms: float
    p95_ms: float
    max_ms: float
    peak_memory_bytes: int
    completed: int
    failed: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def benchmark_program(
    platform: CapabilityPlatform,
    program: Mapping[str, Any],
    *,
    iterations: int = 100,
    approval_granted: bool = False,
) -> CapabilityBenchmarkResult:
    """Measure compile+execute cost using a bounded, repeatable workload."""
    iterations = max(1, min(int(iterations), 10_000))
    durations: list[float] = []
    completed = failed = 0
    tracemalloc.start()
    try:
        for _ in range(iterations):
            started = time.perf_counter()
            receipt = platform.execute(
                program, approval_granted=approval_granted, record_timeline=False
            )
            durations.append((time.perf_counter() - started) * 1000.0)
            if receipt.status == "completed":
                completed += 1
            else:
                failed += 1
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    ordered = sorted(durations)
    p95_index = min(len(ordered) - 1, max(0, int(len(ordered) * 0.95) - 1))
    return CapabilityBenchmarkResult(
        iterations=iterations, p50_ms=statistics.median(ordered), p95_ms=ordered[p95_index],
        max_ms=max(ordered), peak_memory_bytes=peak, completed=completed, failed=failed,
    )
