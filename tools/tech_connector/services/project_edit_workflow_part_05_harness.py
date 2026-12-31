"""Compatibility imports for project_edit_workflow_part_05_harness. Use tech_connector.services.project_edit."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.proof.failures import (
    _behavior_harness_production_targets,
    _repair_dropped_partial_iterable_result,
    _repair_orphaned_result_expectations,
    _repair_unrequested_exception_message_assertion,
    _runtime_deepest_frame_is_test,
)
from tech_connector.services.project_edit.repair.symbols import apply_project_edit_generated_symbol_repair
