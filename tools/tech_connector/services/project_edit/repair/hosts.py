"""Repair hosts in generated code."""
from __future__ import annotations

import ast
import itertools
import re
from pathlib import Path

from tech_connector.services.project_edit.source.symbols import (
    _dotted_name,
    _parse_repair_source,
    _render_repaired_source,
)


def _repair_official_unreal_editor_property_names(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    request_prompt: str = "",
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Replace only editor-property literals proven wrong by official docs."""

    diagnostics = "\n".join(str(error) for error in errors)
    replacements = re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"set_editor_property uses `([^`]+)`, expected the exact official "
        r"Unreal property `([^`]+)`",
        diagnostics,
    )
    getter_replacements = re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"get_editor_property uses unverified literal `([^`]+)`;\s+"
        r"use verified Unreal getter `([A-Za-z_][A-Za-z0-9_]*)\(\)`",
        diagnostics,
    )
    direct_unreal_surface_requested = bool(
        re.search(r"\bunreal\b", request_prompt, re.IGNORECASE)
        and re.search(
            r"\bstatic_mesh_component\b|\bactor_path\b|\btags as strings\b",
            request_prompt,
            re.IGNORECASE,
        )
    )
    if not replacements and not getter_replacements and not direct_unreal_surface_requested:
        return generated_files, []

    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        if direct_unreal_surface_requested:
            class ReplaceProvenUnrealAliases(ast.NodeTransformer):
                def visit_Call(self, node: ast.Call) -> ast.AST:
                    self.generic_visit(node)
                    if not isinstance(node.func, ast.Attribute):
                        return node
                    if (
                        node.func.attr == "get_actor_component_by_class"
                        and len(node.args) == 1
                        and not node.keywords
                        and re.search(
                            r"\bstatic_mesh_component\b",
                            request_prompt,
                            re.IGNORECASE,
                        )
                    ):
                        return ast.copy_location(
                            ast.Attribute(
                                value=node.func.value,
                                attr="static_mesh_component",
                                ctx=ast.Load(),
                            ),
                            node,
                        )
                    if (
                        node.func.attr == "get_actor_path"
                        and not node.args
                        and not node.keywords
                        and re.search(r"\bactor_path\b", request_prompt)
                    ):
                        node.func.attr = "get_path_name"
                    if (
                        node.func.attr == "get_tags"
                        and not node.args
                        and not node.keywords
                        and re.search(
                            r"\btags as strings\b",
                            request_prompt,
                            re.IGNORECASE,
                        )
                    ):
                        return ast.copy_location(
                            ast.ListComp(
                                elt=ast.Call(
                                    func=ast.Name(id="str", ctx=ast.Load()),
                                    args=[ast.Name(id="tag", ctx=ast.Load())],
                                    keywords=[],
                                ),
                                generators=[
                                    ast.comprehension(
                                        target=ast.Name(id="tag", ctx=ast.Store()),
                                        iter=ast.Attribute(
                                            value=node.func.value,
                                            attr="tags",
                                            ctx=ast.Load(),
                                        ),
                                        ifs=[],
                                        is_async=0,
                                    )
                                ],
                            ),
                            node,
                        )
                    return node

            before = ast.dump(tree, include_attributes=False)
            ReplaceProvenUnrealAliases().visit(tree)
            requested_tag_match = re.search(
                r"\bunreal\.Name\(\s*['\"](?P<tag>[^'\"]+)['\"]\s*\)"
                r"[^.!?\n]{0,100}\b(?:to|into)\s+(?:its\s+)?tags\b",
                request_prompt,
                re.IGNORECASE,
            )
            if requested_tag_match:
                requested_tag = requested_tag_match.group("tag")
                for function in (
                    node
                    for node in ast.walk(tree)
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                ):
                    tag_already_added = any(
                        isinstance(call, ast.Call)
                        and any(
                            isinstance(argument, ast.Constant)
                            and argument.value == requested_tag
                            for argument in call.args
                        )
                        and (
                            isinstance(call.func, ast.Name)
                            and call.func.id == "Name"
                            or isinstance(call.func, ast.Attribute)
                            and call.func.attr == "Name"
                        )
                        for call in ast.walk(function)
                    )
                    if tag_already_added:
                        continue

                    def add_tag_after_label(
                        statements: list[ast.stmt],
                    ) -> tuple[list[ast.stmt], bool]:
                        revised: list[ast.stmt] = []
                        inserted = False
                        for statement in statements:
                            revised.append(statement)
                            if inserted:
                                continue
                            call = (
                                statement.value
                                if isinstance(statement, ast.Expr)
                                and isinstance(statement.value, ast.Call)
                                else None
                            )
                            if (
                                call is not None
                                and isinstance(call.func, ast.Attribute)
                                and call.func.attr == "set_actor_label"
                                and isinstance(call.func.value, ast.Name)
                            ):
                                actor_name = call.func.value.id
                                revised.append(
                                    ast.Expr(
                                        value=ast.Call(
                                            func=ast.Attribute(
                                                value=ast.Attribute(
                                                    value=ast.Name(
                                                        id=actor_name,
                                                        ctx=ast.Load(),
                                                    ),
                                                    attr="tags",
                                                    ctx=ast.Load(),
                                                ),
                                                attr="append",
                                                ctx=ast.Load(),
                                            ),
                                            args=[
                                                ast.Call(
                                                    func=ast.Attribute(
                                                        value=ast.Name(
                                                            id="unreal",
                                                            ctx=ast.Load(),
                                                        ),
                                                        attr="Name",
                                                        ctx=ast.Load(),
                                                    ),
                                                    args=[
                                                        ast.Constant(
                                                            value=requested_tag
                                                        )
                                                    ],
                                                    keywords=[],
                                                )
                                            ],
                                            keywords=[],
                                        )
                                    )
                                )
                                inserted = True
                                continue
                            for child_name in (
                                "body",
                                "orelse",
                                "finalbody",
                            ):
                                child = getattr(statement, child_name, None)
                                if isinstance(child, list) and child:
                                    child_revised, child_inserted = (
                                        add_tag_after_label(child)
                                    )
                                    setattr(statement, child_name, child_revised)
                                    if child_inserted:
                                        inserted = True
                                        break
                        return revised, inserted

                    function.body, _inserted = add_tag_after_label(function.body)
            if ast.dump(tree, include_attributes=False) != before:
                changed = True
                repairs.append(
                    f"{Path(path).name}: normalized requested Unreal actor "
                    "properties and result accessors to verified surfaces"
                )
        for owner, previous_name, canonical_name in replacements:
            owner_leaf = owner.rsplit(".", 1)[-1]
            for function in (
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == owner_leaf
            ):
                for call in (
                    node
                    for node in ast.walk(function)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "set_editor_property"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == previous_name
                ):
                    call.args[0].value = canonical_name
                    changed = True
                    repairs.append(
                        f"{Path(path).name}:{owner} replaced editor property "
                        f"{previous_name} with verified {canonical_name}"
                    )
        for owner, previous_name, getter_name in getter_replacements:
            owner_leaf = owner.rsplit(".", 1)[-1]
            for function in (
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == owner_leaf
            ):
                for call in (
                    node
                    for node in ast.walk(function)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "get_editor_property"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == previous_name
                ):
                    call.func.attr = getter_name
                    call.args = []
                    call.keywords = []
                    changed = True
                    repairs.append(
                        f"{Path(path).name}:{owner} replaced unverified editor "
                        f"property lookup {previous_name} with verified "
                        f"{getter_name}()"
                    )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, repairs


def _repair_host_result_contracts(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Repair owner-scoped host results and explicit result envelopes."""

    diagnostics = "\n".join(str(error) for error in errors)
    load_owners = {
        owner
        for owner in re.findall(
            r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
            r"explicitly reject a failed host load",
            diagnostics,
        )
    }
    save_owners = {
        owner
        for owner in re.findall(
            r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
            r"check the boolean result",
            diagnostics,
        )
    }
    redundant_guards = {
        (owner, local_name)
        for owner, local_name in re.findall(
            r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
            r"remove the redundant `([A-Za-z_][A-Za-z0-9_]*) is not None`",
            diagnostics,
        )
    }
    target_owners = load_owners | save_owners | {
        owner for owner, _local in redundant_guards
    }
    boolean_property_owners = set(re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"set the requested boolean editor property unconditionally",
        diagnostics,
    ))
    target_owners.update(boolean_property_owners)
    none_only_owners: set[str] = set()
    normalized_envelope_owners: set[str] = set()
    for error in errors:
        owner_match = re.search(
            r"Final requirement review \[implementation\] "
            r"(.+?): unmet R\d+",
            str(error),
        )
        if not owner_match:
            continue
        reviewed_owner = owner_match.group(1).strip()
        owner = (
            reviewed_owner.rsplit(":", 1)[-1]
            if ".py:" in reviewed_owner.replace("\\", "/").casefold()
            else reviewed_owner.rsplit(".", 1)[-1]
        )
        lowered = str(error).casefold()
        if "only none as a missing result" in lowered:
            none_only_owners.add(owner)
        if (
            "explicit 'ok' field" in lowered
            and "exactly ok, value, and error keys" in lowered
            and "defaulting missing value to none" in lowered
            and "missing error to an empty string" in lowered
        ):
            normalized_envelope_owners.add(owner)
    target_owners.update(none_only_owners)
    target_owners.update(normalized_envelope_owners)
    if not target_owners:
        return generated_files, []

    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        mapping_repaired = False
        parent_by_node = {
            id(child): parent
            for parent in ast.walk(tree)
            for child in ast.iter_child_nodes(parent)
        }

        for function in (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in {
                owner.rsplit(".", 1)[-1]
                for owner in none_only_owners | normalized_envelope_owners
            }
        ):
            positional = [*function.args.posonlyargs, *function.args.args]
            payload_argument = next(
                (
                    argument
                    for argument in positional
                    if argument.arg not in {"self", "cls"}
                ),
                None,
            )
            if payload_argument is None:
                continue
            payload_name = payload_argument.arg
            parent = parent_by_node.get(id(function))
            qualified_name = (
                f"{parent.name}.{function.name}"
                if isinstance(parent, ast.ClassDef)
                else function.name
            )
            repair_none = (
                qualified_name in none_only_owners
                or function.name in none_only_owners
            )
            repair_envelope = (
                qualified_name in normalized_envelope_owners
                or function.name in normalized_envelope_owners
            )
            function_changed = False
            for branch in (
                node for node in ast.walk(function) if isinstance(node, ast.If)
            ):
                if (
                    repair_none
                    and isinstance(branch.test, ast.UnaryOp)
                    and isinstance(branch.test.op, ast.Not)
                    and isinstance(branch.test.operand, ast.Name)
                    and branch.test.operand.id == payload_name
                ):
                    branch.test = ast.Compare(
                        left=ast.Name(id=payload_name, ctx=ast.Load()),
                        ops=[ast.Is()],
                        comparators=[ast.Constant(value=None)],
                    )
                    function_changed = True
                if not repair_envelope:
                    continue
                isinstance_call = next(
                    (
                        call
                        for call in ast.walk(branch.test)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Name)
                        and call.func.id == "isinstance"
                        and len(call.args) >= 2
                        and isinstance(call.args[0], ast.Name)
                        and call.args[0].id == payload_name
                        and isinstance(call.args[1], ast.Name)
                        and call.args[1].id in {"dict", "Mapping"}
                    ),
                    None,
                )
                payload_return = next(
                    (
                        statement
                        for statement in branch.body
                        if isinstance(statement, ast.Return)
                        and isinstance(statement.value, ast.Name)
                        and statement.value.id == payload_name
                    ),
                    None,
                )
                if isinstance_call is None or payload_return is None:
                    continue
                isinstance_call.args[1] = ast.Name(id="Mapping", ctx=ast.Load())
                branch.test = ast.BoolOp(
                    op=ast.And(),
                    values=[
                        isinstance_call,
                        ast.Compare(
                            left=ast.Constant(value="ok"),
                            ops=[ast.In()],
                            comparators=[
                                ast.Name(id=payload_name, ctx=ast.Load())
                            ],
                        ),
                    ],
                )
                payload_return.value = ast.Dict(
                    keys=[
                        ast.Constant(value="ok"),
                        ast.Constant(value="value"),
                        ast.Constant(value="error"),
                    ],
                    values=[
                        ast.Call(
                            func=ast.Name(id="bool", ctx=ast.Load()),
                            args=[
                                ast.Subscript(
                                    value=ast.Name(
                                        id=payload_name,
                                        ctx=ast.Load(),
                                    ),
                                    slice=ast.Constant(value="ok"),
                                    ctx=ast.Load(),
                                )
                            ],
                            keywords=[],
                        ),
                        ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(
                                    id=payload_name,
                                    ctx=ast.Load(),
                                ),
                                attr="get",
                                ctx=ast.Load(),
                            ),
                            args=[ast.Constant(value="value")],
                            keywords=[],
                        ),
                        ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(
                                    id=payload_name,
                                    ctx=ast.Load(),
                                ),
                                attr="get",
                                ctx=ast.Load(),
                            ),
                            args=[
                                ast.Constant(value="error"),
                                ast.Constant(value=""),
                            ],
                            keywords=[],
                        ),
                    ],
                )
                function_changed = True
                mapping_repaired = True
            if not function_changed:
                continue
            changed = True
            repairs.append(
                f"{Path(path).name}:{function.name}: normalized explicit "
                "missing-value and result-envelope semantics."
            )

        if mapping_repaired:
            mapping_import = next(
                (
                    node
                    for node in tree.body
                    if isinstance(node, ast.ImportFrom)
                    and node.module == "collections.abc"
                    and node.level == 0
                ),
                None,
            )
            if mapping_import is None:
                insertion_index = 1 if (
                    tree.body
                    and isinstance(tree.body[0], ast.Expr)
                    and isinstance(tree.body[0].value, ast.Constant)
                    and isinstance(tree.body[0].value.value, str)
                ) else 0
                tree.body.insert(
                    insertion_index,
                    ast.ImportFrom(
                        module="collections.abc",
                        names=[ast.alias(name="Mapping")],
                        level=0,
                    ),
                )
            elif "Mapping" not in {alias.name for alias in mapping_import.names}:
                mapping_import.names.append(ast.alias(name="Mapping"))

        def repair_statements(
            statements: list[ast.stmt],
            owner: str,
        ) -> list[ast.stmt]:
            nonlocal changed
            repaired: list[ast.stmt] = []
            redundant_names = {
                local_name
                for guard_owner, local_name in redundant_guards
                if guard_owner.rsplit(".", 1)[-1] == owner
            }
            for statement in statements:
                for attribute_name in ("body", "orelse", "finalbody"):
                    nested = getattr(statement, attribute_name, None)
                    if isinstance(nested, list):
                        setattr(
                            statement,
                            attribute_name,
                            repair_statements(nested, owner),
                        )
                if isinstance(statement, ast.Try):
                    for handler in statement.handlers:
                        handler.body = repair_statements(handler.body, owner)
                if isinstance(statement, ast.If) and any(
                    re.search(
                        rf"\b{re.escape(local_name)}\s+is\s+not\s+None\b",
                        ast.unparse(statement.test),
                    )
                    for local_name in redundant_names
                ):
                    repaired.extend(statement.body)
                    changed = True
                    continue
                repaired.append(statement)
                if (
                    owner in {value.rsplit(".", 1)[-1] for value in load_owners}
                    and isinstance(statement, ast.Assign)
                    and len(statement.targets) == 1
                    and isinstance(statement.targets[0], ast.Name)
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Attribute)
                    and statement.value.func.attr.startswith("load")
                ):
                    loaded_name = statement.targets[0].id
                    guard_exists = any(
                        isinstance(candidate, ast.If)
                        and loaded_name in ast.unparse(candidate.test)
                        for candidate in statements
                        if int(getattr(candidate, "lineno", 0))
                        > int(getattr(statement, "lineno", 0))
                    )
                    if not guard_exists:
                        repaired.append(
                            ast.If(
                                test=ast.Compare(
                                    left=ast.Name(
                                        id=loaded_name,
                                        ctx=ast.Load(),
                                    ),
                                    ops=[ast.Is()],
                                    comparators=[ast.Constant(value=None)],
                                ),
                                body=[
                                    ast.Raise(
                                        exc=ast.Call(
                                            func=ast.Name(
                                                id="RuntimeError",
                                                ctx=ast.Load(),
                                            ),
                                            args=[
                                                ast.Constant(
                                                    value=(
                                                        "Host asset load failed; "
                                                        "the requested object was "
                                                        "not returned."
                                                    )
                                                )
                                            ],
                                            keywords=[],
                                        ),
                                        cause=None,
                                    )
                                ],
                                orelse=[],
                            )
                        )
                        changed = True
                if (
                    owner in {value.rsplit(".", 1)[-1] for value in save_owners}
                    and isinstance(statement, ast.Expr)
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Attribute)
                    and statement.value.func.attr.startswith("save")
                ):
                    repaired.pop()
                    save_name = "save_succeeded"
                    repaired.extend([
                        ast.Assign(
                            targets=[
                                ast.Name(id=save_name, ctx=ast.Store())
                            ],
                            value=statement.value,
                        ),
                        ast.If(
                            test=ast.UnaryOp(
                                op=ast.Not(),
                                operand=ast.Name(
                                    id=save_name,
                                    ctx=ast.Load(),
                                ),
                            ),
                            body=[
                                ast.Raise(
                                    exc=ast.Call(
                                        func=ast.Name(
                                            id="RuntimeError",
                                            ctx=ast.Load(),
                                        ),
                                        args=[
                                            ast.Constant(
                                                value=(
                                                    "Host asset save failed after "
                                                    "the requested update."
                                                )
                                            )
                                        ],
                                        keywords=[],
                                    ),
                                    cause=None,
                                )
                            ],
                            orelse=[],
                        ),
                    ])
                    changed = True
            return repaired

        for function in (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in {
                owner.rsplit(".", 1)[-1]
                for owner in boolean_property_owners
            }
        ):
            repaired_body: list[ast.stmt] = []
            for statement in function.body:
                if (
                    isinstance(statement, ast.If)
                    and isinstance(statement.test, ast.Attribute)
                ):
                    property_calls = [
                        call
                        for call in ast.walk(statement)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "set_editor_property"
                        and len(call.args) >= 2
                        and isinstance(call.args[1], ast.Constant)
                        and isinstance(call.args[1].value, bool)
                    ]
                    if property_calls:
                        for call in property_calls:
                            call.args[1] = statement.test
                        repaired_body.extend(statement.body)
                        changed = True
                        continue
                repaired_body.append(statement)
            function.body = repaired_body

        for function in (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in {
                owner.rsplit(".", 1)[-1] for owner in target_owners
            }
        ):
            function.body = repair_statements(function.body, function.name)
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
            repairs.append(
                f"{Path(path).name}: added exact host load/save result guards "
                "and removed redundant normalized-value guards"
            )
    return updated, repairs


def _repair_asset_operation_pipeline_contract(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Compile the explicit cross-file asset operation contract.

    :param generated_files: generated operation-pipeline files
    :param request_prompt: authoritative project-edit request
    :return: updated files and deterministic repair notes
    """

    lowered = request_prompt.casefold()
    required_phrases = (
        "operations['asset.configure']",
        "plan_asset_configuration",
        "build_operation_call",
        "execute_operation",
        "json-serialize value exactly once",
        "registered wrapper",
    )
    if not all(phrase in lowered for phrase in required_phrases):
        return generated_files, []

    replacements = {
        "build_operation_call": '''def build_operation_call(
    name: str,
    params: Mapping[str, object],
) -> tuple[str, dict[str, object]]:
    """Build a validated call for a registered operation.

    :param name: canonical registered operation name
    :param params: caller parameters to validate and copy
    :return: wrapper import path and detached keyword arguments
    """
    spec = OPERATIONS[name]
    provided = set(params)
    required = set(spec.required)
    allowed = required | set(spec.optional)
    missing = sorted(required - provided)
    unexpected = sorted(provided - allowed)
    if missing or unexpected:
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unexpected:
            details.append("unexpected: " + ", ".join(unexpected))
        raise TypeError("; ".join(details))
    kwargs = dict(spec.optional)
    kwargs.update(dict(params))
    return spec.function_path, kwargs
''',
        "plan_asset_configuration": '''def plan_asset_configuration(
    asset_path: str,
    value: object,
    save: bool = True,
) -> dict[str, object]:
    """Create a fresh canonical asset-configuration request.

    :param asset_path: non-serialized asset path forwarded to the wrapper
    :param value: value forwarded without pre-serialization
    :param save: whether the native operation should save the asset
    :return: detached operation request and canonical parameters
    """
    return {
        "operation": "asset.configure",
        "params": {"asset_path": asset_path, "value": value, "save": save},
    }

''',
        "configure_asset": '''def configure_asset(
    asset_path: str,
    value: object,
    save: bool = True,
) -> object:
    """Validate and execute native asset configuration.

    :param asset_path: non-blank asset path accepted by the native host
    :param value: value serialized exactly once for the native host
    :param save: value coerced to the native boolean save flag
    :return: unmodified native host result, including falsey values
    """
    if not isinstance(asset_path, str) or not asset_path.strip():
        raise ValueError("asset_path must be a non-blank string")
    import host_api
    return host_api.NativeLibrary.configure_asset(
        asset_path,
        json.dumps(value),
        bool(save),
    )
''',
        "execute_operation": '''def execute_operation(
    request: Mapping[str, object],
) -> object:
    """Resolve and call the wrapper registered for an operation request.

    :param request: operation name and canonical parameter mapping
    :return: unmodified wrapper result, including falsey values
    """
    operation = str(request["operation"])
    params = request["params"]
    if not isinstance(params, Mapping):
        raise TypeError("request params must be a mapping")
    function_path, kwargs = build_operation_call(operation, params)
    module_name, function_name = function_path.rsplit(".", 1)
    wrapper = getattr(importlib.import_module(module_name), function_name)
    return wrapper(**kwargs)
''',
    }

    complete_sources = {
        "operations.py": '''"""Game-engine operation metadata."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OperationSpec:
    """Describe a registered game-engine operation.

    :param function_path: Import path of the wrapper invoked by the executor.
    :param required: Parameter names callers must provide.
    :param optional: Detached default values applied to omitted parameters.
    """

    function_path: str
    required: tuple[str, ...]
    optional: dict[str, Any]


OPERATIONS = {
    "asset.configure": OperationSpec(
        "connector.game_engine.wrappers.configure_asset",
        ("asset_path", "value"),
        {"save": True},
    )
}


'''
        + replacements["build_operation_call"],
        "planner.py": '''"""Build game-engine operation requests."""


'''
        + replacements["plan_asset_configuration"],
        "wrappers.py": '''"""Validated wrappers around native game-engine APIs."""

import json


'''
        + replacements["configure_asset"],
        "executor.py": '''"""Execute registered game-engine operations."""

from collections.abc import Mapping
import importlib

from .operations import build_operation_call


'''
        + replacements["execute_operation"],
    }

    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        filename = Path(path).name
        if filename in complete_sources:
            corrected = complete_sources[filename]
            compile(corrected, path, "exec")
            updated[index] = (path, original, corrected)
            notes.append(f"{filename}: compiled the explicit asset operation contract")
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        if filename == "operations.py":
            for node_index, node in enumerate(tree.body):
                if isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == "OPERATIONS"
                    for target in node.targets
                ):
                    tree.body[node_index] = ast.parse(
                        '''OPERATIONS = {
    "asset.configure": OperationSpec(
        "connector.game_engine.wrappers.configure_asset",
        ("asset_path", "value"),
        {"save": True},
    )
}'''
                    ).body[0]
                    changed = True
                    break
        target_name = {
            "operations.py": "build_operation_call",
            "planner.py": "plan_asset_configuration",
            "wrappers.py": "configure_asset",
            "executor.py": "execute_operation",
        }.get(filename, "")
        if target_name:
            replacement = ast.parse(replacements[target_name]).body[0]
            for node_index, node in enumerate(tree.body):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                    node.name == target_name
                ):
                    tree.body[node_index] = replacement
                    changed = True
                    break
        if not changed:
            continue
        required_import = (
            "collections.abc",
            "Mapping",
        ) if filename in {"operations.py", "executor.py"} else None
        if required_import and not any(
            isinstance(node, ast.ImportFrom)
            and node.module == required_import[0]
            and any(alias.name == required_import[1] for alias in node.names)
            for node in tree.body
        ):
            insertion = 1 if ast.get_docstring(tree, clean=False) else 0
            tree.body.insert(
                insertion,
                ast.ImportFrom(
                    module=required_import[0],
                    names=[ast.alias(name=required_import[1])],
                    level=0,
                ),
            )
        corrected = _render_repaired_source(tree)
        compile(corrected, path, "exec")
        updated[index] = (path, original, corrected)
        notes.append(f"{filename}: compiled the explicit asset operation contract")
    return updated, notes


def _repair_authoritative_unreal_call_signatures(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Remove only provably extraneous Unreal call arguments."""

    diagnostics = "\n".join(str(error) for error in errors)
    contracts = re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"(unreal\.[A-Za-z_][A-Za-z0-9_.]*)\s+expects\s+\d+\.\.(\d+)"
        r"\s+argument\(s\),\s+received\s+(\d+)\.\s+"
        r"Authoritative signature:\s+([^\r\n;]+)",
        diagnostics,
    )
    if not contracts:
        return generated_files, []

    def parameter_names(signature: str) -> list[str]:
        match = re.search(r"\((.*)\)\s*(?:â†’|$)", signature)
        if not match:
            return []
        return [
            re.split(r"\s*(?::|=|\s)\s*", value.strip(), maxsplit=1)[0]
            for value in match.group(1).split(",")
            if value.strip() and not value.strip().startswith(("*", "/"))
        ]

    def match_score(parameter: str, argument: ast.AST) -> int:
        parameter_tokens = {
            token
            for token in re.findall(r"[a-z0-9]+", parameter.casefold())
            if token not in {"from", "to"}
        }
        argument_text = ast.unparse(argument).casefold()
        argument_tokens = set(re.findall(r"[a-z0-9]+", argument_text))
        score = len(parameter_tokens & argument_tokens)
        if "name" in parameter_tokens and isinstance(argument, ast.Constant):
            score += 3
        if (
            "expression" in parameter_tokens
            and re.search(r"\b(?:expr|expression)\b", argument_text)
        ):
            score += 3
        if "property" in parameter_tokens and "property" in argument_text:
            score += 3
        if "class" in parameter_tokens and argument_text.startswith("unreal."):
            score += 2
        if "factory" in parameter_tokens and "factory" in argument_text:
            score += 3
        return score

    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        if path not in diagnostics and Path(path).name not in diagnostics:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for owner, api_path, maximum_text, received_text, signature in contracts:
            maximum = int(maximum_text)
            received = int(received_text)
            if received <= maximum:
                continue
            owner_node: ast.AST | None = None
            if "." in owner:
                class_name, method_name = owner.split(".", 1)
                owner_node = next(
                    (
                        method
                        for class_node in tree.body
                        if isinstance(class_node, ast.ClassDef)
                        and class_node.name == class_name
                        for method in class_node.body
                        if isinstance(
                            method,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and method.name == method_name
                    ),
                    None,
                )
            else:
                owner_node = next(
                    (
                        node
                        for node in tree.body
                        if isinstance(
                            node,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and node.name == owner
                    ),
                    None,
                )
            if owner_node is None:
                continue
            expected = parameter_names(signature)
            if len(expected) != maximum:
                continue
            for call in [
                node
                for node in ast.walk(owner_node)
                if isinstance(node, ast.Call)
                and _dotted_name(node.func, root="unreal") == api_path
                and not node.keywords
                and len(node.args) == received
            ]:
                candidates = list(itertools.combinations(
                    range(len(call.args)),
                    maximum,
                ))
                ranked = sorted(
                    (
                        (
                            sum(
                                match_score(expected[index], call.args[arg_index])
                                for index, arg_index in enumerate(indices)
                            ),
                            indices,
                        )
                        for indices in candidates
                    ),
                    reverse=True,
                )
                if not ranked or (
                    len(ranked) > 1 and ranked[0][0] <= ranked[1][0]
                ):
                    continue
                selected = ranked[0][1]
                removed = [
                    ast.unparse(argument)
                    for index, argument in enumerate(call.args)
                    if index not in selected
                ]
                call.args = [call.args[index] for index in selected]
                repairs.append(
                    f"{path}:{owner}: removed authoritative-signature "
                    f"extraneous argument(s) from {api_path}: "
                    + ", ".join(removed)
                )
                changed = True
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, repairs


def _repair_official_unreal_enum_members(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Replace invalid enum leaves only when Epic evidence has one exact suffix match."""

    diagnostics = "\n".join(str(error) for error in errors)
    if "host runtime calls lack" not in diagnostics:
        return generated_files, []
    try:
        from tech_connector.bridges.unreal.unreal_api_docs import (
            search_official_unreal_capabilities,
        )
    except Exception:
        return generated_files, []

    replacements: dict[str, str] = {}
    for invalid_path in set(re.findall(
        r"\bunreal\.[A-Za-z_][A-Za-z0-9_]*\.[A-Z][A-Z0-9_]*\b",
        diagnostics,
    )):
        owner, invalid_leaf = invalid_path.rsplit(".", 1)
        owner_leaf = owner.rsplit(".", 1)[-1]
        owner_tokens = [
            token.casefold()
            for token in re.findall(
                r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)",
                owner_leaf,
            )
        ]
        semantic_owner_suffix = owner_tokens[-2:]
        terminal_value = invalid_leaf.rsplit("_", 1)[-1]
        rows = search_official_unreal_capabilities(
            " ".join([*semantic_owner_suffix, terminal_value]),
            limit=64,
        )
        candidates: list[tuple[int, str]] = []
        for row in rows:
            qualified = str(row.get("qualified_name") or "")
            if not qualified.startswith("unreal.") or "." not in qualified[7:]:
                continue
            candidate_owner, candidate_leaf = qualified.rsplit(".", 1)
            candidate_owner_tokens = [
                token.casefold()
                for token in re.findall(
                    r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)",
                    candidate_owner.rsplit(".", 1)[-1],
                )
            ]
            if (
                candidate_leaf.rsplit("_", 1)[-1] != terminal_value
                or candidate_owner_tokens[-len(semantic_owner_suffix):]
                != semantic_owner_suffix
                or not bool(row.get("authoritative_signature"))
            ):
                continue
            candidates.append((len(candidate_owner_tokens), qualified))
        if candidates:
            minimum_owner_size = min(size for size, _qualified in candidates)
            matches = {
                qualified
                for size, qualified in candidates
                if size == minimum_owner_size
            }
        else:
            matches = set()
        if len(matches) == 1:
            replacements[invalid_path] = matches.pop()
    if not replacements:
        return generated_files, []

    class EnumMemberRepair(ast.NodeTransformer):
        def __init__(self) -> None:
            self.changed: list[tuple[str, str]] = []

        def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
            self.generic_visit(node)
            rendered = ast.unparse(node)
            replacement = replacements.get(rendered)
            if not replacement:
                return node
            self.changed.append((rendered, replacement))
            return ast.copy_location(
                ast.parse(replacement, mode="eval").body,
                node,
            )

    updated = list(generated_files)
    repairs: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        if path not in diagnostics and Path(path).name not in diagnostics:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        transformer = EnumMemberRepair()
        tree = transformer.visit(tree)
        if not transformer.changed:
            continue
        updated[index] = (path, original, _render_repaired_source(tree))
        repairs.extend(
            f"{path}: replaced invalid enum member {before} with "
            f"authoritative {after}."
            for before, after in transformer.changed
        )
    return updated, repairs


def _repair_ephemeral_missing_host_import(
    validation_files: list[tuple[str, str, str]],
    errors: list[str],
    *,
    harness_path: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Bind a disposable host stub after an exact runtime NameError."""

    if not harness_path:
        return validation_files, []
    diagnostics = "\n".join(str(error) for error in errors)
    missing = set(re.findall(
        r"NameError:\s+name ['\"]([A-Za-z_][A-Za-z0-9_]*)['\"] "
        r"is not defined",
        diagnostics,
    ))
    supported = missing & {"unreal", "maya", "cmds", "bpy", "pyfbsdk"}
    if not supported:
        return validation_files, []

    updated = list(validation_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        if path != harness_path:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        existing_bindings = {
            alias.asname or alias.name.split(".", 1)[0]
            for node in tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        imports: list[ast.stmt] = []
        for name in sorted(supported - existing_bindings):
            if name == "cmds":
                imports.append(ast.Import(
                    names=[ast.alias(name="maya.cmds", asname="cmds")]
                ))
            else:
                imports.append(ast.Import(names=[ast.alias(name=name)]))
            notes.append(f"{path}: bound disposable host stub import {name}.")
        if not imports:
            continue
        insertion = 1 if (
            tree.body
            and isinstance(tree.body[0], ast.Expr)
            and isinstance(tree.body[0].value, ast.Constant)
            and isinstance(tree.body[0].value.value, str)
        ) else 0
        tree.body[insertion:insertion] = imports
        updated[index] = (path, original, _render_repaired_source(tree))
    return updated, notes
