"""Read and build pin types for Blueprint variables."""

from __future__ import annotations

import re


def _pin_type_summary(pin_type):
    if pin_type is None:
        return ""
    try:
        exported = str(pin_type.export_text())
        category = re.search(r'PinCategory="([^"]*)"', exported)
        object_type = re.search(r"PinSubCategoryObject=\"[^']*'([^']+)'\"", exported)
        base = category.group(1) if category else ""
        if object_type:
            base = f"{base}:{object_type.group(1)}" if base else object_type.group(1)
        elif base == 'real':
            subtype = re.search(r'PinSubCategory="([^"]*)"', exported)
            if subtype and subtype.group(1):base += ':' + subtype.group(1)
        if base:
            return base + ('[]' if re.search(r'ContainerType=Array\b',exported) else '')
    except Exception:
        pass
    for name in ("pin_category", "category"):
        try:
            value = pin_type.get_editor_property(name)
            if value:return str(value)
        except Exception:
            pass
    text = str(pin_type)
    return text.split(" (0x", 1)[0].replace("<Struct 'EdGraphPinType'", "EdGraphPinType").strip(" <>")


def _resolve_pin_type(unreal, type_name, is_array=False):
    """Use public typed factories; unknown GetBasicTypeByName falls back to int."""
    if type(is_array) is not bool:
        raise ValueError('is_array must be a Boolean')
    requested = str(type_name or '').strip()
    if requested.endswith('[]'):
        requested = requested[:-2].strip();is_array=True
    key = requested.casefold()
    primitives = {'int':'int','integer':'int','int32':'int','int64':'int64','byte':'byte',
                  'bool':'bool','boolean':'bool','real':'real','float':'real','double':'real',
                  'name':'name','string':'string','str':'string','text':'text'}
    structs = {'vector':'Vector','vector2d':'Vector2D','rotator':'Rotator','transform':'Transform',
               'quat':'Quat','linearcolor':'LinearColor','color':'Color','intpoint':'IntPoint','intvector':'IntVector'}
    library = unreal.BlueprintEditorLibrary
    expected = ''
    if key in primitives:
        expected = primitives[key]
        pin = library.get_basic_type_by_name(expected)
    elif key in structs or requested.startswith('/Script/'):
        path = '/Script/CoreUObject.'+structs[key] if key in structs else requested
        if not re.fullmatch(r'/Script/[A-Za-z_]\w*\.[A-Za-z_]\w*',path):
            raise ValueError('A struct type needs its exact reflected /Script/Module.Type path')
        struct = unreal.find_object(None,path)
        if struct is None or not isinstance(struct,unreal.ScriptStruct):
            raise ValueError('Blueprint struct type was not found: '+path)
        pin = library.get_struct_type(struct);expected='struct'
    elif requested.startswith('object:/Script/'):
        path=requested.removeprefix('object:')
        if not re.fullmatch(r'/Script/[A-Za-z_]\w*\.[A-Za-z_]\w*',path):
            raise ValueError('An object type needs its exact reflected /Script/Module.Class path')
        cls=unreal.load_class(None,path)
        if cls is None:raise ValueError('Blueprint object class was not found: '+path)
        pin=library.get_object_reference_type(cls);expected='object'
    else:
        raise ValueError('Unsupported Blueprint type '+requested+'; provide a primitive, known struct, exact struct path or object:/Script/Module.Class')
    if pin is None:raise RuntimeError('Unreal did not return a pin type for '+requested)
    # Native EdGraphPinType exposes export_text. Mock/legacy opaque factories
    # can still supply known primitive types; native int fallback is rejected.
    exporter=getattr(pin,'export_text',None)
    if callable(exporter):
        category=re.search(r'PinCategory="([^"]*)"',str(exporter()))
        if not category or category.group(1)!=expected:
            raise RuntimeError('Unreal returned a different Blueprint type for '+requested)
    if is_array:
        factory=getattr(library,'get_array_type',None)
        if not callable(factory):raise RuntimeError('Unreal does not expose the public Blueprint array type factory')
        pin=factory(pin)
        exporter=getattr(pin,'export_text',None)
        if pin is None or callable(exporter) and not re.search(r'ContainerType=Array\b',str(exporter())):
            raise RuntimeError('Unreal did not return the requested array type')
    return pin


def _variable_row(unreal, blueprint, raw_name):
    raw = str(raw_name)
    display = raw.rsplit(".", 1)[-1]
    try:
        pin_type = unreal.BlueprintEditorLibrary.get_member_variable_type(blueprint, raw_name)
    except Exception:
        pin_type = None
    try:
        category = str(unreal.BlueprintEditorLibrary.get_blueprint_variable_category(blueprint, raw_name))
    except Exception:
        category = ""
    return {"name": display, "type": _pin_type_summary(pin_type), "category": category}
