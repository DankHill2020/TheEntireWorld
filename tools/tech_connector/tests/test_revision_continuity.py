"""General revision invariants. No live hosts, benchmark fixtures or generated execution."""
import ast
import copy

import pytest

from tech_connector.services import project_edit_tool_loop_service as loop
from tech_connector.services.project_edit.repair.revisions import (
    AnnotationRevision, BodyRevision, MeasuredRevision, merge_changes,
)
from tech_connector.services.prompt import plan_completion_service as completion
from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.prompt.revision_bindings import (
    carry_forward, discovery_revision, outline_steps, rebind_positions,
)


def test_partial_edit_keeps_siblings_imports_and_original_order(tmp_path):
    path = tmp_path / "utilities.py"
    path.write_text("def f(): return 0\ndef g(): return 1\n")
    def change(action, owner, value):
        return dict(action=action, path=path.name, target_symbol=owner, new_content=value)
    original = [change("ensure_import", "math", "sin"), change("ensure_import", "math", "cos"),
                change("replace_symbol", "g", "def g(): return cos(0)"),
                change("replace_symbol", "f", "def f(): return sin(g())")]
    update = dict(original[2], path=str(path), new_content="def g(): return cos(2)")
    normalized = loop._normalize_changes(tmp_path, {path}, [update])
    result = loop._merge_retry_changes(original, normalized)
    assert result == [*original[:2], dict(update, path=path.name), original[3]]
    assert merge_changes(result, normalized) == result
    result[0]["new_content"] = "tan"
    assert original[0]["new_content"] == "sin"


def test_text_anchors_are_independent_and_ambiguous_repair_is_not_guessed():
    a = dict(action="replace_text", path="logic.cpp", target_symbol="A", new_content="a")
    b = dict(a, target_symbol="B", new_content="b")
    assert merge_changes([a, b], [dict(a, new_content="c")])[-1] == b
    with pytest.raises(ValueError):
        merge_changes([a, a], [dict(a, new_content="c")])


def test_helper_revision_preserves_every_other_byte():
    body = ('def collect(items: list) -> list:\n'
            '    # Keep this comment.\n'
            '    def key(é, /,\n'
            '            *, n: int = 1):\n'
            '        return é + n\n'
            '    return [key(item) for item in items]\n')
    errors = ["Requested complete type hints are invalid or missing: key (parameters é; return)"]
    revision = AnnotationRevision.prepare(body, errors)
    assert revision.apply({"key@3.é":"int", "key@3.return":"int"}) == (
        body.replace("é, /", "é: int, /").replace("1):", "1) -> int:"))
    assert not AnnotationRevision.prepare(body, errors + ["bad import"])
    for value in ["undetermined", "Any", "int()", "bool: pass"]:
        with pytest.raises(ValueError):
            revision.apply({"key@3.é":value, "key@3.return":"int"})


def test_local_patches_use_original_line_numbers():
    source = "def apply(x):\n    a = x\n    b = a + 1\n    return b\n"
    revision = BodyRevision(source, ())
    result = revision.apply({"edits":[
        dict(first=2, last=2, replacement="    v = x\n    a = abs(v)"),
        dict(first=4, last=4, replacement="    return b * 2")]})
    assert result.endswith("    b = a + 1\n    return b * 2\n")
    for edits in [[(1,2)], [(3,4), (2,3)], [(2,5)]]:
        with pytest.raises(ValueError):
            revision.apply({"edits":[dict(first=i, last=j, replacement="") for i,j in edits]})


def test_private_checks_survive_probe_replacement_and_reject_behavior_tradeoff():
    request = "Preserve positives. Clamp negatives to zero."
    source = "def clamp(x: int) -> int:\n    return x\n"
    change = dict(action="replace_symbol", target_symbol="clamp", path="values.py", new_content=source)
    tests = [dict(example="clamp(813)", expected="813", clause="Preserve positives."),
             dict(example="clamp(-52)", expected="0", clause="Clamp negatives to zero.")]
    def observe(code, probes, target):
        return loop._literal_probe_results(request, code, probes, target)
    saved = MeasuredRevision.advance(None, "clamp", [change], source, tests,
                                    [tests[1]["clause"]], observe, loop._probe_value)
    assert len(saved.checks) == 1
    tests[0]["expected"] = "0"
    change["new_content"] = source.replace("return x", "return 0")
    assert saved.scoped_edit().source == source
    assert "813" not in str(saved.scoped_edit().packet(request))
    assert saved.losses("clamp", change["new_content"], observe, loop._probe_value)
    assert saved.losses("clamp", "invalid(", observe, loop._probe_value)
    assert MeasuredRevision.advance(saved, "clamp", [change], change["new_content"],
                                     tests, [], observe, loop._probe_value) is saved
    fixed = source.replace("return x", "return max(x, 0)")
    assert not saved.losses("clamp", fixed, observe, loop._probe_value)


@pytest.mark.parametrize("host", ["unreal", "maya", "blender", "garden"])
def test_execution_and_proof_edges_follow_the_same_producers(host):
    ref = {"from_action":"planned_3", "result_path":"path"}
    calls = [{}, {}, {"depends_on":["planned_1"]}, {"inspection_source_calls":[3]},
             {"arguments":{"host":host, "params":{"nested":[ref]}}, "expected_outcomes":[
                 {"equals":ref}, {"equals":{"from_action":"planned_4"}}]}]
    before = copy.deepcopy(calls)
    packet = completion.repair_invocations(calls, {"planned_5"})
    assert [c["call_id"] for c in packet] == ["planned_1","planned_3","planned_4","planned_5"]
    remap = {f"planned_{i}":f"planned_{i+1}" for i in range(1,6)}
    after = rebind_positions([{}, *calls], remap)
    assert after[3]["depends_on"] == ["planned_2"]
    assert after[4]["inspection_source_calls"] == [4]
    assert after[5]["arguments"]["params"]["nested"][0]["from_action"] == "planned_4"
    assert after[5]["expected_outcomes"][0]["equals"]["from_action"] == "planned_4"
    assert after[5]["expected_outcomes"][1]["equals"]["from_action"] == "planned_5"
    assert calls == before


def test_added_outline_step_preserves_nonadjacent_links():
    steps = outline_steps([{"step_id":"step_1"}, {}, {"step_id":"step_2"},
                           {"step_id":"step_3","depends_on":["step_1", "step_2"]}])
    assert steps[-1]["depends_on"] == ["step_1","step_3"]


def test_recovery_context_is_in_source_order_with_verification(monkeypatch):
    clauses = dict(a="Publish the curve.", b="Read the curve.", c="Compare the lengths.")
    def generate(system, packet, **kw):
        keys = list(packet["outcomes"])
        if keys == list(clauses):
            return {"c":dict(method="Compare lengths.", observe="Lengths match.")}
        if keys == ["b"]:
            assert list(packet["accepted_steps"]) == ["a","c"]
            assert packet["accepted_steps"]["a"]["success_condition"] == "Curve exists."
        return {keys[0]:dict(method=clauses[keys[0]], observe="Curve exists.")}
    monkeypatch.setattr(planner, "_model_json", generate)
    assert list(planner._outcome_steps(" ".join(clauses.values()), clauses, {})) == list(clauses)


def test_discovery_preserves_stable_positions_without_repeating_unavailable_operation():
    calls = [dict(action_type="query_dcc", arguments=dict(host="test", operation=op))
             for op in ["start", "missing", "remaining", "consumer"]]
    calls[-1]["arguments"]["params"] = {"items":[{"from_action":"planned_3","result_path":"value"}]}
    retry = discovery_revision({"function_calls":calls}, lambda host, name: name != "missing")
    assert "missing" not in str(retry["function_calls"])
    assert "planned_2" in retry["planning_failure"]
    packet = completion.repair_invocations(retry["function_calls"], {"planned_4"})
    assert [r["call_id"] for r in packet] == ["planned_3", "planned_4"]


@pytest.mark.parametrize("action, prefix", [("query_dcc", "planned"), ("mcp_read_tool", "mcp")])
def test_covered_dependencies_rebound_and_proof_restored_across_revision(action, prefix):
    def call(name):
        return dict(action_type=action, arguments={"operation":name})
    def binding(pos):
        return {"from_action":f"{prefix}_{pos}", "result_path":"record"}
    original = [call("list"), call("other"), call("confirm")]
    original[2].update(check_ids=["C1"], depends_on=[f"{prefix}_1"],
                       expected_outcomes=[{"path":"record", "equals":binding(1)}])
    coverage = {"work":{"status":"covered", "call_ids":[f"{prefix}_3"]}}
    proposal = [call("new"), call("list"), call("confirm")]
    revised = carry_forward(original, proposal, coverage)
    assert "depends_on" not in proposal[2]
    assert revised[2]["check_ids"] == ["C1"]
    assert revised[2]["depends_on"] == [f"{prefix}_2"]
    assert revised[2]["expected_outcomes"][0]["equals"] == binding(2)
    with pytest.raises(ValueError, match="original inputs"):
        carry_forward(original, list(reversed(proposal)), coverage)
    with pytest.raises(ValueError, match="original inputs"):
        carry_forward(original, [call("confirm")], coverage)


def test_host_readback_keeps_distinct_expectations_on_one_property():
    call = {"action_type":"execute_dcc", "arguments":{"host":"blender",
            "operation":"modeling.create_procedural_wall",
            "params":{"name":"Fence", "height":2, "thickness":0.5, "style":"metal"}}}
    plan = planner._normalise_idempotent_dcc_calls({"function_calls":[call]})
    query = plan["function_calls"][-1]
    path = query["expected_outcomes"][0]["path"]
    explicit = {"path":path, "equals":{"from_action":"planned_1","result_path":"value"}}
    query["expected_outcomes"].insert(0, explicit)
    revised = planner._normalise_idempotent_dcc_calls(plan)
    assert revised["function_calls"] == plan["function_calls"]


def test_dependency_binds_both_compact_payload_and_review_receipt():
    from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec
    from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
    from tech_connector.services.prompt.prompt_plan_verification_service import invocation_digest
    operations = [op for op in typed_operation_descriptors("maya") if op["key"] == "scene.list_joints"]
    row = {"action_type":"query_dcc", "call_id":"planned_2",
           "arguments":{"host":"maya", "operation":"scene.list_joints", "params":{}},
           "depends_on":["planned_1"], "inspection_source_calls":[1]}
    packet = {"raw_prompt":"List the joints.", "previous_plan":{"function_calls":[row]},
              "semantic_hypothesis":{"host":"maya","read_only_requested":True},
              "context_candidates":[{"kind":"dcc_api_resolution","value":{"internal_operations":operations}}]}
    codec = build_compact_plan_codec(packet, planner._dcc_planning_response_schema(packet))
    assert codec.packet["previous_plan"]["function_calls"] == [row]
    assert invocation_digest([row]) != invocation_digest([dict(row, depends_on=[])])


def test_repair_context_includes_new_transitive_reads_only():
    from tech_connector.services.project_edit.source.single_declaration import writer_source
    module = ("def score(x):\n    return 0\ndef helper(x):\n    return normalize(x)\n"
              "def unrelated():\n    return 928\ndef normalize(x):\n    return abs(x)\n")
    owner = ast.parse(module).body[0]
    visible = writer_source(module, owner, "Revise score", revision="def score(x): return helper(x)")
    assert "return normalize(x)" in visible and "return abs(x)" in visible and "928" not in visible


def test_method_splice_preserves_enclosing_scope_and_dependency_order(tmp_path):
    from tech_connector.services.project_edit.workflow.checkpoints import _untouched_repair_regressions
    path = str(tmp_path / "catalog.py")
    source = ("from adapter import convert\nDEFAULT = 27\n@registered\nclass Catalog(Base):\n"
              "    class Units:\n        label = 'seconds'\n"
              "    def read(self): return convert(DEFAULT)\n"
              "    def count(self): return 0\n")
    change = source.replace("return 0", "return 1")
    def issues(candidate):
        return _untouched_repair_regressions(
            [(path,"",source)], [(path,"",candidate)], repair_targets=[(path,"Catalog.count")])
    assert not issues(change)
    assert not issues("from typing import List\n" + change)
    assert issues(change.replace("from adapter import convert\n", ""))
    assert issues(change.replace("DEFAULT = 27\n", "") + "DEFAULT = 27\n")
    assert issues(change.replace("@registered\n", ""))
    assert issues(change.replace("(Base)", ""))
    assert issues(change.replace("seconds", "days"))


def test_selected_repairs_traverse_unselected_helpers_methods_async_and_cycles(tmp_path):
    from tech_connector.services.repair_dependency_order_service import order_selected_repairs
    package, engine = str(tmp_path / "lib" / "__init__.py"), str(tmp_path / "lib" / "client.py")
    files = [(package, "", "async def fetch(): return 3"),
             (engine, "", "from . import fetch as read\n"
              "class Store:\n"
              "    async def run(self): return await self.middle()\n"
              "    async def middle(self): return await self.load()\n"
              "    async def load(self): return await self.other()\n"
              "    async def other(self): return await self.load() + await read()\n")]
    targets = [{"path":engine, "symbol":"Store." + n} for n in ("run", "other", "load")]
    targets.append({"path":package, "symbol":"fetch"})
    ordered, providers = order_selected_repairs(targets, files)
    assert [t["symbol"] for t in ordered] == ["fetch","Store.other","Store.load","Store.run"]
    assert providers == {(package,"fetch"),(engine,"Store.load"),(engine,"Store.other")}


def test_callback_dependency_and_package_initializer_are_part_of_the_proof(tmp_path):
    from tech_connector.services.repair_dependency_order_service import (
        expand_proof_dependency_paths, order_selected_repairs,
    )
    client, init, utils = [str(tmp_path / n) for n in ("run.py", "pkg/__init__.py", "pkg/utils.py")]
    files = [(client, "", "from pkg.utils import rank\ndef order(items): return sorted(items, key=rank)"),
             (init, "", "DEFAULT = 42"), (utils, "", "def rank(item): return item.priority")]
    targets = [dict(path=client, symbol="order"), dict(path=utils, symbol="rank")]
    ordered, providers = order_selected_repairs(targets, files)
    assert ordered == targets[::-1] and providers == {(utils, "rank")}
    assert expand_proof_dependency_paths(files, {client}) == {client, init, utils}


def test_dependency_order_ignores_foreign_scope_and_superseded_aliases(tmp_path):
    from tech_connector.services.repair_dependency_order_service import order_selected_repairs
    client, obsolete, active = [str(tmp_path / f"{name}.py") for name in ("client","old","active")]
    files = [(client,"from old import read as fetch",
              "from active import read as fetch\ndef run(): return fetch()\n"
              "def unrelated():\n    from old import read as fetch\n    return fetch()"),
             (obsolete,"","def read(): return 1"), (active,"","def read(): return 2")]
    targets = [dict(path=client, symbol="run"), dict(path=obsolete, symbol="read"), dict(path=active, symbol="read")]
    ordered, providers = order_selected_repairs(targets, files)
    assert providers == {(active, "read")}
    assert ordered.index(targets[2]) < ordered.index(targets[0])


def test_local_class_repair_retains_state_decorators_contract_and_interfaces(tmp_path):
    from tech_connector.services.project_edit.repair.prompts import build_project_edit_class_set_repair_stage
    from tech_connector.services.project_edit_workflow_runner_attempt_validate import _compact_local_class_repair_stage
    path = str(tmp_path / "ledger.py")
    sibling = str(tmp_path / "rates.py")
    cls = ("@dataclass(frozen=True)\nclass Ledger:\n    credit: int\n"
           "    def value(self):\n        return quote(self.credit)")
    stage = build_project_edit_class_set_repair_stage(
        [(path, "", "from dataclasses import dataclass\nfrom rates import quote\n" + cls),
         (sibling, "", "def quote(amount: int) -> int: return amount")],
        class_targets=[(path, "Ledger")], objective="Repair ledger balances.",
        approved_contract="Retain currency units.", validation_errors=["[repair-scope:class] wrong total"])
    packet = _compact_local_class_repair_stage(stage).user_prompt
    assert cls in packet and path in packet and "Retain currency units." in packet
    assert "rates.py" in packet and "amount" in packet
    assert "consumer-called methods" in packet


@pytest.mark.parametrize("tail", ["    def follow(self):", "class Group:\n    flag = 0"])
def test_no_truncated_or_ambiguous_class_promoted(tmp_path, tail):
    from tech_connector.services.project_edit.repair.symbols import apply_project_edit_generated_class_set_repair
    path = str(tmp_path / "groups.py")
    files = [(path, "", "class Group:\n    flag = True\n")]
    source = "class Group:\n    flag = False\n"
    repaired, problems = apply_project_edit_generated_class_set_repair(
        files, class_targets=[(path, "Group")], replacement_response=source + tail)
    assert problems and repaired == files
    repaired, problems = apply_project_edit_generated_class_set_repair(
        files, class_targets=[(path, "Group")], replacement_response=source)
    assert not problems and "flag = False" in repaired[0][2]


def test_blueprint_identity_cannot_drift_during_repair():
    def bound(port, **prints):
        return {"unreal_context_snapshot":{"scene_identity":"project", "session_port":port,
                                           "fingerprints":prints}, "function_calls":[{}]}
    initial = bound(12, player="current")
    assert completion._retains_context(initial, bound(12, player="current", mesh="known"))
    for bad in [bound(13, player="current"), bound(12), bound(12, player="stale")]:
        assert not completion._retains_context(initial, bad)
        assert completion._review_key(initial) != completion._review_key(bad)
