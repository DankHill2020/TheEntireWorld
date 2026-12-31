"""Evidence-based audit of executable TC and bridged DCC surfaces."""

from __future__ import annotations

import ast
from dataclasses import asdict, dataclass, field
from functools import lru_cache
import importlib.util
import json
from pathlib import Path
import re
from typing import Any

from tech_connector.game_engine.authoring.rigging_workspace_service import RIGGING_CAPABILITIES
from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.game_engine.integration.rigging_host_adapter_service import (
    BLENDER_CAPABILITY_STATUS,
    HOUDINI_CAPABILITY_STATUS,
    MAX_CAPABILITY_STATUS,
    MAYA_CAPABILITY_STATUS,
    MOTIONBUILDER_CAPABILITY_STATUS,
)
from tech_connector.game_engine.integration.tc_rigging_host_adapter import TCRiggingHostAdapter


DCC_AUDIT_SCHEMA = "tech_connector.dcc_capability_audit.v1"
AUDITED_HOSTS = (
    "tech_connector", "maya", "blender", "3dsmax", "motionbuilder",
    "houdini", "substance_painter", "unreal", "unity", "photoshop", "gimp",
    "godot",
)


@dataclass(frozen=True)
class DccDepartmentEvidence:
    department: str
    status: str
    declared_operations: tuple[str, ...] = ()
    executable_operations: tuple[str, ...] = ()
    missing_operations: tuple[str, ...] = ()
    note: str = ""
    out_of_scope_operations: tuple[str, ...] = ()
    delegated_operations: tuple[str, ...] = ()


@dataclass(frozen=True)
class DccHostAudit:
    host: str
    status: str
    departments: tuple[DccDepartmentEvidence, ...]
    declared_operation_count: int = 0
    executable_operation_count: int = 0
    limitations: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def audit_dcc_capabilities(hosts: tuple[str, ...] = AUDITED_HOSTS) -> dict[str, Any]:
    reports = [audit_dcc_host(host) for host in hosts]
    return {
        "schema": DCC_AUDIT_SCHEMA,
        "hosts": [report.to_dict() for report in reports],
        "summary": {
            "host_count": len(reports),
            "operational_hosts": sum(report.status in {
                "native", "translated", "translated_with_user_handoffs", "partial"
            } and report.executable_operation_count > 0 for report in reports),
            "unsupported_hosts": [report.host for report in reports if report.status == "unsupported"],
            "declared_operations": sum(report.declared_operation_count for report in reports),
            "structurally_executable_operations": sum(report.executable_operation_count for report in reports),
            "host_profile_out_of_scope_operations": sum(
                len(department.out_of_scope_operations)
                for report in reports
                for department in report.departments
            ),
            "delegated_operations": sum(
                len(department.delegated_operations)
                for report in reports
                for department in report.departments
            ),
        },
    }


def audit_dcc_host(host: str) -> DccHostAudit:
    key = str(host or "").strip().lower()
    if key == "tech_connector":
        return _audit_tc_native()
    registry = dcc_operation_registry(key)
    departments = _operation_departments(registry, host=key)
    rigging = _bridged_rigging_evidence(key)
    if rigging is not None:
        departments["rigging"] = rigging
    evidence = tuple(departments[name] for name in sorted(departments))
    declared = sum(len(row.declared_operations) for row in evidence)
    executable = sum(len(row.executable_operations) for row in evidence)
    if not registry and rigging is None:
        return DccHostAudit(
            key, "unsupported", (), limitations=(
                "No authoritative operation registry or rigging host adapter is installed.",
            ),
        )
    missing_count = sum(len(row.missing_operations) for row in evidence)
    delegated_count = sum(len(row.delegated_operations) for row in evidence)
    # A delegated placeholder without instructions is still a gap, even when
    # Python can bind its parameters. Never count it as an executable wrapper.
    incomplete_handoffs = []
    for department in evidence:
        for name in department.delegated_operations:
            handoff = getattr(registry[name], "delegation", None) or {}
            if not all(handoff.get(field) for field in ("surface", "action", "verification")):
                incomplete_handoffs.append(name)
    full = bool(evidence) and missing_count == 0 and delegated_count == 0
    status = (
        "translated" if full else
        "translated_with_user_handoffs" if evidence and missing_count == 0 and not incomplete_handoffs else
        "partial"
    )
    limitations = (
        "Registered bridge operations are structurally callable but require a live-host integration test for release qualification.",
    )
    if incomplete_handoffs:
        limitations += ("Incomplete manual handoff instructions for " + ", ".join(incomplete_handoffs),)
    return DccHostAudit(
        key, status, evidence, declared, executable,
        limitations=limitations,
    )


def _audit_tc_native() -> DccHostAudit:
    adapter = TCRiggingHostAdapter()
    declared = tuple(sorted(RIGGING_CAPABILITIES))
    implemented = tuple(
        key for key in declared if callable(getattr(adapter, "_op_" + key.replace(".", "_"), None))
    )
    missing = tuple(sorted(set(declared) - set(implemented)))
    rigging = DccDepartmentEvidence(
        "rigging", "native" if not missing else "partial", declared, implemented, missing,
        "Verified against concrete TC-native adapter handlers; behavioral host tests remain separate.",
    )
    return DccHostAudit(
        "tech_connector", rigging.status, (rigging,), len(declared), len(implemented),
        limitations=(
            "This audit covers the shared rigging contract, not every aspirational modeling, simulation, or rendering feature.",
        ),
    )


_RIGGING_ADAPTER_PATHS = {
    "blender": "blender_tools/Rigging/rigging_host_adapter.py",
    "3dsmax": "max_tools/Rigging/rigging_host_adapter.py",
    "maya": "maya_tools/Rigging/rigging_host_adapter.py",
    "houdini": "houdini_tools/Rigging/rigging_host_adapter.py",
    "motionbuilder": "motionbuilder_tools/Rigging/rigging_host_adapter.py",
    "tech_connector": "tech_connector/game_engine/authoring/tc_rigging_host_adapter.py",
}


def _rigging_dispatches_payload(node: ast.FunctionDef) -> bool:
    """Check the operation lookup and call, independent of local variable names."""
    names = set()
    handlers = set()
    for stmt in node.body:
        if not isinstance(stmt, ast.Assign):
            continue
        value = stmt.value
        has_prefix = any(isinstance(n, ast.Constant) and n.value == "_op_" for n in ast.walk(value))
        if has_prefix:
            names.update(_assigned_names(stmt))
        if not isinstance(value, ast.Call):
            continue
        lookup = (isinstance(value.func, ast.Name) and value.func.id == "getattr") or (
            isinstance(value.func, ast.Attribute) and value.func.attr == "get"
        )
        if lookup and (has_prefix or any(isinstance(a, ast.Name) and a.id in names for a in value.args)):
            handlers.update(_assigned_names(stmt))
    return any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
               and c.func.id in handlers and len(c.args) == 1 for c in ast.walk(node))


def _returns_operation_result(node: ast.AST) -> bool:
    """Ignore constants, bare returns and returns inside nested helper definitions."""
    if isinstance(node, ast.Return):
        return node.value is not None and not isinstance(node.value, ast.Constant)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return False
    return any(_returns_operation_result(child) for child in ast.iter_child_nodes(node))


def _rigging_handler_locations(host: str) -> dict[str, int]:
    """Find concrete adapter entry points without importing embedded DCC SDKs."""
    path = _workspace_root() / _RIGGING_ADAPTER_PATHS[host]
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    except (OSError, SyntaxError, UnicodeError):
        return {}
    scope = tree.body
    native = host == "tech_connector"
    if native:
        scope = next((cls.body for cls in scope if isinstance(cls, ast.ClassDef)
                      and cls.name == "TCRiggingHostAdapter"), [])

    # execute() dispatches exactly one positional payload to _op_<key>.
    # Maya and MotionBuilder also bind some operations to earlier functions.
    functions: dict[str, int] = {}
    for node in scope:
        if isinstance(node, ast.FunctionDef):
            functions.pop(node.name, None)
            args = node.args
            arity = len(args.posonlyargs) + len(args.args)
            supplied = int(native) + (2 if node.name == "execute" else 1)
            if (arity - len(args.defaults) > supplied or (arity < supplied and not args.vararg)
                    or None in args.kw_defaults):
                continue
            # The workspace contract requires an operation result. A pass,
            # raise, ellipsis or constant return is not evidence of one.
            if not any(_returns_operation_result(stmt) for stmt in node.body):
                continue
            if node.name == "execute" and not _rigging_dispatches_payload(node):
                continue
            functions[node.name] = node.lineno
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            line = functions.get(node.value.id) if isinstance(node.value, ast.Name) else None
            for name in _assigned_names(node):
                functions.pop(name, None)
                if line is not None:
                    functions[name] = line
    if "execute" not in functions:
        return {}
    return {name: line for name, line in functions.items() if name.startswith("_op_")}


def _bridged_rigging_evidence(host: str) -> DccDepartmentEvidence | None:
    statuses = {
        "blender": BLENDER_CAPABILITY_STATUS,
        "3dsmax": MAX_CAPABILITY_STATUS,
        "maya": MAYA_CAPABILITY_STATUS,
        "houdini": HOUDINI_CAPABILITY_STATUS,
        "motionbuilder": MOTIONBUILDER_CAPABILITY_STATUS,
    }.get(host)
    if statuses is None:
        return None
    out_of_scope = tuple(sorted(key for key, status in statuses.items() if status == "unsupported"))
    declared = tuple(sorted(key for key, status in statuses.items() if status != "unsupported"))
    locations = _rigging_handler_locations(host)
    executable = tuple(
        key for key in declared if statuses[key] == "translated"
        and "_op_" + key.replace(".", "_") in locations
    )
    missing = tuple(sorted(set(declared) - set(executable)))
    status = "partial" if missing else "translated"
    return DccDepartmentEvidence(
        department="rigging",
        status=status,
        declared_operations=declared,
        executable_operations=executable,
        missing_operations=missing,
        note=(
            "Adapter dispatch and handler definitions found. Live host readback is still required."
            if not missing else "Check adapter source, dispatch, operation signatures and profile declarations."
        ),
        out_of_scope_operations=out_of_scope,
    )


def _operation_departments(registry: dict[str, Any], *, host: str = "") -> dict[str, DccDepartmentEvidence]:
    grouped: dict[str, list[tuple[str, Any]]] = {}
    for key, operation in sorted(registry.items()):
        department = _department_for_operation(key)
        grouped.setdefault(department, []).append((key, operation))
    result: dict[str, DccDepartmentEvidence] = {}
    for department, rows in grouped.items():
        declared = tuple(key for key, _operation in rows)
        delegated = tuple(
            key for key, operation in rows
            if str(getattr(operation, "execution_mode", "host_native")) == "user_delegated"
        )
        executable = tuple(
            key for key, operation in rows
            if key not in delegated and _callable_contract_exists(
                str(getattr(operation, "function", "")), host=host,
            )
        )
        missing = tuple(key for key in declared if key not in delegated and key not in executable)
        status = "translated" if not delegated and not missing else "partial"
        notes = []
        if executable:
            notes.append("Concrete host callable contracts are present.")
        if missing:
            notes.append("Some registered callable modules are missing.")
        if delegated:
            notes.append("Some operations require an explicit host-UI handoff.")
        result[department] = DccDepartmentEvidence(
            department=department,
            status=status,
            declared_operations=declared,
            executable_operations=executable,
            missing_operations=missing,
            note=" ".join(notes),
            delegated_operations=delegated,
        )
    return result


def _callable_contract_exists(function: str, *, host: str = "") -> bool:
    path = str(function or "").strip()
    if not path or "." not in path:
        return False
    if host == "unreal" and path.startswith("unreal.AIStudioBridgeLibrary."):
        return path.rsplit(".", 1)[-1] in _unreal_bridge_callable_contracts()
    if path in {"bridge.session_info", "bridge.get_scene_snapshot"}:
        from inspect import signature
        from .dcc_host_qualification_service import bridge_for_host
        from .dcc_operation_service import dcc_operation_registry
        try:
            operation = next(op for op in dcc_operation_registry(host).values() if op.function == path)
            method = getattr(bridge_for_host(host), path.partition(".")[2])
            signature(method).bind(port=1, timeout=1, **operation.optional)
            return callable(method) and not operation.mutates_project and not operation.required
        except (AttributeError, ImportError, TypeError, ValueError, StopIteration):
            return False
    if path.startswith("ai_studio."):
        return host in {"maya", "blender"}
    if path.startswith(("photoshop.command.", "gimp.command.", "unity.command.", "godot.command.")):
        return True
    module_name, attribute = path.rsplit(".", 1)
    source_path = _workspace_python_source(module_name)
    if source_path is not None:
        try:
            tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        except (OSError, SyntaxError, UnicodeError):
            return False
        return any(
            (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and node.name == attribute
            )
            or (
                isinstance(node, (ast.Assign, ast.AnnAssign))
                and attribute in _assigned_names(node)
            )
            or (
                isinstance(node, (ast.Import, ast.ImportFrom))
                and attribute in _imported_names(node)
            )
            for node in tree.body
        )
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ModuleNotFoundError, AttributeError, ValueError):
        return False


@lru_cache(maxsize=1)
def _unreal_bridge_callable_contracts() -> frozenset[str]:
    """Return direct Unreal Python callables backed by declared C++ definitions.

    Unreal exposes ``UFUNCTION`` methods to Python using snake_case names.  The
    bridge keeps its implementation split across ``.cpp`` and ``.inl`` files,
    so Python import probing cannot prove these contracts and scanning only the
    main translation unit incorrectly rejects valid split implementations.
    Cache the small source inventory because this check runs for every typed
    operation whenever the capability/API status is refreshed.
    """
    plugin_root = _workspace_root() / "plugins" / "AIStudioBridge"
    capability_path = plugin_root / "AIStudioBridgeCapabilities.json"
    header_path = plugin_root / "Source" / "AIStudioBridge" / "Public" / "AIStudioBridgeLibrary.h"
    private_path = plugin_root / "Source" / "AIStudioBridge" / "Private"
    try:
        capability_rows = json.loads(capability_path.read_text(encoding="utf-8")).get("capabilities", [])
        header_source = header_path.read_text(encoding="utf-8")
        implementation_source = "\n".join(
            path.read_text(encoding="utf-8")
            for pattern in ("*.cpp", "*.inl")
            for path in sorted(private_path.glob(pattern))
        )
    except (OSError, UnicodeError, json.JSONDecodeError, AttributeError):
        return frozenset()

    contracts: set[str] = set()
    for row in capability_rows:
        if not isinstance(row, dict):
            continue
        cpp_name = str(row.get("function") or "").strip()
        python_call = str(row.get("python_call") or "").strip()
        match = re.match(r"unreal\.AIStudioBridgeLibrary\.([A-Za-z_][A-Za-z0-9_]*)\s*\(", python_call)
        if not cpp_name or match is None:
            continue
        declared = re.search(rf"\bstatic\s+FString\s+{re.escape(cpp_name)}\s*\(", header_source)
        defined = re.search(
            rf"\bFString\s+UAIStudioBridgeLibrary::{re.escape(cpp_name)}\s*\(",
            implementation_source,
        )
        if declared and defined:
            contracts.add(match.group(1))
    return frozenset(contracts)


def _workspace_python_source(module_name: str) -> Path | None:
    base = _workspace_root().joinpath(*module_name.split("."))
    module_path = base.with_suffix(".py")
    if module_path.is_file():
        return module_path
    package_path = base / "__init__.py"
    return package_path if package_path.is_file() else None


def _assigned_names(node: ast.Assign | ast.AnnAssign) -> set[str]:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    return {
        target.id
        for target in targets
        if isinstance(target, ast.Name)
    }


def _imported_names(node: ast.Import | ast.ImportFrom) -> set[str]:
    return {
        alias.asname or alias.name.rsplit(".", 1)[-1]
        for alias in node.names
    }


def _department_for_operation(operation: str) -> str:
    prefix = operation.split(".", 1)[0]
    if prefix in {"modeling", "mesh", "geometry"}:
        return "modeling"
    if prefix in {"material", "materials", "texture", "textures", "shader"}:
        return "lookdev"
    if prefix in {"animation", "character", "retarget"}:
        return "animation"
    if prefix in {"rig", "rigging", "skin", "constraints", "definition"}:
        return "rigging"
    if prefix in {"render", "simulation", "fx"}:
        return "rendering_simulation"
    if prefix in {"io", "assets", "project"}:
        return "interchange"
    return "scene_automation"


def _workspace_root() -> Path:
    return Path(__file__).resolve().parents[3]


__all__ = [
    "AUDITED_HOSTS", "DCC_AUDIT_SCHEMA", "DccDepartmentEvidence", "DccHostAudit",
    "audit_dcc_capabilities", "audit_dcc_host",
]
