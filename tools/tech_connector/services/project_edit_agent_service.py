"""Project edit agent API. Keep basic imports independent of execution and repair."""
from __future__ import annotations

from typing import TYPE_CHECKING as _TYPE_CHECKING

from tech_connector.services.project_edit.models import (
    ProjectEditApplyResult,
    ProjectEditLeafWorkUnits,
    ProjectEditPlan,
    ProjectEditPromptStage,
)
from tech_connector.services.project_edit.preview import (
    _line_delta,
    preview_project_edit_agent_response,
    render_project_edit_agent_report,
)
from tech_connector.services.project_edit.schemas import (
    PROJECT_EDIT_ARTIFACT_MANIFEST_SCHEMA,
    PROJECT_EDIT_CHANGE_SCHEMA,
    PROJECT_EDIT_FILE_MAP_SCHEMA,
    PROJECT_EDIT_FUNCTION_REPAIR_PLAN_SCHEMA,
    PROJECT_EDIT_INTEGRATION_CONTRACT_SCHEMA,
    PROJECT_EDIT_SYNTAX_REPAIR_SCHEMA,
)

if _TYPE_CHECKING:
    from .project_edit._agent_exports import *


def __getattr__(name: str):
    """Load the wider legacy API only when an existing caller needs it."""
    if name.startswith("__") and name != "__all__":
        raise AttributeError(name)
    from .project_edit import _agent_exports

    return getattr(_agent_exports, name)


def __dir__():
    from .project_edit import _agent_exports

    return sorted(set(globals()) | set(vars(_agent_exports)))
