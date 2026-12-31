"""Past links may guide ordering. They never bind an asset, value or approval."""
import pytest

from tech_connector.services.prompt import observed_dependencies as links


def example(name="first", execution="r1"):
    actions=[]
    trace=[]
    results={}
    for aid, op, params, is_read in (
        ("a","typed.first",{"label":name},False),
        ("b","typed.second",{"contents":[{"from_action":"a","result_path":"asset_id"}]},False),
        ("c","typed.check",{"asset":{"from_action":"a","result_path":"asset_id"}},True),
        ("d","typed.check",{"asset":{"from_action":"b","result_path":"asset_id"}},True),
    ):
        kind = "query_dcc" if is_read else "execute_dcc"
        actions.append(dict(id=aid,type=kind,source="canonical_prompt_plan",requires_approval=not is_read,
                            args=dict(host="test",operation=op,params=params)))
        trace.append(dict(id=aid,host="test",operation=op,status="completed",
                          checks_total=int(is_read),checks_passed=int(is_read)))
        results[aid]=dict(ok=True,observed_outcomes=[{"value":name}])
    return (dict(actions=actions,planning_review=dict(status="verified",coverage=[dict(status="covered")])),
            dict(status="completed",execution_id=execution,validation={"valid":True},
                 results=results,action_trace=trace))


@pytest.fixture
def memory(monkeypatch):
    monkeypatch.setattr(links,"_signature",lambda host,key:"test_version")
    return links.ObservedDependencies()


def available():
    return {"t1":{"action_type":"execute_dcc","fixed_arguments":{"operation":"typed.first"}},
            "t2":{"action_type":"execute_dcc","fixed_arguments":{"operation":"typed.second"},
                  "args_schema":{"properties":{"contents":{"type":"array"}}}}}


def test_only_repeated_distinct_checked_runs_can_advise_future_ordering(memory,monkeypatch):
    assert memory.observe(*example("private_name")) == 1
    assert memory.observe(*example("private_name","r2")) == 1
    assert memory.observe(*example("changed_name","r1")) == 1
    assert not memory.hints("test",available())
    assert memory.observe(*example("different_object","r3")) == 1
    assert memory.hints("test",available()) == [{"producer":"t1","consumer":"t2","input":"contents"}]
    assert all(value not in repr(memory._entries) for value in ("private_name","different_object"))
    assert not memory.hints("other",available())
    assert not memory.hints("test",{"t1":available()["t1"]})
    monkeypatch.setattr(links,"_signature",lambda host,key:"changed_version")
    assert not memory.hints("test",available())


@pytest.mark.parametrize("field",["partial","unobserved","stale","dry","manual","failed_check","missing_evidence"])
def test_unverified_changes_cannot_promote_links(memory,field):
    graph, report = example()
    if field=="partial":
        report["status"]="partial_failure"
    if field=="unobserved":
        report["action_trace"][-1]["checks_total"]=0
    if field=="stale":
        report["action_trace"][0]["requires_reconciliation"]=True
    if field=="dry":
        graph["actions"][0]["args"]["params"]["dry_run"]=True
    if field=="manual":
        graph["actions"][0]["source"]="imported"
    if field=="failed_check":
        report["action_trace"][-1]["checks_passed"]=0
    if field=="missing_evidence":
        report["results"]["c"]["observed_outcomes"]=[]
    assert memory.observe(graph,report)==0
    assert not memory._entries
