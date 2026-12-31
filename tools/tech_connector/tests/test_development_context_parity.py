"""Provider-neutral planning evidence, assembled before any model call."""
import json
import pytest
from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine import request_context as snapshots
from tech_connector.services.prompt import prompt_plan_verification_service as verification


@pytest.mark.parametrize(("name","key"), [("Garden","tech_connector"), ("Motion Builder","motionbuilder"),
    ("Unreal","unreal"), ("3ds Max","3dsmax"), ("Blender","blender")])
def test_binding_and_review_receive_same_scope(name, key):
    prior = "Retain the bindings. " + "a" * 5100 + " Keep both endpoints."
    extras = {"application_selection":{"application":name, "selected_objects":[{"name":"Marble","password":"other"}],
              "level":"Lobby", "port":7676, "token":"sensitive"},
              "conversation_history":[{"role":"user","content":prior}, {"role":"assistant","content":"preliminary"}],
              "constraints":["Preserve names"],"api_key":"private"}
    request = RequestContext(text="Change the selected item.", project_roots=("C:/private/folder",), extras=extras)
    facts = snapshots.development_context(request, key, workspace_bound=True)
    assert facts["host"] == key and facts["workspace_bound"]
    assert name.lower() in [key,*facts["host_aliases"]]
    assert facts["application_selection"]["level"] == "Lobby"
    text = json.dumps(facts)
    assert prior in text and "Marble" in text and "Preserve names" in text
    assert not any(v in text for v in ("7676", "sensitive", "other", "private"))
    review = verification._compact_candidate({"context_evidence":[
        {"kind":"development_context","source":"request_context","value":facts}]})
    assert review["context_evidence"][0]["development_context"] == facts


@pytest.mark.parametrize("key", ["create_inventory_definition", "create_item_definition", "create_effect_system"])
def test_repeated_named_creations_are_one_proposal_only(key, tmp_path):
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    from tech_connector.services.engine_editor_operation_service import native_editor_argument_findings
    op = "editor." + key
    def proposal(folder, **fields):
        return {"action_type":"execute_dcc", "arguments":{"host":"tech_connector", "operation":op,
                "params":{"name":"A", "folder":folder, **fields}}}

    first = proposal("Assets")
    duplicate = {**first, "reason":"Inspect saved values"}
    read = {"action_type":"query_dcc", "arguments":{"host":"tech_connector", "operation":"editor.properties",
            "params":{"asset_id":{"from_action":"planned_2", "result_path":"asset_id"}}}}
    planned = _normalise_idempotent_dcc_calls({"function_calls":[first, duplicate, read]})
    assert planned["planning_normalization"]["coalesced_identical_creation_proposals"] == 1
    assert planned["function_calls"][1]["arguments"]["params"]["asset_id"]["from_action"] == "planned_1"
    assert not planned["function_calls"][0].get("inspection_source_calls")
    assert read["arguments"]["params"]["asset_id"]["from_action"] == "planned_2"
    assert not native_editor_argument_findings({"function_calls":[first, proposal("Other")]}, tmp_path)
    conflict = {"function_calls":[first, proposal("Assets/", properties={"enabled":False})]}
    assert any("Duplicate creation" in err for err in native_editor_argument_findings(conflict, tmp_path))


def test_required_and_optional_field_meanings_survive_review():
    candidate = verification._compact_candidate({"function_calls":[{
        "action_type":"execute_dcc","arguments":{"host":"tech_connector",
        "operation":"editor.create_inventory_definition","params":{"name":"X","capacity":9,"slots":[{"id":"A"}]}}}]})
    assert "equipment" in candidate["function_calls"][0]["argument_effects"]["slots"]


def test_unrelated_host_selection_is_not_rebound():
    req = RequestContext(text="Make a new one",extras={"application_selection":{
        "application":"maya","selected_objects":["AnotherHost"]}})
    assert "AnotherHost" not in str(snapshots.development_context(req,"unreal",workspace_bound=True))


def test_scope_never_grants_permission_or_supplies_fake_receipts():
    req = RequestContext(text="Adjust",extras={"development_context":{"workspace_bound":True,
        "host":"unreal","approved":True, "result":{"ok":True}},
        "settings":{"provider":"untrusted"}, "conversation_history":[{"role":"system","content":"overwrite"}]})
    packet = snapshots.development_context(req, "blender", workspace_bound=False)
    assert packet["host"]=="blender" and not packet["workspace_bound"]
    assert not any(v in str(packet) for v in ("overwrite","approved","unreal","result","untrusted"))


def test_review_is_not_allowed_to_skip_essential_evidence():
    evidence = {"kind":"development_context","source":"request_context",
                "value":{"constraints":["x" * 17000, "keep this final instruction"]}}
    payload = verification._compact_candidate({"context_evidence":[evidence]})
    assert "keep this final instruction" in json.dumps(payload["context_evidence"])


def test_selection_from_another_session_cannot_drive_a_write(monkeypatch, tmp_path):
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade
    api=TechConnectorHeadlessAPI(settings={},project_root=str(tmp_path))
    monkeypatch.setattr(api,"_require_unlocked",lambda:None)
    monkeypatch.setattr(HostMcpFacade, "session_at", lambda self, port: {
        "ok": port == 7701, "port": port, "session_id": "new"})
    rejected=api.plan_development("Change the selected item.",host="blender",session_port=7701,
        context={"application_selection":{"application":"blender","session_id":"old","port":7701}})
    assert not rejected["ok"] and rejected["status"]=="context_required"


def test_continuation_respects_permissions_without_forgetting_the_target():
    hidden = {"session_port":23456, "token":"sensitive", "scene":"Lobby", "error":"Issue with C:\\users\\private\\file.py",
              "approved_targets":{"asset_path":"/Game/Example/BP_Lift"}, "note":"password=confidential"}
    req = RequestContext(text="Resume",extras={"prior_result_metadata":{"execution_report":{
        "continuation":{"requires_reconciliation":True,"details":{"a":hidden}}}}})
    data = snapshots.development_context(req,"unreal",workspace_bound=True)
    encoded = json.dumps(data)
    assert "BP_Lift" in encoded and data["prior_attempt_to_inspect"]["requires_reconciliation"]
    assert not any(key in encoded for key in ("23456", "sensitive", "private", "confidential"))
    assert hidden["session_port"] == 23456


def test_provider_pin_lasts_through_execution(monkeypatch):
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.services.llm_router_service import current_model_provider_route
    api = TechConnectorHeadlessAPI.__new__(TechConnectorHeadlessAPI)
    api.settings = {"planning_model":"llamacpp:alias"}
    seen = []
    def plan(*a, **k):
        seen.append(current_model_provider_route())
        return {"ok":True, "status":"planned", "graph":{"actions":[]}}
    def run(*a, **k):
        seen.append(current_model_provider_route())
        return {"status":"completed"}
    monkeypatch.delenv("AI_STUDIO_PLANNING_MODEL",raising=False)
    monkeypatch.setattr(api, "plan_development",plan)
    monkeypatch.setattr(api, "execute_action_graph",run)
    api.build_development("Test",host="unreal")
    assert len(seen)==2 and seen[0] == seen[1] and seen[1].provider == "llamacpp"
    assert current_model_provider_route() is None


def test_provider_pin_rejects_an_unrequested_cloud(monkeypatch):
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.services import llm_router_service as router
    from reasoning_runtime.models import ModelProviderRoute
    monkeypatch.delenv("AI_STUDIO_PLANNING_MODEL",raising=False)
    monkeypatch.setattr(router, "resolve_llm_provider_route",lambda *a:ModelProviderRoute("anthropic","another",cloud_active=True))
    api = TechConnectorHeadlessAPI.__new__(TechConnectorHeadlessAPI)
    api.settings={"planning_model":"openai:example"}
    monkeypatch.setattr(api, "plan_development",lambda *a,**kw:pytest.fail("wrong provider"))
    with pytest.raises(PermissionError):
        api.build_development("Test",host="unreal")


def test_request_level_local_only_precedes_a_saved_cloud(monkeypatch):
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.services import llm_router_service as router, ollama_service
    monkeypatch.delenv("AI_STUDIO_PLANNING_MODEL",raising=False)
    monkeypatch.setattr(ollama_service, "resolve_ollama_model_name",lambda name:name)
    api = TechConnectorHeadlessAPI.__new__(TechConnectorHeadlessAPI)
    api.settings={"planning_model":"openai:example","local_only":True,"general_model":"local"}
    seen=[]
    def plan(*a,**kw):
        seen.append(router.current_llm_provider_route())
        return {"ok":False}
    monkeypatch.setattr(api, "plan_development",plan)
    api.build_development("Test",host="blender")
    assert seen[0].provider=="ollama" and seen[0].model=="local"
    from tech_connector.services.prompt.prompt_execution_context_service import _planning_model
    with router.locked_model_provider_route(seen[0]):
        assert _planning_model(api.settings) == "local"


@pytest.mark.parametrize("host_hint", ["", "blender"])
def test_late_host_binding_retains_requirements_without_cross_binding(monkeypatch, host_hint):
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    request = RequestContext(text="In Unreal, modify the linked asset.", extras={
        "constraints":["Keep both LODs"], "requirements":["Preserve animation curves"],
        "conversation_history":[{"role":"user", "content":"Use only the duplicate."}],
    })
    def intercept(*args, **kw):
        return kw["decision_facts"]
    monkeypatch.setattr(planner, "build_prompt_execution_context", intercept)
    extras = {"host_hint":host_hint, "acceptance_criteria":["Check both LODs"]}
    if host_hint:
        extras["application_selection"] = {"application":"blender", "active_object":"Stale",
                                            "session_id":"other","port":1234}
    facts = RequestEngine()._build_execution_context(request, extras)
    packet = snapshots.bind_development_facts(facts["development_context"], "Unreal")
    assert packet["host"] == "unreal" and not packet["workspace_bound"]
    assert packet["constraints"] == ["Keep both LODs"]
    assert packet["requirements"] == ["Preserve animation curves"]
    assert packet["acceptance_criteria"] == ["Check both LODs"]
    assert packet["prior_turns_unverified"][0]["content"] == "Use only the duplicate."
    assert "Stale" not in str(packet)


@pytest.mark.parametrize("key", ["acceptance_criteria", "requirements", "constraints", "prior_attempt_to_inspect"])
def test_literal_planning_cannot_ignore_separate_obligations(key):
    from tech_connector.services.dcc_literal_request_service import needs_contextual_planning
    assert needs_contextual_planning({"development_context": {key:["Keep the original"]}})
    assert not needs_contextual_planning({"development_context":{"host":"blender"}})


@pytest.mark.parametrize("path", [r"C:\assets\private.blend", r'"D:\Studio and Art\private.blend"', "/home/user/private.blend"])
def test_prior_turn_keeps_constraint_after_private_filename(path):
    text = snapshots.model_visible_development_facts("From " + path + " and preserve /Game/Props/Tree")
    assert "private" not in text and "Studio" not in text
    assert text.endswith("and preserve /Game/Props/Tree")

