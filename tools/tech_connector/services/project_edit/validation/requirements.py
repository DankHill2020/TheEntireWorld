"""Check requested identifiers, public declarations, and argument guards."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

_PLACEHOLDER_PUBLIC_NAMES = {
    "do_it",
    "foo",
    "bar",
    "new_class",
    "new_function",
    "placeholder",
    "stuff",
    "thing",
}


_UI_WIDGET_IDENTIFIER_STOPWORDS = {
    "a",
    "an",
    "and",
    "button",
    "combo",
    "in",
    "bound",
    "on",
    "the",
    "connect",
    "every",
    "value",
    "widget",
    "widgets",
}


def _infer_prompt_requirements(question: str) -> dict[str, bool]:
    """Infer generic runtime, UI, and API intent from a natural-language request."""

    lowered = (question or "").lower()
    signal_intent = bool(re.search(
        r"\b(clicked|signal|on\s+click|bind|value\s*changed|text\s*changed)\b"
        r"|\.connect\s*\(",
        lowered,
    ))
    explicit_qt_intent = bool(
        re.search(r"\b(?:qt|pyside6?|pyqt[56]?)\b", lowered)
    )
    explicit_control_intent = bool(re.search(
        r"\b(button|combo(?:\s*box)?|dropdown|spin(?:ner|\s*box)?|"
        r"text\s*(?:box|field)|line\s*edit|progress\s*bar)\b",
        lowered,
    ))
    explicit_ui_surface_intent = bool(
        re.search(r"\b(?:ui|dialog|widget|panel)\b", lowered)
        or re.search(
            r"\b(?:add|build|create|implement|launch|open|show)\b"
            r"[^\n.;]{0,60}\bwindow\b",
            lowered,
        )
    )
    ui_intent = bool(
        explicit_qt_intent
        or explicit_control_intent
        or explicit_ui_surface_intent
        or signal_intent
    )
    requirements: dict[str, bool] = {
        "needs_unreal_import": "unreal" in lowered,
        "needs_maya_import": any(
            token in lowered
            for token in ("maya", "blender", "motionbuilder", "pyfbsdk", "bpy")
        ),
        "needs_qt_import": ui_intent,
        "needs_signal_connect": ui_intent and signal_intent,
        "needs_factory_create_asset": "create_asset" in lowered and "unreal" in lowered,
        "needs_widget_entrypoint": bool(
            ui_intent
            and re.search(r"\b(dialog|window|widget)\b", lowered)
        )
        and any(
            token in lowered
            for token in (
                "add",
                "create",
                "implement",
                "build",
                "new",
                "launch",
                "show",
            )
        ),
    }
    return requirements


def _requested_identifier_contracts(request_prompt: str) -> tuple[set[str], list[tuple[str, str]]]:
    """Extract explicit rename and removal contracts from a natural-language edit request."""

    prompt = str(request_prompt or "")
    removed: set[str] = set()
    for group in re.findall(
        r"(?:^|[.!?]\s+|\b(?:please|also|then)\s+|\band\s+)"
        r"remove\s+(?:the\s+)?(?:(?:obsolete|unused|dead|legacy)\s+)?"
        r"([A-Za-z_]\w*(?:\s*(?:,|and)\s*[A-Za-z_]\w*)*)",
        prompt,
        flags=re.IGNORECASE,
    ):
        removed.update(re.findall(r"[A-Za-z_]\w*", group))

    # Exact named obsolete declarations are deletion targets, not declarations
    # to regenerate. Do not infer deletion from broad cleanup wording.
    removed.update(re.findall(r"\bremove\s+(?:the\s+)?(?:obsolete|unused|dead|legacy)\s+(_[A-Za-z_]\w*)\b", prompt, flags=re.IGNORECASE))
    renames: list[tuple[str, str]] = []
    for source_group, target_group in re.findall(
        r"(?:\brename\b|,|\band\b)\s*"
        r"([A-Za-z_]\w*(?:/[A-Za-z_]\w*)*)\s+to\s+"
        r"([A-Za-z_]\w*(?:/[A-Za-z_]\w*)*)",
        prompt,
        flags=re.IGNORECASE,
    ):
        sources = source_group.split("/")
        targets = target_group.split("/")
        if len(sources) == len(targets):
            renames.extend(zip(sources, targets))
    return removed, renames


def _tree_uses_identifier(tree: ast.AST, identifier: str) -> bool:
    """Return whether executable Python still defines or references an identifier."""

    return any(
        (isinstance(node, ast.Name) and node.id == identifier)
        or (isinstance(node, ast.arg) and node.arg == identifier)
        or (isinstance(node, ast.Attribute) and node.attr == identifier)
        for node in ast.walk(tree)
    )


def _quality_result(ok: bool, path: Path, check: str, message: str) -> dict[str, Any]:
    return {
        "ok": bool(ok),
        "path": str(path),
        "check": check,
        "command": f"candidate:{check}",
        "message": message,
    }


def _public_definition_map(tree: ast.AST) -> dict[str, ast.AST]:
    found: dict[str, ast.AST] = {}

    def walk(body: list[ast.stmt], prefix: str = "") -> None:
        for node in body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            name = str(node.name)
            qualified = f"{prefix}.{name}" if prefix else name
            if not name.startswith("_"):
                found[qualified] = node
            if isinstance(node, ast.ClassDef):
                walk(node.body, qualified)

    walk(list(getattr(tree, "body", []) or []))
    return found


def _callable_definition_map(tree: ast.AST) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """Return qualified callable names, including private lifecycle methods."""

    found: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}

    def walk(body: list[ast.stmt], prefix: str = "") -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualified = f"{prefix}.{node.name}" if prefix else node.name
                found[qualified] = node
            elif isinstance(node, ast.ClassDef):
                qualified = f"{prefix}.{node.name}" if prefix else node.name
                walk(node.body, qualified)

    walk(list(getattr(tree, "body", []) or []))
    return found


def _missing_explicit_bool_rejections(
    tree: ast.AST,
    request_prompt: str,
) -> list[str]:
    """Return requested callables that do not explicitly exclude bool values."""

    relevant_sentences = [
        sentence
        for sentence in re.split(r"(?<=[.!?])\s+", request_prompt)
        if re.search(r"\bbool(?:ean)?\b", sentence, flags=re.IGNORECASE)
        and re.search(
            r"\b(?:reject|invalid|not\s+accept|raise)\w*\b",
            sentence,
            flags=re.IGNORECASE,
        )
    ]
    if not relevant_sentences:
        return []
    callable_map = _callable_definition_map(tree)
    requested_owners: set[str] = set()
    for sentence in relevant_sentences:
        if re.search(r"\bconstructor\b", sentence, flags=re.IGNORECASE):
            requested_owners.update(
                name for name in callable_map if name.endswith(".__init__")
            )
        before_requirement = re.split(
            r"\b(?:must|should|rejects?|raises?)\b",
            sentence,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        for qualified_name in callable_map:
            leaf_name = qualified_name.rsplit(".", 1)[-1]
            if leaf_name.startswith("__") and leaf_name != "__init__":
                continue
            if re.search(
                rf"(?<![A-Za-z0-9_]){re.escape(leaf_name)}"
                rf"(?:\s*\(|(?![A-Za-z0-9_]))",
                before_requirement,
                flags=re.IGNORECASE,
            ):
                requested_owners.add(qualified_name)

    missing: list[str] = []
    for qualified_name in sorted(requested_owners):
        function = callable_map[qualified_name]
        has_bool_reference = any(
            isinstance(node, ast.Name) and node.id == "bool"
            for node in ast.walk(function)
        )
        has_exact_type_check = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "type"
            for node in ast.walk(function)
        )
        if not has_bool_reference and not has_exact_type_check:
            missing.append(qualified_name)
    return missing


def _describe_top_level_symbols(
    generated_files: list[tuple[str, str, str]],
) -> str:
    """Return a compact per-file symbol trace without exposing full source."""

    descriptions: list[str] = []
    for path, _original_source, source in generated_files:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            descriptions.append(f"{Path(path).name}=[syntax-error]")
            continue
        symbols = [
            node.name
            for node in tree.body
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        visible = symbols[:12]
        suffix = f", ... +{len(symbols) - len(visible)}" if len(symbols) > len(visible) else ""
        descriptions.append(
            f"{Path(path).name}=[{', '.join(visible)}{suffix}]"
        )
    return "; ".join(descriptions)


def _source_defines_symbol(
    source: str,
    symbol: str,
    objective: str = "",
) -> bool:
    """Return whether source defines a compatible module-level declaration."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == symbol:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and re.search(
                    rf"(?<![.\w]){re.escape(symbol)}\s*\(\s*\)",
                    objective,
                ):
                    positional = [*node.args.posonlyargs, *node.args.args]
                    required_positional = max(
                        0,
                        len(positional) - len(node.args.defaults),
                    )
                    required_keyword_only = sum(
                        default is None for default in node.args.kw_defaults
                    )
                    if required_positional or required_keyword_only:
                        return False
                return True
        elif isinstance(node, ast.Assign):
            if any(
                isinstance(target, ast.Name) and target.id == symbol
                for target in node.targets
            ):
                return True
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == symbol:
                return True
    return False


def _manifest_symbol_name(raw_symbol: Any) -> str:
    """Normalize a manifest signature or label to one valid Python identifier."""

    if isinstance(raw_symbol, dict):
        raw_symbol = raw_symbol.get("name") or raw_symbol.get("qualified_name") or raw_symbol.get("owner")
    value = re.sub(
        r"^(?:(?:async\s+)?def|async|class)\s+",
        "",
        str(raw_symbol or "").strip(),
        flags=re.IGNORECASE,
    ).split("(", 1)[0].rsplit(".", 1)[-1].strip()
    match = re.match(r"[A-Za-z_]\w*", value)
    return match.group(0) if match else ""


def _requested_immutable_record_errors(source: str, prompt: str) -> list[str]:
    """Reject mutable implementations of explicitly immutable named records."""

    requested = set(
        re.findall(
            r"\bimmutable\s+([A-Z][A-Za-z0-9_]*)\s+"
            r"(?:record|value|data(?:\s+class)?|dataclass|class|type)\b",
            prompt,
            flags=re.IGNORECASE,
        )
    )
    if not requested:
        return []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    errors: list[str] = []
    for symbol in sorted(requested):
        assignment = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name) and target.id == symbol
                    for target in node.targets
                )
            ),
            None,
        )
        if assignment is not None and isinstance(assignment.value, ast.Call):
            if ast.unparse(assignment.value.func).endswith(("namedtuple", "NamedTuple")):
                continue
        class_node = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == symbol
            ),
            None,
        )
        if class_node is None:
            continue
        named_tuple_base = any(
            ast.unparse(base).endswith(("NamedTuple", "tuple"))
            for base in class_node.bases
        )
        frozen_dataclass = any(
            isinstance(decorator, ast.Call)
            and ast.unparse(decorator.func).endswith("dataclass")
            and any(
                keyword.arg == "frozen"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is True
                for keyword in decorator.keywords
            )
            for decorator in class_node.decorator_list
        )
        if not (named_tuple_base or frozen_dataclass):
            errors.append(
                f"Requested immutable record {symbol} must use a frozen dataclass "
                "or named tuple."
            )
            continue
        if not frozen_dataclass:
            continue
        mutable_fields = [
            statement.target.id
            for statement in class_node.body
            if (
                isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
                and re.match(
                    r"^(?:dict|list|set|MutableMapping|MutableSequence|MutableSet)\b",
                    ast.unparse(statement.annotation),
                )
            )
        ]
        if not mutable_fields:
            continue
        post_init = next(
            (
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "__post_init__"
            ),
            None,
        )
        post_init_source = ast.unparse(post_init) if post_init is not None else ""
        for field_name in mutable_fields:
            if (
                re.search(
                    rf"object\.__setattr__\s*\(\s*self\s*,\s*"
                    rf"['\"]{re.escape(field_name)}['\"]",
                    post_init_source,
                )
                and re.search(
                    r"\b(?:MappingProxyType|frozenset|tuple|freeze|immutable)\b",
                    post_init_source,
                    re.IGNORECASE,
                )
            ):
                continue
            errors.append(
                f"Requested immutable record {symbol} has mutable-typed field "
                f"{field_name}; recursively detach it at construction and expose "
                "an immutable nested representation."
            )
    return errors


def _requested_public_constructor_errors(
    source: str,
    prompt: str,
    expected_symbols: list[str] | None = None,
) -> list[str]:
    """Reject invented parameters on every generated public class owner."""

    requested_classes = set(re.findall(
        r"\b(?:define|create|add|implement)\s+(?:an?\s+)?"
        r"([A-Z][A-Za-z0-9_]*)\b",
        prompt,
        flags=re.IGNORECASE,
    ))
    requested_classes.update(re.findall(
        r"\b([A-Z][A-Za-z0-9_]*)\s+must\s+define\b",
        prompt,
        flags=re.IGNORECASE,
    ))
    requested_classes.update(
        _manifest_symbol_name(symbol)
        for symbol in expected_symbols or []
        if _manifest_symbol_name(symbol)
        and _manifest_symbol_name(symbol)[:1].isupper()
        and not _manifest_symbol_name(symbol).startswith("_")
    )
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    if not requested_classes:
        requested_classes = {
            node.name
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            and not node.name.startswith("_")
        }

    errors: list[str] = []
    for class_node in (
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name in requested_classes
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
        qt_owner = class_node.name.endswith(("Dialog", "Widget", "Window")) or any(
            ast.unparse(base).endswith(("Dialog", "Widget", "Window"))
            for base in class_node.bases
        )
        for argument in (
            *constructor.args.posonlyargs,
            *constructor.args.args,
            *constructor.args.kwonlyargs,
        ):
            parameter = argument.arg
            if parameter in {"self", "cls"}:
                continue
            if qt_owner and parameter in {"parent", "parent_widget"}:
                continue
            phrase_pattern = r"\b" + r"[\s_-]+".join(
                re.escape(part)
                for part in parameter.split("_")
                if part
            ) + r"\b"
            if re.search(phrase_pattern, prompt, flags=re.IGNORECASE):
                continue
            errors.append(
                f"{class_node.name}.__init__ invents public parameter "
                f"{parameter!r}; constructors may accept only request-owned or "
                "verified base-signature parameters."
            )
    return errors
