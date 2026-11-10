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
