from __future__ import annotations

from dataclasses import asdict
import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.gameplay_system_asset_service import GameplaySystemAssetService

from tech_connector.game_engine.runtime.tc_combat_damage_service import (
    CombatBodyZone,
    CombatDamageProfile,
    CombatHitResult,
    CombatantDamageState,
    damage_profile_from_mapping,
    humanoid_damage_profile,
    resolve_combat_damage,
    validate_damage_profile,
)
from tech_connector.game_engine.runtime.tc_player_build_service import (
    SUPPORTED_RUNTIME_GRAPH_OPERATIONS, _graph_arguments,
)
from tech_connector.game_engine.runtime.tc_combat_presentation_service import (
    build_combat_presentation_plan, presentation_plan_asset_ids,
)
from tech_connector.game_engine.runtime.tc_hit_reaction_service import (
    classify_hit_direction, select_hit_reaction,
)
from tech_connector.game_engine.runtime.tc_combat_network_service import CombatReplicationSession
from tech_connector.game_engine.runtime.tc_combat_ai_perception_service import (
    CombatThreatState, apply_damage_threat, combat_damage_stimuli,
)
from tech_connector.game_engine.integration.native_editor_operation_service import (
    native_editor_operation_from_text,
)
from tech_connector.game_engine.authoring.engine_graph_program_service import (
    graph_operation_definition,
)


def _hit(**overrides):
    values = {
        "attacker_id": "Player", "target_id": "Enemy", "weapon_id": "Rifle",
        "point": (1.0, 1.7, 2.0), "normal": (0.0, 0.0, -1.0),
        "direction": (0.0, 0.0, 1.0), "bone_id": "john:head1",
        "relative_speed": 180.0, "impulse": 50.0, "authority_frame": 42,
        "damage_tags": ("damage.ballistic", "hit.head"), "trace_id": "shot-42",
    }
    values.update(overrides)
    return CombatHitResult(**values)


def test_headshot_resolves_one_authoritative_damage_receipt():
    profile = humanoid_damage_profile(gore_mode="full")
    state = CombatantDamageState.fresh(profile)
    receipt = resolve_combat_damage(profile, state, _hit(), 30.0)

    assert receipt.body_zone == "head"
    assert receipt.critical is True
    assert receipt.raw_damage == 30.0
    assert receipt.applied_damage == 90.0
    assert receipt.health_after == 10.0
    assert receipt.staggered and receipt.knocked_down
    assert receipt.severed
    assert "head" in state.severed_zones
    assert any(event.startswith("CombatHit:") for event in receipt.gameplay_events)
    assert any(event.startswith("CombatSevered:") for event in receipt.presentation_events)


def test_disabling_gore_never_changes_gameplay_damage_or_death():
    profile = humanoid_damage_profile(gore_mode="full")
    full_state = CombatantDamageState.fresh(profile)
    safe_state = CombatantDamageState.fresh(profile)
    full = resolve_combat_damage(profile, full_state, _hit(), 40.0, gore_mode="full")
    safe = resolve_combat_damage(profile, safe_state, _hit(), 40.0, gore_mode="none")

    assert full.applied_damage == safe.applied_damage
    assert full.health_after == safe.health_after == 0.0
    assert full.killed == safe.killed is True
    assert full.severed is True and safe.severed is False
    assert full.gameplay_events[:3] == safe.gameplay_events[:3]

    full_plan = build_combat_presentation_plan(profile, full, gore_mode="full")
    safe_plan = build_combat_presentation_plan(profile, safe, gore_mode="none")
    assert "death_reaction" in {row["command"] for row in full_plan["commands"]}
    assert "spawn_detached_part" not in {row["command"] for row in full_plan["commands"]}
    assert not {"hide_body_zone", "attach_wound_cap", "spawn_detached_part"}.intersection(
        row["command"] for row in safe_plan["commands"]
    )


def test_duplicate_trace_and_older_authority_frame_are_idempotent():
    profile = humanoid_damage_profile()
    state = CombatantDamageState.fresh(profile)
    first = resolve_combat_damage(profile, state, _hit(), 10.0)
    duplicate = resolve_combat_damage(profile, state, _hit(), 10.0)
    stale = resolve_combat_damage(profile, state, _hit(trace_id="different", authority_frame=41), 10.0)

    assert first.applied_damage > 0.0
    assert duplicate.duplicate and duplicate.applied_damage == 0.0
    assert stale.duplicate and stale.applied_damage == 0.0
    assert state.health == first.health_after


def test_body_zone_mapping_supports_explicit_zone_and_bone_patterns():
    profile = humanoid_damage_profile()
    assert profile.zone_for("rig:left_forearm").zone_id == "left_arm"
    assert profile.zone_for("unknown", "right_leg").zone_id == "right_leg"
    assert profile.zone_for("unknown").zone_id == "torso"


def test_hit_volume_collider_identity_takes_priority_over_bone_fallback():
    values = asdict(humanoid_damage_profile(gore_mode="none"))
    values["hit_volumes"] = [{
        "volume_id": "head_hit", "zone_id": "head", "bone_id": "head1", "shape": "sphere",
    }]
    profile = damage_profile_from_mapping(values)
    assert profile.zone_for("unknown", collider_id="head_hit").zone_id == "head"


def test_armor_absorbs_damage_before_health_and_sever_accumulation():
    profile = CombatDamageProfile(
        "armored", maximum_health=100.0, default_zone="torso", default_armor=5.0,
        body_zones=(CombatBodyZone("torso", ("*",), armor=10.0, severable=True, sever_threshold=50.0),),
    )
    state = CombatantDamageState.fresh(profile)
    receipt = resolve_combat_damage(profile, state, _hit(bone_id="spine"), 20.0)
    assert receipt.armor_absorbed == 15.0
    assert receipt.applied_damage == 5.0
    assert state.zone_damage["torso"] == 5.0


def test_directional_reaction_selection_uses_zone_direction_severity_then_fallbacks():
    values = asdict(humanoid_damage_profile(gore_mode="none"))
    values["reaction_clips"] = {
        "head.back.knockdown": "anim.head_back_heavy",
        "default.back": "anim.generic_back",
    }
    profile = damage_profile_from_mapping(values)
    receipt = resolve_combat_damage(profile, CombatantDamageState.fresh(profile), _hit(), 30.0)
    selected = select_hit_reaction(profile, receipt)
    assert classify_hit_direction((0.0, 0.0, 1.0)) == "back"
    assert classify_hit_direction((1.0, 0.0, 0.0)) == "left"
    assert selected["selection_key"] == "head.back.knockdown"
    assert selected["clip_asset_id"] == "anim.head_back_heavy"


def test_profile_mapping_and_validation_require_complete_sever_assets():
    values = {
        "profile_id": "zombie", "maximum_health": 120.0, "default_zone": "head",
        "gore_mode": "full", "body_zones": [{
            "zone_id": "head", "bone_patterns": ["*head*"], "critical": True,
            "severable": True, "sever_threshold": 40.0,
        }],
    }
    assert damage_profile_from_mapping(values).zone_for("Head01").critical
    issues = validate_damage_profile(values)
    assert issues and "detached mesh and wound cap" in issues[0]
    values["body_zones"][0].update({"detached_mesh_asset_id": "mesh.head", "wound_cap_asset_id": "mesh.neck_cap"})
    assert validate_damage_profile(values) == ()


def test_hit_contract_rejects_invalid_vectors_and_damage():
    with pytest.raises(ValueError, match="zero vector"):
        _hit(normal=(0.0, 0.0, 0.0))
    profile = humanoid_damage_profile(); state = CombatantDamageState.fresh(profile)
    with pytest.raises(ValueError, match="non-negative"):
        resolve_combat_damage(profile, state, _hit(), -1.0)


def test_combat_damage_asset_previews_the_same_runtime_resolver(tmp_path):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite")
    service = GameplaySystemAssetService(tmp_path, database)
    detached = service.operations.create_asset("tc.prefab", "DetachedHead", properties={})
    cap = service.operations.create_asset("tc.prefab", "NeckCap", properties={})
    receipt = service.create("tc.combat_damage_profile", "ZombieDamage", properties={
        "profile_id": "zombie", "maximum_health": 120.0, "default_zone": "head",
        "gore_mode": "full", "body_zones": [{
            "zone_id": "head", "bone_patterns": ["*head*"], "critical": True,
            "damage_multiplier": 2.0, "severable": True, "sever_threshold": 70.0,
            "detached_mesh_asset_id": detached.asset_id, "wound_cap_asset_id": cap.asset_id,
        }],
    })
    assert service.validate(receipt.asset_id) == []
    preview = service.preview(receipt.asset_id, context={
        "base_damage": 30.0, "hit": _hit(bone_id="zombie_head", trace_id="preview").to_dict() | {"schema": None},
    })
    # Strip the transport schema before constructing the frozen hit contract.
    assert preview["receipt"]["body_zone"] == "head"
    assert preview["receipt"]["applied_damage"] == 90.0
    assert {row["command"] for row in preview["presentation_plan"]["commands"]} >= {
        "hide_body_zone", "attach_wound_cap", "spawn_detached_part",
    }
    assert presentation_plan_asset_ids(preview["presentation_plan"]) == (
        cap.asset_id, detached.asset_id,
    )


def test_editor_api_creates_safe_profile_and_exposes_hit_preview(tmp_path):
    api = TCEditorAPI(tmp_path)
    asset = api.create_combat_damage_profile(
        "HeroDamage", profile_id="hero", maximum_health=150.0,
    )

    values = api.get_gameplay_system_asset(asset.asset_id)
    assert values["profile_id"] == "hero"
    assert values["maximum_health"] == 150.0
    assert values["gore_mode"] == "none"
    assert {row["zone_id"] for row in values["body_zones"]} >= {"head", "torso"}
    assert not any(row["severable"] for row in values["body_zones"])
    assert api.validate_gameplay_system_asset(asset.asset_id) == []

    receipt = api.preview_combat_hit(
        asset.asset_id, base_damage=10.0,
        hit={"attacker_id": "Hero", "target_id": "Enemy", "bone_id": "head"},
    )
    assert receipt["body_zone"] == "head"
    assert receipt["health_before"] == 150.0
    assert receipt["applied_damage"] == 30.0


def test_combat_editor_operations_are_discoverable_for_prompt_routing(tmp_path):
    operations = TCEditorAPI(tmp_path).capability_contract()["gameplay_system_operations"]
    assert "create_combat_damage_profile" in operations
    assert "preview_combat_hit" in operations
    assert native_editor_operation_from_text(
        "Create a character damage profile with head and limb hit zones"
    ) == "native.create_combat_damage_profile"
    assert native_editor_operation_from_text(
        "Preview a headshot and check the hit reaction"
    ) == "native.preview_combat_hit"
    assert native_editor_operation_from_text(
        "Make the head severable and use this detached mesh"
    ) == "native.configure_combat_body_zone"
    assert native_editor_operation_from_text(
        "Turn gore off for this character"
    ) == "native.set_combat_gore_mode"


def test_native_combat_hit_operation_has_a_stable_runtime_contract():
    assert "combat.resolve_hit" in SUPPORTED_RUNTIME_GRAPH_OPERATIONS
    inputs = {
        "attacker": {"literal": "Player"}, "target": {"literal": "Enemy"},
        "base_damage": {"literal": 22.0}, "body_zone": {"literal": "left_arm"},
        "damage_multiplier": {"literal": 0.75}, "armor": {"literal": 2.0},
        "stagger_multiplier": {"literal": 0.8}, "stagger_threshold": {"literal": 15.0},
        "knockdown_threshold": {"literal": 45.0}, "sever_threshold": {"literal": 80.0},
        "gore_mode": {"literal": "reduced"}, "trace_id": {"literal": "swing-7"},
    }
    assert _graph_arguments("combat.resolve_hit", {"inputs": inputs}) == [
        "Player", "Enemy", 22.0, "left_arm", 0.75, 2.0, 0.8, 15.0, 45.0, 80.0,
        "reduced", "swing-7",
    ]


def test_melee_sweep_and_penetrating_hitscan_are_typed_editor_runtime_operations():
    melee = graph_operation_definition("combat.melee_sweep")
    penetrating = graph_operation_definition("combat.fire_penetrating_hitscan")
    assert melee is not None and melee.display_name == "Melee Sweep"
    assert penetrating is not None and "Penetrating" in penetrating.display_name
    assert {item.key for item in melee.inputs} >= {"arc_degrees", "maximum_targets", "cooldown"}
    assert {item.key for item in penetrating.inputs} >= {
        "maximum_penetrations", "damage_retention", "penetration_power",
    }
    assert _graph_arguments("combat.melee_sweep", {"inputs": {}}) == ["", "", "", "", "", "", ""]
    assert _graph_arguments("combat.fire_penetrating_hitscan", {"inputs": {}}) == [
        "", "", "", "", "", "", "", "",
    ]
    damage_ai = graph_operation_definition("ai.react_to_damage")
    assert damage_ai is not None
    assert {item.key for item in damage_ai.inputs} >= {
        "flee_health_fraction", "cover_damage_threshold", "memory_seconds",
    }
    assert _graph_arguments("ai.react_to_damage", {"inputs": {}}) == ["", "", "", "", ""]
    detach = graph_operation_definition("combat.detach_body_zone")
    restore = graph_operation_definition("combat.restore_body_zones")
    assert detach is not None and restore is not None
    assert {item.key for item in detach.inputs} >= {
        "source_zone_entity", "detached_mesh_asset", "wound_cap_mesh_asset",
        "lifetime", "maximum_parts",
    }
    assert len(_graph_arguments("combat.detach_body_zone", {"inputs": {}})) == 11
    assert _graph_arguments("combat.restore_body_zones", {"inputs": {}}) == [""]
    directional = graph_operation_definition("combat.directional_hit_reaction")
    assert directional is not None
    assert {item.key for item in directional.inputs} >= {
        "front_light", "back_heavy", "left_knockdown", "blend_seconds", "cooldown_seconds",
    }
    assert len(_graph_arguments("combat.directional_hit_reaction", {"inputs": {}})) == 15


def test_body_zone_edit_refuses_incomplete_dismemberment_and_accepts_valid_assets(tmp_path):
    api = TCEditorAPI(tmp_path)
    profile = api.create_combat_damage_profile("EnemyDamage")
    with pytest.raises(ValueError, match="detached mesh and wound cap"):
        api.configure_combat_body_zone(profile.asset_id, "head", severable=True)

    detached = api.create_asset("tc.prefab", "DetachedHead")
    cap = api.create_asset("tc.prefab", "NeckCap")
    updated = api.configure_combat_body_zone(
        profile.asset_id, "head", severable=True, sever_threshold=45.0,
        detached_mesh_asset_id=detached.asset_id, wound_cap_asset_id=cap.asset_id,
    )
    head = next(row for row in updated["body_zones"] if row["zone_id"] == "head")
    assert head["severable"] is True
    assert head["sever_threshold"] == 45.0
    assert api.set_combat_gore_mode(profile.asset_id, "full")["gore_mode"] == "full"


def test_editor_generates_and_previews_skeletal_combat_hit_volumes(tmp_path):
    api = TCEditorAPI(tmp_path)
    profile = api.create_combat_damage_profile("HitVolumeProfile")
    skeleton = api.create_asset("tc.skeleton", "HeroSkeleton", properties={"bones": [
        {"name": "root"}, {"name": "spine_01"}, {"name": "head"},
        {"name": "left_arm"}, {"name": "right_arm"},
        {"name": "left_leg"}, {"name": "right_leg"},
    ]})
    generated = api.generate_combat_hit_volumes(profile.asset_id, skeleton.asset_id)
    assert generated["volume_count"] == 7
    preview = api.preview_combat_hit_volumes(profile.asset_id)
    assert preview["ready"] is True
    assert preview["primitive_count"] == 7
    assert {row["shape"] for row in preview["primitives"]} >= {"sphere", "capsule"}
    assert native_editor_operation_from_text(
        "Generate hit volumes for this skeleton"
    ) == "native.generate_combat_hit_volumes"
    assert native_editor_operation_from_text(
        "Show the combat hitboxes"
    ) == "native.preview_combat_hit_volumes"


def test_editor_configures_directional_reaction_and_preview_selects_it(tmp_path):
    api = TCEditorAPI(tmp_path)
    profile = api.create_combat_damage_profile("ReactionProfile")
    clip = api.create_asset("tc.animation_clip", "HeadBackKnockdown")
    updated = api.configure_combat_hit_reaction(
        profile.asset_id, "head.back.knockdown", clip.asset_id,
        blend_seconds=0.06, cooldown_seconds=0.15,
    )
    assert updated["reaction_clips"]["head.back.knockdown"] == clip.asset_id
    preview = api.preview_combat_hit(
        profile.asset_id, base_damage=30.0,
        hit={
            "attacker_id": "Player", "target_id": "Enemy", "bone_id": "head",
            "direction": (0.0, 0.0, 1.0),
        },
    )
    command = next(row for row in preview["presentation_plan"]["commands"] if row["command"] == "hit_reaction")
    assert command["reaction"]["clip_asset_id"] == clip.asset_id
    assert command["reaction"]["blend_seconds"] == 0.06
    assert native_editor_operation_from_text(
        "Set the headshot hit reaction animation"
    ) == "native.configure_combat_hit_reaction"


def test_impact_decals_and_blood_pools_are_asset_backed_and_budgeted(tmp_path):
    api = TCEditorAPI(tmp_path)
    profile = api.create_combat_damage_profile("SurfaceMarkProfile", gore_mode="full")
    impact = api.create_asset("tc.decal_material", "BulletImpact")
    blood = api.create_asset("tc.decal_material", "BloodSurface")
    api.configure_combat_body_zone(
        profile.asset_id, "head", impact_decal_asset_id=impact.asset_id,
        blood_decal_asset_id=blood.asset_id,
    )
    receipt = api.preview_combat_hit(
        profile.asset_id, base_damage=40.0,
        hit={"attacker_id": "Player", "target_id": "Enemy", "bone_id": "head"},
    )
    commands = receipt["presentation_plan"]["commands"]
    assert any(row["command"] == "spawn_decal" and row["asset_id"] == impact.asset_id for row in commands)
    assert any(row["command"] == "spawn_decal" and row["asset_id"] == blood.asset_id for row in commands)
    pool = next(row for row in commands if row["command"] == "spawn_blood_pool")
    assert pool["pool_limit"] == 128
    assert pool["lifetime"] == 30.0


def test_network_combat_receipt_is_server_authored_signed_and_applied_once():
    profile = humanoid_damage_profile(gore_mode="none")
    receipt = resolve_combat_damage(
        profile, CombatantDamageState.fresh(profile), _hit(trace_id="network-shot-42"), 30.0,
    )
    secret = b"test-session-secret"
    server = CombatReplicationSession(
        authority="server", target_id="Enemy", session_secret=secret, initial_health=100.0,
    )
    client = CombatReplicationSession(
        authority="client", target_id="Enemy", session_secret=secret, initial_health=100.0,
    )
    packet = server.author(receipt, sequence=7, server_frame=42)
    applied = client.apply_authoritative(packet)
    assert applied["accepted"] is True
    assert applied["health"] == 10.0
    assert applied["presentation_events"] == receipt.presentation_events
    assert client.apply_authoritative(packet)["reason"] == "stale"

    forged = dict(packet)
    forged["receipt"] = dict(packet["receipt"]) | {"health_after": 100.0}
    with pytest.raises(ValueError, match="signature"):
        client.apply_authoritative(forged)
    with pytest.raises(PermissionError, match="server"):
        client.author(receipt, sequence=8, server_frame=43)


def test_damage_receipts_drive_ai_threat_hearing_cover_and_flee_decisions():
    profile = humanoid_damage_profile(gore_mode="none")
    heavy = resolve_combat_damage(
        profile, CombatantDamageState.fresh(profile), _hit(trace_id="ai-heavy"), 20.0,
    )
    stimuli = combat_damage_stimuli(heavy, timestamp=12.5, hearing_strength=0.85)
    assert [row.modality for row in stimuli] == ["damage", "hearing"]
    assert stimuli[0].source_id == "Player"
    state = CombatThreatState("Enemy")
    cover = apply_damage_threat(
        state, heavy, timestamp=12.5, current_health=40.0, maximum_health=100.0,
        cover_damage_threshold=35.0,
    )
    assert cover["action"] == "take_cover"
    assert cover["threat_score"] == heavy.applied_damage

    light = resolve_combat_damage(
        profile, CombatantDamageState.fresh(profile),
        _hit(trace_id="ai-low", bone_id="spine"), 5.0,
    )
    flee = apply_damage_threat(
        state, light, timestamp=13.0, current_health=10.0, maximum_health=100.0,
    )
    assert flee["action"] == "flee"
    assert flee["threat_score"] > cover["threat_score"]
