"""Read-only discovery of Python APIs from an already connected DCC host."""

from __future__ import annotations

import json
from typing import Any


NATIVE_API_ROOTS: dict[str, tuple[str, ...]] = {
    "3dsmax": ("pymxs",),
    "maya": ("maya.cmds", "maya.api.OpenMaya", "maya.api.OpenMayaAnim", "maya.api.OpenMayaUI"),
    "unreal": ("unreal",),
    "blender": ("bpy",),
    "houdini": ("hou",),
    "motionbuilder": ("pyfbsdk",),
    "substance_painter": ("substance_painter",),
}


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
    if callable(_tc_member):
        _tc_members.append({{"name": _tc_name, "path": {namespace!r} + "." + _tc_name,
                            "kind": "class" if isinstance(_tc_member, type) else "callable"}})
_tc_members.sort(key=lambda _tc_item: _tc_item["name"].casefold())
print(json.dumps({{"schema": "tech_connector.native_api_catalog.v1", "namespace": {namespace!r},
                  "total": len(_tc_members), "members": _tc_members[:{maximum}] if {maximum} else _tc_members}}))
'''


def native_api_schema_source(path: str) -> str:
    """Build a host-side exact signature/doc inspection script."""
    return f'''
import importlib, inspect, json
_tc_path = {path!r}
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
    break
if _tc_target is None:
    raise ModuleNotFoundError(_tc_path)
try:
    _tc_signature = str(inspect.signature(_tc_target))
except (TypeError, ValueError):
    _tc_signature = ""
try:
    _tc_doc = inspect.getdoc(_tc_target) or ""
except Exception:
    _tc_doc = ""
print(json.dumps({{
    "schema": "tech_connector.native_api_schema.v1",
    "path": _tc_path,
    "name": _tc_parts[-1],
    "kind": "class" if isinstance(_tc_target, type) else "callable" if callable(_tc_target) else "value",
    "callable": callable(_tc_target),
    "signature": _tc_signature,
    "documentation": _tc_doc[:12000],
}}))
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
