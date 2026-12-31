"""Asset inspection helpers for AI Studio Unreal operations."""

from __future__ import annotations

import json
import os
import re


def _asset_data_tags(data):
    """Return serializable AssetData tags across Unreal Python API versions."""

    if not data:
        return {}
    getter = getattr(data, "get_tags_and_values", None)
    if callable(getter):
        try:
            values = getter()
            return {str(key): str(value) for key, value in dict(values or {}).items()}
        except Exception:
            pass
    values = getattr(data, "tags_and_values", None)
    if values is not None:
        try:
            return {str(key): str(value) for key, value in dict(values).items()}
        except Exception:
            pass
    return {}


def object_path(asset_path):
    """Return an Unreal object path for either a package or object path input."""

    value = str(asset_path or "").strip()
    leaf = value.rsplit("/", 1)[-1]
    if not value or "." in leaf:
        return value
    return f"{value}.{leaf}"


def validate_asset_reference(asset_path):
    """Keep scene instances and filesystem paths out of native asset loaders."""
    value = str(asset_path or '').strip()
    inspected = value.split("'",1)[1][:-1] if value.endswith("'") and value.count("'")==2 else value
    root = inspected.lstrip('/').split('/', 1)[0].casefold()
    if ':' in value or '\\' in value or root in {'temp', 'transient', 'memory'}:
        raise ValueError('A scene instance, transient world or filesystem path is not an asset reference. '
            'Use live actor/component inspection for scene objects.')
    return value


def load_asset(unreal, asset_path):
    """Load an asset even when EditorAssetLibrary rejects a package-only path."""

    value = validate_asset_reference(asset_path)
    if not value:
        return None
    try:
        asset = unreal.EditorAssetLibrary.load_asset(value)
        if asset:
            return asset
    except Exception:
        pass
    try:
        return unreal.load_object(None, object_path(value))
    except Exception:
        return None


def load_blueprint_class(unreal, asset_path):
    """Resolve a generated class from package, object, or generated-class paths."""

    value = validate_asset_reference(asset_path)
    if not value:
        return None
    try:
        resolved = unreal.EditorAssetLibrary.load_blueprint_class(value)
        if resolved:
            return resolved
    except Exception:
        pass

    generated_path = object_path(value)
    if not generated_path.endswith("_C"):
        generated_path += "_C"
    try:
        resolved = unreal.load_class(None, generated_path)
        if resolved:
            return resolved
    except Exception:
        pass

    asset = load_asset(unreal, value)
    if not asset:
        return None
    try:
        return asset.generated_class()
    except Exception:
        try:
            return asset.get_editor_property("generated_class")
        except Exception:
            return None


def get_dependencies(asset_path, recursive=True):
    import unreal

    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    options = unreal.AssetRegistryDependencyOptions()
    # UE 5.8 returns None rather than an empty array when a valid asset has no
    # dependencies or referencers. Normalize that as an empty result.
    deps = registry.get_dependencies(asset_path, options) or []
    refs = registry.get_referencers(asset_path, options) or []
    return json.dumps({
        "asset_path": asset_path,
        "recursive": bool(recursive),
        "dependencies": [str(item) for item in deps],
        "referencers": [str(item) for item in refs],
    }, indent=2, default=str)


def _static_mesh_summary(unreal, asset, max_lods):
    """Read existing render/reduction settings without building or saving."""
    subsystem = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    if subsystem is None:
        raise RuntimeError('StaticMeshEditorSubsystem is unavailable')
    count = subsystem.get_lod_count(asset)
    screens = list(subsystem.get_lod_screen_sizes(asset))
    rows = []
    for index in range(min(count, max_lods)):
        settings = subsystem.get_lod_reduction_settings(asset, index)
        reduction = {}
        for name in ('percent_triangles','percent_vertices','base_lod_model','termination_criterion',
                     'max_deviation','pixel_error','welding_threshold'):
            try:
                value = settings.get_editor_property(name)
            except Exception:
                continue
            reduction[name] = value if type(value) in (str,int,float,bool,type(None)) else str(value)
        rows.append({'index':index,'triangles':asset.get_num_triangles(index),'vertices':asset.get_num_vertices(index),
                     'screen_size':screens[index] if index<len(screens) else None,'reduction_settings':reduction})
    bounds = asset.get_bounds()
    material_count = subsystem.get_number_materials(asset)
    result = {'lod_count':count,'lods':rows,'lods_complete':count<=max_lods,
        'materials':[asset.get_material(i).get_path_name() if asset.get_material(i) else None
                     for i in range(min(material_count,64))], 'materials_complete':material_count<=64,
        'bounds':{'origin':[bounds.origin.x,bounds.origin.y,bounds.origin.z],
                  'box_extent':[bounds.box_extent.x,bounds.box_extent.y,bounds.box_extent.z]},
        'subsystem':{'class_name':'StaticMeshEditorSubsystem','class_path':subsystem.get_class().get_path_name()},
        'scope':'Current native LOD counts, reduction settings, screen thresholds, materials and bounds; not full vertex/topology or UV fingerprints.'}
    for name in ('auto_compute_lod_screen_size','lod_group'):
        try:
            value = asset.get_editor_property(name)
            result[name] = value if type(value) in (str,int,float,bool,type(None)) else str(value)
        except Exception:
            pass
    return result


def inspect_asset(asset_path, allow_missing=False, max_dependencies=128, max_lods=8):
    import unreal

    if type(allow_missing) is not bool or type(max_dependencies) is not int or not 0<=max_dependencies<=256 or type(max_lods) is not int or not 1<=max_lods<=32:
        raise ValueError('Use a boolean allow_missing, 0-256 dependencies and 1-32 LODs')
    path = validate_asset_reference(asset_path)
    if len(path)>1024 or not re.fullmatch(r'/\w+(?:/\w+)+(?:\.\w+)?', path):
        raise ValueError('Asset inspection requires a full package/object path, never a scene instance or arbitrary name')
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    # A registry miss is a valid absence observation. In particular, do not
    # send unknown mount roots to loaders that may display a modal dialog.
    data = registry.get_asset_by_object_path(object_path(path))
    if not data.is_valid():
        return json.dumps({'ok':allow_missing,'asset_path':path,'exists':False,'read_only':True,
                           'scope':'The asset registry has no asset at this exact object path.'})
    package = str(data.package_name)
    class_name = str(data.asset_class_path.asset_name)
    # Loading a World/unknown plug-in object is unnecessary for identity facts.
    # Specialized inspectors remain available for deeper implementation state.
    asset = load_asset(unreal, path) if class_name == 'StaticMesh' else None
    if class_name == 'StaticMesh' and asset is None:
        raise RuntimeError('The registered StaticMesh could not be loaded')
    absolute_path = ""
    if package.startswith("/Game/"):
        content_dir = str(unreal.Paths.project_content_dir())
        try:
            content_dir = str(unreal.Paths.convert_relative_path_to_full(content_dir))
        except Exception:
            pass
        absolute_path = os.path.abspath(os.path.join(content_dir, package[len("/Game/"):] + ".uasset"))
    file_exists = bool(absolute_path and os.path.isfile(absolute_path))
    result = {
        "ok": True,
        "asset_path": package,
        "exists": True,
        "read_only": True,
        "absolute_path": absolute_path,
        "name": str(data.asset_name),
        "class": class_name,
        "class_path": str(data.asset_class_path.package_name)+'.'+class_name,
        "package": package,
        "tags": _asset_data_tags(data),
        "dependencies": {'asset_path':package},
        'native_access':{'native_type':'unreal.'+class_name,
            'lookup':{'path':'unreal.load_asset','args':[package]},
            'object_path':object_path(package)},
        "parity_checks": {
            "asset registry readback": True,
            "references and save state": file_exists,
        },
    }
    options = unreal.AssetRegistryDependencyOptions()
    for field,getter in (('dependencies',registry.get_dependencies),('referencers',registry.get_referencers)):
        values = getter(package,options) or []
        result['dependencies'][field] = [str(values[i]) for i in range(min(len(values),max_dependencies))]
        result['dependencies'][field+'_count'] = len(values)
        result['dependencies'][field+'_complete'] = len(values)<=max_dependencies
    if asset is not None:
        result['native_identity'] = {'object_path':asset.get_path_name(),'identity_hash':hash(asset),
                                     'class_path':asset.get_class().get_path_name()}
        result['static_mesh'] = _static_mesh_summary(unreal,asset,max_lods)
        result['native_access']['subsystems'] = ['unreal.StaticMeshEditorSubsystem']
    result['state_scope'] = ('Asset registry identity/metadata/dependencies, with bounded StaticMesh native settings. '
        'Other asset implementations and unsaved geometry changes require their focused inspectors.')
    return json.dumps(result, indent=2, default=str)


def find_asset_path_by_name(file_name, expected_class="", directory="/Game", allow_engine=False):
    """Resolve a user-facing Unreal asset name/path to a package path.

    This is the shared version of the old `find_uasset_path` pattern. It accepts
    `/Game/...`, `/Game/Asset.Asset`, or a bare asset name such as `Run_Fwd`.
    Returns the package path form expected by most EditorAssetLibrary/load_asset
    APIs, for example `/Game/Animations/Run_Fwd`.
    """
    import unreal

    text = str(file_name or "").strip().replace(".uasset", "")
    if not text:
        return None

    def _package(path):
        return str(path or "").split(".", 1)[0]

    for candidate in (text, _package(text)):
        try:
            if candidate and unreal.EditorAssetLibrary.does_asset_exist(candidate):
                return _package(candidate)
        except Exception:
            pass
        try:
            asset = unreal.load_asset(candidate)
            if asset:
                return _package(asset.get_path_name())
        except Exception:
            pass

    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    try:
        assets = registry.get_assets_by_path(directory or "/Game", recursive=True)
    except Exception:
        assets = registry.get_all_assets(True)

    needle = text.lower()
    best = None
    best_score = -1
    for data in assets:
        try:
            package_name = str(data.package_name)
            asset_name = str(data.asset_name)
            class_name = str(data.asset_class_path.asset_name)
        except Exception:
            continue
        if not allow_engine and package_name.startswith("/Engine"):
            continue
        if expected_class and expected_class.lower() not in class_name.lower():
            continue
        haystack = f"{asset_name} {package_name}".lower()
        score = 0
        if needle == asset_name.lower():
            score += 100
        if needle == package_name.lower():
            score += 90
        if needle in haystack:
            score += 25
        if needle.replace("_", "") in haystack.replace("_", ""):
            score += 10
        if score > best_score:
            best_score = score
            best = package_name
    return best if best_score > 0 else None


def resolve_asset(file_name, expected_class="", directory="/Game"):
    """Return a compact serializable asset handle by name/path."""
    import json
    import unreal

    path = find_asset_path_by_name(file_name, expected_class=expected_class, directory=directory)
    if not path:
        return json.dumps({"ok": False, "query": file_name, "matches": []}, indent=2)
    asset = unreal.EditorAssetLibrary.load_asset(path)
    return json.dumps(
        {
            "ok": bool(asset),
            "query": file_name,
            "asset_path": path,
            "object_path": asset.get_path_name() if asset else "",
            "name": asset.get_name() if asset else path.rsplit("/", 1)[-1],
            "class": asset.get_class().get_name() if asset else "",
        },
        indent=2,
        default=str,
    )


def inspect_asset_presence(asset_paths):
    """Report every remaining project asset without loading or deleting it."""
    import unreal

    paths = asset_paths if isinstance(asset_paths, list) else [asset_paths]
    if not paths or any(not isinstance(path, str) or not re.fullmatch(
            r"/Game/(?:\w+/)*(\w+)(?:\.\1)?", path) for path in paths):
        raise ValueError("Expected exact project asset paths")
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    if registry.is_loading_assets():
        raise RuntimeError("Asset discovery is still in progress")
    remaining = []
    for path in paths:
        found = unreal.EditorAssetLibrary.does_asset_exist(path)
        if not isinstance(found, bool):
            raise RuntimeError("Unknown asset existence")
        if found:
            remaining.append(path)
    if registry.is_loading_assets():
        raise RuntimeError("Asset discovery restarted")
    return json.dumps({"remaining":remaining,"checked":len(paths)})


def inspect_array_reference(asset_path, property_name, object_path):
    """Inspect live reflected object identities without requesting a mutation."""
    import unreal

    owner = load_asset(unreal, asset_path)
    target = load_asset(unreal, object_path)
    if not owner or not target:
        raise ValueError("Both reference endpoints must resolve")
    values = owner.get_editor_property(property_name)
    if not isinstance(values, (list, unreal.Array)):
        raise ValueError("Expected a reflected object array")
    paths = [value.get_path_name() for value in values if value is not None]
    if any(not isinstance(path, str) or not path for path in paths):
        raise ValueError("Unresolved array member")
    target_path = target.get_path_name()
    if not target_path:
        raise ValueError("Unresolved target")
    return json.dumps({"present":target_path in paths, "members":paths,
                       "owner":owner.get_path_name(),"target":target_path})


def delete_assets(asset_paths, dry_run=False):
    """
        Deletes exact Unreal assets idempotently.
    :param asset_paths: asset path or paths to delete
    :param dry_run: whether to inspect without mutation
    :return: JSON deletion receipt
    """
    import unreal

    paths = asset_paths if isinstance(asset_paths, list) else [asset_paths]
    rows = []
    ok = True
    for path in paths:
        path = str(path or "")
        exists_before = bool(unreal.EditorAssetLibrary.does_asset_exist(path))
        deleted = False
        if exists_before and not dry_run:
            deleted = bool(unreal.EditorAssetLibrary.delete_asset(path))
        exists_after = bool(unreal.EditorAssetLibrary.does_asset_exist(path))
        row_ok = bool(not exists_after) if not dry_run else True
        status = (
            "would_delete" if dry_run and exists_before
            else "already_absent" if not exists_before
            else "deleted" if deleted and not exists_after
            else "delete_failed"
        )
        ok = ok and row_ok
        rows.append({
            "asset_path": path,
            "status": status,
            "exists_before": exists_before,
            "deleted": deleted,
            "exists_after": exists_after,
            "ok": row_ok,
        })
    return json.dumps({"ok": ok, "dry_run": bool(dry_run), "results": rows}, indent=2, default=str)


def rename_asset(asset_path: str, new_asset_path=None, dry_run=False, *, new_name: str = ""):
    import unreal

    if new_name:
        if not re.fullmatch(r"\w+", new_name) or "/" not in asset_path:
            raise ValueError("Supply a leaf asset name and an existing package path.")
        destination = asset_path.rsplit("/", 1)[0] + "/" + new_name
        if new_asset_path and new_asset_path != destination:
            raise ValueError("The requested asset destinations disagree.")
        new_asset_path = destination
    if not new_asset_path:
        raise ValueError("An asset destination is required.")

    from unreal_tools.change_inspection import _package

    if type(dry_run) is not bool:
        raise ValueError("dry_run must be a boolean")
    source, destination = _package(asset_path), _package(new_asset_path)
    if source.casefold() == destination.casefold():
        raise ValueError("The source and destination refer to the same package")
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    data = registry.get_asset_by_object_path(object_path(source), False)
    exists_before = bool(data and data.is_valid() and str(data.package_name) == source
                         and str(data.asset_name) == source.rsplit("/", 1)[-1])
    result = {"ok": False, "asset_path": asset_path, "new_asset_path": new_asset_path,
              "exists_before": exists_before, "renamed": False, "dry_run": dry_run}
    if not exists_before or data.is_redirector() is not False:
        return json.dumps(dict(result, error="Missing or redirected source asset."))
    original = data.get_asset()
    if not original or original.get_path_name() != object_path(source):
        return json.dumps(dict(result, error="The resolved source is a different asset."))
    # Perform this after any load callbacks and immediately before dispatch.
    if unreal.EditorAssetLibrary.does_asset_exist(destination) is not False:
        return json.dumps(dict(result, error="The destination is occupied or could not be confirmed vacant."))
    if dry_run:
        return json.dumps(dict(result, ok=True))
    result["renamed"] = unreal.EditorAssetLibrary.rename_asset(source, destination) is True
    result["ok"] = (result["renamed"] and original.get_path_name() == object_path(destination)
                    and unreal.EditorAssetLibrary.does_asset_exist(destination) is True)
    if not result["ok"]:
        result.update(status="outcome_unknown", error="Could not confirm the original asset at its destination.")
    return json.dumps(result, indent=2)


def _duplicate_source_version(unreal, package):
    """Capture the original file before any load callbacks can run."""
    from unreal_tools import rollback

    if package.startswith("/Game/"):
        file = rollback._file(unreal, package)
    elif package.startswith("/Engine/"):
        root = rollback._root(unreal.Paths, "engine_content_dir")
        file = root / (package[len("/Engine/"):] + ".uasset")
        if file.resolve() != file or file.is_symlink():
            raise ValueError("The source package path was redirected.")
    else:
        raise ValueError("Cannot confirm the original package file outside /Game/ or /Engine/.")
    return {"file": str(file), **rollback._file_version(file)}


def _duplicate_object(unreal, package, expected=None, *, saved=False):
    """Check the registry, editor loader and native object table against one another."""
    from unreal_tools.change_inspection import _asset
    from unreal_tools.rollback import _class_path

    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    if registry.is_loading_assets() is not False:
        raise RuntimeError("Asset discovery is incomplete.")
    data = registry.get_asset_by_object_path(object_path(package), False)
    if not data or not data.is_valid() or data.is_redirector() is not False:
        raise ValueError("Missing or redirected asset " + package)
    asset = _asset(unreal, package, saved=saved)
    kind = _class_path(asset, package)
    native_class = data.asset_class_path
    if saved:
        disk = registry.get_asset_by_object_path(object_path(package), True)
        if (disk.is_redirector() is not False or
                str(disk.asset_class_path.package_name) != str(native_class.package_name) or
                str(disk.asset_class_path.asset_name) != str(native_class.asset_name)):
            raise ValueError("The registered asset no longer matches the saved class.")
    if ((expected is not None and asset is not expected)
            or unreal.EditorAssetLibrary.does_asset_exist(package) is not True
            or data.get_asset() is not asset
            or kind != f"{native_class.package_name}.{native_class.asset_name}"
            or asset.get_outermost().get_name() != package
            or unreal.find_object(None, object_path(package)) is not asset
            or registry.is_loading_assets() is not False):
        raise ValueError("The loaded asset, package or class changed at " + package)
    return asset, kind


def _require_empty_destination(unreal, target):
    from unreal_tools import rollback

    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    if (registry.is_loading_assets() is not False or registry.get_assets_by_package_name(target)
            or unreal.find_object(None, target) is not None
            or unreal.find_object(None, object_path(target)) is not None):
        raise FileExistsError("Destination already exists in the editor or discovery is incomplete.")
    rollback._vacant(unreal, target)


def duplicate_asset(source_asset_path=None, target_asset_path=None, dry_run=False, *, asset_path=None, destination_path=None):
    """Duplicate only the reviewed live object. Saving remains a separate operation."""
    import unreal
    from unreal_tools import rollback
    from unreal_tools.change_inspection import _package

    if ((source_asset_path and asset_path and source_asset_path != asset_path) or
            (target_asset_path and destination_path and target_asset_path != destination_path)):
        raise ValueError("Conflicting duplicate asset paths.")
    if type(dry_run) is not bool:
        raise ValueError("dry_run must be a boolean")
    source = _package(source_asset_path or asset_path)
    target = rollback._package(target_asset_path or destination_path)
    if source.casefold() == target.casefold():
        raise ValueError("Source and destination must be distinct packages.")
    result = {"ok": False, "source_asset_path": source, "target_asset_path": target,
              "source_exists": False, "duplicated": False, "dry_run": dry_run,
              "saved": False, "retryable": False}
    reserved = False
    try:
        # Reserve by destination, independent of source or submission. A crash
        # can discard the unsaved object without proving dispatch never happened.
        name = "duplicate-" + rollback._digest(target.casefold()) + ".intent"
        claim = rollback._claim_path(name)
        result["intent_id"] = name
        if claim.exists():
            reserved = True
            raise FileExistsError("Prior duplicate attempt. Inspect the destination and its recorded intent.")
        _require_empty_destination(unreal, target)
        before = _duplicate_source_version(unreal, source)
        original, kind = _duplicate_object(unreal, source, saved=True)
        result["source_exists"] = True
        lineage = {"source": source, "class": kind, "version": before, "destination": target}

        def confirm_source():
            if (_duplicate_object(unreal, source, original, saved=True)[1] != kind
                    or _duplicate_source_version(unreal, source) != before
                    or rollback._claim_path(name) != claim):
                raise ValueError("The project or source changed during duplication.")
            if reserved:
                rollback._verify_claim(claim, lineage)

        confirm_source()
        _require_empty_destination(unreal, target)
        if dry_run:
            return json.dumps(dict(result, ok=True, status="preview"))
        duplicate = unreal.EditorAssetLibrary.duplicate_loaded_asset
        reserved = True
        rollback._new_file(claim, lineage)
        rollback._verify_claim(claim, lineage)
        _require_empty_destination(unreal, target)
        copy = duplicate(original, target)
        if copy is None or copy is original or _duplicate_object(unreal, target, copy)[1] != kind:
            raise ValueError("Unreal did not produce a distinct object of the source class.")
        confirm_source()
        if (unreal.find_object(None, object_path(target)) is not copy
                or rollback._class_path(copy, target) != kind
                or rollback._file(unreal, target).exists()):
            raise ValueError("The new object changed or an unexpected file appeared at the destination.")
        result.update(ok=True, duplicated=True, status="duplicated_in_memory", class_path=kind,
                      source_sha256=before["sha256"], target_object=object_path(target),
                      scope="Live object identity and class only. No save or cross-session recovery was verified.")
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
        result.update(error=str(exc), requires_reconciliation=reserved,
                      status="inspection_required" if reserved else "preflight_failed")
    return json.dumps(result, indent=2)


def save_assets(asset_paths, only_if_is_dirty=False):
    import unreal

    paths = asset_paths if isinstance(asset_paths, list) else [asset_paths]
    rows = []
    ok = True
    for path in paths:
        asset = load_asset(unreal, path)
        saved = bool(asset and unreal.EditorAssetLibrary.save_loaded_asset(asset, bool(only_if_is_dirty)))
        ok = ok and saved
        rows.append({"asset_path": str(path), "loaded": bool(asset), "saved": saved})
    return json.dumps({"ok": ok, "results": rows}, indent=2, default=str)


def create_by_class_path(asset_path, class_path, initial_properties=None):
    import unreal

    properties = {} if initial_properties is None else initial_properties
    if not isinstance(properties, dict):
        raise TypeError("Initial asset properties must be an object")
    encoded_properties = json.dumps(properties, allow_nan=False)
    if unreal.EditorAssetLibrary.does_asset_exist(asset_path):
        existing = unreal.EditorAssetLibrary.load_asset(asset_path)
        expected = unreal.load_class(None, class_path)
        matches = (existing is not None and expected is not None
                   and existing.get_class().get_path_name() == expected.get_path_name())
        return json.dumps({
            "ok": bool(matches and not properties),
            "status": ("already_exists" if matches and not properties else
                       "existing_asset_requires_explicit_edit" if matches else "existing_asset_class_mismatch"),
            "asset_path": asset_path, "created": False, "saved": False,
            "error": "" if matches and not properties else "Existing assets are preserved; use an explicit property-edit operation.",
        }, indent=2)
    if not hasattr(unreal, "AIStudioBridgeLibrary"):
        return json.dumps({"ok": False, "status": "AIStudioBridgeLibrary_unavailable"}, indent=2)
    return unreal.AIStudioBridgeLibrary.create_known_asset_by_class_path(
        asset_path,
        class_path,
        encoded_properties,
    )


def inspect_reflected(asset_path, property_names=None):
    import unreal

    if not hasattr(unreal, "AIStudioBridgeLibrary"):
        return json.dumps({"ok": False, "status": "AIStudioBridgeLibrary_unavailable"}, indent=2)
    raw = unreal.AIStudioBridgeLibrary.inspect_reflected_asset(asset_path, property_names or [])
    payload = json.loads(raw)
    if payload.get("ok") is not True:
        return raw
    for row in payload.get("properties", []):
        row.pop("typed_value", None)
        decoded = _reflection_scalar(row.get("type"), row.get("value"))
        if decoded is not None:
            row["typed_value"] = decoded
    return json.dumps(payload)


def _reflection_scalar(kind, text):
    """Preserve Unreal export text and expose only unambiguous scalar observations."""
    import math
    import re

    if not isinstance(text, str):
        return None
    if kind == "bool":
        return {"true": True, "false": False}.get(text.casefold())
    if kind in ("FString", "FName"):
        return text
    if kind in ("float", "double") and re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?", text):
        value = float(text)
        return value if math.isfinite(value) else None
    if isinstance(kind, str) and re.fullmatch(r"u?int(?:8|16|32|64)", kind) and re.fullmatch(r"-?\d{1,20}", text):
        return int(text)
    return None


def set_reflected_property(asset_path, property_name, value, save=True):
    import unreal

    if not hasattr(unreal, "AIStudioBridgeLibrary"):
        return json.dumps({"ok": False, "status": "AIStudioBridgeLibrary_unavailable"}, indent=2)
    if type(save) is not bool:
        raise ValueError('save must be a boolean')
    arguments = (asset_path, property_name, json.dumps(value))
    if save:
        return unreal.AIStudioBridgeLibrary.set_reflected_asset_property(*arguments)
    try:
        return unreal.AIStudioBridgeLibrary.set_reflected_asset_property(*arguments, False)
    except TypeError:
        return json.dumps({'ok':False,'status':'bridge_update_required','saved':False,
            'error':'The installed bridge does not support unsaved reflected edits. No native setter was invoked.'})


def array_add_object_reference(asset_path, property_name, object_path):
    import unreal

    if not hasattr(unreal, "AIStudioBridgeLibrary"):
        return json.dumps({"ok": False, "status": "AIStudioBridgeLibrary_unavailable"}, indent=2)
    return unreal.AIStudioBridgeLibrary.add_object_reference_to_reflected_array(
        asset_path,
        property_name,
        object_path,
    )


def array_remove_object_reference(asset_path, property_name, object_path):
    import unreal

    if not hasattr(unreal, "AIStudioBridgeLibrary"):
        return json.dumps({"ok": False, "status": "AIStudioBridgeLibrary_unavailable"}, indent=2)
    return unreal.AIStudioBridgeLibrary.remove_object_reference_from_reflected_array(
        asset_path,
        property_name,
        object_path,
    )
