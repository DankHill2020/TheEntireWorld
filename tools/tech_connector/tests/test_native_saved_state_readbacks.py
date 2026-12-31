"""Check automatic postconditions and read-only reconciliation on real Garden projects."""
import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.submission_recovery import reconcile


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    return open_editor_api(str(tmp_path / "test"))


def run(project, operation, **params):
    root = str(project.project_root)
    action = {"type": "execute_dcc", "id": "edit", "args": {"host": "tech_connector",
              "operation": "editor." + operation, "params": params}}
    plan = {"host_session_snapshot": {"host": "tech_connector", "project_dir": root},
            "actions": _direct_observations([action], "Author an asset")}
    context = engine.ExecutionContext(project_root=root, approved=True,
        policy={"submission_id": operation, "require_recoverable_writes": True})
    runner = engine.ActionExecutionEngine()
    result = runner.execute_plan(plan, context)
    if not result["acceptance"]["verified"]:
        errors = [(k, v.get("status"), v.get("result", {}).get("exception_message"), v.get("result", {}).get("stderr"),
                   v.get("result", {}).get("expected_outcomes")) for k, v in result.get("action_statuses", {}).items()]
        pytest.fail(str(errors) + str(result.get("validation", {}).get("errors")))

    def recover():
        return reconcile(runner, plan, context, operation)

    report = recover()
    assert report["status"] == "postconditions_observed", report
    assert not report["writes_dispatched"]
    return recover


@pytest.mark.parametrize("operation,params", [
    ("create_gameplay_ability", {"ability_name": "Sprint", "activation_tags": ["ready"], "blocked_tags": ["tired"]}),
    ("create_stamina_component", {"name": "Vitality", "maximum": 80.0, "sprint_cost_per_second": 19.0}),
    ("create_locomotion_controller", {"name": "Walker", "preset": "side_scroller", "movement_mode": "plane_2d"}),
    ("create_physics_constraint", {"name": "Wheel", "first_body": "A", "second_body": "B",
                                   "settings": {"stiffness": 0.75}}),
])
def test_saved_projection(project, operation, params):
    run(project, operation, **params)


@pytest.mark.parametrize("operation", ["create_source_reference", "create_source_dependency_manifest",
                                       "create_source_variant_set", "create_dcc_publish_package"])
def test_fixed_destination(project, operation, tmp_path):
    source = tmp_path / "source.ma"
    source.write_text("//Maya ASCII\n", encoding="utf-8")
    target = project.ingest_source_asset(source, type_id="tc.dcc_scene", provider="maya").asset_id
    params = {
        "create_source_reference": dict(target_source_asset_id=target, namespace="prop", overrides={"lod": 1}),
        "create_source_dependency_manifest": dict(root_asset_ids=[target], notes="Test"),
        "create_source_variant_set": dict(source_asset_id=target, variants=[{"name": "Hi", "asset_id": target}]),
        "create_dcc_publish_package": dict(root_asset_ids=[target], version="1.2.3"),
    }[operation]
    recover = run(project, operation, name="Publish", **params)
    created = next(record for record in project.database.list_assets() if record.asset_id != target)
    project.database.set_dependencies(created.asset_id, [])
    assert recover()["status"] == "reconciliation_required"


def test_chain_and_mapping(project):
    bones = [{"name": "root"}, {"name": "elbow", "parent": "root"}]
    rig = project.create_skeleton("Rig", bones=bones)
    first, second = (project.create_ik_rig(name, skeleton_id=rig.asset_id, bones=bones).asset_id
                     for name in ("First", "Second"))
    chain = {"chain_name": "Arm", "start_bone": "root", "end_bone": "elbow"}
    run(project, "add_ik_chain", asset_id=first, **chain)
    project.add_ik_chain(second, **chain)
    run(project, "create_ik_retargeter", name="Transfer", source_ik_rig_id=first, target_ik_rig_id=second)
    actor = next(row for row in project.database.list_assets() if row.asset_type == "tc.ik_retargeter")
    run(project, "set_ik_chain_mapping", asset_id=actor.asset_id, source_chain="Arm", target_chain="Arm", weight=0.75)


def test_sequence(project):
    asset_id = project.create_level_sequence("Film").asset_id
    run(project, "add_sequence_folder", asset_id=asset_id, name="Cuts")
    folder = project.properties(asset_id)["folders"][0]["id"]
    run(project, "add_sequence_track", asset_id=asset_id, track_type="transform", name="Pan", parent_id=folder)
    track_id = project.properties(asset_id)["tracks"][0]["id"]
    run(project, "add_sequence_section", asset_id=asset_id, name="First", track_id=track_id, start_frame=2, end_frame=10)


def test_emitter(project):
    asset_id = project.create_effect_system("Fire").asset_id
    run(project, "add_effect_emitter", asset_id=asset_id, name="Ash", spawn_rate=40.0)


def test_groom(project):
    asset_id = project.create_groom("Hair", groups=[{"name": "Fringe", "curve_count": 12, "guide_count": 3, "point_count": 96}]).asset_id
    run(project, "configure_groom_simulation", asset_id=asset_id, group_name="Fringe", damping=0.2)


def test_cloth(project):
    mesh = project.create_asset("tc.skeletal_mesh", "Body")
    skin = project.create_asset("tc.skin_binding", "Skin")
    asset_id = project.create_cloth("Hood", source_mesh_id=mesh.asset_id, skin_binding_id=skin.asset_id).asset_id
    run(project, "set_cloth_map", asset_id=asset_id, map_name="pin", values=[0.0, 0.5, 1.0])


def test_skeletal_mesh_links(project):
    rig = project.create_skeleton("Biped", bones=[{"name": "root"}])
    mesh = project.create_skeletal_mesh_asset("Body", skeleton_id=rig.asset_id)
    binding = project.create_asset("tc.skin_binding", "Skin")
    profile = project.create_geometry_optimization_profile("Distance")
    run(project, "assign_skin_binding", skeletal_mesh_id=mesh.asset_id, skin_binding_id=binding.asset_id)
    run(project, "assign_geometry_optimization_profile", skeletal_mesh_id=mesh.asset_id, profile_id=profile.asset_id)


def test_controls(project):
    actor = project.create_gameplay_class("Launcher")
    run(project, "configure_gameplay_replication", asset_id=actor.asset_id, values_to_set={"network_frequency": 10.0})
    profile = project.create_combat_damage_profile("Rules")
    run(project, "set_combat_gore_mode", profile_asset_id=profile.asset_id, gore_mode="reduced")


@pytest.mark.parametrize("kind,extension,operation", [
    ("tc.audio_clip", ".wav", "set_audio_clip_settings"),
    ("tc.texture", ".png", "set_texture_import_settings"),
])
def test_persisted_import_settings(project, kind, extension, operation):
    path = project.project_root / "Assets" / ("Source" + extension)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(range(256)))
    record = project.database.register_asset(path, kind)
    recover = run(project, operation, asset_id=record.asset_id, values={"compression": "lossless"})
    sidecar = path.with_name(path.name + ".tcmeta")
    sidecar.write_bytes(sidecar.read_bytes().replace(b"lossless", b"lossy"))
    assert recover()["status"] == "reconciliation_required"


def test_detached_calculations_do_not_open_project_or_authorize_edits(tmp_path):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.services import engine_editor_operation_service as service

    root = tmp_path / "not-created"
    registry = service.editor_operation_registry()
    for method in service._DETACHED_CALCULATIONS:
        assert isinstance(vars(TCEditorAPI)[method], staticmethod)
        descriptor = registry["editor." + method]
        assert descriptor.context_read_safe and not descriptor.mutates_project
    for method in ("build_default_character_native_cache", "apply_animation_assist", "undo_animation_assist"):
        assert registry["editor." + method].mutates_project
    section = service.call_sequence_section(project_root=root, name="Reveal", start_frame=1, end_frame=9)
    assert (section["name"], section["start_frame"], section["end_frame"]) == ("Reveal", 1, 9)
    assert not root.exists()


def test_catalog_reads_do_not_initialize_the_project_or_run_graph_actions(tmp_path, monkeypatch):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.runtime import graph_execution_service as graphs
    from tech_connector.services import engine_editor_operation_service as service

    def unexpected_call(*args, **kwargs):
        pytest.fail("Catalog queries must not open the editor or execute a graph action")

    monkeypatch.setattr(TCEditorAPI, "__init__", unexpected_call)
    monkeypatch.setattr(graphs, "_request_save", unexpected_call)
    root = tmp_path / "unopened"
    registry = service.editor_operation_registry()

    def read(method, **arguments):
        descriptor = registry["editor." + method]
        assert descriptor.context_read_safe and not descriptor.mutates_project
        return getattr(service, "call_" + method)(project_root=root, **arguments)

    assert "clear_coat" in read("material_presets")
    assert read("shader_backend_capabilities")["portable_ir"] is True
    assert read("available_game_templates")
    assert read("available_game_quality_profiles")
    assert read("audit_game_template_parity")["families"]
    assert "openxr" in read("get_device_template_target_contract")["targets"]
    assert read("bundled_temporal_animation_model")["manifest"]["qualified"] is True
    catalog = read("gameplay_graph_operation_catalog", query="SAVE.WRITE")
    assert [entry["operation"] for entry in catalog] == ["save.write"]
    for method in ("describe_gameplay_graph_operation", "probe_gameplay_graph_operation"):
        assert read(method, operation="save.write")["available"] is True
        assert read(method, operation="unknown.unregistered")["available"] is False
    for method in ("gpu_compute_capabilities", "train_temporal_animation_assistant", "release_update_decision"):
        assert not registry["editor." + method].context_read_safe
    assert not root.exists()


def test_read_only_asset_lookup_cannot_register_changes(project, monkeypatch):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.services import engine_editor_operation_service as service

    root = project.project_root
    registry = service.editor_operation_registry()
    for method in service._PROJECT_INSPECTORS:
        descriptor = registry["editor." + method]
        assert descriptor.context_read_safe and not descriptor.mutates_project
    before = project.create_skeleton("Arm", bones=[{"name": "elbow"}])
    asset = project.database.asset(before.asset_id)
    assert "elbow" in str(service.call_inspect_bone_hierarchy(project_root=root, asset_id=asset.asset_id))

    def bad_reader(self, asset_id):
        self.database.register_asset(asset.source_path, asset.asset_type, asset_id=asset_id)

    monkeypatch.setattr(TCEditorAPI, "inspect_bone_hierarchy", bad_reader)
    with pytest.raises(AttributeError, match="register_asset"):
        service.call_inspect_bone_hierarchy(project_root=root, asset_id=asset.asset_id)
    assert project.database.asset(asset.asset_id) == asset


def test_project_inspectors_use_stored_data_without_opening_a_writer(project, monkeypatch):
    import subprocess
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
    from tech_connector.services import engine_editor_operation_service as service

    root = project.project_root
    skeleton = project.create_skeleton("Bird", bones=[{"name": "pelvis"}])
    clip = project.create_animation_clip("Fly", skeleton_id=skeleton.asset_id, duration_seconds=1.75)
    actor = project.create_gameplay_class("Gull", class_kind="character")
    montage = project.create_animation_production_asset(
        "tc.animation_montage", "Flight",
        properties={"skeleton_asset_id": skeleton.asset_id,
                    "segments": [{"clip_asset_id": clip.asset_id, "slot": "Wing"}], "sections": []},
    )
    project.save_content_browser_collection("Wings", asset_ids=[clip.asset_id])
    registry = service.editor_operation_registry()

    def reject(*args, **kwargs):
        pytest.fail("Project inspection must not create a writer or launch an external tool")

    def files():
        # SQLite updates reader lock state in its shared-memory file.
        return {path: path.read_bytes() for path in root.rglob("*")
                if path.is_file() and path.name != "assets.sqlite3-shm"}

    def read(method, **arguments):
        descriptor = registry["editor." + method]
        assert descriptor.context_read_safe and not descriptor.mutates_project
        return getattr(service, "call_" + method)(project_root=root, **arguments)

    monkeypatch.setattr(AssetDatabase, "__init__", reject)
    monkeypatch.setattr(subprocess, "Popen", reject)
    with AssetDatabase.read_only_snapshot(project.database.database_path) as snapshot:
        # BEGIN is deferred until the first SELECT. Pin an actual WAL read before comparing files.
        assert snapshot.asset(clip.asset_id) is not None
        before = files()
        count = len(project.registry.all())
        assert read("capability_report")["asset_type_count"] == count
        assert read("competitive_readiness_report")["evidence"]["asset_type_count"] == count
        assert read("asset_conversion_coverage")["asset_type_count"] == count
        assert read("engine_conversion_coverage", provider="unity")["total_types"] == count
        assert read("content_browser_collections")[0]["name"] == "Wings"
        assert read("content_browser_reference_health")["valid_redirectors"] == 0
        assert read("content_browser_search_help")["fields"]
        assert read("procedural_operation_catalog")
        assert read("resolve_animation_target", target_hint="Bird")["skeleton_id"] == skeleton.asset_id
        assert read("inspect_imported_animation_pipeline", imported_asset_ids=[clip.asset_id],
                    target_skeleton_id=skeleton.asset_id)["compatible_count"] == 1
        report = read("report_animation_pipeline_assets", imported_asset_ids=[clip.asset_id],
                      animation_asset_ids=[clip.asset_id, "missing"])
        assert report["missing_asset_ids"] == ["missing"] and report["saved_count"] == 1
        timeline = read("validate_native_character_montages", asset_id=actor.asset_id,
                        montage_asset_ids=[montage.asset_id])
        assert timeline["observations"][0]["duration_seconds"] == 1.75
        for method in ("evaluate_template_playtests", "evaluate_combat_playtests"):
            report = read(method)
            assert report["status"] == "blocked" and not report["session_count"]
        assert files() == before

    for method in ("asset_source_control_status", "perforce_changelists", "inspect_native_play_character",
                   "native_play_status", "temporal_debug_query", "world_collaboration_snapshot",
                   "evaluate_animation_fx_human_reviews", "procedural_diagnostics"):
        assert not registry["editor." + method].context_read_safe


def test_animation_events_and_state_graph(project):
    clip = project.create_animation_clip("Stride", duration_seconds=4.0)
    run(project, "add_animation_event", asset_id=clip.asset_id, event_name="FootDown", timeline_ratio=0.25,
        payload={"foot": "left"})
    controller = project.create_animation_controller("Movement")
    run(project, "add_animation_state_machine", asset_id=controller.asset_id, name="Body")
    run(project, "add_animation_state", asset_id=controller.asset_id, state_name="Moving", layer_id="body",
        speed=0.85, loop=False, motion_asset_id=clip.asset_id)
    run(project, "add_animation_transition", asset_id=controller.asset_id, from_state="entry",
        to_state="moving", layer_id="body", duration=0.3)


def test_saved_component_and_executable_rig_node(project):
    actor = project.create_gameplay_class("Character")
    run(project, "add_gameplay_component", asset_id=actor.asset_id, name="Skills", component_type="gameplay_component",
        properties={"cooldown": 3.0})
    skeleton = project.create_skeleton("Skeleton", bones=[{"name": "root"}])
    rig = project.create_control_rig("Rig", skeleton_id=skeleton.asset_id)
    recover = run(project, "add_control_rig_element", asset_id=rig.asset_id, name="Root Control",
                  default_value=[0.0, 0.0, 0.0], color=[0.1, 0.2, 0.3])
    values = project.properties(rig.asset_id)
    graph = values["graph"]
    graph["nodes"] = [node for node in graph["nodes"] if node["id"] != "Root_Control"]
    project.set_properties(rig.asset_id, {"graph": graph})
    assert recover()["status"] == "reconciliation_required"


def test_physics_body_and_motion_channel(project):
    skeleton = project.create_skeleton("Skeleton", bones=[{"name": "root"}])
    physics = project.create_physics_asset("Body", skeleton_id=skeleton.asset_id)
    run(project, "add_physics_body", asset_id=physics.asset_id, bone_name="root", mass=4.0,
        collider={"radius": 0.2})
    schema = project.create_motion_matching_schema("Motion")
    run(project, "add_motion_matching_schema_channel", asset_id=schema.asset_id, channel_type="bone_position",
        bone_name="root", weight=1.75, settings={"axis": "x"})


def create_actor_pair(project):
    level = project.create_asset("tc.level", "Square").asset_id
    actors = [project.create_level_actor(level, "cube", name=name, location=[x, 1.0, 0.0])["actor_ids"][0]
              for x, name in enumerate(("First", "Second"))]
    return level, actors


def test_level_selection_and_visibility(project):
    level, ids = create_actor_pair(project)
    run(project, "set_selected_level_actors", level_asset_id=level, actor_ids=[ids[0]])
    run(project, "set_level_actor_visibility", level_asset_id=level, actor_ids=ids, visible=False)
    run(project, "isolate_level_actors", level_asset_id=level, actor_ids=[ids[1]])
    run(project, "show_all_level_actors", level_asset_id=level)
    recover = run(project, "set_level_actor_lock", level_asset_id=level, actor_ids=ids, locked=True)
    project.set_level_actor_lock(level, [ids[1]], False)
    assert recover()["status"] == "reconciliation_required"


def test_level_hierarchy_components_and_bookmarks(project):
    level, ids = create_actor_pair(project)
    run(project, "move_level_actors_to_folder", level_asset_id=level, actor_ids=ids, folder="Scenes/West")
    run(project, "parent_level_actors", level_asset_id=level, actor_ids=[ids[0]], parent_actor_id=ids[1])
    run(project, "set_level_actor_collision_profile", level_asset_id=level, actor_ids=ids, profile_name="BlockAll")
    actor = project.level_actors(level)[0]
    run(project, "reorder_level_actor_component", level_asset_id=level, actor_id=actor["entity_id"],
        component_id=actor["components"][2]["component_id"], new_index=1)
    run(project, "save_level_camera_bookmark", level_asset_id=level, slot=1,
        camera={"eye": [0, 3, 8], "target": [0, 0, 0], "up": [0, 1, 0]})


def test_level_assets_and_navigation(project):
    level, ids = create_actor_pair(project)
    run(project, "add_level_navigation_bounds", level_asset_id=level, name="Main", location=[0, 1, 2], extent=[10, 20, 50])
    effect = project.create_effect_system("Trail")
    run(project, "add_effect_to_level", level_asset_id=level, name="Mist", effect_asset_id=effect.asset_id,
        location=[1.0, 4.0, 7.0])
    run(project, "attach_effect_to_level_actors", level_asset_id=level, actor_ids=ids, socket_name="Frame",
        effect_asset_id=effect.asset_id, component_name="Steam", parameters={"density": 0.25})
    mesh = project.project_root / "Assets" / "Piece.obj"
    mesh.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="ascii")
    asset = project.database.register_asset(mesh, "tc.static_mesh")
    run(project, "set_level_actor_render_mesh", level_asset_id=level, actor_name="First", mesh_asset_id=asset.asset_id)


def test_native_transform_measurement_protects_unselected_actors(project, monkeypatch):
    from tech_connector.game_engine.assets.level_readback import expected_transform_state
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation

    level, ids = create_actor_pair(project)
    params = dict(level_asset_id=level, actor_ids=[ids[1]], translation=[2.5, 1.5, 0], translation_snap=2,
                  rotation=[10, 1, 4], rotation_snap=15, scale_multiplier=[0.1, 1.4, 1.7], scale_snap=0.5, snap_mode="grid")

    def inspect():
        return project.inspect_level_change(level, "transforms", actor_ids=[ids[1]])

    before = inspect()
    predicted = expected_transform_state(before, params)
    assert predicted["transforms"][ids[1]] == {
        "position": [4.0, 2.0, 0.0], "rotation": [15.0, 0.0, 0.0], "scale": [0.001, 1.5, 1.5]}
    original = type(project).transform_level_actors

    def collateral_edit(self, **kwargs):
        receipt = original(self, **kwargs)
        self.set_level_actor_visibility(level, [ids[0]], False)
        return receipt

    monkeypatch.setattr(type(project), "transform_level_actors", collateral_edit)
    with pytest.raises(ValueError, match="protected level data"):
        execute_native_editor_operation(str(project.project_root), project.database, "native.transform_level_actors", params)
    assert inspect() == before


def test_inventory_assignment_and_clear(project):
    inventory = project.create_inventory_definition("Pack")
    item = project.create_item_definition("Bottle", category="consumable", max_stack=5)
    run(project, "assign_inventory_slot", inventory_asset_id=inventory.asset_id,
        slot_id="quick_1", content_asset_id=item.asset_id, quantity=3)
    recover = run(project, "clear_inventory_slot", inventory_asset_id=inventory.asset_id, slot_id="quick_1")
    project.assign_inventory_slot(inventory.asset_id, "quick_1", item.asset_id, quantity=2)
    assert recover()["status"] == "reconciliation_required"


def test_material_bindings(project):
    material = project.create_material("Glass")
    run(project, "apply_material_preset", asset_id=material.asset_id, preset="glass")
    path = project.project_root / "Assets" / "Color.png"
    path.write_bytes(bytes(range(256)))
    texture = project.database.register_asset(path, "tc.texture")
    run(project, "assign_material_texture", asset_id=material.asset_id, slot="base_color",
        texture_asset_id=texture.asset_id, color_space="srgb")


def test_render_preset_and_profile(project):
    asset_id = project.create_level_sequence("Film").asset_id
    preset = project.create_asset("tc.render_queue_preset", "Draft",
                                  properties={"resolution": [640, 480], "format": "png"})
    run(project, "apply_sequence_render_preset", asset_id=asset_id, preset_asset_id=preset.asset_id)
    skeleton = project.create_skeleton("Rig", bones=[{"name": "root"}])
    physics = project.create_physics_asset("Body", skeleton_id=skeleton.asset_id)
    project.add_physics_body(physics.asset_id, "root")
    run(project, "add_physics_profile", asset_id=physics.asset_id, profile_name="Light",
        profile_type="physical_animation", values={"strength": 0.35}, assign_all=True)


def test_saved_key_edits_preserve_other_channels(project):
    asset_id = project.create_level_sequence("Film").asset_id
    track = project.add_sequence_track(asset_id, "transform", name="Pan")
    section = project.add_sequence_section(asset_id, track["id"], "First", 2, 21)
    target = {"asset_id": asset_id, "track_id": track["id"], "section_id": section["id"]}
    run(project, "add_sequence_key", **target, channel_name="Opacity", frame=7.0, value=0.75)
    run(project, "add_sequence_keys", **target, keys=[
        {"channel_name": "Opacity", "frame": 4.0, "value": 0.5},
        {"channel_name": "Tint", "frame": 4.0, "value": [1.0, 0.0, 0.0]},
    ])
    run(project, "transform_sequence_keys", **target, channel_name="Opacity", frame_offset=2.0,
        value_scale=0.5, snap_interval=2.0)
    run(project, "trim_sequence_section", **target, start_frame=4, end_frame=20)
    recover = run(project, "ripple_sequence_sections", asset_id=asset_id, from_frame=2, delta_frames=10)
    project.add_sequence_folder(asset_id, "Unrelated")
    assert recover()["status"] != "postconditions_observed"


def test_material_override_measurement(project):
    material = project.create_material("Glass")
    instance = project.create_material_instance("Clear", material.asset_id, overrides={"Roughness": 0.8})
    run(project, "set_material_instance_overrides", asset_id=instance.asset_id,
        overrides={"Metallic": 0.5}, static_switches={"Tint": True})
    recover = run(project, "revert_material_instance_overrides", asset_id=instance.asset_id, names=["Metallic"])
    project.set_material_instance_overrides(instance.asset_id, {"Roughness": 0.1})
    assert recover()["status"] != "postconditions_observed"


def test_confirm_swapped_inventory_assignments(project):
    inventory = project.create_inventory_definition("Pack")
    item = project.create_item_definition("Bottle", category="consumable", max_stack=5)
    project.assign_inventory_slot(inventory.asset_id, "quick_1", item.asset_id, quantity=3)
    run(project, "swap_inventory_slots", inventory_asset_id=inventory.asset_id,
        first_slot_id="quick_1", second_slot_id="quick_2")


def test_confirm_gameplay_class_edits(project):
    actor = project.create_gameplay_class("Boat").asset_id
    run(project, "add_gameplay_custom_events", asset_id=actor, event_names=["Push", "Pull"])
    run(project, "add_gameplay_import_variables", asset_id=actor, variable_names=["Speed", "Stability"])


def test_confirm_combat_profile(project):
    profile = project.create_combat_damage_profile("Target").asset_id
    clip = project.create_animation_clip("Walk").asset_id
    run(project, "configure_combat_body_zone", profile_asset_id=profile, zone_id="armor",
        bone_patterns=["shell*"], armor=0.8)
    run(project, "configure_combat_hit_reaction", profile_asset_id=profile, clip_asset_id=clip,
        reaction_key="Front", blend_seconds=0.1, cooldown_seconds=0.7)


def test_confirm_rig_connections(project):
    skeleton = project.create_skeleton("Skeleton", bones=[{"name": "root"}])
    rig = project.create_control_rig("Rig", skeleton_id=skeleton.asset_id).asset_id
    project.add_control_rig_element(rig, "Root", default_value=[0, 0, 0])
    project.add_control_rig_element(rig, "Foot", default_value=[0, 0, 0])
    run(project, "rename_control_rig_control", asset_id=rig, control_id="Root", new_name="Master")
    run(project, "connect_control_rig_nodes", asset_id=rig, source_node="Root", target_node="Foot")


def test_confirm_action_and_binding(project):
    input_map = project.create_asset("tc.input_map", "Actions").asset_id
    run(project, "create_input_action", asset_id=input_map, action_name="Steer", value_type="float")
    run(project, "add_input_mapping", asset_id=input_map, action_name="Steer", key_name="D", scale=0.9)


def test_confirm_ragdoll_joint(project):
    skeleton = project.create_skeleton("Bones", bones=[{"name": "root"}, {"name": "head", "parent": "root"}])
    physics = project.create_physics_asset("Character", skeleton_id=skeleton.asset_id)
    project.add_physics_body(physics.asset_id, "root", body_id="base")
    project.add_physics_body(physics.asset_id, "head", body_id="top")
    run(project, "add_physics_asset_constraint", asset_id=physics.asset_id, first_body="base",
        second_body="top", settings={"damping": 0.25})


def test_confirm_motion_tags(project):
    skeleton = project.create_skeleton("Skeleton", bones=[{"name": "root"}])
    clip = project.create_animation_clip("Walk", skeleton_id=skeleton.asset_id).asset_id
    database = project.create_motion_matching_database("Human", skeleton_asset_id=skeleton.asset_id)
    run(project, "add_motion_matching_state_animations", asset_id=database.asset_id,
        animation_asset_ids=[clip], state_tag="Standing")


def test_read_saved_dependencies_with_no_project_changes(project):
    from tech_connector.services import engine_editor_operation_service as service

    root = project.project_root
    actor = project.create_gameplay_class("Character").asset_id
    other = project.create_gameplay_class("Other").asset_id
    record = project.database.asset(actor)
    previous = record.source_path.read_bytes()
    for name, params in (
        ("asset_dependency_graph", {}), ("asset_revision_history", {}),
        ("plan_asset_reference_replacement", {"replacement_asset_id": other}),
        ("inspect_native_authority_flow", {}), ("gameplay_compile_errors", {}),
    ):
        result = getattr(service, "call_" + name)(project_root=root, asset_id=actor, **params)
        assert result is not None
    assert project.database.asset(actor) == record
    assert record.source_path.read_bytes() == previous


def test_guard_asset_envelope_and_reject_stale_writer(project):
    from json import loads

    asset_id = project.create_combat_damage_profile("KeepCase").asset_id
    record = project.database.asset(asset_id)
    original = loads(record.source_path.read_bytes())
    project.configure_combat_body_zone(asset_id, "Shell", bone_patterns=["shell*"], armor=1.0)
    current = loads(record.source_path.read_bytes())
    assert current["name"] == original["name"]
    assert current["schema"] == original["schema"]
    with pytest.raises(ValueError, match="saved asset changed"):
        project.database.write_properties(record, original["properties"])
    assert loads(record.source_path.read_bytes()) == current


def test_saved_prefab_and_variant(project):
    run(project, "create_prefab", name="Room", entities=[{"name": "Left wall"}, {"name": "Right wall"}],
        exposed_properties={"Tint": "white"})
    owner = project.inspect_authored_asset("tc.prefab", "Room", "Assets/World")["asset_id"]
    run(project, "create_prefab_variant", name="Corridor", base_prefab_id=owner,
        added_entities=[{"name": "Door"}], removed_entity_ids=["Right_wall_1"])


@pytest.mark.parametrize("method", ["create_ik_rig", "create_verified_ik_rig"])
def test_saved_rig_bones(project, method):
    skeleton = project.create_skeleton("Skeleton", bones=[{"name": "pelvis"}, {"name": "head"}])
    run(project, method, name="Human", skeleton_id=skeleton.asset_id, bones=["pelvis", "head"], retarget_root="pelvis")


def test_saved_skin_weights(project):
    skeleton = project.create_skeleton("Bones", bones=[{"name": "root"}])
    run(project, "create_skin_binding", name="Skin", mesh_id="HeroMesh", skeleton_id=skeleton.asset_id,
        dcc_payload={"cluster": {"influences": [{"name": "root"}],
                                 "vertex_weights": [{"vertex_index": 0, "weights": {"root": 1.0}}], "max_influences": 4}})


def test_saved_skinning_and_detail_levels(project):
    skeleton = project.create_skeleton("Bones", bones=[{"name": "root"}])
    skin = project.create_skin_binding("Skin", mesh_id="HeroMesh", skeleton_id=skeleton.asset_id,
        dcc_payload={"cluster": {"influences": [{"name": "root"}],
                                 "vertex_weights": [{"vertex_index": 0, "weights": {"root": 1.0}}], "max_influences": 4}})
    run(project, "create_skeletal_mesh_asset", name="Hero", skeleton_id=skeleton.asset_id,
        bones=["root"], preserve_bones=["root"], lod_count=2, skin_binding_id=skin.asset_id)
    mesh = project.inspect_authored_asset("tc.skeletal_mesh", "Hero", "Assets/Characters")["asset_id"]
    run(project, "create_cloth", name="Shawl", source_mesh_id=mesh, skin_binding_id=skin.asset_id,
        vertex_count=3, fixed_vertices=[0], transition_vertices={"1": 0.5})


def test_saved_groom_settings(project):
    run(project, "create_groom", name="Hair", groups=[{"name": "Style", "preset": "scalp",
        "curve_count": 12, "point_count": 36, "guide_count": 3, "simulation": {"damping": 0.34}}], lod_count=3)


def test_invalid_remap_is_detected_before_deriving_lods():
    from tech_connector.game_engine.assets.saved_edit_readback import projected_factory_value
    bones = [{"name": "finger_a", "parent": "finger_b"}, {"name": "finger_b", "parent": "finger_a"}]
    with pytest.raises(ValueError, match="circular skeleton"):
        projected_factory_value("bone_lods", bones, {"bones": bones})


def test_verified_ik_rig_derives_default_bones_and_chains(project):
    skeleton = project.create_skeleton("Bones", bones=[{"name": "pelvis"}, {"name": "head", "parent": "pelvis"}])
    run(project, "create_verified_ik_rig", name="Rig", skeleton_id=skeleton.asset_id, retarget_root="pelvis")


@pytest.mark.parametrize("operation,params", [
    ("create_sine_tone_source", {"name": "Tone", "frequency_hz": 871, "amplitude": 0.07, "duration_seconds": 0.4}),
    ("create_sound_source_from_spec", {"name": "Tone", "spec": {
        "volume": 0.34, "graph": {"nodes": [
            {"id": "wave", "type": "oscillator", "parameters": {"frequency_hz": 102.0, "waveform": "sine"}},
            {"id": "out", "type": "output", "parameters": {}}],
            "connections": [{"source": "wave", "target": "out"}]}}}),
    ("create_parameterized_pbr_material", {"name": "Finish", "base_color": [0.07, 0.12, 0.4],
                                          "metallic": 0.6, "roughness": 0.2}),
    ("create_material_from_spec", {"name": "Finish",
        "nodes": [{"id": "color", "opcode": "constant", "parameters": {"value": [0.3, 0.2, 0.1, 1.0]}}],
        "outputs": [{"source": "color", "material_property": "MP_Base_Color"}],
        "material_properties": {"roughness": 0.64}}),
])
def test_saved_graph_detects_rewired_output(project, operation, params):
    import json
    recover = run(project, operation, **params)
    audio = params["name"] == "Tone"
    saved = project.inspect_authored_asset("tc.sound_cue" if audio else "tc.material", params["name"],
                                           "Assets/Audio/Cues" if audio else "Assets/Materials")
    record = project.database.asset(saved["asset_id"])
    document = json.loads(record.source_path.read_bytes())
    document["properties"]["graph"]["connections"].clear()
    project.database.write_properties(record, document["properties"])
    project.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id)
    verdict = recover()
    assert verdict["status"] != "postconditions_observed"
    assert not verdict["writes_dispatched"]


@pytest.mark.parametrize("operation,params,bad_key,bad_value", [
    ("create_sine_tone_source", {"name":"Bell","frequency_hz":720}, "frequency_hz", 172),
    ("create_parameterized_pbr_material", {"name":"Metal","metallic":0.9}, "metallic", 0.03),
])
def test_graph_writer_cannot_verify_its_own_wrong_parameter(project, monkeypatch, operation, params, bad_key, bad_value):
    from tech_connector.services.submission_recovery import prepare_submission

    root = str(project.project_root)
    action = {"type":"execute_dcc","id":"create","args":{"host":"tech_connector",
              "operation":"editor." + operation,"params":params}}
    graph = {"host_session_snapshot":{"host":"tech_connector","project_dir":root},"actions":[action]}
    prepared = prepare_submission(graph, project_root=root)
    assert prepared["ready"], prepared
    context = engine.ExecutionContext(project_root=root, approved=True, policy=prepared["policy"])
    original = getattr(type(project), operation)
    calls = []

    def defective_writer(self, *args, **kwargs):
        kwargs[bad_key] = bad_value
        result = original(self, *args, **kwargs)
        calls.append(bad_value)
        return result

    monkeypatch.setattr(type(project), operation, defective_writer)
    runner = engine.ActionExecutionEngine()
    result = runner.execute_plan(prepared["graph"], context)
    assert not result["acceptance"]["verified"]
    assert calls == [bad_value]
    recovery = reconcile(runner, prepared["graph"], context, prepared["submission_id"])
    assert recovery["status"] != "postconditions_observed" and not recovery["writes_dispatched"]


def test_audio_edit_does_not_overwrite_a_concurrent_revision(project, monkeypatch):
    cue = project.create_sound_cue("Field")
    other = open_editor_api(str(project.project_root))
    original = project.audio._load

    def load_then_edit(key):
        loaded = original(key)
        other.audio.update(key, {"volume": 0.23})
        return loaded

    monkeypatch.setattr(project.audio, "_load", load_then_edit)
    with pytest.raises(ValueError, match="changed"):
        project.audio.update(cue.asset_id, {"volume": 0.84})
    assert other.audio.properties(cue.asset_id)["volume"] == 0.23


def test_native_discovery_matches_the_shared_mutation_policy():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation, native_editor_operation_catalog,
    )
    from tech_connector.services.engine_editor_operation_service import editor_operation_registry

    shared = editor_operation_registry()
    native = native_editor_operation_catalog()
    for key, descriptor in native.items():
        assert descriptor == native_editor_operation(key)
        if key == "native.capability_contract":
            assert not descriptor.mutates_project
            continue
        writer = shared["editor." + descriptor.method]
        assert descriptor.context_read_safe is writer.context_read_safe, key
        assert descriptor.context_read_safe is not writer.mutates_project, key
        assert not (descriptor.context_read_safe and descriptor.mutates_project)
    assert native_editor_operation("native._check_saved_source") is None
    for method in ("export_temporal_debug_capture", "clear_temporal_debug_capture",
                   "begin_native_play_session", "inject_native_play_input", "execute_pipeline_asset"):
        assert not native["native." + method].context_read_safe


def test_detached_key_calculation_cannot_modify_the_callers_section(project):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
    from tech_connector.services.engine_editor_operation_service import call_sequence_key

    section = {"channels": []}
    args = {"section": section, "channel_name": "Gain", "frame": 7, "value": 0.5}
    expected = call_sequence_key(project_root=project.project_root, **args)
    native = execute_native_editor_operation(str(project.project_root), project.database, "native.sequence_key", args)
    assert not native["mutates_project"] and not native["undo_available"]
    assert native["result"] == expected and expected["value"] == 0.5
    assert section == {"channels": []}


def test_transfer_document_queries_do_not_export_files_or_apply_a_rig(project, monkeypatch):
    from tech_connector.services import engine_editor_operation_service as service

    face = project.create_facs_facial_rig("Portrait")
    rig = project.create_asset("tc.rig_definition", "Body")
    shapes = project.create_asset("tc.blend_shape_rig", "Smile", properties={
        "vertex_count": 4, "channels": [{"name": "Up", "deltas": {"2": [0.0, 1.0, 0.0]}}]})

    def files():
        return {path: path.read_bytes() for path in project.project_root.rglob("*")
                if path.is_file() and not path.name.endswith(("-shm", "-wal"))}

    def unsupported(*args, **kwargs):
        pytest.fail("A transfer document must not register any asset")

    monkeypatch.setattr(type(project.database), "register_asset", unsupported)
    before = files()
    root = project.project_root
    document = service.call_export_rig_document(project_root=root, rig_definition_asset_id=rig.asset_id)
    facial = service.call_build_facial_asset_transfer_package(
        project_root=root, facial_rig_asset_id=face.asset_id, destination="unreal")
    corrective = service.call_build_corrective_transfer_package(
        project_root=root, blend_shape_rig_asset_id=shapes.asset_id, destinations=["maya", "blender"])
    assert document["schema"] == "tech_connector.rig_interchange.v1"
    assert facial["facial_rig_asset_id"] == face.asset_id
    assert set(corrective["destinations"]) == {"maya", "blender"}
    assert files() == before


def test_transient_action_is_not_verified_by_native_acknowledgment(project, monkeypatch):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation

    monkeypatch.setattr(type(project), "clear_temporal_debug_capture",
                        lambda self, **params: {"ok": True, "verified": True})
    result = execute_native_editor_operation(str(project.project_root), project.database,
                                             "native.clear_temporal_debug_capture", {})
    assert result["requires_reconciliation"] and not result["verified"]
    assert not result["undo_available"]


@pytest.mark.parametrize("event", ["no_write", "wrong_payload", "queue_tampered", "claimed", "conflict"])
def test_native_handoff_requires_real_queue_files(project, monkeypatch, event):
    from tech_connector.game_engine.integration.editor_navigation_request_service import EditorNavigationRequestService
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation

    service = EditorNavigationRequestService(project.project_root)
    original = EditorNavigationRequestService.enqueue
    touched = []

    def handoff(self, action, payload):
        touched.append(action)
        if event == "no_write":
            return {"ok": True, "verified": True, "action": action, "payload": payload}
        if event == "wrong_payload":
            return original(self, action, {"window_name": "Other"})
        result = original(self, action, payload)
        name = result["request_id"] + ".json"
        if event == "queue_tampered":
            (self.queue / name).write_text("{}")
        elif event == "claimed":
            assert self.claim() == (result,)
        elif event == "conflict":
            self.processed.mkdir(parents=True, exist_ok=True)
            destination = self.processed / name
            destination.write_text("other")
            assert not self.claim() and destination.read_text() == "other"
        return result

    monkeypatch.setattr(EditorNavigationRequestService, "enqueue", handoff)

    def dispatch():
        return execute_native_editor_operation(str(project.project_root), project.database,
                                               "native.open_native_window", {"window_name": "Output Log"})

    if event == "claimed":
        result = dispatch()
        assert result["verified"] and result["effect_inspection"]["scope"] == "queued_request"
        assert not result["effect_inspection"]["live_editor_verified"] and not service.claim()
    else:
        with pytest.raises((ValueError, OSError)):
            dispatch()
    assert touched == ["open_window"]
