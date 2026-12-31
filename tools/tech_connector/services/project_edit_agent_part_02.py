"""Compatibility imports for project_edit_agent_part_02. Use tech_connector.services.project_edit."""
from __future__ import annotations

import ast
import builtins
import hashlib
import importlib.util
import inspect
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

from tech_connector.services.project_edit.models import (
    ProjectEditLeafWorkUnits,
    ProjectEditPlan,
    ProjectEditPromptStage,
)
from tech_connector.services.project_edit.planning.manifest import (
    _project_edit_requests_new_artifact_plan,
    build_project_edit_artifact_manifest_stage,
)
from tech_connector.services.project_edit.planning.requirements import extract_project_edit_artifact_requirements
from tech_connector.services.project_edit.planning.stages import (
    _compact_indexed_import_context,
    _project_edit_requires_patch,
    model_for_project_edit_stage,
    project_edit_plan_fingerprint,
    validate_project_edit_plan_output,
)
from tech_connector.services.project_edit.repair.prompts import (
    build_project_edit_class_repair_stage,
    build_project_edit_class_set_repair_stage,
    build_project_edit_cross_file_failure_notes,
    build_project_edit_function_repair_plan_stage,
    build_project_edit_function_repair_stage,
    parse_project_edit_function_repair_plan,
    project_edit_validation_failure_signature,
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
from tech_connector.services.project_edit.source.formatting import (
    _format_generated_docstring_layout,
    _format_generated_function_signatures,
    _format_generated_long_call_prefixes,
    _format_generated_long_constant_mappings,
    _format_generated_long_signature_annotations,
    _format_generated_long_statements,
    _render_generated_dict,
    _split_python_parameters,
    format_project_edit_generated_python,
)
from tech_connector.services.project_edit.source.imports import (
    _generated_module_import_side_effects,
    _remove_generated_top_level_calls,
    _remove_redundant_generated_initializers,
    remove_project_edit_unused_imports,
    repair_project_edit_duplicate_dependency_symbols,
    stabilize_project_edit_import_cycles,
)
from tech_connector.services.project_edit.source.patches import (
    _FORBIDDEN_EDIT_ROOT_MARKERS,
    _edit_error_for_forbidden_path,
    _edit_python_symbol_source,
    _is_forbidden_edit_path,
    _parse_structured_project_changes,
    build_project_edit_leaf_candidate,
    build_project_edit_multi_file_candidate,
    project_edit_preview_error_score,
)
from tech_connector.services.project_edit.source.symbols import (
    _render_ast_arguments,
    summarize_project_edit_generated_interface,
)
from tech_connector.services.project_edit.validation.effects import _progress_callback_contract_issues
from tech_connector.services.project_edit.validation.hosts import (
    _HOST_RUNTIME_MODULES,
    _infer_explicit_runtime_api_requests,
    _invalid_unreal_get_asset_tools_calls,
    _real_unreal_get_asset_tools_targets,
    _runtime_api_calls_in_tree,
    _runtime_api_paths_in_tree,
    _validated_api_membership_call_chain,
)
from tech_connector.services.project_edit.validation.requirements import (
    _PLACEHOLDER_PUBLIC_NAMES,
    _UI_WIDGET_IDENTIFIER_STOPWORDS,
    _infer_prompt_requirements,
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
    _widget_ctor_base_name,
    _widget_ctor_is_imported,
    _widget_expected_constructors,
)
