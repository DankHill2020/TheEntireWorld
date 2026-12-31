"""Capture a complete scene archive or the lighter Play in Editor document."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from tech_connector.game_engine.scene.federated_scene_service import (
    EditableRigGraph,
    FederatedSceneDocument,
    dcc_session_state_from_snapshot,
    source_file_fingerprint,
    source_snapshot_blob_name,
    stable_scene_source_id,
)
from tech_connector.ui.dcc_viewer.mesh_painter.scene_display import dcc_provider_base_key


def build_federated_scene_document(owner: Any) -> FederatedSceneDocument:
    """Capture stable DCC links and locally authored state for a `.tcscene`."""
    for blob_name in list((getattr(owner, "_federated_scene_blobs", {}) or {}).keys()):
        if str(blob_name).replace("\\", "/").startswith("scene_sources/"):
            owner._federated_scene_blobs.pop(blob_name, None)
    sources: list[dict[str, Any]] = []
    for session_key, snapshot in (getattr(owner, "_dcc_scene_snapshots", {}) or {}).items():
        if not isinstance(snapshot, dict):
            continue
        if str(snapshot.get("conversion_state") or "") == "tc_native":
            from tech_connector.game_engine.scene.tc_scene_conversion_service import EMBEDDED_SCENE_SNAPSHOT_BLOB

            owner._federated_scene_blobs[EMBEDDED_SCENE_SNAPSHOT_BLOB] = json.dumps(
                snapshot, separators=(",", ":"), sort_keys=True, default=list
            ).encode("utf-8")
            sources.append({
                "source_id": "tech_connector-native-converted",
                "provider": "tech_connector",
                "session_key": "tc_native_converted",
                "source_path": "",
                "reload_policy": "embedded",
                "snapshot_blob": EMBEDDED_SCENE_SNAPSHOT_BLOB,
            })
            continue
        source_path = str(snapshot.get("scene") or snapshot.get("file") or snapshot.get("project") or "")
        provider = dcc_provider_base_key(session_key)
        source_id = stable_scene_source_id(provider, source_path, str(session_key or ""))
        snapshot_blob = source_snapshot_blob_name(source_id)
        try:
            owner._federated_scene_blobs[snapshot_blob] = json.dumps(
                snapshot,
                separators=(",", ":"),
                sort_keys=True,
                default=list,
            ).encode("utf-8")
        except Exception:
            snapshot_blob = ""
        try:
            from tech_connector.game_engine.integration.dcc_scene_restoration_service import discover_dcc_executable

            executable_hint = discover_dcc_executable(provider)
        except Exception:
            executable_hint = ""
        from tech_connector.game_engine.rendering.material_contract import (
            embed_portable_lookdev_textures,
            lookdev_state_from_snapshot,
        )

        lookdev_state, lookdev_blobs = embed_portable_lookdev_textures(
            lookdev_state_from_snapshot(
                snapshot,
                source_provider=provider,
                source_path=source_path,
            ),
            source_id=source_id,
        )
        owner._federated_scene_blobs.update(lookdev_blobs)
        sources.append({
            "source_id": source_id,
            "provider": provider,
            "session_key": str(session_key or "").lower(),
            "source_path": source_path,
            "source_fingerprint": source_file_fingerprint(source_path) if source_path else {"exists": False},
            "process_id": snapshot.get("process_id"),
            "dcc_version": snapshot.get("version") or snapshot.get("application_version") or "",
            "executable_hint": executable_hint,
            "scene_modified": bool(snapshot.get("scene_modified", False)),
            "scene_revision": snapshot.get("scene_revision"),
            "session_state": dcc_session_state_from_snapshot(snapshot, provider=provider),
            "lookdev_state": lookdev_state,
            "reload_policy": "reconnect_or_open",
            "snapshot_blob": snapshot_blob,
            "relaunchable": bool(source_path),
        })
    native_model = getattr(owner, "_native_scene_model", None)
    native_manifest = dict(getattr(native_model, "native_fbx_manifest", {}) or {})
    native_path = str(getattr(native_model, "source_path", "") or "")
    if native_manifest:
        native_source_id = stable_scene_source_id("native_fbx", native_path, "native_fbx")
        from tech_connector.game_engine.rendering.material_contract import (
            embed_portable_lookdev_textures,
            lookdev_state_from_snapshot,
        )

        native_lookdev, native_lookdev_blobs = embed_portable_lookdev_textures(
            lookdev_state_from_snapshot(
                {"provider_id": "native_fbx", "scene": native_path, "objects": native_manifest.get("meshes") or []},
                source_provider="native_fbx",
                source_path=native_path,
            ),
            source_id=native_source_id,
        )
        owner._federated_scene_blobs.update(native_lookdev_blobs)
        sources.append({
            "source_id": native_source_id,
            "provider": "native_fbx",
            "session_key": "native_fbx",
            "source_path": native_path,
            "source_fingerprint": source_file_fingerprint(native_path) if native_path else {"exists": False},
            "lookdev_state": native_lookdev,
            "reload_policy": "embedded_or_source",
        })
    camera = getattr(owner, "viewport_camera", None)
    viewport = {
        "coordinate_system": str(getattr(owner, "viewer_coordinate_system", "maya") or "maya"),
        "active_view_provider": str(getattr(owner, "active_dcc_view_provider", "") or ""),
        "display_source": str(getattr(owner, "viewport_display_source", "local") or "local"),
        "camera": {
            "eye": [float(value) for value in (getattr(camera, "eye", (0.0, 0.0, -4.0)) or (0.0, 0.0, -4.0))],
            "target": [float(value) for value in (getattr(camera, "target", (0.0, 0.0, 0.0)) or (0.0, 0.0, 0.0))],
            "up": [float(value) for value in (getattr(camera, "up", (0.0, 1.0, 0.0)) or (0.0, 1.0, 0.0))],
            "fov_degrees": float(getattr(camera, "fov_degrees", 45.0) or 45.0),
            "aspect_ratio": float(getattr(camera, "aspect_ratio", 0.0) or 0.0),
            "near_clip": float(getattr(camera, "near_clip", 0.1) or 0.1),
            "far_clip": float(getattr(camera, "far_clip", 100000.0) or 100000.0),
        },
    }
    timeline = {
        "frame": int(getattr(owner, "_current_dcc_frame", 1) or 1),
        "start": int(getattr(owner, "_dcc_timeline_frame_start", 1) or 1),
        "end": int(getattr(owner, "_dcc_timeline_frame_end", 120) or 120),
    }
    name = Path(owner._federated_scene_path).stem if owner._federated_scene_path else "Untitled Federated Scene"
    metadata: dict[str, Any] = {
        "shot_camera_profiles": copy.deepcopy(getattr(owner, "shot_camera_profiles", []) or []),
        "active_shot_take_index": int(getattr(owner, "active_shot_take_index", -1)),
        "shot_guides": {
            "enabled": bool(getattr(owner, "shot_guides_enabled", False)),
            "mode": str(getattr(owner, "shot_guide_mode", "Off") or "Off"),
            "points_normalized": copy.deepcopy(getattr(owner, "_shot_guide_points_normalized", {}) or {}),
            "solution": copy.deepcopy(getattr(owner, "last_shot_guide_solution", {}) or {}),
        },
        "runtime_world": copy.deepcopy(getattr(owner, "_runtime_world_state", {}) or {}),
        "engine_world_settings": copy.deepcopy(getattr(owner, "_engine_world_settings", {}) or {}),
        "mesh_default_pose": getattr(owner.mesh, "default_pose_to_dict", lambda: {})(),
    }
    if native_manifest:
        metadata["native_fbx_manifest"] = native_manifest
    usd_composition = getattr(owner, "_usd_composition", None)
    if usd_composition is not None:
        metadata["usd_composition"] = usd_composition.to_dict()
        usd_result = getattr(owner, "_usd_composition_result", None)
        if usd_result is not None:
            metadata["usd_composition"]["last_result"] = copy.deepcopy(
                dict(getattr(usd_result, "manifest", {}) or {})
            )
    if isinstance(getattr(owner, "_tc_native_scene_snapshot", None), dict):
        from tech_connector.game_engine.scene.tc_scene_conversion_service import EMBEDDED_SCENE_SNAPSHOT_BLOB

        metadata["tc_native_scene_snapshot_blob"] = EMBEDDED_SCENE_SNAPSHOT_BLOB
        metadata["conversion_report"] = copy.deepcopy(getattr(owner, "_tc_scene_conversion_report", {}) or {})
    runtime = getattr(owner, "simulation_runtime", None)
    if runtime is not None:
        metadata["runtime_simulation"] = runtime.deployment_manifest()
    experience = getattr(owner, "engine_runtime_experience_plan", None)
    if isinstance(experience, dict):
        metadata["runtime_experience"] = {
            key: copy.deepcopy(value)
            for key, value in experience.items()
            if key != "compiled_ir"
        }
    deformation_maps = getattr(owner, "deformation_weight_maps", {}) or {}
    if deformation_maps:
        metadata["deformation_weight_maps"] = {
            str(key): value.to_dict()
            for key, value in deformation_maps.items()
        }
    procedural_graphs = getattr(owner, "_procedural_graphs", {}) or {}
    procedural_task_graphs = getattr(owner, "_procedural_task_graphs", {}) or {}
    if procedural_graphs or procedural_task_graphs:
        from tech_connector.game_engine.authoring.procedural_workspace_service import ProceduralWorkspaceState

        metadata["procedural_workspace"] = ProceduralWorkspaceState(
            graphs=procedural_graphs,
            task_graphs=procedural_task_graphs,
            active_graph_id=str(getattr(owner, "_active_procedural_graph_id", "") or ""),
            active_task_graph_id=str(getattr(owner, "_active_procedural_task_graph_id", "") or ""),
            scene_metadata=copy.deepcopy(getattr(owner, "_procedural_scene_metadata", {"metadata": {}}) or {"metadata": {}}),
        ).to_dict()
    character_world = getattr(owner, "character_world", None)
    if character_world is not None:
        metadata["character_world"] = character_world.to_dict()
    game_experience = getattr(owner, "game_experience_profile", None)
    if game_experience is not None:
        metadata["game_experience"] = game_experience.to_dict()
    intelligence_runtime = getattr(owner, "world_intelligence_runtime", None)
    if intelligence_runtime is not None:
        metadata["world_intelligence_runtime"] = {
            "reservations": intelligence_runtime.reservations.to_dict(),
            "authority_revision": int(intelligence_runtime.authority_revision),
        }
    document = FederatedSceneDocument(
        name=name,
        sources=sources,
        rig_graph=getattr(owner, "editable_rig_graph", EditableRigGraph()),
        cross_dcc_constraints=copy.deepcopy(getattr(owner, "_cross_dcc_transform_constraints", []) or []),
        viewport=viewport,
        timeline=timeline,
        restoration={
            "policy": "inherit",
            "cached_sources": True,
            "launch_missing_sources": True,
            "saved_policy_hint": str(getattr(owner, "_dcc_scene_restore_policy", "ask") or "ask"),
        },
        metadata=metadata,
    )
    workflow_receipts = getattr(owner, "_dcc_workflow_receipts", {}) or {}
    if workflow_receipts:
        from tech_connector.game_engine.integration.dcc_production_workflow_service import attach_workflow_receipt_to_scene

        for record in workflow_receipts.values():
            if not isinstance(record, dict) or not isinstance(record.get("receipt"), dict):
                continue
            attach_workflow_receipt_to_scene(
                document,
                record["receipt"],
                source_path=str(record.get("source_path") or ""),
                session_key=str(record.get("session_key") or ""),
                executable_hint=str(record.get("executable_hint") or ""),
            )
    return document


def build_play_in_editor_document(owner: Any) -> FederatedSceneDocument:
    """Capture only runtime-relevant state for low-latency unsaved PIE.

    The full scene archive capture fingerprints every connected DCC source,
    embeds restoration snapshots, and packages look-dev state. None of that
    is needed to compile the isolated player copy, and doing it on the Qt
    thread made the Play button appear frozen on production scenes.
    """

    camera = getattr(owner, "viewport_camera", None)
    viewport = {
        "coordinate_system": str(getattr(owner, "viewer_coordinate_system", "maya") or "maya"),
        "active_view_provider": str(getattr(owner, "active_dcc_view_provider", "") or ""),
        "display_source": str(getattr(owner, "viewport_display_source", "local") or "local"),
        "camera": {
            "eye": [float(value) for value in (getattr(camera, "eye", (0.0, 0.0, -4.0)) or (0.0, 0.0, -4.0))],
            "target": [float(value) for value in (getattr(camera, "target", (0.0, 0.0, 0.0)) or (0.0, 0.0, 0.0))],
            "up": [float(value) for value in (getattr(camera, "up", (0.0, 1.0, 0.0)) or (0.0, 1.0, 0.0))],
            "fov_degrees": float(getattr(camera, "fov_degrees", 45.0) or 45.0),
        },
    }
    metadata: dict[str, Any] = {
        "runtime_world": copy.deepcopy(getattr(owner, "_runtime_world_state", {}) or {}),
        "engine_world_settings": copy.deepcopy(getattr(owner, "_engine_world_settings", {}) or {}),
    }
    experience = getattr(owner, "engine_runtime_experience_plan", None)
    if isinstance(experience, dict):
        metadata["runtime_experience"] = {
            key: copy.deepcopy(value) for key, value in experience.items() if key != "compiled_ir"
        }
    name = Path(owner._federated_scene_path).stem if owner._federated_scene_path else "Untitled Federated Scene"
    return FederatedSceneDocument(
        name=name,
        sources=[],
        rig_graph=getattr(owner, "editable_rig_graph", EditableRigGraph()),
        cross_dcc_constraints=[],
        viewport=viewport,
        timeline={
            "frame": int(getattr(owner, "_current_dcc_frame", 1) or 1),
            "start": int(getattr(owner, "_dcc_timeline_frame_start", 1) or 1),
            "end": int(getattr(owner, "_dcc_timeline_frame_end", 120) or 120),
        },
        restoration={"policy": "pie_runtime_only", "cached_sources": False, "launch_missing_sources": False},
        metadata=metadata,
    )
