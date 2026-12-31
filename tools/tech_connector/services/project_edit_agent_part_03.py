"""Compatibility imports for project_edit_agent_part_03. Use tech_connector.services.project_edit."""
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

from tech_connector.services.project_edit.repair.prompts import build_project_edit_function_repair_contract
from tech_connector.services.project_edit.schemas import (
    PROJECT_EDIT_ARTIFACT_MANIFEST_SCHEMA,
    PROJECT_EDIT_CHANGE_SCHEMA,
    PROJECT_EDIT_FILE_MAP_SCHEMA,
    PROJECT_EDIT_FUNCTION_REPAIR_PLAN_SCHEMA,
    PROJECT_EDIT_INTEGRATION_CONTRACT_SCHEMA,
    PROJECT_EDIT_SYNTAX_REPAIR_SCHEMA,
)
from tech_connector.services.project_edit.source.imports import (
    _existing_module_path,
    _import_specs,
    _local_module_exports,
    _local_module_path,
    _qualify_sibling_package_imports,
    _repair_local_module_fallback_imports,
    _resolve_local_module_symbol_fallback,
    infer_project_edit_generated_dependencies,
    resolve_project_edit_standard_library_symbols,
)
from tech_connector.services.project_edit.source.symbols import (
    _unresolved_generated_names,
    _unresolved_generated_names_by_callable,
    apply_project_edit_missing_symbol,
    resolve_project_edit_cross_file_symbols,
    summarize_project_edit_generated_interface,
)
from tech_connector.services.project_edit.validation.effects import (
    _host_result_and_redundant_guard_issues,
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
    _official_unreal_call_signature_issues,
    _official_unreal_editor_property_issues,
    _prime_runtime_api_validation_cache,
    _resolved_runtime_chain_exists,
    _runtime_api_paths_in_tree,
)
from tech_connector.services.project_edit.validation.presentation import (
    _generated_docstring_contract_issues,
    _generated_docstring_is_useful,
    _generated_source_presentation_issues,
    _incomplete_generated_type_hints,
    _sanitize_python_candidate_text,
)
from tech_connector.services.project_edit.validation.requirements import (
    _callable_definition_map,
    _missing_explicit_bool_rejections,
    _public_definition_map,
    _quality_result,
    _requested_identifier_contracts,
    _tree_uses_identifier,
)
from tech_connector.services.project_edit.validation.widgets import _verified_installed_qt_symbol
