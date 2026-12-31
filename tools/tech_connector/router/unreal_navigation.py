"""Open Unreal editors and navigate to the requested asset or graph."""

from __future__ import annotations

import json


class UnrealNavigation:
    """Open Unreal editors and navigate to the requested asset or graph."""

    def _execute_unreal_navigation_operation(self, operation_key: str, params=None) -> tuple[str, bool, str]:
        params = params or {}
        source = f"""
import json
import unreal

operation = {operation_key!r}
params = {params!r}
out = {{
    "ok": False,
    "operation": operation,
    "params": params,
    "actions": [],
    "warnings": [],
    "errors": [],
}}

def _load_asset(path):
    try:
        return unreal.EditorAssetLibrary.load_asset(path)
    except Exception as exc:
        out["warnings"].append("load_asset failed: " + str(exc))
        return None

def _find_asset_by_name(name):
    name = str(name or "").strip()
    if not name:
        return None, ""
    def _compact(value):
        return "".join(ch.lower() for ch in str(value or "") if ch.isalnum())
    try:
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        assets = registry.get_assets_by_path("/Game", True) or []
        lowered = name.lower()
        compacted = _compact(name)
        
        query_words = [w for w in lowered.replace("_", " ").replace("-", " ").split() if len(w) > 1]
        
        best = None
        best_score = -1
        candidates = []
        
        for data in assets:
            asset_name = str(getattr(data, "asset_name", "") or "")
            object_path = str(getattr(data, "object_path", "") or "")
            package_name = str(getattr(data, "package_name", "") or "")
            class_path = getattr(data, "asset_class_path", None)
            class_name = str(class_path.asset_name if class_path else getattr(data, "asset_class", ""))
            
            resolved_path = object_path or package_name
            asset_lower = asset_name.lower()
            package_lower = package_name.lower()
            object_lower = object_path.lower()
            
            score = 0
            if asset_lower == lowered or object_lower.endswith("." + lowered) or package_lower.endswith("/" + lowered):
                score += 100
            elif _compact(asset_name) == compacted:
                score += 95
            elif lowered in asset_lower or compacted in _compact(asset_name):
                score += 40
            
            if query_words:
                haystack = " ".join([asset_name, package_name, class_name]).lower()
                matched_words = sum(1 for w in query_words if w in haystack)
                if matched_words == len(query_words):
                    score += 50
                elif matched_words > 0:
                    score += matched_words * 15
            
            if score > best_score:
                best_score = score
                best = (data, resolved_path)
            
            if score >= 30:
                candidates.append((data, resolved_path, asset_name, package_name))
                
        if candidates:
            candidates.sort(key=lambda x: len(x[2]))
            out["candidate_assets"] = [
                {{"asset_name": item[2], "package_name": item[3]}}
                for item in candidates[:8]
            ]
            
        if best_score > 0 and best:
            return best[0], best[1]
            
    except Exception as exc:
        out["warnings"].append("asset registry lookup failed: " + str(exc))
    return None, ""

try:
    if operation == "navigation.open_content_browser":
        folder = str(params.get("folder_path") or "/Game").replace("\\\\", "/").rstrip("/") or "/Game"
        asset_name = str(params.get("asset_name") or "").strip()
        new_browser = bool(params.get("new_browser", False))
        asset_data, object_path = _find_asset_by_name(asset_name)
        subsystem = None
        try:
            subsystem = unreal.get_editor_subsystem(unreal.ContentBrowserSubsystem)
        except Exception as exc:
            out["warnings"].append("ContentBrowserSubsystem unavailable: " + str(exc))
        if asset_data and object_path:
            try:
                unreal.EditorAssetLibrary.sync_browser_to_objects([object_path])
                out["ok"] = True
                out["actions"].append("sync_browser_to_objects")
                out["resolved_asset"] = object_path
            except Exception as exc:
                out["warnings"].append("sync_browser_to_objects asset failed: " + str(exc))
        if not out["ok"] and subsystem and hasattr(subsystem, "sync_browser_to_folders"):
            subsystem.sync_browser_to_folders([folder], new_browser)
            out["ok"] = True
            out["actions"].append("sync_browser_to_folders")
        elif not out["ok"] and hasattr(unreal.EditorAssetLibrary, "sync_browser_to_objects"):
            unreal.EditorAssetLibrary.sync_browser_to_objects([folder])
            out["ok"] = True
            out["actions"].append("sync_browser_to_objects")
        elif not out["ok"]:
            out["errors"].append("No Content Browser sync API is available in this Unreal Python environment.")
        out["folder_path"] = folder
        out["asset_name"] = asset_name
        out["new_browser"] = new_browser

    elif operation == "navigation.open_asset":
        asset_path = str(params.get("asset_path") or "")
        asset_name = str(params.get("asset_name") or "").strip()
        asset = _load_asset(asset_path)
        if not asset and asset_name:
            asset_data, object_path = _find_asset_by_name(asset_name)
            if object_path:
                asset_path = object_path.split(".", 1)[0]
                asset = _load_asset(asset_path)
                out["resolved_asset"] = object_path
        if not asset:
            out["errors"].append("Asset could not be loaded: " + asset_path)
        else:
            opened = False
            try:
                subsystem = unreal.get_editor_subsystem(unreal.AssetEditorSubsystem)
                subsystem.open_editor_for_assets([asset])
                opened = True
                out["actions"].append("AssetEditorSubsystem.open_editor_for_assets")
            except Exception as exc:
                out["warnings"].append("AssetEditorSubsystem failed: " + str(exc))
            if not opened:
                try:
                    unreal.AssetToolsHelpers.get_asset_tools().open_editor_for_assets([asset])
                    opened = True
                    out["actions"].append("AssetTools.open_editor_for_assets")
                except Exception as exc:
                    out["warnings"].append("AssetTools fallback failed: " + str(exc))
            out["ok"] = opened
        out["asset_path"] = asset_path
        out["asset_name"] = asset_name

    elif operation == "navigation.load_level":
        level_path = str(params.get("level_path") or "")
        loaded = False
        try:
            loaded = bool(unreal.EditorLevelLibrary.load_level(level_path))
            out["actions"].append("EditorLevelLibrary.load_level")
        except Exception as exc:
            out["warnings"].append("EditorLevelLibrary.load_level failed: " + str(exc))
        if not loaded:
            try:
                subsystem = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
                if hasattr(subsystem, "load_level"):
                    loaded = bool(subsystem.load_level(level_path))
                    out["actions"].append("LevelEditorSubsystem.load_level")
            except Exception as exc:
                out["warnings"].append("LevelEditorSubsystem fallback failed: " + str(exc))
        out["ok"] = bool(loaded)
        out["level_path"] = level_path
        if not loaded:
            out["errors"].append("Level could not be loaded: " + level_path)

    elif operation == "navigation.open_window":
        window_name = str(params.get("window_name") or "").strip()
        normalized = window_name.lower()
        if "content" in normalized and "browser" in normalized:
            folder = str(params.get("folder_path") or "/Game")
            try:
                subsystem = unreal.get_editor_subsystem(unreal.ContentBrowserSubsystem)
                subsystem.sync_browser_to_folders([folder], bool(params.get("new_browser", False)))
                out["ok"] = True
                out["actions"].append("ContentBrowserSubsystem.sync_browser_to_folders")
            except Exception as exc:
                out["errors"].append("Content Browser open failed: " + str(exc))
        else:
            out["errors"].append("Generic editor tab opening is not exposed by this Unreal Python environment yet.")
            out["warnings"].append("Known deterministic window support currently includes Content Browser. Other tabs need a reflected C++/editor utility wrapper if Python cannot spawn them.")
        out["window_name"] = window_name

    else:
        out["errors"].append("Unknown navigation operation: " + operation)
except Exception as exc:
    out["errors"].append(str(exc))

if not out["ok"] and not out["errors"]:
    out["errors"].append("Navigation operation did not report success.")
print(json.dumps(out, default=str))
"""
        response = self.unreal.execute_python(source, timeout=params.get("timeout", 20), reset_globals=True)
        data = response.get("data") if isinstance(response, dict) else None
        ok = bool(data.get("ok")) if isinstance(data, dict) else bool(response.get("ok")) if isinstance(response, dict) else False
        return "Unreal Navigation", ok, json.dumps(response, indent=2, default=str)
