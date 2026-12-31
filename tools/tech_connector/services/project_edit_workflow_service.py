"""Project edit workflow API. Keep basic imports independent of execution and repair."""
from __future__ import annotations

from typing import TYPE_CHECKING as _TYPE_CHECKING

from tech_connector.services.project_edit.models import (
    ProjectEditApplyResult,
    ProjectEditPlan,
    ProjectEditPromptStage,
    StatusCallback,
)
from tech_connector.services.project_edit.preview import preview_project_edit_agent_response
from tech_connector.services.project_edit.readiness import ProjectEditWorkflowResult
from tech_connector.services.project_edit.workflow.entry import run_multi_file_project_edit_workflow

if _TYPE_CHECKING:
    from .project_edit._workflow_exports import *


def __getattr__(name: str):
    """Load the wider legacy API only when an existing caller needs it."""
    if name.startswith("__") and name != "__all__":
        raise AttributeError(name)
    from .project_edit import _workflow_exports

    return getattr(_workflow_exports, name)


def __dir__():
    from .project_edit import _workflow_exports

    return sorted(set(globals()) | set(vars(_workflow_exports)))
