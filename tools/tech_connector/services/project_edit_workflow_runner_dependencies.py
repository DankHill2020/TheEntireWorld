"""Shared dependencies for project-edit workflow runner phases."""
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
from typing import TYPE_CHECKING as _TYPE_CHECKING
from typing import Any, Callable

from tech_connector.models.constants import TOOLS_ROOT
from tech_connector.services.llm_router_service import (
    LLMProviderRoute,
    generate_llm_response,
    resolve_llm_provider_route,
)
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
from tech_connector.services.project_edit.planning.file_selection import (
    _enrich_manifest_with_explicit_declarations,
    _explicit_dotted_module_requests,
    _fallback_requested_file_manifest,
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
from tech_connector.services.project_edit.readiness import ProjectEditWorkflowResult
from tech_connector.services.project_edit.repair.delegation import (
    _explicit_cross_file_delegation_spec,
    _repair_explicit_cross_file_delegation,
    _repair_explicit_cross_file_delegation_harness,
)
from tech_connector.services.project_edit.repair.qt_bindings import (
    _available_qt_binding,
    _ensure_qt_test_application,
    _repair_screen_overlay_capture_order,
    _repair_verified_qt_runtime_api,
)
from tech_connector.services.project_edit.workflow.checkpoints import (
    _candidate_checkpoint_fingerprint,
    _checkpoint_hash,
    _clear_workflow_checkpoint,
    _load_workflow_checkpoint,
    _load_workflow_checkpoint_state,
    _save_workflow_checkpoint,
    _validation_finding_map,
)
from tech_connector.services.project_edit.workflow.model_requests import (
    _causal_repair_escalation_model,
    _causal_repair_reasoning_model,
    _compact_callable_repair_model,
    _focused_repair_model,
    _generation_task_model,
    _query_stage,
    _small_owner_reasoning_model,
    _strong_task_model,
)
from tech_connector.services.project_edit.workflow.review import (
    _build_final_requirement_review_stage,
    _clean_final_review_requirement_ids,
    _deterministically_proven_quality_requirement_ids,
    _final_requirement_review_batches,
    _generated_files_for_requirements,
    _parse_final_requirement_review,
    _production_evidence_candidate_is_admissible,
    _requirement_ledger_needs_semantic_review,
    _requirement_source_hash,
    _resolve_structurally_sectioned_module_requirements,
    _semantic_requirement_ledger,
)

if _TYPE_CHECKING:
    from .project_edit.workflow.execution_dependencies import *


def __getattr__(name: str):
    """Planning and plan-only requests can skip the execution and repair imports."""
    if name.startswith("__") and name != "__all__":
        raise AttributeError(name)
    from .project_edit.workflow import execution_dependencies

    if name == "__all__":
        return [key for key in __dir__() if not key.startswith("_")]
    return getattr(execution_dependencies, name)


def __dir__():
    from .project_edit.workflow import execution_dependencies

    return sorted(set(globals()) | set(execution_dependencies.__all__))
