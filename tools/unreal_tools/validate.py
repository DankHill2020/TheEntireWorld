"""Validation helpers for AI Studio Unreal operations."""

from __future__ import annotations

import json


def _asset_exists(unreal, path: str) -> bool:
    if not path:
        return False
    editor = unreal.EditorAssetLibrary
    return bool(editor.does_asset_exist(path) or editor.does_directory_exist(path))


def _scan_references(unreal, paths):
    """Collect registry data only. Reconciliation must never invoke the compiler."""
    paths = paths or []
    report = {
        "checked_paths": paths,
        "missing": [],
        "dependencies": {},
        "blueprints": {},
        "warnings": [],
    }

    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    is_loading = getattr(registry, "is_loading_assets", None)
    if callable(is_loading) and is_loading():
        report["warnings"].append("The Unreal asset registry is still indexing.")
    if not paths:
        paths = []
        for data in registry.get_assets_by_path("/Game", recursive=True):
            class_name = str(data.asset_class_path.asset_name)
            if class_name in {"Blueprint", "AnimBlueprint", "WidgetBlueprint", "GameplayAbilityBlueprint"}:
                paths.append(str(data.get_soft_object_path()))
        report["checked_paths"] = paths

    for path in paths:
        if not _asset_exists(unreal, path):
            report["missing"].append(path)
            continue
        try:
            package = str(path).split(".", 1)[0]
            deps = registry.get_dependencies(package, unreal.AssetRegistryDependencyOptions())
            refs = registry.get_referencers(package, unreal.AssetRegistryDependencyOptions())
            if deps is None or refs is None:
                report["warnings"].append(f"{path}: dependency data unavailable")
                continue
            missing_deps = []
            for dep in deps:
                dep_path = str(dep)
                if dep_path.startswith("/Game") and not _asset_exists(unreal, dep_path):
                    missing_deps.append(dep_path)
            report["dependencies"][path] = {
                "dependencies": [str(item) for item in deps],
                "referencers": [str(item) for item in refs],
                "missing_dependencies": missing_deps,
            }
            report["missing"].extend(item for item in missing_deps if item not in report["missing"])
        except Exception as exc:
            report["warnings"].append(f"{path}: dependency scan failed: {exc}")

    return report


def references(paths=None, compile_blueprints=True, save=False):
    """Validate paths and optionally compile Blueprints without saving by default."""
    import unreal
    from unreal_tools.blueprint import _compile_state

    report = _scan_references(unreal, paths)
    report["save"] = bool(save)
    paths = report["checked_paths"]
    editor = unreal.EditorAssetLibrary
    if compile_blueprints:
        for path in paths:
            if not editor.does_asset_exist(path):
                continue
            try:
                asset = editor.load_asset(path)
                if not asset:
                    report["warnings"].append(f"{path}: asset could not be loaded")
                    continue
                class_name = asset.get_class().get_name()
                if class_name in {"Blueprint", "AnimBlueprint", "WidgetBlueprint"}:
                    result = unreal.BlueprintEditorLibrary.compile_blueprint(asset)
                    status, current = _compile_state(asset)
                    report["blueprints"][path] = {
                        "compiled": result is not False and current, "class": class_name, "status": status,
                    }
            except Exception as exc:
                report["blueprints"][path] = {"compiled": False, "error": str(exc)}

    report["summary"] = {
        "checked_count": len(paths),
        "missing_count": len(report["missing"]),
        "blueprint_count": len(report["blueprints"]),
        "warning_count": len(report["warnings"]),
        "recommended_fix_order": [
            "Restore or redirect missing assets.",
            "Fix invalid parent classes and missing interfaces.",
            "Fix Blueprint compiler errors.",
            "Re-run validation.",
            "Save only after the report is clean.",
        ],
    }
    report["ok"] = not report["missing"] and not report["warnings"] and all(
        row.get("compiled") for row in report["blueprints"].values()
    )
    return json.dumps(report, indent=2, default=str)
