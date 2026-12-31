"""Repair synchronization in generated code."""
from __future__ import annotations

import ast
import copy
import re
from pathlib import Path


def _repair_nested_non_reentrant_locks(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Promote a proven nested class lock from Lock to RLock."""

    diagnostics = "\n".join(str(error) for error in errors)
    target_classes = {
        match.group(1)
        for match in re.finditer(
            r":([A-Z][A-Za-z0-9_]*)\.[a-z_][A-Za-z0-9_]*:"
            r"\s+calls lock-owning method\(s\).*?"
            r"non-reentrant lock",
            diagnostics,
            flags=re.IGNORECASE,
        )
    }
    if not target_classes:
        return generated_files, []

    updated = list(generated_files)
    repairs: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed_classes: list[str] = []
        for class_node in (
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name in target_classes
        ):
            imported_lock_names = {"Lock"}
            for import_node in tree.body:
                if (
                    isinstance(import_node, ast.ImportFrom)
                    and import_node.module == "threading"
                ):
                    imported_lock_names.update(
                        alias.asname or alias.name
                        for alias in import_node.names
                        if alias.name == "Lock"
                    )
            class_changed = False
            needs_rlock_import = False
            for call in (
                node
                for node in ast.walk(class_node)
                if isinstance(node, ast.Call)
            ):
                if (
                    isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "threading"
                    and call.func.attr == "Lock"
                ):
                    call.func.attr = "RLock"
                    class_changed = True
                elif (
                    isinstance(call.func, ast.Name)
                    and call.func.id in imported_lock_names
                ):
                    call.func.id = "RLock"
                    class_changed = True
                    needs_rlock_import = True
            if not class_changed:
                continue
            if needs_rlock_import:
                threading_import = next(
                    (
                        node
                        for node in tree.body
                        if isinstance(node, ast.ImportFrom)
                        and node.module == "threading"
                    ),
                    None,
                )
                if threading_import is None:
                    tree.body.insert(
                        0,
                        ast.ImportFrom(
                            module="threading",
                            names=[ast.alias(name="RLock")],
                            level=0,
                        ),
                    )
                elif not any(
                    alias.name == "RLock"
                    for alias in threading_import.names
                ):
                    threading_import.names.append(ast.alias(name="RLock"))
            changed_classes.append(class_node.name)
        if changed_classes:
            ast.fix_missing_locations(tree)
            updated[index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
            repairs.extend(
                f"{class_name}: promoted the proven nested lock to RLock"
                for class_name in changed_classes
            )
    return updated, repairs


def _repair_missing_synchronization_boundaries(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Guard instance methods when an approved class lock is wholly absent.

    :param generated_files: generated file records
    :param errors: deterministic validation findings
    :return: updated records and repair notes
    """

    diagnostics = "\n".join(str(error) for error in errors)
    target_classes = {
        match.group(1)
        for match in re.finditer(
            r"\.py:([A-Za-z_][A-Za-z0-9_]*): approved "
            r"synchronization boundary is missing\.",
            diagnostics,
        )
    }
    if not target_classes:
        return generated_files, []

    updated = list(generated_files)
    repairs: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed_classes: list[str] = []
        for class_node in (
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name in target_classes
        ):
            constructor = next(
                (
                    node
                    for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == "__init__"
                ),
                None,
            )
            if constructor is None:
                continue
            has_lock_assignment = any(
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
                and target.attr == "_lock"
                for statement in constructor.body
                if isinstance(statement, (ast.Assign, ast.AnnAssign))
                for target in (
                    statement.targets
                    if isinstance(statement, ast.Assign)
                    else [statement.target]
                )
            )
            class_changed = not has_lock_assignment
            if not has_lock_assignment:
                constructor.body.append(ast.Assign(
                    targets=[
                        ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr="_lock",
                            ctx=ast.Store(),
                        )
                    ],
                    value=ast.Call(
                        func=ast.Name(id="RLock", ctx=ast.Load()),
                        args=[],
                        keywords=[],
                    ),
                ))
            for method in class_node.body:
                if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if method.name == "__init__" or not method.args.args:
                    continue
                if method.args.args[0].arg != "self":
                    continue
                docstring_node = (
                    method.body[0]
                    if method.body
                    and isinstance(method.body[0], ast.Expr)
                    and isinstance(method.body[0].value, ast.Constant)
                    and isinstance(method.body[0].value.value, str)
                    else None
                )
                statements = method.body[1:] if docstring_node else method.body
                if not statements:
                    statements = [ast.Pass()]
                already_guarded = any(
                    isinstance(context, (ast.With, ast.AsyncWith))
                    and any(
                        isinstance(item.context_expr, ast.Attribute)
                        and isinstance(item.context_expr.value, ast.Name)
                        and item.context_expr.value.id == "self"
                        and item.context_expr.attr == "_lock"
                        for item in context.items
                    )
                    for statement in statements
                    for context in ast.walk(statement)
                )
                if already_guarded:
                    continue
                method.body = ([docstring_node] if docstring_node else []) + [
                    ast.With(
                        items=[
                            ast.withitem(
                                context_expr=ast.Attribute(
                                    value=ast.Name(id="self", ctx=ast.Load()),
                                    attr="_lock",
                                    ctx=ast.Load(),
                                )
                            )
                        ],
                        body=statements,
                    )
                ]
                class_changed = True
            if class_changed:
                changed_classes.append(class_node.name)
        if not changed_classes:
            continue
        uses_bare_rlock = any(
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == "RLock"
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name in changed_classes
            for call in ast.walk(node)
        )
        has_rlock_import = any(
            isinstance(node, ast.ImportFrom)
            and node.module == "threading"
            and any(
                alias.name == "RLock" and (alias.asname or alias.name) == "RLock"
                for alias in node.names
            )
            for node in tree.body
        )
        if uses_bare_rlock and not has_rlock_import:
            insertion = 1 if (
                tree.body
                and isinstance(tree.body[0], ast.Expr)
                and isinstance(tree.body[0].value, ast.Constant)
                and isinstance(tree.body[0].value.value, str)
            ) else 0
            while insertion < len(tree.body) and isinstance(
                tree.body[insertion], (ast.Import, ast.ImportFrom)
            ):
                insertion += 1
            tree.body.insert(
                insertion,
                ast.ImportFrom(
                    module="threading",
                    names=[ast.alias(name="RLock")],
                    level=0,
                ),
            )
        ast.fix_missing_locations(tree)
        corrected = ast.unparse(tree).rstrip() + "\n"
        compile(corrected, path, "exec")
        updated[index] = (path, original, corrected)
        repairs.append(
            f"{Path(path).name}: guarded instance methods with an RLock for "
            + ", ".join(changed_classes)
        )
    return updated, repairs


def _repair_shared_ttl_recency_index(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Split a cache field incorrectly shared by TTL expiry and LRU recency.

    :param generated_files: generated file records
    :param errors: deterministic validation findings
    :return: updated records and repair notes
    """

    targets = {
        (str(Path(match.group(1)).resolve()), match.group(2))
        for error in errors
        for match in [
            re.search(
                r"([A-Za-z]:[\\/].+?\.py):([A-Za-z_][A-Za-z0-9_]*)\.get: recency "
                r"refresh overwrites the insertion timestamp used for TTL expiry\.",
                str(error),
            )
        ]
        if match
    }
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        resolved_path = str(Path(path).resolve())
        owner_names = {
            owner for target_path, owner in targets if target_path == resolved_path
        }
        if not owner_names:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        repaired_owners: list[str] = []
        for class_node in (
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name in owner_names
        ):
            methods = {
                node.name: node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            get_method = methods.get("get")
            put_method = methods.get("put")
            constructor = methods.get("__init__")
            if get_method is None or put_method is None or constructor is None:
                continue
            stored_attrs = {
                target.value.attr
                for child in ast.walk(get_method)
                for target in (
                    child.targets
                    if isinstance(child, ast.Assign)
                    else [child.target]
                    if isinstance(child, (ast.AnnAssign, ast.AugAssign))
                    else []
                )
                if isinstance(target, ast.Subscript)
                and isinstance(target.value, ast.Attribute)
                and isinstance(target.value.value, ast.Name)
                and target.value.value.id == "self"
            }
            put_stored_attrs = {
                target.value.attr
                for child in ast.walk(put_method)
                for target in (
                    child.targets
                    if isinstance(child, ast.Assign)
                    else [child.target]
                    if isinstance(child, (ast.AnnAssign, ast.AugAssign))
                    else []
                )
                if isinstance(target, ast.Subscript)
                and isinstance(target.value, ast.Attribute)
                and isinstance(target.value.value, ast.Name)
                and target.value.value.id == "self"
            }
            ttl_attrs = {
                child.attr
                for expression in ast.walk(get_method)
                if isinstance(expression, (ast.BinOp, ast.Compare))
                for child in ast.walk(expression)
                if isinstance(child, ast.Attribute)
                and isinstance(child.value, ast.Name)
                and child.value.id == "self"
            }
            shared_attrs = sorted(stored_attrs & ttl_attrs)
            if not shared_attrs and len(stored_attrs & put_stored_attrs) == 1:
                shared_attrs = sorted(stored_attrs & put_stored_attrs)
            if len(shared_attrs) != 1:
                continue
            ttl_attr = shared_attrs[0]
            existing_attrs = {
                child.attr
                for child in ast.walk(class_node)
                if isinstance(child, ast.Attribute)
                and isinstance(child.value, ast.Name)
                and child.value.id == "self"
            }
            recency_attr = "_recency"
            suffix = 2
            while recency_attr in existing_attrs:
                recency_attr = f"_recency_{suffix}"
                suffix += 1

            for child in ast.walk(get_method):
                targets = (
                    child.targets
                    if isinstance(child, ast.Assign)
                    else [child.target]
                    if isinstance(child, (ast.AnnAssign, ast.AugAssign))
                    else []
                )
                for target in targets:
                    if (
                        isinstance(target, ast.Subscript)
                        and isinstance(target.value, ast.Attribute)
                        and isinstance(target.value.value, ast.Name)
                        and target.value.value.id == "self"
                        and target.value.attr == ttl_attr
                    ):
                        target.value.attr = recency_attr
                        if (
                            isinstance(child, (ast.Assign, ast.AnnAssign))
                            and isinstance(child.value, (ast.Tuple, ast.List))
                            and child.value.elts
                        ):
                            child.value = copy.deepcopy(child.value.elts[-1])

            inserted_recency_store = False
            has_eviction_method = any(
                "evict" in name.casefold() or "lru" in name.casefold()
                for name in methods
            )
            inserted_capacity_eviction = False
            class PutRecencyRepair(ast.NodeTransformer):
                """Mirror nested put assignments into the recency index."""

                def visit_Assign(self, node: ast.Assign) -> ast.AST | list[ast.stmt]:
                    nonlocal inserted_recency_store, inserted_capacity_eviction
                    node = self.generic_visit(node)
                    matching_assignment = next(
                        (
                            target
                            for target in node.targets
                            if isinstance(target, ast.Subscript)
                            and isinstance(target.value, ast.Attribute)
                            and isinstance(target.value.value, ast.Name)
                            and target.value.value.id == "self"
                            and target.value.attr == ttl_attr
                        ),
                        None,
                    )
                    if matching_assignment is None:
                        return node
                    statements: list[ast.stmt] = []
                    if not has_eviction_method and not inserted_capacity_eviction:
                        statements.extend(
                            ast.parse(
                                f"""if key not in self.{ttl_attr} and len(self.{ttl_attr}) >= self.capacity:
    _lru_key = min(self.{recency_attr}, key=self.{recency_attr}.get)
    del self.{ttl_attr}[_lru_key]
"""
                            ).body
                        )
                        inserted_capacity_eviction = True
                    statements.append(node)
                    recency_value = (
                        copy.deepcopy(node.value.elts[-1])
                        if isinstance(node.value, (ast.Tuple, ast.List))
                        and node.value.elts
                        else copy.deepcopy(node.value)
                    )
                    statements.append(
                        ast.Assign(
                            targets=[
                                ast.Subscript(
                                    value=ast.Attribute(
                                        value=ast.Name(id="self", ctx=ast.Load()),
                                        attr=recency_attr,
                                        ctx=ast.Load(),
                                    ),
                                    slice=copy.deepcopy(matching_assignment.slice),
                                    ctx=ast.Store(),
                                )
                            ],
                            value=recency_value,
                        )
                    )
                    inserted_recency_store = True
                    return statements

            put_repair = PutRecencyRepair()
            repaired_put = put_repair.visit(put_method)
            if isinstance(repaired_put, (ast.FunctionDef, ast.AsyncFunctionDef)):
                put_method = repaired_put
                methods["put"] = put_method
            if not inserted_recency_store:
                continue

            constructor.body.append(
                ast.Assign(
                    targets=[
                        ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr=recency_attr,
                            ctx=ast.Store(),
                        )
                    ],
                    value=ast.Dict(keys=[], values=[]),
                )
            )
            constructor.body.append(
                ast.Assign(
                    targets=[
                        ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr="_recency_counter",
                            ctx=ast.Store(),
                        )
                    ],
                    value=ast.Constant(value=0),
                )
            )

            class RecencySequenceRepair(ast.NodeTransformer):
                """Use an operation sequence so equal clock values retain LRU order."""

                def visit_Assign(self, node: ast.Assign) -> ast.AST | list[ast.stmt]:
                    node = self.generic_visit(node)
                    matching = any(
                        isinstance(target, ast.Subscript)
                        and isinstance(target.value, ast.Attribute)
                        and isinstance(target.value.value, ast.Name)
                        and target.value.value.id == "self"
                        and target.value.attr == recency_attr
                        for target in node.targets
                    )
                    if not matching:
                        return node
                    increment = ast.AugAssign(
                        target=ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr="_recency_counter",
                            ctx=ast.Store(),
                        ),
                        op=ast.Add(),
                        value=ast.Constant(value=1),
                    )
                    node.value = ast.Attribute(
                        value=ast.Name(id="self", ctx=ast.Load()),
                        attr="_recency_counter",
                        ctx=ast.Load(),
                    )
                    return [increment, node]

            sequence_repair = RecencySequenceRepair()
            for method_name in ("put", "get"):
                method = methods.get(method_name)
                if method is not None:
                    sequence_repair.visit(method)
            for method_name, method in methods.items():
                if "evict" not in method_name.casefold() and "lru" not in method_name.casefold():
                    continue
                for child in ast.walk(method):
                    if (
                        isinstance(child, ast.Attribute)
                        and isinstance(child.value, ast.Name)
                        and child.value.id == "self"
                        and child.attr == ttl_attr
                    ):
                        child.attr = recency_attr

            class RecencyCleanup(ast.NodeTransformer):
                """Keep the derived recency index synchronized on removal."""

                def visit_Expr(self, node: ast.Expr) -> ast.AST | list[ast.stmt]:
                    node = self.generic_visit(node)
                    call = node.value
                    if not (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Attribute)
                        and isinstance(call.func.value.value, ast.Name)
                        and call.func.value.value.id == "self"
                        and call.func.value.attr == ttl_attr
                    ):
                        return node
                    recency = ast.Attribute(
                        value=ast.Name(id="self", ctx=ast.Load()),
                        attr=recency_attr,
                        ctx=ast.Load(),
                    )
                    if call.func.attr == "clear":
                        mirror = ast.Expr(
                            value=ast.Call(
                                func=ast.Attribute(
                                    value=recency,
                                    attr="clear",
                                    ctx=ast.Load(),
                                ),
                                args=[],
                                keywords=[],
                            )
                        )
                    elif call.func.attr == "pop" and call.args:
                        mirror = ast.Expr(
                            value=ast.Call(
                                func=ast.Attribute(
                                    value=recency,
                                    attr="pop",
                                    ctx=ast.Load(),
                                ),
                                args=[copy.deepcopy(call.args[0]), ast.Constant(value=None)],
                                keywords=[],
                            )
                        )
                    else:
                        return node
                    return [node, mirror]

                def visit_Delete(self, node: ast.Delete) -> ast.AST | list[ast.stmt]:
                    node = self.generic_visit(node)
                    key = next(
                        (
                            target.slice
                            for target in node.targets
                            if isinstance(target, ast.Subscript)
                            and isinstance(target.value, ast.Attribute)
                            and isinstance(target.value.value, ast.Name)
                            and target.value.value.id == "self"
                            and target.value.attr == ttl_attr
                        ),
                        None,
                    )
                    if key is None:
                        return node
                    mirror = ast.Expr(
                        value=ast.Call(
                            func=ast.Attribute(
                                value=ast.Attribute(
                                    value=ast.Name(id="self", ctx=ast.Load()),
                                    attr=recency_attr,
                                    ctx=ast.Load(),
                                ),
                                attr="pop",
                                ctx=ast.Load(),
                            ),
                            args=[copy.deepcopy(key), ast.Constant(value=None)],
                            keywords=[],
                        )
                    )
                    return [node, mirror]

            cleanup = RecencyCleanup()
            for method in methods.values():
                repaired_body: list[ast.stmt] = []
                for statement in method.body:
                    transformed = cleanup.visit(statement)
                    if isinstance(transformed, list):
                        repaired_body.extend(transformed)
                    elif transformed is not None:
                        repaired_body.append(transformed)
                method.body = repaired_body
            repaired_owners.append(class_node.name)
        if not repaired_owners:
            continue
        ast.fix_missing_locations(tree)
        corrected = ast.unparse(tree).rstrip() + "\n"
        compile(corrected, path, "exec")
        updated[index] = (path, original, corrected)
        notes.append(
            f"{Path(path).name}: split TTL insertion time from LRU recency for "
            + ", ".join(repaired_owners)
        )
    return updated, notes


def _repair_monotonic_clear_counter(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Remove a proven counter reset from a bounded journal's clear method."""

    diagnostics = "\n".join(str(error) for error in errors)
    updated = list(generated_files)
    repairs: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        line_ranges: list[tuple[int, int]] = []
        file_repairs: list[str] = []
        for class_node in (node for node in tree.body if isinstance(node, ast.ClassDef)):
            if f"{path}:{class_node.name}.clear: clear must preserve" not in diagnostics:
                continue
            methods = {
                node.name: node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            append = methods.get("append")
            clear = methods.get("clear")
            if append is None or clear is None:
                continue
            counters = {
                node.attr
                for node in ast.walk(append)
                if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
                and isinstance(node.ctx, ast.Store)
                and any(token in node.attr.casefold() for token in (
                    "sequence", "serial", "counter", "next",
                ))
            }
            if len(counters) != 1:
                continue
            counter = next(iter(counters))
            for node in ast.walk(clear):
                if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Constant):
                    continue
                if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Attribute):
                    continue
                target = node.targets[0]
                if (
                    isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                    and target.attr == counter
                    and node.value.value in (0, 1)
                ):
                    line_ranges.append((node.lineno, node.end_lineno or node.lineno))
            if line_ranges:
                file_repairs.append(
                    f"{class_node.name}.clear: preserved persistent {counter} counter"
                )
        if not line_ranges:
            continue
        lines = source.splitlines(keepends=True)
        for start, end in sorted(line_ranges, reverse=True):
            del lines[start - 1:end]
        repaired = "".join(lines)
        try:
            ast.parse(repaired, filename=path)
        except SyntaxError:
            continue
        updated[index] = (path, original, repaired)
        repairs.extend(file_repairs)
    return updated, repairs
