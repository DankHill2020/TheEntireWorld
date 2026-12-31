"""Check and prepare source control before adding or changing cinematic assets."""

from __future__ import annotations

import unreal


def _source_control_status(policy):
    normalized = str(policy or "auto").lower()
    if normalized == "off":
        return {"policy": normalized, "enabled": False, "available": False, "provider": "None"}
    source_control = getattr(unreal, "SourceControl", None)
    if source_control is None:
        error = "Unreal SourceControl API is unavailable." if normalized == "required" else ""
        return {"policy": normalized, "enabled": False, "available": False, "provider": "None", "error": error}
    enabled = bool(source_control.is_enabled())
    available = bool(source_control.is_available()) if enabled else False
    provider = str(source_control.current_provider()) if enabled else "None"
    error = ""
    if normalized == "required" and not enabled:
        error = "Source control is required but is not enabled in Unreal."
    elif enabled and not available:
        error = f"Source control provider '{provider}' is enabled but unavailable."
    return {
        "policy": normalized, "enabled": enabled, "available": available,
        "provider": provider, "error": error,
    }


def _prepare_source_control_write(asset_path, *, exists, policy):
    status = _source_control_status(policy)
    if status.get("error"):
        raise RuntimeError(status["error"])
    if not status["enabled"] or not exists:
        return False
    source_control = unreal.SourceControl
    if not source_control.check_out_file(asset_path, silent=True):
        detail = str(source_control.last_error_msg() or "Checkout failed.")
        raise RuntimeError(f"Could not check out {asset_path}: {detail}")
    return True


def _mark_source_control_add(asset_path, *, policy):
    status = _source_control_status(policy)
    if status.get("error"):
        raise RuntimeError(status["error"])
    if not status["enabled"]:
        return False
    source_control = unreal.SourceControl
    if not source_control.check_out_or_add_file(asset_path, silent=True):
        detail = str(source_control.last_error_msg() or "Mark for add failed.")
        raise RuntimeError(f"Could not mark {asset_path} for add: {detail}")
    return True


def _mark_new_asset_or_rollback(asset_path, *, policy):
    try:
        return _mark_source_control_add(asset_path, policy=policy)
    except Exception:
        unreal.EditorAssetLibrary.delete_asset(asset_path)
        raise


def _revert_unchanged_source_control(*, checkout_path):
    source_control = getattr(unreal, "SourceControl", None)
    if source_control is None or not source_control.is_enabled():
        return False
    try:
        return bool(source_control.revert_unchanged_files([checkout_path], silent=True))
    except Exception:
        return False
