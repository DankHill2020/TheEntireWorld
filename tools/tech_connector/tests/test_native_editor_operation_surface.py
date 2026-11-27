from reasoning_runtime.engine.request_context import RequestContext

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.integration.native_editor_operation_service import (
    execute_native_editor_operation,
    native_editor_operation_catalog,
)
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.engine_prompt_parity_service import (
    NATIVE_EDITOR_PARITY_MAP,
    validate_engine_prompt_parity,
)
from tech_connector.game_engine.integration.native_editor_prompt_surface_service import (
    audit_native_editor_prompt_surface,
)
from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
from tech_connector.services.choice_provider_service import ChoiceProviderRequest, default_choice_providers


def test_every_native_editor_api_method_has_an_exact_prompt_route_and_safety_contract():
    catalog = native_editor_operation_catalog()

    assert len(catalog) >= 300
    for key, operation in catalog.items():
        decision = classify_prompt_route(f"In our engine, run {key}")
        assert decision.route == "native_engine_capability", key
        assert decision.target_identifier == key
        assert decision.requires_confirmation is operation.mutates_project
        assert decision.mutation_scope == ("asset_mutation" if operation.mutates_project else "read_only")

    choices = default_choice_providers()["native.operations"].choices(
        ChoiceProviderRequest(provider_id="native.operations", slot_name="operation", query="material")
    )
    assert choices.status == "loaded"
    assert any(item.value == "native.create_material" for item in choices.choices)

    report = audit_native_editor_prompt_surface()
    assert report["operation_count"] == len(catalog)
    assert report["exact_route_count"] == len(catalog)
    assert report["safety_route_count"] == len(catalog)
    assert report["natural_language_qualified"] == report["natural_language_case_count"]
    assert report["visible_label_route_count"] == len(catalog)
    assert report["visible_label_case_count"] == len(catalog)
    assert report["visible_label_failures"] == []
    assert report["complete"] is True


def test_natural_native_editor_prompts_choose_unique_typed_operations():
    cases = {
        "In our engine, create a material named M_Time": "native.create_material",
        "In our engine, validate this material": "native.validate_material",
        "In our engine, create a control rig named HeroRig": "native.create_control_rig",
        "In our engine, create an IK rig named HeroIK": "native.create_ik_rig",
        "In our engine, create a data table named Items": "native.create_data_table",
        "In our engine, create a sound cue named HitSound": "native.create_sound_cue",
        "In our engine, validate this physics asset": "native.validate_physics",
        "In our engine, preview this UI document": "native.preview_ui_document",
        "In our engine, create a procedural graph named Dungeon": "native.create_procedural_graph",
    }

    for prompt, expected in cases.items():
        decision = classify_prompt_route(prompt)
        assert decision.target_identifier == expected, prompt
    material = classify_prompt_route("In our engine, create a material named M_Time")
    assert material.keyword_args["name"] == "M_Time"
    assert material.requires_confirmation is True


def test_native_editor_operation_preview_confirmation_execution_and_active_asset_context(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    dispatcher = PromptDispatchService()
    create_prompt = (
        'In our engine, run native.create_material with '
        '{"name":"M_TimeField","preset":"unlit"}'
    )
    create_decision = classify_prompt_route(create_prompt, project_roots=[str(tmp_path)])
    context = RequestContext(
        text=create_prompt,
        project_roots=(str(tmp_path),),
        extras={"asset_database": database},
    )

    pending = dispatcher.dispatch(create_decision.to_dict(), context, lambda _event: None)
    assert pending.action == "clarify"
    assert pending.metadata["result_type"] == "native_confirmation_required"
    assert database.list_assets() == []

    preview_prompt = create_prompt + "; do not execute"
    preview_decision = classify_prompt_route(preview_prompt, project_roots=[str(tmp_path)])
    preview = dispatcher.dispatch(
        preview_decision.to_dict(),
        RequestContext(text=preview_prompt, project_roots=(str(tmp_path),), extras={"asset_database": database}),
        lambda _event: None,
    )
    assert preview.metadata["result_type"] == "native_operation_preview"
    assert preview.metadata["executed"] is False
    assert database.list_assets() == []

    approved = create_decision.to_dict(); approved["approved"] = True
    created = dispatcher.dispatch(approved, context, lambda _event: None)
    operation_result = created.metadata["operation_result"]
    material_id = operation_result["affected_asset_id"]
    assert operation_result["verified"] is True
    assert database.asset(material_id).asset_type == "tc.material"

    validate_prompt = "In our engine, run native.validate_material"
    validate_decision = classify_prompt_route(validate_prompt, project_roots=[str(tmp_path)])
    validated = dispatcher.dispatch(
        validate_decision.to_dict(),
        RequestContext(
            text=validate_prompt,
            project_roots=(str(tmp_path),),
            extras={"asset_database": database, "active_native_asset_id": material_id},
        ),
        lambda _event: None,
    )
    assert validate_decision.requires_confirmation is False
    assert validated.action == "answer"
    assert validated.metadata["operation_result"]["arguments"]["asset_id"] == material_id


def test_direct_unreal_native_editor_parity_map_references_routable_operations():
    catalog = native_editor_operation_catalog()

    assert len(NATIVE_EDITOR_PARITY_MAP) >= 15
    for _unreal_operation, native_operation in NATIVE_EDITOR_PARITY_MAP.items():
        assert native_operation in catalog
        decision = classify_prompt_route(f"In our engine, run {native_operation}")
        assert decision.target_identifier == native_operation
    assert validate_engine_prompt_parity() == []


def test_native_editor_operation_restores_locked_asset_when_execution_fails(tmp_path, monkeypatch):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    material = TCEditorAPI(tmp_path, database=database).create_material("M_Rollback")
    record = database.asset(material.asset_id)
    before = record.source_path.read_bytes()

    def corrupt_then_fail(self, asset_id, preset):
        target = self.database.asset(asset_id)
        target.source_path.write_text('{"corrupt":true}', encoding="utf-8")
        raise RuntimeError("simulated host failure after write")

    monkeypatch.setattr(TCEditorAPI, "apply_material_preset", corrupt_then_fail)
    try:
        execute_native_editor_operation(
            str(tmp_path), database, "native.apply_material_preset",
            {"asset_id": material.asset_id, "preset": "unlit"},
        )
    except RuntimeError as exc:
        assert "simulated host failure" in str(exc)
    else:
        raise AssertionError("Expected simulated operation failure")

    assert record.source_path.read_bytes() == before
    assert database.asset(material.asset_id).asset_id == material.asset_id


def test_native_editor_operations_persist_undo_across_api_instances(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")

    created = execute_native_editor_operation(
        str(tmp_path),
        database,
        "native.create_material",
        {"name": "M_PersistentUndo", "preset": "unlit"},
    )
    asset_id = created["affected_asset_id"]
    token = created["undo_token"]
    assert created["undo_available"] is True
    assert token
    assert database.asset(asset_id) is not None

    reopened_database = AssetDatabase(
        tmp_path / ".tech_connector" / "assets.sqlite3"
    )
    undone = execute_native_editor_operation(
        str(tmp_path),
        reopened_database,
        "native.undo_last_editor_operation",
        {"undo_token": token},
    )

    assert undone["verified"] is True
    assert undone["result"]["status"] == "undone"
    assert undone["result"]["removed_asset_ids"] == [asset_id]
    assert reopened_database.asset(asset_id) is None

    redone = execute_native_editor_operation(
        str(tmp_path),
        reopened_database,
        "native.redo_last_editor_operation",
        {"undo_token": token},
    )
    assert redone["result"]["status"] == "redone"
    assert redone["result"]["restored_asset_ids"] == [asset_id]
    assert reopened_database.asset(asset_id) is not None


def test_native_editor_undo_restores_modified_asset_bytes(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    material = TCEditorAPI(tmp_path, database=database).create_material(
        "M_RestoreBytes"
    )
    record = database.asset(material.asset_id)
    original = record.source_path.read_bytes()

    changed = execute_native_editor_operation(
        str(tmp_path),
        database,
        "native.apply_material_preset",
        {"asset_id": material.asset_id, "preset": "unlit"},
    )
    assert record.source_path.read_bytes() != original

    execute_native_editor_operation(
        str(tmp_path),
        database,
        "native.undo_last_editor_operation",
        {"undo_token": changed["undo_token"]},
    )

    assert record.source_path.read_bytes() == original
    assert database.asset(material.asset_id).asset_id == material.asset_id

    execute_native_editor_operation(
        str(tmp_path),
        database,
        "native.redo_last_editor_operation",
        {"undo_token": changed["undo_token"]},
    )
    assert record.source_path.read_bytes() != original


def test_natural_native_undo_prompt_requires_confirmation_and_executes(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    created = execute_native_editor_operation(
        str(tmp_path), database, "native.create_material", {"name": "M_UndoPrompt"}
    )
    prompt = "In our engine, undo the last editor operation"
    decision = classify_prompt_route(prompt, project_roots=[str(tmp_path)])
    assert decision.target_identifier == "native.undo_last_editor_operation"
    context = RequestContext(
        text=prompt,
        project_roots=(str(tmp_path),),
        extras={"asset_database": database},
    )
    pending = PromptDispatchService().dispatch(
        decision.to_dict(), context, lambda _event: None
    )
    assert pending.metadata["result_type"] == "native_confirmation_required"
    assert database.asset(created["affected_asset_id"]) is not None

    approved = decision.to_dict()
    approved["approved"] = True
    completed = PromptDispatchService().dispatch(
        approved, context, lambda _event: None
    )
    assert completed.metadata["result_type"] == "native_editor_operation"
    assert completed.metadata["operation_result"]["result"]["status"] == "undone"
    assert database.asset(created["affected_asset_id"]) is None
    redo = classify_prompt_route(
        "In our engine, redo the last editor operation",
        project_roots=[str(tmp_path)],
    )
    assert redo.target_identifier == "native.redo_last_editor_operation"


def test_native_confirmation_locks_asset_when_active_tab_changes(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    first = api.create_material("M_FirstTab")
    second = api.create_material("M_SecondTab")
    first_path = database.asset(first.asset_id).source_path
    second_path = database.asset(second.asset_id).source_path
    first_before = first_path.read_bytes()
    second_before = second_path.read_bytes()
    prompt = (
        'In our engine, run native.apply_material_preset with '
        '{"preset":"unlit"}'
    )
    decision = classify_prompt_route(prompt, project_roots=[str(tmp_path)])
    dispatcher = PromptDispatchService()
    pending = dispatcher.dispatch(
        decision.to_dict(),
        RequestContext(
            text=prompt,
            project_roots=(str(tmp_path),),
            extras={
                "asset_database": database,
                "active_native_asset_id": first.asset_id,
            },
        ),
        lambda _event: None,
    )
    locked = dict(pending.metadata["route_decision"])
    assert locked["keyword_args"]["asset_id"] == first.asset_id
    assert pending.metadata["locked_native_asset_id"] == first.asset_id

    locked["approved"] = True
    completed = dispatcher.dispatch(
        locked,
        RequestContext(
            text=prompt,
            project_roots=(str(tmp_path),),
            extras={
                "asset_database": database,
                "active_native_asset_id": second.asset_id,
            },
        ),
        lambda _event: None,
    )

    assert completed.metadata["operation_result"]["affected_asset_id"] == first.asset_id
    assert first_path.read_bytes() != first_before
    assert second_path.read_bytes() == second_before


def test_native_operation_sequence_confirms_once_carries_outputs_and_rolls_back_failure(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    dispatcher = PromptDispatchService()
    success_prompt = (
        'In our engine run {"operations":['
        '{"operation":"native.create_material","kwargs":{"name":"M_Sequence","preset":"unlit"}},'
        '{"operation":"native.validate_material","kwargs":{}}]}'
    )
    decision = classify_prompt_route(success_prompt, project_roots=[str(tmp_path)])
    context = RequestContext(
        text=success_prompt,
        project_roots=(str(tmp_path),),
        extras={"asset_database": database},
    )

    pending = dispatcher.dispatch(decision.to_dict(), context, lambda _event: None)
    assert decision.execution_route == "native.operation_sequence"
    assert pending.metadata["result_type"] == "native_sequence_confirmation_required"
    assert database.list_assets() == []

    preview_prompt = success_prompt + "; do not execute"
    preview_decision = classify_prompt_route(preview_prompt, project_roots=[str(tmp_path)])
    preview = dispatcher.dispatch(
        preview_decision.to_dict(),
        RequestContext(text=preview_prompt, project_roots=(str(tmp_path),), extras={"asset_database": database}),
        lambda _event: None,
    )
    assert preview.metadata["result_type"] == "native_sequence_preview"
    assert preview.metadata["executed"] is False
    assert database.list_assets() == []

    approved = decision.to_dict(); approved["approved"] = True
    completed = dispatcher.dispatch(approved, context, lambda _event: None)
    assert completed.metadata["result_type"] == "native_sequence_completed"
    assert len(completed.metadata["completed_steps"]) == 2
    created_id = completed.metadata["affected_asset_id"]
    assert database.asset(created_id).asset_type == "tc.material"
    assert completed.metadata["completed_steps"][1]["arguments"]["asset_id"] == created_id
    assert completed.metadata["undo_available"] is True
    sequence_undo = execute_native_editor_operation(
        str(tmp_path),
        database,
        "native.undo_last_editor_operation",
        {"undo_token": completed.metadata["undo_token"]},
    )
    assert sequence_undo["result"]["removed_asset_ids"] == [created_id]
    assert database.asset(created_id) is None

    failure_root = tmp_path / "failure"
    failure_database = AssetDatabase(failure_root / ".tech_connector" / "assets.sqlite3")
    failure_prompt = (
        'In our engine run {"operations":['
        '{"operation":"native.create_material","kwargs":{"name":"M_WillRollback"}},'
        '{"operation":"native.set_material_instance_overrides","kwargs":{"overrides":{"Tint":1.0}}}]}'
    )
    failure_decision = classify_prompt_route(failure_prompt, project_roots=[str(failure_root)])
    failure_payload = failure_decision.to_dict(); failure_payload["approved"] = True
    failed = dispatcher.dispatch(
        failure_payload,
        RequestContext(
            text=failure_prompt,
            project_roots=(str(failure_root),),
            extras={"asset_database": failure_database},
        ),
        lambda _event: None,
    )
    assert failed.action == "error"
    assert failed.metadata["result_type"] == "native_sequence_rolled_back"
    assert failed.metadata["rolled_back"] is True
    assert failure_database.list_assets() == []


def test_native_animation_controller_prompt_operations_cover_state_machine_authoring(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    controller = api.create_animation_controller("HeroController")
    clip = api.create_animation_clip("Run")

    added = execute_native_editor_operation(
        str(tmp_path), database, "native.add_animation_state",
        {"asset_id": controller.asset_id, "state_name": "Run", "motion_asset_id": clip.asset_id},
    )
    assert added["verified"] is True
    assert added["result"]["state_id"] == "run"

    transition = execute_native_editor_operation(
        str(tmp_path), database, "native.add_animation_transition",
        {"asset_id": controller.asset_id, "from_state": "entry", "to_state": "run"},
    )
    transition_id = transition["result"]["transition_id"]
    assert transition_id == "entry_to_run"

    execute_native_editor_operation(
        str(tmp_path), database, "native.set_animation_transition",
        {"asset_id": controller.asset_id, "transition_id": transition_id,
         "values": {"exit_time": 0.75, "duration": 0.1}},
    )
    machine = execute_native_editor_operation(
        str(tmp_path), database, "native.get_animation_state_machine", {"asset_id": controller.asset_id},
    )["result"]
    assert {row["id"] for row in machine["states"]} == {"entry", "run"}
    assert machine["transitions"][0]["exit_time"] == 0.75

    before = database.asset(controller.asset_id).source_path.read_bytes()
    try:
        execute_native_editor_operation(
            str(tmp_path), database, "native.add_animation_transition",
            {"asset_id": controller.asset_id, "from_state": "missing", "to_state": "run"},
        )
    except KeyError as exc:
        assert "missing" in str(exc)
    else:
        raise AssertionError("Expected an unknown-state edit to fail")
    assert database.asset(controller.asset_id).source_path.read_bytes() == before


def test_native_physics_prompt_operations_author_bodies_constraints_and_profiles(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    skeleton = api.create_skeleton(
        "HeroSkeleton", bones=[{"name": "pelvis"}, {"name": "spine", "parent": "pelvis"}],
    )
    physics = api.create_physics_asset("HeroPhysics", skeleton_id=skeleton.asset_id)

    for bone in ("pelvis", "spine"):
        result = execute_native_editor_operation(
            str(tmp_path), database, "native.add_physics_body",
            {"asset_id": physics.asset_id, "bone_name": bone},
        )
        assert result["verified"] is True
    bodies = execute_native_editor_operation(
        str(tmp_path), database, "native.physics_bodies", {"asset_id": physics.asset_id},
    )["result"]
    assert [row["id"] for row in bodies] == ["Body::pelvis", "Body::spine"]

    constraint = execute_native_editor_operation(
        str(tmp_path), database, "native.add_physics_asset_constraint",
        {"asset_id": physics.asset_id, "first_body": "Body::pelvis", "second_body": "Body::spine"},
    )["result"]
    assert constraint["first"] == "Body::pelvis"
    assert constraint["second"] == "Body::spine"

    changed = execute_native_editor_operation(
        str(tmp_path), database, "native.set_physics_body_property",
        {"asset_id": physics.asset_id, "body_id": "Body::pelvis", "property_name": "mass", "value": 12.5},
    )["result"]
    assert changed["rigid_body"]["mass"] == 12.5

    execute_native_editor_operation(
        str(tmp_path), database, "native.add_physics_profile",
        {"asset_id": physics.asset_id, "profile_name": "HeavyHit", "profile_type": "physical_animation"},
    )
    execute_native_editor_operation(
        str(tmp_path), database, "native.set_physics_profile_property",
        {"asset_id": physics.asset_id, "profile_name": "HeavyHit", "profile_type": "physical_animation",
         "property_name": "strength", "value": 0.9},
    )
    assert api.properties(physics.asset_id)["profiles"]["physical_animation"]["HeavyHit"]["strength"] == 0.9


def test_typed_unreal_inspect_parity_operations_return_domain_specific_context(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    bones = [{"name": "root"}, {"name": "hand", "parent": "root"}]
    skeleton = api.create_skeleton(
        "HeroSkeleton", bones=bones,
        sockets=[{"name": "Weapon", "bone": "hand", "translation": [1.0, 0.0, 0.0]}],
    )
    mesh = api.create_skeletal_mesh_asset("HeroMesh", skeleton_id=skeleton.asset_id, bones=bones)
    rig = api.create_control_rig("HeroRig", skeleton_id=skeleton.asset_id)
    physics = api.create_physics_asset("HeroPhysics", skeleton_id=skeleton.asset_id)
    api.add_physics_body(physics.asset_id, "root")
    api.add_physics_profile(
        physics.asset_id, "HeavyHit", "physical_animation", values={"strength": 0.9},
    )
    sound = api.create_sine_tone_source("Signal", frequency_hz=220.0)
    table = api.create_data_table(
        "Items", rows=[{"id": "potion", "value": 25}, {"id": "key", "value": 1}],
    )

    reflected = execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_asset_reflection", {"asset_id": skeleton.asset_id},
    )["result"]
    assert reflected["type_id"] == "tc.skeleton"
    assert {row["key"] for row in reflected["property_descriptors"]} >= {"bones", "sockets"}

    tabular = execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_data_table", {"asset_id": table.asset_id},
    )["result"]
    assert tabular["row_count"] == 2
    assert tabular["columns"] == ["id", "value"]

    hierarchy = execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_bone_hierarchy", {"asset_id": rig.asset_id},
    )["result"]
    assert hierarchy["skeleton_asset_id"] == skeleton.asset_id
    assert [(row["name"], row["depth"]) for row in hierarchy["bones"]] == [("root", 0), ("hand", 1)]

    profiles = execute_native_editor_operation(
        str(tmp_path), database, "native.list_physics_profiles", {"asset_id": physics.asset_id},
    )["result"]
    assert profiles["profiles"] == [{
        "profile_type": "physical_animation", "profile_name": "HeavyHit",
        "strength": 0.9, "assign_all": False,
    }]

    cue = execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_sound_cue", {"asset_id": sound.asset_id},
    )["result"]
    assert cue["node_count"] == 2
    assert cue["connection_count"] == 1

    inspected_bones = execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_skeletal_bones", {"asset_id": mesh.asset_id},
    )["result"]
    inspected_sockets = execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_skeletal_sockets", {"asset_id": mesh.asset_id},
    )["result"]
    assert inspected_bones["bone_count"] == 2
    assert inspected_sockets["sockets"][0]["name"] == "Weapon"

    assert NATIVE_EDITOR_PARITY_MAP["asset.inspect_reflected"] == "native.inspect_asset_reflection"
    assert NATIVE_EDITOR_PARITY_MAP["data_table.inspect"] == "native.inspect_data_table"
    assert NATIVE_EDITOR_PARITY_MAP["control_rig.inspect_bone_hierarchy"] == "native.inspect_bone_hierarchy"
    assert NATIVE_EDITOR_PARITY_MAP["physics.list_profiles"] == "native.list_physics_profiles"
    assert NATIVE_EDITOR_PARITY_MAP["sound_cue.inspect"] == "native.inspect_sound_cue"
    assert NATIVE_EDITOR_PARITY_MAP["skeletal.inspect_bones"] == "native.inspect_skeletal_bones"
    assert NATIVE_EDITOR_PARITY_MAP["skeletal.inspect_sockets"] == "native.inspect_skeletal_sockets"


def test_native_play_prompt_operations_start_inject_inspect_validate_and_stop(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    gameplay_class = TCEditorAPI(tmp_path, database=database).create_gameplay_class("PlayableHero")

    begun = execute_native_editor_operation(
        str(tmp_path), database, "native.begin_native_play_session",
        {"asset_id": gameplay_class.asset_id, "context": {"actors": {"Hero": {"health": 100}}}},
    )["result"]
    session_id = begun["session_id"]
    assert begun["execution_mode"] == "native_play"

    injected = execute_native_editor_operation(
        str(tmp_path), database, "native.inject_native_play_input",
        {"session_id": session_id, "action_name": "Jump", "value": 1.0},
    )["result"]
    assert injected["runtime_state"]["metadata"]["last_input_action"] == "Jump"
    assert injected["runtime_state"]["events"][-1]["action"] == "Jump"

    inspected = execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_native_play_character", {"session_id": session_id},
    )["result"]
    assert inspected["runtime_state"]["actors"]["Hero"]["health"] == 100

    validation = execute_native_editor_operation(
        str(tmp_path), database, "native.validate_native_play_session",
        {"session_id": session_id, "required_events": ["Jump"]},
    )["result"]
    assert validation["valid"] is True
    assert validation["assertions"]["required_events"] is True

    ended = execute_native_editor_operation(
        str(tmp_path), database, "native.end_native_play_session", {"session_id": session_id},
    )["result"]
    assert ended["status"] == "stopped"


def test_native_control_rig_prompt_operations_author_hierarchy_graph_and_defaults(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    skeleton = api.create_skeleton("RigSkeleton", bones=[{"name": "root"}])
    rig = api.create_control_rig("HeroControlRig", skeleton_id=skeleton.asset_id)

    added = execute_native_editor_operation(
        str(tmp_path), database, "native.add_control_rig_element",
        {"asset_id": rig.asset_id, "name": "Root Control", "default_value": [0.0, 0.0, 0.0]},
    )["result"]
    assert added["id"] == "Root_Control"

    execute_native_editor_operation(
        str(tmp_path), database, "native.connect_control_rig_nodes",
        {"asset_id": rig.asset_id, "source_node": "Root_Control", "target_node": "OutputPose"},
    )
    renamed = execute_native_editor_operation(
        str(tmp_path), database, "native.rename_control_rig_control",
        {"asset_id": rig.asset_id, "control_id": "Root_Control", "new_name": "Global"},
    )["result"]
    assert renamed["name"] == "Global"

    defaulted = execute_native_editor_operation(
        str(tmp_path), database, "native.set_control_rig_default",
        {"asset_id": rig.asset_id, "control_id": "Root_Control", "value": [1.0, 2.0, 3.0]},
    )["result"]
    assert defaulted["default_value"] == [1.0, 2.0, 3.0]
    shaped = execute_native_editor_operation(
        str(tmp_path), database, "native.set_control_rig_property",
        {"asset_id": rig.asset_id, "control_id": "Root_Control", "property_name": "shape", "value": "cube"},
    )["result"]
    assert shaped["shape"] == "cube"

    properties = api.properties(rig.asset_id)
    assert properties["graph"]["connections"] == [{"source": "Root_Control", "target": "OutputPose"}]
    assert execute_native_editor_operation(
        str(tmp_path), database, "native.control_rig_controls", {"asset_id": rig.asset_id},
    )["result"][0]["name"] == "Global"


def test_native_animation_prompt_operations_cover_events_slots_and_compatibility(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    skeleton = api.create_skeleton("AnimSkeleton", bones=[{"name": "root"}])
    clip = api.create_animation_clip(
        "Attack", skeleton_id=skeleton.asset_id, duration_seconds=2.0,
    )
    controller = api.create_animation_controller("Combat", skeleton_id=skeleton.asset_id)

    event = execute_native_editor_operation(
        str(tmp_path), database, "native.add_animation_event",
        {"asset_id": clip.asset_id, "event_name": "Hit", "timeline_ratio": 0.5},
    )["result"]
    assert event["time"] == 1.0
    assert api.animation_properties(clip.asset_id)["events"][0]["name"] == "Hit"

    slot = execute_native_editor_operation(
        str(tmp_path), database, "native.set_animation_slot",
        {"asset_id": controller.asset_id, "slot_name": "UpperBody", "animation_asset_id": clip.asset_id},
    )["result"]
    assert slot["slot_name"] == "UpperBody"
    assert api.animation_properties(controller.asset_id)["slots"][0]["motion"]["asset_id"] == clip.asset_id

    compatible = execute_native_editor_operation(
        str(tmp_path), database, "native.find_compatible_animation_assets",
        {"skeleton_id": skeleton.asset_id},
    )["result"]
    assert {row["asset_id"] for row in compatible} == {clip.asset_id, controller.asset_id}


def test_native_retarget_prompt_operations_author_chains_mappings_profiles_and_root_settings(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    bones = [{"name": "root"}, {"name": "foot", "parent": "root"}]
    source_skeleton = api.create_skeleton("SourceSkeleton", bones=bones)
    target_skeleton = api.create_skeleton("TargetSkeleton", bones=bones)
    source_rig = api.create_ik_rig(
        "SourceIK", skeleton_id=source_skeleton.asset_id, bones=bones,
    )
    target_rig = api.create_ik_rig(
        "TargetIK", skeleton_id=target_skeleton.asset_id, bones=bones,
    )
    for rig_id in (source_rig.asset_id, target_rig.asset_id):
        added = execute_native_editor_operation(
            str(tmp_path), database, "native.add_ik_chain",
            {"asset_id": rig_id, "chain_name": "RootToFoot", "start_bone": "root", "end_bone": "foot"},
        )["result"]
        assert added["solver"] == "two_bone"

    retargeter = api.create_ik_retargeter(
        "HeroRetargeter", source_ik_rig_id=source_rig.asset_id, target_ik_rig_id=target_rig.asset_id,
    )
    mapping = execute_native_editor_operation(
        str(tmp_path), database, "native.set_ik_chain_mapping",
        {"asset_id": retargeter.asset_id, "source_chain": "RootToFoot", "target_chain": "RootToFoot"},
    )["result"]
    assert mapping["source"] == mapping["target"] == "RootToFoot"

    profile = execute_native_editor_operation(
        str(tmp_path), database, "native.set_retarget_profile_property",
        {"asset_id": retargeter.asset_id, "profile_name": "Cinematic", "property_name": "root_scale", "value": 1.05},
    )["result"]
    assert profile["root_scale"] == 1.05
    root = execute_native_editor_operation(
        str(tmp_path), database, "native.set_retarget_root_settings",
        {"asset_id": retargeter.asset_id, "values_to_set": {"translation_mode": "scaled", "rotation_mode": "interpolated"}},
    )["result"]
    assert root["translation_mode"] == "scaled"


def test_semantic_rig_and_asset_listing_parity_uses_dedicated_native_operations(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    bones = [
        {"name": "root"},
        {"name": "spine", "parent": "root"},
        {"name": "hand", "parent": "spine"},
    ]
    skeleton = api.create_skeleton("HeroSkeleton", bones=bones)
    mesh = api.create_skeletal_mesh_asset("HeroMesh", skeleton_id=skeleton.asset_id, bones=bones)
    level = api.create_asset("tc.level", "TrainingMap", folder="Assets/Levels")

    created_rig = execute_native_editor_operation(
        str(tmp_path), database, "native.create_control_rig_from_asset",
        {"source_asset_id": mesh.asset_id, "name": "HeroControlRig"},
    )["result"]
    assert database.asset(created_rig["asset_id"]).asset_type == "tc.control_rig"

    modular = execute_native_editor_operation(
        str(tmp_path), database, "native.build_modular_fk_control_rig",
        {"source_asset_id": mesh.asset_id, "name": "HeroModularFK"},
    )["result"]
    assert modular["verified"] is True
    assert modular["control_count"] == len(bones)

    chain = [{
        "name": "RootToHand", "start_bone": "root", "end_bone": "hand",
        "solver": "full_body", "goal": "HandGoal", "pole": "",
        "settings": {"iterations": 12, "precision": 0.001, "stretch": 0.0},
    }]
    source_rig = execute_native_editor_operation(
        str(tmp_path), database, "native.create_verified_ik_rig",
        {"name": "SourceIK", "skeleton_id": skeleton.asset_id, "chains": chain, "retarget_root": "root"},
    )["result"]
    target_rig = api.create_verified_ik_rig(
        "TargetIK", skeleton_id=skeleton.asset_id, chains=chain, retarget_root="root",
    )
    assert source_rig["valid"] is True
    assert source_rig["chains"][0]["name"] == "RootToHand"

    template = api.create_ik_retargeter(
        "RetargetTemplate", source_ik_rig_id=source_rig["asset_id"],
        target_ik_rig_id=target_rig["asset_id"],
    )
    cloned = execute_native_editor_operation(
        str(tmp_path), database, "native.create_ik_retargeter_from_template",
        {
            "name": "HeroRetargeter", "template_asset_id": template.asset_id,
            "source_ik_rig_id": source_rig["asset_id"],
            "target_ik_rig_id": target_rig["asset_id"], "mapping_mode": "exact",
        },
    )["result"]
    assert cloned["valid"] is True
    assert cloned["mapping_count"] == 1
    assert execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_ik_retargeter", {"asset_id": cloned["asset_id"]},
    )["result"]["source_ik_rig_id"] == source_rig["asset_id"]

    maps = execute_native_editor_operation(
        str(tmp_path), database, "native.list_native_maps", {},
    )["result"]
    targets = execute_native_editor_operation(
        str(tmp_path), database, "native.list_skeletal_import_targets", {},
    )["result"]
    assert [row["asset_id"] for row in maps] == [level.asset_id]
    assert {row["asset_id"] for row in targets} == {skeleton.asset_id, mesh.asset_id}

    assert NATIVE_EDITOR_PARITY_MAP["control_rig.create_from_asset"] == "native.create_control_rig_from_asset"
    assert NATIVE_EDITOR_PARITY_MAP["control_rig.build_modular_fk"] == "native.build_modular_fk_control_rig"
    assert NATIVE_EDITOR_PARITY_MAP["retarget.inspect_ik_rig"] == "native.inspect_ik_rig"
    assert NATIVE_EDITOR_PARITY_MAP["retarget.inspect_ik_retargeter"] == "native.inspect_ik_retargeter"
    assert NATIVE_EDITOR_PARITY_MAP["retarget.create_from_template"] == "native.create_ik_retargeter_from_template"
    assert NATIVE_EDITOR_PARITY_MAP["sequencer.list_maps"] == "native.list_native_maps"
    assert NATIVE_EDITOR_PARITY_MAP["skeletal.list_import_targets"] == "native.list_skeletal_import_targets"


def test_native_effect_prompt_operations_author_emitters_modules_renderers_and_parameters(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    effect = TCEditorAPI(tmp_path, database=database).create_effect_system("TimeField", preset="sparks")

    emitter = execute_native_editor_operation(
        str(tmp_path), database, "native.add_effect_emitter",
        {"asset_id": effect.asset_id, "name": "Time Rings", "spawn_rate": 24.0},
    )["result"]
    emitter_id = emitter["id"]
    module_id = emitter["modules"][0]["id"]
    renderer_id = emitter["renderers"][0]["id"]

    changed = execute_native_editor_operation(
        str(tmp_path), database, "native.set_effect_emitter_property",
        {"asset_id": effect.asset_id, "emitter_id": emitter_id, "property_name": "capacity", "value": 2048},
    )["result"]
    assert changed["capacity"] == 2048
    inputs = execute_native_editor_operation(
        str(tmp_path), database, "native.set_effect_module_input",
        {"asset_id": effect.asset_id, "emitter_id": emitter_id, "module_id": module_id,
         "input_name": "lifetime", "value": 2.5},
    )["result"]
    assert inputs["lifetime"] == 2.5
    renderer = execute_native_editor_operation(
        str(tmp_path), database, "native.set_effect_renderer_property",
        {"asset_id": effect.asset_id, "emitter_id": emitter_id, "renderer_id": renderer_id,
         "property_name": "blend_mode", "value": "alpha"},
    )["result"]
    assert renderer["blend_mode"] == "alpha"
    parameter = execute_native_editor_operation(
        str(tmp_path), database, "native.set_effect_user_parameter",
        {"asset_id": effect.asset_id, "parameter_name": "TimeScale", "value": 0.5},
    )["result"]
    assert parameter["parameters"]["TimeScale"] == 0.5
    assert execute_native_editor_operation(
        str(tmp_path), database, "native.effect_module_inputs",
        {"asset_id": effect.asset_id, "emitter_id": emitter_id, "module_id": module_id},
    )["result"]["lifetime"] == 2.5
    assert execute_native_editor_operation(
        str(tmp_path), database, "native.delete_effect_emitter",
        {"asset_id": effect.asset_id, "emitter_id": emitter_id},
    )["result"] is True


def test_native_gameplay_prompt_operations_cover_components_graph_specs_replication_and_actions(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    gameplay_class = TCEditorAPI(tmp_path, database=database).create_gameplay_class("PromptActor")

    component = execute_native_editor_operation(
        str(tmp_path), database, "native.add_gameplay_component",
        {"asset_id": gameplay_class.asset_id, "name": "Ability Manager", "component_type": "gameplay_component"},
    )["result"]
    assert component["id"] == "Ability_Manager"
    graph = execute_native_editor_operation(
        str(tmp_path), database, "native.apply_gameplay_graph_spec",
        {"asset_id": gameplay_class.asset_id,
         "graph": {"entry_event": "On Begin Play", "nodes": [], "connections": []}},
    )["result"]
    assert graph["entry_event"] == "On Begin Play"
    replication = execute_native_editor_operation(
        str(tmp_path), database, "native.configure_gameplay_replication",
        {"asset_id": gameplay_class.asset_id, "values_to_set": {"enabled": True, "authority": "server"}},
    )["result"]
    assert replication["authority"] == "server"

    catalog = execute_native_editor_operation(
        str(tmp_path), database, "native.gameplay_graph_operation_catalog", {"query": "variable"},
    )["result"]
    assert {row["operation"] for row in catalog} >= {"variable.set", "variable.add"}
    described = execute_native_editor_operation(
        str(tmp_path), database, "native.describe_gameplay_graph_operation", {"operation": "variable.set"},
    )["result"]
    assert described["available"] is True
    assert execute_native_editor_operation(
        str(tmp_path), database, "native.gameplay_compile_errors", {"asset_id": gameplay_class.asset_id},
    )["result"] == []


def test_native_procedural_audio_prompt_operations_create_validated_sound_graphs(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    sine = execute_native_editor_operation(
        str(tmp_path), database, "native.create_sine_tone_source",
        {"name": "A440", "frequency_hz": 440.0, "duration_seconds": 2.0},
    )
    assert sine["verified"] is True
    api = TCEditorAPI(tmp_path, database=database)
    sine_properties = api.properties(sine["affected_asset_id"])
    assert sine_properties["graph"]["nodes"][0]["parameters"]["frequency_hz"] == 440.0

    authored = execute_native_editor_operation(
        str(tmp_path), database, "native.create_sound_source_from_spec",
        {"name": "NoiseHit", "spec": {"graph": {
            "nodes": [
                {"id": "noise", "type": "noise", "parameters": {"color": "pink"}},
                {"id": "output", "type": "output", "parameters": {}},
            ],
            "connections": [{"source": "noise", "target": "output"}],
        }}},
    )
    assert authored["verified"] is True


def test_native_motion_matching_prompt_operations_cover_schema_database_membership_and_tags(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    skeleton = api.create_skeleton("MotionSkeleton", bones=[{"name": "root"}, {"name": "foot_l", "parent": "root"}])
    idle = api.create_animation_clip("Idle", skeleton_id=skeleton.asset_id)
    run = api.create_animation_clip("Run", skeleton_id=skeleton.asset_id)

    schema = execute_native_editor_operation(
        str(tmp_path), database, "native.create_motion_matching_schema",
        {"name": "HeroMotionSchema", "skeleton_asset_id": skeleton.asset_id},
    )
    assert schema["verified"] is True
    schema_id = schema["affected_asset_id"]
    channel = execute_native_editor_operation(
        str(tmp_path), database, "native.add_motion_matching_schema_channel",
        {"asset_id": schema_id, "channel_type": "bone_position", "bone_name": "foot_l", "weight": 1.5},
    )["result"]
    assert channel["id"] == "bone_position_foot_l"

    motion_db = execute_native_editor_operation(
        str(tmp_path), database, "native.create_motion_matching_database",
        {"name": "HeroMotionDB", "skeleton_asset_id": skeleton.asset_id,
         "animation_asset_ids": [idle.asset_id], "schema_asset_id": schema_id},
    )
    assert motion_db["verified"] is True
    database_id = motion_db["affected_asset_id"]
    execute_native_editor_operation(
        str(tmp_path), database, "native.add_motion_matching_animation",
        {"asset_id": database_id, "animation_asset_id": run.asset_id},
    )
    execute_native_editor_operation(
        str(tmp_path), database, "native.add_motion_matching_state_animations",
        {"asset_id": database_id, "animation_asset_ids": [idle.asset_id, run.asset_id], "state_tag": "grounded"},
    )
    execute_native_editor_operation(
        str(tmp_path), database, "native.set_motion_matching_database_property",
        {"asset_id": database_id, "property_name": "sample_rate", "value": 60.0},
    )
    inspected = execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_motion_matching_database", {"asset_id": database_id},
    )["result"]
    assert inspected["valid"] is True
    assert inspected["properties"]["sample_rate"] == 60.0
    assert inspected["properties"]["state_tags"]["grounded"] == [idle.asset_id, run.asset_id]

    removed = execute_native_editor_operation(
        str(tmp_path), database, "native.remove_motion_matching_animation",
        {"asset_id": database_id, "animation_asset_id": idle.asset_id},
    )["result"]
    assert removed["removed"] is True
    assert idle.asset_id not in api.get_animation_production_asset(database_id)["state_tags"]["grounded"]


def test_native_gameplay_feature_prompt_operations_create_integrate_and_validate_stamina(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    ability = execute_native_editor_operation(
        str(tmp_path), database, "native.create_gameplay_ability",
        {"ability_name": "TemporalDash", "activation_tags": ["ability.time"]},
    )
    assert ability["verified"] is True
    assert database.asset(ability["affected_asset_id"]).asset_type == "tc.gameplay_ability"

    component = execute_native_editor_operation(
        str(tmp_path), database, "native.create_stamina_component",
        {"name": "HeroStamina", "maximum": 125.0},
    )
    assert component["verified"] is True
    character = TCEditorAPI(tmp_path, database=database).create_gameplay_class("StaminaHero", class_kind="character")
    integrated = execute_native_editor_operation(
        str(tmp_path), database, "native.integrate_stamina_character",
        {"asset_id": character.asset_id, "component_asset_id": component["affected_asset_id"]},
    )
    assert integrated["verified"] is True
    validation = execute_native_editor_operation(
        str(tmp_path), database, "native.validate_stamina_feature",
        {"asset_id": character.asset_id, "component_asset_id": component["affected_asset_id"]},
    )["result"]
    assert validation["valid"] is True
    assert all(validation["assertions"].values())

    prototype = execute_native_editor_operation(
        str(tmp_path), database, "native.prototype_gameplay_from_template",
        {"template": "stamina_character", "name": "TemplateHero"},
    )
    assert prototype["verified"] is True
    prototype_validation = execute_native_editor_operation(
        str(tmp_path), database, "native.validate_stamina_feature",
        {"asset_id": prototype["affected_asset_id"]},
    )["result"]
    assert prototype_validation["valid"] is True


def test_native_project_context_prompt_operations_find_rename_debug_snapshot_and_logs(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    gameplay_class = api.create_gameplay_class(
        "ReferenceActor", variables=[{"name": "OldSymbol", "type": "float", "default": 1.0, "replication": "local"}],
    )
    references = execute_native_editor_operation(
        str(tmp_path), database, "native.find_project_references", {"target_name": "OldSymbol"},
    )["result"]
    assert references[0]["asset_id"] == gameplay_class.asset_id

    renamed = execute_native_editor_operation(
        str(tmp_path), database, "native.rename_project_symbol",
        {"old_name": "OldSymbol", "new_name": "NewSymbol"},
    )["result"]
    assert renamed["replacement_count"] >= 1
    assert api.gameplay_classes.properties(gameplay_class.asset_id)["variables"][0]["name"] == "NewSymbol"

    debug = execute_native_editor_operation(
        str(tmp_path), database, "native.debug_project", {},
    )["result"]
    assert debug["errors"] == 0
    snapshot = execute_native_editor_operation(
        str(tmp_path), database, "native.project_snapshot", {},
    )["result"]
    assert snapshot["asset_count"] == 1
    assert snapshot["assets"][0]["asset_id"] == gameplay_class.asset_id

    logs = tmp_path / ".tech_connector" / "logs"; logs.mkdir(parents=True)
    (logs / "runtime.log").write_text("Info: started\nError: simulated qualification failure\n", encoding="utf-8")
    errors = execute_native_editor_operation(
        str(tmp_path), database, "native.read_project_log_errors", {},
    )["result"]
    assert errors["error_count"] == 1
    assert "simulated qualification failure" in errors["errors"][0]["text"]


def test_native_level_context_prompts_select_collide_and_place_editable_effects(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    level = api.create_asset("tc.level", "PromptLevel")
    effect = api.create_effect_system("CharacterTimeFX", preset="sparks")

    placed = execute_native_editor_operation(
        str(tmp_path), database, "native.add_effect_to_level",
        {"level_asset_id": level.asset_id, "effect_asset_id": effect.asset_id,
         "location": [10.0, 20.0, 30.0], "name": "Time Field"},
    )["result"]
    actor_id = placed["actor_ids"][0]
    assert api.level_actors(level.asset_id)[0]["transform"]["position"] == [10.0, 20.0, 30.0]

    selected = execute_native_editor_operation(
        str(tmp_path), database, "native.set_selected_level_actors",
        {"level_asset_id": level.asset_id, "actor_ids": [actor_id]},
    )["result"]
    assert selected["changed_count"] == 1
    readback = execute_native_editor_operation(
        str(tmp_path), database, "native.selected_level_actors",
        {"level_asset_id": level.asset_id},
    )["result"]
    assert readback[0]["entity_id"] == actor_id

    resolved = api.resolve_level_actor(level.asset_id, "Time Field")
    assert resolved["entity_id"] == actor_id

    collision = execute_native_editor_operation(
        str(tmp_path), database, "native.set_level_actor_collision_profile",
        {"level_asset_id": level.asset_id, "actor_ids": [actor_id], "profile_name": "OverlapAll"},
    )["result"]
    assert collision["profile_name"] == "OverlapAll"
    attached = execute_native_editor_operation(
        str(tmp_path), database, "native.attach_effect_to_level_actors",
        {"level_asset_id": level.asset_id, "actor_ids": [actor_id], "effect_asset_id": effect.asset_id,
         "component_name": "Aura", "socket_name": "root", "parameters": {"TimeScale": 0.5}},
    )["result"]
    assert len(attached["component_ids"]) == 1
    components = api.level_actors(level.asset_id)[0]["components"]
    aura = next(row for row in components if row.get("name") == "Aura")
    assert aura["effect_asset_id"] == effect.asset_id
    assert aura["parameters"]["TimeScale"] == 0.5


def test_native_validation_world_creates_isolated_level_with_actor_and_test_evidence(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)

    result = api.create_validation_world(
        "AbilityValidation",
        spawn_actors=[{"actor_type": "empty", "name": "AbilityTarget", "location": [10, 20, 30]}],
        test_steps=["Activate the time ability", {"instruction": "Verify cooldown", "expected": "ready"}],
    )

    assert result["status"] == "created"
    assert len(result["actors"]) == 1
    assert result["actors"][0]["name"] == "AbilityTarget"
    assert result["actors"][0]["transform"]["position"] == [10.0, 20.0, 30.0]
    assert result["test_steps"][0] == {"instruction": "Activate the time ability"}
    assert result["test_steps"][1]["expected"] == "ready"


def test_native_level_actor_placement_and_snapped_multi_transform_are_shared_prompt_operations(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    level = api.create_asset("tc.level", "ViewportLevel")

    first_receipt = execute_native_editor_operation(
        str(tmp_path), database, "native.create_level_actor",
        {"level_asset_id": level.asset_id, "actor_type": "point_light", "name": "Key",
         "location": [13.0, 24.0, 38.0], "placement_snap": 10.0},
    )
    first_id = first_receipt["result"]["actor_ids"][0]
    second_id = api.create_level_actor(
        level.asset_id, "camera", name="Camera", location=[3.0, 7.0, 0.0],
        select_created=False,
    )["actor_ids"][0]
    assert first_receipt["affected_asset_id"] == level.asset_id
    assert first_receipt["undo_available"] is True
    assert first_receipt["result"]["actor"]["transform"]["position"] == [10.0, 20.0, 40.0]
    assert api.selected_level_actors(level.asset_id)[0]["entity_id"] == first_id

    transformed = execute_native_editor_operation(
        str(tmp_path), database, "native.transform_level_actors",
        {"level_asset_id": level.asset_id, "actor_ids": [first_id, second_id],
         "translation": [6.0, 6.0, 0.0], "rotation": [12.0, 0.0, 0.0],
         "scale_multiplier": [1.13, 1.0, 1.0], "translation_snap": 10.0,
         "rotation_snap": 15.0, "scale_snap": 0.25, "snap_mode": "increment"},
    )
    by_id = {row["entity_id"]: row for row in api.level_actors(level.asset_id)}
    assert transformed["result"]["changed_count"] == 2
    assert by_id[first_id]["transform"] == {
        "position": [20.0, 30.0, 40.0], "rotation": [15.0, 0.0, 0.0],
        "scale": [1.25, 1.0, 1.0],
    }
    assert by_id[second_id]["transform"]["position"] == [13.0, 17.0, 0.0]

    execute_native_editor_operation(
        str(tmp_path), database, "native.undo_last_editor_operation",
        {"undo_token": transformed["undo_token"]},
    )
    restored = {row["entity_id"]: row for row in api.level_actors(level.asset_id)}
    assert restored[first_id]["transform"]["position"] == [10.0, 20.0, 40.0]
    assert restored[second_id]["transform"]["position"] == [3.0, 7.0, 0.0]


def test_native_level_grid_snap_rounds_final_world_position(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    level = api.create_asset("tc.level", "GridLevel")
    actor_id = api.create_level_actor(
        level.asset_id, location=[13.0, 27.0, 0.0], select_created=False,
    )["actor_ids"][0]
    api.transform_level_actors(
        level.asset_id, [actor_id], translation=[2.0, 2.0, 0.0],
        translation_snap=10.0, snap_mode="grid",
    )
    actor = api.level_actors(level.asset_id)[0]
    assert actor["transform"]["position"] == [20.0, 30.0, 0.0]


def test_native_asset_array_reference_prompts_preserve_identity_and_dependencies(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    collection = api.create_asset("tc.data", "AbilityCollection", properties={"ability_ids": []})
    first = api.create_asset("tc.data", "TimeStop")
    second = api.create_asset("tc.data", "TimeDash")

    execute_native_editor_operation(
        str(tmp_path), database, "native.add_asset_array_reference",
        {"asset_id": collection.asset_id, "property_name": "ability_ids", "referenced_asset_id": first.asset_id},
    )
    added = execute_native_editor_operation(
        str(tmp_path), database, "native.add_asset_array_reference",
        {"asset_id": collection.asset_id, "property_name": "ability_ids", "referenced_asset_id": second.asset_id},
    )["result"]
    assert added["values"] == [first.asset_id, second.asset_id]
    assert set(database.dependency_edges(collection.asset_id)) == {
        (first.asset_id, "property:ability_ids"), (second.asset_id, "property:ability_ids"),
    }

    removed = execute_native_editor_operation(
        str(tmp_path), database, "native.remove_asset_array_reference",
        {"asset_id": collection.asset_id, "property_name": "ability_ids", "referenced_asset_id": first.asset_id},
    )["result"]
    assert removed["values"] == [second.asset_id]
    assert database.dependency_edges(collection.asset_id) == ((second.asset_id, "property:ability_ids"),)


def test_native_sequence_camera_cut_prompt_authors_bindings_tracks_keys_and_validation(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    sequence = api.create_level_sequence("TimeAbilityTrailer", duration_frames=30)
    closeup = api.create_asset("tc.cinematic_camera", "CloseupCamera")
    wide = api.create_asset("tc.cinematic_camera", "WideCamera")

    authored = execute_native_editor_operation(
        str(tmp_path), database, "native.author_sequence_camera_cuts",
        {"asset_id": sequence.asset_id, "cameras": [
            {"name": "Closeup", "camera_asset_id": closeup.asset_id, "start_frame": 0, "end_frame": 24,
             "transform_keys": [{"channel": "translation.x", "frame": 0, "value": 0.0},
                                {"channel": "translation.x", "frame": 23, "value": 100.0}]},
            {"name": "Wide", "camera_asset_id": wide.asset_id, "start_frame": 24, "end_frame": 60},
        ]},
    )["result"]
    assert len(authored["bindings"]) == 2
    assert [(row["start_frame"], row["end_frame"]) for row in authored["sections"]] == [(0, 24), (24, 60)]
    assert authored["playback_range"]["end"] == 60
    assert not [row for row in authored["validation"] if row["severity"] == "error"]
    values = api.get_level_sequence(sequence.asset_id)
    cuts = next(track for track in values["tracks"] if track["type"] == "camera_cut")
    assert {row["asset_id"] for row in cuts["sections"]} == {row["id"] for row in values["bindings"]}
    assert not [issue for issue in api.validate_level_sequence(sequence.asset_id) if issue.severity == "error"]


def test_native_level_sequence_interchange_preflights_and_imports_without_partial_writes(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    document = {
        "level_sequences": [{
            "name": "PromptDrivenTrailer",
            "display_rate": 24,
            "playback_start": 12,
            "playback_end": 132,
            "tracks": [{"id": "track_camera", "name": "Camera", "type": "camera_cut", "sections": []}],
        }]
    }

    preflight = api.preflight_level_sequence_interchange(document)
    assert preflight["valid"] is True
    assert preflight["sequence_count"] == 1
    assert database.list_assets() == []

    imported = api.import_level_sequence_interchange(document)
    assert imported["status"] == "created"
    assert len(imported["asset_ids"]) == 1
    values = api.get_level_sequence(imported["asset_ids"][0])
    assert values["display_rate"] == {"numerator": 24, "denominator": 1}
    assert values["playback_range"] == {"start": 12, "end": 132}
    assert values["tracks"][0]["type"] == "camera_cut"
    assert values["source_extensions"][0]["engine"] == "unreal"

    invalid = {"name": "Broken", "display_rate": 0, "playback_start": 30, "playback_end": 30}
    before = database.list_assets()
    rejected = api.preflight_level_sequence_interchange(invalid)
    assert rejected["valid"] is False
    try:
        api.import_level_sequence_interchange(invalid)
    except ValueError as error:
        assert "preflight failed" in str(error)
    else:
        raise AssertionError("Invalid interchange should fail before creating an asset")
    assert database.list_assets() == before


def test_native_level_sequence_retry_imports_only_previously_failed_rows(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    document = {"level_sequences": [
        {"id": "shot_a", "name": "ShotA", "display_rate": 30, "playback_end": 60},
        {"id": "shot_b", "name": "ShotB", "display_rate": 30, "playback_end": 90},
    ]}

    result = api.retry_failed_level_sequence_interchange(
        document, {"failed": [{"id": "shot_b", "error": "source unavailable"}]},
    )

    assert result["status"] == "retried"
    assert result["retried_ids"] == ["shot_b"]
    assets = database.list_assets()
    assert len(assets) == 1
    assert assets[0].source_path.name.casefold().startswith("shotb")


def test_native_imported_animation_pipeline_inspects_retargets_only_mismatches_and_reports(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    source_skeleton = api.create_skeleton("SourceSkeleton", bones=[{"name": "root"}])
    target_skeleton = api.create_skeleton("TargetSkeleton", bones=[{"name": "root"}])
    compatible = api.create_animation_clip(
        "TargetIdle", skeleton_id=target_skeleton.asset_id, duration_seconds=2.0, sample_rate=30.0,
    )
    incompatible = api.create_animation_clip(
        "SourceDash", skeleton_id=source_skeleton.asset_id, duration_seconds=1.5, sample_rate=60.0,
    )

    inspected = execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_imported_animation_pipeline",
        {"imported_asset_ids": [compatible.asset_id, incompatible.asset_id],
         "target_skeleton_id": target_skeleton.asset_id},
    )["result"]
    assert inspected["compatible_count"] == 1
    assert inspected["retarget_required_count"] == 1
    assert next(row for row in inspected["assets"] if row["asset_id"] == incompatible.asset_id)["frame_count"] == 90

    retargeted = execute_native_editor_operation(
        str(tmp_path), database, "native.retarget_imported_animations_if_needed",
        {"compatibility_report": inspected},
    )["result"]
    assert retargeted["preserved_asset_ids"] == [compatible.asset_id]
    assert len(retargeted["created_asset_ids"]) == 1
    created_id = retargeted["created_asset_ids"][0]
    created_values = api.animation_properties(created_id)
    assert created_values["skeleton_id"] == target_skeleton.asset_id
    assert created_values["source"]["retargeted_from_asset_id"] == incompatible.asset_id

    controller = api.create_animation_controller("TargetController", skeleton_id=target_skeleton.asset_id)
    report = execute_native_editor_operation(
        str(tmp_path), database, "native.report_animation_pipeline_assets",
        {"imported_asset_ids": [compatible.asset_id, incompatible.asset_id],
         "animation_asset_ids": retargeted["animation_asset_ids"],
         "target_skeleton_id": target_skeleton.asset_id,
         "target_animation_controller_id": controller.asset_id},
    )["result"]
    assert report["missing_asset_ids"] == []
    assert report["saved_count"] == report["asset_count"]
    assert report["controller_skeleton_id"] == target_skeleton.asset_id


def test_native_animation_target_resolution_links_mesh_skeleton_and_controller(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    skeleton = api.create_skeleton("HeroSkeleton", bones=[{"name": "root"}])
    mesh = api.create_skeletal_mesh_asset("HeroMesh", skeleton_id=skeleton.asset_id, bones=["root"])
    controller = api.create_animation_controller("HeroController", skeleton_id=skeleton.asset_id)

    result = api.resolve_animation_target("HeroMesh")

    assert result["skeletal_mesh_id"] == mesh.asset_id
    assert result["skeleton_id"] == skeleton.asset_id
    assert result["animation_controller_id"] == controller.asset_id


def test_native_behavior_tree_prompts_author_wait_and_blackboard_task_graphs(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    tree = api.create_gameplay_system_asset("tc.behavior_tree", "GuardBehavior")
    blackboard = api.create_gameplay_system_asset(
        "tc.blackboard", "GuardBlackboard",
        properties={"keys": [{"name": "PatrolTarget", "type": "vector", "default": [0, 0, 0]}]},
    )

    waits = execute_native_editor_operation(
        str(tmp_path), database, "native.author_behavior_wait_graph",
        {"asset_id": tree.asset_id, "composite_type": "selector", "wait_seconds": [0.25, 1.5]},
    )["result"]
    assert waits["nodes"][0]["kind"] == "selector"
    assert [row["seconds"] for row in waits["nodes"][1:]] == [0.25, 1.5]

    tasks = execute_native_editor_operation(
        str(tmp_path), database, "native.author_behavior_task_graph",
        {"asset_id": tree.asset_id, "blackboard_asset_id": blackboard.asset_id,
         "composite_type": "sequence", "tasks": [
             {"kind": "move_to", "blackboard_key": "PatrolTarget", "acceptance_radius": 75.0},
             {"kind": "wait", "seconds": 2.0},
         ]},
    )["result"]
    assert tasks["nodes"][0]["children"] == ["task_1", "task_2"]
    assert tasks["nodes"][1]["blackboard_key"] == "PatrolTarget"
    assert tasks["blackboard_asset_id"] == blackboard.asset_id
    assert not [row for row in tasks["validation"] if row["severity"] == "error"]
    assert database.dependency_edges(tree.asset_id) == ((blackboard.asset_id, "blackboard"),)


def test_native_network_and_runtime_prompts_observe_authority_peers_and_montages(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    character = api.create_gameplay_class(
        "NetworkHero", class_kind="character",
        variables=[{"name": "Health", "type": "float", "default": 100.0, "replication": "replicated"}],
    )
    api.gameplay_classes.update(character.asset_id, {
        "functions": [
            {"name": "ServerUseAbility", "authority": "server", "inputs": [], "outputs": []},
            {"name": "OnRep_Health", "authority": "any", "inputs": [], "outputs": []},
        ],
        "replication": {"mode": "replicated", "replicate_movement": True, "network_frequency": 30.0, "dormancy": "awake"},
    })
    authority = execute_native_editor_operation(
        str(tmp_path), database, "native.inspect_native_authority_flow",
        {"asset_id": character.asset_id, "required_variables": ["Health"],
         "required_server_functions": ["ServerUseAbility"], "required_onrep_functions": ["OnRep_Health"]},
    )["result"]
    assert authority["valid"] is True
    assert authority["replication"]["mode"] == "replicated"

    multiplayer = execute_native_editor_operation(
        str(tmp_path), database, "native.validate_native_multiplayer_play",
        {"asset_id": character.asset_id, "client_count": 2},
    )["result"]
    assert multiplayer["valid"] is True
    assert multiplayer["assertions"]["server_observed"] is True
    assert multiplayer["assertions"]["clients_observed"] is True

    skeleton = api.create_skeleton("MontageSkeleton", bones=[{"name": "root"}])
    clip = api.create_animation_clip("AbilityCast", skeleton_id=skeleton.asset_id, duration_seconds=1.25)
    montage = api.create_animation_production_asset(
        "tc.animation_montage", "AbilityMontage",
        properties={"skeleton_asset_id": skeleton.asset_id,
                    "segments": [{"clip_asset_id": clip.asset_id, "slot": "Ability"}], "sections": []},
    )
    controller = api.create_animation_controller("HeroAnimation", skeleton_id=skeleton.asset_id)
    observed = execute_native_editor_operation(
        str(tmp_path), database, "native.validate_native_character_montages",
        {"asset_id": character.asset_id, "montage_asset_ids": [montage.asset_id],
         "expected_animation_controller_id": controller.asset_id},
    )["result"]
    assert observed["valid"] is True
    assert observed["observations"][0]["played"] is True
    assert observed["observations"][0]["timeline_observations"][0]["active"] is True


def test_native_editor_navigation_prompts_queue_verified_live_workspace_handoffs(tmp_path):
    from tech_connector.game_engine.integration.editor_navigation_request_service import EditorNavigationRequestService

    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    level = api.create_asset("tc.level", "NavigationLevel")
    gameplay_class = api.create_gameplay_class("NavigationHero")
    api.gameplay_classes.update(gameplay_class.asset_id, {
        "functions": [{"name": "UseTimeAbility", "authority": "any", "inputs": [], "outputs": []}],
    })

    for operation, arguments in (
        ("native.open_native_asset", {"asset_id": gameplay_class.asset_id}),
        ("native.load_native_level", {"asset_id": level.asset_id}),
        ("native.open_native_content_browser", {"folder_path": "Assets/Gameplay"}),
        ("native.open_native_window", {"window_name": "Output Log"}),
        ("native.open_native_graph", {"asset_id": gameplay_class.asset_id, "graph_name": "Event Graph"}),
        ("native.open_native_function", {"asset_id": gameplay_class.asset_id, "function_name": "UseTimeAbility"}),
    ):
        result = execute_native_editor_operation(str(tmp_path), database, operation, arguments)
        assert result["verified"] is True
        assert result["result"]["request_id"].startswith("nav-")

    requests = EditorNavigationRequestService(tmp_path).claim()
    assert [row["action"] for row in requests] == [
        "open_asset", "load_level", "open_content_browser", "open_window", "open_graph", "open_function",
    ]
    assert EditorNavigationRequestService(tmp_path).claim() == ()


def test_native_navigation_bounds_prompt_places_validated_level_volume(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    level = api.create_asset("tc.level", "NavBoundsLevel")
    result = execute_native_editor_operation(
        str(tmp_path), database, "native.add_level_navigation_bounds",
        {"level_asset_id": level.asset_id, "location": [100.0, 200.0, 0.0], "extent": [500.0, 600.0, 250.0]},
    )["result"]
    assert result["changed_count"] == 1
    actor = api.level_actors(level.asset_id)[0]
    bounds = next(row for row in actor["components"] if row.get("type") == "navigation_bounds")
    assert bounds["extent"] == [500.0, 600.0, 250.0]


def test_semantic_material_prompts_create_verified_native_graphs(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)

    pbr = api.create_parameterized_pbr_material(
        "PromptPBR", base_color=[0.1, 0.2, 0.3], roughness=0.35, metallic=0.75,
    )
    assert pbr["verified"] is True
    assert pbr["statistics"]["node_count"] == 4
    assert pbr["properties"]["metalness"] == 0.75
    assert api.validate_material(pbr["asset_id"]) == []

    authored = api.create_material_from_spec(
        "PromptGraph",
        [{"id": "color", "expression_class": "MaterialExpressionVectorParameter",
          "properties": {"parameter_name": "Tint", "default_value": [1, 0, 0, 1]}}],
        outputs=[{"source": "color", "material_property": "MP_BASE_COLOR"}],
    )
    assert authored["verified"] is True
    assert authored["properties"]["graph"]["connections"][0]["target_input"] == "base_color"


def test_semantic_input_prompts_create_actions_and_idempotent_bindings(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    input_map = api.create_asset("tc.input_map", "PlayerInput")
    api.set_properties(input_map.asset_id, {"contexts": ["Gameplay"], "actions": {}}, replace=True)

    action = api.create_input_action(input_map.asset_id, "Move", value_type="vector2d")
    assert action["created"] is True
    assert action["action"]["value_type"] == "axis2d"
    first = api.add_input_mapping(input_map.asset_id, "Move", "W", scale=1.0)
    duplicate = api.add_input_mapping(input_map.asset_id, "Move", "W", scale=1.0)
    assert first["created"] is True
    assert duplicate["created"] is False
    assert duplicate["mapping_count"] == 1
    assert api.input_map_audit(input_map.asset_id)["valid"] is True


def test_semantic_blueprint_prompts_add_events_and_imported_curve_variables(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    gameplay_class = api.create_gameplay_class("PromptCharacter", class_kind="character")

    events = api.add_gameplay_custom_events(gameplay_class.asset_id, ["StartAbility", "StopAbility"])
    repeated = api.add_gameplay_custom_events(gameplay_class.asset_id, ["StartAbility"])
    assert events["added"] == ["StartAbility", "StopAbility"]
    assert repeated["added"] == []
    imported = api.add_gameplay_import_variables(gameplay_class.asset_id, ["SpeedCurve", "TurnCurve"])
    assert imported["added"] == ["SpeedCurve", "TurnCurve"]
    resolved = api.resolve_gameplay_class(gameplay_class.asset_id)
    curves = {row["name"]: row for row in resolved["variables"]}
    assert curves["SpeedCurve"]["source"] == "imported_animation_curve"
    assert curves["TurnCurve"]["expose_to_cinematics"] is True
    assert api.gameplay_compile_errors(gameplay_class.asset_id) == ()
