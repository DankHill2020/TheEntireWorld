from __future__ import annotations

import json

from tech_connector.services.llm_router_service import (
    _ollama_watchdog_timeouts,
    _query_ollama,
)


class _StreamResponse:
    def __init__(self):
        self._lines = iter(
            [
                json.dumps(
                    {"message": {"content": "ready"}, "done": False}
                ).encode("utf-8")
                + b"\n",
                json.dumps(
                    {
                        "message": {"content": " now"},
                        "done": True,
                        "prompt_eval_count": 4,
                        "prompt_eval_cached_count": 3,
                        "eval_count": 2,
                    }
                ).encode("utf-8")
                + b"\n",
            ]
        )

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def readline(self):
        return next(self._lines, b"")


class _Opener:
    def __init__(self):
        self.request = None

    def open(self, request, timeout):
        self.request = request
        assert timeout == 20
        return _StreamResponse()


def test_ollama_router_uses_streamed_chat_endpoint(monkeypatch):
    opener = _Opener()
    monkeypatch.setattr(
        "tech_connector.services.ollama_service.ensure_ollama_server",
        lambda: (True, "ready"),
    )
    monkeypatch.setattr(
        "tech_connector.services.ollama_service.resolve_ollama_model_name",
        lambda model: model,
    )
    monkeypatch.setattr(
        "tech_connector.services.llm_router_service.urllib.request.build_opener",
        lambda *_args: opener,
    )

    result = _query_ollama(
        "qwen3.5:4b", "user prompt", system="system prompt", timeout=20
    )

    assert result == "ready now"
    from tech_connector.services.llm_router_service import pop_last_inference_metrics
    metrics = pop_last_inference_metrics()
    assert metrics["processed_prompt_tokens"] == 1 and metrics["cached_prompt_tokens"] == 3
    assert opener.request.full_url.endswith("/api/chat")
    payload = json.loads(opener.request.data.decode("utf-8"))
    assert payload["messages"] == [
        {"role": "system", "content": "system prompt"},
        {"role": "user", "content": "user prompt"},
    ]


def test_ollama_watchdog_is_interactive_by_default_and_honors_override():
    assert _ollama_watchdog_timeouts(300, None) == (20, 120)
    assert _ollama_watchdog_timeouts(300, 45) == (45, 120)
    assert _ollama_watchdog_timeouts(12, None) == (12, 12)
