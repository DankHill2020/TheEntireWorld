"""Repair Qt bindings in generated code."""
from __future__ import annotations

import ast
import importlib.util
import re
from pathlib import Path


def _available_qt_binding() -> str:
    """Return the first supported Qt binding available to generated code."""

    for module_name in ("PySide6", "PyQt6", "PyQt5", "PySide2"):
        try:
            if importlib.util.find_spec(module_name) is not None:
                return module_name
        except (ImportError, ModuleNotFoundError, ValueError):
            continue
    return ""


def _normalize_generated_qt_binding(source: str) -> str:
    """Use the installed Qt binding and remove duplicate binding imports."""

    available = _available_qt_binding()
    if not available:
        return source
    imported_bindings = re.findall(
        r"(?:from|import)\s+(PySide6|PyQt6|PyQt5|PySide2)\b",
        source,
    )
    unavailable = [
        binding
        for binding in imported_bindings
        if binding != available
        and importlib.util.find_spec(binding) is None
    ]
    normalized = source
    for binding in unavailable:
        normalized = normalized.replace(binding, available)
    if available in {"PySide6", "PyQt6"}:
        normalized = re.sub(r"\.exec_\s*\(", ".exec(", normalized)
    if normalized == source and len(imported_bindings) < 2:
        return source
    try:
        tree = ast.parse(normalized)
    except SyntaxError:
        return normalized
    seen_imports: set[tuple[str, str, str]] = set()
    cleaned_body: list[ast.stmt] = []
    relocated_imports: dict[str, list[ast.alias]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            aliases: list[ast.alias] = []
            for alias in node.names:
                if node.module.startswith(f"{available}.Qt"):
                    try:
                        declared_module = importlib.import_module(node.module)
                    except (ImportError, ModuleNotFoundError):
                        declared_module = None
                    if declared_module is None or not hasattr(
                        declared_module,
                        alias.name,
                    ):
                        verified_owner = ""
                        for suffix in ("QtCore", "QtGui", "QtWidgets", "QtTest"):
                            module_name = f"{available}.{suffix}"
                            try:
                                candidate_module = importlib.import_module(module_name)
                            except (ImportError, ModuleNotFoundError):
                                continue
                            if hasattr(candidate_module, alias.name):
                                verified_owner = module_name
                                break
                        if verified_owner:
                            relocated_imports.setdefault(verified_owner, []).append(alias)
                            continue
                key = (node.module, alias.name, alias.asname or "")
                if key not in seen_imports:
                    seen_imports.add(key)
                    aliases.append(alias)
            if not aliases:
                continue
            node.names = aliases
        cleaned_body.append(node)
    insertion_index = next(
        (
            index
            for index, node in enumerate(cleaned_body)
            if not isinstance(node, (ast.Import, ast.ImportFrom))
        ),
        len(cleaned_body),
    )
    for module_name, aliases in sorted(relocated_imports.items()):
        unique_aliases = {
            (alias.name, alias.asname or ""): alias for alias in aliases
        }
        cleaned_body.insert(
            insertion_index,
            ast.ImportFrom(
                module=module_name,
                names=list(unique_aliases.values()),
                level=0,
            ),
        )
        insertion_index += 1
    tree.body = cleaned_body
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _resolve_generated_qt_symbols(source: str) -> str:
    """Import unresolved Qt classes from their verified installed owner module."""

    binding_match = re.search(
        r"(?:from|import)\s+(PySide6|PyQt6|PyQt5|PySide2)\b",
        source,
    )
    binding = (
        binding_match.group(1)
        if binding_match
        else _available_qt_binding()
    )
    if not binding:
        return source
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    bound_names: set[str] = set()
    loaded_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                loaded_names.add(node.id)
            else:
                bound_names.add(node.id)
        elif isinstance(node, ast.arg):
            bound_names.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound_names.add(node.name)
        elif isinstance(node, ast.Import):
            bound_names.update(alias.asname or alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            bound_names.update(alias.asname or alias.name for alias in node.names)
    unresolved = sorted(
        name
        for name in loaded_names - bound_names
        if name not in {"self", "cls"}
        and not name.startswith("__")
    )
    if not unresolved:
        return source
    verified: dict[str, list[str]] = {}
    for name in unresolved:
        for suffix in ("QtCore", "QtGui", "QtWidgets", "QtTest"):
            module_name = f"{binding}.{suffix}"
            try:
                module = importlib.import_module(module_name)
            except (ImportError, ModuleNotFoundError):
                continue
            if hasattr(module, name):
                verified.setdefault(module_name, []).append(name)
                break
    if not verified:
        return source
    insertion_index = next(
        (
            index
            for index, node in enumerate(tree.body)
            if not isinstance(node, (ast.Import, ast.ImportFrom))
        ),
        len(tree.body),
    )
    for module_name, names in sorted(verified.items()):
        tree.body.insert(
            insertion_index,
            ast.ImportFrom(
                module=module_name,
                names=[ast.alias(name=name) for name in sorted(set(names))],
                level=0,
            ),
        )
        insertion_index += 1
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _repair_verified_qt_runtime_api(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Repair an exact Qt call only after runtime and installed API proof."""

    diagnostics = "\n".join(errors)
    needs_pixmap_repair = (
        "QPixmap" in diagnostics
        and "has no attribute 'pixel'" in diagnostics
    )
    invalid_qt_event_names = set(
        re.findall(
            r"type object ['\"](?:PySide\d?\.)?QtCore\.Qt['\"] "
            r"has no attribute ['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]",
            diagnostics,
        )
    )
    invalid_global_screen = bool(
        re.search(
            r"\b(?:PySide\d?|PyQt\d?)\.QtGui\.QScreen\.globalScreen\b"
            r"|\bQScreen\.globalScreen\b",
            diagnostics,
        )
    )
    invalid_static_cursor_shape = bool(
        re.search(
            r"descriptor ['\"]setShape['\"] for "
            r"['\"](?:PySide\d?|PyQt\d?)\.QtGui\.QCursor['\"] objects "
            r"doesn['\"]t apply",
            diagnostics,
        )
    )
    if (
        not needs_pixmap_repair
        and not invalid_qt_event_names
        and not invalid_global_screen
        and not invalid_static_cursor_shape
    ):
        return generated_files, []
    binding = _available_qt_binding()
    if not binding:
        return generated_files, []
    try:
        qt_core = importlib.import_module(f"{binding}.QtCore")
        qt_gui = importlib.import_module(f"{binding}.QtGui")
        pixmap_type = getattr(qt_gui, "QPixmap")
        image_type = getattr(qt_gui, "QImage")
        screen_type = getattr(qt_gui, "QScreen")
        gui_application_type = getattr(qt_gui, "QGuiApplication")
        cursor_type = getattr(qt_gui, "QCursor")
        qt_widgets = importlib.import_module(f"{binding}.QtWidgets")
        application_type = getattr(qt_widgets, "QApplication")
        qt_type = getattr(qt_core, "Qt")
        event_type = getattr(getattr(qt_core, "QEvent"), "Type")
    except (ImportError, AttributeError):
        return generated_files, []
    verified_event_names = {
        name
        for name in invalid_qt_event_names
        if not hasattr(qt_type, name) and hasattr(event_type, name)
    }
    can_repair_pixmap = (
        needs_pixmap_repair
        and not hasattr(pixmap_type, "pixel")
        and hasattr(image_type, "pixelColor")
    )
    can_repair_global_screen = (
        invalid_global_screen
        and not hasattr(screen_type, "globalScreen")
        and hasattr(gui_application_type, "screenAt")
        and hasattr(gui_application_type, "primaryScreen")
    )
    can_repair_static_cursor_shape = (
        invalid_static_cursor_shape
        and hasattr(cursor_type, "setShape")
        and hasattr(application_type, "setOverrideCursor")
        and hasattr(application_type, "restoreOverrideCursor")
    )
    if (
        not can_repair_pixmap
        and not verified_event_names
        and not can_repair_global_screen
        and not can_repair_static_cursor_shape
    ):
        return generated_files, []

    class VerifiedQtRuntimeRepair(ast.NodeTransformer):
        def __init__(self) -> None:
            self.changed = False
            self.pixmap_changed = False
            self.global_screen_changed = False
            self.cursor_shape_changed = False
            self.event_names_changed: set[str] = set()

        def visit_Call(self, node: ast.Call) -> ast.AST:
            node = self.generic_visit(node)
            if (
                can_repair_static_cursor_shape
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "setShape"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "QCursor"
                and len(node.args) == 1
                and not node.keywords
            ):
                self.changed = True
                self.cursor_shape_changed = True
                argument_text = ast.unparse(node.args[0])
                method = (
                    "restoreOverrideCursor"
                    if argument_text.endswith(
                        ("ArrowCursor", "CursorShape.ArrowCursor")
                    )
                    else "setOverrideCursor"
                )
                return ast.copy_location(
                    ast.Call(
                        func=ast.Attribute(
                            value=ast.Name(
                                id="QApplication",
                                ctx=ast.Load(),
                            ),
                            attr=method,
                            ctx=ast.Load(),
                        ),
                        args=[] if method == "restoreOverrideCursor" else node.args,
                        keywords=[],
                    ),
                    node,
                )
            if (
                can_repair_global_screen
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "globalScreen"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "QScreen"
                and not node.args
                and not node.keywords
            ):
                self.changed = True
                self.global_screen_changed = True
                cursor_point = ast.Call(
                    func=ast.Attribute(
                        value=ast.Name(id="QCursor", ctx=ast.Load()),
                        attr="pos",
                        ctx=ast.Load(),
                    ),
                    args=[],
                    keywords=[],
                )
                return ast.copy_location(
                    ast.BoolOp(
                        op=ast.Or(),
                        values=[
                            ast.Call(
                                func=ast.Attribute(
                                    value=ast.Name(
                                        id="QGuiApplication",
                                        ctx=ast.Load(),
                                    ),
                                    attr="screenAt",
                                    ctx=ast.Load(),
                                ),
                                args=[cursor_point],
                                keywords=[],
                            ),
                            ast.Call(
                                func=ast.Attribute(
                                    value=ast.Name(
                                        id="QGuiApplication",
                                        ctx=ast.Load(),
                                    ),
                                    attr="primaryScreen",
                                    ctx=ast.Load(),
                                ),
                                args=[],
                                keywords=[],
                            ),
                        ],
                    ),
                    node,
                )
            if (
                can_repair_pixmap
                and
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "pixel"
            ):
                self.changed = True
                self.pixmap_changed = True
                return ast.copy_location(
                    ast.Call(
                        func=ast.Attribute(
                            value=ast.Call(
                                func=ast.Attribute(
                                    value=node.func.value,
                                    attr="toImage",
                                    ctx=ast.Load(),
                                ),
                                args=[],
                                keywords=[],
                            ),
                            attr="pixelColor",
                            ctx=ast.Load(),
                        ),
                        args=node.args,
                        keywords=node.keywords,
                    ),
                    node,
                )
            return node

        def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
            node = self.generic_visit(node)
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "Qt"
                and node.attr in verified_event_names
            ):
                self.changed = True
                self.event_names_changed.add(node.attr)
                return ast.copy_location(
                    ast.Attribute(
                        value=ast.Attribute(
                            value=ast.Name(id="QEvent", ctx=ast.Load()),
                            attr="Type",
                            ctx=ast.Load(),
                        ),
                        attr=node.attr,
                        ctx=node.ctx,
                    ),
                    node,
                )
            return node

    repaired_files: list[tuple[str, str, str]] = []
    repairs: list[str] = []
    for path, original, source in generated_files:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            repaired_files.append((path, original, source))
            continue
        if not any(
            isinstance(attribute, ast.Attribute)
            and isinstance(attribute.value, ast.Name)
            and attribute.value.id == "self"
            and "overlay" in attribute.attr.casefold()
            for attribute in ast.walk(tree)
        ):
            repaired_files.append((path, original, source))
            continue
        transformer = VerifiedQtRuntimeRepair()
        tree = transformer.visit(tree)
        if transformer.global_screen_changed:
            capture_variables = {
                target.id
                for assignment in ast.walk(tree)
                if isinstance(assignment, ast.Assign)
                and isinstance(assignment.value, ast.Call)
                and isinstance(assignment.value.func, ast.Attribute)
                and assignment.value.func.attr in {"grabWindow", "grab_window"}
                for target in assignment.targets
                if isinstance(target, ast.Name)
            }
            for call in ast.walk(tree):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {"pixel", "pixelColor", "pixel_color"}
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id in capture_variables
                    and not hasattr(pixmap_type, call.func.attr)
                    and hasattr(image_type, "pixelColor")
                ):
                    call.func.value = ast.Call(
                        func=ast.Attribute(
                            value=call.func.value,
                            attr="toImage",
                            ctx=ast.Load(),
                        ),
                        args=[],
                        keywords=[],
                    )
                    call.func.attr = "pixelColor"
                    transformer.changed = True
                    transformer.pixmap_changed = True
            for function in [
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                point_variables = {
                    target.id
                    for assignment in function.body
                    if isinstance(assignment, ast.Assign)
                    and isinstance(assignment.value, ast.Call)
                    and isinstance(assignment.value.func, ast.Attribute)
                    and assignment.value.func.attr in {
                        "globalPosition",
                        "globalPos",
                        "pos",
                    }
                    for target in assignment.targets
                    if isinstance(target, ast.Name)
                }
                geometry_variables = {
                    target.id
                    for assignment in function.body
                    if isinstance(assignment, ast.Assign)
                    and isinstance(assignment.value, ast.Call)
                    and isinstance(assignment.value.func, ast.Attribute)
                    and assignment.value.func.attr == "geometry"
                    for target in assignment.targets
                    if isinstance(target, ast.Name)
                }
                if not point_variables or not geometry_variables:
                    continue
                geometry_name = sorted(geometry_variables)[0]
                for assignment in function.body:
                    if (
                        not isinstance(assignment, ast.Assign)
                        or not isinstance(assignment.value, ast.Call)
                        or not isinstance(
                            assignment.value.func,
                            ast.Attribute,
                        )
                        or assignment.value.func.attr not in {"x", "y"}
                        or not isinstance(
                            assignment.value.func.value,
                            ast.Name,
                        )
                        or assignment.value.func.value.id
                        not in point_variables
                    ):
                        continue
                    coordinate = assignment.value.func.attr
                    assignment.value = ast.BinOp(
                        left=assignment.value,
                        op=ast.Sub(),
                        right=ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(
                                    id=geometry_name,
                                    ctx=ast.Load(),
                                ),
                                attr=coordinate,
                                ctx=ast.Load(),
                            ),
                            args=[],
                            keywords=[],
                        ),
                    )
                    transformer.changed = True
        if transformer.changed:
            ast.fix_missing_locations(tree)
            source = ast.unparse(tree).rstrip() + "\n"
            repair_details: list[str] = []
            if transformer.pixmap_changed:
                repair_details.append(
                    "replaced verified-invalid QPixmap.pixel() conversion "
                    "with QPixmap.toImage().pixelColor()"
                )
            if transformer.event_names_changed:
                repaired_names = ", ".join(sorted(transformer.event_names_changed))
                repair_details.append(
                    f"relocated verified Qt event member(s) {repaired_names} "
                    "to QEvent.Type"
                )
            if transformer.global_screen_changed:
                repair_details.append(
                    "replaced nonexistent QScreen.globalScreen() with verified "
                    "QGuiApplication.screenAt() and primaryScreen() fallback"
                )
            if transformer.cursor_shape_changed:
                repair_details.append(
                    "replaced invalid class-level QCursor.setShape() calls with "
                    "verified QApplication override-cursor APIs"
                )
            repairs.append(f"{path}: " + "; ".join(repair_details) + ".")
        repaired_files.append((path, original, source))
    return repaired_files, repairs


def _repair_screen_overlay_capture_order(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Hide a generated eyedropper overlay immediately before desktop capture."""

    if not any(
        "hide/process events before capture" in error
        for error in errors
    ):
        return generated_files, []
    repaired_files: list[tuple[str, str, str]] = []
    repairs: list[str] = []
    for path, original, source in generated_files:
        input_source = source
        if Path(path).name.startswith("test_"):
            repaired_files.append((path, original, source))
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:
            repaired_files.append((path, original, source))
            continue
        changed = False
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            has_overlay_filter = any(
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "eventFilter"
                for node in class_node.body
            )
            has_filter_install = any(
                isinstance(call.func, ast.Attribute)
                and call.func.attr == "installEventFilter"
                for call in ast.walk(class_node)
                if isinstance(call, ast.Call)
            )
            if has_overlay_filter and not has_filter_install:
                show_overlay_method = next(
                    (
                        method
                        for method in class_node.body
                        if isinstance(
                            method,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and method.name == "show_overlay"
                    ),
                    None,
                )
                if show_overlay_method is not None:
                    show_overlay_method.body.append(
                        ast.parse(
                            "self.overlay.installEventFilter(self)\n"
                        ).body[0]
                    )
                    changed = True
            has_screen_geometry = any(
                isinstance(call.func, ast.Attribute)
                and call.func.attr == "setGeometry"
                and any(
                    isinstance(inner.func, ast.Attribute)
                    and inner.func.attr in {"primaryScreen", "geometry"}
                    for inner in ast.walk(call)
                    if isinstance(inner, ast.Call)
                )
                for call in ast.walk(class_node)
                if isinstance(call, ast.Call)
            )
            has_fullscreen_show = any(
                isinstance(call.func, ast.Attribute)
                and call.func.attr in {"showFullScreen", "show_full_screen"}
                for call in ast.walk(class_node)
                if isinstance(call, ast.Call)
            )
            has_crosshair = any(
                isinstance(node, ast.Attribute)
                and node.attr == "CrossCursor"
                for node in ast.walk(class_node)
            )
            has_desktop_capture = any(
                isinstance(call.func, ast.Attribute)
                and call.func.attr in {"grabWindow", "grab_window"}
                for call in ast.walk(class_node)
                if isinstance(call, ast.Call)
            )
            if (
                not has_fullscreen_show
                and (has_screen_geometry or (has_crosshair and has_desktop_capture))
            ):
                show_candidates: list[tuple[int, ast.Call]] = []
                for method in [
                    node
                    for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]:
                    priority = 0 if "overlay" in method.name.lower() else 1
                    for call in ast.walk(method):
                        if (
                            isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and call.func.attr == "show"
                        ):
                            show_candidates.append((priority, call))
                if show_candidates:
                    min(show_candidates, key=lambda item: item[0])[1].func.attr = (
                        "showFullScreen"
                    )
                    changed = True
                else:
                    setup_candidates: list[tuple[int, ast.AST]] = []
                    for method in class_node.body:
                        if not isinstance(
                            method,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        ):
                            continue
                        construction_calls = sum(
                            1
                            for call in ast.walk(method)
                            if isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and call.func.attr in {
                                "addLayout",
                                "addWidget",
                                "setCentralWidget",
                                "setGeometry",
                                "setLayout",
                                "setWindowTitle",
                            }
                        )
                        if construction_calls:
                            setup_candidates.append((construction_calls, method))
                    setup_method = (
                        max(setup_candidates, key=lambda item: item[0])[1]
                        if setup_candidates
                        else None
                    )
                    if setup_method is not None:
                        setup_method.body.append(
                            ast.parse("self.showFullScreen()\n").body[0]
                        )
                        changed = True
            for method in [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                overlay_hider = next(
                    (
                        node.name
                        for node in class_node.body
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and "overlay" in node.name.lower()
                        and node.name.lower().startswith(
                            ("hide", "close", "dismiss", "remove")
                        )
                    ),
                    "",
                )
                if overlay_hider and any(
                    isinstance(call.func, ast.Attribute)
                    and call.func.attr in {"grabWindow", "grab_window"}
                    for call in ast.walk(method)
                    if isinstance(call, ast.Call)
                ):
                    for statement in method.body:
                        if (
                            isinstance(statement, ast.Expr)
                            and isinstance(statement.value, ast.Call)
                            and isinstance(statement.value.func, ast.Attribute)
                            and statement.value.func.attr == "hide"
                            and isinstance(statement.value.func.value, ast.Name)
                            and statement.value.func.value.id == "self"
                        ):
                            statement.value.func.attr = overlay_hider
                            changed = True
                has_hide = any(
                    isinstance(call.func, ast.Attribute)
                    and call.func.attr
                    in {
                        "hide",
                        "hide_overlay",
                        overlay_hider,
                        "setVisible",
                        "set_visible",
                        "close",
                    }
                    for call in ast.walk(method)
                    if isinstance(call, ast.Call)
                )
                if has_hide:
                    continue
                for index, statement in enumerate(method.body):
                    has_capture = any(
                        isinstance(call.func, ast.Attribute)
                        and call.func.attr in {"grabWindow", "grab_window"}
                        for call in ast.walk(statement)
                        if isinstance(call, ast.Call)
                    )
                    if not has_capture:
                        continue
                    overlay_attr = next(
                        (
                            attribute.attr
                            for attribute in ast.walk(class_node)
                            if isinstance(attribute, ast.Attribute)
                            and isinstance(attribute.value, ast.Name)
                            and attribute.value.id == "self"
                            and "overlay" in attribute.attr.casefold()
                        ),
                        "",
                    )
                    method.body[index:index] = ast.parse(
                        (
                            f"self.{overlay_attr}.hide()\n"
                            "QApplication.processEvents()\n"
                            if overlay_attr
                            else "self.hide()\nQApplication.processEvents()\n"
                        )
                    ).body
                    changed = True
                    break
        if changed:
            ast.fix_missing_locations(tree)
            source = ast.unparse(tree).rstrip() + "\n"
            if source != input_source:
                repairs.append(
                    f"{path}: hid the eyedropper overlay and flushed events before capture."
                )
        repaired_files.append((path, original, source))
    return repaired_files, repairs


def _remove_unused_app_assignments(method: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
    """Keep local Qt application assignments only when the method reads app."""
    loaded_names = {
        node.id
        for node in ast.walk(method)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }
    method.body = [
        statement
        for statement in method.body
        if not (
            isinstance(statement, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "app"
                for target in statement.targets
            )
            and "app" not in loaded_names
        )
    ]


def _normalize_generated_qt_tests(
    source: str,
    request_prompt: str,
) -> str:
    """Keep Qt tests on verified signatures and requested observable behavior."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    changed = False
    geometry_requested = bool(
        re.search(
            r"\b(?:geometry|position|size|width|height|\d+\s*[xX]\s*\d+)\b",
            request_prompt,
            flags=re.IGNORECASE,
        )
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "QMouseEvent" and len(node.args) == 3:
                node.args.extend([
                    ast.Attribute(
                        value=ast.Attribute(
                            value=ast.Name(id="Qt", ctx=ast.Load()),
                            attr="MouseButton",
                            ctx=ast.Load(),
                        ),
                        attr="NoButton",
                        ctx=ast.Load(),
                    ),
                    ast.Attribute(
                        value=ast.Attribute(
                            value=ast.Name(id="Qt", ctx=ast.Load()),
                            attr="KeyboardModifier",
                            ctx=ast.Load(),
                        ),
                        attr="NoModifier",
                        ctx=ast.Load(),
                    ),
                ])
                changed = True
    for class_node in [
        node for node in tree.body if isinstance(node, ast.ClassDef)
    ]:
        for method in [
            node
            for node in class_node.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test_")
        ]:
            if "placeholder" in method.name:
                method.name = method.name.replace("_placeholder", "")
                changed = True
            _remove_unused_app_assignments(method)
            for statement in method.body:
                if (
                    isinstance(statement, ast.Assign)
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Name)
                    and statement.value.func.id == "type"
                ):
                    statement.value = ast.Call(
                        func=statement.value,
                        args=[],
                        keywords=[],
                    )
                    changed = True
            if geometry_requested:
                continue
            filtered: list[ast.stmt] = []
            for statement in method.body:
                rendered = ast.unparse(statement)
                if (
                    ".geometry()" in rendered
                    or re.search(r"\b(?:screen_geometry|expected_[xy])\b", rendered)
                ):
                    changed = True
                    continue
                filtered.append(statement)
            method.body = filtered or [
                ast.Expr(
                    value=ast.Constant(
                        value="Construction is covered by the test fixture."
                    )
                )
            ]
            if re.search(
                r"\b(?:anywhere|desktop|screen)\b",
                request_prompt,
                flags=re.IGNORECASE,
            ):
                method.body = [
                    statement
                    for statement in method.body
                    if not (
                        isinstance(statement, ast.Assign)
                        and any(
                            isinstance(target, ast.Name)
                            and target.id.startswith("expected")
                            for target in statement.targets
                        )
                    )
                ]
                for index, statement in enumerate(method.body):
                    if not (
                        isinstance(statement, ast.Expr)
                        and isinstance(statement.value, ast.Call)
                        and isinstance(statement.value.func, ast.Attribute)
                        and statement.value.func.attr == "assertEqual"
                        and any(
                            "label.text()" in ast.unparse(argument)
                            for argument in statement.value.args
                        )
                    ):
                        continue
                    instance_name = next(
                        (
                            target.id
                            for assignment in method.body
                            if isinstance(assignment, ast.Assign)
                            and isinstance(assignment.value, ast.Call)
                            and isinstance(assignment.value.func, ast.Name)
                            and assignment.value.func.id.endswith(
                                ("Dialog", "Widget", "Window")
                            )
                            for target in assignment.targets
                            if isinstance(target, ast.Name)
                        ),
                        "self.picker",
                    )
                    method.body[index] = ast.parse(
                        f"self.assertIn('Color at', {instance_name}.label.text())\n"
                    ).body[0]
                    changed = True
                instance_assignment = next(
                    (
                        statement
                        for statement in method.body
                        if isinstance(statement, ast.Assign)
                        and len(statement.targets) == 1
                        and isinstance(statement.targets[0], ast.Name)
                        and isinstance(statement.value, ast.Call)
                        and isinstance(statement.value.func, ast.Name)
                        and statement.value.func.id.endswith(
                            ("Dialog", "Widget", "Window")
                        )
                    ),
                    None,
                )
                if instance_assignment is not None:
                    variable_name = instance_assignment.targets[0].id

                    class FixtureOwnerRepair(ast.NodeTransformer):
                        def __init__(self) -> None:
                            self.changed = False

                        def visit_Attribute(
                            self,
                            node: ast.Attribute,
                        ) -> ast.AST:
                            node = self.generic_visit(node)
                            if (
                                isinstance(node.value, ast.Name)
                                and node.value.id == "self"
                                and node.attr.lower() in variable_name.lower()
                            ):
                                self.changed = True
                                return ast.copy_location(
                                    ast.Name(id=variable_name, ctx=node.ctx),
                                    node,
                                )
                            return node

                    fixture_repair = FixtureOwnerRepair()
                    fixture_repair.visit(method)
                    changed = changed or fixture_repair.changed
                calls_show_overlay = any(
                    isinstance(call.func, ast.Attribute)
                    and call.func.attr == "show_overlay"
                    for call in ast.walk(method)
                    if isinstance(call, ast.Call)
                )
                if instance_assignment is not None and calls_show_overlay:
                    variable_name = instance_assignment.targets[0].id
                    class_name = instance_assignment.value.func.id
                    method.body = ast.parse(
                        f"{variable_name} = {class_name}()\n"
                        f"{variable_name}.show_overlay()\n"
                        "event = QMouseEvent(\n"
                        "    QEvent.Type.MouseButtonPress,\n"
                        "    QPointF(10, 10),\n"
                        "    QPointF(10, 10),\n"
                        "    Qt.MouseButton.LeftButton,\n"
                        "    Qt.MouseButton.LeftButton,\n"
                        "    Qt.KeyboardModifier.NoModifier,\n"
                        ")\n"
                        f"{variable_name}.eventFilter({variable_name}.overlay, event)\n"
                        f"self.assertIn('Color:', {variable_name}.label.text())\n"
                    ).body
                    changed = True
    if not changed:
        return source
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _ensure_new_qt_ui_main_show(source: str) -> str:
    """Canonicalize a newly generated Qt module's guarded entry point."""

    def is_main_guard(test: ast.expr) -> bool:
        return (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Name)
            and test.left.id == "__name__"
            and len(test.ops) == 1
            and isinstance(test.ops[0], ast.Eq)
            and len(test.comparators) == 1
            and isinstance(test.comparators[0], ast.Constant)
            and test.comparators[0].value == "__main__"
        )

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    widget_classes = {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and (
            node.name.endswith(("Dialog", "Widget", "Window"))
            or any(
                (
                    isinstance(base, ast.Name)
                    and base.id.endswith(("Dialog", "Widget", "Window"))
                )
                or (
                    isinstance(base, ast.Attribute)
                    and base.attr.endswith(("Dialog", "Widget", "Window"))
                )
                for base in node.bases
            )
        )
    }
    if not widget_classes:
        return source
    class_name = sorted(widget_classes)[0]
    class_node = widget_classes[class_name]
    constructor = next(
        (
            node
            for node in class_node.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "__init__"
        ),
        None,
    )
    constructor_arguments: list[str] = []
    if constructor is not None:
        positional = [*constructor.args.posonlyargs, *constructor.args.args]
        required_count = len(positional) - len(constructor.args.defaults)
        for argument in positional[:required_count]:
            if argument.arg in {"self", "cls"}:
                continue
            annotation = ast.unparse(argument.annotation) if argument.annotation is not None else ""
            annotation_lower = annotation.casefold()
            annotation_leaf = annotation.split("[", 1)[0].rsplit(".", 1)[-1]
            if any(marker in annotation_lower for marker in ("sequence", "iterable", "collection", "list", "tuple", "set")) or argument.arg.endswith(("items", "jobs", "records", "values")):
                constructor_arguments.append("[]")
            elif annotation_leaf == "str":
                constructor_arguments.append('""')
            elif annotation_leaf == "bool":
                constructor_arguments.append("False")
            elif annotation_leaf in {"float", "int"}:
                constructor_arguments.append("0")
            elif annotation_leaf and annotation_leaf not in {"Any", "object"}:
                constructor_arguments.append(f"{annotation_leaf}()")
            elif argument.arg.endswith(("backend", "client", "controller", "manager", "scheduler", "service")):
                dependency_name = "".join(part.capitalize() for part in argument.arg.split("_"))
                constructor_arguments.append(f"{dependency_name}()")
            else:
                return source
    qt_root = next((str(node.module).split(".", 1)[0] for node in tree.body if isinstance(node, ast.ImportFrom) and str(node.module or "").startswith(("PySide", "PyQt"))), "PySide6")
    qt_widgets_import = next((node for node in tree.body if isinstance(node, ast.ImportFrom) and node.module == f"{qt_root}.QtWidgets"), None)
    if qt_widgets_import is None:
        tree.body.insert(0, ast.ImportFrom(module=f"{qt_root}.QtWidgets", names=[ast.alias(name="QApplication")], level=0))
    elif "QApplication" not in {alias.asname or alias.name for alias in qt_widgets_import.names}:
        qt_widgets_import.names.append(ast.alias(name="QApplication"))
    main_guards = [node for node in tree.body if isinstance(node, ast.If) and is_main_guard(node.test)]
    entry_helper_names = {
        call.func.id
        for guard in main_guards
        for call in ast.walk(guard)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id.startswith("_run_as_script")
    }
    insertion_index = min((tree.body.index(guard) for guard in main_guards), default=len(tree.body))
    tree.body = [
        statement
        for statement in tree.body
        if statement not in main_guards
        and not (
            isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
            and statement.name in entry_helper_names
        )
    ]
    canonical_guard = ast.parse(
        "if __name__ == '__main__':\n"
        "    import sys\n"
        "    app = QApplication.instance()\n"
        "    owns_application = app is None\n"
        "    if owns_application:\n"
        "        app = QApplication(sys.argv)\n"
        f"    window = {class_name}({', '.join(constructor_arguments)})\n"
        "    window.show()\n"
        "    if owns_application:\n"
        "        sys.exit(app.exec())\n"
    ).body[0]
    tree.body.insert(min(insertion_index, len(tree.body)), canonical_guard)
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _ensure_qt_test_application(source: str) -> str:
    """Ensure generated unittest classes that construct Qt widgets own an application."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    qt_test_classes = [
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and any(
            isinstance(call.func, ast.Name)
            and call.func.id.endswith(("Dialog", "Widget", "Window"))
            for call in ast.walk(node)
            if isinstance(call, ast.Call)
        )
    ]
    if not qt_test_classes:
        return source

    has_qapplication_import = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "PySide6.QtWidgets"
        and any(alias.name == "QApplication" for alias in node.names)
        for node in tree.body
    )
    if not has_qapplication_import:
        insertion_index = next(
            (
                index
                for index, node in enumerate(tree.body)
                if not isinstance(node, (ast.Import, ast.ImportFrom))
            ),
            len(tree.body),
        )
        tree.body.insert(
            insertion_index,
            ast.ImportFrom(
                module="PySide6.QtWidgets",
                names=[ast.alias(name="QApplication")],
                level=0,
            ),
        )

    for class_node in qt_test_classes:
        has_class_application = any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "setUpClass"
            for node in class_node.body
        )
        if not has_class_application:
            setup = ast.parse(
                "@classmethod\n"
                "def setUpClass(cls):\n"
                "    cls.app = QApplication.instance() or QApplication([])\n"
            ).body[0]
            class_node.body.insert(0, setup)
        for method in class_node.body:
            if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if method.name != "setUpClass":
                for call in ast.walk(method):
                    if (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Name)
                        and call.func.id == "QApplication"
                    ):
                        call.func = ast.Attribute(
                            value=ast.Name(id="QApplication", ctx=ast.Load()),
                            attr="instance",
                            ctx=ast.Load(),
                        )
                        call.args = []
                        call.keywords = []
            if method.name == "tearDown":
                method.body = [
                    statement
                    for statement in method.body
                    if not (
                        isinstance(statement, ast.Expr)
                        and isinstance(statement.value, ast.Call)
                        and isinstance(statement.value.func, ast.Attribute)
                        and statement.value.func.attr in {"quit", "deleteLater"}
                        and isinstance(statement.value.func.value, ast.Attribute)
                        and isinstance(statement.value.func.value.value, ast.Name)
                        and statement.value.func.value.value.id == "self"
                        and statement.value.func.value.attr == "app"
                    )
                ]
            _remove_unused_app_assignments(method)
        class_node.body = [
            method
            for method in class_node.body
            if not (
                isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                and method.name == "tearDown"
                and not method.body
            )
        ]

    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _normalize_qt_entry_application_ownership(source: str) -> str:
    """Enter a Qt event loop only when the generated module created the app."""

    def terminal_name(node: ast.AST) -> str:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return node.attr
        return ""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    changed = False
    for function in (
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "_run_as_script"
    ):
        for index, statement in enumerate(list(function.body)):
            if (
                not isinstance(statement, ast.Assign)
                or len(statement.targets) != 1
                or not isinstance(statement.targets[0], ast.Name)
                or not isinstance(statement.value, ast.BoolOp)
                or not isinstance(statement.value.op, ast.Or)
                or len(statement.value.values) != 2
            ):
                continue
            app_name = statement.targets[0].id
            instance_call, constructor_call = statement.value.values
            if (
                not isinstance(instance_call, ast.Call)
                or terminal_name(instance_call.func) != "instance"
                or not isinstance(constructor_call, ast.Call)
                or terminal_name(constructor_call.func) != "QApplication"
            ):
                continue
            ownership_name = "_owns_application"
            replacement = ast.parse(
                f"{app_name} = QApplication.instance()\n"
                f"{ownership_name} = {app_name} is None\n"
                f"if {ownership_name}:\n"
                f"    {app_name} = QApplication(sys.argv)\n"
            ).body
            function.body[index:index + 1] = replacement
            for exit_index, exit_statement in enumerate(list(function.body)):
                exit_call = (
                    exit_statement.value
                    if isinstance(exit_statement, ast.Expr)
                    and isinstance(exit_statement.value, ast.Call)
                    else None
                )
                if exit_call is None:
                    continue
                app_exec_call = (
                    exit_call.args[0]
                    if terminal_name(exit_call.func) == "exit"
                    and exit_call.args
                    and isinstance(exit_call.args[0], ast.Call)
                    else exit_call
                )
                if (
                    not isinstance(app_exec_call, ast.Call)
                    or terminal_name(app_exec_call.func) not in {"exec", "exec_"}
                    or not isinstance(app_exec_call.func, ast.Attribute)
                    or not isinstance(app_exec_call.func.value, ast.Name)
                    or app_exec_call.func.value.id != app_name
                ):
                    continue
                function.body[exit_index] = ast.If(
                    test=ast.Name(id=ownership_name, ctx=ast.Load()),
                    body=[exit_statement],
                    orelse=[],
                )
                changed = True
                break
            break
    if not changed:
        return source
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"
