"""Compatibility imports for project_edit_agent_part_05. Use tech_connector.services.project_edit."""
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

from tech_connector.services.project_edit.generation.files import parse_project_edit_leaf_source
from tech_connector.services.project_edit.models import ProjectEditLeafWorkUnits, ProjectEditPlan
from tech_connector.services.project_edit.planning.context import (
    _build_explicit_active_edit_discovery,
    _indexed_symbol_source_entries,
    _path_is_within,
    _python_symbol_source_entries,
)
from tech_connector.services.project_edit.planning.manifest import _is_test_path
from tech_connector.services.project_edit.planning.work_units import (
    _ast_has_validation_failure_filter,
    _ast_references_name,
    _leaf_ranking_terms,
    _objective_requires_validation_result_collection,
    _project_edit_leaf_handoff_fingerprint,
    _select_leaf_integration_symbol,
    _select_leaf_test_anchor,
    _sha1_file,
    _unwrap_single_test_method,
    _validate_project_edit_leaf_objective_contract,
    compile_project_edit_leaf_work_units,
    project_edit_leaf_work_units_handoff,
    restore_project_edit_leaf_work_units,
)
from tech_connector.services.project_edit.proof.fixtures import (
    enforce_project_edit_requested_test_contracts,
    isolate_project_edit_generated_test_fixture,
    normalize_project_edit_async_test_lifecycle,
)
from tech_connector.services.project_edit.proof.workspace import (
    _disposable_test_commands,
    _validate_candidate_changes_in_disposable_workspace,
)
from tech_connector.services.project_edit.schemas import (
    PROJECT_EDIT_ARTIFACT_MANIFEST_SCHEMA,
    PROJECT_EDIT_CHANGE_SCHEMA,
    PROJECT_EDIT_FILE_MAP_SCHEMA,
    PROJECT_EDIT_FUNCTION_REPAIR_PLAN_SCHEMA,
    PROJECT_EDIT_INTEGRATION_CONTRACT_SCHEMA,
    PROJECT_EDIT_SYNTAX_REPAIR_SCHEMA,
)
from tech_connector.services.project_edit.source.normalization import (
    _requested_public_symbol_names,
    _requires_behavior_test,
    enforce_project_edit_explicit_cleanup,
    ensure_project_edit_requested_docstrings,
    project_edit_has_core_contract_failure,
)
from tech_connector.services.project_edit.source.patches import (
    _edit_error_for_forbidden_path,
    _edit_python_symbol_source,
    _ensure_python_from_import,
    _ensure_python_plain_import,
    _is_forbidden_edit_path,
    _is_self_import,
    _parse_structured_project_changes,
    _resolve_model_changes,
)
from tech_connector.services.project_edit.validation.hosts import _HOST_RUNTIME_MODULES
from tech_connector.services.project_edit.validation.presentation import _sanitize_python_candidate_text
from tech_connector.services.project_edit.validation.requirements import (
    _public_definition_map,
    _requested_identifier_contracts,
    _tree_uses_identifier,
)
