"""Compatibility imports for project_edit_workflow_part_04. Use tech_connector.services.project_edit."""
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
from tech_connector.services.project_edit.proof.fixture_repairs import (
    _repair_ephemeral_host_and_status_assertions,
    _repair_ephemeral_mocked_production_methods,
    _repair_ephemeral_progress_recorders,
    _repair_ephemeral_unused_fixture_assignments,
)
from tech_connector.services.project_edit.proof.fixtures import enforce_project_edit_requested_test_contracts
from tech_connector.services.project_edit.repair.boundaries import _repair_explicit_boundary_contracts
from tech_connector.services.project_edit.repair.prompts import (
    build_project_edit_class_repair_stage,
    build_project_edit_class_set_repair_stage,
    build_project_edit_function_repair_contract,
    build_project_edit_function_repair_plan_stage,
    build_project_edit_function_repair_stage,
    parse_project_edit_function_repair_plan,
    project_edit_validation_failure_signature,
)
from tech_connector.services.project_edit.repair.qt_lifecycle import (
    _dedupe_constructor_signal_connections,
    _repair_initial_progress_boundary,
    _repair_qt_worker_lifecycle_ownership,
    _repair_unreachable_qt_handler_routing,
    _repair_worker_terminal_release,
)
from tech_connector.services.project_edit.repair.qt_workers import _repair_qt_result_consumer_contract
from tech_connector.services.project_edit.repair.quality import _repair_inferred_collection_type_hints
from tech_connector.services.project_edit.repair.records import (
    _repair_mapping_record_attribute_access,
    _repair_missing_path_state,
    _repair_omitted_selective_states,
    _repair_path_union_shape_contracts,
    _repair_raw_entry_manifest_name,
    _repair_scalar_name_result_access,
    _repair_selective_record_append,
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
from tech_connector.services.project_edit.source.normalization import ensure_project_edit_requested_docstrings
from tech_connector.services.project_edit.source.patches import build_project_edit_multi_file_candidate
from tech_connector.services.project_edit.source.symbols import (
    apply_project_edit_missing_symbol,
    resolve_project_edit_cross_file_symbols,
)
