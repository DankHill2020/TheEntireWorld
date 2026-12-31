"""Exercise the Garden mapping workflow from artist choices to native records."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.authoring.rigging_workspace_service import (
    FOOT_LOCK_SLOTS,
    foot_lock_joint_ids,
    suggest_foot_lock_slots,
)
from tech_connector.game_engine.runtime.tc_player_build_service import (
    _rig_animation_records,
    compile_tcscene_for_runtime,
)
from tech_connector.game_engine.scene.federated_scene_service import (
    EditableRigGraph,
    load_federated_scene,
    save_federated_scene,
)


def _rig(*, custom=False, second=False):
    graph = EditableRigGraph()
    for root in (("a", "b") if second else ("a",)):
        pelvis = graph.add_joint("Hip", joint_id=root)
        for side, bones in (("L", ("leftUpLeg", "leftLeg", "leftFoot")),
                            ("R", ("thigh_r", "calf_r", "ankle_r"))):
            parent = pelvis
            for index, bone in enumerate(bones):
                name = "Piece" if custom else f"{root}:skin:{bone}"
                parent = graph.add_joint(name, parent_id=parent, joint_id=f"{root}{side}{index}")
    return graph


def _mapping():
    return dict(zip(FOOT_LOCK_SLOTS, ("aL0", "aL1", "aL2", "aR0", "aR1", "aR2")))


def test_unique_suggestions_require_connected_chains_and_keep_saved_choices():
    graph = _rig()
    graph.add_joint("Other:leftFoot", parent_id="a", joint_id="unrelated")
    assert suggest_foot_lock_slots(graph.to_dict()) == _mapping()

    graph = _rig(second=True)
    assert not any(suggest_foot_lock_slots(graph.to_dict()).values())
    graph.metadata["rig_mapping_identity"] = {"definition": {"slots": {"LeftFoot": "aL2"}}}
    assert suggest_foot_lock_slots(graph.to_dict()) == _mapping()
    graph.metadata["foot_lock_slots"] = {"LeftFoot": "bL2"}
    assert suggest_foot_lock_slots(graph.to_dict())["RightFoot"] == "bR2"
    graph.metadata["foot_lock_slots"]["LeftFoot"] = "removed"
    assert suggest_foot_lock_slots(graph.to_dict())["LeftFoot"] == "removed"


@pytest.mark.parametrize("replacements, cause", [
    ({"RightFoot": ""}, "Choose a joint"),
    ({"RightFoot": "unknown"}, "no longer in this skeleton"),
    ({"RightFoot": "aL2"}, "different joints"),
    ({"LeftLeg": "bL1"}, "direct child"),
    ({"LeftUpLeg": "bL0", "LeftLeg": "bL1", "LeftFoot": "bL2"}, "share one parent"),
])
def test_bad_saved_mapping_cannot_silently_revert_to_name_matching(replacements, cause):
    graph = _rig(second=True)
    graph.metadata["foot_lock_slots"] = {**_mapping(), **replacements}
    with pytest.raises(ValueError, match=cause):
        _rig_animation_records(graph.to_dict(), [])


def test_custom_joint_ids_round_trip_to_the_native_manifest(tmp_path):
    from tech_connector.examples.game_engine.converted_unreal_vertical_slice import create_sample

    document, blobs = load_federated_scene(create_sample(tmp_path / "initial.tcscene"))
    rig = document.rig_graph = _rig(custom=True)
    assert not any(suggest_foot_lock_slots(rig.to_dict()).values())
    assert all(not line.startswith("FOOTMAP") for line in _rig_animation_records(rig.to_dict(), []))
    slots = suggest_foot_lock_slots(rig.to_dict(), {"LeftFoot": "aL2", "RightFoot": "aR2"})
    assert slots == _mapping()
    assert foot_lock_joint_ids(rig.to_dict(), slots) == tuple(slots.values())
    rig.metadata.update(runtime_skeleton_id="actor", foot_lock_slots=slots)
    path = save_federated_scene(tmp_path / "mapped.tcscene", document, blobs=blobs)
    reopened, _ = load_federated_scene(path)
    assert reopened.rig_graph.metadata["foot_lock_slots"] == slots
    manifest = compile_tcscene_for_runtime(path).runtime_manifest.read_text(encoding="utf8")
    assert [line.split("\t") for line in manifest.splitlines() if line.startswith("FOOTMAP")] == [
        ["FOOTMAP", "actor", "aL0", "aL1", "aL2", "aR0", "aR1", "aR2"]
    ]


def test_artist_can_fill_two_ankles_and_undo_without_mutating_skin(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from tech_connector.ui.dcc_viewer.mesh_painter.viewport_history import ViewportHistory
    from tech_connector.ui.game_engine.asset_editors.rigs import FootLockMappingDialog

    app = QApplication.instance() or QApplication([])
    rig = _rig(custom=True)
    rig.metadata["author"] = "original"
    rig.skins["boot"] = {"id": "boot", "influences": ["aL2"]}
    original = deepcopy(rig.to_dict())
    viewport = ViewportHistory()
    viewport.active_animation_take_id = ""
    viewport.editable_rig_graph = rig
    viewport._scene_lifecycle = SimpleNamespace(mark_dirty=lambda: None)
    viewport.refresh_scene_outliner = viewport.update_viewport_status = lambda: None
    dialog = FootLockMappingDialog(rig)
    assert not dialog.apply_button.isEnabled()
    dialog.reject()
    assert not dialog.apply_to(viewport)
    assert rig.to_dict() == original
    for slot, key in (("LeftFoot", "aL2"), ("RightFoot", "aR2")):
        choice = dialog._choices[slot]
        choice.setCurrentIndex(choice.findData(key))
    dialog.fill_missing()
    assert dialog.assignments() == _mapping()
    assert dialog.apply_button.isEnabled()
    dialog.accept()
    assert dialog.apply_to(viewport)
    assert viewport.editable_rig_graph.metadata["foot_lock_slots"] == _mapping()
    assert len(viewport._viewer_undo_stack) == 1
    reopened = FootLockMappingDialog(rig)
    reopened.accept()
    assert not reopened.apply_to(viewport)
    assert len(viewport._viewer_undo_stack) == 1
    viewport.undo_viewer_action()
    assert viewport.editable_rig_graph.to_dict() == original
    viewport.redo_viewer_action()
    assert viewport.editable_rig_graph.metadata["foot_lock_slots"] == _mapping()
    with pytest.raises(ValueError, match="skeleton or mapping changed"):
        dialog.apply_to(viewport)
    reset = FootLockMappingDialog(viewport.editable_rig_graph)
    reset._remove_saved()
    assert reset.apply_to(viewport)
    assert viewport.editable_rig_graph.to_dict() == original
    app.processEvents()
