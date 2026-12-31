"""Contract bindings for Unreal edits whose effects can be re-read after a restart.

Selectors are derived only from the reviewed arguments. No result handles or
receipts are required. The editor checks object relationships and collection
membership. The controller compares reflected fields against original values.
"""
from __future__ import annotations

from dataclasses import replace


def readback_conflict(operation: str, params: dict, body: object) -> str:
    """Reject missing, stale, mismatched or malformed Unreal observations."""
    from unreal_tools.change_inspection import _observation, _package, inspect_effect, inspect_project_settings
    from unreal_tools.assets import object_path

    readers = {"verification.inspect_effect": inspect_effect,
               "verification.inspect_project_settings": inspect_project_settings}
    if operation not in readers or not isinstance(body, dict) or body.get("ok") is not True:
        return "Unreal did not return an independent inspection."
    facts = body.get("facts")
    if not isinstance(facts, dict) or not facts:
        return "Unreal did not return any measured properties."
    try:
        expected = _observation(readers[operation], params, facts)
        if body.get("observation_digest") != expected["observation_digest"]:
            return "Unreal returned an observation for different selectors or changed measurements."
        kind = params["kind"]
        if kind == "pie_stopped":
            if (params["target"] != "current_editor" or facts.get("active") is not False
                    or facts.get("pie_worlds") != [] or facts.get("all_pie_worlds") != []
                    or facts.get("stopped") is not True or facts["map"] != _package(facts["map"])):
                return "The reviewed editor has not confirmed PIE shutdown."
        elif kind == "skeletal_fbx":
            from unreal_tools.change_inspection import _check_skeletal_fbx, _skeletal_fbx_request

            _check_skeletal_fbx(*_skeletal_fbx_request(params), facts)
        elif kind in {"fbx_animation", "animation_import"}:
            from unreal_tools.change_inspection import _animation_fbx_request, _check_animation_fbx

            _check_animation_fbx(*_animation_fbx_request(params), facts)
        elif kind == "texture_set":
            from unreal_tools.change_inspection import _check_texture_set, _texture_request

            _check_texture_set(_texture_request(params), facts)
        elif kind == "expression_gate":
            from unreal_tools.change_inspection import _check_expression_gate, _expression_gate_request

            _check_expression_gate(*_expression_gate_request(params), facts)
        elif kind == "literal_gate":
            from unreal_tools.change_inspection import _check_literal_gate, _literal_gate_request

            _check_literal_gate(*_literal_gate_request(params), facts)
        elif kind == "debug_blueprints":
            from unreal_tools.change_inspection import _check_debug_blueprints, _debug_request

            _check_debug_blueprints(_debug_request(params), facts)
        elif kind in {"widget_canvas", "widget_spec"}:
            from unreal_tools.change_inspection import _check_widget, _widget_request

            _check_widget(*_widget_request(params), facts)
        elif kind == "replication":
            from unreal_tools.change_inspection import _check_replication, _replication_request

            _check_replication(*_replication_request(params), facts)
        elif kind in {"emitter_setting", "module_input"}:
            from unreal_tools.change_inspection import _check_niagara, _niagara_request

            _check_niagara(*_niagara_request(params), facts)
        elif kind in {"body_setting", "constraint_setting"}:
            from unreal_tools.change_inspection import _check_physics_setting, _physics_request

            _check_physics_setting(*_physics_request(params), facts)
        elif kind in {"tree_baseline", "tree_waits", "tree_tasks"}:
            from unreal_tools.change_inspection import _check_tree, _tree_request

            _check_tree(*_tree_request(params), facts)
        elif kind in {"control_default", "control_setting"}:
            from unreal_tools.change_inspection import _check_control_value, _control_request

            _check_control_value(*_control_request(params), facts)
        elif kind == "blendspace":
            from unreal_tools.change_inspection import _blendspace_request, _check_blendspace

            _check_blendspace(*_blendspace_request(params), facts)
        elif kind == "anim_blueprint":
            from unreal_tools.change_inspection import _anim_blueprint_targets, _check_anim_blueprint

            package, skeleton = _anim_blueprint_targets(
                params["target"], params["subject"], params["field"], params["require_saved"])
            _check_anim_blueprint(package, skeleton, facts)
        elif kind in {"compile", "compile_saved"}:
            target = object_path(_package(params["target"]))
            if facts.get("object_path") != target or facts.get("generated_class") != target + "_C":
                return "Unreal compiled class and reviewed Blueprint differ."
        elif kind in {"pose_database", "pose_schema", "pose_channel", "pose_add", "pose_remove",
                      "pose_state", "rig_link"}:
            if facts.get("object_path") != object_path(_package(params["target"])):
                return "Unreal returned another animation asset."
        elif kind in {"loaded", "level", "validation_map", "pawn"}:
            if facts.get("map") != _package(params["target"]):
                return "Unreal observed a different level."
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return "Unreal returned malformed inspection data."
    return ""


def _widget_inspection_schema():
    name = {"type": "string", "pattern": r"^(?![Nn][Oo][Nn][Ee]$)[A-Za-z_]\w*$"}
    text = {"type": "string", "minLength": 1, "pattern": r"^[^\u0000]+$"}
    pair = {"type": "array", "minItems": 2, "maxItems": 2, "items": {
        "type": "number", "minimum": -3.4028234663852886e38, "maximum": 3.4028234663852886e38,
    }}
    rows = {
        "type": "array", "minItems": 2, "maxItems": 2,
        "prefixItems": [
            {"type": "object", "additionalProperties": False, "required": ["id", "class"],
             "properties": {"id": name, "class": {"const": "CanvasPanel"}, "name": name, "parent": {"const": ""}}},
            {"type": "object", "additionalProperties": False,
             "required": ["id", "class", "parent", "text", "position", "auto_size"],
             "properties": {"id": name, "class": {"const": "TextBlock"}, "name": name, "parent": name,
                            "text": text, "position": pair, "size": pair, "auto_size": {"type": "boolean"}}},
        ],
    }
    return {
        "if": {"properties": {"kind": {"enum": ["widget_canvas", "widget_spec"]}}},
        "then": {
            "required": ["subject", "require_saved"],
            "properties": {
                "target": {"type": "string", "pattern": r"^/Game/(?:[A-Za-z_]\w*/)*[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?$"},
                "extra": {"type": "null"}, "slot": {"type": "null"}, "options": {"type": "null"},
                "require_saved": {"const": True},
            },
            "if": {"properties": {"kind": {"const": "widget_canvas"}}},
            "then": {"required": ["field", "detail"], "properties": {"subject": name, "field": name, "detail": text}},
            "else": {"properties": {
                "field": {"type": "null"}, "detail": {"type": "null"},
                "subject": {**rows, "type": ["array", "object"], "additionalProperties": False,
                            "required": ["widgets"], "properties": {"widgets": rows}},
            }},
        },
    }


def _debug_inspection_schema():
    path = {"type": "string", "pattern": r"^/Game/(?:[A-Za-z_]\w*/)*([A-Za-z_]\w*)\.\1$"}
    return {
        "if": {"properties": {"kind": {"const": "debug_blueprints"}}},
        "then": {
            "required": ["subject", "field", "require_saved"],
            "properties": {
                "target": {"type": "array", "minItems": 1, "uniqueItems": True, "items": path},
                "subject": {"const": True}, "field": {"const": "/Game/"}, "require_saved": {"const": True},
                "detail": {"type": "null"}, "extra": {"type": "null"},
                "slot": {"type": "null"}, "options": {"type": "null"},
            },
        },
        "else": _widget_inspection_schema(),
    }


def _skeletal_fbx_inspection_schema(source):
    name = (r"^(?![Nn][Oo][Nn][Ee]$)(?![Ss][Kk][Mm]?_|[Pp][Hh][Yy][Ss]_)"
            r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*$")
    return {
        "if": {"properties": {"kind": {"const": "skeletal_fbx"}}},
        "then": {
            "required": ["subject", "field", "detail", "extra", "slot", "options", "require_saved"],
            "properties": {
                "target": {"type": "string", "pattern": r"^/Game(?:/[A-Za-z_][A-Za-z0-9_]*)+$"},
                "subject": {"type": "string", "pattern": source}, "field": {"type": "string", "pattern": name},
                "detail": {"const": ""}, "extra": {"enum": ["create_new", "use_existing"]},
                "options": {"type": "boolean"}, "require_saved": {"const": True},
            },
            "if": {"properties": {"extra": {"const": "create_new"}}},
            "then": {"properties": {"slot": {"const": ""}}},
            "else": {"properties": {"slot": {"type": "string", "pattern": r"^/Game(?:/[\w-]+)+(?:\.[\w-]+)?$"},
                                    "options": {"const": False}}},
        },
        "else": _debug_inspection_schema(),
    }


def _animation_fbx_inspection_schema():
    source = (r'^(?:[A-Za-z]:)?[\\/](?:(?!\.{1,2}[\\/])[^\\/:*?"<>|%$\x00-\x1f]+[\\/])*'
              r'[A-Za-z_][A-Za-z0-9_]*\.[Ff][Bb][Xx]$')
    return {
        "if": {"properties": {"kind": {"enum": ["fbx_animation", "animation_import"]}}},
        "then": {
            "required": ["subject", "field", "detail", "extra", "require_saved"],
            "properties": {
                "target": {"type": "string", "pattern": r"^/Game(?:/[A-Za-z_][A-Za-z0-9_]*)+$"},
                "subject": {"type": "string", "pattern": source},
                "field": {"type": "string", "pattern": r"^/Game(?:/[\w-]+)+(?:\.[\w-]+)?$"},
                "extra": {"type": "boolean"}, "options": {"type": "null"}, "require_saved": {"const": True},
            },
            "if": {"properties": {"kind": {"const": "fbx_animation"}}},
            "then": {"required": ["slot"], "properties": {"detail": {"enum": ["animation", "anim"]},
                                                         "slot": {"const": False}}},
            "else": {"properties": {"detail": {"const": ""}, "slot": {"type": "null"}}},
        },
        "else": _skeletal_fbx_inspection_schema(source),
    }


def _texture_set_inspection_schema():
    filename = (r'^(?:[A-Za-z]:)?[\\/](?:(?!\.{1,2}[\\/])[^\\/:*?"<>|\x00-\x1f]+[\\/])*'
                r'[A-Za-z_][A-Za-z0-9_]*\.[Pp][Nn][Gg]$')
    return {
        "if": {"properties": {"kind": {"const": "texture_set"}}},
        "then": {
            "required": ["subject", "field", "require_saved"],
            "properties": {
                "target": {"type": "string", "pattern": r"^/Game(?:/[A-Za-z_][A-Za-z0-9_]*)+$"},
                "subject": {"type": ["string", "array"], "pattern": filename, "minItems": 1, "uniqueItems": True,
                            "items": {"type": "string", "pattern": filename}},
                "field": {"const": False}, "detail": {"type": "null"}, "extra": {"type": "null"},
                "slot": {"type": "null"}, "options": {"type": "null"}, "require_saved": {"const": True},
            },
        },
        "else": _animation_fbx_inspection_schema(),
    }


def _literal_gate_inspection_schema():
    return {
        "if": {"properties": {"kind": {"const": "literal_gate"}}},
        "then": {
            "required": ["subject", "field", "detail", "extra", "require_saved"],
            "properties": {
                "target": {"type": "string", "pattern": r"^/[\w-]+(?:/[\w-]+)+(?:\.[\w-]+)?$"},
                "subject": {"type": "string", "pattern": r"^(?![Nn][Oo][Nn][Ee]$)[A-Za-z_]\w*$"},
                "field": {"enum": ["True", "False"]}, "detail": {"const": []}, "extra": {"const": False},
                "slot": {"type": "null"}, "options": {"type": "null"}, "require_saved": {"const": True},
            },
        },
        "else": {
            "if": {"properties": {"kind": {"const": "expression_gate"}}},
            "then": {"required": ["subject", "field", "detail", "extra", "require_saved"],
                     "properties": {
                         "target": {"type": "string", "pattern": r"^/[\w-]+(?:/[\w-]+)+(?:\.[\w-]+)?$"},
                         "subject": {"type": "string", "pattern": r"^[A-Za-z]\w*$"},
                         "field": {"type": "string", "minLength": 1, "maxLength": 2000},
                         "detail": {"type": "array", "minItems": 1, "maxItems": 6, "items": {
                             "type": "object", "required": ["name"], "additionalProperties": False,
                             "properties": {"name": {"type": "string"}, "default_value": {"type": "boolean"},
                                            "instance_editable": {"type": "boolean"}}}},
                         "extra": {"const": False}, "require_saved": {"const": True},
                         "slot": {"type": "null"}, "options": {"type": "null"}}},
            "else": _texture_set_inspection_schema(),
        },
    }


def _replication_inspection_schema():
    return {
        "if": {"properties": {"kind": {"const": "replication"}}},
        "then": {
            "required": ["subject", "field", "detail", "extra", "require_saved"],
            "properties": {
                "target": {"type": "string", "pattern": r"^/[\w-]+(?:/[\w-]+)+(?:\.[\w-]+)?$"},
                "subject": {"type": "array", "uniqueItems": True,
                            "items": {"type": "string", "pattern": r"^(?![Nn][Oo][Nn][Ee]$)[A-Za-z_]\w*$"}},
                "field": {"const": []}, "detail": {"const": []}, "extra": {"const": True},
                "slot": {"type": "null"}, "options": {"type": "null"}, "require_saved": {"const": True},
            },
        },
        "else": _literal_gate_inspection_schema(),
    }


def _niagara_inspection_schema():
    name = {"type": "string", "pattern": r"^(?![Nn][Oo][Nn][Ee]$)(?!.*\u0000)\S(?:.*\S)?$"}
    unused = {"type": "null"}
    return {
        "if": {"properties": {"kind": {"enum": ["emitter_setting", "module_input"]}}},
        "then": {
            "required": ["subject", "field", "detail", "require_saved"],
            "properties": {"target": {"type": "string", "pattern": r"^/[\w-]+(?:/[\w-]+)+(?:\.[\w-]+)?$"},
                           "subject": name, "require_saved": {"const": True}},
            "if": {"properties": {"kind": {"const": "emitter_setting"}}},
            "then": {"properties": {"field": {"const": "SimTarget"}, "detail": {"enum": ["CPUSim", "GPUComputeSim"]},
                                    "extra": unused, "slot": unused, "options": unused}},
            "else": {
                "required": ["extra", "slot", "options"],
                "properties": {
                    "field": {"enum": ["EmitterSpawnScript", "EmitterUpdateScript",
                                       "ParticleSpawnScript", "ParticleUpdateScript"]},
                    "detail": name, "extra": name, "options": {"enum": ["auto", "int", "float"]},
                    "slot": {"type": "number", "minimum": -3.4028234663852886e38, "maximum": 3.4028234663852886e38},
                },
                "if": {"properties": {"options": {"const": "int"}}},
                "then": {"properties": {"slot": {"type": "integer", "minimum": -2147483648, "maximum": 2147483647}}},
            },
        },
        "else": _replication_inspection_schema(),
    }


def _blendspace_inspection_schema():
    path = {"type": "string", "pattern": r"^/[\w-]+(?:/[\w-]+)+(?:\.[\w-]+)?$"}
    number = {"type": "number", "minimum": -3.4028234663852886e38, "maximum": 3.4028234663852886e38}
    axis = {
        "type": "object", "additionalProperties": False,
        "properties": {"name": {"type": "string", "pattern": r"\S"}, "min": number, "max": number,
                       "grid_num": {"type": "integer", "minimum": 1, "maximum": 2147483647},
                       "snap_to_grid": {"type": "boolean"}, "wrap_input": {"type": "boolean"}},
        "if": {"minProperties": 1},
        "then": {"required": ["name", "min", "max", "grid_num"]},
    }
    sample = {
        "type": "object", "additionalProperties": False, "required": ["animation_path", "position"],
        "properties": {"animation_path": path,
                       "position": {"type": "array", "minItems": 2, "maxItems": 3,
                                    "prefixItems": [number, number, {"const": 0}]}},
    }
    return {
        "if": {"properties": {"kind": {"const": "blendspace"}}},
        "then": {
            "required": ["subject", "field", "detail", "extra", "slot", "require_saved"],
            "properties": {"target": path, "subject": path,
                           "field": {"type": "array", "items": sample, "uniqueItems": True},
                           "detail": {"type": "array", "items": path}, "extra": axis, "slot": axis,
                           "options": {"type": "null"}, "require_saved": {"const": True}},
            "if": {"properties": {"field": {"minItems": 1}}},
            "then": {"properties": {"detail": {"maxItems": 0}}},
            "else": {"properties": {"detail": {"minItems": 1}}},
        },
        "else": _niagara_inspection_schema(),
    }


def _physics_inspection_schema():
    # Core can be installed without the Unreal tools bundle. The offline
    # contract test compares this projection to the host's typed field list.
    def scope(flags, numbers, limited, limits):
        return {
            "properties": {"field": {"enum": [*flags, *numbers]}},
            "if": {"properties": {"field": {"enum": flags}}},
            "then": {"properties": {"detail": {"type": "boolean"}, "extra": {"enum": ["auto", "bool"]}}},
            "else": {
                "properties": {"detail": {"type": "number", "minimum": 0, "maximum": 3.4028234663852886e38},
                               "extra": {"enum": ["auto", "float"]}},
                "if": {"properties": {"field": {"enum": limited}}},
                "then": {"properties": {"detail": limits}},
            },
        }

    return {
        "if": {"properties": {"kind": {"enum": ["body_setting", "constraint_setting"]}}},
        "then": {
            "required": ["subject", "field", "detail", "extra", "require_saved"],
            "properties": {"target": {"type": "string", "pattern": r"^/[\w-]+(?:/[\w-]+)+(?:\.[\w-]+)?$"},
                           "subject": {"type": "string", "pattern": r"^\S(?:.*\S)?$"}, "require_saved": {"const": True}},
            "if": {"properties": {"kind": {"const": "body_setting"}}},
            "then": scope(["use_ccd", "notify_rigid_body_collision", "inertia_conditioning"],
                          ["linear_damping", "angular_damping", "mass_scale", "stabilization_threshold_multiplier"],
                          ["mass_scale"], {"minimum": 0.001}),
            "else": scope(["scale_linear_limits", "parent_dominates", "enable_mass_conditioning"],
                          ["projection_linear_alpha", "projection_angular_alpha", "contact_transfer_scale"],
                          ["projection_linear_alpha", "projection_angular_alpha"], {"maximum": 1}),
        },
        "else": _blendspace_inspection_schema(),
    }


def _tree_inspection_schema():
    """Admit only complete, saved runtime task specifications to recovery."""
    value = {"type": "number", "minimum": 0, "maximum": 3.4028234663852886e38}
    task = {"type": "object", "required": ["type"], "additionalProperties": False,
            "properties": {"type": {"enum": ["wait", "move_to", "moveto"]}, "seconds": value,
                           "wait_seconds": value, "acceptable_radius": value,
                           "blackboard_key": {"type": "string", "minLength": 1}},
            "if": {"properties": {"type": {"const": "wait"}}},
            "then": {"maxProperties": 2, "oneOf": [{"required": ["seconds"]}, {"required": ["wait_seconds"]}]},
            "else": {"required": ["blackboard_key"], "properties": {"seconds": False, "wait_seconds": False}}}
    return {
        "if": {"properties": {"kind": {"enum": ["tree_baseline", "tree_waits", "tree_tasks"]}}},
        "then": {
            "required": ["subject", "field", "require_saved"],
            "properties": {"target": {"type": "string"}, "subject": {"type": "string"},
                           "require_saved": {"const": True}},
            "if": {"properties": {"kind": {"const": "tree_baseline"}}},
            "then": {"properties": {"field": value, "detail": {"type": "null"}}},
            "else": {
                "required": ["detail"],
                "properties": {"field": {"type": "array", "minItems": 1}, "detail": {"enum": ["sequence", "selector"]}},
                "if": {"properties": {"kind": {"const": "tree_tasks"}}},
                "then": {"properties": {"subject": {"minLength": 1}, "field": {"items": task}}},
                "else": {"properties": {"field": {"items": value}}},
            },
        },
        "else": _physics_inspection_schema(),
    }


def register_effect_queries(operations, operation_type):
    reader = "verification.inspect_effect"
    kinds = set()
    selectors = ("subject", "field", "detail", "extra", "slot", "options")

    def bind(writer, kind, target, *fields, saved=False, measured, checks=None, identity_params=None):
        operation = operations[writer]
        params = dict(zip(selectors, fields))
        literals = {"kind": kind}
        if target is None:
            literals["target"] = "current_editor"
        else:
            params = {"target": target, **params}
        if isinstance(saved, str):
            params["require_saved"] = saved
        elif saved:
            literals["require_saved"] = True
        checks = checks or {}
        names = set(operation.required).union(operation.optional)
        missing = (set(params.values()) | set(checks.values())) - names
        if (not operation.mutates_project or operation.inspection or missing
                or len(fields) > len(selectors) or kind in kinds):
            raise ValueError(f"Invalid or duplicate readback for {writer}: {sorted(missing)}")
        kinds.add(kind)
        if identity_params is not None and (not identity_params or set(identity_params) - set(params.values())):
            raise ValueError(f"Invalid target identity for {writer}")
        operations[writer] = replace(operation, inspection={
            **({"identity_params": list(identity_params)} if identity_params else {}),
            "operation": reader, "params": params, "literal_params": literals, "per_stage": True,
            "checks": {"facts." + key: parameter for key, parameter in checks.items()},
            "required_checks": list(checks.values()),
            "assertions": {"facts." + measured: {"truthy": True}},
        })

    bind("runtime.pie_end", "pie_stopped", None, measured="stopped")
    bind("navigation.load_level", "loaded", "level_path", measured="map", checks={"map": "level_path"})
    bind("validate.references", "references", "paths", "compile_blueprints", saved="save",
         measured="dependencies")
    bind("project.debug", "debug_blueprints", "paths", "compile_blueprints", "directory",
         saved="save", measured="blueprints")
    bind("widget.author_canvas_text", "widget_canvas", "widget_blueprint_path", "root_name", "text_name", "text",
         saved="save", measured="root", checks={"text": "text"})
    bind("widget.author_from_spec", "widget_spec", "widget_blueprint_path", "widgets", saved="save", measured="root")
    bind("level.save", "level", "expected_package", saved=True,
         measured="map", checks={"map": "expected_package"})
    bind("level.set_selected_actors", "selection", "query", measured="selection")
    bind("level.organize_actors", "folders", "actor_specs", saved="save", measured="actors")
    bind("level.place_player_pawn", "pawn", "map_path", "label", saved=True, measured="player_class",
         checks={"map": "map_path", "player_class": "blueprint_path", "label": "label", "location": "location"})
    bind("physics.set_collision_profile", "collision", "actor_query", "component_name",
         measured="components", checks={"profile": "profile_name"})
    bind("asset.save", "saved_assets", "asset_paths", measured="packages")
    bind("skeletal.import_fbx", "skeletal_fbx", "destination_path", "source_file", "rig_name",
         "existing_skeletal_mesh_path", "skeleton_mode", "existing_skeleton_path", "create_physics_asset",
         saved=True, measured="hierarchy")
    bind("asset.import_fbx_verified", "fbx_animation", "destination_path", "source_file", "skeleton_path", "subject",
         "replace_existing", "assemble_lods", saved="save", measured="tracks")
    bind("animation.import_verified", "animation_import", "destination_path", "anim_path", "skeleton_path",
         "destination_name", "replace_existing", saved=True, measured="tracks")
    bind("asset.import_textures_verified", "texture_set", "destination_path", "source_files", "replace_existing",
         saved="save", measured="textures")

    bind("retarget.create_ik_rig", "ik_rig", "skeletal_mesh_path", "save_path",
         measured="skeletal_mesh", checks={"skeletal_mesh": "skeletal_mesh_path"})
    bind("retarget.create_ik_retargeter", "ik_pair", "save_path", measured="source",
         checks={"source": "source_ik_rig_path", "target": "target_ik_rig_path"})
    bind("retarget.add_ik_chain", "ik_chain", "ik_rig_path", "chain_name", measured="name",
         checks={"name": "chain_name", "start": "start_bone", "end": "end_bone"})
    bind("retarget.set_chain_mapping", "ik_mapping", "retargeter_path", "target_chain",
         measured="source_chain", checks={"source_chain": "source_chain"})
    bind("retarget.set_root_settings", "ik_root", "retargeter_path", measured="asset",
         checks={"blend_to_source": "blend_height", "scale_horizontal": "scale_factor",
                 "scale_vertical": "scale_factor"})
    bind("retarget.set_profile_property", "ik_setting", "retargeter_path", "profile_name",
         "property_name", measured="asset", checks={"value": "value"})

    bind("physics.set_body_property", "body_setting", "asset_path", "body_name", "property_name", "value",
         "value_type", saved="save", measured="owner_path", checks={"field": "property_name"})
    bind("physics.set_constraint_property", "constraint_setting", "asset_path", "constraint_name", "property_name",
         "value", "value_type", saved="save", measured="owner_path", checks={"field": "property_name"})
    bind("physics.create_physics_asset", "physics_asset", "skeletal_mesh_path", "save_path", measured="asset")
    bind("physics.add_body", "body", "physics_asset_path", "bone_name", "shape_type", measured="body")
    bind("physics.add_constraint", "constraint", "physics_asset_path", "bone_name_a", "bone_name_b",
         measured="constraint")
    bind("physics.add_profile", "profile", "asset_path", "profile_name", "profile_type", "assign_all",
         measured="profile")
    bind("physics.remove_profile", "profile_removed", "asset_path", "profile_name", "profile_type",
         measured="absence_confirmed")

    bind("unreal.create_blendspace", "blendspace", "asset_path", "skeleton_path", "samples", "animation_paths",
         "axis_x", "axis_y", saved="save", measured="samples")
    bind("animation.create_anim_bp", "anim_blueprint", "asset_path", "skeleton_path", "template",
         saved=True, measured="generated_class")
    bind("blueprint.set_boolean_expression", "literal_gate", "blueprint_path", "graph_name", "expression",
         "variables", "preserve_existing", saved="save", measured="graph", checks={"function": "graph_name"})
    kinds.add("expression_gate")
    gate = operations["blueprint.set_boolean_expression"]
    operations[gate.key] = replace(gate, inspection={
        **gate.inspection, "identity_params": ["blueprint_path", "graph_name"],
        "reader_variants": [{"parameter": "field", "except_values": ["True", "False"],
                             "literal_params": {"kind": "expression_gate"}}],
    })
    bind("blueprint.configure_replication", "replication", "blueprint_path", "replicated_variables",
         "rep_notify_variables", "server_rpc_functions", "reliable", saved="save", measured="actor_replicates")
    bind("blueprint.compile", "compile", "asset_path", saved="save", measured="generated_class")
    bind("blueprint.compile_and_save", "compile_saved", "asset_path", saved=True, measured="generated_class")
    bind("blueprint.create_from_template", "subclass", "asset_path", "template", "parent_class",
         "parameters", saved="save", measured="parent", identity_params=("asset_path", "template"))
    bind("blueprint.add_component", "component", "blueprint_path", "component_name", "component_class",
         "asset_path", "parent_component", "socket_name", "attach_bone", saved="save", measured="component")
    bind("blueprint.connect_node_pins", "pins", "blueprint_path", "graph_name", "source_node",
         "source_pin", "target_node", "target_pin", saved="save", measured="connection_count")
    bind("input.create_action", "action", "asset_path", "value_type", "description",
         saved="save", measured="value_type")
    bind("input.create_mapping_context", "mapping_context", "asset_path", saved="save", measured="class")
    bind("input.add_mapping", "mapping", "mapping_context_path", "action_path", "key_name",
         saved="save", measured="keys")

    bind("pcg.create_grid_transform_graph", "grid", "graph_path", saved="save", measured="edges",
         checks={"extents": "grid_extents", "cell": "cell_size", "offset_min": "offset", "offset_max": "offset"})
    bind("behavior_tree.author_baseline", "tree_baseline", "behavior_tree_path", "blackboard_path", "wait_seconds",
         saved="save", measured="tasks")
    bind("behavior_tree.author_wait_graph", "tree_waits", "behavior_tree_path", "blackboard_path", "wait_seconds",
         "composite_type", saved="save", measured="tasks")
    bind("behavior_tree.author_task_graph", "tree_tasks", "behavior_tree_path", "blackboard_path", "tasks",
         "composite_type", saved="save", measured="tasks")
    bind("blackboard.set_schema", "blackboard", "asset_path", "keys", "replace_existing",
         saved="save", measured="keys")
    bind("sound_cue.create_from_wave", "sound", "asset_path", saved=True, measured="wave",
         checks={"wave": "sound_wave_path", "looping": "looping", "volume": "volume_multiplier",
                 "pitch": "pitch_multiplier"})
    bind("asset.create_by_class_path", "reflected", "asset_path", "initial_properties", measured="class_path",
         checks={"values": "initial_properties", "class_path": "class_path"})
    bind("material.create", "material", "asset_path", saved=True, measured="domain")
    bind("domain_asset.create", "domain", "asset_path", "asset_type", saved=True, measured="class_path")
    bind("data_table.create_from_rows", "table", "asset_path", saved=True, measured="rows",
         checks={"struct": "row_struct_path", "rows": "rows"})
    bind("motion_matching.create_database", "pose_database", "asset_path", "skeleton_path", "animation_paths",
         "schema_path", "sample_rate", saved=True, measured="schema", checks={"sample_rate": "sample_rate"})
    bind("motion_matching.create_schema", "pose_schema", "asset_path", "skeleton_path", "channels", "sample_rate",
         saved=True, measured="skeleton", checks={"sample_rate": "sample_rate"})
    bind("motion_matching.add_schema_channel", "pose_channel", "schema_path", "channel_name", "channel_type",
         "settings", saved=True, measured="channel")
    bind("motion_matching.add_animation", "pose_add", "database_path", "animation_path",
         saved=True, measured="animation")
    bind("motion_matching.remove_animation", "pose_remove", "database_path", "animation_path",
         saved=True, measured="absence_confirmed")
    bind("motion_matching.add_state_animations", "pose_state", "database_path", "animation_paths", "state_tag",
         saved=True, measured="animations", checks={"state_tag": "state_tag"})
    bind("motion_matching.set_database_property", "database_setting", "database_path", "property_name",
         saved=True, measured="object_path", checks={"value": "value"})
    bind("sequencer.create_level_sequence", "sequence", "destination_path", "sequence_name",
         measured="class_path", checks={"name": "sequence_name"})
    bind("sequencer.delete_track", "track_removed", "sequence_path", "track_name", saved=True,
         measured="absence_confirmed")

    bind("blueprint.add_function", "function", "blueprint_path", "function_name", "inputs", "outputs",
         saved="save", measured="entry")
    bind("blueprint.add_custom_events", "events", "bp_path", "event_names", "defer_compile", measured="events")
    bind("blueprint.apply_graph_spec", "graph", "blueprint_path", "graph_name", "graph_spec",
         saved="save", measured="nodes")
    bind("gameplay.create_gameplay_ability", "ability", "ability_name", "save_path", saved=True, measured="parent")
    bind("pcg.apply_graph_spec", "pcg_spec", "graph_path", "nodes", "edges", "clear_existing",
         saved="save", measured="nodes")
    bind("skeletal.configure_distance_lods", "distance", "skeletal_mesh_path", "lod_count", "triangle_ratios",
         "screen_sizes", saved="save", measured="lods", checks={"count": "lod_count"})
    bind("sequencer.create_float_track", "float_track", "sequence_path", "track_name", "keys",
         saved="save", measured="keys", checks={"rate": "display_rate"})
    bind("sequencer.author_camera_cuts", "cuts", "sequence_path", "cameras",
         saved="save", measured="cameras", checks={"rate": "display_rate"})
    bind("retarget.create_verified_ik_rig", "explicit_rig", "skeletal_mesh_path", "destination_path",
         "asset_name", "retarget_root", "chains", saved="save", measured="chains")
    bind("retarget.create_quadruped_ik_rig", "quad_rig", "skeletal_mesh_path", "asset_name", "mapping",
         saved="save", measured="chains")
    bind("retarget.create_from_template", "template_pair", "destination_path", "asset_name",
         "source_ik_rig_path", "template_path", "target_ik_rig_path", "mapping_mode", saved="save", measured="mappings")
    # The host getter never takes the requested value. Bind it to the query
    # for the controller's exact typed comparison, including float32 rounding.
    bind("control_rig.set_control_default", "control_default", "rig_path", "control_name", "value",
         saved=True, measured="object_path", checks={"control": "control_name"})
    bind("control_rig.set_control_property", "control_setting", "rig_path", "control_name", "property_name",
         "value", saved=True, measured="object_path", checks={"control": "control_name", "setting": "property_name"})
    bind("control_rig.connect_rig_nodes", "rig_link", "rig_path", "source_node", "source_pin",
         "target_node", "target_pin", saved=True, measured="graph")
    bind("control_rig.rename_control", "renamed_control", "rig_path", "old_name", "new_name",
         saved=True, measured="name", checks={"name": "new_name"})
    bind("control_rig.add_rig_element", "rig_element", "rig_path", "element_name", "element_type", "parent_name",
         saved=True, measured="name", checks={"name": "element_name", "parent": "parent_name"})
    bind("anim_graph.add_state_machine", "machine", "anim_bp_path", "state_machine_name",
         measured="machine", checks={"graph": "state_machine_name"})
    bind("anim_graph.wire_state_machine_to_output_pose", "wired_machine", "anim_bp_path", "state_machine_name",
         measured="output_pin", checks={"graph": "state_machine_name"})
    bind("anim_graph.add_state", "state", "anim_bp_path", "state_machine_name", "state_name",
         "animation_asset_path", measured="machine", checks={"state": "state_name"})
    bind("animation.rename_state", "state_renamed", "anim_bp_path", "state_machine_name", "old_state_name",
         "new_state_name", measured="absence_confirmed", checks={"state": "new_state_name"})
    bind("animation.delete_state", "state_removed", "anim_bp_path", "state_machine_name", "state_name",
         measured="absence_confirmed", checks={"graph": "state_machine_name"})

    bind("level.create_validation_map", "validation_map", "map_path", "spawn_actors", "test_steps",
         saved="save", measured="map", checks={"map": "map_path"})
    bind("navigation.add_nav_mesh_bounds", "navigation", "location", "extent", saved=True,
         measured="actor", checks={"location": "location", "extent": "extent"})
    bind("niagara.set_emitter_property", "emitter_setting", "system_path", "emitter_name", "property_name",
         "value", saved=True, measured="emitter", checks={"emitter": "emitter_name", "sim_target": "value"})
    bind("niagara.set_module_input", "module_input", "asset_path", "emitter_name", "script_usage", "module_name",
         "input_name", "value", "value_type", saved=True, measured="type",
         checks={"emitter": "emitter_name", "script": "script_usage", "module": "module_name", "input": "input_name"})
    bind("niagara.add_to_level", "system_actor", "asset_path", "location", "attach_to_selected_actor",
         measured="actor", checks={"system": "asset_path"})
    bind("niagara.create_emitter", "emitter", "asset_path", "template", "parameters",
         saved=True, measured="class")
    bind("niagara.delete_emitter", "removed_emitter", "system_path", "emitter_name",
         saved=True, measured="absence_confirmed")
    bind("animation.set_slot_animation", "montage", "anim_bp_path", "slot_name", "animation_path",
         measured="slots", checks={"sequence": "animation_path"})
    bind("material.create_from_spec", "material_graph", "asset_path", "nodes", "outputs", "connections",
         "material_domain", "material_properties", saved=True, measured="outputs")

    operations[reader] = operation_type(
        key=reader, label="Inspect Reviewed Unreal Change", function="unreal_tools.change_inspection.inspect_effect",
        required=("kind", "target"), optional={**dict.fromkeys(selectors), "require_saved": False},
        input_schema={
            "type": "object", "additionalProperties": False, "required": ["kind", "target"],
            "if": {"properties": {"kind": {"const": "anim_blueprint"}}},
            "then": {"required": ["subject", "field", "require_saved"],
                     "properties": {"target": {"type": "string"}, "subject": {"type": "string"},
                                    "field": {"const": "locomotion"}, "require_saved": {"const": True}}},
            # The discriminator is exclusive. Keep all requirements on
            # the chosen branch, including in the compact planner schema.
            "else": {
                "if": {"properties": {"kind": {"enum": ["control_default", "control_setting"]}}},
                "then": {
                    "required": ["subject", "field", "require_saved"],
                    "properties": {"target": {"type": "string"}, "subject": {"type": "string", "minLength": 1},
                                   "require_saved": {"const": True}},
                    "if": {"properties": {"kind": {"const": "control_default"}}},
                    "then": {"properties": {"field": {"type": "number"}, "detail": {"type": "null"}}},
                    "else": {
                        "required": ["detail"],
                        "properties": {"field": {"type": "string", "pattern": r"^[^\W\d_]\w*$"},
                                       "detail": {"type": ["boolean", "string", "number"]}},
                        "if": {"properties": {"field": {"const": "initial_value"}}},
                        "then": {"properties": {"detail": {"type": "number"}}},
                    },
                },
                "else": _tree_inspection_schema(),
            },
            "properties": {
                "kind": {"type": "string", "enum": sorted(kinds)},
                "target": {"type": ["string", "array"]},
                **{name: {"type": ["string", "array", "object", "boolean", "number", "null"]} for name in selectors},
                "require_saved": {"type": ["boolean", "null"]},
            },
        },
        context_read_safe=True,
        invocation_contract={"result_fields": ["facts"], "observation_only": True},
        description="Read the reviewed Unreal state by exact target. Use the writer's registered selector "
                    "bindings. Returns observed relationships, reflected values and saved package checks.",
    )

    settings = "verification.inspect_project_settings"
    project_bindings = {
        "project.ensure_unreal_python_plugin": ("python", None, "python_enabled"),
        "project.add_unreal_startup_script": ("startup", "script_path", "startup"),
        "project.install_unreal_bridge": ("bridge", "source_plugin_root", "source_hash"),
    }
    operations[settings] = operation_type(
        key=settings, label="Inspect Unreal Project Settings", execution_host="desktop",
        function="unreal_tools.change_inspection.inspect_project_settings",
        required=("kind", "uproject_path"), optional={"script_path": "", "source_plugin_root": ""},
        input_schema={"type": "object", "additionalProperties": False, "required": ["kind", "uproject_path"],
                      "properties": {
                          "kind": {"type": "string", "enum": ["python", "startup", "bridge"]},
                          "uproject_path": {"type": "string", "minLength": 1},
                          "script_path": {"type": "string"}, "source_plugin_root": {"type": "string"},
                      }},
        invocation_contract={"result_fields": ["facts"], "observation_only": True},
        description="Read project Python, startup script and installed bridge settings on disk without launching Unreal.",
    )
    for writer, (kind, optional, measured) in project_bindings.items():
        params = {"uproject_path": "uproject_path"}
        if optional:
            params[optional] = optional
        operations[writer] = replace(operations[writer], inspection={
            "operation": settings, "params": params, "literal_params": {"kind": kind}, "per_stage": True,
            "assertions": {"facts." + measured: {"truthy": True}},
        })
