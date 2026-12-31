"""Unreal postconditions read from the current editor, never from a write receipt.

No compilation, editing, saving or retrying writes. A declared expression
can be evaluated by the restricted native VM on isolated temporary instances.
Return the measured values for the controller to compare. Refuse missing and
ambiguous evidence, including redirection to another package.
"""
from __future__ import annotations

import json
import math
import re

from unreal_tools.assets import object_path, validate_asset_reference


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _single(rows, description):
    rows = list(rows)
    _require(len(rows) == 1, f"Expected one {description}, found {len(rows)}")
    return rows[0]


def _path(obj):
    return str(obj.get_path_name())


def _package(path):
    value = validate_asset_reference(path)
    _require(re.fullmatch(r"/[\w-]+(?:/[\w-]+)+(?:\.[\w-]+)?", value), "Use an exact asset package")
    package = value.split(".", 1)[0]
    _require(object_path(package) == object_path(value), "Package and object identity disagree")
    return package


def _saved(unreal, obj, *, level=False):
    package = obj.get_outermost()
    package_name = _path(package)
    if hasattr(package, "is_dirty"):
        _require(package.is_dirty() is False, "The package still has outstanding edits")
    else:
        loader = unreal.EditorLoadingAndSavingUtils
        dirty = loader.get_dirty_map_packages() if level else loader.get_dirty_content_packages()
        _require(dirty is not None and all(_path(p) != package_name for p in dirty),
                 "The editor could not confirm a clean package")
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    # include_only_on_disk_assets excludes in-memory, never-saved objects.
    data = registry.get_asset_by_object_path(object_path(package_name), True)
    _require(data and data.is_valid() and str(data.package_name) == package_name
             and str(data.asset_name) == package_name.rsplit("/", 1)[1],
             "The package was not found in the on-disk asset registry")
    return package_name


def _asset(unreal, path, required_type=None, *, saved=False):
    expected = _package(path)
    # Unknown mount roots can open a blocking editor dialog if sent to a loader.
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    data = registry.get_asset_by_object_path(object_path(expected), False)
    _require(data and data.is_valid() and str(data.package_name) == expected
             and str(data.asset_name) == expected.rsplit("/", 1)[1],
             f"Missing or redirected registry entry {expected}")
    value = unreal.EditorAssetLibrary.load_asset(expected)
    _require(value and _path(value) == object_path(expected), f"Missing or redirected asset {expected}")
    if required_type is not None:
        _require(isinstance(value, required_type), f"Unexpected class at {expected}")
    if saved:
        _require(_saved(unreal, value) == expected, "Asset package mismatch")
    return value


def _reference(obj):
    return _package(_path(obj))


def _vector(value):
    return [float(value.x), float(value.y), float(value.z)]


def _read_value(value):
    if type(value) in (bool, int, str):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    if hasattr(value, "get_path_name"):
        return _path(value)
    if isinstance(value, (list, tuple)):
        return [_read_value(entry) for entry in value]
    if isinstance(value, dict) and all(isinstance(name, str) for name in value):
        return {name: _read_value(entry) for name, entry in value.items()}
    raise TypeError("The reflected value has no lossless readback conversion")


def _exact_actor(actors, query):
    _require(isinstance(query, str) and query.strip().casefold() not in ("", "selected", "selection"),
             "Reconciliation requires a stable named actor, not the current selection")
    return _single((actor for actor in actors if query.casefold() in {
        _path(actor).casefold(), str(actor.get_name()).casefold(), str(actor.get_actor_label()).casefold(),
    }), f"actor matching {query}")


def _organization(actors, specs):
    _require(isinstance(specs, list) and specs, "Supply actor organization targets")
    rows = {}
    for spec in specs:
        query = spec.get("query") or spec.get("actor")
        actor = _exact_actor(actors, query)
        _require(_path(actor) not in rows, "An actor may only be targeted once")
        _require(set(spec).intersection({"folder", "folder_path", "label", "hidden", "add_tags", "remove_tags"}),
                 "No actor properties were requested")
        current = {"label": str(actor.get_actor_label()), "folder": str(actor.get_folder_path()),
                   "hidden": bool(actor.is_hidden_ed()), "tags": list(map(str, actor.get_editor_property("tags")))}
        for key in ("label", "hidden", "folder", "folder_path"):
            if key in spec:
                actual = current["folder" if key == "folder_path" else key]
                expected = spec[key]
                if key.startswith("folder") and expected == "":
                    expected = "None"
                _require(type(actual) is type(expected) and actual == expected,
                         f"{query} has {key}={actual!r}")
        tags = {tag.casefold() for tag in current["tags"]}
        for key in ("add_tags", "remove_tags"):
            for requested in spec.get(key) or []:
                _require((requested.casefold() in tags) == (key == "add_tags"),
                         f"{query} tag mismatch for {requested}")
        rows[_path(actor)] = current
    return {"actors": rows}


def _level_objects(unreal, target, requests, steps, actors, package):
    _require(_package(target) == package, "A different map is open")
    _require(not steps, "Validation steps need their own recorded run")
    rows = {}
    for request in requests:
        spec = {"class_path": request} if isinstance(request, str) else request
        _require(set(spec) <= {"class_path", "class", "location", "scale", "mesh_path", "label"},
                 "Unsupported actor property")
        expected = spec.get("class_path") or spec.get("class")
        location = spec.get("location", [0, 0, 0])
        actor = _single((a for a in actors if _path(a.get_class()) == expected and
                         ("label" not in spec or str(a.get_actor_label()) == spec["label"]) and
                         _same_value(_vector(a.get_actor_location()), location)), "validation actor")
        _require(_path(actor) not in rows, "Duplicate target actor")
        row = {"class": _path(actor.get_class()), "label": str(actor.get_actor_label()),
               "location": _vector(actor.get_actor_location()), "scale": _vector(actor.get_actor_scale3d())}
        if "scale" in spec:
            _require(_same_value(row["scale"], spec["scale"]), "Different actor scale")
        if "mesh_path" in spec:
            component = actor.get_component_by_class(unreal.StaticMeshComponent)
            row["mesh"] = _reference(component.get_editor_property("static_mesh"))
            _require(row["mesh"] == _package(spec["mesh_path"]), "Different actor mesh")
        rows[_path(actor)] = row
    return {"actors": rows, "map": package}


_NIAGARA_STACKS = ("EmitterSpawnScript", "EmitterUpdateScript", "ParticleSpawnScript", "ParticleUpdateScript")
_NIAGARA_TARGETS = ("CPUSim", "GPUComputeSim")


def _niagara_scalar(value, struct_path):
    import struct

    if struct_path == "/Script/Niagara.NiagaraInt32":
        _require(type(value) is int and -2147483648 <= value <= 2147483647, "Expected a Niagara int32")
        return value
    _require(struct_path == "/Script/Niagara.NiagaraFloat" and type(value) in (int, float)
             and abs(value) <= 3.4028234663852886e38, "Expected a finite Niagara float")
    result = struct.unpack("f", struct.pack("f", float(value)))[0]
    _require(math.isfinite(result) and (result or not value), "Unrepresentable Niagara float")
    return result


def _niagara_request(params):
    def name(value):
        _require(isinstance(value, str) and value and value.strip() == value and value.casefold() != "none"
                 and "\0" not in value, "Expected an exact Niagara name")
        return value

    target, emitter = params["target"], name(params["subject"])
    _require(params["require_saved"] is True and isinstance(target, str) and target.strip() == target,
             "Expected a saved Niagara System")
    if params["kind"] == "emitter_setting":
        _require(params["field"] == "SimTarget" and params["detail"] in _NIAGARA_TARGETS
                 and all(params.get(key) is None for key in ("extra", "slot", "options")),
                 "Only the Niagara SimTarget property is inspectable")
        return _package(target), emitter, {"sim_target": params["detail"]}
    hint, value = params["options"], params["slot"]
    _require(params["field"] in _NIAGARA_STACKS and hint in ("auto", "int", "float"),
             "Unsupported Niagara script or input type")
    integer = hint == "int" or (hint == "auto" and type(value) is int)
    cls = "/Script/Niagara.NiagaraInt32" if integer else "/Script/Niagara.NiagaraFloat"
    return _package(target), emitter, {
        "script": params["field"], "module": name(params["detail"]), "input": name(params["extra"]),
        "type": cls, "value": _niagara_scalar(value, cls),
    }


def _niagara_json(raw):
    def unique(pairs):
        result = dict(pairs)
        _require(len(result) == len(pairs), "Duplicate Niagara inspection field")
        return result

    obj = json.loads(raw, object_pairs_hook=unique)
    _require(isinstance(obj, dict), "Malformed Niagara inspection")
    return obj


def _niagara_script_path(value):
    """A stack can refer to an unsaved scratch-pad script. Require a standalone module asset."""
    _require(isinstance(value, str), "Expected a Niagara script asset reference")
    typed = re.fullmatch(r"(?:/Script/Niagara\.)?NiagaraScript'([^']+)'", value)
    path = typed[1] if typed else value
    package = _package(path)
    _require(path == object_path(package), "Expected an exact Niagara module script path")
    return package


def _niagara_module(topology, values, expected):
    # GetEmitterInputValues flattens all four script stacks without script names.
    # Never guess which module owns a value from its order in the flat array.
    stacks, matches = {}, []
    for script in _NIAGARA_STACKS:
        stack = topology[script[0].lower() + script[1:]]
        _require(stack["scriptName"] == script and isinstance(stack["modules"], list), "Missing Niagara script stack")
        stacks[script] = [row["moduleName"] for row in stack["modules"]]
        matches.extend((stack["scriptName"], row) for row in stack["modules"]
                       if row["moduleName"].casefold() == expected["module"].casefold())
    script, module = _single(matches, "Niagara module in the emitter")
    _require(isinstance(values, list), "Missing Niagara input inventory")
    resolved = _single((row for row in values if row["moduleName"].casefold() == expected["module"].casefold()),
                       "resolved Niagara module")

    def inputs(row):
        _require(isinstance(row["inputs"], list), "Incomplete Niagara inputs")
        names = [item["name"] for item in row["inputs"]]
        item = _single((item for item in row["inputs"] if item["name"].casefold() == expected["input"].casefold()),
                       "Niagara input")
        return names, item

    names, entry = inputs(module)
    ordered, current = inputs(resolved)
    value = current["value"]
    exported = _niagara_json(value["exported_json"])
    _require(set(exported) == {"value"} and exported == value["value"]
             and type(exported["value"]) is type(value["value"]["value"]), "Conflicting Niagara literal")
    return {
        "stacks": stacks, "resolved_modules": [row["moduleName"] for row in values],
        "script": script, "module": module["moduleName"], "module_enabled": module["enabled"],
        "module_script": module["moduleScript"], "assignment": module["bIsSetParametersModule"],
        "resolved_module": resolved["moduleName"],
        "inputs": names, "resolved_inputs": ordered, "input": entry["name"], "resolved_input": current["name"],
        "visible": entry["bIsVisible"], "editable": entry["bIsEditable"], "dynamic": entry["bIsDynamic"],
        "static_switch": entry["bIsStaticSwitch"], "type": value["type"], "value": value["value"]["value"],
    }


def _check_niagara(package, emitter, expected, facts):
    def names(rows):
        return isinstance(rows, list) and all(isinstance(x, str) and x.strip() and x.casefold() != "none" for x in rows)

    _require(facts["object_path"] == object_path(package) and facts["class_path"] == "/Script/Niagara.NiagaraSystem"
             and facts["saved_package"] == package, "Incorrect Niagara System identity")
    emitters = facts["emitters"]
    _require(names(emitters) and type(facts["emitter_count"]) is int and facts["emitter_count"] == len(emitters)
             and len({n.casefold() for n in emitters}) == len(emitters) and emitter in emitters
             and facts["emitter"] == facts["topology_name"] == emitter and facts["enabled"] is True
             and facts["sim_target"] in _NIAGARA_TARGETS, "Incorrect or disabled Niagara emitter")
    if "sim_target" in expected:
        _require(facts["sim_target"] == expected["sim_target"], "Different Niagara simulation target")
        return
    source = _niagara_script_path(facts["module_script"])
    _require(source.casefold() != package.casefold() and facts["script_path"] == object_path(source)
             and facts["script_class"] == "/Script/Niagara.NiagaraScript"
             and facts["saved_script"] == source, "Incorrect Niagara module asset")
    stacks = facts["stacks"]
    _require(isinstance(stacks, dict) and set(stacks) == set(_NIAGARA_STACKS)
             and all(names(rows) for rows in stacks.values()), "Incomplete Niagara stacks")
    modules = [name for rows in stacks.values() for name in rows]
    script, module, field = expected["script"], expected["module"], expected["input"]
    _require(names(facts["resolved_modules"]) and sorted(facts["resolved_modules"]) == sorted(modules)
             and sum(n.casefold() == module.casefold() for n in modules) == 1 and module in stacks[script]
             and facts["script"] == script and facts["module"] == facts["resolved_module"] == module
             and facts["module_enabled"] is True and facts["assignment"] is False, "Incorrect Niagara module")
    _require(names(facts["inputs"]) and facts["inputs"] == facts["resolved_inputs"] and field in facts["inputs"]
             and sum(n.casefold() == field.casefold() for n in facts["inputs"]) == 1
             and facts["input"] == facts["resolved_input"] == field
             and facts["visible"] is True and facts["editable"] is True and facts["dynamic"] is False
             and facts["static_switch"] is False, "Expected an editable literal Niagara input")
    _require(facts["type"] == expected["type"]
             and _niagara_scalar(facts["value"], facts["type"]) == expected["value"], "Different Niagara literal")


def _niagara_setting(unreal, package, emitter, expected):
    from unreal_tools.niagara import list_module_inputs

    def snapshot():
        asset = _asset(unreal, package, unreal.NiagaraSystem, saved=True)
        report = _niagara_json(list_module_inputs(_path(asset), include_topology=True))
        _require(report.get("ok") is True and report["status"] == "inspected" and report["errors"] == []
                 and report["capability"] == "list_niagara_module_inputs" and isinstance(report["emitters"], list),
                 "Incomplete Niagara inspection")
        rows = report["emitters"]
        row = _single((r for r in rows if r["emitter_name"].casefold() == emitter.casefold()), "Niagara emitter")
        topology = _niagara_json(row["topology_json"])
        facts = {"object_path": _path(asset), "class_path": _path(asset.get_class()),
                 "emitter_count": report["emitter_count"], "emitters": [r["emitter_name"] for r in rows],
                 "emitter": row["emitter_name"], "topology_name": topology["emitterName"],
                 "enabled": topology["bEnabled"], "sim_target": topology["simTarget"]}
        script = None
        if "module" in expected:
            facts.update(_niagara_module(topology, row["input_values"], expected))
            source = _niagara_script_path(facts["module_script"])
            script = _asset(unreal, source, unreal.NiagaraScript, saved=True)
            facts.update(script_path=_path(script), script_class=_path(script.get_class()),
                         saved_script=_saved(unreal, script))
        facts["saved_package"] = _saved(unreal, asset)
        _check_niagara(package, emitter, expected, facts)
        return (asset, script), facts

    identities, facts = snapshot()
    _require(snapshot() == (identities, facts), "Niagara System changed during inspection")
    return facts


def _niagara_effect(unreal, asset, kind, subject, field):
    if kind == "emitter":
        _require(isinstance(asset, unreal.NiagaraEmitter) and subject == "empty",
                 "A duplicated emitter requires a separate template comparison")
        fields = json.loads(field) if isinstance(field, str) else field
        values = _typed_properties(asset, fields)
        _require(all(_same_value(value, fields[key]) for key, value in values.items()),
                 "Emitter settings differ")
        return {"class": _path(asset.get_class()), "parameters": values}
    from unreal_tools.niagara import list_module_inputs

    _require(isinstance(asset, unreal.NiagaraSystem) and subject.strip(), "A system and emitter name are required")
    report = json.loads(list_module_inputs(_reference(asset), include_topology=True))
    # ListNiagaraModuleInputs never returns ok for an empty system. Without
    # another independent enumeration, refuse to prove a final deletion.
    _require(report.get("ok") is True and report.get("status") == "inspected"
             and report["emitter_count"] == len(report["emitters"]) > 0, "Incomplete emitter listing")
    names = [r["emitter_name"] for r in report["emitters"]]
    _require(all(name.strip() and name.casefold() != subject.casefold() for name in names),
             "Emitter still present or unnamed emitter returned")
    return {"absence_confirmed": True, "emitters": names}


def _montage_slot(unreal, asset, slot, source):
    _require(isinstance(asset, unreal.AnimBlueprint), "Expected an animation Blueprint")
    sequence = _asset(unreal, source, unreal.AnimSequence)
    montage = _asset(unreal, _package(source) + "_" + slot + "_Montage", unreal.AnimMontage, saved=True)
    skeleton = sequence.get_editor_property("skeleton")
    _require(skeleton and skeleton == asset.get_editor_property("target_skeleton")
             and skeleton == montage.get_editor_property("skeleton"), "Incompatible montage skeleton")
    slots = []
    for track in montage.get_editor_property("slot_anim_tracks"):
        name = str(track.get_editor_property("slot_name"))
        _require(name == slot, "Montage slot name differs")
        data = track.get_editor_property("anim_track")
        segments = list(data.get_editor_property("anim_segments"))
        _require(segments and all(s.get_editor_property("anim_reference") == sequence for s in segments),
                 "Montage does not play the requested sequence")
        slots.append(name)
    _require(slots, "Missing montage tracks")
    return {"slots": slots, "sequence": _reference(sequence), "montage": _path(montage)}


def _level(unreal, kind, target, subject, field, saved):
    from unreal_tools.level import _editor_world
    from unreal_tools.runtime import _level_editor

    level_editor = _level_editor(unreal)
    world = _editor_world(unreal)
    package = _path(world.get_outermost())
    _require(package.startswith("/") and not level_editor.is_in_play_in_editor(),
             "An editor world outside PIE is required")
    if saved:
        _require(_saved(unreal, world, level=True) == package, "Level package mismatch")
    if kind in {"level", "loaded"}:
        _require(bool(target), "An exact reviewed level package is required")
        return {"map": package}
    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actors = list(subsystem.get_all_level_actors())
    if kind == "validation_map":
        return _level_objects(unreal, target, subject, field, actors, package)
    if kind == "navigation":
        volume = _single((a for a in actors if isinstance(a, unreal.NavMeshBoundsVolume)
                          and _same_value(_vector(a.get_actor_location()), target)), "navigation bounds volume")
        origin, extent = volume.get_actor_bounds(False)
        _require(_same_value(_vector(origin), target) and _same_value(_vector(extent), subject),
                 "The actual volume bounds differ")
        return {"actor": _path(volume), "location": _vector(origin), "extent": _vector(extent), "map": package}
    if kind == "system_actor":
        _require(field is False, "A selection-relative attachment needs an independent actor identity")
        system = _asset(unreal, target, unreal.NiagaraSystem)
        location = [0, 0, 0] if subject is None else subject
        actor = _single((a for a in actors if isinstance(a, unreal.NiagaraActor)
                         and _same_value(_vector(a.get_actor_location()), location)
                         and a.get_component_by_class(unreal.NiagaraComponent).get_asset() == system),
                        "Niagara actor referencing the expected system")
        return {"actor": _path(actor), "location": _vector(actor.get_actor_location()),
                "system": _reference(system), "map": package}
    if kind == "selection":
        queries = target if isinstance(target, list) else [target]
        expected = [_path(_exact_actor(actors, query)) for query in queries]
        actual = [_path(actor) for actor in subsystem.get_selected_level_actors()]
        _require(expected and len(expected) == len(set(expected)) and sorted(expected) == sorted(actual),
                 "Selected actors differ from the reviewed set")
        return {"selection": actual, "map": package}
    if kind == "folders":
        return {"map": package, **_organization(actors, target)}
    if kind == "pawn":
        actor = _exact_actor(actors, subject)
        _require(isinstance(actor, unreal.Pawn), "The placed actor is not a pawn")
        owners = [a for a in actors if isinstance(a, unreal.Pawn)
                  and a.get_editor_property("auto_possess_player") == unreal.AutoReceiveInput.PLAYER0]
        _require(owners == [actor], "The requested pawn must be the only player-zero pawn")
        return {"label": str(actor.get_actor_label()), "map": package,
                "player_class": _path(actor.get_class()).split(".", 1)[0],
                "location": _vector(actor.get_actor_location())}
    if kind == "collision":
        actor = _exact_actor(actors, target)
        _require(not any(target.casefold() in label.casefold() for other in actors if other != actor
                         for label in (_path(other), other.get_name(), other.get_actor_label())),
                 "The collision query may affect other actors")
        components = [c for c in actor.get_components_by_class(unreal.PrimitiveComponent)
                      if not subject or c.get_name().casefold() == subject.casefold()]
        _require(components and (not subject or len(components) == 1), "Collision component unresolved")
        profiles = {_path(c): str(c.get_collision_profile_name()) for c in components}
        profile = _single(set(profiles.values()), "consistent collision profile")
        return {"actor": _path(actor), "components": profiles, "profile": profile}
    raise ValueError("Unknown level inspection")


def _retarget(unreal, kind, target, subject, field):
    from unreal_tools.retarget import _split_path

    if kind == "ik_rig":
        mesh = _asset(unreal, target, unreal.SkeletalMesh)
        target = _split_path(subject, f"IK_{mesh.get_name()}")[2]
    elif kind == "ik_pair":
        target = _split_path(target, "RTG_AIStudio")[2]
    asset = _asset(unreal, target, saved=True)
    if kind in {"ik_rig", "ik_chain"}:
        controller = unreal.IKRigController.get_controller(asset)
        if kind == "ik_rig":
            return {"skeletal_mesh": _reference(controller.get_skeletal_mesh())}
        chain = _single((c for c in controller.get_retarget_chains() if str(c.chain_name) == subject),
                        "retarget chain")
        return {"name": str(chain.chain_name), "start": str(chain.start_bone), "end": str(chain.end_bone)}
    controller = unreal.IKRetargeterController.get_controller(asset)
    if kind == "ik_pair":
        side = unreal.RetargetSourceOrTarget
        return {"source": _reference(controller.get_ik_rig(side.SOURCE)),
                "target": _reference(controller.get_ik_rig(side.TARGET))}
    if kind == "ik_mapping":
        return {"source_chain": str(controller.get_source_chain(str(subject)))}
    if kind == "ik_root":
        settings = controller.get_root_settings()
        facts = {name: float(settings.get_editor_property(name))
                 for name in ("blend_to_source", "scale_horizontal", "scale_vertical")}
        return {"asset": _path(asset), **facts}
    if kind == "ik_setting":
        if subject.casefold() == "root":
            settings = controller.get_root_settings()
        elif subject.casefold() == "global":
            settings = controller.get_global_settings()
        else:
            settings = controller.get_retarget_chain_settings(subject)
        return {"asset": _path(asset), "value": _read_value(settings.get_editor_property(field))}
    raise ValueError("Unknown retarget inspection")


# Keep these native fields in sync with the independently shipped controller
# schema. No guessing between setup, instance and named profile properties.
_PHYSICS_SCALARS = {
    "body_setting": {
        "use_ccd": bool, "notify_rigid_body_collision": bool, "inertia_conditioning": bool,
        "linear_damping": float, "angular_damping": float, "mass_scale": float,
        "stabilization_threshold_multiplier": float,
    },
    "constraint_setting": {
        "scale_linear_limits": bool, "parent_dominates": bool, "enable_mass_conditioning": bool,
        "projection_linear_alpha": float, "projection_angular_alpha": float, "contact_transfer_scale": float,
    },
}


def _physics_request(params):
    import struct

    kind, target, owner = params["kind"], params["target"], params["subject"]
    field, value, hint = params["field"], params["detail"], params["extra"]
    _require(params["require_saved"] is True and isinstance(target, str) and target == target.strip(),
             "Expected a saved Physics Asset at an exact path")
    _require(isinstance(owner, str) and owner.strip() and owner == owner.strip() and owner.casefold() != "none",
             "Expected an exact physics body or constraint name")
    scalar = _PHYSICS_SCALARS[kind].get(field) if isinstance(field, str) else None
    _require(scalar and hint in ("auto", scalar.__name__), "Unsupported physics field or type hint")
    if scalar is bool:
        _require(type(value) is bool, "Expected a physics Boolean")
    else:
        _require(type(value) in (int, float) and 0 <= value <= 3.4028234663852886e38, "Invalid physics float")
        if field == "mass_scale":
            _require(value >= 0.001, "Mass scale is below the editable range")
        if field in ("projection_linear_alpha", "projection_angular_alpha"):
            _require(value <= 1, "Projection alpha is outside the editable range")
        rounded = struct.unpack("f", struct.pack("f", float(value)))[0]
        _require(math.isfinite(rounded) and (rounded or not value), "Unrepresentable physics float")
        value = rounded
    return kind, _package(target), owner, field, value


def _physics_owner(kind, owner, rows, count):
    """Body setters accept a bone or an object name. Constraint setters use the template object name."""
    _require(type(count) is int and count > 0 and isinstance(rows, list) and count == len(rows),
             "Incomplete physics inventory")
    body = kind == "body_setting"
    names, matches = set(), []
    for i, row in enumerate(rows):
        name, bones = row["name"], row["bones"]
        _require(type(row["index"]) is int and row["index"] == i and re.fullmatch(r"[\w-]+", name)
                 and name.casefold() not in names, "Invalid or duplicated physics object identity")
        names.add(name.casefold())
        _require(isinstance(bones, list) and len(bones) == (1 if body else 2)
                 and all(isinstance(b, str) and b.strip() and b.casefold() != "none" for b in bones),
                 "Missing physics bone names")
        if not body:
            _require(bones[0].casefold() != bones[1].casefold(), "Invalid constraint bone pair")
            _require(type(row["profile_count"]) is int and row["profile_count"] == 0,
                     "Named constraint profiles require separate inspection")
        aliases = [name, *bones] if body else [name]
        if owner.casefold() in {alias.casefold() for alias in aliases}:
            _require(owner in aliases, "Physics owner spelling differs")
            matches.append(row)
    return _single(matches, "physics owner")


def _check_physics_setting(kind, package, owner, field, expected, facts):
    path = object_path(package)
    _require(facts["object_path"] == path and facts["saved_package"] == package
             and facts["class_path"] == "/Script/Engine.PhysicsAsset", "Different saved Physics Asset")
    row = _physics_owner(kind, owner, facts["inventory"], facts["count"])
    _require(facts["owner_path"] == path + ":" + row["name"] and facts["bones"] == row["bones"],
             "Physics owner or bone binding differs")
    if kind == "body_setting":
        cls, scope = "SkeletalBodySetup", "default_instance"
    else:
        cls = "PhysicsConstraintTemplate"
        scope = "default_instance" if field == "scale_linear_limits" else "default_instance.profile_instance"
        _require(facts["constraint_profiles"] == [], "Named constraint profiles require separate inspection")
    _require(facts["owner_class"] == "/Script/Engine." + cls and facts["scope"] == scope and facts["field"] == field,
             "Different reflected physics field")
    _require(type(facts["value"]) is type(expected) and facts["value"] == expected, "Physics value differs")


def _physics_setting(unreal, kind, package, owner, field):
    from unreal_tools.physics import _bridge, _decode

    body = kind == "body_setting"

    def snapshot():
        asset = _asset(unreal, package, unreal.PhysicsAsset, saved=True)
        inventory = _decode(_bridge(unreal).inspect_physics_asset(package))
        _require(inventory.get("ok") is True and inventory["status"] == "inspected"
                 and inventory["asset_path"] == _path(asset), "Incorrect Physics Asset inventory")
        rows, count = ((inventory["bodies"], inventory["body_count"]) if body else
                       (inventory["constraints"], inventory["constraint_count"]))
        _require(isinstance(rows, list), "Missing physics inventory")
        entries = [{"index": item["index"], "name": item["name"],
                    **({"bones": [item["bone_name"]]} if body else {
                        "bones": [item["bone_name_a"], item["bone_name_b"]], "profile_count": item["profile_count"]})}
                   for item in rows]
        selected = _physics_owner(kind, owner, entries, count)
        member = unreal.find_object(asset, selected["name"])
        _require(member and member.get_outer() == asset and member.get_outermost() == asset.get_outermost()
                 and _path(member) == _path(asset) + ":" + selected["name"], "Foreign physics subobject")
        instance = member.get_editor_property("default_instance")
        facts = {"inventory": entries, "count": count, "field": field, "owner_path": _path(member),
                 "owner_class": _path(member.get_class()), "class_path": _path(asset.get_class())}
        if body:
            facts.update(scope="default_instance", bones=[str(member.get_editor_property("bone_name"))])
            source = instance
        else:
            # A selected editor profile may temporarily occupy the default
            # instance. Do not infer persistence through a profile switch.
            profiles = asset.get_editor_property("constraint_profiles")
            _require(isinstance(profiles, (list, tuple, getattr(unreal, "Array", list))),
                     "Missing constraint profile inventory")
            bones = [str(instance.get_editor_property(f"ConstraintBone{i}")) for i in (1, 2)]
            facts.update(bones=bones, constraint_profiles=[str(name) for name in profiles])
            if field == "scale_linear_limits":
                facts["scope"], source = "default_instance", instance
            else:
                facts["scope"], source = "default_instance.profile_instance", instance.get_editor_property("profile_instance")
        value = source.get_editor_property(field)
        facts.update(value=value, object_path=_path(asset), saved_package=_saved(unreal, asset))
        return (asset, member, type(value)), facts

    identities, facts = snapshot()
    _require(snapshot() == (identities, facts), "Physics Asset changed during inspection")
    return facts


def _physics(unreal, kind, target, subject, field, detail):
    from unreal_tools.physics import _bridge, _decode

    if kind == "physics_asset":
        mesh = _asset(unreal, target, unreal.SkeletalMesh)
        package = _package(target)
        destination = subject or package.rpartition("/")[0] + "/PHYS_" + mesh.get_name()
        physics = _asset(unreal, destination, unreal.PhysicsAsset)
        _require(mesh.get_editor_property("physics_asset") == physics, "Incorrect physics asset assignment")
        return {"asset": _path(physics), "mesh": _path(mesh)}
    bridge = _bridge(unreal)
    state = _decode(bridge.inspect_physics_asset(_package(target)))
    _require(state.get("ok") is True and _package(state["asset_path"]) == _package(target),
             "Physics inspection failed or reached a different asset")
    if kind == "body":
        row = _single((b for b in state["bodies"] if b["bone_name"] == subject), "physics body")
        _require(field in ("sphere", "box", "capsule", "convex") and row[field + "_count"] > 0,
                 "The requested collision geometry is missing")
        if field == "capsule":
            _require(len(row["capsules"]) == row["capsule_count"]
                     and all(c["radius"] > 0 and c["cylinder_length"] >= 0 for c in row["capsules"]),
                     "Invalid capsule dimensions")
        return {"body": row}
    if kind == "constraint":
        pair = _single((c for c in state["constraints"] if c["bone_name_a"] == subject
                        and c["bone_name_b"] == field), "ordered bone constraint")
        return {"constraint": pair}
    profiles = _decode(bridge.list_physics_profiles(_package(target)))
    _require(profiles.get("ok") is True and _package(profiles["asset_path"]) == _package(target),
             "Unconfirmed physics profile collection")
    table, count = {
        "physical_animation": ("physical_animation_profiles", "body_count"),
        "physical": ("physical_animation_profiles", "body_count"),
        "constraint": ("constraint_profiles", "constraint_count"),
        "constraints": ("constraint_profiles", "constraint_count"),
    }[field.casefold()]
    rows = [r for r in profiles[table] if r["name"].casefold() == subject.casefold()]
    if kind == "profile_removed":
        _require(not rows, "Physics profile is still registered")
        return {"absence_confirmed": True, "profiles": [row["name"] for row in profiles[table]]}
    row = _single(rows, "physics profile")
    if detail:
        _require(row["assignment_count"] == state[count], "Partial profile assignment")
    return {"profile": row}


def _function_parameters(unreal, asset, name, inputs, outputs):
    from unreal_tools import blueprint as bp

    editor = bp._graph_editor(unreal, asset, name)
    nodes = list(editor.list_all_nodes())
    result = {}
    for direction, node_type, requested in (
        ("inputs", "K2Node_FunctionEntry", inputs), ("outputs", "K2Node_FunctionResult", outputs),
    ):
        definitions = [node for node in nodes if str(node.get_class().get_name()) == node_type]
        if direction == "inputs" or requested:
            _require(definitions, f"Missing {direction} declaration on {name}")
        if direction == "inputs":
            result["entry"] = _path(_single(definitions, "function entry"))
        for node in definitions:
            pins = {}
            for pin in unreal.BlueprintEditorLibrary.list_all_pins(node):
                pin_name = str(unreal.BlueprintGraphPinLibrary.get_pin_name(pin))
                _require(pin_name not in pins, "Duplicate function parameter")
                pins[pin_name] = bp._pin_type_summary(unreal.BlueprintGraphPinLibrary.get_pin_type(pin))
            for declaration in requested:
                _require(isinstance(declaration, dict), "A typed parameter declaration is required")
                pin_type = bp._resolve_pin_type(unreal, declaration.get("type") or declaration.get("pin_type"),
                                                declaration.get("is_array", False))
                expected = bp._pin_type_summary(pin_type)
                _require(expected and pins.get(declaration["name"]) == expected,
                         f"Different {direction} signature on {name}")
            result.setdefault(direction, []).append(pins)
    return result


def _events(unreal, asset, names):
    from unreal_tools import blueprint as bp
    from unreal_tools.blueprint_events import _event_names, _event_node

    editor = bp._graph_editor(unreal, asset, "EventGraph")
    authored = list(editor.list_all_nodes())
    found = {}
    for name in _event_names(names):
        node = _event_node(unreal, editor, name)
        _require(node and node in authored, f"Missing custom event {name}")
        found[name] = _path(node)
    _require(found and len(set(found.values())) == len(found), "Expected distinct custom event nodes")
    return {"events": found}


def _graph_effect(unreal, asset, graph_name, spec):
    """Use metadata only as an address, then re-read the nodes, pins and links."""
    from unreal_tools import blueprint as bp

    declarations, links, variables = bp._validate_graph_spec(spec)
    editor = bp._graph_editor(unreal, asset, graph_name)
    nodes = {str(node.get_name()): node for node in editor.list_all_nodes()}
    metadata = unreal.EditorAssetLibrary.get_metadata_tag(asset, "TechConnector.GraphNodeBindings.v1")
    addresses = json.loads(metadata or "{}").get(graph_name, {})
    pin_lib = unreal.BlueprintGraphPinLibrary
    node_map = {}
    observed = {}
    for row in declarations:
        node_id = row["id"]
        node = bp._select_existing_graph_node(row, nodes)
        if node is None:
            node = nodes.get(addresses.get(node_id, {}).get("node_name"))
            _require(node, "Cannot resolve graph node " + node_id)
            class_name = str(node.get_class().get_name())
            if row.get("function_path"):
                ref = node.get_editor_property("function_reference")
                owner = ref.get_editor_property("member_parent")
                member = str(ref.get_editor_property("member_name"))
                _require(class_name == "K2Node_CallFunction" and
                         _path(owner) + ":" + member == row["function_path"], "Function reference changed")
            elif row.get("variable_get") or row.get("variable_set"):
                ref = node.get_editor_property("variable_reference")
                member = str(ref.get_editor_property("member_name"))
                expected = "K2Node_VariableGet" if row.get("variable_get") else "K2Node_VariableSet"
                _require(class_name == expected and member == (row.get("variable_get") or row["variable_set"]),
                         "Variable reference changed")
                if row.get("variable_owner_class"):
                    _require(_path(ref.get_editor_property("member_parent")) == row["variable_owner_class"],
                             "Variable owner changed")
            else:
                _require(str(node.get_node_title(0)) == row["palette_action"], "Different palette action")
        _require(_path(node) not in observed, "Graph identifiers alias the same node")
        node_map[node_id] = node
        row_facts = {"class": _path(node.get_class()), "values": {}}
        if "x" in row or "y" in row:
            position = unreal.BlueprintEditorLibrary.get_node_pos(node)
            row_facts["position"] = [position.x, position.y]
            _require([int(row.get(axis, 0)) for axis in ("x", "y")] == row_facts["position"],
                     "Graph node moved")
        for name, expected in row.get("pin_values", {}).items():
            pin = bp._pin_by_name(unreal, node, name)
            value = str(pin_lib.get_pin_value(pin))
            _require(value == str(expected), f"Different pin value on {node_id}.{name}")
            row_facts["values"][name] = value
        observed[_path(node)] = row_facts
    connections = []
    for link in links:
        source = bp._pin_by_name(unreal, node_map[link["source_node"]], link["source_pin"])
        dest = bp._pin_by_name(unreal, node_map[link["target_node"]], link["target_pin"])
        _require(dest in pin_lib.list_connected_pins(source) and source in pin_lib.list_connected_pins(dest),
                 "A requested graph edge is disconnected")
        connections.append([_path(pin_lib.get_owning_node(pin)) + "." + str(pin_lib.get_pin_name(pin))
                            for pin in (source, dest)])
    declared = {}
    for variable in variables:
        name = variable["name"]
        expected_type = bp._resolve_pin_type(unreal, variable["type"], variable.get("is_array", False))
        _require(set(variable) <= {"name", "type", "is_array", "default_value"},
                 "Cannot verify additional variable attributes")
        row = bp._variable_row(unreal, asset, name)
        _require(row.get("type") and row["type"] == bp._pin_type_summary(expected_type),
                 "Variable declaration changed")
        if variable.get("default_value") is not None:
            value = unreal.get_default_object(asset.generated_class()).get_editor_property(name)
            row["default_value"] = _read_value(value)
            _require(_same_value(row["default_value"], variable["default_value"]), "Variable default changed")
        declared[name] = row
    return {"nodes": observed, "links": connections, "variables": declared}


def _distance_lods(unreal, mesh, count, ratios, screens):
    from unreal_tools.skeletal import inspect_lods

    _require(type(count) is int and 1 <= count <= 8 and isinstance(mesh, unreal.SkeletalMesh),
             "Invalid LOD count or mesh")
    report = json.loads(inspect_lods(_reference(mesh)))
    _require(report.get("ok") is True and _package(report["skeletal_mesh_path"]) == _reference(mesh)
             and len(report["lods"]) == report["lod_count"] == count, "Incomplete native LOD report")
    ratios = ratios if ratios is not None else [0.5 ** n for n in range(count)]
    screens = screens if screens is not None else [0.75 * 0.45 ** n for n in range(count)]
    _require(len(ratios) == len(screens) == count, "Different LOD profile size")
    rows = report["lods"]
    base = rows[0]["triangle_count"]
    for n, row in enumerate(rows):
        triangles = row["triangle_count"]
        _require(row["lod_index"] == n and row["vertex_count"] > 0 and triangles > 0
                 and (not n or triangles < rows[n - 1]["triangle_count"])
                 and math.isclose(row["screen_size"], screens[n], abs_tol=1e-6)
                 and math.isclose(row["triangle_ratio"], ratios[n], abs_tol=1e-6)
                 and abs(triangles - base * ratios[n]) <= max(8, base * .005),
                 f"LOD {n} rendered geometry or authored settings differ")
    return {"lods": rows, "count": len(rows)}


def _chain_signatures(rows):
    result = {}
    for row in rows:
        key = row["name"]
        _require(key and key not in result, "Expected distinct IK chains")
        goal = row.get("goal_name")
        result[key] = (row["start_bone"], row["end_bone"], "" if goal in ("None", None) else goal)
    return result


def _rig_effect(unreal, target, kind, subject, field, detail, extra, slot, saved):
    from unreal_tools import retargeting

    if kind == "template_pair":
        _require(slot in {"exact", "clear"}, "A fuzzy mapping requires a reviewed chain map")
        _asset(unreal, detail, unreal.IKRetargeter)
        created = _asset(unreal, target.rstrip("/") + "/" + subject, unreal.IKRetargeter, saved=saved)
        actual = retargeting.inspect_ik_retargeter(_reference(created))
        template = retargeting.inspect_ik_retargeter(detail)
        _require(actual["operations"] and actual["operations"] == template["operations"],
                 "Retarget operation stack differs from the template")
        source = retargeting.inspect_ik_rig(field)
        dest = retargeting.inspect_ik_rig(extra)
        _require(source["ok"] and dest["ok"] and _package(actual["source_ik_rig"]) == _package(field)
                 and _package(actual["target_ik_rig"]) == _package(extra), "Incompatible source or target rig")
        names = _chain_signatures(source["chains"])
        expected = {name: name if name in names and slot == "exact" else "None"
                    for name in _chain_signatures(dest["chains"])}
        assigned = {row["target_chain"]: row["source_chain"] for row in actual["chain_mappings"]}
        _require(len(assigned) == len(actual["chain_mappings"]) and expected == assigned,
                 "Retarget chain assignments differ")
        return {"operations": actual["operations"], "mappings": assigned, "asset": _path(created)}
    mesh = _asset(unreal, target, unreal.SkeletalMesh)
    if kind == "quad_rig":
        spec = retargeting.quadruped_ik_rig_spec(field)
        detail, extra = spec["retarget_root"], spec["chains"]
        destination = _reference(mesh).rpartition("/")[0] + "/" + subject
    else:
        destination = subject.rstrip("/") + "/" + field
    asset = _asset(unreal, destination, unreal.IKRigDefinition, saved=saved)
    state = retargeting.inspect_ik_rig(_reference(asset))
    _require(state["ok"] and state["skeletal_mesh"] == _reference(mesh)
             and state["retarget_root"] == detail
             and _chain_signatures(state["chains"]) == _chain_signatures(extra),
             "IK chain endpoints, goals, mesh or root differ")
    return {"chains": state["chains"], "mesh": state["skeletal_mesh"], "root": state["retarget_root"]}


def _rig_hierarchy(asset, kind, name, other, parent):
    hierarchy = asset.hierarchy if hasattr(asset, "hierarchy") else asset.get_hierarchy()
    keys = list(hierarchy.get_all_keys())

    def element_type(key):
        return str(getattr(key.type, "name", key.type)).split(":")[0].strip("<> ").rsplit(".", 1)[-1].casefold()

    expected_type = "control" if kind == "renamed_control" else other.casefold()
    candidates = [key for key in keys if element_type(key) == expected_type]
    if kind == "renamed_control":
        _require(all(str(k.name).casefold() != name.casefold() for k in candidates), "Previous control still present")
        name = other
    key = _single((k for k in candidates if str(k.name) == name), "rig hierarchy element")
    result = {"name": str(key.name), "type": element_type(key)}
    if kind == "rig_element":
        actual = hierarchy.get_first_parent(key)
        result["parent"] = str(actual.name) if actual and str(actual.name) != "None" else ""
        _require(result["parent"] == parent, "Incorrect rig element parent")
    return result


def _control_request(params):
    target, control = params["target"], params["subject"]
    _require(params["require_saved"] is True and isinstance(target, str) and target == target.strip(),
             "Expected a saved Control Rig at an exact path")
    _require(isinstance(control, str) and control.strip() and control == control.strip(),
             "Expected an exact control name")
    if params["kind"] == "control_default":
        _require(params.get("detail") is None, "Unexpected default control selector")
        setting, requested = "initial_value", params["field"]
    else:
        setting, requested = params["field"], params["detail"]
    _require(isinstance(setting, str) and setting.isidentifier() and not setting.startswith("_"),
             "Expected a reflected control setting")
    allowed = (int, float) if setting == "initial_value" else (bool, str, int, float)
    _require(type(requested) in allowed and (type(requested) is not float or math.isfinite(requested)),
             "Expected a supported control scalar")
    return _package(target), control, setting, requested


def _check_control_value(package, control, setting, requested, facts):
    import struct

    path = object_path(package)
    owner, _, subobject = facts["hierarchy"].partition(":")
    _require(facts["object_path"] == path and facts["saved_package"] == package
             and facts["class_name"] == "ControlRigBlueprint" and owner == path
             and re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", subobject)
             and facts["control"] == control and facts["setting"] == setting,
             "The Control Rig, hierarchy or named setting differs")
    actual = facts["value"]
    if setting == "initial_value":
        _require(facts["channel"] == "INITIAL", "Expected the initial control channel")
        if facts["control_type"] == "INTEGER":
            _require(type(actual) is int and -(2**31) <= actual < 2**31, "Expected a signed control integer")
        else:
            _require(facts["control_type"] in ("FLOAT", "SCALE_FLOAT") and type(actual) is float,
                     "Expected a scalar float control")
    else:
        _require(facts["channel"] == "settings", "Expected a reflected control setting")
    # Match the writer's single-precision conversion. An epsilon could accept
    # an adjacent stored float or turn a nonzero request into zero.
    if type(actual) is float:
        _require(type(requested) in (float, int) and math.isfinite(actual), "Invalid control float")
        rounded = struct.unpack("f", struct.pack("f", float(requested)))[0]
        _require(rounded or not requested, "Control value underflows single precision")
        requested = rounded
    _require(type(actual) is type(requested) and actual == requested, "Control value differs")


def _rig_control(unreal, package, control, setting):
    """Read the hierarchy owned by the saved Blueprint, without obtaining a controller or editing settings."""
    def snapshot():
        rig = _asset(unreal, package, unreal.ControlRigBlueprint, saved=True)
        hierarchy = rig.hierarchy if hasattr(rig, "hierarchy") else rig.get_hierarchy()
        _require(hierarchy and hierarchy.get_outermost() == rig.get_outermost(), "Wrong Control Rig hierarchy")
        key = _single((k for k in hierarchy.get_all_keys() if k.type == unreal.RigElementType.CONTROL
                       and str(k.name).casefold() == control.casefold()), "named control")
        _require(str(key.name) == control, "Control name differs")
        settings = hierarchy.get_control_settings(key)
        facts = {"control": str(key.name), "setting": setting, "channel": "settings"}
        if setting == "initial_value":
            kind = settings.get_editor_property("control_type")
            if kind == unreal.RigControlType.INTEGER:
                facts["control_type"] = "INTEGER"
                decode = hierarchy.get_int_from_control_value
            elif kind in (unreal.RigControlType.FLOAT, unreal.RigControlType.SCALE_FLOAT):
                facts["control_type"] = "FLOAT" if kind == unreal.RigControlType.FLOAT else "SCALE_FLOAT"
                decode = hierarchy.get_float_from_control_value
            else:
                raise ValueError("Unsupported initial control type")
            encoded = hierarchy.get_control_value(key, unreal.RigControlValueType.INITIAL)
            _require(encoded is not None and not isinstance(encoded, (bool, str, bytes)),
                     "Initial control value unavailable")
            facts.update(channel="INITIAL", value=decode(encoded))
        else:
            facts["value"] = settings.get_editor_property(setting)
        _require(type(facts["value"]) in (bool, str, int, float), "Expected a reflected control scalar")
        facts.update(object_path=_path(rig), class_name=str(rig.get_class().get_name()),
                     hierarchy=_path(hierarchy), saved_package=_saved(unreal, rig))
        return (rig, hierarchy, type(facts["value"])), facts

    identities, facts = snapshot()
    _require(snapshot() == (identities, facts), "Control Rig changed during inspection")
    return facts


def _blendspace_request(params):
    """Mirror the registered speed-line layout and the bridge's float32 conversions."""
    import struct

    def package(path):
        _require(isinstance(path, str) and path == path.strip(), "Expected an exact BlendSpace dependency path")
        return _package(path)

    def scalar(value):
        _require(type(value) in (int, float) and abs(value) <= 3.4028234663852886e38,
                 "Expected a finite BlendSpace number")
        rounded = struct.unpack("f", struct.pack("f", float(value)))[0]
        _require(math.isfinite(rounded) and (rounded or not value), "Unrepresentable BlendSpace number")
        return rounded

    _require(params["require_saved"] is True and params.get("options") is None, "Expected a saved BlendSpace")
    target, skeleton = package(params["target"]), package(params["subject"])
    _require(target.casefold() != skeleton.casefold(), "BlendSpace and Skeleton must be distinct")
    axes = []
    for setting, name, low, high in (("extra", "Speed", 0, 150), ("slot", "Direction", -180, 180)):
        raw = params[setting]
        required = {"name", "min", "max", "grid_num"}
        _require(isinstance(raw, dict) and (
            not raw or required <= set(raw) <= required | {"snap_to_grid", "wrap_input"}
        ), "Expected complete BlendSpace axes or defaults")
        axis = {"name": name, "min": low, "max": high, "grid_num": 4,
                "snap_to_grid": False, "wrap_input": False, **raw}
        axis["min"], axis["max"] = scalar(axis["min"]), scalar(axis["max"])
        _require(isinstance(axis["name"], str) and axis["name"].strip() and axis["min"] < axis["max"]
                 and type(axis["grid_num"]) is int and 1 <= axis["grid_num"] <= 2147483647
                 and type(axis["snap_to_grid"]) is bool and type(axis["wrap_input"]) is bool,
                 "Invalid BlendSpace axis")
        axes.append(axis)
    _require(axes[0]["name"].casefold() != axes[1]["name"].casefold(), "Duplicate BlendSpace axis name")
    rows, paths = params["field"], params["detail"]
    _require(isinstance(rows, list) and isinstance(paths, list) and bool(rows) != bool(paths),
             "Specify only explicit samples or a nonempty animation list")
    if paths:
        # The Python writer spaces positions using the original doubles.
        start, stop = (float(params["extra"].get(k, axes[0][k])) for k in ("min", "max"))
        step = (stop - start) / max(1, len(paths) - 1)
        rows = [{"animation_path": path, "position": [start + i * step, 0]} for i, path in enumerate(paths)]
    samples, positions = [], set()
    for row in rows:
        _require(isinstance(row, dict) and set(row) == {"animation_path", "position"}
                 and isinstance(row["position"], list) and len(row["position"]) in (2, 3),
                 "Expected an exact animation and BlendSpace position")
        animation = package(row["animation_path"])
        _require(animation.casefold() not in {target.casefold(), skeleton.casefold()}, "Invalid animation identity")
        xyz = [scalar(v) for v in row["position"]]
        if len(xyz) == 2:
            xyz.append(0.0)
        _require(xyz[2] == 0.0 and all(a["min"] <= v <= a["max"] for a, v in zip(axes, xyz))
                 and tuple(xyz) not in positions, "Duplicate or out-of-range BlendSpace position")
        positions.add(tuple(xyz))
        samples.append((animation, xyz))
    return target, skeleton, axes, samples


def _check_blendspace(target, skeleton, axes, samples, facts):
    _require(facts["object_path"] == object_path(target) and facts["saved_package"] == target
             and facts["class_path"] == "/Script/Engine.BlendSpace"
             and facts["skeleton"] == object_path(skeleton) and facts["saved_skeleton"] == skeleton
             and facts["skeleton_class"] == "/Script/Engine.Skeleton", "Wrong saved BlendSpace or Skeleton")
    _require(facts["axes"] == axes and all(type(actual[k]) is type(v) for actual, axis in zip(facts["axes"], axes)
                                          for k, v in axis.items()), "Different BlendSpace axes")
    _require(isinstance(facts["samples"], list) and len(facts["samples"]) == len(samples),
             "Different BlendSpace sample count")
    for actual, (animation, xyz) in zip(facts["samples"], samples):
        _require(actual["animation"] == object_path(animation) and actual["saved_package"] == animation
                 and actual["class_path"] == "/Script/Engine.AnimSequence" and actual["skeleton"] == facts["skeleton"]
                 and actual["position"] == xyz and all(type(v) is float for v in actual["position"]),
                 "Different BlendSpace sample or position")
        _require(type(actual["rate_scale"]) is float and actual["rate_scale"] == 1.0 and actual["mirror"] is False
                 and actual["use_single_frame_for_blending"] is False, "Non-default BlendSpace sample playback")


def _blendspace(unreal, target, skeleton, axes, samples):
    """Read the complete layout twice. A matching subset cannot prove an update to an existing asset."""
    def snapshot():
        asset = _asset(unreal, target, unreal.BlendSpace, saved=True)
        rig = _asset(unreal, skeleton, unreal.Skeleton, saved=True)
        # Finish package loads before holding any borrowed sample or axis structs.
        clips = {path: _asset(unreal, path, unreal.AnimSequence, saved=True)
                 for path in dict.fromkeys(path for path, _ in samples)}
        bound = asset.get_editor_property("skeleton")
        _require(bound == rig, "Wrong BlendSpace Skeleton binding")
        parameters = asset.get_editor_property("blend_parameters")
        data = asset.get_editor_property("sample_data")
        _require(isinstance(parameters, (list, tuple, getattr(unreal, "FixedArray", tuple)))
                 and len(parameters) == 3, "Missing BlendSpace axis inventory")
        _require(isinstance(data, (list, tuple, getattr(unreal, "Array", list))) and len(data) == len(samples),
                 "Different BlendSpace sample count")
        measured = []
        for i in range(2):
            axis = parameters[i]
            measured.append({"name": axis.get_editor_property("display_name"),
                             **{key: axis.get_editor_property(key)
                                for key in ("min", "max", "grid_num", "snap_to_grid", "wrap_input")}})
        rows = []
        for item, (path, _) in zip(data, samples):
            animation = item.get_editor_property("animation")
            _require(animation == clips[path], "Incorrect animation binding")
            source_rig = animation.get_editor_property("skeleton")
            _require(source_rig == rig, "Incorrect animation Skeleton binding")
            point = item.get_editor_property("sample_value")
            rows.append({"animation": _path(animation), "class_path": _path(animation.get_class()),
                         "skeleton": _path(source_rig), "position": [point.x, point.y, point.z],
                         "saved_package": _saved(unreal, animation),
                         **{key: item.get_editor_property(key)
                            for key in ("rate_scale", "mirror", "use_single_frame_for_blending")}})
        facts = {"object_path": _path(asset), "class_path": _path(asset.get_class()), "skeleton": _path(bound),
                 "skeleton_class": _path(bound.get_class()), "saved_skeleton": _saved(unreal, rig),
                 "axes": measured, "samples": rows, "saved_package": _saved(unreal, asset)}
        _check_blendspace(target, skeleton, axes, samples, facts)
        return (asset, rig, *clips.values()), facts

    identities, facts = snapshot()
    _require(snapshot() == (identities, facts), "BlendSpace dependencies changed during inspection")
    return facts


def _anim_blueprint_targets(target, skeleton_path, template, saved):
    # The writer creates or reuses a base Blueprint. Its default template
    # label does not imply that a locomotion graph was authored.
    _require(template == "locomotion" and saved is True, "Only saved default Animation Blueprints are supported")
    _require(all(isinstance(p, str) and p == p.strip() for p in (target, skeleton_path)),
             "Use exact Animation Blueprint and Skeleton paths")
    package, skeleton = _package(target), _package(skeleton_path)
    _require(package.casefold() != skeleton.casefold(), "Expected distinct Blueprint and Skeleton packages")
    return package, skeleton


def _check_anim_blueprint(package, skeleton, facts):
    target = object_path(package)
    _require(facts["object_path"] == target and facts["generated_class"] == target + "_C"
             and facts["target_skeleton"] == object_path(skeleton), "Animation Blueprint or Skeleton mismatch")
    _require(facts["class_path"] == "/Script/Engine.AnimBlueprint"
             and facts["generated_type"] == "/Script/Engine.AnimBlueprintGeneratedClass"
             and facts["skeleton_class"] == "/Script/Engine.Skeleton", "Unexpected animation class")
    _require(facts["saved_packages"] == [package, skeleton], "Saved animation packages differ")
    status = facts["compile_status"]
    enum = re.fullmatch(r"<BlueprintStatus\.(\w+): \d+>", status)
    name = enum.group(1) if enum else status.removeprefix("BlueprintStatus.")
    _require(re.fullmatch(r"(?:BS_?)?Up_?To_?Date(?:_?With_?Warnings)?", name, re.ASCII | re.IGNORECASE),
             "Stale Animation Blueprint")


def _anim_blueprint(unreal, target, skeleton_path, template, saved):
    from unreal_tools import blueprint as bp

    package, source = _anim_blueprint_targets(target, skeleton_path, template, saved)

    def snapshot():
        asset = _asset(unreal, package, unreal.AnimBlueprint, saved=True)
        skeleton = _asset(unreal, source, unreal.Skeleton, saved=True)
        assigned = asset.get_editor_property("target_skeleton")
        _require(assigned == skeleton, "Animation Blueprint targets another Skeleton")
        status, current = bp._compile_state(asset)
        generated = asset.generated_class()
        _require(current and generated, "Animation Blueprint class is unavailable or stale")
        facts = {
            "object_path": _path(asset), "class_path": _path(asset.get_class()),
            "target_skeleton": _path(assigned), "skeleton_class": _path(assigned.get_class()),
            "generated_class": _path(generated), "generated_type": _path(generated.get_class()),
            "compile_status": status,
            "saved_packages": [_saved(unreal, asset), _saved(unreal, skeleton)],
        }
        _check_anim_blueprint(package, source, facts)
        return (asset, skeleton, generated), facts

    # Loading the second package can trigger editor callbacks. Keep the actual
    # UObject references too, since a replacement can reuse the same path.
    identities, facts = snapshot()
    _require(snapshot() == (identities, facts), "Animation Blueprint changed during inspection")
    return facts


def _animation_structure(unreal, asset, kind, machine, name, extra):
    from unreal_tools import blueprint as bp

    _require(isinstance(asset, unreal.AnimBlueprint), "Expected an Animation Blueprint")
    graph = json.loads(unreal.AIStudioBridgeLibrary.inspect_anim_blueprint_graph(asset))
    _require(graph["ok"] is True and graph["asset_path"] == _path(asset), "Incomplete animation inspection")
    graphs = graph["graphs"]
    machine_graph = _single((g for g in graphs if g["name"] == machine and g["class"] == "AnimationStateMachineGraph"),
                            "named state machine graph")
    nodes = machine_graph["nodes"]
    _require(nodes and len(nodes) == machine_graph["node_count"], "Incomplete state machine graph")
    machine_node = _single((n for g in graphs if g["class"] == "AnimationGraph" for n in g["nodes"]
                            if n["class"] == "AnimGraphNode_StateMachine" and n["title"] == machine),
                           "state machine owner")
    observed = {"machine": machine_node["name"], "graph": machine_graph["name"]}
    if kind == "machine":
        _require(any(n["class"] == "AnimStateEntryNode" for n in nodes), "Missing state machine entry")
        return observed
    if kind == "wired_machine":
        editor = bp._graph_editor(unreal, asset, "AnimGraph")
        source = bp._node_by_name(editor, machine_node["name"])
        sink = _single((n for n in editor.list_all_nodes() if n.get_class().get_name() == "AnimGraphNode_Root"),
                       "output pose")
        linked = [pin for end in unreal.BlueprintEditorLibrary.list_all_pins(sink)
                  for pin in unreal.BlueprintGraphPinLibrary.list_connected_pins(end)
                  if unreal.BlueprintGraphPinLibrary.get_owning_node(pin) == source]
        observed["output_pin"] = str(unreal.BlueprintGraphPinLibrary.get_pin_name(_single(linked, "output pose link")))
        return observed
    states = [n for n in nodes if n["class"] == "AnimStateNode"]
    if kind in {"state_removed", "state_renamed"}:
        _require(not any(n["title"].casefold() == name.casefold() for n in states),
                 "Old animation state still present")
        observed["absence_confirmed"] = True
        if kind == "state_removed":
            observed["state_names"] = [n["title"] for n in states]
            return observed
        name = extra
    state = _single((n for n in states if n["title"] == name), "named animation state")
    observed["state"] = state["title"]
    if kind == "state" and extra:
        sequence = _asset(unreal, extra, unreal.AnimSequenceBase)
        editor = bp._graph_editor(unreal, asset, name)
        bound = list(editor.list_all_nodes())
        player = _single((node for node in bound if node.get_class().get_name() == "AnimGraphNode_SequencePlayer"
                          and node.get_editor_property("node").get_editor_property("sequence") == sequence),
                         "bound sequence player")
        sink = _single((node for node in bound if node.get_class().get_name() == "AnimGraphNode_StateResult"),
                       "state pose output")
        _require(any(unreal.BlueprintGraphPinLibrary.get_owning_node(other) == player
                     for pin in unreal.BlueprintEditorLibrary.list_all_pins(sink)
                     for other in unreal.BlueprintGraphPinLibrary.list_connected_pins(pin)),
                 "The requested animation does not drive the state pose")
        observed["animation"] = _path(sequence)
    return observed


def _same_value(actual, expected):
    if type(expected) in (float, int):
        return type(actual) in (float, int) and math.isfinite(actual) and math.isclose(
            actual, expected, rel_tol=0, abs_tol=1e-5)
    if isinstance(expected, (list, tuple)):
        return (isinstance(actual, (list, tuple)) and len(actual) == len(expected)
                and all(_same_value(a, b) for a, b in zip(actual, expected)))
    return type(actual) is type(expected) and actual == expected


def _pcg_spec(unreal, graph, requests, links, replace):
    from collections import Counter
    from unreal_tools.pcg import _resolve_settings_class, inspect_graph

    nodes = list(graph.get_editor_property("nodes"))
    _require(requests and (not replace or len(nodes) == len(requests)), "Unexpected PCG node count")
    names = {"input": str(graph.get_input_node().get_name()), "output": str(graph.get_output_node().get_name())}
    observations = {}
    for index, row in enumerate(requests):
        key = row["id"].strip().casefold()
        _require(key and key not in names, "Duplicate or reserved PCG node id")
        cls = _resolve_settings_class(unreal, row["settings_class"]).static_class()
        position = list(row.get("position") or [0, index * 180])
        node = _single((n for n in nodes if n.get_settings().get_class() == cls
                        and list(n.get_node_position()) == position), "PCG node by class and position")
        settings = node.get_settings()
        name = str(node.get_name())
        _require(name not in names.values(), "Aliased PCG node")
        names[key] = name
        properties = {}
        for field, requested in (row.get("properties") or {}).items():
            value = settings.get_editor_property(field)
            if isinstance(value, unreal.Vector):
                value = _vector(value)
            elif isinstance(value, unreal.Vector2D):
                value = [value.x, value.y]
            elif isinstance(value, (unreal.Color, unreal.LinearColor)):
                value = [value.r, value.g, value.b, value.a]
            elif isinstance(value, unreal.Rotator):
                value = [value.roll, value.pitch, value.yaw]
            else:
                value = _read_value(value)
            _require(_same_value(value, requested), "Different PCG setting: " + field)
            properties[field] = value
        observations[name] = {"position": list(node.get_node_position()),
                              "class": _path(settings.get_class()), "properties": properties}
    edges = json.loads(inspect_graph(_reference(graph)))["edges"]
    actual = Counter((e["from_node"], e["from_pin"], e["to_node"], e["to_pin"]) for e in edges)
    expected = Counter((names[e["source"].casefold()], e["source_pin"],
                        names[e["target"].casefold()], e["target_pin"]) for e in links)
    _require(not (expected - actual) and (not replace or actual == expected), "PCG graph topology differs")
    return {"nodes": observations, "edges": edges}


def _key_values(unreal, channel, expected):
    keys = []
    for key in channel.get_keys():
        time = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE)
        _require(time.sub_frame == 0 and key.get_interpolation_mode() == unreal.MovieSceneKeyInterpolation.LINEAR,
                 "Expected linear keys at exact display frames")
        keys.append([int(time.frame_number.value), float(key.get_value())])
    _require(_same_value(keys, expected), "Key times or values differ")
    return keys


def _sequence_range(unreal, section):
    api = unreal.MovieSceneSectionExtensions
    return [api.get_start_frame(section), api.get_end_frame(section)]


def _sequence_keys(unreal, sequence, kind, subject, field):
    from unreal_tools.sequencer import _camera_key_rows

    _require(isinstance(sequence, unreal.LevelSequence), "Expected a Level Sequence")
    rate = sequence.get_display_rate()
    _require(rate.denominator == 1, "Unexpected timebase")
    playback = [sequence.get_playback_start(), sequence.get_playback_end()]
    result = {"rate": rate.numerator, "range": playback}
    tracks = list(sequence.get_tracks())
    sections = unreal.MovieSceneSectionExtensions
    if kind == "float_track":
        track = _single((t for t in tracks if isinstance(t, unreal.MovieSceneFloatTrack)
                         and str(t.get_display_name()) == subject), "float track")
        section = _single(track.get_sections(), "float section")
        channel = _single(sections.get_all_channels(section), "float channel")
        expected = sorted([[key["frame"], key["value"]] if isinstance(key, dict) else list(key) for key in field])
        _require(expected and isinstance(channel, unreal.MovieSceneScriptingFloatChannel)
                 and playback == _sequence_range(unreal, section) == [expected[0][0], expected[-1][0] + 1],
                 "Float playback range differs")
        result["keys"] = _key_values(unreal, channel, expected)
        return result
    track = _single((t for t in tracks if isinstance(t, unreal.MovieSceneCameraCutTrack)), "cut track")
    cuts = list(track.get_sections())
    _require(cuts and len(cuts) == len(subject), "Unexpected number of camera cuts")
    observations = {}
    for index, request in enumerate(subject):
        name = (request.get("name") or f"Camera_{index + 1:02d}").strip()
        _require(name not in observations, "Duplicate camera")
        keys = _camera_key_rows(request)
        interval = [request.get("start_frame", keys[0]["frame"]), request.get("end_frame", keys[-1]["frame"] + 1)]
        binding = _single((b for b in sequence.get_bindings() if str(b.get_display_name()) == name), "camera")
        _require(isinstance(binding.get_object_template(), unreal.CineCameraActor), "Expected a spawned cine camera")
        cut = _single((c for c in cuts if c.get_camera_binding_id() == sequence.get_binding_id(binding)), "camera cut")
        transform = _single((t for t in binding.get_tracks() if isinstance(t, unreal.MovieScene3DTransformTrack)),
                            "camera transform")
        section = _single(transform.get_sections(), "transform section")
        observed = _sequence_range(unreal, cut)
        _require(interval == observed == _sequence_range(unreal, section), "Camera cut range differs")
        channels = list(sections.get_all_channels(section))
        values = {}
        for channel in ("Location", "Rotation"):
            for i, axis in enumerate("XYZ"):
                label = channel + "." + axis
                matched = _single((c for c in channels if str(c.get_name()).split("_", 1)[0] == label), label)
                values[label] = _key_values(unreal, matched, [[k["frame"], k[channel.lower()][i]] for k in keys])
        observations[name] = {"range": observed, "channels": values, "binding": str(binding.get_id())}
    ranges = sorted(c["range"] for c in observations.values())
    _require(playback == [ranges[0][0], ranges[-1][1]], "Camera playback range differs")
    result["cameras"] = observations
    return result


def _editor_observation(challenge, selectors=None):
    """Read only the current editor or exact requested facts on Unreal's main thread."""
    if selectors is not None:
        result = inspect_effect(**selectors)
    else:
        import os
        import sys
        import uuid
        import unreal

        if hasattr(unreal, "UnrealEditorSubsystem"):
            world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        else:
            world = unreal.EditorLevelLibrary.get_editor_world()
        result = {
            "pid": os.getpid(),
            "lifetime": vars(sys).setdefault("_tech_connector_unreal_session_nonce", uuid.uuid4().hex),
            "scene": world.get_outermost().get_path_name(),
            "project_dir": unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()),
        }
    return {"challenge": challenge, "observation": result}


def _observation(reader, selectors, facts):
    """Tie measured facts to this exact reviewed query, including optional defaults.

    The digest is stable for journal comparison. Freshness is checked separately
    by the transport so a challenge token never changes the observed state.
    """
    import hashlib
    import inspect

    bound = inspect.signature(reader).bind(**selectors)
    bound.apply_defaults()
    data = json.dumps([reader.__name__, dict(bound.arguments), facts], allow_nan=False,
                      sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"ok": True, "facts": facts, "observation_digest": hashlib.sha256(data).hexdigest()}


def inspect_project_settings(kind, uproject_path, script_path="", source_plugin_root=""):
    """Desktop-only readback of a project's active Python and plugin configuration."""
    from pathlib import Path

    project = Path(uproject_path).expanduser().resolve(strict=True)
    _require(project.suffix.lower() == ".uproject", "Use the project descriptor")
    descriptor = json.loads(project.read_text(encoding="utf-8-sig"))
    plugins = descriptor["Plugins"]

    def enabled(plugin_name):
        plugin = _single((p for p in plugins if p["Name"].casefold() == plugin_name.casefold()), plugin_name)
        _require(plugin["Enabled"] is True, f"{plugin_name} is not enabled in the project")
        return plugin["Enabled"]

    facts = {"project": str(project), "python_enabled": enabled("PythonScriptPlugin")}
    if kind == "startup":
        script = Path(script_path).expanduser().resolve(strict=True)
        _require(script.is_file(), "Startup script is missing")
        config = project.parent / "Config" / "DefaultEngine.ini"
        settings = "/script/pythonscriptplugin.pythonscriptpluginsettings"
        entries = {}
        section = ""
        for raw in config.read_text(encoding="utf-8-sig").splitlines():
            text = raw.strip()
            if not text or text.startswith((";", "#")):
                continue
            if text.startswith("[") and text.endswith("]"):
                section = text[1:-1].casefold()
                continue
            if section != settings:
                continue
            key, separator, value = text.partition("=")
            if "startupscripts" not in key.casefold():
                continue
            index = re.fullmatch(r"startupscripts\[(\d+)\]", key.strip().casefold())
            _require(separator and index, "Unsupported startup script override")
            number = int(index[1])
            _require(number not in entries, "Duplicate startup script index")
            entries[number] = Path(value.strip().strip('"'))
        matches = [str(p) for p in entries.values() if p.is_absolute() and p.resolve() == script]
        facts["startup"] = _single(matches, "matching startup script")
    elif kind == "bridge":
        from unreal_tools.unreal_project_data import _compiled_plugin_status, _tree_digest

        source = Path(source_plugin_root or Path(__file__).resolve().parents[1] / "plugins" / "AIStudioBridge")
        target = project.parent / "Plugins" / "AIStudioBridge"
        for directory in (source, target):
            _require((directory / "AIStudioBridge.uplugin").is_file() and (directory / "Source").is_dir(),
                     "Missing Unreal bridge descriptor or sources")
        _require(source.resolve() != target.resolve(), "Bridge source and target are identical")
        source_digest = _tree_digest(source)
        copied = _tree_digest(target)
        _require(copied == source_digest, "Installed bridge source differs")
        binary = _compiled_plugin_status(target)
        _require(binary["binary_current"], "Bridge source is installed but still needs a build")
        import hashlib

        digest = hashlib.sha256()
        dll = Path(_single(binary["compiled_binaries"], "active editor DLL"))
        with dll.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        _require(binary == _compiled_plugin_status(target), "Bridge build changed during inspection")
        facts.update(bridge_enabled=enabled("AIStudioBridge"), source_hash=copied,
                     module_build_id=binary["module_build_id"], binary_hash=digest.hexdigest())
    else:
        _require(kind == "python", "Unknown project inspection")
    return _observation(inspect_project_settings, {
        "kind": kind, "uproject_path": uproject_path, "script_path": script_path,
        "source_plugin_root": source_plugin_root,
    }, facts)


def _fbx_source_path(source):
    _require(isinstance(source, str), "Use an exact FBX source path")
    value = source.replace("\\", "/")
    match = re.fullmatch(r'(?:[A-Za-z]:)?/(?:[^/\\:*?"<>|%$\x00-\x1f]+/)*([A-Za-z_][A-Za-z0-9_]*)\.[Ff][Bb][Xx]',
                         value)
    _require(match and (not value.startswith("/") or source == value)
             and all(p == p.strip() and not p.endswith(".")
                     and not re.fullmatch(r"(?i)(?:CON|PRN|AUX|NUL|COM\d|LPT\d)(?:\..*)?", p)
                     for p in value.split("/")[1:]), "Expected an absolute FBX filename without aliases or variables")
    return value, match[1]


def _skeletal_fbx_request(params):
    from unreal_tools.skeletal_mesh_import import character_asset_folder, sanitize_rig_name

    parent, name = params["target"], params["field"]
    mode, selected, physics = params["extra"], params["slot"], params["options"]
    _require(params["require_saved"] is True and params["detail"] == "" and type(physics) is bool
             and isinstance(parent, str) and re.fullmatch(r"/Game(?:/[A-Za-z_][A-Za-z0-9_]*)+", parent)
             and isinstance(name, str) and name == sanitize_rig_name(name) and name.casefold() != "none",
             "Expected a new mesh in a named character folder with a canonical rig name")
    source, _ = _fbx_source_path(params["subject"])
    folder = character_asset_folder(parent, name)
    mesh = folder + "/SKM_" + name
    if mode == "create_new":
        _require(selected == "", "Do not select an existing Skeleton in create_new mode")
        skeleton = folder + "/SK_" + name
    else:
        _require(mode == "use_existing" and not physics and isinstance(selected, str)
                 and selected.startswith("/Game/") and selected == selected.strip(),
                 "Reusing a Skeleton needs its exact path without automatic physics naming")
        skeleton = _package(selected)
        _require(mesh.casefold() != skeleton.casefold(), "Mesh and Skeleton alias the same package")
    return source, mesh, skeleton, folder + "/PHYS_" + name if physics else None


def _check_mesh_physics(expected, names, facts):
    info = facts["physics"]
    if expected is None:
        _require(info is None and facts["registry_physics"] == "None", "Unexpected Physics Asset assignment")
        return
    path = object_path(expected)
    _require(facts["registry_physics"] == "/Script/Engine.PhysicsAsset'" + path + "'"
             and info["saved_package"] == expected and info["path"] == path
             and info["class"] == info["registry_class"] == "/Script/Engine.PhysicsAsset"
             and info["compatible"] is True, "Different or incompatible saved Physics Asset")
    report = info["inventory"]
    _require(report["ok"] is True and report["status"] == "inspected" and report["asset_path"] == path,
             "Foreign physics inventory")
    bodies = set()
    for key, count in (("bodies", "body_count"), ("constraints", "constraint_count")):
        rows = report[key]
        _require(isinstance(rows, list) and type(report[count]) is int and report[count] == len(rows)
                 and info[key] == str(len(rows)), "Incomplete saved physics inventory")
        identifiers = set()
        for index, row in enumerate(rows):
            name = row["name"]
            _require(type(row["index"]) is int and row["index"] == index
                     and isinstance(name, str) and name.strip() and name.casefold() not in identifiers,
                     "Unresolved or duplicate physics subobject")
            identifiers.add(name.casefold())
            if key == "bodies":
                bone = row["bone_name"]
                counts = [row[shape + "_count"] for shape in ("sphere", "box", "capsule", "convex")]
                _require(bone in names and bone not in bodies and all(type(n) is int and n >= 0 for n in counts)
                         and sum(counts) > 0, "Missing collision geometry or foreign physics bone")
                capsules = row["capsules"]
                _require(isinstance(capsules, list) and len(capsules) == row["capsule_count"],
                         "Incomplete collision capsule data")
                for capsule in capsules:
                    radius, length, total = (capsule[k] for k in ("radius", "cylinder_length", "total_length"))
                    _require(all(type(n) in (int, float) and math.isfinite(n) for n in (radius, length, total))
                             and radius > 0 and length >= 0 and math.isclose(total, length + 2 * radius, rel_tol=1e-6),
                             "Inconsistent collision capsule dimensions")
                bodies.add(bone)
            else:
                a, b = row["bone_name_a"], row["bone_name_b"]
                _require(a != b and a in bodies and b in bodies, "Constraint does not join two imported bodies")
    _require(bodies, "An empty Physics Asset is insufficient")


def _check_skeletal_fbx(source, package, skeleton, physics, facts):
    _check_imported_fbx(source, package, skeleton, facts, "SkeletalMesh")
    _require(facts["registry_skeleton_class"] == "/Script/Engine.Skeleton", "Foreign saved Skeleton")
    bones = facts["hierarchy"]
    _require(isinstance(bones, list) and len(bones) >= 2 and facts["registry_bones"] == str(len(bones)),
             "Expected a complete hierarchy with a verifiable parent relationship")
    names = [row["name"] for row in bones]
    _require(all(isinstance(n, str) and n.strip() == n and n.casefold() not in ("", "none") for n in names)
             and len(set(n.casefold() for n in names)) == len(names), "Duplicate or invalid bone names")
    children = {}
    for row in bones:
        parent = row["parent"]
        if children:
            _require(parent in children, "Missing, cyclic or disconnected bone parent")
            children[parent].append(row["name"])
        else:
            _require(parent == "None", "Missing root bone")
        children[row["name"]] = []
    for row in bones:
        _require(isinstance(row["children"], list) and sorted(row["children"]) == sorted(children[row["name"]]),
                 "Mesh and Skeleton hierarchy differ")
    render, count, levels = facts["render"], facts["lod_count"], facts["levels"]
    _require(render["ok"] is True and render["skeletal_mesh_path"] == object_path(package)
             and type(count) is int and count > 0 and type(render["lod_count"]) is int
             and isinstance(render["lods"], list) and isinstance(levels, list)
             and count == render["lod_count"] == len(render["lods"]) == len(levels)
             and facts["registry_lods"] == str(count), "Different mesh or incomplete LOD inventory")
    for i, (row, level) in enumerate(zip(render["lods"], levels)):
        _require(type(row["lod_index"]) is int and row["lod_index"] == i
                 and all(type(n) is int and n > 0 for n in (row["vertex_count"], row["triangle_count"],
                                                           level["vertices"], level["sections"]))
                 and level["vertices"] == row["vertex_count"] and level["sections"] <= row["triangle_count"],
                 "Missing or inconsistent rendered mesh geometry")
    base = render["lods"][0]
    _require(facts["registry_vertices"] == str(base["vertex_count"])
             and facts["registry_triangles"] == str(base["triangle_count"]), "Saved mesh geometry differs")
    _check_mesh_physics(physics, children, facts)


def _skeletal_fbx(unreal, source, package, skeleton, physics):
    """Inspect exact saved links, rendered geometry and bone topology without starting an import."""
    from pathlib import Path
    from unreal_tools.physics import _bridge

    editor = unreal.get_editor_subsystem(unreal.SkeletalMeshEditorSubsystem)
    bridge = _bridge(unreal)
    inspect_render = (getattr(bridge, "inspect_skeletal_mesh_lo_ds", None)
                      or getattr(bridge, "inspect_skeletal_mesh_lods", None))
    _require(editor and callable(inspect_render), "Native Skeletal Mesh inspection unavailable")

    def bone_name(value):
        _require(isinstance(value, (str, getattr(unreal, "Name", str))), "Missing native bone name")
        return str(value)

    def names(values):
        _require(isinstance(values, (list, tuple, getattr(unreal, "Array", list))), "Missing bone inventory")
        return [bone_name(value) for value in values]

    def saved_dependency(path):
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        data = registry.get_asset_by_object_path(object_path(path), True)
        _require(data and data.is_valid() is True and data.is_redirector() is False
                 and str(data.package_name) == path and str(data.asset_name) == path.rsplit("/", 1)[1],
                 "Different saved mesh dependency")
        cls = data.asset_class_path
        return data, str(cls.package_name) + "." + str(cls.asset_name)

    def snapshot():
        mesh = _asset(unreal, package, unreal.SkeletalMesh, saved=True)
        rig = _asset(unreal, skeleton, unreal.Skeleton, saved=True)
        collision = _asset(unreal, physics, unreal.PhysicsAsset, saved=True) if physics else None
        _require(mesh.get_editor_property("skeleton") == rig and mesh.get_editor_property("physics_asset") == collision,
                 "Different live Skeleton or Physics Asset")
        importer, stamp, data, facts = _fbx_asset_details(unreal, mesh, rig, source, package)
        count = editor.get_lod_count(mesh)
        _require(type(count) is int and count > 0 and str(count) == data.get_tag_value("LODs"), "Unknown mesh LODs")
        facts.update({
            "registry_bones": data.get_tag_value("Bones"), "registry_lods": data.get_tag_value("LODs"),
            "registry_vertices": data.get_tag_value("Vertices"), "registry_triangles": data.get_tag_value("Triangles"),
            "registry_physics": data.get_tag_value("PhysicsAsset"), "physics": None,
            "registry_skeleton_class": saved_dependency(skeleton)[1],
            "hierarchy": [{"name": bone, "parent": bone_name(mesh.get_bone_parent(bone)),
                           "children": names(mesh.get_bone_children(bone))}
                          for bone in names(rig.get_reference_pose().get_bone_names())],
            "render": json.loads(inspect_render(package), object_pairs_hook=_import_record), "lod_count": count,
            "levels": [{"vertices": editor.get_num_verts(mesh, i), "sections": editor.get_num_sections(mesh, i)}
                       for i in range(count)],
        })
        if physics:
            saved, cls = saved_dependency(physics)
            facts["physics"] = {
                "path": _path(collision), "class": _path(collision.get_class()), "registry_class": cls,
                "compatible": editor.is_physics_asset_compatible(mesh, collision),
                "inventory": json.loads(bridge.inspect_physics_asset(physics), object_pairs_hook=_import_record),
                "bodies": saved.get_tag_value("Bodies"), "constraints": saved.get_tag_value("Constraints"),
                "saved_package": _saved(unreal, collision),
            }
        facts.update(saved_package=_saved(unreal, mesh), saved_skeleton=_saved(unreal, rig))
        _check_skeletal_fbx(source, package, skeleton, physics, facts)
        _require(mesh.get_editor_property("skeleton") == rig and mesh.get_editor_property("physics_asset") == collision
                 and mesh.get_editor_property("asset_import_data") == importer
                 and _import_stamp(Path(source).stat()) == stamp, "Mesh links or source changed during inspection")
        return (mesh, rig, collision, importer, stamp), facts

    identities, facts = snapshot()
    _require(snapshot() == (identities, facts), "Skeletal import changed during inspection")
    mesh, rig, collision, _, _ = identities
    _require(_asset(unreal, package, unreal.SkeletalMesh, saved=True) == mesh
             and _asset(unreal, skeleton, unreal.Skeleton, saved=True) == rig
             and (not physics or _asset(unreal, physics, unreal.PhysicsAsset, saved=True) == collision),
             "Saved mesh dependency replaced during inspection")
    return facts


def _animation_fbx_request(params):
    folder, source, skeleton = params["target"], params["subject"], params["field"]
    _require(params["require_saved"] is True and type(params["extra"]) is bool and params.get("options") is None,
             "Expected a saved animation and an explicit replacement policy")
    if params["kind"] == "fbx_animation":
        _require(params["detail"] in ("animation", "anim") and params["slot"] is False,
                 "This inspection covers only animation-only FBX imports without LOD assembly")
    else:
        _require(params["kind"] == "animation_import" and params["detail"] == "" and params.get("slot") is None,
                 "A renamed animation requires separate inspection")
    _require(isinstance(folder, str) and re.fullmatch(r"/Game(?:/[A-Za-z_][A-Za-z0-9_]*)+", folder)
             and isinstance(source, str) and isinstance(skeleton, str) and skeleton.startswith("/Game/")
             and skeleton == skeleton.strip(), "Use exact FBX, destination and Skeleton paths")
    value, stem = _fbx_source_path(source)
    package = folder + "/" + stem
    skeleton = _package(skeleton)
    _require(package.casefold() != skeleton.casefold(), "Animation and Skeleton must be different packages")
    return value, package, skeleton


def _fbx_source_tag(raw, source, package, roots):
    """FAssetImportInfo may store a path relative to the package directory or Unreal's BaseDir."""
    import ntpath
    import posixpath

    record = _single(_import_tag_entries(raw), "FBX source per asset")
    filename = record["RelativeFilename"].replace("\\", "/")
    if filename == source:
        _require(roots == {}, "Unexpected roots for an absolute FBX source")
    else:
        _require(filename and not filename.startswith("/") and ":" not in filename and "\x00" not in filename
                 and isinstance(roots, dict) and set(roots) == {"base", "content"}
                 and all(isinstance(root, str) and re.match(r"^(?:[A-Za-z]:)?/(?!/)", root)
                         for root in roots.values()), "Invalid relative FBX registry path")
        # Never open a metadata path. Both native filename getters must separately
        # return the exact approved absolute path before the file can be read.
        parent = package.removeprefix("/Game/").rsplit("/", 1)[0]
        path = posixpath if source.startswith("/") else ntpath
        candidates = [path.normpath(path.join(base, filename)).replace("\\", "/")
                      for base in (roots["base"], path.join(roots["content"], parent))]
        _require(source in candidates, "Different registered FBX source")
    digest = record.get("FileMD5")
    _require(isinstance(digest, str) and re.fullmatch(r"[0-9a-fA-F]{32}", digest) and digest != "0" * 32,
             "Missing FBX import digest")
    return digest.lower()


def _check_imported_fbx(source, package, skeleton, facts, class_name):
    path, rig = object_path(package), object_path(skeleton)
    _require(facts["current_targets"] == facts["disk_targets"] == [path]
             and facts["object_path"] == path and facts["saved_package"] == facts["registry_package"] == package
             and facts["registry_name"] == package.rsplit("/", 1)[1]
             and facts["class_path"] == facts["registry_class"] == "/Script/Engine." + class_name
             and re.fullmatch(re.escape(path) + r":\w+", facts["import_data"]),
             "Missing or ambiguous saved FBX destination")
    _require(facts["skeleton"] == rig and facts["saved_skeleton"] == skeleton
             and facts["skeleton_class"] == "/Script/Engine.Skeleton"
             and facts["registry_skeleton"] == "/Script/Engine.Skeleton'" + rig + "'",
             "Imported asset has a different Skeleton")
    _require(facts["source"] == facts["first_filename"] == source and facts["filenames"] == [source]
             and type(facts["binary_version"]) is int and 7000 <= facts["binary_version"] < 8000
             and _fbx_source_tag(facts["import_tag"], source, package, facts["path_roots"]) == facts["file_md5"],
             "Different FBX file or source digest")


def _check_animation_fbx(source, package, skeleton, facts):
    _check_imported_fbx(source, package, skeleton, facts, "AnimSequence")
    tracks = facts["tracks"]
    _require(isinstance(tracks, list) and tracks and all(isinstance(t, str) and t.strip() == t
             and t.casefold() not in ("", "none") for t in tracks)
             and len({t.casefold() for t in tracks}) == len(tracks)
             and isinstance(facts["bones"], dict) and set(facts["bones"]) == set(tracks)
             and all(found is True for found in facts["bones"].values()), "Missing, duplicate or unbound bone track")
    frames, keys, duration = facts["frames"], facts["keys"], facts["duration"]
    rate = re.fullmatch(r"\(Numerator=([1-9]\d*),Denominator=([1-9]\d*)\)", facts["registry_rate"])
    _require(type(frames) is int and frames > 0 and type(keys) is int and keys == frames + 1
             and facts["registry_keys"] == str(keys) and rate and type(duration) is float
             and math.isfinite(duration) and duration > 0 and re.fullmatch(r"\d+\.\d+", facts["registry_duration"])
             and math.isclose(float(facts["registry_duration"]), duration, rel_tol=0, abs_tol=5.1e-7)
             and math.isclose(frames * int(rate[2]) / int(rate[1]), duration, rel_tol=1e-6, abs_tol=5.1e-7),
             "Different saved animation frame rate, keys or duration")


def _fbx_asset_details(unreal, asset, rig, source, package):
    """Read provenance and inventory for a single FBX import on an exact Skeleton."""
    registry = unreal.AssetRegistryHelpers.get_asset_registry()

    def binary_version(header):
        _require(len(header) == 33 and header.startswith(b"Kaydara FBX Binary  \x00\x1a\x00"),
                 "Expected a binary FBX source")
        return {"binary_version": int.from_bytes(header[23:27], "little")}

    data = registry.get_asset_by_object_path(object_path(package), True)
    _require(data and data.is_valid() is True and data.is_redirector() is False,
             "Missing or redirected FBX asset registry entry")
    importer = asset.get_editor_property("asset_import_data")
    _require(isinstance(importer, unreal.AssetImportData) and importer.get_outer() == asset
             and importer.get_outermost() == asset.get_outermost(), "Foreign FBX asset import data")
    files, first = importer.extract_filenames(), importer.get_first_filename()
    arrays = (list, tuple, getattr(unreal, "Array", list))
    _require(isinstance(files, arrays) and len(files) == 1
             and all(isinstance(f, str) and f.replace("\\", "/") == source for f in (files[0], first)),
             "Expected one exact FBX asset source")
    tag = data.get_tag_value("AssetImportData")
    filename = _single(_import_tag_entries(tag), "FBX source per asset")["RelativeFilename"].replace("\\", "/")
    roots = {}
    if filename and not filename.startswith("/") and ":" not in filename:
        paths = unreal.Paths
        roots = {"base": paths.convert_relative_path_to_full(".").replace("\\", "/"),
                 "content": paths.convert_relative_path_to_full(paths.project_content_dir()).replace("\\", "/")}
    _fbx_source_tag(tag, source, package, roots)
    stamp, facts = _read_import_source(source, binary_version)
    cls = data.asset_class_path
    targets = [(source, package)]
    classes = {"AnimSequence", "SkeletalMesh", "StaticMesh"}
    facts.update({
        "current_targets": _import_inventory(unreal, registry, targets, False, classes),
        "disk_targets": _import_inventory(unreal, registry, targets, True, classes),
        "object_path": _path(asset), "class_path": _path(asset.get_class()),
        "import_data": _path(importer), "filenames": [files[0].replace("\\", "/")],
        "first_filename": first.replace("\\", "/"), "import_tag": tag, "path_roots": roots,
        "registry_package": str(data.package_name), "registry_name": str(data.asset_name),
        "registry_class": str(cls.package_name) + "." + str(cls.asset_name),
        "skeleton": _path(asset.get_editor_property("skeleton")), "skeleton_class": _path(rig.get_class()),
        "registry_skeleton": data.get_tag_value("Skeleton"),
    })
    return importer, stamp, data, facts


def _animation_fbx(unreal, source, package, skeleton):
    """Verify the current animation-only import. Do not infer creation, replacement, or motion fidelity."""
    from pathlib import Path

    def snapshot():
        asset = _asset(unreal, package, unreal.AnimSequence, saved=True)
        rig = _asset(unreal, skeleton, unreal.Skeleton, saved=True)
        _require(asset.get_editor_property("skeleton") == rig, "Different live animation Skeleton")
        importer, stamp, data, facts = _fbx_asset_details(unreal, asset, rig, source, package)
        arrays = (list, tuple, getattr(unreal, "Array", list))
        lib = unreal.AnimationLibrary
        tracks = lib.get_animation_track_names(asset)
        _require(isinstance(tracks, arrays), "Missing animation bone inventory")
        names = [str(name) for name in tracks]
        facts.update({
            "registry_rate": data.get_tag_value("TargetFrameRate"),
            "registry_keys": data.get_tag_value("NumberOfSampledKeys"),
            "registry_duration": data.get_tag_value("SequenceLength"),
            "tracks": names, "bones": {name: lib.does_bone_name_exist(asset, name) for name in names},
            "frames": lib.get_num_frames(asset), "keys": lib.get_num_keys(asset),
            "duration": lib.get_sequence_length(asset),
            "saved_package": _saved(unreal, asset), "saved_skeleton": _saved(unreal, rig),
        })
        _check_animation_fbx(source, package, skeleton, facts)
        _require(asset.get_editor_property("skeleton") == rig and asset.get_editor_property("asset_import_data") == importer
                 and _import_stamp(Path(source).stat()) == stamp, "Animation source or Skeleton changed during inspection")
        return (asset, importer, rig, stamp), facts

    identities, facts = snapshot()
    _require(snapshot() == (identities, facts), "Animation import changed during inspection")
    return facts


def _texture_request(params):
    destination, sources = params["target"], params["subject"]
    _require(isinstance(destination, str) and re.fullmatch(r"/Game(?:/[A-Za-z_][A-Za-z0-9_]*)+", destination)
             and params["require_saved"] is True and params["field"] is False
             and all(params.get(key) is None for key in ("detail", "extra", "slot", "options")),
             "Expected a saved, non-replacing import into an exact project folder")
    if isinstance(sources, str):
        sources = [sources]
    _require(isinstance(sources, list) and sources, "Expected the reviewed PNG source paths")
    targets = []
    for value in sources:
        _require(isinstance(value, str), "Expected a source filename")
        source = value.replace("\\", "/")
        _require(not source.startswith("/") or source == value, "Ambiguous texture source separators")
        match = re.fullmatch(r'(?:[A-Za-z]:)?/(?:[^/\\:*?"<>|\x00-\x1f]+/)*([A-Za-z_][A-Za-z0-9_]*)\.[Pp][Nn][Gg]',
                             source)
        _require(match and all(part == part.strip() and not part.endswith(".")
                 and not re.fullmatch(r"(?i)(?:CON|PRN|AUX|NUL|COM\d|LPT\d)(?:\..*)?", part)
                 for part in source.split("/")[1:]), "Use exact absolute PNG paths without aliases")
        targets.append((source, destination + "/" + match[1]))
    _require(len({package.casefold() for _, package in targets}) == len(targets), "Ambiguous texture packages")
    return targets


def _png_stamp(info):
    return _import_stamp(info)


def _import_stamp(info):
    import stat

    _require(stat.S_ISREG(info.st_mode), "Expected a regular import source")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _png_source(source):
    """Compare the approved file to the importer's own FileMD5 and the texture's pixel dimensions."""
    import zlib

    def dimensions(header):
        _require(len(header) == 33 and header[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
                 and zlib.crc32(header[12:29]) == int.from_bytes(header[29:33], "big"), "Invalid PNG header")
        return {"png_size": [int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")]}

    return _read_import_source(source, dimensions)


def _read_import_source(source, header_fields):
    import hashlib
    import os
    from pathlib import Path

    path = Path(source)
    try:
        _require(path.is_absolute() and path.resolve(strict=True).as_posix() == source,
                 "Missing or redirected import source")
        before = path.stat()
        stamp = _import_stamp(before)
        # FAssetImportInfo stores MD5. Use this only for import compatibility.
        digest = hashlib.md5(usedforsecurity=False)
        with path.open("rb") as stream:
            _require(_import_stamp(os.fstat(stream.fileno())) == stamp, "Import source replaced before inspection")
            header = stream.read(33)
            fields = header_fields(header)
            digest.update(header)
            remaining = before.st_size - len(header)
            while remaining > 0:
                block = stream.read(min(remaining, 1024 * 1024))
                _require(block, "Import source was truncated")
                digest.update(block)
                remaining -= len(block)
            _require(stream.tell() == before.st_size and _import_stamp(os.fstat(stream.fileno())) == stamp
                     and _import_stamp(path.stat()) == stamp, "Import source changed during inspection")
    except OSError as exc:
        raise ValueError("Import source unavailable") from exc
    return stamp, {"source": source, "file_md5": digest.hexdigest(), **fields}


def _texture_tag_entries(raw):
    return _import_tag_entries(raw)


def _import_record(pairs):
    data = dict(pairs)
    _require(len(data) == len(pairs), "Ambiguous asset import metadata")
    return data


def _import_tag_entries(raw):
    _require(isinstance(raw, str), "Missing import registry data")
    entries = json.loads(raw, object_pairs_hook=_import_record)
    _require(isinstance(entries, list) and all(isinstance(row, dict)
             and isinstance(row.get("RelativeFilename"), str) for row in entries), "Invalid import source metadata")
    return entries


def _texture_import_md5(raw, source):
    record = _single(_texture_tag_entries(raw), "source per texture")
    _require(record["RelativeFilename"].replace("\\", "/") == source, "Different registry texture source")
    digest = record.get("FileMD5")
    _require(isinstance(digest, str) and re.fullmatch(r"[0-9a-fA-F]{32}", digest) and digest != "0" * 32,
             "Missing source digest in the texture registry")
    return digest.lower()


def _check_texture_set(targets, facts):
    rows = facts["textures"]
    _require(isinstance(rows, list) and len(rows) == len(targets), "Incomplete texture batch")
    expected = sorted(object_path(package) for _, package in targets)
    _require(facts["current_targets"] == facts["disk_targets"] == expected,
             "Missing or ambiguous texture batch destinations")
    for (source, package), row in zip(targets, rows):
        path = object_path(package)
        _require(row["object_path"] == path and row["saved_package"] == row["registry_package"] == package
                 and row["registry_name"] == package.rsplit("/", 1)[1]
                 and row["class_path"] == row["registry_class"] == "/Script/Engine.Texture2D"
                 and re.fullmatch(re.escape(path) + r":\w+", row["import_data"]),
                 "Different saved texture or import data owner")
        _require(row["source"] == row["first_filename"] == source and row["filenames"] == [source],
                 "Different texture import source")
        _require(_texture_import_md5(row["import_tag"], source) == row["file_md5"],
                 "Texture source bytes differ from the import")
        for size in (row["png_size"], row["texture_size"]):
            _require(isinstance(size, list) and len(size) == 2
                     and all(type(n) is int and n > 0 for n in size), "Missing texture dimensions")
        width, height = row["png_size"]
        _require(row["texture_size"] == [width, height] and row["registry_size"] == f"{width}x{height}",
                 "Texture dimensions differ from the source")


def _texture_inventory(unreal, registry, targets, disk_only):
    return _import_inventory(unreal, registry, targets, disk_only, {"Texture2D"})


def _import_inventory(unreal, registry, targets, disk_only, classes):
    """An older matching asset cannot stand in for a second, renamed import of the same source."""
    folder = targets[0][1].rsplit("/", 1)[0]
    names = {package.rsplit("/", 1)[1].casefold() for _, package in targets}
    files = {source.rsplit("/", 1)[1].casefold() for source, _ in targets}
    _require(registry.is_loading_assets() is False, "Asset registry scan is incomplete")
    inventory = registry.get_assets_by_path(folder, False, disk_only)
    _require(isinstance(inventory, (list, tuple, getattr(unreal, "Array", list))), "Missing destination inventory")
    selected = []
    for data in inventory:
        _require(data.is_valid() is True, "Incomplete import destination inventory")
        name = str(data.asset_name)
        if name.casefold() not in names:
            cls = data.asset_class_path
            if str(cls.package_name) != "/Script/Engine" or str(cls.asset_name) not in classes:
                continue
            entries = _import_tag_entries(data.get_tag_value("AssetImportData"))
            _require(entries, "Unidentified sibling asset source")
            if not any(row["RelativeFilename"].replace("\\", "/").rsplit("/", 1)[-1].casefold() in files
                       for row in entries):
                continue
        selected.append(str(data.package_name) + "." + name)
    _require(registry.is_loading_assets() is False, "Asset registry scan restarted")
    return sorted(selected)


def _texture_set(unreal, targets):
    """Observe every source and destination twice. Never follow a path supplied by asset metadata."""
    from pathlib import Path

    def snapshot():
        objects, rows = [], []
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        for source, package in targets:
            asset = _asset(unreal, package, unreal.Texture2D, saved=True)
            data = registry.get_asset_by_object_path(object_path(package), True)
            _require(data and data.is_valid() is True and data.is_redirector() is False,
                     "Missing or redirected texture registry entry")
            importer = asset.get_editor_property("asset_import_data")
            _require(isinstance(importer, unreal.AssetImportData) and importer.get_outer() == asset
                     and importer.get_outermost() == asset.get_outermost(), "Foreign texture import data")
            files = importer.extract_filenames()
            _require(isinstance(files, (list, tuple, getattr(unreal, "Array", list))) and len(files) == 1,
                     "Expected a single imported texture source")
            first = importer.get_first_filename()
            _require(all(isinstance(item, str) and item.replace("\\", "/") == source for item in (files[0], first)),
                     "Unexpected source on the current texture")
            tag = data.get_tag_value("AssetImportData")
            _texture_import_md5(tag, source)
            stamp, file_facts = _png_source(source)
            objects.append((asset, importer, stamp))
            cls = data.asset_class_path
            rows.append({**file_facts, "object_path": _path(asset), "class_path": _path(asset.get_class()),
                         "import_data": _path(importer), "filenames": [files[0].replace("\\", "/")],
                         "first_filename": first.replace("\\", "/"),
                         "texture_size": [asset.blueprint_get_size_x(), asset.blueprint_get_size_y()],
                         "registry_package": str(data.package_name), "registry_name": str(data.asset_name),
                         "registry_class": str(cls.package_name) + "." + str(cls.asset_name),
                         "registry_size": data.get_tag_value("Dimensions"),
                         "import_tag": tag, "saved_package": _saved(unreal, asset)})
        facts = {"textures": rows, "current_targets": _texture_inventory(unreal, registry, targets, False),
                 "disk_targets": _texture_inventory(unreal, registry, targets, True)}
        _check_texture_set(targets, facts)
        return objects, facts

    objects, facts = snapshot()
    _require(snapshot() == (objects, facts), "Texture batch changed during inspection")
    # Hashing later sources can take time. Recheck earlier files and saved owners before returning the set.
    for (source, package), (asset, importer, stamp) in zip(targets, objects):
        _require(_asset(unreal, package, unreal.Texture2D, saved=True) == asset
                 and asset.get_editor_property("asset_import_data") == importer
                 and _png_stamp(Path(source).stat()) == stamp, "Texture batch changed during inspection")
    return facts


def _expression_gate_request(params):
    from tech_connector.services.boolean_expression_service import parse_boolean_expression

    name = params["subject"]
    _require(isinstance(name, str) and re.fullmatch(r"[A-Za-z]\w*", name) and name.casefold() != "none"
             and params.get("require_saved") is True and params["extra"] is False
             and params.get("slot") is None and params.get("options") is None,
             "Only saved, fully specified Boolean functions with no inherited behavior can be replayed")
    try:
        _, members, cases = parse_boolean_expression(params["field"])
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Malformed Boolean expression") from exc
    _require(members and len(set(name.casefold() for name in members)) == len(members),
             "Boolean input names must be unambiguous")
    variables = params["detail"]
    _require(isinstance(variables, list) and 0 < len(variables) <= len(members), "Invalid member declarations")
    expected = {}
    for row in variables:
        _require(isinstance(row, dict) and set(row) <= {"name", "default_value", "instance_editable"}
                 and row.get("name") in members and row["name"] not in expected
                 and type(row.get("default_value", False)) is bool and type(row.get("instance_editable", True)) is bool,
                 "Expected a unique Boolean declaration used by the function")
        expected[row["name"]] = {"default_value": row.get("default_value", False),
                                 "instance_editable": row.get("instance_editable", True)}
    return _package(params["target"]), name, cases, expected


def _check_expression_gate(package, name, cases, expected, facts):
    _require(facts.get("function") == name and facts.get("saved_package") == package
             and facts.get("graph") == object_path(package) + ":" + name
             and facts.get("execution") == "actual_blueprint_vm_on_transient_instances"
             and facts.get("class_defaults_written") is False and facts.get("source_unchanged") is True
             and facts.get("construction_scripts_executed") is False and facts.get("ok") is True,
             "Missing independent VM verification of the reviewed Blueprint")
    actual = facts.get("cases")
    _require(isinstance(actual, list) and len(actual) == len(cases), "Incomplete Boolean evaluation")
    for case, observed in zip(cases, actual):
        _require(isinstance(observed, dict) and isinstance(observed.get("properties"), dict)
                 and observed["properties"].keys() == case["properties"].keys()
                 and all(observed["properties"][k] is v for k, v in case["properties"].items())
                 and observed.get("actual") is case["expected"] and observed.get("expected") is case["expected"]
                 and observed.get("passed") is True, "Boolean result or input combination differs")
    metadata = facts.get("member_metadata")
    for key, wanted in expected.items():
        _require(isinstance(metadata, dict) and isinstance(metadata.get(key), dict)
                 and all(metadata[key].get(k) is v for k, v in wanted.items()),
                 "A declared Boolean default or editability changed")


def _expression_gate(unreal, package, name, cases, expected):
    from unreal_tools.blueprint import evaluate_boolean_gate

    asset = _asset(unreal, package, unreal.Blueprint, saved=True)
    _require(asset.get_editor_property("status") == unreal.BlueprintStatus.BS_UP_TO_DATE,
             "The saved Blueprint must compile cleanly")
    facts = json.loads(evaluate_boolean_gate(package, name, cases))
    _require(_asset(unreal, package, unreal.Blueprint, saved=True) == asset,
             "Blueprint changed during independent evaluation")
    facts.update(saved_package=package, graph=object_path(package) + ":" + name, function=name)
    _check_expression_gate(package, name, cases, expected, facts)
    return facts


def _literal_gate_request(params):
    path, name, expression = params["target"], params["subject"], params["field"]
    _require(isinstance(path, str) and path == path.strip() and params["require_saved"] is True
             and isinstance(name, str) and re.fullmatch(r"[A-Za-z_]\w*", name) and name.casefold() != "none",
             "Use an exact saved Blueprint function")
    _require(expression in ("True", "False") and params["detail"] == [] and params["extra"] is False
             and params.get("slot") is None and params.get("options") is None,
             "Only direct Boolean literals without declarations or preserved logic can be inspected")
    return _package(path), name, expression.lower()


def _check_literal_gate(package, name, literal, facts):
    path = object_path(package)
    graph = path + ":" + name
    _require(facts["object_path"] == path and facts["saved_package"] == package
             and facts["class_path"] == "/Script/Engine.Blueprint"
             and facts["generated_class"] == path + "_C"
             and facts["generated_type"] == "/Script/Engine.BlueprintGeneratedClass"
             and facts["compiled"] is True and facts["implemented"] is True
             and facts["function"] == name and facts["graph"] == graph,
             "Different saved Blueprint, generated class or function")
    entry, result = facts["entry"], facts["result"]
    for node, kind in ((entry, "FunctionEntry"), (result, "FunctionResult")):
        _require(node["class"] == "/Script/BlueprintGraph.K2Node_" + kind
                 and re.fullmatch(re.escape(graph) + r"\.\w+", node["path"]),
                 "Foreign Blueprint function node")
    source, dest = entry["path"], result["path"]
    types = facts["pin_types"]
    _require(isinstance(types, dict) and set(types) == {"then", "execute", "ReturnValue"}
             and types["then"] == types["execute"], "Different execution pin types")
    for key, category in (("then", "exec"), ("ReturnValue", "bool")):
        exported = types[key]
        _require(isinstance(exported, str) and exported.startswith('(') and exported.endswith(')')
                 and re.findall(r'\bPinCategory="([^"]*)"', exported) == [category]
                 and not re.search(r"\b(?:ContainerType=(?!None\b)|bIsReference=True\b)", exported),
                 "Unexpected function pin type")
    _require(source != dest and facts["pins"] == {
        "then": {"node": source, "direction": "output", "links": [[dest, "execute"]]},
        "execute": {"node": dest, "direction": "input", "links": [[source, "then"]]},
        "ReturnValue": {"node": dest, "direction": "input", "links": []},
    }, "Expected direct execution and one unconnected scalar Boolean result")
    _require(facts["literal"] == literal, "Different Boolean return literal")


def _literal_gate(unreal, package, name, literal):
    """Inspect a saved direct return. Never invoke the function or infer a previous VM test."""
    api, pins = unreal.BlueprintEditorLibrary, unreal.BlueprintGraphPinLibrary

    def inventory(rows):
        _require(isinstance(rows, (list, tuple, getattr(unreal, "Array", list))), "Missing graph inventory")
        return list(rows)

    def snapshot():
        asset = _asset(unreal, package, unreal.Blueprint, saved=True)
        status = asset.get_editor_property("status")
        current = unreal.BlueprintStatus.BS_UP_TO_DATE
        _require(type(status) is type(current) and status == current, "Blueprint needs a clean compile")
        generated = asset.generated_class()
        _require(generated and generated.get_outermost() == asset.get_outermost(), "Foreign generated class")
        function = _single((f for f in inventory(api.list_functions(asset))
                            if str(f.name).casefold() == name.casefold()), "matching function")
        graph = _single((g for g in inventory(api.list_graphs(asset))
                         if str(g.get_name()).casefold() == name.casefold()), "matching graph")
        editor = unreal.BlueprintGraphEditor.get_graph_editor_by_name(asset, name)
        _require(editor and editor.get_graph() == graph and graph.get_outer() == asset
                 and str(graph.get_name()) == name and not inventory(editor.list_nodes_with_errors()),
                 "Different graph or unresolved node errors")
        nodes = inventory(editor.list_all_nodes())
        _require(len(nodes) == 2 and all(node.get_outer() == graph for node in nodes),
                 "Expected only the function entry and return in the reviewed graph")
        entry = _single((n for n in nodes if str(n.get_class().get_name()) == "K2Node_FunctionEntry"), "entry")
        result = _single((n for n in nodes if str(n.get_class().get_name()) == "K2Node_FunctionResult"), "return")
        facts = {"object_path": _path(asset), "class_path": _path(asset.get_class()),
                 "generated_class": _path(generated), "generated_type": _path(generated.get_class()),
                 "compiled": status == current, "function": str(function.name), "implemented": function.is_implemented,
                 "graph": _path(graph), "entry": {"path": _path(entry), "class": _path(entry.get_class())},
                 "result": {"path": _path(result), "class": _path(result.get_class())},
                 "pins": {}, "pin_types": {}}
        native = {}
        for node in (entry, result):
            for pin in inventory(api.list_all_pins(node)):
                _require(pins.is_valid(pin) is True and pins.get_owning_node(pin) == node, "Invalid pin owner")
                key = str(pins.get_pin_name(pin))
                _require(key in {"then", "execute", "ReturnValue"} and key not in native, "Unexpected function pin")
                native[key] = pin
        _require(set(native) == {"then", "execute", "ReturnValue"}, "Incomplete Boolean function signature")
        for key, pin in native.items():
            direction = pins.get_pin_direction(pin)
            enum = unreal.EdGraphPinDirection
            _require(type(direction) is type(enum.EGPD_INPUT) and direction in (enum.EGPD_INPUT, enum.EGPD_OUTPUT),
                     "Unknown graph pin direction")
            exported = pins.get_pin_type(pin).export_text()
            facts["pin_types"][key] = exported
            if key == "ReturnValue":
                _require(exported == api.get_basic_type_by_name("bool").export_text(), "Expected a scalar Boolean")
            links = []
            for other in inventory(pins.list_connected_pins(pin)):
                _require(pins.is_valid(other) is True, "Invalid linked pin")
                peer = str(pins.get_pin_name(other))
                _require(peer in native and pins.is_same_native_pin(other, native[peer]) is True, "Foreign pin link")
                links.append([_path(pins.get_owning_node(other)), peer])
            facts["pins"][key] = {"node": _path(pins.get_owning_node(pin)),
                                  "direction": "input" if direction == enum.EGPD_INPUT else "output", "links": links}
        facts["literal"] = pins.get_pin_value(native["ReturnValue"])
        final_status = asset.get_editor_property("status")
        _require(type(final_status) is type(current) and final_status == current
                 and asset.generated_class() == generated and editor.get_graph() == graph,
                 "Blueprint compile state changed during inspection")
        facts["saved_package"] = _saved(unreal, asset)
        _check_literal_gate(package, name, literal, facts)
        return (asset, generated, graph, entry, result), native, facts

    objects, first, facts = snapshot()
    again, second, observed = snapshot()
    _require(objects == again and observed == facts
             and all(pins.is_valid(pin) is True and pins.is_valid(second[key]) is True
                     and pins.is_same_native_pin(pin, second[key]) is True for key, pin in first.items()),
             "Blueprint return graph changed during inspection")
    return facts


def _widget_pair(value):
    """The spec writer narrows each canvas coordinate to a C++ float."""
    import struct

    _require(isinstance(value, list) and len(value) == 2 and all(
        type(v) in (int, float) and abs(v) <= 3.4028234663852886e38 for v in value),
        "Expected two finite canvas coordinates")
    result = [struct.unpack("f", struct.pack("f", v))[0] for v in value]
    _require(all(new or not old for new, old in zip(result, value)), "Unrepresentable canvas coordinate")
    return result


def _widget_request(params):
    def name(value):
        return isinstance(value, str) and value.casefold() != "none" and re.fullmatch(r"[A-Za-z_]\w*", value)

    path = params["target"]
    _require(params["require_saved"] is True and isinstance(path, str)
             and re.fullmatch(r"/Game/(?:[A-Za-z_]\w*/)*[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?", path)
             and all(params.get(k) is None for k in ("extra", "slot", "options")),
             "Expected a saved Widget Blueprint at an exact game path")
    if params["kind"] == "widget_canvas":
        root, label, text = params["subject"], params["field"], params["detail"]
        position, auto_size, size = [64.0, 64.0], True, None
    else:
        _require(params["kind"] == "widget_spec" and params.get("field") is None and params.get("detail") is None,
                 "Unexpected Widget Blueprint selectors")
        rows = params["subject"]
        if isinstance(rows, dict):
            _require(set(rows) == {"widgets"}, "Unreviewed widget specification options")
            rows = rows["widgets"]
        _require(isinstance(rows, list) and len(rows) == 2 and all(isinstance(r, dict) for r in rows),
                 "Expected one canvas and one text widget")
        canvas, child = rows
        _require(set(canvas) <= {"id", "class", "name", "parent"} and canvas.get("class") == "CanvasPanel"
                 and canvas.get("parent", "") == "" and name(canvas.get("id"))
                 and set(child) <= {"id", "class", "name", "parent", "text", "position", "auto_size", "size"}
                 and child.get("class") == "TextBlock" and child.get("parent") == canvas["id"]
                 and name(child.get("id")) and child["id"].casefold() != canvas["id"].casefold(),
                 "Expected one named CanvasPanel with a direct TextBlock child")
        root, label = canvas.get("name", canvas["id"]), child.get("name", child["id"])
        text, auto_size = child.get("text"), child.get("auto_size")
        position = _widget_pair(child.get("position"))
        size = _widget_pair(child["size"]) if "size" in child else None
    _require(name(root) and name(label) and root.casefold() != label.casefold()
             and isinstance(text, str) and text and "\0" not in text and type(auto_size) is bool,
             "Expected distinct widget names, literal text and a boolean auto_size")
    return _package(path), {"root": root, "label": label, "text": text,
                            "position": position, "auto_size": auto_size, "size": size}


def _check_widget(package, request, facts):
    path = object_path(package)
    generated = path + "_C"
    tree = path + ":WidgetTree"
    root, label = tree + "." + request["root"], tree + "." + request["label"]
    _require(facts["object_path"] == path and facts["saved_package"] == package
             and facts["class_path"] == facts["registry_class"] == "/Script/UMGEditor.WidgetBlueprint"
             and facts["up_to_date"] is True and facts["generated_class"] == generated
             and facts["generated_type"] == "/Script/UMG.WidgetBlueprintGeneratedClass"
             and facts["saved_generated_class"] == f"/Script/UMG.WidgetBlueprintGeneratedClass'{generated}'",
             "Stale or different saved Widget Blueprint")
    _require(facts["tree"] == tree and facts["tree_class"] == "/Script/UMG.WidgetTree"
             and facts["root"] == root and facts["root_class"] == "/Script/UMG.CanvasPanel"
             and facts["tree_reference"] in (f"/Script/UMG.WidgetTree'{tree}'", f"WidgetTree'{tree}'")
             and facts["root_reference"] in (f"/Script/UMG.CanvasPanel'{root}'", f"CanvasPanel'{root}'")
             and facts["named_slots"] == "()", "Unresolved WidgetTree or different design root")
    _require(facts["children"] == [label] and facts["parent"] == root
             and facts["label_class"] == "/Script/UMG.TextBlock" and facts["text"] == request["text"]
             and facts["slot_class"] == "/Script/UMG.CanvasPanelSlot"
             and re.fullmatch(re.escape(root) + r"\.CanvasPanelSlot(?:_\d+)?", facts["slot"])
             and facts["auto_size"] is request["auto_size"], "Different canvas child, text or slot")
    for field in ("position", "size"):
        actual = facts[field]
        _require(isinstance(actual, list) and len(actual) == 2
                 and all(type(v) is float and math.isfinite(v) for v in actual)
                 and (request[field] is None or actual == request[field]), f"Different canvas {field}")


def _widget_references(unreal, owner, path, expected):
    """Read non-editor-visible UPROPERTY references on a previously verified native owner."""
    _require(_path(owner) == path, "Widget property owner changed before inspection")
    raw = unreal.AIStudioBridgeLibrary.inspect_reflected_asset(path, list(expected))
    data = json.loads(raw)
    _require(isinstance(data, dict) and data.get("ok") is True and data.get("status") == "inspected"
             and data.get("capability") == "inspect_reflected_asset" and data.get("asset_path") == path == _path(owner)
             and data.get("asset_class") == _path(owner.get_class()) and data.get("asset_name") == str(owner.get_name()),
             "Widget property owner differs")
    rows = data.get("properties")
    _require(isinstance(rows, list) and len(rows) == len(expected)
             and all(isinstance(r, dict) and isinstance(r.get("value"), str) for r in rows)
             and [r.get("name") for r in rows] == list(expected)
             and all(isinstance(r.get("type"), str) and re.fullmatch(expected[r["name"]], r["type"]) for r in rows),
             "Incomplete or ambiguous widget property data")
    return {r["name"]: r["value"] for r in rows}


def _widget_canvas(unreal, package, request):
    """Read the owned design-time widget hierarchy and its canvas slot."""
    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    _require(callable(getattr(bridge, "inspect_reflected_asset", None)), "Widget reflection bridge unavailable")
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    path = object_path(package)
    current = unreal.BlueprintStatus.BS_UP_TO_DATE

    def snapshot():
        _require(registry.is_loading_assets() is False, "Widget registry scan incomplete")
        live = registry.get_asset_by_object_path(path, False)
        disk = registry.get_asset_by_object_path(path, True)
        for data in (live, disk):
            _require(data and data.is_valid() is True and data.is_redirector() is False
                     and str(data.package_name) == package and str(data.asset_name) == path.rsplit(".", 1)[1],
                     "Missing or redirected Widget Blueprint")
            cls = data.asset_class_path
            registry_class = str(cls.package_name) + "." + str(cls.asset_name)
            _require(registry_class == "/Script/UMGEditor.WidgetBlueprint", "Different Widget Blueprint class")
        asset = _asset(unreal, package, unreal.WidgetBlueprint, saved=True)
        _require(_path(asset.get_class()) == registry_class and live.get_asset() == disk.get_asset() == asset,
                 "Registry and loaded Widget Blueprint differ")
        generated = asset.generated_class()
        _require(generated and generated.get_outermost() == asset.get_outermost(), "Foreign generated class")

        def owned(owner, name, cls, separator="."):
            obj = unreal.find_object(owner, name)
            _require(obj and obj.get_outer() == owner and obj.get_outermost() == asset.get_outermost()
                     and _path(obj) == _path(owner) + separator + name and _path(obj.get_class()) == cls,
                     "Missing or foreign widget template")
            return obj

        # StaticLoadObject in the reflection bridge must never receive an
        # arbitrary object path taken from an exported property.
        tree = owned(asset, "WidgetTree", "/Script/UMG.WidgetTree", ":")
        root = owned(tree, request["root"], "/Script/UMG.CanvasPanel")
        label = owned(tree, request["label"], "/Script/UMG.TextBlock")
        blueprint_refs = _widget_references(unreal, asset, path, {
            "WidgetTree": r"(?:class )?UWidgetTree\*|TObjectPtr<UWidgetTree>",
        })
        refs = _widget_references(unreal, tree, path + ":WidgetTree", {
            "RootWidget": r"(?:class )?UWidget\*|TObjectPtr<UWidget>",
            # The bridge calls GetCPPType without the optional ExtendedTypeText.
            "NamedSlotBindings": r"TMap(?:<FName,\s*(?:UWidget\*|TObjectPtr<UWidget>)\s*>)?",
        })
        children = root.get_all_children()
        count = root.get_children_count()
        _require(root.get_parent() is None and type(count) is int and count == 1
                 and isinstance(children, (list, tuple, getattr(unreal, "Array", list)))
                 and list(children) == [label] and root.get_child_at(0) == label and label.get_parent() == root,
                 "Missing, detached or extra canvas child")
        slot = unreal.WidgetLayoutLibrary.slot_as_canvas_slot(label)
        _require(slot and slot.get_outer() == root and slot.get_outermost() == asset.get_outermost(),
                 "Foreign canvas slot")
        position, size, auto_size = slot.get_position(), slot.get_size(), slot.get_auto_size()
        text = label.get_text()
        _require(isinstance(text, unreal.Text), "Missing literal widget text")
        facts = {"object_path": _path(asset), "class_path": _path(asset.get_class()), "registry_class": registry_class,
                 "generated_class": _path(generated), "generated_type": _path(generated.get_class()),
                 "saved_generated_class": disk.get_tag_value("GeneratedClass"),
                 "tree": _path(tree), "tree_class": _path(tree.get_class()), "tree_reference": blueprint_refs["WidgetTree"],
                 "root": _path(root), "root_class": _path(root.get_class()), "root_reference": refs["RootWidget"],
                 "named_slots": refs["NamedSlotBindings"], "children": [_path(item) for item in children],
                 "parent": _path(label.get_parent()), "label_class": _path(label.get_class()), "text": str(text),
                 "slot": _path(slot), "slot_class": _path(slot.get_class()), "auto_size": auto_size,
                 "position": [position.x, position.y], "size": [size.x, size.y]}
        status = asset.get_editor_property("status")
        _require(type(status) is type(current) and status == current and asset.generated_class() == generated
                 and registry.is_loading_assets() is False, "Stale Widget Blueprint")
        facts.update(up_to_date=status == current, saved_package=_saved(unreal, asset))
        _check_widget(package, request, facts)
        return (asset, generated, tree, root, label, slot), facts

    objects, facts = snapshot()
    _require(snapshot() == (objects, facts), "Widget design changed during inspection")
    return facts


def _debug_request(params):
    """Only explicit, saved Blueprint compiles have a persistent batch postcondition."""
    paths = params["target"]
    _require(params["subject"] is True and params["require_saved"] is True
             and params["field"] == "/Game/"
             and all(params.get(key) is None for key in ("detail", "extra", "slot", "options")),
             "Expected the default directory, compile_blueprints=true and save=true")
    _require(isinstance(paths, list) and paths and all(
        isinstance(path, str) and re.fullmatch(r"/Game/(?:[A-Za-z_]\w*/)*([A-Za-z_]\w*)\.\1", path)
        and object_path(_package(path)) == path for path in paths)
        and len({path.casefold() for path in paths}) == len(paths),
        "Supply distinct, exact Blueprint object paths instead of a directory scan")
    return list(paths)


def _debug_game_packages(dependencies):
    _require(isinstance(dependencies, list) and all(
        isinstance(name, str) and re.fullmatch(r"/[\w-]+(?:/[\w-]+)+", name) for name in dependencies)
        and len({name.casefold() for name in dependencies}) == len(dependencies),
        "Incomplete or ambiguous Blueprint dependencies")
    return [name for name in dependencies if name.casefold().startswith("/game/")]


def _check_debug_blueprints(paths, facts):
    rows = facts["blueprints"]
    _require(isinstance(rows, list) and [row["object_path"] for row in rows] == paths,
             "Different or incomplete Blueprint batch")
    for path, row in zip(paths, rows):
        generated = path + "_C"
        _require(row["saved_package"] == _package(path)
                 and row["class_path"] == row["registry_class"] == "/Script/Engine.Blueprint"
                 and row["up_to_date"] is True and row["generated_class"] == generated
                 and row["generated_type"] == "/Script/Engine.BlueprintGeneratedClass"
                 and row["saved_generated_class"] == f"/Script/Engine.BlueprintGeneratedClass'{generated}'",
                 "Different saved Blueprint or generated class")
        packages = _debug_game_packages(row["dependencies"])
        resolved = row["resolved"]
        _require(isinstance(resolved, list) and [item["path"] for item in resolved] ==
                 [object_path(package) for package in packages] and all(
                     isinstance(item["class"], str) and re.fullmatch(r"/Script/\w+\.\w+", item["class"])
                     and item["class"] != "/Script/CoreUObject.ObjectRedirector" for item in resolved),
                 "Unresolved or changed game dependencies")


def _debug_blueprints(unreal, paths):
    """Measure saved class tags and disk dependencies separately from transient editor status."""
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    current = unreal.BlueprintStatus.BS_UP_TO_DATE

    def lookup(path, disk):
        data = registry.get_asset_by_object_path(path, disk)
        _require(data and data.is_valid() is True and data.is_redirector() is False
                 and str(data.package_name) == _package(path) and str(data.asset_name) == path.rsplit(".", 1)[1],
                 f"Missing or redirected registry entry {path}")
        cls = data.asset_class_path
        return data, str(cls.package_name) + "." + str(cls.asset_name)

    def resolve(package):
        path = object_path(package)
        _require(unreal.EditorAssetLibrary.does_asset_exist(package) is True, f"Missing dependency {package}")
        _, live_class = lookup(path, False)
        saved, saved_class = lookup(path, True)
        _require(live_class == saved_class, f"Dependency class changed at {package}")
        return {"path": str(saved.package_name) + "." + str(saved.asset_name), "class": saved_class}

    def snapshot():
        _require(registry.is_loading_assets() is False, "Asset registry is still indexing")
        objects, rows = [], []
        for path in paths:
            asset = _asset(unreal, path, unreal.Blueprint, saved=True)
            live, live_class = lookup(path, False)
            disk, disk_class = lookup(path, True)
            _require(live_class == disk_class and live.get_asset() == asset, "Registry and loaded Blueprint differ")
            generated = asset.generated_class()
            _require(generated and generated.get_outermost() == asset.get_outermost(), "Foreign generated class")
            package = str(disk.package_name)
            deps = registry.get_dependencies(package, unreal.AssetRegistryDependencyOptions())
            _require(isinstance(deps, (list, tuple, getattr(unreal, "Array", list))),
                     f"Dependency data unavailable for {package}")
            dependencies = sorted(str(dep) for dep in deps)
            resolved = [resolve(name) for name in _debug_game_packages(dependencies)]
            status = asset.get_editor_property("status")
            _require(type(status) is type(current) and status == current, "Blueprint needs a clean compile")
            objects.append((asset, generated))
            rows.append({"object_path": _path(asset), "saved_package": _saved(unreal, asset),
                         "class_path": _path(asset.get_class()), "registry_class": disk_class,
                         "generated_class": _path(generated), "generated_type": _path(generated.get_class()),
                         "saved_generated_class": disk.get_tag_value("GeneratedClass"), "up_to_date": status == current,
                         "dependencies": dependencies, "resolved": resolved})
        _require(registry.is_loading_assets() is False, "Registry scan restarted during inspection")
        facts = {"blueprints": rows}
        _check_debug_blueprints(paths, facts)
        return objects, facts

    objects, facts = snapshot()
    _require(snapshot() == (objects, facts), "Blueprint batch changed during inspection")
    # Loading a later Blueprint can invalidate or reinstance a class already
    # read in this pass. Recheck the retained objects after the final load.
    for path, (asset, generated) in zip(paths, objects):
        data, cls = lookup(path, False)
        status = asset.get_editor_property("status")
        _require(data.get_asset() == asset and cls == "/Script/Engine.Blueprint"
                 and type(status) is type(current) and status == current
                 and asset.generated_class() == generated and _path(generated) == path + "_C"
                 and _saved(unreal, asset) == _package(path), "Blueprint changed after batch load")
    _require(registry.is_loading_assets() is False, "Registry scan restarted during inspection")
    return facts


def _replication_request(params):
    path, members = params["target"], params["subject"]
    _require(isinstance(path, str) and path == path.strip() and params["require_saved"] is True,
             "Expected a saved Blueprint at an exact path")
    # The bridge also enables replication on the Actor class default when
    # there are no variables. Notify callbacks and RPC flags require other getters.
    _require(params["field"] == [] and params["detail"] == [] and params["extra"] is True
             and params.get("slot") is None and params.get("options") is None,
             "RepNotify, RPCs and custom reliability require separate inspection")
    _require(isinstance(members, list) and all(isinstance(name, str) and re.fullmatch(r"[A-Za-z_]\w*", name)
             and name.casefold() != "none" for name in members)
             and len({name.casefold() for name in members}) == len(members),
             "Use distinct, exact Blueprint member names")
    return _package(path), members


def _replication_members(requested, local, available):
    _require(isinstance(local, list) and isinstance(available, list)
             and all(isinstance(name, str) and name.strip() for name in local + available)
             and set(local) <= set(available), "Incomplete Blueprint member inventory")
    selected = []
    for name in requested:
        matches = [m for m in local if m.casefold() == name.casefold()]
        # The inherited inventory qualifies names with their declaring class path.
        aliases = [m for m in available if re.split(r"[.:]", m)[-1].casefold() == name.casefold()]
        _require(matches == [name] and aliases == matches,
                 "Expected one locally declared replication member with the exact name")
        selected.extend(matches)
    return selected


def _check_replication(package, members, facts):
    path = object_path(package)
    generated = path + "_C"
    default = package + ".Default__" + generated.rsplit(".", 1)[1]
    _require(facts["object_path"] == path and facts["saved_package"] == package
             and facts["class_path"] == "/Script/Engine.Blueprint"
             and facts["generated_class"] == facts["default_class"] == generated
             and facts["generated_type"] == "/Script/Engine.BlueprintGeneratedClass"
             and facts["default_object"] == default and facts["is_actor"] is True and facts["compiled"] is True,
             "Expected the current generated Actor class and its default object")
    _require(facts["actor_replicates"] is True, "Actor replication is disabled")
    selected = _replication_members(members, facts["declared"], facts["available"])
    variables = facts["variables"]
    _require(isinstance(variables, list) and [row["name"] for row in variables] == selected,
             "Unexpected replication members")
    for row in variables:
        _require(row["mode"] == "REPLICATED" and isinstance(row["pin_type"], str)
                 and re.search(r'\bPinCategory="[^"]+"', row["pin_type"]),
                 "Missing member type or different replication mode")


def _blueprint_replication(unreal, package, members):
    editor = unreal.BlueprintEditorLibrary

    def mode_name(value):
        for label in ("NONE", "REPLICATED", "REP_NOTIFY"):
            native = getattr(unreal.BlueprintVariableReplication, label)
            if type(value) is type(native) and value == native:
                return label
        raise ValueError("Unknown Blueprint replication mode")

    def inventory(asset, inherited):
        names = editor.list_member_variable_names(asset, inherited)
        _require(isinstance(names, (list, tuple, getattr(unreal, "Array", list))), "Missing Blueprint inventory")
        return list(names)

    def snapshot():
        asset = _asset(unreal, package, unreal.Blueprint, saved=True)
        status = asset.get_editor_property("status")
        current = unreal.BlueprintStatus.BS_UP_TO_DATE
        _require(type(status) is type(current) and status == current, "Blueprint needs a clean compile")
        generated = asset.generated_class()
        _require(generated and generated.get_outermost() == asset.get_outermost()
                 and _path(generated) == _path(asset) + "_C", "Foreign generated Blueprint class")
        actor = unreal.get_default_object(generated)
        _require(isinstance(actor, unreal.Actor) and actor.get_class() == generated
                 and actor.get_outermost() == asset.get_outermost(), "Wrong Blueprint Actor default")
        declared, available = inventory(asset, False), inventory(asset, True)
        variables = []
        for name in _replication_members(members, declared, available):
            pin = editor.get_member_variable_type(asset, name)
            _require(pin is not None, "Missing Blueprint member type")
            mode = editor.get_blueprint_variable_replication(asset, name)
            variables.append({"name": name, "pin_type": pin.export_text(), "mode": mode_name(mode)})
        facts = {"object_path": _path(asset), "class_path": _path(asset.get_class()),
                 "generated_class": _path(generated), "generated_type": _path(generated.get_class()),
                 "default_object": _path(actor), "default_class": _path(actor.get_class()),
                 "compiled": status == current, "is_actor": isinstance(actor, unreal.Actor),
                 "actor_replicates": actor.get_editor_property("replicates"),
                 "declared": declared, "available": available, "variables": variables,
                 "saved_package": _saved(unreal, asset)}
        _check_replication(package, members, facts)
        return (asset, generated, actor), facts

    identities, facts = snapshot()
    _require(snapshot() == (identities, facts), "Blueprint replication changed during inspection")
    return facts


def _blueprint(unreal, asset, kind, subject, field, detail, extra, slot, options):
    from unreal_tools import blueprint as bp

    _require(isinstance(asset, unreal.Blueprint), "Expected a Blueprint")
    status, current = bp._compile_state(asset)
    _require(current and asset.generated_class(), f"Blueprint class is unavailable or stale ({status})")
    generated = _path(asset.generated_class())
    _require(generated == _path(asset) + "_C", "Generated class belongs to a different Blueprint")
    facts = {"compile_status": status, "generated_class": generated}
    if kind == "compile":
        return facts
    if kind == "function":
        return {**facts, **_function_parameters(unreal, asset, subject, field, detail)}
    if kind == "events":
        return {**facts, **_events(unreal, asset, subject)}
    if kind == "graph":
        return {**facts, **_graph_effect(unreal, asset, subject, field)}
    if kind == "ability":
        parent = unreal.BlueprintEditorLibrary.get_blueprint_parent_class(asset)
        _require(parent == unreal.GameplayAbility.static_class(), "Not a GameplayAbility subclass")
        return {**facts, "parent": _path(parent)}
    if kind == "subclass":
        _require(not detail, "Unspecified template parameters cannot be verified")
        parent = unreal.BlueprintEditorLibrary.get_blueprint_parent_class(asset)
        if subject == "animation_child":
            parent_bp = _asset(unreal, field, unreal.AnimBlueprint)
            _require(isinstance(asset, unreal.AnimBlueprint) and asset.get_editor_property("target_skeleton")
                     == parent_bp.get_editor_property("target_skeleton"), "Animation child skeleton mismatch")
            expected = parent_bp.generated_class()
        elif field:
            _require(field.startswith(("/Game/", "/Script/")), "Expected a reflected class path")
            expected = unreal.load_class(None, field)
        else:
            requested_class = subject.casefold()
            if "actor" in requested_class:
                expected = unreal.Actor.static_class()
            elif any(name in requested_class for name in ("character", "locomotion", "climbing")):
                expected = unreal.Character.static_class()
            else:
                raise ValueError("Unknown template parent class")
        _require(parent and expected and parent == expected, "Unexpected Blueprint parent class")
        facts["parent"] = _path(parent)
    elif kind == "component":
        if extra:
            item, parent = bp._component_attachment(unreal, asset, subject, extra)
            _require(item and parent, "The component or its attachment parent is missing")
            facts["parent"] = parent["object_path"]
        else:
            rows = bp._blueprint_component_rows(unreal, asset, strict=True)
            item = _single((r for r in rows if r["variable_name"] == subject), "component")
        expected = bp._unreal_class_path(bp._resolve_component_class(unreal, field))
        _require(item["class_path"] == expected, "Component type mismatch")
        component = item["component"]
        facts.update(component=item["object_path"], component_class=item["class_path"])
        if detail:
            reference = _asset(unreal, detail)
            for name in ("static_mesh", "skeletal_mesh", "sprite", "material"):
                try:
                    value = component.get_editor_property(name)
                except (AttributeError, RuntimeError, TypeError):
                    continue
                if value == reference:
                    facts["reference"] = _path(value)
                    break
            _require("reference" in facts, "Component does not reference the reviewed asset")
        if slot or options:
            _require(not (slot and options and slot != options), "Conflicting attachment sockets")
            for name in ("attach_socket_name", "socket_name"):
                try:
                    value = str(component.get_editor_property(name))
                except (AttributeError, RuntimeError, TypeError):
                    continue
                if value == (slot or options):
                    facts["socket"] = value
                    break
            _require("socket" in facts, "Incorrect component socket")
    elif kind == "pins":
        editor = bp._graph_editor(unreal, asset, subject)
        source = bp._pin_by_name(unreal, bp._node_by_name(editor, field), detail)
        destination = bp._pin_by_name(unreal, bp._node_by_name(editor, extra), slot)
        connections = unreal.BlueprintGraphPinLibrary.list_connected_pins(source)
        _require(destination in connections, "The exact Blueprint pins are disconnected")
        facts["connection_count"] = len(connections)
    else:
        raise ValueError("Unknown Blueprint inspection")
    return facts


def _input(unreal, asset, kind, subject, field):
    from tech_connector.bridges.unreal import unreal_enhanced_input as input_api

    if kind == "action":
        _require(isinstance(asset, unreal.InputAction), "Expected an InputAction")
        axis = asset.get_editor_property("value_type")
        _require(axis == input_api._value_type(unreal, subject), "Input action type mismatch")
        facts = {"value_type": str(axis)}
        if field:
            facts["description"] = str(asset.get_editor_property("action_description"))
            _require(facts["description"] == field, "Incorrect action description")
        return facts
    _require(isinstance(asset, unreal.InputMappingContext), "Expected an InputMappingContext")
    rows = input_api._mapping_rows(asset)
    if kind == "mapping_context":
        return {"class": _path(asset.get_class()), "mapping_count": len(rows)}
    action = _asset(unreal, subject, unreal.InputAction)
    # Reading key_name avoids constructing or setting an Unreal Key.
    keys = [str(row.get_editor_property("key").get_editor_property("key_name")) for row in rows
            if row.get_editor_property("action") == action]
    _require(keys.count(field) == 1, "Expected exactly one action/key pair")
    return {"action": _path(action), "keys": keys}


def _grid(unreal, graph):
    from unreal_tools.pcg import inspect_graph

    nodes = graph.get_editor_property("nodes")
    _require(len(nodes) == 2, "Unexpected nodes in a grid-transform graph")
    grid = _single((n for n in nodes if isinstance(n.get_settings(), unreal.PCGCreatePointsGridSettings)), "grid")
    transform = _single((n for n in nodes if isinstance(n.get_settings(), unreal.PCGTransformPointsSettings)),
                        "point transform")
    edges = json.loads(inspect_graph(_reference(graph)))["edges"]
    actual = {(e["from_node"], e["from_pin"], e["to_node"], e["to_pin"]) for e in edges}
    _require(len(edges) == 2 and actual == {
        (grid.get_name(), "Out", transform.get_name(), "In"),
        (transform.get_name(), "Out", graph.get_output_node().get_name(), "Out"),
    }, "Unexpected PCG graph connections")
    return {"edges": edges,
            "extents": _vector(grid.get_settings().get_editor_property("grid_extents")),
            "cell": _vector(grid.get_settings().get_editor_property("cell_size")),
            "offset_min": _vector(transform.get_settings().get_editor_property("offset_min")),
            "offset_max": _vector(transform.get_settings().get_editor_property("offset_max"))}


def _tree_request(params):
    """Canonicalize only the supported saved selector/sequence shapes from the reviewed call."""
    import struct

    def scalar(value):
        _require(type(value) in (int, float) and math.isfinite(value) and value >= 0,
                 "Expected a finite nonnegative task value")
        rounded = struct.unpack("f", struct.pack("f", float(value)))[0]
        _require(math.isfinite(rounded) and (rounded or not value), "Task value is outside float32 range")
        return rounded

    target, board = params["target"], params["subject"]
    _require(params["require_saved"] is True and all(isinstance(p, str) and p == p.strip() for p in (target, board)),
             "Expected exact saved Behavior Tree and Blackboard paths")
    package, board = _package(target), _package(board) if board else ""
    _require(package.casefold() != board.casefold(), "Tree and Blackboard must be distinct")
    kind, rows = params["kind"], params["field"]
    if kind == "tree_baseline":
        _require(params.get("detail") is None, "Unexpected baseline composite")
        composite, rows = "selector", [rows]
    else:
        composite = params["detail"].casefold()
    _require(composite in ("selector", "sequence") and isinstance(rows, list) and rows, "Invalid task list or composite")
    expected = []
    if kind == "tree_tasks":
        _require(board, "Task graphs require a Blackboard")
        for spec in rows:
            _require(isinstance(spec, dict), "Expected a task object")
            name = spec["type"].casefold()
            if name == "wait":
                _require(set(spec) in ({"type", "seconds"}, {"type", "wait_seconds"}), "Ambiguous Wait task")
                expected.append(("BTTask_Wait", scalar(spec.get("seconds", spec.get("wait_seconds"))), ""))
            else:
                _require(name in ("move_to", "moveto") and set(spec) <= {"type", "blackboard_key", "acceptable_radius"},
                         "Unsupported task specification")
                key = spec["blackboard_key"]
                _require(isinstance(key, str) and key.strip() and key == key.strip(), "Expected an exact Blackboard key")
                expected.append(("BTTask_MoveTo", scalar(spec.get("acceptable_radius", 50.0)), key))
    else:
        expected = [("BTTask_Wait", scalar(value), "") for value in rows]
    return package, board, "/Script/AIModule.BTComposite_" + composite.title(), expected


def _check_tree(package, board, composite, expected, facts):
    path = object_path(package)
    _require(facts["object_path"] == path and facts["saved_package"] == package
             and facts["class_path"] == "/Script/AIModule.BehaviorTree" and facts["composite"] == composite,
             "Incorrect saved Behavior Tree or composite")
    _require(facts["blackboard"] == (object_path(board) if board else "") and facts["saved_blackboard"] == board,
             "Incorrect Blackboard binding")
    tasks = facts["tasks"]
    _require(isinstance(tasks, list) and len(tasks) == len(expected), "Incorrect number of Behavior Tree tasks")
    paths = [facts["root"]]
    for task, (kind, value, key) in zip(tasks, expected):
        _require(task["class_path"] == "/Script/AIModule." + kind, "Different Behavior Tree task order or class")
        paths.append(task["path"])
        if kind == "BTTask_Wait":
            _require(set(task) == {"path", "class_path", "seconds", "deviation"}, "Unexpected Wait task fields")
            actual = task["seconds"]
            _require(type(task["deviation"]) is float and task["deviation"] == 0.0, "Wait has random deviation")
        else:
            actual = task["radius"]
            _require(set(task) == {"path", "class_path", "radius", "key", "index", "key_class", "base_class"},
                     "Unexpected Move To task fields")
            _require(task["key"] == key and type(task["index"]) is int and 0 <= task["index"] < 65535,
                     "Incorrect Move To key")
            if task["key_class"] == "/Script/AIModule.BlackboardKeyType_Object":
                _require(isinstance(task["base_class"], str) and task["base_class"].startswith("/"),
                         "Missing Move To Actor base class")
            else:
                _require(task["key_class"] == "/Script/AIModule.BlackboardKeyType_Vector" and task["base_class"] == "",
                         "Incorrect Move To key class")
        _require(type(actual) is float and actual == value, "Different task duration or radius")
    _require(all(re.fullmatch(re.escape(path) + r":[\w-]+", p) for p in paths)
             and len({p.casefold() for p in paths}) == len(paths), "Aliased or foreign Behavior Tree nodes")


def _tree_float(task, name):
    # UE 5.8 stores a default plus an optional Blackboard override. Reading
    # the default alone would silently accept a different runtime value.
    field = task.get_editor_property(name)
    key = field.get_editor_property("key")
    _require(key is not None and str(key) == "None", "Task value is bound to a Blackboard key")
    value = field.get_editor_property("default_value")
    _require(type(value) is float and math.isfinite(value) and value >= 0, "Invalid task float")
    return value


def _tree_move_key(unreal, task, board):
    selector = task.get_editor_property("blackboard_key")
    name = str(selector.get_editor_property("selected_key_name"))
    index = selector.get_editor_property("selected_key_id")
    _require(board and board.get_editor_property("parent") is None, "Expected a local Blackboard key")
    entries = list(board.get_editor_property("keys"))
    ordinal, entry = _single(((i, row) for i, row in enumerate(entries)
                              if str(row.get_editor_property("entry_name")).casefold() == name.casefold()),
                             "Move To Blackboard key")
    key_type = entry.get_editor_property("key_type")
    _require(type(index) is int and index == ordinal and str(entry.get_editor_property("entry_name")) == name
             and key_type and key_type.get_class() == selector.get_editor_property("selected_key_type"),
             "Move To selector does not resolve to the bound Blackboard key")
    cls = _path(key_type.get_class())
    base = None
    if cls == "/Script/AIModule.BlackboardKeyType_Object":
        base = key_type.get_editor_property("base_class")
        _require(base and unreal.MathLibrary.class_is_child_of(base, unreal.Actor.static_class()) is True,
                 "Move To requires an Actor object key")
    return (key_type, base), {"key": name, "index": index, "key_class": cls,
                              "base_class": _path(base) if base else ""}


def _behavior_tree(unreal, package, board_path):
    """Observe the saved runtime tree. Never rebuild the graph or execute tasks."""
    def array(obj, name):
        value = obj.get_editor_property(name)
        _require(isinstance(value, (list, tuple, getattr(unreal, "Array", list))), "Missing Behavior Tree inventory")
        return list(value)

    def snapshot():
        tree = _asset(unreal, package, unreal.BehaviorTree, saved=True)
        board = _asset(unreal, board_path, unreal.BlackboardData, saved=True) if board_path else None
        bound = tree.get_editor_property("blackboard_asset")
        _require(bound == board and tree.get_blackboard_asset() == board, "Behavior Tree Blackboard mismatch")
        root = tree.get_editor_property("root_node")
        _require(root and root.get_outermost() == tree.get_outermost() and not array(tree, "root_decorators")
                 and not array(root, "services"), "Wrong Behavior Tree root or additional behavior")
        nodes, tasks = [], []
        for child in array(root, "children"):
            task = child.get_editor_property("child_task")
            _require(task and task.get_outermost() == tree.get_outermost()
                     and child.get_editor_property("child_composite") is None
                     and not array(child, "decorators") and not array(child, "decorator_ops"),
                     "Expected a direct undecorated Behavior Tree task")
            nodes.append(task)
            row = {"path": _path(task), "class_path": _path(task.get_class())}
            if row["class_path"] == "/Script/AIModule.BTTask_Wait":
                row.update(seconds=_tree_float(task, "wait_time"), deviation=_tree_float(task, "random_deviation"))
            elif row["class_path"] == "/Script/AIModule.BTTask_MoveTo":
                key_objects, key = _tree_move_key(unreal, task, board)
                nodes.extend(key_objects)
                row.update(radius=_tree_float(task, "acceptable_radius"), **key)
            else:
                raise ValueError("Unsupported Behavior Tree task")
            tasks.append(row)
        facts = {"object_path": _path(tree), "class_path": _path(tree.get_class()),
                 "root": _path(root), "composite": _path(root.get_class()), "tasks": tasks,
                 "blackboard": _path(bound) if bound else "", "saved_blackboard": _saved(unreal, board) if board else "",
                 "saved_package": _saved(unreal, tree)}
        return (tree, board, root, *nodes), facts

    identities, facts = snapshot()
    _require(snapshot() == (identities, facts), "Behavior Tree changed during inspection")
    return facts


def _blackboard(asset, keys, replace):
    from unreal_tools.blackboard import SUPPORTED_KEY_TYPES, inspect_schema

    rows = json.loads(inspect_schema(_reference(asset)))["keys"]
    names = [key["name"] for key in keys]
    _require(names and len(set(names)) == len(names), "Missing or repeated keys")
    expected = []
    for key in keys:
        suffix = SUPPORTED_KEY_TYPES[key["type"].strip().lower()]
        row = {"name": key["name"].strip(), "description": str(key.get("description") or ""),
               "category": str(key.get("category") or "Tech Connector"),
               "instance_synced": bool(key.get("instance_synced", False)),
               "type_class": "/Script/AIModule.BlackboardKeyType_" + suffix}
        if suffix in ("Object", "Class"):
            row["base_class"] = key.get("base_class") or "/Script/CoreUObject.Object"
        expected.append(row)
    actual = rows if replace else [r for r in rows if r["name"] in names]
    _require(expected == actual, "The Blackboard key order, types or settings differ")
    return {"keys": actual}


def _sound(unreal, asset):
    _require(isinstance(asset, unreal.SoundCue), "Expected a Sound Cue")
    player = asset.get_editor_property("first_node")
    _require(isinstance(player, unreal.SoundNodeWavePlayer), "The root is not a wave player")
    wave = player.get_editor_property("sound_wave_asset_ptr")
    return {"wave": _package(_path(wave) if hasattr(wave, "get_path_name") else str(wave)),
            "looping": player.get_editor_property("looping"),
            "volume": float(asset.get_editor_property("volume_multiplier")),
            "pitch": float(asset.get_editor_property("pitch_multiplier"))}


def _typed_properties(asset, properties):
    _require(isinstance(properties, dict), "Expected a property map")
    values = {}
    for name in properties:
        _require(isinstance(name, str) and name.isidentifier(), "Invalid reflected field")
        values[name] = _read_value(asset.get_editor_property(name))
    return values


def _material_values(unreal, obj, expected):
    observed = {}
    for key, wanted in expected.items():
        value = obj.get_editor_property(key)
        if isinstance(value, unreal.LinearColor):
            actual = [value.r, value.g, value.b, value.a]
            if isinstance(wanted, list) and len(wanted) == 3:
                wanted = wanted + [1.0]
        elif isinstance(value, unreal.Name):
            actual = str(value)
        elif isinstance(wanted, str) and wanted.startswith("/Game/"):
            actual, wanted = _reference(value), _package(wanted)
        elif isinstance(wanted, str) and hasattr(value, "name"):
            actual = str(value.name)
        else:
            actual = _read_value(value)
        _require(_same_value(actual, wanted), f"Material property {key} differs")
        observed[key] = actual
    return observed


def _material_graph(unreal, asset, nodes, outputs, connections, domain, properties):
    from unreal_tools.materials import _resolve_expression_class

    _require(isinstance(asset, unreal.Material), "Expected a Material")
    library = unreal.MaterialEditingLibrary
    actual_domain = asset.get_editor_property("material_domain")
    _require(actual_domain == getattr(unreal.MaterialDomain, domain.strip().upper()), "Material domain differs")
    expressions = list(library.get_material_expressions(asset))
    _require(nodes and len(nodes) == len(expressions), "Unexpected expression count")
    by_id, observed = {}, {}
    for index, row in enumerate(nodes):
        label = row.get("id") or f"node_{index + 1}"
        cls = _resolve_expression_class(unreal, row.get("expression_class") or row.get("class"))
        candidates = []
        for node in expressions:
            if node.get_class() != cls.static_class():
                continue
            try:
                values = _material_values(unreal, node, row.get("properties") or {})
            except ValueError:
                continue
            candidates.append((node, values))
        node, observed_fields = _single(candidates, "material expression with matching properties")
        _require(label not in by_id and node not in by_id.values(), "Ambiguous material expression")
        by_id[label] = node
        observed[label] = {"node": _path(node), "properties": observed_fields}
        if "position" in row:
            position = [node.get_editor_property("material_expression_editor_" + axis) for axis in ("x", "y")]
            _require(position == row["position"], "Material layout changed")
            observed[label]["position"] = position
    edges = []
    for link in connections:
        source, target = by_id[link["source"]], by_id[link["target"]]
        field = str(link.get("target_input") or "").strip()
        _require(field.isidentifier(), "A named material input is required for exact readback")
        input_pin = target.get_editor_property(field)
        _require(input_pin.get_editor_property("expression") == source, "Material input source differs")
        output = input_pin.get_editor_property("output_index")
        if link.get("source_output"):
            name = source.get_editor_property("outputs")[output].get_editor_property("output_name")
            _require(str(name) == link["source_output"], "Unexpected expression output")
        else:
            _require(output == 0, "The default output is not connected")
        edges.append([_path(source), output, _path(target), field])
    observed_outputs = {}
    for request in outputs:
        channel = str(request.get("material_property") or request.get("property")).strip().upper()
        channel = channel if channel.startswith("MP_") else "MP_" + channel
        pin = getattr(unreal.MaterialProperty, channel)
        expression = library.get_material_property_input_node(asset, pin)
        name = str(library.get_material_property_input_node_output_name(asset, pin) or "")
        _require(channel not in observed_outputs and expression == by_id[request["source"]]
                 and name == (request.get("source_output") or ""), "Material output connection differs")
        observed_outputs[channel] = [_path(expression), name]
    _require(observed_outputs, "Missing material outputs")
    return {"expressions": observed, "edges": edges, "outputs": observed_outputs,
            "properties": _material_values(unreal, asset, properties), "domain": str(actual_domain)}


def _rig_link(unreal, asset, source_node, source_pin, target_node, target_pin):
    _require(isinstance(asset, unreal.ControlRigBlueprint), "Expected a Control Rig Blueprint")
    graph = asset.get_controller().get_graph()
    _require(graph and graph.get_outermost() == asset.get_outermost(), "Incorrect Control Rig graph")
    source, target = f"{source_node}.{source_pin}", f"{target_node}.{target_pin}"
    left, right = graph.find_pin(source), graph.find_pin(target)
    _require(left and right and left != right and left.get_pin_path() == source and right.get_pin_path() == target,
             "Control Rig pin is missing or redirected")
    link = _single((item for item in graph.get_links() if item.get_source_pin() == left
                    and item.get_target_pin() == right), "directed Control Rig link")
    return {"graph": _path(graph), "source": link.get_source_pin().get_pin_path(),
            "target": link.get_target_pin().get_pin_path()}


def _pose_channel(channel, request):
    from unreal_tools.motion_matching import _channel_class_path

    _require(isinstance(request, dict) and not set(request) - {"name", "type", "settings"},
             "Unknown Pose Search channel fields")
    name, kind, settings = request.get("name", ""), request.get("type", ""), request.get("settings", {})
    class_path = _path(channel.get_class())
    _require(class_path == _channel_class_path(name, kind), "Incorrect Pose Search channel type")
    # The native writer accepts a class selector, not an arbitrary display name.
    # Only accept a custom name when it is observable on this specific channel.
    actual_name = channel.get_name()
    if name and name != actual_name:
        _require(_channel_class_path("", name) == class_path, "Pose Search channel name was not applied")
    values = _typed_properties(channel, settings)
    for key, value in values.items():
        expected = settings[key]
        if type(value) is float and type(expected) in (int, float):
            # Scalar channel weights are commonly stored as float32. Permit
            # their native rounding only, never an arbitrary tolerance.
            import struct

            matches = value == expected or value == struct.unpack("f", struct.pack("f", expected))[0]
        else:
            matches = json.dumps(value, sort_keys=True, allow_nan=False) == json.dumps(
                expected, sort_keys=True, allow_nan=False)
        _require(matches, "Pose Search channel settings differ")
    return {"class": class_path, "name": actual_name, "settings": values}


def _pose_schema(unreal, schema, skeleton_path, sample_rate):
    _require(isinstance(schema, unreal.PoseSearchSchema), "Expected a Pose Search schema")
    skeleton = _asset(unreal, skeleton_path, unreal.Skeleton, saved=True)
    role = _single(schema.get_editor_property("skeletons"), "Pose Search skeleton")
    observed = role.get_editor_property("skeleton")
    rate = schema.get_editor_property("sample_rate")
    _require(observed == skeleton and type(rate) is type(sample_rate) is int and rate == sample_rate and 1 <= rate <= 240,
             "Pose Search skeleton or sampling rate differs")
    return {"schema": _reference(schema), "skeleton": _reference(observed), "sample_rate": rate}


def _pose_search(unreal, asset, kind, subject, field, detail, extra):
    if kind in {"pose_channel", "pose_schema"}:
        _require(isinstance(asset, unreal.PoseSearchSchema), "Expected a Pose Search schema")
        channels = list(asset.get_editor_property("channels"))
        _require(all(c and c.get_outermost() == asset.get_outermost() for c in channels),
                 "Missing or externally owned Pose Search channel")
        if kind == "pose_channel":
            from unreal_tools.motion_matching import _channel_class_path

            class_path = _channel_class_path(subject, field)
            channel = _single((c for c in channels if _path(c.get_class()) == class_path), "Pose Search channel")
            return {"channel": _pose_channel(channel, {"name": subject, "type": field, "settings": detail})}
        state = _pose_schema(unreal, asset, subject, detail)
        _require(isinstance(field, list) and len(channels) == len(field), "Incorrect Pose Search channel count")
        state["channels"] = [_pose_channel(c, request) for c, request in zip(channels, field)]
        return state

    _require(isinstance(asset, unreal.PoseSearchDatabase), "Expected a Pose Search database")
    state = {}
    if kind == "pose_database":
        schema = _asset(unreal, detail or _reference(asset) + "_Schema", unreal.PoseSearchSchema, saved=True)
        _require(asset.get_editor_property("schema") == schema, "Database references a different schema")
        state.update(_pose_schema(unreal, schema, subject, extra))
        requested = field
    elif kind == "pose_state":
        requested = subject
        tags = list(map(str, asset.get_editor_property("tags")))
        _require(isinstance(field, str) and field.strip() and field.casefold() != "none", "Missing state tag")
        state["state_tag"] = _single((tag for tag in tags if tag == field), "exact database state tag")
    else:
        requested = [subject]

    _require(isinstance(requested, list) and (requested or kind == "pose_database"),
             "Expected a list of animation assets")
    desired = [_reference(_asset(unreal, path, unreal.AnimationAsset, saved=True)) for path in requested]
    _require(len(set(desired)) == len(desired), "Duplicate animation selectors")
    count = asset.get_num_animation_assets()
    _require(type(count) is int and count >= 0, "Invalid Pose Search animation count")
    animations = []
    for index in range(count):
        animation = asset.get_animation_asset(index)
        _require(animation, "Missing animation at a database index")
        if kind == "pose_database":
            _require(_reference(animation.get_editor_property("skeleton")) == state["skeleton"],
                     "Animation skeleton does not match the database schema")
        animations.append(_reference(animation))
    _require(asset.get_num_animation_assets() == count, "Database changed during inspection")
    state["animations"] = animations
    if kind == "pose_remove":
        _require(desired[0] not in animations, "Removed animation is still present")
        state["absence_confirmed"] = True
    elif kind == "pose_database":
        _require(animations == desired, "Database animation membership or order differs")
    else:
        from collections import Counter

        counts = Counter(animations)
        _require(all(counts[path] == 1 for path in desired), "Missing or duplicate requested animation")
        if kind == "pose_add":
            state["animation"] = animations[animations.index(desired[0])]
    return state


def _content(unreal, asset, kind, subject, field, detail, extra, slot, options):
    if kind in {"pose_schema", "pose_channel", "pose_database", "pose_add", "pose_remove", "pose_state"}:
        return _pose_search(unreal, asset, kind, subject, field, detail, extra)
    if kind == "rig_link":
        return _rig_link(unreal, asset, subject, field, detail, extra)
    if kind in {"emitter", "removed_emitter"}:
        return _niagara_effect(unreal, asset, kind, subject, field)
    if kind == "montage":
        return _montage_slot(unreal, asset, subject, field)
    if kind == "material_graph":
        return _material_graph(unreal, asset, subject, field, detail, extra, slot)
    if kind in {"machine", "state", "state_removed", "state_renamed", "wired_machine"}:
        return _animation_structure(unreal, asset, kind, subject, field, detail)
    if kind == "pcg_spec":
        return _pcg_spec(unreal, asset, subject, field, detail)
    if kind in {"float_track", "cuts"}:
        return _sequence_keys(unreal, asset, kind, subject, field)
    if kind == "distance":
        return _distance_lods(unreal, asset, subject, field, detail)
    if kind in {"rig_element", "renamed_control"}:
        return _rig_hierarchy(asset, kind, subject, field, detail)
    if kind == "events" and field is True:
        return _events(unreal, asset, subject)
    if kind in {"compile", "subclass", "component", "pins", "function", "graph", "events", "ability"}:
        return _blueprint(unreal, asset, kind, subject, field, detail, extra, slot, options)
    if kind in {"action", "mapping_context", "mapping"}:
        return _input(unreal, asset, kind, subject, field)
    if kind == "grid":
        return _grid(unreal, asset)
    if kind == "blackboard":
        return _blackboard(asset, subject, field)
    if kind == "sound":
        return _sound(unreal, asset)
    if kind == "reflected":
        return {"class_path": _path(asset.get_class()), "values": _typed_properties(asset, subject)}
    if kind == "material":
        _require(isinstance(asset, unreal.Material), "Expected a Material")
        domain = asset.get_editor_property("material_domain")
        _require(domain is not None, "Material domain unavailable")
        return {"class_path": _path(asset.get_class()), "domain": str(domain)}
    if kind == "domain":
        from unreal_tools.domain_assets import _type_classes
        _, cls, _ = _type_classes(unreal, subject)
        _require(isinstance(asset, cls), "Incorrect domain asset class")
        return {"class_path": _path(asset.get_class())}
    if kind == "table":
        _require(isinstance(asset, unreal.DataTable), "Expected a DataTable")
        lib = unreal.DataTableFunctionLibrary
        rows = json.loads(lib.export_data_table_to_json_string(asset))
        _require(isinstance(rows, list) and rows and len(rows) == len(lib.get_data_table_row_names(asset)),
                 "Incomplete row export")
        return {"struct": _path(lib.get_data_table_row_struct(asset)), "rows": rows}
    if kind == "database_setting":
        _require(asset.get_class().get_name() == "PoseSearchDatabase", "Expected a PoseSearchDatabase")
        return {"value": _read_value(asset.get_editor_property(subject))}
    if kind == "sequence":
        _require(isinstance(asset, unreal.LevelSequence), "Expected a Level Sequence")
        return {"name": str(asset.get_name()), "class_path": _path(asset.get_class()),
                "display_rate": int(asset.get_display_rate().numerator)}
    if kind == "track_removed":
        _require(isinstance(asset, unreal.LevelSequence), "Expected a Level Sequence")
        tracks = list(asset.get_tracks())
        for binding in asset.get_bindings():
            tracks.extend(binding.get_tracks())
        names = [str(track.get_display_name()) for track in tracks]
        _require(subject.casefold() not in {name.casefold() for name in names}, "Requested track remains")
        return {"absence_confirmed": True, "tracks": names}
    raise ValueError("Unknown content inspection")


def inspect_effect(kind, target, subject=None, field=None, detail=None, extra=None, slot=None,
                   options=None, require_saved=False):
    """Read reviewed objects and report the exact current facts, without retrying the write."""
    import unreal

    selectors = {"kind": kind, "target": target, "subject": subject, "field": field, "detail": detail,
                 "extra": extra, "slot": slot, "options": options, "require_saved": require_saved}
    _require(require_saved is None or type(require_saved) is bool, "Invalid persistence flag")
    if kind == "pie_stopped":
        from unreal_tools.level import _editor_world
        from unreal_tools.runtime import _play_state, _require_play_support

        _require(target == "current_editor" and not require_saved, "PIE shutdown is a session effect")
        _require_play_support(unreal)
        before = _editor_world(unreal)
        package = _package(_path(before.get_outermost()))
        active, worlds, inclusive = _play_state(unreal)
        after = _editor_world(unreal)
        _require(before == after and _path(after.get_outermost()) == package,
                 "The editor world changed while inspecting play state")
        facts = {"map": package, "active": active, "pie_worlds": worlds, "all_pie_worlds": inclusive,
                 "stopped": not active and not worlds and not inclusive}
    elif kind in {"level", "loaded", "selection", "pawn", "collision", "folders", "validation_map", "navigation", "system_actor"}:
        facts = _level(unreal, kind, target, subject, field, require_saved)
    elif kind == "skeletal_fbx":
        facts = _skeletal_fbx(unreal, *_skeletal_fbx_request(selectors))
    elif kind in {"fbx_animation", "animation_import"}:
        facts = _animation_fbx(unreal, *_animation_fbx_request(selectors))
    elif kind == "texture_set":
        facts = _texture_set(unreal, _texture_request(selectors))
    elif kind == "expression_gate":
        facts = _expression_gate(unreal, *_expression_gate_request(selectors))
    elif kind == "literal_gate":
        facts = _literal_gate(unreal, *_literal_gate_request(selectors))
    elif kind == "debug_blueprints":
        facts = _debug_blueprints(unreal, _debug_request(selectors))
    elif kind in {"widget_canvas", "widget_spec"}:
        facts = _widget_canvas(unreal, *_widget_request(selectors))
    elif kind == "replication":
        facts = _blueprint_replication(unreal, *_replication_request(selectors))
    elif kind in {"emitter_setting", "module_input"}:
        facts = _niagara_setting(unreal, *_niagara_request(selectors))
    elif kind in {"tree_baseline", "tree_waits", "tree_tasks"}:
        package, board, composite, tasks = _tree_request(selectors)
        facts = _behavior_tree(unreal, package, board)
        _check_tree(package, board, composite, tasks, facts)
    elif kind in {"control_default", "control_setting"}:
        package, control, setting, requested = _control_request(selectors)
        facts = _rig_control(unreal, package, control, setting)
        _check_control_value(package, control, setting, requested, facts)
    elif kind == "blendspace":
        facts = _blendspace(unreal, *_blendspace_request(selectors))
    elif kind == "anim_blueprint":
        facts = _anim_blueprint(unreal, target, subject, field, require_saved)
    elif kind in {"ik_rig", "ik_chain", "ik_pair", "ik_mapping", "ik_root", "ik_setting"}:
        facts = _retarget(unreal, kind, target, subject, field)
    elif kind in {"body_setting", "constraint_setting"}:
        kind, package, owner, setting, expected = _physics_request(selectors)
        facts = _physics_setting(unreal, kind, package, owner, setting)
        _check_physics_setting(kind, package, owner, setting, expected, facts)
    elif kind in {"physics_asset", "body", "constraint", "profile_removed", "profile"}:
        facts = _physics(unreal, kind, target, subject, field, detail)
    elif kind in {"explicit_rig", "quad_rig", "template_pair"}:
        facts = _rig_effect(unreal, target, kind, subject, field, detail, extra, slot, require_saved)
    elif kind == "references":
        from unreal_tools.validate import _scan_references

        _require(isinstance(target, list) and type(subject) is bool, "Supply asset paths and compile policy")
        facts = _scan_references(unreal, target)
        paths = facts["checked_paths"]
        _require(paths and not facts["warnings"] and not facts["missing"]
                 and set(facts["dependencies"]) == set(paths),
                 f"Incomplete references: {facts['missing']} {facts['warnings']}")
        for path in paths:
            asset = _asset(unreal, path, saved=require_saved)
            if subject and isinstance(asset, unreal.Blueprint):
                facts["blueprints"][path] = _blueprint(
                    unreal, asset, "compile", None, None, None, None, None, None)
    elif kind == "saved_assets":
        paths = target if isinstance(target, list) else [target]
        _require(paths and len(paths) == len(set(paths)), "Supply distinct package paths")
        facts = {"packages": [_reference(_asset(unreal, path, saved=True)) for path in paths]}
    else:
        if kind == "ability":
            name = re.sub(r"[^A-Za-z0-9_]", "_", target.strip())
            _require(name, "A non-empty ability name is required")
            if not name.startswith("GA_"):
                name = "GA_" + name
            folder = (subject or "/Game/Gameplay/Abilities").split(".", 1)[0].rstrip("/")
            target = folder if folder.rsplit("/", 1)[-1] == name else folder + "/" + name
        if kind == "events":
            require_saved = field is not True
        if kind == "compile_saved":
            kind, require_saved = "compile", True
        if kind == "sequence":
            target = target.rstrip("/") + "/" + subject
        asset = _asset(unreal, target, saved=require_saved)
        facts = _content(unreal, asset, kind, subject, field, detail, extra, slot, options)
        facts["object_path"] = _path(asset)
    return _observation(inspect_effect, selectors, facts)
