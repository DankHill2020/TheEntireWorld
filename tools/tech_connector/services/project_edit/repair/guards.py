"""Repair guards in generated code."""
from __future__ import annotations

import ast
import re
from pathlib import Path


def _repair_unnecessary_terminating_else_branches(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Flatten else branches whose preceding branch always terminates.

    :param generated_files: generated file records
    :param errors: deterministic validation findings
    :return: updated records and repair notes
    """

    if not any(
        "unnecessary else branch after a terminating return or raise" in str(error)
        for error in errors
    ):
        return generated_files, []

    class TerminatingElseRepair(ast.NodeTransformer):
        """Flatten only statement-list ``if`` nodes with terminating bodies."""

        def __init__(self) -> None:
            self.count = 0

        def visit_If(self, node: ast.If) -> ast.AST | list[ast.stmt]:
            node = self.generic_visit(node)
            if (
                node.orelse
                and node.body
                and isinstance(node.body[-1], (ast.Return, ast.Raise))
            ):
                tail = node.orelse
                node.orelse = []
                self.count += 1
                return [node, *tail]
            return node

    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        transformer = TerminatingElseRepair()
        tree = transformer.visit(tree)
        if not transformer.count:
            continue
        ast.fix_missing_locations(tree)
        corrected = ast.unparse(tree).rstrip() + "\n"
        compile(corrected, path, "exec")
        updated[index] = (path, original, corrected)
        notes.append(
            f"{Path(path).name}: flattened {transformer.count} terminating else "
            "branch(es)."
        )
    return updated, notes


def _repair_explicit_bool_rejections(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Add a bool guard to the exact callable proven to require one."""

    diagnostics = "\n".join(str(error) for error in errors)
    owners = {
        owner.strip()
        for group in re.findall(
            r"Explicitly invalid boolean inputs are not proven rejected in:\s*"
            r"([A-Za-z0-9_., ]+)",
            diagnostics,
        )
        for owner in group.split(",")
        if owner.strip()
    }
    parameter_by_owner = {
        owner: parameter
        for owner, parameter in re.findall(
            r"\.py:([A-Za-z_][A-Za-z0-9_.]*): constructor argument "
            r"`([A-Za-z_][A-Za-z0-9_]*)` requires a non-bool integer, "
            r"but the validation allows bool",
            diagnostics,
        )
    }
    fields_by_function: dict[str, set[str]] = {}
    for owner, field in re.findall(
        r"\.py:([A-Za-z_][A-Za-z0-9_]*): field "
        r"`([A-Za-z_][A-Za-z0-9_]*)` requires a non-bool integer, "
        r"but isinstance\(\.\.\., int\) allows bool",
        diagnostics,
    ):
        fields_by_function.setdefault(owner, set()).add(field)
    version_targets: dict[str, set[str]] = {}
    for path, owner in re.findall(
        r"(.+?\.py):([A-Za-z_]\w*): approved integer version excludes bool;",
        diagnostics,
    ):
        version_targets.setdefault(str(Path(path).resolve()), set()).add(owner)
    owners.update(parameter_by_owner)
    if not owners and not fields_by_function and not version_targets:
        return generated_files, []

    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for class_node in (
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ):
            for function in (
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and f"{class_node.name}.{node.name}" in owners
            ):
                parameters = [
                    argument.arg
                    for argument in (
                        list(function.args.posonlyargs)
                        + list(function.args.args)
                        + list(function.args.kwonlyargs)
                    )
                    if argument.arg not in {"self", "cls"}
                ]
                numeric_parameters = [
                    parameter
                    for parameter in parameters
                    if any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Name)
                        and call.func.id == "isinstance"
                        and len(call.args) >= 2
                        and isinstance(call.args[0], ast.Name)
                        and call.args[0].id == parameter
                        and (
                            isinstance(call.args[1], ast.Name)
                            and call.args[1].id in {"int", "float", "complex"}
                        )
                        for call in ast.walk(function)
                    )
                ]
                parameter = (
                    parameter_by_owner.get(f"{class_node.name}.{function.name}")
                    or (
                        numeric_parameters[0]
                    if numeric_parameters
                    else parameters[0]
                    if len(parameters) == 1
                    else ""
                    )
                )
                if not parameter:
                    continue
                if parameter_by_owner.get(f"{class_node.name}.{function.name}"):
                    class ExactIntegerTransformer(ast.NodeTransformer):
                        """Replace the proven broad int check with exact-type validation."""

                        def visit_UnaryOp(self, node: ast.UnaryOp) -> ast.AST:
                            node = self.generic_visit(node)
                            if (
                                isinstance(node.op, ast.Not)
                                and isinstance(node.operand, ast.Compare)
                                and len(node.operand.ops) == 1
                                and isinstance(node.operand.ops[0], ast.Is)
                            ):
                                node.operand.ops[0] = ast.IsNot()
                                return node.operand
                            return node

                        def visit_Call(self, call: ast.Call) -> ast.AST:
                            call = self.generic_visit(call)
                            if (
                                isinstance(call.func, ast.Name)
                                and call.func.id == "isinstance"
                                and len(call.args) >= 2
                                and isinstance(call.args[0], ast.Name)
                                and call.args[0].id == parameter
                                and isinstance(call.args[1], ast.Name)
                                and call.args[1].id == "int"
                            ):
                                return ast.Compare(
                                    left=ast.Call(
                                        func=ast.Name(id="type", ctx=ast.Load()),
                                        args=[ast.Name(id=parameter, ctx=ast.Load())],
                                        keywords=[],
                                    ),
                                    ops=[ast.Is()],
                                    comparators=[ast.Name(id="int", ctx=ast.Load())],
                                )
                            return call

                    ExactIntegerTransformer().visit(function)
                    changed = True
                    repairs.append(
                        f"{class_node.name}.{function.name}: enforced exact non-bool "
                        f"integer validation for {parameter}"
                    )
                    continue
                guard = ast.Call(
                    func=ast.Name(id="isinstance", ctx=ast.Load()),
                    args=[
                        ast.Name(id=parameter, ctx=ast.Load()),
                        ast.Name(id="bool", ctx=ast.Load()),
                    ],
                    keywords=[],
                )
                guarded = False
                for statement in function.body:
                    if (
                        isinstance(statement, ast.If)
                        and any(
                            isinstance(child, ast.Raise)
                            and isinstance(child.exc, ast.Call)
                            and isinstance(child.exc.func, ast.Name)
                            and child.exc.func.id == "ValueError"
                            for child in ast.walk(statement)
                        )
                    ):
                        statement.test = ast.BoolOp(
                            op=ast.Or(),
                            values=[guard, statement.test],
                        )
                        guarded = True
                        break
                if not guarded:
                    insertion_index = (
                        1
                        if function.body
                        and isinstance(function.body[0], ast.Expr)
                        and isinstance(function.body[0].value, ast.Constant)
                        and isinstance(function.body[0].value.value, str)
                        else 0
                    )
                    function.body.insert(
                        insertion_index,
                        ast.If(
                            test=guard,
                            body=[
                                ast.Raise(
                                    exc=ast.Call(
                                        func=ast.Name(
                                            id="ValueError",
                                            ctx=ast.Load(),
                                        ),
                                        args=[
                                            ast.Constant(
                                                value=(
                                                    f"{parameter} must not be a bool"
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
                    )
                changed = True
                repairs.append(
                    f"{class_node.name}.{function.name}: added explicit bool "
                    f"rejection for {parameter}"
                )
        for function in (
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in fields_by_function
        ):
            fields = fields_by_function[function.name]

            class ExactFieldIntegerTransformer(ast.NodeTransformer):
                """Preserve an existing guard while excluding bool values."""

                def visit_Call(self, call: ast.Call) -> ast.AST:
                    call = self.generic_visit(call)
                    if (
                        isinstance(call.func, ast.Name)
                        and call.func.id == "isinstance"
                        and len(call.args) == 2
                        and (
                            isinstance(call.args[0], ast.Name)
                            and call.args[0].id in fields
                            or isinstance(call.args[0], ast.Subscript)
                            and isinstance(call.args[0].slice, ast.Constant)
                            and call.args[0].slice.value in fields
                        )
                        and isinstance(call.args[1], ast.Name)
                        and call.args[1].id == "int"
                    ):
                        return ast.Compare(
                            left=ast.Call(
                                func=ast.Name(id="type", ctx=ast.Load()),
                                args=[call.args[0]],
                                keywords=[],
                            ),
                            ops=[ast.Is()],
                            comparators=[ast.Name(id="int", ctx=ast.Load())],
                        )
                    return call

            ExactFieldIntegerTransformer().visit(function)
            changed = True
            repairs.append(
                f"{function.name}: enforced non-bool integer bounds for "
                + ", ".join(sorted(fields))
            )
        for function in (
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in version_targets.get(str(Path(path).resolve()), set())
        ):
            version_changed = False

            class VersionBoolGuard(ast.NodeTransformer):
                """Retain integer subclasses while rejecting bool on version."""

                def visit_Call(self, call: ast.Call) -> ast.AST:
                    nonlocal changed, version_changed
                    call = self.generic_visit(call)
                    if not (
                        isinstance(call.func, ast.Name)
                        and call.func.id == "isinstance"
                        and len(call.args) == 2
                        and isinstance(call.args[1], ast.Name)
                        and call.args[1].id == "int"
                    ):
                        return call
                    value = call.args[0]
                    is_version = (
                        isinstance(value, ast.Name) and value.id == "version"
                        or isinstance(value, ast.Attribute) and value.attr == "version"
                        or isinstance(value, ast.Subscript)
                        and isinstance(value.slice, ast.Constant)
                        and value.slice.value == "version"
                    )
                    if not is_version:
                        return call
                    changed = True
                    version_changed = True
                    return ast.BoolOp(op=ast.And(), values=[
                        call,
                        ast.UnaryOp(op=ast.Not(), operand=ast.Call(
                            func=ast.Name(id="isinstance", ctx=ast.Load()),
                            args=[value, ast.Name(id="bool", ctx=ast.Load())],
                            keywords=[],
                        )),
                    ])

            VersionBoolGuard().visit(function)
            if version_changed:
                repairs.append(
                    f"{function.name}: rejected bool for approved integer version"
                )
        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, repairs


def _repair_casefold_seen_sets(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Store the same canonical key that an approved dedup guard compares."""

    targets: dict[tuple[str, str], tuple[str, str]] = {}
    for error in errors:
        match = re.search(
            r"(.+?\.py):([A-Za-z_]\w*): casefold dedup key for "
            r"`([A-Za-z_]\w*)` is checked but raw "
            r"`([A-Za-z_]\w*)` is added; add the casefolded key\.",
            str(error),
        )
        if match:
            path, owner, seen, name = match.groups()
            targets[(str(Path(path).resolve()), owner)] = (seen, name)
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        relevant = {
            owner: names
            for (target_path, owner), names in targets.items()
            if target_path == str(Path(path).resolve())
        }
        if not relevant:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for function in (
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in relevant
        ):
            seen, name = relevant[function.name]

            class CanonicalSetAdd(ast.NodeTransformer):
                def visit_Call(self, call: ast.Call) -> ast.AST:
                    nonlocal changed
                    call = self.generic_visit(call)
                    if (
                        isinstance(call.func, ast.Attribute)
                        and call.func.attr == "add"
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == seen
                        and len(call.args) == 1
                        and isinstance(call.args[0], ast.Name)
                        and call.args[0].id == name
                    ):
                        call.args[0] = ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(id=name, ctx=ast.Load()),
                                attr="casefold",
                                ctx=ast.Load(),
                            ),
                            args=[],
                            keywords=[],
                        )
                        changed = True
                    return call

            CanonicalSetAdd().visit(function)
            if changed:
                repairs.append(
                    f"{function.name}: stored casefolded `{name}` in `{seen}`"
                )
        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (path, original, ast.unparse(tree).rstrip() + "\n")
    return updated, repairs


def _repair_pre_mutation_rejection_guards(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Move a proven per-key counter limit guard before its state mutation."""

    diagnostics = "\n".join(str(error) for error in errors)
    owners = set(re.findall(
        r"\.py:([A-Za-z_][A-Za-z0-9_.]*): approved rejection must leave "
        r"state unchanged, but instance state is mutated before a valid raising guard",
        diagnostics,
    ))
    if not owners:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for class_node in (node for node in tree.body if isinstance(node, ast.ClassDef)):
            for function in (
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and f"{class_node.name}.{node.name}" in owners
            ):
                blocks = [function.body]
                blocks.extend(
                    node.body
                    for node in ast.walk(function)
                    if isinstance(node, (ast.With, ast.AsyncWith))
                )
                for statements in blocks:
                    # A missing-key zero initializer is observable state on a
                    # rejected first attempt. Defer it by reading the same
                    # default through get() until the limit guard succeeds.
                    for index in range(len(statements) - 1):
                        initializer = statements[index]
                        candidate = statements[index + 1]
                        if not (
                            isinstance(initializer, ast.If)
                            and isinstance(initializer.test, ast.Compare)
                            and len(initializer.test.ops) == 1
                            and isinstance(initializer.test.ops[0], ast.NotIn)
                            and len(initializer.test.comparators) == 1
                            and len(initializer.body) == 1
                            and not initializer.orelse
                            and isinstance(initializer.body[0], ast.Assign)
                            and len(initializer.body[0].targets) == 1
                            and isinstance(initializer.body[0].value, ast.Constant)
                            and initializer.body[0].value.value == 0
                            and isinstance(candidate, ast.Assign)
                            and len(candidate.targets) == 1
                            and isinstance(candidate.targets[0], ast.Name)
                        ):
                            continue
                        stored = initializer.body[0].targets[0]
                        mapping = initializer.test.comparators[0]
                        key = initializer.test.left
                        if not (
                            isinstance(stored, ast.Subscript)
                            and isinstance(mapping, ast.Attribute)
                            and isinstance(mapping.value, ast.Name)
                            and mapping.value.id == "self"
                            and ast.unparse(stored.value) == ast.unparse(mapping)
                            and ast.unparse(stored.slice) == ast.unparse(key)
                        ):
                            continue
                        lookup = ast.unparse(stored)
                        if not any(
                            isinstance(node, ast.Subscript)
                            and isinstance(node.ctx, ast.Load)
                            and ast.unparse(node) == lookup
                            for node in ast.walk(candidate.value)
                        ):
                            continue
                        local_name = candidate.targets[0].id
                        if not any(
                            isinstance(later, ast.If)
                            and isinstance(later.test, ast.Compare)
                            and isinstance(later.test.left, ast.Name)
                            and later.test.left.id == local_name
                            and any(isinstance(child, ast.Raise) for child in ast.walk(later))
                            for later in statements[index + 2:]
                        ):
                            continue

                        class ReplaceLookup(ast.NodeTransformer):
                            def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
                                if isinstance(node.ctx, ast.Load) and ast.unparse(node) == lookup:
                                    return ast.Call(
                                        func=ast.Attribute(value=node.value, attr="get", ctx=ast.Load()),
                                        args=[node.slice, ast.Constant(value=0)],
                                        keywords=[],
                                    )
                                return self.generic_visit(node)

                        candidate.value = ReplaceLookup().visit(candidate.value)
                        del statements[index]
                        changed = True
                        notes.append(
                            f"{class_node.name}.{function.name}: deferred missing-key "
                            "counter initialization until after the raising guard"
                        )
                        break
                    # Also handle a computed next value stored immediately
                    # before its rejection guard. The guard uses the local
                    # candidate, so moving only the store is semantics-safe.
                    direct_store = next((
                        (index, guard_index)
                        for index in range(len(statements) - 1)
                        if isinstance(statements[index], ast.Assign)
                        and len(statements[index].targets) == 1
                        and isinstance(statements[index].targets[0], ast.Subscript)
                        and isinstance(statements[index].targets[0].value, ast.Attribute)
                        and isinstance(statements[index].targets[0].value.value, ast.Name)
                        and statements[index].targets[0].value.value.id == "self"
                        and isinstance(statements[index].value, ast.Name)
                        for guard_index in range(index + 1, min(index + 4, len(statements)))
                        if isinstance(statements[guard_index], ast.If)
                        and isinstance(statements[guard_index].test, ast.Compare)
                        and isinstance(statements[guard_index].test.left, ast.Name)
                        and statements[guard_index].test.left.id == statements[index].value.id
                        and len(statements[guard_index].body) == 1
                        and isinstance(statements[guard_index].body[0], ast.Raise)
                        and not statements[guard_index].orelse
                        and all(
                            isinstance(between, ast.Assign)
                            and len(between.targets) == 1
                            and isinstance(between.targets[0], ast.Name)
                            and between.targets[0].id != statements[index].value.id
                            and not any(
                                isinstance(node, ast.Subscript)
                                and ast.unparse(node) == ast.unparse(statements[index].targets[0])
                                for node in ast.walk(between.value)
                            )
                            and all(
                                not isinstance(node, ast.Call)
                                or (
                                    isinstance(node.func, ast.Name)
                                    and node.func.id in {"min", "max", "abs", "round"}
                                )
                                for node in ast.walk(between.value)
                            )
                            for between in statements[index + 1:guard_index]
                        )
                    ), None)
                    if direct_store is not None:
                        store_index, guard_index = direct_store
                        store = statements.pop(store_index)
                        statements.insert(guard_index, store)
                        changed = True
                        notes.append(
                            f"{class_node.name}.{function.name}: moved the counter "
                            "store after its raising guard"
                        )
                        break
                    increment_index = next((
                        index
                        for index, statement in enumerate(statements)
                        if isinstance(statement, ast.AugAssign)
                        and isinstance(statement.op, ast.Add)
                        and isinstance(statement.target, ast.Subscript)
                        and isinstance(statement.target.value, ast.Attribute)
                        and isinstance(statement.target.value.value, ast.Name)
                        and statement.target.value.value.id == "self"
                        and isinstance(statement.value, ast.Constant)
                        and statement.value.value == 1
                    ), -1)
                    if increment_index < 0:
                        continue
                    increment = statements[increment_index]
                    target = increment.target
                    local_index = next((
                        index
                        for index in range(increment_index + 1, len(statements))
                        if isinstance(statements[index], ast.Assign)
                        and len(statements[index].targets) == 1
                        and isinstance(statements[index].targets[0], ast.Name)
                        and ast.unparse(statements[index].value)
                        == ast.unparse(target)
                    ), -1)
                    if local_index < 0:
                        continue
                    local_assignment = statements[local_index]
                    local_name = local_assignment.targets[0].id
                    guard_index = next((
                        index
                        for index in range(local_index + 1, len(statements))
                        if isinstance(statements[index], ast.If)
                        and isinstance(statements[index].test, ast.Compare)
                        and isinstance(statements[index].test.left, ast.Name)
                        and statements[index].test.left.id == local_name
                        and len(statements[index].test.ops) == 1
                        and isinstance(statements[index].test.ops[0], ast.Gt)
                        and len(statements[index].test.comparators) == 1
                        and any(isinstance(node, ast.Raise) for node in ast.walk(statements[index]))
                    ), -1)
                    if guard_index < 0:
                        continue
                    old_guard = statements[guard_index]

                    def current_value() -> ast.Call:
                        """Build a detached lookup of the current counter value."""

                        return ast.Call(
                            func=ast.Attribute(
                                value=target.value,
                                attr="get",
                                ctx=ast.Load(),
                            ),
                            args=[target.slice, ast.Constant(value=0)],
                            keywords=[],
                        )

                    new_guard = ast.If(
                        test=ast.Compare(
                            left=current_value(),
                            ops=[ast.GtE()],
                            comparators=old_guard.test.comparators,
                        ),
                        body=old_guard.body,
                        orelse=old_guard.orelse,
                    )
                    new_local = ast.Assign(
                        targets=[ast.Name(id=local_name, ctx=ast.Store())],
                        value=ast.BinOp(
                            left=current_value(),
                            op=ast.Add(),
                            right=ast.Constant(value=1),
                        ),
                    )
                    new_store = ast.Assign(
                        targets=[target],
                        value=ast.Name(id=local_name, ctx=ast.Load()),
                    )
                    start_index = increment_index
                    if increment_index and isinstance(statements[increment_index - 1], ast.If):
                        prior = statements[increment_index - 1]
                        if any(
                            ast.unparse(child) == ast.unparse(target)
                            for child in ast.walk(prior)
                            if isinstance(child, ast.Subscript)
                        ):
                            start_index -= 1
                    statements[start_index:guard_index + 1] = [
                        new_guard,
                        new_local,
                        new_store,
                    ]
                    changed = True
                    notes.append(
                        f"{class_node.name}.{function.name}: moved the counter "
                        "limit guard before state mutation"
                    )
                    break
        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (path, original, ast.unparse(tree).rstrip() + "\n")
    return updated, notes


def _repair_reached_limit_off_by_one(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Change a proven next-count >= limit rejection into next-count > limit."""

    diagnostics = "\n".join(str(error) for error in errors)
    owners = set(re.findall(
        r"\.py:([A-Za-z_][A-Za-z0-9_.]*): limit guard is off by one;",
        diagnostics,
    ))
    if not owners:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for class_node in (node for node in tree.body if isinstance(node, ast.ClassDef)):
            for function in (
                node for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and f"{class_node.name}.{node.name}" in owners
            ):
                for comparison in ast.walk(function):
                    if (
                        isinstance(comparison, ast.Compare)
                        and len(comparison.ops) == 1
                        and isinstance(comparison.ops[0], ast.GtE)
                        and isinstance(comparison.left, ast.Name)
                        and len(comparison.comparators) == 1
                        and isinstance(comparison.comparators[0], ast.Attribute)
                        and isinstance(comparison.comparators[0].value, ast.Name)
                        and comparison.comparators[0].value.id == "self"
                    ):
                        comparison.ops[0] = ast.Gt()
                        changed = True
                        notes.append(
                            f"{class_node.name}.{function.name}: allowed the call "
                            "that reaches the configured limit"
                        )
                        break
        if changed:
            ast.fix_missing_locations(tree)
            updated[index] = (path, original, ast.unparse(tree).rstrip() + "\n")
    return updated, notes
