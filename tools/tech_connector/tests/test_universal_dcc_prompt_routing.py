from __future__ import annotations

import inspect

from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
from tech_connector.game_engine.integration.dcc_operation_service import dcc_prompt_to_operation
from unreal_tools import blueprint


def test_multi_part_unreal_blueprint_request_uses_batched_graph_path():
    decision = classify_prompt_route(
        "In Unreal, create a complete enemy AI Blueprint with variables, functions, and wired nodes"
    )

    assert decision.route == "unreal_capability"
    assert decision.target_identifier == "blueprint.apply_graph_spec"
    assert decision.callable_name == "unreal_tools.blueprint.apply_graph_spec"
    assert "verified_pin_signatures" in decision.required_context
    assert decision.requires_confirmation is True


def test_broad_host_asset_requests_use_universal_api_resolution():
    cases = {
        "blender": "In Blender, model and rig a quadruped character with controls",
        "maya": "In Maya, sculpt blendshapes and rig a FACS face",
        "houdini": "In Houdini, build a KineFX quadruped rig and bake the animation",
        "3dsmax": "In 3ds Max, create and rig a vehicle",
        "photoshop": "In Photoshop, create a layered texture atlas",
        "gimp": "In GIMP, composite these layers and bake the texture",
    }
    for host, prompt in cases.items():
        decision = classify_prompt_route(prompt)
        assert decision.route == "dcc_execute", prompt
        assert decision.host == host, prompt
        assert decision.intent_category == "dcc_universal_api_execution", prompt
        assert decision.target_identifier == "api.auto_resolve", prompt
        assert decision.keyword_args["request"] == prompt


def test_unreal_graph_batch_is_named_undoable_and_cancelable():
    source = inspect.getsource(blueprint.apply_graph_spec)

    assert "ScopedEditorTransaction" in source
    assert "transaction.cancel()" in source
    assert "single_host_call" in source


def test_blender_procedural_wall_prefers_reviewed_internal_operation():
    prompt = "Build a procedural wall that can be edited in height, style, and shape"

    assert dcc_prompt_to_operation("blender", prompt) == "modeling.create_procedural_wall"


def test_compound_requests_keep_all_outcomes_for_composition():
    for prompt in (
        "In Blender, create a red cube and rig it with controls",
        "In Blender, build a procedural wall and add damage physics",
        "In Unreal, build a procedural wall editable in height, style, and shape",
    ):
        decision = classify_prompt_route(prompt)
        assert decision.target_identifier == "api.auto_resolve", prompt
        assert decision.keyword_args["request"] == prompt


def test_primitive_creation_does_not_consume_material_and_geometry_requirements():
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request

    prompt = "In Blender, create a red bevelled cube"
    assert dcc_prompt_to_operation("blender", prompt) is None
    decision = classify_prompt_route(prompt)
    assert decision.target_identifier == "api.auto_resolve"
    resolution = resolve_universal_api_request("blender", prompt)
    stage = resolution["stages"][0]
    assert stage["candidate"] == "modeling.create_primitive"
    assert set(stage["uncovered_outcomes"]) == {"material_color", "bevel_or_rounding"}
    assert stage["requires_workflow_composition"] is True


def test_native_script_and_additional_property_edits_keep_their_boundaries():
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_stages

    script = "Run in Maya:\n```python\nprint('then'); print('and set')\n```"
    assert dcc_request_stages(script) == [script]
    assert len(dcc_request_stages("create a cube and set its color to red")) == 2
    assert len(dcc_request_stages("create a cube and rename it Hero")) == 2
    assert len(dcc_request_stages("create a cube and move it to the origin")) == 2


def test_registered_multi_action_labels_do_not_hide_additional_user_actions():
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_stages

    label = "Maya Retarget Controls and Export Engine FBX"
    assert len(dcc_request_stages(label, host="maya")) == 1
    compound = label + " and create a locator"
    assert len(dcc_request_stages(compound, host="maya")) == 2
    assert dcc_prompt_to_operation("maya", compound) is None


def test_preserved_option_names_and_real_followup_actions_stay_distinct():
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_stages

    lead = "Keep the frame range and export settings"
    for host in ("maya", "blender", "unreal", "tech_connector"):
        assert dcc_request_stages(lead + ", then verify camera cuts", host=host) == [
            lead, "verify camera cuts"
        ]
        assert dcc_request_stages("Keep the frame range and export settings to a preset", host=host) == [
            "Keep the frame range", "export settings to a preset"
        ]
        assert dcc_request_stages("Keep scene history. Import settings from a preset", host=host) == [
            "Keep scene history", "Import settings from a preset"
        ]
