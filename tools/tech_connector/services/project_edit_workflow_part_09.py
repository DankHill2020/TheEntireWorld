"""Compatibility imports for project_edit_workflow_part_09. Use tech_connector.services.project_edit."""
from __future__ import annotations

import ast
import copy
import importlib.util
import itertools
import json
import re
import tempfile
import textwrap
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
from tech_connector.services.project_edit.planning.file_selection import (
    _enrich_manifest_with_explicit_declarations,
    _explicit_dotted_module_requests,
    _explicit_path_requested_file_manifest,
    _fallback_requested_file_manifest,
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
from tech_connector.services.project_edit.repair.collections import (
    _repair_contract_proven_order_operations,
    _repair_cross_collection_removal_polarity,
    _repair_verification_defensive_copy_proof,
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
from tech_connector.services.project_edit.repair.runtime_diagnosis import _runtime_assertion_causal_owner_targets
from tech_connector.services.project_edit.repair.symbols import (
    apply_project_edit_generated_class_repair,
    apply_project_edit_generated_class_set_repair,
    apply_project_edit_generated_symbol_repair,
)
from tech_connector.services.project_edit.repair.transactions import (
    _callable_behavior_fingerprint,
    _preserve_callable_docstring,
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
    WORKFLOW_CHECKPOINT_VALIDATOR_VERSION,
    _checkpoint_hash,
    _checkpoint_payload_is_reusable,
    _checkpoint_provenance,
    _load_workflow_checkpoint,
    _load_workflow_checkpoint_state,
    _save_workflow_checkpoint,
    _workflow_checkpoint_path,
)
from tech_connector.services.project_edit.workflow.model_requests import (
    _causal_repair_escalation_model,
    _causal_repair_reasoning_model,
    _compact_callable_repair_model,
    _small_owner_reasoning_model,
    _strong_task_model,
)
from tech_connector.services.project_edit.workflow.review import (
    _requirement_ledger_needs_semantic_review,
    _resolve_structurally_sectioned_module_requirements,
)
