from __future__ import annotations

"""Adverse-network qualification for prediction and authoritative reconciliation."""

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from tech_connector.game_engine.runtime.tc_network_impairment_service import (
    DeterministicNetworkSimulator,
    NetworkImpairmentProfile,
)
from tech_connector.game_engine.runtime.tc_root_motion_network_service import (
    RootMotionDelta,
    RootMotionPredictionSession,
    RootMotionState,
    compose_root_motion,
    root_motion_packet,
)


def _distance(first: RootMotionState, second: RootMotionState) -> float:
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(first.position, second.position)))


def _run_trial(*, seed: int, frames: int, snapshot_interval: int,
               profile: NetworkImpairmentProfile) -> dict[str, Any]:
    network = DeterministicNetworkSimulator(profile, seed=seed)
    server = RootMotionState(0, (0.0, 0.0, 0.0), 0.0)
    client = RootMotionPredictionSession(server, history_frames=max(240, frames + 8))
    frame_ms = 1000.0 / 60.0
    corrections = stale_packets = accepted_packets = 0
    worst_position_error = 0.0
    delivery_trace: list[tuple[int, int, bool]] = []

    def deliver(now_ms: float) -> None:
        nonlocal corrections, stale_packets, accepted_packets, worst_position_error
        for delivered in network.advance(now_ms):
            result = client.apply_authoritative(delivered.payload)
            delivery_trace.append((delivered.sequence, int(delivered.payload["frame"]), delivered.duplicate))
            if result["accepted"]:
                accepted_packets += 1
                corrections += int(bool(result["corrected"]))
                worst_position_error = max(worst_position_error, float(result["position_error"]))
            else:
                stale_packets += 1

    now_ms = 0.0
    for frame in range(1, max(2, int(frames)) + 1):
        # A small client-side speed bias intentionally exercises correction and replay.
        server_delta = RootMotionDelta((0.012, 0.0, 0.052), 0.18)
        predicted_delta = RootMotionDelta((0.0125, 0.0, 0.0535), 0.185)
        server = compose_root_motion(server, server_delta)
        client.advance(predicted_delta)
        now_ms = frame * frame_ms
        if frame % max(1, int(snapshot_interval)) == 0:
            network.send(root_motion_packet(server), now_ms=now_ms, reliable=True)
        deliver(now_ms)

    # The terminal authoritative snapshot must converge even when earlier packets were lost.
    network.send(root_motion_packet(server), now_ms=now_ms, reliable=True)
    flush_deadline = now_ms + max(5000.0, profile.retry_ms * profile.maximum_attempts * 2.0)
    while network.pending_count and now_ms < flush_deadline:
        now_ms += max(1.0, min(10.0, profile.retry_ms * 0.25))
        deliver(now_ms)

    metrics = network.metrics()
    position_error = _distance(client.state, server)
    yaw_error = abs((client.state.yaw_degrees - server.yaw_degrees + 180.0) % 360.0 - 180.0)
    trace_hash = hashlib.sha256(json.dumps(
        {"delivery": delivery_trace, "metrics": metrics, "state": client.state.__dict__},
        sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()
    return {
        "frames": frames, "accepted_packets": accepted_packets,
        "stale_packets": stale_packets, "corrections": corrections,
        "worst_position_error": worst_position_error,
        "final_position_error": position_error, "final_yaw_error_degrees": yaw_error,
        "final_server_frame": server.frame, "final_client_frame": client.state.frame,
        "trace_hash": trace_hash, "network": metrics,
    }


def qualify_networked_runtime(
    *, seed: int = 24051984, frames: int = 240, snapshot_interval: int = 3,
    profile: NetworkImpairmentProfile | None = None, output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run two isolated adverse-network trials and require deterministic convergence."""
    selected = profile or NetworkImpairmentProfile(
        latency_ms=85.0, jitter_ms=35.0, packet_loss=0.18,
        duplicate_probability=0.12, reorder_probability=0.22,
        reorder_delay_ms=110.0, retry_ms=65.0, maximum_attempts=10,
    )
    first = _run_trial(
        seed=int(seed), frames=max(30, int(frames)),
        snapshot_interval=max(1, int(snapshot_interval)), profile=selected,
    )
    repeat = _run_trial(
        seed=int(seed), frames=max(30, int(frames)),
        snapshot_interval=max(1, int(snapshot_interval)), profile=selected,
    )
    network = first["network"]
    checks = {
        "latency_and_jitter_exercised": selected.latency_ms > 0.0 and selected.jitter_ms > 0.0,
        "packet_loss_exercised": network["dropped_transmissions"] > 0,
        "retries_exercised": network["retries"] > 0,
        "reordering_exercised": network["reordered"] > 0,
        "duplicate_or_stale_rejection": network["duplicates"] > 0 and first["stale_packets"] > 0,
        "bounded_queue": (
            network["queue_overflows"] == 0
            and network["peak_queued_packets"] <= selected.maximum_queued_packets
            and network["pending_packets"] == 0
        ),
        "prediction_reconciliation": first["corrections"] > 0 and first["worst_position_error"] > 0.0,
        "final_convergence": (
            first["final_client_frame"] == first["final_server_frame"]
            and first["final_position_error"] <= 1.0e-9
            and first["final_yaw_error_degrees"] <= 1.0e-9
        ),
        "deterministic_impairment_replay": first["trace_hash"] == repeat["trace_hash"],
    }
    blockers = [name for name, passed in checks.items() if not passed]
    receipt = {
        "schema": "tech_connector.network_runtime_qualification.v1",
        "qualified": not blockers,
        "checks": checks,
        "blockers": blockers,
        "trial": first,
        "repeat_trace_hash": repeat["trace_hash"],
    }
    if output_dir is not None:
        output = Path(output_dir).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        report = output / "network_runtime_qualification.json"
        receipt["report"] = str(report)
        report.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt


__all__ = ["qualify_networked_runtime"]
