from __future__ import annotations

import ast
import re
from typing import Any

GITHUB_INGEST_FUNCTION_SUFFIX = "_git_ingest"

def workflow_function_name(name: str, uses_github_ingest: bool = False) -> str:
    """Return a safe Python function name for saved/generated pipelines."""
    text = re.sub(r"[^A-Za-z0-9_]+", "_", str(name or "workflow")).strip("_").lower()
    text = re.sub(r"_+", "_", text) or "workflow"
    if text[0].isdigit():
        text = f"workflow_{text}"
    text = text[:64]
    if uses_github_ingest and not text.endswith(GITHUB_INGEST_FUNCTION_SUFFIX):
        text = f"{text}{GITHUB_INGEST_FUNCTION_SUFFIX}"
    return text


try:
    from tech_connector.ui.pipeline_node_types import normalized_outputs as _typed_normalized_outputs
    from tech_connector.ui.pipeline_utility_nodes import utility_codegen as _utility_codegen
except Exception:
    _typed_normalized_outputs = None
    _utility_codegen = None


def _module_and_attr(symbol: dict[str, Any]) -> tuple[str, str]:
    name = symbol.get("name") or ""
    function_path = symbol.get("function_path") or symbol.get("module") or ""
    if function_path and "." in function_path:
        parts = function_path.split(".")
        return ".".join(parts[:-1]), parts[-1]
    file_path = (symbol.get("file_path") or "").replace("\\", "/")
    if file_path.endswith(".py"):
        parts = file_path.split("/")
        for package_dir in ("tech_connector", "the_entire_world_ai_studio"):
            if package_dir in parts:
                parts = ["tech_connector", *parts[parts.index(package_dir) + 1 :]]
                break
        module = ".".join(parts)[:-3].replace("/", ".")
        return module, name.split(".")[-1]
    if "." in name:
        parts = name.split(".")
        return ".".join(parts[:-1]), parts[-1]
    return "", name


def _literal_repr(value: Any) -> str:
    raw = "" if value is None else str(value)
    if raw == "":
        return "None"
    try:
        parsed = ast.literal_eval(raw)
        return repr(parsed)
    except Exception:
        return repr(raw)


def _pipeline_literal_expr(value: Any, action_steps: dict[str, int]) -> str:
    """Render literals while compiling structured action-output references as expressions."""
    if isinstance(value, dict) and "from_action" in value and "result_path" in value:
        action_id = str(value.get("from_action") or "")
        if action_id not in action_steps:
            raise ValueError(f"Pipeline references unknown source action: {action_id}")
        parts = [part for part in str(value.get("result_path") or "").split(".") if part]
        if not parts:
            raise ValueError(f"Pipeline reference from {action_id} has no result path")
        expression = f"outputs['step{action_steps[action_id]}'][{parts[0]!r}]"
        for part in parts[1:]:
            expression += f"[{part!r}]"
        return expression
    if isinstance(value, dict):
        return "{" + ", ".join(
            f"{key!r}: {_pipeline_literal_expr(item, action_steps)}"
            for key, item in value.items()
        ) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_pipeline_literal_expr(item, action_steps) for item in value) + "]"
    if isinstance(value, tuple):
        inner = ", ".join(_pipeline_literal_expr(item, action_steps) for item in value)
        return f"({inner}{',' if len(value) == 1 else ''})"
    return repr(value)


def _has_pipeline_context(value: Any) -> bool:
    if isinstance(value, dict):
        if value.get("$pipeline_context") in {"dcc_export_scope_v1", "dcc_input_context_v1"}:
            return True
        return any(_has_pipeline_context(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_pipeline_context(item) for item in value)
    return False


def _param_names(symbol: dict[str, Any]) -> list[str]:
    return [p.get("name", "") for p in symbol.get("params", []) or [] if p.get("name") and not p.get("name", "").startswith("*")]


def _param_specs(step: dict[str, Any]) -> list[dict[str, Any]]:
    symbol = step.get("symbol") or {}
    return [
        param for param in (step.get("params") or symbol.get("params") or [])
        if isinstance(param, dict)
        and param.get("name")
        and not str(param.get("name")).startswith("*")
    ]


def _param_has_default(param: dict[str, Any]) -> bool:
    """Distinguish an omitted default from an explicit default of ``None``."""

    if "has_default" in param:
        return bool(param.get("has_default"))
    return "default" in param


def _clean_type(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    return text.replace("typing.", "")


_NONE_RETURN_TYPES = {"None", "NoneType", "void", "NoReturn"}
_UNKNOWN_RETURN_TYPES = {"", "Any", "Unknown", "object"}


def _annotation_from_ast(annotation: ast.AST | None) -> str:
    if annotation is None:
        return ""
    try:
        return _clean_type(ast.unparse(annotation))
    except Exception:
        return ""


def _function_ast(symbol: dict[str, Any]) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    source = symbol.get("source") or ""
    if not source:
        return None
    try:
        tree = ast.parse(source)
    except Exception:
        return None
    target_name = symbol.get("name") or ""
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    for node in functions:
        if node.name == target_name:
            return node
    return functions[0] if len(functions) == 1 else None


def _infer_expr_type(expr: ast.AST | None, assignments: dict[str, str] | None = None) -> str:
    assignments = assignments or {}
    if expr is None:
        return "None"
    if isinstance(expr, ast.Constant):
        if expr.value is None:
            return "None"
        return type(expr.value).__name__
    if isinstance(expr, (ast.List, ast.ListComp)):
        return "list"
    if isinstance(expr, (ast.Tuple, ast.GeneratorExp)):
        return "tuple"
    if isinstance(expr, (ast.Dict, ast.DictComp)):
        return "dict"
    if isinstance(expr, (ast.Set, ast.SetComp)):
        return "set"
    if isinstance(expr, ast.Name):
        return assignments.get(expr.id, "Unknown")
    if isinstance(expr, ast.Call):
        func = expr.func
        func_name = ""
        if isinstance(func, ast.Name):
            func_name = func.id
        elif isinstance(func, ast.Attribute):
            func_name = func.attr
        if func_name in {"list", "sorted", "range"} or func_name.startswith("list") or func_name.endswith("s"):
            return "list"
        if func_name == "dict":
            return "dict"
        if func_name == "set":
            return "set"
        if func_name == "tuple":
            return "tuple"
    return "Unknown"


def _infer_symbol_return_type(symbol: dict[str, Any]) -> str:
    if symbol.get("utility_kind"):
        return _clean_type(symbol.get("return_annotation") or "Unknown") or "Unknown"
    for key in ("return_annotation", "returns"):
        ret = _clean_type(symbol.get(key) or "")
        if ret:
            return ret
    fn = _function_ast(symbol)
    if fn is None:
        return "Unknown"
    annotated = _annotation_from_ast(getattr(fn, "returns", None))
    if annotated:
        return annotated
    assignments: dict[str, str] = {}
    returns: list[str] = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign):
            inferred = _infer_expr_type(node.value, assignments)
            if inferred and inferred not in _UNKNOWN_RETURN_TYPES:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        assignments[target.id] = inferred
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            ann = _annotation_from_ast(node.annotation)
            if ann:
                assignments[node.target.id] = ann
            else:
                inferred = _infer_expr_type(node.value, assignments)
                if inferred and inferred not in _UNKNOWN_RETURN_TYPES:
                    assignments[node.target.id] = inferred
        elif isinstance(node, ast.Return):
            returns.append(_infer_expr_type(node.value, assignments))
    if not returns:
        return "None"
    non_none = [r for r in returns if r not in _NONE_RETURN_TYPES]
    if not non_none:
        return "None"
    known = [r for r in non_none if r not in _UNKNOWN_RETURN_TYPES]
    return known[0] if known else "Unknown"


def _has_data_return(symbol: dict[str, Any]) -> bool:
    if symbol.get("utility_kind"):
        return True
    inferred = _infer_symbol_return_type(symbol)
    if inferred in _NONE_RETURN_TYPES:
        return False
    outputs = symbol.get("outputs") or []
    if outputs:
        for out in outputs:
            anno = _clean_type((out or {}).get("annotation") or (out or {}).get("type") or "")
            name = _clean_type((out or {}).get("name") or "").lower()
            if name not in {"none", "void"} and anno not in _NONE_RETURN_TYPES:
                return True
        return False
    return True


def _output_names(symbol: dict[str, Any]) -> list[str]:
    if _typed_normalized_outputs is not None:
        try:
            return [o.get("name", "") for o in _typed_normalized_outputs(symbol, symbol.get("outputs") or []) if o.get("name")]
        except Exception:
            pass
    if not _has_data_return(symbol):
        return []
    outputs = symbol.get("outputs") or []
    names = [o.get("name", "") for o in outputs if isinstance(o, dict) and o.get("name")]
    return names or ["result"]


def _graph_order(view, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if view and hasattr(view, "ordered_step_data"):
        try:
            ordered = view.ordered_step_data()
            if ordered:
                return ordered
        except Exception:
            pass
    return steps


def _graph_data_links(view) -> list[dict[str, str]]:
    if view and hasattr(view, "manifest_data_links"):
        try:
            return view.manifest_data_links()
        except Exception:
            return []
    if view and hasattr(view, "manifest_links"):
        try:
            return view.manifest_links()
        except Exception:
            return []
    return []


def _graph_flow_links(view) -> list[dict[str, str]]:
    if view and hasattr(view, "manifest_flow_links"):
        try:
            return view.manifest_flow_links()
        except Exception:
            return []
    return []


def _link_map_for_order(links: list[dict[str, str]]) -> dict[tuple[int, str], tuple[int, str]]:
    result = {}
    pattern = re.compile(r"step(\d+)\.([A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]+\])*)")
    for link in links or []:
        sm = pattern.match(link.get("from", ""))
        dm = pattern.match(link.get("to", ""))
        if sm and dm:
            result[(int(dm.group(1)), dm.group(2))] = (int(sm.group(1)), sm.group(2))
    return result


def _safe_identifier(name: str, fallback: str) -> str:
    name = re.sub(r"\W+", "_", name or "").strip("_")
    if not name or not name.isidentifier():
        return fallback
    return name


def _output_expr(source_step: int, source_output: str) -> str:
    # Supports Get Dict Key / nested selector references like result['foo'] later.
    if "[" in source_output:
        base, selector = source_output.split("[", 1)
        return f"outputs['step{source_step}'].get({base!r}, results.get('step{source_step}'))[{selector}"
    return f"outputs['step{source_step}'][{source_output!r}]"


def _utility_call_lines(idx: int, symbol: dict[str, Any], call_args_by_name: dict[str, str], param_names: list[str] | None = None) -> list[str]:
    kind = symbol.get("utility_kind")
    param_names = param_names or _param_names(symbol)
    if _utility_codegen is not None:
        try:
            return _utility_codegen(kind, idx, call_args_by_name, param_names)
        except Exception:
            pass
    if kind == "dict_key":
        source = call_args_by_name.get("source", "None")
        key = call_args_by_name.get("key", "None")
        default = call_args_by_name.get("default", "None")
        return [
            f"        _source = {source}",
            f"        _key = {key}",
            f"        _default = {default}",
            f"        step{idx}_result = _source.get(_key, _default) if hasattr(_source, 'get') else _source[_key]",
            f"        step{idx}_outputs = {{'value': step{idx}_result}}",
        ]
    if kind == "list_item":
        source = call_args_by_name.get("source", "None")
        index = call_args_by_name.get("index", "0")
        return [
            f"        _source = {source}",
            f"        _index = {index}",
            f"        step{idx}_result = _source[int(_index)]",
            f"        step{idx}_outputs = {{'item': step{idx}_result}}",
        ]
    if kind == "make_dict":
        lines = [f"        step{idx}_result = {{}}"]
        for key_name in sorted([p for p in param_names if p.startswith('key_')], key=lambda n: int(n.split('_', 1)[1]) if n.split('_', 1)[1].isdigit() else 9999):
            suffix = key_name.split('_', 1)[1]
            lines.append(f"        step{idx}_result[{call_args_by_name.get(key_name, 'None')}] = {call_args_by_name.get('value_' + suffix, 'None')}")
        lines.append(f"        step{idx}_outputs = {{'dict': step{idx}_result}}")
        return lines
    raise RuntimeError(f"Unknown utility node kind: {kind}")


def generate_pipeline_code_from_graph(name: str, goal: str, steps: list[dict[str, Any]], view=None) -> str:
    ordered_steps = _graph_order(view, steps)
    action_steps = {
        str(step.get("id") or (step.get("symbol") or {}).get("name") or ""): index
        for index, step in enumerate(ordered_steps, start=1)
    }
    data_links = _graph_data_links(view)
    flow_links = _graph_flow_links(view)
    link_map = _link_map_for_order(data_links)
    uses_github = any(
        "github" in str((s.get("symbol") or {}).get("name", "")).lower()
        or "github" in str((s.get("symbol") or {}).get("file_path", "")).lower()
        for s in ordered_steps
    )
    fn_name = workflow_function_name(name, uses_github_ingest=uses_github)
    has_pipeline_operations = any(
        (step.get("symbol") or {}).get("pipeline_operation") == "dcc_operation"
        for step in ordered_steps
    )
    has_maya_fbx_to_engine = any(
        str((step.get("symbol") or {}).get("provider_id") or (step.get("symbol") or {}).get("host") or "").lower() == "maya"
        and (step.get("symbol") or {}).get("operation") == "animation.fbx_to_engine"
        for step in ordered_steps
    )
    pipeline_hosts = list(dict.fromkeys(
        str((step.get("symbol") or {}).get("provider_id") or (step.get("symbol") or {}).get("host") or "").lower()
        for step in ordered_steps
        if (step.get("symbol") or {}).get("pipeline_operation") == "dcc_operation"
        and str((step.get("symbol") or {}).get("provider_id") or (step.get("symbol") or {}).get("host") or "").lower()
        != "tech_connector"
    ))
    needs_bridge_payload = False
    pipeline_callables: dict[str, list[str]] = {}
    pipeline_context_checks: list[dict[str, Any]] = []
    for step_index, step in enumerate(ordered_steps, start=1):
        symbol = step.get("symbol") or {}
        if symbol.get("pipeline_operation") != "dcc_operation":
            continue
        if symbol.get("operation") == "script.run":
            needs_bridge_payload = True
        host = str(symbol.get("provider_id") or symbol.get("host") or "").lower()
        callable_name = str(symbol.get("function_path") or "").strip()
        if host in pipeline_hosts and callable_name:
            pipeline_callables.setdefault(host, [])
            if callable_name not in pipeline_callables[host]:
                pipeline_callables[host].append(callable_name)
        context_params = {
            key: value
            for key, value in dict(step.get("literal_values") or {}).items()
            if _has_pipeline_context(value)
        }
        if host in pipeline_hosts and context_params:
            pipeline_context_checks.append({"step": step_index, "host": host, "params": context_params})

    function_params = []
    step_param_names = {}
    for idx, step in enumerate(ordered_steps, start=1):
        linked_inputs = {target_input for (target_step, target_input), _src in link_map.items() if target_step == idx}
        literal_values = step.get("literal_values") or {}
        for param in _param_specs(step):
            param_name = str(param.get("name") or "")
            if param_name in linked_inputs:
                continue
            if param_name in literal_values:
                continue
            if _param_has_default(param):
                continue
            arg_name = f"step{idx}_{param_name}"
            step_param_names[(idx, param_name)] = arg_name
            function_params.append(f"{arg_name}=None")

    runtime_params = [
        "session_ports=None",
        "require_live_preflight=True",
        "operation_timeout_seconds=120.0",
    ] if has_pipeline_operations else []
    if has_maya_fbx_to_engine:
        # HIK characterization, control bake, scene reopen, and clean FBX
        # export are one host operation. Keep its bound independently tunable
        # without slowing unrelated import/readback stages.
        runtime_params.append("maya_fbx_to_engine_timeout_seconds=300.0")
    lines = [
        '"""Generated pipeline.',
        f"Goal: {goal}",
        "",
        "Flow edges control execution order only.",
        "Data edges bind return/output values into downstream function arguments.",
        '"""',
        "",
        "import importlib",
        "import json",
        "import time",
        "import traceback",
        "",
    ]
    if needs_bridge_payload:
        lines += [
            "def _tc_bridge_payload(response):",
            "    ok, payload = response if isinstance(response, tuple) and len(response) == 2 else (True, response)",
            "    if not ok:",
            "        raise RuntimeError(str(payload))",
            "    if isinstance(payload, dict):",
            "        if payload.get('ok') is False:",
            "            detail = '\\n'.join(str(value) for value in (payload.get('error'), payload.get('traceback'), payload.get('python_stderr')) if value) or str(payload)",
            "            raise RuntimeError(str(detail))",
            "        for key in ('python_result', 'result', 'data'):",
            "            nested = payload.get(key)",
            "            if isinstance(nested, dict):",
            "                return nested",
            "        text = payload.get('python_stdout') or payload.get('stdout') or payload.get('raw')",
            "        if text:",
            "            payload = text",
            "        else:",
            "            return payload",
            "    if isinstance(payload, str):",
            "        for line in reversed([line.strip() for line in payload.splitlines() if line.strip()]):",
            "            try:",
            "                parsed = json.loads(line)",
            "                if isinstance(parsed, dict):",
            "                    return parsed",
            "            except (TypeError, ValueError):",
            "                continue",
            "    return {'result': payload}",
            "",
        ]
    lines += [
        f"def {fn_name}({', '.join([*runtime_params, *function_params])}):",
        "    global _TC_PIPELINE_LAST_TRACE",
        "    results = {}",
        "    outputs = {}",
        "    trace = []",
        "    _TC_PIPELINE_LAST_TRACE = trace",
    ]
    if has_pipeline_operations:
        lines += [
            f"    _tc_pipeline_hosts = {pipeline_hosts!r}",
            f"    _tc_pipeline_callables = {pipeline_callables!r}",
            "    _tc_session_ports = dict(session_ports or {})",
            "    if require_live_preflight and _tc_pipeline_hosts:",
            "        from tech_connector.game_engine.integration.pipeline_execution_preflight_service import resolve_pipeline_session_ports",
            "        _tc_session_ports = resolve_pipeline_session_ports(",
            "            _tc_pipeline_hosts, session_ports=_tc_session_ports,",
            "            callables_by_host=_tc_pipeline_callables,",
            "            timeout_seconds=operation_timeout_seconds,",
            "        )",
        ]
        if pipeline_context_checks:
            lines += [
                f"    _tc_context_checks = {{row['step']: row for row in {pipeline_context_checks!r}}}",
                "    _tc_resolved_context = {}",
                "    if require_live_preflight:",
                "        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import resolve_pipeline_context_params",
                "        # Only stage 1 can be checked before execution. Later stages may",
                "        # depend on imports or edits that create their scene context.",
                "        if 1 in _tc_context_checks:",
                "            _tc_check = _tc_context_checks[1]",
                "            _tc_resolved_context[1] = resolve_pipeline_context_params(",
                "                _tc_check['params'], host=_tc_check['host'],",
                "                session_port=_tc_session_ports.get(_tc_check['host']),",
                "                timeout_seconds=operation_timeout_seconds,",
                "            )",
            ]
    if flow_links:
        lines.append(f"    flow_links = {flow_links!r}")
    if not ordered_steps:
        lines.append("    return results")
        return "\n".join(lines)

    for idx, step in enumerate(ordered_steps, start=1):
        symbol = step.get("symbol") or {}
        param_specs = _param_specs(step)
        params = [str(param.get("name") or "") for param in param_specs]
        params_by_name = {str(param.get("name") or ""): param for param in param_specs}
        output_names = _output_names(symbol)
        literal_values = step.get("literal_values") or {}
        utility_kind = symbol.get("utility_kind")

        lines += [
            "",
            f"    # Step {idx}: {symbol.get('name', 'unknown')} ({symbol.get('kind', 'function')})",
            f"    print('[Pipeline {idx}/{len(ordered_steps)}] START {str(symbol.get('provider_id') or symbol.get('host') or 'local').upper()}: {symbol.get('name', 'unknown')}')",
            "    try:",
            f"        _step{idx}_started = time.perf_counter()",
        ]
        call_args = []
        call_args_by_name = {}
        for param_name in params:
            linked = link_map.get((idx, param_name))
            if linked:
                source_step, source_output = linked
                expr = _output_expr(source_step, source_output)
            elif param_name in literal_values:
                expr = _pipeline_literal_expr(literal_values.get(param_name), action_steps)
            elif _param_has_default(params_by_name[param_name]):
                # Leave untouched optional arguments out of the invocation so
                # Python applies the callable's real default. In particular,
                # never replace a string default such as "origin" with None.
                continue
            else:
                expr = step_param_names.get((idx, param_name), f"step{idx}_{param_name}")
            call_args_by_name[param_name] = expr
            call_args.append(f"{param_name}={expr}")

        if utility_kind:
            lines.extend(_utility_call_lines(idx, symbol, call_args_by_name, params))
        elif symbol.get("pipeline_operation") == "dcc_operation" and symbol.get("operation") == "script.run":
            host_name = str(symbol.get("provider_id") or symbol.get("host") or "").lower()
            code_expr = call_args_by_name.get("code", "''")
            output_names = output_names or ["result"]
            bridge_imports = {
                "maya": "from tech_connector.bridges.maya.maya_bridge import MayaBridge as _DccBridge",
                "blender": "from tech_connector.bridges.blender.blender_bridge import BlenderBridge as _DccBridge",
                "unreal": "from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge as _DccBridge",
            }
            bridge_import = bridge_imports.get(host_name)
            if not bridge_import:
                raise RuntimeError(f"Unsupported DCC pipeline host: {host_name or 'unknown'}")
            runtime_pairs = [
                (param_name, expr)
                for param_name, expr in call_args_by_name.items()
                if param_name != "code"
            ]
            lines += [
                f"        {bridge_import}",
                f"        _script_source = {code_expr}",
                "        _script_vars = {}",
            ]
            for param_name, expr in runtime_pairs:
                lines.append(f"        _script_vars[{param_name!r}] = {expr}")
            lines += [
                "        _prefix = ''.join(f'{key} = {value!r}\\n' for key, value in _script_vars.items())",
            ]
            if host_name == "unreal":
                lines += [
                    f"        _bridge = _DccBridge(forced_port=_tc_session_ports.get({host_name!r}))",
                    "        _bridge_response = _bridge.execute_python(_prefix + _script_source, timeout=operation_timeout_seconds, reset_globals=True)",
                ]
            else:
                lines += [
                    "        _bridge = _DccBridge()",
                    f"        _session_port = _tc_session_ports.get({host_name!r})",
                    "        if _session_port is not None:",
                    "            _bridge_response = _bridge.execute_on_port(_prefix + _script_source, port=int(_session_port), timeout=operation_timeout_seconds)",
                    "        else:",
                    "            _bridge_response = _bridge.execute(_prefix + _script_source, timeout=operation_timeout_seconds)",
                ]
            lines += [
                f"        step{idx}_result = _tc_bridge_payload(_bridge_response)",
                f"        step{idx}_outputs = {{}}",
            ]
            for out_name in output_names:
                fallback_param = "fbx_path" if out_name == "fbx_path" else out_name
                lines.append(
                    f"        step{idx}_outputs[{out_name!r}] = "
                    f"step{idx}_result.get({out_name!r}, _script_vars.get({fallback_param!r}))"
                )
                lines.append(
                    f"        if step{idx}_outputs[{out_name!r}] is None:"
                )
                lines.append(
                    f"            raise RuntimeError('DCC stage did not return required output: {out_name}')"
                )
        elif symbol.get("pipeline_operation") == "dcc_operation" and symbol.get("operation") == "scene.find_joint":
            name_expr = call_args_by_name.get("name", "None")
            output_names = output_names or ["result"]
            lines += [
                "        import maya.cmds as cmds",
                f"        _joint_name = {name_expr}",
                "        if not cmds.objExists(_joint_name):",
                "            raise RuntimeError('Maya joint not found: ' + str(_joint_name))",
                f"        step{idx}_result = _joint_name",
                f"        step{idx}_outputs = {{{output_names[0]!r}: step{idx}_result}}",
            ]
        elif symbol.get("pipeline_operation") == "dcc_operation":
            host_name = str(symbol.get("provider_id") or symbol.get("host") or "").lower()
            operation_name = str(symbol.get("operation") or "")
            callable_path = str(symbol.get("function_path") or "")
            stage_timeout = (
                "maya_fbx_to_engine_timeout_seconds"
                if host_name == "maya" and operation_name == "animation.fbx_to_engine"
                else "operation_timeout_seconds"
            )
            lines += [
                "        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation",
                f"        _operation_params = {{{', '.join(f'{name!r}: {expr}' for name, expr in call_args_by_name.items())}}}",
                *(
                    [
                        f"        if require_live_preflight and {idx} in _tc_context_checks and {idx} not in _tc_resolved_context:",
                        f"            _tc_check = _tc_context_checks[{idx}]",
                        f"            _tc_resolved_context[{idx}] = resolve_pipeline_context_params(",
                        "                _tc_check['params'], host=_tc_check['host'],",
                        "                session_port=_tc_session_ports.get(_tc_check['host']),",
                        "                timeout_seconds=operation_timeout_seconds,",
                        "            )",
                        f"        _operation_params.update(_tc_resolved_context.get({idx}, {{}}))",
                    ] if pipeline_context_checks else []
                ),
                f"        step{idx}_result = execute_pipeline_operation(",
                f"            {host_name!r}, {operation_name!r}, {callable_path!r}, _operation_params,",
                f"            session_port=_tc_session_ports.get({host_name!r}),",
                f"            timeout_seconds={stage_timeout},",
                "        )",
                f"        step{idx}_outputs = {{}}",
            ]
            for out_name in output_names:
                fallback_params = {
                    "fbx_path": ("export_path", "output_path", "filepath"),
                    "usd_path": ("export_path", "output_path", "filepath"),
                    "abc_path": ("export_path", "output_path", "filepath"),
                }.get(out_name, ())
                fallback_expression = "None"
                for param_name in fallback_params:
                    if param_name in call_args_by_name:
                        fallback_expression = f"_operation_params.get({param_name!r})"
                        break
                lines.append(
                    f"        step{idx}_outputs[{out_name!r}] = "
                    f"step{idx}_result.get({out_name!r}, {fallback_expression})"
                )
                lines.append(f"        if step{idx}_outputs[{out_name!r}] is None:")
                lines.append(
                    f"            raise RuntimeError('DCC stage did not return required output: {out_name}')"
                )
        else:
            file_path = (symbol.get("file_path") or "").replace("\\", "/")
            module, attr = _module_and_attr(symbol)
            is_absolute = False
            if file_path:
                import os
                is_absolute = os.path.isabs(file_path)
            
            if is_absolute:
                lines += [
                    "        import importlib.util",
                    f"        spec = importlib.util.spec_from_file_location('step{idx}_mod', {file_path!r})",
                    "        module = importlib.util.module_from_spec(spec)",
                    "        spec.loader.exec_module(module)",
                    f"        target = getattr(module, {attr!r})",
                ]
            elif module:
                lines += [
                    f"        module = importlib.import_module({module!r})",
                    "        importlib.reload(module)",
                    f"        target = getattr(module, {attr!r})",
                ]
            else:
                lines += [
                    f"        target = globals().get({attr!r})",
                    "        if target is None:",
                    f"            raise RuntimeError('Could not resolve local callable: {attr}')",
                ]
            callable_name = _safe_identifier(attr, "target")
            if callable_name != "target":
                lines.append(f"        {callable_name} = target")
                lines.append(f"        step{idx}_result = {callable_name}({', '.join(call_args)})")
            else:
                lines.append(f"        step{idx}_result = target({', '.join(call_args)})")
            if not output_names:
                lines.append(f"        step{idx}_outputs = {{}}")
            elif len(output_names) == 1:
                lines.append(f"        step{idx}_outputs = {{{output_names[0]!r}: step{idx}_result}}")
            else:
                lines.append(f"        step{idx}_outputs = {{}}")
                lines.append(f"        if not isinstance(step{idx}_result, (tuple, list)):")
                lines.append(f"            raise RuntimeError('Step {idx} expected multiple outputs but returned a single value')")
                for out_index, out_name in enumerate(output_names):
                    safe_name = _safe_identifier(out_name, f"output_{out_index + 1}")
                    lines.append(f"        {safe_name} = step{idx}_result[{out_index}]")
                    lines.append(f"        step{idx}_outputs[{out_name!r}] = {safe_name}")
        lines += [
            f"        outputs['step{idx}'] = step{idx}_outputs",
            f"        results['step{idx}'] = step{idx}_result",
            f"        print(f'[Pipeline {idx}/{len(ordered_steps)}] COMPLETE {str(symbol.get('provider_id') or symbol.get('host') or 'local').upper()}: {symbol.get('name', 'unknown')} ({{(time.perf_counter() - _step{idx}_started) * 1000.0:.1f}} ms)')",
            f"        trace.append({{'step': {idx}, 'name': {symbol.get('name', 'unknown')!r}, 'host': {str(symbol.get('provider_id') or symbol.get('host') or '')!r}, 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step{idx}_started) * 1000.0, 3), 'rollback': step{idx}_result.get('rollback') if isinstance(step{idx}_result, dict) else None, 'outputs': step{idx}_outputs, 'result': step{idx}_result}})",
            "    except Exception as e:",
            f"        print(f'[Pipeline {idx}/{len(ordered_steps)}] FAILED {str(symbol.get('provider_id') or symbol.get('host') or 'local').upper()}: {symbol.get('name', 'unknown')} - {{e}}')",
            f"        trace.append({{'step': {idx}, 'name': {symbol.get('name', 'unknown')!r}, 'host': {str(symbol.get('provider_id') or symbol.get('host') or '')!r}, 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step{idx}_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)}})",
            f"        print(f'Step {idx} failed: {{e}}')",
            "        traceback.print_exc()",
            "        raise",
        ]
    lines += [
        "",
        f"    print('[Pipeline] COMPLETE: {len(ordered_steps)} stage(s) succeeded')",
        f"    return results.get('step{len(ordered_steps)}')",
    ]
    return "\n".join(lines)

