"""Immutable evaluated-result capsules for source-specific solvers."""

from __future__ import annotations

import hashlib
import json
from typing import Any


SOLVER_CAPSULE_SCHEMA = "tech_connector.solver_result_capsule.v1"


def build_solver_result_capsule(
    *,
    source_packet: dict[str, Any],
    animation: dict[str, dict[str, Any]],
    procedural_interchange: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Package available evaluated animation/deformation evidence with hashes."""
    frame_range = {
        "start": float(source_packet.get("frame_start", 1) or 1),
        "end": float(source_packet.get("frame_end", 1) or 1),
        "frame_rate": float(source_packet.get("frame_rate", source_packet.get("fps", 24.0)) or 24.0),
    }
    channels: list[dict[str, Any]] = []
    blobs: dict[str, bytes] = {}

    def add_channel(kind: str, name: str, payload: Any) -> None:
        encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        blob_name = f"solver_capsules/{kind}/{digest[:24]}.json"
        blobs[blob_name] = encoded
        channels.append({
            "kind": kind,
            "name": name,
            "blob": blob_name,
            "sha256": digest,
            "size": len(encoded),
        })

    if animation:
        add_channel("animation", "tc_animation_takes", animation)
    for key in (
        "deformation_samples", "point_cache", "simulation_cache", "baked_frames",
        "morph_samples", "cloth_cache", "particle_cache", "solver_settings",
    ):
        value = source_packet.get(key)
        if value not in (None, "", [], {}):
            add_channel("solver_result" if key != "solver_settings" else "solver_settings", key, value)
    dependencies = sorted({
        str(entry.get("path") or "")
        for entry in procedural_interchange.get("entries") or []
        if isinstance(entry, dict) and str(entry.get("path") or "")
    })
    evaluated_kinds = sorted({channel["kind"] for channel in channels})
    capsule = {
        "schema": SOLVER_CAPSULE_SCHEMA,
        "frame_range": frame_range,
        "channels": channels,
        "channel_count": len(channels),
        "evaluated_kinds": evaluated_kinds,
        "procedural_dependencies": dependencies,
        "playback_ready": bool(channels),
        "replay_contract": {
            "schema": "tech_connector.solver_capsule_replay.v1",
            "range_policies": ["clamp", "loop", "error"],
            "numeric_interpolation": "linear",
            "discrete_interpolation": "nearest",
            "hash_validation_required": True,
        },
        "exact_solver_reconstruction": False,
        "exact_evaluated_replay": bool(channels),
        "coverage": (
            "evaluated_results_available" if channels
            else "settings_and_source_reference_only" if dependencies
            else "no_solver_evidence_detected"
        ),
        "limitation": (
            "Captured evaluated results are replayable over the recorded frame range; proprietary authoring semantics remain source-native."
            if channels else
            "No evaluated solver cache was present; reopen the source application or bake a cache for deterministic playback."
        ),
    }
    return capsule, blobs


def validate_solver_result_capsule(
    capsule: dict[str, Any],
    blobs: dict[str, bytes | bytearray | memoryview],
) -> list[str]:
    errors: list[str] = []
    if str(capsule.get("schema") or "") != SOLVER_CAPSULE_SCHEMA:
        errors.append("unsupported solver capsule schema")
    for channel in capsule.get("channels") or []:
        if not isinstance(channel, dict):
            errors.append("invalid solver capsule channel")
            continue
        name = str(channel.get("blob") or "")
        payload = blobs.get(name)
        if payload is None:
            errors.append(f"missing solver capsule blob: {name or '<empty>'}")
            continue
        expected = str(channel.get("sha256") or "")
        if expected and hashlib.sha256(bytes(payload)).hexdigest() != expected:
            errors.append(f"solver capsule hash mismatch: {name}")
    return errors
