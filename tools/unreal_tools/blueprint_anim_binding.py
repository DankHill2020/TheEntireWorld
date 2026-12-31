"""Bind a copy-owned skeletal mesh component to a compatible Anim Blueprint."""

from unreal_tools import blueprint as bp


def _component(unreal, asset, component_name):
    owner = str(asset.get_path_name()).split(".", 1)[0]
    matches = {}
    for row in bp._blueprint_component_rows(unreal, asset):
        component = row["component"]
        if component is None or not isinstance(component, unreal.SkeletalMeshComponent):
            continue
        if component_name in {row["variable_name"], row["display_name"], str(component.get_name())}:
            matches[row["object_path"]] = component
    if len(matches) != 1:
        raise ValueError("Use an exact, unique skeletal mesh component name from Blueprint inspection.")
    component = next(iter(matches.values()))
    if str(component.get_outermost().get_path_name()) != owner:
        raise ValueError("The component belongs to another package. Create a local override before editing it.")
    return owner, component


def _path(value):
    return str(value.get_path_name()) if value else None


def inspect_animation_binding(blueprint_path, component_name):
    import unreal

    asset = bp._load_blueprint(unreal, blueprint_path)
    owner, component = _component(unreal, asset, component_name)
    anim_class = _path(component.get_editor_property("anim_class"))
    return {"ok": True, "blueprint_path": owner, "component_name": str(component.get_name()),
            "anim_class": anim_class, "anim_blueprint_path": anim_class.split(".", 1)[0] if anim_class else None,
            "component_path": _path(component)}


def bind_animation_blueprint(blueprint_path, component_name, anim_blueprint_path, save=False):
    import unreal

    asset = bp._load_blueprint(unreal, blueprint_path)
    owner, component = _component(unreal, asset, component_name)
    if str(blueprint_path).split(".", 1)[0] != owner:
        raise ValueError("The resolved character package does not match the exact edit target.")
    bp._check_blueprint_save_preflight(unreal, save, asset)
    animation = bp._load_blueprint(unreal, anim_blueprint_path)
    if not isinstance(animation, unreal.AnimBlueprint):
        raise ValueError("The supplied animation asset is not an Animation Blueprint.")
    mesh = component.get_skeletal_mesh_asset()
    skeleton = mesh.get_editor_property("skeleton") if mesh else None
    required = animation.get_editor_property("target_skeleton")
    if skeleton is None or required is None or _path(skeleton) != _path(required):
        raise ValueError("The component and Animation Blueprint must use the same verified skeleton.")
    generated = animation.generated_class()
    if not generated:
        raise RuntimeError("Compile the Animation Blueprint before assigning it.")
    previous = component.get_editor_property("anim_class")
    expected = _path(generated)
    if _path(previous) == expected and not save:
        return {**inspect_animation_binding(blueprint_path, component_name), "previous_anim_class": expected,
                "postconditions": {"compiled": False, "saved": False, "already_bound": True}}
    with unreal.ScopedEditorTransaction("Tech Connector: Assign Animation Blueprint") as transaction:
        try:
            asset.modify()
            component.modify()
            component.set_editor_property("anim_class", generated)
            result = bp._compile_and_save(unreal, asset, False)
            observed = inspect_animation_binding(blueprint_path, component_name)
            if observed["anim_class"] != expected:
                raise RuntimeError("The animation binding did not survive recompilation.")
            if save:
                if not bp._save_blueprint_package(unreal, asset):
                    raise RuntimeError("Could not save the verified animation binding.")
                result["saved"] = True
        except Exception:
            try:
                _, current = _component(unreal, bp._load_blueprint(unreal, blueprint_path), component_name)
                current.set_editor_property("anim_class", previous)
                bp._compile_and_save(unreal, asset, False)
            finally:
                transaction.cancel()
            raise
    return {**observed, "previous_anim_class": _path(previous), "postconditions": result}
