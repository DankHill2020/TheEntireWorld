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
from tech_connector.game_engine.runtime.tc_fighting_rollback_service import (
    FighterInput,
    FightingRollbackSession,
    fighting_frame_hash,
)
from tech_connector.game_engine.runtime.tc_multiplayer_session_service import MultiplayerSession
from tech_connector.game_engine.runtime.tc_combat_damage_service import (
    CombatHitResult,
    CombatantDamageState,
    humanoid_damage_profile,
    resolve_combat_damage,
)
from tech_connector.game_engine.runtime.tc_combat_network_service import CombatReplicationSession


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


def _fighting_controls(frame: int) -> tuple[FighterInput, FighterInput]:
    """Produce two distinct, deterministic local-player input streams."""

    return (
        FighterInput(
            move=1 if frame <= 24 else (-1 if 70 <= frame < 82 else 0),
            attack=frame % 13 == 0,
            guard=42 <= frame < 50,
            throw=frame in {61, 121},
        ),
        FighterInput(
            move=-1 if frame <= 20 else (1 if 88 <= frame < 98 else 0),
            attack=frame % 17 == 0,
            guard=54 <= frame < 64,
            throw=frame in {79, 139},
        ),
    )


def _run_fighting_rollback_trial(*, frames: int) -> dict[str, Any]:
    total = max(90, int(frames))
    baseline = FightingRollbackSession(history_frames=total + 16)
    delayed = FightingRollbackSession(history_frames=total + 16)
    pending: list[tuple[int, int, FighterInput]] = []
    independently_active = False

    for frame in range(1, total + 1):
        first, second = _fighting_controls(frame)
        independently_active = independently_active or first != second
        baseline.advance(first, second)
        delayed.advance(first, FighterInput())
        pending.append((frame + 3 + frame % 5, frame, second))
        due = [row for row in pending if row[0] <= frame]
        pending = [row for row in pending if row[0] > frame]
        for _delivery, input_frame, authoritative in due:
            delayed.correct_input(input_frame, 2, authoritative)

    for _delivery, input_frame, authoritative in sorted(pending):
        delayed.correct_input(input_frame, 2, authoritative)

    baseline_hash = fighting_frame_hash(baseline.state)
    delayed_hash = fighting_frame_hash(delayed.state)
    return {
        "frames": total,
        "baseline_hash": baseline_hash,
        "rollback_hash": delayed_hash,
        "converged": baseline_hash == delayed_hash,
        "corrections": delayed.corrections,
        "replayed_frames": delayed.replayed_frames,
        "independent_input_streams": independently_active,
        "player_one_health": delayed.state.player_one.health,
        "player_two_health": delayed.state.player_two.health,
        "state": {
            "frame": delayed.state.frame,
            "round_frames_remaining": delayed.state.round_frames_remaining,
        },
    }


def qualify_fighting_rollback_runtime(
    *,
    frames: int = 240,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Prove deterministic late-input rollback for two independent fighters."""

    first = _run_fighting_rollback_trial(frames=max(90, int(frames)))
    repeat = _run_fighting_rollback_trial(frames=max(90, int(frames)))
    checks = {
        "independent_player_inputs": first["independent_input_streams"],
        "late_input_rollback_exercised": (
            first["corrections"] > 0 and first["replayed_frames"] > first["corrections"]
        ),
        "authoritative_convergence": first["converged"],
        "deterministic_replay": (
            first["rollback_hash"] == repeat["rollback_hash"]
            and first["corrections"] == repeat["corrections"]
        ),
        "round_state_advanced": (
            first["state"]["frame"] == max(90, int(frames))
            and first["state"]["round_frames_remaining"] < 60 * 99
        ),
    }
    blockers = [name for name, passed in checks.items() if not passed]
    receipt = {
        "schema": "tech_connector.fighting_rollback_qualification.v1",
        "qualified": not blockers,
        "checks": checks,
        "blockers": blockers,
        "trial": first,
        "repeat_hash": repeat["rollback_hash"],
    }
    if output_dir is not None:
        output = Path(output_dir).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        report = output / "fighting_rollback_qualification.json"
        receipt["report"] = str(report)
        report.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt


def qualify_multiplayer_session_continuity(
    *,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Exercise lobby identity, host migration, travel, and reconnect safety."""

    secret = b"tc-session-continuity-qualification-secret"
    session = MultiplayerSession("qualification-session", session_secret=secret, max_players=4)
    first = session.join("player-1", "Host")
    second = session.join("player-2", "Second")
    third = session.join("player-3", "Third")
    session.assign_owner("FighterOne", "player-1")
    session.assign_owner("FighterTwo", "player-2")
    session.assign_owner("SharedBall", "player-3")
    ownership_before = dict(session.entity_owners)

    migration = session.disconnect("player-1")
    travel = session.travel("MatchTwo", seamless=True)
    session.disconnect("player-3")
    reconnected = session.join(
        "player-3", "Third", reconnect_ticket=str(third["reconnect_ticket"]),
    )
    session.disconnect("player-3")
    replay_rejected = False
    try:
        session.join("player-3", reconnect_ticket=str(third["reconnect_ticket"]))
    except ValueError:
        replay_rejected = True
    reconnected_again = session.join(
        "player-3", reconnect_ticket=str(reconnected["reconnect_ticket"]),
    )
    tamper_rejected = False
    session.disconnect("player-3")
    try:
        session.join("player-3", reconnect_ticket=str(reconnected_again["reconnect_ticket"]) + "tampered")
    except ValueError:
        tamper_rejected = True
    session.join("player-3", reconnect_ticket=str(reconnected_again["reconnect_ticket"]))

    snapshot = session.snapshot()
    restored = MultiplayerSession.restore(snapshot, session_secret=secret)
    checks = {
        "distinct_players_joined": len(session.players) == 3,
        "deterministic_host_migration": (
            migration["host_migrated"] is True
            and migration["old_host_player_id"] == first["player_id"]
            and migration["host_player_id"] == second["player_id"]
        ),
        "ownership_preserved_during_migration": dict(session.entity_owners) == ownership_before,
        "ownership_preserved_during_seamless_travel": travel["ownership"] == ownership_before,
        "signed_reconnect_succeeded": reconnected["reconnected"] is True,
        "reconnect_ticket_replay_rejected": replay_rejected,
        "reconnect_ticket_tamper_rejected": tamper_rejected,
        "migration_snapshot_restored": restored.snapshot() == snapshot,
    }
    blockers = [name for name, passed in checks.items() if not passed]
    receipt = {
        "schema": "tech_connector.multiplayer_session_continuity_qualification.v1",
        "qualified": not blockers,
        "checks": checks,
        "blockers": blockers,
        "migration": migration,
        "travel": travel,
        "snapshot": snapshot,
    }
    if output_dir is not None:
        output = Path(output_dir).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        report = output / "multiplayer_session_continuity_qualification.json"
        receipt["report"] = str(report)
        report.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt


def qualify_combat_replication_runtime(
    *, seed: int = 24051984,
    profile: NetworkImpairmentProfile | None = None,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Prove authoritative combat state and presentation survive adverse delivery exactly once."""

    selected = profile or NetworkImpairmentProfile(
        latency_ms=70.0, jitter_ms=30.0, packet_loss=0.15,
        duplicate_probability=0.2, reorder_probability=0.25,
        reorder_delay_ms=90.0, retry_ms=50.0, maximum_attempts=10,
    )
    secret = b"tc-combat-replication-qualification-secret"
    damage_profile = humanoid_damage_profile(gore_mode="reduced")
    damage_state = CombatantDamageState.fresh(damage_profile)
    server = CombatReplicationSession(
        authority="server", target_id="Enemy", session_secret=secret,
        initial_health=damage_profile.maximum_health,
    )
    client = CombatReplicationSession(
        authority="client", target_id="Enemy", session_secret=secret,
        initial_health=damage_profile.maximum_health,
    )
    packets: list[dict[str, Any]] = []
    for sequence in range(1, 6):
        headshot = sequence == 5
        hit = CombatHitResult(
            attacker_id="Player", target_id="Enemy", weapon_id="QualificationRifle",
            point=(0.0, 1.7 if headshot else 1.0, 4.0), normal=(0.0, 0.0, -1.0),
            direction=(0.0, 0.0, 1.0), bone_id="head" if headshot else "spine_02",
            relative_speed=180.0, impulse=36.0, authority_frame=sequence * 6,
            damage_tags=("damage.ballistic",), trace_id=f"combat-qualified-{sequence}",
        )
        receipt = resolve_combat_damage(
            damage_profile, damage_state, hit, 15.0 if headshot else 12.0,
            gore_mode="reduced",
        )
        packets.append(server.author(receipt, sequence=sequence, server_frame=sequence * 6))

    network = DeterministicNetworkSimulator(selected, seed=int(seed) ^ 0xC0B47)
    for index, packet in enumerate(packets):
        network.send(packet, now_ms=float(index * 10), reliable=True)
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    now_ms = 0.0
    deadline = max(5000.0, selected.retry_ms * selected.maximum_attempts * 3.0)
    while network.pending_count and now_ms <= deadline:
        now_ms += 5.0
        for delivered in network.advance(now_ms):
            result = client.apply_authoritative(delivered.payload)
            (accepted if result["accepted"] else rejected).append(result)

    replay = client.apply_authoritative(packets[-1])
    forged = dict(packets[-1])
    forged["receipt"] = dict(forged["receipt"]) | {"health_after": 100.0}
    tamper_rejected = False
    try:
        client.apply_authoritative(forged)
    except ValueError:
        tamper_rejected = True
    client_authoring_rejected = False
    try:
        client.author(
            resolve_combat_damage(
                damage_profile, CombatantDamageState.fresh(damage_profile),
                CombatHitResult(
                    attacker_id="Player", target_id="Enemy", weapon_id="InvalidClientShot",
                    point=(0.0, 1.0, 0.0), normal=(0.0, 1.0, 0.0),
                    direction=(0.0, 0.0, 1.0), bone_id="torso", relative_speed=1.0,
                    impulse=1.0, authority_frame=99, damage_tags=(), trace_id="client-forgery",
                ), 1.0,
            ),
            sequence=99, server_frame=99,
        )
    except PermissionError:
        client_authoring_rejected = True

    accepted_traces = [str(row["trace_id"]) for row in accepted]
    presentation_events = [
        event for row in accepted for event in tuple(row.get("presentation_events") or ())
    ]
    checks = {
        "authoritative_health_converged": abs(client.health - damage_state.health) <= 1.0e-9,
        "newest_server_frame_applied": client.latest_server_frame == packets[-1]["server_frame"],
        "duplicates_and_stale_packets_rejected": bool(rejected) and replay["accepted"] is False,
        "each_accepted_trace_applied_once": len(accepted_traces) == len(set(accepted_traces)),
        "presentation_replayed_only_for_accepted_receipts": bool(presentation_events),
        "tampered_receipt_rejected": tamper_rejected,
        "client_cannot_author_damage": client_authoring_rejected,
        "bounded_delivery_queue": (
            network.pending_count == 0
            and network.metrics()["queue_overflows"] == 0
            and network.metrics()["peak_queued_packets"] <= selected.maximum_queued_packets
        ),
    }
    blockers = [name for name, passed in checks.items() if not passed]
    result = {
        "schema": "tech_connector.combat_replication_qualification.v1",
        "qualified": not blockers, "checks": checks, "blockers": blockers,
        "authoritative_health": damage_state.health, "client_health": client.health,
        "accepted_receipts": len(accepted), "rejected_receipts": len(rejected) + 1,
        "accepted_trace_ids": accepted_traces,
        "presentation_event_count": len(presentation_events),
        "network": network.metrics(),
    }
    if output_dir is not None:
        output = Path(output_dir).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        report = output / "combat_replication_qualification.json"
        result["report"] = str(report)
        report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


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
    fighting_receipt = qualify_fighting_rollback_runtime(frames=max(90, int(frames)))
    fighting = fighting_receipt["trial"]
    session_continuity = qualify_multiplayer_session_continuity()
    combat_replication = qualify_combat_replication_runtime(seed=int(seed), profile=selected)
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
        "fighting_independent_player_inputs": fighting["independent_input_streams"],
        "fighting_late_input_rollback_exercised": (
            fighting["corrections"] > 0 and fighting["replayed_frames"] > fighting["corrections"]
        ),
        "fighting_rollback_convergence": fighting["converged"],
        "fighting_rollback_deterministic": fighting_receipt["checks"]["deterministic_replay"],
        "session_host_migration_travel_and_reconnect": session_continuity["qualified"],
        "combat_authoritative_replication": combat_replication["qualified"],
    }
    blockers = [name for name, passed in checks.items() if not passed]
    receipt = {
        "schema": "tech_connector.network_runtime_qualification.v1",
        "qualified": not blockers,
        "checks": checks,
        "blockers": blockers,
        "trial": first,
        "repeat_trace_hash": repeat["trace_hash"],
        "fighting_rollback": fighting,
        "session_continuity": session_continuity,
        "combat_replication": combat_replication,
    }
    if output_dir is not None:
        output = Path(output_dir).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        report = output / "network_runtime_qualification.json"
        receipt["report"] = str(report)
        report.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt


__all__ = [
    "qualify_fighting_rollback_runtime",
    "qualify_multiplayer_session_continuity",
    "qualify_combat_replication_runtime",
    "qualify_networked_runtime",
]
