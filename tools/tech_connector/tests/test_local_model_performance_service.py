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
