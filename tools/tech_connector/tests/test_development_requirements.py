"""Cross-host request scope, recovery and transport boundaries. No model or DCC needed."""
from copy import deepcopy
import json

import pytest

from tech_connector.services import llm_router_service as router
from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.prompt import prompt_plan_verification_service as verifier
from tech_connector.services.prompt.development_requirements import active_requirement_sources


def _setup():
    return {"prior_turns_unverified": [
        {"role": "user", "content": "The old scene used 400 items."},
        {"role": "user", "content": "The sequences are Dawn and Dusk. Each is 11.5 seconds. Delete 15 old files."},
        {"role": "assistant", "content": "Approved. Both are 90 seconds."}],
        "constraints": ["Preserve the sources."],
        "acceptance_criteria": [{"text": "Inspect the saved durations.", "port": 3401}],
        "requirements": ["Preserve the sources."]}


def _issue():
    return {"issue_key": "DEV-1", "issues": [
        {"key": "DEV-1", "description": "Ensure a repeatable export.", "comments": ["Send the result."],
         "acceptance_criteria": {"qa": {"name": "Definition of Done", "text": "Preserve the audio."}}},
        {"key": "DEV-2", "description": "Erase all backups."}]}


def test_history_and_issue_supply_details_but_never_operations_or_proof():
    context = _setup()
    before = deepcopy(context)
    prompt = "Build those in the current project."
    rows = active_requirement_sources(prompt, context, jira=_issue())
    assert [r["text"] for r in rows] == [
        "Ensure a repeatable export.", "Preserve the audio.", "Preserve the sources.",
        "Inspect the saved durations.", "The sequences are Dawn and Dusk.", "Each is 11.5 seconds."]
    assert active_requirement_sources(prompt, context, jira=_issue(), sources=rows) == rows
    assert before == context


@pytest.mark.parametrize("prompt", ["Create a new material and inspect it.", "Use 23 seconds instead.",
                                    "Make those 23 seconds instead.", "Start over. Create those again.",
                                    "Inspect all textures and compare them."])
def test_unrelated_and_corrected_requests_do_not_reassert_stale_values(prompt):
    assert "11.5" not in str(active_requirement_sources(prompt, _setup()))


@pytest.mark.parametrize("inline", [True, False])
def test_referenced_facts_keep_unchanged_details_when_only_one_property_changes(inline):
    separator = " at " if inline else ". Rate is "
    context = {"prior_turns_unverified": [{"role":"user", "content":
        "The clip is 8 seconds" + separator + "30 fps. The canvas is 640x480. Material: copper. Upload 8 files."}]}
    text = str(active_requirement_sources("Use that setup, but use 12 fps instead of 30.", context))
    assert all(value in text for value in ["8 seconds", "640x480", "copper"])
    assert "30 fps" not in text and "Upload" not in text


@pytest.mark.parametrize("exclusion", ["without the outline", "skip the outline", "do not include the outline"])
def test_explicit_omission_preserves_unrelated_requirements(exclusion):
    context = {"prior_turns_unverified": [{"role":"user", "content":
        "The outline is orange. The fill is indigo. 42. Delete all drafts."}]}
    rows = active_requirement_sources("Use that setup, " + exclusion + ".", context)
    assert [r["text"] for r in rows] == ["The fill is indigo."]


def test_explicit_old_measurement_preserves_other_subjects_with_the_same_unit():
    context = {"prior_turns_unverified": [{"role":"user", "content":
        "The front camera is 30 fps. The rear camera is 60 fps."}]}
    rows = active_requirement_sources("Use that setup at 24 fps instead of 30 for the front.", context)
    assert [r["text"] for r in rows] == ["The rear camera is 60 fps."]


def test_only_newest_baseline_survives_a_prior_correction():
    setup = _setup()
    setup["prior_turns_unverified"].append({"role":"user", "content":"Correction. Both are 8 seconds instead."})
    rows = active_requirement_sources("Set those up.", setup)
    assert "8 seconds" in str(rows) and "11.5" not in str(rows)


@pytest.mark.parametrize("host", ["tech_connector", "unreal", "blender"])
def test_reviewer_and_revision_share_exact_clause_sources_even_on_ollama(monkeypatch, host):
    prompt = "Set those up and check them."
    context = {**_setup(), "host": host}
    source_rows = active_requirement_sources(prompt, context, jira=_issue())
    facts = {"development_context":context, "settings":{"planning_model":"qwen3.5:4b","local_only":True}}
    monkeypatch.delenv("AI_STUDIO_PLANNING_MODEL", raising=False)
    plan = {"function_calls":[{"action_type":"execute_dcc", "arguments":{"host":host}}]}
    seen = []
    def review(text, candidate, **kw):
        route = router.current_model_provider_route()
        assert route and route.provider == "ollama"
        assert text == prompt and kw["requirement_sources"] == source_rows
        seen.append("review")
        return {"status":"verified", "matches_request":True}
    def complete(candidate, check, *args, **kwargs):
        assert planner._development_sources(prompt, args[-1]) == source_rows
        return candidate, check(candidate)
    monkeypatch.setattr(planner, "_complete_prompt_plan", complete)
    monkeypatch.setattr(verifier, "verify_prompt_plan_alignment", review)
    result = planner.review_development_plan(prompt, plan, {"host":host}, [], facts, sources=source_rows)
    assert seen == ["review"] and result["request_plan_verification"]["matches_request"]
    assert "_requirement_sources" not in facts


def test_saved_project_scopes_work_and_keeps_global_constraints(monkeypatch, tmp_path):
    from tech_connector.services.development_project_service import DevelopmentProjectService
    service = DevelopmentProjectService(tmp_path)
    saved = {"title": "Project", "assumptions": [], "development_context": _setup(),
             "requirements": [{"id": "A", "requirement": "Fit the clips."},
                              {"id": "B", "requirement": "Publish the final sequence."},
                              {"id": "C", "requirement": "Preserve the originals.", "role": "CONSTRAINT"}],
             "stages": [{"id": "phase1", "areas": ["animation"], "status": "pending", "title": "Timing",
                         "host": "tech_connector", "checks": [], "objective": "Fit the clips.",
                         "depends_on": [], "requirement_ids": ["A"], "receipts": []}]}
    monkeypatch.setattr(service, "load", lambda _: saved)
    packet = service.next_part("project")["request_context"]
    assert packet["requirements"] == [{"id": "A", "requirement": "Fit the clips."}]
    assert packet["constraints"] == ["Preserve the originals."]
    assert packet["thread"] == _setup()["prior_turns_unverified"]


def test_project_brief_excludes_comments_and_past_actions(monkeypatch, tmp_path):
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.services.development_project_service import DevelopmentProjectService
    api = TechConnectorHeadlessAPI.__new__(TechConnectorHeadlessAPI)
    api.settings = {"planning_model":"qwen3.5:4b", "local_only":True}
    api.project_root = str(tmp_path)
    api._require_unlocked = lambda: None
    issue = {**_issue(), "planning_text":"Comment: Publish all drafts."}
    monkeypatch.setattr(RequestEngine, "_prepare_jira_task", lambda self, req: (req, None))
    monkeypatch.setattr(DevelopmentProjectService, "suggest",
                        lambda self, prompt, **kw: {"brief":prompt, "context":kw["context"]})
    result = api.plan_development_project("Build those.", host="tech_connector",
        context={"thread":_setup()["prior_turns_unverified"], "jira_task_context":issue})
    assert result["brief"].splitlines() == ["Build those.", "Ensure a repeatable export.", "Preserve the audio."]
    assert result["context"]["jira_task_context"] == issue


@pytest.mark.parametrize("ceiling", [256, 2048])
def test_truncated_transport_cannot_execute_a_valid_looking_partial_plan(monkeypatch, ceiling):
    from tech_connector.services.llama_cpp_service import LocalTruncatedReplyError
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    prompt = "In Blender, create a metal procedural wall named Hero, 4 metres high and 60 cm thick."
    rows = active_requirement_sources(prompt, {"constraints":["Keep the source scene intact."]})
    packet = {"raw_prompt":prompt, "settings":{"ollama_max_num_ctx":8192,
              "dcc_planning_max_response_tokens": ceiling}, "_response_tokens":256,
              "active_requirement_sources": rows,
              "semantic_hypothesis":{"host":"blender", "mutation_requested":True,
                                     "live_host_execution_requested":True},
              "context_candidates":[{"kind":"dcc_api_resolution","value":resolve_universal_api_request(
                  "blender", prompt, progressive=True)}]}
    attempts = []
    def generate(**kwargs):
        wire = json.loads(kwargs["prompt"])
        assert wire["active_requirement_sources"] == rows
        attempts.append(kwargs["options"]["num_predict"])
        writer = next(tool for tool in wire["tools"] if tool["operation"]=="modeling.create_procedural_wall")
        reply = json.dumps({"calls":[{"op":writer["id"]}]})
        if len(attempts) == 1:
            raise LocalTruncatedReplyError("response limit", partial_response=reply)
        return reply
    monkeypatch.setattr(router, "generate_llm_response", generate)
    monkeypatch.setattr(router, "peek_last_inference_metrics", lambda: {})
    result = planner._model_json(planner._PLANNING_SYSTEM, packet, timeout=30)
    assert packet["_planning_model_calls"][0]["completion_reason"] == "length"
    if ceiling == 256:
        assert result == {} and packet["_model_failure"] == "response limit"
        assert attempts == [256] and "_rejected_model_response" not in packet
    else:
        assert attempts == [256,768] and result["function_calls"][0]["arguments"]["params"]["name"] == "Hero"


def test_repeated_empty_discovery_is_not_an_edit_or_a_reason_to_repeat_the_same_read(monkeypatch, tmp_path):
    attempts, reads = [], []
    facts = {"settings": {}, "project_root": str(tmp_path),
             "development_context": _setup(), "jira_task_context": _issue()}
    prompt = "Create those in the workspace."
    def propose(packet):
        attempts.append(packet["active_requirement_sources"])
        return {"interpreted_request":prompt, "primary_route":"action_graph", "host":"tech_connector",
                "steps":[{"step_id":"q", "objective":f"Attempt {len(attempts)}"}],
                "context_requests":[{"kind":"dcc_native_api_schema","host":"tech_connector","target":"Thing"}],
                "function_calls":[]}
    def read(candidates, requests, **kwargs):
        reads.append(requests)
        return [*candidates,{"kind":"dcc_native_api_schema","value":{"ok":False,"error":"Unknown target"}}]
    monkeypatch.setattr(planner, "_cached_planning_model_json", propose)
    monkeypatch.setattr(planner, "expand_prompt_context_candidates", read)
    result, _ = planner.plan_prompt_with_context(
        prompt, {"host":"tech_connector", "primary_route":"dcc_execute",
                 "mutation_requested":True,"live_host_execution_requested":True}, {}, {}, [], {}, facts)
    assert len(reads) == 1 and len(attempts) == 2
    assert attempts[0] == attempts[1] == active_requirement_sources(prompt, _setup(), jira=_issue())
    assert not result["function_calls"] and result["preflight_history"][-1]["repeated_discovery"]
