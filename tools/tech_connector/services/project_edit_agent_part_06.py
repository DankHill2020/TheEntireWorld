"""Compatibility imports for project_edit_agent_part_06. Use tech_connector.services.project_edit."""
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
import tempfile
import textwrap
import time
import tokenize
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.project_edit.apply import (
    _apply_resolved_project_changes,
    _change_staleness_error,
    _rollback_written_changes,
    _validate_changes,
    _write_text_atomically,
    apply_project_edit_agent_response,
    apply_reviewed_project_changes,
    validate_project_edit_paths,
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
from tech_connector.services.project_edit.planning.context import (
    _build_explicit_active_edit_discovery,
    _build_project_edit_intelligence_packet,
    _fallback_project_edit_discovery,
    _generated_artifact_project_discovery,
    _lightweight_project_edit_intelligence_packet,
    _project_edit_needs_deep_intelligence,
    _render_project_edit_intelligence_packet,
    build_code_agent_adaptive_plan,
    render_code_agent_adaptive_plan,
    render_code_agent_expert_context,
)
from tech_connector.services.project_edit.planning.manifest import (
    _is_test_path,
    _project_edit_requests_new_artifact_plan,
)
from tech_connector.services.project_edit.planning.stages import (
    _compact_indexed_import_context,
    _project_edit_requires_patch,
)
from tech_connector.services.project_edit.planning.work_units import (
    _leaf_ranking_terms,
    _objective_requires_validation_result_collection,
    _stage,
    _trim_text,
    build_project_edit_leaf_stage,
    build_project_edit_plan_from_leaf_work_units,
)
from tech_connector.services.project_edit.preview import (
    _line_delta,
    preview_project_edit_agent_response,
    render_project_edit_agent_report,
)
from tech_connector.services.project_edit.proof.workspace import _validate_candidate_changes_in_disposable_workspace
from tech_connector.services.project_edit.schemas import (
    PROJECT_EDIT_ARTIFACT_MANIFEST_SCHEMA,
    PROJECT_EDIT_CHANGE_SCHEMA,
    PROJECT_EDIT_FILE_MAP_SCHEMA,
    PROJECT_EDIT_FUNCTION_REPAIR_PLAN_SCHEMA,
    PROJECT_EDIT_INTEGRATION_CONTRACT_SCHEMA,
    PROJECT_EDIT_SYNTAX_REPAIR_SCHEMA,
)
from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python
from tech_connector.services.project_edit.source.imports import _import_specs, _resolve_import_spec
from tech_connector.services.project_edit.source.normalization import (
    _requested_public_symbol_names,
    _requires_behavior_test,
    ensure_project_edit_requested_docstrings,
)
from tech_connector.services.project_edit.source.patches import (
    _edit_error_for_forbidden_path,
    _is_forbidden_edit_path,
    _is_self_import,
    _resolve_model_changes,
)
from tech_connector.services.project_edit.source.symbols import (
    _unresolved_generated_names,
    _unresolved_generated_names_by_callable,
)
from tech_connector.services.project_edit.validation.candidate import (
    _request_requires_concrete_public_annotations,
    _validate_candidate_changes,
)
from tech_connector.services.project_edit.validation.effects import (
    _host_result_and_redundant_guard_issues,
    _progress_callback_contract_issues,
    _qt_progress_surface_issues,
    _requested_pre_side_effect_contract_issues,
)
from tech_connector.services.project_edit.validation.hosts import (
    _HOST_RUNTIME_MODULES,
    _RUNTIME_API_VALIDATION_CACHE,
    _dynamic_host_api_member_issues,
    _imported_call_api_contracts,
    _infer_explicit_runtime_api_requests,
    _invalid_runtime_api_contracts,
    _official_unreal_call_signature_issues,
    _official_unreal_editor_property_issues,
    _prime_runtime_api_validation_cache,
    _resolved_runtime_chain_exists,
    _runtime_api_calls_in_tree,
    _runtime_api_paths_in_tree,
)
from tech_connector.services.project_edit.validation.presentation import (
    _generated_docstring_contract_issues,
    _generated_source_presentation_issues,
    _incomplete_generated_type_hints,
    _sanitize_python_candidate_text,
)
from tech_connector.services.project_edit.validation.requirements import (
    _PLACEHOLDER_PUBLIC_NAMES,
    _callable_definition_map,
    _infer_prompt_requirements,
    _missing_explicit_bool_rejections,
    _public_definition_map,
    _quality_result,
    _requested_identifier_contracts,
    _tree_uses_identifier,
)
from tech_connector.services.project_edit.validation.widgets import (
    _expected_widget_accessor,
    _has_factory_argument_call,
    _has_main_window_entrypoint,
    _has_optional_import_guard,
    _has_widget_class_surface,
    _imported_modules,
    _imported_name_bindings,
    _infer_signal_handler_requirements,
    _infer_ui_widget_requirements,
    _is_placeholder_callable,
    _is_placeholder_class,
    _iter_signal_connects,
    _method_updates_widget,
    _method_uses_widget_access,
    _qt_widget_import_coverage,
    _unresolved_module_scope_names,
    _widget_ctor_base_name,
    _widget_ctor_is_imported,
    _widget_expected_constructors,
)
from tech_connector.services.requirement_runtime_text_service import requires_structured_return_field
