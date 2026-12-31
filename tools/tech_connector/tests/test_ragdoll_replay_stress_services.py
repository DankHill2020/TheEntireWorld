from __future__ import annotations

import pytest

from tech_connector.game_engine.authoring.tc_ragdoll_service import (
    PhysicalAnimationState, blend_physical_animation, generate_ragdoll, request_animation_recovery,
)
from tech_connector.game_engine.runtime.graph_execution_service import (
    GraphExecutionContext, create_default_graph_operation_registry,
)
from tech_connector.game_engine.runtime.tc_player_build_service import _physical_animation_records
from tech_connector.game_engine.runtime.tc_physics_replay_service import (
    DeterministicPhysicsRecorder, hot_reload_joint_state, replication_packet,
)
from tech_connector.game_engine.runtime.tc_physics_stress_service import (
    STRESS_SCENARIOS, audit_physics_stress_scene, build_physics_stress_scene,
)
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph, IDENTITY_MATRIX


def _matrix(x: float, y: float, z: float) -> list[float]:
    value = list(IDENTITY_MATRIX)
    value[12:15] = [x, y, z]
    return value


def test_character_ownership_survives_shared_rig_graph_and_reload() -> None:
    operations = create_default_graph_operation_registry()
    enter = operations.resolve("character.ragdoll")
    recover = operations.resolve("character.recover")
    context = GraphExecutionContext(actors={"Driver": {}, "Passenger": {}})
    for actor in context.actors:
        enter(context=context, target=actor, skeleton="shared")
    reloaded = GraphExecutionContext.from_value({"actors": context.actors, "metadata": context.metadata})
    recover(context=reloaded, target="Driver", skeleton="shared")
    assert reloaded.actors["Driver"]["ragdolls"]["shared"]["phase"] == "recovering"
    assert reloaded.metadata["ragdolls"]["shared"]["phase"] == "recovering"
    assert reloaded.actors["Passenger"]["ragdolls"]["shared"]["phase"] == "entering"
    recover(context=reloaded, target="Passenger", skeleton="shared", get_up_seconds=.8)
    assert reloaded.actors["Passenger"]["ragdolls"]["shared"]["get_up_seconds"] == .8
    assert reloaded.actors["Driver"]["ragdolls"]["shared"]["get_up_seconds"] == .45


def test_physical_animation_binding_validates_its_actor_without_legacy_fallback() -> None:
    rig = {"joints": [{"id": "base"}]}
    entities = [
        {"name": "Driver", "rigid_body": {"mass": 1}},
        {"name": "RootBody", "physical_animation": {"joint_id": "base", "actor": "Driver"}},
        {"name": "DanglingBody", "physical_animation": {"joint_id": "base", "actor": "Missing"}},
    ]
    warnings = []
    records = _physical_animation_records(entities, rig, warnings)
    assert len(records) == 1 and records[0].split("\t")[10] == "Driver"
    assert len(warnings) == 1 and "Missing" in warnings[0]


def test_generate_ragdolls_for_shared_rig_keeps_actor_space_and_parent_anchors() -> None:
    graph = EditableRigGraph()
    root = graph.add_joint("Root", joint_id="Root", local_matrix=_matrix(0, 50, 0))
    arm = graph.add_joint("Arm", parent_id=root, joint_id="Arm", local_matrix=_matrix(30, 0, 0))
    graph.add_joint("Hand", parent_id=arm, joint_id="Hand", local_matrix=_matrix(30, 0, 0))
    world = {"entities": [
        {"name": "Pilot", "rigid_body": {"dynamic": True}, "transform": {
            "position": [1, 2, 3], "scale": [.01, .01, .01], "rotation": [0, 90, 0]}},
        {"name": "Crew", "rigid_body": {"dynamic": True}, "transform": {"scale": [.01, .01, .01]}},
    ]}
    pilot = generate_ragdoll(graph, world, actor="Pilot")
    crew = generate_ragdoll(graph, world, actor="Crew")
    assert pilot["created_body_count"] == 2 and pilot["created_constraint_count"] == 1
    assert set(pilot["body_names"]).isdisjoint(crew["body_names"])
    bodies = {entity["name"]: entity for entity in world["entities"]}
    arm_body = bodies[pilot["animation_binding"]["Arm"]]
    assert arm_body["transform"]["position"] == pytest.approx([1, 2.5, 2.7])
    assert arm_body["transform"]["rotation"] == pytest.approx([0, 90, 0])
    assert world["physics_joints"][0]["first_anchor"] == pytest.approx([.3, 0, 0])
    assert generate_ragdoll(graph, world, actor="Pilot")["created_body_count"] == 0
    assert len(world["physics_joints"]) == 2
    warnings = []
    records = _physical_animation_records(world["entities"], {"joints": graph.joints}, warnings)
    assert not warnings
    assert sorted(record.split("\t")[10] for record in records) == ["Crew", "Crew", "Pilot", "Pilot"]
    with pytest.raises(ValueError, match="rigid body"):
        generate_ragdoll(graph, world, actor="Missing")


def test_character_capsules_match_small_limb_spacing_and_handle_terminal_joints() -> None:
    graph = EditableRigGraph()
    root = graph.add_joint("Base", joint_id="base", local_matrix=_matrix(0, 0, 0))
    for i, key in enumerate(("one", "two")):
        graph.add_joint(key, parent_id=root, joint_id=key, local_matrix=_matrix(i * .02, .1, 0))
        graph.add_joint(key + "Tip", parent_id=key, joint_id=key + "Tip", local_matrix=_matrix(0, .08, 0))
    world = {"entities": [{"name": "Driver", "rigid_body": {"dynamic": True}}]}
    receipt = generate_ragdoll(graph, world, actor="Driver", include_leaf_joints=True)
    bodies = {body["name"]: body for body in world["entities"]}
    finger = bodies[receipt["animation_binding"]["one"]]["collider"]
    assert finger["center_offset"] == pytest.approx([0, .04, 0])
    assert finger["radius"] == pytest.approx(.009)
    assert finger["radius"] + finger["half_height"] == pytest.approx(.04)
    tip = bodies[receipt["animation_binding"]["oneTip"]]
    assert tip["collider"]["radius"] == .005
    assert tip["collider"]["half_height"] == 0
    assert tip["collider"]["center_offset"] == [0, 0, 0]
    assert tip["rigid_body"]["mass"] == .01


def test_dense_bind_review_reports_overlaps_without_deleting_joints() -> None:
    graph = EditableRigGraph()
    root = graph.add_joint("Base", joint_id="base", local_matrix=_matrix(0, 0, 0))
    for key in ("a", "b", "c"):
        graph.add_joint(key, parent_id=root, joint_id=key, local_matrix=_matrix(.02, .15, .02))
    world = {"entities": [{"name": "Owner", "rigid_body": {"dynamic": True}}]}
    receipt = generate_ragdoll(graph, world, actor="Owner", include_leaf_joints=True)
    report = receipt["bind_check"]
    assert report["complete"] and report["overlapping_pairs"] == 3
    assert report["warnings"] and report["examples"][0]["penetration_m"] == pytest.approx(.01)
    assert len(receipt["animation_binding"]) == 4
    assert receipt["created_constraint_count"] == 3


def test_ragdoll_generation_and_physical_animation_recovery() -> None:
    graph = EditableRigGraph()
    root = graph.add_joint("Root", joint_id="Root", local_matrix=_matrix(0, 1, 0))
    hip = graph.add_joint("Hip", parent_id=root, joint_id="Hip", local_matrix=_matrix(0, 1, 0))
    knee = graph.add_joint("Knee", parent_id=hip, joint_id="Knee", local_matrix=_matrix(0, -1, 0))
    graph.nodes[knee].setdefault("attributes", {})["joint_role"] = "LeftKnee"
    graph.add_joint("Ankle", parent_id=knee, joint_id="Ankle", local_matrix=_matrix(0, -1, 0))
    runtime: dict = {}
    manifest = generate_ragdoll(graph, runtime)
    assert manifest["created_body_count"] == 3
    assert any(item["type"] == "hinge" for item in runtime["physics_joints"])
    state = PhysicalAnimationState(blend=0.5, muscle_strengths={"Hip": 0.5})
    pose = blend_physical_animation({"Hip": {"position": [0, 0, 0]}}, {"Hip": {"position": [4, 0, 0]}}, state)
    assert pose["Hip"]["position"][0] == 1.0
    assert request_animation_recovery(state, upright_error_degrees=10, speed=0.2) is True
    assert state.step(1.0) == 0.0


def test_record_rollback_replication_and_compatible_hot_reload() -> None:
    recorder = DeterministicPhysicsRecorder(capacity=4)
    first = recorder.record(1, {"x": 1}, [{"move": 1}])
    second = recorder.record(2, {"x": 2}, [{"move": 1}])
    assert recorder.rollback(1) == {"x": 1}
    assert recorder.verify() == []
    assert replication_packet(second, first)["baseline_frame"] == 1
    current = {"physics_revision": 4, "physics_joints": [{
        "id": "hinge", "type": "hinge", "first": "A", "second": "B", "broken": True,
        "accumulated_angular_impulse": [1, 2, 3],
    }]}
    updated = hot_reload_joint_state(current, [{"id": "hinge", "type": "hinge", "first": "A", "second": "B", "damping": 0.8}])
    assert updated["physics_revision"] == 5
    assert updated["physics_joints"][0]["broken"] is True


def test_all_stress_scenarios_produce_valid_constraint_graphs() -> None:
    for scenario in STRESS_SCENARIOS:
        world = build_physics_stress_scene(scenario, 1000)
        audit = audit_physics_stress_scene(world)
        assert audit["ready"] is True
        assert audit["constraint_count"] == 1000


def _character_with_details() -> EditableRigGraph:
    rig = EditableRigGraph()
    for name, parent, offset in [
        ("Pelvis", "", (0, 1, 0)), ("Neck", "Pelvis", (0, .5, 0)),
        ("Head", "Neck", (0, .12, 0)), ("Jaw", "Head", (0, .04, .05)),
        ("Mouth", "Jaw", (0, 0, .03)), ("Arm", "Pelvis", (.2, .3, 0)),
        ("ArmTwist", "Arm", (.15, 0, 0)), ("Elbow", "ArmTwist", (.15, 0, 0)),
        ("Wrist", "Elbow", (.3, 0, 0)), ("Digit", "Wrist", (.08, 0, 0)),
        ("Tip", "Digit", (.03, 0, 0)), ("Cape", "Neck", (0, -.02, -.04)),
        ("CapeTip", "Cape", (0, -.3, 0)), ("Wing", "Pelvis", (-.2, .3, 0)),
        ("WingEnd", "Wing", (-.4, 0, 0)),
    ]:
        rig.add_joint("creature:costume:" + name, parent_id=parent, joint_id=name, local_matrix=_matrix(*offset))
    return rig


def test_auto_body_selection_connects_past_twists_and_respects_artist_overrides():
    from copy import deepcopy

    rig = _character_with_details()
    original = deepcopy(rig.joints)
    world = {"entities": [{"name": "Hero", "rigid_body": {"dynamic": True}}]}
    report = generate_ragdoll(rig, world, actor="Hero")
    selection = report["joint_selection"]
    assert set(selection["selected"]) == {"Pelvis", "Neck", "Head", "Arm", "Elbow", "Wrist", "Wing"}
    assert selection["skipped"]["Cape"] == "accessory"
    assert selection["skipped"]["Mouth"] == "below head"
    assert selection["skipped"]["Digit"] == "below wrist"
    assert selection["parent_joints"]["Elbow"] == "Arm"
    assert report["created_constraint_count"] == report["created_body_count"] - 1
    hinge = next(c for c in world["physics_joints"] if c["id"].endswith("::Elbow"))
    assert hinge["first"] == report["animation_binding"]["Arm"]
    assert hinge["first_anchor"] == pytest.approx([.3, 0, 0])
    arm = next(e for e in world["entities"] if e["name"] == hinge["first"])
    assert arm["collider"]["center_offset"] == pytest.approx([.15, 0, 0])
    arm["rigid_body"]["mass"] = 3.0
    repeat = generate_ragdoll(rig, world, actor="Hero")
    assert repeat["created_body_count"] == repeat["created_constraint_count"] == 0
    assert arm["rigid_body"]["mass"] == 3.0
    assert rig.joints == original

    other = generate_ragdoll(rig, {}, include_joints=["Jaw", "Tip"], exclude_joints=["Wing"])
    assert {"Jaw", "Tip"} <= other["animation_binding"].keys()
    assert other["joint_selection"]["parent_joints"]["Tip"] == "Wrist"
    assert "Wing" not in other["animation_binding"]
    all_bones = generate_ragdoll(rig, {}, joint_selection="all", include_leaf_joints=True)
    assert set(all_bones["animation_binding"]) == set(original)


def test_body_selection_rejects_invalid_overrides_without_mutating_existing_scenes():
    from copy import deepcopy

    rig = _character_with_details()
    world = {}
    generate_ragdoll(rig, world, joint_selection="all")
    saved = deepcopy(world)
    for options in (
        {"joint_selection": "everything"}, {"include_joints": "Tip"},
        {"include_joints": ["Missing"]}, {"include_joints": ["Jaw"], "exclude_joints": ["Jaw"]},
        {"root_joint": "Neck", "exclude_joints": ["Wing"]}, {},
    ):
        with pytest.raises(ValueError):
            generate_ragdoll(rig, world, **options)
        assert world == saved


def test_physics_asset_and_runtime_share_the_filtered_joint_contract():
    from tech_connector.game_engine.assets.physics_asset_service import automatic_physics_asset

    rig = _character_with_details()
    options = dict(include_joints=["Digit"], exclude_joints=["Wing"])
    receipt = automatic_physics_asset(rig.joints, **options)
    runtime = generate_ragdoll(rig, {}, **options)
    assert receipt.animation_binding == runtime["animation_binding"]
    assert receipt.to_dict()["joint_selection"] == runtime["joint_selection"]
    assert receipt.constraints[0]["first"] in receipt.animation_binding.values()


def test_terminal_head_uses_transformed_neck_link_when_no_tip_is_authored():
    rig = EditableRigGraph()
    rig.add_joint("Neck", joint_id="neck", local_matrix=_matrix(0, 0, 0))
    rig.add_joint("Head", joint_id="head", parent_id="neck", local_matrix=_matrix(0, 9, 0))
    world = {"entities": [{"name": "Pilot", "rigid_body": {"dynamic": True},
                           "transform": {"scale": [.01] * 3}}]}
    manifest = generate_ragdoll(rig, world, actor="Pilot")
    assert manifest["joint_selection"]["inferred_heads"] == ["head"]
    head = next(e for e in world["entities"] if e["name"] == manifest["animation_binding"]["head"])
    assert head["collider"]["radius"] == pytest.approx(.09)
    assert head["collider"]["center_offset"] == pytest.approx([0, .09, 0])


def test_viewport_and_headless_setup_forward_actor_selection_and_overrides():
    from types import SimpleNamespace

    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_02 import ThreeDMeshPainterViewportMixin02

    graph = _character_with_details()
    refreshes = []
    viewport = SimpleNamespace(
        editable_rig_graph=graph,
        _runtime_world_state={"entities": [{"name": "Hero", "rigid_body": {"dynamic": True}}]},
        _refresh_physics_joint_visual_guides=lambda: refreshes.append(True),
    )
    options = dict(actor="Hero", include_joints=["Jaw"], exclude_joints=["Cape"], joint_selection="all")
    response = ThreeDMeshPainterViewportMixin02._execute_tc_simulation_command(
        viewport, "simulation.generate_ragdoll", options
    )
    runtime = {"entities": [{"name": "Hero", "rigid_body": {"dynamic": True}}]}
    manifest = TCEditorAPI.generate_runtime_ragdoll(None, graph, runtime, **options)
    assert response["ok"] and response["ragdoll"] == manifest
    assert response["message"].startswith("Ragdoll has ")
    assert refreshes == [True] and manifest["actor"] == "Hero"
    assert {"ArmTwist", "Jaw"} <= manifest["animation_binding"].keys()
    assert "Cape" not in manifest["animation_binding"]
    with pytest.raises(ValueError, match="Unknown joint"):
        ThreeDMeshPainterViewportMixin02._execute_tc_simulation_command(
            viewport, "simulation.generate_ragdoll", {"include_joints": ["missing"]}
        )
    assert refreshes == [True]


def test_saved_assignments_override_helper_names_and_changes_cannot_orphan_body_links():
    from copy import deepcopy

    rig = _character_with_details()
    rig.metadata["foot_lock_slots"] = {"LeftLeg": "ArmTwist"}
    assert "ArmTwist" in generate_ragdoll(rig, {})["animation_binding"]
    rig.metadata.clear()
    world = {}
    generate_ragdoll(rig, world)
    before = deepcopy(world)
    with pytest.raises(ValueError, match="previously generated bodies"):
        generate_ragdoll(rig, world, include_joints=["ArmTwist"])
    assert world == before
    for kwargs in ({"exclude_joints": list(rig.joints)}, {"include_joints": [None]}, {"include_joints": None}):
        with pytest.raises(ValueError):
            generate_ragdoll(rig, {}, **kwargs)


def test_auto_selection_keeps_quadruped_tail_and_paws_and_avoids_reverse_foot_helpers():
    from tech_connector.game_engine.authoring.tc_rig_template_service import (
        DEFAULT_TC_QUADRUPED_TEMPLATE, instantiate_tc_rig_template,
    )

    graph = EditableRigGraph()
    instantiate_tc_rig_template(graph, template_path=DEFAULT_TC_QUADRUPED_TEMPLATE)
    report = generate_ragdoll(graph, {})
    kept = report["animation_binding"]
    assert sum(k.endswith("_paw") for k in kept) == 4
    assert any(k.startswith("tail_") for k in kept)
    assert not any(k.endswith("_RFL") for k in kept)
    assert report["created_constraint_count"] == len(kept) - 1


@pytest.mark.parametrize("near_obstacle", [False, True])
def test_hip_return_pivot_fits_once_and_sizes_axial_bodies_from_proportions(near_obstacle):
    graph = EditableRigGraph()
    for key, parent, vector in (
        ("Hips", "", (0, 100, 0)),
        ("Spine1", "Hips", (0, 10, 0)),
        ("Spine2", "Spine1", (0, 16, 0)),
        ("Chest", "Spine2", (0, 16, 0)),
        ("Neck", "Chest", (0, 16, 0)),
        ("Head", "Neck", (0, 10, 0)),
        ("HeadTip", "Head", (0, 18, 0)),
        ("Return", "Spine1", (0, -10.00001, 0)),
        ("LeftUpLeg", "Return", (10, 0, 0)),
        ("RightUpLeg", "Return", (-10, 0, 0)),
        ("LeftLeg", "LeftUpLeg", (0, -40, 0)),
        ("RightLeg", "RightUpLeg", (0, -40, 0)),
    ):
        graph.add_joint(key, joint_id=key, parent_id=parent, local_matrix=_matrix(*vector))
    if near_obstacle:
        graph.add_joint("Pack", joint_id="Pack", local_matrix=_matrix(0, 100, -10))
        graph.add_joint("End", joint_id="End", parent_id="Pack", local_matrix=_matrix(0, 0, -1))
    world = {"entities": [{"name": "Hero", "rigid_body": {"dynamic": True},
                           "transform": {"scale": [.01] * 3, "rotation": [0, 90, 0]}}]}
    report = generate_ragdoll(graph, world, actor="Hero")
    colliders = {e["physical_animation"]["joint_id"]: e["collider"]
                 for e in world["entities"] if "physical_animation" in e}
    assert report["joint_selection"]["skipped"]["Return"] == "shared pelvis pivot"
    assert report["joint_selection"]["parent_joints"]["LeftUpLeg"] == "Hips"
    assert graph.joints["LeftUpLeg"]["parent_id"] == "Return"
    assert colliders["Hips"]["center_offset"] == pytest.approx([0, 0, 0], abs=1e-6)
    if near_obstacle:
        assert .09 < colliders["Hips"]["radius"] < .1
    else:
        assert colliders["Hips"]["radius"] == pytest.approx(.12)
    assert colliders["Spine1"]["radius"] == pytest.approx(.12)
    assert colliders["Head"]["radius"] == pytest.approx(.09)
    assert report["bind_check"]["complete"] and not report["bind_check"]["overlapping_pairs"]
    assert "Return" in generate_ragdoll(graph, {}, include_joints=["Return"])["animation_binding"]


@pytest.mark.parametrize("rotation", [(0, 0, 0), (-17, 39, 22)])
def test_exported_hinges_fold_in_anatomical_planes_even_with_rolled_bones(rotation):
    from tech_connector.game_engine.runtime.player_world_records import _physics_joint_records

    graph = EditableRigGraph()
    for key, parent, point in (
        ("Pelvis", "", (0, 100, 0)),
        ("thigh_l", "Pelvis", (10, 100, 0)),
        ("calf_l", "thigh_l", (10, 60, 0)),
        ("foot_l", "calf_l", (10, 20, -7)),
        ("RightUpLeg", "Pelvis", (-10, 100, 0)),
        ("RightLeg", "RightUpLeg", (-10, 60, 0)),
        ("RightFoot", "RightLeg", (-10, 20, 0)),
        ("upperarm_l", "Pelvis", (20, 130, 0)),
        ("lowerarm_l", "upperarm_l", (40, 130, 0)),
        ("hand_l", "lowerarm_l", (60, 130, 3)),
        ("RightArm", "Pelvis", (-20, 130, 0)),
        ("RightForeArm", "RightArm", (-40, 130, 0)),
        ("RightHand", "RightForeArm", (-60, 130, 0)),
    ):
        graph.add_joint(key, joint_id=key, parent_id=parent)
        graph.joints[key]["bind_world_matrix"] = _matrix(*point)
    # Thigh local X runs along the leg. Positive knee flexion must instead
    # turn around local -Z, corresponding to +X in character space.
    graph.joints["thigh_l"]["bind_world_matrix"][:12] = [0, -1, 0, 0, 0, 0, 1, 0, -1, 0, 0, 0]
    world = {"entities": [{"name": "Driver", "rigid_body": {"dynamic": True}, "transform": {
        "position": [7, 8, 9], "rotation": rotation, "scale": [.01] * 3,
    }}]}
    report = generate_ragdoll(graph, world, actor="Driver")
    warnings = []
    records = _physics_joint_records(world, set(report["body_names"]), warnings)
    assert not warnings
    hinges = [row.split("\t") for row in records if row.split("\t")[2] == "hinge"]
    expected = {"calf_l": [0, 0, -1], "RightLeg": [1, 0, 0], "lowerarm_l": [0, -1, 0], "RightForeArm": [0, 1, 0]}
    assert len(hinges) == len(expected)
    for key, axis in expected.items():
        row = next(item for item in hinges if item[1].endswith(key))
        assert list(map(float, row[11:14])) == pytest.approx(axis, abs=1e-6)


def test_straight_chain_without_facing_reference_bends_instead_of_twisting():
    graph = EditableRigGraph()
    graph.add_joint("UpperArm", joint_id="upper")
    graph.add_joint("Elbow", joint_id="middle", parent_id="upper", local_matrix=_matrix(.3, 0, 0))
    graph.add_joint("Hand", joint_id="end", parent_id="middle", local_matrix=_matrix(.25, 0, 0))
    world = {}
    generate_ragdoll(graph, world)
    hinge, = world["physics_joints"]
    x, y, z = hinge["axis"]
    assert hinge["type"] == "hinge"
    assert x == 0 and y*y + z*z == pytest.approx(1)


def test_automatic_physics_preserves_branch_dimensions_and_constraint_order_across_reloads():
    from tech_connector.game_engine.assets.physics_asset_service import automatic_physics_asset

    joints = {
        name: {"parent_id": parent, "bind_world_matrix": _matrix(*position)}
        for name, parent, position in [
            ("Root", "", (0, 0, 0)), ("Arm", "Root", (0.3, 0, 0)), ("Leg", "Root", (0, -0.7, 0)),
            ("Hand", "Arm", (0.6, 0, 0)), ("Foot", "Leg", (0, -1.3, 0)),
        ]
    }
    first = automatic_physics_asset(joints, root_joint="Root")
    reloaded = automatic_physics_asset(dict(reversed(list(joints.items()))), root_joint="Root")
    assert len(first.bodies) == 3 and len(first.constraints) == 2
    assert first.bodies == reloaded.bodies and first.constraints == reloaded.constraints
    assert list(first.animation_binding.items()) == list(reloaded.animation_binding.items())
