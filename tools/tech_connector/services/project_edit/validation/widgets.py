"""Inspect Qt widgets, handlers, launch behavior, and their Python bindings."""
from __future__ import annotations

import ast
import builtins
import importlib.util
import re

from tech_connector.services.project_edit.validation.requirements import _UI_WIDGET_IDENTIFIER_STOPWORDS


def _infer_ui_widget_requirements(question: str) -> list[tuple[str, str]]:
    """Infer explicit widget names and rough control kinds from prompt phrasing."""

    lowered = str(question or "").lower()
    qt_type_names = {
        name.casefold()
        for name in re.findall(r"\bQ[A-Z][A-Za-z0-9_]*\b", str(question or ""))
    }
    widget_requirements: dict[str, str] = {}

    noun_to_kind = (
        ("text box", "text"),
        ("text field", "text"),
        ("textbox", "text"),
        ("input box", "text"),
        ("input", "text"),
        ("line edit", "text"),
        ("dropdown", "combo"),
        ("combo box", "combo"),
        ("combobox", "combo"),
        ("spinner", "spin"),
        ("spin box", "spin"),
        ("spinbox", "spin"),
        ("button", "button"),
        ("progress bar", "progress"),
        ("progress", "progress"),
    )

    for noun, kind in noun_to_kind:
        noun_pattern = re.escape(noun)
        for expr in (
            rf"\b{noun_pattern}\b[^\\n]*?\b(?:for|named|called)\b[^\\n]*?`?([a-z_][a-z0-9_]*)`?",
            rf"`?([a-z_][a-z0-9_]*)`?[^\\n]*?\b(?:for|named|called)\b[^\\n]*?\b{noun_pattern}\b",
        ):
            for match in re.finditer(expr, lowered, flags=re.IGNORECASE):
                name = match.group(1).strip("`_") if match.groups() else ""
                if not name:
                    continue
                normalized_name = name.strip("`").strip("'\"")
                if (
                    re.fullmatch(r"[a-z_][a-z0-9_]*", normalized_name)
                    and normalized_name.lower() not in _UI_WIDGET_IDENTIFIER_STOPWORDS
                ):
                    widget_requirements.setdefault(normalized_name, kind)

    # Heuristic fallbacks from explicit widget-like identifiers.
    for name in re.findall(r"\b[a-z_][a-z0-9_]*\b", lowered):
        if re.search(
            r"(?:_btn$|button$|_combo$|_spin(?:ner|box)$|_input$|_label$|"
            r"_text(?:_input|_box)?$|_progress(?:_?bar)?$|_bar$)",
            name,
        ):
            kind = "button" if "_btn" in name or "button" in name else (
                "combo" if "_combo" in name else (
                    "spin" if "_spin" in name else (
                        "text" if "_text" in name or "_input" in name else (
                            "label" if "_label" in name else "progress"
                        )
                    )
                )
            )
            if (
                name not in _UI_WIDGET_IDENTIFIER_STOPWORDS
                and name not in qt_type_names
            ):
                widget_requirements.setdefault(name, kind)

    ordered = sorted(widget_requirements.items(), key=lambda item: (item[0], item[1]))
    return ordered


def _qt_widget_import_coverage(imported_modules: set[str], imported_names: set[str]) -> bool:
    """
    Determine whether generated imports provide a plausible Qt/PySide/PyQt surface.

    This intentionally checks for:
    - Known Qt/PySide/PyQt-style module names.
    - Uppercase QWidget-style constructor symbols (QLineEdit, QDialog, etc.).
    """

    qt_module_markers = (
        "qt",
        "pyside",
        "pyqt",
        "qtpy",
        "shiboken",
    )
    if any(
        any(marker in module for marker in qt_module_markers)
        for module in imported_modules
    ):
        return True
    return any(
        bool(re.match(r"^Q[A-Z][A-Za-z0-9_]*$", name))
        for name in imported_names
    )


def _expected_widget_accessor(widget_name: str, kind_hint: str | None = None) -> str | None:
    """Return the most likely value accessor for a widget kind/name."""

    lowered = widget_name.lower()
    if kind_hint == "spin" or "_spin" in lowered:
        return "value"
    if kind_hint == "combo":
        return "currentText"
    if kind_hint == "text":
        return "text"
    return None


def _widget_expected_constructors(kind_hint: str) -> set[str]:
    """Return likely Qt constructor classes for a widget-kind hint."""

    if kind_hint == "button":
        return {"QPushButton"}
    if kind_hint == "combo":
        return {"QComboBox"}
    if kind_hint == "spin":
        return {"QSpinBox", "QDoubleSpinBox"}
    if kind_hint == "text":
        return {"QLineEdit", "QTextEdit", "QPlainTextEdit"}
    if kind_hint == "progress":
        return {"QProgressBar", "ListProgressBar"}
    return set()


def _widget_ctor_base_name(ctor_name: str | None) -> str:
    if not ctor_name:
        return ""
    return str(ctor_name).rsplit(".", 1)[-1]


def _widget_ctor_is_imported(ctor_name: str, imported_names: set[str], top_level_names: set[str]) -> bool:
    base = _widget_ctor_base_name(ctor_name)
    return (
        ctor_name in imported_names
        or base in imported_names
        or ctor_name in top_level_names
        or base in top_level_names
        or (("." in ctor_name) and ctor_name.split(".", 1)[0] in imported_names)
    )


def _callable_signature_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return ast.unparse(func)
    return None


def _extract_self_chain_attr(expr: ast.AST) -> str | None:
    """Extract the attribute name immediately following ``self`` in an attribute chain."""

    attrs: list[str] = []
    current = expr
    while isinstance(current, ast.Attribute):
        attrs.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name) and current.id == "self" and attrs:
        return attrs[-1]
    return None


def _is_placeholder_callable(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for child in node.body:
        if (
            isinstance(child, ast.Expr)
            and isinstance(child.value, ast.Constant)
            and isinstance(child.value.value, str)
        ):
            continue
        if isinstance(child, ast.Pass):
            continue
        if (
            isinstance(child, ast.Expr)
            and isinstance(child.value, ast.Constant)
            and child.value.value is Ellipsis
        ):
            continue
        if isinstance(child, ast.Return) and child.value is None:
            continue
        return False
    return True


def _infer_signal_handler_requirements(question: str) -> set[str]:
    lowered = str(question or "").lower()
    if not lowered:
        return set()
    required: set[str] = set()
    patterns = (
        r"\b(?:connect|bind|wire)\b[^\n]{0,200}?\b(?:to|with)\b[^\n]{0,120}?`?(?:self\.)?([a-z_][a-z0-9_]*)`?(?:\(\))?(?:\b|$)",
        r"\b([a-z_][a-z0-9_]*)`?\s*\.\s*connect\(\s*self\.([a-z_][a-z0-9_]*)`?(?:\(\))?\s*\)",
        r"\bconnect\(\s*self\.([a-z_][a-z0-9_]*)`?(?:\(\))?\s*\)",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, lowered, flags=re.IGNORECASE):
            for group in match.groups():
                if not group:
                    continue
                name = group.strip("`'\" ")
                if re.fullmatch(r"[a-z_][a-z0-9_]*", name):
                    required.add(name)
    return required


def _is_placeholder_class(node: ast.ClassDef) -> bool:
    for child in node.body:
        if (
            isinstance(child, ast.Expr)
            and isinstance(child.value, ast.Constant)
            and isinstance(child.value.value, str)
        ):
            continue
        if isinstance(child, ast.Pass):
            continue
        if (
            isinstance(child, ast.Expr)
            and isinstance(child.value, ast.Constant)
            and child.value.value is Ellipsis
        ):
            continue
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if _is_placeholder_callable(child):
                continue
        else:
            return False
    return True


def _imported_name_bindings(tree: ast.AST) -> set[str]:
    """Collect all symbols imported into module namespace."""

    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[-1])
        elif isinstance(node, ast.ImportFrom):
            if any(alias.name == "*" for alias in node.names):
                names.add("*")
            for alias in node.names:
                if alias.name != "*":
                    names.add(alias.asname or alias.name)
    return names


def _method_uses_widget_access(node: ast.AST, widget_name: str, accessor: str | None = None) -> bool:
    """Check whether a method accesses a widget (optionally through a specific accessor)."""

    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        if not isinstance(func, ast.Attribute):
            continue
        if (
            isinstance(func.value, ast.Attribute)
            and isinstance(func.value.value, ast.Name)
            and func.value.value.id == "self"
            and func.value.attr == widget_name
        ):
            if accessor is None:
                return True
            if func.attr == accessor:
                return True
    return False


def _method_updates_widget(node: ast.AST, widget_name: str) -> bool:
    """Return whether a handler writes observable state to a widget."""

    update_methods = {
        "addItem",
        "addItems",
        "clear",
        "display",
        "insertItem",
        "setChecked",
        "setCurrentIndex",
        "setCurrentText",
        "setEnabled",
        "setIcon",
        "setPalette",
        "setPixmap",
        "setPlainText",
        "setProperty",
        "setStyleSheet",
        "setText",
        "setValue",
        "setVisible",
    }
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr in update_methods
            and isinstance(func.value, ast.Attribute)
            and isinstance(func.value.value, ast.Name)
            and func.value.value.id == "self"
            and func.value.attr == widget_name
        ):
            return True
    return False


def _unresolved_module_scope_names(tree: ast.Module) -> list[str]:
    """Return undefined names evaluated at module or class construction time."""

    available = set(dir(builtins)) | {
        "__builtins__", "__cached__", "__doc__", "__file__",
        "__loader__", "__name__", "__package__", "__spec__",
    }
    parent_by_node = {
        id(child): parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }

    def inside_callable(node: ast.AST) -> bool:
        current = parent_by_node.get(id(node))
        while current is not None and not isinstance(current, ast.Module):
            if isinstance(
                current,
                (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda),
            ):
                return True
            current = parent_by_node.get(id(current))
        return False

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            available.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            available.update(
                alias.asname or alias.name.split(".", 1)[0]
                for alias in node.names
            )
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            available.update(
                child.id
                for target in targets
                for child in ast.walk(target)
                if isinstance(child, ast.Name)
            )
    available.update(
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name)
        and isinstance(node.ctx, (ast.Store, ast.Del))
        and not inside_callable(node)
    )
    available.update(
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ExceptHandler)
        and node.name
        and not inside_callable(node)
    )
    unresolved: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name) or not isinstance(node.ctx, ast.Load):
            continue
        if not inside_callable(node) and node.id not in available:
            unresolved.add(node.id)
    return sorted(unresolved)


def _imported_modules(tree: ast.AST) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
                modules.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module:
                modules.add(module)
                modules.add(module.split(".", 1)[0])
    return modules


def _node_parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parent: dict[ast.AST, ast.AST] = {}
    for parent_node in ast.walk(tree):
        for child in ast.iter_child_nodes(parent_node):
            parent[child] = parent_node
    return parent


def _import_targets_module(node: ast.AST, module: str) -> bool:
    normalized = module.lower()
    if isinstance(node, ast.Import):
        return any(
            alias.name.lower() == normalized or alias.name.lower().startswith(f"{normalized}.")
            or alias.name.split(".", 1)[0].lower() == normalized
            for alias in node.names
        )
    if isinstance(node, ast.ImportFrom):
        if not node.module:
            return False
        candidate = node.module.lower()
        return candidate == normalized or candidate.startswith(f"{normalized}.") or candidate.split(".", 1)[0] == normalized
    return False


def _has_top_level_import_for_module(tree: ast.AST, module: str) -> bool:
    """Detect module-level import statements for a given module."""

    normalized = module.lower()
    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if _import_targets_module(node, normalized):
                return True
    return False


def _is_importerror_handler(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name):
        return handler.type.id == "ImportError"
    if isinstance(handler.type, ast.Tuple):
        return any(
            isinstance(item, ast.Name) and item.id == "ImportError"
            for item in handler.type.elts
        )
    return False


def _is_sys_modules(expr: ast.AST) -> bool:
    return (
        isinstance(expr, ast.Attribute)
        and isinstance(expr.value, ast.Name)
        and expr.value.id == "sys"
        and expr.attr == "modules"
    )


def _is_module_module_guard(test: ast.AST, module: str) -> bool:
    for node in ast.walk(test):
        if not isinstance(node, ast.Compare):
            continue
        if not any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops):
            continue
        left = node.left
        comparators = node.comparators or ()
        for comparator in comparators:
            if isinstance(left, ast.Constant) and isinstance(left.value, str) and left.value == module and _is_sys_modules(comparator):
                return True
            if _is_sys_modules(left) and isinstance(comparator, ast.Constant) and isinstance(comparator.value, str) and comparator.value == module:
                return True
    return False


def _has_optional_import_guard(tree: ast.AST, module: str) -> bool:
    """Accept try/except ImportError imports and sys.modules gating patterns."""

    parent = _node_parent_map(tree)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if not _import_targets_module(node, module):
            continue
        parent_node = parent.get(node)
        if isinstance(parent_node, ast.Try):
            if any(_is_importerror_handler(handler) for handler in parent_node.handlers):
                return True
        if isinstance(parent_node, ast.If):
            if _is_module_module_guard(parent_node.test, module):
                return True
    return False


def _has_launch_show_call(node: ast.stmt) -> bool:
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "show"
            and isinstance(func.value, (ast.Name, ast.Attribute))
        ):
            return True
    return False


def _is_dunder_main_guard(test: ast.AST) -> bool:
    if not isinstance(test, ast.Compare) or len(test.ops) != 1:
        return False
    if not isinstance(test.ops[0], ast.Eq):
        return False
    if len(test.comparators) != 1:
        return False
    left = test.left
    right = test.comparators[0]
    return (
        (
            isinstance(left, ast.Name)
            and left.id == "__name__"
            and isinstance(right, ast.Constant)
            and right.value == "__main__"
        )
        or (
            isinstance(right, ast.Name)
            and right.id == "__name__"
            and isinstance(left, ast.Constant)
            and left.value == "__main__"
        )
    )


def _has_main_window_entrypoint(tree: ast.AST) -> bool:
    local_functions = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for node in tree.body:
        if not isinstance(node, ast.If):
            continue
        if not _is_dunder_main_guard(node.test):
            continue
        for child in node.body:
            if _has_launch_show_call(child):
                return True
            for call in ast.walk(child):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id in local_functions
                    and _has_launch_show_call(local_functions[call.func.id])
                ):
                    return True
    return False


def _has_widget_class_surface(tree: ast.AST, inferred_widget_requirements: list[tuple[str, str]]) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        class_name = node.name.lower()
        if any(token in class_name for token in ("dialog", "widget", "window")):
            return True
        for base in node.bases:
            base_name: str | None = None
            if isinstance(base, ast.Name):
                base_name = base.id.lower()
            elif isinstance(base, ast.Attribute):
                base_name = base.attr.lower()
            if base_name is not None and any(
                token in base_name for token in (
                    "dialog",
                    "widget",
                    "window",
                    "qdialog",
                    "qwidget",
                    "qmainwindow",
                )
            ):
                return True
    return bool(inferred_widget_requirements)


def _iter_signal_connects(tree: ast.AST) -> tuple[
    dict[str, list[str]],
    list[str],
    dict[str, set[str]],
    dict[str, set[str]],
    dict[str, set[str]],
    dict[str, set[str]],
    dict[str, set[str]],
    dict[str, set[str]],
    dict[str, dict[str, ast.FunctionDef]],
    dict[str, list[tuple[str, str | None]]],
    dict[str, dict[str, str]],
]:
    """Collect signal wiring locations and method/call details per class."""

    parent = _node_parent_map(tree)

    module_level: list[str] = []
    class_connects: dict[str, list[str]] = {}
    class_connected_self_handlers: dict[str, set[str]] = {}
    class_connecting_methods: dict[str, set[str]] = {}
    class_widget_defs: dict[str, set[str]] = {}
    class_method_nodes: dict[str, dict[str, ast.FunctionDef]] = {}
    class_signal_targets: dict[str, list[tuple[str, str | None]]] = {}
    class_widget_ctors: dict[str, dict[str, str]] = {}
    init_calls: dict[str, set[str]] = {}
    class_methods_by_class: dict[str, set[str]] = {}
    class_method_calls: dict[str, dict[str, set[str]]] = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            class_name = node.name
            class_methods_by_class[class_name] = {
                child.name
                for child in node.body
                if isinstance(child, ast.FunctionDef)
            }
            class_method_nodes[class_name] = {}
            class_method_calls[class_name] = {}
            class_widget_defs.setdefault(class_name, set())
            class_signal_targets.setdefault(class_name, [])
            class_widget_ctors.setdefault(class_name, {})
            for child in node.body:
                if isinstance(child, ast.FunctionDef):
                    self_calls = {
                        call.func.attr
                        for call in ast.walk(child)
                        if (
                            isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and isinstance(call.func.value, ast.Name)
                            and call.func.value.id == "self"
                            and isinstance(call.func.attr, str)
                        )
                    }
                    class_method_calls[class_name][child.name] = self_calls
                    class_method_nodes[class_name][child.name] = child
                    if child.name == "__init__":
                        init_calls[class_name] = self_calls
                    for stmt in ast.walk(child):
                        if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                            continue
                        if isinstance(stmt, ast.Assign):
                            targets = list(stmt.targets)
                        else:
                            targets = [stmt.target]
                        value = stmt.value
                        for target in targets:
                            if (
                                isinstance(target, ast.Attribute)
                                and isinstance(target.value, ast.Name)
                                and target.value.id == "self"
                                and isinstance(target.attr, str)
                            ):
                                class_widget_defs[class_name].add(target.attr)
                                if isinstance(value, ast.Call):
                                    call_func = _callable_signature_name(value)
                                    if call_func is not None:
                                        class_widget_ctors[class_name][target.attr] = call_func

    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "connect"
        ):
            continue

        containing_function: ast.AST | None = None
        containing_class: ast.AST | None = None
        cursor = node
        while cursor in parent:
            cursor = parent[cursor]
            if isinstance(cursor, (ast.FunctionDef, ast.AsyncFunctionDef)) and containing_function is None:
                containing_function = cursor
            if isinstance(cursor, ast.ClassDef):
                containing_class = cursor
                break

        if containing_class is None:
            module_level.append(ast.unparse(node).strip())
            continue
        if not isinstance(containing_function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        class_name = getattr(containing_class, "name", "")
        function_name = getattr(containing_function, "name", "")
        class_connects.setdefault(class_name, [])
        class_connected_self_handlers.setdefault(class_name, set())
        class_connecting_methods.setdefault(class_name, set())
        class_signal_targets.setdefault(class_name, [])
        class_connects[class_name].append(function_name or "<unknown>")

        if node.args:
            arg0 = node.args[0]
            if (
                isinstance(arg0, ast.Attribute)
                and isinstance(arg0.value, ast.Name)
                and arg0.value.id == "self"
            ):
                class_connected_self_handlers[class_name].add(arg0.attr)
                handler_name = arg0.attr
                if function_name and node.func:
                    target_widget = _extract_self_chain_attr(node.func.value)
                    class_signal_targets[class_name].append((target_widget or "", handler_name))
            elif function_name and node.func:
                target_widget = _extract_self_chain_attr(node.func.value)
                if target_widget:
                    class_signal_targets[class_name].append((target_widget, None))
        if function_name and function_name != "__init__":
            class_connecting_methods[class_name].add(function_name)

    return (
        class_connects,
        module_level,
        class_connected_self_handlers,
        class_connecting_methods,
        init_calls,
        class_methods_by_class,
        class_method_calls,
        class_widget_defs,
        class_method_nodes,
        class_signal_targets,
        class_widget_ctors,
    )


def _has_factory_argument_call(tree: ast.AST) -> bool:
    verified_factory_names = {
        target.id
        for assignment in ast.walk(tree)
        if isinstance(assignment, (ast.Assign, ast.AnnAssign))
        for target in (
            assignment.targets
            if isinstance(assignment, ast.Assign)
            else [assignment.target]
        )
        if isinstance(target, ast.Name)
        and isinstance(assignment.value, ast.Call)
        and "factory" in ast.unparse(assignment.value.func).lower()
    }

    def is_factory_expression(expression: ast.AST) -> bool:
        if isinstance(expression, ast.Constant) and expression.value is None:
            return False
        if isinstance(expression, ast.Call):
            return "factory" in ast.unparse(expression.func).lower()
        if isinstance(expression, ast.Name):
            return expression.id in verified_factory_names
        return False

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "create_asset"
        ):
            if any(
                isinstance(keyword, ast.keyword)
                and keyword.arg == "factory"
                and is_factory_expression(keyword.value)
                for keyword in node.keywords
            ):
                return True
            if len(node.args) < 4:
                continue
            factory_arg = node.args[3]
            if is_factory_expression(factory_arg):
                return True
    return False


def _verified_installed_qt_symbol(name: str) -> bool:
    """Return whether an unresolved name is owned by an installed Qt module."""

    if not str(name).startswith("Q") and name != "Qt":
        return False
    for binding in ("PySide6", "PyQt6", "PyQt5", "PySide2"):
        try:
            if importlib.util.find_spec(binding) is None:
                continue
        except (ImportError, ModuleNotFoundError, ValueError):
            continue
        for suffix in ("QtCore", "QtGui", "QtWidgets", "QtTest"):
            try:
                module = importlib.import_module(f"{binding}.{suffix}")
            except (ImportError, ModuleNotFoundError):
                continue
            if hasattr(module, name):
                return True
    return False
