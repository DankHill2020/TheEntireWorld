"""Independent fixtures for portable rule planning, authoring and recovery."""
from copy import deepcopy
from itertools import permutations
from math import dist

import pytest

from tech_connector.services import spatial_game_service as games
from tech_connector.services.development_project_service import DevelopmentProjectService


BRIEF = "Pick up two repair kits. Deliver them to the dock. Dodge one mine, 35 seconds."
RULES = dict(objective_type="reach_objective", destination_clause="Deliver them to the dock.",
             required_objects=2, score_objects=2, hazard_objects=1, seconds=35, restart="Space")


def layout(*roles):
    return dict(
        environment=dict(palette="sand", border="rail"),
        title="Salvage", objective="Repair the dock", width=24, length=32, speed=1, spawn="center",
        placements={f"{role}_{i}": dict(shape="cylinder", color="red" if role == "lose" else "cyan",
                                         at="north", radius=1, activation="interact")
                    for i, role in enumerate(roles, 1)},
    )


def replies(*values):
    outputs = iter(values)

    def generate(system, packet, *, response_schema, timeout):
        assert packet["brief"] == BRIEF and response_schema["additionalProperties"] is False
        return deepcopy(next(outputs))

    return generate


def delivery():
    return layout("score", "score", "finish", "lose")


def review():
    return {
        "clause_1": dict(status="covered", evidence="Two distinct score objects"),
        "clause_2": dict(status="covered", evidence="Exit requires a score of two"),
        "clause_3": dict(status="covered", evidence="One hazard and a deadline of 35 seconds"),
    }


def test_review_reopens_wrong_requirements_before_repairing_layout():
    model = replies({**RULES, "destination_clause": ""}, layout("score", "score", "lose"),
                    dict(review(), clause_2=dict(status="rules", evidence="Delivery missing after collection")), RULES, delivery(), review())
    result = games.plan_game_design({"brief": BRIEF}, {}, generate=model)
    assert result["ok"]
    assert [row["stage"] for row in result["history"]] == ["rules", "design", "review"] * 2
    design = result["design"]
    assert design["target_score"] == 2 and design["on_target"] == "none"
    assert design["duration"] == 35 and design["on_timeout"] == "lose"
    assert [obj["effect"] for obj in design["objects"]] == ["score", "score", "exit", "lose"]
    assert len({obj["name"] for obj in design["objects"]}) == 4
    assert len({tuple(obj["at"]) for obj in design["objects"]}) == 4


@pytest.mark.parametrize("objective,minimum,count,finish,effects,target,timer", [
    ("reach_objective", 1, 2, "", ["score", "score"], "win", "lose"),
    ("reach_objective", 0, 0, "Return", ["win"], "none", "lose"),
    ("survive_clock", 0, 0, "", [], "none", "win"),
])
def test_modes(objective, minimum, count, finish, effects, target, timer):
    rules = dict(RULES, objective_type=objective, required_objects=minimum, score_objects=count,
                 destination_clause=finish)
    spec = layout(*("score" for _ in range(count)), *(["finish"] if finish else []), "lose")
    game = games._compile_instances(spec, rules)
    assert [o["effect"] for o in game["objects"]] == [*effects, "lose"]
    assert game["on_target"] == target and game["on_timeout"] == timer


def test_generated_layout_preserves_time_to_steer_in_every_order():
    spec = layout("score", "score", "score", "score", "finish", "lose")
    for row, position in zip(spec["placements"].values(), ("west", "east", "north", "south", "center", "east")):
        row["at"] = position
    game = games._compile_instances(spec, dict(RULES, score_objects=4, required_objects=4))
    for order in permutations(game["objects"][:4]):
        points = [game["spawn"], *[o["at"] for o in order], game["objects"][4]["at"]]
        travel = sum(dist(a, b) for a, b in zip(points, points[1:]))
        assert travel / game["speed"] <= game["duration"] / 2


def test_cannot_invent_omit_or_change_a_role():
    for spec in [layout("score"), layout("score", "score", "finish", "lose", "lose")]:
        with pytest.raises(ValueError):
            games._compile_instances(spec, RULES)
    game = games._compile_instances(delivery(), RULES)
    game["objects"][-1]["effect"] = "win"
    with pytest.raises(ValueError, match="bypass"):
        games.validate_game_design(game)


def test_no_invented_goal_or_silent_downgrade():
    unsupported = dict(RULES, objective_type="unsupported")
    attempts = [dict(RULES, destination_clause="Fly to Mars")] * 3
    for model, status in [(replies(*attempts), "rules_unresolved"), (replies(unsupported), "unsupported")]:
        assert games.plan_game_design({"brief": BRIEF}, {}, generate=model)["status"] == status


@pytest.fixture
def planned(tmp_path):
    store = DevelopmentProjectService(tmp_path)
    store._save(dict(id="dev", host="tech_connector", brief=BRIEF,
                     stages=[dict(status="pending", host="tech_connector")]))
    plan = store.plan_playable_game("dev", {}, generate=replies(RULES, delivery(), review()))
    assert store.plan_playable_game("dev", {}, generate=replies()) == plan
    return store, plan


def test_read_failure_resumes_without_creating_a_second_level(planned, monkeypatch):
    store, proposal = planned
    ops = []

    def operation(root, key, **params):
        ops.append(key)
        if len(ops) == 2:
            raise RuntimeError("Connection interrupted")
        return {"ok": True, "level_asset_id": "demo-level", "design": proposal["design"]}

    monkeypatch.setattr(games, "garden_operation", operation)
    args = store, "dev", "tech_connector", proposal["digest"]
    assert games.build_reviewed_game(*args, approved=False)["status"] == "approval_required"
    assert not ops
    assert games.build_reviewed_game(*args, approved=True)["status"] == "needs_inspection"
    receipt = games.build_reviewed_game(*args, approved=True)
    assert receipt["ok"] and receipt["reused"] and not receipt["playtested"]
    assert ops == ["editor.create_spatial_game", "editor.inspect_spatial_game", "editor.inspect_spatial_game"]


def test_readback_must_agree_even_after_successful_write(planned, monkeypatch):
    store, proposal = planned
    changed = dict(proposal["design"], duration=90)
    monkeypatch.setattr(games, "garden_operation", lambda root, name, **kw:
                        {"ok": True, "level_asset_id": "demo", "design": kw.get("design", changed)})
    result = games.build_reviewed_game(store, "dev", "tech_connector", proposal["digest"], approved=True)
    assert not result["ok"] and result["status"] == "needs_inspection"


def test_no_write_on_changed_brief(planned):
    store, proposal = planned
    store._save(dict(store.load("dev"), brief="different"))
    with pytest.raises(ValueError, match="changed"):
        games.build_reviewed_game(store, "dev", "tech_connector", proposal["digest"], approved=True)


def test_disabled_unreal_bridge_does_not_leave_phantom_write(planned):
    store, proposal = planned

    class Disabled:
        host = "unreal"

        def select_session(self, port):
            return {"ok": True}

        def session_at(self, port):
            return {"ok": True, "project_dir": "Sandbox"}

        def validate_operation(self, key, params):
            return {"ok": True}

        def run_operation(self, *args, **kwargs):
            return {"ok": False, "status": "approval_required"}

    receipt = games.build_reviewed_game(store, "dev", "unreal", proposal["digest"], approved=True,
                                        session_port=50000, facade=Disabled())
    assert receipt["status"] == "approval_required"
    assert not store.load("dev")["playable_outputs"]


def test_incomplete_review_retries_only_the_review():
    partial = review()
    del partial["clause_2"]
    model = replies(RULES, delivery(), {"issues": []}, partial, review())
    out = games.plan_game_design({"brief": BRIEF}, {}, generate=model)
    assert out["ok"]
    assert [r["stage"] for r in out["history"]] == ["rules", "design", "review", "review", "review"]


def test_geometry_repair_does_not_rewrite_rules():
    model = replies(RULES, layout("finish"), delivery(), review())
    out = games.plan_game_design({"brief": BRIEF}, {}, generate=model)
    assert out["ok"]
    assert [r["stage"] for r in out["history"]] == ["rules", "design", "design", "review"]


def test_no_credit_for_empty_reviews():
    model = replies(RULES, delivery(), *[{"issues": []}] * 3)
    out = games.plan_game_design({"brief": BRIEF}, {}, generate=model)
    assert not out["ok"] and out["status"] == "review_unresolved"


def test_deadline_includes_detours_and_closed_corridors_fail():
    game = dict(width=20, length=12, spawn=[-8, 0],
                objects=[dict(effect="win", at=[8, 0], activation="touch"),
                         dict(effect="lose", at=[0, 0], activation="touch", radius=3)])
    distance = games._travel_metric(game)
    assert distance([-8, 0], [8, 0]) > 16
    game["length"] = 6
    with pytest.raises(ValueError, match="safe travel"):
        games._travel_metric(game)


def test_legacy_and_styled_surfaces():
    plan = games._compile_instances(delivery(), RULES)
    for border in ("colonnade", "rail", "plain", "freight"):
        plan["environment"]["border"] = border
        surfaces = games.arena_surfaces(plan)
        assert surfaces[0]["name"] == "Floor"
        assert len({s["name"] for s in surfaces}) == len(surfaces)
        for s in surfaces[1:]:
            assert any(abs(s["position"][i]) - s["size"][i] / 2 >= plan[key] / 2 - 1e-6
                       for i, key in [(0, "width"), (2, "length")])
    data = plan.pop("environment")
    assert games.validate_game_design(plan)
    plan["environment"] = {**data, "border": "invented"}
    with pytest.raises(ValueError):
        games.validate_game_design(plan)


def test_batch_scope_does_not_hide_sibling_requirements():
    from tech_connector.services.development_project_service import _classify_parts, _development_requirements
    context = " ".join(f"Paint the panel numbered {n}." for n in range(12))
    source = context + " Leave the center panel unchanged."
    rows = _development_requirements(source)
    calls = []

    def generate(system, packet, **kwargs):
        calls.append(packet)
        assert packet["raw_prompt"] == source
        assert all(r["allowed_areas"] for r in packet["requirements"])
        return {r["id"]: "levels" for r in packet["requirements"]}

    for host in ("blender", "maya", "unreal", "tech_connector"):
        result, _, error = _classify_parts(rows, host, {}, {}, generate, provider_prompt=source)
        assert not error and len(result) == len(rows)
        assert result[rows[-1]["id"]]["area"] == "project"
    assert len(calls) == 8


def test_field_guide_respects_choice_scope_and_input_budget():
    from tech_connector.services.prompt.plan_generation import planning_field_guide

    schema = games._object(axis=games._choice("local", "world"),
                           secret=games._choice("do not echo me", "user text"),
                           fixed={"const": 333}, variants={"oneOf": [games._choice("X", "Y")]})
    original = deepcopy(schema)
    assert planning_field_guide(schema, visible_text="", room=100) == {"axis": "local | world"}
    assert not planning_field_guide(schema, visible_text="", room=1)
    assert not planning_field_guide(schema, visible_text="world or local axis", room=100)
    assert original == schema


def test_generic_confirmation_has_no_evidence():
    verdict = dict(review(), clause_2={"status": "covered", "evidence": "Verified"})
    model = replies(RULES, delivery(), verdict, review())
    result = games.plan_game_design({"brief": BRIEF}, {}, generate=model)
    assert result["ok"] and len(result["history"]) == 4
    assert "clause_2" in result["history"][2]["issues"][0]


def test_old_build_can_only_be_inspected(planned, monkeypatch):
    store, proposal = planned
    saved = store.load("dev")
    saved["playable_proposal"]["version"] -= 1
    saved["playable_outputs"] = {"tech_connector": dict(
        digest=proposal["digest"], destination=str(store.store.project_root),
        level_asset_id="old", state="saved_verified")}
    store._save(saved)
    assert store.plan_playable_game("dev", {}, generate=replies())["status"] == "previous_build"
    monkeypatch.setattr(games, "garden_operation", lambda *a, **kw:
                        dict(ok=True, level_asset_id="old", design=proposal["design"]))
    result = games.build_reviewed_game(store, "dev", "tech_connector", proposal["digest"], approved=True)
    assert result["ok"] and result["operations"] == ["editor.inspect_spatial_game"]
    with pytest.raises(ValueError, match="changed"):
        games._check_build(saved, proposal["digest"])
