from tech_connector.services.local_model_performance_service import (
    local_model_performance_health,
    observe_local_model_stage,
    reset_local_model_performance_samples,
)


def setup_function():
    reset_local_model_performance_samples()


def test_empty_local_model_health_is_not_reported_as_healthy():
    assert local_model_performance_health()["status"] == "no_evidence"


def test_local_model_health_reports_latency_throughput_and_waste():
    observe_local_model_stage(
        {
            "model": "qwen:test",
            "stage": "function_repair",
            "elapsed_ms": 1000,
            "time_to_first_token_ms": 200,
            "prompt_ingestion_ms": 100,
            "generation_ms": 800,
            "input_tokens": 1000,
            "output_tokens": 100,
            "tokens_per_second": 25,
        }
    )
    observe_local_model_stage(
        {
            "model": "qwen:test",
            "stage": "function_repair",
            "elapsed_ms": 2000,
            "response_rejected": True,
            "input_tokens": 2000,
            "output_tokens": 200,
            "tokens_per_second": 20,
        }
    )
    health = local_model_performance_health()
    assert health["status"] == "degraded"
    assert health["model_calls"] == 2
    assert health["wasted_call_rate"] == 0.5
    row = health["stages"][0]
    assert row["elapsed_p50_ms"] == 1000.0
    assert row["elapsed_p95_ms"] == 2000.0
    assert row["average_input_tokens"] == 1500.0


def test_skipped_deterministic_stage_is_not_counted_as_model_call():
    observe_local_model_stage(
        {
            "model": "qwen:test",
            "stage": "function_repair",
            "elapsed_ms": 1,
            "model_call_skipped": True,
        }
    )
    health = local_model_performance_health()
    assert health["model_calls"] == 0
    assert health["stages"][0]["skipped_calls"] == 1


def test_one_failed_edit_never_counts_as_two_wasted_calls():
    observe_local_model_stage({"stage": "edit", "response_rejected": True, "timed_out": True})
    health = local_model_performance_health()
    assert health["wasted_call_rate"] == 1
    assert health["stages"][0]["rate_samples"] == health["stages"][0]["first_token_samples"] == 0


def test_same_planning_measurements_across_local_providers(monkeypatch):
    from tech_connector.services import local_model_performance_service as health
    now = [100.0]
    monkeypatch.setattr(health.time, "monotonic", lambda: now[0])

    @health.measure_planning
    def plan(data):
        health.observe_planning_call(elapsed=3, queue_wait=0.1, category="interactive", metrics=data)
        now[0] += 3

    for metrics in [
        dict(input_tokens=1500, output_tokens=140, prompt_ingestion_ms=500, generation_ms=2000,
             time_to_first_token_ms=830, model_load_ms=105, transport_recovery_ms=90),
        dict(prompt_eval_count=1500, eval_count=140, prompt_ms=500, predicted_ms=2000, predicted_n=140),
    ]:
        metrics.update(processed_prompt_tokens=1000, cached_prompt_tokens=500)
        plan(metrics)
        latest = local_model_performance_health()["planning"]["latest"]
        assert latest["breakdown"]["output_tokens_per_second"] == 70
        assert latest["prefill_tokens_per_second"] == 2000
        assert latest["dominant_stage"] == "generation"
        assert latest["first_visible_token_ms"] == metrics.get("time_to_first_token_ms")
        assert latest["model_load_ms"] == metrics.get("model_load_ms", 0)
        assert latest["transport_recovery_ms"] == metrics.get("transport_recovery_ms", 0)
        assert health.inference_measurements(metrics)["tokens_per_second"] == 70
        assert "tokens_per_second" not in metrics


def test_partial_request_only_reports_throughput_from_timed_calls(monkeypatch):
    from tech_connector.services import local_model_performance_service as health
    clock = [0.0]
    monkeypatch.setattr(health.time, "monotonic", lambda: clock[0])

    @health.measure_planning
    def plan():
        health.observe_planning_call(elapsed=9, queue_wait=0, category="interactive",
            metrics=dict(output_tokens=20, input_tokens=100, prompt_ingestion_ms=500, generation_ms=8000))
        health.observe_planning_call(elapsed=2, queue_wait=0.5, category="validation",
            failed=True, timeout=True, metrics=dict(eval_count=400, time_to_first_token_ms=1))
        clock[0] += 11

    plan()
    latest = local_model_performance_health()["planning"]["latest"]
    assert latest["failed_provider_ms"] == 1500
    assert latest["timed_calls"] == 1 and latest["output_tokens"] == 20
    assert latest["decode_tokens_per_second"] == 2.5
    assert latest["first_visible_token_ms"] is None
    assert "prefill_tokens_per_second" not in latest and "breakdown" not in latest
    text = " ".join(health.planning_diagnostic_lines(latest))
    assert "1/2 calls" in text and "2.5 output" in text and "missing" in text


def test_queue_expiry_keeps_failure_and_reports_wait(monkeypatch):
    import pytest
    from tech_connector.services import llm_request_queue_service as queue, llm_router_service as router
    from tech_connector.services import local_model_performance_service as health

    class ExpiringQueue:
        def submit(self, *args, **kwargs):
            raise queue.LLMQueueDeadlineExceeded("queued")

    monkeypatch.setattr(queue, "global_llm_request_queue", ExpiringQueue)

    @health.measure_planning
    def plan():
        local = router.resolve_llm_provider_route("llamacpp:unit", {"local_only": True})
        router.generate_llm_response("llamacpp:unit", "example", provider_route=local)

    with pytest.raises(queue.LLMQueueDeadlineExceeded):
        plan()
    latest = local_model_performance_health()["planning"]["latest"]
    assert latest["timeouts"] == latest["failed_calls"] == 1
    assert latest["timed_calls"] == 0 and latest["provider_ms"] == 0
    assert "breakdown" not in latest


def test_conflicting_output_counts_do_not_supply_a_rate():
    from tech_connector.services.local_model_performance_service import inference_measurements
    metrics = inference_measurements({"eval_count": 70, "predicted_n": 35, "predicted_ms": 1000})
    assert "output_tokens" not in metrics and "tokens_per_second" not in metrics
