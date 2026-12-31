"""Verify host API calls and properties against known contracts."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from tech_connector.services.project_edit.source.symbols import _dotted_name

_HOST_RUNTIME_MODULES = {
    "bpy",
    "hou",
    "maya",
    "pyfbsdk",
    "substance_painter",
    "unreal",
}


def _real_unreal_get_asset_tools_targets(tree: ast.AST) -> set[str]:
    """Collect `get_asset_tools` call sites that need API-ownership validation."""

    candidates: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id == "get_asset_tools":
            candidates.add("get_asset_tools")
            continue
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "get_asset_tools"
        ):
            candidates.add(ast.unparse(node.func.value))
    return candidates


def _validated_api_membership_call_chain(call_base: str, module_name: str = "unreal") -> bool:
    """Resolve `unreal.<owner>.get_asset_tools` against a real Unreal module, if available."""

    try:
        unreal_module = __import__(module_name)
    except Exception:
        return False

    segments = [segment.strip() for segment in call_base.split(".") if segment.strip()]
    if len(segments) < 2 or segments[0] != module_name:
        return False

    owner = unreal_module
    for segment in segments[1:]:
        if not hasattr(owner, segment):
            return False
        try:
            owner = getattr(owner, segment)
        except Exception:
            return False
    return hasattr(owner, "get_asset_tools")


def _invalid_unreal_get_asset_tools_calls(tree: ast.AST) -> tuple[list[str], list[str]]:
    """Find Unreal `get_asset_tools` calls that appear invalid or unverified."""

    candidates = _real_unreal_get_asset_tools_targets(tree)
    invalid: list[str] = []
    unverifiable: list[str] = []
    for call_expr in sorted(candidates):
        if call_expr == "get_asset_tools":
            invalid.append(call_expr)
            continue
        if not call_expr.startswith("unreal."):
            invalid.append(call_expr + ".get_asset_tools")
            continue
        if not _validated_api_membership_call_chain(call_expr):
            try:
                __import__("unreal")
            except Exception:
                unverifiable.append(f"{call_expr}.get_asset_tools")
            else:
                invalid.append(f"{call_expr}.get_asset_tools")
    return sorted(invalid), sorted(unverifiable)


def _infer_explicit_runtime_api_requests(request_prompt: str) -> set[str]:
    """Infer exact runtime API names requested in prompt text."""

    text = str(request_prompt or "")
    if not text:
        return set()

    request_paths: set[str] = set()
    for module in sorted(_HOST_RUNTIME_MODULES):
        pattern = rf"\b{re.escape(module)}\.[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){{1,4}}\b"
        request_paths.update(match.group(0) for match in re.finditer(pattern, text, flags=re.IGNORECASE))
    return request_paths


def _runtime_api_calls_in_tree(tree: ast.AST) -> set[str]:
    """Collect explicitly written runtime dot-chains from call expressions."""

    call_paths: set[str] = set()
    imported_runtime_bindings: dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        runtime_root = node.module.split(".", 1)[0]
        if runtime_root not in _HOST_RUNTIME_MODULES:
            continue
        for alias in node.names:
            if alias.name == "*":
                continue
            imported_runtime_bindings[alias.asname or alias.name] = (
                f"{node.module}.{alias.name}"
            )
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        parts: list[str] = []
        cursor = func
        while isinstance(cursor, ast.Attribute):
            parts.append(cursor.attr)
            cursor = cursor.value
        if not isinstance(cursor, ast.Name):
            continue
        if cursor.id in _HOST_RUNTIME_MODULES:
            root = cursor.id
        elif cursor.id in imported_runtime_bindings:
            root = imported_runtime_bindings[cursor.id]
        else:
            continue
        if not parts:
            continue
        call_paths.add(".".join([root] + list(reversed(parts))))
    return call_paths


def _runtime_api_paths_in_tree(tree: ast.AST) -> set[str]:
    """Collect every qualified host attribute chain used by generated code."""

    paths: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        parts: list[str] = []
        cursor: ast.AST = node
        while isinstance(cursor, ast.Attribute):
            parts.append(cursor.attr)
            cursor = cursor.value
        if (
            isinstance(cursor, ast.Name)
            and cursor.id in _HOST_RUNTIME_MODULES
            and parts
        ):
            paths.add(".".join([cursor.id, *reversed(parts)]))
    return paths


def _dynamic_host_api_member_issues(tree: ast.AST) -> list[str]:
    """Reject unverified dynamic member names on host-integrated callables."""

    issues: list[str] = []
    for function in [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and _runtime_api_paths_in_tree(node)
    ]:
        dynamic_members = [
            call
            for call in ast.walk(function)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id in {"getattr", "hasattr"}
            and len(call.args) >= 2
            and not (
                isinstance(call.args[1], ast.Constant)
                and isinstance(call.args[1].value, str)
            )
        ]
        if dynamic_members:
            issues.append(
                f"[scope:callable][owner:{function.name}] "
                "Host API member names must be exact indexed "
                "members, not dynamically constructed getattr/hasattr names. "
                "Replace the dynamic lookup with an explicit normalized-input "
                "mapping whose values are exact verified enum or API members, "
                "and reject unknown keys"
            )
    return issues


def _official_unreal_call_signature_issues(tree: ast.AST) -> list[str]:
    """Validate Unreal call arity against cached authoritative signatures."""

    try:
        from tech_connector.bridges.unreal.unreal_api_docs import (
            lookup_official_unreal_api,
        )
    except Exception:
        return []

    def parameter_contract(signature: str) -> tuple[list[str], int, int] | None:
        match = re.search(r"\((.*)\)\s*(?:→|$)", signature)
        if not match:
            return None
        parameters = [
            value.strip()
            for value in match.group(1).split(",")
            if value.strip()
        ]
        names = [
            re.split(r"\s*(?::|=|\s)\s*", value, maxsplit=1)[0]
            for value in parameters
        ]
        required = sum(
            1
            for value in parameters
            if "=" not in value and not value.startswith(("*", "/"))
        )
        maximum = sum(
            1 for value in parameters if not value.startswith(("*", "/"))
        )
        return names, required, maximum

    issues: list[str] = []
    functions: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []
    for top_level in tree.body:
        if isinstance(top_level, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append((top_level.name, top_level))
        elif isinstance(top_level, ast.ClassDef):
            functions.extend(
                (f"{top_level.name}.{method.name}", method)
                for method in top_level.body
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
            )

    for owner, function in functions:
        local_api_owners: dict[str, str] = {}
        for assignment in ast.walk(function):
            if not isinstance(assignment, (ast.Assign, ast.AnnAssign)):
                continue
            value = assignment.value
            if not isinstance(value, ast.Call):
                continue
            called_path = _dotted_name(value.func, root="unreal")
            if not called_path:
                continue
            evidence = lookup_official_unreal_api(called_path)
            return_match = re.search(
                r"→\s*([A-Za-z_][A-Za-z0-9_]*)",
                str((evidence or {}).get("signature") or ""),
            )
            if not return_match:
                continue
            targets = (
                assignment.targets
                if isinstance(assignment, ast.Assign)
                else [assignment.target]
            )
            for target in targets:
                if isinstance(target, ast.Name):
                    local_api_owners[target.id] = (
                        f"unreal.{return_match.group(1)}"
                    )

        for call in [
            node for node in ast.walk(function) if isinstance(node, ast.Call)
        ]:
            api_path = _dotted_name(call.func, root="unreal")
            if (
                not api_path
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id in local_api_owners
            ):
                api_path = (
                    f"{local_api_owners[call.func.value.id]}.{call.func.attr}"
                )
            if not api_path:
                continue
            evidence = lookup_official_unreal_api(api_path)
            signature = str((evidence or {}).get("signature") or "")
            if not evidence or not evidence.get("authoritative_signature"):
                continue
            contract = parameter_contract(signature)
            if contract is None:
                continue
            parameter_names, minimum, maximum = contract
            supplied = len(call.args) + len(call.keywords)
            unknown_keywords = sorted(
                keyword.arg
                for keyword in call.keywords
                if keyword.arg
                and keyword.arg not in parameter_names
            )
            if minimum <= supplied <= maximum and not unknown_keywords:
                continue
            detail = (
                f"expects {minimum}..{maximum} argument(s), received {supplied}"
            )
            if unknown_keywords:
                detail += (
                    "; unknown keyword(s): " + ", ".join(unknown_keywords)
                )
            issues.append(
                f"[scope:callable][owner:{owner}] {api_path} {detail}. "
                f"Authoritative signature: {signature}"
            )
    return sorted(set(issues))


def _official_unreal_editor_property_issues(
    tree: ast.AST,
    request_prompt: str,
) -> list[str]:
    """Validate string-based Unreal editor properties against official docs."""

    try:
        from tech_connector.bridges.unreal.unreal_api_docs import (
            lookup_official_unreal_api,
        )
    except Exception:
        return []

    prompt_lower = str(request_prompt or "").casefold()
    owner_candidates = [
        owner
        for token, owner in (
            ("texture", "Texture"),
            ("material", "Material"),
            ("static mesh", "StaticMesh"),
            ("skeletal mesh", "SkeletalMesh"),
        )
        if token in prompt_lower
    ]
    if not owner_candidates:
        return []

    issues: list[str] = []
    for function in (
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ):
        property_calls = [
            node
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"set_editor_property", "get_editor_property"}
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ]
        for call in property_calls:
            accessor = call.func.attr
            literal = str(call.args[0].value)
            snake = re.sub(
                r"(?<!^)(?=[A-Z])",
                "_",
                literal,
            ).casefold()
            member_candidates = list(dict.fromkeys([
                literal.casefold(),
                snake,
            ]))
            evidence = None
            for owner in owner_candidates:
                for member in member_candidates:
                    evidence = lookup_official_unreal_api(
                        f"unreal.{owner}.{member}",
                        timeout=3.0,
                    )
                    if evidence:
                        break
                if evidence:
                    break
            if not evidence:
                getter_name = f"get_{snake}"
                getter_evidence = None
                if accessor == "get_editor_property":
                    for owner in [*owner_candidates, "Object"]:
                        getter_evidence = lookup_official_unreal_api(
                            f"unreal.{owner}.{getter_name}",
                            timeout=3.0,
                        )
                        if getter_evidence:
                            break
                if getter_evidence:
                    issues.append(
                        f"[scope:callable][owner:{function.name}] "
                        f"get_editor_property uses unverified literal `{literal}`; "
                        f"use verified Unreal getter `{getter_name}()`. "
                        f"Authoritative source: "
                        f"{getter_evidence.get('source') or ''}"
                    )
                else:
                    issues.append(
                        f"[scope:callable][owner:{function.name}] {accessor} "
                        f"uses unverified Unreal property literal `{literal}`; "
                        "no authoritative property evidence was found"
                    )
                continue
            canonical = str(
                evidence.get("canonical_qualified_name")
                or evidence.get("qualified_name")
                or ""
            ).rsplit(".", 1)[-1]
            if canonical and canonical != literal:
                issues.append(
                    f"[scope:callable][owner:{function.name}] "
                    f"{accessor} uses `{literal}`, expected the exact "
                    f"official Unreal property `{canonical}`. "
                    f"Authoritative source: {evidence.get('source') or ''}"
                )
    return sorted(set(issues))


def _bridge_query_unreal_api_contract(api_path: str, project_root: str | None) -> bool | None:
    """
    Validate Unreal Python API paths from indexed capability/metadata sources.

    Returns True when an indexed entry matches api_path, False when the index is
    empty for the query, and None when metadata lookup is unavailable.
    """

    if not api_path:
        return None
    try:
        from tech_connector.services.unreal.capability_graph_service import resolve_unreal_graph_item
    except Exception:
        return None

    try:
        lookup = resolve_unreal_graph_item(api_path, project_root=project_root, sync=False)
    except Exception:
        return None

    if not isinstance(lookup, dict) or not lookup.get("success"):
        return None

    lowered_target = api_path.strip().lower()
    candidate_keys = ("functions", "capabilities", "symbols", "python_api")
    candidate_rows: list[dict[str, Any]] = []
    for key in candidate_keys:
        rows = lookup.get(key) or []
        candidate_rows.extend(row for row in rows if isinstance(row, dict))

    if not candidate_rows:
        return None

    for row in candidate_rows:
        values = {
            str(row.get("qualified_name") or "").strip().lower(),
            str(row.get("name") or "").strip().lower(),
            str(row.get("symbol_key") or "").strip().lower(),
            str(row.get("entrypoint") or "").strip().lower(),
        }
        if any(
            value
            and (value == lowered_target or value.startswith(f"{lowered_target}.") or lowered_target.startswith(f"{value}."))
            for value in values
        ):
            return True
    return None


_RUNTIME_API_VALIDATION_CACHE: dict[tuple[str, str], bool | None] = {}


def _prime_runtime_api_validation_cache(
    api_paths: set[str],
    project_root: str | None,
) -> None:
    """Resolve qualified Unreal APIs in one exact indexed lookup pass."""

    unreal_paths = sorted(
        path for path in api_paths if str(path).startswith("unreal.")
    )
    if not unreal_paths:
        return
    try:
        from tech_connector.services.unreal.capability_graph_service import (
            validate_unreal_api_paths,
        )

        resolved = validate_unreal_api_paths(unreal_paths, project_root)
    except Exception:
        resolved = {path: None for path in unreal_paths}
    try:
        from tech_connector.services.symbol_evidence_service import (
            resolve_runtime_api_evidence,
        )

        for path in unreal_paths:
            if resolved.get(path) is True:
                continue
            official = resolve_runtime_api_evidence(
                path,
                project_root=project_root or "",
                allow_official_research=True,
            )
            if official is True:
                resolved[path] = True
    except Exception:
        pass
    root_key = str(Path(project_root).resolve()) if project_root else ""
    for path in unreal_paths:
        _RUNTIME_API_VALIDATION_CACHE[(root_key, path)] = resolved.get(path)


def _resolved_runtime_chain_exists(
    api_path: str,
    *,
    project_root: str | None = None,
) -> bool | None:
    """
    Resolve a runtime dot-chain without guessing.

    Returns:
        True: chain exists in imported runtime module.
        False: runtime is importable and chain is missing.
        None: runtime module unavailable in this environment.
    """

    parts = [part for part in (api_path or "").strip().split(".") if part]
    if len(parts) < 2:
        return None
    root = parts[0]
    root_key = str(Path(project_root).resolve()) if project_root else ""
    cache_key = (root_key, api_path)
    if cache_key in _RUNTIME_API_VALIDATION_CACHE:
        return _RUNTIME_API_VALIDATION_CACHE[cache_key]
    if root in _HOST_RUNTIME_MODULES and project_root:
        try:
            from tech_connector.services.symbol_evidence_service import (
                resolve_runtime_api_evidence,
            )

            evidenced = resolve_runtime_api_evidence(
                api_path,
                project_root=project_root,
                allow_official_research=True,
            )
            if evidenced is not None:
                _RUNTIME_API_VALIDATION_CACHE[cache_key] = evidenced
                return evidenced
        except Exception:
            pass
    if root == "unreal":
        bridged = _bridge_query_unreal_api_contract(api_path, project_root)
        if bridged is not None:
            _RUNTIME_API_VALIDATION_CACHE[cache_key] = bridged
            return bridged

    if root in _HOST_RUNTIME_MODULES:
        module_obj = sys.modules.get(root)
        if module_obj is None:
            return None
    else:
        try:
            module_obj = __import__(root)
        except Exception:
            return None

    current = module_obj
    for part in parts[1:]:
        if not hasattr(current, part):
            return False
        try:
            current = getattr(current, part)
        except Exception:
            return False
    return True


def _invalid_runtime_api_contracts(
    request_prompt: str,
    tree: ast.AST | None = None,
    *,
    project_root: str | None = None,
) -> tuple[list[str], list[str]]:
    """
    Cross-check explicitly requested runtime APIs against live introspection.

    Returns (invalid, unverifiable) paths.
    """

    contracts = set(_infer_explicit_runtime_api_requests(request_prompt))
    if tree is not None:
        contracts.update(_runtime_api_paths_in_tree(tree))
    invalid: list[str] = []
    unverifiable: list[str] = []

    def owned_contract(api_path: str) -> str:
        if tree is None:
            return api_path
        owners: list[str] = []
        for top_level in tree.body:
            if isinstance(
                top_level,
                (ast.FunctionDef, ast.AsyncFunctionDef),
            ) and api_path in _runtime_api_paths_in_tree(top_level):
                owners.append(top_level.name)
            elif isinstance(top_level, ast.ClassDef):
                owners.extend(
                    f"{top_level.name}.{method.name}"
                    for method in top_level.body
                    if isinstance(
                        method,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and api_path in _runtime_api_paths_in_tree(method)
                )
        return (
            f"[scope:callable][owner:{owners[0]}] {api_path}"
            if len(owners) == 1
            else api_path
        )

    for api_path in sorted(contracts):
        result = _resolved_runtime_chain_exists(api_path, project_root=project_root)
        if result is True:
            continue
        if result is None:
            unverifiable.append(owned_contract(api_path))
        else:
            invalid.append(owned_contract(api_path))

    return invalid, unverifiable


def _imported_call_api_contracts(
    tree: ast.AST,
    *,
    current_module: str,
    candidate_module_trees: dict[str, ast.Module],
    project_root: str | None = None,
) -> tuple[list[str], list[str]]:
    """Validate calls rooted in imports without guessing missing API members."""

    imports: dict[str, str] = {}
    package_parts = current_module.split(".")[:-1]
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports[alias.asname or alias.name.split(".", 1)[0]] = (
                    alias.name if alias.asname else alias.name.split('.', 1)[0]
                )
        elif isinstance(node, ast.ImportFrom):
            relative_package = list(package_parts)
            if node.level:
                trim = max(0, node.level - 1)
                relative_package = (
                    relative_package[: len(relative_package) - trim]
                    if trim
                    else relative_package
                )
                module_name = ".".join(
                    [*relative_package, *str(node.module or "").split(".")]
                ).strip(".")
            else:
                module_name = str(node.module or "").strip(".")
            for alias in node.names:
                if alias.name == "*":
                    continue
                imports[alias.asname or alias.name] = ".".join(
                    part for part in (module_name, alias.name) if part
                )

    def expression_chain(node: ast.AST) -> list[str]:
        parts: list[str] = []
        cursor = node
        while isinstance(cursor, ast.Attribute):
            parts.append(cursor.attr)
            cursor = cursor.value
        if isinstance(cursor, ast.Name):
            parts.append(cursor.id)
            return list(reversed(parts))
        return []

    def generated_symbol_exists(path: str) -> bool | None:
        matching_module = next(
            (
                module_name
                for module_name in sorted(
                    candidate_module_trees,
                    key=len,
                    reverse=True,
                )
                if path == module_name or path.startswith(module_name + ".")
            ),
            "",
        )
        if not matching_module:
            return None
        remainder = path[len(matching_module):].strip(".").split(".")
        remainder = [part for part in remainder if part]
        if not remainder:
            return True
        current_nodes = list(candidate_module_trees[matching_module].body)
        for index, part in enumerate(remainder):
            found: ast.AST | None = None
            for candidate in current_nodes:
                names: list[str] = []
                if isinstance(candidate, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    names = [candidate.name]
                elif isinstance(candidate, (ast.Assign, ast.AnnAssign)):
                    targets = (
                        candidate.targets
                        if isinstance(candidate, ast.Assign)
                        else [candidate.target]
                    )
                    names = [
                        target.id for target in targets if isinstance(target, ast.Name)
                    ]
                elif isinstance(candidate, ast.Import):
                    names = [
                        alias.asname or alias.name.split(".", 1)[0]
                        for alias in candidate.names
                    ]
                elif isinstance(candidate, ast.ImportFrom):
                    names = [alias.asname or alias.name for alias in candidate.names]
                if part in names:
                    found = candidate
                    break
            if found is None:
                return False
            if index == len(remainder) - 1:
                return True
            if isinstance(found, ast.ClassDef):
                current_nodes = list(found.body)
            elif isinstance(found, ast.Import):
                imported = next(
                    (
                        alias for alias in found.names
                        if (alias.asname or alias.name.split(".", 1)[0]) == part
                    ),
                    None,
                )
                if imported is None:
                    return None
                import_root = (
                    imported.name if imported.asname
                    else imported.name.split(".", 1)[0]
                )
                return installed_symbol_exists(
                    ".".join([import_root, *remainder[index + 1:]])
                )
            elif isinstance(found, ast.ImportFrom) and found.module:
                imported = next(
                    (
                        alias for alias in found.names
                        if (alias.asname or alias.name) == part
                    ),
                    None,
                )
                if imported is None:
                    return None
                return installed_symbol_exists(
                    ".".join([
                        found.module, imported.name,
                        *remainder[index + 1:],
                    ])
                )
            else:
                return False
        return True

    # A staged workspace and a DCC's embedded interpreter rarely share sys.path.
    # Resolve project definitions without executing package initializers or allowing
    # an installed package with the same name to prove a missing project member.
    from functools import lru_cache
    project_dir = Path(project_root).resolve() if project_root else None

    @lru_cache(maxsize=None)
    def project_source(module: str):
        if module in candidate_module_trees:
            return True, candidate_module_trees[module], False
        if project_dir is None:
            return False, None, False
        base = project_dir.joinpath(*module.split("."))
        for source in (base / "__init__.py", base.with_suffix(".py")):
            if source.is_file():
                try:
                    if source.resolve() != source:
                        return True, None, False
                    parsed = ast.parse(source.read_bytes(), filename=str(source))
                    return True, parsed, source.name == "__init__.py"
                except (OSError, ValueError, UnicodeError, SyntaxError, RuntimeError):
                    return True, None, False
        return False, None, False

    def project_member(path: str, visited: frozenset[tuple[str, str]]) -> tuple[bool, bool | None]:
        parts = path.split(".")
        for split_at in range(len(parts) - 1, 0, -1):
            module = ".".join(parts[:split_at])
            exists, source, is_package = project_source(module)
            if not exists:
                continue
            if source is None:
                return True, None
            body = source.body
            for index in range(split_at, len(parts)):
                part = parts[index]
                for item in reversed(body):
                    if isinstance(item, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                        if item.name == part:
                            if index == len(parts) - 1:
                                return True, True
                            if not isinstance(item, ast.ClassDef):
                                return True, None
                            body = item.body
                            break
                    elif isinstance(item, (ast.Assign, ast.AnnAssign)):
                        targets = item.targets if isinstance(item, ast.Assign) else [item.target]
                        if any(isinstance(t, ast.Name) and t.id == part for t in targets):
                            return True, False if isinstance(item.value, ast.Constant) else None
                    elif isinstance(item, ast.ImportFrom):
                        for alias in item.names:
                            if (alias.asname or alias.name) != part:
                                continue
                            prefix = []
                            if item.level:
                                parent = split_at - item.level + int(is_package)
                                if parent <= 0:
                                    return True, False
                                prefix = parts[:parent]
                            if item.module:
                                prefix.extend(item.module.split("."))
                            target = ".".join([*prefix, alias.name, *parts[index + 1:]])
                            imported_name = (module, alias.asname or alias.name)
                            if imported_name in visited:
                                return True, None
                            _, result = project_member(target, visited.union({imported_name}))
                            return True, result
                else:
                    return True, False
            return True, None
        return False, None

    def installed_symbol_exists(path: str) -> bool | None:
        if project_dir is not None:
            found, result = project_member(path, frozenset())
            if found:
                return result
        parts = path.split(".")
        imported_any_owner = False
        for split_at in range(1, len(parts) + 1):
            module_name = ".".join(parts[:split_at])
            try:
                current: Any = __import__(module_name, fromlist=["*"])
            except Exception:
                continue
            imported_any_owner = True
            for part in parts[split_at:]:
                if not hasattr(current, part):
                    current = None
                    break
                try:
                    current = getattr(current, part)
                except Exception:
                    current = None
                    break
            if current is not None:
                return callable(current)

        # Host-facing internal modules can be source-valid even when importing
        # their package would execute an unavailable DCC dependency. Resolve
        # those symbols from Python source before treating an import failure as
        # evidence that the callable was invented.
        for split_at in range(len(parts) - 1, 0, -1):
            module_parts = parts[:split_at]
            remainder = parts[split_at:]
            for search_root in sys.path:
                root = Path(search_root or Path.cwd())
                source_candidates = (
                    root.joinpath(*module_parts).with_suffix(".py"),
                    root.joinpath(*module_parts, "__init__.py"),
                )
                source_path = next(
                    (candidate for candidate in source_candidates if candidate.is_file()),
                    None,
                )
                if source_path is None:
                    continue
                try:
                    source_tree = ast.parse(
                        source_path.read_text(encoding="utf-8"),
                        filename=str(source_path),
                    )
                except (OSError, UnicodeError, SyntaxError):
                    continue
                current_nodes: list[ast.stmt] = list(source_tree.body)
                for index, part in enumerate(remainder):
                    found = next(
                        (
                            candidate
                            for candidate in current_nodes
                            if isinstance(
                                candidate,
                                (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                            )
                            and candidate.name == part
                        ),
                        None,
                    )
                    if found is None:
                        break
                    if index == len(remainder) - 1:
                        return isinstance(
                            found,
                            (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                    current_nodes = (
                        list(found.body)
                        if isinstance(found, ast.ClassDef)
                        else []
                    )
                else:
                    return True
                return False
        return False if imported_any_owner else None

    parent_by_node = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }
    local_bindings: dict[ast.AST, set[str]] = {}
    global_bindings: dict[ast.AST, set[str]] = {}

    def function_local_bindings(scope: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
        if scope in local_bindings:
            return local_bindings[scope]
        names = {
            arg.arg
            for arg in (
                scope.args.posonlyargs + scope.args.args + scope.args.kwonlyargs
            )
        }
        if scope.args.vararg:
            names.add(scope.args.vararg.arg)
        if scope.args.kwarg:
            names.add(scope.args.kwarg.arg)
        global_names: set[str] = set()

        class _LocalBindingVisitor(ast.NodeVisitor):
            def visit_Name(self, node: ast.Name) -> None:
                if isinstance(node.ctx, ast.Store):
                    names.add(node.id)

            def visit_Import(self, node: ast.Import) -> None:
                names.update(alias.asname or alias.name.split(".", 1)[0] for alias in node.names)

            def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
                names.update(alias.asname or alias.name for alias in node.names)

            def visit_Global(self, node: ast.Global) -> None:
                global_names.update(node.names)

            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                names.add(node.name)

            visit_AsyncFunctionDef = visit_FunctionDef

            def visit_ClassDef(self, node: ast.ClassDef) -> None:
                names.add(node.name)

        binder = _LocalBindingVisitor()
        for statement in scope.body:
            binder.visit(statement)
        names.difference_update(global_names)
        local_bindings[scope] = names
        global_bindings[scope] = global_names
        return names

    invalid: set[str] = set()
    unresolved: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        chain = expression_chain(node.func)
        if not chain or chain[0] not in imports:
            continue
        enclosing = parent_by_node.get(node)
        shadowed_import = False
        while enclosing is not None:
            if isinstance(enclosing, (ast.FunctionDef, ast.AsyncFunctionDef)):
                bindings = function_local_bindings(enclosing)
                if chain[0] in global_bindings[enclosing]:
                    # A global declaration bypasses every enclosing closure.
                    break
                if chain[0] in bindings:
                    shadowed_import = True
                    break
            enclosing = parent_by_node.get(enclosing)
        if shadowed_import:
            # A local or captured instance shadows a module alias. Nested
            # callbacks in tests commonly close over the instance.
            continue
        imported_parts = [
            part for part in imports[chain[0]].split(".") if part
        ]
        call_tail = list(chain[1:])
        overlap = 0
        for candidate_overlap in range(
            min(len(imported_parts), len(call_tail)),
            0,
            -1,
        ):
            if (
                imported_parts[-candidate_overlap:]
                == call_tail[:candidate_overlap]
            ):
                overlap = candidate_overlap
                break
        qualified = ".".join([
            *imported_parts,
            *call_tail[overlap:],
        ])
        host_local_call = qualified.split(".", 1)[0] in _HOST_RUNTIME_MODULES
        if host_local_call:
            resolution = _resolved_runtime_chain_exists(
                qualified,
                project_root=project_root,
            )
        else:
            resolution = generated_symbol_exists(qualified)
            if resolution is None:
                resolution = installed_symbol_exists(qualified)
        if resolution is False:
            invalid.add(qualified)
        elif resolution is None and not host_local_call:
            unresolved.add(qualified)
    return sorted(invalid), sorted(unresolved)
