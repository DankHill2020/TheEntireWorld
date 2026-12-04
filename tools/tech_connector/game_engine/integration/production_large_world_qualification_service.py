"""Executable large-world authoring, collaboration, and source-control qualification."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from time import perf_counter
from time import time_ns
from typing import Any

from tech_connector.game_engine.authoring.world_collaboration_service import (
    WorldCollaborationConflict, WorldCollaborationService,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE, UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.game_engine.integration.world_production_qualification_service import (
    qualify_world_production, validate_world_production_qualification,
)
from tech_connector.game_engine.integration.qualification_artifact_retention_service import (
    prune_stale_qualification_runs,
)
from tech_connector.game_engine.runtime.world_streaming_runtime_service import (
    StreamingCellState, StreamingSource, WorldStreamingRuntime,
)


SCHEMA = "tech_connector.production_large_world_qualification.v1"


def _run(command: list[str], cwd: Path, *, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)


def _qualify_source_control(root: Path, asset_count: int) -> dict[str, Any]:
    repository = root / "source_control_depot"; repository.mkdir(parents=True, exist_ok=True)
    count = max(100, int(asset_count)); assets = repository / "Content"; assets.mkdir(exist_ok=True)
    initialized = _run(["git", "init", "--initial-branch=main"], repository)
    _run(["git", "config", "user.email", "qualification@techconnector.local"], repository)
    _run(["git", "config", "user.name", "Tech Connector Qualification"], repository)
    for index in range(count):
        folder = assets / f"Cell_{index // 100:04d}"; folder.mkdir(exist_ok=True)
        (folder / f"WorldAsset_{index:06d}.tcasset").write_text(
            json.dumps({"asset_id": index, "cell": index // 10, "revision": 1}, sort_keys=True),
            encoding="utf-8",
        )
    added = _run(["git", "add", "Content"], repository, timeout=120)
    committed = _run(["git", "commit", "-m", "Initial large-world depot"], repository, timeout=120)
    changed = max(50, count // 4)
    for index in range(changed):
        path = assets / f"Cell_{index // 100:04d}" / f"WorldAsset_{index:06d}.tcasset"
        path.write_text(json.dumps({"asset_id": index, "cell": index // 10, "revision": 2}, sort_keys=True), encoding="utf-8")
    started = perf_counter(); status = _run(["git", "status", "--porcelain"], repository, timeout=60)
    status_seconds = perf_counter() - started
    changed_rows = [line for line in status.stdout.splitlines() if line.strip()]
    diff = _run(["git", "diff", "--stat"], repository, timeout=60)
    checks = {
        "repository_initialized": initialized.returncode == 0,
        "large_initial_commit": added.returncode == 0 and committed.returncode == 0,
        "all_modified_assets_detected": status.returncode == 0 and len(changed_rows) == changed,
        "status_within_budget": status_seconds <= 10.0,
        "diff_summary_available": diff.returncode == 0 and bool(diff.stdout.strip()),
    }
    return {"checks": checks, "asset_count": count, "modified_asset_count": changed,
            "status_seconds": status_seconds, "repository": str(repository),
            "stderr": "\n".join((initialized.stderr, added.stderr, committed.stderr, status.stderr))[-2000:]}


def _qualify_partition(cell_count: int) -> dict[str, Any]:
    count = max(100, int(cell_count)); width = max(10, int(count ** 0.5)); cells = []
    for index in range(count):
        x = index % width; z = index // width; layer = "Gameplay" if index % 2 == 0 else "Environment"
        cells.append(StreamingCellState(
            f"Cell_{index:06d}", (x * 100.0, z * 100.0, (x + 1) * 100.0, (z + 1) * 100.0),
            4.0, (f"Actor_{index:06d}",), hlod_asset_id=f"HLOD_{index:06d}", data_layers=(layer,),
        ))
    runtime = WorldStreamingRuntime(
        cells, maximum_loaded_cells=256, memory_mb=1024.0, maximum_requests=32,
        unload_hysteresis_frames=2, preload_seconds=0.5,
        data_layers={"Gameplay": "activated", "Environment": "activated"},
    )
    peak_memory = 0.0; peak_resident = 0; saw_hlod = False; loaded = 0; unloaded = 0
    for step in range(40):
        position = (float((step * 7 % width) * 100), float((step * 11 % max(1, count // width)) * 100))
        frame = runtime.tick([StreamingSource("EditorCamera", position, 850.0, 100, (700.0, 1100.0))])
        peak_memory = max(peak_memory, frame.memory_mb); peak_resident = max(peak_resident, len(frame.resident))
        saw_hlod = saw_hlod or bool(frame.hlod_visible); loaded += len(frame.loaded); unloaded += len(frame.unloaded)
    runtime.set_data_layer_state("Gameplay", "unloaded")
    layer_frame = runtime.tick([StreamingSource("EditorCamera", (0.0, 0.0), 850.0, 100)])
    for _ in range(runtime.unload_hysteresis_frames + 1):
        layer_frame = runtime.tick([StreamingSource("EditorCamera", (0.0, 0.0), 850.0, 100)])
    gameplay_resident = [cell.cell_id for cell in runtime.cells.values()
                         if cell.resident and "Gameplay" in cell.data_layers]
    gameplay_active = [cell.cell_id for cell in runtime.cells.values()
                       if cell.active and "Gameplay" in cell.data_layers]
    checks = {
        "partition_scale": len(runtime.cells) == count,
        "streaming_activity": loaded > 0 and unloaded > 0,
        "cell_budget_enforced": peak_resident <= 256,
        "memory_budget_enforced": peak_memory <= 1024.0,
        "hlod_fallback_visible": saw_hlod,
        "data_layer_unload_enforced": not gameplay_resident and not gameplay_active,
    }
    return {"checks": checks, "cell_count": count, "peak_resident_cells": peak_resident,
            "peak_memory_mb": peak_memory, "load_events": loaded, "unload_events": unloaded}


def _qualify_collaboration(root: Path, participant_count: int, operation_count: int) -> dict[str, Any]:
    service = WorldCollaborationService(root / "collaboration_project")
    owner = service.create_session("Production World", "Lead")
    participants = [owner]
    for index in range(1, max(2, int(participant_count))):
        participants.append(service.join_session(owner["session_id"], f"Artist {index}"))
    total = max(len(participants), int(operation_count)); applied = 0
    for participant_index, participant in enumerate(participants):
        edits = []
        for index in range(participant_index, total, len(participants)):
            edits.append({"target_id": f"Cell:{index // 10:05d}",
                          "property_path": f"actors.Actor_{index:06d}.transform", "value": [index, 0, index]})
        result = service.submit_transaction(
            owner["session_id"], participant["participant_id"], edits,
            base_revision=0, summary=f"Batch {participant_index}",
        )
        applied += int(result["operation_count"])
    conflict_detected = False
    try:
        service.submit_transaction(
            owner["session_id"], participants[1]["participant_id"],
            [{"target_id": "Cell:00000", "property_path": "actors.Actor_000000.transform", "value": [9, 9, 9]}],
            base_revision=0,
        )
    except WorldCollaborationConflict:
        conflict_detected = True
    service.acquire_lock(owner["session_id"], owner["participant_id"], "DataLayer:Gameplay")
    lock_rejected = False
    try:
        service.submit_transaction(
            owner["session_id"], participants[1]["participant_id"],
            [{"target_id": "DataLayer:Gameplay", "property_path": "state", "value": "loaded"}],
            base_revision=len(participants),
        )
    except WorldCollaborationConflict:
        lock_rejected = True
    checkpoint = service.write_checkpoint(owner["session_id"], owner["participant_id"], "Production Scale")
    snapshot = service.snapshot(owner["session_id"])
    checks = {
        "multi_user_presence": len(snapshot["participants"]) == len(participants),
        "scaled_disjoint_merge": applied == total and int(snapshot["revision"]) == len(participants),
        "stale_property_conflict_detected": conflict_detected,
        "cross_user_lock_enforced": lock_rejected,
        "checkpoint_written": Path(checkpoint["checkpoint_path"]).is_file(),
        "state_hash_stable": checkpoint["state_hash"] == snapshot["state_hash"],
    }
    return {"checks": checks, "participant_count": len(participants), "operation_count": applied,
            "revision": snapshot["revision"], "state_hash": snapshot["state_hash"],
            "checkpoint": checkpoint["checkpoint_path"]}


def qualify_production_large_world_parity(
    source_root: str | Path, output_directory: str | Path, *, cell_count: int = 10_000,
    participant_count: int = 8, collaboration_operations: int = 1_000,
    source_control_assets: int = 2_000, unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Qualify world authoring, partitioning, HLODs, collaboration, and depot scale."""
    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    run_name = f"run-{time_ns()}"; runs_root = output / "runs"
    prune_stale_qualification_runs(runs_root, keep_run_names=(run_name,))
    run_root = runs_root / run_name; run_root.mkdir(parents=True, exist_ok=False)
    world = qualify_world_production(source, run_root / "world_authoring", maximum_total_seconds=60.0)
    world_validation = validate_world_production_qualification(source, world)
    partition = _qualify_partition(cell_count)
    collaboration = _qualify_collaboration(run_root, participant_count, collaboration_operations)
    source_control = _qualify_source_control(run_root, source_control_assets)
    checks = {
        "world_authoring_and_build_pipeline": bool(world_validation.get("valid")),
        "partition_data_layers_and_hlods": all(partition["checks"].values()),
        "multi_user_conflict_safe_collaboration": all(collaboration["checks"].values()),
        "source_control_large_depot": all(source_control["checks"].values()),
    }
    passed = all(checks.values()); verified_at = datetime.now(timezone.utc).isoformat()
    metrics = {"world_asset_types": len(world.get("world_assets") or ()), **{
        key: value for key, value in partition.items() if key != "checks"},
        "participant_count": collaboration["participant_count"],
        "collaboration_operation_count": collaboration["operation_count"],
        "source_control_asset_count": source_control["asset_count"],
        "source_control_status_seconds": source_control["status_seconds"],
    }
    report_path = output / "production_large_world_qualification.json"
    receipt_path = output / "production.large_worlds.json"
    report = {"schema": SCHEMA, "gate_id": "production.large_worlds",
              "benchmark_id": "unreal-5.8-large-world-collaboration-scale-v1",
              "unreal_reference": str(unreal_reference), "status": "passed" if passed else "failed",
              "verified_at": verified_at, "checks": checks,
              "failed_checks": [key for key, value in checks.items() if not value],
              "metrics": metrics, "world": world, "partition": partition,
              "collaboration": collaboration, "source_control": source_control}
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    receipt = {"schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": "production.large_worlds",
               "status": report["status"], "unreal_reference": str(unreal_reference),
               "benchmark_id": report["benchmark_id"], "verified_at": verified_at,
               "metrics": metrics, "artifacts": [str(report_path), str(world["report"]),
                   collaboration["checkpoint"], source_control["repository"]]}
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt_path": str(receipt_path), "receipt": receipt}


__all__ = ["SCHEMA", "qualify_production_large_world_parity"]
