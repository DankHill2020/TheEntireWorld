"""Shared physical sampling, checkpoint and result contract for Garden solvers."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import hashlib
import json
import time
from typing import Any, Protocol

MODES = ("scientific", "realtime", "cinematic", "hybrid")


class PhysicalSolver(Protocol):
    """A solver owns its state and numerical substeps. The runner owns sampling and reporting."""

    steps: int
    every: int
    index: int
    memory: int

    def describe(self) -> dict: ...
    def restore(self, checkpoint: Mapping) -> None: ...
    def diagnostics(self) -> dict: ...
    def frame(self, diagnostics: dict) -> dict: ...
    def advance_sample_clock(self, cancelled) -> None: ...
    def verification(self) -> tuple[bool, str]: ...
    def material_records(self) -> list[dict]: ...


def _check_fields(data, allowed, label):
    if not isinstance(data, Mapping):
        raise ValueError(f"{label} needs a named set of fields.")
    unknown = set(data).difference(allowed)
    if unknown:
        raise ValueError(f"Unsupported {label} fields: {', '.join(map(str, unknown))}")


def _positive_int(value, name):
    if type(value) is not int or value < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def _digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def checkpoint_at(result: Mapping[str, Any], sample: int = -1) -> dict:
    frame = deepcopy(result["frames"][sample])
    return dict(experiment=result["experiment"], checksum=_digest(frame), frame=frame)


def run_experiment(factory, spec, *, progress=None, cancelled=None, on_sample=None,
                   checkpoint=None, until_step=None):
    """Run one solver on an isolated definition. Saved content cannot supply executable code."""
    start = time.perf_counter()
    if cancelled and cancelled():
        raise InterruptedError("Simulation cancelled.")
    spec = deepcopy(spec)
    run: PhysicalSolver = factory(spec)
    if checkpoint is not None:
        try:
            run.restore(checkpoint)
        except (TypeError, KeyError, IndexError, OverflowError) as exc:
            raise ValueError("Incomplete or malformed simulation checkpoint.") from exc
    stop = run.steps if until_step is None else until_step
    if type(stop) is not int or not run.index <= stop <= run.steps:
        raise ValueError("Stop must be an integer between the current step and the end.")
    frames = []
    while True:
        if cancelled and cancelled():
            raise InterruptedError("Simulation cancelled.")
        d = run.diagnostics()
        if not frames or run.index % run.every == 0 or run.index == stop:
            frame = run.frame(d)
            frames.append(frame)
            if on_sample:
                on_sample(deepcopy(frame))
        if progress:
            progress(run.index, stop)
        if run.index == stop:
            break
        run.advance_sample_clock(cancelled)
    within, scope = run.verification()
    complete = run.index == run.steps
    result = run.describe()
    result.update(frames=frames, complete=complete, verified=within and complete,
                  status="tolerance_exceeded" if not within else ("completed" if complete else "paused"),
                  diagnostics=dict(d, estimated_bytes=run.memory),
                  verification_scope=scope, definition=spec, materials=run.material_records())
    if hasattr(run, "execution_details"):
        result["execution"] = run.execution_details()
    result["checkpoint"] = checkpoint_at(result)
    result["diagnostics"]["elapsed_ms"] = (time.perf_counter()-start)*1000.
    return result
