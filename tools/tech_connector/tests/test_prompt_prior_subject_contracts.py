"""Retrieval only. No model, live host, reference plan or proposed arguments."""
import copy

import pytest

from tech_connector.services import universal_dcc_api_service as registry
from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec
from tech_connector.services.prompt import prompt_execution_context_service as context


def _contracts(host, earlier, current):
    initial = registry.resolve_universal_api_request(host, current, limit_per_stage=3, progressive=True)
    candidates = [{"kind": "dcc_api_resolution", "source": "offline_dcc_api_resolver", "value": initial}]
    before = copy.deepcopy(candidates)
    history = {"prior_turns_unverified": [{"role": "user", "content": earlier}]}
    result = context._with_prior_contracts(candidates, host, history, request=current)
    assert candidates == before
    assert result[0]["value"]["request"] == current
    for actual, original in zip(result[0]["value"]["stages"], initial["stages"], strict=True):
        assert {k: v for k, v in actual.items() if k != "workflow_operations"} == {
            k: v for k, v in original.items() if k != "workflow_operations"}
    assert result == context._with_prior_contracts(result, host, history, request=current)
    packet = {"semantic_hypothesis": {"host": host, "mutation_requested": True},
              "raw_prompt": current, "context_candidates": context._compact_dcc_candidates(result, current),
              "required_creations": []}
    schema = context._dcc_planning_response_schema(packet)
    codec = build_compact_plan_codec(packet, schema, prefer_registered=True,
        field_context=[{"kind": "development_context", "value": history}])
    assert codec is not None
    return {row["operation"] for row in codec.packet["tools"]}


@pytest.mark.parametrize("host,brief,products", [
    ("unreal", "We discussed a control rig and a physics asset. A red material goes on the prop.",
     {"control_rig.create_from_asset", "physics.create_physics_asset", "material.create"}),
    ("blender", "A procedural wall with two modules and a brushed material.",
     {"modeling.create_procedural_wall", "material.create"}),
    ("maya", "I need a material, a locator and a control.",
     {"material.create", "scene.create_locator", "scene.create_control"}),
    ("houdini", "We need a spare node and another material.", {"node.create", "material.create"}),
    ("unity", "I need a prefab and a brushed material.", {"prefab.create", "material.create"}),
])
def test_followup_retains_requested_products_through_the_wire(host, brief, products):
    offered = _contracts(host, brief, "Can you make those for me and check the result?")
    assert products <= offered


def test_distinct_subjects_outlive_small_neighbour_pages():
    brief = ("I'm preparing a tools demo. My list has a groom, a prefab, an enum, an audio mixer, "
             "cloth, a sound cue, a data table, a skeleton, a control rig, a shader graph, "
             "a fabric material, a blend space, a gameplay ability, an animation mask, "
             "a component archetype, a character definition, a physics constraint and a locomotion controller.")
    products = ("groom prefab enum audio_mixer cloth sound_cue data_table skeleton control_rig "
                "shader_graph fabric_material blend_space gameplay_ability animation_mask "
                "component_archetype character_definition physics_constraint locomotion_controller")
    offered = _contracts("tech_connector", brief,
        "Can you set all of those up in the empty workspace? Keep them editable and send me an inventory at the end.")
    assert {"editor.create_" + product for product in products.split()} <= offered


def test_shortened_subject_requires_a_unique_product(monkeypatch):
    rows = [{"key": "plugin.create_ceramic_basin", "mutates_project": True},
            {"key": "plugin.create_wall_fountain", "mutates_project": True}]
    monkeypatch.setattr(registry, "typed_operation_descriptors", lambda host: rows)
    brief = "I want a basin called Drift and a wall fountain."
    def selected():
        return set(context._prior_subject_contracts("extension", brief, "Build both of them."))
    assert selected() == {"plugin.create_ceramic_basin", "plugin.create_wall_fountain"}
    rows.append({"key": "plugin.create_glass_basin", "mutates_project": True})
    assert selected() == {"plugin.create_wall_fountain"}


def test_prior_descriptions_cannot_bind_names_permissions_or_scripts(monkeypatch):
    rows = [{"key": "tools.create_handle", "mutates_project": True},
            {"key": "tools.create_spindle", "mutates_project": True},
            {"key": "script.create_axle", "mutates_project": True},
            {"key": "native_api.create_axle", "mutates_project": True},
            {"key": "tools.create_axle", "mutates_project": False},
            {"key": "tools.delete_handle", "mutates_project": True}]
    monkeypatch.setattr(registry, "typed_operation_descriptors", lambda host: rows)
    brief = ("I want a handle called Spindle and an axle. Don't create a spindle. "
             "Delete the handle after export.")
    assert context._prior_subject_contracts("extension", brief, "Create both of those.") == {
        "tools.create_handle": rows[0]}
    assert not context._prior_subject_contracts("extension", brief, "Don't create them. Inspect the results.")
    assert not context._prior_subject_contracts("extension", brief, "Create a new, unrelated item.")


def test_other_hosts_and_assistant_turns_cannot_supply_contracts():
    initial = [{"kind": "dcc_api_resolution", "value": {"host": "other", "stages": [{}]}}]
    history = {"prior_turns_unverified": [{"role": "user", "content": "A bright material."}]}
    assert context._with_prior_contracts(initial, "maya", history, request="Make it.") == initial
    history["prior_turns_unverified"][0]["role"] = "assistant"
    assert context._with_prior_contracts(initial, "other", history, request="Make it.") == initial
