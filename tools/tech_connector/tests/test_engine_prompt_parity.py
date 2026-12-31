import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.gameplay_class_service import GameplayClassService
from tech_connector.game_engine.integration.engine_prompt_parity_service import (
    NATIVE_EDITOR_PARITY_MAP,
    NATIVE_WORKFLOW_ALTERNATIVES,
    engine_prompt_parity_report,
    unreal_native_parity_classification,
    validate_engine_prompt_parity,
)
from tech_connector.game_engine.integration.gameplay_feature_assessment_service import assess_native_gameplay_features
from tech_connector.game_engine.integration.native_asset_prompt_service import edit_native_gameplay_class
from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
from reasoning_runtime.engine.request_context import RequestContext


def test_native_feature_assessment_traces_parent_and_referenced_manager(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameplayClassService(tmp_path, database)
    manager = service.create(
        "TemporalSlotManager",
        class_kind="component",
        variables=[
            {"name": "Slot1Ability", "type": "asset", "default": "BP_AbilityPersonalRewind"},
            {"name": "Slot2Ability", "type": "asset", "default": "BP_AbilityBulletTime"},
            {"name": "Slot3Ability", "type": "asset", "default": "BP_AbilityTargetRewind"},
            {"name": "Slot4Ability", "type": "asset", "default": "BP_AbilityTemporalLock"},
            {"name": "Slot5Ability", "type": "asset", "default": "BP_AbilityWorldRewind"},
        ],
    )
    parent = service.create("NativeCharacterBase", class_kind="character")
    service.update(
        parent.asset_id,
        {
            "components": [
                {
                    "id": "ability_manager",
                    "name": "Temporal Abilities",
                    "type": "gameplay_component",
                    "parent_id": "root",
                    "enabled": True,
                    "properties": {"manager_asset_id": manager.asset_id},
                }
            ]
        },
    )
    character = service.create("LesterPhoenixNative", class_kind="character", parent_class_id=parent.asset_id)

    result = assess_native_gameplay_features(
        str(tmp_path),
        database,
        character.asset_id,
        feature_query="assess what time based abilities this character has",
    )

    assert result["read_only"] is True
    assert result["ability_count"] == 5
    assert {row["name"] for row in result["abilities"]} == {
        "BP_AbilityPersonalRewind",
        "BP_AbilityBulletTime",
        "BP_AbilityTargetRewind",
        "BP_AbilityTemporalLock",
        "BP_AbilityWorldRewind",
    }
    assert [row["relationship"] for row in result["inspected_assets"]] == [
        "target",
        "parent",
        "referenced_asset",
    ]


def test_unreal_and_native_feature_assessment_are_registered_as_paired_capability():
    report = engine_prompt_parity_report()

    assert report["schema"] == "tech_connector.engine_prompt_parity.v1"
    assert report["gaps"] == []
    capability = next(
        row for row in report["capabilities"]
        if row["key"] == "gameplay.feature_assessment"
    )
    assert capability["unreal_operation"] == "blueprint.assess_features"
    assert capability["unreal_status"] == "implemented"
    assert capability["native_status"] == "implemented"
    assert "inheritance" in capability["context_layers"]
    assert "referenced_managers" in capability["context_layers"]
    assert validate_engine_prompt_parity() == []


def test_every_unreal_operation_has_truthful_native_parity_accounting():
    report = engine_prompt_parity_report()

    assert report["unreal_operation_count"] == len(report["unreal_operation_classifications"])
    assert sum(report["unreal_operation_status_counts"].values()) == report["unreal_operation_count"]
    assert "unclassified" not in report["unreal_operation_status_counts"]
    assert report["unreal_operation_status_counts"].get("native_gap", 0) == 0
    assert all(row["status"] != "native_gap" for row in report["unreal_operation_classifications"])
    assert all(row["reason"] for row in report["unreal_operation_classifications"])


def test_native_workflow_candidates_cannot_be_dispatched_as_direct_equivalents(monkeypatch):
    report = engine_prompt_parity_report()
    workflows = [row for row in report["unreal_operation_classifications"]
                 if row["status"] == "requires_native_workflow"]
    assert len(workflows) == report["native_workflow_count"] == len(NATIVE_WORKFLOW_ALTERNATIVES)
    assert all(row["target"] == "" and row["candidate_operations"] for row in workflows)
    assert not NATIVE_EDITOR_PARITY_MAP.keys() & NATIVE_WORKFLOW_ALTERNATIVES.keys()
    assert unreal_native_parity_classification("missing.operation")["status"] == "native_gap"

    inspection = "sequencer.inspect_actor_binding_repair"
    monkeypatch.setitem(
        NATIVE_WORKFLOW_ALTERNATIVES, inspection,
        ("Invalid inspection", ("native.missing_operation", "native.update_level_sequence")),
    )
    issues = {issue["code"] for issue in validate_engine_prompt_parity() if issue["capability"] == inspection}
    assert issues == {"missing_native_workflow_operation", "mutating_inspection_step"}
    assert unreal_native_parity_classification(inspection)["status"] == "native_gap"


def test_native_engine_feature_prompt_routes_and_dispatches_with_active_asset(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameplayClassService(tmp_path, database)
    character = service.create(
        "NativeHero",
        class_kind="character",
        variables=[{"name": "CurrentAbility", "type": "asset", "default": "AbilityWorldRewind"}],
    )
    prompt = "In our engine, assess what time based abilities this character has"

    decision = classify_prompt_route(prompt, project_roots=[str(tmp_path)])
    result = PromptDispatchService().dispatch(
        decision.to_dict(),
        RequestContext(
            text=prompt,
            project_roots=(str(tmp_path),),
            extras={"asset_database": database, "active_native_asset_id": character.asset_id},
        ),
        lambda _event: None,
    )

    assert decision.route == "native_engine_capability"
    assert decision.execution_route == "engine.native_capability"
    assert decision.mutation_scope == "read_only"
    assert result.action == "answer"
    assert result.metadata["assessment"]["ability_count"] == 1
    assert "`AbilityWorldRewind`" in result.text


def test_native_asset_validation_prompt_uses_active_asset_and_dependency_graph(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameplayClassService(tmp_path, database)
    dependency = service.create("AbilityManager", class_kind="component")
    character = service.create("NativeHero", class_kind="character")
    database.set_dependencies(character.asset_id, [dependency.asset_id])
    prompt = "In our engine, validate this asset and check its dependencies"

    decision = classify_prompt_route(prompt, project_roots=[str(tmp_path)])
    result = PromptDispatchService().dispatch(
        decision.to_dict(),
        RequestContext(
            text=prompt,
            project_roots=(str(tmp_path),),
            extras={"asset_database": database, "active_native_asset_id": character.asset_id},
        ),
        lambda _event: None,
    )

    assert decision.route == "native_engine_capability"
    assert decision.target_identifier == "asset.validate"
    assert decision.mutation_scope == "read_only"
    assert result.metadata["validation"]["asset_id"] == character.asset_id
    assert result.metadata["validation"]["dependencies"] == [dependency.asset_id]
    assert result.metadata["validation"]["read_only"] is True


@pytest.mark.parametrize("prompt", [
    "In our engine, preview a compile of this asset",
    "In our engine, please don’t cook this animation",
    "In our engine, explain how to compile the selected material",
    "In our engine, print the example 'compile my asset'",
    "In our engine, build a new graph from scratch",
])
def test_native_build_mentions_do_not_request_a_compile(tmp_path, prompt):
    decision = classify_prompt_route(prompt, project_roots=[str(tmp_path)])
    assert decision.target_identifier not in {"asset.compile", "native.cook"}
    assert decision.intent_category != "native_asset_compile"


@pytest.mark.parametrize("prompt", [
    "In our engine please cook the selected animation",
    "In our engine, could you compile my material?",
])
def test_native_compile_route_and_intent_agree_before_approval(tmp_path, prompt):
    decision = classify_prompt_route(prompt, project_roots=[str(tmp_path)])
    assert decision.target_identifier == "asset.compile"
    assert decision.requires_confirmation is True
    assert decision.mutation_scope == "derived_data"
    understanding = decision.to_dict()["request_understanding"]
    assert understanding["mutation_requested"] is True
    assert understanding["read_only_requested"] is False


def test_native_compile_keeps_read_only_and_confirmation_guards(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    character = GameplayClassService(tmp_path, database).create("GuardedHero", class_kind="character")
    prompt = "In our engine, compile the active character"
    decision = classify_prompt_route(prompt, project_roots=[str(tmp_path)])
    context = RequestContext(
        text=prompt,
        project_roots=(str(tmp_path),),
        extras={"asset_database": database, "active_native_asset_id": character.asset_id, "approved": True},
    )
    dispatcher = PromptDispatchService()
    for approved, read_only in (("true", False), (True, True)):
        payload = decision.to_dict()
        payload["approved"] = approved
        payload["request_understanding"]["read_only_requested"] = read_only
        pending = dispatcher.dispatch(payload, context, lambda _event: None)
        assert pending.action == "clarify"
        assert pending.metadata["result_type"] == "native_confirmation_required"
        assert not list(database.derived_artifacts(character.asset_id))


def test_native_asset_compile_requires_confirmation_and_writes_only_derived_data(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameplayClassService(tmp_path, database)
    character = service.create("NativeHero", class_kind="character")
    source_path = database.asset(character.asset_id).source_path
    source_before = source_path.read_bytes()
    prompt = "In our engine, compile this character asset"

    decision = classify_prompt_route(prompt, project_roots=[str(tmp_path)])
    context = RequestContext(
        text=prompt,
        project_roots=(str(tmp_path),),
        extras={"asset_database": database, "active_native_asset_id": character.asset_id},
    )
    pending = PromptDispatchService().dispatch(decision.to_dict(), context, lambda _event: None)

    assert decision.target_identifier == "asset.compile"
    assert decision.requires_confirmation is True
    assert pending.action == "clarify"
    assert pending.metadata["result_type"] == "native_confirmation_required"
    assert list(database.derived_artifacts(character.asset_id)) == []

    approved = decision.to_dict()
    approved["approved"] = True
    completed = PromptDispatchService().dispatch(approved, context, lambda _event: None)

    assert completed.action == "answer"
    assert completed.metadata["compile"]["succeeded"] is True
    assert completed.metadata["compile"]["source_modified"] is False
    assert source_path.read_bytes() == source_before
    assert completed.metadata["compile"]["artifact"]["path"]


def test_native_asset_lifecycle_prompts_are_confirmed_verified_and_recoverable(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameplayClassService(tmp_path, database)
    rename_asset = service.create("RenameMe", class_kind="character")
    duplicate_asset = service.create("DuplicateMe", class_kind="character")
    delete_asset = service.create("DeleteMe", class_kind="character")
    dispatcher = PromptDispatchService()

    def run(prompt, asset_id, *, approved=False):
        decision = classify_prompt_route(prompt, project_roots=[str(tmp_path)])
        payload = decision.to_dict()
        payload["approved"] = approved
        result = dispatcher.dispatch(
            payload,
            RequestContext(
                text=prompt,
                project_roots=(str(tmp_path),),
                extras={"asset_database": database, "active_native_asset_id": asset_id},
            ),
            lambda _event: None,
        )
        return decision, result

    rename_prompt = "In our engine, rename this asset to HeroRenamed"
    rename_decision, pending = run(rename_prompt, rename_asset.asset_id)
    assert rename_decision.target_identifier == "asset.rename"
    assert pending.metadata["result_type"] == "native_confirmation_required"
    assert database.asset(rename_asset.asset_id).source_path.name.casefold().startswith("renameme")
    _, renamed = run(rename_prompt, rename_asset.asset_id, approved=True)
    assert renamed.metadata["mutation"]["verified"] is True
    assert database.asset(rename_asset.asset_id).source_path.name.casefold().startswith("herorenamed")

    duplicate_prompt = "In our engine, duplicate this asset"
    _, duplicated = run(duplicate_prompt, duplicate_asset.asset_id, approved=True)
    duplicate_result = duplicated.metadata["mutation"]
    assert duplicate_result["verified"] is True
    assert duplicate_result["affected_asset_id"] != duplicate_asset.asset_id
    assert database.asset(duplicate_result["affected_asset_id"]) is not None

    delete_prompt = "In our engine, delete this asset"
    _, deleted = run(delete_prompt, delete_asset.asset_id, approved=True)
    delete_result = deleted.metadata["mutation"]
    assert delete_result["verified"] is True
    assert delete_result["recoverable"] is True
    assert database.asset(delete_asset.asset_id) is None
    assert delete_result["receipt"]["trash_path"]


def test_native_gameplay_class_edits_confirm_validate_and_preserve_source_on_failure(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameplayClassService(tmp_path, database)
    character = service.create("PromptHero", class_kind="character")
    def prompt_context(prompt):
        return RequestContext(
            text=prompt,
            project_roots=(str(tmp_path),),
            extras={"asset_database": database, "active_native_asset_id": character.asset_id},
        )
    dispatcher = PromptDispatchService()

    variable_prompt = "In our engine, add a float variable Health to this character"
    variable_decision = classify_prompt_route(variable_prompt, project_roots=[str(tmp_path)])
    pending = dispatcher.dispatch(variable_decision.to_dict(), prompt_context(variable_prompt), lambda _event: None)
    assert variable_decision.target_identifier == "gameplay.add_variable"
    assert pending.metadata["result_type"] == "native_confirmation_required"
    assert service.properties(character.asset_id)["variables"] == []

    approved = variable_decision.to_dict(); approved["approved"] = True
    completed = dispatcher.dispatch(approved, prompt_context(variable_prompt), lambda _event: None)
    assert completed.metadata["edit"]["verified"] is True
    assert completed.metadata["edit"]["rollback_snapshot"] is True
    assert service.properties(character.asset_id)["variables"][0]["name"] == "Health"

    function_prompt = "In our engine, add a function named ActivateTimeShift to this class"
    function_decision = classify_prompt_route(function_prompt, project_roots=[str(tmp_path)])
    function_payload = function_decision.to_dict(); function_payload["approved"] = True
    function_result = dispatcher.dispatch(function_payload, prompt_context(function_prompt), lambda _event: None)
    assert function_decision.target_identifier == "gameplay.add_function"
    assert function_result.metadata["edit"]["verified"] is True
    assert service.properties(character.asset_id)["functions"][0]["name"] == "ActivateTimeShift"

    source_path = database.asset(character.asset_id).source_path
    before_failed_edit = source_path.read_bytes()
    with pytest.raises(ValueError, match="already exists"):
        edit_native_gameplay_class(
            str(tmp_path), database, character.asset_id,
            operation="add_variable", name="Health", value_type="float",
        )
    assert source_path.read_bytes() == before_failed_edit


def test_native_gameplay_graph_node_and_connection_edits_are_validated(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameplayClassService(tmp_path, database)
    character = service.create(
        "GraphHero", class_kind="character",
        variables=[{"name": "Health", "type": "float", "default": 100.0, "replication": "local"}],
    )
    dispatcher = PromptDispatchService()

    def execute(prompt):
        decision = classify_prompt_route(prompt, project_roots=[str(tmp_path)])
        payload = decision.to_dict(); payload["approved"] = True
        result = dispatcher.dispatch(
            payload,
            RequestContext(
                text=prompt,
                project_roots=(str(tmp_path),),
                extras={"asset_database": database, "active_native_asset_id": character.asset_id},
            ),
            lambda _event: None,
        )
        return decision, result

    first_prompt = (
        'In our engine run gameplay.add_node with '
        '{"node_id":"SetHealth","node_operation":"variable.set",'
        '"parameters":{"name":"Health","value":100.0}}'
    )
    second_prompt = (
        'In our engine run gameplay.add_node with '
        '{"node_id":"AddHealth","node_operation":"variable.add",'
        '"parameters":{"name":"Health","amount":1.0}}'
    )
    connect_prompt = (
        'In our engine run gameplay.connect_nodes with '
        '{"source_node":"SetHealth","source_pin":"value",'
        '"target_node":"AddHealth","target_pin":"amount"}'
    )

    first_decision, first = execute(first_prompt)
    second_decision, second = execute(second_prompt)
    connect_decision, connected = execute(connect_prompt)

    assert first_decision.target_identifier == "gameplay.add_node"
    assert second_decision.target_identifier == "gameplay.add_node"
    assert connect_decision.target_identifier == "gameplay.connect_nodes"
    assert first.metadata["edit"]["verified"] is True
    assert second.metadata["edit"]["verified"] is True
    assert connected.metadata["edit"]["verified"] is True
    graph = service.properties(character.asset_id)["event_graph"]
    assert [row["id"] for row in graph["nodes"]] == ["SetHealth", "AddHealth"]
    assert graph["connections"] == [{
        "source": "SetHealth", "source_pin": "value",
        "target": "AddHealth", "target_pin": "amount",
    }]

    # The same operation can resolve "these nodes/pins" from captured native
    # editor context without relying on chat history.
    values = service.properties(character.asset_id)
    values["event_graph"]["connections"] = []
    service.update(character.asset_id, values, replace=True)
    contextual_prompt = "In our engine, run gameplay.connect_nodes for these selected pins"
    contextual_decision = classify_prompt_route(contextual_prompt, project_roots=[str(tmp_path)])
    contextual_payload = contextual_decision.to_dict(); contextual_payload["approved"] = True
    contextual = dispatcher.dispatch(
        contextual_payload,
        RequestContext(
            text=contextual_prompt,
            project_roots=(str(tmp_path),),
            extras={
                "asset_database": database,
                "active_native_asset_id": character.asset_id,
                "selected_native_graph_nodes": [{"node_id": "SetHealth"}, {"node_id": "AddHealth"}],
                "selected_native_graph_pins": [{"pin_id": "value"}, {"pin_id": "amount"}],
            },
        ),
        lambda _event: None,
    )
    assert contextual.metadata["edit"]["verified"] is True
    assert service.properties(character.asset_id)["event_graph"]["connections"][0]["source"] == "SetHealth"


def test_every_template_label_has_read_only_preview_and_matching_authoring_route():
    from tech_connector.game_engine.authoring.game_template_catalog import available_game_templates
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_from_text

    for row in available_game_templates():
        label = row["display_name"]
        for request, method, mutates in (
            (f"Preview the {label} game template before creating it", "preview_game_template", False),
            (f"Create the {label} game template called 'Blank Slate'", "create_game_project_from_template", True),
        ):
            prompt = "In our engine, " + request
            result = classify_prompt_route(prompt)
            expected = "native." + method
            assert result.target_identifier == native_editor_operation_from_text(prompt) == expected
            assert result.requires_confirmation == mutates
            assert result.keyword_args["template_id"] == row["template_id"]
            assert result.keyword_args["variant_id"] == row["variant_id"]
            assert result.keyword_args.get("project_name") == ("Blank Slate" if mutates else None)


def test_template_context_does_not_author_another_project():
    from tech_connector.game_engine.authoring.game_template_catalog import template_request

    method, data = template_request("Show the vehicle time trial game template before I create it")
    assert method == "preview_game_template" and data == {"template_id": "vehicle", "variant_id": "time_trial"}
    assert template_request("Create a trigger in my third-person game template") == ("", {})
    assert template_request("Compare the top-down game template with first-person")[0] == "available_game_templates"
    assert template_request("Do not create the arena shooter game template")[0] == "preview_game_template"
    assert template_request("Create a third-person game called 'Driving'")[1]["template_id"] == "third_person"
