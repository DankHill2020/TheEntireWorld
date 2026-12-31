"""Offline negative controls for finality, interrupted chains and graph rewrites."""
import random
from types import SimpleNamespace

import pytest

from tech_connector.services.execution_acceptance import acceptance, requirement_findings
from tech_connector.services.execution_progress import _contains_checks


def test_coverage_is_per_host_and_a_sampler_is_not_a_read():
    from tech_connector.api import operation_coverage
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    inventory = operation_coverage()
    assert not inventory["live_verified"] and not inventory["unavailable"]
    rows = inventory["operations"]
    assert not [r for r in rows if r["invalid_readers"] or r["findings"]]
    for host in inventory["counts"]["host"]:
        registered = dcc_operation_registry(host)
        assert {r["operation"] for r in rows if r["host"] == host} == set(registered)
    assert all(not set(r["readers"]).intersection(r["samplers"]) for r in rows)


@pytest.mark.parametrize("field", ["unobserved_writes", "unobserved_requirements", "reconcile", "evidence_error"])
def test_contradictions_override_summary(field):
    report = {"status":"completed", "outcome":{"state":"checks_passed", field:["pending"]}}
    assert acceptance(report)["requires_inspection"]
    assert not acceptance(report)["ok"]


def test_stronger_checks_require_same_field_value_and_units():
    def check(**kwargs):
        return _contains_checks({"expected_outcomes":[{"path":"result.value", "approx":7, **kwargs}]},
                                [{"path":"result.value", "approx":7, "tolerance":0.001}])
    assert check() and check(tolerance=0.0001)
    assert not any([check(tolerance=.1), check(tolerance=True), check(path="result.other"),
                    check(approx=8), check(normalize_expected="radians")])


def test_randomized_lost_or_rebound_requirements():
    rng = random.Random(21073)
    for n in range(2, 42):
        clauses = {f"c{i}": str(rng.getrandbits(32)) for i in range(n)}
        rows = [dict(clause_id=k, request=v, status="covered", call_ids=[k]) for k,v in clauses.items()]
        graph = {"actions":[{"id":k} for k in clauses],
                 "planning_review":{"coverage":rows,"reviewed_request_clauses":clauses}}
        rng.shuffle(rows)
        assert not list(requirement_findings(graph))
        if n % 3 == 0:
            rows.pop()
        elif n % 3 == 1:
            rows[0]["call_ids"] = ["absent"]
        else:
            rows[0]["request"] = rows[-1]["request"]
        assert list(requirement_findings(graph))


def test_chain_reuses_only_same_step_and_blocks_after_unconfirmed_change(monkeypatch):
    import tech_connector.api as api
    monkeypatch.setattr(api, "plan_prompt_to_action_graph", lambda prompt, roots: {"goal":prompt})
    monkeypatch.setattr(api, "_project_roots", lambda *args: [])
    deliveries = []
    def dispatch(graph, *, policy, **kwargs):
        deliveries.append(policy["submission_id"])
        if kwargs["dry_run"]:
            return {"status":"dry_run"}
        return {"status":"completed","outcome":{"state":"checks_passed" if graph["goal"]=="start" else "unverified"}}
    client = SimpleNamespace(project_root=None, settings={}, execute_action_graph=dispatch,
        _require_unlocked=lambda: SimpleNamespace(to_dict=lambda: {}), _tag=lambda *args, **kwargs: {})
    def run(preview=False):
        return api.TechConnectorHeadlessAPI.execute_prompt_chain(client, ["start","modify","publish"],
            policy={"submission_id":"retry"}, stop_on_error=False, dry_run=preview)
    first = run()
    assert not first.ok and first.result["stopped"] and first.result["verified_steps"] == 1
    assert first.result["steps"][-1]["requires_inspection"]
    assert len(set(deliveries)) == len(deliveries) == 2
    assert not run().ok and deliveries[:2] == deliveries[2:]
    preview = run(True)
    assert preview.ok and preview.result["preview_ok"] and not preview.result["verified"]
    assert not acceptance({"status":"dry_run"})["ok"]


def test_identity_conflicts_follow_host_scope_and_defaults():
    from tech_connector.services.operation_links import creation_conflicts
    descriptor = SimpleNamespace(key="create", optional={"folder":"root"},
                                 invocation_contract={"creation_identity":["folder","name"]})
    rows = [{"id":key,"type":"execute_dcc","args":{"host":"x","params":{"name":"n"}}} for key in "ab"]
    bindings = dict.fromkeys("ab", descriptor)
    rows[1]["args"]["params"]["folder"] = "root"
    assert list(creation_conflicts(rows, bindings))
    rows[1]["args"]["session_port"] = 42
    assert not list(creation_conflicts(rows, bindings))

