"""Compatibility imports for project_edit_workflow_part_11. Use tech_connector.services.project_edit."""
from __future__ import annotations

import ast
import re

from tech_connector.services.project_edit.repair.command_registry import (
    _COMMAND_REGISTRY_DIAGNOSTIC,
    _command_registry_class,
    _ensure_threading_import,
    _repair_ephemeral_command_registry_contract_tests,
    _repair_ephemeral_mock_call_reference,
    _repair_explicit_command_registry_contract,
    _repair_shared_command_registry,
)
