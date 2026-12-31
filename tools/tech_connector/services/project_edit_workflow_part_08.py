"""Compatibility imports for project_edit_workflow_part_08. Use tech_connector.services.project_edit."""
from __future__ import annotations

import ast
import copy
import importlib.util
import itertools
import json
import os
import re
import socket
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
from tech_connector.services.project_edit.proof.fixtures import enforce_project_edit_requested_test_contracts
from tech_connector.services.project_edit.proof.runtime_repairs import (
    _repair_called_approved_property,
    _repair_insufficient_fake_clock_advance,
    _repair_stale_boolean_existence_assertion,
    _repair_stale_longest_prefix_expectation,
    _repair_uninvoked_mock_callback,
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
from tech_connector.services.project_edit.repair.runtime_diagnosis import (
    _build_runtime_snapshot_repair_stage,
    _parse_runtime_snapshot_repair_analysis,
    _production_callables_exercised_by_tests,
    _runtime_assertion_causal_owner_targets,
)
from tech_connector.services.project_edit.repair.symbols import (
    apply_project_edit_generated_class_repair,
    apply_project_edit_generated_class_set_repair,
    apply_project_edit_generated_symbol_repair,
)
from tech_connector.services.project_edit.repair.syntax import (
    _apply_syntax_region_repair,
    _build_syntax_region_repair_stage,
)
from tech_connector.services.project_edit.repair.targets import (
    _behavioral_owner_repair_targets,
    _build_behavioral_owner_resolution_stage,
    _callable_failure_evidence,
    _compact_validation_error_summary,
    _contract_error_is_owned_by_other_callable,
    _parse_behavioral_owner_resolution,
)
from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python
from tech_connector.services.project_edit.source.imports import (
    remove_project_edit_unused_imports,
    repair_project_edit_duplicate_dependency_symbols,
    resolve_project_edit_standard_library_symbols,
)
from tech_connector.services.project_edit.source.normalization import ensure_project_edit_requested_docstrings
from tech_connector.services.project_edit.source.patches import build_project_edit_multi_file_candidate
from tech_connector.services.project_edit.source.symbols import (
    apply_project_edit_missing_symbol,
    resolve_project_edit_cross_file_symbols,
)
from tech_connector.services.project_edit.workflow.checkpoints import _checkpoint_hash
from tech_connector.services.project_edit.workflow.model_requests import (
    _REPAIR_FAILURE_HISTORY,
    _compact_callable_repair_model,
    _complex_local_repair_model,
    _disable_local_thinking_for_code_repair,
    _focused_repair_model,
    _generation_task_model,
    _manager_local_fallback_model,
    _query_stage,
    _repair_no_progress_seconds,
    _repair_stage_timeout,
    _resident_local_context,
    _strong_task_model,
)
