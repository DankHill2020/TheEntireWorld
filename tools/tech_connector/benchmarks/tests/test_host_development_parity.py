import json

import pytest

from tech_connector.benchmarks.host_development_parity import (
    ASTRA, GARDEN, call_record, check_actor_state, check_run, compare, grade,
)


def fixture():
    owner = dict(pid=42, port=3000, root="C:/fixture", run_id="abc")
    before = dict(pid=42, port=3000, project="C:/fixture/", run_id="abc", engine="5.8.4",
                  actors=[], selected=[], dirty=[], dirty_maps=[], pie=False, world="/Game/BenchmarkStart",
                  assets=[["/Game/BenchmarkStart", "World"]])
    actors = []
    for i, suffix in enumerate("ABC"):
        mesh = {"mesh": "/Engine/BasicShapes/Cube.Cube"}
        actors.append(dict(name=suffix, guid=str(i), label="TC_Platform_" + suffix,
                           path="/Game/BenchmarkStart.BenchmarkStart:PersistentLevel." + suffix,
                           cls="/Script/Engine.StaticMeshActor", pos=[300 * i, 0, 100 * (i + 1)],
                           scale=[2, 2, .25], folder="TC_Benchmark", meshes=[mesh], component_details=[mesh]))
    return before, {**before, "actors": actors}, owner


@pytest.mark.parametrize("damage", [
    lambda b, a: b.update(actors=[{}]),
    lambda b, a: a.update(pid=43),
    lambda b, a: a.update(run_id="changed"),
    lambda b, a: a["actors"].pop(),
    lambda b, a: a["actors"].append(a["actors"][0]),
    lambda b, a: a["actors"][1].update(guid="0"),
    lambda b, a: a["actors"][1].update(label="TC_Platform_A"),
    lambda b, a: a["actors"][1].update(folder="Old"),
    lambda b, a: a["actors"][1].update(pos=[0, 0, 200]),
    lambda b, a: a["actors"][1].update(scale=[2, 2, .5]),
    lambda b, a: a["actors"][1]["meshes"][0].update(mesh="/Engine/BasicShapes/Sphere.Sphere"),
])
def test_independent_scene_rejects_stale_or_partial_state(damage):
    before, after, owner = fixture()
    assert all(check_actor_state(before, after, owner).values())
    damage(before, after)
    assert not all(check_actor_state(before, after, owner).values())


def test_local_metadata_rejects_silent_model_change():
    call = dict(model="expected", reply=["{}", {"provider": "llamacpp", "model": "other"}],
                prompt="private text", system="instructions", response_format={})
    record = call_record(call)
    assert not record["identity_consistent"]
    assert "private text" not in json.dumps(record)


def test_garden_uses_disk_and_reviewed_calls(tmp_path):
    run = tmp_path / "demo"
    garden = run / "garden"
    (garden / "Assets").mkdir(parents=True)
    asset = garden / "Assets/M_CopperGlow.material.tcasset"
    host = "tech_connector"
    actions = [{"id": str(i), "type": t, "args": {"host": host, "operation": op}}
               for i, (t, op) in enumerate([("execute_dcc", "editor.create_asset"), ("query_dcc", "editor.properties")])]
    graph = dict(goal=GARDEN, actions=actions, planning_review={"status": "verified"},
                 host_session_snapshot={"project_dir": str(garden)})
    verification = dict(matches_request=True, status="verified", elapsed_ms=5)
    timing = dict(inference_calls=[{"model": ASTRA}], total_ms=5)
    plan = dict(ok=True, status="planned", graph=graph, planning_result=dict(
        host=host, request_plan_verification=verification, planning_timing=timing))
    results = {}
    for a, data in zip(actions, [dict(destination_path=str(asset), type_id="tc.material"), dict(roughness=.32)]):
        results[a["id"]] = dict(success=True, execution_status="succeeded", raw_result=dict(ok=True, result=data, **a["args"]))
    report = dict(status="completed", validation=dict(graph=graph, valid=True), results=results)
    calls = [dict(call_id=a["id"], arguments=a["args"], action_type=a["type"]) for a in actions]
    initial = dict(host=host, raw_prompt=GARDEN)
    review = dict(request=GARDEN, candidate_plan={"function_calls": calls})
    def write(name, data):
        (run / name).write_text(json.dumps(data), encoding="utf-8")
    write("plan.json", plan)
    write("report.json", report)
    def write_call(n, packet, model="gpt-6.3-astra"):
        write(f"call{n}.json", dict(prompt=json.dumps(packet), model=model, provider_id="openai",
                                   system="same", response_format={"type": "object"}, reply="{}"))
    write_call(1, initial)
    write_call(2, review)
    material = dict(name="M_CopperGlow", schema="tech_connector.asset.material.v1",
                    type_id="tc.material", properties={"roughness": .32})
    asset.write_text(json.dumps(material), encoding="utf-8")
    left = check_run(tmp_path, "demo", ASTRA)
    assert left["passed"]
    review["candidate_plan"]["note"] = "a different candidate"
    write_call(2, review)
    right = check_run(tmp_path, "demo", ASTRA)
    paired = compare(left, right)
    assert paired["passed"] and not paired["review_packet_equal"]
    left["state"] = {"scope":"persisted_files", "asset_sha256":{"a":"same","b":"original"}}
    right["state"] = {"scope":"persisted_files", "asset_sha256":{"a":"same","b":"changed"}}
    different = compare(left, right)
    assert not different["passed"] and not different["checks"]["matching_saved_documents"]
    right["state"] = left["state"].copy()
    assert compare(left, right)["passed"]
    right["calls"][0]["system_sha256"] = "other"
    assert not compare(left, right)["passed"]
    write_call(2, review, "unexpected")
    assert not check_run(tmp_path, "demo", ASTRA)["passed"]
    write_call(2, review)
    material["properties"]["roughness"] = .4
    asset.write_text(json.dumps(material), encoding="utf-8")
    assert not check_run(tmp_path, "demo", ASTRA)["passed"]


def test_missing_evidence_fails_closed(tmp_path):
    assert not grade(tmp_path)["passed"]
