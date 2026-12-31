"""Legacy workflow exports kept together for compatibility with existing callers."""
from __future__ import annotations

import ast
import copy
import importlib.util
import itertools
import json
import re
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from tech_connector.models.constants import TOOLS_ROOT
from tech_connector.services.llm_router_service import (
    LLMProviderRoute,
    generate_llm_response,
    resolve_llm_provider_route,
)
from tech_connector.services.project_edit.apply import apply_project_edit_agent_response
from tech_connector.services.project_edit.generation.chunks import (
    assemble_project_edit_generated_chunks,
    build_project_edit_artifact_chunk_stages,
    parse_project_edit_generated_chunk,
)
from tech_connector.services.project_edit.generation.files import (
    build_project_edit_artifact_file_stages,
    build_project_edit_missing_symbol_stage,
    parse_project_edit_generated_file,
)
from tech_connector.services.project_edit.generation.requests import build_project_edit_agent_request
from tech_connector.services.project_edit.models import (
    ProjectEditApplyResult,
    ProjectEditPlan,
    ProjectEditPromptStage,
    StatusCallback,
)
from tech_connector.services.project_edit.planning.chunks import (
    build_project_edit_chunk_plan_stage,
    build_user_visible_implementation_plan,
    parse_project_edit_chunk_plan,
)
from tech_connector.services.project_edit.planning.context import (
    _federated_symbol_evidence_context,
    _indexed_requested_base_owner_context,
    _indexed_requested_base_owner_records,
    _verified_external_boundary_targets,
)
from tech_connector.services.project_edit.planning.file_selection import (
    _enrich_manifest_with_explicit_declarations,
    _explicit_dotted_module_requests,
    _explicit_path_requested_file_manifest,
    _fallback_requested_file_manifest,
)
from tech_connector.services.project_edit.planning.integrations import (
    build_project_edit_integration_contract_stage,
    complete_project_edit_integration_contract_response,
)
from tech_connector.services.project_edit.planning.manifest import (
    _normalize_manifest_contract,
    build_project_edit_artifact_manifest_stage,
    parse_project_edit_artifact_manifest,
)
from tech_connector.services.project_edit.planning.ownership import build_deterministic_project_edit_chunk_plan
from tech_connector.services.project_edit.planning.requirements import extract_project_edit_artifact_requirements
from tech_connector.services.project_edit.planning.stages import model_for_project_edit_stage
from tech_connector.services.project_edit.preview import preview_project_edit_agent_response
from tech_connector.services.project_edit.proof.audit import (
    _apply_ephemeral_harness_repairs,
    _build_ephemeral_harness_audit_stage,
    _ensure_ephemeral_behavior_bindings,
    _parse_ephemeral_harness_audit,
    _repair_ephemeral_indirect_owner_invocations,
)
from tech_connector.services.project_edit.proof.authoring import (
    _build_ephemeral_behavior_harness_stage,
    _merge_ephemeral_harness_sources,
)
from tech_connector.services.project_edit.proof.call_graph import (
    _ephemeral_harness_call_graph_errors,
    _repair_ephemeral_harness_call_graph,
)
from tech_connector.services.project_edit.proof.contracts import _ephemeral_harness_behavior_contract_errors
from tech_connector.services.project_edit.proof.failures import (
    _behavior_harness_production_targets,
    _repair_dropped_partial_iterable_result,
    _repair_orphaned_result_expectations,
    _repair_unrequested_exception_message_assertion,
    _runtime_deepest_frame_is_test,
)
from tech_connector.services.project_edit.proof.fixture_repairs import (
    _EPHEMERAL_HOST_RUNTIME_MODULES,
    _repair_ephemeral_consumer_patch_targets,
    _repair_ephemeral_expected_exception_types,
    _repair_ephemeral_host_and_status_assertions,
    _repair_ephemeral_invalid_combo_choices,
    _repair_ephemeral_numeric_callable_fixtures,
    _repair_ephemeral_progress_recorders,
    _repair_ephemeral_runtime_fixture_contracts,
    _repair_ephemeral_semantic_progress_proofs,
    _repair_ephemeral_unused_fixture_assignments,
    _repair_unapproved_ephemeral_rejections,
)
from tech_connector.services.project_edit.proof.fixtures import (
    _remove_unrequested_failure_tests,
    _repair_missing_positive_predicate_fixture,
    _repair_missing_stable_order_self_test_proof,
    _repair_observed_literal_test_expectations,
    _repair_unbound_host_test_binding,
    _repair_undefined_test_mock_bindings,
    _repair_unused_test_bindings,
    enforce_project_edit_requested_test_contracts,
)
from tech_connector.services.project_edit.proof.parsing import _parse_ephemeral_behavior_harness
from tech_connector.services.project_edit.proof.requirements import (
    _approved_behavior_contract_rows,
    _ephemeral_behavior_bindings,
    _expanded_ephemeral_behavior_rows,
    _runtime_behavior_contract_targets,
)
from tech_connector.services.project_edit.proof.runtime_repairs import (
    _repair_called_approved_property,
    _repair_insufficient_fake_clock_advance,
    _repair_stale_boolean_existence_assertion,
    _repair_stale_longest_prefix_expectation,
    _repair_uninvoked_mock_callback,
)
from tech_connector.services.project_edit.readiness import ProjectEditWorkflowResult
from tech_connector.services.project_edit.repair.boundaries import _repair_explicit_boundary_contracts
from tech_connector.services.project_edit.repair.collections import (
    _repair_contract_proven_order_operations,
    _repair_cross_collection_removal_polarity,
    _repair_verification_defensive_copy_proof,
)
from tech_connector.services.project_edit.repair.contracts import (
    _repair_command_result_envelope_contract,
    _repair_explicit_path_policy_semantics,
    _repair_image_cache_contract,
    _repair_priority_job_queue_contract,
)
from tech_connector.services.project_edit.repair.delegation import (
    _explicit_cross_file_delegation_spec,
    _repair_explicit_cross_file_delegation,
    _repair_explicit_cross_file_delegation_harness,
)
from tech_connector.services.project_edit.repair.guards import (
    _repair_casefold_seen_sets,
    _repair_explicit_bool_rejections,
)
from tech_connector.services.project_edit.repair.hosts import (
    _repair_asset_operation_pipeline_contract,
    _repair_authoritative_unreal_call_signatures,
    _repair_ephemeral_missing_host_import,
    _repair_host_result_contracts,
    _repair_official_unreal_editor_property_names,
    _repair_official_unreal_enum_members,
)
from tech_connector.services.project_edit.repair.imports import (
    _hoist_generated_test_project_imports,
    _remove_generated_self_imports,
    _remove_shadowed_and_duplicate_generated_imports,
    _repair_invalid_patch_targets,
    _repair_proven_import_surface,
    _repair_unrequested_frozen_dataclass,
)
from tech_connector.services.project_edit.repair.ownership import (
    _augment_callable_targets_from_validation_causes,
    _repair_locked_dependency_method_ownership,
    _repair_locked_undeclared_public_methods,
    _repair_required_worker_finished_cleanup,
    _ui_wiring_owner_repair_target,
)
from tech_connector.services.project_edit.repair.prompts import (
    build_project_edit_class_repair_stage,
    build_project_edit_class_set_repair_stage,
    build_project_edit_function_repair_contract,
    build_project_edit_function_repair_plan_stage,
    build_project_edit_function_repair_stage,
    parse_project_edit_function_repair_plan,
    project_edit_validation_failure_signature,
)
from tech_connector.services.project_edit.repair.python_contracts import _repair_requested_python_contract_surface
from tech_connector.services.project_edit.repair.qt_bindings import (
    _available_qt_binding,
    _ensure_new_qt_ui_main_show,
    _ensure_qt_test_application,
    _normalize_generated_qt_binding,
    _normalize_generated_qt_tests,
    _normalize_qt_entry_application_ownership,
    _repair_screen_overlay_capture_order,
    _repair_verified_qt_runtime_api,
    _resolve_generated_qt_symbols,
)
from tech_connector.services.project_edit.repair.qt_lifecycle import (
    _dedupe_constructor_signal_connections,
    _repair_initial_progress_boundary,
    _repair_qt_worker_lifecycle_ownership,
    _repair_unreachable_qt_handler_routing,
    _repair_worker_terminal_release,
)
from tech_connector.services.project_edit.repair.qt_workers import (
    _repair_cross_thread_callback_routing,
    _repair_entry_point_owner_reference,
    _repair_include_state_checkbox_consumption,
    _repair_integer_progress_contracts,
    _repair_local_qt_signal_scaffolding,
    _repair_misplaced_ui_attribute_reconstruction,
    _repair_nested_worker_operation_protocol,
    _repair_qt_result_consumer_contract,
    _repair_qt_worker_progress_injection,
    _repair_unretained_worker_dispatch,
    _repair_worker_constructor_progress_routing,
)
from tech_connector.services.project_edit.repair.quality import (
    _repair_inferred_collection_type_hints,
    _repair_local_callable_definition_order,
    _repair_standardized_local_quality_issues,
)
from tech_connector.services.project_edit.repair.records import (
    _repair_contract_proven_mapping_assignment_keys,
    _repair_mapping_record_attribute_access,
    _repair_missing_path_state,
    _repair_normalized_literal_mapping_keys,
    _repair_omitted_selective_states,
    _repair_raw_entry_manifest_name,
    _repair_scalar_name_result_access,
    _repair_selective_record_append,
)
from tech_connector.services.project_edit.repair.runtime_diagnosis import (
    _build_runtime_snapshot_repair_stage,
    _parse_runtime_snapshot_repair_analysis,
    _production_callables_exercised_by_tests,
    _runtime_assertion_causal_owner_targets,
)
from tech_connector.services.project_edit.repair.side_effects import (
    _repair_exactly_one_host_result_contracts,
    _repair_input_validation_before_host_side_effects,
    _repair_qt_progress_surface_contracts,
)
from tech_connector.services.project_edit.repair.symbols import (
    apply_project_edit_generated_class_repair,
    apply_project_edit_generated_class_set_repair,
    apply_project_edit_generated_symbol_repair,
)
from tech_connector.services.project_edit.repair.synchronization import (
    _repair_monotonic_clear_counter,
    _repair_nested_non_reentrant_locks,
)
from tech_connector.services.project_edit.repair.syntax import (
    _apply_syntax_region_repair,
    _build_syntax_region_repair_stage,
)
from tech_connector.services.project_edit.repair.targets import (
    _behavioral_owner_repair_targets,
    _build_behavioral_owner_resolution_stage,
    _callable_failure_evidence,
    _callable_repair_targets,
    _compact_validation_error_summary,
    _contract_error_is_owned_by_other_callable,
    _focused_repair_quality_errors,
    _module_timeout_repair_targets,
    _parse_behavioral_owner_resolution,
    _runtime_expected_error_test_targets,
    _runtime_failing_test_targets,
    _runtime_failure_target_batches,
    _runtime_test_production_repair_targets,
)
from tech_connector.services.project_edit.repair.transactions import (
    _callable_behavior_fingerprint,
    _monotonic_repair_rejections,
    _preserve_callable_docstring,
    _repair_phase_validation_errors,
)
from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python
from tech_connector.services.project_edit.source.imports import (
    remove_project_edit_unused_imports,
    repair_project_edit_duplicate_dependency_symbols,
    resolve_project_edit_standard_library_symbols,
)
from tech_connector.services.project_edit.source.normalization import (
    _enforce_manifest_symbol_owners,
    _ensure_generated_generic_type_parameters,
    _explicit_prompt_symbol_owners,
    _lift_generated_main_block,
    _normalize_generated_files,
    _normalize_generated_python_source_quality,
    _qualified_reference_member_symbols,
    _remove_foreign_manifest_symbols,
    ensure_project_edit_requested_docstrings,
)
from tech_connector.services.project_edit.source.patches import build_project_edit_multi_file_candidate
from tech_connector.services.project_edit.source.symbols import (
    apply_project_edit_missing_symbol,
    resolve_project_edit_cross_file_symbols,
)
from tech_connector.services.project_edit.validation.requirements import (
    _describe_top_level_symbols,
    _manifest_symbol_name,
    _requested_immutable_record_errors,
    _requested_public_constructor_errors,
    _source_defines_symbol,
)
from tech_connector.services.project_edit.workflow.checkpoints import (
    WORKFLOW_CHECKPOINT_VALIDATOR_VERSION,
    _candidate_checkpoint_fingerprint,
    _checkpoint_hash,
    _checkpoint_payload_is_reusable,
    _checkpoint_provenance,
    _clear_workflow_checkpoint,
    _generated_symbol_fingerprints,
    _load_workflow_checkpoint,
    _load_workflow_checkpoint_state,
    _save_workflow_checkpoint,
    _stable_validation_finding,
    _untouched_repair_regressions,
    _validation_finding_map,
    _workflow_checkpoint_path,
)
from tech_connector.services.project_edit.workflow.model_requests import (
    _REPAIR_FAILURE_HISTORY,
    _causal_repair_escalation_model,
    _causal_repair_reasoning_model,
    _compact_callable_repair_model,
    _focused_repair_model,
    _generation_task_model,
    _query_stage,
    _small_owner_reasoning_model,
    _strong_task_model,
)
from tech_connector.services.project_edit.workflow.review import (
    _build_final_requirement_review_stage,
    _clean_final_review_requirement_ids,
    _deterministically_proven_quality_requirement_ids,
    _final_requirement_review_batches,
    _generated_files_for_requirements,
    _parse_final_requirement_review,
    _production_evidence_candidate_is_admissible,
    _requirement_ledger_needs_semantic_review,
    _requirement_owner_paths,
    _requirement_source_hash,
    _resolve_structurally_sectioned_module_requirements,
    _semantic_requirement_ledger,
)
from tech_connector.services.project_edit.workflow.entry import run_multi_file_project_edit_workflow
from tech_connector.services.project_edit_workflow_cross_file_repair import (
    _repair_missing_cross_file_imports,
    _repair_unreferenced_private_helpers,
    _repair_verified_qt_worker_integration,
)
from tech_connector.services.project_edit_workflow_selection_projection_repair import (
    _filter_refuted_none_selection_review,
    _repair_early_disabled_take_skip,
    _repair_nonblank_export_preset,
    _repair_redundant_enabled_projection_filter,
    _repair_selected_projection_delegation,
    _repair_simple_enabled_name_selection,
    _repair_stub_export_projection,
    _repair_unrequested_export_directory_creation,
)
from tech_connector.services.project_edit_workflow_worker_repairs import (
    _repair_unreachable_delegated_launcher,
    _repair_unresolved_signal_connections,
)

__all__ = [name for name in globals() if not name.startswith("_")]
