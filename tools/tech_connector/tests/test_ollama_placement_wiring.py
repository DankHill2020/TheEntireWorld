"""Check placement at the local transport boundary without starting a worker."""
import io
import json
from types import SimpleNamespace

import pytest

from tech_connector.services import (
    llama_cpp_service, llm_request_queue_service as queue, llm_router_service as router,
    ollama_resource_service as resources, ollama_service as ollama,
    project_edit_tool_loop_service as edits, settings_service,
)


@pytest.fixture
def transport(monkeypatch):
    state = SimpleNamespace(settings={"ollama_max_num_ctx": 16384, "ollama_num_thread": 5, "ollama_num_gpu": 12},
                            calls=[], sent=[], reset=False)
    apply = resources.apply_runtime_placement

    def placement(model, options, settings=None):
        state.calls.append((model, dict(options), settings))
        return apply(model, options, settings=settings)

    def send(request, timeout):
        state.sent.append(json.loads(request.data))
        if state.reset:
            state.reset = False
            raise ConnectionResetError("test reset")
        return io.BytesIO(b'{"message":{"content":"ready"},"done":true}\n')

    monkeypatch.setattr(settings_service, "load_settings", lambda: state.settings)
    monkeypatch.setattr(queue, "global_llm_request_queue",
                        lambda: SimpleNamespace(submit=lambda task, **kw: task()))
    monkeypatch.setattr(ollama, "ensure_ollama_server", lambda: (True, "ready"))
    monkeypatch.setattr(ollama, "track_desktop_model", lambda name: None)
    monkeypatch.setattr(resources, "apply_runtime_placement", placement)
    monkeypatch.setattr(ollama.urllib.request, "build_opener", lambda *a: SimpleNamespace(open=send))
    yield state
    router.pop_last_inference_metrics()


def test_focused_edit_and_transport_retry_keep_one_placement(transport):
    route = router.LLMProviderRoute("ollama", "example:7b")
    options = edits._edit_options(transport, 640, route)
    transport.reset = True
    assert edits._edit_response(route.model, "edit", system="system", response_format=None,
                                provider_route=route, options=options, timeout=15) == "ready"
    assert options == {"temperature": 0.0, "num_ctx": 16384, "num_predict": 640}
    assert transport.calls == [(route.model, options, transport.settings)]
    assert len(transport.sent) == 2
    for payload in transport.sent:
        assert payload["options"] == {**options, "num_gpu": 12, "num_thread": 5}
    assert router.peek_last_inference_metrics()["requested_gpu_layers"] == 12


def test_explicit_placement_preserved_for_shared_inference_and_warmup(transport):
    options = {"num_gpu": 0, "num_ctx": 8192, "num_thread": 3}
    route = router.LLMProviderRoute("ollama", "ollama:example:7b")
    assert ollama.warm_ollama_model(route.model, options=options)
    assert router.generate_llm_response(route.model, "hello", provider_route=route,
                                        options=options) == "ready"
    assert transport.calls == [
        ("example:7b", {**options, "num_predict": 1}, transport.settings),
        ("example:7b", options, transport.settings),
    ]
    assert transport.sent[0]["options"] == {**options, "num_predict": 1}
    assert transport.sent[1]["options"] == options


def test_warmup_uses_placement_but_unload_does_not(transport):
    assert ollama.warm_ollama_model("example:7b")
    assert ollama.warm_ollama_model("example:7b", keep_alive=0)
    assert transport.calls == [("example:7b", {"num_predict": 1}, transport.settings)]
    assert transport.sent[0]["options"] == {"num_predict": 1, "num_gpu": 12, "num_thread": 5}
    assert transport.sent[1]["options"] == {"num_predict": 1}


def test_other_local_provider_keeps_its_options(monkeypatch, transport):
    route = router.LLMProviderRoute("llamacpp", "example")
    recorded = []
    monkeypatch.setattr(llama_cpp_service, "complete",
                        lambda *args: (recorded.append(args[4]) or "ok", {}))
    options = {"temperature": 0.0, "_planning_context_limit": 16384}
    assert router.generate_llm_response(route.model, "edit", options=options, provider_route=route) == "ok"
    assert recorded == [options] and not transport.calls and not transport.sent


def test_inventory_probed_after_cold_start_once_per_request(monkeypatch, transport):
    from tech_connector.services import ollama_placement

    transport.settings.pop("ollama_num_gpu")
    transport.reset = True
    operations = []

    def ensure():
        operations.append("server")
        return True, "ready"

    def automatic(model, options):
        assert options["num_ctx"] == 4096
        operations.append("placement")
        return 29

    monkeypatch.setattr(ollama, "ensure_ollama_server", ensure)
    monkeypatch.setattr(ollama_placement, "automatic_layers", automatic)
    route = router.LLMProviderRoute("ollama", "example:7b")
    assert router.generate_llm_response(route.model, "hello", provider_route=route) == "ready"
    assert operations == ["server", "placement", "server"]
    assert [item["options"]["num_gpu"] for item in transport.sent] == [29, 29]
