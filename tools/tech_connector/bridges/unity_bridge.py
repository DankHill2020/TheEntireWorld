"""Compatibility shim for the canonical host bridge module.

The implementation lives in ``tech_connector.bridges.unity.unity_bridge``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.bridges.unity.unity_bridge import (
    APP_DIR as APP_DIR, Any as Any, DCCBridgeDelegateMixin as DCCBridgeDelegateMixin,
    HostBridgeInfo as HostBridgeInfo, TOOLS_ROOT as TOOLS_ROOT, UnityBridge as UnityBridge,
    annotations as annotations, bridge_output_has_error as bridge_output_has_error,
    bridge_session_token as bridge_session_token,
    candidate_session_ports as candidate_session_ports,
    discover_open_ports as discover_open_ports, json as json, socket as socket,
)
