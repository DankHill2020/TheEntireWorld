"""Exercise controller comparison and both chat renderers without a model or remote host."""
from copy import deepcopy

import pytest

from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext
from tech_connector.services.chat_report_service import format_action_plan_chat_report
from tech_connector.services.observation_report import discrepancy_lines, observation_lines, planned_observations


@pytest.fixture(autouse=True)
def no_log(monkeypatch):
    monkeypatch.setattr("tech_connector.services.diagnostic_service.log_ui_event", lambda *args, **kwargs: None)


def test_real_editor_write_and_reopen_matches_declared_report(tmp_path):
    # Exercise the actual adapter boundary. A fabricated completed receipt
    # cannot catch a native handler silently omitting a required field.
    graph = {"goal": "Create and verify a material", "actions": [
        {"id": "planned_1", "type": "execute_dcc", "requires_approval": True,
         "args": {"host": "tech_connector", "operation": "editor.create_asset",
                  "params": {"name": "CopperSample", "type_id": "tc.material",
                             "properties": {"roughness": 0.35}}}},
        {"id": "planned_2", "type": "query_dcc", "depends_on": ["planned_1"],
         "args": {"host": "tech_connector", "operation": "editor.properties",
                  "params": {"asset_id": {"from_action": "planned_1", "result_path": "asset_id"}}},
         "expected_outcomes": [{"path": "result.roughness", "approx": 0.349, "tolerance": 0.002}]},
    ]}
    report = ActionExecutionEngine().execute_plan(
        graph, ExecutionContext(project_root=str(tmp_path), approved=True))
    assert report["status"] == "completed"
    for key in ("planned_1", "planned_2"):
        assert report["results"][key]["raw_result"]["status"] == "completed"
    assert report["observations"] == {"planned_2": [
        {"path": "result.roughness", "type": "number", "value": 0.35}]}
    for simple in (False, True):
        assert "roughness=0.35" in format_action_plan_chat_report(graph, report, simple=simple)


@pytest.mark.parametrize("verified,value", [(False, {}), (None, {}), (True, {"ok": False})])
def test_unsuccessful_synchronous_dispatch_is_never_completed(verified, value):
    from tech_connector.services.action_execution_engine import _synchronous_dcc_receipt
    receipt = _synchronous_dcc_receipt("other", "read", value, verified=verified)
    assert receipt["status"] == "failed" and not receipt["ok"]


def _run(*, mcp=False, fields=None, values=None, status="completed", retry=0):
    engine = ActionExecutionEngine()
    key, kind, prefix = ("mcp_1", "mcp_read_tool", "structured_content") if mcp else ("planned_1", "query_dcc", "result")
    args = {"server": "studio", "tool": "sample", "arguments": {}} if mcp else {
        "host": "maya", "operation": "sample", "params": {"id": 53}}
    checks = fields or [{"path": prefix + ".rate", "approx": 37, "tolerance": 0.01},
                        {"path": prefix + ".points.0", "equals": [0, 5.5, -1]},
                        {"path": prefix + ".enabled", "equals": False}]
    action = {"type": kind, "id": key, "args": args, "expected_outcomes": checks}
    graph = {"actions": [action]}
    raw = {"ok": True, "status": "completed", **args, "read_only": True,
           prefix: values or {"rate": 37.008, "points": [[0, 5.5, -1]], "enabled": False},
           "validation_results": [{"type": "outcome", "passed": True, "expected": checks[0],
                                   "validation_origin": "controller",
                                   "observed": 8675309}]}
    result = engine._normalize_action_result(action, engine.registry.require(kind),
        raw, context=ExecutionContext(), retry_count=retry).to_dict()
    report = engine._final_report("test", "test", deepcopy(graph), status,
        {"valid": True, "graph": deepcopy(graph)}, {}, {key: result},
        statuses={key: {"status": "completed" if result["ok"] else "failed"}})
    return graph, report


@pytest.mark.parametrize("mcp", [False, True])
@pytest.mark.parametrize("kind,value", [("number", 0), ("boolean", False), ("number", 17.75)])
def test_report_unknown_values_without_predicting_a_result(mcp, kind, value):
    path = ("structured_content" if mcp else "result") + ".count"
    checks = [{"path": path, "measure": kind}]
    graph, report = _run(mcp=mcp, fields=checks, values={"count": value})
    action = graph["actions"][0]
    calls = [{"action_type": action["type"], "expected_outcomes": checks}]
    assert planned_observations(calls) == {action["id"]: [{"path": path, "type": kind}]}
    assert report["observations"][action["id"]] == [{"path": path, "type": kind, "value": value}]
    assert observation_lines(graph, report)


@pytest.mark.parametrize("kind,value", [("number", False), ("number", None), ("boolean", 0),
                                      ("number", "19"), ("number", float("inf")), ("string", "host text")])
def test_measurement_type_mismatch_fails_instead_of_reporting_success(kind, value):
    graph, report = _run(fields=[{"path":"result.count","measure":kind}], values={"count":value})
    assert not report["results"]["planned_1"]["ok"]
    assert not observation_lines(graph, report)


@pytest.mark.parametrize("path", ["result.password", "metadata.salt", "result.refresh_token"])
def test_measurements_cannot_expose_arbitrary_paths(path):
    from tech_connector.services.observation_report import valid_measurement
    from tech_connector.services.prompt.prompt_plan_verification_service import plan_review_structure_blocker
    assert not valid_measurement("query_dcc", {"path":path, "measure":"number"})
    assert not valid_measurement("execute_dcc", {"path":"result.count", "measure":"number"})
    issue = plan_review_structure_blocker({"function_calls":[
        {"action_type":"query_dcc","arguments":{},"expected_outcomes":[{"path":path,"measure":"number"}]}]})
    assert "must measure a public" in issue


@pytest.mark.parametrize("kind, excluded", [("string", True), ("boolean", True),
                                             ("integer", False), (["number", "null"], False)])
def test_declared_measurement_type_must_be_possible(kind, excluded):
    from tech_connector.services.prompt.prompt_plan_verification_service import _excludes_result_path
    schema = {"type":"object","properties":{"depth":{"type":kind}}}
    assert _excludes_result_path(schema, "depth", "number") is excluded


@pytest.mark.parametrize("mcp", [False, True])
def test_projected_checks_use_host_observations_in_both_chat_modes(mcp):
    graph, report = _run(mcp=mcp)
    act = graph["actions"][0]
    checks = act["expected_outcomes"]
    fields = planned_observations([{"action_type": act["type"], "arguments": act["args"],
                                    "expected_outcomes": checks}])
    key = act["id"]
    trace = report["action_trace"][0]
    assert trace["checks_total"] == trace["checks_passed"] == len(checks)
    assert fields[key] == [{"path": checks[0]["path"], "type": "number"},
                           {"path": checks[1]["path"], "type": "vector", "length": 3},
                           {"path": checks[2]["path"], "type": "boolean"}]
    assert report["observations"][key] == [dict(row, value=value)
        for row, value in zip(fields[key], [37.008, [0, 5.5, -1], False])]
    for simple in (False, True):
        text = format_action_plan_chat_report(graph, report, simple=simple)
        assert "rate=37.008" in text and "points.0=[0, 5.5, -1]" in text and "enabled=false" in text
        assert "8675309" not in text


@pytest.mark.parametrize("value", ["untrusted", None, {}, [2, "file"], [[1]], list(range(6)),
                                   float("nan"), float("inf"), 2**1000])
def test_unsafe_values_have_no_schema(value):
    assert not planned_observations([{"action_type": "query_dcc",
        "expected_outcomes": [{"path": "result.value", "equals": value}]}])


@pytest.mark.parametrize("path", ["result.secret", "result.clientToken", "result.api_key",
                                "result.otp", "result.session", "result.filePath", "result.bad\nname",
                                "result.<a>", "result.d:/data", "args.count", "observed", "result.",
                                "result.count..name", "structured_content.rate"])
def test_private_or_invalid_paths_are_excluded(path):
    assert not planned_observations([{"action_type": "query_dcc",
        "expected_outcomes": [{"path": path, "equals": 34}]}])


@pytest.mark.parametrize("status", ["preflight_failed", "dry_run", "approval_required", "failed", "rejected",
                                    "partial_failure", "cancelled"])
def test_unfinished_graph_never_reports_measurements(status):
    graph, report = _run(status=status)
    assert not report["observations"] and not observation_lines(graph, report)


def test_unrelated_actions_and_non_measurement_predicates():
    check = {"path": "result.rate", "equals": 4}
    assert not planned_observations([{"action_type": "execute_dcc", "expected_outcomes": [check]}])
    assert not planned_observations([{"action_type": "query_dcc", "call_id": "planned_9", "expected_outcomes": [check]}])
    assert not planned_observations([{"action_type": "query_dcc", "expected_outcomes": [
        {"path": "result.rate", "exists": True}, {"path": "result.rate", "truthy": True},
        {"path": "result.rate", "approx": True}, {"path": "result.rate", "contains": 4}]}])


def test_no_replacement_from_unobserved_or_failed_comparison():
    for value in (999, "37"):
        _, report = _run(fields=[{"path": "result.rate", "approx": 37}], values={"rate": value})
        assert not report["observations"]
    assert not _run(retry=1)[1]["observations"]


def test_stale_plan_or_tampered_measurement_cannot_enter_chat():
    graph, report = _run()
    graph["actions"][0]["args"]["params"]["id"] = 82
    assert not observation_lines(graph, report)
    graph, report = _run()
    report["observations"]["planned_1"][0]["value"] = "untrusted"
    assert not observation_lines(graph, report)


@pytest.mark.parametrize("key,bad", [("action_id","wrong"), ("action_type","execute_dcc"),
                                     ("ok",False), ("validation_results",[])])
def test_query_binding_must_be_confirmed(key, bad):
    graph, report = _run()
    report["results"]["planned_1"][key] = bad
    assert not observation_lines(graph, report)


@pytest.mark.parametrize("key,bad", [("host","other"), ("operation","other"), ("dry_run", True),
                                     ("requires_reconciliation", True), ("status","failed")])
def test_raw_query_must_be_confirmed(key, bad):
    graph, report = _run()
    report["results"]["planned_1"]["raw_result"][key] = bad
    assert not observation_lines(graph, report)


@pytest.mark.parametrize("mcp", [True, False])
@pytest.mark.parametrize("status", ["partial_failure", "failed"])
def test_flag_all_and_only_confirmed_differences(mcp, status):
    root = "structured_content" if mcp else "result"
    checks = [{"path": root + ".rate", "approx": 33, "tolerance": 0.1},
              {"path": root + ".active", "equals": True},
              {"path": root + ".offset", "approx": [0, 0, 0], "tolerance": 0.001},
              {"path": root + ".matches", "equals": 4},
              {"path": root + ".missing", "equals": 0},
              {"path": root + ".token", "equals": 1},
              {"path": root + ".size", "measure": "number"}]
    graph, report = _run(mcp=mcp, status=status, fields=checks,
                         values=dict(rate=33.08, active=False, offset=[0, 0, 3], matches=4, token=9, size=3))
    key = graph["actions"][0]["id"]
    assert not observation_lines(graph, report) and not report["observations"]
    assert [v["path"] for v in report["discrepancies"][key]] == [root + ".active", root + ".offset"]
    lines = discrepancy_lines(graph, report)
    assert len(lines) == 1 and "active expected true, read false" in lines[0] and "[0, 0, 3]" in lines[0]
    selected = planned_observations([{"action_type": graph["actions"][0]["type"],
                                      "expected_outcomes": checks}], comparisons_only=True)
    assert not any(v["path"].endswith((".token", ".size")) for v in selected[key])
    report["discrepancies"][key][0]["value"] = 0
    assert not discrepancy_lines(graph, report)


def test_cannot_report_differences_for_unconfirmed_or_modified_reads():
    graph, report = _run(status="failed", fields=[{"path": "result.depth", "equals": 1}], values={"depth": 4})
    assert discrepancy_lines(graph, report)
    for update in ({"dry_run": True}, {"requires_reconciliation": True}, {"result": {"depth": 1}},
                   {"operation": "other"}, {"ok": False}):
        altered = deepcopy(report)
        altered["results"]["planned_1"]["raw_result"].update(update)
        assert not discrepancy_lines(graph, altered)
    graph["actions"][0]["args"]["params"]["id"] = 81
    assert not discrepancy_lines(graph, report)


@pytest.mark.parametrize("mcp", [True, False])
def test_host_sourced_assertions_have_no_authority(mcp):
    engine = ActionExecutionEngine()
    kind = "mcp_read_tool" if mcp else "query_dcc"
    action = {"id": "probe", "type": kind, "args": {}}
    predicate = {"path": "result.angle", "equals": 17}
    raw = {"ok": True, "status": "completed", "result": {"angle": 17},
           "expected_outcomes": [predicate], "validation_results": [
               {"type": "outcome", "expected": predicate, "observed": 17,
                "validation_origin": "controller", "passed": True}]}
    result = engine._normalize_action_result(action, engine.registry.require(kind), raw,
        context=ExecutionContext(), retry_count=0).to_dict()
    report = engine._final_report("test", "test", {"actions": [action]}, "completed", {}, {},
                                  {"probe": result}, statuses={"probe": {"status": "completed"}})
    # Raw technical diagnostics survive for troubleshooting and still block on failure.
    assert len(result["validation_results"]) == 2
    assert all(row["validation_origin"] == "host" for row in result["validation_results"])
    assert report["action_trace"][0]["checks_total"] == report["action_trace"][0]["checks_passed"] == 0
    assert not report["observations"]
    raw["validation_results"][0]["passed"] = False
    result = engine._normalize_action_result(action, engine.registry.require(kind), raw,
        context=ExecutionContext(), retry_count=0).to_dict()
    assert not result["ok"]


def test_failed_controller_check_still_counts_as_a_failure():
    _, report = _run(fields=[{"path": "result.rate", "equals": 98}], status="failed")
    trace = report["action_trace"][0]
    assert trace["checks_total"] == 1 and trace["checks_passed"] == 0
