"""Repair ownership in generated code."""
from __future__ import annotations

import ast
import re
from pathlib import Path


def _augment_callable_targets_from_validation_causes(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    callable_targets: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Add only callable targets whose ownership is proven by source and diagnostics."""

    augmented = list(callable_targets)
    target_keys = {
        (
            str(Path(str(target.get("path") or "")).resolve()),
            str(target.get("symbol") or ""),
        )
        for target in augmented
    }
    source_by_path = {
        str(Path(path).resolve()): source
        for path, _original, source in generated_files
    }

    def add_target(path: str, symbol: str) -> None:
        resolved_path = str(Path(path).resolve())
        key = (resolved_path, symbol)
        if key in target_keys:
            return
        source = source_by_path.get(resolved_path)
        if not source:
            return
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            return
        owner_name, separator, method_name = symbol.partition(".")
        if not separator:
            return
        owner_node = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.ClassDef) and node.name == owner_name
            ),
            None,
        )
        if owner_node is None or not any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == method_name
            for node in owner_node.body
        ):
            return
        augmented.append({"path": path, "symbol": symbol})
        target_keys.add(key)

    for error in errors:
        normalized_error = re.sub(
            r"^(?:\[[^\]]+\]\s*)+",
            "",
            str(error),
        )
        exact_owner = re.match(
            r"^(?P<path>.+?\.py):"
            r"(?P<class>[A-Za-z_][A-Za-z0-9_]*)\."
            r"(?P<method>[A-Za-z_][A-Za-z0-9_]*):",
            normalized_error,
        )
        if exact_owner:
            add_target(
                exact_owner.group("path"),
                f"{exact_owner.group('class')}.{exact_owner.group('method')}",
            )

        renamed_identifiers = re.match(
            r"^Requested renamed identifiers remain:\s*(?P<names>.+)$",
            normalized_error,
            flags=re.IGNORECASE,
        )
        if renamed_identifiers:
            names = {
                value.strip()
                for value in renamed_identifiers.group("names").split(",")
                if re.fullmatch(r"[A-Za-z_]\w*", value.strip())
            }
            for path, source in source_by_path.items():
                try:
                    tree = ast.parse(source, filename=path)
                except SyntaxError:
                    continue
                matches: list[str] = []
                for class_node in (
                    node for node in tree.body if isinstance(node, ast.ClassDef)
                ):
                    for method in class_node.body:
                        if not isinstance(
                            method, (ast.FunctionDef, ast.AsyncFunctionDef)
                        ):
                            continue
                        method_names = {
                            node.id
                            for node in ast.walk(method)
                            if isinstance(node, ast.Name)
                        }
                        method_names.update(
                            argument.arg
                            for argument in [
                                *method.args.posonlyargs,
                                *method.args.args,
                                *method.args.kwonlyargs,
                            ]
                        )
                        if names.intersection(method_names):
                            matches.append(f"{class_node.name}.{method.name}")
                if len(matches) == 1:
                    add_target(path, matches[0])

        worker_signal = re.match(
            r"^(?P<path>.+?\.py):"
            r"(?P<class>[A-Za-z_][A-Za-z0-9_]*): "
            r"approved worker signal `[^`]+` is declared but never emitted\.",
            normalized_error,
        )
        if worker_signal:
            add_target(
                worker_signal.group("path"),
                f"{worker_signal.group('class')}.run",
            )

        class_owner = re.match(
            r"^(?P<path>.+?\.py):"
            r"(?P<class>[A-Za-z_][A-Za-z0-9_]*):\s*(?P<message>.+)$",
            normalized_error,
        )
        if class_owner and re.search(
            r"\bcross-file dependency\b|\bbackground execution\b|"
            r"\boff-UI-thread contract\b|\bthread start\b|"
            r"\bQThread\.start\b|\berror/failure path\b",
            class_owner.group("message"),
            flags=re.IGNORECASE,
        ):
            path = class_owner.group("path")
            source = source_by_path.get(str(Path(path).resolve()), "")
            try:
                tree = ast.parse(source, filename=path)
            except SyntaxError:
                tree = None
            class_node = next(
                (
                    node
                    for node in ast.walk(tree)
                    if isinstance(node, ast.ClassDef)
                    and node.name == class_owner.group("class")
                ),
                None,
            ) if tree is not None else None
            ranked_methods: list[tuple[int, str]] = []
            for method in (
                class_node.body if class_node is not None else []
            ):
                if not isinstance(
                    method,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                ):
                    continue
                score = 0
                lowered_name = method.name.casefold()
                if any(
                    token in lowered_name
                    for token in (
                        "execute",
                        "launch",
                        "refresh",
                        "run",
                        "start",
                    )
                ):
                    score += 8
                for node in ast.walk(method):
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "start"
                    ):
                        score += 12
                    if (
                        isinstance(node, ast.Name)
                        and "worker" in node.id.casefold()
                    ):
                        score += 2
                if method.name == "__init__":
                    score -= 2
                if score > 0:
                    ranked_methods.append((score, method.name))
            if ranked_methods:
                ranked_methods.sort(reverse=True)
                add_target(
                    path,
                    f"{class_owner.group('class')}."
                    f"{ranked_methods[0][1]}",
                )

        unused_attribute = re.match(
            r"^(?P<path>.+?\.py):"
            r"(?P<class>[A-Za-z_][A-Za-z0-9_]*): "
            r"approved attribute `(?P<attribute>[^`]+)` is constructed but has "
            r"no meaningful runtime read, signal wiring, or state update\.",
            normalized_error,
        )
        if not unused_attribute:
            continue
        path = unused_attribute.group("path")
        resolved_path = str(Path(path).resolve())
        source = source_by_path.get(resolved_path)
        if not source:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        class_name = unused_attribute.group("class")
        owner_node = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.ClassDef) and node.name == class_name
            ),
            None,
        )
        if owner_node is None:
            continue
        scored_methods: list[
            tuple[int, ast.FunctionDef | ast.AsyncFunctionDef]
        ] = []
        for method in owner_node.body:
            if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if method.name == "__init__":
                continue
            argument_names = {
                argument.arg.casefold()
                for argument in [
                    *method.args.posonlyargs,
                    *method.args.args,
                    *method.args.kwonlyargs,
                ]
                if argument.arg != "self"
            }
            ui_sink_calls = [
                node
                for node in ast.walk(method)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr
                in {
                    "addItem",
                    "addItems",
                    "append",
                    "clear",
                    "insertItem",
                    "setData",
                    "setModel",
                    "setText",
                    "setValue",
                }
                and isinstance(node.func.value, ast.Attribute)
                and isinstance(node.func.value.value, ast.Name)
                and node.func.value.value.id == "self"
            ]
            if not ui_sink_calls:
                continue
            score = len(ui_sink_calls)
            if argument_names.intersection(
                {"data", "item", "items", "record", "records", "result", "results"}
            ):
                score += 5
            if any(
                token in method.name.casefold()
                for token in ("complete", "finish", "populate", "refresh", "result")
            ):
                score += 3
            scored_methods.append((score, method))
        if scored_methods:
            scored_methods.sort(key=lambda item: item[0], reverse=True)
            add_target(
                path,
                f"{class_name}.{scored_methods[0][1].name}",
            )
    return augmented


def _ui_wiring_owner_repair_target(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> dict[str, str] | None:
    """Resolve UI wiring failures to their structural owning method."""

    diagnostics = "\n".join(errors)
    unreachable = re.findall(
        r"([A-Z][A-Za-z0-9_]*) has connection setup methods not reachable "
        r"from __init__:\s*([A-Za-z_][A-Za-z0-9_]*)",
        diagnostics,
    )
    unreachable.extend(
        re.findall(
            r"([A-Z][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*): "
            r"requirement-owning UI handler is unreachable",
            diagnostics,
        )
    )
    missing_connection = bool(
        re.search(
            r"no `?\.connect\(\.\.\.\)`? targets|no \.connect\(\.\.\.\) targets",
            diagnostics,
            flags=re.IGNORECASE,
        )
        or "expected a widget constructor" in diagnostics.lower()
    )
    unresolved_private = re.findall(
        r"([A-Z][A-Za-z0-9_]*): call to unresolved private method "
        r"`self\.([A-Za-z_][A-Za-z0-9_]*)\(\)`",
        diagnostics,
    )
    if not unreachable and not missing_connection and not unresolved_private:
        return None

    for path, _original_source, source in generated_files:
        if Path(path).name.startswith("test_"):
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            methods = [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            unreachable_names = {
                method_name
                for class_name, method_name in unreachable
                if class_name == class_node.name
            }
            if unreachable_names:
                dispatch_methods = [
                    method
                    for method in methods
                    if any(
                        isinstance(call, ast.Call)
                        and (
                            (
                                isinstance(call.func, ast.Attribute)
                                and call.func.attr == "start"
                            )
                            or (
                                isinstance(call.func, ast.Name)
                                and call.func.id.casefold().endswith(
                                    ("worker", "thread", "runnable")
                                )
                            )
                        )
                        for call in ast.walk(method)
                    )
                ]
                if len(dispatch_methods) == 1:
                    return {
                        "path": path,
                        "symbol": (
                            f"{class_node.name}.{dispatch_methods[0].name}"
                        ),
                    }
                constructor = next(
                    (method for method in methods if method.name == "__init__"),
                    None,
                )
                if constructor is not None:
                    return {
                        "path": path,
                        "symbol": f"{class_node.name}.__init__",
                    }
            unresolved_names = {
                method_name
                for class_name, method_name in unresolved_private
                if class_name == class_node.name
            }
            if unresolved_names:
                callers = [
                    method.name
                    for method in methods
                    if any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == "self"
                        and call.func.attr in unresolved_names
                        for call in ast.walk(method)
                    )
                ]
                if len(callers) == 1:
                    return {
                        "path": path,
                        "symbol": f"{class_node.name}.{callers[0]}",
                    }
                return {
                    "path": path,
                    "symbol": class_node.name,
                }

            if not missing_connection:
                continue
            ranked: list[tuple[int, str]] = []
            for method in methods:
                score = 0
                for node in ast.walk(method):
                    if (
                        isinstance(node, ast.Attribute)
                        and isinstance(node.value, ast.Name)
                        and node.value.id == "self"
                    ):
                        lowered = node.attr.lower()
                        if lowered.endswith(
                            (
                                "_btn",
                                "_button",
                                "_input",
                                "_combo",
                                "_combo_box",
                                "_spinbox",
                                "_spin_box",
                                "_widget",
                            )
                        ):
                            score += 3
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "connect"
                    ):
                        score += 4
                if method.name == "__init__":
                    score += 1
                if score:
                    ranked.append((score, method.name))
            if ranked:
                _score, method_name = max(
                    ranked,
                    key=lambda item: (item[0], item[1] == "__init__"),
                )
                return {
                    "path": path,
                    "symbol": f"{class_node.name}.{method_name}",
                }
    return None


def _repair_locked_undeclared_public_methods(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Remove only public methods rejected by an exact locked-owner diagnostic."""

    targets: dict[tuple[str, str], set[str]] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):(?P<owner>[A-Za-z_][A-Za-z0-9_]*): "
        r"undeclared public callable\(s\) are forbidden by the locked class "
        r"contract: (?P<methods>[A-Za-z_][A-Za-z0-9_]*"
        r"(?:,\s*[A-Za-z_][A-Za-z0-9_]*)*)\."
    )
    for error in errors:
        match = pattern.match(str(error))
        if not match:
            continue
        targets.setdefault(
            (
                str(Path(match.group("path")).resolve()),
                match.group("owner"),
            ),
            set(),
        ).update(
            value.strip()
            for value in match.group("methods").split(",")
            if value.strip()
        )
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        resolved_path = str(Path(path).resolve())
        owner_targets = {
            owner: methods
            for (target_path, owner), methods in targets.items()
            if target_path == resolved_path
        }
        if not owner_targets:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        removed: list[str] = []
        privatized: list[str] = []
        for class_node in (
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ):
            rejected_methods = owner_targets.get(class_node.name)
            if not rejected_methods:
                continue
            referenced_methods = {
                child.attr
                for child in ast.walk(class_node)
                if isinstance(child, ast.Attribute)
                and isinstance(child.value, ast.Name)
                and child.value.id == "self"
                and child.attr in rejected_methods
            }
            for child in ast.walk(class_node):
                if (
                    isinstance(child, ast.Attribute)
                    and isinstance(child.value, ast.Name)
                    and child.value.id == "self"
                    and child.attr in referenced_methods
                ):
                    child.attr = "_" + child.attr
            retained_body: list[ast.stmt] = []
            for statement in class_node.body:
                if (
                    isinstance(
                        statement,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and statement.name in rejected_methods
                    and not statement.name.startswith("_")
                ):
                    if statement.name in referenced_methods:
                        privatized.append(
                            f"{class_node.name}.{statement.name}"
                        )
                        statement.name = "_" + statement.name
                        retained_body.append(statement)
                        continue
                    removed.append(
                        f"{class_node.name}.{statement.name}"
                    )
                    continue
                retained_body.append(statement)
            class_node.body = retained_body
        if removed or privatized:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
            notes.append(
                f"{Path(path).name}: normalized locked-contract public "
                "callable(s): "
                + ", ".join(
                    [
                        *(f"removed {name}" for name in sorted(removed)),
                        *(f"privatized {name}" for name in sorted(privatized)),
                    ]
                )
            )
    return updated, notes


def _repair_locked_dependency_method_ownership(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Route copied self-method references through their approved sibling owner."""

    targets: dict[tuple[str, str], str] = {}
    pattern = re.compile(
        r"(?:\[owner:[^\]]+\]\s+\[repair-scope:[^\]]+\]\s+)?"
        r"(?P<path>[A-Za-z]:\\.+?\.py):"
        r"(?:(?P<consumer>[A-Za-z_][A-Za-z0-9_]*)|<module>): "
        r"approved cross-file "
        r"dependency `(?P<dependency>[A-Za-z_][A-Za-z0-9_]*)` "
        r"(?:required by `(?P<required_consumer>[A-Za-z_][A-Za-z0-9_]*)` )?"
        r"is not imported\."
    )
    for error in errors:
        match = pattern.search(str(error))
        if match:
            consumer = (
                match.group("required_consumer")
                or match.group("consumer")
                or ""
            )
            if not consumer:
                continue
            targets[(
                str(Path(match.group("path")).resolve()),
                consumer,
            )] = match.group("dependency")
    if not targets:
        return generated_files, []

    dependency_methods: dict[str, set[str]] = {}
    for path, _original, source in generated_files:
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        for class_node in (
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ):
            dependency_methods[class_node.name] = {
                statement.name
                for statement in class_node.body
                if isinstance(
                    statement,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                )
                and not statement.name.startswith("_")
            }

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        resolved_path = str(Path(path).resolve())
        consumer_targets = {
            consumer: dependency
            for (target_path, consumer), dependency in targets.items()
            if target_path == resolved_path
        }
        if not consumer_targets:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed_routes: list[str] = []
        for class_node in (
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ):
            dependency = consumer_targets.get(class_node.name)
            if not dependency:
                continue
            local_methods = {
                statement.name
                for statement in class_node.body
                if isinstance(
                    statement,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                )
            }
            approved_methods = dependency_methods.get(dependency, set())
            for method_node in (
                statement
                for statement in class_node.body
                if isinstance(
                    statement,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                )
            ):
                local_bindings = {
                    argument.arg
                    for argument in [
                        *method_node.args.posonlyargs,
                        *method_node.args.args,
                        *method_node.args.kwonlyargs,
                    ]
                }
                if method_node.args.vararg:
                    local_bindings.add(method_node.args.vararg.arg)
                if method_node.args.kwarg:
                    local_bindings.add(method_node.args.kwarg.arg)
                local_bindings.update(
                    node.id
                    for node in ast.walk(method_node)
                    if isinstance(node, ast.Name)
                    and isinstance(node.ctx, (ast.Store, ast.Del))
                )

                class DependencyCallableRouter(ast.NodeTransformer):
                    def visit_Name(self, node: ast.Name) -> ast.AST:
                        if (
                            isinstance(node.ctx, ast.Load)
                            and node.id in approved_methods
                            and node.id not in local_bindings
                            and node.id not in local_methods
                        ):
                            changed_routes.append(
                                f"{dependency}.{node.id}"
                            )
                            return ast.copy_location(
                                ast.Attribute(
                                    value=ast.Call(
                                        func=ast.Name(
                                            id=dependency,
                                            ctx=ast.Load(),
                                        ),
                                        args=[],
                                        keywords=[],
                                    ),
                                    attr=node.id,
                                    ctx=ast.Load(),
                                ),
                                node,
                            )
                        return node

                DependencyCallableRouter().visit(method_node)
            for node in ast.walk(class_node):
                if not (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "self"
                    and node.attr not in local_methods
                    and node.attr in approved_methods
                    and isinstance(node.ctx, ast.Load)
                ):
                    continue
                node.value = ast.Call(
                    func=ast.Name(id=dependency, ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
                changed_routes.append(f"{dependency}.{node.attr}")
        if changed_routes:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
            notes.append(
                f"{Path(path).name}: routed dependency operation through "
                "its declaring owner: "
                + ", ".join(sorted(set(changed_routes)))
            )
    return updated, notes


def _repair_required_worker_finished_cleanup(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Connect an existing approved cleanup handler before worker start."""

    targets: dict[tuple[str, str, str], str] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):(?P<owner>[A-Za-z_][A-Za-z0-9_]*)\."
        r"(?P<method>[A-Za-z_][A-Za-z0-9_]*): retained worker "
        r"`self\.(?P<worker>[A-Za-z_][A-Za-z0-9_]*)` must connect its "
        r"`finished` signal"
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets[(
                str(Path(match.group("path")).resolve()),
                match.group("owner"),
                match.group("method"),
            )] = match.group("worker")
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        resolved_path = str(Path(path).resolve())
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for class_node in (
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ):
            methods = {
                node.name: node
                for node in class_node.body
                if isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                )
            }
            cleanup_names = [
                name
                for name in methods
                if re.search(
                    r"(?:cleanup|clean_up|release|dispose)",
                    name,
                    flags=re.IGNORECASE,
                )
            ]
            if len(cleanup_names) != 1:
                continue
            for (target_path, owner, method_name), worker_name in targets.items():
                if target_path != resolved_path or owner != class_node.name:
                    continue
                launcher = methods.get(method_name)
                if launcher is None:
                    continue
                connection = ast.parse(
                    f"self.{worker_name}.finished.connect("
                    f"self.{cleanup_names[0]})"
                ).body[0]
                for index, statement in enumerate(launcher.body):
                    if (
                        isinstance(statement, ast.Expr)
                        and isinstance(statement.value, ast.Call)
                        and isinstance(statement.value.func, ast.Attribute)
                        and statement.value.func.attr == "start"
                    ):
                        launcher.body.insert(index, connection)
                        changed = True
                        notes.append(
                            f"{Path(path).name}:{owner}.{method_name}: "
                            "connected worker finished cleanup before start."
                        )
                        break
        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, notes
