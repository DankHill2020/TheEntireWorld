"""Locate source owners for reported failures and select repair targets."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.models import ProjectEditPromptStage
from tech_connector.services.project_edit.source.symbols import _parse_repair_source


def _callable_repair_targets(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> list[dict[str, str]]:
    """Map concrete diagnostics to the smallest generated callable owners."""

    diagnostics = "\n".join(errors)
    indexed: list[dict[str, Any]] = []
    for path, _original, source in generated_files:
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            lines = source.splitlines()
            lexical_rows: list[dict[str, Any]] = []
            active_class = ""
            active_class_indent = -1
            for line_index, line in enumerate(lines, start=1):
                stripped = line.lstrip()
                if not stripped or stripped.startswith("#"):
                    continue
                indent = len(line) - len(stripped)
                class_match = re.match(
                    r"class\s+([A-Za-z_][A-Za-z0-9_]*)\b",
                    stripped,
                )
                if class_match:
                    active_class = class_match.group(1)
                    active_class_indent = indent
                    continue
                if active_class and indent <= active_class_indent:
                    active_class = ""
                    active_class_indent = -1
                function_match = re.match(
                    r"(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(",
                    stripped,
                )
                if not function_match:
                    continue
                name = function_match.group(1)
                lexical_rows.append({
                    "path": path,
                    "symbol": (
                        f"{active_class}.{name}"
                        if active_class and indent > active_class_indent
                        else name
                    ),
                    "name": name,
                    "start": line_index,
                    "end": len(lines),
                    "indent": indent,
                    "is_test": Path(path).name.startswith("test_"),
                    "calls": set(),
                })
            for row_index, row in enumerate(lexical_rows):
                for following in lexical_rows[row_index + 1:]:
                    if int(following["indent"]) <= int(row["indent"]):
                        row["end"] = int(following["start"]) - 1
                        break
                indexed.append(row)
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                indexed.append({
                    "path": path,
                    "symbol": node.name,
                    "name": node.name,
                    "start": node.lineno,
                    "end": node.end_lineno or node.lineno,
                    "is_test": Path(path).name.startswith("test_"),
                    "calls": {
                        call.func.attr
                        if isinstance(call.func, ast.Attribute)
                        else call.func.id
                        for call in ast.walk(node)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, (ast.Attribute, ast.Name))
                    },
                })
            elif isinstance(node, ast.ClassDef):
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        indexed.append({
                            "path": path,
                            "symbol": f"{node.name}.{child.name}",
                            "name": child.name,
                            "start": child.lineno,
                            "end": child.end_lineno or child.lineno,
                            "is_test": Path(path).name.startswith("test_"),
                            "calls": {
                                call.func.attr
                                if isinstance(call.func, ast.Attribute)
                                else call.func.id
                                for call in ast.walk(child)
                                if isinstance(call, ast.Call)
                                and isinstance(call.func, (ast.Attribute, ast.Name))
                            },
                        })

    selected: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(item: dict[str, Any]) -> None:
        key = (str(item["path"]), str(item["symbol"]))
        if key not in seen and len(selected) < 4:
            seen.add(key)
            selected.append({"path": key[0], "symbol": key[1]})

    runtime_diagnostics = "Disposable generated-patch validation failed:" in diagnostics
    if not runtime_diagnostics and errors and all(any(marker in error for marker in ("Verified mandatory helper is absent from executable owner:", "Verified project helper call omits required arguments:")) for error in errors):
        precise=[];all_precise=True
        for error in errors:
            if '\n' in error or len(re.findall(r'\.py:[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:',error))!=1:
                all_precise=False;break
            matches=[item for item in indexed if error.casefold().startswith((str(item['path'])+':'+str(item['symbol'])+':').casefold())]
            if len(matches)!=1:all_precise=False;break
            precise.append(matches[0])
        if all_precise:
            for item in precise:add(item)
            return selected
    for filename, line_text in re.findall(
        r"\(([^,()]+\.py),\s*line\s+(\d+)\)",
        diagnostics,
        flags=re.IGNORECASE,
    ):
        line_number = int(line_text)
        matching = [
            item
            for item in indexed
            if Path(str(item["path"])).name.casefold()
            == Path(filename).name.casefold()
            and int(item["start"]) <= line_number <= int(item["end"])
        ]
        if matching:
            add(min(
                matching,
                key=lambda item: int(item["end"]) - int(item["start"]),
            ))
    for path_text, qualified_owner in re.findall(
        r"(?m)^([^\r\n]+?\.py):([A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*):\s+generated test ",
        diagnostics,
        flags=re.IGNORECASE,
    ):
        normalized_owner_path = path_text.replace("\\", "/").casefold()
        for item in indexed:
            if (
                str(item["symbol"]) == qualified_owner
                and str(item["path"]).replace("\\", "/").casefold().endswith(
                    normalized_owner_path
                )
            ):
                add(item)
    if (
        "generated test accesses unapproved" in diagnostics
        and selected
    ):
        return selected
    if not runtime_diagnostics:
        invalid_api_members = {
            qualified.rsplit(".", 1)[-1]
            for qualified in re.findall(
                r"(?:Imported callable members do not exist|"
                r"Imported API members do not exist):\s*"
                r"([A-Za-z_][A-Za-z0-9_.]*)",
                diagnostics,
            )
        }
        for item in indexed:
            qualified = str(item["symbol"])
            if "." in qualified and qualified in diagnostics:
                add(item)
            elif re.search(
                rf"{re.escape(str(item['path']))}:"
                rf"(?:<module>\.)?{re.escape(qualified)}\b",
                diagnostics,
                flags=re.IGNORECASE,
            ):
                add(item)
            elif invalid_api_members & set(item.get("calls") or set()):
                add(item)
            elif re.search(
                rf"\b(?:in|placeholder(?:s)?[:\s]+)\s*"
                rf"{re.escape(str(item['name']))}\b",
                diagnostics,
            ):
                add(item)
        indexed_by_name: dict[str, list[dict[str, Any]]] = {}
        for item in indexed:
            indexed_by_name.setdefault(str(item["name"]), []).append(item)
        for name, matching_items in indexed_by_name.items():
            if (
                len(matching_items) == 1
                and re.search(rf"\b{re.escape(name)}\b", diagnostics)
            ):
                add(matching_items[0])

    failure_sections = [
        section
        for error in errors
        for section in (
            re.split(
                r"(?=^={5,}\s*$|^(?:ERROR|FAIL):\s+)",
                error,
                flags=re.MULTILINE,
            )
            if runtime_diagnostics
            else [error]
        )
        if "File \"" in section
    ]
    for error in failure_sections:
        frames: list[dict[str, Any]] = []
        for path_text, line_text, _function_name in re.findall(
            r'File "([^"]+)", line (\d+), in ([A-Za-z_][A-Za-z0-9_]*)',
            error,
        ):
            normalized_frame = path_text.replace("\\", "/").lower()
            line_number = int(line_text)
            matching = [
                item
                for item in indexed
                if (
                    normalized_frame.endswith(
                        str(item["path"]).replace("\\", "/").lower()
                    )
                    or Path(normalized_frame).name.casefold()
                    == Path(str(item["path"])).name.casefold()
                )
                and int(item["start"]) <= line_number <= int(item["end"])
            ]
            if matching:
                frames.append(min(
                    matching,
                    key=lambda item: int(item["end"]) - int(item["start"]),
                ))
        production_frames = [item for item in frames if not item["is_test"]]
        if production_frames:
            add(production_frames[-1])
            if len(production_frames) > 1:
                add(production_frames[-2])
        elif frames:
            add(frames[-1])

    selected_keys = {
        (item["path"], item["symbol"])
        for item in selected
    }
    selected_test_items = [
        item
        for item in indexed
        if item["is_test"]
        and (str(item["path"]), str(item["symbol"])) in selected_keys
    ]
    exact_production: list[dict[str, Any]] = []
    for test_item in selected_test_items:
        expected_name = str(test_item["name"]).removeprefix("test_")
        called_production = [
            item
            for item in indexed
            if not item["is_test"] and item["name"] in test_item["calls"]
        ]
        for item in called_production:
            if item["name"] == expected_name:
                exact_production.append(item)
        if (
            not any(item["name"] == expected_name for item in called_production)
            and len(called_production) == 1
        ):
            exact_production.append(called_production[0])

    prioritized: list[dict[str, str]] = []
    prioritized_seen: set[tuple[str, str]] = set()
    production_targets = exact_production
    for item in production_targets + selected:
        key = (str(item["path"]), str(item["symbol"]))
        if key in prioritized_seen:
            continue
        prioritized_seen.add(key)
        prioritized.append({"path": key[0], "symbol": key[1]})
        if len(prioritized) == 4:
            break
    return prioritized


def _runtime_test_production_repair_targets(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> list[dict[str, str]]:
    """Map a failing generated test back to production methods it exercises."""

    if not any(
        str(error).startswith("Disposable generated-patch validation failed:")
        for error in errors
    ):
        return []
    diagnostics = "\n".join(errors)
    if "Disposable generated-patch validation failed:" not in diagnostics:
        return []
    failing_tests = set(re.findall(r"\b(test_[A-Za-z0-9_]+)\b", diagnostics))
    if not failing_tests:
        return []

    production_methods: dict[str, list[dict[str, str]]] = {}
    for path, _original, source in generated_files:
        if Path(path).name.startswith("test_"):
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                production_methods.setdefault(node.name, []).append({
                    "path": path,
                    "symbol": node.name,
                })
        for class_node in tree.body:
            if not isinstance(class_node, ast.ClassDef):
                continue
            for member in class_node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    production_methods.setdefault(member.name, []).append({
                        "path": path,
                        "symbol": f"{class_node.name}.{member.name}",
                    })

    exact_names = [
        test_name.removeprefix("test_")
        for test_name in failing_tests
        if test_name.removeprefix("test_") in production_methods
    ]
    traceback_names = [
        name
        for name in re.findall(
            r'File "[^"]+", line \d+, in ([A-Za-z_]\w*)', diagnostics
        )
        if name in production_methods
    ]
    preferred_names: list[str] = []
    fallback_names: list[str] = []
    method_test_counts: dict[str, int] = {}
    for path, _original, source in generated_files:
        if not Path(path).name.startswith("test_"):
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name not in failing_tests:
                continue
            methods_in_test = {
                child.func.attr if isinstance(child.func, ast.Attribute)
                else child.func.id
                for child in ast.walk(node)
                if isinstance(child, ast.Call)
                and isinstance(child.func, (ast.Attribute, ast.Name))
                and (
                    child.func.attr if isinstance(child.func, ast.Attribute)
                    else child.func.id
                ) in production_methods
            }
            semantic_method_matches = [
                method_name
                for method_name in methods_in_test
                if re.search(
                    rf"(?:^|_){re.escape(method_name)}(?:_|$)",
                    node.name.removeprefix("test_"),
                )
            ]
            named_but_uncalled_methods = [
                method_name
                for method_name in production_methods
                if method_name not in methods_in_test
                and re.search(
                    rf"(?:^|_){re.escape(method_name)}(?:_|$)",
                    node.name.removeprefix("test_"),
                )
            ]
            if len(semantic_method_matches) == 1:
                preferred_names.append(semantic_method_matches[0])
            for method_name in methods_in_test:
                method_test_counts[method_name] = (
                    method_test_counts.get(method_name, 0) + 1
                )
            for child in ast.walk(node):
                if isinstance(child, ast.With) and any(
                    isinstance(item.context_expr, ast.Call)
                    and isinstance(item.context_expr.func, ast.Attribute)
                    and item.context_expr.func.attr == "assertRaises"
                    for item in child.items
                ):
                    preferred_names.extend(
                        call.func.attr
                        for statement in child.body
                        for call in ast.walk(statement)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr in production_methods
                    )
            if not named_but_uncalled_methods:
                fallback_names.extend(
                    child.func.attr
                    for child in ast.walk(node)
                    if isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Attribute)
                    and child.func.attr in production_methods
                )

    targets: list[dict[str, str]] = []
    common_state_methods = [
        method_name
        for method_name, count in sorted(
            method_test_counts.items(),
            key=lambda item: (
                item[1],
                item[0].startswith(
                    ("add", "set", "register", "update", "append", "insert")
                ),
            ),
            reverse=True,
        )
        if count >= 2
    ]
    assertion_only = (
        "AssertionError:" in diagnostics
        and not re.search(
            r"\b(?:AttributeError|TypeError|NameError|KeyError|IndexError|"
            r"RuntimeError|FrozenInstanceError):",
            diagnostics,
        )
    )
    if assertion_only and len(failing_tests) >= 2:
        ordered_names = [
            *traceback_names,
            *common_state_methods,
            *exact_names,
            *preferred_names,
            *reversed(fallback_names),
        ]
    else:
        ordered_names = [
            *traceback_names,
            *exact_names,
            *preferred_names,
            *common_state_methods,
            *reversed(fallback_names),
        ]
    for method_name in ordered_names:
        candidates = production_methods.get(method_name) or []
        if len(candidates) != 1:
            continue
        if candidates[0] not in targets:
            targets.append(candidates[0])
        if preferred_names:
            break
    return targets


def _module_timeout_repair_targets(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> list[dict[str, str]]:
    """Return generated callables reachable from a timed-out module entry point."""

    diagnostics = "\n".join(str(error) for error in errors)
    if not re.search(r"\btimed out\b", diagnostics, flags=re.IGNORECASE):
        return []

    targets: list[dict[str, str]] = []
    for path, _original, source in generated_files:
        if Path(path).name.startswith("test_"):
            continue
        normalized_path = str(path).replace("\\", "/")
        if (
            normalized_path.casefold() not in diagnostics.replace("\\", "/").casefold()
            and Path(path).name.casefold() not in diagnostics.casefold()
        ):
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        top_level_functions = {
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        class_methods = {
            node.name: {
                member.name
                for member in node.body
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            for node in tree.body
            if isinstance(node, ast.ClassDef)
        }
        entry_statements: list[ast.stmt] = []
        for node in tree.body:
            if not isinstance(node, ast.If):
                continue
            try:
                test_source = ast.unparse(node.test)
            except Exception:
                test_source = ""
            if "__name__" in test_source and "__main__" in test_source:
                entry_statements.extend(node.body)
        if not entry_statements:
            continue

        constructed_classes: dict[str, str] = {}
        for statement in entry_statements:
            for node in ast.walk(statement):
                if (
                    isinstance(node, ast.Assign)
                    and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Name)
                    and node.value.func.id in class_methods
                ):
                    constructed_classes[node.targets[0].id] = node.value.func.id

        reachable: set[str] = set()
        for statement in entry_statements:
            for node in ast.walk(statement):
                if not isinstance(node, ast.Call):
                    continue
                if isinstance(node.func, ast.Name):
                    if node.func.id in top_level_functions:
                        reachable.add(node.func.id)
                    continue
                if not isinstance(node.func, ast.Attribute):
                    continue
                class_name = ""
                if isinstance(node.func.value, ast.Name):
                    class_name = constructed_classes.get(node.func.value.id, "")
                elif (
                    isinstance(node.func.value, ast.Call)
                    and isinstance(node.func.value.func, ast.Name)
                ):
                    class_name = node.func.value.func.id
                if (
                    class_name in class_methods
                    and node.func.attr in class_methods[class_name]
                ):
                    reachable.add(f"{class_name}.{node.func.attr}")
        targets.extend(
            {"path": path, "symbol": symbol}
            for symbol in sorted(reachable)
        )
    return targets


def _runtime_failing_test_targets(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> list[dict[str, str]]:
    """Resolve assertion failures whose deepest frame is the generated test."""

    test_names: set[str] = set()
    direct_frames: set[tuple[str, str]] = set()
    for error in errors:
        if "Disposable generated-patch validation failed:" not in str(error):
            continue
        all_frames = re.findall(
            r'File "([^"]+)", line \d+, in '
            r"([A-Za-z_][A-Za-z0-9_]*)",
            str(error),
        )
        if all_frames:
            direct_frames.add(
                (
                    Path(all_frames[-1][0]).name.casefold(),
                    all_frames[-1][1],
                )
            )
        for test_name, failure_body in re.findall(
            r"(?ms)^(?:ERROR|FAIL):\s+(test_[A-Za-z0-9_]+)[^\n]*\n"
            r"-+\n(.*?)(?=^={5,}\s*$|\Z)",
            str(error),
        ):
            frames = re.findall(
                r'File "([^"]+)", line \d+, in '
                r"([A-Za-z_][A-Za-z0-9_]*)",
                failure_body,
            )
            if frames and (
                Path(frames[-1][0]).name.startswith("test_")
                or frames[-1][1].startswith("test_")
            ):
                test_names.add(test_name)
    targets: list[dict[str, str]] = []
    for path, _original, source in generated_files:
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        path_key = Path(path).name.casefold()
        for function in [
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]:
            if (
                (path_key, function.name) in direct_frames
                and any(
                    isinstance(child, ast.Assert)
                    for child in ast.walk(function)
                )
            ):
                targets.append({
                    "path": path,
                    "symbol": function.name,
                })
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            for method in class_node.body:
                if (
                    isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and (
                        method.name in test_names
                        or (
                            (path_key, method.name) in direct_frames
                            and any(
                                isinstance(child, ast.Assert)
                                for child in ast.walk(method)
                            )
                        )
                    )
                ):
                    targets.append({
                        "path": path,
                        "symbol": f"{class_node.name}.{method.name}",
                    })
    return list({
        (target["path"], target["symbol"]): target
        for target in targets
    }.values())


def _runtime_failure_target_batches(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> list[dict[str, Any]]:
    """Map each unittest failure block to only its AST-proven repair candidates."""

    batches: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[tuple[str, str], ...]]] = set()
    for error in errors:
        if "Disposable generated-patch validation failed:" not in str(error):
            continue
        for test_name, failure_body in re.findall(
            r"(?ms)^(?:ERROR|FAIL):\s+(test_[A-Za-z0-9_]+)[^\n]*\n"
            r"-+\n(.*?)(?=^={5,}\s*$|\Z)",
            str(error),
        ):
            focused_error = (
                "Disposable generated-patch validation failed:\n"
                f"ERROR: {test_name}\n"
                "----------------------------------------------------------------------\n"
                f"{failure_body.strip()}"
            )
            targets = _callable_repair_targets(
                generated_files,
                [focused_error],
            )
            failing_test_targets: list[dict[str, str]] = []
            for path, _original, source in generated_files:
                if not Path(path).name.startswith("test_"):
                    continue
                tree = _parse_repair_source(path, source)
                if tree is None:
                    continue
                failing_test_targets.extend(
                    {
                        "path": path,
                        "symbol": f"{class_node.name}.{method.name}",
                    }
                    for class_node in tree.body
                    if isinstance(class_node, ast.ClassDef)
                    for method in class_node.body
                    if isinstance(
                        method,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and method.name == test_name
                )
            targets = list({
                (
                    str(target.get("path") or ""),
                    str(target.get("symbol") or ""),
                ): target
                for target in [*failing_test_targets, *targets]
                if str(target.get("path") or "")
                and str(target.get("symbol") or "")
            }.values())
            if not targets:
                continue
            target_key = tuple(
                (
                    str(target.get("path") or ""),
                    str(target.get("symbol") or ""),
                )
                for target in targets
            )
            key = (test_name, target_key)
            if key in seen:
                continue
            seen.add(key)
            batches.append({
                "test_name": test_name,
                "errors": [focused_error],
                "targets": targets,
            })
    return batches


def _runtime_expected_error_test_targets(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    prompt: str,
) -> list[dict[str, str]]:
    """Route requested domain errors from success-shaped tests back to fixtures."""

    diagnostics = "\n".join(errors)
    if "Disposable generated-patch validation failed:" not in diagnostics:
        return []
    failure_test_lines: dict[str, int] = {}
    failure_exception_types: dict[str, str] = {}
    for test_name, failure_body in re.findall(
        r"(?ms)^(?:ERROR|FAIL):\s+(test_[A-Za-z0-9_]+)[^\n]*\n"
        r"-+\n(.*?)(?=^={5,}\s*$|\Z)",
        diagnostics,
    ):
        exception_lines = re.findall(
            r"(?m)^([A-Za-z_]\w*(?:Error|Exception))(?::|$)",
            failure_body,
        )
        if exception_lines:
            failure_exception_types[test_name] = exception_lines[-1]
        for _path, line_number, callable_name in re.findall(
            r'File "([^"]+)", line (\d+), in '
            r"([A-Za-z_][A-Za-z0-9_]*)",
            failure_body,
        ):
            if callable_name == test_name:
                failure_test_lines[test_name] = int(line_number)
                break
    candidate_tests = set(failure_test_lines)
    if not candidate_tests:
        return []
    targets: list[dict[str, str]] = []
    for path, _original_source, source in generated_files:
        if not Path(path).name.startswith("test_"):
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            for method in [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in candidate_tests
            ]:
                exception_contexts = [
                    node
                    for node in ast.walk(method)
                    if isinstance(node, ast.With)
                    and any(
                        isinstance(item.context_expr, ast.Call)
                        and isinstance(item.context_expr.func, ast.Attribute)
                        and item.context_expr.func.attr
                        in {"assertRaises", "assertRaisesRegex", "raises"}
                        for item in node.items
                    )
                ]
                expected_exception_types = {
                    item.context_expr.args[0].id
                    for context in exception_contexts
                    for item in context.items
                    if isinstance(item.context_expr, ast.Call)
                    and item.context_expr.args
                    and isinstance(item.context_expr.args[0], ast.Name)
                }
                failure_line = failure_test_lines.get(method.name, 0)
                failure_inside_exception_context = bool(
                    failure_line
                    and any(
                        int(getattr(context, "lineno", 0))
                        <= failure_line
                        <= int(getattr(context, "end_lineno", 0))
                        for context in exception_contexts
                    )
                )
                if (
                    exception_contexts
                    and failure_line
                    and not failure_inside_exception_context
                    and failure_exception_types.get(method.name)
                    in expected_exception_types
                ):
                    from tech_connector.services.record_validation_proof_service import record_fixture_is_valid
                    values={}
                    for assignment in method.body:
                        if isinstance(assignment,ast.Assign) and len(assignment.targets)==1 and isinstance(assignment.targets[0],ast.Name):
                            try: values[assignment.targets[0].id]=ast.literal_eval(assignment.value)
                            except (ValueError,TypeError): pass
                    valid_record=False
                    requested_owner=re.search(r'\bImplement\s+(\w+)\s*\(',prompt,re.I)
                    import_aliases={alias.asname or alias.name:alias.name for node in tree.body if isinstance(node,ast.ImportFrom) for alias in node.names}
                    for call in (node for node in ast.walk(method) if isinstance(node,ast.Call) and node.args and node.lineno<=failure_line<=getattr(node,'end_lineno',node.lineno)):
                        call_name=call.func.id if isinstance(call.func,ast.Name) else call.func.attr if isinstance(call.func,ast.Attribute) else ''
                        if not requested_owner or import_aliases.get(call_name,call_name)!=requested_owner.group(1): continue
                        try: fixture=values[call.args[0].id] if isinstance(call.args[0],ast.Name) else ast.literal_eval(call.args[0])
                        except (KeyError,ValueError,TypeError): continue
                        if record_fixture_is_valid(fixture,prompt): valid_record=True
                    if valid_record:
                        continue
                    targets.append({
                        "path": path,
                        "symbol": f"{class_node.name}.{method.name}",
                    })
    return targets


def _focused_repair_quality_errors(
    errors: list[str],
) -> tuple[str, list[str]]:
    """Select one quality category per repair cycle without hiding failures."""

    def host_runtime_import_diagnostic(error: str) -> bool:
        lowered = str(error or "").lower()
        mentions_host = bool(
            re.search(r"\b(?:unreal|maya|cmds|bpy|pyfbsdk)\b", lowered)
        )
        import_shaped = any(
            marker in lowered
            for marker in (
                "host-module access",
                "host-local",
                "could not be resolved",
                "undefined name",
                "undefined names",
                "missing import",
                "new import",
            )
        )
        return mentions_host and import_shaped

    categories = (
        ("syntax", ("syntax", "did not parse", "parse and compile", "compile:")),
        (
            "imports",
            (
                "new import",
                "missing import",
                "could not be resolved",
                "undefined name",
                "undefined names",
                "unresolved",
                "does not expose",
            ),
        ),
        (
            "api",
            (
                "api call",
                "api path",
                "runtime api",
                "patch targets do not resolve",
                "requested runtime",
                "create_asset",
                "authoritative unreal call signature",
                "host runtime calls lack",
            ),
        ),
        (
            "construction_and_wiring",
            (
                ".connect(",
                "signal handler",
                "widget constructor",
                "not reachable from __init__",
                "not importing a qt-compatible symbol surface",
            ),
        ),
        (
            "dead_code",
            (
                "never read",
                "dead code",
                "unused",
                "not consumed",
            ),
        ),
        (
            "production_contract",
            (
                "requested renamed identifiers remain",
                "requested removed identifiers remain",
                "executable implementation is unchanged",
                "approved behavior requirements",
            ),
        ),
        (
            "behavioral_coverage",
            (
                "behavioral proof",
                "test methods",
                "fixture variables",
                "stronger behavioral",
            ),
        ),
        (
            "runtime",
            (
                "disposable generated-patch validation failed",
                "traceback",
                "assertionerror",
            ),
        ),
    )
    for category, markers in categories:
        focused = [
            error
            for error in errors
            if any(marker in str(error).lower() for marker in markers)
            and not (
                category == "imports"
                and host_runtime_import_diagnostic(error)
            )
        ]
        if focused:
            if category == "imports":
                focused.extend(
                    error
                    for error in errors
                    if host_runtime_import_diagnostic(error)
                    and error not in focused
                )
            return category, focused
    host_diagnostics = [
        error for error in errors if host_runtime_import_diagnostic(error)
    ]
    if host_diagnostics:
        return "api", host_diagnostics
    return "other", list(errors)


def _compact_validation_error_summary(errors: list[str]) -> str:
    """Return bounded repair evidence suitable for live workflow status."""

    summaries: list[str] = []
    for error in errors:
        text = str(error or "").strip()
        if not text:
            continue
        if "Disposable generated-patch validation failed:" in text:
            failure_blocks = re.findall(
                r"(?:ERROR|FAIL): ([^\n]+)\n-+\n(.*?)(?="
                r"\n=+\n(?:ERROR|FAIL): |\n-+\nRan |\Z)",
                text,
                flags=re.DOTALL,
            )
            for test_case, failure_body in failure_blocks:
                body_lines = failure_body.splitlines()
                exception_index = next(
                    (
                        index
                        for index in range(len(body_lines) - 1, -1, -1)
                        if re.match(
                            r"^(?:AssertionError|AttributeError|TypeError|ValueError|"
                            r"RuntimeError|FileNotFoundError|FrozenInstanceError|"
                            r"[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception))\s*:",
                            body_lines[index].strip(),
                        )
                    ),
                    -1,
                )
                if exception_index >= 0:
                    evidence_lines = [
                        line.strip()
                        for line in body_lines[
                            exception_index:min(len(body_lines), exception_index + 6)
                        ]
                        if line.strip()
                    ]
                    exception_evidence = " / ".join(evidence_lines)
                else:
                    exception_evidence = "runtime assertion failed"
                summary = f"{test_case.strip()}: {exception_evidence}"
                if summary not in summaries:
                    summaries.append(summary)
                if len(summaries) == 4:
                    break
        else:
            summary = text.splitlines()[0]
            if summary not in summaries:
                summaries.append(summary)
        if len(summaries) == 4:
            break
    return " | ".join(summary[:700] for summary in summaries)


def _callable_failure_evidence(
    errors: list[str],
    symbol: str,
) -> list[str]:
    """Return only validation evidence attributable to one callable owner."""

    owner = str(symbol or "")
    callable_name = owner.rsplit(".", 1)[-1]
    eligible = [str(value) for value in errors if str(value).strip()
                and not _contract_error_is_owned_by_other_callable(str(value), owner)]
    exact_owned = [
        str(value)
        for value in eligible
        if str(value).strip()
        and (
            f"[owner:{owner}]" in str(value)
            or f"[owner:{callable_name}]" in str(value)
            or owner in str(value)
            or re.search(
                rf"\b{re.escape(callable_name)}\b",
                str(value),
            )
        )
    ]
    return exact_owned or eligible


def _contract_error_is_owned_by_other_callable(
    error: str,
    target_symbol: str,
) -> bool:
    """Return whether a contract error explicitly names a different callable."""

    owners = set(re.findall(
        r"(?:\[owner:|\.py:)([A-Za-z_][A-Za-z0-9_.]*)(?::|\])",
        str(error or ""),
    ))
    if not owners:
        return False
    target = str(target_symbol or "")
    target_name = target.rsplit(".", 1)[-1]
    return all(
        owner not in {target, target_name}
        for owner in owners
    )


def _behavioral_owner_repair_targets(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    objective: str,
) -> list[dict[str, str]]:
    """Resolve only explicit validator-owned behavioral repair targets."""

    del objective
    owner_rows: list[tuple[str, set[str]]] = []
    for error in errors:
        matching_paths = {
            path
            for path, _original, _source in generated_files
            if path in error or Path(path).name in error
        }
        owner_rows.extend(
            (marker, matching_paths)
            for marker in re.findall(
                r"\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]",
                error,
            )
        )
    if not owner_rows:
        return []
    module_scoped = any("[scope:module]" in error for error in errors)
    targets: list[dict[str, str]] = []
    for path, _original, source in generated_files:
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        for marker, marker_paths in owner_rows:
            if marker_paths and path not in marker_paths:
                continue
            parts = marker.split(".", 1)
            if len(parts) == 1:
                if any(
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == marker
                    for node in tree.body
                ):
                    targets.append({"path": path, "symbol": marker})
                if not module_scoped:
                    for node in tree.body:
                        if not isinstance(node, ast.ClassDef):
                            continue
                        if any(
                            isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                            and child.name == marker
                            for child in node.body
                        ):
                            targets.append({
                                "path": path,
                                "symbol": f"{node.name}.{marker}",
                            })
                continue
            class_name, callable_name = parts
            if any(
                isinstance(node, ast.ClassDef)
                and node.name == class_name
                and any(
                    isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and child.name == callable_name
                    for child in node.body
                )
                for node in tree.body
            ):
                targets.append({"path": path, "symbol": marker})
    return list({
        (target["path"], target["symbol"]): target
        for target in targets
    }.values())


def _build_behavioral_owner_resolution_stage(
    generated_files: list[tuple[str, str, str]],
    candidates: list[dict[str, str]],
    errors: list[str],
    objective: str,
) -> ProjectEditPromptStage:
    rows: list[dict[str, str]] = []
    source_by_path = {
        path: source for path, _original, source in generated_files
    }
    for index, candidate in enumerate(candidates, start=1):
        path = str(candidate.get("path") or "")
        symbol = str(candidate.get("symbol") or "")
        source = source_by_path.get(path, "")
        signature = ""
        callable_source = ""
        try:
            tree = ast.parse(source, filename=path)
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                owner = next(
                    (
                        parent.name
                        for parent in tree.body
                        if isinstance(parent, ast.ClassDef) and node in parent.body
                    ),
                    "",
                )
                qualified = f"{owner}.{node.name}" if owner else node.name
                if qualified == symbol:
                    callable_source = ast.unparse(node)
                    signature = (
                        ("async " if isinstance(node, ast.AsyncFunctionDef) else "")
                        + f"def {node.name}({ast.unparse(node.args)})"
                    )
                    break
        except SyntaxError:
            pass
        rows.append({
            "candidate_id": f"C{index}",
            "path": path,
            "symbol": symbol,
            "signature": signature,
            "source": callable_source,
        })
    return ProjectEditPromptStage(
        key="behavioral_owner_resolution",
        label="Resolving ambiguous repair owner",
        system_prompt=(
            "Select the single repair owner best supported by the supplied failure "
            "evidence. Return JSON only. candidate_id must be one supplied ID; never "
            "invent a path or symbol."
        ),
        user_prompt=(
            "Original objective:\n"
            + objective
            + "\n\nValidation evidence:\n- "
            + "\n- ".join(errors)
            + "\n\nAST-proven candidates:\n"
            + json.dumps(rows, indent=2)
        ),
        model_tier="local_code",
        num_ctx=3072,
        num_predict=220,
        timeout=45,
        no_progress_seconds=20,
        prefer_coder=True,
        coder_preference="fast",
        response_format={
            "type": "object",
            "properties": {
                "candidate_id": {"type": "string"},
                "evidence": {"type": "string"},
            },
            "required": ["candidate_id", "evidence"],
            "additionalProperties": False,
        },
        metadata={"candidates": rows, "disable_thinking": True},
    )


def _parse_behavioral_owner_resolution(
    response: str,
    candidates: list[dict[str, str]],
) -> dict[str, str] | None:
    try:
        payload = json.loads(str(response or ""))
    except (TypeError, ValueError):
        return None
    candidate_id = str(payload.get("candidate_id") or "")
    if not re.fullmatch(r"C[1-9][0-9]*", candidate_id):
        return None
    index = int(candidate_id[1:]) - 1
    if index < 0 or index >= len(candidates):
        return None
    return dict(candidates[index])
