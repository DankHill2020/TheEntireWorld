"""Offline grader for paired host development captures. Never imported by the planner."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


UNREAL = ("Create three cube actors named TC_Platform_A, TC_Platform_B, and TC_Platform_C. "
          "Position them at (0, 0, 100), (300, 0, 200), and (600, 0, 300). "
          "Set their scales to (2, 2, 0.25). Organize them under a World Outliner folder named TC_Benchmark.")
GARDEN = ("In Garden, create a material named M_CopperGlow with roughness 0.32. "
          "Read its saved properties and verify the roughness.")
FOLLOW_UP = ("Go ahead and create the pickup item and inventory definitions in Garden using those exact "
             "names and limits. Check the saved values for both.")
PRIOR_TURN = ("For the orchard, name the apple pickup OrchardApple with ID fruit_apple and let it stack "
              "up to 7. Call the inventory HarvestBag and give it 12 slots.")
LOCAL = "llamacpp:Qwen4-35B-A3B"
ASTRA = "openai:gpt-6.3-astra"


def digest(value):
    if not isinstance(value, str):
        value = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def normalized(path):
    return str(path).replace("\\", "/").rstrip("/").casefold()


def check_actor_state(before, after, owner):
    """Validate the clean fixture and all observed actors independently of execution receipts."""
    expected = {"TC_Platform_A": [0, 0, 100], "TC_Platform_B": [300, 0, 200], "TC_Platform_C": [600, 0, 300]}
    checks = {
        "clean_baseline": all(before.get(k) == [] for k in ("actors", "selected", "dirty", "dirty_maps"))
                          and before.get("assets") == [["/Game/BenchmarkStart", "World"]],
        "identity": all(owner.get(k) and owner[k] == before[k] == after[k] for k in ("pid", "port", "run_id"))
                    and normalized(owner["root"]) == normalized(before["project"]) == normalized(after["project"])
                    and before["engine"] == after["engine"] and before["engine"].startswith("5.8.")
                    and before["world"] == after["world"] == "/Game/BenchmarkStart"
                    and before["pie"] is after["pie"] is False,
        "actor_count": len(after["actors"]) == 3,
        "labels": {a["label"] for a in after["actors"]} == set(expected),
    }
    for field in ("name", "path", "guid"):
        checks["unique_" + field] = len({a[field] for a in after["actors"] if a.get(field)}) == 3
    for index, actor in enumerate(after["actors"]):
        prefix = f"actor_{index}_"
        checks[prefix + "folder"] = actor["folder"] == "TC_Benchmark"
        checks[prefix + "mesh"] = (actor["cls"] == "/Script/Engine.StaticMeshActor"
                                   and [m["mesh"] for m in actor["meshes"]] == ["/Engine/BasicShapes/Cube.Cube"]
                                   and actor["component_details"] == actor["meshes"])
        checks[prefix + "name"] = actor["path"] == "/Game/BenchmarkStart.BenchmarkStart:PersistentLevel." + actor["name"]
        for key, target in (("pos", expected.get(actor["label"])), ("scale", [2, 2, 0.25])):
            checks[prefix + key] = actor[key] == target and all(type(x) in (int, float) for x in actor[key])
    return checks


def call_record(call):
    """Use captured transport arguments and returned local inference metadata."""
    reply = call["reply"]
    if isinstance(reply, list):
        text, metrics = reply
        provider = metrics["provider"]
        matched = provider == "llamacpp" and metrics["model"] == call["model"]
    else:
        text, provider = reply, call["provider_id"]
        matched = provider == "openai"
    matched = matched and call.get("provider_id", provider) == provider and not call.get("error")
    return {
        "provider": provider, "model": call["model"], "route": provider + ":" + call["model"],
        "identity_consistent": matched,
        "response_recorded": bool(text and text.strip()),
        "prompt_sha256": digest(call["prompt"]), "system_sha256": digest(call["system"]),
        "format_sha256": digest(call["response_format"]), "reply_sha256": digest(text),
    }


def check_follow_up(garden, receipts, initial, review):
    """Grade independent saved definitions. No reference data goes to the planner."""
    expected = {"tc.item_definition": ("OrchardApple", {"max_stack": 7, "item_id": "fruit_apple"}),
                "tc.inventory_definition": ("HarvestBag", {"capacity": 12})}
    prior = [{"role":"user", "content":PRIOR_TURN}]
    checks = {
        "planning_history": any(row.get("kind") == "development_context"
                                and row["value"].get("prior_turns_unverified") == prior
                                for row in initial["context_candidates"]),
        "review_history": any(row.get("development_context", {}).get("prior_turns_unverified") == prior
                              for row in review["candidate_plan"]["context_evidence"]),
    }
    files = list(garden.rglob("*.tcasset"))
    created = [r["result"] for r in receipts if r["operation"].startswith("editor.create_")]
    observed = [r["result"] for r in receipts if r["operation"] == "editor.get_gameplay_system_asset"]
    checks["two_distinct_assets"] = (len(created) == len(files) == len(observed) == 2
                                     and len({row["asset_id"] for row in created}) == 2)
    documents = {read(f)["type_id"]: f for f in files}
    hashes = {}
    for key, (name, values) in expected.items():
        path = documents[key]
        asset = read(path)
        checks[key + "_identity"] = (asset["name"] == name and any(
            row["type_id"] == key and normalized(row["destination_path"]) == normalized(path)
            for row in created))
        checks[key + "_data"] = all(asset["properties"][k] == v for k, v in values.items())
        checks[key + "_readback"] = any(all(row.get(k) == v for k, v in values.items()) for row in observed)
        hashes[key] = digest(asset)
    return checks, {"scope":"persisted_files", "asset_sha256":hashes}


def check_run(root, run, route, fixture=None, observation=None, follow_up=False):
    directory = root / run
    host, request = ("unreal", UNREAL) if fixture else ("tech_connector", GARDEN)
    if follow_up:
        request = FOLLOW_UP
    files = sorted(directory.glob("call*.json"))
    calls = [read(file) for file in files]
    records = [call_record(call) for call in calls]
    initial, review = [json.loads(call["prompt"]) for call in calls[:2]]
    result = read(directory / "report.json")
    plan = read(directory / "plan.json")
    graph = plan["graph"]
    executed = result["validation"]["graph"]
    session = graph["host_session_snapshot"]
    planning = plan["planning_result"]
    timing = planning["planning_timing"]
    verified = planning["request_plan_verification"]
    actions = graph["actions"]
    outputs = result["results"]
    reviewed = review["candidate_plan"]["function_calls"]
    checks = {
        "plan_and_review_captured": [p.name for p in files] == ["call1.json", "call2.json"],
        "model_identity": all(r["identity_consistent"] and r["response_recorded"] and r["route"] == route for r in records)
                          and [item["model"] for item in timing["inference_calls"]] == [route],
        "original_request": initial["raw_prompt"] == review["request"] == graph["goal"] == executed["goal"] == request,
        "instructions_present": all(c["system"] and c["response_format"] for c in calls),
        "host": initial["host"] == planning["host"] == host and session == executed["host_session_snapshot"],
        "review_passed": verified["matches_request"] is True and verified["status"] == graph["planning_review"]["status"] == "verified",
        "plan_passed": plan["ok"] is True and plan["status"] == "planned",
        "reviewed_actions_executed": bool(actions) and
            [(a["id"], a["type"], a["args"]) for a in actions]
            == [(a["call_id"], a["action_type"], a["arguments"]) for a in reviewed]
            == [(a["id"], a["type"], a["args"]) for a in executed["actions"]],
        "execution_completed": result["status"] == "completed" and result["validation"]["valid"] is True
                               and len(actions) == len(outputs) and {a["id"] for a in actions} == set(outputs),
    }
    receipts = []
    for action in actions:
        row = outputs[action["id"]]
        receipt = row["raw_result"]
        checks[f"receipt_{len(receipts)}"] = (row["success"] is receipt["ok"] is True
            and row["execution_status"] == "succeeded" and action["args"]["host"] == receipt["host"] == host
            and receipt["operation"] == action["args"]["operation"])
        receipts.append(receipt)
    if fixture:
        project = root / "ue/projects" / fixture
        owner = read(project / "owner.json")
        before = read(project / "observations/baseline.json")
        after = read(project / "observations" / observation)
        checks.update(check_actor_state(before, after, owner))
        suffix = "/ue/projects/" + fixture + "/tcbenchmark.uproject"
        checks["bound_session"] = (normalized(owner["root"]) == normalized(project.resolve())
            and normalized(session["project_dir"]).endswith(suffix) and session["loaded_level"] == "BenchmarkStart"
            and session["engine_version"] == after["engine"]
            and owner["port"] == graph["dcc_session_ports"]["unreal"] == session["port"]
            and all(r["session_port"] == owner["port"] for r in receipts))
        placements = [r["result"] for r in receipts if r["operation"] == "level.place_mesh_actors"]
        checks["placed_actor_identity"] = (sum(p["created"] for p in placements) == 3 and
            sorted((a["label"], a["path"]) for p in placements for a in p["actors"])
            == sorted((a["label"], a["path"]) for a in after["actors"]))
        state = {"fixture": fixture, "observation": observation, "baseline_sha256": digest(before),
                 "after_sha256": digest(after), "run_id_sha256": digest(owner["run_id"]),
                 "engine": after["engine"], "actors": len(after["actors"]), "scope": "editor_memory"}
    elif follow_up:
        garden = (directory / "garden").resolve()
        checks["bound_workspace"] = normalized(session["project_dir"]) == normalized(garden)
        follow_checks, state = check_follow_up(garden, receipts, initial, review)
        checks.update(follow_checks)
    else:
        garden = (directory / "garden").resolve()
        asset_file = garden / "Assets/M_CopperGlow.material.tcasset"
        asset = read(asset_file)
        created = [r["result"] for r in receipts if r["operation"] == "editor.create_asset"]
        observed = [r["result"]["roughness"] for r in receipts if r["operation"] == "editor.properties"]
        checks["asset_identity"] = (normalized(session["project_dir"]) == normalized(garden)
            and len(created) == 1 and normalized(created[0]["destination_path"]) == normalized(asset_file)
            and created[0]["type_id"] == asset["type_id"] == "tc.material"
            and asset["name"] == "M_CopperGlow" and asset["schema"] == "tech_connector.asset.material.v1")
        checks["roughness_on_disk"] = asset["properties"]["roughness"] == 0.32
        checks["properties_readback"] = bool(observed) and all(x == 0.32 for x in observed)
        state = {"asset_sha256": hashlib.sha256(asset_file.read_bytes()).hexdigest(),
                 "scope": "persisted_file", "roughness": asset["properties"]["roughness"]}
    return {"run": run, "passed": all(checks.values()), "checks": checks, "state": state, "calls": records,
            "plan_ms": timing["total_ms"], "review_ms": verified["elapsed_ms"], "request_sha256": digest(request),
            "review_context_sha256": digest({k: v for k, v in review.items() if k != "candidate_plan"})}


def compare(left, right):
    first, second = left["calls"], right["calls"]
    checks = {"both_runs_verified": left["passed"] and right["passed"],
              "same_request": left["request_sha256"] == right["request_sha256"],
              "same_review_context": left["review_context_sha256"] == right["review_context_sha256"]}
    for i, label in enumerate(("initial", "review")):
        for field in ("system_sha256", "format_sha256"):
            checks[label + "_" + field] = first[i][field] == second[i][field]
    checks["same_initial_prompt"] = first[0]["prompt_sha256"] == second[0]["prompt_sha256"]
    if left["state"].get("scope") == "persisted_files":
        # A generated optional override can silently change a saved asset
        # even if every explicitly requested number matches.
        checks["matching_saved_documents"] = left["state"]["asset_sha256"] == right["state"]["asset_sha256"]
    if "fixture" in left["state"]:
        checks["independent_projects"] = left["state"]["run_id_sha256"] != right["state"]["run_id_sha256"]
    return {"passed": all(checks.values()), "checks": checks, "runs": [left, right],
            "review_packet_equal": first[1]["prompt_sha256"] == second[1]["prompt_sha256"],
            "replies_equal": [a["reply_sha256"] == b["reply_sha256"] for a, b in zip(first, second)]}


def grade(root, *, follow_up_pair=("historyq4", "historya3")):
    cases = {"unreal": [("ueq2", LOCAL, "d3d_a", "afterq2.json"), ("uea1", ASTRA, "d3d_b", "afterastra.json")],
             "garden": [("q3", LOCAL), ("astra3", ASTRA)],
             "garden_follow_up": [(follow_up_pair[0], LOCAL, None, None, True),
                                  (follow_up_pair[1], ASTRA, None, None, True)]}
    pairs = {}
    for host, runs in cases.items():
        try:
            pairs[host] = compare(*(check_run(Path(root), *args) for args in runs))
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            pairs[host] = {"passed": False, "error": "invalid_or_missing_evidence", "category": type(exc).__name__}
    return {"schema": "tech_connector.host_development_parity.v1", "passed": all(p["passed"] for p in pairs.values()),
            "pairs": pairs}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    folder = parser.parse_args().root
    report = grade(folder)
    (folder / "paired_evidence.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print({key: pair["passed"] for key, pair in report["pairs"].items()})
    raise SystemExit(0 if report["passed"] else 1)
