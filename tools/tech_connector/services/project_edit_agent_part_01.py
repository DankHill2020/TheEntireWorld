"""Compatibility imports for project_edit_agent_part_01. Use tech_connector.services.project_edit."""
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

from tech_connector.services.project_edit.generation.chunks import (
    _build_owner_reasoning_checklist,
    assemble_project_edit_generated_chunks,
    build_project_edit_artifact_chunk_stages,
    parse_project_edit_generated_chunk,
)
from tech_connector.services.project_edit.generation.files import (
    build_project_edit_artifact_file_stages,
    build_project_edit_missing_symbol_stage,
)
from tech_connector.services.project_edit.models import (
    ProjectEditApplyResult,
    ProjectEditLeafWorkUnits,
    ProjectEditPlan,
    ProjectEditPromptStage,
)
from tech_connector.services.project_edit.planning.chunks import (
    _chunk_manifest_declarations,
    build_project_edit_chunk_plan_stage,
    build_user_visible_implementation_plan,
    parse_project_edit_chunk_plan,
)
from tech_connector.services.project_edit.planning.context import (
    _build_project_edit_intelligence_packet,
    _fallback_project_edit_discovery,
    _generated_artifact_project_discovery,
    _lightweight_project_edit_intelligence_packet,
    _project_edit_needs_deep_intelligence,
    _render_project_edit_intelligence_packet,
    build_code_agent_adaptive_plan,
    render_code_agent_adaptive_plan,
    render_code_agent_expert_context,
)
from tech_connector.services.project_edit.planning.integrations import (
    _project_edit_protocol_term_present,
    _required_project_edit_protocol_terms,
    build_project_edit_integration_contract_stage,
    complete_project_edit_integration_contract_response,
    validate_project_edit_integration_contract_response,
)
from tech_connector.services.project_edit.planning.manifest import (
    build_project_edit_file_map_stage,
    compose_project_edit_incremental_manifest_response,
)
from tech_connector.services.project_edit.planning.requirements import (
    _project_edit_requirement_scope,
    _select_artifact_requirement_owner,
    _split_top_level_requirement_list,
    build_project_edit_requirement_coverage,
    extract_project_edit_artifact_requirements,
    project_edit_artifact_architecture_requires_coder,
    project_edit_file_worker_model_override,
    project_edit_file_worker_profile,
    render_project_edit_artifact_architecture,
)
from tech_connector.services.project_edit.schemas import (
    PROJECT_EDIT_ARTIFACT_MANIFEST_SCHEMA,
    PROJECT_EDIT_CHANGE_SCHEMA,
    PROJECT_EDIT_FILE_MAP_SCHEMA,
    PROJECT_EDIT_FUNCTION_REPAIR_PLAN_SCHEMA,
    PROJECT_EDIT_INTEGRATION_CONTRACT_SCHEMA,
    PROJECT_EDIT_SYNTAX_REPAIR_SCHEMA,
)
from tech_connector.services.project_edit.source.imports import _remove_generated_top_level_await
from tech_connector.services.project_edit_requirement_semantics import is_project_edit_quality_requirement
