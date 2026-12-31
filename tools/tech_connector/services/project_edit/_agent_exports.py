"""Legacy agent exports kept together for compatibility with existing callers."""
from __future__ import annotations

import ast
import builtins
import hashlib
import importlib.util
import io
import json
import os
import py_compile
import re
import subprocess
import sys
import textwrap
import time
import tokenize
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.project_edit.apply import (
    _validate_changes,
    apply_project_edit_agent_response,
    apply_reviewed_project_changes,
    validate_project_edit_paths,
)
from tech_connector.services.project_edit.generation.chunks import (
    assemble_project_edit_generated_chunks,
    build_project_edit_artifact_chunk_stages,
    parse_project_edit_generated_chunk,
)
from tech_connector.services.project_edit.generation.files import (
    build_project_edit_artifact_file_stages,
    build_project_edit_file_generation_stages,
    build_project_edit_missing_symbol_stage,
    parse_project_edit_generated_file,
    parse_project_edit_leaf_source,
)
from tech_connector.services.project_edit.generation.requests import (
    _compact_discovery_evidence,
    _focused_project_edit_source_context,
    _format_candidate_line,
    _infer_code_agent_host,
    build_project_edit_agent_request,
    build_project_edit_model_stages,
    build_project_edit_repair_stage,
    render_grounded_project_edit_handoff,
    select_code_agent_experts,
)
from tech_connector.services.project_edit.models import (
    ProjectEditApplyResult,
    ProjectEditLeafWorkUnits,
    ProjectEditPlan,
    ProjectEditPromptStage,
)
from tech_connector.services.project_edit.planning.chunks import (
    _chunk_manifest_declarations,
    build_project_edit_chunk_plan_stage,
    build_user_visible_implementation_plan,
    parse_project_edit_chunk_plan,
)
from tech_connector.services.project_edit.planning.context import (
    _build_explicit_active_edit_discovery,
    _build_project_edit_intelligence_packet,
    _fallback_project_edit_discovery,
    _generated_artifact_project_discovery,
    _indexed_symbol_source_entries,
    _lightweight_project_edit_intelligence_packet,
    _path_is_within,
    _project_edit_needs_deep_intelligence,
    _python_symbol_source_entries,
    _render_project_edit_intelligence_packet,
    build_code_agent_adaptive_plan,
    render_code_agent_adaptive_plan,
    render_code_agent_expert_context,
)
from tech_connector.services.project_edit.planning.integrations import (
    _project_edit_protocol_term_present,
    _required_project_edit_protocol_terms,
    build_project_edit_integration_contract_stage,
    complete_project_edit_integration_contract_response,
    validate_project_edit_integration_contract_response,
)
from tech_connector.services.project_edit.planning.manifest import (
    _artifact_manifest_item_is_test,
    _is_test_path,
    _project_edit_requests_new_artifact_plan,
    build_project_edit_artifact_manifest_stage,
    build_project_edit_file_map_stage,
    compose_project_edit_incremental_manifest_response,
    parse_project_edit_artifact_manifest,
)
from tech_connector.services.project_edit.planning.ownership import build_deterministic_project_edit_chunk_plan
from tech_connector.services.project_edit.planning.requirements import (
    _project_edit_requirement_scope,
    _select_artifact_requirement_owner,
    build_project_edit_requirement_coverage,
    extract_project_edit_artifact_requirements,
    project_edit_artifact_architecture_requires_coder,
    project_edit_file_worker_model_override,
    project_edit_file_worker_profile,
    render_project_edit_artifact_architecture,
)
from tech_connector.services.project_edit.planning.stages import (
    _compact_indexed_import_context,
    _project_edit_requires_patch,
    model_for_project_edit_stage,
    project_edit_plan_fingerprint,
    validate_project_edit_plan_output,
)
from tech_connector.services.project_edit.planning.work_units import (
    _ast_has_validation_failure_filter,
    _ast_references_name,
    _leaf_ranking_terms,
    _objective_requires_validation_result_collection,
    _project_edit_leaf_handoff_fingerprint,
    _select_leaf_integration_symbol,
    _select_leaf_test_anchor,
    _sha1_file,
    _stage,
    _trim_text,
    _unwrap_single_test_method,
    _validate_project_edit_leaf_objective_contract,
    build_project_edit_leaf_stage,
    build_project_edit_plan_from_leaf_work_units,
    compile_project_edit_leaf_work_units,
    project_edit_leaf_work_units_handoff,
    restore_project_edit_leaf_work_units,
)
from tech_connector.services.project_edit.preview import (
    _line_delta,
    preview_project_edit_agent_response,
    render_project_edit_agent_report,
)
from tech_connector.services.project_edit.proof.fixtures import (
    enforce_project_edit_requested_test_contracts,
    isolate_project_edit_generated_test_fixture,
    normalize_project_edit_async_test_lifecycle,
)
from tech_connector.services.project_edit.proof.workspace import _validate_candidate_changes_in_disposable_workspace
from tech_connector.services.project_edit.repair.prompts import (
    build_project_edit_class_repair_stage,
    build_project_edit_class_set_repair_stage,
    build_project_edit_cross_file_failure_notes,
    build_project_edit_function_repair_contract,
    build_project_edit_function_repair_plan_stage,
    build_project_edit_function_repair_stage,
    parse_project_edit_function_repair_plan,
    project_edit_validation_failure_signature,
)
from tech_connector.services.project_edit.repair.symbols import (
    apply_project_edit_generated_class_repair,
    apply_project_edit_generated_class_set_repair,
    apply_project_edit_generated_symbol_repair,
)
from tech_connector.services.project_edit.repair.syntax import (
    apply_project_edit_syntax_repair,
    build_project_edit_syntax_repair_stage,
    inspect_project_edit_structured_syntax,
)
from tech_connector.services.project_edit.schemas import (
    PROJECT_EDIT_ARTIFACT_MANIFEST_SCHEMA,
    PROJECT_EDIT_CHANGE_SCHEMA,
    PROJECT_EDIT_FILE_MAP_SCHEMA,
    PROJECT_EDIT_FUNCTION_REPAIR_PLAN_SCHEMA,
    PROJECT_EDIT_INTEGRATION_CONTRACT_SCHEMA,
    PROJECT_EDIT_SYNTAX_REPAIR_SCHEMA,
)
from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python
from tech_connector.services.project_edit.source.imports import (
    _existing_module_path,
    _generated_module_import_side_effects,
    _import_specs,
    _local_module_exports,
    _local_module_path,
    _remove_generated_top_level_await,
    _remove_generated_top_level_calls,
    _remove_redundant_generated_initializers,
    _repair_local_module_fallback_imports,
    _resolve_import_spec,
    _resolve_local_module_symbol_fallback,
    infer_project_edit_generated_dependencies,
    remove_project_edit_unused_imports,
    repair_project_edit_duplicate_dependency_symbols,
    resolve_project_edit_standard_library_symbols,
    stabilize_project_edit_import_cycles,
)
from tech_connector.services.project_edit.source.normalization import (
    _requested_public_symbol_names,
    _requires_behavior_test,
    enforce_project_edit_explicit_cleanup,
    ensure_project_edit_requested_docstrings,
    project_edit_has_core_contract_failure,
)
from tech_connector.services.project_edit.source.patches import (
    _FORBIDDEN_EDIT_ROOT_MARKERS,
    _edit_error_for_forbidden_path,
    _edit_python_symbol_source,
    _ensure_python_from_import,
    _is_forbidden_edit_path,
    _is_self_import,
    _parse_structured_project_changes,
    _resolve_model_changes,
    build_project_edit_leaf_candidate,
    build_project_edit_multi_file_candidate,
    project_edit_preview_error_score,
)
from tech_connector.services.project_edit.source.symbols import (
    _render_ast_arguments,
    _unresolved_generated_names,
    _unresolved_generated_names_by_callable,
    apply_project_edit_missing_symbol,
    resolve_project_edit_cross_file_symbols,
    summarize_project_edit_generated_interface,
)
from tech_connector.services.project_edit.validation.candidate import _validate_candidate_changes
from tech_connector.services.project_edit.validation.effects import (
    _host_result_and_redundant_guard_issues,
    _progress_callback_contract_issues,
    _qt_progress_surface_issues,
    _requested_pre_side_effect_contract_issues,
)
from tech_connector.services.project_edit.validation.hosts import (
    _HOST_RUNTIME_MODULES,
    _RUNTIME_API_VALIDATION_CACHE,
    _bridge_query_unreal_api_contract,
    _dynamic_host_api_member_issues,
    _imported_call_api_contracts,
    _infer_explicit_runtime_api_requests,
    _invalid_runtime_api_contracts,
    _invalid_unreal_get_asset_tools_calls,
    _official_unreal_call_signature_issues,
    _official_unreal_editor_property_issues,
    _prime_runtime_api_validation_cache,
    _real_unreal_get_asset_tools_targets,
    _resolved_runtime_chain_exists,
    _runtime_api_calls_in_tree,
    _runtime_api_paths_in_tree,
    _validated_api_membership_call_chain,
)
from tech_connector.services.project_edit.validation.module_graph import (
    resolve_project_edit_failure_symbol,
    validate_project_edit_generated_module_graph,
)
from tech_connector.services.project_edit.validation.presentation import (
    _generated_docstring_contract_issues,
    _generated_docstring_is_useful,
    _incomplete_generated_type_hints,
    _sanitize_python_candidate_text,
)
from tech_connector.services.project_edit.validation.requirements import (
    _PLACEHOLDER_PUBLIC_NAMES,
    _UI_WIDGET_IDENTIFIER_STOPWORDS,
    _callable_definition_map,
    _infer_prompt_requirements,
    _missing_explicit_bool_rejections,
    _public_definition_map,
    _quality_result,
    _requested_identifier_contracts,
    _tree_uses_identifier,
)
from tech_connector.services.project_edit.validation.widgets import (
    _callable_signature_name,
    _expected_widget_accessor,
    _extract_self_chain_attr,
    _has_factory_argument_call,
    _has_launch_show_call,
    _has_main_window_entrypoint,
    _has_optional_import_guard,
    _has_top_level_import_for_module,
    _has_widget_class_surface,
    _import_targets_module,
    _imported_modules,
    _imported_name_bindings,
    _infer_signal_handler_requirements,
    _infer_ui_widget_requirements,
    _is_dunder_main_guard,
    _is_importerror_handler,
    _is_module_module_guard,
    _is_placeholder_callable,
    _is_placeholder_class,
    _is_sys_modules,
    _iter_signal_connects,
    _method_updates_widget,
    _method_uses_widget_access,
    _node_parent_map,
    _qt_widget_import_coverage,
    _unresolved_module_scope_names,
    _verified_installed_qt_symbol,
    _widget_ctor_base_name,
    _widget_ctor_is_imported,
    _widget_expected_constructors,
)

__all__ = [name for name in globals() if not name.startswith("_")]
