"""Compatibility imports for project_edit_workflow_part_07. Use tech_connector.services.project_edit."""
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
from tech_connector.services.project_edit.proof.audit import (
    _apply_ephemeral_harness_repairs,
    _build_ephemeral_harness_audit_stage,
    _ensure_ephemeral_behavior_bindings,
    _parse_ephemeral_harness_audit,
    _repair_ephemeral_indirect_owner_invocations,
)
from tech_connector.services.project_edit.proof.call_graph import (
    _ephemeral_harness_call_graph_errors,
    _repair_ephemeral_harness_call_graph,
)
from tech_connector.services.project_edit.proof.fixture_repairs import _EPHEMERAL_HOST_RUNTIME_MODULES
from tech_connector.services.project_edit.proof.fixtures import enforce_project_edit_requested_test_contracts
from tech_connector.services.project_edit.proof.requirements import _ephemeral_behavior_bindings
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
from tech_connector.services.project_edit.repair.targets import _focused_repair_quality_errors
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
from tech_connector.services.project_edit.validation.requirements import (
    _describe_top_level_symbols,
    _manifest_symbol_name,
    _requested_immutable_record_errors,
    _requested_public_constructor_errors,
    _source_defines_symbol,
)
from tech_connector.services.project_edit.workflow.checkpoints import _checkpoint_hash
from tech_connector.services.project_edit.workflow.review import (
    _clean_final_review_requirement_ids,
    _deterministically_proven_quality_requirement_ids,
    _generated_files_for_requirements,
    _parse_final_requirement_review,
    _production_evidence_candidate_is_admissible,
    _requirement_owner_paths,
    _requirement_source_hash,
    _semantic_requirement_ledger,
)
