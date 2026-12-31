"""Real TC rig graph and offscreen HIK skin import regressions."""
import copy
import json

import pytest

from tech_connector.game_engine.integration import tc_hik_ui_host as host
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph


def _rig():
    graph = EditableRigGraph()
    for joint in ("shoulder", "elbow"):
        graph.add_joint(joint, joint_id=joint)
    for mesh in ("coat", "shirt"):
        graph.add_node(mesh, "dag.mesh", node_id=mesh, attributes={
            "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 1, 2]]})
        skin = graph.add_skin(mesh, ["shoulder", "elbow"], skin_id=mesh + "_bind")
        graph.set_vertex_weights(skin, 1, {"shoulder": .25, "elbow": .75})
    return graph


@pytest.fixture
def batch(tmp_path):
    graph = _rig()
    events = []
    context = host.bind_tc_hik_host(graph, undo_callback=events.append,
                                    refresh_callback=lambda: events.append("refresh"))
    try:
        host.skinning_utils.export_skin_weights(["coat", "shirt"], tmp_path)
        graph.skins.clear()
        yield graph, events, tmp_path
    finally:
        context.release()


def _change_second(directory, **changes):
    path = directory / "shirt_weights.tcskin.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["skin"].update(changes)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_native_ui_import_button_updates_only_selected_mesh(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QCoreApplication, QEvent
    from maya_tools.Rigging.mocap import hik_ui

    app = widgets.QApplication.instance() or widgets.QApplication([])
    graph = _rig()
    original = copy.deepcopy(graph.skins)
    events = []
    selection = ["coat", "shirt"]
    window = hik_ui.launch_hik_ui(graph=graph, selection_provider=lambda: selection,
                                  undo_callback=events.append,
                                  refresh_callback=lambda: events.append("refresh"))
    try:
        monkeypatch.setattr(widgets.QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
        buttons = {b.text(): b for b in window.findChildren(widgets.QPushButton)}
        assert not window.allow_skin_topology_mismatch_checkbox.isEnabled()
        buttons["Export Skin Weights"].click()
        assert len(list(tmp_path.glob("*_weights.tcskin.json"))) == 2
        graph.skins.clear()
        selection[:] = ["coat"]
        events.clear()
        buttons["Import Skin Weights"].click()
        app.processEvents()
        assert graph.skins == {"coat_bind": original["coat_bind"]}
        assert events == ["Import skin weights", "refresh"]
        assert "Skin Import Complete" in window.operation_status_label.text()
        selection[:] = ["shirt"]
        _change_second(tmp_path, joint_ids=["missing"])
        buttons["Import Skin Weights"].click()
        assert "missing" in window.operation_status_label.text().lower()
        assert graph.skins == {"coat_bind": original["coat_bind"]}
        assert events == ["Import skin weights", "refresh"]
    finally:
        window.close()
        QCoreApplication.sendPostedEvents(window, QEvent.DeferredDelete)
        app.processEvents()


def test_legacy_v1_sparse_roundtrip_and_one_checkpoint(batch):
    graph, events, directory = batch
    original = _rig()
    for skin in original.skins.values():
        # Legacy files have neither a vertex count nor a topology signature.
        path = directory / (skin["mesh_id"] + "_weights.tcskin.json")
        path.write_text(json.dumps({"schema": "tech-connector-skin-weights/v1", "skin": skin}),
                        encoding="utf-8")
    assert host.skinning_utils.import_skin_weights(["coat", "shirt"], directory) == [
        "coat_bind", "shirt_bind"]
    assert graph.skins == original.skins
    assert events == ["Import skin weights", "refresh"]


def test_weight_restore_keeps_local_deformers_and_bind_metadata(batch):
    graph, events, directory = batch
    graph.skins.update(_rig().skins)
    skin = graph.skins["coat_bind"]
    skin["metadata"] = {"artist_note": "approved"}
    skin["secondary_motion"] = ["collar"]
    expected = copy.deepcopy(graph.skins)
    graph.set_vertex_weights("coat_bind", 1, {"elbow": 1})
    assert host.skinning_utils.import_skin_weights(["coat"], directory) == ["coat_bind"]
    assert graph.skins == expected
    assert events == ["Import skin weights", "refresh"]


def test_empty_selection_match_does_not_create_undo_entry(batch):
    graph, events, directory = batch
    assert host.skinning_utils.import_skin_weights(["hat"], directory) == []
    assert not graph.skins and not events


@pytest.mark.parametrize("changes", [
    {"joint_ids": ["foreign"]}, {"joint_ids": ["elbow", "elbow"]}, {"joint_ids": []},
    {"vertex_count": 5}, {"weight_overrides": {"3": {"shoulder": 1}}},
    {"weight_overrides": {"-1": {"elbow": 1}}}, {"weight_overrides": {"01": {"elbow": 1}}},
    {"weight_overrides": {"1": {"root": 1}}}, {"weight_overrides": {"1": {"elbow": .1}}},
    {"weight_overrides": {"1": {"elbow": float("nan")}}},
    {"weight_overrides": {"1": {"elbow": True}}},
    {"weight_overrides": {"1": {"elbow": -.2, "shoulder": 1.2}}},
    {"weight_overrides": {"1": {}}}, {"weight_overrides": {}},
    {"weights_blob": "absent.f32"}, {"id": "coat_bind"}, {"id": "foreign_skin"},
    {"mesh_id": "coat"}, {"mesh_id": "missing"},
])
def test_invalid_second_item_aborts_before_graph_change(batch, changes):
    graph, events, directory = batch
    graph.add_skin("other_mesh", ["elbow"], skin_id="foreign_skin")
    snapshot = copy.deepcopy(graph.skins)
    _change_second(directory, **changes)
    with pytest.raises((ValueError, KeyError)):
        host.skinning_utils.import_skin_weights(["coat", "shirt"], directory)
    assert graph.skins == snapshot
    assert events == []


@pytest.mark.parametrize("problem", ["locked", "joint", "removed", "reindexed", "corrupt",
                                     "limit", "source", "binding", "duplicate_keys"])
def test_reject_target_mismatch_without_touching_previous_skin(batch, problem):
    graph, events, directory = batch
    graph.skins.update(_rig().skins)
    graph.set_vertex_weights("coat_bind", 1, {"elbow": 1})
    graph.set_vertex_weights("shirt_bind", 1, {"elbow": 1})
    if problem == "locked":
        graph.joints["shoulder"]["locked"] = True
    elif problem == "joint":
        graph.nodes["shirt"]["node_type"] = "joint"
    elif problem == "removed":
        del graph.nodes["shirt"]
    elif problem == "reindexed":
        graph.nodes["shirt"]["attributes"]["faces"] = [[1, 0, 2]]
    elif problem == "limit":
        graph.skins["shirt_bind"]["max_influences_per_vertex"] = 1
    elif problem == "source":
        graph.nodes["shirt"]["edit_policy"] = "source_driven"
    elif problem == "binding":
        graph.skins["shirt_bind"]["joint_ids"] = ["elbow"]
    elif problem == "duplicate_keys":
        p = directory / "shirt_weights.tcskin.json"
        data = p.read_text(encoding="utf-8").replace('"elbow": 0.75', '"elbow": 0.5, "elbow": 0.75')
        p.write_text(data, encoding="utf-8")
    else:
        (directory / "shirt_weights.tcskin.json").write_text("{", encoding="utf-8")
    snapshot = copy.deepcopy(graph.skins)
    with pytest.raises((ValueError, KeyError)):
        host.skinning_utils.import_skin_weights(["coat", "shirt"], directory)
    assert graph.skins == snapshot and not events
