"""Verified Unreal texture-set import used by typed DCC pipelines."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable


def _unreal():
    try:
        import unreal  # type: ignore
    except Exception as exc:  # pragma: no cover - available only in Unreal
        raise RuntimeError("This operation must run inside Unreal Editor.") from exc
    return unreal


def _normalized_sources(source_files: str | Iterable[str]) -> list[str]:
    values = [source_files] if isinstance(source_files, str) else list(source_files or ())
    normalized = [str(Path(value).expanduser().resolve()) for value in values if str(value).strip()]
    if not normalized:
        raise ValueError("source_files must contain at least one exported texture path")
    missing = [value for value in normalized if not Path(value).is_file()]
    if missing:
        raise FileNotFoundError("Texture files do not exist: {}".format(", ".join(missing)))
    return normalized


def import_textures_verified(
    source_files: str | Iterable[str],
    destination_path: str = "/Game/AIStudio/Materials",
    replace_existing: bool = False,
    save: bool = True,
) -> dict[str, Any]:
    """Import image files and prove that every resulting Texture is registered."""
    unreal = _unreal()
    sources = _normalized_sources(source_files)
    destination = str(destination_path or "").strip().rstrip("/")
    if not destination.startswith("/Game/"):
        raise ValueError("destination_path must be an Unreal /Game/ package path")

    tasks = []
    for source in sources:
        task = unreal.AssetImportTask()
        task.set_editor_property("filename", source)
        task.set_editor_property("destination_path", destination)
        task.set_editor_property("automated", True)
        task.set_editor_property("replace_existing", bool(replace_existing))
        task.set_editor_property("save", bool(save))
        tasks.append(task)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks(tasks)

    imported_paths = [
        str(path)
        for task in tasks
        for path in (task.get_editor_property("imported_object_paths") or ())
    ]
    if len(imported_paths) < len(sources):
        raise RuntimeError(
            f"Imported {len(imported_paths)} texture assets from {len(sources)} source files."
        )
    missing_assets = [
        path for path in imported_paths
        if not unreal.EditorAssetLibrary.does_asset_exist(path)
    ]
    if missing_assets:
        raise RuntimeError("Imported Texture assets are absent from the registry: {}".format(", ".join(missing_assets)))
    non_textures = []
    for path in imported_paths:
        asset = unreal.EditorAssetLibrary.load_asset(path)
        if asset is None or not isinstance(asset, unreal.Texture):
            non_textures.append(path)
    if non_textures:
        raise RuntimeError("Imported assets are not Unreal Texture assets: {}".format(", ".join(non_textures)))
    return {
        "ok": True,
        "asset_path": imported_paths[0],
        "imported_paths": imported_paths,
        "asset_count": len(imported_paths),
        "source_files": sources,
        "destination_path": destination,
    }


def rollback_imported_textures(imported_paths: Iterable[str]) -> dict[str, Any]:
    """Remove only texture assets returned by ``import_textures_verified``."""
    unreal = _unreal()
    deleted = []
    for path in dict.fromkeys(str(value) for value in imported_paths or () if str(value).strip()):
        if unreal.EditorAssetLibrary.does_asset_exist(path) and unreal.EditorAssetLibrary.delete_asset(path):
            deleted.append(path)
    return {"ok": True, "deleted_paths": deleted, "deleted_count": len(deleted)}
