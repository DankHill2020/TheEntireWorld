"""Read Blueprint members and interpret their property values."""

from __future__ import annotations

from typing import Any


class UnrealBlueprintInspection:
    """Read Blueprint members and interpret their property values."""

    @staticmethod
    def _normalize_unreal_property_name(name: str) -> str:
        raw = str(name or "").strip().lower()
        aliases = {
            "stiffness": "angular_twist_motion",
            "swing1": "angular_swing1_motion",
            "swing2": "angular_swing2_motion",
            "twist": "angular_twist_motion",
            "collision": "disable_collision",
            "mass": "mass_in_kg_override",
            "lineardamping": "linear_damping",
            "angulardamping": "angular_damping",
            "color": "color",
            "colour": "color",
        }
        collapsed = "".join(ch for ch in raw if ch.isalnum() or ch == "_")
        return aliases.get(collapsed, str(name or "").strip())

    @staticmethod
    def _coerce_unreal_value(value: Any, value_type: str = "auto") -> Any:
        vt = str(value_type or "auto").lower()
        if vt in {"float", "number"}:
            try:
                return float(value)
            except Exception:
                return value
        if vt in {"int", "integer"}:
            try:
                return int(value)
            except Exception:
                return value
        if vt in {"bool", "boolean"}:
            if isinstance(value, str):
                return value.strip().lower() in {"1", "true", "yes", "on"}
            return bool(value)
        if vt in {"color", "colour"}:
            if isinstance(value, str):
                text = value.strip().lower()
                named = {
                    "red": [1.0, 0.0, 0.0, 1.0],
                    "green": [0.0, 1.0, 0.0, 1.0],
                    "blue": [0.0, 0.0, 1.0, 1.0],
                    "white": [1.0, 1.0, 1.0, 1.0],
                    "black": [0.0, 0.0, 0.0, 1.0],
                    "yellow": [1.0, 1.0, 0.0, 1.0],
                    "orange": [1.0, 0.5, 0.0, 1.0],
                    "purple": [0.5, 0.0, 1.0, 1.0],
                }
                if text in named:
                    return named[text]
            return value
        if vt == "vector" and isinstance(value, str):
            try:
                parts = [float(x.strip()) for x in value.split(",")]
                if len(parts) >= 3:
                    return parts[:3]
            except Exception:
                return value
        return value

    def _unreal_blueprint_dynamic_inspect_code(
        self, asset_name: str, allow_cpp_bridge: bool = False
    ) -> str:
        return f"""
import json
import unreal

target = {asset_name!r}.strip()
allow_cpp_bridge = {bool(allow_cpp_bridge)!r}
target_lower = target.lower()
target_key = "".join(ch for ch in target_lower if ch.isalnum())
registry = unreal.AssetRegistryHelpers.get_asset_registry()
editor = unreal.EditorAssetLibrary

def data_path(data):
    try:
        return str(data.get_editor_property("object_path"))
    except Exception:
        pass
    try:
        return str(data.object_path)
    except Exception:
        pass
    try:
        pkg = str(data.package_name)
        name = str(data.asset_name)
        return pkg + "." + name
    except Exception:
        return str(data)

def data_class(data):
    try:
        return str(data.asset_class_path.asset_name)
    except Exception:
        try:
            return str(data.asset_class)
        except Exception:
            return ""

def prop(obj, name):
    try:
        return obj.get_editor_property(name)
    except Exception:
        pass
    try:
        return getattr(obj, name)
    except Exception:
        return None

def pin_type_summary(pin_type):
    try:
        text = pin_type.export_text()
    except Exception:
        return str(pin_type)
    category = ""
    object_type = ""
    for prefix, key in (('PinCategory="', "category"), ('PinSubCategoryObject="', "object")):
        start = text.find(prefix)
        if start >= 0:
            start += len(prefix)
            end = text.find('"', start)
            value = text[start:end] if end >= 0 else text[start:]
            if key == "category":
                category = value
            else:
                object_type = value
    if object_type and "'" in object_type:
        object_type = object_type.split("'")[-2] if object_type.endswith("'") else object_type
    return object_type or category or text

def function_summary(fn):
    text = str(fn)
    item = {{"name": text, "implemented": None}}
    marker = 'name: "'
    start = text.find(marker)
    if start >= 0:
        start += len(marker)
        end = text.find('"', start)
        item["name"] = text[start:end] if end >= 0 else text[start:]
    marker = "is_implemented: "
    start = text.find(marker)
    if start >= 0:
        start += len(marker)
        end = text.find("}}", start)
        raw = (text[start:end] if end >= 0 else text[start:]).strip()
        item["implemented"] = raw.lower().startswith("true")
    return item

assets = registry.get_assets_by_path("/Game", recursive=True)
matches = []
for data in assets:
    name = str(data.asset_name)
    path = data_path(data)
    cls = data_class(data)
    name_lower = name.lower()
    path_lower = path.lower()
    package_lower = path_lower.split(".", 1)[0]
    short_lower = path.split(".")[-1].lower()
    name_key = "".join(ch for ch in name_lower if ch.isalnum())
    path_key = "".join(ch for ch in path_lower if ch.isalnum())
    if target_lower in (name_lower, path_lower, package_lower, short_lower):
        matches.append((name, path, cls, data))
    elif target_key and target_key in (name_key, path_key):
        matches.append((name, path, cls, data))
    elif target_lower and target_lower in name_lower:
        matches.append((name, path, cls, data))

selected = matches[0] if matches else None
if not selected:
    result = {{"found": False, "target": target, "matches": []}}
else:
    name, object_path, asset_class, asset_data = selected
    package_path = object_path.split(".", 1)[0]
    asset = editor.load_asset(package_path)
    info = {{
        "found": True,
        "target": target,
        "asset_name": name,
        "asset_path": package_path,
        "object_path": object_path,
        "asset_class": asset_class,
        "python_class": asset.get_class().get_name() if asset else "",
        "parent_class": "",
        "generated_class": "",
        "skeleton": "",
        "target_skeleton": "",
        "preview_mesh": "",
        "variables": [],
        "inherited_variable_count": 0,
        "functions": [],
        "graphs": [],
        "components": [],
        "dependencies": [],
        "referencers": [],
        "tags": {{}},
        "warnings": [],
        "capability_plan": {{
            "python_reflection": "active",
            "cpp_bridge_allowed": allow_cpp_bridge,
            "cpp_bridge_status": "allowed_if_needed" if allow_cpp_bridge else "disabled_by_user",
            "anim_graph_depth": "partial_python_reflection",
        }},
        "notes": [
            "This is editor Python reflection. Some AnimGraph internals may require C++ or specialized editor APIs.",
            "Observed fields are direct inspection; missing graph details should be treated as unknown, not absent."
        ],
    }}
    try:
        info["tags"] = {{str(k): str(v) for k, v in dict(asset_data.tags_and_values).items()}}
    except Exception as exc:
        info["warnings"].append("tags unavailable: " + str(exc))
    try:
        bp_parent = getattr(asset, "parent_class", None)
        if bp_parent:
            info["parent_class"] = bp_parent.get_name()
    except Exception as exc:
        info["warnings"].append("parent_class unavailable: " + str(exc))
    try:
        bp_parent = unreal.BlueprintEditorLibrary.get_blueprint_parent_class(asset)
        if bp_parent:
            info["parent_class"] = bp_parent.get_name()
    except Exception:
        pass
    for attr_name, out_key in (
        ("generated_class", "generated_class"),
        ("target_skeleton", "target_skeleton"),
        ("skeleton", "skeleton"),
        ("preview_skeletal_mesh", "preview_mesh"),
    ):
        try:
            val = prop(asset, attr_name)
            if callable(val):
                val = val()
            if val:
                info[out_key] = str(val.get_path_name() if hasattr(val, "get_path_name") else val)
        except Exception:
            pass
    try:
        deps = registry.get_dependencies(package_path, unreal.AssetRegistryDependencyOptions())
        refs = registry.get_referencers(package_path, unreal.AssetRegistryDependencyOptions())
        info["dependencies"] = [str(item) for item in deps]
        info["referencers"] = [str(item) for item in refs]
    except Exception as exc:
        info["warnings"].append("dependencies unavailable: " + str(exc))
    try:
        names = unreal.BlueprintEditorLibrary.list_member_variable_names(asset)
        variables = []
        inherited_variable_count = 0
        for var_name in names:
            var_name_str = str(var_name)
            if var_name_str.startswith("/Script/"):
                inherited_variable_count += 1
                continue
            item = {{"name": var_name_str, "type": "", "category": "", "replication": ""}}
            try:
                var_type = unreal.BlueprintEditorLibrary.get_member_variable_type(asset, var_name)
                item["type"] = pin_type_summary(var_type)
            except Exception:
                pass
            try:
                item["category"] = str(unreal.BlueprintEditorLibrary.get_blueprint_variable_category(asset, var_name))
            except Exception:
                pass
            try:
                item["replication"] = str(unreal.BlueprintEditorLibrary.get_blueprint_variable_replication(asset, var_name))
            except Exception:
                pass
            variables.append(item)
        info["variables"] = variables
        info["inherited_variable_count"] = inherited_variable_count
    except Exception as exc:
        info["warnings"].append("variables unavailable: " + str(exc))
    try:
        info["functions"] = [function_summary(item) for item in unreal.BlueprintEditorLibrary.list_functions(asset)]
    except Exception as exc:
        info["warnings"].append("functions unavailable: " + str(exc))
    try:
        graph_values = []
        for graph in unreal.BlueprintEditorLibrary.list_graphs(asset):
            graph_values.append({{
                "name": graph.get_name(),
                "class": graph.get_class().get_name() if graph.get_class() else "",
            }})
        if not graph_values:
            graph_values = [{{"name": str(item), "class": ""}} for item in unreal.BlueprintEditorLibrary.list_graph_names(asset)]
        info["graphs"] = graph_values
    except Exception as exc:
        try:
            graph_values = []
            for attr in ("ubergraph_pages", "function_graphs", "macro_graphs", "delegate_signature_graphs"):
                value = prop(asset, attr)
                if value:
                    for graph in value:
                        graph_values.append({{"bucket": attr, "name": graph.get_name(), "class": graph.get_class().get_name()}})
            info["graphs"] = graph_values
        except Exception:
            info["warnings"].append("graphs unavailable: " + str(exc))
    try:
        scs = prop(asset, "simple_construction_script")
        if scs:
            nodes = scs.get_all_nodes()
            info["components"] = [{{
                "name": str(node.get_variable_name()),
                "component_class": node.get_component_class().get_name() if node.get_component_class() else "",
            }} for node in nodes]
    except Exception as exc:
        info["warnings"].append("components unavailable: " + str(exc))
    result = info
"""
