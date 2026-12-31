"""Checked Blueprint event editing through Unreal's reflected graph editor."""
import json
import re


def get_blueprint_graphs(blueprint):
    import unreal
    library = unreal.BlueprintEditorLibrary
    editor = unreal.BlueprintGraphEditor
    return [editor.get_graph_editor_by_name(blueprint, str(name)).get_graph()
            for name in library.list_graph_names(blueprint) or ()]


def _event_names(event_names):
    if not isinstance(event_names, (list, tuple)) or not event_names:
        raise ValueError("Supply a non-empty list of custom event names")
    names = set()
    for name in event_names:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,127}", name):
            raise ValueError(f"Invalid custom event identifier: {name!r}")
        if name.casefold() in names or name.casefold() == "none":
            raise ValueError(f"Ambiguous custom event identifier: {name}")
        names.add(name.casefold())
    return list(event_names)


def _event_node(unreal, editor, name):
    node = editor.find_event_node(name)
    if node and not isinstance(node, unreal.K2Node_CustomEvent):
        raise ValueError(f"{name} already identifies a non-custom event")
    return node


def add_custom_events_to_blueprint(bp_path, event_names, defer_compile=False):
    """Create missing events by member name, retaining graph identity on repeats."""
    import unreal
    from unreal_tools.blueprint import (
        _check_blueprint_save_preflight, _compile_and_save, _graph_editor, _load_blueprint,
    )
    names = _event_names(event_names)
    bp = _load_blueprint(unreal, bp_path)
    editor = _graph_editor(unreal, bp, "EventGraph")
    if not all(callable(getattr(editor, method, None)) for method in
               ("add_custom_event_node", "find_event_node", "list_all_nodes")):
        raise RuntimeError("This editor does not expose Blueprint custom event creation and readback")
    _check_blueprint_save_preflight(unreal, True, bp)
    library = unreal.BlueprintEditorLibrary
    existing = {name: _event_node(unreal, editor, name) for name in names}
    conflicts = {str(x).casefold() for x in [
        *(library.list_member_variable_names(bp) or []), *(library.list_graph_names(bp) or [])]}
    if any(name.casefold() in conflicts for name in names):
        raise ValueError("A requested event conflicts with a Blueprint member or graph")
    created = []
    with unreal.ScopedEditorTransaction("Add Blueprint custom events"):
        for name in names:
            if existing[name]:
                continue
            node = editor.add_custom_event_node(name)
            if not node:
                raise RuntimeError(f"Unreal rejected custom event {name}")
            created.append(name)
            if _event_node(unreal, editor, name) != node:
                raise RuntimeError(f"Custom event {name} did not retain its requested member name")
        status = ({"compiled": False, "saved": False} if defer_compile
                  else _compile_and_save(unreal, bp, True))
    editor = _graph_editor(unreal, bp, "EventGraph")
    nodes = [_event_node(unreal, editor, name) for name in names]
    if not all(nodes) or len({node.get_name() for node in nodes}) != len(names):
        raise RuntimeError("Custom event graph readback did not match the requested names")
    return json.dumps({"ok": True, "blueprint_path": bp_path, "created": created,
                       "event_names": names, "node_names": [node.get_name() for node in nodes],
                       "postconditions": dict(status, event_readback=True)})


def get_valid_events_from_import(imported_events, bp_class):
    """

    :param imported_events:
    :param bp_class:
    :return:
    """
    import unreal
    valid = []
    for func in unreal.get_functions(bp_class):
        if func.has_function_flag(unreal.FunctionFlags.FUNCTION_BlueprintCallable):
            name = func.get_name()
            if name in imported_events:
                valid.append(name)
    return valid
