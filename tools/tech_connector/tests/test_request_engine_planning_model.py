"""Exercise model selection through the request engine without a live model or editor."""

import pytest

from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine.request_engine import RequestEngine
from tech_connector.services import authenticated_provider_service
from tech_connector.services import llama_cpp_service, llm_router_service, ollama_service, settings_service
from tech_connector.services.prompt import prompt_execution_context_service as planner


@pytest.mark.parametrize("selected, settings, expected", [
    ("llamacpp:chosen", {}, ("llamacpp", "chosen")),
    ("llamacpp:chosen", {"model": "other"}, ("llamacpp", "chosen")),
    ("llamacpp:chosen", {"planning_model": "llamacpp:planner"}, ("llamacpp", "planner")),
    ("llamacpp:chosen", {"planning_model": "other"}, ("ollama", "other")),
    ("ollama:chosen", {"model": "other"}, ("ollama", "other")),
    ("openai:chosen", {"model": "llamacpp:other"}, ("openai", "chosen")),
    ("openai:chosen", {"local_only": True, "model": "other"}, ("ollama", "other")),
])
def test_request_engine_planning_transport(monkeypatch, selected, settings, expected):
    monkeypatch.delenv("AI_STUDIO_PLANNING_MODEL", raising=False)
    monkeypatch.setattr(settings_service, "load_settings", lambda: {})
    monkeypatch.setattr(llama_cpp_service, "_slot_size", lambda _: 8192)
    monkeypatch.setattr(authenticated_provider_service, "account_provider_is_connected", lambda _: True)
    monkeypatch.setattr(ollama_service, "resolve_ollama_model_name", lambda name: name)
    monkeypatch.setattr(ollama_service, "resident_planning_window", lambda model, size, maximum: size)
    from tech_connector.services.prompt.planning_budget import request_proposals
    assert request_proposals() == {}
    received = []

    def intercept(provider, model, *args, **kwargs):
        received.append((provider, model))
        raise RuntimeError("Stopped at the transport boundary")

    monkeypatch.setattr(llama_cpp_service, "complete", lambda *a, **kw: intercept("llamacpp", *a, **kw))
    monkeypatch.setattr(llm_router_service, "_query_ollama", lambda *a, **kw: intercept("ollama", *a, **kw))
    monkeypatch.setattr(authenticated_provider_service, "query_account_provider", intercept)
    request = RequestContext(
        text="In Unreal, create three cubes named One, Two and Three.",
        model=selected,
        extras={"host_hint": "unreal", "settings": settings},
    )
    RequestEngine().process(request)
    assert received == [expected]
