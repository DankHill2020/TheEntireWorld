"""Inspect the current selection without changing it or relying on a previous reply."""


def inspect_selection(objects: list, replace: bool = True) -> dict:
    if not isinstance(objects, list) or not objects or not all(isinstance(n, str) and n.strip() for n in objects):
        raise ValueError("Expected a nonempty list of target names")
    import bpy
    observed = {obj.as_pointer() for obj in bpy.context.selected_objects}
    identities = [bpy.context.view_layer.objects[name].as_pointer() for name in objects]
    if len(set(identities)) != len(identities):
        raise ValueError("Duplicate selection identity")
    return {"matched": [name for name, identity in zip(objects, identities) if identity in observed],
            "unexpected_count": len(observed.difference(identities)) if replace else 0}

