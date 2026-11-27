from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from tech_connector.game_engine.authoring.world_collaboration_service import (
    WorldCollaborationConflict, WorldCollaborationService,
)


def test_world_collaboration_merges_disjoint_edits_and_rejects_conflicts(tmp_path):
    service = WorldCollaborationService(tmp_path)
    owner = service.create_session("Open World", "Alice")
    guest = service.join_session(owner["session_id"], "Bob")

    first = service.submit_transaction(
        owner["session_id"], owner["participant_id"],
        [{"target_id": "Actor:Hero", "property_path": "transform.location.x", "value": 125.0}],
        base_revision=0, summary="Move hero",
    )
    second = service.submit_transaction(
        owner["session_id"], guest["participant_id"],
        [{"target_id": "Actor:Hero", "property_path": "transform.rotation.yaw", "value": 90.0}],
        base_revision=0, summary="Turn hero",
    )
    assert (first["revision"], second["revision"]) == (1, 2)
    snapshot = service.snapshot(owner["session_id"])
    assert snapshot["objects"]["Actor:Hero"] == {
        "transform.location.x": 125.0, "transform.rotation.yaw": 90.0,
    }

    with pytest.raises(WorldCollaborationConflict) as failure:
        service.submit_transaction(
            owner["session_id"], guest["participant_id"],
            [{"target_id": "Actor:Hero", "property_path": "transform.location.x", "value": 400.0}],
            base_revision=0,
        )
    assert failure.value.conflicts[0]["code"] == "property_changed_since_base"
    assert service.snapshot(owner["session_id"])["revision"] == 2


def test_world_collaboration_locks_undo_and_checkpoint_are_safe(tmp_path):
    service = WorldCollaborationService(tmp_path)
    owner = service.create_session("City", "Owner")
    guest = service.join_session(owner["session_id"], "Artist")
    service.acquire_lock(owner["session_id"], owner["participant_id"], "DataLayer:Gameplay")
    with pytest.raises(WorldCollaborationConflict) as failure:
        service.submit_transaction(
            owner["session_id"], guest["participant_id"],
            [{"target_id": "DataLayer:Gameplay", "property_path": "loaded", "value": True}],
            base_revision=0,
        )
    assert failure.value.conflicts[0]["code"] == "target_locked"

    applied = service.submit_transaction(
        owner["session_id"], owner["participant_id"],
        [{"target_id": "DataLayer:Gameplay", "property_path": "loaded", "value": True}],
        base_revision=0, require_locks=True,
    )
    with pytest.raises(PermissionError):
        service.undo_transaction(
            owner["session_id"], guest["participant_id"], applied["transaction_id"],
        )
    undone = service.undo_transaction(
        owner["session_id"], owner["participant_id"], applied["transaction_id"],
    )
    assert undone["status"] == "undone"
    assert service.snapshot(owner["session_id"])["objects"]["DataLayer:Gameplay"] == {}
    checkpoint = service.write_checkpoint(
        owner["session_id"], owner["participant_id"], "After Undo",
    )
    assert checkpoint["state_hash"] == undone["state_hash"]
    assert checkpoint["checkpoint_path"].endswith("After_Undo.json")
    with pytest.raises(FileExistsError):
        service.write_checkpoint(owner["session_id"], owner["participant_id"], "After Undo")


def test_world_collaboration_serializes_concurrent_editors(tmp_path):
    primary = WorldCollaborationService(tmp_path)
    owner = primary.create_session("Concurrent", "A")
    guest = primary.join_session(owner["session_id"], "B")

    def edit(participant_id, path, value):
        return WorldCollaborationService(tmp_path).submit_transaction(
            owner["session_id"], participant_id,
            [{"target_id": "Cell:04", "property_path": path, "value": value}],
            base_revision=0,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(
            lambda args: edit(*args),
            [(owner["participant_id"], "density", 0.5),
             (guest["participant_id"], "priority", 10)],
        ))
    assert {row["revision"] for row in results} == {1, 2}
    assert primary.snapshot(owner["session_id"])["objects"]["Cell:04"] == {
        "density": 0.5, "priority": 10,
    }


def test_world_collaboration_is_available_to_editor_prompts(tmp_path):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog, native_editor_operation_from_text,
    )

    api = TCEditorAPI(tmp_path)
    session = api.create_world_collaboration_session("Team World", "Lead")
    snapshot = api.world_collaboration_snapshot(session["session_id"])
    assert snapshot["name"] == "Team World"
    catalog = native_editor_operation_catalog()
    assert "native.submit_world_collaboration_transaction" in catalog
    assert native_editor_operation_from_text(
        "submit a shared world collaboration transaction"
    ) == "native.submit_world_collaboration_transaction"
