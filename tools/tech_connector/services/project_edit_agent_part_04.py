"""Compatibility imports for project_edit_agent_part_04. Use tech_connector.services.project_edit."""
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

from tech_connector.services.file_scope_requirement_service import is_file_scope_requirement
from tech_connector.services.project_edit.generation.files import (
    build_project_edit_file_generation_stages,
    parse_project_edit_generated_file,
)
from tech_connector.services.project_edit.models import ProjectEditPlan, ProjectEditPromptStage
from tech_connector.services.project_edit.planning.chunks import _chunk_manifest_declarations
from tech_connector.services.project_edit.planning.integrations import (
    _project_edit_protocol_term_present,
    _required_project_edit_protocol_terms,
)
from tech_connector.services.project_edit.planning.manifest import (
    _artifact_manifest_item_is_test,
    _is_test_path,
    _reconcile_existing_explicit_symbols,
    parse_project_edit_artifact_manifest,
)
from tech_connector.services.project_edit.planning.ownership import build_deterministic_project_edit_chunk_plan
from tech_connector.services.project_edit.planning.requirements import (
    _infer_unnamed_requested_function_name,
    _infer_unnamed_requested_function_signature,
    _select_artifact_requirement_owner,
)
from tech_connector.services.project_edit.repair.symbols import (
    apply_project_edit_generated_class_repair,
    apply_project_edit_generated_class_set_repair,
    apply_project_edit_generated_symbol_repair,
)
from tech_connector.services.project_edit.schemas import (
    PROJECT_EDIT_ARTIFACT_MANIFEST_SCHEMA,
    PROJECT_EDIT_CHANGE_SCHEMA,
    PROJECT_EDIT_FILE_MAP_SCHEMA,
    PROJECT_EDIT_FUNCTION_REPAIR_PLAN_SCHEMA,
    PROJECT_EDIT_INTEGRATION_CONTRACT_SCHEMA,
    PROJECT_EDIT_SYNTAX_REPAIR_SCHEMA,
)
from tech_connector.services.project_edit.source.formatting import _format_generated_long_statements
from tech_connector.services.project_edit.source.imports import (
    _generated_module_import_side_effects,
    _import_specs,
    _local_module_exports,
    _local_module_path,
    _remove_generated_top_level_await,
    _remove_generated_top_level_calls,
    _remove_redundant_generated_initializers,
    _resolve_import_spec,
    _resolve_local_module_symbol_fallback,
    resolve_project_edit_standard_library_symbols,
)
from tech_connector.services.project_edit.source.patches import _edit_python_symbol_source
from tech_connector.services.project_edit.source.symbols import (
    _unresolved_generated_names,
    resolve_project_edit_cross_file_symbols,
)
from tech_connector.services.project_edit.validation.hosts import _HOST_RUNTIME_MODULES
from tech_connector.services.project_edit.validation.module_graph import (
    resolve_project_edit_failure_symbol,
    validate_project_edit_generated_module_graph,
)
from tech_connector.services.project_edit.validation.requirements import (
    _callable_definition_map,
    _tree_uses_identifier,
)
from tech_connector.services.project_edit.validation.widgets import (
    _is_placeholder_callable,
    _verified_installed_qt_symbol,
)
