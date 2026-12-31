import hashlib
from pathlib import Path
from urllib.parse import unquote
from types import SimpleNamespace
import json

import pytest

from tech_connector.game_engine.assets.input_map_service import audit_input_map
from tech_connector.game_engine.assets.ui_document_asset_service import validate_ui_document
from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.default_character_service import DEFAULT_CHARACTER_SKIN_ID
from tech_connector.game_engine.assets.material_asset_service import MaterialService
from tech_connector.game_engine.authoring.game_template_service import (
    GameTemplateService,
    _input_properties,
    _runtime_world,
    _template_default_state_mismatches,
    audit_game_template_parity,
    available_game_templates,
    preview_template_world,
    resolve_game_quality_profile,
    resolve_game_template,
)
from tech_connector.game_engine.authoring.game_template_upgrade_service import (
    upgrade_template_metadata,
)
from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene, save_federated_scene
from tech_connector.game_engine.runtime.tc_player_build_service import _implicit_item_graphs


def _character() -> SimpleNamespace:
    return SimpleNamespace(
        mesh_source_path="builtin:test_character",
        material_asset_id="material",
        texture_source_path="texture",
        presentation_variant="production",
        ik_rig_asset_id="ik",
        control_rig_asset_id="control",
        physics_asset_id="physics",
    )


def _world(template_id: str, variant_id: str) -> dict:
    recipe = resolve_game_template(template_id, variant_id)
    return _runtime_world(recipe, "stylized_pbr", "locomotion", _character(), resolve_game_quality_profile("balanced"))


def test_editor_preview_has_repeatable_unique_actor_ids_and_no_project_assets():
    for template in available_game_templates():
        args = (template["template_id"], template["variant_id"])
        preview = preview_template_world(*args)
        ids = [entity["entity_id"] for entity in preview["entities"]]
        assert all(ids) and len(set(ids)) == len(ids)
        assert ids == [entity["entity_id"] for entity in preview_template_world(*args)["entities"]]
        assert not preview["locomotion_controller_asset_id"]
    adventure = preview_template_world("third_person", "none")
    surface_colors = [tuple(e["render"]["base_color"]) for e in adventure["entities"]
                      if e["role"] == "walkable_surface"]
    assert len(set(surface_colors)) == 6


def test_catalog_matches_current_unreal_character_template_variants():
    catalog = {(row["template_id"], row["variant_id"]) for row in available_game_templates()}
    assert {
        ("first_person", "none"),
        ("first_person", "arena_shooter"),
        ("first_person", "survival_horror"),
        ("third_person", "none"),
        ("third_person", "combat"),
        ("third_person", "platforming"),
        ("third_person", "side_scroller"),
        ("top_down", "none"),
        ("top_down", "strategy"),
        ("top_down", "twin_stick"),
    } <= catalog


def test_legacy_template_names_resolve_to_current_unreal_variants():
    assert resolve_game_template("first_person", "shooter").variant_id == "arena_shooter"
    assert resolve_game_template("third_person", "exploration").variant_id == "none"
    assert resolve_game_template("top_down", "action").variant_id == "twin_stick"


def test_every_template_has_a_complete_first_play_experience():
    for template in available_game_templates():
        world = _world(template["template_id"], template["variant_id"])
        experience = world["player_experience"]
        assert experience["first_play_ready"] is True
        assert experience["objective"]
        assert experience["hud_hint"] == world["hud_text"]
        assert experience["feedback"]
        assert experience["recovery"]
        assert {
            row["action"]: row["binding"] for row in experience["controls"]
        } == world["input_bindings"]
        if template["template_id"] != "blank":
            assert experience["controls"]


@pytest.mark.parametrize(
    ("template_id", "variant_id"),
    [(row["template_id"], row["variant_id"]) for row in available_game_templates()],
)
def test_catalog_templates_have_authored_maps_materials_and_presentation(template_id, variant_id):
    world = _world(template_id, variant_id)
    level_map = world["level_map"]
    assert level_map["enabled"] is True
    assert len(level_map["landmarks"]) >= 4
    landmark_ids = {row["id"] for row in level_map["landmarks"]}
    assert set(level_map["objective_route"]) <= landmark_ids
    assert level_map["recovery_zones"]
    assert ("minimap" in world["ui"]["widgets"]) is level_map["minimap_enabled"]
    material_paths = [
        Path(entity["render"]["source_texture"])
        for entity in world["entities"]
        if entity.get("render", {}).get("material_source") == "starter_template_art"
    ]
    assert material_paths
    assert all(path.is_file() for path in material_paths)
    assets = world["assets"]
    assert {row["type"] for row in assets} >= {"audio", "effect"}
    assert all(Path(row["source"]).is_file() for row in assets)
    bindings = world["presentation_event_bindings"]
    assert set(world["vertical_slice"]["audio_events"]) <= {
        row["event"] for row in bindings if row["asset_type"] == "audio"
    }
    assert set(world["vertical_slice"]["effect_events"]) <= {
        row["event"] for row in bindings if row["asset_type"] == "effect"
    }
    assert any(row["operation"] == "audio.play" for row in world["begin_play"])


def test_every_catalog_template_has_an_authored_minimum_viable_loop():
    showcase = {
        ("third_person", "none"), ("first_person", "arena_shooter"),
        ("fighting", "versus"), ("side_scroller", "platformer"),
        ("vehicle", "time_trial"),
    }
    for template in available_game_templates():
        key = (template["template_id"], template["variant_id"])
        loop = _world(*key)["vertical_slice"]
        assert loop["authored_profile"] is True
        assert loop["objective_seconds"] >= 60
        assert len(loop["steps"]) >= 3
        assert loop["success"] and loop["failure"] and loop["restart"]
        if key in showcase:
            assert loop["status"] == "five_minute_slice"
            assert loop["scope"] == "showcase_vertical_slice"
            assert loop["objective_seconds"] >= 300
        else:
            assert loop["status"] == "minimum_viable_template"
            assert loop["scope"] == "minimum_viable_product"


def test_survival_horror_has_readable_corridor_and_genre_specific_presentation():
    world = _world("first_person", "survival_horror")
    entities = {entity["name"]: entity for entity in world["entities"]}
    assert {
        "CorridorLeftWall", "CorridorRightWall", "CorridorCeiling",
        "IntakeBulkhead", "ServicePartitionLeft", "ServicePartitionRight",
        "AutomaticDoor", "Stalker",
    } <= set(entities)
    assert world["rendering"]["exposure"] >= 0.8
    assert entities["EmergencyLight"]["light"]["intensity"] < 2.0
    assert world["level_map"]["map_id"] == "maintenance_corridor"
    assert world["level_map"]["objective_route"][-2:] == ["stalker_zone", "exit_door"]
    assert world["level_map"]["minimap_enabled"] is False
    assert "minimap" not in world["ui"]["widgets"]
    sources = {Path(asset["source"]).name for asset in world["assets"]}
    assert "maintenance_horror_ambience_v1.wav" in sources
    assert "maintenance_horror_fx_v1.json" in sources
    assert "reactor_arena_theme_v1.wav" not in sources
    bindings = world["presentation_event_bindings"]
    assert all(row["runtime_event_prefix"] for row in bindings)
    assert any(
        row["operation"] == "presentation.event_fx"
        for graph_name in ("begin_play", "tick")
        for row in world[graph_name]
    )


@pytest.mark.parametrize("template_id,variant_id,lighting_profile", [
    ("third_person", "none", "golden_hour"),
    ("third_person", "combat", "cinematic_teal_orange"),
    ("first_person", "arena_shooter", "sci_fi"),
    ("first_person", "survival_horror", "horror"),
    ("side_scroller", "platformer", "toon"),
    ("fighting", "versus", "neon_night"),
    ("vehicle", "offroad", "desert"),
])
def test_templates_use_genre_specific_lighting_and_native_finishing_pass(
    template_id, variant_id, lighting_profile,
):
    rendering = _world(template_id, variant_id)["rendering"]
    assert rendering["lighting_profile"] == lighting_profile
    assert rendering["bloom_intensity"] > 0.0
    assert rendering["bloom_threshold"] >= 1.0
    assert rendering["color_saturation"] > 1.0
    assert rendering["color_contrast"] > 1.0
    assert 0.0 < rendering["vignette_intensity"] < 0.2
    assert rendering["realistic_sky"] is True
    assert 0.0 < rendering["cloud_coverage"] <= 1.0
    assert rendering["cloud_density"] > 0.0


def test_pixel_template_disables_temporal_finishing_that_would_smear_pixel_art():
    rendering = _world("pixel_platformer", "8bit")["rendering"]
    assert rendering["bloom_intensity"] == 0.0
    assert rendering["vignette_intensity"] == 0.0
    assert rendering["color_saturation"] == 1.0
    assert rendering["color_contrast"] == 1.0
    assert rendering["motion_blur"] is False
    assert rendering["realistic_sky"] is False
    assert rendering["cloud_coverage"] == 0.0
    assert rendering["cloud_density"] == 0.0


@pytest.mark.parametrize(
    ("template_id", "variant_id", "required_actions"),
    [
        ("first_person", "arena_shooter", {"Fire", "Aim", "Reload"}),
        ("first_person", "survival_horror", {"Flashlight", "Interact", "Sprint"}),
        ("third_person", "combat", {"Attack", "TargetLock", "Dodge"}),
        ("third_person", "platforming", {"Dash", "WallJump"}),
        ("third_person", "side_scroller", {"DropThrough", "Interact"}),
        ("side_scroller", "platformer", {"Dash", "WallJump", "DropThrough"}),
        ("pixel_platformer", "8bit", {"Dash", "WallJump", "DropThrough"}),
        ("fighting", "versus", {"Attack", "Guard", "Throw"}),
        ("top_down", "none", {"ClickMove"}),
        ("top_down", "strategy", {
            "Select", "CommandMove", "CameraZoom", "AssignControlGroup",
            "ControlGroup1", "ControlGroup9",
        }),
        ("top_down", "twin_stick", {"Aim", "Fire"}),
        ("vehicle", "none", {"Throttle", "Brake", "Steer", "Handbrake", "Headlights", "ResetVehicle"}),
        ("vehicle", "time_trial", {"Throttle", "Brake", "Steer", "Handbrake", "ResetVehicle"}),
        ("vehicle", "offroad", {"Throttle", "Brake", "Steer", "Handbrake", "ResetVehicle"}),
        ("virtual_reality", "standard", {"Teleport", "GrabLeft", "GrabRight"}),
        ("handheld_ar", "standard", {"PlaceObject", "ResetARSession"}),
    ],
)
def test_variant_input_maps_are_complete_and_conflict_free(template_id, variant_id, required_actions):
    values = _input_properties(resolve_game_template(template_id, variant_id))
    audit = audit_input_map(values)
    assert audit.valid, [row.to_dict() for row in audit.diagnostics]
    assert required_actions <= set(audit.actions)


@pytest.mark.parametrize(
    ("template_id", "variant_id", "required_roles"),
    [
        ("first_person", "arena_shooter", {"enemy", "weapon_pickup", "jump_pad"}),
        ("first_person", "survival_horror", {"flashlight", "automatic_door"}),
        ("third_person", "combat", {"enemy"}),
        ("third_person", "platforming", {"platforming_obstacle"}),
        ("third_person", "side_scroller", {"pickup", "drop_through_platform", "interactable"}),
        ("side_scroller", "platformer", {"pickup", "drop_through_platform", "platforming_obstacle"}),
        ("pixel_platformer", "8bit", {"pickup", "drop_through_platform", "platforming_obstacle"}),
        ("fighting", "versus", {"fighter_opponent"}),
        ("top_down", "none", {"navigation_target", "navigation_obstacle"}),
        ("top_down", "strategy", {
            "strategy_unit", "navigation_target", "navigation_obstacle", "navigation_area", "navigation_link",
        }),
        ("top_down", "twin_stick", {"enemy"}),
        ("vehicle", "none", {"player_vehicle"}),
        ("vehicle", "time_trial", {"player_vehicle", "race_checkpoint"}),
        ("vehicle", "offroad", {"player_vehicle", "offroad_obstacle"}),
        ("virtual_reality", "standard", {"xr_origin", "grabbable"}),
        ("handheld_ar", "standard", {"ar_session", "ar_placeable"}),
    ],
)
def test_variant_worlds_have_required_scene_roles_and_contract(template_id, variant_id, required_roles):
    world = _world(template_id, variant_id)
    roles = {entity.get("role") for entity in world["entities"]}
    assert required_roles <= roles
    recipe = resolve_game_template(template_id, variant_id)
    contract = world["template_contract"]
    contract_roles = set(contract["required_entity_roles"])
    assert required_roles <= contract_roles <= roles
    assert set(contract["required_actions"]) <= set(_input_properties(recipe)["actions"])
    assert set(contract["required_operations"]) <= {
        row["operation"] for row in world["tick"]
    }
    if recipe.template_id not in {"vehicle", "virtual_reality", "handheld_ar"}:
        player = next(entity for entity in world["entities"] if entity.get("role") == "player")
        assert player["character_controller"]["camera_mode"] == recipe.camera_mode
        assert player["character_controller"]["movement_mode"] == recipe.movement_mode


def test_survival_horror_has_full_world_character_and_visible_first_person_body():
    world = _world("first_person", "survival_horror")
    entities = {entity["name"]: entity for entity in world["entities"]}

    player = entities["Player"]
    assert player["role"] == "player"
    assert player["render"]["mesh"] == "builtin:test_character"
    assert player["collider"]["shape"] == "capsule"

    viewmodel_names = {
        "FirstPersonSleeveL", "FirstPersonSleeveR",
        "FirstPersonHandL", "FirstPersonHandR",
    }
    assert viewmodel_names <= set(entities)
    for name in viewmodel_names:
        piece = entities[name]
        assert piece["role"] == "first_person_viewmodel"
        assert piece["attachment"]["parent"] == "RuntimeCamera"
        assert piece["attachment"]["inherit_rotation"] is True
        assert piece["render"]["casts_shadow"] is False
        assert "collider" not in piece

    contract = world["template_contract"]
    assert "first_person_viewmodel" in contract["required_entity_roles"]
    assert "first_person_body" in resolve_game_template(
        "first_person", "survival_horror",
    ).features


def test_existing_survival_horror_scene_gets_additive_first_person_body_upgrade():
    metadata = {
        "template_source": {
            "template_id": "first_person", "variant_id": "survival_horror",
        },
        "runtime_world": {
            "entities": [{"name": "Player", "role": "player"}],
            "template_contract": {"required_entity_roles": ["player"]},
        },
    }

    assert upgrade_template_metadata(metadata) is True
    world = metadata["runtime_world"]
    assert sum(
        entity.get("role") == "first_person_viewmodel" for entity in world["entities"]
    ) == 4
    assert "first_person_viewmodel" in world["template_contract"]["required_entity_roles"]
    assert upgrade_template_metadata(metadata) is False
    assert len(world["entities"]) == 5


@pytest.mark.parametrize("template_id", ["first_person", "third_person"])
def test_base_character_templates_enforce_controls_scene_and_runtime_contract(template_id):
    world = _world(template_id, "none")
    contract = world["template_contract"]
    assert {"Move", "Look", "Jump"} <= set(contract["required_actions"])
    assert {"player", "player_camera", "walkable_surface"} <= set(contract["required_entity_roles"])
    assert {"character.move", "character.jump", "animation.locomotion", "camera.follow"} <= set(
        contract["required_operations"]
    )
    assert contract["runtime_status"] == "playable_core"


@pytest.mark.parametrize(
    "template_id,variant_id",
    [(row["template_id"], row["variant_id"]) for row in available_game_templates()],
)
def test_every_authored_template_matches_its_declared_default_state(template_id, variant_id):
    world = _world(template_id, variant_id)
    assert _template_default_state_mismatches(world, world["template_contract"]["default_state"]) == []


@pytest.mark.parametrize(
    "template_id,variant_id",
    [(row["template_id"], row["variant_id"]) for row in available_game_templates()],
)
def test_templates_use_authored_ground_collision_instead_of_an_invisible_floor(template_id, variant_id):
    world = _world(template_id, variant_id)
    assert world["simulation"]["floor_enabled"] is False
    ground = next(entity for entity in world["entities"] if entity.get("role") == "walkable_surface")
    expected_scale = [96.0, 1.0, 96.0]
    if (template_id, variant_id) == ("fighting", "versus"):
        expected_scale = [14.0, 1.0, 6.0]
    elif resolve_game_template(template_id, variant_id).movement_mode == "plane_2d":
        expected_scale = [36.0, 1.0, 6.0]
    assert ground["transform"]["scale"] == expected_scale
    assert ground["collider"]["half_extents"] == [0.5, 0.5, 0.5]
    if template_id != "blank":
        reset = next(entity for entity in world["entities"] if entity.get("name") == "KillVolume")
        assert reset["role"] == "reset_volume"
        assert reset["collider"]["trigger"] is True


def test_project_validation_rejects_a_missing_required_template_operation(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameTemplateService(tmp_path, database)
    receipt = service.create_project(
        template_id="third_person", variant_id="none", project_name="MissingFollow",
    )
    level = database.asset(receipt.level_asset_id)
    assert level is not None
    document, blobs = load_federated_scene(level.source_path)
    runtime = document.metadata["runtime_world"]
    runtime["tick"] = [
        row for row in runtime["tick"] if row.get("operation") != "camera.follow"
    ]
    save_federated_scene(level.source_path, document, blobs=blobs)

    validation = service.validate_project(receipt.ruleset_asset_id, receipt.build_profile_asset_id)
    assert validation["ready_to_play"] is False
    assert validation["checks"]["template_defaults_match"] is False
    assert validation["template_validation"]["operations_present"] is False
    assert "missing_template_operations" in {row["code"] for row in validation["issues"]}

    restored = _world("third_person", "none")["tick"]
    runtime["tick"] = restored
    next(row for row in runtime["tick"] if row["operation"] == "character.move")["arguments"][0] = "MissingPlayer"
    save_federated_scene(level.source_path, document, blobs=blobs)
    dangling = service.validate_project(receipt.ruleset_asset_id, receipt.build_profile_asset_id)
    assert dangling["ready_to_play"] is False
    assert dangling["template_validation"]["operation_targets_resolve"] is False
    assert "invalid_template_operation_target" in {row["code"] for row in dangling["issues"]}

    next(row for row in runtime["tick"] if row["operation"] == "character.move")["arguments"][0] = "Player"
    next(entity for entity in runtime["entities"] if entity.get("name") == "Player")["transform"]["position"] = [2.0, 0.04, 0.0]
    save_federated_scene(level.source_path, document, blobs=blobs)
    customized = service.validate_project(receipt.ruleset_asset_id, receipt.build_profile_asset_id)
    assert customized["ready_to_play"] is True
    assert customized["checks"]["template_defaults_match"] is False
    assert customized["template_validation"]["default_state_matches"] is False
    assert "template_default_state_modified" in {row["code"] for row in customized["issues"]}

    runtime["entities"] = [entity for entity in runtime["entities"] if entity["name"] != "TrailBeacon3"]
    save_federated_scene(level.source_path, document, blobs=blobs)
    unreachable = service.validate_project(receipt.ruleset_asset_id, receipt.build_profile_asset_id)
    assert not unreachable["ready_to_play"]
    assert "unreachable_pickup_goal" in {row["code"] for row in unreachable["issues"]}


def test_template_name_preflight_finds_unindexed_partial_files_and_exact_boundaries(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameTemplateService(tmp_path, database)
    partial = tmp_path / "Assets" / "Characters" / "Starter" / "Source" / "StarterGame22_Mannequin_standard.obj"
    partial.parent.mkdir(parents=True)
    partial.write_text("# interrupted older template", encoding="utf-8")

    collision = service.project_name_availability("StarterGame22")
    assert collision["available"] is False
    assert str(partial.resolve()) in collision["conflicts"]
    assert service.project_name_availability("StarterGame2")["available"] is True
    assert service.available_project_name("StarterGame22") == "StarterGame23"
    with pytest.raises(FileExistsError, match="StarterGame22"):
        service.create_project(project_name="StarterGame22")


def test_template_name_preflight_finds_indexed_assets_even_when_source_is_missing(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameTemplateService(tmp_path, database)
    receipt = service.operations.create_asset("tc.input_map", "IM_MyGame", folder="Assets/Input")
    record = database.asset(receipt.asset_id)
    assert record is not None
    record.source_path.unlink()

    availability = service.project_name_availability("MyGame")
    assert availability["available"] is False
    assert str(record.source_path) in availability["conflicts"]


def test_multiple_templates_reuse_shared_starter_texture_without_false_name_collisions(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    service = GameTemplateService(tmp_path, database)

    first = service.create_project(
        template_id="fighting", variant_id="versus", project_name="FirstGame",
    )
    second = service.create_project(
        template_id="fighting", variant_id="versus", project_name="SecondGame",
    )

    assert first.character_texture_asset_id == second.character_texture_asset_id
    texture = database.asset(first.character_texture_asset_id)
    assert texture is not None and texture.source_path.is_file()
    assert second.character_texture_asset_id not in second.created_asset_ids
    assert service.project_name_availability("ThirdGame")["available"] is True


def test_blank_template_is_minimal_and_has_no_gameplay_assumptions():
    world = _world("blank", "none")
    assert not any(entity.get("role") == "player" for entity in world["entities"])
    assert world["tick"] == []
    assert world["input_bindings"] == {}
    assert {entity.get("role") for entity in world["entities"]} == {
        "walkable_surface", "player_camera", "directional_light",
    }


def test_low_spec_template_cooks_character_surface_fallbacks(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    receipt = GameTemplateService(tmp_path, database).create_project(
        template_id="third_person", variant_id="none", project_name="LowSpecCharacter",
        quality_profile="low_spec",
    )
    level = database.asset(receipt.level_asset_id)
    assert level is not None
    document, _ = load_federated_scene(level.source_path)
    entities = {row["name"]: row for row in document.metadata["runtime_world"]["entities"]}
    skin = entities["Player"]["render"]
    assert skin["character_surface_quality"] == "low"
    assert skin["character_surface_fallback"] == "pbr_baked_scatter"
    assert skin["character_texture_limit"] == 1024
    assert skin["shading_model"] == "pbr"
    assert skin["subsurface_weight"] == 0.0
    assert skin["micro_normal_strength"] == 0.0
    assert entities["Player__surface_eye_cornea"]["render"]["transmission"] == 0.0
    assert entities["Player__surface_hair"]["render"]["shading_model"] == "pbr"


def test_parity_audit_has_full_catalog_but_is_honest_about_native_runtime_gaps():
    report = audit_game_template_parity()
    assert report["catalog_parity"] is True
    assert report["runtime_parity"] is False
    assert report["missing_variants"] == []
    statuses = {
        (family["template_id"], row["variant_id"]): row["runtime_status"]
        for family in report["families"] for row in family["variants"]
    }
    assert statuses[("blank", "none")] == "playable"
    assert statuses[("vehicle", "none")] == "playable_core"
    assert statuses[("vehicle", "time_trial")] == "playable_core"
    assert statuses[("vehicle", "offroad")] == "playable_core"
    assert statuses[("virtual_reality", "standard")] == "playable_fallback"
    assert statuses[("handheld_ar", "standard")] == "playable_fallback"
    assert statuses[("first_person", "arena_shooter")] == "playable_combat_core"
    assert statuses[("top_down", "twin_stick")] == "playable_combat_core"
    assert statuses[("third_person", "combat")] == "playable_combat_core"
    assert statuses[("third_person", "platforming")] == "playable_core"
    assert statuses[("third_person", "side_scroller")] == "playable_core"
    assert statuses[("top_down", "none")] == "playable_core"
    assert statuses[("top_down", "strategy")] == "playable_core"
    assert statuses[("first_person", "survival_horror")] == "playable_core"


@pytest.mark.parametrize(
    ("template_id", "variant_id", "ready", "expected_issue"),
    [
        (
            row["template_id"],
            row["variant_id"],
            row["template_id"] not in {"virtual_reality", "handheld_ar"},
            "template_native_runtime_pending"
            if row["template_id"] in {"virtual_reality", "handheld_ar"}
            else "",
        )
        for row in available_game_templates()
    ],
)
def test_generated_non_character_projects_validate_honestly(
    tmp_path, template_id, variant_id, ready, expected_issue,
):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    receipt = GameTemplateService(tmp_path, database).create_project(
        template_id=template_id,
        variant_id=variant_id,
        project_name=f"{template_id}_{variant_id}",
    )
    assert receipt.ready_to_play is ready
    issue_codes = {row["code"] for row in receipt.validation["issues"]}
    if expected_issue:
        assert expected_issue in issue_codes
    else:
        assert not issue_codes
    if (template_id, variant_id) == ("fighting", "versus"):
        level = database.asset(receipt.level_asset_id)
        assert level is not None
        document, _ = load_federated_scene(level.source_path)
        entities = {entity["name"]: entity for entity in document.metadata["runtime_world"]["entities"]}
        assert entities["Player"]["transform"]["rotation"] == [-90.0, 90.0, 0.0]
        assert entities["Opponent"]["transform"]["rotation"] == [-90.0, -90.0, 0.0]
        assert entities["Player"]["render"]["skin_binding"] == DEFAULT_CHARACTER_SKIN_ID
        assert entities["Opponent"]["render"]["skin_binding"] == DEFAULT_CHARACTER_SKIN_ID
        assert entities["Player"]["render"]["base_color"] != entities["Opponent"]["render"]["base_color"]
    if (template_id, variant_id) == ("third_person", "none"):
        manifest = Path(receipt.validation["runtime_compile"]["runtime_manifest"]).read_text(encoding="utf-8")
        assert manifest.count("\nFACSCONTROL\t") >= 52
        assert manifest.count("\nFACSJOINTDRIVER\t") >= 80
        john_morph_rows = [
            row for row in manifest.splitlines()
            if row.startswith("MORPHTARGET\tjohn_face_shapes\t")
        ]
        assert len(john_morph_rows) >= 40
        assert all(row.split("\t")[3] == "john::combined" for row in john_morph_rows)
        john_morph_vertex_count = int(john_morph_rows[0].split("\t")[4])
        assert john_morph_vertex_count > 30_000
        assert all(int(row.split("\t")[4]) == john_morph_vertex_count for row in john_morph_rows)
        assert not any("MORPHTARGET\ttc_starter_face_shapes\t" in row for row in manifest.splitlines())
        assert (
            "\teye_look_up_L\tjohn::native_fbx::Armature::john_version1_retarget:l_eye\t"
            in manifest
        )
        assert "\tjaw_open\tjohn::native_fbx::Armature::john_version1_retarget:jaw\t" in manifest
        level = database.asset(receipt.level_asset_id)
        assert level is not None
        document, _ = load_federated_scene(level.source_path)
        john_deformer = document.rig_graph.deformers["john_face_shapes"]
        assert john_deformer["mesh_id"] == "john::combined"
        assert int(john_deformer["settings"]["vertex_count"]) == john_morph_vertex_count
        assert len(john_deformer["settings"]["targets"]) >= 40
        assert document.metadata["default_character"]["facial_morph_target_count"] >= 40
        assert document.metadata["default_character"]["facial_morph_vertex_count"] == john_morph_vertex_count
        assert document.rig_graph.metadata["facial_rigs"]["face_facs"]["blend_shape_deformer_id"] == "john_face_shapes"
        entities = {row["name"]: row for row in document.metadata["runtime_world"]["entities"]}
        assert entities["Player"]["render"]["shading_model"] == "subsurface_profile"
        assert entities["Player"]["render"]["character_surface_quality"] in {"cinematic", "high"}
        assert entities["Player"]["render"]["character_surface_fallback"] == "full_profile"
        assert entities["Player"]["render"]["character_texture_limit"] >= 4096
        assert entities["Player"]["render"]["skin_primary_specular"] > entities["Player"]["render"]["skin_secondary_specular"] > 0.0
        for region in ("forehead", "eye", "mouth"):
            assert Path(entities["Player"]["render"][f"wrinkle_{region}_texture"]).is_file()
        assert entities["Player__surface_eye_iris"]["render"]["shading_model"] == "eye"
        assert entities["Player__surface_eye_sclera"]["render"]["shading_model"] == "subsurface_profile"
        assert entities["Player__surface_eye_sclera"]["render"]["mesh"] != entities["Player__surface_eye_iris"]["render"]["mesh"]
        assert entities["Player__surface_eye_iris"]["render"]["pupil_min_radius"] < entities["Player__surface_eye_iris"]["render"]["pupil_radius"]
        assert entities["Player__surface_eye_iris"]["render"]["pupil_max_radius"] > entities["Player__surface_eye_iris"]["render"]["pupil_radius"]
        assert entities["Player__surface_eye_cornea"]["render"]["shading_model"] == "eye_cornea"
        assert entities["Player__surface_eye_cornea"]["render"]["casts_shadow"] is False
        assert entities["Player__surface_tearline"]["render"]["shading_model"] == "eye_cornea"
        assert entities["Player__surface_tearline"]["render"]["maximum_draw_distance"] == 15.0
        assert entities["Player"]["render"]["hide_inside_camera_owner"] is True
        assert entities["Player__surface_hair"]["render"]["shading_model"] == "hair"
        assert entities["Player__surface_hair"]["render"]["transmission"] > 0.0
        assert entities["Player__surface_eyelashes"]["render"]["shading_model"] == "hair"
        assert entities["Player__surface_eyebrows"]["render"]["shading_model"] == "hair"
        assert entities["Player__surface_teeth"]["render"]["clear_coat"] > 0.0
        assert entities["Player__surface_tongue"]["render"]["clear_coat"] > entities["Player__surface_teeth"]["render"]["clear_coat"]
        assert entities["Player__surface_gums"]["render"]["surface_role"] == "gums"
        assert entities["Player__surface_cloth_upper"]["render"]["shading_model"] == "cloth"
        assert entities["Player__surface_cloth_lower"]["render"]["shading_model"] == "cloth"
        assert entities["Player__surface_leather"]["render"]["shading_model"] == "clear_coat"
        assert entities["Player__surface_metal_accessory"]["render"]["metallic"] > 0.7
        assert entities["Player__surface_nails"]["render"]["shading_model"] == "subsurface_profile"
        assert len([row for row in entities.values() if row.get("owner") == "Player"]) == 15
        textured_surfaces = (
            "Player", "Player__surface_eye_sclera", "Player__surface_eye_iris",
            "Player__surface_hair", "Player__surface_eyelashes", "Player__surface_eyebrows",
            "Player__surface_teeth", "Player__surface_tongue", "Player__surface_gums",
            "Player__surface_cloth_upper", "Player__surface_cloth_lower",
            "Player__surface_leather", "Player__surface_nails",
        )
        for entity_name in textured_surfaces:
            render = entities[entity_name]["render"]
            for channel in ("base_color_texture", "normal_texture", "roughness_texture"):
                assert Path(render[channel]).is_file()
        assert manifest.count("\ttexture\t") >= 30
        player_render = next(line for line in manifest.splitlines() if line.startswith("RENDER\tPlayer\t"))
        assert all(player_render.split("\t")[index] for index in (36, 37, 38))
        geometry_text = Path(document.metadata["default_character"]["geometry"]).read_text(
            encoding="ascii",
        )
        assert document.metadata["default_character"]["authored_uv_meshes"] >= 10
        assert geometry_text.count("\nvt ") == geometry_text.count("\nv ")
        assert "f 1/1/1 " in geometry_text
        authored_uv_values = [
            float(value)
            for line in geometry_text.splitlines() if line.startswith("vt ")
            for value in line.split()[1:]
        ]
        assert max(authored_uv_values) > 1.0  # Preserve source tiling instead of planar clamping.
    if (template_id, variant_id) == ("pixel_platformer", "8bit"):
        manifest = Path(receipt.validation["runtime_compile"]["runtime_manifest"]).read_text(encoding="utf-8")
        records = [line.split("\t") for line in manifest.splitlines() if line.startswith(("RENDER\t", "ASSET\t"))]
        ground = next(row for row in records if row[:2] == ["RENDER", "Ground"])
        assert "pixel_tile" in ground
        assert any(row[:3] == ["ASSET", ground[10], "texture"] and "pixel_moss_tile" in row[3] for row in records)
        coin = next(row for row in records if row[:2] == ["RENDER", "Coin1"])
        assert "unlit" in coin
        assert any(row[:3] == ["ASSET", coin[2], "mesh"] and row[3].endswith(".obj") for row in records)
        assert any(row[:3] == ["ASSET", coin[14], "texture"] and row[3].endswith(".png") for row in records)
        materials = MaterialService(tmp_path, database)
        assert materials.resolve(receipt.character_material_asset_id).properties["shading_model"] == "unlit"
        assert materials.compile(receipt.character_material_asset_id).path.is_file()
    if template_id == "top_down" and variant_id in {"none", "strategy"}:
        manifest = Path(receipt.validation["runtime_compile"]["runtime_manifest"]).read_text(encoding="utf-8")
        assert "NAVIGATION\t-48\t-48\t48\t48\t0.5\t0.35\t16" in manifest
        assert "NAVOBSTACLE\tNavigationBlocker" in manifest
        if variant_id == "strategy":
            for unit_name in ("StrategyUnit", "StrategyUnit2", "StrategyUnit3", "StrategyUnit4"):
                assert f"ENTITY\t{unit_name}" in manifest
            assert "Player.selected_unit_count" in manifest
            assert "NAVAREA\tTacticalSlowZone\t7\t-3\t13\t3\t6\t10" in manifest
            assert "NAVLINK\tTacticalBridge\t6.5\t0\t13.5\t0\t1\t1\twalk\t0\t0\t0\t0\t0" in manifest
            assert "NAVLINK\tTacticalVault\t14\t-4\t18\t-4\t0.5\t1\tvault\t0\t0\t0\t0.65\t0.8" in manifest
            assert "NAVAGENT\tStrategyUnit\t0.35\t1\t0\t0\t0\t0\t0\t0\t1\t1.5\t1\t50\t1.1" in manifest
            assert "NAVAGENT\tStrategyUnit4\t0.25\t1\t0\t0\t0\t1\tTacticalSlowZone\t2\t0\t1\t1\t2\t1\t70\t1.1" in manifest
            assert "strategy.control_groups" in manifest
            assert "INPUTBIND\tcontrol_group_assign\t17" in manifest
            assert "INPUTBIND\tcontrol_group_1\t49" in manifest
            assert "INPUTBIND\tcontrol_group_9\t57" in manifest
    authored_widgets = _world(template_id, variant_id).get("ui", {}).get("widgets", [])
    if authored_widgets:
        manifest = Path(receipt.validation["runtime_compile"]["runtime_manifest"]).read_text(encoding="utf-8")
        assert "UICANVAS\t" in manifest
        assert sum(line.startswith("UIWIDGET\t") for line in manifest.splitlines()) == len(authored_widgets)
    manifest = Path(receipt.validation["runtime_compile"]["runtime_manifest"]).read_text(encoding="utf-8")
    # Validate the authored files and the shader bindings. A filename suffix
    # alone can match an unrelated texture or reject a multi-map material.
    records = [line.split("\t") for line in manifest.splitlines()]
    assets = {Path(unquote(r[3])): (r[1], r[4], r[2]) for r in records if r[0] == "ASSET"}
    surfaces = {unquote(r[1]): r for r in records if r[0] == "RENDER"}
    preview = preview_template_world(template_id, variant_id)
    artwork = [e for e in preview["entities"]
               if e.get("render", {}).get("material_source") == "starter_template_art"]
    assert artwork
    checked = set()
    for actor in artwork:
        render = actor["render"]
        row = surfaces[actor["name"]]
        channels = ("base_color_texture", "normal_texture", "roughness_texture",
                    "metallic_texture", "emission_texture")
        assert render["source_texture"] == render["base_color_texture"]
        bindings = [(2, "mesh"), *enumerate(channels, start=10)]
        for column, key in bindings:
            if key not in render or render[key].startswith("builtin:"):
                continue
            source = Path(render[key])
            asset_id, digest, asset_type = assets[source]
            if source not in checked:
                assert asset_type == ("mesh" if key == "mesh" else "texture")
                assert source.suffix == (".obj" if key == "mesh" else ".png")
                assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
                checked.add(source)
            assert row[column] == asset_id, (actor["name"], key)
    if (template_id, variant_id) in {
        ("third_person", "none"), ("first_person", "arena_shooter"),
        ("fighting", "versus"), ("side_scroller", "platformer"),
        ("vehicle", "time_trial"),
    }:
        manifest = Path(receipt.validation["runtime_compile"]["runtime_manifest"]).read_text(encoding="utf-8")
        assert "\taudio\t" in manifest and "_theme_v1.wav" in manifest
        assert "\teffect\t" in manifest and "_fx_v1.json" in manifest
        assert "audio.play" in manifest
        assert "presentation.event_fx" in manifest
    if (template_id, variant_id) == ("first_person", "survival_horror"):
        manifest = Path(receipt.validation["runtime_compile"]["runtime_manifest"]).read_text(encoding="utf-8")
        for name in (
            "FirstPersonSleeveL", "FirstPersonSleeveR",
            "FirstPersonHandL", "FirstPersonHandR",
        ):
            assert f"ENTITY\t{name}" in manifest
            assert f"ATTACH\t{name}\tRuntimeCamera" in manifest
        assert "LIGHT\tPlayerFlashlight\t0\t-0.08\t1" in manifest
        assert "\t8\t1\t0.266\tspot\t18\t22\t36\t1" in manifest
        assert "\tspot\t18\t22\t36\t1" in manifest
        # The skinned player's -90 degree bind rotation must not steer the camera beam.
        assert "ATTACH\tPlayerFlashlight\tRuntimeCamera\t0\t-0.05\t0.26\t0\t0\t0\t1" in manifest
        assert "LIGHT\tEmergencyLight" in manifest
        assert "\t1\t0.16\t0.08\t1.65\t0\t0.266\tpoint\t8\t24.12\t36\t1" in manifest
        assert "BEHAVIORTREE\tStalkerDecision\tStalker\troot" in manifest
        assert "BEHAVIORNODE\tStalkerDecision\troot\tselector\t0\t0\tchase\tinvestigate\tpatrol" in manifest
        assert "BEHAVIORCOND\tStalkerDecision\tchase\tStalker.target_visible\tgreater\t0.5" in manifest
    if template_id == "vehicle":
        manifest = Path(receipt.validation["runtime_compile"]["runtime_manifest"]).read_text(encoding="utf-8")
        for side, x_offset in (("Left", "-0.62"), ("Right", "0.62")):
            assert f"LIGHT\tVehicleHeadlight{side}\t0\t-0.06\t1" in manifest
            assert "\t24\t1\t0.266\tspot\t36\t16\t27\t0" in manifest
            assert f"ATTACH\tVehicleHeadlight{side}\tPlayerVehicle\t{x_offset}\t0.72\t1.9" in manifest


def test_vehicle_template_compiles_native_drive_and_follow_camera_operations():
    world = _world("vehicle", "none")
    operations = {row["operation"] for row in world["tick"]}
    assert operations == {"vehicle.drive", "vehicle.suspension", "camera.follow"}
    vehicle = next(entity for entity in world["entities"] if entity.get("role") == "player_vehicle")
    assert vehicle["rigid_body"]["mass"] == 1500.0
    assert vehicle["collider"]["shape"] == "box"
    assert {"throttle", "brake", "steer", "handbrake", "headlights", "reset_vehicle"} <= set(
        world["input_bindings"]
    )


@pytest.mark.parametrize("recipe", [
    "vehicle/none", "vehicle/time_trial", "vehicle/offroad", "virtual_reality/standard", "handheld_ar/standard",
])
def test_non_character_pawns_never_inherit_an_imported_character_axis_correction(recipe):
    with_character = _world(*recipe.split("/"))
    preview = preview_template_world(recipe)
    for world in (with_character, preview):
        pawn = next(actor for actor in world["entities"] if actor["role"] in {
            "player_vehicle", "xr_origin", "ar_session",
        })
        assert pawn["transform"]["rotation"] == [0.0, 0.0, 0.0]
        assert not pawn.get("render", {}).get("skin_binding")


def test_course_floor_supports_every_trigger_and_the_braking_zone_in_both_looks():
    for style in ("", "8-bit"):
        world = preview_template_world("vehicle", "time_trial", visual_style=style)
        floor = next(e for e in world["entities"] if e["role"] == "walkable_surface")
        gates = [e for e in world["entities"] if e["role"] == "race_checkpoint"]
        assert len(gates) == 6
        for offset, axis in enumerate((0, 2)):
            center = floor["transform"]["position"][axis]
            extent = floor["transform"]["scale"][axis] * floor["collider"]["half_extents"][axis]
            for gate in gates:
                trigger = gate["collider"]["half_extents"][axis]
                assert abs(gate["transform"]["position"][axis] - center) + trigger <= extent
            for zone in world["level_map"]["recovery_zones"]:
                assert center - extent <= zone["bounds"][offset]
                assert center + extent >= zone["bounds"][offset + 2]


def test_material_binding_follows_roles_without_overwriting_custom_meshes():
    from tech_connector.game_engine.authoring.template_environment import add_starter_art

    recipe = resolve_game_template("vehicle", "time_trial")
    vehicle = {"name": "Runabout", "role": "player_vehicle", "render": {"mesh": "builtin:cube"}}
    custom = {"name": "PlayerVehicle", "role": "player_vehicle", "render": {"mesh": "custom.obj"}}
    world = {"entities": [vehicle, custom], "rendering": {}}
    add_starter_art(world, Path("Art"), recipe, courtyard=False)
    assert vehicle["render"]["mesh"].endswith(".obj")
    assert custom["render"] == {"mesh": "custom.obj"}


def test_time_trial_template_adds_native_checkpoint_and_lap_operation():
    world = _world("vehicle", "time_trial")
    operations = {row["operation"] for row in world["tick"]}
    assert operations == {
        "vehicle.drive", "vehicle.suspension", "camera.follow", "race.time_trial",
        "presentation.event_fx",
    }
    checkpoints = [entity for entity in world["entities"] if entity.get("role") == "race_checkpoint"]
    assert [entity["checkpoint_index"] for entity in checkpoints] == [0, 1, 2, 3, 4, 5]
    assert all(entity["collider"] == {
        "shape": "box", "half_extents": [3.0, 2.0, 0.6],
        "trigger": True, "layer": 8, "mask": 4,
    } for entity in checkpoints)


def test_offroad_template_uses_stronger_native_suspension_and_terrain_obstacles():
    world = _world("vehicle", "offroad")
    suspension = next(row for row in world["tick"] if row["operation"] == "vehicle.suspension")
    assert suspension["arguments"][4:] == [38000.0, 5200.0, 9000.0]
    assert sum(entity.get("role") == "offroad_obstacle" for entity in world["entities"]) == 3
    assert world["simulation"]["surface_profile"] == "offroad"


def test_vr_template_has_native_desktop_fallback_but_remains_device_pending():
    world = _world("virtual_reality", "standard")
    operations = {row["operation"] for row in world["tick"]}
    assert operations == {"xr.teleport", "xr.grab", "camera.follow"}
    assert {"teleport", "grab"} <= set(world["input_bindings"])
    assert world["template_contract"]["runtime_status"] == "playable_fallback"


def test_ar_template_has_native_desktop_fallback_but_remains_device_pending():
    world = _world("handheld_ar", "standard")
    operations = {row["operation"] for row in world["tick"]}
    assert operations == {"ar.place", "ar.reset_session", "camera.follow"}
    assert {"place_object", "reset_ar_session"} <= set(world["input_bindings"])
    assert world["template_contract"]["runtime_status"] == "playable_fallback"


def test_arena_shooter_template_adds_native_fire_ammo_damage_and_score_core():
    world = _world("first_person", "arena_shooter")
    fire = next(row for row in world["tick"] if row["operation"] == "combat.fire_penetrating_hitscan")
    assert fire["arguments"] == ["Player", 42.0, 120.0, 2, 0.72, 3.0, 30, 0.12]
    weapon = next(row for row in world["tick"] if row["operation"] == "combat.weapon_state")
    assert weapon["arguments"] == [
        "Player", 30, 120, 1.5, 1, "RuntimeCamera", 58.0, 42.0, 72.0, 1.25, 0.18,
    ]
    inventory = next(row for row in world["tick"] if row["operation"] == "combat.weapon_inventory")
    assert inventory["arguments"] == [
        "Player", "starter_rifle", 30, 120, "heavy_launcher", 6, 18, 80.0, 22.0, 0.75, 0,
    ]
    pickup = next(row for row in world["tick"] if row["operation"] == "combat.weapon_pickup")
    assert pickup["arguments"] == ["Player", "HeavyLauncherPickup", "heavy_launcher", 1.5]
    operations = {row["operation"] for row in world["tick"]}
    assert {
        "combat.weapon_state", "combat.weapon_inventory", "combat.weapon_pickup",
        "combat.fire_penetrating_hitscan", "ai.react_to_damage",
        "gameplay.proximity_interactions", "gameplay.arena_match", "gameplay.player_respawn",
        "ai.chase", "ai.navigate_to", "ai.melee_attack", "ai.perception",
        "ai.evaluate_environment_query", "ai.move_to_environment_query",
        "ai.ranged_attack", "ai.respawn_enemy",
    } <= operations
    respawn = next(row for row in world["tick"] if row["operation"] == "ai.respawn_enemy")
    assert respawn["arguments"] == ["ArenaEnemy", 0.0, 1.0, 6.0, 100.0, 3.0]
    match = next(row for row in world["tick"] if row["operation"] == "gameplay.arena_match")
    assert match["arguments"] == ["Player", 300.0, 1000.0, 5.0]
    respawn_player = next(row for row in world["tick"] if row["operation"] == "gameplay.player_respawn")
    assert respawn_player["arguments"] == ["Player", 100.0, 3.0, 1.5, 0.0, 1.0, -8.0]
    enemy_attack = next(row for row in world["tick"] if row["operation"] == "ai.melee_attack")
    assert enemy_attack["arguments"] == ["Player", 1.8, 20.0, 0.8]
    navigation = next(row for row in world["tick"] if row["operation"] == "ai.navigate_to")
    assert navigation["arguments"] == ["ArenaEnemy", "Player", 2.4, 1.8, 0.75]
    assert world["navigation"]["obstacles"] == ["ArenaCover"]
    arena_cover = next(row for row in world["entities"] if row["name"] == "ArenaCover")
    assert arena_cover["navigation_obstacle"] is True
    assert arena_cover["transform"]["scale"] == [2.0, 2.0, 3.0]
    assert arena_cover["collider"]["half_extents"] == [0.5, 0.5, 0.5]
    ranged_attack = next(row for row in world["tick"] if row["operation"] == "ai.ranged_attack")
    assert ranged_attack["arguments"] == ["ArenaRangedEnemy", "Player", 28.0, 14.0, 1.25, 18.0]
    cover_move = next(row for row in world["tick"] if row["operation"] == "ai.move_to_environment_query")
    assert cover_move["arguments"] == ["ArenaCoverQuery", 3.2, 0.75, 0.75]
    perception = next(row for row in world["tick"] if row["operation"] == "ai.perception")
    assert perception["arguments"] == ["ArenaRangedEnemy", "Player", 30.0, 2.0, 360.0, 12.0, 0.75]
    query = next(row for row in world["tick"] if row["operation"] == "ai.evaluate_environment_query")
    assert query["arguments"] == ["ArenaCoverQuery"]
    assert world["environment_queries"][0]["tests"][1] == {
        "kind": "cover", "reference": "Player", "weight": 100.0, "require": True,
    }
    ranged_respawn = next(
        row for row in world["tick"]
        if row["operation"] == "ai.respawn_enemy" and row["arguments"][0] == "ArenaRangedEnemy"
    )
    assert ranged_respawn["arguments"] == ["ArenaRangedEnemy", -6.0, 1.0, 8.0, 100.0, 3.0]
    assert len([row for row in world["entities"] if row.get("role") == "enemy"]) == 2
    spawn_points = [row for row in world["entities"] if row.get("role") == "player_spawn"]
    assert [row["name"] for row in spawn_points] == [
        "ArenaPlayerStartA", "ArenaPlayerStartB", "ArenaPlayerStartC",
    ]
    ammo_widget = next(row for row in world["ui_document"]["widgets"] if row["id"] == "ammo_counter")
    assert ammo_widget["binding"] == "Player.ammo"
    weapon_widget = next(row for row in world["ui_document"]["widgets"] if row["id"] == "weapon_slot")
    assert weapon_widget["binding"] == "Player.weapon_number"
    assert weapon_widget["secondary_binding"] == "Player.weapon_count"
    match_widget = next(row for row in world["ui_document"]["widgets"] if row["id"] == "match_timer")
    assert match_widget["binding"] == "Player.match_remaining"
    assert match_widget["value_format"] == "clock"
    assert ammo_widget["secondary_binding"] == "Player.reserve_ammo"
    assert ammo_widget["separator"] == " / "
    assert world["combat"]["authoritative_damage"] is True
    assert world["combat"]["surface_marks"]["blood_pool_limit"] == 128
    assert world["template_contract"]["runtime_status"] == "playable_combat_core"


def test_twin_stick_template_has_independent_native_aim_projectiles_and_enemy_ai():
    world = _world("top_down", "twin_stick")
    operations = {row["operation"] for row in world["tick"]}
    assert {"character.aim", "combat.fire_projectile", "ai.chase"} <= operations
    assert world["template_contract"]["runtime_status"] == "playable_combat_core"


def test_third_person_combat_template_has_sweep_dodge_damage_ai_and_respawn_core():
    world = _world("third_person", "combat")
    operations = {row["operation"] for row in world["tick"]}
    assert {
        "combat.target_lock", "combat.melee_sweep", "combat.dodge",
        "ai.chase", "ai.melee_attack", "ai.react_to_damage",
        "ai.respawn_enemy", "gameplay.player_respawn",
    } <= operations
    enemy = next(entity for entity in world["entities"] if entity.get("role") == "enemy")
    assert enemy["health"] == 100
    assert enemy["rigid_body"]["dynamic"] is True
    assert world["combat"]["melee_trace"]["shape"] == "capsule_sweep"
    sweep = next(row for row in world["tick"] if row["operation"] == "combat.melee_sweep")
    assert sweep["arguments"] == ["Player", 38.0, 2.55, 0.5, 112.0, 4, 0.42]
    assert world["template_contract"]["runtime_status"] == "playable_combat_core"


@pytest.mark.parametrize("template_id,variant_id", [
    ("playable_sandbox", "standard"),
    ("first_person", "none"),
    ("third_person", "none"),
    ("third_person", "platforming"),
    ("third_person", "side_scroller"),
    ("side_scroller", "platformer"),
    ("pixel_platformer", "8bit"),
])
def test_general_playable_templates_include_a_repeatable_combat_test_encounter(
    template_id, variant_id,
):
    world = _world(template_id, variant_id)
    enemy = next(row for row in world["entities"] if row.get("name") == "TrainingEnemy")
    sword = next(row for row in world["entities"] if row.get("name") == "TrainingSwordPickup")
    operations = {row["operation"] for row in world["tick"]}

    assert enemy["role"] == "enemy"
    assert enemy["health"] == 100
    assert enemy["rigid_body"]["dynamic"] is True
    assert enemy["rigid_body"]["continuous_collision"] is True
    assert sword["item"]["kind"] == "sword"
    assert sword["item"]["auto_equip"] is True
    assert {"ai.chase", "ai.melee_attack", "ai.respawn_enemy"} <= operations
    assert {"health_bar", "inventory_bar", "score_counter"} <= set(world["ui"]["widgets"])
    respawn = next(row for row in world["tick"] if row["node_id"] == "training_enemy_respawn")
    assert respawn["arguments"][0] == "TrainingEnemy"
    assert respawn["arguments"][-2:] == [100.0, 3.0]
    assert "Attack" in world["template_contract"]["required_actions"]
    implicit_operations = {
        row["operation"] for _phase, row in _implicit_item_graphs(world["entities"], [])
    }
    assert {"gameplay.item_pickup", "combat.equipped_item"} <= implicit_operations


def test_combat_templates_place_functional_shared_items_instead_of_decorative_props():
    combat = _world("third_person", "combat")
    combat_items = {
        row["item"]["kind"]: row
        for row in combat["entities"] if isinstance(row.get("item"), dict)
    }
    assert {"sword", "shield", "throwable", "health"} <= set(combat_items)
    assert combat_items["sword"]["transform"]["scale"] == [0.14, 0.14, 1.25]
    assert combat_items["shield"]["item"]["auto_equip"] is False
    assert combat_items["throwable"]["item"]["amount"] == 4
    assert not {
        "gameplay.item_pickup", "combat.equipped_item",
    }.intersection(row["operation"] for row in combat["tick"])
    implicit = _implicit_item_graphs(combat["entities"], [])
    implicit_operations = {row["operation"] for _phase, row in implicit}
    assert implicit_operations == {"gameplay.item_pickup", "combat.equipped_item"}
    assert _implicit_item_graphs(_world("blank", "none")["entities"], []) == []
    inventory_widget = next(
        row for row in combat["ui_document"]["widgets"] if row["id"] == "inventory_bar"
    )
    assert inventory_widget["binding"] == "Player.inventory_count"

    shooter = _world("first_person", "arena_shooter")
    shooter_items = {
        row["item"]["kind"]: row
        for row in shooter["entities"] if isinstance(row.get("item"), dict)
    }
    assert {"gun", "throwable", "shield", "ammo", "health"} <= set(shooter_items)
    assert shooter_items["gun"]["weapon_id"] == "heavy_launcher"
    assert shooter_items["ammo"]["item"]["amount"] == 45


def test_third_person_platforming_template_has_native_dash_and_wall_jump_core():
    world = _world("third_person", "platforming")
    operations = {row["operation"] for row in world["tick"]}
    assert {"character.dash", "character.wall_jump"} <= operations
    assert sum(entity.get("role") == "platforming_obstacle" for entity in world["entities"]) == 3
    assert world["template_contract"]["runtime_status"] == "playable_core"


def test_side_scroller_template_collects_drops_and_interacts():
    world = _world("third_person", "side_scroller")
    operations = {row["operation"] for row in world["tick"]}
    assert {"gameplay.collect_pickups", "platform.drop_through", "gameplay.interact_nearby"} <= operations
    assert any(entity.get("role") == "interactable" for entity in world["entities"])
    assert world["movement_constraints"] == {"player": "Player", "locked_axis": "z", "plane_origin": 0.0}
    assert world["template_contract"]["runtime_status"] == "playable_core"


@pytest.mark.parametrize("template_id,variant_id", [
    ("third_person", "side_scroller"),
    ("side_scroller", "platformer"),
    ("pixel_platformer", "8bit"),
])
def test_side_view_templates_face_travel_and_use_forward_locomotion(template_id, variant_id):
    world = _world(template_id, variant_id)
    player = next(entity for entity in world["entities"] if entity.get("role") == "player")
    move = next(row for row in world["tick"] if row["operation"] == "character.move")
    locomotion = next(row for row in world["tick"] if row["operation"] == "animation.locomotion")

    assert player["transform"]["rotation"] == [-90.0, 90.0, 0.0]
    assert move["arguments"][5] == "plane_2d"
    assert move["arguments"][-1] == "face_travel"
    assert locomotion["arguments"][-1] == "face_travel"
    assert not {"Ramp", "PhysicsCube"} & {entity["name"] for entity in world["entities"]}


@pytest.mark.parametrize("template_id,variant_id", [
    ("side_scroller", "platformer"),
    ("pixel_platformer", "8bit"),
])
def test_standalone_platformers_have_native_assists_and_authored_course(template_id, variant_id):
    world = _world(template_id, variant_id)
    operations = {row["operation"] for row in world["tick"]}
    assert {
        "gameplay.collect_pickups", "platform.drop_through",
        "character.dash", "character.wall_jump",
    } <= operations
    assert world["movement_constraints"] == {"player": "Player", "locked_axis": "z", "plane_origin": 0.0}
    assert sum(entity.get("role") == "platforming_obstacle" for entity in world["entities"]) == 4
    assert world["template_contract"]["runtime_status"] == "playable_core"


@pytest.mark.parametrize("template_id, variant_id", [
    ("pixel_platformer", "8bit"), ("side_scroller", "platformer"), ("third_person", "side_scroller"),
])
def test_scoring_route_tracks_real_coins_and_keeps_health_separate(template_id, variant_id):
    world = preview_template_world(template_id, variant_id, "8b")
    actors = {e["name"]: e for e in world["entities"]}
    coins = {name for name, e in actors.items() if e["role"] == "pickup"}
    assert len(coins) == 5
    assert all(actors[name]["render"]["emission_texture"] for name in coins)
    assert actors["HealthPickup"]["role"] == "health_pickup"
    inventory = _implicit_item_graphs(world["entities"], [])
    assert any(op["arguments"][1:4] == ["HealthPickup", "health_potion", "health"] for _, op in inventory)
    collector = next(node for node in world["tick"] if node["operation"] == "gameplay.collect_pickups")
    assert collector["arguments"][2:] == [len(coins), "objective_tracker", "All coins collected!"]
    hud = {w["id"]: w for w in world["ui_document"]["widgets"]}
    assert hud["pickup_counter"]["secondary_binding"] == "Player.pickup_goal"
    assert "coins" in hud["objective_tracker"]["text"]
    markers = {m["id"]: m for m in world["level_map"]["landmarks"]}
    route = [markers[key] for key in world["level_map"]["objective_route"]]
    assert route[0]["actor"] == "Player" and route[-1]["kind"] == "goal"
    assert {m["actor"] for m in route[1:]} == coins
    assert all(m["position"] == actors[m["actor"]]["transform"]["position"] for m in route)


@pytest.mark.parametrize("template,variant", [
    ("third_person", "none"), ("third_person", "combat"), ("third_person", "platforming"),
    ("first_person", "none"), ("playable_sandbox", "standard"),
])
def test_courtyard_starters_bind_pbr_maps_and_preserve_gameplay_across_looks(template, variant):
    world = preview_template_world(template, variant)
    actors = {e["name"]: e for e in world["entities"]}
    assets = {row["source"]: row["type"] for row in world["assets"]}
    assert len(assets) == len(world["assets"])
    for name in ("Ground", "Ramp"):
        render = actors[name]["render"]
        assert render["surface_role"] == "tile"
        assert render["base_color_texture"] == render["source_texture"]
        assert render["roughness_texture"] != render["base_color_texture"]
        for key in ("normal_texture", "base_color_texture", "roughness_texture"):
            assert assets[render[key]] == "texture"
    assert assets[actors["Ramp"]["render"]["metallic_texture"]] == "texture"
    assert actors["Ground"]["render"]["metallic"] == 0
    scenery = [e for e in actors.values() if e["role"] == "scenery"]
    assert 0 < len(scenery) <= 3
    assert all("collider" not in e and not e["render"]["casts_shadow"] for e in scenery)

    def gameplay(rows):
        return [
            (e["entity_id"], e.get("transform"), e.get("collider"), e.get("rigid_body"))
            for e in rows if e["role"] != "scenery"
        ]

    for settings in ({"quality_profile": "low_spec"}, {"visual_style": "8-bit"}):
        alternate = preview_template_world(template, variant, **settings)
        assert gameplay(world["entities"]) == gameplay(alternate["entities"])
        layers = [e for e in alternate["entities"] if e["role"] == "scenery"]
        assert len({e["render"]["mesh"] for e in layers}) == 1
        if settings.get("visual_style"):
            assert all("normal_texture" not in e.get("render", {}) for e in alternate["entities"])
            assert alternate["rendering"]["pixel_sky"]


def test_courtyard_dresses_renamed_surfaces_and_leaves_authored_meshes_alone():
    from tech_connector.game_engine.authoring.template_environment import add_courtyard_art

    def tile(name, finish, mesh="builtin:cube"):
        return {"name": name, "role": "walkable_surface", "render": {"mesh": mesh, "surface_role": finish}}

    world = {"rendering": {}, "entities": [
        tile("Promenade", "paving"), tile("Start", "incline"), tile("Ramp", "incline", "own.obj"),
    ]}
    add_courtyard_art(world, Path("Art"), pixel=False)
    floor, slope, custom = world["entities"][:3]
    assert floor["render"]["metallic"] == 0
    assert slope["render"]["metallic_texture"]
    assert custom == tile("Ramp", "incline", "own.obj")


def test_starter_meshes_have_valid_normals_uvs_and_portable_texture_references():
    meshes = set()
    for recipe in available_game_templates():
        for style in ("", "8-bit"):
            world = preview_template_world(recipe["qualified_id"], visual_style=style)
            assets = {row["source"]: row["type"] for row in world["assets"]}
            assert len(assets) == len(world["assets"])
            for actor in world["entities"]:
                render = actor.get("render", {})
                if actor["role"] == "scenery":
                    assert "collider" not in actor and "rigid_body" not in actor
                    assert render["casts_shadow"] is False
                mesh = render.get("mesh", "")
                if actor.get("item") or actor["role"] in {"enemy", "pickup", "route_goal", "platforming_obstacle"}:
                    # A pixel tile can keep its cube. No visible gameplay piece
                    # should fall back to an untextured primitive.
                    assert mesh and (not mesh.startswith("builtin:") or render.get("base_color_texture")), (
                        recipe["qualified_id"], style, actor["name"]
                    )
                if mesh and not mesh.startswith("builtin:"):
                    assert assets[mesh] == "mesh"
                    meshes.add(Path(mesh))
                for channel, source in render.items():
                    if channel.endswith("_texture"):
                        # Character sources are bound later by create_project, never in a world preview.
                        if not source and actor["role"] in {"player", "fighter_opponent"}:
                            assert channel == "base_color_texture"
                            continue
                        assert assets[source] == "texture" and Path(source).is_file()
            floors = [e["render"] for e in world["entities"] if e["role"] == "walkable_surface"]
            if world["rendering"].get("render_look") == "pixel_8bit":
                assert all("normal_texture" not in e.get("render", {}) for e in world["entities"])
                assert all(f["surface_role"] == "pixel_tile" for f in floors)
            else:
                floor = floors[0]
                assert floor["base_color_texture"] == floor["source_texture"]
                assert floor["surface_role"] == "tile"
                assert len({floor[key] for key in ("base_color_texture", "normal_texture", "roughness_texture")}) == 3
    assert meshes
    for mesh in meshes:
        counts = {"v": 0, "vt": 0, "vn": 0}
        triangles = 0
        for line in mesh.read_text(encoding="ascii").splitlines():
            tag, *values = line.split()
            if tag in counts:
                counts[tag] += 1
                if tag == "vn":
                    assert sum(float(v) ** 2 for v in values) == pytest.approx(1, abs=0.001)
            elif tag == "f":
                assert len(values) >= 3
                triangles += len(values) - 2
                for vertex in values:
                    indices = vertex.split("/")
                    assert len(indices) == 3
                    assert all(0 < int(i) <= size for i, size in zip(indices, counts.values()))
        assert triangles > 0


def test_pixel_look_changes_materials_and_lighting_without_changing_any_gameplay():
    tiles = set()
    for row in available_game_templates():
        args = row["template_id"], row["variant_id"]
        original = preview_template_world(*args)
        retro = preview_template_world(*args, visual_style="8-bit")
        for key in ("tick", "begin_play", "input_bindings", "gameplay_state", "level_map", "template_contract"):
            assert retro[key] == original[key], (args, key)
        assert [e["entity_id"] for e in retro["entities"]] == [e["entity_id"] for e in original["entities"]]
        rendering = retro["rendering"]
        assert rendering["render_look"] == "pixel_8bit"
        assert rendering["palette_limit"] == 32
        assert rendering["dithering"] == "ordered"
        assert rendering["texture_filter"] == "nearest"
        assert not rendering["dynamic_resolution"] and not rendering["realistic_sky"]
        surfaces = [e["render"] for e in retro["entities"] if e.get("render", {}).get("surface_role") == "pixel_tile"]
        assert surfaces, args
        for surface in surfaces:
            assert surface["base_color_texture"] == surface["source_texture"]
            tiles.add(Path(surface["base_color_texture"]))
    assert len(tiles) >= 3
    for tile in tiles:
        data = tile.read_bytes()
        # PNG IHDR records width, height, bits per index and indexed-color type.
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert data[16:26] == bytes.fromhex("00000010 00000010 08 03")
        assert len(data) < 1024


def test_explicit_looks_use_the_selected_resolution_and_keep_the_scene_lights():
    def render(style):
        return preview_template_world("third_person", "none", style, "balanced")["rendering"]

    photo = render("photoreal")
    assert photo["render_look"] == "filmic"
    assert photo["dynamic_resolution"]
    assert not photo.get("palette_limit")
    assert render("cel shaded")["render_look"] == "graphic"
    assert render("8b") == render("pixel_8bit")
    retro = render("16-bit")
    assert retro["render_look"] == "pixel_16bit"
    assert (retro["output_width"], retro["output_height"], retro["palette_limit"]) == (426, 240, 256)
    assert retro["lighting_profile"] == photo["lighting_profile"]
    assert retro["quality_profile"] == "balanced"
    assert retro["dynamic_resolution"] is False


def test_leaving_pixel_look_restores_desktop_resolution_and_disables_pixel_sky():
    from tech_connector.game_engine.rendering.lighting_profile_service import apply_render_look

    for quality in ("", "high", "low_spec"):
        pixel = preview_template_world("third_person", "none", "8-bit", quality)["rendering"]
        assert pixel["pixel_sky"]
        restored = apply_render_look(pixel, "filmic")
        desktop = resolve_game_quality_profile(quality or "balanced")
        assert (restored["output_width"], restored["output_height"]) == (desktop.output_width, desktop.output_height)
        assert not restored.get("pixel_sky")
        assert not restored.get("palette_limit")
        assert restored.get("texture_filter", "linear") == "linear"


def test_pixel_platformer_forces_pixel_perfect_runtime_presentation():
    rendering = _world("pixel_platformer", "8bit")["rendering"]
    assert (rendering["output_width"], rendering["output_height"]) == (320, 180)
    assert rendering["texture_filter"] == "nearest"
    assert rendering["integer_scale"] is True
    assert rendering["motion_blur"] is False
    assert rendering["upscaler"] == "native"


def test_fighting_template_authors_executable_round_and_pair_camera():
    world = _world("fighting", "versus")
    operations = {row["operation"] for row in world["tick"]}
    assert {"fighting.versus", "camera.frame_pair", "character.move", "character.jump"} <= operations
    assert "camera.follow" not in operations
    opponent = next(entity for entity in world["entities"] if entity.get("role") == "fighter_opponent")
    assert opponent["name"] == "Opponent"
    assert opponent["rigid_body"]["dynamic"] is True
    player = next(entity for entity in world["entities"] if entity.get("role") == "player")
    assert player["rigid_body"]["linear_damping"] == 0.22
    assert player["rigid_body"]["angular_damping"] == 0.9
    assert player["collider"]["friction"] == 0.82
    assert player["character_controller"]["move_speed"] == 6.8
    assert opponent["character_controller"]["air_control"] == 0.18
    entities = {entity["name"]: entity for entity in world["entities"]}
    assert {"FightingStage", "StageBackdrop", "StageLeftPillar", "StageRightPillar"} <= set(entities)
    assert not {"Ground", "Ramp", "PhysicsCube"} & set(entities)
    assert entities["FightingStage"]["transform"]["scale"] == [14.0, 1.0, 6.0]
    assert entities["RuntimeCamera"]["camera"]["look_at"] == [0.0, 1.1, 0.0]
    assert world["movement_constraints"] == {"player": "Player", "locked_axis": "z", "plane_origin": 0.0}
    assert world["ui"]["widgets"] == [
        "player_health_bar", "opponent_health_bar", "round_timer", "round_score",
        "minimap",
    ]
    assert {"attack", "guard", "throw", "jump"} <= set(world["input_bindings"])
    assert "interact" not in world["input_bindings"]
    assert not {"crouch", "crawl", "walk", "sprint", "melee"} & set(world["input_bindings"])
    input_actions = _input_properties(resolve_game_template("fighting", "versus"))["actions"]
    assert not {"Crouch", "Crawl", "Walk", "Sprint", "Melee"} & set(input_actions)
    assert {"Player2Move", "Player2Jump", "Player2Attack", "Player2Guard", "Player2Throw"} <= set(input_actions)
    for action in ("Player2Move", "Player2Jump", "Player2Attack", "Player2Guard", "Player2Throw"):
        assert {binding["player_slot"] for binding in input_actions[action]["bindings"]} == {1}
    assert world["local_multiplayer"] == {
        "enabled": True, "maximum_players": 2,
        "join_policy": "player_2_input_or_second_gamepad",
        "opponent_mode_before_join": "ai",
        "players": [
            {"slot": 0, "entity": "Player", "gamepad_index": 0},
            {"slot": 1, "entity": "Opponent", "gamepad_index": 1},
        ],
    }
    assert {
        "player2_move_left", "player2_move_right", "player2_jump",
        "player2_attack", "player2_guard", "player2_throw",
    } <= set(world["input_bindings"])
    assert world["template_contract"]["runtime_status"] == "playable_fighting_core"


@pytest.mark.parametrize("template_id,variant_id", [
    ("first_person", "arena_shooter"),
    ("first_person", "survival_horror"),
    ("third_person", "combat"),
    ("top_down", "strategy"),
    ("vehicle", "time_trial"),
    ("fighting", "versus"),
])
def test_template_hud_declarations_lower_to_valid_runtime_ui_documents(template_id, variant_id):
    world = _world(template_id, variant_id)
    assert not [issue for issue in validate_ui_document(world["ui_document"]) if issue.severity == "error"]
    assert {widget["id"] for widget in world["ui_document"]["widgets"]} == set(world["ui"]["widgets"])
    if (template_id, variant_id) == ("vehicle", "time_trial"):
        by_id = {widget["id"]: widget for widget in world["ui_document"]["widgets"]}
        assert by_id["lap_timer"]["value_format"] == "clock"
        assert by_id["best_time"]["precision"] == 3


def test_top_down_template_has_native_cursor_projected_click_move():
    world = _world("top_down", "none")
    operation = next(row for row in world["tick"] if row["operation"] == "navigation.click_move")
    assert operation["arguments"] == ["Player", 7.4, 0.25, 18.0]
    assert world["navigation"] == {
        "enabled": True, "bounds": [-48.0, -48.0, 48.0, 48.0], "cell_size": 0.5,
        "agent_radius": 0.35, "tile_size_cells": 16,
        "click_to_move": True, "obstacles": ["NavigationBlocker"],
    }
    blocker = next(entity for entity in world["entities"] if entity.get("name") == "NavigationBlocker")
    assert blocker["navigation_obstacle"] is True
    assert world["template_contract"]["runtime_status"] == "playable_core"


def test_top_down_strategy_template_selects_commands_and_zooms_natively():
    world = _world("top_down", "strategy")
    operations = {row["operation"] for row in world["tick"]}
    assert {
        "strategy.select_units", "strategy.control_groups", "strategy.command_move",
        "strategy.camera_zoom",
    } <= operations
    zoom = next(row for row in world["tick"] if row["operation"] == "strategy.camera_zoom")
    assert zoom["arguments"] == ["RuntimeCamera", 8.0, 28.0, 2.0]
    units = [entity for entity in world["entities"] if entity.get("role") == "strategy_unit"]
    assert [unit["name"] for unit in units] == [
        "StrategyUnit", "StrategyUnit2", "StrategyUnit3", "StrategyUnit4",
    ]
    assert all(unit["rigid_body"]["dynamic"] is True for unit in units)
    assert len({tuple(unit["transform"]["position"]) for unit in units}) == 4
    assert "group_selection" in world["template_contract"]["features"]
    assert "control_groups" in world["template_contract"]["features"]
    assert world["input_bindings"]["control_group_assign"] == "CTRL"
    assert [world["input_bindings"][f"control_group_{group}"] for group in range(1, 10)] == [
        str(group) for group in range(1, 10)
    ]
    assert world["navigation"]["areas"] == [{
        "name": "TacticalSlowZone", "bounds": [7.0, -3.0, 13.0, 3.0],
        "cost": 6.0, "priority": 10,
    }]
    assert world["navigation"]["links"] == [
        {
            "name": "TacticalBridge", "start": [6.5, 0.0], "end": [13.5, 0.0],
            "cost": 1.0, "bidirectional": True,
        },
        {
            "name": "TacticalVault", "start": [14.0, -4.0], "end": [18.0, -4.0],
            "cost": 0.5, "bidirectional": True, "traversal_mode": "vault",
            "traversal_duration": 0.65, "traversal_height": 0.8,
        },
    ]
    strategy_units = [
        entity for entity in world["entities"] if entity.get("role") == "strategy_unit"
    ]
    assert all(
        unit["navigation_agent"]["allowed_link_modes"] == ["walk"]
        for unit in strategy_units if unit["name"] != "StrategyUnit4"
    )
    scout = next(unit for unit in strategy_units if unit["name"] == "StrategyUnit4")
    assert scout["navigation_agent"] == {
        "radius": 0.25, "allowed_link_modes": ["walk", "vault"],
        "area_costs": {"TacticalSlowZone": 2.0},
        "avoidance_horizon": 2.0, "avoidance_weight": 1.0,
        "avoidance_priority": 70, "avoidance_radius_multiplier": 1.1,
    }
    slow_zone = next(entity for entity in world["entities"] if entity.get("role") == "navigation_area")
    assert "collider" not in slow_zone
    navigation_links = [
        entity for entity in world["entities"] if entity.get("role") == "navigation_link"
    ]
    assert len(navigation_links) == 2
    assert all("collider" not in link for link in navigation_links)
    command_panel = next(
        widget for widget in world["ui_document"]["widgets"] if widget["id"] == "command_panel"
    )
    assert command_panel["binding"] == "Player.selected_unit_count"
    assert command_panel["prefix"] == "Selected "
    assert command_panel["suffix"] == " units"
    group_status = next(
        widget for widget in world["ui_document"]["widgets"] if widget["id"] == "control_group_status"
    )
    assert group_status["binding"] == "Player.active_control_group"
    assert group_status["prefix"] == "Group "
    assert world["template_contract"]["runtime_status"] == "playable_core"


def test_survival_horror_template_executes_stamina_flashlight_and_doors():
    world = _world("first_person", "survival_horror")
    operations = {row["operation"] for row in world["tick"]}
    assert {
        "survival.stamina", "light.toggle", "interaction.automatic_doors",
        "ai.perception", "ai.evaluate_behavior", "ai.guard_behavior",
    } <= operations
    perception = next(row for row in world["tick"] if row["operation"] == "ai.perception")
    assert perception["arguments"] == ["Stalker", "Player", 24.0, 3.0, 130.0, 12.0, 0.65]
    behavior = next(row for row in world["tick"] if row["operation"] == "ai.guard_behavior")
    assert behavior["arguments"][:6] == ["Stalker", "Player", 2.15, 1.6, 0.75, 1.25]
    assert len(behavior["arguments"][6:]) == 12
    assert world["navigation"]["obstacles"] == ["CorridorBlocker"]
    decision = next(row for row in world["tick"] if row["operation"] == "ai.evaluate_behavior")
    assert decision["arguments"] == ["StalkerDecision"]
    tree = world["behavior_trees"][0]
    assert tree["id"] == "StalkerDecision"
    assert [node["id"] for node in tree["nodes"]] == ["root", "chase", "investigate", "patrol"]
    assert "melee" not in world["input_bindings"]
    assert world["template_contract"]["runtime_status"] == "playable_core"


def test_arena_shooter_cooks_first_class_environment_query_asset(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    receipt = GameTemplateService(tmp_path, database).create_project(
        template_id="first_person", variant_id="arena_shooter", project_name="AuthoredArenaQuery",
    )
    query = database.asset(receipt.environment_query_asset_id)
    assert query is not None and query.asset_type == "tc.environment_query"
    assert (query.asset_id, "environment_query") in set(
        database.dependency_edges(receipt.level_asset_id)
    )
    properties = json.loads(query.source_path.read_text(encoding="utf-8"))["properties"]
    assert properties["actor"] == "ArenaRangedEnemy"
    assert properties["target"] == "Player"
    assert [row["kind"] for row in properties["tests"]] == ["reachable", "cover", "distance"]
    level = database.asset(receipt.level_asset_id)
    assert level is not None
    document, _ = load_federated_scene(level.source_path)
    assert document.metadata["runtime_ai_assets"]["environment_query_asset_id"] == query.asset_id
    assert document.metadata["runtime_world"]["environment_queries"][0]["source_asset_id"] == query.asset_id
    manifest = Path(receipt.validation["runtime_compile"]["runtime_manifest"]).read_text(encoding="utf-8")
    assert "EQS\tArenaCoverQuery\tArenaRangedEnemy\tPlayer\tbest" in manifest
    assert "EQSGEN\tArenaCoverQuery\tnavigation_obstacle_edges\t30\t16\t0.75" in manifest
    assert "EQSTEST\tArenaCoverQuery\tcover\tPlayer\t100\t0\t1" in manifest


def test_survival_horror_cooks_first_class_behavior_and_blackboard_assets(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    receipt = GameTemplateService(tmp_path, database).create_project(
        template_id="first_person", variant_id="survival_horror", project_name="AuthoredStalker",
    )
    behavior = database.asset(receipt.behavior_tree_asset_id)
    blackboard = database.asset(receipt.blackboard_asset_id)
    assert behavior is not None and behavior.asset_type == "tc.behavior_tree"
    assert blackboard is not None and blackboard.asset_type == "tc.blackboard"
    assert database.dependency_edges(behavior.asset_id) == ((blackboard.asset_id, "blackboard"),)
    level_edges = set(database.dependency_edges(receipt.level_asset_id))
    assert (behavior.asset_id, "behavior_tree") in level_edges
    assert (blackboard.asset_id, "blackboard") in level_edges
    properties = json.loads(behavior.source_path.read_text(encoding="utf-8"))["properties"]
    assert properties["root_node_id"] == "root"
    assert properties["blackboard_asset_id"] == blackboard.asset_id
    level = database.asset(receipt.level_asset_id)
    assert level is not None
    document, _ = load_federated_scene(level.source_path)
    assert document.metadata["runtime_ai_assets"] == {
        "behavior_tree_asset_id": behavior.asset_id,
        "blackboard_asset_id": blackboard.asset_id,
    }
    assert document.metadata["runtime_world"]["behavior_trees"][0]["source_asset_id"] == behavior.asset_id

