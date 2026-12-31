from reasoning_runtime.engine.request_context import RequestContext

from tech_connector.game_engine.integration.dcc_execution_service import (
    DccExecutionRequest,
    UnrealExecutionAdapter,
    build_dcc_execution_request,
)
from tech_connector.game_engine.integration.engine_prompt_parity_service import (
    engine_prompt_parity_report,
    summarize_native_parity,
)
from tech_connector.services.prompt.prompt_route_rules import _known_unreal_operation_from_text
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService
from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS
from tech_connector.services.unreal.unreal_prompt_surface_service import audit_unreal_prompt_surface


def test_every_registered_unreal_operation_is_prompt_grounded_by_label_and_key():
    report = audit_unreal_prompt_surface()

    assert report["operation_count"] == len(UNREAL_OPERATIONS)
    assert report["prompt_grounding_complete"] is True
    assert report["grounding_gaps"] == []
    assert report["route_target_grounded"] == len(UNREAL_OPERATIONS)
    assert report["paraphrase_grounded"] == len(UNREAL_OPERATIONS)
    assert report["description_grounded"] == len(UNREAL_OPERATIONS)
    assert report["safety_routed"] == len(UNREAL_OPERATIONS)
    assert report["structured_args_grounded"] == len(UNREAL_OPERATIONS)
    assert report["natural_language_qualified"] == report["natural_language_case_count"]
    assert report["natural_language_failures"] == []
    assert report["native_explicitly_paired"] >= 1
    assert report["native_parity_unclassified"] == 0
    parity = engine_prompt_parity_report()
    candidates = [row for row in report["operations"] if row["native_parity_status"] == "requires_native_workflow"]
    assert report["native_workflow_count"] == len(candidates) == parity["native_workflow_count"]
    assert report["native_parity_gaps"] == parity["native_parity_gaps"] >= len(candidates)
    assert all(not row["native_parity_capability"] for row in candidates)
    assert (
        report["native_explicitly_paired"]
        + report["native_shared_platform"]
        + report["native_semantics_inherent"]
        + report["native_parity_gaps"]
    ) == len(UNREAL_OPERATIONS)
    assert report["source_callable_count"] >= report["source_directly_registered"]
    assert "unreal_tools.sequence_importer.preflight_sequence_import_from_json" not in report["source_unregistered_functions"]
    assert "unreal_tools.sequence_importer.create_cinematic_sequence_from_json" not in report["source_unregistered_functions"]


def test_parity_totals_keep_unverified_and_unknown_capabilities_separate():
    report = summarize_native_parity({
        "implemented": 1,
        "implemented_via_native_editor_api": 2,
        "requires_native_workflow": 4,
        "native_gap": 8,
        "future_status": 16,
    })
    assert report["native_explicitly_paired"] == 3
    assert report["native_workflow_count"] == 4
    assert report["native_parity_gaps"] == 12
    assert report["native_parity_unclassified"] == 16


def test_exact_catalog_label_wins_before_fuzzy_prototype_and_debug_matches():
    cases = {
        "Unreal Add Blueprint Node": "blueprint.add_node",
        "Unreal End PIE": "runtime.pie_end",
        "Unreal Validate References": "validate.references",
        "Unreal Assess Blueprint Features": "blueprint.assess_features",
        "Unreal Create IK Rig": "retarget.create_ik_rig",
    }

    for label, expected in cases.items():
        result = _known_unreal_operation_from_text(f"In Unreal, {label}")
        assert result["operation_key"] == expected
        assert result["grounding"] == "exact_catalog_reference"


def test_reordered_natural_unreal_commands_choose_specific_registered_operations():
    cases = {
        "In Unreal, add a node to this Blueprint": "blueprint.add_node",
        "In Unreal, connect these Blueprint pins": "blueprint.connect_node_pins",
        "In Unreal, add a variable to this Blueprint": "blueprint.create_variable",
        "In Unreal, delete this selected asset": "asset.delete",
        "In Unreal, rename this asset": "asset.rename",
        "In Unreal, add an animation notify here": "animation.add_anim_notify",
        "In Unreal, connect these Control Rig nodes": "control_rig.connect_rig_nodes",
        "In Unreal, stop play in editor": "runtime.pie_end",
        "In Unreal, save this level": "level.save",
    }

    for prompt, expected in cases.items():
        result = _known_unreal_operation_from_text(prompt)
        assert result["operation_key"] == expected, prompt


def test_character_lod_and_ragdoll_requests_choose_exact_internal_operations():
    cases = {
        "In Unreal, set up character LODs and optimize this skeletal mesh for distance": "skeletal.configure_distance_lods",
        "In Unreal, inspect the LODs on this skeletal mesh": "skeletal.inspect_lods",
        "In Unreal, set up a full physics asset with ragdoll for this skeleton": "physics.create_physics_asset",
    }

    for prompt, expected in cases.items():
        result = _known_unreal_operation_from_text(prompt)
        assert result["operation_key"] == expected, prompt


def test_extended_unreal_user_tools_route_without_operation_keys():
    cases = {
        "In Unreal, export selected animation assets": "animation.export_selected",
        "In Unreal, resolve animation target": "animation.resolve_target",
        "In Unreal, import gameplay animations from JSON": "animation.import_gameplay_json",
        "In Unreal, add imported animation curve variables to this Blueprint": "blueprint.add_import_variables",
        "In Unreal, build a modular FK Control Rig": "control_rig.build_modular_fk",
        "In Unreal, inspect Skeletal Mesh sockets": "skeletal.inspect_sockets",
        "In Unreal, create verified IK Rig": "retarget.create_verified_ik_rig",
        "In Unreal, create IK Retargeter from template": "retarget.create_from_template",
        "In Unreal, validate Level Sequence playback": "sequencer.validate_playback",
        "In Unreal, create Level Sequence": "sequencer.create_level_sequence",
        "In Unreal, preflight sequence JSON import": "sequencer.preflight_import_json",
        "In Unreal, create a cinematic sequence from JSON": "sequencer.create_cinematic_from_json",
        "In Unreal, retry failed cinematic sequence import": "sequencer.retry_failed_import",
        "In Unreal, list maps for Sequencer": "sequencer.list_maps",
        "In Unreal, resolve level actor": "level.resolve_actor",
        "In Unreal, create a disposable validation map": "level.create_validation_map",
        "In Unreal, render Level Sequence": "sequencer.render",
        "In Unreal, preflight sequence publishing workspace": "sequencer.preflight_workspace",
        "In Unreal, publish sequence workspace": "sequencer.publish_workspace",
        "In Unreal, build Tech Connector Unreal Bridge": "project.build_unreal_bridge",
    }
    for prompt, expected in cases.items():
        result = _known_unreal_operation_from_text(prompt)
        assert result["operation_key"] == expected, prompt


def test_natural_unreal_operation_arguments_extract_only_explicit_values():
    rename = classify_prompt_route("In Unreal, rename this asset to BP_TimeHero")
    duplicate = classify_prompt_route(
        "In Unreal, duplicate asset /Game/Hero/BP_Source to /Game/Hero/BP_Copy"
    )
    key = classify_prompt_route("In Unreal, inject key Space")

    assert rename.target_identifier == "asset.rename"
    assert rename.keyword_args == {"new_name": "BP_TimeHero"}
    assert duplicate.target_identifier == "asset.duplicate"
    assert duplicate.keyword_args == {
        "asset_path": "/Game/Hero/BP_Source",
        "destination_path": "/Game/Hero/BP_Copy",
    }
    assert key.target_identifier == "runtime.inject_key"
    assert key.keyword_args["key_name"] == "Space"


def test_any_operation_accepts_inline_json_arguments_and_preserves_confirmation():
    prompt = (
        'In Unreal, run blueprint.connect_node_pins with '
        '{"blueprint_path":"/Game/BP_Hero","graph_name":"EventGraph",'
        '"source_node":"A","source_pin":"then","target_node":"B","target_pin":"execute"}'
    )

    decision = classify_prompt_route(prompt)

    assert decision.target_identifier == "blueprint.connect_node_pins"
    assert decision.keyword_args["blueprint_path"] == "/Game/BP_Hero"
    assert decision.keyword_args["target_pin"] == "execute"
    assert decision.operation_mode == "execute"
    assert decision.mutation_scope == "dcc_scene_mutation"
    assert decision.requires_confirmation is True


def test_generic_registered_read_only_operation_executes_in_query_adapter():
    calls = []

    class Router:
        def execute_unreal_operation(self, operation, params):
            calls.append((operation, params))
            return "PIE Status", True, '{"playing":false}'

    class Window:
        command_router = Router()

    request = DccExecutionRequest(
        execution_environment="unreal",
        operation_mode="query",
        target_type="dcc_callable",
        target_identifier="runtime.pie_status",
        callable_name=UNREAL_OPERATIONS["runtime.pie_status"].function,
        mutation_scope="read_only",
        original_prompt="In Unreal, inspect PIE status",
    )
    result = UnrealExecutionAdapter(host="unreal").query(
        request,
        RequestContext(text=request.original_prompt, extras={"window": Window()}),
    )

    assert result.status == "completed"
    assert calls == [("runtime.pie_status", {})]


def test_contextual_unreal_slots_use_attached_active_asset_and_graph():
    request = build_dcc_execution_request(
        {
            "execution_environment": "unreal",
            "operation_mode": "execute",
            "target_type": "dcc_callable",
            "target_identifier": "blueprint.connect_node_pins",
            "callable_name": UNREAL_OPERATIONS["blueprint.connect_node_pins"].function,
            "mutation_scope": "dcc_scene_mutation",
            "missing_info": [
                "blueprint_path", "graph_name", "source_node", "source_pin", "target_node", "target_pin"
            ],
        },
        RequestContext(
            text="In Unreal, connect these pins in this Blueprint's Event Graph",
            extras={
                "app_context": {
                    "selected_assets": ["/Game/Characters/BP_Hero"],
                    "active_graph_name": "EventGraph",
                }
            },
        ),
    )

    assert request.keyword_args["blueprint_path"] == "/Game/Characters/BP_Hero"
    assert request.keyword_args["graph_name"] == "EventGraph"
    assert "blueprint_path" not in request.missing_slots
    assert "graph_name" not in request.missing_slots
    assert set(request.missing_slots) == {"source_node", "source_pin", "target_node", "target_pin"}


def test_contextual_sequence_json_prompt_uses_single_attached_file():
    decision = classify_prompt_route("In Unreal, preflight this sequence JSON before importing it")
    request = build_dcc_execution_request(
        {
            "execution_environment": decision.execution_environment,
            "operation_mode": decision.operation_mode,
            "target_type": decision.target_type,
            "target_identifier": decision.target_identifier,
            "callable_name": decision.callable_name,
            "mutation_scope": decision.mutation_scope,
            "missing_info": list(decision.missing_info),
            "keyword_args": dict(decision.keyword_args),
        },
        RequestContext(
            text="In Unreal, preflight this sequence JSON before importing it",
            extras={"attached_files": [r"C:\shots\sequence_manifest.json"]},
        ),
    )

    assert request.target_identifier == "sequencer.preflight_import_json"
    assert request.keyword_args["anim_dict_path"] == r"C:\shots\sequence_manifest.json"
    assert "anim_dict_path" not in request.missing_slots


def test_contextual_unreal_graph_selection_resolves_ordered_nodes_and_pins():
    request = build_dcc_execution_request(
        {
            "execution_environment": "unreal",
            "operation_mode": "execute",
            "target_type": "dcc_callable",
            "target_identifier": "blueprint.connect_node_pins",
            "callable_name": UNREAL_OPERATIONS["blueprint.connect_node_pins"].function,
            "mutation_scope": "dcc_scene_mutation",
            "missing_info": [
                "blueprint_path", "graph_name", "source_node", "source_pin", "target_node", "target_pin"
            ],
        },
        RequestContext(
            text="In Unreal, connect these selected pins in this Blueprint",
            extras={
                "app_context": {
                    "selected_assets": ["/Game/Characters/BP_Hero"],
                    "active_graph_name": "EventGraph",
                    "selected_graph_nodes": [{"node_id": "Node_A"}, {"node_id": "Node_B"}],
                    "selected_graph_pins": [{"pin_id": "Then"}, {"pin_id": "Execute"}],
                }
            },
        ),
    )

    assert request.keyword_args == {
        "blueprint_path": "/Game/Characters/BP_Hero",
        "graph_name": "EventGraph",
        "source_node": "Node_A",
        "target_node": "Node_B",
        "source_pin": "Then",
        "target_pin": "Execute",
    }
    assert request.missing_slots == []


def test_contextual_unreal_bulk_asset_prompt_uses_all_captured_selected_assets():
    decision = classify_prompt_route("In Unreal, delete these selected assets")
    request = build_dcc_execution_request(
        decision.to_dict(),
        RequestContext(
            text="In Unreal, delete these selected assets",
            extras={
                "app_context": {
                    "selected_assets": [
                        {"asset_path": "/Game/Props/SM_Chair.SM_Chair"},
                        {"asset_path": "/Game/Props/SM_Table.SM_Table"},
                    ]
                }
            },
        ),
    )

    assert decision.target_identifier == "asset.delete"
    assert request.keyword_args["asset_paths"] == [
        "/Game/Props/SM_Chair", "/Game/Props/SM_Table"
    ]
    assert request.missing_slots == []


def test_contextual_unreal_asset_never_fills_multiple_distinct_path_roles_with_one_selection():
    request = build_dcc_execution_request(
        {
            "execution_environment": "unreal",
            "operation_mode": "execute",
            "target_identifier": "retarget.create_ik_retargeter",
            "callable_name": UNREAL_OPERATIONS["retarget.create_ik_retargeter"].function,
            "missing_info": ["source_ik_rig_path", "target_ik_rig_path"],
            "mutation_scope": "dcc_scene_mutation",
        },
        RequestContext(
            text="In Unreal, create a retargeter using this rig",
            extras={"app_context": {"selected_assets": ["/Game/Rigs/IK_Hero"]}},
        ),
    )

    assert request.keyword_args == {}
    assert set(request.missing_slots) == {
        "source_ik_rig_path", "target_ik_rig_path"
    }


def test_multiple_explicit_unreal_operations_form_ordered_safe_pipeline():
    decision = classify_prompt_route(
        "In Unreal, add Blueprint Node then validate references and finally inspect PIE status"
    )

    assert decision.route == "pipeline_graph"
    assert [row["operation"] for row in decision.operations] == [
        "blueprint.add_node",
        "validate.references",
        "runtime.pie_status",
    ]
    assert decision.operations[1]["depends_on"] == ["unreal_1"]
    assert decision.operations[2]["depends_on"] == ["unreal_2"]
    assert decision.requires_confirmation is True
    assert decision.mutation_scope == "dcc_scene_mutation"


def test_compound_unreal_workflow_keeps_arguments_scoped_to_each_operation():
    decision = classify_prompt_route(
        'In Unreal run {"operations": ['
        '{"operation":"blueprint.add_node","kwargs":'
        '{"blueprint_path":"/Game/BP_Hero","graph_name":"EventGraph","node_class":"K2Node_CallFunction"}},'
        '{"operation":"blueprint.compile","kwargs":{"asset_path":"/Game/BP_Hero"}}]}'
    )

    assert decision.route == "pipeline_graph"
    assert [row["operation"] for row in decision.operations] == [
        "blueprint.add_node", "blueprint.compile"
    ]
    assert decision.operations[0]["keyword_args"]["node_class"] == "K2Node_CallFunction"
    assert decision.operations[0]["missing_slots"] == []
    assert decision.operations[1]["keyword_args"] == {"asset_path": "/Game/BP_Hero"}
    assert decision.operations[1]["missing_slots"] == []
    assert decision.operations[1]["depends_on"] == ["unreal_1"]


def test_compound_unreal_workflow_confirms_once_then_executes_in_order():
    calls = []

    class Router:
        def execute_unreal_operation(self, operation, params):
            calls.append((operation, params))
            if operation == "verification.inspect_effect":
                from unreal_tools.change_inspection import _observation, inspect_effect

                return operation, True, _observation(inspect_effect, params, {
                    "object_path": "/Game/BP_Hero.BP_Hero", "generated_class": "/Game/BP_Hero.BP_Hero_C",
                })
            return operation, True, {"ok": True, "operation": operation}

    class Window:
        command_router = Router()

    prompt = (
        'In Unreal run {"operations": ['
        '{"operation":"blueprint.add_node","kwargs":'
        '{"blueprint_path":"/Game/BP_Hero","graph_name":"EventGraph","node_class":"K2Node_CallFunction"}},'
        '{"operation":"blueprint.compile","kwargs":{"asset_path":"/Game/BP_Hero"}}]}'
    )
    decision = classify_prompt_route(prompt)
    context = RequestContext(text=prompt, extras={"window": Window()})
    pending = PromptDispatchService().dispatch(decision.to_dict(), context, lambda _event: None)

    assert decision.execution_route == "dcc.operation_sequence"
    assert pending.action == "clarify"
    assert calls == []

    approved = decision.to_dict()
    approved["approved"] = True
    completed = PromptDispatchService().dispatch(approved, context, lambda _event: None)

    assert completed.action == "answer"
    # A current generated class confirms compilation. The graph edit itself remains unverified.
    assert completed.metadata["execution_report"]["status"] == "completed"
    assert completed.metadata["acceptance"]["verified"] is False
    assert completed.metadata["result_type"] == "dcc_sequence_executed_unverified"
    assert "Inspect the result" in completed.text
    assert [operation for operation, _params in calls] == [
        "blueprint.add_node", "blueprint.compile", "verification.inspect_effect"
    ]
    assert calls[-1][1] == {"kind": "compile", "target": "/Game/BP_Hero", "require_saved": None}


def test_live_unreal_context_resolves_this_blueprint_before_capability_check(monkeypatch):
    adapter = UnrealExecutionAdapter(host="unreal")

    class Bridge:
        def execute_python(self, _source, **_kwargs):
            return {
                "ok": True,
                "data": {
                    "selected_assets": ["/Game/Characters/BP_Hero.BP_Hero"],
                    "edited_assets": [],
                    "selected_actors": [],
                },
            }

    class Window:
        pass

    monkeypatch.setattr(adapter, "_unreal_bridge", lambda: Bridge())
    request = DccExecutionRequest(
        execution_environment="unreal",
        operation_mode="execute",
        target_type="dcc_callable",
        target_identifier="blueprint.add_node",
        callable_name=UNREAL_OPERATIONS["blueprint.add_node"].function,
        missing_slots=["blueprint_path", "node_class"],
        mutation_scope="dcc_scene_mutation",
        original_prompt="Add a node to this Blueprint",
    )

    check = adapter.check_capabilities(
        request,
        RequestContext(text=request.original_prompt, extras={"window": Window()}),
    )

    assert request.keyword_args["blueprint_path"] == "/Game/Characters/BP_Hero"
    assert request.missing_slots == ["node_class"]
    assert check.ok is False
    assert check.failures[0].capability == "arguments_resolved"


def test_registered_unreal_preview_locks_targets_and_never_executes():
    request = DccExecutionRequest(
        execution_environment="unreal",
        operation_mode="preview",
        target_type="dcc_callable",
        target_identifier="blueprint.add_node",
        callable_name=UNREAL_OPERATIONS["blueprint.add_node"].function,
        keyword_args={
            "blueprint_path": "/Game/Characters/BP_Hero",
            "graph_name": "EventGraph",
            "node_class": "/Script/BlueprintGraph.K2Node_CallFunction",
        },
        mutation_scope="read_only",
        original_prompt="Preview adding this node to BP_Hero",
    )

    result = UnrealExecutionAdapter(host="unreal").preview(
        request,
        RequestContext(text=request.original_prompt, extras={}),
    )

    preview = result.structured_data["preview"]
    assert result.status == "preview"
    assert preview["operation"] == "blueprint.add_node"
    assert preview["executed"] is False
    assert preview["mutates_project"] is True
    assert preview["requires_confirmation"] is True
    assert result.affected_targets == ["/Game/Characters/BP_Hero"]
    assert result.confirmation_request["required"] is True
    assert "Nothing has been executed." in result.user_message
