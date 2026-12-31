"""Independent readback of one declared Blueprint member."""

import re


def inspect_variable(blueprint_path, variable_name, variable_type="", is_array=False):
    import unreal
    from unreal_tools.blueprint import _load_blueprint, _pin_type_summary, _resolve_pin_type

    if not re.fullmatch(r"[A-Za-z_]\w*", variable_name):
        raise ValueError("Use the exact Blueprint member name.")
    blueprint = _load_blueprint(unreal, blueprint_path)
    editor = unreal.BlueprintEditorLibrary
    if variable_name not in {str(name) for name in editor.list_member_variable_names(blueprint) or []}:
        raise ValueError("No declared Blueprint member with that exact name: " + variable_name)
    actual = editor.get_member_variable_type(blueprint, variable_name)
    # Reuse the registered type parser for equivalent public spellings such as
    # Boolean and bool, then compare actual and expected native pin contracts.
    expected = _resolve_pin_type(unreal, variable_type, is_array) if variable_type else None
    matches = expected is None or _pin_type_summary(actual) == _pin_type_summary(expected)
    obj = unreal.get_default_object(blueprint.generated_class())
    value = obj.get_editor_property(variable_name)
    if value is not None and type(value) not in {bool, int, float, str, list, tuple, dict}:
        if hasattr(value, "get_path_name"):
            value = str(value.get_path_name())
        else:
            try:
                value = list(value)
            except TypeError:
                value = str(value)
    return {"ok":True, "blueprint_path":str(blueprint.get_path_name()).split(".", 1)[0],
            "name":variable_name, "variable_type":_pin_type_summary(actual),
            "type_matches":matches, "default_value":value, "read_only":True}
