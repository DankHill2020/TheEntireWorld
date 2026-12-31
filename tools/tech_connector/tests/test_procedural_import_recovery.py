"""Check the saved procedural model, including identities, sockets and adapter payloads."""
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.authoring.procedural_generation_service import ProceduralGraph
from tech_connector.game_engine.integration.procedural_native_serializer_service import (
    deserialize_native_procedural_graph, serialize_native_procedural_graph,
)
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.project_edit import publication
from tech_connector.tests.test_asset_batch_recovery import dispatch
from tech_connector.tests.test_sequence_import_recovery import review
from tech_connector.tests.test_source_import_recovery import replace_identical


METHOD = "import_procedural_native_document"
TARGETS = ("blender", "unreal", "houdini", "unity", "godot")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    return open_editor_api(tmp_path / "Project")


def example(target="blender", embedded=False):
    original = ProceduralGraph(name="Rock scatter", graph_id="scatter")
    first = original.add_node("first", "grid_points", parameters={"rows": 4})
    first.x, first.y = 12.5, -137.0
    original.add_node("second", "scatter_bounds", label="Boulders").enabled = False
    original.add_node("combine", "merge", inputs=["second", "first"])
    data = json.loads(json.dumps(serialize_native_procedural_graph(original, target).to_dict()))
    data["links"].reverse()
    if not embedded:
        del data["tc_source_graph"]
    return data


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("embedded", [True, False])
@pytest.mark.parametrize("lost", [True, False])
def test_saved_nodes_positions_input_order_and_identity(project, target, embedded, lost, monkeypatch):
    data = example(target, embedded)
    approved = review(project, METHOD, {"document": data, "name": "Autumn"})
    assert approved["ready"], approved
    execute = engine._handle_execute_dcc
    calls = []

    def after_save(action, context, **options):
        calls.append(action["id"])
        value = execute(action, context, **options)
        if lost:
            raise ConnectionError("lost reply")
        return value

    monkeypatch.setattr(engine, "_handle_execute_dcc", after_save)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost), result.get("error")
    record, = project.database.list_assets()
    assert record.revision == 1 and record.asset_type == "tc.procedural_graph"
    graph = project.procedural.graph(record.asset_id)
    assert graph.graph_id == "scatter" and graph.name == "Autumn"
    assert graph.output_node == "combine" and graph.nodes["combine"].inputs == ["second", "first"]
    assert graph.nodes["first"].parameters == {"rows": 4}
    assert graph.nodes["first"].x == 12.5 and graph.nodes["first"].y == -137.0
    assert graph.nodes["second"].label == "Boulders" and not graph.nodes["second"].enabled
    assert recover() == recover() == "postconditions_observed"
    replace_identical(record.source_path)
    assert recover() != "postconditions_observed" and calls == ["create"]


@pytest.mark.parametrize("issue", [
    "unknown", "dangling", "duplicate", "wrong_type", "wrong_output", "bad_socket", "non_contiguous",
    "ambiguous", "cycle", "missing_dependency", "missing_output", "schema", "conflicting_source", "duplicate_source",
])
def test_incomplete_or_contradictory_adapter_never_registers_a_partial_graph(project, issue):
    data = example(embedded=issue.endswith("_source"))
    node = data["nodes"][0]
    link = data["links"][0]
    if issue == "unknown":
        data["nodes"].append({"id": "no_translator", "native_type": "Other"})
    elif issue == "dangling":
        link["source_node"] = "missing"
    elif issue == "duplicate":
        data["nodes"].append(node)
    elif issue == "wrong_type":
        node["native_type"] = "Other"
    elif issue == "wrong_output":
        link["source_socket"] = "color"
    elif issue == "bad_socket":
        link["target_socket"] = "input_0"
    elif issue == "non_contiguous":
        link["target_socket"] = "input_2"
    elif issue == "ambiguous":
        for row in data["links"]:
            row.pop("target_socket")
    elif issue == "cycle":
        link["source_node"] = "combine"
    elif issue == "missing_dependency":
        node["parameters"]["mesh_asset_id"] = "tc.asset.unresolved"
    elif issue == "missing_output":
        data["output_node"] = "absent"
    elif issue == "schema":
        data["target"] = "godot"
    elif issue == "conflicting_source":
        node["parameters"]["rows"] = 7
    else:
        data["tc_source_graph"]["nodes"].append(data["tc_source_graph"]["nodes"][0])
    assert not review(project, METHOD, {"document": data})["ready"]
    with pytest.raises(ValueError):
        project.import_procedural_native_document(data)
    assert not project.database.list_assets() and not list(project.project_root.rglob("*.procedural.tcasset"))


def test_repeated_sources_keep_distinct_socket_positions():
    data = example()
    data["links"][1]["source_node"] = data["links"][0]["source_node"]
    graph = deserialize_native_procedural_graph(data)
    assert graph.nodes["combine"].inputs == ["first", "first"]


@pytest.mark.parametrize("before", [True, False])
def test_project_references_are_pinned_and_registered(project, before):
    dependency = project.create_asset("tc.material", "Foliage").asset_id
    peer = project.database.asset(dependency)
    data = example("unreal")
    data["nodes"][0]["parameters"]["material_asset_id"] = dependency
    approved = review(project, METHOD, {"document": data})
    assert approved["ready"]
    if before:
        replace_identical(peer.source_path)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not before), result.get("error")
    if before:
        assert project.database.list_assets() == [peer]
    else:
        record, = [r for r in project.database.list_assets() if r.asset_id != dependency]
        assert project.database.dependencies(record.asset_id) == (dependency,)
        assert recover() == "postconditions_observed"
        replace_identical(Path(str(peer.source_path) + ".tcmeta"))
    assert recover() != "postconditions_observed"


def test_peer_save_after_interruption_is_never_moved(project, monkeypatch):
    publish = publication._publish_if_vacant
    files = []

    def stop(stage, destination):
        publish(stage, destination)
        if destination.is_relative_to(project.project_root / "Assets"):
            files.append(destination)
            if len(files) == 2:
                raise KeyboardInterrupt("Lost before registration")

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(publication, "_publish_if_vacant", stop)
        project.import_procedural_native_document(example())
    files[1].write_bytes(b"artist")
    for _ in range(2):
        reopened = open_editor_api(project.project_root)
        assert reopened.assets.creation_recovery[0]["status"] == "inspection_required"
        assert files[0].exists() and files[1].read_bytes() == b"artist"
        assert not reopened.database.asset_ids()


@pytest.mark.parametrize("target", TARGETS)
def test_unembedded_adapter_keeps_seed_metadata_and_selected_output(project, target):
    graph = ProceduralGraph(name="Cliffs", seed=43, metadata={"species": ["pine"]})
    graph.add_node("a", "grid_points")
    graph.add_node("b", "scatter_bounds")
    graph.output_node = "a"
    doc = serialize_native_procedural_graph(graph, target).to_dict()
    del doc["tc_source_graph"]
    approved = review(project, METHOD, {"document": doc})
    assert approved["ready"]
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    only, = project.database.list_assets()
    saved = project.procedural.graph(only.asset_id)
    assert saved.output_node == "a" and saved.seed == 43 and saved.metadata == graph.metadata
    del doc["output_node"]
    with pytest.raises(ValueError):
        deserialize_native_procedural_graph(doc)


@pytest.mark.parametrize("key,value", [("metadata", {"species": "oak"}), ("seed", 8), ("output_node", "first")])
def test_conflicting_adapter_settings_block_dispatch(project, key, value):
    doc = example(embedded=True)
    doc[key] = value
    assert not review(project, METHOD, {"document": doc})["ready"]
    assert not project.database.list_assets()


def test_direct_editor_does_not_publish_using_stale_inputs(project):
    material = project.create_asset("tc.material", "Base")
    doc = example()
    doc["nodes"][0]["parameters"]["material_asset_id"] = material.asset_id
    source = project.database.asset(material.asset_id).source_path
    assert source.is_relative_to(project.project_root) and source.is_file()
    source.write_bytes(b"independent edit")
    with pytest.raises(ValueError):
        project.import_procedural_native_document(doc)
    assert source.read_bytes() == b"independent edit"
    assert len(project.database.list_assets()) == 1
