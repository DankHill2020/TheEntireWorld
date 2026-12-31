"""Live Unreal collector for the desktop semantic project index."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from unreal_tools.assets import load_asset, _static_mesh_summary


def _safe(value: Any) -> str:
    try:
        return str(value)
    except Exception:
        return ""


def _stable_object_path(value: Any) -> str:
    if value is None:
        return ""
    try:
        return str(value.get_path_name())
    except Exception:
        return _safe(value)


def _hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, default=str).encode("utf-8", errors="replace")
    return hashlib.sha256(encoded).hexdigest()


def _asset_class_name(data: Any) -> str:
    try:
        return _safe(data.asset_class_path.asset_name)
    except Exception:
        return _safe(getattr(data, "asset_class", ""))


def _asset_tags(data: Any) -> dict[str, str]:
    try:
        return {str(key): _safe(value) for key, value in dict(data.tags_and_values).items()}
    except Exception:
        return {}


def _pin_direction(unreal, pin: Any) -> str:
    for name in ("get_pin_direction", "get_direction"):
        try:
            value = _safe(getattr(unreal.BlueprintGraphPinLibrary, name)(pin)).lower()
            if "output" in value:
                return "output"
            if "input" in value:
                return "input"
        except Exception:
            continue
    return "unknown"


def _reflection_name(value: Any) -> str:
    for attribute in ("function_name", "variable_name", "name"):
        try:
            candidate = getattr(value, attribute)
            candidate = candidate() if callable(candidate) else candidate
            if candidate:
                return _safe(candidate)
        except Exception:
            continue
    try:
        return _safe(value.get_name())
    except Exception:
        return _safe(value)


def _node_title(unreal, node: Any) -> str:
    try:
        return _safe(unreal.BlueprintEditorLibrary.get_node_title(node))
    except Exception:
        return _safe(node.get_name())


def _skeletal_animation_defaults(unreal, component, source):
    """Read authored animation assignments, including nulls, without instantiating a pawn."""
    skeletal_type = getattr(unreal, "SkeletalMeshComponent", None)
    if skeletal_type is None or not isinstance(component, skeletal_type):
        return {}
    values = {"source": source}
    for key in ("animation_mode", "anim_class", "skeletal_mesh_asset"):
        try:
            value = component.get_editor_property(key)
            values[key] = _safe(value) if key == "animation_mode" else (_stable_object_path(value) if value else "")
            if key == "skeletal_mesh_asset" and value:
                try:
                    post_process = value.get_editor_property("post_process_anim_blueprint")
                    values["post_process_anim_blueprint"] = _stable_object_path(post_process) if post_process else ""
                except (AttributeError, TypeError, RuntimeError):
                    pass
        except (AttributeError, TypeError, RuntimeError):
            continue
    return values


def _blueprint_details(unreal, asset_path: str, asset: Any, graph_names=None) -> dict[str, Any]:
    details: dict[str, Any] = {
        "asset_path": asset_path,
        "kind": "blueprint",
        "parent_class": "",
        "generated_class": "",
        "variables": [],
        "functions": [],
        "components": [],
        "graphs": [],
        "errors": [],
    }
    try:
        details["parent_class"] = _stable_object_path(unreal.BlueprintEditorLibrary.get_blueprint_parent_class(asset))
    except Exception:
        pass
    generated_class = None
    try:
        generated_class = asset.generated_class
        generated_class = generated_class() if callable(generated_class) else generated_class
        details["generated_class"] = _safe(generated_class.get_path_name() if generated_class else "")
    except Exception:
        pass
    default_object = None
    try:
        default_object = unreal.get_default_object(generated_class) if generated_class else None
    except Exception:
        pass
    try:
        details["variables"] = [
            {"name": _safe(name)}
            for name in unreal.BlueprintEditorLibrary.list_member_variable_names(asset) or []
        ]
        for variable in details["variables"]:
            name = variable["name"]
            if name.startswith("/"):
                continue
            try:
                pin_type = unreal.BlueprintEditorLibrary.get_member_variable_type(asset, name)
                variable["type"] = pin_type.export_text()
            except Exception:
                pass
            if default_object is not None:
                try:
                    value = default_object.get_editor_property(name)
                    if value is None or isinstance(value, (bool, int, float, str)):
                        variable["default"] = value
                    else:
                        variable["default"] = _stable_object_path(value)
                except Exception as exc:
                    variable["default_unavailable"] = _safe(exc)[:200]
    except Exception as exc:
        details["errors"].append("variables: " + _safe(exc))
    try:
        details["functions"] = [
            {"name": _reflection_name(function)}
            for function in unreal.BlueprintEditorLibrary.list_functions(asset) or []
        ]
    except Exception as exc:
        details["errors"].append("functions: " + _safe(exc))
    animation_bindings = {}
    try:
        subsystem = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
        library = unreal.SubobjectDataBlueprintFunctionLibrary
        for handle in subsystem.k2_gather_subobject_data_for_blueprint(asset) or []:
            data = library.get_data(handle)
            obj = None
            try:
                obj = library.get_object_for_blueprint(data, asset)
            except Exception:
                pass
            details["components"].append(
                {
                    "name": _safe(library.get_display_name(data)),
                    "variable": _safe(library.get_variable_name(data)),
                    "class": _safe(obj.get_class().get_path_name()) if obj else "",
                }
            )
            animation = _skeletal_animation_defaults(unreal, obj, "blueprint_component_template")
            if animation:
                name = _safe(obj.get_name()).removesuffix("_GEN_VARIABLE")
                animation_bindings[(name, animation["source"])] = {"component": name, **animation}
    except Exception as exc:
        details["errors"].append("components: " + _safe(exc))
    if default_object is not None and hasattr(default_object, "get_components_by_class") and hasattr(unreal, "SkeletalMeshComponent"):
        try:
            for component in default_object.get_components_by_class(unreal.SkeletalMeshComponent) or []:
                name = _safe(component.get_name()).removesuffix("_GEN_VARIABLE")
                animation = _skeletal_animation_defaults(unreal, component, "generated_class_default_component")
                if animation:
                    animation_bindings[(name, animation["source"])] = {"component": name, **animation}
        except (AttributeError, TypeError, RuntimeError) as exc:
            details["errors"].append("animation component defaults: " + _safe(exc)[:180])
    if animation_bindings:
        details["animation_bindings"] = [animation_bindings[key] for key in sorted(animation_bindings)]
    try:
        graphs = unreal.BlueprintEditorLibrary.list_graphs(asset) or []
    except Exception as exc:
        graphs = []
        details["errors"].append("graphs: " + _safe(exc))
    for graph in graphs:
        graph_name = _safe(graph.get_name())
        if graph_names is not None and graph_name not in graph_names:
            continue
        graph_row = {"name": graph_name, "nodes": [], "errors": []}
        try:
            editor = unreal.BlueprintGraphEditor.get_graph_editor_by_name(asset, graph_name)
            if editor is None:
                raise RuntimeError("Graph editor data is unavailable for " + graph_name)
            nodes = editor.list_all_nodes() if editor else []
            for node in nodes or []:
                node_name = _safe(node.get_name())
                node_row = {
                    "name": node_name,
                    "title": _node_title(unreal, node),
                    "class": _safe(node.get_class().get_path_name()),
                    "pins": [],
                }
                for pin in unreal.BlueprintEditorLibrary.list_all_pins(node) or []:
                    try:
                        connected = unreal.BlueprintGraphPinLibrary.list_connected_pins(pin) or []
                    except Exception:
                        connected = []
                    links = []
                    for other in connected:
                        try:
                            owner = unreal.BlueprintGraphPinLibrary.get_owning_node(other)
                            links.append(
                                {
                                    "node": _safe(owner.get_name()) if owner else "",
                                    "pin": _safe(unreal.BlueprintGraphPinLibrary.get_pin_name(other)),
                                }
                            )
                        except Exception:
                            continue
                    try:
                        pin_name = _safe(unreal.BlueprintGraphPinLibrary.get_pin_name(pin))
                    except Exception:
                        pin_name = ""
                    try:
                        pin_value = _safe(unreal.BlueprintGraphPinLibrary.get_pin_value(pin))
                    except Exception:
                        pin_value = ""
                    try:
                        pin_type = unreal.BlueprintGraphPinLibrary.get_pin_type(pin).export_text()
                    except Exception:
                        pin_type = ""
                    node_row["pins"].append(
                        {
                            "name": pin_name,
                            "type": pin_type,
                            "direction": _pin_direction(unreal, pin),
                            "value": pin_value,
                            "links": links,
                        }
                    )
                graph_row["nodes"].append(node_row)
        except Exception as exc:
            graph_row["errors"].append(_safe(exc))
        graph_row["fingerprint"] = _hash(graph_row["nodes"])
        details["graphs"].append(graph_row)
    details["fingerprint"] = _hash(details)
    return details


def _animation_details(unreal, asset_path: str, asset: Any) -> dict[str, Any]:
    details = {"asset_path": asset_path, "kind": "animation", "skeleton": "", "probe": {}}
    try:
        skeleton = asset.get_editor_property("skeleton")
        details["skeleton"] = _safe(skeleton.get_path_name()) if skeleton else ""
    except Exception:
        pass
    library = getattr(unreal, "AIStudioBridgeLibrary", None)
    if library and hasattr(library, "inspect_animation_sequence"):
        try:
            details["probe"] = json.loads(library.inspect_animation_sequence(asset))
        except Exception as exc:
            details["probe"] = {"ok": False, "error": _safe(exc)}
    details["fingerprint"] = _hash(details)
    return details


def _static_mesh_details(unreal, asset_path, asset):
    """Watch bounded native settings without rebuilding or hashing geometry."""
    detail = {'asset_path':asset_path,'kind':'static_mesh','class_name':'StaticMesh',
        'native_identity':{'object_path':asset.get_path_name(),'identity_hash':hash(asset)},
        'static_mesh':_static_mesh_summary(unreal,asset,8)}
    detail['fingerprint'] = _hash(detail)
    return detail


def collect_semantic_project_batch(
    cursor: int = 0,
    batch_size: int = 250,
    detail_paths: list[str] | None = None,
    include_dependencies: bool = True,
) -> dict[str, Any]:
    """Collect one deterministic asset-catalog batch plus requested deep details."""

    import unreal

    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    assets = sorted(
        list(registry.get_assets_by_path("/Game", recursive=True) or []),
        key=lambda row: _safe(row.package_name),
    )
    start = max(0, int(cursor or 0))
    size = max(1, min(int(batch_size or 250), 1000))
    selected = assets[start : start + size]
    rows = []
    dependency_options = unreal.AssetRegistryDependencyOptions()
    for data in selected:
        package_name = _safe(data.package_name)
        tags = _asset_tags(data)
        dependencies = []
        if include_dependencies:
            try:
                dependencies = [_safe(value) for value in registry.get_dependencies(package_name, dependency_options) or []]
            except Exception:
                dependencies = []
        row = {
            "package_name": package_name,
            "package_path": _safe(data.package_path),
            "asset_name": _safe(data.asset_name),
            "class_name": _asset_class_name(data),
            "tags": tags,
            "dependencies": dependencies,
        }
        row["fingerprint"] = _hash(
            {"package_name": package_name, "class_name": row["class_name"], "tags": tags}
        )
        rows.append(row)

    details = []
    for asset_path in dict.fromkeys(str(value) for value in detail_paths or [] if value):
        try:
            asset = load_asset(unreal, asset_path)
            if asset is None:
                details.append({"asset_path": asset_path, "kind": "missing", "error": "Asset could not be loaded.",
                    "fingerprint": "absent" if not unreal.EditorAssetLibrary.does_asset_exist(asset_path) else None})
                continue
            class_name = _safe(asset.get_class().get_name())
            if "Blueprint" in class_name:
                details.append(_blueprint_details(unreal, asset_path, asset))
            elif class_name in {"AnimSequence", "AnimMontage", "BlendSpace", "PoseAsset"}:
                details.append(_animation_details(unreal, asset_path, asset))
            elif class_name == 'StaticMesh':
                details.append(_static_mesh_details(unreal,asset_path,asset))
            else:
                details.append(
                    {
                        "asset_path": asset_path,
                        "kind": "asset_detail",
                        "class_name": class_name,
                        "fingerprint": _hash({"asset_path": asset_path, "class_name": class_name}),
                    }
                )
        except Exception as exc:
            details.append({"asset_path": asset_path, "kind": "error", "error": _safe(exc)})
    next_cursor = start + len(selected)
    return {
        "ok": True,
        "cursor": start,
        "next_cursor": next_cursor,
        "total_assets": len(assets),
        "catalog_revision": _hash([_safe(row.package_name) for row in assets]),
        "complete": next_cursor >= len(assets),
        "assets": rows,
        "details": details,
        "engine_version": _safe(unreal.SystemLibrary.get_engine_version()),
        "project_dir": _safe(unreal.Paths.project_dir()),
        "engine_dir": _safe(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_dir())),
    }


def collect_project_context_batch(cursor=0, batch_size=128, detail_paths=None):
    """Reuse the semantic collector for a bounded continuously refreshed view."""
    import os
    value = collect_semantic_project_batch(cursor=cursor, batch_size=min(256, int(batch_size)),
        detail_paths=list(detail_paths or [])[:2], include_dependencies=True)
    records = [{"key": row["package_name"], "native_name": row["package_name"], "name": row["asset_name"], "kind": row["class_name"],
        "properties": row.get("tags") or {}, "dependencies": [
            {"target": path, "relation": "asset_dependency"} for path in row.get("dependencies", [])[:64]],
        "fingerprint": _hash(row)} for row in value["assets"]]
    from .unreal_development_context import _outline, _references
    focused = [{"key": row["asset_path"], "native_name": row["asset_path"], "name": row["asset_path"].rsplit("/", 1)[-1],
        "kind": row["kind"], "properties": (_outline(row) if row["kind"] == "blueprint" else
            {'native_identity':row['native_identity'],'static_mesh':row['static_mesh']} if row['kind']=='static_mesh' else
            {"skeleton": row.get("skeleton")}),
        "dependencies": [{"target": path, "relation": reason} for path, reason in _references(row)][:64],
        "fingerprint": row["fingerprint"]} for row in value["details"]
        if row.get("fingerprint") and row.get("kind") not in {"missing", "error"}]
    return {"ok": value["ok"], "schema": "tech_connector.project_context_batch.v1", "host": "unreal",
        "identity": {"pid": os.getpid(), "project": value["project_dir"]}, "records": records,
        "cursor": value["cursor"], "next_cursor": value["next_cursor"], "complete": value["complete"],
        "total": value["total_assets"], "details": value["details"], "selected": [],
        "catalog_revision": value["catalog_revision"],
        "focused_records": focused,
        "coverage": "Asset registry and dependency relationships; focused Blueprint/animation details and bounded native StaticMesh LOD/material/bounds settings for watched assets. Source geometry/UV changes and other unsaved implementations require focused live inspection.",
        "read_only": True, "authorizes_edits": False}


def collect_semantic_asset_details(asset_paths: list[str], graph_names_by_asset=None) -> dict[str, Any]:
    """Deeply inspect selected assets without rescanning the full catalog."""

    import unreal

    details = []
    for asset_path in dict.fromkeys(str(value) for value in asset_paths or [] if value):
        try:
            if hasattr(unreal.EditorAssetLibrary, "does_asset_exist") and not unreal.EditorAssetLibrary.does_asset_exist(asset_path):
                details.append({"asset_path": asset_path, "kind": "missing", "fingerprint": "absent"})
                continue
            asset = load_asset(unreal, asset_path)
            if asset is None:
                details.append({"asset_path": asset_path, "kind": "missing", "error": "Asset could not be loaded."})
                continue
            class_name = _safe(asset.get_class().get_name())
            if "Blueprint" in class_name:
                graph_names = (graph_names_by_asset or {}).get(asset_path) if graph_names_by_asset is not None else None
                details.append(_blueprint_details(unreal, asset_path, asset, graph_names))
            elif class_name in {"AnimSequence", "AnimMontage", "BlendSpace", "PoseAsset"}:
                details.append(_animation_details(unreal, asset_path, asset))
            elif class_name == 'StaticMesh':
                details.append(_static_mesh_details(unreal,asset_path,asset))
            else:
                details.append(
                    {
                        "asset_path": asset_path,
                        "kind": "asset_detail",
                        "class_name": class_name,
                        "fingerprint": _hash({"asset_path": asset_path, "class_name": class_name}),
                    }
                )
        except Exception as exc:
            details.append({"asset_path": asset_path, "kind": "error", "error": _safe(exc)})
    import os
    return {"ok": True, "details": details,
        "scene_identity": {"pid": os.getpid(), "project": getattr(getattr(unreal, "Paths", None), "project_dir", lambda: "")()}}
