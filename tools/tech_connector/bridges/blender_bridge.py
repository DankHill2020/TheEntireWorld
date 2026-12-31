"""Compatibility shim for the canonical host bridge module.

The implementation lives in ``tech_connector.bridges.blender.blender_bridge``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.bridges.blender.blender_bridge import (
    ADDON_FILENAME as ADDON_FILENAME, ADDON_MODULE as ADDON_MODULE,
    ADDON_SOURCE_CODE as ADDON_SOURCE_CODE, APP_DIR as APP_DIR, APP_ROOT as APP_ROOT,
    BlenderBridge as BlenderBridge, DCCBridgeDelegateMixin as DCCBridgeDelegateMixin,
    HostBridgeInfo as HostBridgeInfo, Path as Path, STARTUP_FILENAME as STARTUP_FILENAME,
    TOOLS_ROOT as TOOLS_ROOT, ThreadPoolExecutor as ThreadPoolExecutor,
    annotations as annotations, array as array, as_completed as as_completed,
    base64 as base64, blender_user_root as blender_user_root,
    bridge_output_has_error as bridge_output_has_error,
    bridge_session_token as bridge_session_token,
    call_python_function_via_execute as call_python_function_via_execute,
    candidate_session_ports as candidate_session_ports,
    decode_blender_snapshot_geometry as decode_blender_snapshot_geometry,
    discover_versions as discover_versions,
    embedded_bridge_authorization_source as embedded_bridge_authorization_source,
    install_to_version as install_to_version, json as json,
    normalize_frame_delta as normalize_frame_delta, os as os,
    select_versions as select_versions, shutil as shutil, socket as socket,
    start_plugin_immediately as start_plugin_immediately,
    startup_code_for as startup_code_for, tempfile as tempfile, time as time,
    version_needs_install as version_needs_install,
)
