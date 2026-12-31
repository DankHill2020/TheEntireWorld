"""Blueprint scan/create/compile helpers for AI Studio Unreal operations."""

from __future__ import annotations

import json
import re
from pathlib import Path
import stat

from unreal_tools.assets import load_asset


def _load_blueprint(unreal, asset_path):
    asset = load_asset(unreal, asset_path)
    if not asset:
        raise ValueError(f"Blueprint asset not found: {asset_path}")
    return asset


from unreal_tools.blueprints._pin_types import (
    _pin_type_summary as _pin_type_summary,
    _resolve_pin_type as _resolve_pin_type,
    _variable_row as _variable_row,
)


def _compile_and_save(unreal, blueprint, save):
    _check_blueprint_save_preflight(unreal, save, blueprint)
    compiled = unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
    if compiled is False:
        raise RuntimeError("Blueprint compilation failed")
    status = ""
    try:
        status = str(blueprint.get_editor_property("status"))
    except Exception:
        pass
    if "error" in status.lower():
        raise RuntimeError("Blueprint compilation reported errors: " + status)
    saved = False
    if save:
        saved = _save_blueprint_package(unreal, blueprint)
        if not saved:
            raise RuntimeError("Blueprint save failed")
    return {"compiled": True, "compile_status": status, "saved": saved}


def _revision_control_disconnected(unreal):
    helper = getattr(unreal, "SourceControl", None) or getattr(unreal, "SourceControlHelpers", None)
    return bool(helper is not None and helper.is_enabled() and not helper.is_available())


def _check_blueprint_save_preflight(unreal, save, blueprint=None):
    """Do not enter Unreal's modal checkout flow from a background request."""
    if not save or not _revision_control_disconnected(unreal):
        return False
    writer = getattr(getattr(unreal, "AIStudioBridgeLibrary", None), "save_writable_blueprint_package", None)
    if blueprint is None or not callable(writer):
        raise RuntimeError("Unreal revision control is disconnected and this operation has no non-interactive local save path. Update the Unreal bridge, reconnect revision control, or use save=False.")
    path = (blueprint if isinstance(blueprint, str) else str(blueprint.get_path_name())).split(".", 1)[0]
    if not re.fullmatch(r"/Game/(?:[^/:.\\\\]+/)*[^/:.\\\\]+", path):
        raise RuntimeError("Offline saves require an exact project Blueprint under /Game/.")
    content = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())).resolve()
    package = (content / (path.removeprefix("/Game/") + ".uasset")).resolve()
    if not package.is_relative_to(content):
        raise RuntimeError("Offline save destination resolves outside project Content.")
    if package.exists() and (not package.is_file() or not package.stat().st_mode & stat.S_IWRITE):
        raise RuntimeError("Blueprint package is read-only. Check it out or use save=False: " + path)
    return True


def _save_blueprint_package(unreal, blueprint):
    if _check_blueprint_save_preflight(unreal, True, blueprint):
        return bool(unreal.AIStudioBridgeLibrary.save_writable_blueprint_package(blueprint))
    return bool(unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False))


from unreal_tools.blueprints._components import (
    _blueprint_component_rows as _blueprint_component_rows,
    _component_attachment as _component_attachment,
    _resolve_component_class as _resolve_component_class,
    _unreal_class_path as _unreal_class_path,
    _set_component_reference as _set_component_reference,
)


def add_component(
    blueprint_path,
    component_class,
    component_name,
    asset_path="",
    attach_bone="",
    socket_name="",
    save=True,
    parent_component="",
):
    """Add and verify a Blueprint-authored component through SubobjectDataSubsystem."""
    import unreal

    blueprint = _load_blueprint(unreal, blueprint_path)
    resolved_class = _resolve_component_class(unreal, component_class)
    resolved_class_path = _unreal_class_path(resolved_class)
    if parent_component != "":
        if (not all(isinstance(name, str) and name and name == name.strip()
                    for name in (component_name, parent_component))
                or parent_component.casefold() == component_name.casefold()):
            raise ValueError("A child and its parent need distinct, nonempty component names")
        if not isinstance(unreal.get_default_object(resolved_class), unreal.SceneComponent):
            raise ValueError("Only a scene component can be attached to a parent")
        _check_blueprint_save_preflight(unreal, bool(save), blueprint)

    def inspect():
        if parent_component:
            return _component_attachment(unreal, blueprint, component_name, parent_component)
        rows = _blueprint_component_rows(unreal, blueprint)
        return next((item for item in rows if item["variable_name"] == str(component_name)), None), None

    row, parent = inspect()
    created = row is None
    if created:
        subsystem = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
        if parent is not None:
            parent_handle = parent["handle"]
        else:
            handles = list(subsystem.k2_gather_subobject_data_for_blueprint(blueprint) or [])
            if not handles:
                raise RuntimeError("Could not gather Blueprint subobject data")
            parent_handle = handles[0]
        params = unreal.AddNewSubobjectParams()
        params.set_editor_property("parent_handle", parent_handle)
        params.set_editor_property("new_class", resolved_class)
        params.set_editor_property("blueprint_context", blueprint)
        handle, failure_reason = subsystem.add_new_subobject(params)
        library = unreal.SubobjectDataBlueprintFunctionLibrary
        if not library.is_handle_valid(handle):
            raise RuntimeError("Could not add Blueprint component: " + str(failure_reason))
        if not subsystem.rename_subobject(handle, str(component_name)):
            raise RuntimeError("Could not rename Blueprint component: " + str(component_name))
        row, _ = inspect()
    if row is None or row["component"] is None:
        raise RuntimeError("Blueprint component postcondition readback failed")
    def class_matches(item):
        if parent_component:
            return resolved_class_path == item["class_path"]
        return resolved_class_path in item["class_path"]

    if not class_matches(row):
        raise RuntimeError(
            f"Blueprint component class mismatch: expected {resolved_class_path}, got {row['class_path']}"
        )
    asset_property = _set_component_reference(row["component"], unreal, asset_path) if asset_path else ""
    requested_socket = str(socket_name or attach_bone or "")
    socket_property = ""
    if requested_socket:
        for property_name in ("attach_socket_name", "socket_name"):
            try:
                if hasattr(row["component"], "has_editor_property") and not row["component"].has_editor_property(property_name):
                    continue
                row["component"].set_editor_property(property_name, requested_socket)
                if str(row["component"].get_editor_property(property_name)) == requested_socket:
                    socket_property = property_name
                    break
            except Exception:
                continue
        if not socket_property:
            raise RuntimeError("The component exposes no supported attachment socket property")
    # Do not persist a misplaced child if compilation changed the hierarchy.
    postconditions = _compile_and_save(unreal, blueprint, bool(save and not parent_component))

    def verify():
        verified, _ = inspect()
        if verified is None or not class_matches(verified):
            raise RuntimeError("Blueprint component did not survive compile/save readback")
        return verified

    verified = verify()
    if parent_component:
        if save:
            if not _save_blueprint_package(unreal, blueprint):
                raise RuntimeError("Blueprint save failed")
            postconditions["saved"] = True
            verified = verify()
        postconditions["parent_component_match"] = True
    return json.dumps({
        "ok": True,
        "blueprint_path": blueprint_path,
        "component_name": component_name,
        "component_class": resolved_class_path,
        "created": created,
        "asset_property": asset_property,
        "socket_property": socket_property,
        "component": {key: value for key, value in verified.items() if key not in {"handle", "component"}},
        "postconditions": {
            **postconditions,
            "component_readback": True,
            "component_class_match": True,
            "asset_reference_readback": not bool(asset_path) or bool(asset_property),
            "socket_readback": not bool(requested_socket) or bool(socket_property),
        },
    }, indent=2)


def _member_default_text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return "(" + ",".join(_member_default_text(item) for item in value) + ")"
    return str(value)


def _equivalent_default(expected, actual):
    if isinstance(expected, (list, tuple)):
        return list(expected) == list(actual or [])
    if isinstance(expected, bool):
        return bool(actual) is expected
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        try:
            return float(actual) == float(expected)
        except (TypeError, ValueError):
            return False
    return str(actual) == str(expected)


def create_variable(
    blueprint_path,
    variable_name,
    variable_type,
    is_array=False,
    default_value=None,
    save=True,
    instance_editable=None,
    defer_compile=False,
):
    """Create a typed Blueprint member variable and verify generated-class readback."""
    if str(variable_type).lower() in {"bool", "boolean"} and default_value is not None:
        values = default_value if is_array else [default_value]
        if not isinstance(values, (list, tuple)) or any(type(value) is not bool for value in values):
            raise ValueError("Boolean member defaults must be Boolean values, not strings or descriptor objects")
    import unreal

    blueprint = _load_blueprint(unreal, blueprint_path)
    _check_blueprint_save_preflight(unreal, save, blueprint)
    graph_names = [str(value) for value in unreal.BlueprintEditorLibrary.list_graph_names(blueprint) or []]
    graph_name = "EventGraph" if "EventGraph" in graph_names else (graph_names[0] if graph_names else "")
    if not graph_name:
        raise RuntimeError("Blueprint has no editable graph for member-variable authoring")
    graph = _graph_editor(unreal, blueprint, graph_name)
    raw_members = {str(value) for value in unreal.BlueprintEditorLibrary.list_member_variable_names(blueprint) or []}
    existing = {value.rsplit(".", 1)[-1] for value in raw_members}
    if str(variable_name) in existing and str(variable_name) not in raw_members:
        raise ValueError("This variable is inherited; target its inspected owner rather than changing its declaration through a child Blueprint: " + str(variable_name))
    pin_type = _resolve_pin_type(unreal, variable_type, is_array)
    created = str(variable_name) not in existing
    if created:
        if not graph.add_member_variable(
            str(variable_name), pin_type, _member_default_text(default_value)
        ):
            raise RuntimeError("BlueprintGraphEditor rejected member variable: " + str(variable_name))
    else:
        actual = unreal.BlueprintEditorLibrary.get_member_variable_type(blueprint,str(variable_name))
        if _pin_type_summary(actual)!=_pin_type_summary(pin_type):
            raise ValueError('The existing variable has a different type; inspect it and use an explicit type migration')
    if instance_editable is not None:
        unreal.BlueprintEditorLibrary.set_blueprint_variable_instance_editable(
            blueprint, str(variable_name), bool(instance_editable))
    if defer_compile:
        # The owning action graph requires a subsequent compile and generated
        # class inspection. No CDO exists for this new member until then.
        declared = {str(name) for name in unreal.BlueprintEditorLibrary.list_member_variable_names(blueprint) or []}
        if str(variable_name) not in declared:
            raise RuntimeError("Member declaration could not be read back before compilation")
        return json.dumps({"ok": True, "blueprint_path": blueprint_path, "created": created,
                           "postconditions": {"compiled": False, "saved": False, "deferred": True}})
    postconditions = _compile_and_save(unreal, blueprint, bool(save))
    names = {str(value) for value in unreal.BlueprintEditorLibrary.list_member_variable_names(blueprint) or []}
    if str(variable_name) not in names:
        raise RuntimeError("Blueprint member variable did not survive compile/save readback")
    variable = _variable_row(unreal, blueprint, variable_name)
    default_readback = None
    default_verified = default_value is None
    if default_value is not None:
        try:
            generated_class = blueprint.generated_class()
            default_object = unreal.get_default_object(generated_class)
            default_readback = default_object.get_editor_property(str(variable_name))
            default_verified = _equivalent_default(default_value, default_readback)
        except Exception as exc:
            raise RuntimeError("Blueprint variable default readback failed: " + str(exc)) from exc
        if not default_verified:
            raise RuntimeError(
                f"Blueprint variable default mismatch: expected {default_value!r}, got {default_readback!r}"
            )
    return json.dumps({
        "ok": True,
        "blueprint_path": blueprint_path,
        "variable": variable,
        "is_array": bool(is_array),
        "created": created,
        "default_value": default_readback,
        "postconditions": {
            **postconditions,
            "variable_readback": True,
            "default_readback": default_verified,
        },
    }, indent=2, default=str)


def evaluate_boolean_gate(blueprint_path, function_name, cases):
    """Evaluate a restricted Boolean graph on temporary component instances.

    The native inspector rejects side-effect nodes, world-dependent calls,
    non-Boolean math and function parameters. No defaults or source graphs are
    modified. This is actual VM execution, not a simulated expression result.
    """
    import unreal
    from tech_connector.bridges.unreal.unreal_semantic_index_collector import _blueprint_details
    blueprint = _load_blueprint(unreal, blueprint_path)
    before = _blueprint_details(unreal, blueprint_path, blueprint)["fingerprint"]
    library = getattr(unreal, "AIStudioBridgeLibrary", None)
    if library is None or not hasattr(library, "evaluate_blueprint_boolean_gate"):
        raise RuntimeError("Rebuild/reload the Unreal bridge to evaluate Boolean gates.")
    result = json.loads(library.evaluate_blueprint_boolean_gate(blueprint, str(function_name), json.dumps(cases)))
    result["source_unchanged"] = _blueprint_details(unreal, blueprint_path, blueprint)["fingerprint"] == before
    if not result["source_unchanged"]:
        result.update(ok=False, error="Source Blueprint changed during gate evaluation; do not replay automatically.")
    return json.dumps(result, indent=2)


def scan_blueprint(asset_path, include_graphs=True, include_defaults=True):
    import unreal

    bp = _load_blueprint(unreal, asset_path)
    result = {
        "asset_path": asset_path,
        "class": bp.get_class().get_name(),
        "name": bp.get_name(),
        "parent_class": "",
        "variables": [],
        "inherited_project_variables": [],
        "functions": [],
        "components": [],
        "graphs": [],
        "compile_status": "",
        "compile_errors": [],
        "compile_warnings": [],
        "warnings": [],
    }

    try:
        parent_class = bp.get_blueprint_parent_class()
        result["parent_class"] = parent_class.get_path_name() if parent_class else ""
    except Exception as exc:
        result["warnings"].append(f"parent_class unavailable: {exc}")

    try:
        for name in unreal.BlueprintEditorLibrary.list_member_variable_names(bp) or []:
            raw = str(name)
            row = _variable_row(unreal, bp, name)
            if raw.startswith("/Game/"):
                result["inherited_project_variables"].append(row)
            elif not raw.startswith("/Script/"):
                result["variables"].append(row)
    except Exception as exc:
        result["warnings"].append(f"variables unavailable: {exc}")

    try:
        result["components"] = [
            {
                "variable_name": row["variable_name"],
                "display_name": row["display_name"],
                "class_path": row["class_path"],
                "object_path": row["object_path"],
            }
            for row in _blueprint_component_rows(unreal, bp)
        ]
    except Exception as exc:
        result["warnings"].append(f"components unavailable: {exc}")

    try:
        standard_graphs = {"EventGraph", "AnimGraph", "UserConstructionScript"}
        result["functions"] = [
            str(name)
            for name in unreal.BlueprintEditorLibrary.list_graph_names(bp) or []
            if str(name) not in standard_graphs
        ]
    except Exception as exc:
        result["warnings"].append(f"functions unavailable: {exc}")

    if include_graphs:
        for graph_name in unreal.BlueprintEditorLibrary.list_graph_names(bp) or []:
            graph_row = {"name": str(graph_name), "node_count": 0, "nodes": []}
            try:
                editor = unreal.BlueprintGraphEditor.get_graph_editor_by_name(bp, str(graph_name))
                if editor is not None:
                    nodes = list(editor.list_all_nodes() or [])
                    graph_row["node_count"] = len(nodes)
                    graph_row["nodes"] = [
                        {
                            "name": str(node.get_name()),
                            "title": str(unreal.BlueprintEditorLibrary.get_node_title(node)),
                        }
                        for node in nodes
                    ]
                    result["compile_errors"].extend(
                        str(node.get_name()) for node in editor.list_nodes_with_errors() or []
                    )
                    result["compile_warnings"].extend(
                        str(node.get_name()) for node in editor.list_nodes_with_warnings() or []
                    )
            except Exception as exc:
                graph_row["warning"] = str(exc)
            result["graphs"].append(graph_row)

    # A scan is also used by recovery. Compiling here can replace components
    # and destroy the very pre-existing state that the caller needs to inspect.
    try:
        status, current = _compile_state(bp)
        result["compile_status"] = ("compiled_with_errors" if result["compile_errors"]
                                    else "compiled" if current else status)
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        result["compile_status"] = "unknown"
        result["warnings"].append(f"compile status unavailable: {exc}")

    return json.dumps(result, indent=2, default=str)


def compile_blueprint(asset_path, save=None):
    import unreal

    bp = _load_blueprint(unreal, asset_path)
    if save is not None and type(save) is not bool:
        raise TypeError("save must be a Boolean")
    status = _compile_and_save(unreal, bp, bool(save))
    return json.dumps({"asset_path": asset_path, **status}, indent=2)



def compile_and_save_blueprint(asset_path):
    """Compile a Blueprint and save it to disk if compilation succeeds."""
    import unreal

    bp = _load_blueprint(unreal, asset_path)
    _check_blueprint_save_preflight(unreal, True, bp)
    compile_result = _compile_and_save(unreal, bp, False)
    errors = unreal.BlueprintEditorLibrary.get_compiler_results(bp) if hasattr(
        unreal.BlueprintEditorLibrary, 'get_compiler_results'
    ) else []
    if errors:
        return __import__('json').dumps(
            {
                'ok': False,
                'asset_path': asset_path,
                'compiled': False,
                'errors': list(errors),
                'parity_checks': {'Blueprint compile': False},
            },
            indent=2,
        )
    saved = _save_blueprint_package(unreal, bp)
    return __import__('json').dumps(
        {
            'ok': saved,
            'asset_path': asset_path,
            'compiled': True,
            'saved': saved,
            'compile_status': compile_result["compile_status"],
            'parity_checks': {'Blueprint compile': bool(saved)},
        },
        indent=2,
    )

def _graph_editor(unreal, blueprint, graph_name):
    editor = unreal.BlueprintGraphEditor.get_graph_editor_by_name(blueprint, str(graph_name))
    if editor is None:
        raise ValueError(f"Blueprint graph not found: {graph_name}")
    return editor


def _node_by_name(editor, node_name):
    wanted = str(node_name or "").strip().lower()
    matches = []
    for node in editor.list_all_nodes() or []:
        names = {str(node.get_name()).lower()}
        try:
            names.add(str(node.get_node_title(0)).lower())
        except Exception:
            pass
        if wanted in names:
            matches.append(node)
    if len(matches) != 1:
        raise ValueError(f"Expected one node named {node_name!r}, found {len(matches)}")
    return matches[0]


def _pin_by_name(unreal, node, pin_name):
    wanted = str(pin_name or "").replace(" ", "").lower()
    matches = []
    for pin in unreal.BlueprintEditorLibrary.list_all_pins(node) or []:
        name = str(unreal.BlueprintGraphPinLibrary.get_pin_name(pin))
        if name.replace(" ", "").lower() == wanted:
            matches.append(pin)
    if len(matches) != 1:
        raise ValueError(
            f"Expected one pin named {pin_name!r} on {node.get_name()}, found {len(matches)}"
        )
    return matches[0]


def add_function(blueprint_path, function_name, inputs=None, outputs=None, save=True):
    import unreal

    blueprint = _load_blueprint(unreal, blueprint_path)
    _check_blueprint_save_preflight(unreal, save, blueprint)
    names = {str(value) for value in unreal.BlueprintEditorLibrary.list_graph_names(blueprint) or []}
    created = str(function_name) not in names
    editor = (
        unreal.BlueprintGraphEditor.create_and_edit_function_graph(blueprint, str(function_name))
        if created
        else _graph_editor(unreal, blueprint, function_name)
    )
    existing_parameters = {"input": {}, "output": {}}
    if not created and (inputs or outputs):
        # Unreal silently adds suffixes for duplicate names. Reuse a matching
        # signature instead of creating Amount1 / RemainingHealth1 on retry.
        for node in editor.list_all_nodes() or []:
            node_name = str(node.get_name())
            direction = "input" if node_name.startswith("K2Node_FunctionEntry") else "output" if node_name.startswith("K2Node_FunctionResult") else ""
            if direction:
                for pin in unreal.BlueprintEditorLibrary.list_all_pins(node) or []:
                    existing_parameters[direction][str(unreal.BlueprintGraphPinLibrary.get_pin_name(pin)).casefold()] = pin
    declared_names = set()
    for parameter in [*(inputs or []), *(outputs or [])]:
        name = str(parameter if isinstance(parameter, str) else parameter.get("name") or "").strip()
        if not name or name.casefold() in declared_names:
            raise ValueError("Function parameter names must be non-empty and unique")
        declared_names.add(name.casefold())
    for direction, parameters in (("input", inputs or []), ("output", outputs or [])):
        for parameter in parameters:
            if isinstance(parameter, str):
                parameter_name = parameter
                parameter_type = "wildcard"
            elif isinstance(parameter, dict):
                parameter_name = str(parameter.get("name") or "").strip()
                parameter_type = parameter.get("type") or parameter.get("pin_type") or "wildcard"
            else:
                raise ValueError(f"Invalid {direction} parameter specification: {parameter!r}")
            if not parameter_name:
                raise ValueError(f"{direction.title()} parameter name cannot be blank")
            existing = existing_parameters[direction].get(parameter_name.casefold())
            if existing is not None:
                expected = _resolve_pin_type(unreal, parameter_type, parameter.get('is_array',False) if isinstance(parameter,dict) else False)
                actual = unreal.BlueprintGraphPinLibrary.get_pin_type(existing)
                if expected is None or _pin_type_summary(actual) != _pin_type_summary(expected):
                    raise ValueError(f"Existing {direction} parameter {parameter_name} has a different type; use an explicit signature edit")
                continue
            # UE 5.8 exposes graph-parameter authoring on
            # BlueprintGraphEditor as add_graph_input_parameter /
            # add_graph_output_parameter.  Older bridge builds used the
            # add_input_pin / add_output_pin spelling, so support both without
            # falling back to an unverified no-op.
            graph_parameter_method = getattr(
                editor,
                f"add_graph_{direction}_parameter",
                None,
            )
            editor_method = getattr(editor, f"add_{direction}_pin", None)
            library_method = getattr(
                unreal.BlueprintEditorLibrary,
                f"add_function_{direction}",
                None,
            )
            if callable(graph_parameter_method):
                pin_type = _resolve_pin_type(unreal, parameter_type, parameter.get('is_array',False) if isinstance(parameter,dict) else False)
                graph_parameter_method(parameter_name, pin_type)
            elif callable(editor_method):
                editor_method(parameter_name, parameter_type)
            elif callable(library_method):
                library_method(blueprint, str(function_name), parameter_name, parameter_type)
            else:
                raise RuntimeError(
                    f"The installed Unreal bridge cannot author typed function {direction}s"
                )
    compilation = _compile_and_save(unreal, blueprint, save)
    graph_names = {str(value) for value in unreal.BlueprintEditorLibrary.list_graph_names(blueprint) or []}
    ok = str(function_name) in graph_names and editor is not None
    if not ok:
        raise RuntimeError(f"Function graph readback failed: {function_name}")
    return json.dumps({
        "ok": True,
        "blueprint_path": blueprint_path,
        "function_name": function_name,
        "created": created,
        "inputs": list(inputs or []),
        "outputs": list(outputs or []),
        "postconditions": {"graph_exists": True, **compilation},
    }, indent=2)


def add_node_to_graph(
    blueprint_path,
    graph_name,
    node_class,
    node_name="",
    x=0.0,
    y=0.0,
    context_node_names=None,
    save=True,
):
    import unreal

    blueprint = _load_blueprint(unreal, blueprint_path)
    _check_blueprint_save_preflight(unreal, save, blueprint)
    editor = _graph_editor(unreal, blueprint, graph_name)
    context_nodes = [
        _node_by_name(editor, value) for value in context_node_names or []
    ]
    context_pins = []
    for node in context_nodes:
        context_pins.extend(unreal.BlueprintEditorLibrary.list_all_pins(node) or [])
    node = editor.create_node_from_name(
        str(node_class), unreal.Vector2D(float(x), float(y)), context_pins, None
    )
    if node is None:
        raise RuntimeError(f"BlueprintGraphEditor could not create action: {node_class}")
    if node_name:
        try:
            node.rename(str(node_name))
        except Exception:
            pass
    unreal.BlueprintEditorLibrary.set_node_pos(node, unreal.IntPoint(int(x), int(y)))
    _compile_and_save(unreal, blueprint, save)
    created_name = str(node.get_name())
    readback = [str(value.get_name()) for value in editor.list_all_nodes() or []]
    if created_name not in readback:
        raise RuntimeError(f"Created node did not survive graph readback: {created_name}")
    pins = [
        str(unreal.BlueprintGraphPinLibrary.get_pin_name(pin))
        for pin in unreal.BlueprintEditorLibrary.list_all_pins(node) or []
    ]
    return json.dumps({
        "ok": True,
        "blueprint_path": blueprint_path,
        "graph_name": graph_name,
        "node_name": created_name,
        "palette_action": node_class,
        "pins": pins,
        "postconditions": {"node_readback": True, "compiled": True, "saved": bool(save)},
    }, indent=2)


def connect_node_pins(
    blueprint_path,
    graph_name,
    source_node,
    source_pin,
    target_node,
    target_pin,
    save=True,
):
    nodes = [{"id": "existing_" + str(name), "existing_node": str(name)}
             for name in dict.fromkeys((source_node, target_node))]
    result = json.loads(apply_graph_spec(blueprint_path, graph_name, {
        "nodes": nodes, "links": [{"source_node": "existing_" + str(source_node), "source_pin": source_pin,
            "target_node": "existing_" + str(target_node), "target_pin": target_pin}]}, save=save))
    result.update(source=f"{source_node}.{source_pin}", target=f"{target_node}.{target_pin}")
    result["postconditions"]["schema_connection_accepted"] = result["postconditions"]["all_links_read_back"]
    return json.dumps(result, indent=2)


def _compile_state(blueprint):
    """Read the editor's current compile state without recompiling the asset."""
    value = blueprint.get_editor_property("status")
    text = str(value)
    # Unreal's Python enum repr may include a numeric suffix and namespace.
    name = str(getattr(value, "name", text)).split(":")[0].strip("<> ").split(".")[-1]
    state = name.casefold().replace("_", "")
    return text, state in {"bsuptodate", "bsuptodatewithwarnings", "uptodate", "uptodatewithwarnings"}


def get_compile_errors(blueprint_path):
    import unreal

    blueprint = _load_blueprint(unreal, blueprint_path)
    try:
        status, current = _compile_state(blueprint)
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        return json.dumps({"ok": False, "blueprint_path": blueprint_path,
                           "error": f"Compile state unavailable: {exc}",
                           "postconditions": {"compile_status_read": False}})
    return json.dumps({
        "ok": current,
        "blueprint_path": blueprint_path,
        "compile_status": status,
        "postconditions": {"compile_status_read": True},
    }, indent=2)


def _bridge_action_result(unreal, method_name, blueprint_path, graph_name, *args):
    library = getattr(unreal, "AIStudioBridgeLibrary", None)
    if library is None or not hasattr(library, method_name):
        raise RuntimeError(f"Installed AIStudioBridge does not expose {method_name}")
    blueprint = _load_blueprint(unreal, blueprint_path)
    raw = getattr(library, method_name)(blueprint, str(graph_name), *args)
    result = json.loads(str(raw or "{}"))
    if not isinstance(result, dict):
        raise RuntimeError(f"AIStudioBridge {method_name} returned non-object JSON")
    if not result.get("ok"):
        raise RuntimeError(str(result.get("error") or f"{method_name} failed"))
    return json.dumps(result, indent=2)


def describe_node_action(blueprint_path, graph_name, palette_action):
    """Read an exact context-filtered palette action and pin signature without mutation."""
    import unreal

    return _bridge_action_result(
        unreal,
        "describe_blueprint_node_action",
        blueprint_path,
        graph_name,
        str(palette_action),
    )


def search_node_actions(blueprint_path, graph_name, query, max_results=50):
    """Search live graph-context Blueprint actions without changing the source asset."""
    import unreal

    maximum = max(1, min(int(max_results), 100))
    result = json.loads(_bridge_action_result(
        unreal,
        "search_blueprint_node_actions",
        blueprint_path,
        graph_name,
        str(query),
        min(512, max(maximum, maximum * 8)),
    ))
    def words(text):
        return set(re.findall(r"[a-z0-9]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(text)).lower()))
    terms = words(query)
    # Native substring ranking ties NOT with Notify/NotEqual. Rank exact menu
    # words and concise matches ahead of incidental substrings.
    def rank(row):
        menu = words(row.get("menu_name") or "")
        return (-int(terms <= menu), -len(terms & menu), len(menu - terms), -int(row.get("score") or 0), row.get("palette_action", ""))
    result["matches"] = sorted(result.get("matches") or [], key=rank)[:maximum]
    result["returned_match_count"] = len(result["matches"])
    return json.dumps(result, indent=2)


def probe_node_action(blueprint_path, graph_name, palette_action, temp_folder="/Game/AIStudio/Temp/NodeProbes"):
    """Read cached native pins, or use an explicitly owned disposable legacy probe."""
    import uuid
    from pathlib import Path
    import unreal
    from tech_connector.bridges.unreal.unreal_semantic_index_collector import _blueprint_details

    folder = str(temp_folder).rstrip("/")
    if not folder.startswith("/Game/") or any(not re.fullmatch(r"[A-Za-z0-9_]+", part) for part in folder.split("/")[1:]):
        raise ValueError("Node probe destinations must be under the mounted /Game/ project root. No probe was created.")
    description = json.loads(describe_node_action(blueprint_path, graph_name, palette_action))
    if not description.get("ok"):
        raise RuntimeError("Node inspection failed before probing: " + str(description.get("error") or "Unverified palette action"))
    matches = description.get("matches") or []
    if (len(matches) == 1 and matches[0].get("pins") and description.get("original_graph_unchanged") is True
            and description.get("package_dirty_state_unchanged") is True):
        return json.dumps({"ok": True, "pins": matches[0]["pins"], "palette_action": palette_action,
            "pin_source": "engine_template_cache", "probe_retained": False, "probe_reset": True,
            "original_implementation_unchanged": description.get("original_graph_unchanged"), "no_persistent_probe_file": True})
    # Legacy duplication may save internally. Refuse it while checkout is
    # unavailable, before Unreal can open a source-control dialog.
    _check_blueprint_save_preflight(unreal, True)
    original = _load_blueprint(unreal, blueprint_path)
    before = _blueprint_details(unreal, blueprint_path, original)["fingerprint"]
    token = uuid.uuid4().hex
    name = "TC_NodeProbe_" + token
    probe_path = folder + "/" + name
    probe_file = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())) / (probe_path[len("/Game/"):] + ".uasset")
    if probe_file.exists() or unreal.EditorAssetLibrary.does_asset_exist(probe_path):
        raise RuntimeError("The unique probe destination already exists; no asset was changed")
    report = {"ok": False, "blueprint_path": blueprint_path, "graph_name": graph_name,
              "palette_action": palette_action, "pins": [], "errors": [], "probe_retained": False}
    probe = None
    transaction = unreal.ScopedEditorTransaction("Tech Connector: Temporary Node Signature")
    try:
        with transaction:
            try:
                # Older bridge versions need a disposable asset. This can save
                # internally, so ownership and cleanup are mandatory.
                probe = unreal.AssetToolsHelpers.get_asset_tools().duplicate_asset(name, folder, original)
                if probe is None:
                    raise RuntimeError("Could not create the unsaved Blueprint probe")
                unreal.EditorAssetLibrary.set_metadata_tag(probe, "TechConnector.NodeProbeToken", token)
                editor = _graph_editor(unreal, probe, graph_name)
                node = editor.create_node_from_name(str(palette_action), unreal.Vector2D(0, 0), [], None)
                if node is None:
                    raise RuntimeError("The requested palette action could not be instantiated on the probe")
                for pin in unreal.BlueprintEditorLibrary.list_all_pins(node) or []:
                    report["pins"].append({"name": str(unreal.BlueprintGraphPinLibrary.get_pin_name(pin)),
                        "direction": str(unreal.BlueprintGraphPinLibrary.get_pin_direction(pin)),
                        "type": _pin_type_summary(unreal.BlueprintGraphPinLibrary.get_pin_type(pin)),
                        "default_value": str(unreal.BlueprintGraphPinLibrary.get_pin_value(pin))})
                report["node_title"] = str(unreal.BlueprintEditorLibrary.get_node_title(node))
            finally:
                # Discard only the temporary transaction before deleting its
                # objects, so they do not remain referenced by the user's undo log.
                transaction.cancel()
    except Exception as exc:
        report["errors"].append(str(exc))
    finally:
        if probe is not None:
            try:
                if unreal.EditorAssetLibrary.get_metadata_tag(probe, "TechConnector.NodeProbeToken") != token:
                    raise RuntimeError("The probe ownership token changed; automatic deletion was refused")
                report["probe_deleted"] = bool(unreal.EditorAssetLibrary.delete_loaded_asset(probe))
            except Exception as exc:
                report["errors"].append("probe cleanup: " + str(exc))
        report["original_implementation_unchanged"] = _blueprint_details(unreal, blueprint_path, original)["fingerprint"] == before
        report["no_persistent_probe_file"] = not probe_file.exists()
        report["probe_reset"] = not unreal.EditorAssetLibrary.does_asset_exist(probe_path)
        report["probe_retained"] = not report["probe_reset"]
        report["ok"] = bool(report["pins"] and not report["errors"] and report.get("probe_deleted")
                            and report["original_implementation_unchanged"] and report["probe_reset"] and report["no_persistent_probe_file"])
    return json.dumps(report, indent=2)


from unreal_tools.blueprints._graph_nodes import (
    _validate_graph_spec as _validate_graph_spec,
    _graph_node_signature as _graph_node_signature,
    _bound_graph_node_signature as _bound_graph_node_signature,
    _select_existing_graph_node as _select_existing_graph_node,
)


def _apply_graph_spec_impl(blueprint_path, graph_name, graph_spec, save=True):
    """Apply an approved explicit graph inside the caller's editor transaction."""

    import unreal

    _check_blueprint_save_preflight(unreal, save, blueprint_path)
    node_specs, link_specs, variable_specs = _validate_graph_spec(graph_spec)
    blueprint = _load_blueprint(unreal, blueprint_path)
    _check_blueprint_save_preflight(unreal, save, blueprint)
    editor = _graph_editor(unreal, blueprint, graph_name)
    created = {}
    deferred_literals = []
    report = {"nodes": [], "pin_values": [], "links": [], "variables": [], "created_nodes": [], "reused_nodes": []}
    metadata_tag = "TechConnector.GraphNodeBindings.v1"
    get_metadata = getattr(unreal.EditorAssetLibrary, "get_metadata_tag", None)
    set_metadata = getattr(unreal.EditorAssetLibrary, "set_metadata_tag", None)
    try:
        all_bindings = json.loads(get_metadata(blueprint, metadata_tag) or "{}") if callable(get_metadata) else {}
    except (TypeError, ValueError):
        raise ValueError("Blueprint graph-node bindings are invalid; inspect the existing metadata before editing")
    if not isinstance(all_bindings, dict):
        raise ValueError("Blueprint graph-node bindings must be an object")
    bindings = dict(all_bindings.get(str(graph_name)) or {})
    existing_nodes = {str(node.get_name()): node for node in editor.list_all_nodes() or []}
    for spec in node_specs:
        binding = bindings.get(str(spec["id"])) or {}
        signature = _bound_graph_node_signature(spec, binding)
        if binding and binding.get("signature") != signature:
            raise ValueError("Node id " + str(spec["id"]) + " is already bound to another operation")
        if spec.get("function_path") and unreal.load_object(None, spec["function_path"]) is None:
            raise ValueError("Reflected Blueprint function was not found: " + spec["function_path"])
        if spec.get("variable_owner_class") and unreal.load_class(None, spec["variable_owner_class"]) is None:
            raise ValueError("Reflected variable owner class was not found: " + spec["variable_owner_class"])
        _select_existing_graph_node(spec, existing_nodes)
    existing_variables = {str(value).rsplit(".", 1)[-1] for value in unreal.BlueprintEditorLibrary.list_member_variable_names(blueprint) or []}
    for variable in variable_specs:
        variable_name = str(variable["name"])
        if variable_name not in existing_variables:
            pin_type = _resolve_pin_type(unreal, variable["type"], variable.get('is_array',False))
            if not editor.add_member_variable(variable_name, pin_type, _member_default_text(variable.get("default_value"))):
                raise RuntimeError("BlueprintGraphEditor rejected member variable: " + variable_name)
            existing_variables.add(variable_name)
        report["variables"].append(variable_name)
    for node_spec in node_specs:
        context_pins = []
        for reference in node_spec.get("context_pins") or []:
            context_node = created.get(str(reference.get("node") or ""))
            if context_node is None:
                raise ValueError(f"Context pin references a node that has not been created: {reference}")
            context_pins.append(_pin_by_name(unreal, context_node, reference.get("pin")))
        requested_id = str(node_spec["id"])
        binding = bindings.get(requested_id) or {}
        signature = _bound_graph_node_signature(node_spec, binding)
        if binding and binding.get("signature") != signature:
            raise ValueError("Node id " + requested_id + " is already bound to another operation; use a new id or explicit graph edit")
        node = _select_existing_graph_node(node_spec, existing_nodes)
        if node is None:
            node = existing_nodes.get(str(binding.get("node_name") or requested_id))
        if node is None:
            if node_spec.get("variable_get") or node_spec.get("variable_set"):
                kind = "get" if node_spec.get("variable_get") else "set"
                args = [str(node_spec["variable_" + kind])]
                if node_spec.get("variable_owner_class"):
                    args.append(node_spec["variable_owner_class"])
                node = getattr(editor, "add_" + kind + "_member_variable_node")(*args)
            else:
                node = editor.add_call_function_node(str(node_spec["function_path"])) if node_spec.get("function_path") else editor.create_node_from_name(
                    str(node_spec["palette_action"]),
                    unreal.Vector2D(float(node_spec.get("x") or 0.0), float(node_spec.get("y") or 0.0)),
                    context_pins,
                    None,
                )
            if node is None:
                raise RuntimeError(f"Blueprint action returned no node: {signature}")
            report["created_nodes"].append(str(node.get_name()))
        else:
            report["reused_nodes"].append(requested_id)
        try:
            if not any(node_spec.get(key) for key in ("existing_node", "function_entry", "function_result")) or "x" in node_spec or "y" in node_spec:
                unreal.BlueprintEditorLibrary.set_node_pos(
                node,
                unreal.IntPoint(int(float(node_spec.get("x") or 0.0)), int(float(node_spec.get("y") or 0.0))),
            )
        except Exception:
            pass
        created[str(node_spec["id"])] = node
        bindings[requested_id] = {"node_name":str(node.get_name()), "signature":signature}
        report["nodes"].append({"id": node_spec["id"], "name": str(node.get_name())})
        for pin_name, value in (node_spec.get("pin_values") or {}).items():
            pin = _pin_by_name(unreal, node, pin_name)
            if _pin_type_summary(unreal.BlueprintGraphPinLibrary.get_pin_type(pin)) == "wildcard":
                # Promotable math nodes only accept literals once another
                # operand has supplied the concrete type through a connection.
                deferred_literals.append((requested_id, pin_name, value))
                continue
            if not unreal.BlueprintGraphPinLibrary.set_pin_value(pin, str(value)):
                native_type=_pin_type_summary(unreal.BlueprintGraphPinLibrary.get_pin_type(pin))
                raise RuntimeError(f"Unreal rejected pin value {node_spec['id']}.{pin_name}={value!r} (native type {native_type}). "
                    "Inspect the native pin contract. Non-defaultable struct inputs need a connected constructor output; "
                    "for SpawnTransform, connect ReturnValue from /Script/Engine.KismetMathLibrary:MakeTransform instead of retrying the literal.")
            report["pin_values"].append(f"{node_spec['id']}.{pin_name}")
    for link_spec in link_specs:
        source = _pin_by_name(unreal, created[link_spec["source_node"]], link_spec["source_pin"])
        target = _pin_by_name(unreal, created[link_spec["target_node"]], link_spec["target_pin"])
        try:
            linked = unreal.BlueprintGraphPinLibrary.list_connected_pins(source) or []
            already_connected = any(
                pin == target or (
                    hasattr(pin, "get_path_name") and hasattr(target, "get_path_name")
                    and str(pin.get_path_name()) == str(target.get_path_name())
                )
                for pin in linked
            )
        except Exception:
            already_connected = False
        if not already_connected and not unreal.BlueprintGraphPinLibrary.try_create_connection(source, target):
            raise RuntimeError(
                "Unreal rejected graph link "
                f"{link_spec['source_node']}.{link_spec['source_pin']} -> "
                f"{link_spec['target_node']}.{link_spec['target_pin']}"
            )
        report["links"].append(dict(link_spec))
    for node_id, pin_name, value in deferred_literals:
        pin = _pin_by_name(unreal, created[node_id], pin_name)
        if not unreal.BlueprintGraphPinLibrary.set_pin_value(pin, str(value)):
            raise RuntimeError(f"Unreal rejected literal {node_id}.{pin_name}={value!r} after resolving connections")
        report["pin_values"].append(f"{node_id}.{pin_name}={value!r}")
    if callable(set_metadata):
        all_bindings[str(graph_name)] = bindings
        unreal.EditorAssetLibrary.set_metadata_tag(blueprint, metadata_tag, json.dumps(all_bindings))
    compilation = _compile_and_save(unreal, blueprint, False)
    current_names = {str(node.get_name()) for node in editor.list_all_nodes() or []}
    missing = [row["name"] for row in report["nodes"] if row["name"] not in current_names]
    if missing:
        raise RuntimeError("Graph readback lost created nodes: " + ", ".join(missing))
    for link in link_specs:
        source = _pin_by_name(unreal, created[link["source_node"]], link["source_pin"])
        target = _pin_by_name(unreal, created[link["target_node"]], link["target_pin"])
        if target not in (unreal.BlueprintGraphPinLibrary.list_connected_pins(source) or []):
            raise RuntimeError("Graph readback lost requested link: " + str(link))
    if save:
        if not _save_blueprint_package(unreal, blueprint):
            raise RuntimeError("Unreal could not save the verified Blueprint graph")
        compilation["saved"] = True
    return json.dumps({
        "ok": True,
        "blueprint_path": blueprint_path,
        "graph_name": graph_name,
        **report,
        "postconditions": {
            "all_nodes_read_back": True,
            "all_values_accepted": True,
            "all_links_schema_accepted": True,
            "all_links_read_back": True,
            **compilation,
        },
    }, indent=2)


def _snapshot_graph_edit_state(unreal, blueprint_path, graph_name):
    from tech_connector.bridges.unreal.unreal_semantic_index_collector import _blueprint_details
    blueprint = _load_blueprint(unreal, blueprint_path)
    editor = _graph_editor(unreal, blueprint, graph_name)
    nodes = {}
    for node in editor.list_all_nodes() or []:
        pos = unreal.BlueprintEditorLibrary.get_node_pos(node)
        pins = {}
        for pin in unreal.BlueprintEditorLibrary.list_all_pins(node) or []:
            pins[str(unreal.BlueprintGraphPinLibrary.get_pin_name(pin))] = {
                "value": str(unreal.BlueprintGraphPinLibrary.get_pin_value(pin)),
                "links": [(str(unreal.BlueprintGraphPinLibrary.get_owning_node(other).get_name()),
                           str(unreal.BlueprintGraphPinLibrary.get_pin_name(other)))
                          for other in unreal.BlueprintGraphPinLibrary.list_connected_pins(pin) or []]}
        nodes[str(node.get_name())] = {"position": pos, "pins": pins}
    return {"blueprint": blueprint, "editor": editor, "nodes": nodes,
            "variables": {str(name) for name in unreal.BlueprintEditorLibrary.list_member_variable_names(blueprint) or []},
            "metadata": str(unreal.EditorAssetLibrary.get_metadata_tag(blueprint, "TechConnector.GraphNodeBindings.v1") or ""),
            "fingerprint": _blueprint_details(unreal, blueprint_path, blueprint)["fingerprint"]}


def _restore_graph_edit_state(unreal, blueprint_path, state):
    """Compensate this tool's bounded edits; transaction.cancel alone is not undo."""
    from tech_connector.bridges.unreal.unreal_semantic_index_collector import _blueprint_details
    blueprint, editor = state["blueprint"], state["editor"]
    nodes = {str(node.get_name()): node for node in editor.list_all_nodes() or []}
    extra = [node for name, node in nodes.items() if name not in state["nodes"]]
    if extra:
        editor.remove_nodes(extra)
    for name, before in state["nodes"].items():
        node = nodes[name]
        unreal.BlueprintEditorLibrary.set_node_pos(node, before["position"])
        for pin_name, original in before["pins"].items():
            pin = _pin_by_name(unreal, node, pin_name)
            for other in unreal.BlueprintGraphPinLibrary.list_connected_pins(pin) or []:
                endpoint = (str(unreal.BlueprintGraphPinLibrary.get_owning_node(other).get_name()),
                            str(unreal.BlueprintGraphPinLibrary.get_pin_name(other)))
                if endpoint not in original["links"]:
                    unreal.BlueprintGraphPinLibrary.break_single_pin_link(pin, other)
            if str(unreal.BlueprintGraphPinLibrary.get_pin_value(pin)) != original["value"]:
                if unreal.BlueprintGraphPinLibrary.set_pin_value(pin, original["value"]) is False:
                    raise RuntimeError("Could not restore pin default: " + name + "." + pin_name)
    for name, before in state["nodes"].items():
        for pin_name, original in before["pins"].items():
            pin = _pin_by_name(unreal, nodes[name], pin_name)
            for other_node, other_name in original["links"]:
                other = _pin_by_name(unreal, nodes[other_node], other_name)
                if other not in (unreal.BlueprintGraphPinLibrary.list_connected_pins(pin) or []):
                    if not unreal.BlueprintGraphPinLibrary.try_create_connection(pin, other):
                        raise RuntimeError("Could not restore an original graph connection")
    added = {str(name) for name in unreal.BlueprintEditorLibrary.list_member_variable_names(blueprint) or []} - state["variables"]
    for name in added:
        if editor.remove_member_variable(name) is False:
            raise RuntimeError("Could not remove added variable during restoration: " + name)
    unreal.EditorAssetLibrary.set_metadata_tag(blueprint, "TechConnector.GraphNodeBindings.v1", state["metadata"])
    _compile_and_save(unreal, blueprint, False)
    restored = _blueprint_details(unreal, blueprint_path, blueprint)["fingerprint"]
    if restored != state["fingerprint"]:
        raise RuntimeError("Restored Blueprint implementation does not match its original revision")


def apply_graph_spec(blueprint_path, graph_name, graph_spec, save=True):
    """Apply one graph spec as a named, undoable Unreal editor transaction.

    All node creation, values, links, compilation, and readback stay in one
    host call.  This is the reliable fast path used for complete Blueprint
    edits; callers do not need to place every node through a separate MCP call.
    """
    import unreal

    _check_blueprint_save_preflight(unreal, save, blueprint_path)
    state = _snapshot_graph_edit_state(unreal, blueprint_path, graph_name)
    transaction = unreal.ScopedEditorTransaction(
        "Tech Connector: Apply Blueprint Graph Spec"
    )
    with transaction:
        try:
            result = json.loads(
                _apply_graph_spec_impl(blueprint_path, graph_name, graph_spec, save)
            )
        except Exception as exc:
            try:
                _restore_graph_edit_state(unreal, blueprint_path, state)
            except Exception as restore_error:
                transaction.cancel()
                raise RuntimeError(f"Graph edit failed ({exc}); restoration is incomplete ({restore_error}). Inspect the isolated edit before continuing; do not automatically replay it.") from exc
            transaction.cancel()
            raise RuntimeError(f"Graph edit failed; the original Blueprint implementation was restored. {exc}") from exc
    result["transaction"] = {
        "name": "Tech Connector: Apply Blueprint Graph Spec",
        "undoable": True,
        "single_host_call": True,
    }
    return json.dumps(result, indent=2)


def create_from_template(template, asset_path, parent_class="", parameters=None, save=True, require_new=False):
    """
    Creates or loads a Blueprint and reports only operations actually performed.

    :param template: parent selection hint such as actor or character
    :param asset_path: destination Unreal content path
    :param parent_class: optional explicit Unreal parent class path
    :param parameters: reserved template parameters
    :param require_new: refuse to reuse or save a pre-existing asset
    :return: JSON creation and postcondition receipt
    """
    import unreal

    if type(save) is not bool:
        raise ValueError("save must be a Boolean")
    _check_blueprint_save_preflight(unreal, save, asset_path)
    parameters = parameters or {}
    if "/" not in asset_path:
        raise ValueError(f"Invalid asset path: {asset_path}")
    package_path, asset_name = asset_path.rsplit("/", 1)

    if type(require_new) is not bool:
        raise ValueError("require_new must be a Boolean")
    animation_child = template == "animation_child"
    asset_type = unreal.AnimBlueprint if animation_child else unreal.Blueprint
    parent_obj = unreal.Character
    if animation_child:
        if not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", asset_path):
            raise ValueError("An animation child requires an exact destination package under /Game/.")
        if not parent_class or parent_class.split(".", 1)[0] == asset_path:
            raise ValueError("Supply a different existing parent Animation Blueprint package.")
        parent_asset = _load_blueprint(unreal, parent_class.split(".", 1)[0])
        if not isinstance(parent_asset, unreal.AnimBlueprint):
            raise ValueError("The requested parent is not an Animation Blueprint.")
        parent_obj = parent_asset.generated_class()
        skeleton = parent_asset.get_editor_property("target_skeleton")
        if not parent_obj or not skeleton:
            raise ValueError("The parent requires a compiled generated class and a target skeleton.")
    elif parent_class:
        try:
            parent_obj = unreal.load_class(None, parent_class)
        except Exception:
            parent_obj = None
        if parent_obj is None:
            try:
                parent_obj = unreal.load_object(None, parent_class)
            except Exception:
                parent_obj = None
        if parent_obj is None:
            raise ValueError("Unreal parent class was not found: " + str(parent_class))
    elif "actor" in template.lower():
        parent_obj = unreal.Actor
    elif "character" in template.lower() or "locomotion" in template.lower() or "climbing" in template.lower():
        parent_obj = unreal.Character

    factory = unreal.AnimBlueprintFactory() if animation_child else unreal.BlueprintFactory()
    if animation_child:
        factory.set_editor_property("target_skeleton", skeleton)
    factory.set_editor_property("parent_class", parent_obj)

    asset_tools = unreal.AssetToolsHelpers.get_asset_tools()

    if unreal.EditorAssetLibrary.does_asset_exist(asset_path):
        if require_new:
            raise ValueError("Blueprint destination already exists. Choose a new path or review an explicit edit.")
        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        created = False
    else:
        asset = asset_tools.create_asset(asset_name, package_path, asset_type, factory)
        created = True

    if not asset:
        raise RuntimeError("Failed to create Blueprint asset")

    if animation_child and (not isinstance(asset, unreal.AnimBlueprint)
                            or asset.get_editor_property("target_skeleton") != skeleton):
        raise ValueError("The destination is not a compatible Animation Blueprint: " + asset_path)
    if not created or animation_child:
        expected_parent = parent_obj.static_class() if isinstance(parent_obj, type) else parent_obj
        if unreal.BlueprintEditorLibrary.get_blueprint_parent_class(asset) != expected_parent:
            raise ValueError("The existing Blueprint has a different parent class; no replacement was made: " + asset_path)

    postconditions = _compile_and_save(unreal, asset, save)
    if save and not unreal.EditorAssetLibrary.does_asset_exist(asset_path):
        raise RuntimeError("Blueprint asset did not survive save readback: " + asset_path)

    parent_class_name = parent_obj.__name__ if isinstance(parent_obj, type) else parent_obj.get_name()

    operations = []
    if created:
        operations.append(f"Created Blueprint subclass of '{parent_class_name}'")
    else:
        operations.append("Loaded existing Blueprint without replacing it")
    operations.append("Compiled Blueprint")
    if save:
        operations.extend(("Saved Blueprint", "Verified asset path readback"))

    return json.dumps({
        "ok": postconditions["compiled"] is True and (not save or postconditions["saved"] is True),
        "created": created,
        "template": template,
        "asset_path": asset_path,
        "asset_name": asset_name,
        "parent_class": parent_class_name,
        "operations_performed": operations,
        "steps_executed": operations,
        "parameters_applied": [],
        "parameters_ignored": sorted(str(key) for key in parameters),
        "postconditions": {
            **postconditions,
            "asset_exists": True,
        },
        "message": "Successfully created Blueprint asset." if created else "Blueprint asset already exists.",
    }, indent=2, default=str)
