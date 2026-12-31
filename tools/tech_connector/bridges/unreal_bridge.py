"""Compatibility shim for the canonical host bridge module.

The implementation lives in ``tech_connector.bridges.unreal.unreal_bridge``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.bridges.unreal.unreal_bridge import (
    APP_DIR as APP_DIR, Any as Any, DCCBridgeDelegateMixin as DCCBridgeDelegateMixin,
    LOGGER as LOGGER, Path as Path, TOOLS_ROOT as TOOLS_ROOT,
    TTLMemoryCache as TTLMemoryCache, UnrealBridge as UnrealBridge,
    annotations as annotations, append_jsonl_record as append_jsonl_record,
    bridge_session_token as bridge_session_token,
    candidate_session_ports as candidate_session_ports,
    discover_open_ports as discover_open_ports, elapsed_ms as elapsed_ms, iso_now as iso_now,
    json as json, logging as logging, os as os, socket as socket, time as time,
    urllib as urllib, uuid as uuid,
)
