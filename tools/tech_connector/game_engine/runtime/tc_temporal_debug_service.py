"""Bounded cross-subsystem temporal debugging, rewind, and causality queries."""

from __future__ import annotations

from collections import OrderedDict, deque
from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from threading import RLock
import time
from typing import Any, Iterable, Mapping


SCHEMA = "tech_connector.temporal_debug_capture.v1"


def _bounded(value: Any, *, depth: int = 0) -> Any:
    if depth >= 6:
        return "<depth-limit>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:4000]
    if isinstance(value, Mapping):
        return {
            str(key)[:160]: _bounded(item, depth=depth + 1)
            for key, item in list(value.items())[:100]
        }
    if isinstance(value, (list, tuple, set)):
        return [_bounded(item, depth=depth + 1) for item in list(value)[:200]]
    return repr(value)[:1000]


@dataclass(frozen=True)
class TemporalDebugEvent:
    sequence: int
    frame: int
    timestamp: float
    subsystem: str
    event_type: str
    name: str
    entity_id: str = ""
    correlation_id: str = ""
    payload: dict[str, Any] | None = None
    changes: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class TemporalDebugRecorder:
    """Keep an inspectable ring buffer without blocking runtime producers."""

    def __init__(self, *, maximum_events: int = 20_000, maximum_checkpoints: int = 240) -> None:
        self.maximum_events = max(100, int(maximum_events))
        self.maximum_checkpoints = max(2, int(maximum_checkpoints))
        self._events: deque[TemporalDebugEvent] = deque(maxlen=self.maximum_events)
        self._checkpoints: OrderedDict[int, dict[str, Any]] = OrderedDict()
        self._sequence = 0
        self._lock = RLock()

    def record(
        self,
        *,
        frame: int,
        subsystem: str,
        event_type: str,
        name: str,
        entity_id: str = "",
        correlation_id: str = "",
        payload: Mapping[str, Any] | None = None,
        changes: Mapping[str, Any] | None = None,
    ) -> TemporalDebugEvent:
        with self._lock:
            self._sequence += 1
            event = TemporalDebugEvent(
                sequence=self._sequence,
                frame=max(0, int(frame)),
                timestamp=time.time(),
                subsystem=str(subsystem or "runtime"),
                event_type=str(event_type or "event"),
                name=str(name or "event"),
                entity_id=str(entity_id or ""),
                correlation_id=str(correlation_id or ""),
                payload=dict(_bounded(dict(payload or {}))),
                changes=dict(_bounded(dict(changes or {}))),
            )
            self._events.append(event)
            return event

    def checkpoint(self, frame: int, state: Mapping[str, Any]) -> dict[str, Any]:
        key = max(0, int(frame))
        bounded = dict(_bounded(dict(state or {})))
        with self._lock:
            self._checkpoints[key] = bounded
            self._checkpoints.move_to_end(key)
            while len(self._checkpoints) > self.maximum_checkpoints:
                self._checkpoints.popitem(last=False)
        return deepcopy(bounded)

    def query(
        self,
        *,
        start_frame: int = 0,
        end_frame: int | None = None,
        subsystems: Iterable[str] = (),
        entity_id: str = "",
        correlation_id: str = "",
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        wanted = {str(value).casefold() for value in subsystems if str(value)}
        final = float("inf") if end_frame is None else max(0, int(end_frame))
        with self._lock:
            rows = list(self._events)
        matches = [
            event.to_dict()
            for event in rows
            if max(0, int(start_frame)) <= event.frame <= final
            and (not wanted or event.subsystem.casefold() in wanted)
            and (not entity_id or event.entity_id == str(entity_id))
            and (not correlation_id or event.correlation_id == str(correlation_id))
        ]
        return matches[-max(1, min(10_000, int(limit))):]

    def rewind(self, frame: int) -> dict[str, Any]:
        target = max(0, int(frame))
        with self._lock:
            checkpoint_frame = max(
                (value for value in self._checkpoints if value <= target),
                default=-1,
            )
            state = deepcopy(self._checkpoints.get(checkpoint_frame, {}))
        return {
            "target_frame": target,
            "checkpoint_frame": checkpoint_frame,
            "checkpoint_state": state,
            "events": self.query(
                start_frame=max(0, checkpoint_frame), end_frame=target, limit=self.maximum_events,
            ),
            "restorable": checkpoint_frame >= 0,
        }

    def why(self, field_path: str, *, frame: int | None = None) -> dict[str, Any]:
        path = str(field_path or "").strip()
        if not path:
            raise ValueError("A field path is required for temporal causality lookup.")
        target = float("inf") if frame is None else max(0, int(frame))
        with self._lock:
            rows = list(self._events)
        for event in reversed(rows):
            changes = dict(event.changes or {})
            if event.frame <= target and path in changes:
                return {
                    "found": True,
                    "field_path": path,
                    "change": deepcopy(changes[path]),
                    "event": event.to_dict(),
                }
        return {"found": False, "field_path": path, "change": None, "event": None}

    def capture(self) -> dict[str, Any]:
        with self._lock:
            events = [event.to_dict() for event in self._events]
            checkpoints = {str(frame): deepcopy(state) for frame, state in self._checkpoints.items()}
        subsystem_counts: dict[str, int] = {}
        for event in events:
            subsystem = str(event.get("subsystem") or "runtime")
            subsystem_counts[subsystem] = subsystem_counts.get(subsystem, 0) + 1
        return {
            "schema": SCHEMA,
            "event_count": len(events),
            "checkpoint_count": len(checkpoints),
            "first_frame": min((int(row["frame"]) for row in events), default=0),
            "last_frame": max((int(row["frame"]) for row in events), default=0),
            "subsystem_counts": dict(sorted(subsystem_counts.items())),
            "events": events,
            "checkpoints": checkpoints,
        }

    def frame_summary(self, frame: int) -> dict[str, Any]:
        """Summarize correlated work and timings for one runtime frame."""
        target = max(0, int(frame))
        events = self.query(start_frame=target, end_frame=target, limit=self.maximum_events)
        subsystem_counts: dict[str, int] = {}
        duration_by_subsystem: dict[str, float] = {}
        thread_counts: dict[str, int] = {}
        for event in events:
            subsystem = str(event.get("subsystem") or "runtime")
            subsystem_counts[subsystem] = subsystem_counts.get(subsystem, 0) + 1
            payload = dict(event.get("payload") or {})
            duration = payload.get("duration_ms")
            if isinstance(duration, (int, float)):
                duration_by_subsystem[subsystem] = duration_by_subsystem.get(subsystem, 0.0) + float(duration)
            thread = str(payload.get("thread") or "")
            if thread:
                thread_counts[thread] = thread_counts.get(thread, 0) + 1
        return {
            "frame": target,
            "event_count": len(events),
            "subsystem_counts": dict(sorted(subsystem_counts.items())),
            "duration_ms_by_subsystem": dict(sorted(duration_by_subsystem.items())),
            "thread_event_counts": dict(sorted(thread_counts.items())),
            "events": events,
        }

    def network_replication_inspector(
        self, *, entity_id: str = "", correlation_id: str = "", limit: int = 1000,
    ) -> dict[str, Any]:
        """Build a connection/entity view from recorded network and rollback events."""
        events = self.query(
            subsystems=("network",), entity_id=entity_id,
            correlation_id=correlation_id, limit=limit,
        )
        event_type_counts: dict[str, int] = {}
        entity_counts: dict[str, int] = {}
        latest_by_entity: dict[str, dict[str, Any]] = {}
        corrections = replayed_frames = 0
        for event in events:
            event_type = str(event.get("event_type") or "event")
            event_type_counts[event_type] = event_type_counts.get(event_type, 0) + 1
            entity = str(event.get("entity_id") or "<session>")
            entity_counts[entity] = entity_counts.get(entity, 0) + 1
            latest_by_entity[entity] = event
            payload = dict(event.get("payload") or {})
            corrections += int(bool(payload.get("corrected")))
            replayed_frames += max(0, int(payload.get("replayed_frames") or 0))
        return {
            "event_count": len(events),
            "event_type_counts": dict(sorted(event_type_counts.items())),
            "entity_event_counts": dict(sorted(entity_counts.items())),
            "corrections": corrections,
            "replayed_frames": replayed_frames,
            "latest_by_entity": latest_by_entity,
            "events": events,
        }

    def memory_summary(self, *, correlation_id: str = "") -> dict[str, Any]:
        """Summarize recorded allocation/free events without retaining object references."""
        events = self.query(subsystems=("memory",), correlation_id=correlation_id, limit=10_000)
        allocations: dict[str, int] = {}
        peak_bytes = current_bytes = 0
        for event in events:
            payload = dict(event.get("payload") or {})
            allocation_id = str(payload.get("allocation_id") or event.get("sequence") or "")
            size = max(0, int(payload.get("bytes") or 0))
            if str(event.get("event_type") or "") == "allocation":
                previous = allocations.get(allocation_id, 0)
                allocations[allocation_id] = size
                current_bytes += size - previous
                peak_bytes = max(peak_bytes, current_bytes)
            elif str(event.get("event_type") or "") == "free":
                current_bytes -= allocations.pop(allocation_id, 0)
        return {
            "event_count": len(events),
            "outstanding_allocation_count": len(allocations),
            "outstanding_bytes": max(0, current_bytes),
            "peak_bytes": peak_bytes,
            "outstanding_allocations": dict(sorted(allocations.items())),
        }

    def export(self, path: str | Path) -> dict[str, Any]:
        target = Path(path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        capture = self.capture()
        target.write_text(json.dumps(capture, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return {"path": str(target), **{key: capture[key] for key in (
            "schema", "event_count", "checkpoint_count", "first_frame", "last_frame", "subsystem_counts",
        )}}

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
            self._checkpoints.clear()
            self._sequence = 0


_DEFAULT_TEMPORAL_DEBUG_RECORDER = TemporalDebugRecorder()


def default_temporal_debug_recorder() -> TemporalDebugRecorder:
    return _DEFAULT_TEMPORAL_DEBUG_RECORDER


def qualify_temporal_debug_runtime(
    *, output_dir: str | Path | None = None, maximum_record_p95_ms: float = 1.0,
) -> dict[str, Any]:
    """Exercise the temporal recorder in isolation and write a fail-closed receipt."""

    recorder = TemporalDebugRecorder(maximum_events=100, maximum_checkpoints=3)
    subsystems = ("input", "gameplay_graph", "animation", "ai", "physics", "network", "log", "memory")
    durations_ms: list[float] = []
    recorder.checkpoint(0, {"player": {"health": 100}, "frame": 0})
    for frame in range(1, 121):
        subsystem = subsystems[(frame - 1) % len(subsystems)]
        event_type = "allocation" if subsystem == "memory" else "qualification_event"
        payload: dict[str, Any] = {
            "frame": frame,
            "duration_ms": 0.05 + (frame % 5) * 0.01,
            "thread": "GameThread" if subsystem != "physics" else "PhysicsWorker",
        }
        if subsystem == "memory":
            payload.update({"allocation_id": f"qualification-{frame}", "bytes": 256})
        if subsystem == "network":
            payload.update({"corrected": True, "replayed_frames": 2})
        started = time.perf_counter()
        recorder.record(
            frame=frame,
            subsystem=subsystem,
            event_type=event_type,
            name=f"{subsystem}.frame",
            entity_id="QualificationPlayer",
            correlation_id="temporal-qualification",
            payload=payload,
            changes={"player.health": {"before": 101 - frame, "after": 100 - frame}},
        )
        durations_ms.append((time.perf_counter() - started) * 1000.0)
        if frame % 30 == 0:
            recorder.checkpoint(frame, {"player": {"health": 100 - frame}, "frame": frame})

    capture = recorder.capture()
    query = recorder.query(
        start_frame=80, end_frame=100, subsystems=("physics",),
        entity_id="QualificationPlayer", correlation_id="temporal-qualification",
    )
    rewind = recorder.rewind(95)
    causality = recorder.why("player.health", frame=95)
    frame_summary = recorder.frame_summary(117)
    network_inspector = recorder.network_replication_inspector(
        correlation_id="temporal-qualification",
    )
    memory_summary = recorder.memory_summary(correlation_id="temporal-qualification")
    ordered = sorted(durations_ms)
    p95_index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * 0.95) - 1))
    p95_ms = ordered[p95_index]
    checks = {
        "bounded_event_history": capture["event_count"] == 100,
        "bounded_checkpoint_history": capture["checkpoint_count"] == 3,
        "all_subsystems_observed": set(capture["subsystem_counts"]) == set(subsystems),
        "filtered_query_exact": bool(query) and all(
            row["subsystem"] == "physics" and 80 <= row["frame"] <= 100 for row in query
        ),
        "rewind_uses_nearest_prior_checkpoint": (
            rewind["restorable"] and rewind["checkpoint_frame"] == 90
            and rewind["checkpoint_state"].get("frame") == 90
        ),
        "causality_finds_latest_prior_change": (
            causality["found"] and int(dict(causality["event"])["frame"]) == 95
        ),
        "frame_and_thread_timeline": (
            frame_summary["subsystem_counts"] == {"physics": 1}
            and frame_summary["thread_event_counts"] == {"PhysicsWorker": 1}
            and frame_summary["duration_ms_by_subsystem"].get("physics", 0.0) > 0.0
        ),
        "network_inspector_correlates_replay": (
            network_inspector["corrections"] > 0 and network_inspector["replayed_frames"] > 0
        ),
        "memory_inspector_tracks_allocations": (
            memory_summary["outstanding_allocation_count"] > 0
            and memory_summary["outstanding_bytes"] > 0
        ),
        "record_p95_within_budget": p95_ms <= max(0.01, float(maximum_record_p95_ms)),
    }
    blockers = [name for name, passed in checks.items() if not passed]
    receipt = {
        "schema": "tech_connector.temporal_debug_qualification.v1",
        "qualified": not blockers,
        "checks": checks,
        "blockers": blockers,
        "event_count": capture["event_count"],
        "checkpoint_count": capture["checkpoint_count"],
        "subsystem_counts": capture["subsystem_counts"],
        "record_p95_ms": p95_ms,
        "record_budget_ms": float(maximum_record_p95_ms),
    }
    if output_dir is not None:
        output = Path(output_dir).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        capture_path = output / "temporal_debug_capture.json"
        receipt_path = output / "temporal_debug_qualification.json"
        recorder.export(capture_path)
        receipt["capture"] = str(capture_path)
        receipt["report"] = str(receipt_path)
        receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt


__all__ = [
    "SCHEMA",
    "TemporalDebugEvent",
    "TemporalDebugRecorder",
    "default_temporal_debug_recorder",
    "qualify_temporal_debug_runtime",
]
