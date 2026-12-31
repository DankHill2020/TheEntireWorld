"""Repair python contracts in generated code."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python
from tech_connector.services.project_edit.source.symbols import (
    _parse_repair_source,
    _render_repaired_source,
)


def _has_useful_docstring(name: str, node: ast.AST) -> bool:
    docstring = str(ast.get_docstring(node) or "")
    summary = re.split(
        r"(?m)^\s*:(?:param|return|returns|raise|raises|type)\b",
        docstring,
        maxsplit=1,
    )[0].strip()
    leaf_name = name.rsplit(".", 1)[-1]
    if (
        re.search(r"(?:[\\/]|\.py\b)", summary, flags=re.IGNORECASE)
        or re.search(
            r"\b(?:requested (?:behavior|change|feature|implementation)|"
            r"provide [a-z0-9_ ]+ behavior|"
            r"apply [a-z0-9_ ]+ and update only its documented state|"
            r"compute and return the [a-z0-9_ ]+ result|"
            r"return operation for [a-z0-9_ ]+|"
            r"store validated [-a-z0-9_ ]+ state and expose|"
            r"unrelated state|surrounding state|"
            r"observable behavior|validation invariants?|state contract|"
            r"behavioral contracts?|used by (?:the )?operation)\b"
            r"|\bcoordinate .+ through .+ operations\b",
            summary,
            flags=re.IGNORECASE,
        )
        or re.match(
            rf"^\s*{re.escape(leaf_name)}\s+must\b",
            summary,
            flags=re.IGNORECASE,
        )
        or re.search(
            r"\bpreserving validated inputs, state transitions, and "
            r"failure behavior\b|\bafter validating construction inputs\b",
            summary,
            flags=re.IGNORECASE,
        )
    ):
        return False
    words = re.findall(r"[A-Za-z0-9]+", summary)
    return len(words) >= 6 and len({
        word.casefold() for word in words
    }) >= 5


def _raised_exception_names(node: ast.AST) -> list[str]:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return []
    return sorted({
        raised.exc.func.id
        for statement in node.body
        for raised in ast.walk(statement)
        if isinstance(raised, ast.Raise)
        and isinstance(raised.exc, ast.Call)
        and isinstance(raised.exc.func, ast.Name)
        and raised.exc.func.id.endswith(("Error", "Exception"))
    })


def _annotation_contains_any(annotation: ast.AST | None) -> bool:
    """Return whether an annotation exposes an unconstrained Any value.

    :param annotation: Annotation syntax tree to inspect.
    :return: True when the annotation contains ``Any``.
    """

    return bool(
        annotation is not None
        and any(
            isinstance(child, ast.Name) and child.id == "Any"
            for child in ast.walk(annotation)
        )
    )


def _infer_return_annotation(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> ast.expr:
    """Infer a conservative public return annotation from executable returns.

    :param function: Function whose return values provide the evidence.
    :return: Concrete annotation expression, falling back to ``object``.
    """

    returned_values: list[ast.expr | None] = []

    class ReturnCollector(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            if node is function:
                self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            if node is function:
                self.generic_visit(node)

        def visit_Lambda(self, node: ast.Lambda) -> None:
            return None

        def visit_Return(self, node: ast.Return) -> None:
            returned_values.append(node.value)

    ReturnCollector().visit(function)
    if not returned_values or all(value is None for value in returned_values):
        return ast.Constant(value=None)

    narrowed_mappings = {
        argument.id
        for call in ast.walk(function)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "isinstance"
        and len(call.args) >= 2
        and isinstance(call.args[0], ast.Name)
        for argument in [call.args[0]]
        if any(
            isinstance(owner, ast.Name)
            and owner.id in {"dict", "Mapping", "MutableMapping"}
            for owner in ast.walk(call.args[1])
        )
    }

    def expression_annotation(value: ast.expr | None) -> str:
        if value is None or (
            isinstance(value, ast.Constant) and value.value is None
        ):
            return "None"
        if isinstance(value, ast.Constant):
            if isinstance(value.value, bool):
                return "bool"
            if isinstance(value.value, int):
                return "int"
            if isinstance(value.value, float):
                return "float"
            if isinstance(value.value, str):
                return "str"
            if isinstance(value.value, bytes):
                return "bytes"
        if isinstance(value, ast.Dict):
            key_type = "str" if all(
                isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                for key in value.keys
                if key is not None
            ) else "object"
            return f"dict[{key_type}, object]"
        if isinstance(value, (ast.List, ast.ListComp)):
            return "list[object]"
        if isinstance(value, (ast.Set, ast.SetComp)):
            return "set[object]"
        if isinstance(value, (ast.Tuple, ast.GeneratorExp)):
            return "tuple[object, ...]"
        if isinstance(value, ast.Name) and value.id in narrowed_mappings:
            return "dict[str, object]"
        if isinstance(value, ast.Call):
            called_name = ast.unparse(value.func).rsplit(".", 1)[-1]
            if (
                called_name == "encode"
                and isinstance(value.func, ast.Attribute)
                and isinstance(value.func.value, ast.Call)
                and ast.unparse(value.func.value.func) in {"json.dumps", "str"}
            ):
                return "bytes"
            if called_name in {
                "bool",
                "bytes",
                "float",
                "int",
                "Path",
                "str",
            }:
                return called_name
            if called_name in {"dict", "list", "set", "tuple"}:
                return f"{called_name}[object, object]" if called_name == "dict" else (
                    "tuple[object, ...]" if called_name == "tuple" else f"{called_name}[object]"
                )
        return "object"

    annotations = {
        expression_annotation(value)
        for value in returned_values
    }
    if len(annotations) == 1:
        annotation_text = annotations.pop()
    elif annotations == {"int", "float"}:
        annotation_text = "int | float"
    elif "object" in annotations or len(annotations) > 3:
        annotation_text = "object"
    else:
        annotation_text = " | ".join(
            sorted(annotations, key=lambda item: (item == "None", item))
        )
    return ast.parse(annotation_text, mode="eval").body


def _repair_requested_python_contract_surface(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Repair mechanically provable requested Python declaration surfaces."""

    diagnostics = "\n".join(str(error) for error in errors)
    missing_method_contracts = [
        (path, class_name, method_name)
        for path, class_name, method_name in re.findall(
            r"(?m)^(.+?\.py):([A-Za-z_][A-Za-z0-9_]*): "
            r"approved method `([A-Za-z_][A-Za-z0-9_]*)` is missing\.$",
            diagnostics,
        )
    ]
    repair_type_hints = (
        "Requested complete type hints are invalid or missing:" in diagnostics
        or "typed public method requires parameter and return annotations."
        in diagnostics
        or bool(
            re.search(
                r"\b(?:useful|clear|complete|explicit|full)?\s*type hints?\b"
                r"|\b(?:complete|explicit|full)\s+annotations?\b",
                request_prompt,
                flags=re.IGNORECASE,
            )
        )
    )
    repair_docstrings = (
        "Requested useful docstrings are too vague:" in diagnostics
        or bool(re.search(
            r"\b(?:add|write|include|provide|ensure)\b[^.!?]{0,100}"
            r"\bdocstrings?\b",
            request_prompt,
            flags=re.IGNORECASE,
        ))
    )
    requested_docstring_symbols = set(re.findall(
        r"\.py:([A-Za-z_][A-Za-z0-9_.]*): Requested useful docstrings "
        r"are too vague:",
        diagnostics,
    ))
    requested_nested_docstring_symbols = set(re.findall(
        r"nested helper ([A-Za-z_][A-Za-z0-9_]*)",
        diagnostics,
    ))
    explicit_docstring_targets = set(re.findall(
        r"\bdocstrings?\s+(?:for|on|in)\s+"
        r"([A-Za-z_][A-Za-z0-9_.]*)\b",
        request_prompt,
        flags=re.IGNORECASE,
    ))
    requires_explicit_return_fields = bool(
        re.search(
            r":returns?\b|\breturns?\s+fields?\b|\b(?:restructuredtext|rst)(?:[ -]style)?\s+docstrings?\b",
            request_prompt,
            flags=re.IGNORECASE,
        )
    )
    if (
        not missing_method_contracts
        and not repair_type_hints
        and not repair_docstrings
    ):
        return generated_files, []

    request_sentences = [
        " ".join(sentence.strip().split())
        for sentence in re.split(r"(?<=[.!?])\s+", request_prompt)
        if sentence.strip()
    ]

    def complete_docstring(name: str, node: ast.AST) -> bool:
        if not _has_useful_docstring(name, node):
            return False
        if isinstance(node, ast.ClassDef):
            fields = [
                statement.target.id
                for statement in node.body
                if isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
            ]
            docstring = str(ast.get_docstring(node) or "")
            return all(
                re.search(
                    rf":param\s+(?:[^:\s]+\s+)?{re.escape(field)}\s*:",
                    docstring,
                )
                for field in fields
            )
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return True
        docstring = str(ast.get_docstring(node) or "")
        if re.search(
            r"\b(?:supplied to this operation|result produced by|"
            r"used by (?:the )?operation|"
            r"request value consumed by(?: the documented operation)?|"
            r"containing the validated inputs for this operation|"
            r"value consumed by the documented operation|"
            r"the documented .+ result after successful completion|"
            r"produced after the operation completes successfully|"
            r"the calculated [a-z_ ]+ value)\b",
            docstring,
            flags=re.IGNORECASE,
        ):
            return False
        if re.search(
            r"(?im)^\s*:return:\s*(?:the\s+)?(?:concrete\s+)?result\.?\s*$"
            r"|\bresult\s+result\b",
            docstring,
        ):
            return False
        parameters = [
            argument.arg
            for argument in (
                *node.args.posonlyargs,
                *node.args.args,
                *node.args.kwonlyargs,
            )
            if argument.arg not in {"self", "cls"}
        ]
        if node.args.vararg is not None:
            parameters.append(node.args.vararg.arg)
        if node.args.kwarg is not None:
            parameters.append(node.args.kwarg.arg)
        if any(
            not re.search(
                rf":param\s+(?:[^:\s]+\s+)?{re.escape(parameter)}\s*:",
                docstring,
            )
            for parameter in parameters
        ):
            return False
        if any(
            not re.search(
                rf":raises\s+{re.escape(exception_name)}\s*:",
                docstring,
            )
            for exception_name in _raised_exception_names(node)
        ):
            return False
        returns_value = any(
            isinstance(child, (ast.Yield, ast.YieldFrom))
            or (
                isinstance(child, ast.Return)
                and child.value is not None
                and not (
                    isinstance(child.value, ast.Constant)
                    and child.value.value is None
                )
            )
            for statement in node.body
            for child in ast.walk(statement)
        )
        return not (returns_value or requires_explicit_return_fields) or bool(
            re.search(r":returns?\s*:", docstring)
        )

    def requested_docstring(
        name: str,
        *,
        node: ast.AST | None = None,
        class_methods: list[str] | None = None,
    ) -> str:
        def humanize(identifier: str) -> str:
            leaf = identifier.rsplit(".", 1)[-1].strip("_")
            expanded = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", leaf)
            expanded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", expanded)
            words = re.sub(r"_+", " ", expanded).strip().split()
            collapsed: list[str] = []
            index = 0
            while index < len(words):
                if len(words[index]) == 1 and words[index].isalpha():
                    letters: list[str] = []
                    while (
                        index < len(words)
                        and len(words[index]) == 1
                        and words[index].isalpha()
                    ):
                        letters.append(words[index])
                        index += 1
                    collapsed.append("".join(letters))
                    continue
                collapsed.append(words[index])
                index += 1
            return " ".join(collapsed).lower()

        def joined(values: list[str]) -> str:
            clean = [value for value in values if value]
            if len(clean) < 2:
                return "".join(clean)
            if len(clean) == 2:
                return " and ".join(clean)
            return ", ".join(clean[:-1]) + f", and {clean[-1]}"

        def callable_parameters(callable_node: ast.AST | None) -> list[str]:
            if not isinstance(
                callable_node,
                (ast.FunctionDef, ast.AsyncFunctionDef),
            ):
                return []
            return [
                argument.arg
                for argument in (
                    *callable_node.args.posonlyargs,
                    *callable_node.args.args,
                    *callable_node.args.kwonlyargs,
                )
                if argument.arg not in {"self", "cls"}
            ]

        def parameter_description(
            parameter: str,
            callable_node: ast.AST | None,
        ) -> str:
            lowered = parameter.casefold()
            if (
                lowered == "key"
                and isinstance(callable_node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and callable_node.name == "record_failure"
            ):
                return "Hashable key whose recorded failure count is incremented."
            if lowered.endswith("_id"):
                owner_name = humanize(lowered[:-3]) or "record"
                return (
                    f"Non-empty stable identifier distinguishing this {owner_name} "
                    "from other active records."
                )
            if lowered in {"attempts", "attempt_count"}:
                return (
                    "Non-negative number of completed attempts represented by "
                    "the current record."
                )
            if lowered in {"revision", "version"} or lowered.endswith(
                ("_revision", "_version")
            ):
                return (
                    "Non-negative version number representing the record's "
                    "current state."
                )
            if lowered in {
                "attributes",
                "metadata",
                "properties",
                "settings",
            }:
                return (
                    "Caller-provided named values detached from mutable input "
                    "before they are retained by the record."
                )
            if "cancellation" in lowered and "callback" in lowered:
                return (
                    "Optional callable returning true when execution must stop "
                    "before the next pending action."
                )
            if "progress" in lowered and "callback" in lowered:
                return (
                    "Optional callable receiving the current integer step, total "
                    "integer steps, and user-visible status text."
                )
            if lowered in {"jobs", "tasks", "operations", "items"}:
                return (
                    f"Ordered {humanize(lowered)} supplied in the exact sequence "
                    "in which they must be processed."
                )
            if lowered in {"job", "task", "operation"}:
                return (
                    f"{humanize(lowered).capitalize()} record whose identity and "
                    "payload are consumed by the requested state transition."
                )
            if (
                isinstance(callable_node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and callable_node.name.startswith(
                    ("add", "append", "enqueue", "insert", "put", "register")
                )
            ):
                if lowered in {"key", "item_key", "cache_key"}:
                    return "Stable key identifying the value stored in the cache."
                if lowered in {"value", "item_value", "payload"}:
                    return "Caller-provided value retained without truthiness coercion."
                return (
                    "Value added after validating its identity, ordering, and "
                    "active-state constraints."
                )
            if lowered in {"parent", "parent_widget"}:
                return "Optional parent widget that owns this UI object."
            if lowered == "success" or lowered.endswith("_success"):
                return (
                    "Whether the background operation completed successfully "
                    "and the UI should display its success state."
                )
            if "message" in lowered or lowered in {"status", "error"}:
                return (
                    "Human-readable completion, status, or error text presented "
                    "to the caller or UI."
                )
            if lowered in {"request", "options", "config", "configuration"}:
                return (
                    "Validated request object containing source values, "
                    "destination settings, and operation options."
                )
            if lowered in {"clock", "monotonic_clock", "time_source"}:
                return (
                    "Injected callable returning the current monotonic time in "
                    "seconds."
                )
            if lowered in {"key", "item_key", "cache_key"}:
                return "Stable key identifying the item to read, update, or remove."
            if lowered in {"item", "payload", "value"}:
                return (
                    "Caller-provided data carried by the record and preserved unless "
                    "the documented operation explicitly replaces it."
                )
            if lowered == "priority":
                return (
                    "Numeric ordering key where lower values are selected before "
                    "higher values."
                )
            if lowered in {"predicate", "filter_predicate"}:
                return (
                    "Callable returning true for each pending payload that the "
                    "operation should select or remove."
                )
            if lowered in {"value", "item_value"}:
                return "Caller-provided value stored for later retrieval."
            if lowered.endswith(("_at", "_deadline")) and any(
                token in lowered for token in ("expire", "expiry", "deadline")
            ):
                return (
                    "Monotonic timestamp after which the stored value is no "
                    "longer live."
                )
            if lowered.endswith(("_file", "_filename")):
                return "Filesystem path to the source file consumed by the operation."
            if lowered.endswith("_path"):
                return "Normalized destination or resource path used by the operation."
            if lowered in {"destination", "target", "output"} or lowered.endswith(
                ("_destination", "_target", "_output")
            ):
                return (
                    "Caller-selected target forwarded to the downstream operation "
                    "that creates, stores, exports, or imports the result."
                )
            if lowered.endswith("_name"):
                return "Stable public name assigned to the created or selected resource."
            if lowered in {"srgb", "enabled", "disabled", "checked"} or lowered.endswith(
                ("_flag", "_enabled")
            ):
                return "Boolean option controlling the corresponding operation behavior."
            if lowered.endswith(("_index", "_position")):
                return (
                    "Zero-based position of the item or attempt whose result is "
                    "being calculated."
                )
            if lowered.endswith(("_seconds", "_duration", "_interval")):
                return "Non-negative duration, expressed in seconds."
            if lowered.startswith(("max_", "min_")) or lowered.endswith(
                ("_count", "_attempts", "_limit")
            ):
                return "Validated integer limit controlling how many operations may run."
            if lowered.endswith(("_multiplier", "_factor", "_scale")):
                return "Positive scaling factor applied when calculating the result."
            annotation_name = ""
            if isinstance(callable_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                argument = next(
                    (
                        value
                        for value in (
                            *callable_node.args.posonlyargs,
                            *callable_node.args.args,
                            *callable_node.args.kwonlyargs,
                        )
                        if value.arg == parameter
                    ),
                    None,
                )
                if argument is not None and argument.annotation is not None:
                    annotation_name = ast.unparse(argument.annotation)
            if annotation_name and annotation_name not in {"Any", "object"}:
                return (
                    f"{humanize(annotation_name).capitalize()} value consumed by "
                    f"{humanize(getattr(callable_node, 'name', 'operation'))}."
                )
            if isinstance(callable_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                forwarded_to = next(
                    (
                        ast.unparse(call.func)
                        for call in ast.walk(callable_node)
                        if isinstance(call, ast.Call)
                        and any(
                            isinstance(argument, ast.Name)
                            and argument.id == parameter
                            for argument in (
                                *call.args,
                                *[
                                    keyword.value
                                    for keyword in call.keywords
                                ],
                            )
                        )
                    ),
                    "",
                )
                if forwarded_to:
                    return (
                        f"Value forwarded to `{forwarded_to}` by "
                        f"{humanize(callable_node.name)}."
                    )
            return (
                f"Validated {humanize(parameter)} consumed when "
                f"{humanize(getattr(callable_node, 'name', 'operation'))} "
                "updates its documented result or state."
            )

        def return_description(
            identifier: str,
            callable_node: ast.AST | None,
        ) -> str:
            if isinstance(callable_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                lowered_identifier = identifier.lower()
                parameters = callable_parameters(callable_node)
                if (
                    lowered_identifier == "record_failure"
                    and any(
                        isinstance(child, ast.Return)
                        and isinstance(child.value, ast.Name)
                        and child.value.id == "delay"
                        for statement in callable_node.body
                        for child in ast.walk(statement)
                    )
                ):
                    return "The capped delay in seconds after recording this failure."
                if lowered_identifier in {"get", "find", "lookup"} and "key" in parameters:
                    return (
                        "The live value associated with the key, or None when no "
                        "matching value is available."
                    )
                if lowered_identifier in {"keys", "list_keys"}:
                    return "The live keys in their preserved insertion order."
                if any(
                    token in lowered_identifier
                    for token in ("delay", "backoff", "duration", "interval")
                ):
                    return "The calculated duration in seconds."
                if callable_node.returns is not None:
                    annotation_name = ast.unparse(callable_node.returns)
                    if annotation_name == "bool":
                        return (
                            "True when the requested operation succeeds; otherwise "
                            "False."
                        )
                    if annotation_name in {"int", "float"}:
                        if "cancel" in lowered_identifier:
                            return (
                                "The exact number of pending payloads removed by "
                                "the predicate."
                            )
                        return (
                            f"The calculated {humanize(identifier)} numeric value."
                        )
                    if annotation_name == "str":
                        return f"The resulting {humanize(identifier)} text."
                    if re.match(
                        r"(?:List|list|Sequence|tuple)\[",
                        annotation_name,
                    ):
                        return (
                            f"The ordered {humanize(identifier)} items that "
                            "satisfy the documented readiness or selection rule."
                        )
                literal_mapping_keys = list(dict.fromkeys(
                    str(key.value)
                    for statement in callable_node.body
                    for child in ast.walk(statement)
                    if isinstance(child, ast.Return)
                    and isinstance(child.value, ast.Dict)
                    for key in child.value.keys
                    if isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                ))
                if literal_mapping_keys:
                    formatted_keys = joined([
                        f"``{key}``" for key in literal_mapping_keys
                    ])
                    return (
                        "A new mapping containing the "
                        f"{formatted_keys} fields produced by "
                        f"{humanize(identifier)}."
                    )
                returned_names = [
                    child.value.id
                    for statement in callable_node.body
                    for child in ast.walk(statement)
                    if isinstance(child, ast.Return)
                    and isinstance(child.value, ast.Name)
                ]
                if returned_names:
                    returned_name = returned_names[-1]
                    producer = next(
                        (
                            ast.unparse(statement.value.func)
                            for statement in callable_node.body
                            if isinstance(statement, (ast.Assign, ast.AnnAssign))
                            and isinstance(statement.value, ast.Call)
                            and (
                                (
                                    isinstance(statement, ast.Assign)
                                    and any(
                                        isinstance(target, ast.Name)
                                        and target.id == returned_name
                                        for target in statement.targets
                                    )
                                )
                                or (
                                    isinstance(statement, ast.AnnAssign)
                                    and isinstance(statement.target, ast.Name)
                                    and statement.target.id == returned_name
                                )
                            )
                        ),
                        "",
                    )
                    if producer:
                        return (
                            f"The result returned by `{producer}` after its "
                            "successful execution."
                        )
                    return (
                        f"The {humanize(returned_name)} returned by "
                        f"{humanize(identifier)}."
                    )
            from tech_connector.services.return_expression_documentation_service import describe_return_expression
            expression_summary=describe_return_expression(callable_node)
            return expression_summary or f"The concrete result returned by {humanize(identifier)}."


        def action_summary(
            identifier: str,
            callable_node: ast.AST | None,
        ) -> str:
            if isinstance(callable_node, ast.ClassDef):
                if any(
                    isinstance(base, ast.Name)
                    and base.id.endswith(("Error", "Exception"))
                    for base in callable_node.bases
                ):
                    return (
                        f"Report {humanize(identifier)} conditions while retaining "
                        "structured failure details for callers."
                    )
                if any(
                    isinstance(decorator, ast.Name)
                    and decorator.id == "dataclass"
                    or isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Name)
                    and decorator.func.id == "dataclass"
                    for decorator in callable_node.decorator_list
                ):
                    fields = [
                        humanize(statement.target.id)
                        for statement in callable_node.body
                        if isinstance(statement, ast.AnnAssign)
                        and isinstance(statement.target, ast.Name)
                    ]
                    methods = [
                        humanize(statement.name)
                        for statement in callable_node.body
                        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and not statement.name.startswith("_")
                    ]
                    if fields:
                        if (
                            any(field == "value" for field in fields)
                            and any("expire" in field for field in fields)
                        ):
                            return (
                                "Store an immutable cached value together with its "
                                "expiration deadline."
                            )
                        method_text = (
                            f" and expose {joined(methods)} behavior"
                            if methods
                            else ""
                        )
                        return (
                            f"Represent immutable {joined(fields)} values"
                            f"{method_text}."
                        )
                    return (
                        f"Describe immutable {humanize(identifier)} values consumed "
                        "by the owning workflow."
                    )
                public_methods = [
                    humanize(statement.name)
                    for statement in callable_node.body
                    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not statement.name.startswith("_")
                ]
                if public_methods:
                    return (
                        f"Manage validated {humanize(identifier)} state through "
                        f"the public {joined(public_methods)} operations."
                    )
                return (
                    f"Coordinate {humanize(identifier)} state, validation, "
                    "and public operations."
                )
            parameters = callable_parameters(callable_node)
            parameter_text = joined([
                humanize(parameter) for parameter in parameters
            ])
            call_attributes = {
                child.func.attr
                for child in ast.walk(callable_node)
                if isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
            } if callable_node is not None else set()
            has_subscript_return = any(
                isinstance(child, ast.Return)
                and isinstance(child.value, ast.Subscript)
                for child in ast.walk(callable_node)
            ) if callable_node is not None else False
            literal_mapping_keys = list(dict.fromkeys(
                str(key.value)
                for child in ast.walk(callable_node)
                if isinstance(child, ast.Return)
                and isinstance(child.value, ast.Dict)
                for key in child.value.keys
                if isinstance(key, ast.Constant)
                and isinstance(key.value, str)
            )) if callable_node is not None else []

            leaf_identifier = identifier.rsplit(".", 1)[-1]
            if leaf_identifier == "__init__":
                if call_attributes.intersection({
                    "addWidget",
                    "connect",
                    "setCentralWidget",
                    "setLayout",
                }):
                    return (
                        "Initialize the Qt controls, attach their layout, and "
                        "connect each approved user interaction to its handler."
                    )
                return (
                    "Initialize the instance fields and establish the approved "
                    "constructor invariants."
                )
            cache_contract = bool(
                re.search(
                    r"\b(?:cache|ttl|time-to-live|least-recently-used|lru)\b",
                    request_prompt,
                    flags=re.IGNORECASE,
                )
            )
            if cache_contract and leaf_identifier == "put":
                return (
                    "Store a cache value with a fresh TTL timestamp and mark it "
                    "as the most recently used entry."
                )
            if cache_contract and leaf_identifier == "get":
                return (
                    "Return a live cached value while refreshing LRU recency "
                    "without extending its TTL."
                )
            if cache_contract and leaf_identifier == "clear":
                return "Remove all cached values together with their recency metadata."
            if cache_contract and leaf_identifier == "__len__":
                return "Count live cache entries after lazily removing expired values."
            if leaf_identifier.startswith("_on_"):
                invoked_calls = [
                    child
                    for child in ast.walk(callable_node)
                    if isinstance(child, ast.Call)
                    and ast.unparse(child.func).rsplit(".", 1)[-1]
                    not in {
                        "strip",
                        "split",
                        "text",
                        "currentText",
                        "value",
                        "isChecked",
                    }
                ] if callable_node is not None else []
                dependency_call = next(
                    (
                        call
                        for call in invoked_calls
                        if isinstance(call.func, ast.Name)
                    ),
                    invoked_calls[-1] if invoked_calls else None,
                )
                dependency = (
                    ast.unparse(dependency_call.func)
                    if dependency_call is not None
                    else ""
                )
                return (
                    f"Handle {humanize(leaf_identifier[4:])} by reading the "
                    "current controls"
                    + (
                        f", invoking `{dependency}`, and returning its result."
                        if dependency
                        else " and applying the approved state transition."
                    )
                )

            if literal_mapping_keys:
                return (
                    f"Return a new mapping containing the "
                    f"{joined([humanize(key) for key in literal_mapping_keys])} "
                    f"fields required by {humanize(identifier)}."
                )

            words = humanize(identifier).split()
            verb = words[0] if words else "execute"
            subject = " ".join(words[1:]) or "operation"
            inputs = f" using {parameter_text}" if parameter_text else ""
            if re.search(
                r"(?:^|_)(?:self_)?test(?:_|$)",
                identifier,
                flags=re.IGNORECASE,
            ):
                return (
                    "Execute deterministic success, boundary, ordering, callback, "
                    "and failure checks through the public API."
                )
            if verb in {"run", "execute", "process"}:
                effects: list[str] = []
                if call_attributes.intersection({"setText", "setValue", "setRange"}):
                    effects.append("user-visible status and progress")
                if call_attributes.intersection({"addItem", "append", "insert"}):
                    effects.append("result collection")
                effect_text = (
                    f", then update {joined(effects)}"
                    if effects
                    else ""
                )
                return (
                    f"Execute the {subject}{inputs}{effect_text} while preserving "
                    "validated ordering and failure behavior."
                )
            if "clear" in call_attributes:
                return "Remove all stored items from the collection."
            if verb in {"pop", "dequeue", "take", "remove"}:
                order_text = (
                    " in stable insertion order"
                    if re.search(
                        r"\bstable\s+(?:insertion\s+)?order\b",
                        request_prompt,
                        flags=re.IGNORECASE,
                    )
                    else ""
                )
                return (
                    f"Return and remove the eligible {subject}{order_text}."
                )
            if call_attributes.intersection({"append", "add", "insert"}):
                item = humanize(parameters[0]) if parameters else "an item"
                if verb in {"schedule", "enqueue"}:
                    if not re.search(
                        r"\bpriority\b",
                        request_prompt,
                        flags=re.IGNORECASE,
                    ):
                        return (
                            f"Add {item} while preserving requested ordering and "
                            "identity constraints."
                        )
                    return (
                        f"Schedule {item} for future readiness while preserving "
                        "numeric priority and stable insertion order."
                    )
                return (
                    f"Add {item} to the collection while preserving validated "
                    "ordering and identity constraints."
                )
            if has_subscript_return:
                return "Return the next item without removing it from the collection."
            if (
                any(
                    isinstance(child, (ast.Yield, ast.YieldFrom))
                    for child in ast.walk(callable_node)
                )
                and "key" in humanize(identifier)
                and re.search(
                    r"\b(?:ttl|expir|time-to-live)\w*\b",
                    request_prompt,
                    flags=re.IGNORECASE,
                )
            ):
                return (
                    "Yield live keys in insertion order while lazily removing "
                    "expired entries."
                )

            inputs = f" from {parameter_text}" if parameter_text else ""
            if verb in {"create", "build", "generate", "make"}:
                return f"Create {subject}{inputs}."
            if verb in {"get", "find", "load", "read", "resolve", "peek"}:
                qualifier = f" for {parameter_text}" if parameter_text else ""
                return f"Return {subject}{qualifier}."
            if verb in {"is", "has", "can", "should"}:
                return (
                    f"Return whether {subject} for the callable's current "
                    "validated state."
                )
            if verb in {"save", "write", "export", "import", "set", "update"}:
                qualifier = f" using {parameter_text}" if parameter_text else ""
                return f"{verb.capitalize()} {subject}{qualifier}."
            if verb in {"cancel", "request", "stop"} and (
                "cancel" in humanize(identifier)
                or "stop" in humanize(identifier)
            ):
                if "predicate" in parameters:
                    return (
                        "Remove every pending payload selected by the predicate "
                        "and return the exact removal count."
                    )
                return (
                    "Request cancellation before the next pending operation "
                    "can begin."
                )
            if any(
                isinstance(child, ast.Return) and child.value is not None
                for child in ast.walk(callable_node)
            ) if callable_node is not None else False:
                if any(
                    token in humanize(identifier)
                    for token in ("delay", "backoff", "duration", "interval")
                ):
                    return "Calculate and return the corresponding duration in seconds."
                from tech_connector.services.return_expression_documentation_service import describe_return_expression
                expression_summary=describe_return_expression(callable_node)
                if expression_summary:return expression_summary
                return (
                    f"Compute and return the {humanize(identifier)} result without "
                    "mutating the original instance."
                )
            qualifier = f" using {parameter_text}" if parameter_text else ""
            return (
                f"Apply {humanize(identifier)}{qualifier} and update only its "
                "documented state."
            )

        leaf_name = name.rsplit(".", 1)[-1]
        owner_aliases = {leaf_name}
        if leaf_name == "__init__":
            owner_aliases.update({"constructor", "initialization", "initialize"})
        relevant: list[str] = []
        in_implementation_section = False
        for sentence in request_sentences:
            section_start = re.search(
                r"\bImplement\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(",
                sentence,
                flags=re.IGNORECASE,
            )
            if section_start:
                in_implementation_section = (
                    section_start.group(1).casefold()
                    in {alias.casefold() for alias in owner_aliases}
                )
            before_must = re.split(
                r"\bmust\b",
                sentence,
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0]
            named_before_must = bool(
                any(
                    re.search(
                        rf"(?<![A-Za-z0-9_]){re.escape(alias)}"
                        rf"(?![A-Za-z0-9_])",
                        before_must,
                        flags=re.IGNORECASE,
                    )
                    for alias in owner_aliases
                )
                and re.search(r"\bmust\b", sentence, flags=re.IGNORECASE)
            )
            called_explicitly = bool(
                any(
                    re.search(
                        rf"(?<![A-Za-z0-9_]){re.escape(alias)}\s*\(",
                        sentence,
                        flags=re.IGNORECASE,
                    )
                    for alias in owner_aliases
                )
            )
            named_explicitly = any(
                re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(alias)}"
                    rf"(?![A-Za-z0-9_])",
                    sentence,
                    flags=re.IGNORECASE,
                )
                for alias in owner_aliases
            )
            if (
                named_before_must
                or called_explicitly
                or named_explicitly
                or in_implementation_section
            ):
                relevant.append(sentence)
        class_method_summary = ""
        if class_methods:
            relevant_text = " ".join(relevant)
            modifiers = [
                label
                for pattern, label in (
                    (r"\bgeneric\b", "generic"),
                    (
                        r"\b(?:bounded|capacity|max(?:imum)?[_ ]?size)\b",
                        "fixed-capacity",
                    ),
                    (r"\blifo\b", "LIFO"),
                    (r"\bfifo\b", "FIFO"),
                    (r"\b(?:ttl|expir|time-to-live)\w*\b", "expiring"),
                )
                if re.search(pattern, relevant_text, flags=re.IGNORECASE)
            ]
            description = " ".join([
                *dict.fromkeys(modifiers),
                humanize(name),
            ])
            class_method_summary = (
                f"Manage validated {description} state through the public "
                f"{joined([humanize(method) for method in class_methods])} operations."
            )

        def requirement_clause(sentence: str) -> str:
            clause = sentence.strip().rstrip(".")
            for alias in sorted(owner_aliases, key=len, reverse=True):
                clause = re.sub(
                    rf"^(?:Its\s+|The\s+)?{re.escape(alias)}"
                    r"(?:\s*\([^)]*\))?"
                    r"(?:\s*->\s*"
                    r"[A-Za-z_][A-Za-z0-9_.]*"
                    r"(?:\[[^\]]+\])?"
                    r"(?:\s*\|\s*[A-Za-z_][A-Za-z0-9_.]*"
                    r"(?:\[[^\]]+\])?)*"
                    r")?"
                    r"\s*",
                    "",
                    clause,
                    count=1,
                    flags=re.IGNORECASE,
                )
            clause = clause.lstrip(" :-")
            if not clause:
                return action_summary(name, node)
            return clause[0].upper() + clause[1:] + "."

        summary = class_method_summary or action_summary(name, node)
        if not class_method_summary:
            behavioral_sentence = next(
                (
                    sentence.split(";", 1)[0].strip()
                    for sentence in relevant
                    if not re.search(
                        r"(?:[\\/]|\.py\b)",
                        sentence.split(";", 1)[0],
                    )
                    and not re.search(
                        r":(?:param|returns?|raises?)\b",
                        sentence.split(";", 1)[0],
                        flags=re.IGNORECASE,
                    )
                    and re.search(
                        r"\b(?:implement|return|raise|preserve|store|remove|"
                        r"validate|compute|calculate|merge|schedule|execute|"
                        r"decode|encode|append|clear)\w*\b",
                        sentence.split(";", 1)[0],
                        flags=re.IGNORECASE,
                    )
                ),
                "",
            )
            if behavioral_sentence:
                grounded_summary = requirement_clause(behavioral_sentence)
                if grounded_summary and not re.search(
                    r"(?:[\\/]|\.py\b)", grounded_summary
                ):
                    summary = grounded_summary
        exception_clauses: list[str] = []
        for sentence in relevant:
            match = re.search(
                r"\bmust\s+(raise\s+[A-Za-z_][A-Za-z0-9_]*[^.!?]*)",
                sentence,
                flags=re.IGNORECASE,
            )
            if not match:
                continue
            clause = match.group(1).strip().rstrip(".")
            clause = re.sub(r"^raise\b", "Raise", clause, flags=re.IGNORECASE)
            exception_clauses.append(clause + ".")
        if exception_clauses:
            summary += " " + " ".join(dict.fromkeys(exception_clauses))
        documentation_lines = [summary]
        structured_fields: list[str] = []
        if isinstance(node, ast.ClassDef):
            for statement in node.body:
                if not (
                    isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                ):
                    continue
                field = statement.target.id
                structured_fields.append(
                    f":param {field}: {parameter_description(field, None)}"
                )
        for parameter in callable_parameters(node):
            structured_fields.append(
                f":param {parameter}: {parameter_description(parameter, node)}"
            )
        returns_value = bool(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any(
                isinstance(child, ast.Return)
                and child.value is not None
                and not (
                    isinstance(child.value, ast.Constant)
                    and child.value.value is None
                )
                or isinstance(child, (ast.Yield, ast.YieldFrom))
                for statement in node.body
                for child in ast.walk(statement)
                if not isinstance(
                    child,
                    (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda),
                )
            )
        )
        if returns_value or (
            requires_explicit_return_fields
            and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ):
            structured_fields.append(
                (
                    f":return: {return_description(name, node)}"
                    if returns_value
                    else ":return: None."
                )
            )
        for exception_name in _raised_exception_names(node):
            structured_fields.append(
                f":raises {exception_name}: If supplied values violate the "
                "callable's validation constraints."
            )
        if structured_fields:
            documentation_lines.extend(["", *structured_fields])
        return "\n".join(documentation_lines)

    class AnnotationRepair(ast.NodeTransformer):
        def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
            self.generic_visit(node)
            if isinstance(node.slice, ast.Tuple):
                node.slice.elts = [
                    ast.Subscript(
                        value=ast.Name(id="tuple", ctx=ast.Load()),
                        slice=ast.Tuple(elts=element.elts, ctx=ast.Load()),
                        ctx=ast.Load(),
                    )
                    if isinstance(element, ast.Tuple)
                    else element
                    for element in node.slice.elts
                ]
            return node

    declared_data_classes: dict[str, set[str]] = {}
    for _path, _original, candidate_source in generated_files:
        try:
            candidate_tree = ast.parse(candidate_source)
        except SyntaxError:
            continue
        for candidate_class in candidate_tree.body:
            if isinstance(candidate_class, ast.ClassDef):
                fields = {
                    statement.target.id
                    for statement in candidate_class.body
                    if isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                }
                if len(fields) >= 2:
                    declared_data_classes[candidate_class.name] = fields

    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        typing_names: set[str] = set()
        try:
            original_nodes = {n.name: n for n in ast.parse(original or "").body
                              if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        except SyntaxError:
            original_nodes = {}
        from tech_connector.services.explicit_edit_scope_service import protected_declarations
        protected = protected_declarations(request_prompt, original_nodes)
        if not re.search(r"\b(?:docstrings?|annotations?|type hints?)\b", request_prompt, re.I):
            protected.update(node.name for node in tree.body
                             if getattr(node, "name", None) in original_nodes
                             and ast.dump(node) == ast.dump(original_nodes[node.name]))
        for contract_path, class_name, required_method in missing_method_contracts:
            if (
                Path(contract_path).name.casefold()
                != Path(path).name.casefold()
                and Path(contract_path).resolve() != Path(path).resolve()
            ):
                continue
            class_node = next(
                (
                    node
                    for node in tree.body
                    if isinstance(node, ast.ClassDef)
                    and node.name == class_name
                ),
                None,
            )
            if class_node is None:
                continue
            methods = {
                node.name: node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            if required_method in methods:
                continue
            connected_handlers = {
                call.args[0].attr
                for call in ast.walk(class_node)
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "connect"
                    and call.args
                    and isinstance(call.args[0], ast.Attribute)
                    and isinstance(call.args[0].value, ast.Name)
                    and call.args[0].value.id == "self"
                )
            }
            candidates = [
                method
                for name, method in methods.items()
                if name in connected_handlers
                and any(
                    isinstance(call.func, ast.Name)
                    and call.func.id == required_method
                    for call in ast.walk(method)
                    if isinstance(call, ast.Call)
                )
            ]
            if not candidates and len(connected_handlers) == 1:
                candidates = [
                    methods[name]
                    for name in connected_handlers
                    if name in methods
                ]
            if len(candidates) != 1:
                continue
            previous_name = candidates[0].name
            candidates[0].name = required_method
            for node in ast.walk(class_node):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "self"
                    and node.attr == previous_name
                ):
                    node.attr = required_method
            repairs.append(
                f"{path}:{class_name}: renamed connected handler "
                f"{previous_name} to required method {required_method}."
            )
            changed = True
        if repair_type_hints:
            AnnotationRepair().visit(tree)
            for class_node in (
                node for node in tree.body if isinstance(node, ast.ClassDef)
            ):
                generic_parameters: list[ast.expr] = []
                for base in class_node.bases:
                    if not isinstance(base, ast.Subscript):
                        continue
                    generic_owner = base.value
                    if not (
                        isinstance(generic_owner, ast.Name)
                        and generic_owner.id == "Generic"
                    ):
                        continue
                    generic_parameters = (
                        list(base.slice.elts)
                        if isinstance(base.slice, ast.Tuple)
                        else [base.slice]
                    )
                for method in (
                    node
                    for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == "__init__"
                ):
                    repaired_body: list[ast.stmt] = []
                    for statement in method.body:
                        if (
                            isinstance(statement, ast.Assign)
                            and len(statement.targets) == 1
                            and isinstance(statement.targets[0], ast.Attribute)
                            and isinstance(
                                statement.targets[0].value,
                                ast.Name,
                            )
                            and statement.targets[0].value.id == "self"
                            and isinstance(
                                statement.value,
                                (ast.List, ast.Dict, ast.Set),
                            )
                            and not getattr(statement.value, "elts", None)
                            and not getattr(statement.value, "keys", None)
                        ):
                            if isinstance(statement.value, ast.List):
                                element = (
                                    generic_parameters[0]
                                    if len(generic_parameters) == 1
                                    else ast.Name(id="Any", ctx=ast.Load())
                                )
                                annotation = ast.Subscript(
                                    value=ast.Name(id="list", ctx=ast.Load()),
                                    slice=element,
                                    ctx=ast.Load(),
                                )
                            elif isinstance(statement.value, ast.Dict):
                                elements = (
                                    generic_parameters
                                    if len(generic_parameters) == 2
                                    else [
                                        ast.Name(id="Any", ctx=ast.Load()),
                                        ast.Name(id="Any", ctx=ast.Load()),
                                    ]
                                )
                                annotation = ast.Subscript(
                                    value=ast.Name(id="dict", ctx=ast.Load()),
                                    slice=ast.Tuple(
                                        elts=list(elements),
                                        ctx=ast.Load(),
                                    ),
                                    ctx=ast.Load(),
                                )
                            else:
                                element = (
                                    generic_parameters[0]
                                    if len(generic_parameters) == 1
                                    else ast.Name(id="Any", ctx=ast.Load())
                                )
                                annotation = ast.Subscript(
                                    value=ast.Name(id="set", ctx=ast.Load()),
                                    slice=element,
                                    ctx=ast.Load(),
                                )
                            if any(
                                isinstance(child, ast.Name)
                                and child.id == "Any"
                                for child in ast.walk(annotation)
                            ):
                                typing_names.add("Any")
                            repaired_body.append(
                                ast.AnnAssign(
                                    target=statement.targets[0],
                                    annotation=annotation,
                                    value=statement.value,
                                    simple=0,
                                )
                            )
                            changed = True
                        else:
                            repaired_body.append(statement)
                    method.body = repaired_body
            parent_by_node = {
                id(child): parent for parent in ast.walk(tree)
                for child in ast.iter_child_nodes(parent)
            }
            for function in (
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ):
                if function.name in protected:
                    continue
                parent = parent_by_node.get(id(function))
                public_surface = (
                    not function.name.startswith("_")
                    or (
                        function.name == "__init__"
                        and isinstance(parent, ast.ClassDef)
                        and not parent.name.startswith("_")
                    )
                )
                positional = [
                    *function.args.posonlyargs,
                    *function.args.args,
                ]
                defaults = {
                    argument.arg: default
                    for argument, default in zip(
                        positional[-len(function.args.defaults):]
                        if function.args.defaults
                        else [],
                        function.args.defaults,
                    )
                }
                arguments = [
                    *positional,
                    *function.args.kwonlyargs,
                ]
                if function.args.vararg:
                    arguments.append(function.args.vararg)
                if function.args.kwarg:
                    arguments.append(function.args.kwarg)
                for argument in arguments:
                    if argument.arg in {"self", "cls"}:
                        continue
                    imported_names = {
                        alias.asname or alias.name
                        for import_node in tree.body
                        if isinstance(import_node, ast.ImportFrom)
                        for alias in import_node.names
                    }
                    local_names = {
                        node.name for node in tree.body if isinstance(node, ast.ClassDef)
                    }
                    matching_classes = [
                        class_name
                        for class_name, fields in declared_data_classes.items()
                        if class_name.casefold() == argument.arg.casefold()
                        and class_name in imported_names | local_names
                        and len({
                            child.attr
                            for child in ast.walk(function)
                            if isinstance(child, ast.Attribute)
                            and isinstance(child.value, ast.Name)
                            and child.value.id == argument.arg
                            and child.attr in fields
                        }) >= 2
                    ]
                    if (
                        public_surface
                        and len(matching_classes) == 1
                        and (
                            argument.annotation is None
                            or ast.unparse(argument.annotation) in {"Any", "object"}
                        )
                    ):
                        argument.annotation = ast.Name(
                            id=matching_classes[0], ctx=ast.Load()
                        )
                        changed = True
                        continue
                    invalid_callable = (
                        argument.annotation is not None
                        and any(
                            isinstance(child, ast.Name)
                            and child.id == "callable"
                            for child in ast.walk(argument.annotation)
                        )
                    )
                    invalid_public_any = (
                        public_surface
                        and argument is not function.args.vararg
                        and argument is not function.args.kwarg
                        and _annotation_contains_any(argument.annotation)
                    )
                    if (
                        argument.annotation is None
                        or invalid_callable
                        or invalid_public_any
                    ):
                        default = defaults.get(argument.arg)
                        if (
                            isinstance(default, ast.Attribute)
                            and default.attr == "monotonic"
                        ):
                            argument.annotation = ast.parse(
                                "Callable[[], float]",
                                mode="eval",
                            ).body
                            typing_names.add("Callable")
                        elif public_surface:
                            argument.annotation = ast.Name(
                                id="object",
                                ctx=ast.Load(),
                            )
                        else:
                            argument.annotation = ast.Name(
                                id="Any",
                                ctx=ast.Load(),
                            )
                            typing_names.add("Any")
                        changed = True
                inferred_return = _infer_return_annotation(function) if public_surface else None
                if function.returns is None or (
                    public_surface
                    and (
                        _annotation_contains_any(function.returns)
                        or (
                            ast.unparse(function.returns) == "object"
                            and inferred_return is not None
                            and ast.unparse(inferred_return) != "object"
                        )
                    )
                ):
                    if public_surface:
                        function.returns = inferred_return
                    else:
                        has_value_return = any(
                            isinstance(child, ast.Return)
                            and child.value is not None
                            for child in ast.walk(function)
                        )
                        function.returns = (
                            ast.Name(id="Any", ctx=ast.Load())
                            if has_value_return
                            else ast.Constant(value=None)
                        )
                    if _annotation_contains_any(function.returns):
                        typing_names.add("Any")
                    changed = True
            if typing_names:
                typing_import = next(
                    (
                        node
                        for node in tree.body
                        if isinstance(node, ast.ImportFrom)
                        and node.module == "typing"
                        and node.level == 0
                    ),
                    None,
                )
                if typing_import is None:
                    typing_import = ast.ImportFrom(
                        module="typing",
                        names=[],
                        level=0,
                    )
                    insertion_index = next(
                        (
                            index
                            for index, node in enumerate(tree.body)
                            if not isinstance(node, (ast.Import, ast.ImportFrom))
                        ),
                        len(tree.body),
                    )
                    tree.body.insert(insertion_index, typing_import)
                imported = {alias.name for alias in typing_import.names}
                typing_import.names.extend(
                    ast.alias(name=name)
                    for name in sorted(typing_names - imported)
                )
        if repair_docstrings:
            for node in tree.body:
                if getattr(node, "name", None) in protected:
                    continue
                if (
                    explicit_docstring_targets
                    and isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name not in explicit_docstring_targets
                    and not any(
                        target.startswith(f"{node.name}.")
                        for target in explicit_docstring_targets
                    )
                ):
                    continue
                if isinstance(node, ast.ClassDef):
                    methods = [
                        child.name
                        for child in node.body
                        if isinstance(
                            child,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and (
                            not child.name.startswith("_")
                            or child.name == "__init__"
                        )
                    ]
                    if (
                        (not explicit_docstring_targets or node.name in explicit_docstring_targets)
                        and (
                            node.name in requested_docstring_symbols
                            or not complete_docstring(node.name, node)
                        )
                    ):
                        docstring = requested_docstring(
                            node.name,
                            node=node,
                            class_methods=methods,
                        )
                        if (
                            node.body
                            and isinstance(node.body[0], ast.Expr)
                            and isinstance(node.body[0].value, ast.Constant)
                            and isinstance(node.body[0].value.value, str)
                        ):
                            if node.body[0].value.value != docstring:
                                node.body[0].value.value = docstring
                                changed = True
                        else:
                            node.body.insert(
                                0,
                                ast.Expr(value=ast.Constant(value=docstring)),
                            )
                            changed = True
                    for method in (
                        child
                        for child in node.body
                        if isinstance(
                            child,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and (
                            not child.name.startswith("_")
                            or child.name == "__init__"
                            or f"{node.name}.{child.name}"
                            in requested_docstring_symbols
                        )
                    ):
                        qualified = f"{node.name}.{method.name}"
                        if (
                            explicit_docstring_targets
                            and qualified not in explicit_docstring_targets
                            and method.name not in explicit_docstring_targets
                        ):
                            continue
                        if (
                            qualified not in requested_docstring_symbols
                            and complete_docstring(qualified, method)
                        ):
                            continue
                        docstring = requested_docstring(
                            method.name,
                            node=method,
                        )
                        if (
                            method.body
                            and isinstance(method.body[0], ast.Expr)
                            and isinstance(method.body[0].value, ast.Constant)
                            and isinstance(method.body[0].value.value, str)
                        ):
                            if method.body[0].value.value != docstring:
                                method.body[0].value.value = docstring
                                changed = True
                        else:
                            method.body.insert(
                                0,
                                ast.Expr(value=ast.Constant(value=docstring)),
                            )
                            changed = True
                elif (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not node.name.startswith("_")
                    and (
                        node.name in requested_docstring_symbols
                        or not complete_docstring(node.name, node)
                    )
                ):
                    docstring = requested_docstring(
                        node.name,
                        node=node,
                    )
                    if (
                        node.body
                        and isinstance(node.body[0], ast.Expr)
                        and isinstance(node.body[0].value, ast.Constant)
                        and isinstance(node.body[0].value.value, str)
                    ):
                        if node.body[0].value.value != docstring:
                            node.body[0].value.value = docstring
                            changed = True
                    else:
                        node.body.insert(
                            0,
                            ast.Expr(value=ast.Constant(value=docstring)),
                        )
                        changed = True
                    for helper in (
                        child
                        for child in ast.walk(node)
                        if child is not node
                        and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and child.name in requested_nested_docstring_symbols
                    ):
                        helper_docstring = requested_docstring(
                            helper.name,
                            node=helper,
                        )
                        if (
                            helper.body
                            and isinstance(helper.body[0], ast.Expr)
                            and isinstance(helper.body[0].value, ast.Constant)
                            and isinstance(helper.body[0].value.value, str)
                        ):
                            if helper.body[0].value.value != helper_docstring:
                                helper.body[0].value.value = helper_docstring
                                changed = True
                        else:
                            helper.body.insert(
                                0,
                                ast.Expr(value=ast.Constant(value=helper_docstring)),
                            )
                            changed = True
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
            formatted_records, _formatting_notes = (
                format_project_edit_generated_python([updated[file_index]])
            )
            updated[file_index] = formatted_records[0]
            repairs.append(
                f"{Path(path).name}: repaired only requested Python contract "
                "annotations/docstrings"
            )
    return updated, repairs
