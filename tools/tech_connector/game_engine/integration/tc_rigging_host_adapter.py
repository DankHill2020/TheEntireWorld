"""Legacy import path for the native rig authoring adapter."""

import sys as _sys

from tech_connector.game_engine.authoring.tc_rigging_host_adapter import (
    TCRiggingHostAdapter as TCRiggingHostAdapter,
    preview_pose_reader as preview_pose_reader,
)
from tech_connector.game_engine.authoring import tc_rigging_host_adapter as _implementation

# Both paths must share the class, live module state and runtime overrides.
_sys.modules[__name__] = _implementation
