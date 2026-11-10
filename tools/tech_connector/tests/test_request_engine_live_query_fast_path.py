from reasoning_runtime.engine.progress_events import EngineResult

from tech_connector.engine.request_context import RequestContext
from tech_connector.engine.request_engine import RequestEngine


def test_deterministic_live_query_skips_general_runtime_preparation(monkeypatch):
    engine = RequestEngine()

    def fail_prepare(_context):
        raise AssertionError("general runtime preparation must not run for a deterministic live query")

    captured = {}

    def dispatch(route, _context):
        captured.update(route)
        return EngineResult(action="answer", label="test", text="ok", metadata={})

    monkeypatch.setattr(engine.runtime_preparation, "prepare", fail_prepare)
    monkeypatch.setattr(engine, "_dispatch_preclassified", dispatch)

    result = engine.process(
        RequestContext(text="What is selected in Maya?", project_roots=[r"C:\depot\tools"])
    )

    assert result.text == "ok"
    assert captured["route"] == "dcc_query"
    assert captured["target_identifier"] == "scene.ls"
    assert captured["model_tier"] == "none_deterministic"


def test_ordinary_chat_skips_discarded_semantic_preparation(monkeypatch):
    engine = RequestEngine()

    def fail_prepare(_context):
        raise AssertionError("ordinary chat must go directly to the selected model route")

    monkeypatch.setattr(engine.runtime_preparation, "prepare", fail_prepare)

    result = engine.process(
        RequestContext(
            text="Explain what a normal map is in two sentences.",
            project_roots=[r"C:\depot\tools"],
        )
    )

    assert result.action == "passthrough"
    assert result.metadata["route_decision"]["route"] == "chat"
    assert result.metadata["route_decision"]["execution_route"] == "llm.chat"


def test_general_chat_fast_path_does_not_capture_project_context(monkeypatch):
    engine = RequestEngine()
    monkeypatch.setattr(
        engine,
        "_dispatch_preclassified",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("project questions must not use general chat passthrough")
        ),
    )

    result = engine._fast_general_chat_passthrough(
        RequestContext(
            text="Explain how this function works in the current project.",
            project_roots=[r"C:\depot\tools"],
        )
    )

    assert result is None


def test_general_chat_fast_path_rejects_contextual_and_action_prompts():
    engine = RequestEngine()
    prompts = (
        "Summarize the previous answer.",
        "Compare our current implementation with the existing architecture.",
        "Explain how this function works.",
        "How do I create a normal map in Maya?",
        "What is selected in Unreal?",
        "Explain the attached image.",
        "Write a Python function that clamps a value.",
        "Fix parser.py without changing its public API.",
    )

    for prompt in prompts:
        assert engine._fast_general_chat_passthrough(
            RequestContext(text=prompt, project_roots=[r"C:\depot\tools"])
        ) is None, prompt
