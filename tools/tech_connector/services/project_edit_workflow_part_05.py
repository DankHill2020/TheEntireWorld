"""Compatibility imports for project_edit_workflow_part_05. Use tech_connector.services.project_edit."""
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
from tech_connector.services.project_edit.proof.failures import (
    _behavior_harness_production_targets,
    _repair_dropped_partial_iterable_result,
    _repair_orphaned_result_expectations,
    _repair_unrequested_exception_message_assertion,
    _runtime_deepest_frame_is_test,
)
from tech_connector.services.project_edit.proof.fixture_repairs import (
    _repair_ephemeral_cache_contract_tests,
    _repair_ephemeral_consumer_patch_targets,
    _repair_ephemeral_expected_exception_types,
    _repair_ephemeral_invalid_combo_choices,
    _repair_ephemeral_runtime_fixture_contracts,
    _repair_ephemeral_semantic_progress_proofs,
)
from tech_connector.services.project_edit.proof.fixtures import enforce_project_edit_requested_test_contracts
from tech_connector.services.project_edit.repair.guards import (
    _repair_casefold_seen_sets,
    _repair_explicit_bool_rejections,
    _repair_pre_mutation_rejection_guards,
    _repair_reached_limit_off_by_one,
    _repair_unnecessary_terminating_else_branches,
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
from tech_connector.services.project_edit.repair.records import (
    _repair_contract_proven_mapping_assignment_keys,
    _repair_normalized_literal_mapping_keys,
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
    _repair_missing_synchronization_boundaries,
    _repair_monotonic_clear_counter,
    _repair_nested_non_reentrant_locks,
    _repair_shared_ttl_recency_index,
)
from tech_connector.services.project_edit.repair.targets import (
    _module_timeout_repair_targets,
    _runtime_test_production_repair_targets,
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
from tech_connector.services.project_edit_workflow_runtime_repair import _repair_recursive_mapping_contracts
