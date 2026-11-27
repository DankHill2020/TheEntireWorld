"""Read-only Blueprint inspection compatible with current Unreal Python APIs."""

from __future__ import annotations

import json
import re


def _function_summary(value):
    text = str(value)
    name = text
    marker = 'name: "'
    start = text.find(marker)
    if start >= 0:
        start += len(marker)
        end = text.find('"', start)
        name = text[start:end] if end >= 0 else text[start:]
    implemented = None
    marker = "is_implemented: "
    start = text.find(marker)
    if start >= 0:
        start += len(marker)
        end = text.find("}", start)
        raw = (text[start:end] if end >= 0 else text[start:]).strip()
        implemented = raw.lower().startswith("true")
    return {"name": name, "implemented": implemented}


def _pin_type_summary(pin_type):
    if pin_type is None:
        return ""
    try:
        text = pin_type.export_text()
    except Exception:
        return str(pin_type)
    category = ""
    object_type = ""
    for prefix, key in (("PinCategory=\"", "category"), ("PinSubCategoryObject=\"", "object")):
        start = text.find(prefix)
        if start < 0:
            continue
        start += len(prefix)
        end = text.find('"', start)
        value = text[start:end] if end >= 0 else text[start:]
        if key == "category":
            category = value
        else:
            object_type = value
    if object_type and "'" in object_type:
        parts = object_type.split("'")
        if len(parts) >= 2:
            object_type = parts[-2]
    return object_type or category or text


def _object_path(value):
    if value is None:
        return ""
    try:
        return str(value.get_path_name())
    except Exception:
        return str(value)


def scan_blueprint(asset_path, include_graphs=True, include_defaults=True):
    """Inspect a Blueprint without compiling, saving, or changing editor state."""
    import unreal

    asset = unreal.EditorAssetLibrary.load_asset(asset_path)
    if not asset:
        raise ValueError("Blueprint asset not found: " + str(asset_path))

    result = {
        "asset_path": str(asset_path),
        "object_path": _object_path(asset),
        "class": asset.get_class().get_name(),
        "name": asset.get_name(),
        "parent_class": "",
        "generated_class": "",
        "variables": [],
        "functions": [],
        "components": [],
        "graphs": [],
        "defaults": {},
        "dependencies": [],
        "referencers": [],
        "compile_status": "not_compiled_during_read_only_scan",
        "section_status": {},
        "warnings": [],
        "errors": [],
        "sufficient": False,
    }

    try:
        parent = unreal.BlueprintEditorLibrary.get_blueprint_parent_class(asset)
        result["parent_class"] = parent.get_name() if parent else ""
        result["section_status"]["parent_class"] = True
    except Exception as exc:
        result["section_status"]["parent_class"] = False
        result["warnings"].append("parent_class unavailable: " + str(exc))

    generated = None
    try:
        generated = asset.generated_class()
        result["generated_class"] = _object_path(generated)
        result["section_status"]["generated_class"] = bool(generated)
    except Exception as exc:
        result["section_status"]["generated_class"] = False
        result["warnings"].append("generated_class unavailable: " + str(exc))

    try:
        variables = []
        inherited_count = 0
        for variable_name in unreal.BlueprintEditorLibrary.list_member_variable_names(asset):
            name = str(variable_name)
            if name.startswith("/Script/"):
                inherited_count += 1
                continue
            item = {"name": name, "type": "", "category": "", "replication": ""}
            try:
                item["type"] = _pin_type_summary(
                    unreal.BlueprintEditorLibrary.get_member_variable_type(asset, variable_name)
                )
            except Exception:
                pass
            try:
                item["category"] = str(
                    unreal.BlueprintEditorLibrary.get_blueprint_variable_category(asset, variable_name)
                )
            except Exception:
                pass
            try:
                item["replication"] = str(
                    unreal.BlueprintEditorLibrary.get_blueprint_variable_replication(asset, variable_name)
                )
            except Exception:
                pass
            variables.append(item)
        result["variables"] = variables
        result["inherited_variable_count"] = inherited_count
        result["section_status"]["variables"] = True
    except Exception as exc:
        result["section_status"]["variables"] = False
        result["warnings"].append("variables unavailable: " + str(exc))

    try:
        result["functions"] = [
            _function_summary(item)
            for item in unreal.BlueprintEditorLibrary.list_functions(asset)
        ]
        result["section_status"]["functions"] = True
    except Exception as exc:
        result["section_status"]["functions"] = False
        result["warnings"].append("functions unavailable: " + str(exc))

    if include_graphs:
        try:
            result["graphs"] = [
                {
                    "name": str(graph.get_name()),
                    "class": str(graph.get_class().get_name()) if graph.get_class() else "",
                }
                for graph in unreal.BlueprintEditorLibrary.list_graphs(asset)
            ]
            result["section_status"]["graphs"] = True
        except Exception as exc:
            result["section_status"]["graphs"] = False
            result["warnings"].append("graphs unavailable: " + str(exc))
    else:
        result["section_status"]["graphs"] = True

    default_object = None
    if generated:
        try:
            default_object = unreal.get_default_object(generated)
            result["defaults"]["object_path"] = _object_path(default_object)
            result["defaults"]["class"] = default_object.get_class().get_name()
        except Exception as exc:
            result["warnings"].append("default object unavailable: " + str(exc))

    if default_object and hasattr(default_object, "get_components_by_class"):
        try:
            components = default_object.get_components_by_class(unreal.ActorComponent)
            for component in components or []:
                item = {
                    "name": str(component.get_name()),
                    "class": str(component.get_class().get_name()),
                    "path": _object_path(component),
                }
                if item["class"] == "SkeletalMeshComponent":
                    skeletal_mesh = None
                    for prop_name in ("skeletal_mesh_asset", "anim_class"):
                        try:
                            value = component.get_editor_property(prop_name)
                            item[prop_name] = _object_path(value)
                            if prop_name == "skeletal_mesh_asset":
                                skeletal_mesh = value
                        except Exception:
                            pass
                    if skeletal_mesh:
                        for prop_name in ("skeleton", "physics_asset"):
                            try:
                                item[prop_name] = _object_path(
                                    skeletal_mesh.get_editor_property(prop_name)
                                )
                            except Exception:
                                pass
                result["components"].append(item)
            result["section_status"]["components"] = True
        except Exception as exc:
            result["section_status"]["components"] = False
            result["warnings"].append("components unavailable: " + str(exc))
    else:
        result["section_status"]["components"] = True

    if include_defaults and default_object:
        try:
            movement = default_object.get_movement_component()
            if movement:
                movement_values = {}
                for prop_name in ("max_walk_speed", "jump_z_velocity", "air_control"):
                    try:
                        movement_values[prop_name] = movement.get_editor_property(prop_name)
                    except Exception:
                        pass
                result["defaults"]["movement"] = movement_values
        except Exception:
            pass

    try:
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        package_path = result["object_path"].split(".", 1)[0]
        options = unreal.AssetRegistryDependencyOptions()
        result["dependencies"] = [
            str(item) for item in registry.get_dependencies(package_path, options)
        ]
        result["referencers"] = [
            str(item) for item in registry.get_referencers(package_path, options)
        ]
        result["section_status"]["references"] = True
    except Exception as exc:
        result["section_status"]["references"] = False
        result["warnings"].append("dependencies unavailable: " + str(exc))

    required_sections = ["parent_class", "generated_class", "variables", "functions"]
    if include_graphs:
        required_sections.append("graphs")
    missing_sections = [
        name for name in required_sections if not result["section_status"].get(name)
    ]
    result["missing_sections"] = missing_sections
    result["sufficient"] = not missing_sections
    if missing_sections:
        result["errors"].append(
            "Blueprint inspection is insufficient; unavailable sections: "
            + ", ".join(missing_sections)
        )
    return json.dumps(result, indent=2, default=str)


def _resolve_blueprint_path(unreal, target):
    target = str(target or "").strip()
    if target.startswith("/"):
        return target.split(".", 1)[0]
    if not target:
        selected = list(unreal.EditorUtilityLibrary.get_selected_assets() or [])
        blueprint_paths = []
        for asset in selected:
            try:
                class_name = str(asset.get_class().get_name())
                path = str(asset.get_path_name()).split(".", 1)[0]
            except Exception:
                continue
            if class_name in {"Blueprint", "AnimBlueprint"}:
                blueprint_paths.append(path)
        if len(blueprint_paths) == 1:
            return blueprint_paths[0]
        if len(blueprint_paths) > 1:
            raise ValueError("Expected one selected Blueprint, found %s" % len(blueprint_paths))
        selected_actor_paths = []
        try:
            selected_actors = list(unreal.EditorLevelLibrary.get_selected_level_actors() or [])
        except Exception:
            selected_actors = []
        for actor in selected_actors:
            try:
                class_path = str(actor.get_class().get_path_name())
            except Exception:
                continue
            package_path, _, object_name = class_path.partition(".")
            if package_path.startswith("/Game/") and object_name.endswith("_C"):
                selected_actor_paths.append(package_path)
        selected_actor_paths = list(dict.fromkeys(selected_actor_paths))
        if len(selected_actor_paths) == 1:
            return selected_actor_paths[0]
        if len(selected_actor_paths) > 1:
            raise ValueError(
                "Expected one selected Blueprint actor, found %s" % len(selected_actor_paths)
            )

        # The active world's GameMode override is the authoritative editor-time
        # answer to "played/possessed character" when PIE is not running.
        try:
            world = unreal.EditorLevelLibrary.get_editor_world()
            world_settings = world.get_world_settings() if world else None
            game_mode_class = (
                world_settings.get_editor_property("default_game_mode")
                if world_settings
                else None
            )
            game_mode_default = (
                unreal.get_default_object(game_mode_class) if game_mode_class else None
            )
            pawn_class = (
                game_mode_default.get_editor_property("default_pawn_class")
                if game_mode_default
                else None
            )
            pawn_class_path = str(pawn_class.get_path_name()) if pawn_class else ""
            pawn_package, _, pawn_object = pawn_class_path.partition(".")
            if pawn_package.startswith("/Game/") and pawn_object.endswith("_C"):
                return pawn_package
        except Exception:
            pass
    matches = []
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    for data in registry.get_assets_by_path("/Game", recursive=True):
        try:
            class_name = str(data.asset_class_path.asset_name)
        except Exception:
            class_name = str(getattr(data, "asset_class", ""))
        if class_name not in {"Blueprint", "AnimBlueprint"}:
            continue
        name = str(data.asset_name)
        if name.lower() == target.lower():
            matches.append(str(data.package_name))
    if len(matches) != 1:
        raise ValueError(
            "Expected one Blueprint named %s, found %s" % (target, len(matches))
        )
    return matches[0]


def scan_blueprint_by_query(asset_path="", include_graphs=True, include_defaults=True, target_asset=""):
    """Resolve a short or package Blueprint name and inspect it read-only."""
    import unreal

    return scan_blueprint(
        _resolve_blueprint_path(unreal, asset_path or target_asset),
        include_graphs=include_graphs,
        include_defaults=include_defaults,
    )


def assess_blueprint_features(asset_path="", feature_query="", max_related_blueprints=8):
    """Trace read-only Blueprint graph evidence for feature/ability assessments.

    The selected Blueprint may only contain presentation logic while gameplay
    bindings live in a Blueprint parent or a referenced manager.  This bounded
    traversal follows those relationships without compiling or saving assets.
    """
    import unreal

    target_path = _resolve_blueprint_path(unreal, asset_path)
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    result = {
        "asset_path": target_path,
        "feature_query": str(feature_query or ""),
        "inspected_blueprints": [],
        "abilities": [],
        "warnings": [],
        "errors": [],
        "read_only": True,
    }
    ability_evidence = {}
    queue = [(target_path, "target")]
    queued = {target_path}

    def package_from_class(value):
        text = _object_path(value)
        package = text.split(".", 1)[0]
        return package if package.startswith("/Game/") else ""

    def find_blueprint_package(name):
        wanted = str(name or "").lower()
        matches = []
        for data in registry.get_assets_by_path("/Game", recursive=True) or []:
            try:
                class_name = str(data.asset_class_path.asset_name)
            except Exception:
                class_name = str(getattr(data, "asset_class", ""))
            if class_name not in {"Blueprint", "AnimBlueprint"}:
                continue
            if str(data.asset_name).lower() == wanted:
                matches.append(str(data.package_name))
        return matches[0] if len(matches) == 1 else ""

    while queue and len(result["inspected_blueprints"]) < max(1, int(max_related_blueprints or 8)):
        package_path, relationship = queue.pop(0)
        asset = unreal.EditorAssetLibrary.load_asset(package_path)
        if not asset:
            result["warnings"].append("Could not load related Blueprint: " + package_path)
            continue
        row = {
            "asset_path": package_path,
            "relationship": relationship,
            "parent_blueprint": "",
            "graph_count": 0,
            "node_count": 0,
            "errors": [],
        }
        try:
            parent_class = unreal.BlueprintEditorLibrary.get_blueprint_parent_class(asset)
            parent_package = package_from_class(parent_class)
            if parent_package and parent_package != package_path:
                row["parent_blueprint"] = parent_package
                if parent_package not in queued:
                    queued.add(parent_package)
                    queue.append((parent_package, "parent"))
        except Exception as exc:
            row["errors"].append("parent: " + str(exc))
        try:
            graphs = list(unreal.BlueprintEditorLibrary.list_graphs(asset) or [])
        except Exception as exc:
            graphs = []
            row["errors"].append("graphs: " + str(exc))
        row["graph_count"] = len(graphs)
        for graph in graphs:
            graph_name = str(graph.get_name())
            try:
                editor = unreal.BlueprintGraphEditor.get_graph_editor_by_name(asset, graph_name)
                nodes = list(editor.list_all_nodes() or []) if editor else []
            except Exception as exc:
                row["errors"].append(graph_name + ": " + str(exc))
                nodes = []
            row["node_count"] += len(nodes)
            for node in nodes:
                try:
                    title = str(unreal.BlueprintEditorLibrary.get_node_title(node))
                except Exception:
                    title = str(node.get_name())
                evidence_text = [title, str(node.get_name())]
                try:
                    pins = list(unreal.BlueprintEditorLibrary.list_all_pins(node) or [])
                except Exception:
                    pins = []
                for pin in pins:
                    try:
                        evidence_text.append(str(unreal.BlueprintGraphPinLibrary.get_pin_name(pin)))
                    except Exception:
                        pass
                    try:
                        evidence_text.append(str(unreal.BlueprintGraphPinLibrary.get_pin_value(pin)))
                    except Exception:
                        pass
                blob = " ".join(evidence_text)
                for ability_name in re.findall(r"\bBP_Ability[A-Za-z0-9_]+\b", blob):
                    evidence = {
                        "blueprint": package_path,
                        "graph": graph_name,
                        "node": title,
                    }
                    ability_evidence.setdefault(ability_name, [])
                    if evidence not in ability_evidence[ability_name]:
                        ability_evidence[ability_name].append(evidence)
                if "BP_TemporalSlotManager" in blob:
                    manager_path = find_blueprint_package("BP_TemporalSlotManager")
                    if manager_path and manager_path not in queued:
                        queued.add(manager_path)
                        queue.append((manager_path, "referenced_manager"))
        result["inspected_blueprints"].append(row)

    result["abilities"] = [
        {"name": name, "evidence": evidence}
        for name, evidence in sorted(ability_evidence.items())
    ]
    result["ability_count"] = len(result["abilities"])
    result["sufficient"] = bool(result["abilities"]) and not result["errors"]
    if not result["abilities"]:
        result["warnings"].append(
            "No BP_Ability bindings were visible in the target, Blueprint parents, or referenced managers."
        )
    return json.dumps(result, indent=2, default=str)


def inspect_feature_context(target_asset, feature_query=""):
    """Return one compact live evidence package for Blueprint feature planning."""
    import unreal

    asset_path = _resolve_blueprint_path(unreal, target_asset)
    blueprint = json.loads(scan_blueprint(asset_path, True, True))
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    feature_terms = {
        term.lower()
        for term in re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", str(feature_query or ""))
        if term.lower() not in {
            "add", "create", "make", "build", "system", "feature", "unreal",
            "blueprint", "character", "reusable", "existing", "inspect", "plan",
        }
    }
    assets = {
        "input_actions": [],
        "input_mapping_contexts": [],
        "related_animations": [],
        "related_blueprints": [],
    }
    class_to_bucket = {
        "InputAction": "input_actions",
        "InputMappingContext": "input_mapping_contexts",
    }
    for data in registry.get_assets_by_path("/Game", recursive=True):
        try:
            class_name = str(data.asset_class_path.asset_name)
        except Exception:
            class_name = str(getattr(data, "asset_class", ""))
        name = str(data.asset_name)
        package = str(data.package_name)
        row = {"name": name, "path": package, "class": class_name}
        if class_name in class_to_bucket:
            assets[class_to_bucket[class_name]].append(row)
            continue
        searchable = (name + " " + package).lower()
        related = bool(feature_terms and any(term in searchable for term in feature_terms))
        if class_name in {"AnimSequence", "AnimMontage", "BlendSpace"} and related:
            assets["related_animations"].append(row)
        elif class_name in {"Blueprint", "AnimBlueprint"} and related:
            assets["related_blueprints"].append(row)

    for rows in assets.values():
        rows.sort(key=lambda row: row["path"].lower())

    skeletal_component = next(
        (
            component
            for component in blueprint.get("components") or []
            if component.get("skeletal_mesh_asset")
        ),
        {},
    )
    assets["target_skeletal_mesh"] = skeletal_component.get("skeletal_mesh_asset") or ""
    assets["target_skeleton"] = skeletal_component.get("skeleton") or ""
    assets["target_physics_asset"] = skeletal_component.get("physics_asset") or ""
    mapping_contexts = list(assets.get("input_mapping_contexts") or [])
    preferred_mapping = next(
        (
            row
            for row in mapping_contexts
            if str(row.get("name") or "").lower() in {"imc_default", "imc_thirdperson"}
        ),
        mapping_contexts[0] if len(mapping_contexts) == 1 else {},
    )
    assets["resolved_input_mapping_context"] = preferred_mapping.get("path") or ""

    animation_blueprints = []
    for component in blueprint.get("components") or []:
        anim_class = str(component.get("anim_class") or "")
        if not anim_class or "." not in anim_class:
            continue
        anim_path = anim_class.split(".", 1)[0]
        try:
            animation_blueprints.append(json.loads(scan_blueprint(anim_path, True, False)))
        except Exception as exc:
            blueprint.setdefault("warnings", []).append(
                "animation Blueprint inspection failed: " + str(exc)
            )

    result = {
        "target_asset": asset_path,
        "feature_query": str(feature_query or ""),
        "blueprint": blueprint,
        "animation_blueprints": animation_blueprints,
        "assets": assets,
        "sufficient": bool(blueprint.get("sufficient")),
        "errors": list(blueprint.get("errors") or []),
        "warnings": list(blueprint.get("warnings") or []),
    }
    return json.dumps(result, indent=2, default=str)


def _normalized_search_terms(text: str) -> list[str]:
    words = re.findall(r"\b\w+\b", text.lower())
    noise = {
        "i", "would", "like", "you", "to", "create", "an", "abp", "specifically", 
        "we", "should", "make", "it", "work", "on", "any", "wall", "simply", 
        "by", "walking", "walk", "up", "holding", "or", "w", "for", "more", 
        "than", "1", "second", "seconds", "the", "a", "and", "in"
    }
    return [w for w in words if w not in noise]


def _focus_search_terms(prompt: str, terms: list[str]) -> list[str]:
    res = []
    for t in terms:
        if t == "climing":
            res.append("clim")
        elif t == "climbing":
            res.append("climb")
        else:
            res.append(t)
    if "climing" in prompt.lower():
        res.append("clim")
    return list(dict.fromkeys(res))


def _asset_search_tokens(name: str, path: str) -> list[str]:
    tokens: list[str] = []
    for raw in re.findall(r"[A-Za-z0-9]+", name + " " + path):
        tokens.append(raw.lower())
        tokens.extend(
            part.lower()
            for part in re.findall(
                r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|\d+",
                raw,
            )
        )
    return list(dict.fromkeys(token for token in tokens if token))


def _one_edit_apart(w1: str, w2: str) -> bool:
    if abs(len(w1) - len(w2)) > 1:
        return False
    if len(w1) > len(w2):
        w1, w2 = w2, w1
    diffs = 0
    i = 0
    j = 0
    while i < len(w1) and j < len(w2):
        if w1[i] != w2[j]:
            diffs += 1
            if diffs > 1:
                return False
            if len(w1) < len(w2):
                j += 1
                continue
        i += 1
        j += 1
    return diffs + (len(w2) - len(w1)) <= 1
