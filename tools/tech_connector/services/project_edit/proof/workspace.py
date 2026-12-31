"""Run focused test commands against disposable copies of a proposed patch."""
from __future__ import annotations

import ast
import importlib.util
import os
import re
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.planning.manifest import _is_test_path
from tech_connector.services.project_edit.validation.hosts import _HOST_RUNTIME_MODULES


def _disposable_test_commands(test_paths: list[str]) -> list[list[str]]:
    """Run generated proof modules together while preserving ordinary test scope."""

    groups: dict[str, list[str]] = {}
    for value in test_paths:
        path = Path(value)
        groups.setdefault(path.parent.as_posix() or ".", []).append(path.name)
    commands: list[list[str]] = []
    for directory, names in groups.items():
        if (
            Path(directory).name == "__tech_connector_validation__"
            and len(names) > 1
            and all(name.startswith("test_requirement_contract_")
                    and name.endswith(".py") for name in names)
        ):
            commands.append([
                "python", "-m", "unittest", "discover", "-s", directory,
                "-p", "test_requirement_contract_*.py",
            ])
        else:
            commands.extend(
                ["python", "-m", "unittest", "discover", "-s", directory,
                 "-p", name]
                for name in names
            )
    return commands


def _validate_candidate_changes_in_disposable_workspace(
    changes: list[dict[str, Any]],
    *,
    project_root: str | None,
    request_prompt: str = "",
    allowed_external_paths: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Run the complete generated patch and focused tests outside the real project."""

    if not project_root:
        return [{
            "ok": False,
            "path": "",
            "check": "disposable_workspace",
            "command": "candidate:disposable_workspace",
            "message": "A project root is required for disposable generated-patch validation.",
        }]

    root = Path(project_root).resolve()
    allowed_external = {
        str(Path(path).resolve()).casefold()
        for path in (allowed_external_paths or set())
    }
    patch_files: list[dict[str, str]] = []
    copy_paths: list[str] = []
    python_paths: list[str] = []
    test_paths: list[str] = []
    qt_smoke_targets: list[tuple[str, str]] = []
    verification_targets: list[tuple[str, str]] = []
    requested_verification_symbols = set(re.findall(
        r"\b(?:add|define|implement|include|provide|expose)\s+"
        r"(?:an?\s+|the\s+)?"
        r"([a-z_][A-Za-z0-9_]*)\s*\([^)]*\)"
        r"[^.!?\n]{0,180}\b(?:asserts?|prov(?:e[sd]?|ing)|verif(?:y|ies)|"
        r"validates?|self[- ]test|fake\s+"
        r"(?:clock|client|host|service))\b",
        request_prompt,
        flags=re.IGNORECASE,
    ))
    unavailable_host_roots: set[str] = set()
    dependency_source_roots = list(dict.fromkeys(
        Path(value).resolve()
        for value in (
            root,
            Path(__file__).resolve().parents[4],
            Path(str(os.environ.get("TOOLSROOT") or "")).resolve()
            if str(os.environ.get("TOOLSROOT") or "").strip()
            else None,
        )
        if value is not None
    ))
    inspected_dependency_modules: set[str] = set()

    def inspect_dependency_host_imports(module_name: str) -> None:
        """Collect unavailable host roots from one exact local dependency module."""

        normalized_module = str(module_name or "").strip(".")
        if (
            not normalized_module
            or normalized_module in inspected_dependency_modules
        ):
            return
        inspected_dependency_modules.add(normalized_module)
        relative_module = Path(*normalized_module.split("."))
        dependency_source = next(
            (
                candidate
                for source_root in dependency_source_roots
                for candidate in (
                    source_root / relative_module.with_suffix(".py"),
                    source_root / relative_module / "__init__.py",
                )
                if candidate.is_file()
            ),
            None,
        )
        if dependency_source is None:
            return
        try:
            dependency_tree = ast.parse(
                dependency_source.read_text(encoding="utf-8"),
                filename=str(dependency_source),
            )
        except (OSError, UnicodeError, SyntaxError):
            return
        imported_modules = [
            alias.name
            for node in dependency_tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        ]
        imported_modules.extend(
            str(node.module or "")
            for node in dependency_tree.body
            if isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module
        )
        for imported_module in imported_modules:
            imported_root = imported_module.split(".", 1)[0]
            if imported_root in _HOST_RUNTIME_MODULES:
                try:
                    host_available = (
                        importlib.util.find_spec(imported_root) is not None
                    )
                except (ImportError, ModuleNotFoundError, ValueError):
                    host_available = False
                if not host_available:
                    unavailable_host_roots.add(imported_root)

    for item in changes:
        path = Path(str(item.get("path") or "")).resolve()
        try:
            relative = path.relative_to(root)
        except ValueError:
            if str(path).casefold() not in allowed_external:
                return [{
                    "ok": False,
                    "path": str(path),
                    "check": "disposable_workspace",
                    "command": "candidate:disposable_workspace",
                    "message": (
                        "Generated patch path is outside the disposable project "
                        f"root: {path}"
                    ),
                }]
            relative = Path("__tech_connector_validation__") / path.name
        relative_text = relative.as_posix()
        patch_files.append({"path": relative_text, "content": str(item.get("after") or "")})
        if path.suffix.lower() == ".py":
            try:
                candidate_tree = ast.parse(
                    str(item.get("after") or ""),
                    filename=str(path),
                )
            except SyntaxError:
                candidate_tree = None
            if candidate_tree is not None:
                verification_targets.extend(
                    (relative_text, node.name)
                    for node in candidate_tree.body
                    if isinstance(
                        node,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and node.name in requested_verification_symbols
                    and any(
                        isinstance(child, ast.Assert)
                        for child in ast.walk(node)
                    )
                )
                qt_imported = any(
                    (
                        isinstance(node, ast.Import)
                        and any(
                            alias.name.startswith(("PySide", "PyQt"))
                            for alias in node.names
                        )
                    )
                    or (
                        isinstance(node, ast.ImportFrom)
                        and str(node.module or "").startswith(("PySide", "PyQt"))
                    )
                    for node in candidate_tree.body
                )
                if qt_imported:
                    for class_node in candidate_tree.body:
                        if not isinstance(class_node, ast.ClassDef):
                            continue
                        base_names = {
                            ast.unparse(base).rsplit(".", 1)[-1]
                            for base in class_node.bases
                        }
                        if base_names & {
                            "QDialog",
                            "QMainWindow",
                            "QWidget",
                        }:
                            qt_smoke_targets.append(
                                (relative_text, class_node.name)
                            )
                            break
                imported_roots = {
                    alias.name.split(".", 1)[0]
                    for node in ast.walk(candidate_tree)
                    if isinstance(node, ast.Import)
                    for alias in node.names
                }
                imported_roots.update(
                    str(node.module or "").split(".", 1)[0]
                    for node in ast.walk(candidate_tree)
                    if isinstance(node, ast.ImportFrom)
                    and node.level == 0
                    and node.module
                )
                imported_modules = {
                    alias.name
                    for node in ast.walk(candidate_tree)
                    if isinstance(node, ast.Import)
                    for alias in node.names
                }
                imported_modules.update(
                    str(node.module or "")
                    for node in ast.walk(candidate_tree)
                    if isinstance(node, ast.ImportFrom)
                    and node.level == 0
                    and node.module
                )
                for imported_module in sorted(imported_modules):
                    inspect_dependency_host_imports(imported_module)
                for imported_root in sorted(imported_roots):
                    dependency_path = root / imported_root
                    dependency_file = root / f"{imported_root}.py"
                    if (
                        dependency_path.exists() or dependency_file.exists()
                    ) and imported_root not in copy_paths:
                        copy_paths.append(imported_root)
                        if dependency_path.is_dir() and not (dependency_path / "__init__.py").exists():
                            # A disposable namespace package can lose to a regular
                            # package of the same name on the inherited PYTHONPATH.
                            # Pin this copied project root as the import target.
                            patch_files.append({
                                "path": f"{imported_root}/__init__.py",
                                "content": "",
                            })
                    if imported_root in _HOST_RUNTIME_MODULES:
                        try:
                            host_available = (
                                importlib.util.find_spec(imported_root) is not None
                            )
                        except (ImportError, ModuleNotFoundError, ValueError):
                            host_available = False
                        if not host_available:
                            unavailable_host_roots.add(imported_root)
        if path.suffix.lower() == ".py":
            python_paths.append(relative_text)
            # Only the path *inside* the project can identify a test. A user
            # workspace may itself live beneath a parent named "tests".
            if _is_test_path(relative):
                test_paths.append(relative_text)

    for host_root in sorted(unavailable_host_roots):
        if "." in host_root:
            continue
        if host_root == "maya":
            patch_files.extend([
                {
                    "path": "maya/__init__.py",
                    "content": '"""Disposable Maya package stub."""\n',
                },
                {
                    "path": "maya/cmds.py",
                    "content": (
                        '"""Disposable dynamic maya.cmds stub."""\n'
                        "from unittest.mock import MagicMock\n\n"
                        "def __getattr__(name):\n"
                        "    value = MagicMock(name=name)\n"
                        "    globals()[name] = value\n"
                        "    return value\n"
                    ),
                },
            ])
            continue
        patch_files.append({
            "path": f"{host_root}.py",
            "content": (
                '"""Disposable dynamic host API stub for focused tests."""\n'
                "from unittest.mock import MagicMock\n\n"
                "def __getattr__(name):\n"
                "    value = MagicMock(name=name)\n"
                "    globals()[name] = value\n"
                "    return value\n"
            ),
        })

    commands: list[list[str]] = []
    if python_paths:
        commands.append(["python", "-m", "py_compile", *python_paths])
    commands.extend(_disposable_test_commands(test_paths))
    for verification_path, verification_symbol in verification_targets:
        commands.append([
            "python",
            "-c",
            (
                "import importlib.util, sys; "
                "spec=importlib.util.spec_from_file_location("
                "'generated_verification', sys.argv[1]); "
                "module=importlib.util.module_from_spec(spec); "
                "sys.modules[spec.name]=module; "
                "spec.loader.exec_module(module); "
                "getattr(module, sys.argv[2])()"
            ),
            verification_path,
            verification_symbol,
        ])
    explicit_single_file_scope = bool(
        re.search(
            r"\b(?:exactly|only)\s+(?:one|1)\s+"
            r"(?:new\s+)?(?:[A-Za-z0-9_+-]+\s+){0,3}files?\b"
            r"|\bno\s+(?:other|extra|additional)\s+files?\b"
            r"|\bdo\s+not\s+(?:add|create|generate|write)\s+(?:any\s+)?"
            r"(?:other|extra|additional)\s+files?\b",
            request_prompt,
            flags=re.IGNORECASE,
        )
    )
    if explicit_single_file_scope and not test_paths and len(python_paths) == 1:
        if qt_smoke_targets:
            smoke_path, smoke_class = qt_smoke_targets[0]
            requested_buttons = list(dict.fromkeys(
                re.findall(
                    r"\b([a-z_][A-Za-z0-9_]*(?:_btn|_button))\b",
                    request_prompt,
                )
            ))
            commands.append([
                "python",
                "-c",
                (
                    "import importlib.util, os, sys; "
                    "os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen'); "
                    "from PySide6.QtWidgets import QApplication, QPushButton; "
                    "spec=importlib.util.spec_from_file_location('generated_ui', sys.argv[1]); "
                    "module=importlib.util.module_from_spec(spec); "
                    "spec.loader.exec_module(module); "
                    "app=QApplication.instance() or QApplication([]); "
                    "widget=getattr(module, sys.argv[2])(); "
                    "assert widget is not None; "
                    "buttons=[getattr(widget, name) for name in sys.argv[3:] "
                    "if hasattr(widget, name)]; "
                    "assert all(isinstance(button, QPushButton) for button in buttons); "
                    "[button.click() for button in buttons]; app.processEvents(); "
                    "widget.close(); app.processEvents()"
                ),
                smoke_path,
                smoke_class,
                *requested_buttons,
            ])
        else:
            commands.append(["python", python_paths[0]])

    from tech_connector.services.code_operation_service import validate_patch_in_temp_workspace

    validation = validate_patch_in_temp_workspace(
        source_root=root,
        patch_files=patch_files,
        validation_commands=commands,
        copy_paths=copy_paths,
        additional_python_paths=list(dict.fromkeys(
            value
            for value in (
                str(Path(__file__).resolve().parents[4]),
                str(os.environ.get("TOOLSROOT") or "").strip(),
            )
            if value
        )),
        timeout_seconds=8,
        keep_workspace=False,
    )
    results: list[dict[str, Any]] = []
    for command_result in validation.get("commands") or []:
        command = [str(value) for value in command_result.get("command") or []]
        output = "\n".join(
            part.strip()
            for part in (
                str(command_result.get("stdout") or ""),
                str(command_result.get("stderr") or ""),
            )
            if part.strip()
        )
        is_unittest = len(command) >= 3 and command[1:3] == ["-m", "unittest"]
        from tech_connector.services.native_proof_command_service import MeasuredRun
        run = command_result.get("test_run")
        ok = command_result.get("exit_code") == 0 and (
            not is_unittest or isinstance(run, MeasuredRun) and run["ok"] is True)
        if ok and is_unittest:
            ran_tests = run["passed"]
            message = f"Disposable focused behavior tests passed ({ran_tests} test{'s' if ran_tests != 1 else ''})."
        elif ok:
            message = "Disposable generated patch parses and compiles."
        else:
            detail = output[-10000:] or str(
                command_result.get("error")
                or (
                    f"Process exited with code {command_result.get('exit_code')} and no output. "
                    "For Qt tests that construct a QWidget, create or reuse QApplication before "
                    "constructing the widget and use a headless Qt platform."
                    if is_unittest
                    else f"Process exited with code {command_result.get('exit_code')} and no output."
                )
            )
            message = "Disposable generated-patch validation failed: " + detail
        results.append({
            "ok": ok,
            "path": "",
            "check": "disposable_unittest" if is_unittest else "disposable_compile",
            "command": " ".join(command),
            "message": message,
            **({"test_run": run.bind(changes)} if isinstance(run, MeasuredRun) else {}),
        })
    if results and not validation.get("ok") and all(row["ok"] for row in results):
        results.append({"ok": False, "path": "", "check": "disposable_workspace",
                        "command": "candidate:disposable_workspace",
                        "message": "Disposable patch verification failed. " +
                                   " ".join(map(str, validation.get("errors") or []))})
    if not results:
        results.append({
            "ok": False,
            "path": "",
            "check": "disposable_workspace",
            "command": "candidate:disposable_workspace",
            "message": "Disposable generated-patch validation did not execute any commands.",
        })
    return results
