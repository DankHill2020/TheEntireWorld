"""Isolated worker for one Tech Connector code-agent attempt."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import time
import traceback
from typing import Any


def _benchmark_resource_overrides(environment: dict[str, str]) -> dict[str, int]:
    """Read explicit process-only resource experiments without saving UI settings."""
    value=environment.get('TECH_CONNECTOR_BENCH_OLLAMA_NUM_GPU','').strip()
    if not value:return {}
    layers=int(value)
    if not 0<=layers<=999:raise ValueError('Benchmark GPU layer override must be between 0 and 999.')
    return {'ollama_num_gpu':layers}


def _safe_change_path(workspace: Path, raw_path: str) -> Path:
    """Resolve a generated change path without permitting workspace escape.

    :param workspace: Isolated benchmark workspace.
    :param raw_path: Generated absolute or relative path.
    :return: Resolved path below the workspace.
    """

    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = workspace / candidate
    resolved = candidate.resolve()
    resolved.relative_to(workspace)
    return resolved


def _sum_inference_metrics(value: Any) -> dict[str, int]:
    """Recursively sum token telemetry embedded in workflow timings.

    :param value: Arbitrarily nested workflow result data.
    :return: Summed input and output token counts.
    """

    totals = {"input_tokens": 0, "output_tokens": 0}
    seen: set[int] = set()

    def visit(item: Any) -> None:
        if isinstance(item, (dict, list, tuple)):
            identity = id(item)
            if identity in seen:
                return
            seen.add(identity)
        if isinstance(item, dict):
            inference = item.get("inference")
            if isinstance(inference, dict):
                totals["input_tokens"] += int(inference.get("input_tokens") or 0)
                totals["output_tokens"] += int(inference.get("output_tokens") or 0)
            for child in item.values():
                visit(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                visit(child)

    visit(value)
    return totals


_CLOUD_MODEL_PREFIXES = (
    "anthropic:",
    "claude:",
    "openai:",
    "google:",
    "gemini:",
    "x:",
    "grok:",
)


def _is_explicit_cloud_model(model: str) -> bool:
    """Return whether a benchmark model explicitly requests cloud transport."""

    return str(model or "").strip().casefold().startswith(_CLOUD_MODEL_PREFIXES)


def run_worker(request_path: Path, result_path: Path) -> int:
    """Run Tech Connector and write a machine-readable attempt result.

    :param request_path: JSON request containing workspace, prompt, and model.
    :param result_path: Destination JSON result path.
    :return: Process exit code.
    """

    request = json.loads(request_path.read_text(encoding="utf-8"))
    workspace = Path(request["workspace"]).resolve()
    prompt = str(request["prompt"])
    model = str(request["model"])
    timeout = int(request.get("llm_timeout") or 300)
    max_attempts = int(request.get("max_attempts") or 5)
    raw_reasoning = bool(request.get("raw_reasoning", False))
    proof_model = str(request.get("proof_model") or "").strip()
    os.chdir(workspace)

    from tech_connector.services.project_edit_workflow_service import (
        run_multi_file_project_edit_workflow,
    )
    from tech_connector.services.llm_router_service import (
        locked_model_provider_route,
        resolve_llm_provider_route,
    )
    from tech_connector.services.settings_service import load_settings

    if os.environ.get("TECH_CONNECTOR_BENCH_TRACE_STAGES") == "1":
        from tech_connector.benchmarks.code_agent.stage_trace import enable_stage_trace
        enable_stage_trace(result_path.parent / "model_stages.jsonl")

    settings = dict(load_settings())
    settings["project_edit_first_pass"] = raw_reasoning
    resource_overrides = _benchmark_resource_overrides(dict(os.environ))
    settings.update(resource_overrides)
    # Benchmarks must not inherit an unrelated saved UI manager selection.
    settings.pop("project_edit_manager_model", None)
    manager_model = str(request.get("manager_model") or "").strip()
    if manager_model:
        settings["project_edit_manager_model"] = manager_model
    explicit_cloud = _is_explicit_cloud_model(model)
    if model == "ollama:auto-local":
        from tech_connector.services.ollama_service import hardware_aware_local_models

        settings["model_source_mode"] = "local_only"
        settings["local_model_policy"] = "hardware_aware"
        selected_model = hardware_aware_local_models(settings).get("code") or "qwen3.5:4b"
    elif model.startswith("ollama:"):
        settings["model_source_mode"] = "local_only"
        # A named benchmark model is pinned. Do not let the product's automatic
        # hardware-aware quality lane silently change the measured model.
        settings["local_model_policy"] = "manual"
        selected_model = model.removeprefix("ollama:")
    else:
        # An explicit benchmark selection takes precedence over the saved UI
        # preference. Otherwise a cloud-labelled run can silently measure local
        # Ollama inference.
        if explicit_cloud:
            settings["model_source_mode"] = "auto_with_local_fallback"
            # A named benchmark model stays pinned while varying depth. The UI
            # may auto-select models; silently doing that here invalidates timing comparisons.
            settings["auto_select_openai_model_by_depth"] = False
        selected_model = model
    settings["model"] = selected_model
    settings["cloud_provider_model"] = selected_model
    settings["openai_store_responses"] = False
    benchmark_depth = os.environ.get("TECH_CONNECTOR_BENCH_CODE_DEPTH", "").strip().lower()
    if resource_overrides or (explicit_cloud and selected_model.startswith("openai:") and benchmark_depth in {
        "fast", "balanced", "deep", "maximum",
    }):
        # Benchmark-only process override: exercise the same visible profile
        # mapping without changing the signed-in user's saved preferences.
        from tech_connector.services import settings_service

        original_load_settings = settings_service.load_settings

        def load_benchmark_settings(*, credential_store=None) -> dict:
            loaded = dict(original_load_settings(credential_store=credential_store))
            if benchmark_depth:
                loaded["code_prompt_depth"] = benchmark_depth
            loaded.update(resource_overrides)
            return loaded

        settings_service.load_settings = load_benchmark_settings
        settings["code_prompt_depth"] = benchmark_depth
    report_model = "auto-local" if model == "ollama:auto-local" else selected_model

    if proof_model:
        if not proof_model.startswith("ollama:") or settings.get("model_source_mode") != "local_only":
            result_path.write_text(json.dumps({
                "status": "invalid_model_configuration",
                "ok": False,
                "model": report_model,
                "error": "--tech-proof-model requires an ollama: model on a local-only benchmark route.",
            }, indent=2), encoding="utf-8")
            return 3
        settings["local_behavior_harness_model"] = proof_model.removeprefix("ollama:")

    if os.environ.get("TECH_CONNECTOR_BENCH_LOCAL_SOURCE_REASONING") == "1":
        # Disposable worker experiment: retain ordinary production route defaults.
        from tech_connector.services.project_edit.workflow import model_requests as query_module
        original_generate = query_module.generate_llm_response

        def generate_with_source_reasoning(**kwargs: Any) -> str:
            if str(kwargs.get("model", "")).removeprefix("ollama:") == "qwen3.5:4b" and not kwargs.get("response_format"):
                options = dict(kwargs.get("options") or {})
                options.update(think=True, num_predict=max(4096, int(options.get("num_predict") or 0)))
                kwargs["options"] = options
            return original_generate(**kwargs)

        query_module.generate_llm_response = generate_with_source_reasoning
        resource_overrides["local_source_reasoning_probe"] = 1

    compiler_probe_names = []
    if os.environ.get('TECH_CONNECTOR_BENCH_DISABLE_SOLUTION_COMPILERS') == '1':
        import atexit
        from tech_connector.benchmarks.code_agent.compiler_ablation import disabled_solution_compilers
        compiler_probe_guard=disabled_solution_compilers()
        compiler_probe_names=compiler_probe_guard.__enter__()
        atexit.register(compiler_probe_guard.__exit__,None,None,None)

    started = time.perf_counter()
    workflows = []

    resolved_route = resolve_llm_provider_route(selected_model, settings)
    if explicit_cloud and not resolved_route.cloud_active:
        payload = {
            "status": "provider_unavailable",
            "ok": False,
            "model": report_model,
            "wall_seconds": round(time.perf_counter() - started, 6),
            "error": (
                f"The requested cloud benchmark route {selected_model!r} is not "
                "authenticated; refusing to substitute a local model."
            ),
            "provider_route": {
                "provider": resolved_route.provider,
                "model": resolved_route.model,
                "cloud_active": resolved_route.cloud_active,
                "transport": resolved_route.transport,
            },
        }
        result_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return 3

    def report_status(message: str) -> None:
        """Stream one user-visible workflow status into the attempt log.

        :param message: workflow progress message
        :return: None
        """

        print(f"Workflow status: {message}", flush=True)

    try:
        # Freeze one provider route across planning, generation, review, and
        # repair. A cloud attempt may not drift to a local stage mid-run.
        with locked_model_provider_route(resolved_route):
            workflow = run_multi_file_project_edit_workflow(
                prompt,
                project_root=str(workspace),
                selected_model=selected_model,
                settings=settings,
                timeout=timeout,
                dry_run=True,
                max_attempts=max_attempts,
                original_prompt=prompt,
                status_callback=report_status,
            )
            workflows.append(workflow)
            if workflow.status == "plan_approval_required" and workflow.approval_id:
                workflow = run_multi_file_project_edit_workflow(
                    prompt,
                    project_root=str(workspace),
                    selected_model=selected_model,
                    settings=settings,
                    timeout=timeout,
                    dry_run=True,
                    max_attempts=max_attempts,
                    approved_plan_id=workflow.approval_id,
                    original_prompt=prompt,
                    status_callback=report_status,
                )
                workflows.append(workflow)

        applied_paths: list[str] = []
        rejected_paths: list[str] = []
        changes = list(workflow.preview.changes if workflow.preview else [])
        for change in changes:
            raw_path = str(change.get("path") or "")
            new_content = change.get("new_content")
            try:
                target = _safe_change_path(workspace, raw_path)
            except (OSError, ValueError):
                rejected_paths.append(raw_path)
                continue
            if not isinstance(new_content, str):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(new_content, encoding="utf-8")
            applied_paths.append(target.relative_to(workspace).as_posix())

        all_timings = [timing for item in workflows for timing in item.timings]
        tokens = _sum_inference_metrics(all_timings)
        payload = {
            "status": workflow.status,
            "ok": bool(workflow.ok),
            "model": report_model,
            "selected_initial_model": selected_model,
            "benchmark_resource_overrides": resource_overrides,
            "benchmark_solution_compilers_disabled": compiler_probe_names,
            "selected_proof_model": settings.get("local_behavior_harness_model") or selected_model,
            "wall_seconds": round(time.perf_counter() - started, 6),
            "input_tokens": tokens["input_tokens"],
            "output_tokens": tokens["output_tokens"],
            "applied_paths": applied_paths,
            "rejected_paths": rejected_paths,
            "errors": list(workflow.errors),
            "approval_round_trips": max(0, len(workflows) - 1),
            "workflow_statuses": [item.status for item in workflows],
            "timings": all_timings,
            "implementation_plan": next((item.implementation_plan for item in reversed(workflows) if item.implementation_plan), None),
            "provider_route": {
                "provider": resolved_route.provider,
                "model": resolved_route.model,
                "cloud_active": resolved_route.cloud_active,
                "transport": resolved_route.transport,
            },
        }
        result_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        return 0 if applied_paths else 2
    except Exception as exc:
        payload = {
            "status": "worker_error",
            "ok": False,
            "model": report_model,
            "wall_seconds": round(time.perf_counter() - started, 6),
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
        }
        result_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return 1


def main() -> int:
    """Parse worker arguments and execute one attempt.

    :return: Process exit code.
    """

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    args = parser.parse_args()
    return run_worker(args.request.resolve(), args.result.resolve())


if __name__ == "__main__":
    raise SystemExit(main())
