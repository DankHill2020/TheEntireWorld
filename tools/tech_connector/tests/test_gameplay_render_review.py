"""Evidence and camera controls for native gameplay reviews."""
import json
import math

import pytest
from PIL import Image, ImageDraw

from tech_connector.game_engine.authoring.game_template_service import (
    available_game_templates, preview_template_world,
)
from tech_connector.game_engine.authoring.playable_level_service import validate_playable_patch
from tech_connector.game_engine.integration.gameplay_render_review import (
    inspect_gameplay_render, save_render_review,
)
from tech_connector.game_engine.runtime.player_graph_arguments import _graph_arguments


def _capture(root, *, moving_picture=True, bad_profile=False, jump=False, profile=None, mesh_contacts=False, renderer=None):
    log = root / "profile.jsonl"
    with log.open("w", encoding="utf-8") as stream:
        for frame in range(30):
            row = {"type": "frame", "frame": 1 if bad_profile and frame == 2 else frame,
                   "frame_ms": 1, "render_wall_ms": 100 if (frame + 1) % 10 == 0 else 2,
                   "renderer_backend": "d3d11", "gpu_samples_ms": [.5],
                   "render_width": 320, "render_height": 180, "gpu_adapter_name": "Fixture"}
            if profile is not None:
                row.update(profile(frame))
            print(json.dumps(row), file=stream)
    for tick in (10, 20, 30):
        image = Image.new("RGB", (320, 180))
        x = tick * 4 + 60 if moving_picture else 110
        draw = ImageDraw.Draw(image)
        for column in range(0, image.width, 20):
            draw.rectangle((column, 0, column + 9, image.height), fill="darkblue")
        draw.rectangle((x, 60, x + 40, 100), fill="yellow")
        draw.rectangle((tick, 4, tick + 10, 10), fill="white")  # animated HUD
        image.save(root / f"frame_{tick:06d}.bmp")
    samples = [[i / 10 + (5 if jump and i >= 23 else 0), 1, 2] for i in range(31)]
    state = {"frame": 30, "entities": [{"id": 4, "name": "Lens"}], "replay": {
        "fields": ["x", "y", "z"], "event_counts": [0] * 31, "complete": True,
        "tracks": [{"id": 4, "samples": samples}]}}
    return save_render_review(root / "review", log, state, [], 10, log, log, log,
                              mesh_contacts=mesh_contacts, renderer=renderer)


def test_walkers_have_separate_actors_and_goals_without_player_components():
    from copy import deepcopy
    from tech_connector.game_engine.authoring.world_intelligence_service import add_navigating_characters
    world = {"entities": [
        {"name": "Caretaker", "role": "player", "transform": {"scale": [.01] * 3},
         "render": {"skin_binding": "s", "hide_inside_camera_owner": True}, "rigid_body": {}},
        {"name": "Hat", "owner": "Caretaker", "role": "character_surface_component",
         "render": {"skin_binding": "h"}},
        {"name": "Lamp", "owner": "Caretaker", "role": "prop"}],
        "navigation": {"enabled": True, "bounds": [-6, -4, 6, 4]}}
    routes = [{"character_id": f"Usher{i}", "position": [x, 0, 1], "goal": [-x, 0, -1]}
              for i, x in enumerate((-2, 2))]
    options = dict(source_actor="Caretaker", walk_clip="Hike", idle_clip="Breathe")
    original = deepcopy(world)
    with pytest.raises(ValueError, match="overlap"):
        add_navigating_characters(world, [routes[0], dict(routes[1], goal=routes[0]["goal"])], **options)
    assert world == original
    assert add_navigating_characters(world, routes, **options) == ["Usher0", "Usher1"]
    by_name = {e["name"]: e for e in world["entities"]}
    assert len(by_name) == 9 and world["entities"][:3] == original["entities"]
    assert by_name["Usher0__Part1"]["owner"] == "Usher0"
    assert by_name["Usher1_Goal"]["transform"]["position"] == [-2, 0, -1]
    assert by_name["Usher1"]["transform"]["scale"] == [.01] * 3
    assert "rigid_body" not in by_name["Usher0"]
    assert by_name["Usher0"]["render"] == {"skin_binding": "s"}
    assert len([n for n in world["tick"] if n["operation"] == "ai.navigate_to"]) == 2
    before = deepcopy(world)
    with pytest.raises(ValueError, match="Already in use"):
        add_navigating_characters(world, routes, **options)
    with pytest.raises(ValueError, match="goal overlaps"):
        add_navigating_characters(world, [dict(routes[1], character_id="Visitor", position=[0, 0, 2])], **options)
    with pytest.raises(ValueError, match="without traversal"):
        add_navigating_characters(dict(world, navigation={**world["navigation"], "links": [{}]}),
                                  routes, **options)
    assert world == before


def test_mesh_review_requires_actual_submitted_geometry_and_detects_depth(tmp_path):
    def profile(t):
        actor = {"actor_id": 4, "pose": "skin", "clip": "brace", "time_seconds": t / 60, "playback_speed": 1}
        result = {"character_motion": [actor]}
        if (t + 1) % 10 == 0:
            result["mesh_contact_ms"] = .3
            actor["mesh_contact"] = {
                "vertices": 500, "sections": 2, "supported_vertices": 400, "contact_vertices": 30,
                "penetrating_vertices": 3 if t == 19 else 0, "tolerance_m": .01,
                "min_clearance_m": -.025 if t == 19 else .002,
                "max_penetration_m": .025 if t == 19 else 0, "support_id": 9,
                "worst_joint": "finger", "worst_point": [1, 2, 3],
            }
        return result

    with pytest.raises(ValueError, match="Missing skinned mesh inspection"):
        _capture(tmp_path, mesh_contacts=True)

    def malformed(t):
        row = profile(t)
        if t == 19:
            row["character_motion"][0]["mesh_contact"]["penetrating_vertices"] = 0
        return row

    with pytest.raises(ValueError, match="Inconsistent mesh contact"):
        _capture(tmp_path, mesh_contacts=True, profile=malformed)

    def intermittent(t):
        row = profile(t)
        if t in (9, 29):
            row["character_motion"][0]["mesh_contact"].update(min_clearance_m=.06, contact_vertices=0)
        row["sole_contacts"] = [_contact(4, planted=t in (8, 29))]
        return row

    plant_dir = tmp_path / "plant"
    plant_dir.mkdir()
    report = _capture(plant_dir, mesh_contacts=True, profile=intermittent)
    mesh = report["character_motion"]["actors"]["4"]["mesh_contact"]
    assert mesh["planted_captures"] == mesh["unsupported_captures"] == 1
    assert mesh["worst_support_gap"]["tick"] == 30
    assert any("foot plant on tick 30" in s for s in report["review"])

    def jump(t):
        row = profile(t)
        if t == 9:
            row["character_motion"][0]["mesh_contact"].update(min_clearance_m=2.5, contact_vertices=0)
        return row

    report = _capture(tmp_path, mesh_contacts=True, profile=jump)
    assert any("cleared the surface" in s and "tick 10" in s for s in report["review"])
    measured = report["character_motion"]["actors"]["4"]["mesh_contact"]
    assert measured["vertex_samples"] == 1500
    assert measured["worst"]["tick"] == 20
    assert measured["phases"]["brace"]["in_tolerance"] == 1
    assert measured["phases"]["brace"]["above_surface"] == 1
    assert report["timing"]["mesh_contact_ms"]["count"] == 3
    assert any("finger" in s and "tick 20" in s for s in report["review"])


def test_continuous_mesh_review_checks_between_saved_screenshots(tmp_path):
    def frame(t):
        gap = -.025 if t == 14 else .002
        return {"mesh_contact_ms": .25, "character_motion": [
            {"actor_id": 4, "clip": "walk", "time_seconds": t / 60, "playback_speed": 1,
             "mesh_contact": {"sections": 1, "vertices": 55, "supported_vertices": 30,
                              "contact_vertices": 12, "penetrating_vertices": int(gap < 0),
                              "tolerance_m": .01, "min_clearance_m": gap, "support_id": 2,
                              "max_penetration_m": max(0, -gap), "worst_joint": "ball",
                              "worst_point": [0, gap, 0]}}]}

    report = _capture(tmp_path, mesh_contacts="all", profile=frame)
    assert len(report["images"]) == 3
    measured = report["character_motion"]["actors"]["4"]["mesh_contact"]
    assert measured["captures"] == 30 and measured["worst"]["tick"] == 15
    assert any("ball" in issue and "tick 15" in issue for issue in report["review"])


def test_terrain_routes_check_height_and_support_even_when_xz_arrives(tmp_path):
    from tech_connector.game_engine.integration.skinned_crowd_probe import review_navigating_crowd

    def frame(t):
        y = min(.5, .025 * t)
        return {"character_motion": [
            {"actor_id": 4, "clip": "walk", "time_seconds": t / 60, "playback_speed": 1,
             "pose": "pilot", "navigation": {
                 "radius": .25, "position": [min(t * .1, 2), 0], "goal": [2, 0],
                 "height": y + .1, "goal_height": .6, "ground_offset": .1,
                 "ground_height": y, "slope_degrees": 14, "follows_terrain": True,
                 "failed": False, "arrived": t >= 20, "plans": 1, "avoidance_steps": 0}}]}

    report = _capture(tmp_path, profile=frame)
    intent = {"character_id": "Lens", "position": [0, .1, 0], "goal": [2, .6, 0], "radius": .25}
    options = dict(follow_terrain=True, walk_clip="walk")
    assert review_navigating_crowd(report, [intent], **options)["verified"]
    assert not review_navigating_crowd(report, [dict(intent, goal=[2, 1.1, 0])], **options)["verified"]
    nav = report["character_motion"]["actors"]["4"]["navigation"]
    assert nav["min_y"] == .1 and nav["max_y"] == .6 and nav["peak_slope_degrees"] == 14
    report["mesh_contacts_requested"] = True
    assert not review_navigating_crowd(report, [intent], **options)["verified"]
    report["character_motion"]["actors"]["4"]["mesh_contact"] = {
        "supported_captures": 3, "contact_captures": 3, "penetrating_captures": 1,
    }
    assert not review_navigating_crowd(report, [intent], **options)["verified"]
    report["mesh_contacts_requested"] = False
    nav["terrain_frames"] -= 1
    assert not review_navigating_crowd(report, [intent], **options)["verified"]


def test_terrain_options_compile_for_authored_and_linked_routes():
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

    inputs = {k: {"literal": v} for k, v in zip(
        ("actor", "target", "speed", "stop_distance", "repath_distance"), ("A", "B", 2, .1, .2))}
    assert _graph_arguments("ai.navigate_to", {"inputs": inputs}) == ["A", "B", 2, .1, .2]
    inputs["ground_offset"] = {"mode": "link", "source_node": "hip", "source_output": "offset"}
    assert _graph_arguments("ai.navigate_to", {"inputs": inputs})[5:] == [.25, 45, "@graph:hip:offset"]
    world = {"entities": [{"name": "A", "render": {"skin_binding": "s"}}],
             "navigation": {"enabled": True, "bounds": [-6, -4, 6, 4]}}
    routes = [{"character_id": "Guest", "position": [-2, 0, 0], "goal": [2, .5, 0]}]
    method = TCEditorAPI.add_navigating_characters
    with pytest.raises(ValueError, match="same walking plane"):
        method(None, world, routes, source_actor="A", walk_clip="run")
    method(None, world, routes, source_actor="A", walk_clip="run", follow_terrain=True,
           step_height=.15, maximum_slope=25)
    assert world["tick"][0]["arguments"][5:] == [.15, 25, 0]


def test_layered_walkers_reserve_clearance_above_their_own_floor():
    from copy import deepcopy
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.authoring.template_gameplay import _template_operation_entity_arguments

    world = {"entities": [{"name": "Hero", "render": {"skin_binding": "s"}},
                          {"name": "Ferry", "collider": {"shape": "box"}, "rigid_body": {"kinematic": True}}],
             "navigation": {"enabled": True, "bounds": [-8, -4, 8, 4]}}
    opts = dict(source_actor="Hero", walk_clip="walk", follow_terrain=True)
    add = TCEditorAPI.add_navigating_characters
    lower = {"character_id": "Below", "position": [-3, .8, 0], "goal": [2, .8, 0], "ground_offset": .8,
             "agent_height": 2.1}
    upper = {"character_id": "Above", "position": [-3, 2.3, 0], "goal": [2, 2.3, 0], "goal_platform": "Ferry"}
    add(None, world, [lower], **opts)
    assert world["tick"][0]["arguments"][8:] == [2.1]
    original = deepcopy(world)
    for change, error in [({"goal_platform": "Missing"}, "kinematic"),
                          ({"agent_height": 0}, "agent height"),
                          ({"goal": [2, 1.95, 0]}, "goal overlaps"),
                          ({"ground_offset": .4}, "start overlaps")]:
        with pytest.raises(ValueError, match=error):
            add(None, world, [dict(upper, **change)], **opts)
        assert world == original
    add(None, world, [upper], **opts)
    assert world["tick"][1]["arguments"][8:] == [1.8, "Ferry"]
    inputs = {"goal_platform": {"literal": "Ferry"}}
    assert _graph_arguments("ai.navigate_to", {"inputs": inputs})[4:] == [.75, .25, 45, 0, 1.8, "Ferry"]
    assert _template_operation_entity_arguments("ai.navigate_to", 10) == (0, 1, 9)
    linked = deepcopy(original)
    linked["tick"][0]["arguments"][7] = "@graph:mesh:offset"
    with pytest.raises(ValueError, match="start overlaps"):
        add(None, linked, [upper], **opts)
    distant = dict(upper, position=[-3, 2.3, 3], goal=[2, 2.3, 3])
    linked["entities"][1]["collider"] = {"shape": "triangle_mesh"}
    with pytest.raises(ValueError, match="cooked triangle"):
        add(None, linked, [distant], **opts)
    linked["entities"][1]["collider"]["collision_asset"] = "deck.tccollider"
    assert add(None, linked, [distant], **opts) == ["Above"]


@pytest.mark.parametrize("upper_floor, expected_overlaps", [(2.5, 0), (1.99, 30)])
def test_crowd_separation_uses_occupied_height_and_root_offset(tmp_path, upper_floor, expected_overlaps):
    def frame(t):
        return {"character_motion": [
            {"actor_id": i, "pose": str(i), "clip": "walk", "playback_speed": 1, "time_seconds": t / 60,
             "navigation": {
                 "position": [t / 10, 1], "goal": [5, 1], "follows_terrain": True, "agent_height": 2,
                 "height": floor + offset, "ground_height": floor, "ground_offset": offset,
                 "slope_degrees": 0, "radius": .28, "goal_height": floor + offset, "plans": 1,
                 "arrived": False, "failed": False, "avoidance_steps": 0}}
            for i, floor, offset in [(4, 0, .95), (5, upper_floor, 0)]]}

    motion = _capture(tmp_path, profile=frame)["character_motion"]
    assert motion["crowd_separation"]["overlap_frames"] == expected_overlaps


@pytest.mark.parametrize("defect", ["", "no transport", "slide", "missing deck", "false carry"])
def test_automatic_transfer_checks_each_real_ride(tmp_path, defect):
    from tech_connector.game_engine.integration.skinned_crowd_probe import review_navigating_crowd

    def frame(t):
        deck = 5 if t < 12 else 6 if t < 24 else 7
        if defect == "missing deck" and deck == 6:
            deck = 5
        motion = min(t, 25) * .1
        carried = motion * .8 if defect != "no transport" else 0
        local_x = motion - carried + (.04 if defect == "false carry" and t == 3 else 0.)
        nav = dict(position=[motion, 0], goal=[2.5, 0], follows_terrain=True, radius=.25,
                   height=.5, goal_height=.5, ground_height=.5, ground_offset=0., slope_degrees=0.,
                   support_id=deck, support=str(deck), support_local_position=[local_x, 0, 0],
                   plans=1, avoidance_steps=0, arrived=t>=25, failed=False,
                   agent_height=1.8, carried_distance=motion)
        if deck != 7:
            nav["shuttle_position"] = [carried, .5, 0.]
        return {"character_motion": [dict(actor_id=4, pose="walking", navigation=nav,
                                          clip="walk", time_seconds=t/60, playback_speed=1.)]}

    report = _capture(tmp_path, profile=frame)
    if defect == "slide":
        report["character_motion"]["actors"]["4"]["feet"] = {"left": {"peak_drift_m": .021}}
    route = {"character_id":"Lens", "position":[0,.5,0], "goal":[2.5,.5,0]}
    verdict = review_navigating_crowd(report, [route], walk_clip="walk", minimum_shuttle_rides=2,
                                      minimum_carry_m=1.7)
    assert verdict["verified"] == (not defect), verdict


def test_shuttle_requires_valid_motion_and_solid_deck():
    from tech_connector.game_engine.runtime.player_actor_records import _entity_records

    motion = dict(offset=[0,3,0], travel_seconds=2, dwell_seconds=1)
    entity = dict(name="Lift", rigid_body=dict(kinematic=True, shuttle=motion), collider=dict(shape="box"))
    assert any(row.startswith("SHUTTLE\tLift") for row in _entity_records(entity, [], []))
    for field, value in (("offset",[0,0,0]), ("offset",[1,0]), ("travel_seconds",float("inf")),
                         ("dwell_seconds",0), ("offset",[0,float("nan"),0])):
        data = dict(entity, rigid_body=dict(kinematic=True, shuttle={**motion,field:value}))
        with pytest.raises(ValueError):
            _entity_records(data, [], [])
    with pytest.raises(ValueError):
        _entity_records(dict(entity, collider={"trigger":True}), [], [])


@pytest.mark.parametrize("defect", ["", "wrong deck", "sliding", "wrong goal", "no ride", "floating"])
def test_crowd_platform_comparison_uses_recorded_transforms(tmp_path, defect):
    from tech_connector.game_engine.integration.skinned_crowd_probe import review_navigating_crowd

    def frame(t):
        origin = [-1 + .1 * t, .4 + .02 * t, 0]
        x = min(2, t * .1)
        if defect == "sliding" and t > 20:
            x -= .04
        if defect == "no ride":
            origin = [-1, .4, 0]
        y = origin[1] + .5
        nav = {
            "position": [origin[0], -x], "goal": [origin[0], -2], "follows_terrain": True,
            "agent_height": 1.8, "radius": .25, "height": y, "goal_height": y,
            "ground_height": origin[1], "ground_offset": .5, "slope_degrees": 0,
            "support_id": 6, "support": "Deck", "support_local_position": [x, 0, 0],
            "goal_platform": "Deck", "goal_local_position": [2, 0, 0], "carried_distance": .102 * t,
            "platform_position": origin, "platform_yaw": 90,
            "initial_platform_position": [-1, .4, 0], "initial_platform_yaw": 90,
            "arrived": t >= 20, "plans": 1, "failed": False, "avoidance_steps": 0,
        }
        if t == 9 and defect == "wrong goal":
            nav["goal"][1] += .3
        gap = .025 if t == 29 and defect == "floating" else .003
        support_id = 7 if t == 29 and defect == "wrong deck" else 6
        return {"mesh_contact_ms": .1, "sole_contacts": [_contact(4, support_id=6)], "character_motion": [{
            "actor_id": 4, "pose": "rider", "clip": "walk" if t < 20 else "idle",
            "time_seconds": t / 60, "playback_speed": 1, "navigation": nav,
            "mesh_contact": {"sections": 1, "vertices": 27, "supported_vertices": 27,
                             "contact_vertices": 0 if gap > .01 else 2, "penetrating_vertices": 0,
                             "tolerance_m": .01, "min_clearance_m": gap, "support_id": support_id,
                             "max_penetration_m": 0, "worst_joint": "toe", "worst_point": [0, gap, 0]}
        }]}

    report = _capture(tmp_path, profile=frame, mesh_contacts="all")
    route = {"character_id": "Lens", "position": [-1, .9, 0], "goal": [-1, .9, -2], "goal_platform": "Deck"}
    result = review_navigating_crowd(report, [route], walk_clip="walk", minimum_carry_m=2)
    assert result["verified"] == (not defect), result
    if not defect:
        nav = report["character_motion"]["actors"]["4"]["navigation"]
        assert nav["relative_travel_xz"] == pytest.approx(2)
        assert nav["platform"]["measured_carry_m"] == pytest.approx(29 * math.hypot(.1, .02))
        route["goal"][1] += .7
        assert not review_navigating_crowd(report, [route], walk_clip="walk")["verified"]


def test_platform_roll_keeps_the_rider_fixed_relative_to_the_goal(tmp_path):
    from tech_connector.game_engine.integration.skinned_crowd_probe import review_navigating_crowd

    def frame(t):
        roll = t / 3
        x, y = 2 * math.cos(math.radians(roll)), 2 * math.sin(math.radians(roll))
        return {"character_motion": [{"actor_id": 4, "pose": "passenger", "clip": "idle",
                "time_seconds": t / 60, "playback_speed": 1, "navigation": {
                    "radius": .3, "agent_height": 1.8, "follows_terrain": True, "ground_offset": .45,
                    "height": y + .45, "ground_height": y, "position": [x, 0], "goal": [x, 0], "goal_height": y + .45,
                    "arrived": True, "failed": False, "plans": 1, "avoidance_steps": 0, "slope_degrees": roll,
                    "support": "Boat", "support_id": 6, "support_local_position": [2, 0, 0],
                    "goal_platform": "Boat", "goal_local_position": [2, 0, 0],
                    "initial_platform_position": [0, 0, 0], "initial_platform_rotation": [0, 0, 0],
                    "platform_position": [0, 0, 0], "platform_rotation": [0, 0, roll]}}]}

    review = _capture(tmp_path, profile=frame)
    nav = review["character_motion"]["actors"]["4"]["navigation"]
    assert nav["travel_xz"] > 0 and nav["relative_travel_xz"] == 0
    assert not nav["moving_clips"]
    route = {"character_id": "Lens", "position": [2, .45, 0], "goal": [2, .45, 0], "ground_offset": .45}
    check = review_navigating_crowd(review, [route], walk_clip="walk", goal_platform="Boat", minimum_carry_m=.33)
    assert check["verified"], check


def test_navigation_checks_supplied_goal_and_active_animation(tmp_path):
    from tech_connector.game_engine.integration.skinned_crowd_probe import review_navigating_crowd

    def frame(t):
        return {"character_motion": [
            {"actor_id": 4, "clip": "walk" if t < 20 else "rest", "time_seconds": t / 60,
             "playback_speed": 1, "pose": "pilot", "navigation": {
                 "radius": .25, "position": [min(t * .1, 2), 0], "goal": [2, 0],
                 "failed": False, "arrived": t >= 20, "plans": 1, "avoidance_steps": 0}}]}
    report = _capture(tmp_path, profile=frame)
    intent = {"character_id": "Lens", "position": [0, 0, 0], "goal": [2, 0, 0], "radius": .25}
    options = dict(walk_clip="walk", idle_clip="rest")
    assert review_navigating_crowd(report, [intent], **options)["verified"]
    wrong = review_navigating_crowd(report, [dict(intent, goal=[4, 0, 0])], **options)
    assert not wrong["verified"] and wrong["reached"] == 0
    assert not review_navigating_crowd(report, [intent], walk_clip="rest")["verified"]
    assert not review_navigating_crowd(report, [intent], walk_clip="walk", idle_clip="walk")["verified"]
    report["character_motion"]["actors"]["4"]["navigation"]["frames"] -= 1
    assert not review_navigating_crowd(report, [intent], **options)["verified"]


def test_review_measures_actual_walkers_and_distinguishes_incomplete_routes(tmp_path):
    def frame(t):
        return {"character_motion": [
            {"actor_id": i, "clip": "walk", "time_seconds": t / 60, "playback_speed": 1,
             "pose": str(i), "navigation": {
                 "radius": .25, "position": [x, 0], "goal": [4, 0], "failed": t == 9 and i == 5,
                 "arrived": False, "plans": 1, "avoidance_steps": 0}}
            for i, x in ((4, t * .1), (5, 1.0))]}
    report = _capture(tmp_path, profile=frame)
    motion = report["character_motion"]
    nav = motion["actors"]["4"]["navigation"]
    assert nav["travel_xz"] == pytest.approx(2.9)
    assert nav["final_distance_xz"] == pytest.approx(1.1)
    assert not nav["final_arrived"]
    assert motion["crowd_separation"]["maximum_overlap_xz"] == pytest.approx(.5)
    assert any("radii overlapped" in s for s in report["review"])
    assert any("could not find a route" in s for s in report["review"])


def test_evidence_covers_final_frame_and_excludes_readback_from_wall_time(tmp_path):
    report = _capture(tmp_path)
    assert [r["frame"] for r in report["images"]] == [10, 20, 30]
    assert report["timing"]["render_wall_ms"] == {"count": 18, "median": 2, "p95": 2}
    assert report["motion"]["Lens"]["path_m"] == pytest.approx(3)
    assert not report["review"]
    folder = tmp_path / "review"
    (folder / "frame_000030.png").write_bytes((folder / "frame_000010.png").read_bytes())
    with pytest.raises(ValueError, match="changed"):
        inspect_gameplay_render(folder)
    (folder / "frame_000030.png").unlink()
    with pytest.raises(ValueError, match="Missing"):
        inspect_gameplay_render(folder)


def test_camera_cut_and_frozen_scene_are_visible_even_when_hud_changes(tmp_path):
    report = _capture(tmp_path, moving_picture=False, jump=True)
    assert any("Lens" in r and "tick 23" in r for r in report["review"])
    assert any("stationary" in r for r in report["review"])


def test_invalid_profile_never_publishes_a_partial_review(tmp_path):
    with pytest.raises(ValueError, match="out-of-order"):
        _capture(tmp_path, bad_profile=True)
    assert not (tmp_path / "review").exists()
    assert not list(tmp_path.glob("*.partial"))


def test_republish_preserves_existing_capture(tmp_path):
    report = _capture(tmp_path)
    with pytest.raises(OSError):
        _capture(tmp_path, moving_picture=False)
    assert not list(tmp_path.glob("*.partial"))
    assert inspect_gameplay_render(tmp_path / "review") == report


def _contact(actor, x=0, **overrides):
    return {"actor_id": actor, "side": "left", "vertices": 4, "planted": True,
            "center": [x, 0, 0], "minimum_gap": .003, "maximum_penetration": 0,
            "support_id": 0, "support_static": True, **overrides}


def _stamped_frame(tick):
    stamp = dict(source=7, receiver=4, receiver_name="Lens", shape="left_foot", sequence=1,
                 surface="dirt", transfer=False, width=.13, length=.3, depth_m=.01, lifetime=2.,
                 slip=0., opacity=.8, center=[0, 0, 0], normal=[0, 1, 0], forward=[0, 0, 1])
    return dict(ground_track_count=1, ground_track_sequence=1, new_ground_tracks=[stamp] if tick == 0 else [],
                sole_contacts=[_contact(7, support_id=4, plant_serial=1)])


def test_review_counts_a_single_confirmed_print_across_frames(tmp_path):
    result = _capture(tmp_path, profile=_stamped_frame)
    summary = result["timing"]["ground_tracks"]
    assert summary["marks"] == summary["verified_plants"] == 1
    assert summary["surfaces"] == {"dirt": 1}


@pytest.mark.parametrize("change", ["miss", "repeat", "tangent", "identity", "far", "sequence"])
def test_review_rejects_impossible_contact_evidence(tmp_path, change):
    def profile(tick):
        row = _stamped_frame(tick)
        if tick == 0:
            stamp = row["new_ground_tracks"][0]
            if change == "miss":
                row["sole_contacts"][0]["planted"] = False
            if change == "repeat":
                row.update(ground_track_count=2, ground_track_sequence=2)
                row["new_ground_tracks"].append(dict(stamp, sequence=2))
            if change == "tangent":
                stamp["forward"] = stamp["normal"]
            if change == "identity":
                stamp["receiver_name"] = "Unknown"
            if change == "far":
                stamp["center"] = [0, 0, 2]
            if change == "sequence":
                row["ground_track_sequence"] = 4
        return row

    with pytest.raises(ValueError, match="ground track|Footprint"):
        _capture(tmp_path, profile=profile)


def test_shared_clip_independent_clocks_and_platform_relative_slip(tmp_path):
    def animate(i):
        # Both actors use the same clip and side, and change evaluation order.
        # The first slides 1 mm per tick. The second rides a turning platform.
        actors = [{"actor_id": key, "clip": "run", "time_seconds": i * speed / 60,
                   "playback_speed": speed} for key, speed in ((4, 1), (5, .5))]
        feet = [_contact(4, i / 1000, maximum_penetration=.012 if i == 7 else 0),
                _contact(5, center=[math.cos(i), 0, math.sin(i)], support_id=6,
                         support_static=False, support_local_center=[1, 0, 0])]
        if i % 2:
            actors.reverse()
            feet.reverse()
        return {"character_motion": actors, "sole_contacts": feet, "foot_placement_ms": .25}

    report = _capture(tmp_path, profile=animate)
    assert report["timing"]["foot_placement_ms"]["count"] == 20
    characters = report["character_motion"]
    assert characters["distinct_speed_frames"] == characters["concurrent_frames"] == 30
    assert characters["distinct_clock_frames"] == 29
    assert characters["distinct_clip_frames"] == 0
    assert characters["same_clip_distinct_speed_frames"] == 30
    first, second = (characters["actors"][k] for k in ("4", "5"))
    assert first["advancing_frames"] == second["advancing_frames"] == 29
    assert first["playback_speed"]["median"] == 1
    assert second["playback_speed"]["median"] == .5
    foot = first["feet"]["left"]
    assert foot["measured_steps"] == 29
    assert foot["peak_drift_m"] == pytest.approx(.029)
    assert foot["peak_drift_tick"] == 30
    assert foot["peak_penetration_tick"] == 8
    assert second["feet"]["left"]["plant_drift_m"]["p95"] == 0
    assert any("drift" in message and "tick 30" in message for message in report["review"])
    assert any("penetration" in message and "tick 8" in message for message in report["review"])


@pytest.mark.parametrize("residual", [(0, 0, 0), (.04, 0, 0), (0, .07, 0), (0, 0, .09)])
def test_deforming_ground_preserves_real_slip_on_every_axis(tmp_path, residual):
    def contacts(i):
        height = .10 if i < 15 else -.10
        x, y, z = residual if i >= 15 else (0, 0, 0)
        foot = _contact(4, center=[x, y + height, z], support_id=8, support_static=False,
                        support_local_center=[x, y + height, z], support_deforming=True,
                        support_deformation_y=height)
        return {"sole_contacts": [foot]}

    report = _capture(tmp_path, profile=contacts)
    foot = report["character_motion"]["actors"]["4"]["feet"]["left"]
    assert foot["peak_drift_m"] == pytest.approx(math.hypot(*residual))
    assert foot["measured_steps"] == 29


def test_missing_triangle_displacement_does_not_claim_no_slip(tmp_path):
    def contacts(i):
        foot = _contact(4, support_id=7, support_static=False, support_local_center=[0, 0, 0],
                        support_deforming=True)
        return {"sole_contacts": [foot]}

    report = _capture(tmp_path, profile=contacts)
    foot = report["character_motion"]["actors"]["4"]["feet"]["left"]
    assert foot["unknown_support_frames"] == 30
    assert foot["peak_drift_m"] is None
    assert foot["measured_steps"] == 0


def test_unobserved_or_released_foot_does_not_join_two_plants(tmp_path):
    def contacts(i):
        if i == 5:
            return {}
        if i == 10:
            return {"sole_contacts": [_contact(4, planted=False)]}
        if i == 15:
            return {"sole_contacts": [_contact(4, support_static=False)]}
        return {"sole_contacts": [_contact(4, i // 5, support_id=int(i >= 20),
                                            vertices=6 if i >= 25 else 4, reach_limit=.1 if i == 23 else 0)]}

    report = _capture(tmp_path, profile=contacts)
    foot = report["character_motion"]["actors"]["4"]["feet"]["left"]
    assert foot["sample_frames"] == 29
    assert foot["planted_frames"] == 28
    assert foot["unknown_support_frames"] == foot["reach_limited_frames"] == 1
    assert foot["plant_drift_m"] == {"count": 6, "median": 0, "p95": 0}
    assert foot["measured_steps"] == 21


def _animated(actor, tick, **details):
    return {"actor_id": actor, "clip": "walk", "time_seconds": tick / 60,
            "playback_speed": 1, **details}


def test_actor_face_ranges_use_rig_and_actor_identity_even_when_row_order_changes(tmp_path):
    def profiles(i):
        actors = [
            _animated(4, i, pose="rig", face_lod=0 if i < 10 else 2,
                      face_controls=[["a", "jaw", i / 29], ["b", "jaw", -.5]]),
            _animated(8, i, pose="rig#pose:8", face_lod=1, face_controls=[["a", "jaw", .2]])]
        return {"character_motion": actors[::-1] if i % 2 else actors}

    review = _capture(tmp_path, profile=profiles)
    assert not review["review"]
    motion = review["character_motion"]
    assert motion["pose_checked_frames"] == 30 and motion["pose_conflict_frames"] == 0
    first, second = motion["actors"]["4"], motion["actors"]["8"]
    assert first["poses"] == {"rig": 30}
    assert second["poses"] == {"rig#pose:8": 30}
    assert first["face"]["lod_frames"] == {"0": 10, "2": 20}
    assert first["face"]["controls"]["a"]["jaw"] == {
        "min": 0., "max": 1., "frames": 30, "min_tick": 1, "max_tick": 30}
    assert first["face"]["controls"]["b"]["jaw"]["max"] == -.5
    assert second["face"]["controls"]["a"]["jaw"]["max"] == .2
    assert second["ragdoll"] is None
    assert inspect_gameplay_render(tmp_path / "review") == review


def test_reports_colliding_pose_only_on_simultaneous_use(tmp_path):
    def profiles(i):
        actors = [_animated(4, i, pose="rig")] if i <= 12 else []
        if i >= 10:
            actors.append(_animated(8, i, pose="rig"))
        actors.append(_animated(9, i, pose=""))  # logic-only controller
        return {"character_motion": actors}

    report = _capture(tmp_path, profile=profiles)
    motion = report["character_motion"]
    assert motion["pose_checked_frames"] == motion["pose_conflict_frames"] == 3
    assert motion["first_pose_conflict"] == {"actor_ids": [4, 8], "tick": 11, "pose": "rig"}
    assert motion["actors"]["9"]["poses"] is None
    assert any("share pose" in warning for warning in report["review"])


def test_ragdoll_transition_and_movement_release_follow_the_affected_character(tmp_path):
    def profiles(i):
        phase = ("active", "entering", "ragdoll", "recovering", "getting_up", "active")[i // 5]
        body = {"phase": phase, "locked": phase != "active",
                "blend": 1 if phase == "ragdoll" else 0 if phase == "active" else .5}
        return {"simulation_delta_seconds": .02 if i < 10 else .01, "character_motion": [
            _animated(4, i, grounded=True, soles_fitted=True, ragdoll=body),
            _animated(8, i),  # same clip, different owner
        ]}

    review = _capture(tmp_path, profile=profiles)
    motion = review["character_motion"]
    assert motion["pose_conflict_frames"] is None
    assert motion["scene_solver"] == {"all_frames": None, "during_ragdoll": None}
    first = motion["actors"]["4"]
    assert first["grounded_frames"] == 10
    assert motion["actors"]["8"]["ragdoll"] is None
    body = first["ragdoll"]
    assert body["phase_frames"]["active"] == 10
    assert [r["to"] for r in body["phase_changes"]] == [
        "entering", "ragdoll", "recovering", "getting_up", "active"]
    assert body["release_ticks"] == [26] and body["locked_frames"] == 20
    assert body["locked_seconds"] == pytest.approx(.25)
    assert body["lock_periods"][0]["start_tick"] == 6
    assert body["final_phase"] == "active" and body["final_locked"] is False
    assert body["inconsistent_frames"] == 0
    assert not review["review"]


@pytest.mark.parametrize("ending, warning", [(.97, False), (.3, True)])
def test_procedural_recovery_requires_actual_pelvis_movement(tmp_path, ending, warning):
    def profiles(i):
        rising = i < 20
        body = {"phase": "getting_up" if rising else "active", "locked": rising, "blend": 0,
                "face_up": False, "procedural": True,
                "standing_height_ratio": .3 + (ending - .3) * i / 19}
        return {"character_motion": [_animated(4, i, ragdoll=body)]}
    report = _capture(tmp_path, profile=profiles)
    rise, = report["character_motion"]["actors"]["4"]["ragdoll"]["recoveries"]
    assert rise["measured_frames"] == rise["rise_frames"] == 20
    assert rise["start_ratio"] == .3 and rise["end_ratio"] == pytest.approx(ending)
    assert any("without raising" in problem for problem in report["review"]) == warning


def test_joint_error_belongs_to_scene_and_warmup_counts_for_overlapping_ragdolls(tmp_path):
    def profiles(i):
        body = {"phase": "recovering", "locked": True, "blend": .9}
        actors = [_animated(a, i, ragdoll=body) for a in (4, 8)] if i < 4 else []
        return {"maximum_joint_position_error": .25 if i == 2 else .95 if i == 12 else .01,
                "character_motion": actors}

    review = _capture(tmp_path, profile=profiles)
    solver = review["character_motion"]["scene_solver"]
    assert solver["all_frames"]["maximum_joint_position_error"] == .95
    assert solver["all_frames"]["peak_tick"] == 13
    peak = solver["during_ragdoll"]
    assert peak["sample_frames"] == 4 and peak["maximum_joint_position_error"] == .25
    assert peak["peak_tick"] == 3 and peak["peak_m"] is None
    assert len(review["review"]) == 1
    assert "0.25 world units" in review["review"][0] and "tick 3" in review["review"][0]


@pytest.mark.parametrize("scale,error,warn", [(.01, 5., False), (.01, 6., True), (10., .01, True)])
def test_scene_error_threshold_uses_native_world_scale(tmp_path, scale, error, warn):
    def profiles(i):
        locked = i < 5
        body = {"phase": "ragdoll" if locked else "active", "locked": locked, "blend": int(locked)}
        return {"meters_per_world_unit": scale, "maximum_joint_position_error": error if locked else 15.,
                "character_motion": [_animated(4, i, ragdoll=body)]}

    review = _capture(tmp_path, profile=profiles)
    solver = review["character_motion"]["scene_solver"]
    assert solver["all_frames"]["maximum_joint_position_error"] == 15
    assert solver["during_ragdoll"]["peak_m"] == pytest.approx(error * scale)
    assert solver["during_ragdoll"]["sample_frames"] == 5
    assert any("Scene solver" in message for message in review["review"]) is warn


def test_invalid_joint_telemetry_rejects_capture(tmp_path):
    with pytest.raises(ValueError, match="scene joint"):
        _capture(tmp_path, profile=lambda _: {"maximum_joint_position_error": -1})


def test_gaps_cannot_prove_release_or_lock_duration(tmp_path):
    def profiles(i):
        info = {}
        if i in (2, 3, 5):
            info["ragdoll"] = {"phase": "active" if i == 5 else "ragdoll",
                               "locked": i != 5, "blend": 0 if i == 5 else 1}
        return {"character_motion": [_animated(4, i, **info)]}

    actor = _capture(tmp_path, profile=profiles)["character_motion"]["actors"]["4"]
    assert actor["face"] is None
    body = actor["ragdoll"]
    assert body["release_ticks"] == [] and body["phase_changes"] == []
    assert body["locked_frames"] == 2 and body["locked_seconds"] is None
    assert body["lock_periods"][0]["release_tick"] is None
    assert body["final_locked"] is None and body["final_phase"] is None


@pytest.mark.parametrize("details", [
    {"face_lod": -1},
    {"face_controls": [["a", "jaw", float("nan")]]},
    {"face_controls": [["a", "jaw", 1], ["a", "jaw", 0]]},
    {"ragdoll": {"phase": "active", "blend": 0}},
    {"ragdoll": {"phase": "entering", "blend": 1.5, "locked": True}},
])
def test_rejects_malformed_physics_and_face_samples(tmp_path, details):
    with pytest.raises(ValueError):
        _capture(tmp_path, profile=lambda i: {"character_motion": [_animated(4, i, **details)]})
    assert not (tmp_path / "review").exists()


def test_review_attributes_same_clip_events_to_their_actor(tmp_path):
    def moving(tick):
        return {"character_motion": [
            {"actor_id": actor, "clip": "walk", "time_seconds": tick / 60,
             "playback_speed": 1, "markers": ["step"] if tick % actor == 0 else []}
            for actor in (2, 3)]}

    actors = _capture(tmp_path, profile=moving)["character_motion"]["actors"]
    assert actors["2"]["markers"] == {"step": 15}
    assert actors["3"]["markers"] == {"step": 10}


def test_support_review_catches_repeated_failed_plants_and_excludes_flight(tmp_path):
    def sample(tick):
        return {"character_motion": [
            {"actor_id": actor, "clip": "gait", "time_seconds": tick / 60,
             "playback_speed": 1, "soles_fitted": actor != 3,
             "grounded": actor != 2 or tick % 10 != 0} for actor in (1, 2, 3, 4)],
            "sole_contacts": [_contact(1, plant_serial=tick), _contact(4, plant_serial=1)]}

    result = _capture(tmp_path, profile=sample)
    actors = result["character_motion"]["actors"]
    assert actors["1"]["longest_grounded_without_contact"] == 30
    assert actors["2"]["longest_grounded_without_contact"] == 9
    assert actors["3"]["grounded_without_fit"] == 30
    assert actors["4"]["sustained_contact_frames"] == 29
    assert any("without a sustained plant" in msg for msg in result["review"])
    assert any("lacks a sole fit" in msg for msg in result["review"])


def test_same_surface_replant_keeps_real_drift_visible(tmp_path):
    def contacts(i):
        x = 0.0 if i < 15 else 2.0 if i < 22 else 2.06
        return {"sole_contacts": [_contact(4, x, plant_serial=1 if i < 15 else 2)]}

    report = _capture(tmp_path, profile=contacts)
    foot = report["character_motion"]["actors"]["4"]["feet"]["left"]
    assert foot["plant_drift_m"]["count"] == 2
    assert foot["peak_drift_m"] == pytest.approx(.06)
    assert any("drift" in message for message in report["review"])


def test_missing_or_legacy_telemetry_cannot_establish_a_lock(tmp_path):
    def contacts(i):
        legacy = _contact(4)
        del legacy["actor_id"]
        return {"sole_contacts": [legacy, _contact(5, support_static=False, support_id=8),
                                  _contact(6, planted=i == 1)]}

    report = _capture(tmp_path, profile=contacts)
    characters = report["character_motion"]
    assert characters["unassigned_sole_samples"] == 30
    assert set(characters["actors"]) == {"5", "6"}
    for actor in characters["actors"].values():
        foot = actor["feet"]["left"]
        assert foot["plant_drift_m"] is None and foot["peak_drift_m"] is None
        assert foot["measured_steps"] == 0
    assert sum("unverified" in item for item in report["review"]) == 2


@pytest.mark.parametrize("profile", [
    {"character_motion": [{"actor_id": 8, "clip": "run", "time_seconds": 0, "playback_speed": .5}] * 2},
    {"sole_contacts": [_contact(4), _contact(4)]},
    {"sole_contacts": [_contact(4, center=[0, math.nan, 1])]},
])
def test_corrupt_motion_cannot_publish_evidence(tmp_path, profile):
    with pytest.raises(ValueError, match="Duplicate|Non-finite"):
        _capture(tmp_path, profile=lambda _: profile)
    assert not (tmp_path / "review").exists()


def test_missing_profile_digest_cannot_be_used_for_contact_review(tmp_path):
    _capture(tmp_path)
    folder = tmp_path / "review"
    path = folder / "capture.json"
    receipt = json.loads(path.read_text())
    del receipt["sha256"]["profile.jsonl.gz"]
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="evidence hashes"):
        inspect_gameplay_render(folder)


def test_camera_modes_round_trip_through_named_and_positional_graphs():
    keys = "camera target offset_x offset_y offset_z look_height look_distance smoothing mode".split()
    for mode in ("orbit", "fixed", "first_person", None, "unknown"):
        args = ["Lens", "Walker", 0, 1.5, 0, 1.5, 5, 0] + ([mode] if mode else [])
        inputs = {k: {"literal": v} for k, v in zip(keys, args)}
        assert _graph_arguments("camera.follow", {"inputs": inputs}) == args
        patch = {"tick": [{"operation": "camera.follow", "node_id": "track", "arguments": args}]}
        if mode == "unknown":
            with pytest.raises(ValueError, match="camera mode"):
                validate_playable_patch(patch)
        else:
            validate_playable_patch(patch)
        if mode == "first_person":
            args[6] = 0
            with pytest.raises(ValueError, match="look distance"):
                validate_playable_patch(patch)


@pytest.mark.parametrize("key", [recipe["qualified_id"] for recipe in available_game_templates()])
def test_opening_camera_agrees_with_follow_and_doors_clear_the_approach(key):
    world = preview_template_world(key)
    actors = {actor["name"]: actor for actor in world["entities"]}
    for node in world["tick"]:
        args = node.get("arguments", [])
        if node["operation"] == "camera.follow":
            camera = actors[args[0]]
            assert camera["transform"]["position"] == args[2:5]
            if len(args) > 8 and args[8] == "first_person":
                assert args[3] == args[5] and args[6] > 0
                assert any(a.get("role") == "first_person_viewmodel"
                           and a["attachment"]["parent"] == args[0] for a in actors.values())
        elif node["operation"] == "interaction.automatic_doors":
            _, radius, lift, speed = args
            approach = next(n["arguments"][1] for n in world["tick"] if n["operation"] == "character.move")
            for actor in actors.values():
                if actor.get("role") == "automatic_door":
                    y = actor["transform"]["position"][1]
                    assert math.sqrt(radius ** 2 - y ** 2) >= approach * lift / speed + 1


@pytest.mark.parametrize("operation,values,expected", [
    ("animation.play", {"clip": "Stride"}, ["Stride", ""]),
    ("animation.stop", {}, []),
    ("animation.set_speed", {"speed": 0.5}, [0.5]),
])
def test_animation_commands_preserve_legacy_and_named_actor_slots(operation, values, expected):
    inputs = {key: {"literal": value} for key, value in values.items()}
    assert _graph_arguments(operation, {"inputs": inputs}) == expected
    inputs["actor"] = {"literal": "Second performer"}
    assert _graph_arguments(operation, {"inputs": inputs}) == [*expected, "Second performer"]
    assert _graph_arguments(operation, {"arguments": expected}) == expected


def test_animated_crowd_keeps_skin_parts_and_checks_actual_clocks(tmp_path):
    from tech_connector.game_engine.integration.skinned_crowd_probe import (
        add_animated_crowd, review_animated_crowd,
    )

    source = tmp_path / "scene.tcruntime"
    dest = tmp_path / "crowd.tcruntime"
    lines = ["TCRUNTIME\t2", "SCENEID\toriginal", "ANIMATION\tStride\t1\tRig",
             "SKIN\tA\tMesh\tRig", "SKIN\tB\tCoat\tRig", "SKIN\tC\tPet\tOtherRig"]
    for name, skin in (("Pilot", "A"), ("Coat", "B"), ("Pet", "C")):
        lines.extend([f"ENTITY\t{name}", f"TRANSFORM\t{name}\t0\t0\t0\t0\t0\t0\t1\t1\t1",
                      "\t".join(["RENDER", name, *(["0"] * 13), skin])])
        if name != "Pilot":
            lines.append(f"ATTACH\t{name}\tPilot\t0\t0\t0")
    original = "\n".join(lines)
    source.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError):
        add_animated_crowd(source, dest, 2, clip="Missing", source_actor="Pilot")
    with pytest.raises(ValueError):
        add_animated_crowd(source, source, 2, clip="Stride", source_actor="Pilot")
    actors = add_animated_crowd(source, dest, 2, clip="Stride", source_actor="Pilot")
    with pytest.raises(FileExistsError):
        add_animated_crowd(source, dest, 2, clip="Stride", source_actor="Pilot")
    assert source.read_text(encoding="utf-8") == original
    crowd = dest.read_text(encoding="utf-8")
    assert crowd.count("SKIN\t") == 3
    assert crowd.count("ATTACH\t") == 4
    for name in actors:
        assert f"ATTACH\t{name}__Part1\t{name}\t" in crowd
        assert f"Stride\trestart\t{name}\n" in crowd
    tracks = {str(i): {"name": name, "frames": 3, "advancing_frames": 2,
                       "clips": {"Stride": 3}, "poses": {f"Rig#{i}": 3},
                       "playback_speed": {"median": rate}}
              for i, (name, rate) in enumerate(zip(actors, (0.9, 1.1)))}
    review = {"frames": 3, "images": ["frame.png"], "character_motion": {
        "actors": tracks, "pose_checked_frames": 3, "pose_conflict_frames": 0,
        "same_clip_distinct_speed_frames": 3}}
    assert review_animated_crowd(review, actors, "Stride")["independent_playback"]
    tracks["1"]["poses"] = tracks["0"]["poses"]
    tracks["0"]["advancing_frames"] = 0
    assert len(review_animated_crowd(review, actors, "Stride")["issues"]) == 2

def test_water_review_counts_only_contact_ticks_and_excludes_readbacks(tmp_path):
    def profile(i):
        if i < 6:
            return {}
        return {"water_contacts": [dict(frame=i+1, body="Crate", surface="Bay", surface_y=1.,
                                        seconds=i/60., position=[0., 1., 2.], submerged=.5,
                                        displaced_m3=.2, lift_newtons=1962., relative_speed_m_s=.1,
                                        wake_count=2)]}

    timing = _capture(tmp_path, profile=profile)["timing"]
    track = timing["water_contacts"]["Crate"]
    assert track["wet_ticks"] == track["surfaces"]["Bay"] == 24
    assert track["first_tick"] == 7 and track["last_tick"] == 30
    assert track["mean_displaced_m3"] == pytest.approx(.2)
    assert track["peak_surface_wakes"] == 2
    work = timing["simulation_plus_render_ms"]
    assert work["count"] == 18 and work["median"] == 3 and work["over_60hz_budget"] == 0


@pytest.mark.parametrize("change", [dict(frame=0), dict(submerged=2), dict(displaced_m3=-1), dict(wake_count=-1)])
def test_reject_inconsistent_water_evidence(tmp_path, change):
    def profile(i):
        row = dict(frame=i+1, body="Prop", surface="Lake", seconds=i/60., position=[0., 0., 0.],
                   surface_y=0., displaced_m3=.01, submerged=.75, relative_speed_m_s=2.,
                   lift_newtons=98.1, wake_count=1)
        return {"water_contacts": [dict(row, **change)]}

    with pytest.raises(ValueError, match="water"):
        _capture(tmp_path, profile=profile)

@pytest.mark.parametrize("backend", ["d3d11", "d3d12", "vulkan"])
def test_backend_bound_capture_checks_every_rendered_frame(tmp_path, backend):
    report = _capture(tmp_path, renderer=backend, profile=lambda frame: {
        "renderer_backend": backend, "gpu_software_adapter": False,
    })
    assert report["timing"]["renderer"] == backend
    assert report["timing"]["adapters"] == ["Fixture"]
    assert inspect_gameplay_render(tmp_path / "review") == report
    receipt = tmp_path / "review" / "capture.json"
    changed = json.loads(receipt.read_text())
    changed["renderer"] = "d3d12" if backend == "d3d11" else "d3d11"
    receipt.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="renderer"):
        inspect_gameplay_render(tmp_path / "review")


@pytest.mark.parametrize("bad", [
    {"renderer_backend": "d3d11"}, {"renderer_backend": "automatic"}, {"gpu_software_adapter": True},
    {"gpu_software_adapter": None}, {"gpu_adapter_name": ""}, {"gpu_adapter_name": "Switched device"},
])
def test_partial_device_substitution_cannot_publish_a_review(tmp_path, bad):
    def profile(frame):
        props = {"renderer_backend": "vulkan", "gpu_software_adapter": False}
        if frame == 5:  # Before warmup completes, between screenshot captures.
            props.update(bad)
        return props

    with pytest.raises(ValueError, match="adapter|renderer"):
        _capture(tmp_path, renderer="vulkan", profile=profile)
    assert not (tmp_path / "review").exists()


def test_backend_selection_never_silently_turns_into_simulation_only(tmp_path):
    from tech_connector.game_engine.authoring.playable_level_service import run_native_replay
    from tech_connector.game_engine.runtime.player_renderer import preview_adapter, player_renderer

    with pytest.raises(ValueError, match="render evidence"):
        run_native_replay("player", "level", tmp_path, ["1 0 0 0 0"], 1,
                          trace_events=False, level_asset_id="level", renderer="vulkan")
    for value in ("automatic", "null", "", "d3d12 --renderer d3d11", None, True):
        with pytest.raises(ValueError, match="renderer"):
            player_renderer(value)
    with pytest.raises(ValueError, match="verify the preview"):
        preview_adapter("TC_PREVIEW_READY", "vulkan")
    with pytest.raises(ValueError, match="renderer"):
        preview_adapter('TC_PREVIEW_DEVICE {"renderer_backend":"d3d11"}', "vulkan")
