"""Compatibility imports for project_edit_workflow_part_06. Use tech_connector.services.project_edit."""
from __future__ import annotations

import ast
import copy
import importlib.util
import itertools
import json
import re
import sys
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
    build_project_edit_artifact_manifest_stage,
    parse_project_edit_artifact_manifest,
)
from tech_connector.services.project_edit.planning.ownership import build_deterministic_project_edit_chunk_plan
from tech_connector.services.project_edit.planning.requirements import extract_project_edit_artifact_requirements
from tech_connector.services.project_edit.planning.stages import model_for_project_edit_stage
from tech_connector.services.project_edit.preview import preview_project_edit_agent_response
from tech_connector.services.project_edit.proof.authoring import (
    _MULTI_MODULE_FUNCTION_PROOF_PROMPT,
    _SIMPLE_MODULE_FUNCTION_PROOF_PROMPT,
    _build_ephemeral_behavior_harness_stage,
    _build_ephemeral_behavior_harness_stage_legacy,
    _compact_ephemeral_behavior_rows_for_prompt,
    _is_simple_module_function_proof,
    _merge_ephemeral_harness_sources,
)
from tech_connector.services.project_edit.proof.contracts import _ephemeral_harness_behavior_contract_errors
from tech_connector.services.project_edit.proof.fixture_repairs import (
    _EPHEMERAL_HOST_RUNTIME_MODULES,
    _repair_ephemeral_numeric_callable_fixtures,
    _repair_unapproved_ephemeral_rejections,
)
from tech_connector.services.project_edit.proof.fixtures import (
    _repair_unbound_host_test_binding,
    _repair_undefined_test_mock_bindings,
    _repair_unused_test_bindings,
    enforce_project_edit_requested_test_contracts,
)
from tech_connector.services.project_edit.proof.literal_repairs import (
    _repair_ephemeral_literal_oracles,
    _repair_ephemeral_literal_oracles_existing,
    _repair_literal_fbx_handoff_test,
)
from tech_connector.services.project_edit.proof.parsing import (
    _bind_disposable_module_aliases,
    _format_ephemeral_behavior_binding_assignment,
    _parse_ephemeral_behavior_harness,
)
from tech_connector.services.project_edit.proof.requirements import (
    _approved_behavior_contract_rows,
    _bounded_append_oracle_errors,
    _duplicate_status_field,
    _ephemeral_behavior_bindings,
    _expanded_ephemeral_behavior_rows,
    _is_historical_failure_context,
    _is_nonbehavioral_scope_clause,
    _is_pure_harness_quality_clause,
    _literal_handoff_proof_errors,
    _propagated_cycle_exception_types,
    _runtime_behavior_contract_targets,
)
from tech_connector.services.project_edit.repair.ownership import (
    _augment_callable_targets_from_validation_causes,
    _repair_locked_dependency_method_ownership,
    _repair_locked_undeclared_public_methods,
    _repair_required_worker_finished_cleanup,
    _ui_wiring_owner_repair_target,
)
from tech_connector.services.project_edit.repair.persistence import (
    _repair_explicit_atomic_json_save,
    _repair_explicit_preferences_manager_tests,
    _repair_invalid_json_load_test,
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
from tech_connector.services.project_edit.repair.symbols import (
    apply_project_edit_generated_class_repair,
    apply_project_edit_generated_class_set_repair,
    apply_project_edit_generated_symbol_repair,
)
from tech_connector.services.project_edit.repair.targets import (
    _callable_repair_targets,
    _runtime_expected_error_test_targets,
    _runtime_failing_test_targets,
    _runtime_failure_target_batches,
)
from tech_connector.services.project_edit.repair.transactions import (
    _monotonic_repair_rejections,
    _repair_phase_validation_errors,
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
from tech_connector.services.project_edit.workflow.checkpoints import (
    _stable_validation_finding,
    _untouched_repair_regressions,
    _validation_finding_map,
)
from tech_connector.services.project_edit.workflow.review import (
    _build_final_requirement_review_stage,
    _final_requirement_review_batches,
)
