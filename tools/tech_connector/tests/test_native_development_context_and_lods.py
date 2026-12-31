import copy
from pathlib import Path

import pytest

from tech_connector.game_engine.assets import editor_python_api as module
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog


@pytest.fixture
def api(tmp_path):
    return TCEditorAPI(tmp_path)


def test_native_context_reads_parent_and_component_implementations_without_writes(api):
    manager = api.create_gameplay_class("OddlyNamed", class_kind="component")
    parent = api.create_gameplay_class("Base", class_kind="character", components=[{
        "id": "skills", "name": "Skills", "type": "gameplay_component", "parent_id": "root", "enabled": True,
        "properties": {"manager_asset_id": manager.asset_id}}])
    hero = api.create_gameplay_class("Hero", class_kind="character", parent_class_id=parent.asset_id)
    paths = [api.database.asset(row.asset_id).source_path for row in (manager, parent, hero)]
    before = {path: path.read_bytes() for path in paths}
    result = api.inspect_gameplay_development_context(hero.asset_id)
    assert result["read_only"] and result["ok"]
    assert {row["asset_id"] for row in result["assets"]} == {hero.asset_id, parent.asset_id, manager.asset_id}
    assert {path: path.read_bytes() for path in paths} == before
    assert not native_editor_operation_catalog()["native.inspect_gameplay_development_context"].mutates_project


def mesh(api):
    skeleton = api.create_skeleton("Rig", bones=[{"name": "root", "parent": ""}])
    return api.create_skeletal_mesh_asset("Character", skeleton_id=skeleton.asset_id, bones=["root"]).asset_id


def test_native_gate_cases_execute_actual_runtime_and_preserve_defaults(api):
    gate = api.create_gameplay_class("Gate", class_kind="component", variables=[
        {"name": "Flag", "type": "bool", "default": False}])
    api.apply_gameplay_graph_spec(gate.asset_id, {"nodes": [{"id": "gate", "opcode": "branch.greater",
        "parameters": {"name": "Flag", "threshold": 0.5}}], "connections": []})
    path = api.database.asset(gate.asset_id).source_path
    before = path.read_bytes()
    result = api.evaluate_gameplay_boolean_gate(gate.asset_id, [
        {"properties": {"Flag": False}, "expected": False},
        {"properties": {"Flag": True}, "expected": True}], output_path="gate")
    assert result["ok"] and result["source_unchanged"]
    assert [row["actual"] for row in result["cases"]] == [False, True]
    assert all(row["execution"]["operation_count"] == 1 for row in result["cases"])
    assert path.read_bytes() == before
    wrong = api.evaluate_gameplay_boolean_gate(gate.asset_id, [
        {"properties": {"Flag": True}, "expected": False}], output_path="gate")
    assert not wrong["ok"] and wrong["source_unchanged"]


def test_lod_profiles_alone_do_not_count_as_generated_geometry(api):
    result = api.inspect_character_distance_lods(mesh(api))
    assert result["ok"] and result["lod_count"] == 4
    assert result["status"] == "profile_only"
    assert not result["geometry_verified"]


def test_lod_configuration_uses_existing_generator_and_detects_changed_outputs(api, tmp_path, monkeypatch):
    asset_id = mesh(api)
    source = tmp_path / "source.fbx"
    source.write_bytes(b"unit test source fixture")
    requests = []
    def generated(request, **kwargs):
        # A test double for the separately qualified Blender worker, not a
        # real-mesh or skinning qualification result.
        requests.append(request)
        output = Path(request.output_dir)
        output.mkdir(parents=True, exist_ok=True)
        rows = []
        for level in request.levels:
            path = output / (level.name + ".fbx")
            path.write_bytes(("unit test output " + level.name).encode())
            rows.append({"name": level.name, "output_path": str(path), "output_triangles": int(1000 * level.triangle_ratio),
                         "skinning_preserved": True})
        return {"levels": rows}
    monkeypatch.setattr(module, "generate_character_mesh_lods", generated)
    result = api.configure_character_distance_lods(asset_id, source, triangle_ratios=[1, .6, .3, .1], screen_sizes=[1, .5, .2, .05])
    assert result["geometry_verified"]
    assert [level.triangle_ratio for level in requests[0].levels] == [1, .6, .3, .1]
    assert [row["screen_size"] for row in result["lods"]] == [1, .5, .2, .05]
    path = api.project_root / result["lods"][1]["path"]
    path.write_bytes(b"changed after generation")
    assert not api.inspect_character_distance_lods(asset_id)["geometry_verified"]


def test_failed_lod_generation_restores_the_original_asset(api, tmp_path, monkeypatch):
    asset_id = mesh(api)
    original = copy.deepcopy(api.properties(asset_id))
    def fail(*args, **kwargs):
        raise RuntimeError("worker failed")
    monkeypatch.setattr(module, "generate_character_mesh_lods", fail)
    with pytest.raises(RuntimeError, match="worker failed"):
        api.configure_character_distance_lods(asset_id, tmp_path / "missing.fbx")
    assert api.properties(asset_id) == original


@pytest.mark.parametrize("values", [[1, .5, .5, .1], [1, float("nan"), .2, .1]])
def test_invalid_lod_inputs_never_change_the_asset(api, tmp_path, values):
    asset_id = mesh(api)
    before = api.properties(asset_id)
    with pytest.raises(ValueError):
        api.configure_character_distance_lods(asset_id, tmp_path / "source.fbx", triangle_ratios=values)
    assert api.properties(asset_id) == before
