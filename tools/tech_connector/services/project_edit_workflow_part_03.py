"""Compatibility imports for project_edit_workflow_part_03. Use tech_connector.services.project_edit."""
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
from tech_connector.services.project_edit.proof.fixtures import enforce_project_edit_requested_test_contracts
from tech_connector.services.project_edit.repair.contracts import (
    _repair_command_result_envelope_contract,
    _repair_explicit_path_policy_semantics,
    _repair_image_cache_contract,
    _repair_priority_job_queue_contract,
)
from tech_connector.services.project_edit.repair.delegation import (
    _explicit_cross_file_delegation_spec,
    _repair_explicit_cross_file_delegation,
    _repair_explicit_cross_file_delegation_harness,
)
from tech_connector.services.project_edit.repair.hosts import (
    _repair_asset_operation_pipeline_contract,
    _repair_authoritative_unreal_call_signatures,
    _repair_ephemeral_missing_host_import,
    _repair_host_result_contracts,
    _repair_official_unreal_editor_property_names,
    _repair_official_unreal_enum_members,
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
from tech_connector.services.project_edit.repair.qt_workers import (
    _repair_cross_thread_callback_routing,
    _repair_entry_point_owner_reference,
    _repair_include_state_checkbox_consumption,
    _repair_integer_progress_contracts,
    _repair_local_qt_signal_scaffolding,
    _repair_misplaced_ui_attribute_reconstruction,
    _repair_nested_worker_operation_protocol,
    _repair_qt_worker_progress_injection,
    _repair_unretained_worker_dispatch,
    _repair_worker_constructor_progress_routing,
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
from tech_connector.services.project_edit.validation.presentation import _generated_docstring_is_useful
from tech_connector.services.project_edit_workflow_cross_file_repair import (
    _repair_missing_cross_file_imports,
    _repair_unreferenced_private_helpers,
    _repair_verified_qt_worker_integration,
)
from tech_connector.services.project_edit_workflow_worker_repairs import (
    _repair_required_finally_cleanup,
    _repair_unreachable_delegated_launcher,
    _repair_unresolved_signal_connections,
)
