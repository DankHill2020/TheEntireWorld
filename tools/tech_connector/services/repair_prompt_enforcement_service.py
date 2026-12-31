"""Deterministic size and ownership enforcement for project-edit repair prompts."""

from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import re
import textwrap
from dataclasses import replace
from typing import Any


REPAIR_STAGE_KEYS = {
    "function_repair",
    "class_repair",
    "class_set_repair",
    "missing_symbol",
    "artifact_missing_symbol",
}
MAX_FUNCTION_REPAIR_CHARS = 8000
MAX_CLASS_REPAIR_CHARS = 11000

ATOMIC_REPAIR_SYSTEM_PROMPT = """Repair only the exact named Python owner from the supplied contract.
Return its complete raw Python declaration with required annotations and concrete
docstrings. No Markdown, imports, siblings, explanations or placeholder bodies.
Preserve the approved signature and unrelated working behavior. Implement ALL
owner requirements, not merely the first failure. Interpret informal wording
with the same authority as formal clauses. Use only evidenced project interfaces,
Python builtins and standard-library capabilities.
When callers must be left alone, never assign into caller-owned containers.
A requested new container must have distinct identity; preserve inputs on success
and rejection. Apply requested normalization before validation and identity checks.
Trace the result and side effects against every owner requirement before returning.
Do not invent input restrictions, defaults, API names or exception precedence.
Write docstring summaries describing actual validation, state changes and returned
values rather than repeating the callable name.
"""

ATOMIC_CLASS_SET_REPAIR_SYSTEM_PROMPT = """You repair exactly the named Python classes from supplied evidence.
Return raw Python only: the complete owned classes and only imports newly required
by those classes. No Markdown, diff, unrelated declarations, or explanation.
Preserve public signatures and decorators unless the approved contract requires
a change. Use verified project interfaces and standard-library APIs; do not invent
host or project APIs. Implement every listed failure while preserving unrelated
established behavior. Pure-Python contracts and standard-library operations do
not need external API evidence; implement them instead of returning the rejected
classes unchanged. Never invent an unverified external host or project API.
"""


def prepare_repair_stage(stage: Any) -> tuple[Any, dict[str, Any]]:
    """Enforce ownership and right-size the model context for a repair stage."""
    stage, report = enforce_repair_prompt(stage)
    if str(getattr(stage, "key", "") or "") not in REPAIR_STAGE_KEYS:
        return stage, report
    prompt_chars = len(str(getattr(stage, "system_prompt", "") or "")) + len(
        str(getattr(stage, "user_prompt", "") or "")
    )
    output_tokens = int(getattr(stage, "num_predict", 0) or 0)
    if output_tokens < 0:
        output_tokens = 1800
    required_ctx = int(math.ceil(prompt_chars / 3.0)) + max(850, output_tokens) + 384
    current_ctx = int(getattr(stage, "num_ctx", 8192) or 8192)
    adaptive_ctx = max(2048, current_ctx, required_ctx)
    if adaptive_ctx != current_ctx:
        stage = replace(stage, num_ctx=adaptive_ctx)
    report["num_ctx_before"] = current_ctx
    report["num_ctx_after"] = adaptive_ctx
    return _with_report(stage, report), report


def deterministic_repair_stage_response(stage: Any) -> str | None:
    """Require semantic repair plans to be reasoned rather than restated."""
    del stage
    return None


def validate_repair_response(stage: Any, response: str) -> str:
    """Return a deterministic rejection reason for an invalid symbol response."""
    key = str(getattr(stage, "key", "") or "")
    if key not in {
        "function_repair",
        "class_repair",
        "class_set_repair",
        "artifact_missing_symbol",
    }:
        return ""
    text = str(response or "").strip()
    if not text:
        return "empty repair response"
    if "```" in text:
        return "repair response contains Markdown instead of raw Python"
    symbols = _repair_symbols(stage, str(getattr(stage, "user_prompt", "") or ""))
    if not symbols:
        return "repair response has no exact owner contract"
    symbol = symbols[0]
    expected_names = (
        {symbol.rsplit(".", 1)[-1]}
        if key == "function_repair"
        else {value.split(".", 1)[0] for value in symbols}
    )
    expected_types = (
        (ast.FunctionDef, ast.AsyncFunctionDef)
        if key == "function_repair"
        else (
            (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            if key == "artifact_missing_symbol"
            else (ast.ClassDef,)
        )
    )
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        from tech_connector.services.source_syntax_diagnostic_service import syntax_repair_diagnostic
        return "repair response is not valid Python: " + syntax_repair_diagnostic(exc)
    extracted_nodes: list[ast.AST] | None = None
    if key == "function_repair":
        matching_callables = [
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == symbol.rsplit(".", 1)[-1]
        ]
        if len(matching_callables) == 1 and len(tree.body) == 1:
            extracted_nodes = matching_callables
    elif key in {"class_repair", "class_set_repair"}:
        matching_classes = [
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            and node.name in expected_names
        ]
        allowed_nodes = (
            (ast.ClassDef, ast.Import, ast.ImportFrom)
            if key == "class_set_repair"
            else (ast.ClassDef,)
        )
        if (
            len(matching_classes) == len(expected_names)
            and {node.name for node in matching_classes} == expected_names
            and all(
                not isinstance(node, ast.ClassDef) or node.name in expected_names
                for node in tree.body
            )
            and all(isinstance(node, allowed_nodes) for node in tree.body)
        ):
            extracted_nodes = matching_classes
    owned_nodes = (
        extracted_nodes
        if extracted_nodes is not None
        else [
            node for node in tree.body if isinstance(node, expected_types)
        ]
    )
    returned_names = {node.name for node in owned_nodes}
    if (
        extracted_nodes is None
        and len(tree.body) != len(expected_names)
    ) or returned_names != expected_names:
        return (
            "repair response must contain exactly the owned declarations: "
            + ", ".join(sorted(expected_names))
        )
    node = owned_nodes[0]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        from tech_connector.services.eager_comprehension_binding_service import eager_comprehension_binding_errors
        binding_errors = eager_comprehension_binding_errors(node)
        from tech_connector.services.local_callable_shadowing_service import local_callable_shadowing_errors
        binding_errors.extend(local_callable_shadowing_errors(node))
        if binding_errors:
            return "generated callable has a definite local binding error: " + " | ".join(binding_errors)
        from tech_connector.services.traversal_source_contract_service import missing_leaf_return_errors
        repair_metadata=dict(getattr(stage,"metadata",{}) or {})
        capsule=(repair_metadata.get('canonical_repair_contract') or {}).get('atomic_owner_capsule_payload') or repair_metadata.get('atomic_owner_capsule_payload') or {}
        clauses=[str(row.get('text') or '') for row in capsule.get('requirements',[]) if isinstance(row,dict)]
        clauses.extend((repair_metadata.get('canonical_repair_contract') or {}).get('shared_input_validation_clauses') or [])
        from tech_connector.services.reference_contract_guard_service import reference_contract_guard_errors
        canonical=repair_metadata.get('canonical_repair_contract') or {}
        verified_helpers=set()
        for signature in canonical.get('sibling_signatures') or []:
            match=re.search(r'(?:def\s+)?([A-Za-z_]\w*)\s*\(',str(signature))
            if match:verified_helpers.add(match.group(1))
        source_findings=reference_contract_guard_errors(node,clauses,delegated_names=verified_helpers)
        source_errors=[error for error in source_findings if any(marker in error for marker in ('explicit bool exclusion', 'Explicitly permitted negative input', 'Forbidden floating-point arithmetic', 'Nonterminating iterator exhaustion', 'Missing numeric value return', 'Explicit inclusive iteration boundary', 'Explicit nonpositive boundary', 'Unrequested record numeric type rejection', 'Explicit single-pass validation consumes input', 'Explicit mapping value shape mismatch')) or (not canonical.get('owner_class') and any(marker in error for marker in ('directly mutates input','prepopulates the returned per-item sequence','fixed-length nonempty sequence')))]
        if not canonical.get('owner_class'):
            from tech_connector.services.discarded_delegate_result_service import discarded_delegate_result_errors, missing_verified_delegate_errors
            dependencies=list(canonical.get('verified_dependency_contracts') or [])
            source_errors.extend(discarded_delegate_result_errors(node,clauses,dependencies))
            source_errors.extend(missing_verified_delegate_errors(node,clauses,dependencies))
            source_errors.extend(_sequential_accumulator_errors(node, clauses))
            source_errors.extend(_single_pass_preconsumption_errors(node, clauses))
            source_errors.extend(_exact_forbidden_separator_errors(node, clauses))
            source_errors.extend(_explicit_return_fallthrough_errors(node, clauses))
        if source_errors:return 'generated callable contradicts the original source contract: '+' | '.join(error.replace('Independent reference','The proposed callable') for error in source_errors)
        traversal_errors=missing_leaf_return_errors(node,clauses)
        if traversal_errors:return "generated callable contradicts an explicit traversal contract: "+" | ".join(traversal_errors)
    if key == "artifact_missing_symbol" and isinstance(
        node,
        (ast.FunctionDef, ast.AsyncFunctionDef),
    ):
        metadata = dict(getattr(stage, "metadata", {}) or {})
        objective = str(metadata.get("objective") or "")
        zero_argument_call_required = bool(
            re.search(
                rf"(?<![.\w]){re.escape(node.name)}\s*\(\s*\)",
                objective,
            )
        )
        positional = [*node.args.posonlyargs, *node.args.args]
        required_positional = max(0, len(positional) - len(node.args.defaults))
        required_keyword_only = sum(
            default is None for default in node.args.kw_defaults
        )
        if zero_argument_call_required and (
            required_positional or required_keyword_only
        ):
            return (
                f"module-level {node.name} must be callable with no arguments "
                "because the objective explicitly calls it that way"
            )
    placeholder_owners = [
        candidate.name
        for candidate in owned_nodes
        if _placeholder_owner(candidate)
    ]
    if placeholder_owners:
        if len(placeholder_owners) == 1:
            return (
                f"repair response for {placeholder_owners[0]} "
                "still has a placeholder body"
            )
        return (
            "repair response still has placeholder owner bodies: "
            + ", ".join(sorted(placeholder_owners))
        )
    current_source = _owned_source(
        str(getattr(stage, "user_prompt", "") or ""),
        symbol,
        replacement_kind="callable" if key == "function_repair" else "class",
    )
    if current_source:
        try:
            current_tree = ast.parse(current_source)
            comparison_tree = (
                ast.Module(body=list(owned_nodes), type_ignores=[])
                if extracted_nodes is not None
                else tree
            )
            if ast.dump(current_tree, include_attributes=False) == ast.dump(
                comparison_tree,
                include_attributes=False,
            ):
                return f"repair response for {symbol} is AST-equivalent to the rejected source"
        except SyntaxError:
            pass
    return ""


def _sequential_accumulator_errors(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    clauses: list[str],
) -> list[str]:
    """Reject per-item implementations that never advance requested state."""

    text = " ".join(str(clause) for clause in clauses).casefold()
    if not (
        re.search(r"\b(?:sequentially|in order)\b", text)
        and re.search(r"\bafter\s+(?:each|every)\b", text)
    ):
        return []
    accumulator_names = {
        match.group(1)
        for match in re.finditer(
            r"\b(?:update|advance|replace)\s+(?:the\s+)?([a-zA-Z_]\w*)\b",
            text,
        )
    }
    parameters = {
        argument.arg
        for argument in [
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        ]
    }
    accumulator_names.intersection_update(parameters)
    errors: list[str] = []
    for accumulator in sorted(accumulator_names):
        relevant_loops = [
            loop
            for loop in ast.walk(node)
            if isinstance(loop, (ast.For, ast.AsyncFor))
            and any(
                isinstance(call, ast.Call)
                and call.args
                and isinstance(call.args[0], ast.Name)
                and call.args[0].id == accumulator
                for call in ast.walk(loop)
            )
        ]
        if not relevant_loops:
            continue
        if any(
            isinstance(candidate, ast.Name)
            and isinstance(candidate.ctx, ast.Store)
            and candidate.id == accumulator
            for loop in relevant_loops
            for candidate in ast.walk(loop)
        ):
            continue
        errors.append(
            f"Sequential per-item contract never updates accumulator `{accumulator}`; "
            "assign the operation result back before emitting the per-item output."
        )
    return errors


def _single_pass_preconsumption_errors(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    clauses: list[str],
) -> list[str]:
    """Reject repeated traversal of an explicitly single-pass input parameter."""

    text = " ".join(str(clause) for clause in clauses).casefold()
    if not re.search(r"\b(?:single[- ]pass|generator|consume\w*\s+\w+\s+once|go\w*\s+thru\s+once)\b", text):
        return []
    parameters = {
        argument.arg
        for argument in [
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        ]
    }
    traversals = {name: 0 for name in parameters}
    for candidate in ast.walk(node):
        iterated: ast.AST | None = None
        if isinstance(candidate, (ast.For, ast.AsyncFor, ast.comprehension)):
            iterated = candidate.iter
        elif (
            isinstance(candidate, ast.Call)
            and isinstance(candidate.func, ast.Name)
            and candidate.func.id in {"iter", "list", "tuple", "set", "sorted"}
            and candidate.args
        ):
            iterated = candidate.args[0]
        if isinstance(iterated, ast.Name) and iterated.id in traversals:
            traversals[iterated.id] += 1
    return [
        f"Explicit single-pass input `{name}` is traversed {count} times; consume "
        "and validate each row inside one processing loop or materialize exactly once."
        for name, count in sorted(traversals.items())
        if count > 1
    ]


def _exact_forbidden_separator_errors(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    clauses: list[str],
) -> list[str]:
    """Require direct rejection when both path separators are explicitly unsafe."""

    text = " ".join(str(clause) for clause in clauses).casefold()
    if not (
        re.search(r"\bnames?\b", text)
        and "/" in text
        and "backslash" in text
        and re.search(r"\b(?:reject|invalid|containing|contain)\b", text)
    ):
        return []
    for conditional in ast.walk(node):
        if not isinstance(conditional, ast.If):
            continue
        if not any(
            isinstance(candidate, ast.Raise)
            for statement in conditional.body
            for candidate in ast.walk(statement)
        ):
            continue
        if any(
            isinstance(candidate, ast.Call)
            and isinstance(candidate.func, ast.Attribute)
            and candidate.func.attr in {"replace", "translate"}
            for candidate in ast.walk(conditional.test)
        ):
            return [
                "Exact forbidden path-separator rejection is implemented through a "
                "normalized proxy. Test both `/` and one `\\` directly on the stripped "
                "name before any replacement or translation."
            ]
    return []


def _suite_definitely_terminates(statements: list[ast.stmt]) -> bool:
    """Conservatively recognize suites whose every reachable path returns or raises."""

    for statement in statements:
        if isinstance(statement, (ast.Return, ast.Raise)):
            return True
        if isinstance(statement, ast.If) and statement.orelse:
            if _suite_definitely_terminates(statement.body) and _suite_definitely_terminates(
                statement.orelse
            ):
                return True
        try_types = tuple(
            value for value in (ast.Try, getattr(ast, "TryStar", None))
            if value is not None
        )
        if isinstance(statement, try_types):
            if statement.finalbody and _suite_definitely_terminates(
                statement.finalbody
            ):
                return True
            if (
                _suite_definitely_terminates(statement.body)
                and all(
                    _suite_definitely_terminates(handler.body)
                    for handler in statement.handlers
                )
            ):
                return True
        match_type = getattr(ast, "Match", ())
        match_as_type = getattr(ast, "MatchAs", ())
        if match_type and isinstance(statement, match_type) and statement.cases:
            has_catch_all = any(
                isinstance(case.pattern, match_as_type) and case.pattern.name is None
                for case in statement.cases
            )
            if has_catch_all and all(
                _suite_definitely_terminates(case.body) for case in statement.cases
            ):
                return True
    return False


def _explicit_return_fallthrough_errors(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    clauses: list[str],
) -> list[str]:
    """Reject implicit None when the source contract explicitly requires a value."""

    text = " ".join(str(clause) for clause in clauses).casefold()
    explicitly_returns_value = bool(
        re.search(r"\breturn(?:s|ing)?\s+(?:a|an|the|its|new|empty|immutable|tuple|list|dict|mapping|value|result)\b", text)
    )
    if not explicitly_returns_value:
        return []
    if any(isinstance(candidate, (ast.Yield, ast.YieldFrom)) for candidate in ast.walk(node)):
        return []
    if _suite_definitely_terminates(node.body):
        return []
    return [
        "The proposed callable can fall through to implicit None despite an explicit "
        "return-value contract; every successful path must return the requested value."
    ]


def normalize_repair_response(stage: Any, response: str) -> tuple[str, bool]:
    """Normalize bounded raw-Python responses without widening their owner."""
    key = str(getattr(stage, "key", "") or "")
    if key not in REPAIR_STAGE_KEYS:
        return response, False
    text = str(response or "").strip()
    changed = False
    match = re.fullmatch(
        r"```(?:python|py)?\s*\n?(.*?)\n?```\s*",
        text,
        flags=re.I | re.S,
    )
    if match:
        text = match.group(1).strip()
        changed = True
    elif text.count("```") == 2:
        embedded_match = re.search(
            r"```(?:python|py)?\s*\n?(.*?)\n?```",
            text,
            flags=re.I | re.S,
        )
        if embedded_match:
            text = embedded_match.group(1).strip()
            changed = True
    elif "```" in text:
        symbols = _repair_symbols(
            stage,
            str(getattr(stage, "user_prompt", "") or ""),
        )
        expected_names = {
            (
                symbol.rsplit(".", 1)[-1]
                if key == "function_repair"
                else symbol.split(".", 1)[0]
            )
            for symbol in symbols
        }
        matching_blocks: list[str] = []
        for block in re.findall(
            r"```(?:python|py)?\s*\n?(.*?)\n?```",
            text,
            flags=re.I | re.S,
        ):
            try:
                block_tree = ast.parse(block.strip())
            except SyntaxError:
                continue
            declared_names = {
                node.name
                for node in ast.walk(block_tree)
                if isinstance(
                    node,
                    (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                )
            }
            if expected_names and expected_names.issubset(declared_names):
                matching_blocks.append(block.strip())
        if len(matching_blocks) == 1:
            text = matching_blocks[0]
            changed = True
    text, closed_trailing_docstring = _close_trailing_unterminated_triple_quote(
        text
    )
    changed = changed or closed_trailing_docstring
    if key == "artifact_missing_symbol":
        symbols = _repair_symbols(
            stage,
            str(getattr(stage, "user_prompt", "") or ""),
        )
        if len(symbols) == 1 and "." in symbols[0]:
            container, leaf = symbols[0].split(".", 1)
            try:
                member_tree = ast.parse(text)
            except SyntaxError:
                member_tree = None
            if (
                member_tree is not None
                and len(member_tree.body) == 1
                and isinstance(
                    member_tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)
                )
                and member_tree.body[0].name == leaf
            ):
                member_source = ast.unparse(member_tree.body[0])
                text = f"class {container}:\n" + textwrap.indent(
                    member_source, " " * 4
                )
                changed = True
    if key in {"function_repair", "class_repair"}:
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return text, changed
        retained = [
            node
            for node in tree.body
            if not isinstance(node, (ast.Import, ast.ImportFrom))
        ]
        if len(retained) != len(tree.body):
            # The response boundary owns one function, not its surrounding module.
            # Keep explicitly authored numerical stdlib imports in that function
            # instead of silently deleting a binding its body still references.
            if key == "function_repair" and len(retained) == 1 and isinstance(retained[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
                function = retained[0]
                safe_roots = {"math", "cmath", "decimal", "fractions", "statistics", "itertools", "functools", "operator"}
                imports = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))]
                annotations = [arg.annotation for arg in function.args.posonlyargs + function.args.args + function.args.kwonlyargs if arg.annotation is not None]
                if function.returns is not None: annotations.append(function.returns)
                early_names = {node.id for expression in [*annotations, *function.decorator_list, *function.args.defaults, *[v for v in function.args.kw_defaults if v is not None]] for node in ast.walk(expression) if isinstance(node, ast.Name)}
                local_imports = []
                for node in imports:
                    roots = {alias.name.split('.')[0] for alias in node.names} if isinstance(node, ast.Import) else {(node.module or '').split('.')[0]}
                    bound = {alias.asname or (alias.name.split('.')[0] if isinstance(node, ast.Import) else alias.name) for alias in node.names}
                    if roots <= safe_roots and not bound & early_names and not getattr(node, 'level', 0): local_imports.append(node)
                insertion = 1 if function.body and isinstance(function.body[0], ast.Expr) and isinstance(function.body[0].value, ast.Constant) and isinstance(function.body[0].value.value, str) else 0
                function.body[insertion:insertion] = local_imports
            tree.body = retained
            ast.fix_missing_locations(tree)
            text = ast.unparse(tree).strip()
            changed = True
    if key == "function_repair":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return text, changed
        symbols = _repair_symbols(
            stage,
            str(getattr(stage, "user_prompt", "") or ""),
        )
        expected_name = symbols[0].rsplit(".", 1)[-1] if symbols else ""
        matching = [
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == expected_name
        ]
        sibling_names = {
            node.name for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and node.name != expected_name
        }
        if len(matching) == 1 and sibling_names:
            referenced_names = {
                node.id for node in ast.walk(matching[0])
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
            }
            if not sibling_names.intersection(referenced_names):
                # Models sometimes echo another owner from the same multi-file
                # request.  It is safe to discard only when the requested owner
                # does not reference that declaration; referenced helpers stay
                # rejected so no dependency is silently lost.
                text = ast.unparse(matching[0]).strip()
                changed = True
        try:
            return_tree = ast.parse(text)
        except SyntaxError:
            return text, changed
        return_functions = [
            node for node in return_tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == expected_name
        ]
        if len(return_functions) == 1:
            function = return_functions[0]
            contract = (getattr(stage, "metadata", {}) or {}).get(
                "canonical_repair_contract"
            ) or {}
            capsule = contract.get("atomic_owner_capsule_payload") or {}
            clauses = [
                str(row.get("text") or "")
                for row in capsule.get("requirements", [])
                if isinstance(row, dict)
            ]
            clauses.extend(contract.get("shared_input_validation_clauses") or [])
            if (
                function.body
                and isinstance(function.body[-1], ast.Expr)
                and _explicit_return_fallthrough_errors(function, clauses)
            ):
                function.body[-1] = ast.copy_location(
                    ast.Return(value=function.body[-1].value),
                    function.body[-1],
                )
                ast.fix_missing_locations(return_tree)
                text = ast.unparse(return_tree).strip()
                changed = True
    if key == 'function_repair':
        from tech_connector.services.literal_context_echo_service import normalize_literal_context_echo
        contract=(getattr(stage,'metadata',{}) or {}).get('canonical_repair_contract') or {}
        text,trimmed=normalize_literal_context_echo(text,str(contract.get('callable_name') or '').rsplit('.',1)[-1],contract.get('generated_interfaces') or [])
        changed=changed or trimmed
        if os.environ.get('TECH_CONNECTOR_VERIFIED_DEPENDENCY_ECHO') == '1' and not contract.get('owner_class'):
            from tech_connector.services.verified_dependency_echo_service import normalize_verified_dependency_echo
            text,selected=normalize_verified_dependency_echo(text,str(contract.get('callable_name') or '').rsplit('.',1)[-1],list(contract.get('verified_dependency_contracts') or []))
            changed=changed or selected
    return text, changed


def _close_trailing_unterminated_triple_quote(text: str) -> tuple[str, bool]:
    """Close one model-truncated triple-quoted literal at end of output.

    :param text: Raw repair response.
    :return: Response and whether a safe syntax-only close was applied.
    """

    try:
        ast.parse(text)
    except SyntaxError as exc:
        if not any(
            marker in str(exc.msg)
            for marker in (
                "unterminated triple-quoted string literal",
                "EOF while scanning triple-quoted string literal",
            )
        ):
            return text, False
    else:
        return text, False
    unmatched = [quote for quote in ('"""', "'''") if text.count(quote) % 2]
    if len(unmatched) != 1:
        return text, False
    repaired = text.rstrip() + "\n" + unmatched[0]
    try:
        ast.parse(repaired)
    except SyntaxError:
        return text, False
    return repaired, True


def enforce_repair_prompt(stage: Any) -> tuple[Any, dict[str, Any]]:
    """Return a bounded repair stage and a machine-readable enforcement report."""
    key = str(getattr(stage, "key", "") or "")
    user_prompt = str(getattr(stage, "user_prompt", "") or "")
    system_prompt = str(getattr(stage, "system_prompt", "") or "")
    before_chars = len(system_prompt) + len(user_prompt)
    report = {
        "stage": key,
        "before_chars": before_chars,
        "after_chars": before_chars,
        "compacted": False,
        "reason": "not_a_repair_stage",
    }
    if key not in REPAIR_STAGE_KEYS:
        return stage, report

    limit = (
        MAX_FUNCTION_REPAIR_CHARS
        if key in {"function_repair", "missing_symbol"}
        else MAX_CLASS_REPAIR_CHARS
    )
    if before_chars <= limit:
        report["reason"] = "already_bounded"
        return _with_report(stage, report), report

    symbols = _repair_symbols(stage, user_prompt)
    if not symbols:
        report["reason"] = "missing_exact_owner"
        report["rejected"] = True
        raise ValueError(
            f"Oversized repair prompt ({before_chars:,} chars) has no exact owning symbol; "
            "refusing to send an unbounded repair request."
        )

    replacement_kind = "class" if key in {"class_repair", "class_set_repair"} else "callable"
    metadata = dict(getattr(stage, "metadata", {}) or {})
    canonical_contract = dict(metadata.get("canonical_repair_contract") or {})
    metadata_owner_source = str(metadata.get("owner_source") or "").strip()
    canonical_owner_source = str(
        canonical_contract.get("source") or metadata_owner_source
    ).strip()
    canonical_symbol = str(canonical_contract.get("symbol") or "").strip()
    owned_sources: list[str] = []
    for owned_symbol in symbols:
        target_name = (
            owned_symbol.split(".", 1)[0]
            if replacement_kind == "class"
            else owned_symbol.rsplit(".", 1)[-1]
        )
        declaration_markers = (
            (f"class {target_name}",)
            if replacement_kind == "class"
            else (f"def {target_name}(", f"async def {target_name}(")
        )
        canonical_owner_matches = (
            bool(canonical_owner_source)
            and bool(canonical_symbol)
            and (
                canonical_symbol == owned_symbol
                or canonical_symbol.rsplit(".", 1)[-1] == target_name
            )
            and any(
                marker in canonical_owner_source
                for marker in declaration_markers
            )
        )
        metadata_source = (
            canonical_owner_source
            if canonical_owner_matches
            else _extract_symbol(
                metadata_owner_source,
                target_name,
                replacement_kind=replacement_kind,
            )
            if metadata_owner_source
            else ""
        )
        owned_sources.append(
            metadata_source
            or _owned_source(
                user_prompt,
                owned_symbol,
                replacement_kind=replacement_kind,
            )
        )
    current_source = "\n\n".join(value for value in owned_sources if value)
    symbol = ", ".join(symbols)
    if not current_source:
        report["reason"] = "missing_exact_source"
        report["rejected"] = True
        raise ValueError(
            f"Oversized repair prompt for {symbol} has no extractable owner source; "
            "refusing to repair from the complete package."
        )

    owner_capsule = canonical_contract.get("atomic_owner_capsule_payload") or {}
    owner_requirements = [
        str(row.get("text") or row.get("requirement") or "").strip()
        if isinstance(row, dict)
        else str(row).strip()
        for row in owner_capsule.get("requirements") or []
    ]
    requirements = _section_bullets(
        user_prompt,
        (
            "Requirements owned by this file:",
            "Deterministic validation failures:",
            "Smallest matching disposable validation failure:",
        ),
    )
    requirements = list(dict.fromkeys([
        *[value for value in owner_requirements if value],
        *[str(value) for value in canonical_contract.get("shared_input_validation_clauses") or []],
        *requirements,
        *[
            str(value)
            for value in canonical_contract.get("full_requirements") or []
            if str(value).strip()
        ],
        *[
            str(value)
            for value in canonical_contract.get("requirements") or []
            if str(value).strip()
        ],
        *[
            str(value)
            for value in (
                canonical_contract.get("all_validation_errors")
                or metadata.get("all_validation_errors")
                or []
            )
            if str(value).strip()
        ],
    ]))
    if not requirements:
        report["reason"] = "missing_failed_requirement"
        report["rejected"] = True
        raise ValueError(
            f"Oversized repair prompt for {symbol} has no failed requirement; "
            "refusing an unconstrained regeneration."
        )

    objective = str(
        canonical_contract.get("full_objective")
        or metadata.get("full_objective")
        or canonical_contract.get("objective")
        or ""
    ).strip() or _section_text(
        user_prompt,
        ("Original objective:",),
        max_chars=len(user_prompt),
    )
    evidence = _evidence_sections(
        user_prompt,
        max_chars=600 if key == "function_repair" else len(user_prompt),
    )
    canonical_evidence = {
        # Preserve the exact consumer binding before inventories can exhaust
        # this bounded evidence window.
        "module_imports": list(canonical_contract.get("module_imports") or []),
        "verified_dependency_contracts": list(canonical_contract.get("verified_dependency_contracts") or []),
        # The approved sibling interface is the essential cross-file repair
        # boundary. A large module inventory must not consume the bounded
        # evidence window before the model sees that callable signature.
        "sibling_signatures": list(
            canonical_contract.get("sibling_signatures") or []
        ),
        "generated_interfaces": list(
            canonical_contract.get("generated_interfaces") or []
        ),
        "callsite_excerpts": list(
            canonical_contract.get("callsite_excerpts")
            or []
        ),
        "module_symbols": list(canonical_contract.get("module_symbols") or []),
        "state_context": list(canonical_contract.get("state_context") or []),
    }
    canonical_evidence = {
        key: value for key, value in canonical_evidence.items() if value
    }
    if canonical_evidence:
        rendered_canonical_evidence = json.dumps(
            canonical_evidence,
            indent=2,
            ensure_ascii=True,
        )
        if key == "function_repair" and len(rendered_canonical_evidence) > 1200:
            rendered_canonical_evidence = (
                rendered_canonical_evidence[:1200].rstrip()
                + "\n[remaining verified evidence retained by orchestration]"
            )
        evidence = "\n\n".join(
            value for value in (rendered_canonical_evidence, evidence) if value
        )
    critical_directives = _critical_directive_sections(
        user_prompt,
        max_chars=500 if key == "function_repair" else len(user_prompt),
    )
    canonical_prompt_hash = hashlib.sha256(
        user_prompt.encode("utf-8")
    ).hexdigest()
    canonical_contract_hash = hashlib.sha256(
        json.dumps(
            canonical_contract,
            ensure_ascii=True,
            sort_keys=True,
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    consumed_sections = [
        "owner",
        "objective",
        "failed_requirements",
        "current_owner_source",
    ]
    if evidence:
        consumed_sections.append("verified_evidence")
    if critical_directives:
        consumed_sections.append("acceptance_directives")
    if (
        "VERIFIED FEDERATED SYMBOL EVIDENCE:" in user_prompt
        and not evidence
    ):
        raise ValueError(
            f"Atomic repair envelope for {symbol} could not preserve verified "
            "federated evidence; refusing an evidence-free repair."
        )
    requirement_rows = [
        {
            "id": f"REPAIR-{index:03d}",
            "owner": symbol,
            "failure": value,
        }
        for index, value in enumerate(requirements, start=1)
    ]
    algorithmic_guidance = ""
    if key == "function_repair":
        requirement_rows = _bound_atomic_requirement_rows(
            requirement_rows,
            max_chars=5000,
            protected_failures=[
                *owner_requirements,
                *(str(value) for value in canonical_contract.get("full_requirements") or []),
                *(str(value) for value in canonical_contract.get("requirements") or []),
            ],
        )
        algorithmic_guidance = _algorithmic_repair_guidance(
            owner_requirements or [objective, *(str(row.get("failure") or "") for row in requirement_rows)]
        )
        algorithmic_guidance += _initial_state_validation_guidance(
            owner_requirements,
            [*requirements, str(canonical_contract.get('full_objective') or objective)],
        )
    compact_prompt = "\n".join(
        [
            "ATOMIC REPAIR ENVELOPE",
            f"Owner: {symbol}",
            (
                f"Replacement boundary: exactly {len(symbols)} complete "
                f"{replacement_kind} declaration"
                + ("" if len(symbols) == 1 else "s")
            ),
            "",
            "Original objective:",
            objective or f"Repair {symbol}.",
            "",
            "Advisory clause interpretations (original requirements remain authoritative):",
            json.dumps(canonical_contract.get('owner_clause_interpretations') or [], ensure_ascii=True),
            "",
            "Failed requirements:",
            json.dumps(requirement_rows, indent=2),
            "",
            "Derived algorithmic invariants:",
            algorithmic_guidance or "(none; follow the failed requirements directly)",
            "",
            "Canonical repair context:",
            f"- full_prompt_sha256: {canonical_prompt_hash}",
            f"- owner_contract_sha256: {canonical_contract_hash}",
            "- consumed_sections: " + ", ".join(consumed_sections),
            "- This envelope contains the complete owner-specific contract; omitted "
            "prompt sections are unrelated to this replacement boundary.",
            "",
            "Verified dependencies and interfaces:",
            evidence or "(none required by the reported failure)",
            "",
            "Exact current owner source:",
            "```python",
            current_source.rstrip(),
            "```",
            "The source above is reference text, not a completion prefix.",
            "",
            "Owner-specific acceptance directives:",
            critical_directives or "(none beyond the failed requirements)",
            "",
            "Acceptance contract:",
            "- Return raw Python only.",
            f"- Return exactly the complete replacement for {symbol}.",
            (
                "- Start at the decorator if one is required; otherwise start with "
                f"`def {symbol.rsplit('.', 1)[-1]}(` or "
                f"`async def {symbol.rsplit('.', 1)[-1]}(`. "
                "Never start inside a docstring or indented body."
                if key == "function_repair"
                else "- Begin at the first line of the owned declaration."
            ),
            (
                "- Use a concise implementation with one ordered pass over "
                "each input when practical; avoid repeated validation loops "
                "or scratch variables."
                if key == "function_repair"
                else "- Implement the owned declaration without scratch-work."
            ),
            "- Preserve parameters, defaults, and decorators; correct annotations "
            "only when a listed failure requires type hints.",
            "- The executable AST must differ from the rejected source.",
            "- Address every failed requirement listed above.",
            (
                "- Include only imports newly required by the owned classes; do not "
                "return unrelated symbols, a diff, Markdown, or explanation."
                if key == "class_set_repair"
                else "- Do not return module-level imports, unrelated symbols, a diff, Markdown, or explanation. If an unverified standard-library name is required, put its import INSIDE the owned function; never prepend imports before the def."
            ),
        ]
    ).strip()

    compact_system_prompt = (
        ATOMIC_CLASS_SET_REPAIR_SYSTEM_PROMPT
        if key == "class_set_repair"
        else ATOMIC_REPAIR_SYSTEM_PROMPT
    ).strip()
    after_chars = len(compact_system_prompt) + len(compact_prompt)
    report.update(
        {
            "after_chars": after_chars,
            "compacted": True,
            "reason": (
                "adaptive_atomic_owner_envelope"
                if after_chars > limit
                else "atomic_owner_envelope"
            ),
            "owner": symbol,
            "requirement_count": len(requirement_rows),
            "canonical_prompt_hash": canonical_prompt_hash,
            "consumed_sections": consumed_sections,
            "target_chars": limit,
            "required_context_expansion": after_chars > limit,
        }
    )
    return _with_report(
        replace(
            stage,
            system_prompt=compact_system_prompt,
            user_prompt=compact_prompt,
        ),
        report,
    ), report


def _critical_directive_sections(prompt: str, *, max_chars: int) -> str:
    """Preserve bounded repair directives that must survive prompt compaction."""

    header_matches = list(re.finditer(
        r"(?m)^([A-Z][A-Z0-9 _-]{5,}):\s*$",
        str(prompt or ""),
    ))
    sections: list[str] = []
    for index, match in enumerate(header_matches):
        header = match.group(1).strip()
        if not any(
            marker in header
            for marker in (
                "CONTRACT",
                "DIAGNOSIS",
                "REPAIR",
                "RULE",
                "SHAPE",
            )
        ):
            continue
        end = (
            header_matches[index + 1].start()
            if index + 1 < len(header_matches)
            else len(prompt)
        )
        body = str(prompt[match.end():end]).strip()
        section = f"{header}:\n{body}".strip()
        if section and section not in sections:
            sections.append(section)
    rendered = "\n\n".join(sections)
    if len(rendered) <= max_chars:
        return rendered
    directive_lines = [
        line.strip()
        for section in sections
        for line in section.splitlines()
        if line.strip()
    ]
    priority_patterns = (
        r"\bmust\b",
        r"\bnever\b",
        r"\brequired\b",
        r"\bdeclare\b",
        r"\binstall\b",
        r"\bexact(?:ly)?\b",
        r"\breturn\b",
        r"\buse\b",
        r"\bbefore\b|\bafter\b",
    )
    prioritized: list[str] = []
    for pattern in priority_patterns:
        for line in directive_lines:
            if (
                line not in prioritized
                and re.search(pattern, line, flags=re.IGNORECASE)
            ):
                prioritized.append(line)
    for line in directive_lines:
        if line not in prioritized:
            prioritized.append(line)
    selected: list[str] = []
    selected_chars = 0
    for line in prioritized:
        additional = len(line) + (1 if selected else 0)
        if selected_chars + additional > max_chars:
            continue
        selected.append(line)
        selected_chars += additional
    return "\n".join(selected).rstrip()


def _bound_atomic_requirement_rows(
    rows: list[dict[str, str]],
    *,
    max_chars: int,
    protected_failures: list[str] | None = None,
) -> list[dict[str, str]]:
    """Bound repeated owner failures while preserving each distinct contract.

    :param rows: Canonical owner-specific failure rows.
    :param max_chars: Maximum serialized character budget.
    :param protected_failures: Authoritative clauses retained verbatim beyond the soft budget.
    :return: Exact clauses plus bounded secondary diagnostics.
    """

    protected = {value.strip() for value in protected_failures or []}
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        failure = str(row.get("failure") or "").strip()
        if not failure:
            continue
        stable_failure = re.sub(
            r"^[A-Za-z]:[^:]*?\.py:[A-Za-z_][A-Za-z0-9_.]*:\s*",
            "",
            failure,
        )
        key = stable_failure
        if key in seen:
            continue
        seen.add(key)
        candidates.append({
            "id": str(row.get("id") or f"REPAIR-{len(candidates) + 1:03d}"),
            "owner": str(row.get("owner") or ""),
            "failure": stable_failure,
        })
    if not candidates:
        return []
    per_row_budget = max(120, min(360, max_chars // len(candidates) - 80))
    retained: list[dict[str, str]] = []
    consumed = 0
    for candidate in candidates:
        bounded = dict(candidate)
        authoritative = candidate["failure"] in protected
        if not authoritative:
            bounded["failure"] = str(candidate["failure"])[:per_row_budget].rstrip()
        rendered = json.dumps(bounded, ensure_ascii=True)
        if not authoritative and consumed + len(rendered) > max_chars:
            continue
        retained.append(bounded)
        consumed += len(rendered)
    return retained


def _initial_state_validation_guidance(owned_requirements: list[str], context_requirements: list[str]) -> str:
    """Carry explicit input-domain constraints across empty-iteration validation.

    :param owned_requirements: Clauses owned by the current callable.
    :param context_requirements: Verified request clauses available to the repair.
    :return: Generic validation guidance; no generated implementation or examples.
    """
    owned = ' '.join(owned_requirements).lower()
    context = ' '.join(context_requirements).lower()
    if (re.search(r'\bvalidat\w*\b[^.!?]*\binitial\b', owned)
            and re.search(r'\b(?:no|empty|zero)\b', owned)
            and re.search(r'\bintegers?\b[^.!?]*\bexcluding\s+bool\b', context)):
        return ('\n- Validate initial state with the same requested strict integer domain BEFORE '
                'any comparison or iteration, even if the iterable is empty. Reject bool, '
                'non-integers and negative values with the requested validation exception. '
                'A negative-only comparison or a helper call inside the loop does not validate '
                'the initial state when there are no items; annotations do not enforce runtime types.')
    return ''


def _requires_dependency_layers(text: str) -> bool:
    """Recognize grouped readiness constraints without imposing a traversal order."""
    if not re.search(r"\b(?:dependenc(?:y|ies)|depends?|prerequisites?|topological)\b", text):
        return False
    if re.search(r"\b(?:depth[- ]first|dfs)\b|\bpreserv\w*\s+root\s+and\s+dependency\s+order\b", text):
        return False
    # Grouping and readiness can occur in either order. They must describe
    # the same instruction, rather than separate errors in a repair packet.
    for clause in re.split(r"[.?!;\n]", text):
        if not re.search(r"\b(?:batch(?:es)?|layers?|waves?)\b", clause):
            continue
        if re.search(r"\b(?:topological|runnable|ready|independent|unblocked)\b", clause):
            return True
    return False


def _algorithmic_repair_guidance(failures: list[str], *, include_documentation: bool = True) -> str:
    """Derive compact standard-algorithm invariants from approved requirements.

    :param failures: Owner-specific requirement and validation text.
    :return: Concise implementation guidance grounded only in those failures.
    """

    text = " ".join(failures).casefold()
    from tech_connector.services.prompt_clause_semantics_service import explicit_none_rejection_clarifications
    sentinel_clarifications = explicit_none_rejection_clarifications(failures)
    suffix_budget = 'suffix sum' in text and 'lowest index' in text and 'budget' in text
    guidance: list[str] = ["- " + item for item in sentinel_clarifications]
    if 'bool' in text and re.search(r"exclud|reject|doesn.?t count|don.?t count|not (?:an? )?(?:integer|int)|no bool", text):
        guidance.append('- Apply every requested integer exclusion to EACH named scalar and EACH collection value. In Python bool is an int subclass; a plain isinstance(value, int) admits it. Check type before arithmetic or numeric comparisons, then enforce the stated bounds and named exception.')
        guidance.append('- Express a strict bounded integer rejection as `type(value) is not int or value < minimum` (using the stated bound). Do not guard the bound check with `type(value) is int`, because that silently accepts strings, floats, bools, and other non-integers.')
    if re.search(r'non[- ]?negative|not negative|zero or (?:greater|positive)', text):
        guidance.append('- A nonnegative input contract applies before computing or clamping the result. Zero is valid; a negative input is not made valid by a nonnegative output. Validate every argument to which the original clause applies.')
    if re.search(r'empty|no (?:items|entries|hits)', text) and re.search(r'validat|reject|raise|check', text):
        guidance.append('- Scalar preconditions that apply on empty input must execute before entering a collection loop or returning an empty result. A helper called only inside the loop cannot establish them for empty input. Preserve the exact required exception.')
    if re.search(r'all|every|each|later', text) and re.search(r'validat|reject|raise', text):
        guidance.append('- Do not return early after a successful item if later inputs still require validation. Validate all required entries and preserve the original ordering and single-pass iterable contract.')
    guidance.append('- Check Python binding order: a comprehension or eager all/any call cannot read a loop variable before its loop binds it. Do not swallow a required exception and then read a result that was never assigned.')
    if re.search(r'\breturn\b[^.!?\n]*\bafter\s+(?:each|every)\b', text):
        guidance.append(
            '- A per-item result has exactly one output for each processed input. Initialize its result collection empty, append only after processing an item, and return an empty collection for empty input. The initial seed is not an output item.'
        )
    pair_records = bool(re.search(r'\b(?:pairs?|2[- ]tuples?)\b', text))
    if pair_records:
        guidance.extend([
            '- Consume each pair record inside the single processing loop. Validate that the row is a non-string iterable of exactly two values and translate malformed-row unpacking/type failures to the requested public exception; never let a raw TypeError or unpacking ValueError escape under a different contract.',
            '- Bind both pair fields before validating or using either field. Do not pre-read pair-local names in all/any/comprehensions, and do not pre-traverse a single-pass outer iterable.',
        ])
    if pair_records and re.search(r'\b(?:sequential|in order|after each|after every)\b', text):
        guidance.append(
            '- Maintain one accumulator across pair records: call the approved operation with the current accumulator and both fields, assign its result back to the accumulator, and only then append any requested per-item output. Do not apply every record independently to the original seed.'
        )
    if (
        re.search(r"\bnames?\b", text)
        and "/" in text
        and "backslash" in text
        and re.search(r"\b(?:reject|invalid|containing|contain)\b", text)
    ):
        guidance.append(
            '- When both path separators are forbidden, test `"/" in stripped_name` '
            'and `"\\\\" in stripped_name` directly before normalization. Do not '
            'replace one separator with another and then test a transformed proxy.'
        )
    if re.search(r'\bmapping\b', text) and re.search(r'\b(?:stock|input|source)\b', text):
        guidance.append(
            '- When the contract accepts a mapping, import `Mapping` locally with '
            '`from collections.abc import Mapping`, validate against `Mapping` rather '
            'than only dict, and copy it into a fresh mutable dict before transactional '
            'updates. Do not reference an unimported `collections` root. Read-only '
            'mapping implementations remain valid inputs.'
        )
    if re.search(r'\bmissing\b[^.!?\n]*\b(?:begin|start|default)\w*\s+(?:at\s+)?zero\b', text):
        guidance.append(
            '- For a missing numeric key that begins at zero, compute from `result.get(key, 0)` on the fresh result mapping; direct indexing incorrectly rejects the first valid update for a new key.'
        )
    if include_documentation and 'docstring' in text:
        guidance.append(
            '- Document every new nested helper as well as the public owner: use a concrete behavioral summary, :param name: fields for its arguments, and a :return: field. Preserve all helper behavior while adding documentation.'
        )
    if re.search(r'\bdepth[- ]first\b', text) and 'cycle' in text:
        guidance.extend([
            '- Depth-first cycle detection needs separate active-path and completed-node sets. Check active-path membership before skipping completed nodes; an active node is a back edge, including a self edge.',
            '- Add a node to the active path before visiting dependencies, remove it after visiting them, then mark it completed and append it. A single visited set cannot distinguish a cycle from a shared dependency.',
            '- Start traversal only from the supplied roots, preserving their order and dependency order. Do not scan unrelated graph entries when only reachable cycles must be rejected.',
        ])
    if 'missing' in text and 'leaf' in text:
        guidance.append(
            '- A missing adjacency entry means the reachable node has zero outgoing edges. '
            'It still belongs in the output as a leaf. Do not skip the node or return before '
            'recording it merely because its adjacency entry is absent. Resolve absent adjacency '
            'as an empty iterable without adding a key to the caller graph, then finish '
            'the normal node-recording path. Preserve the ordered output append; '
            'completed-node tracking is not itself a returned result.'
        )
    schema_rename=re.search(r'version\s+(\d+)\s+uses\s+(\w+)\s+instead of\s+(\w+)',text)
    if schema_rename:
        old_version,old_key,new_key=schema_rename.groups()
        guidance.extend([
            f'- Select the source schema BEFORE validating the payload: version {old_version} reads {old_key}; other supported versions read {new_key}. Never require {new_key} in version {old_version} input.',
            f'- Require the selected source key, validate that selected value, then assign it to output key {new_key}. Do not sum {old_key} and {new_key}, and do not validate both source keys unconditionally.',
            '- Validate a strict integer version by type before enum membership; True and 1.0 can compare equal to integer version 1.',
            '- Reject a non-mapping container before key lookup. Validate nonblank strings after stripping and validate every list member before copying; do not filter malformed members out.',
        ])
    if suffix_budget:
        guidance.extend([
            '- Materialize the input iterable once, then validate every size and the budget before searching. If bool is excluded, use strict integer checks for both element values and the budget.',
            '- At index i, the running total must equal sum(values[i:]), including values[i]. Test that total against budget BEFORE subtracting values[i] for the next iteration.',
            '- Return the first fitting index. If no suffix fits, including empty input or zero budget with positive sizes, return None. Do not return an index after checking an empty suffix.',
        ])
    if _requires_dependency_layers(text):
        guidance.extend([
            "- Build the complete node set from mapping keys and every dependency value.",
            "- Normalize into a new `remaining` mapping of node -> copied dependency set and initialize `completed` plus a result list.",
            "- Loop while remaining: `ready = sorted(node for node, deps in remaining.items() if deps <= completed)`.",
            "- If ready is nonempty, append `tuple(ready)`, add the whole layer to completed, then delete only those ready nodes from remaining.",
            "- Selecting the entire ready layer before deletion is mandatory: independent tasks share one batch and dependents appear later.",
            "- If no remaining node is runnable, raise ValueError and include every remaining cycle-involved task in deterministic sorted form.",
            "- Work from copied sets; never mutate the caller's mapping or dependency collections.",
        ])
    recursive_mapping_patch = (
        "mapping patch" in text
        and "non-mapping" in text
        and "recurs" in text
        and "delet" in text
    )
    if recursive_mapping_patch:
        guidance.extend([
            "- Branch on the patch type first: a non-mapping patch replaces the entire document with a deep copy of that patch.",
            "- For a mapping patch, create a fresh mapping base before any key lookup: deep-copy the document only if it is a mapping; otherwise use an empty mapping.",
            "- Iterate patch members on that base. A None member deletes only that key; every other member, including falsey values and nested mappings, recursively patches the base member.",
            "- Return the fresh base. Never update the caller's document or retain nested references to either input.",
        ])
    if re.search(r"\b(?:falsey|falsy|false)\b", text) and re.search(
        r"\b(?:payload|value|field|key)s?\b", text
    ):
        guidance.extend([
            "- Preserve every explicitly allowed falsey value; truthiness alone does not establish invalidity.",
            "- None has its own contract: allowing False, zero or empty collections does not implicitly allow None. Retain every explicit None rejection and its named exception.",
            "- Use key-presence checks only when the request distinguishes an absent mapping key from a present value. A key-presence check cannot replace a required rejection of a None argument.",
            "- Do not invent a rejection of None when the request explicitly allows it as data.",
        ])
    if "canonical" in text and "json" in text and "compact" in text:
        guidance.append(
            "- For direct JSON serialization, use `json.dumps(value, sort_keys=True, separators=(',', ':')).encode('utf-8')`."
        )
    if "both paths" in text and "validat" in text and "json" in text:
        guidance.append(
            "- In the encoder, validate each required object field before `json.dumps`; "
            "a decoder-only check, a constructor assumption, or an unrelated input "
            "guard does not establish encoder validation."
        )
    if "json" in text and "exactly" in text and "keys" in text:
        guidance.append(
            "- For an exact JSON object schema, first require a mapping and then compare `set(obj) == required_keys`; `issubset` or individual key-presence checks admit unknown keys."
        )
    if re.search(r"\bintegers?\s+(?:other\s+than|excluding)\s+bool\b", text):
        guidance.append(
            "- Use `type(value) is int` (or explicitly reject bool) for integer-only fields; `isinstance(True, int)` is True. Then enforce the stated numeric bound."
        )
    if "nonblank string" in text or "non-blank string" in text:
        guidance.append(
            "- Check string type and `value.strip()` so whitespace-only strings are rejected."
        )
    if (
        "step" in text
        and ("end_frame" in text or "end frame" in text)
        and (
            "off the step grid" in text
            or "off-grid" in text
            or "always including end_frame" in text
            or "always including end frame" in text
        )
    ):
        guidance.append(
            "- Build the stepped frame sequence first. If its last value is not "
            "`end_frame`, append `end_frame` exactly once; a range with an "
            "inclusive stop alone omits an off-grid end. Check any frame-count "
            "limit after the final append."
        )
    if (
        (
            "case-insensitive duplicate" in text
            or (
                re.search(r"\b(?:case[- ]insensitiv\w*|casefold\w*)\b", text)
                and re.search(r"\bdeduplicat\w*\b", text)
            )
        )
        and "first" in text
        and "spelling" in text
    ):
        guidance.append(
            "- Use `name.casefold()` only as the duplicate key; append the first "
            "eligible stripped spelling to a separate result list in input order. "
            "Do not lowercase result names or sort the output."
        )
    if (
        "selected_names" in text
        and "enabled" in text
        and "project order" in text
    ):
        guidance.extend([
            "- Distinguish `selected_names is None` (all eligible entries) from an "
            "explicit empty selection (no entries). Never use `if not selected_names` "
            "to choose the all-entries branch.",
            "- Validate each project entry's name, then build an ordered list of "
            "enabled, casefold-deduplicated entries. Disabled entries must not "
            "appear in the result or claim the first enabled spelling.",
            "- When selection is explicit, normalize requested names only for "
            "matching with `{str(name).strip().casefold() for name in "
            "selected_names}`. Reject any requested key absent from the "
            "enabled-name lookup (including disabled names), and "
            "filter the ordered project entries by that lookup. Do not return "
            "selection order or ignore requested names.",
        ])
    if "tuple of dicts" in text or "tuple of dictionaries" in text:
        guidance.append(
            "- Build one dictionary per selected item using exactly the requested "
            "field names and value derivations, then return a tuple of those "
            "dictionaries. A tuple of names or keys is not the requested shape."
        )
        helper_match = re.search(r"\busing\s+([a-zA-Z_]\w*)\b", text)
        if helper_match:
            helper = helper_match.group(1)
            guidance.append(
                f"- Call the existing `{helper}` helper to obtain the selected "
                "items, then create the requested dictionary rows from its "
                "return value. Import the existing helper if needed; do not "
                "redefine it as a nested function or return its names directly."
            )
    return "\n".join(guidance)


def _with_report(stage: Any, report: dict[str, Any]) -> Any:
    metadata = dict(getattr(stage, "metadata", {}) or {})
    metadata["repair_prompt_enforcement"] = dict(report)
    return replace(stage, metadata=metadata)


def _repair_symbols(stage: Any, prompt: str) -> list[str]:
    metadata = dict(getattr(stage, "metadata", {}) or {})
    metadata_symbols = [
        str(value).strip()
        for value in (metadata.get("symbols") or [])
        if str(value).strip()
    ]
    if metadata_symbols:
        return list(dict.fromkeys(metadata_symbols))
    symbol = str(metadata.get("symbol") or "").strip()
    if symbol:
        return [symbol]
    label = str(getattr(stage, "label", "") or "")
    patterns = (
        r"Callable owned by this worker:\s*\n([A-Za-z_][\w.]*)",
        r"Class chunk to replace:\s*\n([A-Za-z_][\w.]*)",
        r"Repairing class\s+([A-Za-z_][\w.]*)",
        r"Missing manifest-owned public symbol:\s*\n([A-Za-z_][\w.]*)",
    )
    for text in (prompt, label):
        for pattern in patterns:
            match = re.search(pattern, text, flags=re.I)
            if match:
                return [match.group(1)]
    return []


def _repair_symbol(stage: Any, prompt: str) -> str:
    symbols = _repair_symbols(stage, prompt)
    return symbols[0] if symbols else ""


def _owned_source(prompt: str, symbol: str, *, replacement_kind: str) -> str:
    blocks = re.findall(r"```python\s*\n(.*?)```", prompt, flags=re.S | re.I)
    leaf = symbol.rsplit(".", 1)[-1]
    owner = symbol.split(".", 1)[0]
    for block in blocks:
        extracted = _extract_symbol(
            block,
            leaf if replacement_kind == "callable" else owner,
            replacement_kind=replacement_kind,
        )
        if extracted:
            return extracted
    if replacement_kind == "callable":
        leaf_pattern = re.compile(
            rf"(?m)^([ \t]*)(?:async\s+)?def\s+"
            rf"{re.escape(leaf)}\s*\("
        )
        for match in leaf_pattern.finditer(prompt):
            indentation = match.group(1)
            start = match.start()
            lines = prompt[start:].splitlines()
            if not lines:
                continue
            retained = [lines[0]]
            for line in lines[1:]:
                stripped = line.strip()
                if not stripped:
                    retained.append(line)
                    continue
                current_indent = line[:len(line) - len(line.lstrip())]
                if len(current_indent.expandtabs(4)) <= len(
                    indentation.expandtabs(4)
                ):
                    break
                retained.append(line)
            extracted = textwrap.dedent("\n".join(retained)).strip()
            if extracted and _extract_symbol(
                extracted,
                leaf,
                replacement_kind="callable",
            ):
                return extracted
    return ""


def _extract_symbol(source: str, target_name: str, *, replacement_kind: str) -> str:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ""
    allowed_types = (
        (ast.ClassDef,)
        if replacement_kind == "class"
        else (ast.FunctionDef, ast.AsyncFunctionDef)
    )
    candidates = [
        node
        for node in ast.walk(tree)
        if isinstance(node, allowed_types) and node.name == target_name
    ]
    if not candidates:
        return ""
    node = min(candidates, key=lambda item: (getattr(item, "lineno", 0), -getattr(item, "end_lineno", 0)))
    lines = source.splitlines()
    start = max(0, int(getattr(node, "lineno", 1)) - 1)
    decorators = list(getattr(node, "decorator_list", []) or [])
    if decorators:
        start = max(0, min(int(item.lineno) for item in decorators) - 1)
    end = int(getattr(node, "end_lineno", start + 1))
    return "\n".join(lines[start:end]).strip()


def _section_text(prompt: str, headers: tuple[str, ...], *, max_chars: int) -> str:
    for header in headers:
        marker = prompt.find(header)
        if marker < 0:
            continue
        value = prompt[marker + len(header) :]
        boundary = re.search(r"\n[A-Z][^\n]{2,80}:\s*\n", value)
        if boundary:
            value = value[: boundary.start()]
        return value.strip()[:max_chars].rstrip()
    return ""


def _section_bullets(prompt: str, headers: tuple[str, ...]) -> list[str]:
    values: list[str] = []
    for header in headers:
        section = _section_text(prompt, (header,), max_chars=4000)
        lines = section.splitlines()
        bullet_rows: list[str] = []
        started = False
        for line in lines:
            stripped = line.strip()
            if not stripped:
                if started:
                    break
                continue
            match = re.match(r"^\s*[-*]\s+(.+?)\s*$", line)
            if match:
                bullet_rows.append(match.group(1).strip())
                started = True
                continue
            if started:
                break
        if bullet_rows:
            values.extend(bullet_rows)
            continue
        for line in lines:
            value = line.strip()
            if value and value not in {"(none)", "```", "```python", "```text"}:
                values.append(value)
                break
    return list(dict.fromkeys(values))


def _evidence_sections(prompt: str, *, max_chars: int) -> str:
    headers = (
        "Imports already available in the module:",
        "Exact generated package interfaces already available:",
        "Sibling interfaces available to call:",
        "Verified API evidence:",
        "VERIFIED FEDERATED SYMBOL EVIDENCE:",
        "Authoritative signatures:",
    )
    chunks: list[str] = []
    for header in headers:
        section_limit = (
            max_chars
            if header == "VERIFIED FEDERATED SYMBOL EVIDENCE:"
            else 1200
        )
        value = _section_text(prompt, (header,), max_chars=section_limit)
        if value and value.casefold() not in {"(none)", "```python\n(none)\n```"}:
            chunks.append(f"{header}\n{value}")
    return "\n\n".join(chunks)[:max_chars].rstrip()


def _placeholder_callable(node: ast.AST) -> bool:
    body = list(getattr(node, "body", []) or [])
    if not body:
        return True
    executable = [
        item
        for item in body
        if not (
            isinstance(item, ast.Expr)
            and isinstance(getattr(item, "value", None), ast.Constant)
            and isinstance(item.value.value, str)
        )
    ]
    if not executable:
        return True
    return all(
        isinstance(item, ast.Pass)
        or (
            isinstance(item, ast.Expr)
            and isinstance(getattr(item, "value", None), ast.Constant)
            and item.value.value is Ellipsis
        )
        or (
            isinstance(item, ast.Return)
            and (
                item.value is None
                or (
                    isinstance(item.value, ast.Constant)
                    and item.value.value is None
                )
            )
        )
        or (
            isinstance(item, ast.Raise)
            and isinstance(item.exc, (ast.Name, ast.Call))
            and (
                item.exc.id
                if isinstance(item.exc, ast.Name)
                else getattr(item.exc.func, "id", "")
            )
            == "NotImplementedError"
        )
        for item in executable
    )


def _placeholder_owner(node: ast.AST) -> bool:
    """Return whether an owned declaration contains no substantive behavior.

    :param node: Function or class declaration returned by the model.
    :return: True when the complete owner is only a placeholder.
    """

    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return _placeholder_callable(node)
    if not isinstance(node, ast.ClassDef):
        return False
    if _placeholder_callable(node):
        return True
    executable = [
        item
        for item in node.body
        if not (
            isinstance(item, ast.Expr)
            and isinstance(getattr(item, "value", None), ast.Constant)
            and isinstance(item.value.value, str)
        )
        and not isinstance(item, ast.Pass)
        and not (
            isinstance(item, ast.Expr)
            and isinstance(getattr(item, "value", None), ast.Constant)
            and item.value.value is Ellipsis
        )
    ]
    methods = [
        item
        for item in executable
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    return bool(methods) and len(methods) == len(executable) and all(
        _placeholder_callable(method) for method in methods
    )
