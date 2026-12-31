import json
from unittest.mock import Mock

import pytest
from tech_connector.services import llama_cpp_service as cpp


def test_no_local_probe_for_other_models(monkeypatch):
    monkeypatch.setattr(cpp, "_slot_size", lambda _: pytest.fail("local probe for cloud or Ollama"))
    for name in ("openai:astra", "some-local-model"):
        assert cpp.planning_context_limit(name, {"ollama_max_num_ctx": 32768}) == 32768


def test_internal_output_estimate_is_not_a_stop_token_limit(monkeypatch):
    def metadata(path, packet=None):
        if path == "/props":
            return {"default_generation_settings": {"n_ctx": 16384}}
        if path == "/apply-template":
            return {"prompt": "original context"}
        return {"tokens": [11] * 2048}
    monkeypatch.setattr(cpp, "_local_metadata", metadata)
    packet = {"messages": [], "max_tokens": 400}
    metrics = cpp._size_planning_reply("test", packet, {"_fit_edit_reply": True})
    assert packet["max_tokens"] == 14336
    assert metrics["estimated_reply_tokens"] == 400
    assert metrics["available_reply_tokens"] == 14336
    packet["max_tokens"] = 400
    cpp._size_planning_reply("test", packet, {"_fit_edit_reply": True, "_configured_context_limit": 4096})
    assert packet["max_tokens"] == 2048
    packet["max_tokens"] = 400
    cpp._size_planning_reply("test", packet, {"_planning_context_limit": 8192, "_reply_ceiling": 1200})
    assert packet["max_tokens"] == 1200
    with pytest.raises(ValueError, match="No request was truncated"):
        cpp._size_planning_reply("test", packet, {"_planning_context_limit": 2048})
    packet["max_tokens"] = 400
    assert cpp._size_planning_reply("test", packet, {"num_predict": 400}) == {}
    assert packet["max_tokens"] == 400


@pytest.mark.parametrize("actual,settings,wanted", [
    (4096, {"ollama_max_num_ctx": 32000}, 4096),
    (16384, {}, 16384),
    (16384, {"llamacpp_max_num_ctx": 8200}, 8200),
    (16384, {"ollama_max_num_ctx": 8192}, 8192),
    (None, {"ollama_max_num_ctx": 8192}, 4096),
    (None, {"llamacpp_max_num_ctx": 2048}, 2048),
])
def test_live_slot_is_hard_ceiling(monkeypatch, actual, settings, wanted):
    monkeypatch.setattr(cpp, "_slot_size", lambda alias: actual if alias == "test" else None)
    assert cpp.planning_context_limit("llamacpp:test", settings) == wanted


def test_mismatched_worker_cannot_supply_context(monkeypatch):
    monkeypatch.setattr(cpp, "_local_metadata", lambda *a: {
        "model_alias": "different", "default_generation_settings": {"n_ctx": 20000}})
    with pytest.raises(RuntimeError, match="alias"):
        cpp.planning_context_limit("llamacpp:test", {})


def test_preflight_exact_chat_template_and_output(monkeypatch):
    events = []
    def metadata(path, packet):
        events.append((path, packet))
        if path == '/apply-template':
            return {"prompt": "user + tools + assistant"}
        return {"tokens": [41] * 4090}
    monkeypatch.setattr(cpp, "_local_metadata", metadata)
    with pytest.raises(ValueError, match="4090.*512.*4096"):
        cpp.check_context_fit({"messages":[{"role":"user","content":"hello"}], "max_tokens":512},4096)
    assert events[1][1]["content"] == "user + tools + assistant"
    assert events[1][1]["parse_special"]


def test_verification_timeout_reserves_input_and_output_and_bounds_wait(monkeypatch):
    monkeypatch.setattr(cpp, "_last_rates", None)
    assert cpp.verification_timeout("test", "", "short", 1) == 45
    # 30 seconds of input and 50 of output, with 20% margin and 10 seconds overhead.
    assert cpp.verification_timeout("test", "s" * 1200, "u" * 2400, 400) == 106
    assert cpp.verification_timeout("test", "s" * 1200, "u" * 2401, 400) == 107
    assert cpp.verification_timeout("test", "", "u" * 40000, 8192) == 300


@pytest.mark.parametrize("prefill, decode, expected", [
    (30, 4.0, 178),
    (30, 0, 106),
    (True, 4.0, 106),
])
def test_only_valid_timings_from_same_model_adjust_verification_timeout(monkeypatch, prefill, decode, expected):
    monkeypatch.setattr(cpp, "_last_rates", None)
    connection = Mock()
    response = connection.return_value.getresponse.return_value
    response.status = 200
    response.read.return_value = json.dumps({
        "model": "test",
        "choices": [{"finish_reason": "stop", "message": {"content": "done"}}],
        "timings": {"prompt_per_second": prefill, "predicted_per_second": decode},
    }).encode()
    monkeypatch.setattr(cpp.http.client, "HTTPConnection", connection)
    text, _ = cpp.complete("test", "prompt", "system", None, {}, 30)
    assert text == "done"
    assert cpp.verification_timeout("test", "s" * 1200, "u" * 2400, 400) == expected
    assert cpp.verification_timeout("other", "s" * 1200, "u" * 2400, 400) == 106


@pytest.mark.parametrize("stage", ["request", "getresponse", "read"])
def test_http_timeout_keeps_budget_and_closes_without_replay(monkeypatch, stage):
    rates = ("test", 30, 4)
    monkeypatch.setattr(cpp, "_last_rates", rates)
    timeout = cpp.verification_timeout("test", "", "u" * 3600, 400)
    connection = Mock()
    client = connection.return_value
    response = client.getresponse.return_value
    response.status = 200
    failure = TimeoutError("socket timed out")
    getattr(response if stage == "read" else client, stage).side_effect = failure
    monkeypatch.setattr(cpp.http.client, "HTTPConnection", connection)

    with pytest.raises(TimeoutError, match="within 178 seconds.*No complete answer") as error:
        cpp.complete("test", "u" * 3600, "", None, {"num_predict": 400}, timeout)

    assert error.value.__cause__ is failure
    connection.assert_called_once_with("127.0.0.1", 8091, timeout=timeout)
    client.request.assert_called_once()
    client.close.assert_called_once()
    assert cpp._last_rates == rates


def _completed_metrics(monkeypatch, timings, **usage):
    connection = Mock()
    response = connection.return_value.getresponse.return_value
    response.status = 200
    response.read.return_value = json.dumps({
        "model": "test", "choices": [{"finish_reason": "stop", "message": {"content": "done"}}],
        "usage": {"prompt_tokens": 2048, "completion_tokens": 80, **usage},
        "timings": timings,
    }).encode()
    monkeypatch.setattr(cpp.http.client, "HTTPConnection", connection)
    answer, metrics = cpp.complete("test", "prompt", "system", None, {}, 30)
    assert answer == "done"
    return metrics


def test_partial_cache_timing_keeps_usage_separate_from_work(monkeypatch):
    monkeypatch.setattr(cpp, "_last_rates", None)
    timings = {"prompt_n": 1024, "cache_n": 1024, "predicted_n": 80,
               "prompt_ms": 16000.0, "predicted_ms": 8000.0,
               "prompt_per_second": 64, "predicted_per_second": 10}
    metrics = _completed_metrics(monkeypatch, timings)
    assert metrics["prompt_eval_count"] == 2048 and metrics["eval_count"] == 80
    assert metrics["processed_prompt_tokens"] == metrics["prompt_n"] == 1024
    assert metrics["cached_prompt_tokens"] == metrics["cache_n"] == 1024
    assert metrics["predicted_n"] == 80
    assert metrics["prompt_ms"] == 16000 and metrics["predicted_ms"] == 8000
    assert cpp._last_rates == ("test", 64, 10)


@pytest.mark.parametrize("counts", [{"prompt_n": 4, "cache_n": 2044}, {}])
def test_cache_hit_cannot_replace_representative_prefill(monkeypatch, counts):
    monkeypatch.setattr(cpp, "_last_rates", ("test", 64, 10))
    before = cpp.verification_timeout("test", "", "x" * 6000, 400)
    metrics = _completed_metrics(monkeypatch, {
        **counts, "prompt_ms": 800, "predicted_ms": 8000,
        "prompt_per_second": 5, "predicted_per_second": 10,
    }, prompt_tokens_details={"cached_tokens": 2044})
    assert cpp.verification_timeout("test", "", "x" * 6000, 400) == before
    assert metrics["prefill_tokens_per_second"] == 5
    assert metrics["processed_prompt_tokens"] == 4 and metrics["cached_prompt_tokens"] == 2044
    assert ("cache_n" in metrics) == bool(counts)


def test_unreported_cache_is_not_mistaken_for_a_cold_prompt(monkeypatch):
    monkeypatch.setattr(cpp, "_last_rates", None)
    metrics = _completed_metrics(monkeypatch, {
        "prompt_n": 4, "prompt_ms": 800, "prompt_per_second": 5, "predicted_per_second": 10,
    })
    assert metrics["processed_prompt_tokens"] == 4 and metrics["cached_prompt_tokens"] == 2044
    assert "cache_n" not in metrics
    assert cpp._last_rates is None


def test_cache_usage_without_timings_keeps_the_last_good_rates(monkeypatch):
    previous = ("test", 50, 9)
    monkeypatch.setattr(cpp, "_last_rates", previous)
    metrics = _completed_metrics(monkeypatch, None, prompt_tokens_details={"cached_tokens": 2048})
    assert metrics["processed_prompt_tokens"] == 0 and metrics["cached_prompt_tokens"] == 2048
    assert "prompt_ms" not in metrics and "cache_n" not in metrics
    assert cpp._last_rates == previous


@pytest.mark.parametrize("bad", [
    {"prompt_n": True}, {"prompt_n": -1}, {"cache_n": 9999}, {"cache_n": 2044}, {"predicted_n": "5"},
    {"prompt_ms": float("nan")}, {"predicted_ms": -9}, {"prompt_ms": 0},
    {"predicted_per_second": float("inf")}, {"prompt_per_second": 1e-300},
    {"prompt_per_second": 5000000}, {"predicted_per_second": 500000},
    {"prompt_ms": 1},  # 2048 tokens in 1 ms is inconsistent with 64 tokens/s.
    {"predicted_n": 0, "predicted_ms": 0},
])
def test_suspect_optional_counters_never_change_budget_or_discard_answer(monkeypatch, bad):
    previous = ("test", 60, 8)
    monkeypatch.setattr(cpp, "_last_rates", previous)
    metrics = _completed_metrics(monkeypatch, {
        "prompt_n": 2048, "cache_n": 0, "predicted_n": 80,
        "prompt_ms": 32000, "predicted_ms": 8000,
        "prompt_per_second": 64, "predicted_per_second": 10, **bad,
    })
    assert cpp._last_rates == previous
    json.dumps(metrics, allow_nan=False)

