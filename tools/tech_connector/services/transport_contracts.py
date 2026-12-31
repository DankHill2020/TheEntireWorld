"""Offline evidence for command, reflected and generated-script dispatch surfaces."""
from __future__ import annotations

import ast
import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRIDGES = ROOT / "tech_connector/bridges"


@lru_cache(maxsize=24)
def _read(path, revision):
    return path.read_text(encoding="utf-8-sig")


def source(path):
    return _read(path, path.stat().st_mtime_ns)


def _params(nodes):
    fields = set()
    for stmt in nodes:
        for node in ast.walk(stmt):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "get" and node.args):
                owner, key = node.func.value, node.args[0]
            elif isinstance(node, ast.Subscript):
                owner, key = node.value, node.slice
            else:
                continue
            if isinstance(owner, ast.Name) and owner.id == "params" and isinstance(key, ast.Constant):
                fields.add(key.value)
    return fields


def _branches(tree, name):
    for node in ast.walk(tree):
        if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
            continue
        test = node.test
        if isinstance(test.left, ast.Name) and test.left.id == name and isinstance(test.ops[0], (ast.Eq, ast.In)):
            for key in ast.walk(test.comparators[0]):
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    yield key.value, _params(node.body)


@lru_cache(maxsize=4)
def _generated(host, builder):
    import inspect
    # Parse outer dispatch first. Never run the video measurement branches.
    fields = {}
    for source_text in (inspect.getsource(builder), builder("", {})):
        for operation, names in _branches(ast.parse(source_text), "operation"):
            fields.setdefault(operation, set()).update(names)
    return fields


def _command(host, key):
    if host == "gimp":
        branches = _branches(ast.parse(source(BRIDGES / "gimp/gimp_bridge.py")), "command")
        matches = [fields for operation, fields in branches if operation == key]
        return set().union(*matches) if matches else None
    if host == "photoshop":
        script = source(BRIDGES / "photoshop/photoshop_bridge.py")
        branch = script.partition(f'command === "{key}"')[2]
        if branch:
            return set(re.findall(r'\bparams\.(\w+)', branch.split("if (command ===", 1)[0]))
    if host == "unity":
        script = source(BRIDGES / "unity/TechConnectorBridge.cs")
        branch = re.search(r'case "' + re.escape(key) + r'":\s*return Success\((\w+)\(request\)\)', script)
        if branch:
            method = re.search(r'(?m)^        (?:private|public).*?\b' + branch[1] +
                               r'\([^)]*\)\s*\{(.*?)^        \}', script, re.S | re.M)
            if method:
                return set(re.findall(r'\brequest\.(\w+)', method[1]))
    if host == "godot":
        script = source(BRIDGES / "godot/tech_connector_bridge.gd")
        branches = re.findall(r'^\t\t("[^:\n]+"):\n(.*?)(?=^\t\t[^\t]|\Z)', script, re.M | re.S)
        for keys, body in branches:
            if f'"{key}"' not in keys:
                continue
            for method in re.findall(r'(\w+)\(params\)', body):
                body += script.partition("func " + method + "(")[2].split("\nfunc ", 1)[0]
            return set(re.findall(r'params\.get\("(\w+)"', body))
    return None


def _cpp(name):
    from tech_connector.game_engine.integration.dcc_capability_audit_service import _unreal_bridge_callable_contracts
    if name not in _unreal_bridge_callable_contracts():
        return None
    plugin = ROOT / "plugins/AIStudioBridge"
    rows = json.loads(source(plugin / "AIStudioBridgeCapabilities.json"))["capabilities"]
    header = source(plugin / "Source/AIStudioBridge/Public/AIStudioBridgeLibrary.h")
    for row in rows:
        if row.get("python_call","").split("(")[0].strip() != "unreal.AIStudioBridgeLibrary." + name:
            continue
        match = re.search(r'\bstatic\s+FString\s+' + re.escape(row["function"]) + r'\s*\(([^)]*)\)', header)
        if match:
            result = {}
            for arg in filter(str.strip, match[1].split(",")):
                field = arg.split("=")[0].split()[-1]
                if "bool " in arg and field.startswith("b"):
                    field = field[1:]
                result[re.sub(r"(?<!^)(?=[A-Z])", "_", field).lower()] = "=" not in arg
            return result


def transport_contract(host, op):
    fn = op.function
    if getattr(op, "execution_mode", "") == "user_delegated":
        return {"status":"manual_handoff", "findings":[], "executable":False}
    required = set()
    if fn.startswith("bridge."):
        from .dcc_argument_schema_service import _source_arguments
        folder = "max" if host == "3dsmax" else host
        path = BRIDGES / folder / (folder + "_bridge.py")
        declarations = _source_arguments(str(path), path.stat().st_mtime_ns, path.stat().st_size)
        args = [v for k,v in declarations.items() if len(k)==2 and k[-1]==fn.split(".")[-1]]
        if len(args) != 1:
            return None
        fields = {a.arg for a in args[0].args + args[0].kwonlyargs} - {"port","timeout","self"}
        kind = "bridge_method"
    elif fn.startswith(f"ai_studio.{host}.generated."):
        from tech_connector.game_engine.integration import dcc_operation_service as registry
        fields = _generated(host, getattr(registry, host + "_operation_code")).get(op.key)
        kind = "script_branch"
    elif fn.startswith(host + ".command."):
        fields = _command(host, fn.split(".",2)[2])
        kind = "command_branch"
    elif fn.startswith("unreal.AIStudioBridgeLibrary."):
        args = _cpp(fn.split(".")[-1])
        if args is None:
            return None
        fields, required = set(args), {k for k,v in args.items() if v}
        kind = "cpp_declaration"
    else:
        return None
    if fields is None:
        return None
    schema = op.input_schema or {}
    advertised = set(op.required) | set(op.optional) | set(schema.get("properties", {}))
    missing = required - set(schema.get("required", op.required)) - set(op.optional)
    findings = []
    if advertised - fields:
        findings.append("Inputs absent from dispatch branch: " + ", ".join(sorted(advertised - fields)))
    if missing:
        findings.append("Required native inputs missing: " + ", ".join(sorted(missing)))
    return {"status":"mismatch" if findings else "transport_bound", "source":kind,
            "fields":sorted(fields), "findings":findings}

