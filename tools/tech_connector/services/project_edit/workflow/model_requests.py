"""Choose models, issue stage requests, and handle timeouts and fallback."""
from __future__ import annotations

import os
import re
import socket
import time
from dataclasses import replace
from typing import Any

from tech_connector.services.llm_router_service import (
    LLMProviderRoute,
    generate_llm_response,
    resolve_llm_provider_route,
)
from tech_connector.services.project_edit.models import ProjectEditPromptStage
from tech_connector.services.project_edit.planning.stages import model_for_project_edit_stage
from tech_connector.services.project_edit.workflow.checkpoints import _checkpoint_hash

_REPAIR_FAILURE_HISTORY: dict[str, dict[str, Any]] = {}


def _disable_local_thinking_for_code_repair(
    model: str, stage_key: str
) -> bool:
    """Reserve bounded local output tokens for code or structured repair artifacts."""

    return (
        str(model).startswith(("qwen3.5:", "qwen3:4b"))
        and stage_key in {
            "function_repair",
            "class_repair",
            "class_set_repair",
            "missing_symbol",
            "artifact_missing_symbol",
            "runtime_snapshot_repair_analysis",
            "ephemeral_behavior_harness",
            "ephemeral_behavior_harness_audit",
            "independent_executable_reference",
        }
    )


def _resident_local_context(
    model: str,
    requested: int,
    system_prompt: str,
    user_prompt: str,
    output_budget: int,
) -> int:
    """Keep short 7B edit stages on one GPU-resident Ollama context size."""

    normalized_model = model.removeprefix("ollama:").casefold()
    experimental_resident = os.environ.get('TECH_CONNECTOR_RESIDENT_LOCAL_CONTEXT') == '1'
    if normalized_model != "qwen2.5-coder:7b" and not experimental_resident:
        return requested
    # The 8K runner fits the current 8 GB GPU. A larger capsule still keeps
    # its requested size; the rough character bound errs toward extra context.
    divisor = 2 if experimental_resident else 3
    needed = (len(system_prompt) + len(user_prompt) + divisor - 1) // divisor
    needed += max(0, output_budget) + 384
    if needed > 8192:
        return requested
    return 8192


def _manager_local_fallback_model(
    selected_model: str, settings: dict[str, Any],
) -> str:
    """Use the selected local worker, or the configured local planner."""

    local_model = str(selected_model or "").removeprefix("ollama:").strip()
    if not local_model or local_model.lower().startswith(
        ("anthropic:", "claude:", "openai:", "google:", "gemini:", "x:", "grok:")
    ):
        local_model = str(
            settings.get("router_local_plan")
            or settings.get("fallback_general_model")
            or "qwen3.5:4b"
        ).removeprefix("ollama:").strip()
    return local_model


def _query_stage(
    stage: ProjectEditPromptStage,
    *,
    selected_model: str,
    settings: dict[str, Any],
    timeout: int,
    suffix: str = "",
) -> tuple[str, dict[str, Any]]:
    model = model_for_project_edit_stage(
        stage,
        settings,
        selected_model=selected_model,
    )
    model, deep_local_route = _complex_local_repair_model(
        stage, model, settings
    )
    if deep_local_route:
        stage = replace(
            stage,
            metadata={
                **dict(stage.metadata or {}),
                "deep_local_route": deep_local_route,
            },
        )
    if stage.key in {
        "class_repair", "class_set_repair", "function_repair",
        "final_requirement_review",
    }:
        from tech_connector.services.ollama_service import installed_local_quality_model

        model = installed_local_quality_model(model, settings)
    explicit_cloud = str(model or "").lower().startswith(
        ("anthropic:", "claude:", "openai:", "google:", "gemini:", "x:", "grok:")
    )
    manager_route_active = bool(settings.get("project_edit_manager_model")) and (
        stage.model_tier in {"local_plan", "local_reasoning", "local_semantic_verify"}
    )
    provider_route = (
        LLMProviderRoute(
            provider="ollama",
            model=model,
            cloud_active=False,
            transport="local",
        )
        if (selected_model or manager_route_active) and not explicit_cloud
        else None
    )
    output_budget = stage.num_predict
    if stage.key == "ephemeral_behavior_harness" and provider_route is not None:
        # Unbounded local proof output can exhaust the call's wall limit and
        # discard every generated test before the parser can salvage a batch.
        output_budget = 2400 if output_budget < 0 else min(output_budget, 2400)
    # An account-backed provider launches an official CLI for each stage. Its
    # startup/auth/session overhead can exceed a local model stage's 45-second
    # ceiling even while the request is making progress. Keep the caller's
    # explicit budget authoritative, but give this transport enough time to
    # finish one bounded call. API-key and local routes keep their stage caps.
    cloud_route_settings = settings
    if manager_route_active and explicit_cloud:
        # The worker may be pinned local_only. Resolve an explicitly selected
        # cloud manager independently without changing the worker's settings.
        cloud_route_settings = dict(settings)
        cloud_route_settings["model_source_mode"] = "cloud_locked"
        cloud_route_settings["local_only"] = False
    account_cli_route = (
        resolve_llm_provider_route(model, cloud_route_settings)
        if explicit_cloud else None
    )
    manager_fallback_reason = ""
    if (
        manager_route_active and explicit_cloud
        and account_cli_route is not None
        and not account_cli_route.cloud_active
    ):
        # A cloud manager is optional. When its account/key is unavailable,
        # keep the project's selected local worker for this stage as well.
        local_model = _manager_local_fallback_model(selected_model, settings)
        model = local_model
        explicit_cloud = False
        provider_route = LLMProviderRoute(
            provider="ollama", model=local_model,
            cloud_active=False, transport="local",
        )
        account_cli_route = None
        manager_fallback_reason = "manager_not_connected"
        print(f"      Cloud manager unavailable; using local model {local_model}.")
    stage_timeout = _repair_stage_timeout(
        stage, model, settings, timeout, explicit_cloud=explicit_cloud
    )
    if account_cli_route is not None and account_cli_route.transport == "account":
        stage_timeout = max(stage_timeout, 120)
    call_timeout = min(int(timeout), stage_timeout)
    started = time.perf_counter()
    call_error = ""
    latest_attempt_feedback = str(suffix or "")
    try:
        if suffix:
            stage = replace(
                stage,
                user_prompt=str(stage.user_prompt or "") + str(suffix),
            )
            suffix = ""
        from tech_connector.services.repair_prompt_enforcement_service import (
            deterministic_repair_stage_response,
            normalize_repair_response,
            prepare_repair_stage,
            validate_repair_response,
        )

        stage, repair_prompt_report = prepare_repair_stage(stage)
        from tech_connector.services.owner_clause_interpretation_service import contract_first_repair_stage
        stage = contract_first_repair_stage(
            stage,
            enabled=bool(
                settings.get("project_edit_contract_first_enabled", True)
            ),
        )
        from tech_connector.services.concise_owner_prompt_service import concise_contract_stage
        stage = concise_contract_stage(stage)
        from tech_connector.services.literal_function_repair_service import prepare_literal_function_repair
        stage = prepare_literal_function_repair(stage)
        from tech_connector.services.line_owner_edit_service import prepare_line_owner_edit
        stage = prepare_line_owner_edit(stage)
        from tech_connector.services.owner_checklist_service import prepare_owner_checklist
        stage = prepare_owner_checklist(stage, local=not explicit_cloud)
        if stage.metadata.get('structural_reasoning_lane'):
            # Give only this opt-in lane enough time to close its bounded
            # function or class response; ordinary repair ceilings are unchanged.
            call_timeout = min(
                int(timeout), max(int(call_timeout), int(stage.timeout))
            )
        from tech_connector.services.code_source_envelope_service import prepare_code_source_envelope
        stage = prepare_code_source_envelope(stage, local=not explicit_cloud)
        from tech_connector.services.binding_rename_service import prepare_binding_rename
        stage = prepare_binding_rename(stage)
        if stage.metadata.get('owner_checklist_ids') or stage.metadata.get('final_source_envelope') or stage.metadata.get('complete_source_budget'):
            output_budget = max(output_budget, stage.num_predict)
        if stage.metadata.get("literal_function_edit"):
            output_budget = min(output_budget, stage.num_predict)
        stage_metadata = dict(getattr(stage, "metadata", {}) or {})
        from tech_connector.services.project_edit_prompt_policy_service import (
            build_project_edit_task_envelope,
            compact_project_edit_system_prompt,
        )

        compact_system_prompt, system_prompt_metrics = (
            compact_project_edit_system_prompt(stage.system_prompt,stage_key=stage.key)
        )
        compact_user_prompt, user_prompt_metrics = build_project_edit_task_envelope(
            stage_key=stage.key,
            stage_label=stage.label,
            user_prompt=stage.user_prompt,
            metadata=stage_metadata,
        )
        # Contract-first and compact adapters may rebuild user_prompt from metadata.
        # Preserve the latest transaction rejection after every adapter, not only
        # on the original stage that those adapters replace.
        if latest_attempt_feedback and latest_attempt_feedback not in compact_user_prompt:
            compact_user_prompt += "\n\nLATEST TRANSACTION FEEDBACK (must be resolved):\n" + latest_attempt_feedback
        if provider_route is not None and not explicit_cloud:
            stage = replace(stage, num_ctx=_resident_local_context(
                model, stage.num_ctx, compact_system_prompt,
                compact_user_prompt, output_budget,
            ))
        repair_owner_before_call = str(
            repair_prompt_report.get("owner")
            or stage_metadata.get("symbol")
            or ", ".join(
                str(value) for value in stage_metadata.get("symbols") or []
            )
            or ""
        )
        failure_fingerprint_before_call = _checkpoint_hash({
            "stage": stage.key,
            "owner": repair_owner_before_call,
            "prompt": stage.user_prompt,
        })[:12]
        failure_history = _REPAIR_FAILURE_HISTORY.get(
            failure_fingerprint_before_call,
            {},
        )
        repeat_count = int(failure_history.get("repeat_count") or 0)
        requested_repair_temperature = float(
            stage_metadata.get("repair_temperature") or 0.0
        )
        repair_temperature = min(
            0.2,
            max(requested_repair_temperature, repeat_count * 0.1),
        )
        if repeat_count:
            print(
                "      Repair strategy transition: repeated rejected output "
                f"{repeat_count} time(s); using diversified sampling "
                f"temperature={repair_temperature:.1f} for only this owner."
            )
        if stage.key in {
            "function_repair",
            "class_repair",
            "class_set_repair",
            "missing_symbol",
            "artifact_missing_symbol",
        }:
            print(
                "      Repair context: "
                f"{repair_prompt_report['before_chars']:,} -> "
                f"{repair_prompt_report['after_chars']:,} chars; "
                f"context {repair_prompt_report.get('num_ctx_before', stage.num_ctx):,} -> "
                f"{repair_prompt_report.get('num_ctx_after', stage.num_ctx):,}; "
                f"{repair_prompt_report['reason']}"
            )

        response = deterministic_repair_stage_response(stage)
        deterministic_response = response is not None
        if response is not None:
            print(f"      Repair plan: deterministic ({stage.key}); model call skipped")
        else:
            repair_effort = str(
                stage_metadata.get("repair_reasoning_effort") or ""
            ).strip().lower()
            from tech_connector.services.generation_evidence_request_service import generate_owner_response
            response = generate_owner_response(
                stage, generate_llm_response,
                model=model,
                system=compact_system_prompt,
                prompt=compact_user_prompt + suffix,
                response_format=stage.response_format or None,
                options={
                    "temperature": repair_temperature,
                    "num_ctx": stage.num_ctx,
                    "num_predict": output_budget,
                    **(
                        {"seed": int(stage_metadata["inference_seed"])}
                        if not explicit_cloud
                        and stage_metadata.get("inference_seed") is not None
                        else {}
                    ),
                    **({'num_batch': 128} if stage_metadata.get('compact_function_proof')
                       and str(model).removeprefix('ollama:') == 'qwen3.5:9b' else {}),
                    **(
                        {"reasoning_effort": repair_effort}
                        if explicit_cloud
                        and model.lower().startswith("openai:")
                        and repair_effort in {"low", "medium", "high"}
                        else {}
                    ),
                    "think": (
                        False
                        if stage_metadata.get("disable_thinking")
                        or _disable_local_thinking_for_code_repair(model, stage.key)
                        else True if stage_metadata.get("enable_thinking")
                        and str(model).startswith(("qwen3.5:", "qwen3:"))
                        else None
                    ),
                },
                # Both limits are per-call ceilings. An explicit caller budget
                # must not be extended by a stage's default timeout.
                timeout=call_timeout,
                provider_route=account_cli_route if explicit_cloud else provider_route,
                allow_cloud_fallback=manager_route_active and explicit_cloud,
                local_fallback_model=(
                    _manager_local_fallback_model(selected_model, settings)
                    if manager_route_active and explicit_cloud else None
                ),
                no_progress_seconds=_repair_no_progress_seconds(
                    stage,
                    model,
                    settings,
                    call_timeout,
                    explicit_cloud=explicit_cloud,
                ),
                max_wall_seconds=call_timeout,
                queue_category="repair",
            )
        if stage_metadata.get('owner_checklist_ids'):
            from tech_connector.services.owner_checklist_service import unpack_owner_checklist
            response, clause_plan = unpack_owner_checklist(response, stage_metadata['owner_checklist_ids'])
            missing_clause_ids = [
                identifier
                for identifier in stage_metadata['owner_checklist_ids']
                if identifier not in clause_plan
            ]
            stage = replace(stage, metadata={
                **stage.metadata,
                'model_clause_plan': clause_plan,
                'model_clause_plan_missing_ids': missing_clause_ids,
            })
        if stage_metadata.get('final_source_envelope'):
            from tech_connector.services.code_source_envelope_service import unpack_code_source_envelope
            response = unpack_code_source_envelope(response)
        literal_edit_rejection = ''
        literal_edit_source = ''
        if stage_metadata.get('literal_function_edit'):
            from tech_connector.services.literal_function_repair_service import apply_literal_function_repair
            repaired, edit_errors=apply_literal_function_repair(response,stage_metadata['literal_function_edit'])
            if edit_errors:
                literal_edit_rejection = 'Literal source edit failed: ' + ' | '.join(edit_errors)
                literal_edit_source = stage_metadata['literal_function_edit']['source']
            else:
                response = repaired
        if stage_metadata.get('line_function_edit'):
            from tech_connector.services.line_owner_edit_service import apply_line_owner_edit
            repaired,edit_errors=apply_line_owner_edit(response,stage_metadata['line_function_edit'])
            if edit_errors:
                literal_edit_rejection='Owner line edit failed: '+' | '.join(edit_errors)
                literal_edit_source=stage_metadata['line_function_edit']['source']
            else:
                response=repaired
        if stage_metadata.get('binding_rename'):
            from tech_connector.services.binding_rename_service import apply_binding_rename
            repaired,edit_errors=apply_binding_rename(response,stage_metadata['binding_rename'])
            if edit_errors:
                literal_edit_rejection='Binding rename failed: '+' | '.join(edit_errors)
                literal_edit_source=stage_metadata['binding_rename']['source']
            else:
                response=repaired
        if stage_metadata.get('fixture_probe_proofs'):
            from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
            raw_proof_response = response
            response = scaffold_fixture_probes(response, stage_metadata['fixture_probe_proofs'])
        if stage_metadata.get('batch_body_proofs'):
            from tech_connector.services.batch_body_proof_service import scaffold_body_batch
            raw_proof_response = response
            response = scaffold_body_batch(response, stage_metadata['batch_body_proofs'])
        if stage_metadata.get('single_body_proof'):
            from tech_connector.services.single_body_proof_service import scaffold_test_body
            raw_proof_response = response
            response = scaffold_test_body(response, **stage_metadata['single_body_proof'])
            if response != raw_proof_response:
                print('      Bound model-authored proof body to exact test: '
                      + stage_metadata['single_body_proof']['test_name'])
        response, normalized_fence = normalize_repair_response(stage, response)
        if normalized_fence:
            print(f"      Normalized {stage.label}: removed one bare Python code fence")
        if os.environ.get('TECH_CONNECTOR_SOURCE_LAYOUT_NORMALIZATION', '1') == '1' and stage.key in {'function_repair','class_repair','class_set_repair','missing_symbol','artifact_missing_symbol'}:
            from tech_connector.services.model_source_transport_service import normalize_model_source_layout
            before_layout = response
            response = normalize_model_source_layout(response)
            if response != before_layout:
                stage = replace(stage, metadata={**stage.metadata, 'source_layout_normalized': True})
        rejection = literal_edit_rejection or validate_repair_response(stage, response)
        if rejection:
            response_fingerprint = _checkpoint_hash(response or "")[:12]
            history = _REPAIR_FAILURE_HISTORY.setdefault(
                failure_fingerprint_before_call,
                {
                    "last_response_fingerprint": "",
                    "repeat_count": 0,
                },
            )
            if history.get("last_response_fingerprint") == response_fingerprint:
                history["repeat_count"] = int(history.get("repeat_count") or 0) + 1
            else:
                history["last_response_fingerprint"] = response_fingerprint
                history["repeat_count"] = 1
            print(f"      Rejected {stage.label}: {rejection}")
            call_error = rejection
            # Rejected text is diagnostic evidence, never an applicable repair.
            rejected_response_fingerprint = response_fingerprint
            rejected_response_chars = len(response or "")
            rejected_response_source = literal_edit_source or response
            response = ""
    except (TimeoutError, socket.timeout, ValueError) as exc:
        response = ""
        call_error = str(exc)
        print(
            f"      {stage.label} failed before producing code: "
            f"{call_error}"
        )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    inference_metrics: dict[str, Any] = {}
    if not bool(locals().get("deterministic_response", False)):
        try:
            from tech_connector.services.llm_router_service import (
                pop_last_inference_metrics,
            )

            from tech_connector.services.local_model_performance_service import inference_measurements

            inference_metrics = inference_measurements(pop_last_inference_metrics())
        except Exception:
            inference_metrics = {}
    if manager_route_active and inference_metrics.get("fallback_from"):
        manager_fallback_reason = "manager_transport_failure"
        model = str(
            inference_metrics.get("model")
            or _manager_local_fallback_model(selected_model, settings)
        )
    stage_metadata = dict(getattr(stage, "metadata", {}) or {})
    if "system_prompt_metrics" in locals():
        stage_metadata["prompt_compaction"] = {
            **system_prompt_metrics,
            **user_prompt_metrics,
        }
    repair_owner = str(
        (locals().get("repair_prompt_report") or {}).get("owner")
        or stage_metadata.get("symbol")
        or ", ".join(str(value) for value in stage_metadata.get("symbols") or [])
        or ""
    )
    failure_fingerprint = _checkpoint_hash({
        "stage": stage.key,
        "owner": repair_owner,
        "prompt": stage.user_prompt,
    })[:12]
    if inference_metrics:
        print(
            "      Inference telemetry: "
            f"model={model}, stage={stage.key}, "
            f"first_token_ms={inference_metrics.get('time_to_first_token_ms')}, "
            f"ingest_ms={inference_metrics.get('prompt_ingestion_ms')}, "
            f"generate_ms={inference_metrics.get('generation_ms')}, "
            f"tokens={inference_metrics.get('input_tokens')}->"
            f"{inference_metrics.get('output_tokens')}, "
            f"rate={inference_metrics.get('tokens_per_second')} tok/s, "
            f"owner={repair_owner or '(package)'}, "
            f"failure={failure_fingerprint}"
        )
    timing = {
        "stage": stage.key,
        "label": stage.label,
        "model": model,
        "deep_local_route": deep_local_route,
        "manager_fallback_reason": manager_fallback_reason,
        "elapsed_ms": elapsed_ms,
        "prompt_chars": int(
            inference_metrics.get("input_chars")
            or len(stage.system_prompt) + len(stage.user_prompt) + len(suffix)
        ),
        "response_chars": len(response or ""),
        "estimated_response_tokens": max(0, len(response or "") // 4),
        "output_chars_per_second": (
            round(len(response or "") / max(elapsed_ms / 1000.0, 0.001), 2)
        ),
        "num_ctx": stage.num_ctx,
        "model_call_skipped": bool(locals().get("deterministic_response", False)),
        "response_rejected": bool(call_error and not response),
        "call_error": call_error,
        "time_to_first_token_ms": inference_metrics.get("time_to_first_token_ms"),
        "prompt_ingestion_ms": inference_metrics.get("prompt_ingestion_ms"),
        "generation_ms": inference_metrics.get("generation_ms"),
        "input_tokens": inference_metrics.get("input_tokens"),
        "output_tokens": inference_metrics.get("output_tokens"),
        "tokens_per_second": inference_metrics.get("tokens_per_second"),
        "inference": inference_metrics,
        "repair_owner": repair_owner,
        "model_clause_plan_missing_ids": stage_metadata.get(
            "model_clause_plan_missing_ids", []
        ),
        "failure_fingerprint": failure_fingerprint,
        "strategy_transition": (
            f"diversified_sampling_{repair_temperature:.1f}"
            if bool(locals().get("repeat_count", 0))
            else ""
        ),
    }
    if call_error:
        timing["timed_out"] = bool(inference_metrics.get("timed_out")) or any(
            marker in call_error.lower()
            for marker in ("timed out", "wall-clock ceiling", "no generated text", "did not finish within")
        )
        timing["error"] = call_error
    try:
        from tech_connector.services.local_model_performance_service import (
            observe_local_model_stage,
        )

        observe_local_model_stage(timing)
    except Exception:
        # Performance evidence must never alter edit results.
        pass
    if locals().get("rejected_response_fingerprint"):
        timing["rejected_response_fingerprint"] = rejected_response_fingerprint
        timing["rejected_response_chars"] = rejected_response_chars
        timing["rejected_response_source"] = rejected_response_source
    if response and 'raw_proof_response' in locals():
        from tech_connector.services.proof_repair_context_service import ProofStageResponse
        response = ProofStageResponse(response, raw_proof_response)
    return response or "", timing


def _focused_repair_model(selected_model: str, attempt: int) -> str:
    """Keep the selected model resident for focused work and repairs."""

    return str(selected_model or "")


def _repair_stage_timeout(
    stage: ProjectEditPromptStage,
    model: str,
    settings: dict[str, Any],
    caller_timeout: int,
    *,
    explicit_cloud: bool,
) -> int:
    """Give an intentionally larger local repair model time to emit source."""

    stage_timeout = int(stage.timeout)
    if (
        not explicit_cloud
        and stage.key == "class_set_repair"
    ):
        return max(stage_timeout, min(int(caller_timeout), 240))
    configured_deep_model = str(
        settings.get("router_local_deep") or "qwen3.5:9b"
    ).removeprefix("ollama:").casefold()
    using_local_quality_model = bool(
        not explicit_cloud
        and stage.key in {"function_repair", "class_repair", "class_set_repair"}
        and str(model).removeprefix("ollama:").casefold() == configured_deep_model
    )
    if not using_local_quality_model:
        return stage_timeout
    # The quality model is deliberately larger than the interactive coder. Do
    # not turn a healthy, slowly ingesting local call into an empty repair merely
    # because the smaller model's stage default was 90 seconds.
    return max(stage_timeout, min(int(caller_timeout), 360))


def _repair_no_progress_seconds(
    stage: ProjectEditPromptStage,
    model: str,
    settings: dict[str, Any],
    call_timeout: int,
    *,
    explicit_cloud: bool,
) -> int:
    """Allow a cold quality model to load without weakening fast-lane stalls."""

    base = int(stage.no_progress_seconds)
    if (
        not explicit_cloud
        and stage.key == "class_set_repair"
    ):
        return max(base, min(int(call_timeout), 120))
    configured_deep_model = str(
        settings.get("router_local_deep") or "qwen3.5:9b"
    ).removeprefix("ollama:").casefold()
    if (
        explicit_cloud
        or stage.key not in {"function_repair", "class_repair", "class_set_repair"}
        or str(model).removeprefix("ollama:").casefold() != configured_deep_model
    ):
        return base
    return max(base, min(int(call_timeout), 180))


def _complex_local_repair_model(
    stage: ProjectEditPromptStage,
    selected_model: str,
    settings: dict[str, Any],
) -> tuple[str, str]:
    """Route high-interaction callable repairs to an installed deep local model."""

    chosen = str(selected_model or "").removeprefix("ollama:").strip()
    if (
        stage.key != "function_repair"
        or bool((stage.metadata or {}).get("pin_selected_model", False))
        or not bool(settings.get("local_quality_escalation_enabled", True))
        or not bool(settings.get("project_edit_deep_local_enabled", False))
        or chosen.casefold().startswith((
            "anthropic:", "claude:", "openai:", "google:",
            "gemini:", "x:", "grok:",
        ))
    ):
        return chosen, ""
    contract = dict((stage.metadata or {}).get("canonical_repair_contract") or {})
    if str(contract.get("rejected_source_under_repair") or "").strip():
        # Spend at most one additional deep call on a genuinely semantic
        # interaction failure. Syntax, import, undefined-name, and later
        # corrections remain on the fast selected coder to bound latency.
        correction_evidence = " ".join(
            str(error) for error in contract.get("all_validation_errors") or []
        ).casefold()
        semantic_markers = (
            "selection", "selected_names", "accumulator", "sequential",
            "single-pass", "single pass", "project order", "state transition",
        )
        symbol_attempt = int((stage.metadata or {}).get("symbol_attempt") or 0)
        if symbol_attempt != 2 or not any(
            marker in correction_evidence for marker in semantic_markers
        ):
            return chosen, ""
    capsule = dict(contract.get("atomic_owner_capsule_payload") or {})
    requirements = [
        item for item in capsule.get("requirements") or []
        if isinstance(item, dict) and str(item.get("text") or "").strip()
    ]
    threshold = max(1, int(settings.get("deep_code_complexity_threshold") or 7))
    if len(requirements) < threshold:
        return chosen, ""
    deep = str(settings.get("router_local_deep") or "qwen3.5:9b").removeprefix(
        "ollama:"
    ).strip()
    if not deep or deep.casefold() == chosen.casefold():
        return chosen, ""
    from tech_connector.services.ollama_service import installed_ollama_models

    installed = {name.casefold() for name in installed_ollama_models()}
    if deep.casefold() not in installed:
        return chosen, ""
    route_reason = f"owner_requirements={len(requirements)}>=threshold={threshold}"
    if str(contract.get("rejected_source_under_repair") or "").strip():
        route_reason += ";semantic_correction=2"
    return deep, route_reason


def _compact_callable_repair_model(selected_model: str) -> str:
    """Preserve selected-model affinity for a bounded callable repair."""

    return str(selected_model or "")


def _strong_task_model(selected_model: str) -> str:
    """Escalate within the selected local family only to an installed tag."""
    model = str(selected_model or "")
    local = model.removeprefix("ollama:")
    if local.lower().endswith(":3b") and local.count(":") == 1:
        from tech_connector.services.ollama_service import installed_ollama_models
        target = local[:-3].casefold() + ":7b"
        for installed in installed_ollama_models():
            if installed.casefold() == target:
                return ("ollama:" if model.startswith("ollama:") else "") + installed
    return model


def _generation_task_model(
    stage: ProjectEditPromptStage,
    selected_model: str,
    attempt: int,
) -> str:
    """Select a model from the bounded task's structural complexity."""

    task_text = f"{stage.label}\n{stage.user_prompt}"
    callable_count = len(re.findall(r"\bdef\s+[A-Za-z_]", task_text))
    validation_count = len(re.findall(r'"checks"\s*:', task_text))
    interface_count = task_text.count('"required_dependency_interfaces"')
    structurally_complex = (
        len(stage.user_prompt) >= 14_000
        or callable_count >= 5
        or validation_count >= 4
        or interface_count >= 2
    )
    if stage.key.startswith(
        ("artifact_file_generation", "artifact_owner_generation")
    ) and structurally_complex:
        return _strong_task_model(selected_model)
    return _focused_repair_model(selected_model, attempt)


def _small_owner_reasoning_model(
    settings: dict[str, Any],
    selected_model: str,
) -> str:
    selected = str(selected_model or "").strip()
    explicit_cloud = selected.casefold().startswith((
        "anthropic:", "claude:", "openai:", "google:",
        "gemini:", "x:", "grok:",
    ))
    if (
        str(settings.get("model_source_mode") or "") == "local_only"
        and selected
        and not explicit_cloud
    ):
        # Likewise, keep local planning on the selected local model instead of
        # a stale smaller default chosen for unrelated interactive work.
        return selected.removeprefix("ollama:")
    if explicit_cloud and str(settings.get("model_source_mode") or "") != "local_only":
        # An explicit cloud run must not silently use a configured local model
        # for planning and then report the whole attempt as cloud inference.
        return selected
    if selected and not explicit_cloud:
        # A chosen local coder is also the source of truth in auto mode. A
        # smaller configured planning default can misdiagnose the exact failed
        # contract and send its own patch worker after the wrong symptom.
        return selected.removeprefix("ollama:")
    configured = str(
        settings.get("owner_resolution_model")
        or settings.get("local_small_code_model")
        or settings.get("fast_code_model")
        or ""
    ).strip()
    if configured:
        if configured.lower().startswith(
            (
                "anthropic:",
                "claude:",
                "openai:",
                "google:",
                "gemini:",
                "x:",
                "grok:",
            )
        ):
            if str(settings.get("model_source_mode") or "") != "local_only":
                return configured
            configured = str(
                settings.get("local_small_code_model")
                or settings.get("fast_code_model")
                or "qwen3.5:4b"
            ).strip()
            if configured.casefold().startswith((
                "anthropic:", "claude:", "openai:", "google:",
                "gemini:", "x:", "grok:",
            )):
                configured = "qwen3.5:4b"
        return _compact_callable_repair_model(configured)
    if explicit_cloud and str(settings.get("model_source_mode") or "") == "local_only":
        return "qwen3.5:4b"
    return _compact_callable_repair_model(selected_model)


def _causal_repair_reasoning_model(
    settings: dict[str, Any],
    selected_model: str,
) -> str:
    """Use a configurable non-thinking coder for focused causal repair."""

    if str(settings.get("model_source_mode") or "") == "local_only" and selected_model:
        return _strong_task_model(_small_owner_reasoning_model(settings, selected_model))
    if str(selected_model or "").casefold().startswith((
        "anthropic:", "claude:", "openai:", "google:",
        "gemini:", "x:", "grok:",
    )):
        return selected_model
    configured = str(settings.get("causal_repair_model") or "").strip()
    if configured:
        return configured.removeprefix("ollama:")
    return _strong_task_model(selected_model)


def _causal_repair_escalation_model(
    settings: dict[str, Any],
    selected_model: str,
) -> str:
    """Escalate a failed causal analysis to the configured coding model."""

    if str(settings.get("model_source_mode") or "") == "local_only" and selected_model:
        return _strong_task_model(_small_owner_reasoning_model(settings, selected_model))
    if str(selected_model or "").casefold().startswith((
        "anthropic:", "claude:", "openai:", "google:",
        "gemini:", "x:", "grok:",
    )):
        return selected_model
    configured = str(
        settings.get("router_local_code")
        or settings.get("fast_code_model")
        or settings.get("fallback_code_model")
        or "qwen3.5:4b"
    ).strip()
    return configured.removeprefix("ollama:") or _strong_task_model(
        selected_model
    )
