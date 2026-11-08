"""Narrow, contract-gated repair for duplicated cross-file selection pipelines."""

from __future__ import annotations

import ast
import copy
import re
from pathlib import Path


def _repair_selected_projection_delegation(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Replace a manual selected-name loop with its approved sibling selector.

    Only a simple list-comprehension, nested selection loop, and final dict
    projection are handled. Anything more complex remains for model repair.
    """

    pattern = re.compile(
        r"(?P<path>.+?\.py):(?P<owner>[A-Za-z_]\w*): "
        r"approved `using (?P<helper>[A-Za-z_]\w*)` dependency "
        r"is never called by the public owner or its nested helpers\."
    )
    targets = [match for error in errors if (match := pattern.search(str(error)))]
    if not targets:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for match in targets:
        target_path = str(Path(match.group("path")).resolve()).casefold()
        helper_name = match.group("helper")
        owner_name = match.group("owner")
        helper_file = None
        helper_function = None
        for path, _original, source in updated:
            try:
                sibling_tree = ast.parse(source, filename=path)
            except SyntaxError:
                continue
            found = next(
                (
                    node for node in sibling_tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == helper_name
                ),
                None,
            )
            if found is not None:
                helper_file, helper_function = path, found
                break
        if helper_file is None or helper_function is None:
            continue
        helper_parameters = [arg.arg for arg in helper_function.args.args]
        if len(helper_parameters) != 2:
            continue
        input_name, selection_name = helper_parameters
        for index, (path, original, source) in enumerate(updated):
            if str(Path(path).resolve()).casefold() != target_path:
                continue
            try:
                tree = ast.parse(source, filename=path)
            except SyntaxError:
                break
            owner = next(
                (
                    node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == owner_name
                ),
                None,
            )
            if owner is None or not {input_name, selection_name}.issubset(
                {arg.arg for arg in owner.args.args}
            ):
                break
            if any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == helper_name
                for node in ast.walk(owner)
            ):
                break
            sentinel = next(
                (
                    node for node in owner.body
                    if isinstance(node, ast.If)
                    and isinstance(node.test, ast.Compare)
                    and isinstance(node.test.left, ast.Name)
                    and node.test.left.id == selection_name
                    and len(node.test.ops) == 1
                    and isinstance(node.test.ops[0], ast.Is)
                    and len(node.test.comparators) == 1
                    and isinstance(node.test.comparators[0], ast.Constant)
                    and node.test.comparators[0].value is None
                    and len(node.body) == 1
                    and isinstance(node.body[0], ast.Assign)
                    and len(node.body[0].targets) == 1
                    and isinstance(node.body[0].targets[0], ast.Name)
                    and node.body[0].targets[0].id == selection_name
                    and isinstance(node.body[0].value, (ast.List, ast.Tuple))
                    and not node.body[0].value.elts
                    and not node.orelse
                ),
                None,
            )
            collection = next(
                (
                    node for node in owner.body
                    if isinstance(node, ast.Assign)
                    and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.ListComp)
                    and len(node.value.generators) == 1
                    and isinstance(node.value.generators[0].iter, ast.Name)
                    and node.value.generators[0].iter.id == input_name
                ),
                None,
            )
            if sentinel is None or collection is None:
                break
            collection_name = collection.targets[0].id
            outer = next(
                (
                    node for node in owner.body
                    if isinstance(node, ast.For)
                    and isinstance(node.target, ast.Name)
                    and isinstance(node.iter, ast.Name)
                    and node.iter.id == selection_name
                ),
                None,
            )
            if outer is None or outer.orelse:
                break
            inner = next(
                (
                    node for node in ast.walk(outer)
                    if isinstance(node, ast.For)
                    and isinstance(node.target, ast.Name)
                    and isinstance(node.iter, ast.Name)
                    and node.iter.id == collection_name
                ),
                None,
            )
            if inner is None:
                break
            if len([node for node in ast.walk(outer) if isinstance(node, ast.For)]) != 2:
                break
            if any(
                isinstance(node, (ast.Return, ast.Raise, ast.Yield, ast.YieldFrom, ast.Await))
                for node in ast.walk(outer)
            ):
                break
            allowed_calls = {"append", "casefold", "strip", "str", "Path"}
            if any(
                (
                    node.func.id if isinstance(node.func, ast.Name)
                    else node.func.attr if isinstance(node.func, ast.Attribute)
                    else ""
                ) not in allowed_calls
                for node in ast.walk(outer)
                if isinstance(node, ast.Call)
            ):
                break
            appends = [
                node for node in ast.walk(inner)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "append"
                and isinstance(node.func.value, ast.Name)
                and len(node.args) == 1
                and isinstance(node.args[0], ast.Dict)
            ]
            if len(appends) != 1:
                break
            append = appends[0]
            result_name = append.func.value.id
            record_name = inner.target.id
            projection = append.args[0]
            if any(
                isinstance(node, ast.Name)
                and node.id == outer.target.id
                for node in ast.walk(projection)
            ):
                break
            output_init = next(
                (
                    node for node in owner.body
                    if isinstance(node, ast.Assign)
                    and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id == result_name
                    and isinstance(node.value, ast.List)
                    and not node.value.elts
                ),
                None,
            )
            has_tuple_return = any(
                isinstance(node, ast.Return)
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id == "tuple"
                and len(node.value.args) == 1
                and isinstance(node.value.args[0], ast.Name)
                and node.value.args[0].id == result_name
                for node in owner.body
            )
            if output_init is None or not has_tuple_return:
                break
            if owner.body.index(output_init) >= owner.body.index(outer):
                break
            remaining = [
                statement for statement in owner.body
                if statement not in (sentinel, collection, outer)
            ]
            if any(
                isinstance(node, ast.Name)
                and node.id == collection_name
                for statement in remaining for node in ast.walk(statement)
            ):
                break
            if re.search(
                r"(?:native string form.{0,100}output_path|"
                r"output_path.{0,100}native string form)",
                request_prompt,
                re.I,
            ):
                for key, value in zip(projection.keys, projection.values):
                    if (
                        isinstance(key, ast.Constant)
                        and key.value == "output_path"
                        and isinstance(value, ast.BinOp)
                        and isinstance(value.op, ast.Div)
                    ):
                        position = projection.values.index(value)
                        projection.values[position] = ast.Call(
                            func=ast.Name(id="str", ctx=ast.Load()),
                            args=[value],
                            keywords=[],
                        )
            replacement = ast.For(
                target=ast.Name(id=record_name, ctx=ast.Store()),
                iter=ast.Call(
                    func=ast.Name(id=helper_name, ctx=ast.Load()),
                    args=[
                        ast.Name(id=input_name, ctx=ast.Load()),
                        ast.Name(id=selection_name, ctx=ast.Load()),
                    ],
                    keywords=[],
                ),
                body=[ast.Expr(value=append)],
                orelse=[],
            )
            owner.body = [
                replacement if statement is outer else statement
                for statement in owner.body
                if statement not in (sentinel, collection)
            ]
            has_import = any(
                isinstance(node, ast.ImportFrom)
                and any(alias.name == helper_name for alias in node.names)
                for node in tree.body
            )
            if not has_import and Path(helper_file).resolve() != Path(path).resolve():
                module = (
                    Path(path).parent.name + "." + Path(helper_file).stem
                    if Path(path).parent == Path(helper_file).parent
                    else Path(helper_file).stem
                )
                insert_at = 1 if ast.get_docstring(tree, clean=False) else 0
                while (
                    insert_at < len(tree.body)
                    and isinstance(tree.body[insert_at], ast.ImportFrom)
                    and tree.body[insert_at].module == "__future__"
                ):
                    insert_at += 1
                tree.body.insert(insert_at, ast.ImportFrom(
                    module=module,
                    names=[ast.alias(name=helper_name)],
                    level=0,
                ))
            ast.fix_missing_locations(tree)
            candidate = ast.unparse(tree).rstrip() + "\n"
            try:
                compile(candidate, path, "exec")
            except SyntaxError:
                break
            updated[index] = (path, original, candidate)
            notes.append(
                f"{Path(path).name}:{owner_name}: reused approved "
                f"{helper_name} selection and retained the result projection"
            )
            break
    return updated, notes


def _repair_early_disabled_take_skip(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Validate every supplied take before omitting disabled export records."""

    if not (
        re.search(r"each take is a mapping", request_prompt, re.I)
        and re.search(
            r"reject blank names and names containing / or backslash",
            request_prompt,
            re.I,
        )
        and re.search(r"invalid bounds raise ValueError", request_prompt, re.I)
    ):
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        function = next(
            (
                node for node in tree.body
                if isinstance(node, ast.FunctionDef)
                and node.name == "collect_export_takes"
            ),
            None,
        )
        if function is None:
            continue
        changed = False
        for loop in (
            node for node in function.body
            if isinstance(node, ast.For)
            and isinstance(node.target, ast.Name)
            and node.target.id == "take"
            and isinstance(node.iter, ast.Name)
            and node.iter.id == "takes"
        ):
            if not loop.body:
                continue
            guard = loop.body[0]
            if not (
                isinstance(guard, ast.If)
                and isinstance(guard.test, ast.UnaryOp)
                and isinstance(guard.test.op, ast.Not)
                and isinstance(guard.test.operand, ast.Subscript)
                and isinstance(guard.test.operand.value, ast.Name)
                and guard.test.operand.value.id == "take"
                and isinstance(guard.test.operand.slice, ast.Constant)
                and guard.test.operand.slice.value == "enabled"
                and len(guard.body) == 1
                and isinstance(guard.body[0], ast.Continue)
                and not guard.orelse
            ):
                continue
            validations: list[ast.stmt] = []
            name_validated = False
            bounds_validated = False
            for statement in loop.body[1:]:
                if (
                    isinstance(statement, ast.Assign)
                    and len(statement.targets) == 1
                    and isinstance(statement.targets[0], ast.Name)
                    and statement.targets[0].id == "name"
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Attribute)
                    and statement.value.func.attr == "strip"
                    and not statement.value.args
                ):
                    validations.append(statement)
                    continue
                if (
                    isinstance(statement, ast.If)
                    and len(statement.body) == 1
                    and isinstance(statement.body[0], ast.Raise)
                    and not statement.orelse
                    and isinstance(statement.body[0].exc, ast.Call)
                    and isinstance(statement.body[0].exc.func, ast.Name)
                    and statement.body[0].exc.func.id == "ValueError"
                ):
                    text = ast.unparse(statement.test)
                    name_validated |= "name" in text
                    bounds_validated |= (
                        "start_frame" in text or "end_frame" in text
                    )
                    validations.append(statement)
                    continue
                break
            if not (name_validated and bounds_validated):
                continue
            loop.body = [
                *validations,
                guard,
                *loop.body[1 + len(validations):],
            ]
            changed = True
        if changed:
            ast.fix_missing_locations(tree)
            candidate = ast.unparse(tree).rstrip() + "\n"
            try:
                compile(candidate, path, "exec")
            except SyntaxError:
                continue
            updated[index] = (path, original, candidate)
            notes.append(
                f"{Path(path).name}: validated take names and bounds "
                "before skipping disabled export records"
            )
    return updated, notes


def _repair_redundant_enabled_projection_filter(
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Remove an enabled lookup absent from an approved helper's result rows.

    The helper must visibly append only fixed-key mapping projections and
    filter its input on ``enabled`` before each append. This is deliberately
    narrower than guessing an arbitrary callee's return type.
    """

    def is_enabled_lookup(node: ast.AST, name: str) -> bool:
        return (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == name
            and isinstance(node.slice, ast.Constant)
            and node.slice.value == "enabled"
        )

    eligible_helpers: set[str] = set()
    for path, _original, source in generated_files:
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        for function in (node for node in tree.body if isinstance(node, ast.FunctionDef)):
            appends = [
                node for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "append"
            ]
            if len(appends) != 1 or len(appends[0].args) != 1:
                continue
            if not isinstance(appends[0].func.value, ast.Name):
                continue
            result_name = appends[0].func.value.id
            if not any(
                isinstance(statement, ast.Assign)
                and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name)
                and statement.targets[0].id == result_name
                and isinstance(statement.value, ast.List)
                and not statement.value.elts
                for statement in function.body
            ):
                continue
            if not any(
                isinstance(statement, ast.Return)
                and (
                    isinstance(statement.value, ast.Name)
                    and statement.value.id == result_name
                    or isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Name)
                    and statement.value.func.id == "tuple"
                    and len(statement.value.args) == 1
                    and isinstance(statement.value.args[0], ast.Name)
                    and statement.value.args[0].id == result_name
                )
                for statement in function.body
            ):
                continue
            row = appends[0].args[0]
            if not isinstance(row, ast.Dict) or not row.keys or any(
                not isinstance(key, ast.Constant) or not isinstance(key.value, str)
                for key in row.keys
            ):
                continue
            if "enabled" in {key.value for key in row.keys}:
                continue
            for loop in (node for node in ast.walk(function) if isinstance(node, ast.For)):
                if not isinstance(loop.target, ast.Name):
                    continue
                if not any(child is appends[0] for child in ast.walk(loop)):
                    continue
                enabled_guard = any(
                    isinstance(statement, ast.If)
                    and is_enabled_lookup(statement.test, loop.target.id)
                    and any(
                        child is appends[0]
                        for branch in statement.body for child in ast.walk(branch)
                    )
                    for statement in loop.body
                ) or any(
                    isinstance(statement, ast.If)
                    and isinstance(statement.test, ast.UnaryOp)
                    and isinstance(statement.test.op, ast.Not)
                    and is_enabled_lookup(statement.test.operand, loop.target.id)
                    and len(statement.body) == 1
                    and isinstance(statement.body[0], ast.Continue)
                    and loop.body.index(statement) < next(
                        (position for position, sibling in enumerate(loop.body)
                         if any(child is appends[0] for child in ast.walk(sibling))),
                        -1,
                    )
                    for statement in loop.body
                )
                if enabled_guard:
                    eligible_helpers.add(function.name)
                    break

    if not eligible_helpers:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for function in (node for node in tree.body if isinstance(node, ast.FunctionDef)):
            helper_results = {
                statement.targets[0].id: statement.value.func.id
                for statement in function.body
                if isinstance(statement, ast.Assign)
                and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name)
                and isinstance(statement.value, ast.Call)
                and isinstance(statement.value.func, ast.Name)
                and statement.value.func.id in eligible_helpers
            }
            for statement in function.body:
                if not (
                    isinstance(statement, ast.Assign)
                    and isinstance(statement.value, ast.ListComp)
                    and len(statement.value.generators) == 1
                ):
                    continue
                generator = statement.value.generators[0]
                if not (
                    isinstance(generator.target, ast.Name)
                    and isinstance(generator.iter, ast.Name)
                    and generator.iter.id in helper_results
                    and not generator.is_async
                ):
                    continue
                retained: list[ast.expr] = []
                for condition in generator.ifs:
                    if is_enabled_lookup(condition, generator.target.id):
                        changed = True
                        continue
                    if isinstance(condition, ast.BoolOp) and isinstance(condition.op, ast.And):
                        values = [
                            value for value in condition.values
                            if not is_enabled_lookup(value, generator.target.id)
                        ]
                        if len(values) < len(condition.values):
                            changed = True
                            if len(values) == 1:
                                retained.append(values[0])
                            elif values:
                                condition.values = values
                                retained.append(condition)
                            continue
                    retained.append(condition)
                generator.ifs = retained
        if changed:
            ast.fix_missing_locations(tree)
            candidate = ast.unparse(tree).rstrip() + "\n"
            try:
                compile(candidate, path, "exec")
            except SyntaxError:
                continue
            updated[index] = (path, original, candidate)
            notes.append(
                f"{Path(path).name}: removed enabled lookup from "
                "an already-filtered helper projection"
            )
    return updated, notes


def _repair_simple_enabled_name_selection(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Restore an explicitly specified ordered, enabled-name selector.

    This is limited to pure local selectors whose user contract explicitly
    specifies name/enabled mappings, first-enabled spelling, all-vs-empty
    selection, and rejection of unknown or disabled selections.
    """

    match = re.search(
        r"Implement\s+(?P<owner>collect_\w+)\(\s*(?P<input>\w+)\s*,\s*"
        r"selected_names\s*=\s*None\s*\).*?"
        r"(?P<body>Implement\s+\w+\(|$)",
        request_prompt,
        re.I | re.S,
    )
    if match is None:
        return generated_files, []
    owner_name = match.group("owner")
    contract = match.group(0)
    required = (
        r"mappings? with name \(string\) and enabled \(bool\)",
        r"first enabled spelling wins",
        r"selected_names\s*=\s*None exports all enabled",
        r"empty selection exports nothing",
        r"unknown or disabled selected name raises ValueError",
    )
    if not all(re.search(pattern, contract, re.I) for pattern in required):
        return generated_files, []
    if not any(
        f":{owner_name}:" in str(error)
        and (
            "selected_names=None is collapsed" in str(error)
            or "approved explicit selection cannot affect the result" in str(error)
            or "unknown or disabled selected_names must raise" in str(error)
        )
        for error in errors
    ):
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        owner = next(
            (node for node in tree.body
             if isinstance(node, ast.FunctionDef) and node.name == owner_name),
            None,
        )
        if owner is None or len(owner.args.args) != 2:
            continue
        input_name = owner.args.args[0].arg
        if input_name != match.group("input") or owner.args.args[1].arg != "selected_names":
            continue
        unsafe_nodes = (ast.Global, ast.Nonlocal, ast.Yield, ast.YieldFrom, ast.Await)
        if any(isinstance(node, unsafe_nodes) for node in ast.walk(owner)):
            continue
        if any(
            isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign))
            and any(
                isinstance(target, (ast.Attribute, ast.Subscript))
                for target in (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
            )
            for node in ast.walk(owner)
        ):
            continue
        allowed_calls = {
            "str", "bool", "isinstance", "set", "tuple", "strip", "casefold",
            "append", "add", "ValueError", "get", "lower", "any",
        }
        if any(
            (
                node.func.id if isinstance(node.func, ast.Name)
                else node.func.attr if isinstance(node.func, ast.Attribute)
                else ""
            ) not in allowed_calls
            for node in ast.walk(owner) if isinstance(node, ast.Call)
        ):
            continue
        docstring = owner.body[0] if ast.get_docstring(owner, clean=False) else None
        body = ast.parse(f'''requested = None
if selected_names is not None:
    requested = set()
    for selected in selected_names:
        if not isinstance(selected, str) or not selected.strip():
            raise ValueError("selected_names must contain nonblank strings")
        requested.add(selected.strip().casefold())
ordered = []
seen = set()
for item in {input_name}:
    name = item["name"]
    enabled = item["enabled"]
    if not isinstance(name, str) or not isinstance(enabled, bool):
        raise ValueError("each entry needs a string name and bool enabled")
    name = name.strip()
    if not name or name in {{".", ".."}} or "/" in name or "\\\\" in name:
        raise ValueError("unsafe entry name")
    key = name.casefold()
    if enabled and key not in seen:
        seen.add(key)
        ordered.append((key, name))
if requested is not None:
    if requested - seen:
        raise ValueError("unknown or disabled selected name")
    return tuple(name for key, name in ordered if key in requested)
return tuple(name for key, name in ordered)
''').body
        owner.body = ([docstring] if docstring is not None else []) + body
        ast.fix_missing_locations(tree)
        candidate = ast.unparse(tree).rstrip() + "\n"
        try:
            compile(candidate, path, "exec")
        except SyntaxError:
            continue
        updated[index] = (path, original, candidate)
        notes.append(f"{Path(path).name}:{owner_name}: restored ordered enabled-name selection")
    return updated, notes


def _repair_unrequested_export_directory_creation(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Keep a pure export-plan helper from creating its not-yet-existing destination."""

    if not (
        re.search(r"pure-Python helpers?", request_prompt, re.I)
        and re.search(r"output_dir.{0,120}need not exist yet", request_prompt, re.I | re.S)
        and not re.search(r"(?:create|make) (?:the )?(?:output )?director", request_prompt, re.I)
    ):
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for function in (node for node in tree.body if isinstance(node, ast.FunctionDef)):
            if not (
                re.search(r"(?:plan|manifest|export)", function.name, re.I)
                and "output_dir" in {arg.arg for arg in function.args.args}
            ):
                continue
            retained: list[ast.stmt] = []
            for statement in function.body:
                if (
                    isinstance(statement, ast.Expr)
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Attribute)
                    and statement.value.func.attr == "mkdir"
                    and isinstance(statement.value.func.value, ast.Name)
                    and statement.value.func.value.id == "output_dir"
                ):
                    changed = True
                    continue
                retained.append(statement)
            function.body = retained
        if changed:
            ast.fix_missing_locations(tree)
            candidate = ast.unparse(tree).rstrip() + "\n"
            try:
                compile(candidate, path, "exec")
            except SyntaxError:
                continue
            updated[index] = (path, original, candidate)
            notes.append(
                f"{Path(path).name}: omitted unrequested output_dir creation "
                "from pure export planning"
            )
    return updated, notes


def _repair_nonblank_export_preset(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Enforce an explicitly requested nonblank string preset on a pure plan."""

    if not (
        re.search(r"preset is a nonblank string", request_prompt, re.I)
        and re.search(r"reject a blank output_dir or preset", request_prompt, re.I)
    ):
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for function in (node for node in tree.body if isinstance(node, ast.FunctionDef)):
            if not (
                re.search(r"(?:plan|manifest|export)", function.name, re.I)
                and "preset" in {arg.arg for arg in function.args.args}
            ):
                continue
            has_strip_guard = any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "strip"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "preset"
                for node in ast.walk(function)
            )
            if has_strip_guard:
                continue
            guard = ast.parse(
                'if not isinstance(preset, str) or not preset.strip():\n'
                '    raise ValueError("preset must be a nonblank string")\n'
            ).body[0]
            insertion = 1 if ast.get_docstring(function, clean=False) else 0
            function.body.insert(insertion, guard)
            changed = True
        if not changed:
            continue
        ast.fix_missing_locations(tree)
        candidate = ast.unparse(tree).rstrip() + "\n"
        try:
            compile(candidate, path, "exec")
        except SyntaxError:
            continue
        updated[index] = (path, original, candidate)
        notes.append(f"{Path(path).name}: enforced nonblank export preset")
    return updated, notes


def _repair_stub_export_projection(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Fill only an empty export-plan stub when the prompt specifies its full schema."""

    owner_match = re.search(
        r"Implement (?P<owner>\w+)\([^)]*\)(?:(?!Implement ).)*?using (?P<helper>\w+)",
        request_prompt, re.I | re.S,
    )
    if not owner_match:
        return generated_files, []
    owner_name, helper_name = owner_match.group("owner", "helper")
    owner_clause = request_prompt[owner_match.start():]
    schema_match = re.search(
        r"Return a tuple of dicts with exactly (?P<keys>[^.;]+?) keys",
        owner_clause, re.I,
    )
    path_match = re.search(
        r"Path\(output_dir\)\s*/\s*f['\"]<(?P<item>\w+)>\.(?P<suffix>\w+)['\"]",
        owner_clause, re.I,
    )
    if not schema_match or not path_match:
        return generated_files, []
    result_keys = [
        key for key in re.findall(r"[A-Za-z_]\w*", schema_match.group("keys"))
        if key.casefold() != "and"
    ]
    item_key = path_match.group("item")
    suffix = path_match.group("suffix")
    if (
        len(result_keys) != len(set(result_keys))
        or not 2 <= len(result_keys) <= 5
        or item_key not in result_keys
        or "output_path" not in result_keys
        or not suffix.isalnum()
    ):
        return generated_files, []
    extra_keys = [key for key in result_keys if key not in {item_key, "output_path", "preset"}]
    if any(key not in {"start_frame", "end_frame"} for key in extra_keys):
        return generated_files, []
    if extra_keys and not all(
        re.search(rf"\b{re.escape(key)}\b", request_prompt[:owner_match.start()])
        for key in ["name", *extra_keys]
    ):
        return generated_files, []
    helper_found = False
    for path, _original, source in generated_files:
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        if any(isinstance(node, ast.FunctionDef) and node.name == helper_name for node in tree.body):
            helper_found = True
            break
    if not helper_found:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        owner = next(
            (node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == owner_name),
            None,
        )
        if owner is None:
            continue
        parameters = {arg.arg for arg in owner.args.args}
        if not {"output_dir", "selected_names"}.issubset(parameters):
            continue
        inputs = [name for name in parameters if name not in {"output_dir", "selected_names", "preset"}]
        if len(inputs) != 1 or ("preset" in result_keys) != ("preset" in parameters):
            continue
        executable = owner.body[1:] if ast.get_docstring(owner, clean=False) else owner.body
        if len(executable) != 1 or not isinstance(executable[0], ast.Return):
            continue
        empty = executable[0].value
        if not isinstance(empty, (ast.Tuple, ast.List)) or empty.elts:
            continue
        rows = [
            "if not isinstance(output_dir, (str, Path)) or not str(output_dir).strip():",
            "    raise ValueError('output_dir must be nonblank')",
        ]
        if "preset" in result_keys:
            rows += [
                "if not isinstance(preset, str) or not preset.strip():",
                "    raise ValueError('preset must be nonblank')",
            ]
        rows += [
            f"selected_rows = {helper_name}({inputs[0]}, selected_names)",
            "jobs = []",
            "for entry in selected_rows:",
            "    name = entry if isinstance(entry, str) else entry['name']",
            "    row = {}",
        ]
        for key in result_keys:
            if key == item_key:
                value = "name"
            elif key == "output_path":
                value = f"str(Path(output_dir) / f'{{name}}.{suffix}')"
            elif key == "preset":
                value = "preset"
            else:
                value = f"entry[{key!r}]"
            rows.append(f"    row[{key!r}] = {value}")
        rows += ["    jobs.append(row)", "return tuple(jobs)"]
        owner.body = owner.body[:1] if ast.get_docstring(owner, clean=False) else []
        owner.body.extend(ast.parse("\n".join(rows) + "\n").body)
        if not any(
            isinstance(node, ast.ImportFrom)
            and node.module == "pathlib"
            and any(alias.name == "Path" for alias in node.names)
            for node in tree.body
        ):
            import_at = 1 if isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant) and isinstance(tree.body[0].value.value, str) else 0
            tree.body.insert(import_at, ast.ImportFrom(module="pathlib", names=[ast.alias(name="Path")], level=0))
        if not any(
            isinstance(node, (ast.Import, ast.ImportFrom))
            and (
                isinstance(node, ast.ImportFrom) and any(alias.name == helper_name for alias in node.names)
                or isinstance(node, ast.Import) and any(alias.asname == helper_name for alias in node.names)
            )
            for node in tree.body
        ):
            helper_path = next(
                candidate_path for candidate_path, _before, candidate_source in updated
                if candidate_path != path and re.search(rf"def {re.escape(helper_name)}\(", candidate_source)
            )
            module = f"{Path(helper_path).parent.name}.{Path(helper_path).stem}"
            import_at = 1 if isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant) and isinstance(tree.body[0].value.value, str) else 0
            tree.body.insert(import_at, ast.ImportFrom(module=module, names=[ast.alias(name=helper_name)], level=0))
        ast.fix_missing_locations(tree)
        candidate = ast.unparse(tree).rstrip() + "\n"
        try:
            compile(candidate, path, "exec")
        except SyntaxError:
            continue
        updated[index] = (path, original, candidate)
        notes.append(f"{Path(path).name}:{owner_name}: completed explicit export projection stub")
    return updated, notes


def _filter_refuted_none_selection_review(
    errors: list[str],
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[str], list[str]]:
    """Reject a model's None-selection complaint only after a bounded pure probe."""

    matching = [
        error for error in errors
        if "Final requirement review [implementation]" in error
        and "selected_names=None exports all enabled sets" in error
        and "collect_export_sets" in error
    ]
    if not matching:
        return errors, []
    for path, _original, source in generated_files:
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        function = next(
            (node for node in tree.body if isinstance(node, ast.FunctionDef)
             and node.name == "collect_export_sets"),
            None,
        )
        if function is None:
            continue
        allowed_calls = {
            "isinstance", "set", "tuple", "list", "dict", "str", "bool", "len",
            "ValueError", "TypeError",
        }
        allowed_methods = {"strip", "casefold", "add", "append", "get"}
        if any(
            isinstance(node, (ast.While, ast.With, ast.AsyncWith, ast.Try, ast.Import, ast.ImportFrom))
            or (
                isinstance(node, ast.Call)
                and not (
                    isinstance(node.func, ast.Name) and node.func.id in allowed_calls
                    or isinstance(node.func, ast.Attribute)
                    and node.func.attr in allowed_methods
                )
            )
            for node in ast.walk(function)
        ):
            continue
        isolated = copy.deepcopy(function)
        isolated.returns = None
        for argument in [
            *isolated.args.posonlyargs, *isolated.args.args, *isolated.args.kwonlyargs
        ]:
            argument.annotation = None
        module = ast.Module(body=[isolated], type_ignores=[])
        ast.fix_missing_locations(module)
        safe_builtins = {
            "isinstance": isinstance, "set": set, "tuple": tuple,
            "list": list, "dict": dict, "str": str, "bool": bool,
            "len": len, "ValueError": ValueError, "TypeError": TypeError,
        }
        namespace: dict[str, object] = {"__builtins__": safe_builtins}
        try:
            exec(compile(module, path, "exec"), namespace)
            selector = namespace["collect_export_sets"]
            fixture = [
                {"name": "AssetOne", "enabled": True},
                {"name": "AssetTwo", "enabled": False},
                {"name": "assetone", "enabled": True},
            ]
            observed = selector(fixture, None)
        except (Exception, SystemExit):
            continue
        if observed != ("AssetOne",):
            continue
        retained = [error for error in errors if error not in matching]
        return retained, [
            f"{Path(path).name}: ignored refuted None-selection reviewer claim "
            "after isolated positive/disabled/duplicate probe"
        ]
    return errors, []
