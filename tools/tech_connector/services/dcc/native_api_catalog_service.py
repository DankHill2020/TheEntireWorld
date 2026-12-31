"""Read-only discovery of Python APIs from an already connected DCC host."""

from __future__ import annotations

import ast
import json
import math
import textwrap
from typing import Any


NATIVE_API_ROOTS: dict[str, tuple[str, ...]] = {
    "3dsmax": ("pymxs",),
    "maya": ("maya.cmds", "maya.api.OpenMaya", "maya.api.OpenMayaAnim", "maya.api.OpenMayaUI",
             "maya.mel", "maya.OpenMaya", "maya.OpenMayaAnim", "maya.OpenMayaUI", "maya.OpenMayaRender", "maya.OpenMayaMPx"),
    "unreal": ("unreal",),
    "blender": ("bpy", "bmesh", "mathutils", "bpy_extras", "aud", "bl_math", "blf",
                "freestyle", "gpu", "gpu_extras", "idprop", "imbuf"),
    "houdini": ("hou",),
    "motionbuilder": ("pyfbsdk",),
    "substance_painter": ("substance_painter",),
    "gimp": ("gi.repository.Gimp", "gi.repository.Gegl", "gi.repository.GLib", "gi.repository.Gio"),
}


# One small, host-neutral object lookup starts native composition without a
# model spending a round trip discovering that the typed catalog is incomplete.
# These are inspected, never invoked, during planning.
NATIVE_API_ENTRY_POINTS: dict[str, tuple[str, ...]] = {
    "blender": ("bpy.data.objects.get", "bpy.types.bpy_prop_collection.find"),
    "maya": ("maya.cmds.ls",),
    "unreal": ("unreal.find_object", "unreal.Object.call_method", "unreal.load_asset", "unreal.get_editor_subsystem"),
    "houdini": ("hou.node",),
    "motionbuilder": ("pyfbsdk.FBSystem",),
    "3dsmax": ("pymxs.runtime.getNodeByName",),
    "substance_painter": ("substance_painter.project.is_open",),
    "gimp": ("gi.repository.Gimp.get_images",),
}


def trusted_native_observation(step: dict[str, Any]) -> bool:
    """A model's read_only label alone cannot authorize automatic replay."""
    if step.get("action") in {"get","check"}:
        return True
    if step.get("action") != "call" or not step.get("read_only"):
        return False
    path = str(step.get("path") or "")
    parts = path.split(".")
    if len(parts) == 4 and parts[:2] == ["bpy","data"] and parts[-1] == "get":
        return True
    if path in {"maya.cmds.objExists", "maya.cmds.getAttr", "maya.cmds.nodeType",
                "maya.cmds.ls", "maya.cmds.listConnections", "maya.cmds.listRelatives", "maya.cmds.listAttr"}:
        return True
    if path in {"maya.cmds.xform", "maya.cmds.keyframe", "maya.cmds.skinCluster", "maya.cmds.skinPercent"}:
        kwargs = step.get("kwargs") or {}
        # Only a literal query flag is evidence. A model-authored read_only
        # label, a reference or a truthy string cannot classify an edit as safe.
        return kwargs.get("query", kwargs.get("q")) is True
    return path in {"bpy.context.evaluated_depsgraph_get", "unreal.load_asset", "unreal.load_class",
                    "unreal.find_object", "unreal.EditorAssetLibrary.load_asset", "unreal.EditorAssetLibrary.does_asset_exist"}


def _native_field(step):
    """Use the same target and member grammar as the host interpreter."""
    target = ("ref", step["target_ref"]) if "target_ref" in step else ("path", step["path"])
    segments = (native_member_segments(step["member_path"]) if "member_path" in step
                else [["attribute", step["member"]]])
    return target, tuple(map(tuple, segments))


def _native_factory_name(step):
    """Known Blender constructors. A returned object alone cannot prove creation."""
    parts = step.get("path", "").split(".")
    if step["action"] == "call":
        if len(parts) != 4 or parts[:2] != ["bpy", "data"] or parts[-1] != "new":
            return None
    elif step["action"] == "call_method":
        member = step.get("member") or step.get("member_path", "").rsplit(".", 1)[-1]
        if member == "copy":
            return ""  # A copy must have a distinct native identity and a checked name.
        if member != "new":
            return None
    else:
        return None
    args = step.get("args") or []
    name = args[0] if args else (step.get("kwargs") or {}).get("name")
    return name if isinstance(name, str) and name else None


def has_native_readback(steps: list[dict[str, Any]]) -> bool:
    """Require an observation of every final value and each overwritten intermediate value."""
    from ..task_graph import same_value

    reads = {}
    assignments = {}
    factories = {}
    observed = set()
    final = set()
    creations = set()
    checked = False
    for step in steps:
        if not trusted_native_observation(step):
            if step["action"] == "set":
                field, wanted = _native_field(step), step["value"]
            elif step["action"] == "call" and step.get("path") == "maya.cmds.setAttr":
                args = step.get("args") or []
                if (len(args) < 2 or not isinstance(args[0], str)
                        or set(step.get("kwargs") or {}) - {"type", "typ"}):
                    return False
                field = ("maya.cmds.getAttr", args[0])
                wanted = args[1] if len(args) == 2 else args[1:]
            else:
                name = _native_factory_name(step)
                if (name is None or not step.get("id")
                        or not any(item.get("path", "").split(".")[0] == "bpy" for item in steps)):
                    return False
                factories[step["id"]] = name
                field = None
            if field is not None:
                if field in assignments and field not in observed and not same_value(assignments[field], wanted):
                    return False
                assignments[field] = wanted
                observed.discard(field)
            # A read before any later mutation cannot attest final state.
            reads.clear()
            final.clear()
            creations.clear()
            checked = False
            continue

        expect = step.get("expect")
        if step["action"] == "check":
            value = step["value"]
            read = reads.get(value.get("$ref")) if isinstance(value, dict) else None
            if not read or value == expect.get("value"):
                continue
        else:
            read = step
            if step.get("id"):
                reads[step["id"]] = step
            if not expect:
                continue
        checked = True
        if read["action"] == "get":
            field = _native_field(read)
            target = read.get("target_ref")
            if (target in factories and field[1] == (("attribute", "name"),)
                    and expect["op"] == "equals" and isinstance(expect["value"], str)
                    and expect["value"] and expect["value"] == (
                        assignments.get(field) or factories[target] or expect["value"])):
                creations.add(target)
        elif read.get("path") == "maya.cmds.getAttr" and len(read.get("args") or []) == 1:
            attribute = read["args"][0]
            if not isinstance(attribute, str) or read.get("kwargs"):
                continue
            field = (read["path"], attribute)
        else:
            continue
        if field in assignments:
            wanted = assignments[field]
            if ((expect["op"] in {"equals", "approx"} and same_value(expect["value"], wanted))
                    or (expect["op"] == "is_none" and wanted is None)):
                observed.add(field)
                final.add(field)
    return checked and assignments.keys() <= final and factories.keys() <= creations


def _native_step_digest(steps):
    """Bind the receipt to the validated instructions, including targets and assertions."""
    import hashlib
    payload = json.dumps(steps, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_native_namespace(host: str, namespace: str = "") -> str:
    roots = NATIVE_API_ROOTS.get(str(host or "").strip().lower())
    if not roots:
        raise ValueError(f"Live Python API discovery is not configured for {host or '<empty>'}.")
    target = str(namespace or roots[0]).strip()
    if not all(part.isidentifier() for part in target.split(".")):
        raise ValueError("The native API namespace must be a dotted Python identifier.")
    if not any(target == root or target.startswith(root + ".") for root in roots):
        raise ValueError(f"{target} is outside the supported {host} API roots: {', '.join(roots)}")
    return target


def native_catalog_source(namespace: str, *, limit: int = 0) -> str:
    """Build a host-side introspection script without interpolating executable input."""
    maximum = max(0, int(limit))
    return f'''
import importlib, json
_tc_parts = {namespace!r}.split(".")
_tc_target = None
for _tc_split in range(len(_tc_parts), 0, -1):
    _tc_module_name = ".".join(_tc_parts[:_tc_split])
    try:
        _tc_target = importlib.import_module(_tc_module_name)
    except ModuleNotFoundError as _tc_exc:
        if _tc_exc.name != _tc_module_name and not _tc_module_name.startswith(_tc_exc.name + "."):
            raise
        continue
    for _tc_part in _tc_parts[_tc_split:]:
        _tc_target = getattr(_tc_target, _tc_part)
    break
if _tc_target is None:
    raise ModuleNotFoundError({namespace!r})
_tc_members = []
for _tc_name in dir(_tc_target):
    if _tc_name.startswith("_"):
        continue
    try:
        _tc_member = getattr(_tc_target, _tc_name)
    except Exception:
        continue
    _tc_kind = (
        "class" if isinstance(_tc_member, type) else
        "callable" if callable(_tc_member) else
        "module" if hasattr(_tc_member, "__spec__") else
        "property_or_value"
    )
    _tc_members.append({{"name": _tc_name, "path": {namespace!r} + "." + _tc_name,
                        "kind": _tc_kind, "callable": callable(_tc_member)}})
_tc_members.sort(key=lambda _tc_item: _tc_item["name"].casefold())
print(json.dumps({{"schema": "tech_connector.native_api_catalog.v1", "ok": True, "namespace": {namespace!r},
                  "total": len(_tc_members), "members": _tc_members[:{maximum}] if {maximum} else _tc_members}}))
'''


def native_member_segments(path: str) -> list[list[Any]]:
    """Compile a public literal property path; never evaluate supplied code."""
    if not isinstance(path, str) or not path or len(path) > 1024:
        raise ValueError("A member_path needs 1 to 1024 characters.")
    try:
        node = ast.parse("root" + ("" if path.startswith("[") else ".") + path, mode="eval").body
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise ValueError("Use a literal public member_path, without calls or expressions.") from exc
    segments = []
    while not isinstance(node, ast.Name):
        if isinstance(node, ast.Attribute) and node.attr.isidentifier() and not node.attr.startswith("_"):
            segments.append(["attribute", node.attr])
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            key = node.slice.value
            if type(key) not in (str, int) or (isinstance(key, str) and len(key) > 512) or (
                    type(key) is int and not 0 <= key <= 1_000_000):
                raise ValueError("Collection keys must be literal names or non-negative bounded indices.")
            segments.append(["item", key])
        else:
            raise ValueError("Use only public attributes and literal collection keys in member_path.")
        if len(segments) > 16:
            raise ValueError("A member_path supports at most 16 property/collection segments.")
        node = node.value
    if node.id != "root" or not segments:
        raise ValueError("A member_path must identify a property relative to its native target.")
    return list(reversed(segments))


def validate_native_transaction(host: str, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate the whole plan, including nested references, before host mutation."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= 100:
        raise ValueError("A transaction needs 1 to 100 steps.")
    seen: set[str] = set()
    rollback_count = 0
    checks = {"equals", "not_equals", "is_none", "not_none", "truthy", "falsy", "contains", "length", "approx"}

    def references(value: Any, available: set[str]) -> None:
        if isinstance(value, dict):
            if "$tuple" in value:
                if set(value) != {"$tuple"} or not isinstance(value["$tuple"], list):
                    raise ValueError("A $tuple must contain exactly one array value.")
                references(value["$tuple"], available)
            elif "$ref" in value:
                if set(value) != {"$ref"} or not isinstance(value["$ref"], str) or value["$ref"] not in available:
                    raise ValueError("Step references an unavailable earlier result or malformed $ref.")
            else:
                for child in value.values():
                    references(child, available)
        elif isinstance(value, list):
            for child in value:
                references(child, available)

    def normalize(raw: Any, available: set[str], *, recovery: bool = False) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise ValueError("Each transaction step must be an object.")
        step = dict(raw)
        # Only this validator can supply the interpreter's compiled path.
        step.pop("_member_segments", None)
        action = step.get("action")
        if action not in {"call", "call_method", "get", "set", "check"}:
            raise ValueError(f"Unsupported transaction action {action!r}.")
        if recovery and ("rollback" in step or "id" in step):
            raise ValueError("Recovery steps cannot declare ids or nested rollback steps.")
        if action == "check":
            if "value" not in step or "expect" not in step:
                raise ValueError("A check needs value and expect.")
            if "path" in step or "target_ref" in step:
                raise ValueError("A check uses value, not a host target.")
        elif "target_ref" in step:
            if step["target_ref"] not in available:
                raise ValueError("Step references an unavailable earlier result: target_ref={!r} must name an id from an earlier step, not a scene object name. Earlier ids: {}".format(
                    step['target_ref'], ', '.join(sorted(available))[:200] or '(none)'))
            step.pop("path", None)
        else:
            step["path"] = validate_native_namespace(host, str(step.get("path") or ""))
        if action in {"call_method", "get", "set"}:
            if "member_path" in step:
                if "member" in step:
                    raise ValueError("Choose member or member_path, not both.")
                step["_member_segments"] = native_member_segments(step["member_path"])
                if action == "call_method" and step["_member_segments"][-1][0] != "attribute":
                    raise ValueError("call_method needs a public method attribute.")
            else:
                member = step.get("member", "")
                if not isinstance(member, str) or not member.isidentifier() or member.startswith("_"):
                    raise ValueError("Step has an invalid public member.")
        elif "member_path" in step:
            raise ValueError("member_path applies only to get, set and call_method.")
        if "args" in step and not isinstance(step["args"], list):
            raise ValueError("Step args must be an array.")
        if "kwargs" in step and not isinstance(step["kwargs"], dict):
            raise ValueError("Step kwargs must be an object.")
        if "read_only" in step and not isinstance(step["read_only"], bool):
            raise ValueError("Step read_only must be a boolean (recovery evidence, not a permission bypass).")
        if action == "set" and "value" not in step:
            raise ValueError("A set needs a value, including an explicit null when intended.")
        for field in ("args", "kwargs", "value"):
            if field in step:
                references(step[field], available)
        if "expect" in step:
            expect = step["expect"]
            if not isinstance(expect, dict) or expect.get("op") not in checks:
                raise ValueError("Unknown postcondition operator.")
            if expect["op"] in {"equals", "not_equals", "contains", "length", "approx"} and "value" not in expect:
                raise ValueError("Postcondition needs an expected value.")
            if expect["op"] == "approx":
                tolerance = expect.get("tolerance", 1e-6)
                if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or not math.isfinite(tolerance) or tolerance < 0:
                    raise ValueError("Approximate checks need a finite non-negative tolerance.")
            references(expect, available)
        step["_trusted_observation"] = trusted_native_observation(step)
        return step

    normalized = []
    for position, raw in enumerate(steps, start=1):
        try:
            step = normalize(raw, seen)
            step_id = step.get("id", "")
            if not isinstance(step_id, str) or (step_id and (not step_id.isidentifier() or step_id in seen)):
                raise ValueError("Invalid or duplicate step id.")
            recovery = step.get("rollback", [])
            if not isinstance(recovery, list):
                raise ValueError("Rollback must be an array of recovery steps.")
            rollback_count += len(recovery)
            if rollback_count > 100:
                raise ValueError("A transaction supports at most 100 recovery steps.")
            recovery_refs = seen | ({step_id} if step_id else set())
            step["rollback"] = [normalize(item, recovery_refs, recovery=True) for item in recovery]
            normalized.append(step)
            if step_id:
                seen.add(step_id)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Step {position}: {exc}") from exc
    # Reject non-JSON values and NaN before any host command runs.
    json.dumps(normalized, allow_nan=False)
    return normalized


_NATIVE_PROPERTY_SNAPSHOT_SOURCE = r'''
class _tc_UnsupportedSnapshot(TypeError):
    pass

_tc_snapshot_budget = [65536]
_tc_snapshot_infos = []
_tc_bpy_cache = []
_tc_original_properties = {}
_tc_created_native_owners = set()
_tc_factory_receipts = set()
_tc_ref_snapshot_anchors = {}
_tc_mutation_started = False

def _tc_blender_struct(_tc_item):
    if not hasattr(_tc_item, "bl_rna"):
        return None
    if not _tc_bpy_cache:
        try:
            import bpy
        except ImportError:
            _tc_bpy_cache.append(None)
        else:
            _tc_bpy_cache.append(bpy)
    _tc_bpy = _tc_bpy_cache[0]
    _tc_base = getattr(getattr(_tc_bpy, "types", None), "bpy_struct", None)
    return _tc_bpy if isinstance(_tc_base, type) and isinstance(_tc_item, _tc_base) else None

def _tc_math_value_kind(_tc_item):
    _tc_name = type(_tc_item).__name__
    if _tc_name not in ("Matrix", "Vector", "Euler", "Quaternion", "Color"):
        return None
    try:
        import mathutils
    except ImportError:
        return None
    return _tc_name if type(_tc_item) is getattr(mathutils, _tc_name, None) else None

def _tc_owner_identity(_tc_owner):
    if _tc_blender_struct(_tc_owner):
        _tc_id = getattr(_tc_owner, "id_data", None)
        return ("blender", type(_tc_owner).__name__, _tc_owner.as_pointer(), getattr(_tc_id, "session_uid", None))
    return ("python", id(_tc_owner))

def _tc_created_owner(_tc_owner):
    if _tc_owner_identity(_tc_owner) in _tc_created_native_owners:
        return True
    if _tc_blender_struct(_tc_owner):
        for _tc_relative in (getattr(_tc_owner, "id_data", None), getattr(_tc_owner, "node", None)):
            if _tc_relative is not None and _tc_owner_identity(_tc_relative) in _tc_created_native_owners:
                return True
    return False

def _tc_mark_native_creation(_tc_step, _tc_target_value, _tc_owner, _tc_key, _tc_result):
    _tc_bpy = _tc_blender_struct(_tc_result)
    if not _tc_bpy:
        return
    _tc_path = _tc_step.get("path", "").split(".")
    _tc_factory = _tc_step["action"] == "call" and len(_tc_path) == 4 and _tc_path[:2] == ["bpy", "data"] and _tc_path[-1] == "new"
    if _tc_step["action"] == "call_method" and _tc_key == "new":
        _tc_collection = getattr(_tc_bpy.types, "bpy_prop_collection", None)
        _tc_factory = isinstance(_tc_collection, type) and isinstance(_tc_owner, _tc_collection)
    if _tc_step["action"] == "call_method" and _tc_key == "copy" and isinstance(_tc_owner, _tc_bpy.types.ID):
        _tc_factory = _tc_owner_identity(_tc_result) != _tc_owner_identity(_tc_owner)
    if _tc_factory:
        _tc_created_native_owners.add(_tc_owner_identity(_tc_result))
        if _tc_step.get("id"):
            _tc_factory_receipts.add(_tc_step["id"])

def _tc_array_snapshot_anchor(_tc_owner, _tc_kind, _tc_key):
    if _tc_kind != "attribute" or not _tc_blender_struct(_tc_owner):
        return None
    _tc_property = _tc_owner.bl_rna.properties.get(_tc_key)
    return (_tc_owner, _tc_kind, _tc_key) if _tc_property is not None and getattr(_tc_property, "is_array", False) else None

def _tc_snapshot_value(_tc_item, _tc_depth=0, _tc_sequence=False):
    _tc_snapshot_budget[0] -= 1
    if _tc_depth > 8 or _tc_snapshot_budget[0] < 0:
        raise ValueError("Automatic property snapshots exceed eight levels or 65536 components")
    if _tc_item is None or isinstance(_tc_item, (bool, int, float, str)):
        return _tc_item
    _tc_math = _tc_math_value_kind(_tc_item)
    if _tc_math:
        _tc_size = sum(len(_tc_row) for _tc_row in _tc_item) if _tc_math == "Matrix" else len(_tc_item)
        _tc_snapshot_budget[0] -= _tc_size
        if _tc_snapshot_budget[0] < 0:
            raise ValueError("Automatic property snapshots exceed 65536 components")
        # Only authenticated value types may invoke copy(). ID.copy() creates
        # another scene datablock and is never a property-value snapshot.
        return _tc_item.copy()
    if _tc_blender_struct(_tc_item):
        return _tc_item
    _tc_id_group = False
    if type(_tc_item).__name__ in ("IDPropertyGroup", "IDPropertyArray"):
        try:
            import idprop.types
        except ImportError:
            pass
        else:
            _tc_id_group = type(_tc_item) is idprop.types.IDPropertyGroup
            _tc_sequence = _tc_sequence or type(_tc_item) is idprop.types.IDPropertyArray
    if type(_tc_item) is dict or _tc_id_group:
        if len(_tc_item) > _tc_snapshot_budget[0]:
            raise ValueError("Automatic property snapshots exceed 65536 components")
        return {_tc_key: _tc_snapshot_value(_tc_child, _tc_depth + 1) for _tc_key, _tc_child in _tc_item.items()}
    if type(_tc_item) in (list, tuple) or _tc_sequence:
        if len(_tc_item) > _tc_snapshot_budget[0]:
            raise ValueError("Automatic property snapshots exceed 65536 components")
        _tc_values = [_tc_snapshot_value(_tc_child, _tc_depth + 1) for _tc_child in _tc_item]
        return tuple(_tc_values) if isinstance(_tc_item, tuple) else _tc_values
    raise _tc_UnsupportedSnapshot("No safe automatic value snapshot for " + type(_tc_item).__name__ + "; provide explicit compensation or a reviewed native script")

def _tc_snapshot_field(_tc_owner, _tc_kind, _tc_key):
    _tc_value_before = _tc_read_member(_tc_owner, _tc_kind, _tc_key)
    _tc_bpy = _tc_blender_struct(_tc_owner)
    if _tc_bpy and _tc_kind == "attribute":
        _tc_property = _tc_owner.bl_rna.properties.get(_tc_key)
        if _tc_property is not None and _tc_property.type == "POINTER":
            return _tc_value_before
        if _tc_property is not None and getattr(_tc_property, "is_array", False):
            return _tc_snapshot_value(_tc_value_before, _tc_sequence=True)
    return _tc_snapshot_value(_tc_value_before)

def _tc_snapshot_equal(_tc_actual, _tc_expected):
    if isinstance(_tc_expected, (bool, int, float, str)) and type(_tc_actual) is not type(_tc_expected):
        return False
    if isinstance(_tc_actual, float) and isinstance(_tc_expected, float):
        return _tc_actual == _tc_expected and (_tc_expected != 0 or math.copysign(1, _tc_actual) == math.copysign(1, _tc_expected))
    _tc_math = _tc_math_value_kind(_tc_expected)
    if isinstance(_tc_expected, (list, tuple)) or _tc_math:
        if isinstance(_tc_actual, (str, dict)):
            return False
        try:
            if _tc_math == "Euler" and getattr(_tc_actual, "order", None) != _tc_expected.order:
                return False
            return len(_tc_actual) == len(_tc_expected) and all(_tc_snapshot_equal(a, b) for a, b in zip(_tc_actual, _tc_expected))
        except TypeError:
            return False
    if isinstance(_tc_expected, dict):
        try:
            return len(_tc_actual) == len(_tc_expected) and all(_tc_key in _tc_actual and _tc_snapshot_equal(_tc_actual[_tc_key], _tc_child) for _tc_key, _tc_child in _tc_expected.items())
        except TypeError:
            return False
    return bool(_tc_actual == _tc_expected)

def _tc_property_snapshot(_tc_owner, _tc_kind, _tc_key):
    _tc_previous = _tc_snapshot_field(_tc_owner, _tc_kind, _tc_key)
    _tc_fields = []
    _tc_scope = "recorded_property"
    _tc_bpy = _tc_blender_struct(_tc_owner)
    if _tc_bpy and _tc_kind == "attribute":
        if isinstance(_tc_owner, _tc_bpy.types.ChildOfConstraint):
            _tc_fields = ["inverse_matrix", "set_inverse_pending"]
            _tc_scope = "blender_child_of_coupled_state"
        elif isinstance(_tc_owner, (_tc_bpy.types.Object, _tc_bpy.types.PoseBone)) and _tc_key in {
                "parent", "parent_type", "parent_bone", "location", "scale", "rotation_mode",
                "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "delta_location",
                "delta_scale", "delta_rotation_euler", "delta_rotation_quaternion", "matrix_world",
                "matrix_local", "matrix_basis", "matrix", "matrix_parent_inverse"}:
            _tc_fields = ["parent", "parent_type", "parent_bone", "matrix_parent_inverse"] if isinstance(_tc_owner, _tc_bpy.types.Object) else []
            _tc_fields += ["rotation_mode", "location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale"]
            if isinstance(_tc_owner, _tc_bpy.types.Object):
                _tc_fields += ["delta_location", "delta_rotation_euler", "delta_rotation_quaternion", "delta_scale"]
            _tc_scope = "blender_transform_coupled_state"
    _tc_coupled = [(_tc_field, _tc_previous if _tc_kind == "attribute" and _tc_field == _tc_key else _tc_snapshot_field(_tc_owner, "attribute", _tc_field)) for _tc_field in _tc_fields]
    return (_tc_owner, _tc_kind, _tc_key, _tc_previous, _tc_coupled, _tc_scope)

def _tc_record_original_properties(_tc_snapshot):
    _tc_owner, _tc_kind, _tc_key, _tc_previous, _tc_coupled, _tc_scope = _tc_snapshot
    _tc_fields = [(_tc_kind, _tc_key, _tc_previous)] + [("attribute", _tc_field, _tc_value) for _tc_field, _tc_value in _tc_coupled]
    _tc_identity = _tc_owner_identity(_tc_owner)
    _tc_new = _tc_created_owner(_tc_owner)
    for _tc_field_kind, _tc_field, _tc_value in _tc_fields:
        _tc_original_properties.setdefault((_tc_identity, _tc_field_kind, _tc_field), (_tc_owner, _tc_field_kind, _tc_field, _tc_value, _tc_new))

def _tc_verify_original_properties():
    _tc_result = {"checked_fields": 0, "passed_fields": 0, "removed_created_fields": 0, "error_count": 0, "errors": []}
    for _tc_owner, _tc_kind, _tc_key, _tc_value_before, _tc_new in _tc_original_properties.values():
        try:
            _tc_actual = _tc_read_member(_tc_owner, _tc_kind, _tc_key)
            if not _tc_snapshot_equal(_tc_actual, _tc_value_before):
                raise RuntimeError("Final property state differs from the earliest snapshot")
        except ReferenceError as _tc_error:
            if _tc_new:
                _tc_result["removed_created_fields"] += 1
                continue
            _tc_result["error_count"] += 1
            if len(_tc_result["errors"]) < 16:
                _tc_result["errors"].append({"member": str(_tc_key), "error": str(_tc_error)[:512]})
        except Exception as _tc_error:
            _tc_result["error_count"] += 1
            if len(_tc_result["errors"]) < 16:
                _tc_result["errors"].append({"member": str(_tc_key), "error": str(_tc_error)[:512]})
        else:
            _tc_result["passed_fields"] += 1
        _tc_result["checked_fields"] += 1
    return _tc_result

def _tc_restore_property(_tc_snapshot):
    _tc_owner, _tc_kind, _tc_key, _tc_previous, _tc_coupled, _tc_scope = _tc_snapshot
    if _tc_kind != "attribute" or _tc_key not in {_tc_field for _tc_field, _ in _tc_coupled}:
        if not _tc_snapshot_equal(_tc_read_member(_tc_owner, _tc_kind, _tc_key), _tc_previous):
            _tc_write_member(_tc_owner, _tc_kind, _tc_key, _tc_previous)
    for _tc_field, _tc_value_before in _tc_coupled:
        if not _tc_snapshot_equal(getattr(_tc_owner, _tc_field), _tc_value_before):
            _tc_write_member(_tc_owner, "attribute", _tc_field, _tc_value_before)
    if not _tc_snapshot_equal(_tc_read_member(_tc_owner, _tc_kind, _tc_key), _tc_previous):
        raise RuntimeError("Property restoration did not match its value/reference snapshot")
    for _tc_field, _tc_value_before in _tc_coupled:
        if not _tc_snapshot_equal(getattr(_tc_owner, _tc_field), _tc_value_before):
            raise RuntimeError("Coupled property restoration did not match snapshot: " + _tc_field)
'''


def native_transaction_source(transaction: dict[str, Any]) -> str:
    """Build a fixed host-side interpreter for a validated structured transaction."""
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import HOST_FAILURE_STATUSES

    encoded = json.dumps(transaction, separators=(",", ":"), ensure_ascii=True)
    has_readback = has_native_readback(transaction["steps"])
    factories = {step["id"]: _native_factory_name(step) for step in transaction["steps"]
                 if step.get("id") and _native_factory_name(step) is not None} if has_readback else {}
    source = f'''
import hashlib, importlib, json, math, reprlib, time
_tc_factories = {factories!r}
_tc_plan = json.loads({encoded!r})
_tc_refs = {{}}
_tc_recovery = []
_tc_started = time.perf_counter()
def _tc_resolve_path(_tc_path):
    _tc_parts = _tc_path.split(".")
    _tc_target = None
    for _tc_split in range(len(_tc_parts), 0, -1):
        _tc_module_name = ".".join(_tc_parts[:_tc_split])
        try:
            _tc_target = importlib.import_module(_tc_module_name)
        except ModuleNotFoundError as _tc_exc:
            if _tc_exc.name != _tc_module_name and not _tc_module_name.startswith(_tc_exc.name + "."):
                raise
            continue
        for _tc_part in _tc_parts[_tc_split:]:
            _tc_target = getattr(_tc_target, _tc_part)
        return _tc_target
    raise ModuleNotFoundError(_tc_path)
def _tc_value(_tc_item):
    if isinstance(_tc_item, dict) and set(_tc_item) == {{"$ref"}}:
        return _tc_refs[_tc_item["$ref"]]
    if isinstance(_tc_item, dict) and set(_tc_item) == {{"$tuple"}}:
        return tuple(_tc_value(_tc_child) for _tc_child in _tc_item["$tuple"])
    if isinstance(_tc_item, list):
        return [_tc_value(_tc_child) for _tc_child in _tc_item]
    if isinstance(_tc_item, dict):
        return {{_tc_key: _tc_value(_tc_child) for _tc_key, _tc_child in _tc_item.items()}}
    return _tc_item
def _tc_target(_tc_step):
    if "target_ref" in _tc_step:
        return _tc_refs[_tc_step["target_ref"]]
    return _tc_resolve_path(_tc_step["path"])

def _tc_member(_tc_target_value, _tc_step):
    _tc_segments = _tc_step.get("_member_segments") or [["attribute", _tc_step["member"]]]
    _tc_anchor = _tc_ref_snapshot_anchors.get(_tc_step.get("target_ref"))
    for _tc_kind, _tc_key in _tc_segments[:-1]:
        _tc_anchor = _tc_array_snapshot_anchor(_tc_target_value, _tc_kind, _tc_key) or _tc_anchor
        _tc_target_value = getattr(_tc_target_value, _tc_key) if _tc_kind == "attribute" else _tc_target_value[_tc_key]
    _tc_anchor = _tc_array_snapshot_anchor(_tc_target_value, *_tc_segments[-1]) or _tc_anchor
    return _tc_target_value, _tc_segments[-1][0], _tc_segments[-1][1], _tc_anchor

def _tc_read_member(_tc_owner, _tc_kind, _tc_key):
    return getattr(_tc_owner, _tc_key) if _tc_kind == "attribute" else _tc_owner[_tc_key]

def _tc_is_matrix(_tc_item):
    if type(_tc_item).__name__ != "Matrix":
        return False
    try:
        from mathutils import Matrix
    except ImportError:
        return False
    return isinstance(_tc_item, Matrix)

def _tc_write_member(_tc_owner, _tc_kind, _tc_key, _tc_new):
    if isinstance(_tc_new, list) and _tc_is_matrix(_tc_read_member(_tc_owner, _tc_kind, _tc_key)):
        # Blender RNA array assignment interprets nested lists column-first;
        # a native Matrix constructor keeps the reviewed row-major contract.
        from mathutils import Matrix
        _tc_new = Matrix(_tc_new)
    if _tc_kind == "attribute":
        setattr(_tc_owner, _tc_key, _tc_new)
    else:
        _tc_owner[_tc_key] = _tc_new
def _tc_summary(_tc_value, _tc_depth=0, _tc_budget=None):
    if _tc_budget is None:
        _tc_budget = [128, 8192]
    _tc_budget[0] -= 1
    if _tc_budget[0] < 0 or _tc_budget[1] <= 0:
        return "[readback budget exhausted]"
    if _tc_value is None or isinstance(_tc_value, (bool, int)):
        return _tc_value
    if isinstance(_tc_value, float):
        return _tc_value if math.isfinite(_tc_value) else str(_tc_value)
    if isinstance(_tc_value, str):
        _tc_limit = min(2048, _tc_budget[1])
        _tc_budget[1] -= min(len(_tc_value), _tc_limit)
        return _tc_value if len(_tc_value) <= _tc_limit else _tc_value[:_tc_limit] + "... [truncated]"
    if _tc_depth < 4 and isinstance(_tc_value, (list, tuple)):
        _tc_items = []
        for _tc_child in _tc_value[:32]:
            if _tc_budget[0] <= 0 or _tc_budget[1] <= 0:
                break
            _tc_items.append(_tc_summary(_tc_child, _tc_depth + 1, _tc_budget))
        return _tc_items if len(_tc_value) == len(_tc_items) else {{"items": _tc_items, "total": len(_tc_value), "truncated": True}}
    if _tc_depth < 3 and _tc_is_matrix(_tc_value):
        return _tc_summary([list(_tc_row) for _tc_row in _tc_value], _tc_depth, _tc_budget)
    if _tc_depth < 4 and isinstance(_tc_value, dict):
        _tc_items = {{}}
        for _tc_index, (_tc_key, _tc_child) in enumerate(_tc_value.items()):
            if _tc_index == 32 or _tc_budget[0] <= 0 or _tc_budget[1] <= 0:
                break
            _tc_items[str(_tc_key)[:256]] = _tc_summary(_tc_child, _tc_depth + 1, _tc_budget)
        return _tc_items if len(_tc_value) == len(_tc_items) else {{"items": _tc_items, "total": len(_tc_value), "truncated": True}}
    _tc_description = {{"type": type(_tc_value).__name__, "repr": reprlib.repr(_tc_value)}}
    try:
        _tc_description["length"] = len(_tc_value)
    except TypeError:
        pass
    return _tc_description

def _tc_complete(_tc_raw, _tc_serial):
    if isinstance(_tc_raw, (tuple, list)):
        return (isinstance(_tc_serial, list) and len(_tc_raw) == len(_tc_serial)
                and all(_tc_complete(a, b) for a, b in zip(_tc_raw, _tc_serial)))
    if isinstance(_tc_raw, dict):
        return (isinstance(_tc_serial, dict) and len(_tc_raw) == len(_tc_serial)
                and all(k in _tc_serial and _tc_complete(v, _tc_serial[k]) for k, v in _tc_raw.items()))
    return type(_tc_raw) is type(_tc_serial) and _tc_raw == _tc_serial


def _tc_observation(_tc_result):
    # Metadata is outside readback. A dictionary belonging to the user may
    # itself contain keys such as "type", "repr" or "truncated".
    if _tc_math_value_kind(_tc_result) in ("Vector", "Euler", "Quaternion", "Color"):
        _tc_result = list(_tc_result)
    _tc_serial = _tc_summary(_tc_result)
    if isinstance(_tc_result, str) and _tc_result != _tc_serial:
        return {{"readback": _tc_serial, "readback_kind": "long_text",
                "text_length": len(_tc_result),
                "text_sha256": hashlib.sha256(_tc_result.encode("utf-8")).hexdigest()}}
    if _tc_is_matrix(_tc_result):
        _tc_result = [list(_tc_row) for _tc_row in _tc_result]
    if not isinstance(_tc_result, (dict, list, tuple, str, float, int, type(None))):
        return {{"readback": _tc_serial, "readback_kind": "native_object"}}
    return {{"readback": _tc_serial, "readback_kind":
            "complete" if _tc_complete(_tc_result, _tc_serial) else "partial"}}

def _tc_equal(_tc_actual, _tc_expected):
    if isinstance(_tc_actual, bool) or isinstance(_tc_expected, bool):
        return _tc_actual is _tc_expected
    if isinstance(_tc_expected, dict):
        return (isinstance(_tc_actual, dict) and _tc_actual.keys() == _tc_expected.keys()
                and all(_tc_equal(_tc_actual[k], v) for k, v in _tc_expected.items()))
    if isinstance(_tc_expected, list) and not isinstance(_tc_actual, (str, dict)):
        try:
            return len(_tc_actual) == len(_tc_expected) and all(_tc_equal(a, b) for a, b in zip(_tc_actual, _tc_expected))
        except TypeError:
            return False
    return bool(_tc_actual == _tc_expected)

def _tc_approx(_tc_actual, _tc_expected, _tc_tolerance):
    if isinstance(_tc_actual, bool) or isinstance(_tc_expected, bool):
        return False
    if isinstance(_tc_expected, list):
        try:
            return len(_tc_actual) == len(_tc_expected) and all(_tc_approx(a, b, _tc_tolerance) for a, b in zip(_tc_actual, _tc_expected))
        except TypeError:
            return False
    _tc_a, _tc_b = float(_tc_actual), float(_tc_expected)
    return math.isfinite(_tc_a) and math.isfinite(_tc_b) and abs(_tc_a - _tc_b) <= _tc_tolerance

def _tc_check(_tc_actual, _tc_expect):
    _tc_op = _tc_expect["op"]
    _tc_expected = _tc_value(_tc_expect.get("value"))
    if _tc_op == "equals":
        _tc_pass = _tc_equal(_tc_actual, _tc_expected)
    elif _tc_op == "not_equals":
        _tc_pass = not _tc_equal(_tc_actual, _tc_expected)
    elif _tc_op == "is_none":
        _tc_pass = _tc_actual is None
    elif _tc_op == "not_none":
        _tc_pass = _tc_actual is not None
    elif _tc_op == "truthy":
        _tc_pass = bool(_tc_actual)
    elif _tc_op == "falsy":
        _tc_pass = not bool(_tc_actual)
    elif _tc_op == "contains":
        _tc_pass = _tc_expected in _tc_actual
    elif _tc_op == "length":
        _tc_pass = len(_tc_actual) == _tc_expected
    elif _tc_op == "approx":
        _tc_pass = _tc_approx(_tc_actual, _tc_expected, _tc_expect.get("tolerance", 1e-6))
    else:
        raise ValueError("Unknown postcondition")
    if not _tc_pass:
        raise AssertionError("Postcondition " + _tc_op + " failed; actual=" + repr(_tc_summary(_tc_actual)) + "; expected=" + repr(_tc_summary(_tc_expected)))

{_NATIVE_PROPERTY_SNAPSHOT_SOURCE}

def _tc_execute(_tc_step, _tc_record_recovery=True):
    nonlocal _tc_mutation_started
    _tc_action = _tc_step["action"]
    _tc_target_value = None if _tc_action == "check" else _tc_target(_tc_step)
    if _tc_action in ("get", "set", "call_method"):
        _tc_owner, _tc_member_kind, _tc_key, _tc_anchor = _tc_member(_tc_target_value, _tc_step)
    _tc_factory_name = _tc_factories.get(_tc_step.get("id"))
    if _tc_factory_name is not None:
        import bpy
        if _tc_factory_name:
            _tc_collection = (_tc_resolve_path(_tc_step["path"].rsplit(".", 1)[0])
                              if _tc_action == "call" else _tc_owner)
            if (not isinstance(_tc_collection, bpy.types.bpy_prop_collection)
                    or _tc_collection.get(_tc_factory_name) is not None):
                raise ValueError("Native creation needs a confirmed unused collection name")
        elif not isinstance(_tc_owner, bpy.types.ID):
            raise ValueError("Only a native ID supports a verified copy")
    if _tc_record_recovery and _tc_action != "set":
        for _tc_item in reversed(_tc_step.get("rollback", [])):
            _tc_recovery.append(("explicit", _tc_item))
    if _tc_action == "call":
        if not _tc_step.get("_trusted_observation"):
            _tc_mutation_started = True
        _tc_result = _tc_target_value(*_tc_value(_tc_step.get("args", [])), **_tc_value(_tc_step.get("kwargs", {{}})))
    elif _tc_action == "call_method":
        if not _tc_step.get("_trusted_observation"):
            _tc_mutation_started = True
        _tc_result = _tc_read_member(_tc_owner, _tc_member_kind, _tc_key)(*_tc_value(_tc_step.get("args", [])), **_tc_value(_tc_step.get("kwargs", {{}})))
    elif _tc_action == "get":
        _tc_result = _tc_read_member(_tc_owner, _tc_member_kind, _tc_key)
    elif _tc_action == "set":
        if _tc_record_recovery:
            try:
                _tc_snapshot = _tc_property_snapshot(*_tc_anchor) if _tc_anchor else _tc_property_snapshot(_tc_owner, _tc_member_kind, _tc_key)
            except _tc_UnsupportedSnapshot as _tc_snapshot_error:
                if not _tc_step.get("rollback"):
                    raise
                _tc_snapshot = None
                _tc_snapshot_infos.append({{"step": _tc_position, "scope": "explicit_compensation_only", "automatic_snapshot": False,
                    "reason": str(_tc_snapshot_error)}})
            # Snapshot failure is read-only: do not run compensations for a
            # setter that was never invoked. Queue them only after preparation.
            if _tc_snapshot is not None:
                _tc_record_original_properties(_tc_snapshot)
                _tc_recovery.append(("property", _tc_snapshot))
                _tc_snapshot_infos.append({{"step": _tc_position, "scope": _tc_snapshot[-1], "automatic_snapshot": True,
                    "coupled_fields": [_tc_field for _tc_field, _ in _tc_snapshot[-2]]}})
            # Explicit compensation runs first; the stored property/coupled
            # state is restored afterward so a setter in the compensation
            # cannot reintroduce its own native side effects.
            for _tc_item in reversed(_tc_step.get("rollback", [])):
                _tc_recovery.append(("explicit", _tc_item))
        _tc_mutation_started = True
        _tc_write_member(_tc_owner, _tc_member_kind, _tc_key, _tc_value(_tc_step.get("value")))
        _tc_fresh_owner, _tc_fresh_kind, _tc_fresh_key, _ = _tc_member(_tc_target_value, _tc_step)
        _tc_result = _tc_read_member(_tc_fresh_owner, _tc_fresh_kind, _tc_fresh_key)
    elif _tc_action == "check":
        _tc_result = _tc_value(_tc_step["value"])
    else:
        raise ValueError("Unsupported transaction action: " + str(_tc_action))
    if _tc_step.get("id"):
        _tc_refs[_tc_step["id"]] = _tc_result
        if _tc_action == "get" and _tc_anchor is not None and not isinstance(_tc_result, (str, int, float, bool, type(None))):
            _tc_ref_snapshot_anchors[_tc_step["id"]] = _tc_anchor
    if _tc_record_recovery and _tc_action in ("call", "call_method"):
        _tc_mark_native_creation(_tc_step, _tc_target_value, _tc_owner if _tc_action == "call_method" else None,
            _tc_key if _tc_action == "call_method" else None, _tc_result)
    if _tc_factory_name is not None:
        if _tc_step["id"] not in _tc_factory_receipts:
            raise ValueError("The host could not confirm a new native identity")
        if _tc_factory_name:
            _tc_found = _tc_collection.get(_tc_factory_name)
            if _tc_found is None or _tc_owner_identity(_tc_found) != _tc_owner_identity(_tc_result):
                raise ValueError("The created object is not registered under its requested name")
    _tc_logical_result = _tc_result
    if isinstance(_tc_result, str) and _tc_result.lstrip().startswith("{{"):
        try:
            _tc_logical_result = json.loads(_tc_result)
        except ValueError:
            pass
    if isinstance(_tc_logical_result, dict) and (
            _tc_logical_result.get("ok") is False or _tc_logical_result.get("success") is False or
            str(_tc_logical_result.get("status") or "").strip().casefold() in {HOST_FAILURE_STATUSES!r}):
        raise RuntimeError("Host operation rejected: " + repr(_tc_summary(_tc_logical_result)))
    if "expect" in _tc_step:
        _tc_check(_tc_result, _tc_step["expect"])
    return _tc_result

_tc_receipts, _tc_recovery_receipts = [], []
_tc_failure = None
for _tc_position, _tc_step in enumerate(_tc_plan["steps"], start=1):
    _tc_step_started = time.perf_counter()
    try:
        _tc_result = _tc_execute(_tc_step)
        _tc_receipts.append({{"step": _tc_position, "id": _tc_step.get("id", ""), "action": _tc_step["action"], "ok": True,
                             "checked": "expect" in _tc_step, **_tc_observation(_tc_result),
                             "created": _tc_step.get("id") in _tc_factory_receipts,
                             "elapsed_ms": round((time.perf_counter() - _tc_step_started) * 1000, 3)}})
    except Exception as _tc_exc:
        _tc_failure = {{"step": _tc_position, "id": _tc_step.get("id", ""), "action": _tc_step["action"],
                       "type": type(_tc_exc).__name__, "error": str(_tc_exc)[:4096]}}
        _tc_receipts.append(dict(_tc_failure, ok=False))
        break
if _tc_failure:
    for _tc_kind, _tc_item in reversed(_tc_recovery):
        try:
            if _tc_kind == "property":
                _tc_restore_property(_tc_item)
            else:
                _tc_execute(_tc_item, False)
            _tc_recovery_receipts.append({{"kind": _tc_kind, "ok": True}})
        except Exception as _tc_exc:
            _tc_recovery_receipts.append({{"kind": _tc_kind, "ok": False, "error": str(_tc_exc)[:2048]}})
_tc_checks = sum("expect" in _tc_step for _tc_step in _tc_plan["steps"])
_tc_final_property_check = _tc_verify_original_properties() if _tc_failure else None
_tc_passed = sum(_tc_row.get("checked", False) for _tc_row in _tc_receipts if _tc_row["ok"])
_tc_covered = all(_tc_step["action"] in ("get", "check", "set") or _tc_step.get("_trusted_observation") or _tc_step.get("rollback") for _tc_step in _tc_plan["steps"][:len(_tc_receipts)])
print(json.dumps({{"schema": "tech_connector.native_api_transaction_receipt.v1", "ok": _tc_failure is None,
                  "status": "failed" if _tc_failure else ("completed" if {has_readback} else "executed_unverified"),
                  "steps_sha256": {_native_step_digest(transaction["steps"])!r},
                  "steps": _tc_receipts, "failed_step": _tc_failure,
                  "verification": {{"requested": _tc_checks, "passed": _tc_passed}},
                  "recovery": {{"attempted": bool(_tc_failure and _tc_recovery), "steps": _tc_recovery_receipts,
                                "coverage_complete": _tc_covered,
                                "property_snapshots": _tc_snapshot_infos,
                                "final_property_verification": _tc_final_property_check,
                                "scope": "Earliest recorded property/coupled snapshots checked after compensation; removed known-new owners allowed. Not whole-scene verification or proof of arbitrary explicit compensation.",
                                "status": "not_needed" if not _tc_failure or not _tc_mutation_started else (
                                    ("compensated_unverified" if any(not _tc_info["automatic_snapshot"] for _tc_info in _tc_snapshot_infos) else "restored")
                                    if _tc_covered and all(_tc_row["ok"] for _tc_row in _tc_recovery_receipts) and not _tc_final_property_check["error_count"] else "incomplete")}},
                  "elapsed_ms": round((time.perf_counter() - _tc_started) * 1000, 3)}}))
# Release retained native objects; scripts execute in some hosts' persistent globals.
_tc_refs.clear()
_tc_recovery.clear()
_tc_original_properties.clear()
_tc_created_native_owners.clear()
_tc_ref_snapshot_anchors.clear()
'''
    return "def _tc_run_transaction():\n" + textwrap.indent(source, "    ") + "\n_tc_run_transaction()\ndel _tc_run_transaction\n"


def parse_native_transaction_output(output: Any, _depth: int = 0) -> dict[str, Any]:
    """Find the interpreter receipt even inside a bridge's stdout envelope."""
    if _depth > 8:
        raise ValueError("The host did not return a structured transaction receipt.")
    if isinstance(output, dict):
        if output.get("schema") == "tech_connector.native_api_transaction_receipt.v1":
            return output
        for key in ("data", "result", "python_stdout", "stdout", "output"):
            if key in output:
                try:
                    return parse_native_transaction_output(output[key], _depth + 1)
                except ValueError:
                    pass
    elif isinstance(output, str):
        for candidate in [output, *reversed(output.splitlines())]:
            try:
                payload = json.loads(candidate.strip())
            except ValueError:
                continue
            try:
                return parse_native_transaction_output(payload, _depth + 1)
            except ValueError:
                pass
    raise ValueError("The host did not return a structured transaction receipt.")


def native_api_schema_source(path: str) -> str:
    """Build a host-side exact signature/doc inspection script."""
    return _native_schema_inspector_source() + f'\nprint(json.dumps(_tc_inspect_schema({path!r})))\n'


def _native_schema_inspector_source() -> str:
    return '''
import json
def _tc_enum_contract(_tc_target, _tc_path):
    import enum, importlib, inspect
    if not isinstance(_tc_target, type):
        return None
    # Value classes can expose instances such as MMatrix.kIdentity or
    # MVector.kZeroVector. Static instances do not establish enum semantics.
    # Unknown native classes retain normal class/member discovery rather than
    # being narrowed to the constants that happened to be found on them.
    _tc_verified_enum = issubclass(_tc_target, enum.Enum)
    _tc_unreal_enum = False
    if _tc_path.startswith('unreal.'):
        _tc_base = getattr(importlib.import_module('unreal'), 'EnumBase', None)
        _tc_unreal_enum = isinstance(_tc_base, type) and issubclass(_tc_target, _tc_base)
        _tc_verified_enum = _tc_verified_enum or _tc_unreal_enum
    if not _tc_verified_enum:
        return None
    _tc_values = []
    _tc_complete = True
    # Python Enum's dir() can omit declared aliases. Include static class
    # names so a completeness claim covers those public member paths too.
    for _tc_index, _tc_name in enumerate(sorted(set(dir(_tc_target)) | set(vars(_tc_target)))):
        if _tc_index >= 1024:
            _tc_complete = False
            break
        if _tc_name.startswith('_'):
            continue
        try:
            _tc_value = inspect.getattr_static(_tc_target, _tc_name)
            # Unreal stores enum entries as native descriptors. Bind only that
            # known entry type; arbitrary class property getters are not
            # discovery operations and must not run during schema inspection.
            if _tc_unreal_enum and type(_tc_value).__name__ == '_EnumEntry':
                _tc_value = getattr(_tc_target, _tc_name)
        except (AttributeError, RuntimeError, TypeError):
            _tc_complete = False
            continue
        if isinstance(_tc_value, _tc_target):
            if len(_tc_values) == 64:
                _tc_complete = False
                break
            _tc_values.append({'name':_tc_name, 'path':_tc_path+'.'+_tc_name})
    return {'type':_tc_path, 'members':_tc_values, 'members_complete':_tc_complete, 'scope':'Public native enum members'} if _tc_values else None

def _tc_rna_property(_tc_property):
    _tc_info = {"identifier": _tc_property.identifier, "type": _tc_property.type,
        "description": _tc_property.description, "read_only": bool(_tc_property.is_readonly)}
    if getattr(_tc_property, "is_array", False):
        _tc_info["array_length"] = _tc_property.array_length
    if _tc_property.type == "ENUM":
        _tc_items = list(_tc_property.enum_items)
        _tc_info["enum_items"] = [item.identifier for item in _tc_items[:64]]
        _tc_info["enum_items_complete"] = len(_tc_items) <= 64
        _tc_info["enum_flag"] = bool(_tc_property.is_enum_flag)
    _tc_fixed = getattr(_tc_property, "fixed_type", None)
    if _tc_fixed is not None:
        _tc_info["fixed_type"] = _tc_fixed.identifier
    return _tc_info

def _tc_inspect_schema(_tc_path):
    import importlib, inspect, re
    _tc_parts = _tc_path.split(".")
    _tc_target = None
    for _tc_split in range(len(_tc_parts), 0, -1):
        _tc_module_name = ".".join(_tc_parts[:_tc_split])
        try:
            _tc_target = importlib.import_module(_tc_module_name)
        except ModuleNotFoundError as _tc_exc:
            if _tc_exc.name != _tc_module_name and not _tc_module_name.startswith(_tc_exc.name + "."):
                raise
            continue
        for _tc_part in _tc_parts[_tc_split:]:
            try:
                _tc_target = getattr(_tc_target, _tc_part)
            except AttributeError:
                # RNA declares many real instance properties without a class
                # Python attribute. Reflect them without creating an instance.
                _tc_rna = getattr(_tc_target, "bl_rna", None) if _tc_path.startswith("bpy.") else None
                _tc_property = _tc_rna.properties.get(_tc_part) if _tc_rna is not None else None
                if _tc_property is None:
                    raise
                _tc_target = _tc_property
        break
    if _tc_target is None:
        raise ModuleNotFoundError(_tc_path)
    _tc_parameters = None
    _tc_keywords = None
    try:
        _tc_signature_object = inspect.signature(_tc_target)
        _tc_signature = str(_tc_signature_object)
        _tc_parameters = [{"name": _tc_p.name, "kind": _tc_p.kind.name,
            "required": _tc_p.default is inspect.Parameter.empty and _tc_p.kind not in
                (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)}
            for _tc_p in _tc_signature_object.parameters.values()]
    except (TypeError, ValueError):
        _tc_signature = ""
    if _tc_path.startswith('maya.cmds.') and _tc_path.count('.') == 2:
        # Vendor help reads command syntax; never invoke the requested command.
        try:
            _tc_syntax = importlib.import_module('maya.cmds').help(_tc_parts[-1], syntaxOnly=True)
            if isinstance(_tc_syntax, str) and '[flags]' in _tc_syntax and 'Flags:' in _tc_syntax:
                _tc_flag_lines = re.findall(r'(?m)^[ \\t]*(-[A-Za-z][A-Za-z0-9_]*(?:[ \\t]+-[A-Za-z][A-Za-z0-9_]*)*)', _tc_syntax)
                _tc_flag_names = sorted(set(re.findall(r'-([A-Za-z][A-Za-z0-9_]*)', ' '.join(_tc_flag_lines))))
                if _tc_flag_names:
                    _tc_keywords = {"source":"maya_command_syntax", "names":_tc_flag_names, "complete":True}
        except Exception:
            pass  # Unavailable syntax is unknown, never an empty valid contract.
    if _tc_path.startswith('bpy.ops.'):
        # Blender creates operator proxies even for nonexistent names. RNA
        # inspection resolves the real operator without calling or polling it.
        _tc_operator_rna = _tc_target.get_rna_type()
        _tc_keywords = {"source":"blender_operator_rna", "names":sorted(
            p.identifier for p in _tc_operator_rna.properties if p.identifier != 'rna_type'), "complete":True}
    try:
        _tc_doc = inspect.getdoc(_tc_target) or ""
    except Exception:
        _tc_doc = ""
    _tc_return = re.search(r"(?m)^:rtype:\\s*(.+)$", _tc_doc)
    _tc_return_contract = {"text": _tc_return.group(1).strip(), "source":"native_docstring"} if _tc_return else None
    _tc_rna = getattr(_tc_target, "bl_rna", None) if _tc_path.startswith("bpy.") else None
    _tc_members = list(_tc_rna.properties) if isinstance(_tc_target, type) and _tc_rna is not None else None
    _tc_property_info = _tc_rna_property(_tc_target) if not isinstance(_tc_target, type) and _tc_rna is not None and _tc_rna.identifier.endswith("Property") else None
    _tc_related_native_types = []
    if _tc_members is not None:
        _tc_bpy_types = importlib.import_module('bpy').types
        for _tc_property in _tc_members:
            _tc_fixed = getattr(_tc_property, 'fixed_type', None)
            if (_tc_property.type == 'COLLECTION' and _tc_fixed is not None
                    and _tc_fixed.identifier not in {'Struct','UnknownType'}
                    and isinstance(getattr(_tc_bpy_types, _tc_fixed.identifier, None), type)):
                _tc_related_path = 'bpy.types.'+_tc_fixed.identifier
                if _tc_related_path != _tc_path and _tc_related_path not in _tc_related_native_types:
                    _tc_related_native_types.append(_tc_related_path)
            if len(_tc_related_native_types)>=8:break
    _tc_enum = _tc_enum_contract(_tc_target, _tc_path)
    _tc_public_members = None
    if isinstance(_tc_target, type) and not _tc_enum:
        # Names only: do not invoke class descriptors or construct instances
        # to discover an interface. Exact member docs remain demand-loaded.
        _tc_names = {name for name in dir(_tc_target)
            if isinstance(name, str) and name.isidentifier() and not name.startswith('_')}
        _tc_declared = set(vars(_tc_target)) & _tc_names
        _tc_public_members = sorted(_tc_declared) + sorted(_tc_names - _tc_declared)
    _tc_parameter_enums = {}
    _tc_related_structs = []
    _tc_native_category = None
    if _tc_path.startswith('unreal.'):
        _tc_host_module = importlib.import_module('unreal')
        if isinstance(_tc_target, type):
            _tc_native_category = 'struct' if any(base.__name__ == 'StructBase' for base in _tc_target.__mro__) else 'class'
        _tc_type_names = re.findall(r'(?m)^\\s*[A-Za-z_]\\w* \\(([A-Za-z_]\\w*)\\):', _tc_doc)
        _tc_type_names += re.findall(r'Array\\[([A-Za-z_]\\w*)\\]', _tc_doc)
        for _tc_type_name in dict.fromkeys(_tc_type_names):
            _tc_related = getattr(_tc_host_module, _tc_type_name, None)
            if (isinstance(_tc_related, type) and any(base.__name__ == 'StructBase' for base in _tc_related.__mro__)
                    and 'unreal.'+_tc_type_name != _tc_path):
                _tc_related_structs.append('unreal.'+_tc_type_name)
            if len(_tc_related_structs)>=8:break
        for _tc_parameter, _tc_type in re.findall(r'(?m)^\\s*([A-Za-z_]\\w*) \\(([A-Za-z_]\\w*)\\):', _tc_doc)[:32]:
            if len(_tc_parameter_enums) == 8:
                break
            _tc_contract = _tc_enum_contract(getattr(_tc_host_module, _tc_type, None), 'unreal.'+_tc_type)
            if _tc_contract:
                _tc_parameter_enums[_tc_parameter] = _tc_contract
    return {"schema": "tech_connector.native_api_schema.v1", "ok": True, "path": _tc_path,
        "name": _tc_parts[-1],
        "kind": "class" if isinstance(_tc_target, type) else "callable" if callable(_tc_target) else "value",
        "callable": callable(_tc_target), "signature": _tc_signature, "documentation": _tc_doc[:12000],
        **({"return_contract":_tc_return_contract} if _tc_return_contract else {}),
        **({'kind':'enum', 'enum_contract':_tc_enum} if _tc_enum else {}),
        **({'parameter_enums':_tc_parameter_enums} if _tc_parameter_enums else {}),
        **({'native_type_category':_tc_native_category} if _tc_native_category else {}),
        **({'parameters':_tc_parameters} if _tc_parameters is not None else {}),
        **({'keyword_contract':_tc_keywords} if _tc_keywords is not None else {}),
        **({'related_struct_types':_tc_related_structs} if _tc_related_structs else {}),
        **({'related_native_types':_tc_related_native_types} if _tc_related_native_types else {}),
        **({'member_names':_tc_public_members[:256], 'member_count':len(_tc_public_members),
            'members_complete':len(_tc_public_members)<=256,
            'member_scope':'Public names, declared members first. Request the exact member path for its live signature; names alone are not callable contracts.'}
            if _tc_public_members is not None else {}),
        **({"property_contract":_tc_property_info, "kind":"property", "callable":False} if _tc_property_info else {}),
        **({"properties":[_tc_rna_property(item) for item in _tc_members[:256]],
            "property_count":len(_tc_members), "properties_complete":len(_tc_members)<=256} if _tc_members is not None else {})}
'''


def native_api_schemas_source(paths: list[str]) -> str:
    """Inspect a bounded bundle in one host command, with per-path failures."""
    if not isinstance(paths, list) or not 1 <= len(paths) <= 16 or not all(isinstance(path, str) for path in paths):
        raise ValueError("Native schema batches require 1 to 16 paths")
    return _native_schema_inspector_source() + f'''
_tc_schema_results = []
for _tc_schema_path in {paths!r}:
    try:
        _tc_schema_results.append({{"ok": True, "path": _tc_schema_path, "native_api": _tc_inspect_schema(_tc_schema_path)}})
    except Exception as _tc_schema_error:
        _tc_schema_results.append({{"ok": False, "path": _tc_schema_path, "error": str(_tc_schema_error)[:500]}})
# This status describes the completed inspection transport. Individual paths
# retain their own success/failure records for the caller's aggregate status.
print(json.dumps({{"schema": "tech_connector.native_api_schemas.v1", "ok": True, "results": _tc_schema_results}}))
'''


def parse_native_catalog_output(output: Any) -> dict[str, Any]:
    if isinstance(output, dict):
        if output.get("schema") == "tech_connector.native_api_catalog.v1":
            return output
        for key in ("data", "result", "python_stdout", "stdout"):
            if key in output:
                try:
                    return parse_native_catalog_output(output[key])
                except ValueError:
                    pass
    for line in reversed(str(output or "").splitlines()):
        try:
            payload = json.loads(line.strip())
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("schema") == "tech_connector.native_api_catalog.v1":
            return payload
    raise ValueError("The host did not return a native API catalog.")


def parse_native_api_schema_output(output: Any) -> dict[str, Any]:
    if isinstance(output, dict):
        if output.get("schema") == "tech_connector.native_api_schema.v1":
            return output
        for key in ("data", "result", "python_stdout", "stdout"):
            if key in output:
                try:
                    return parse_native_api_schema_output(output[key])
                except ValueError:
                    pass
    for line in reversed(str(output or "").splitlines()):
        try:
            payload = json.loads(line.strip())
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("schema") == "tech_connector.native_api_schema.v1":
            return payload
    raise ValueError("The host did not return a native API schema.")


def parse_native_api_schemas_output(output: Any) -> dict[str, Any]:
    if isinstance(output, dict):
        if output.get("schema") == "tech_connector.native_api_schemas.v1":
            return output
        for key in ("data", "result", "python_stdout", "stdout"):
            if key in output:
                try:
                    return parse_native_api_schemas_output(output[key])
                except ValueError:
                    pass
    for line in reversed(str(output or "").splitlines()):
        try:
            payload = json.loads(line.strip())
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("schema") == "tech_connector.native_api_schemas.v1":
            return payload
    raise ValueError("The host did not return native API schemas.")
