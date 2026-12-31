"""Compatibility shim for the canonical host bridge module.

The implementation lives in ``tech_connector.bridges.motionbuilder.motionbuilder_bridge``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.bridges.motionbuilder.motionbuilder_bridge import (
    APP_DIR as APP_DIR, APP_ROOT as APP_ROOT,
    DCCBridgeDelegateMixin as DCCBridgeDelegateMixin, HostBridgeInfo as HostBridgeInfo,
    MotionBuilderBridge as MotionBuilderBridge, Optional as Optional,
    PLUGIN_FILENAME as PLUGIN_FILENAME, PLUGIN_SOURCE_CODE as PLUGIN_SOURCE_CODE,
    Path as Path, TOOLS_ROOT as TOOLS_ROOT, annotations as annotations, base64 as base64,
    bridge_output_has_error as bridge_output_has_error,
    bridge_session_token as bridge_session_token,
    call_python_function_via_execute as call_python_function_via_execute,
    candidate_session_ports as candidate_session_ports,
    default_startup_dir as default_startup_dir, discover_open_ports as discover_open_ports,
    embedded_bridge_authorization_source as embedded_bridge_authorization_source,
    install_to_startup_dir as install_to_startup_dir, json as json, os as os,
    parse_session_output as parse_session_output,
    plugin_needs_install as plugin_needs_install, socket as socket,
    start_plugin_immediately as start_plugin_immediately,
    startup_script_candidates as startup_script_candidates,
)
