"""Compatibility imports for project_edit_workflow_part_01. Use tech_connector.services.project_edit."""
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
from tech_connector.services.project_edit.planning.integrations import (
    build_project_edit_integration_contract_stage,
    complete_project_edit_integration_contract_response,
)
from tech_connector.services.project_edit.planning.manifest import (
    build_project_edit_artifact_manifest_stage,
    parse_project_edit_artifact_manifest,
)
from tech_connector.services.project_edit.planning.ownership import build_deterministic_project_edit_chunk_plan
from tech_connector.services.project_edit.planning.requirements import extract_project_edit_artifact_requirements
from tech_connector.services.project_edit.planning.stages import model_for_project_edit_stage
from tech_connector.services.project_edit.preview import preview_project_edit_agent_response
from tech_connector.services.project_edit.proof.fixtures import (
    _remove_unrequested_failure_tests,
    enforce_project_edit_requested_test_contracts,
)
from tech_connector.services.project_edit.readiness import ProjectEditWorkflowResult
from tech_connector.services.project_edit.repair.imports import (
    _hoist_generated_test_project_imports,
    _remove_generated_self_imports,
    _remove_shadowed_and_duplicate_generated_imports,
    _repair_invalid_patch_targets,
    _repair_proven_import_surface,
    _repair_unrequested_frozen_dataclass,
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
from tech_connector.services.project_edit.repair.symbols import (
    apply_project_edit_generated_class_repair,
    apply_project_edit_generated_class_set_repair,
    apply_project_edit_generated_symbol_repair,
)
from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python
from tech_connector.services.project_edit.source.imports import (
    remove_project_edit_unused_imports,
    repair_project_edit_duplicate_dependency_symbols,
    resolve_project_edit_standard_library_symbols,
)
from tech_connector.services.project_edit.source.normalization import (
    _enforce_manifest_symbol_owners,
    _explicit_prompt_symbol_owners,
    _qualified_reference_member_symbols,
    _remove_foreign_manifest_symbols,
    ensure_project_edit_requested_docstrings,
)
from tech_connector.services.project_edit.source.patches import build_project_edit_multi_file_candidate
from tech_connector.services.project_edit.source.symbols import (
    apply_project_edit_missing_symbol,
    resolve_project_edit_cross_file_symbols,
)
from tech_connector.services.project_edit.workflow.checkpoints import (
    WORKFLOW_CHECKPOINT_VALIDATOR_VERSION,
    _candidate_checkpoint_fingerprint,
    _checkpoint_hash,
    _clear_workflow_checkpoint,
    _generated_symbol_fingerprints,
    _stable_validation_finding,
    _untouched_repair_regressions,
    _validation_finding_map,
    _workflow_checkpoint_path,
)
