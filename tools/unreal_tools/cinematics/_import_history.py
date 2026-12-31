"""Read and record the source of each imported animation asset."""

from __future__ import annotations

import unreal


def _asset_metadata(asset_path, key):
    asset = unreal.EditorAssetLibrary.load_asset(asset_path)
    getter = getattr(unreal.EditorAssetLibrary, "get_metadata_tag", None)
    if not asset or not callable(getter):
        return ""
    try:
        return str(getter(asset, key) or "")
    except Exception:
        return ""


def _write_import_provenance(asset_path, entry, manifest):
    asset = unreal.EditorAssetLibrary.load_asset(asset_path)
    setter = getattr(unreal.EditorAssetLibrary, "set_metadata_tag", None)
    if not asset or not callable(setter):
        return
    values = {
        "TechConnector.EntryId": entry["id"],
        "TechConnector.SourceFile": entry["source_file"],
        "TechConnector.SourceHash": entry["source_hash"],
        "TechConnector.JobId": manifest["job_id"],
        "TechConnector.SourceHost": manifest["source_host"],
    }
    for key, value in values.items():
        if value:
            setter(asset, key, str(value))
    unreal.EditorAssetLibrary.save_asset(asset_path, only_if_is_dirty=False)
