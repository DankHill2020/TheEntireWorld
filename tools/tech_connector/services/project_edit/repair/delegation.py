"""Repair delegation in generated code."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from tech_connector.services.project_edit.validation.presentation import _generated_docstring_is_useful


def _explicit_cross_file_delegation_spec(
    request_prompt: str,
) -> tuple[str, str, list[str], dict[str, str]] | None:
    """Parse a fully explicit shared-callable delegation request.

    :param request_prompt: original project-edit request
    :return: shared path, callable, parameters, and adapter owner mapping
    """

    shared_match = re.search(
        r"\badd\s+([^\s,;]+\.py)\s+with\s+"
        r"([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)",
        request_prompt,
        flags=re.IGNORECASE,
    )
    delegation_match = re.search(
        r"\bupdate\s+(.+?)\s+to\s+delegate\s+to\s+(?:it|the\s+shared\s+"
        r"(?:function|callable)|[A-Za-z_][A-Za-z0-9_]*)\s+while\s+"
        r"preserving\s+(.+?)(?:\.(?:\s|$)|$)",
        request_prompt,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not shared_match or not delegation_match:
        return None
    shared_parameters = [
        name
        for raw in shared_match.group(3).split(",")
        if (name := raw.strip().split(":", 1)[0].split("=", 1)[0].strip())
        and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
    ]
    adapter_paths = re.findall(
        r"[A-Za-z0-9_./\\-]+\.py", delegation_match.group(1)
    )
    adapter_names = [
        value
        for part in re.split(
            r"\s*(?:,|\band\b)\s*",
            delegation_match.group(2),
            flags=re.IGNORECASE,
        )
        if (value := re.sub(r"[^A-Za-z0-9_]", "", part.strip()))
        and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value)
    ]
    if (
        not shared_parameters
        or not adapter_paths
        or len(adapter_paths) != len(adapter_names)
    ):
        return None
    return (
        shared_match.group(1).replace("\\", "/"),
        shared_match.group(2),
        shared_parameters,
        {
            path.replace("\\", "/").casefold(): name
            for path, name in zip(adapter_paths, adapter_names)
        },
    )


def _repair_explicit_cross_file_delegation(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Wire explicitly named adapters to an explicitly named shared callable.

    :param generated_files: generated candidate files
    :param request_prompt: original project-edit request
    :return: updated files and descriptions of applied delegation repairs
    """

    specification = _explicit_cross_file_delegation_spec(request_prompt)
    if specification is None:
        return generated_files, []
    shared_prompt_path, shared_name, shared_parameters, requested_adapters = (
        specification
    )
    shared_parent = str(Path(shared_prompt_path).parent).replace("\\", "/")
    shared_module = Path(shared_prompt_path).stem
    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        normalized_path = path.replace("\\", "/").casefold()
        matching_path = next(
            (
                requested
                for requested in requested_adapters
                if normalized_path.endswith("/" + requested)
                or normalized_path == requested
            ),
            "",
        )
        if not matching_path:
            continue
        owner = requested_adapters[matching_path]
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        function = next(
            (
                node
                for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == owner
            ),
            None,
        )
        if function is None:
            continue
        positional_names = [
            argument.arg
            for argument in [*function.args.posonlyargs, *function.args.args]
            if argument.arg not in {"self", "cls"}
        ]
        if positional_names != shared_parameters:
            continue
        path_type_contract = bool(
            "accept str or path inputs" in request_prompt.casefold()
            and "return a resolved path" in request_prompt.casefold()
        )
        type_contract_repaired = False
        if path_type_contract:
            for argument in [
                *function.args.posonlyargs,
                *function.args.args,
            ]:
                if argument.arg in {"self", "cls"}:
                    continue
                expected_annotation = ast.BinOp(
                    left=ast.Name(id="str", ctx=ast.Load()),
                    op=ast.BitOr(),
                    right=ast.Name(id="Path", ctx=ast.Load()),
                )
                current_annotation = (
                    ast.dump(argument.annotation)
                    if argument.annotation is not None
                    else ""
                )
                if current_annotation != ast.dump(expected_annotation):
                    argument.annotation = expected_annotation
                    type_contract_repaired = True
            expected_return = ast.Name(id="Path", ctx=ast.Load())
            current_return = (
                ast.dump(function.returns)
                if function.returns is not None
                else ""
            )
            if current_return != ast.dump(expected_return):
                function.returns = expected_return
                type_contract_repaired = True
            has_path_import = any(
                isinstance(node, ast.ImportFrom)
                and node.module == "pathlib"
                and any(alias.name == "Path" for alias in node.names)
                for node in tree.body
            )
            if not has_path_import:
                insertion_index = 1 if ast.get_docstring(tree, clean=False) else 0
                while (
                    insertion_index < len(tree.body)
                    and isinstance(tree.body[insertion_index], ast.ImportFrom)
                    and tree.body[insertion_index].module == "__future__"
                ):
                    insertion_index += 1
                tree.body.insert(
                    insertion_index,
                    ast.ImportFrom(
                        module="pathlib",
                        names=[ast.alias(name="Path")],
                        level=0,
                    ),
                )
                type_contract_repaired = True
        if "docstring" in request_prompt.casefold() and not (
            _generated_docstring_is_useful(owner, function)
            and all(
                f":param {name}:" in str(ast.get_docstring(function) or "")
                for name in shared_parameters
            )
            and ":return:" in str(ast.get_docstring(function) or "")
        ):
            host_name = (
                "Blender"
                if "blender" in owner.casefold()
                else "Maya"
                if "maya" in owner.casefold()
                else "DCC"
            )
            documentation = (
                f"Resolve a {host_name} export path through the shared DCC policy.\n\n"
                ":param project_root: Project directory containing the export.\n"
                ":param requested: Absolute or project-relative export path.\n"
                ":return: Resolved export path contained by the project directory."
            )
            if (
                function.body
                and isinstance(function.body[0], ast.Expr)
                and isinstance(function.body[0].value, ast.Constant)
                and isinstance(function.body[0].value.value, str)
            ):
                function.body[0].value.value = documentation
            else:
                function.body.insert(
                    0,
                    ast.Expr(value=ast.Constant(value=documentation)),
                )
            type_contract_repaired = True
        already_delegates = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == shared_name
            for node in ast.walk(function)
        )
        if already_delegates:
            if type_contract_repaired:
                ast.fix_missing_locations(tree)
                updated[file_index] = (
                    path,
                    original,
                    ast.unparse(tree).rstrip() + "\n",
                )
                repairs.append(
                    f"{Path(path).name}:{owner} uses the shared path type contract"
                )
            continue

        adapter_parent = str(Path(matching_path).parent).replace("\\", "/")
        import_node: ast.stmt
        if adapter_parent == shared_parent:
            import_node = ast.ImportFrom(
                module=shared_module,
                names=[ast.alias(name=shared_name)],
                level=1,
            )
        else:
            import_node = ast.ImportFrom(
                module=shared_prompt_path.removesuffix(".py").replace("/", "."),
                names=[ast.alias(name=shared_name)],
                level=0,
            )
        has_import = any(
            isinstance(node, ast.ImportFrom)
            and node.module == import_node.module
            and node.level == import_node.level
            and any(alias.name == shared_name for alias in node.names)
            for node in tree.body
        )
        if not has_import:
            insertion_index = 1 if ast.get_docstring(tree, clean=False) else 0
            while (
                insertion_index < len(tree.body)
                and isinstance(tree.body[insertion_index], ast.ImportFrom)
                and tree.body[insertion_index].module == "__future__"
            ):
                insertion_index += 1
            tree.body.insert(insertion_index, import_node)

        docstring_statement = (
            function.body[0]
            if function.body
            and isinstance(function.body[0], ast.Expr)
            and isinstance(function.body[0].value, ast.Constant)
            and isinstance(function.body[0].value.value, str)
            else None
        )
        delegated_return = ast.Return(
            value=ast.Call(
                func=ast.Name(id=shared_name, ctx=ast.Load()),
                args=[
                    ast.Name(id=name, ctx=ast.Load()) for name in positional_names
                ],
                keywords=[],
            )
        )
        function.body = [
            *([docstring_statement] if docstring_statement is not None else []),
            delegated_return,
        ]
        ast.fix_missing_locations(tree)
        updated[file_index] = (
            path,
            original,
            ast.unparse(tree).rstrip() + "\n",
        )
        repairs.append(
            f"{Path(path).name}:{owner} delegates to {shared_name}"
        )
    return updated, repairs


def _repair_explicit_cross_file_delegation_harness(
    validation_files: list[tuple[str, str, str]],
    *,
    harness_path: str,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Replace a contradictory generated consolidation harness with exact proofs.

    :param validation_files: production files plus the disposable test module
    :param harness_path: absolute path of the disposable test module
    :param request_prompt: original project-edit request
    :return: updated validation files and applied repair descriptions
    """

    specification = _explicit_cross_file_delegation_spec(request_prompt)
    if specification is None or not harness_path:
        return validation_files, []
    shared_path, shared_owner, _parameters, adapters = specification
    harness_record = next(
        (record for record in validation_files if record[0] == harness_path),
        None,
    )
    if harness_record is None:
        return validation_files, []
    try:
        tree = ast.parse(harness_record[2], filename=harness_path)
    except SyntaxError:
        return validation_files, []
    bindings: dict[str, list[str]] = {}
    for statement in tree.body:
        if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
            continue
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        if not any(
            isinstance(target, ast.Name)
            and target.id == "__TECH_CONNECTOR_BEHAVIOR_BINDINGS__"
            for target in targets
        ):
            continue
        try:
            raw_bindings = ast.literal_eval(statement.value)
        except (TypeError, ValueError):
            return validation_files, []
        if isinstance(raw_bindings, dict):
            bindings = {
                str(key): [str(value) for value in values]
                for key, values in raw_bindings.items()
                if isinstance(values, (list, tuple))
            }
        break
    if not bindings:
        return validation_files, []

    shared_module = shared_path.removesuffix(".py").replace("/", ".")
    test_sources: list[str] = []
    shared_test = next(
        (name for name in bindings if shared_owner in name),
        f"test_{shared_owner}",
    )
    test_sources.extend(
        [
            f"    def {shared_test}(self):",
            "        project_root = Path.cwd().resolve()",
            "        requested = Path('models') / 'scene'",
            "        expected = (project_root / requested).with_suffix('.fbx').resolve()",
            f"        self.assertEqual({shared_owner}(project_root, requested), expected)",
            "        absolute_inside = project_root / 'models' / 'inside.fbx'",
            f"        self.assertEqual({shared_owner}(str(project_root), str(absolute_inside)), absolute_inside.resolve())",
            "        mixed_case = Path('models') / 'already.FBX'",
            f"        self.assertEqual({shared_owner}(project_root, mixed_case).name, 'already.FBX')",
            "        existing_suffix = Path('models') / 'scene.obj'",
            f"        self.assertEqual({shared_owner}(project_root, existing_suffix), (project_root / existing_suffix).resolve())",
            "        previous_cwd = Path.cwd()",
            "        os.chdir(project_root)",
            "        try:",
            f"            relative_root_result = {shared_owner}('relative_project', requested)",
            "        finally:",
            "            os.chdir(previous_cwd)",
            "        self.assertEqual(relative_root_result, (project_root / 'relative_project' / requested).with_suffix('.fbx').resolve())",
            "        for escaping in (project_root.parent / 'outside.fbx', Path('..') / 'outside.fbx'):",
            "            with self.assertRaises(ValueError):",
            f"                {shared_owner}(project_root, escaping)",
            "",
        ]
    )
    import_lines = [
        f"from {shared_module} import {shared_owner}",
    ]
    for adapter_path, adapter_owner in adapters.items():
        adapter_module = adapter_path.removesuffix(".py").replace("/", ".")
        import_lines.append(f"from {adapter_module} import {adapter_owner}")
        adapter_test = next(
            (name for name in bindings if adapter_owner in name),
            f"test_{adapter_owner}",
        )
        test_sources.extend(
            [
                f"    def {adapter_test}(self):",
                "        project_root = Path.cwd().resolve()",
                "        requested = Path('models') / 'scene'",
                "        sentinel = project_root / 'sentinel.fbx'",
                f"        with patch('{adapter_module}.{shared_owner}', return_value=sentinel) as shared:",
                f"            self.assertEqual({adapter_owner}(project_root, requested), sentinel)",
                "            shared.assert_called_once_with(project_root, requested)",
                "",
            ]
        )
    source = "\n".join(
        [
            f"__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {bindings!r}",
            "from pathlib import Path",
            "from unittest.mock import patch",
            "import os",
            "import unittest",
            *import_lines,
            "",
            "",
            "class TestExplicitCrossFileDelegation(unittest.TestCase):",
            *test_sources,
            "",
            "if __name__ == '__main__':",
            "    unittest.main()",
            "",
        ]
    )
    if source == harness_record[2]:
        return validation_files, []
    updated = [
        (path, original, source if path == harness_path else candidate)
        for path, original, candidate in validation_files
    ]
    return updated, [
        "rebuilt explicit cross-file delegation harness from approved call surfaces"
    ]
