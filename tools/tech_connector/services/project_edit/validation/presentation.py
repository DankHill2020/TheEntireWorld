"""Check source presentation, documentation, and type annotations."""
from __future__ import annotations

import ast
import re


def _sanitize_python_candidate_text(source: str) -> str:
    """Normalize generated code snippets before parsing/patch application."""

    text = str(source or "")
    had_trailing_newline = text.endswith(("\n", "\r"))
    text = text.strip()
    if not text:
        return text

    # Strip markdown fences.
    if text.startswith("```"):
        text = re.sub(r"^```(?:xml|python|py)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)

    # Strip model metadata headers.
    text = re.sub(r"(?im)^#\s*file:\s*.*\r?\n", "", text)

    # Remove accidental XML/marker wrappers.
    text = re.sub(r"(?is)^\s*<modify_file\b[^>]*>\s*", "", text)
    text = re.sub(r"(?is)^\s*<create_file\b[^>]*>\s*", "", text)
    text = re.sub(r"(?s)\n\s*</(?:modify_file|create_file)>\s*$", "", text)
    # In cases where the model returns wrapper tags with no matching ORIGINAL block,
    # keep the innermost replacement body.
    text = re.sub(r"(?is)^.*?<modify_file\b[^>]*>\s*", "", text)
    text = re.sub(r"(?is)^.*?<create_file\b[^>]*>\s*", "", text)
    text = re.sub(r"(?is)\n\s*</(?:modify_file|create_file)>\s*$", "", text)
    text = re.sub(r"\r", "", text)
    replacement_match = re.search(r"<<<<\s*ORIGINAL.*?\n====\n(.*?)\n>>>>", text, flags=re.IGNORECASE | re.DOTALL)
    if replacement_match:
        text = replacement_match.group(1)
    replacement_only_match = re.search(r"<<<<\s*ORIGINAL(?:\n.*)?\n====\n(.*)", text, flags=re.IGNORECASE | re.DOTALL)
    if replacement_only_match:
        text = replacement_only_match.group(1)
    text = re.sub(r"(?is)<<<<\s*ORIGINAL\b.*?(?:\n|$)", "", text)
    text = re.sub(r"(?is)\n>>>>\s*$", "", text)

    normalized = text.strip()
    return normalized + "\n" if had_trailing_newline and normalized else normalized


def _generated_docstring_contract_issues(
    qualified_name: str,
    node: ast.AST,
    *, require_return_field: bool = False,
) -> list[str]:
    """Return signature-derived documentation gaps for one generated callable."""

    issues: list[str] = []
    if isinstance(node, ast.ClassDef):
        if not _generated_docstring_is_useful(qualified_name, node):
            issues.append(
                f"{qualified_name} needs a concrete behavioral summary"
            )
        docstring = str(ast.get_docstring(node) or "")
        for statement in node.body:
            if not (
                isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
            ):
                continue
            field = statement.target.id
            if not re.search(
                rf":param\s+(?:[^:\s]+\s+)?{re.escape(field)}\s*:",
                docstring,
            ):
                issues.append(f"{qualified_name} is missing :param {field}:")
        return issues
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return issues

    arguments = [
        *node.args.posonlyargs,
        *node.args.args,
        *node.args.kwonlyargs,
    ]
    parameter_names = [
        argument.arg
        for argument in arguments
        if argument.arg not in {"self", "cls"}
    ]
    if node.args.vararg is not None:
        parameter_names.append(node.args.vararg.arg)
    if node.args.kwarg is not None:
        parameter_names.append(node.args.kwarg.arg)

    docstring = str(ast.get_docstring(node) or "")
    if not _generated_docstring_is_useful(qualified_name, node):
        issues.append(
            f"{qualified_name} needs a concrete behavioral summary"
        )
    if re.search(
        r"\b(?:supplied to this operation|result produced by|"
        r"request value consumed by(?: the documented operation)?|"
        r"containing the validated inputs for this operation|"
        r"produced after the operation completes successfully|"
        r"the calculated [a-z_ ]+ value)\b",
        docstring,
        flags=re.IGNORECASE,
    ):
        issues.append(
            f"{qualified_name} uses generic parameter or return descriptions"
        )
    if re.search(
        r"(?im)^\s*:return:\s*(?:the\s+)?(?:concrete\s+)?result\.?\s*$"
        r"|\bresult\s+result\b",
        docstring,
    ):
        issues.append(
            f"{qualified_name} uses a generic return description"
        )
    for parameter_name in parameter_names:
        if not re.search(
            rf":param\s+(?:[^:\s]+\s+)?{re.escape(parameter_name)}\s*:",
            docstring,
        ):
            issues.append(
                f"{qualified_name} is missing :param {parameter_name}:"
            )

    class ReturnVisitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.returns_value = False

        def visit_Return(self, return_node: ast.Return) -> None:
            if (
                return_node.value is not None
                and not (
                    isinstance(return_node.value, ast.Constant)
                    and return_node.value.value is None
                )
            ):
                self.returns_value = True

        def visit_Yield(self, _yield_node: ast.Yield) -> None:
            self.returns_value = True

        def visit_YieldFrom(self, _yield_node: ast.YieldFrom) -> None:
            self.returns_value = True

        def visit_FunctionDef(self, _nested: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(
            self,
            _nested: ast.AsyncFunctionDef,
        ) -> None:
            return

        def visit_Lambda(self, _nested: ast.Lambda) -> None:
            return

    return_visitor = ReturnVisitor()
    for statement in node.body:
        return_visitor.visit(statement)
    if (
        (return_visitor.returns_value or require_return_field)
        and not re.search(r":returns?\s*:", docstring)
    ):
        issues.append(f"{qualified_name} is missing :return:")
    return issues


def _generated_docstring_is_useful(
    qualified_name: str,
    node: ast.AST,
) -> bool:
    """Return whether a generated callable docstring explains more than its name."""

    docstring = str(ast.get_docstring(node) or "").strip()
    summary = re.split(
        r"(?m)^\s*:(?:param|return|returns|raise|raises|type)\b",
        docstring,
        maxsplit=1,
    )[0].strip()
    callable_name = qualified_name.rsplit(".", 1)[-1]
    if (
        re.search(r"(?:[\\/]|\.py\b)", summary, flags=re.IGNORECASE)
        or re.search(
            r"\b(?:requested (?:behavior|change|feature|implementation)|"
            r"provide [a-z0-9_ ]+ behavior|"
            r"apply [a-z0-9_ ]+ and update only its documented state|"
            r"compute and return the [a-z0-9_ ]+ result|"
            r"store validated [-a-z0-9_ ]+ state and expose|"
            r"unrelated state|surrounding state|"
            r"observable behavior|validation invariants?|state contract|"
            r"behavioral contracts?|preserving validated inputs, state transitions, "
            r"and failure behavior|after validating construction inputs)\b",
            summary,
            flags=re.IGNORECASE,
        )
        or re.match(
            rf"^\s*{re.escape(callable_name)}\s+must\b",
            summary,
            flags=re.IGNORECASE,
        )
    ):
        return False
    words = re.findall(r"[A-Za-z0-9]+", summary)
    if len(words) < 4:
        return False
    name_words = {
        word.casefold()
        for word in re.findall(
            r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+",
            qualified_name.rsplit(".", 1)[-1],
        )
    }
    meaningful_words = {
        word.casefold()
        for word in words
        if word.casefold() not in name_words
    }
    return len(meaningful_words) >= 2


def _generated_source_presentation_issues(
    source: str,
    tree: ast.Module,
) -> list[str]:
    """Return deterministic readability defects in generated Python.

    :param source: complete generated Python source
    :param tree: parsed source tree
    :return: stable presentation issue descriptions
    """

    issues: list[str] = []
    for owner_name, owner in [
        ("<module>", tree),
        *(
            (node.name, node)
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef)
        ),
    ]:
        for index, statement in enumerate(owner.body):
            if (
                index > 0
                and isinstance(statement, ast.Expr)
                and isinstance(statement.value, ast.Constant)
                and isinstance(statement.value.value, str)
            ):
                issues.append(
                    f"{owner_name} contains a displaced standalone string literal"
                )

    parent_by_node = {
        id(child): parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }

    def is_instance_lock(node: ast.AST) -> bool:
        return (
            isinstance(node, (ast.With, ast.AsyncWith))
            and len(node.items) == 1
            and isinstance(node.items[0].context_expr, ast.Attribute)
            and isinstance(node.items[0].context_expr.value, ast.Name)
            and node.items[0].context_expr.value.id == "self"
            and node.items[0].context_expr.attr == "_lock"
        )

    for node in ast.walk(tree):
        if not is_instance_lock(node):
            continue
        parent = parent_by_node.get(id(node))
        while parent is not None:
            if is_instance_lock(parent):
                issues.append("nested redundant self._lock context")
                break
            if isinstance(
                parent,
                (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module),
            ):
                break
            parent = parent_by_node.get(id(parent))

    source_lines = source.splitlines()
    for line in source_lines:
        if len(line) > 100 and not line.lstrip().startswith(("#", "http")):
            issues.append(
                f"line exceeds 100 characters: {line.strip()[:48]}"
            )

    for owner in [
        tree,
        *(
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        ),
    ]:
        body = getattr(owner, "body", None)
        if not body:
            continue
        expression = body[0]
        if not (
            isinstance(expression, ast.Expr)
            and isinstance(expression.value, ast.Constant)
            and isinstance(expression.value.value, str)
            and int(expression.end_lineno or expression.lineno) > expression.lineno
        ):
            continue
        required_indent = " " * int(expression.col_offset or 0)
        physical_lines = source_lines[
            expression.lineno : int(expression.end_lineno or expression.lineno)
        ]
        if any(
            line.strip() and not line.startswith(required_indent)
            for line in physical_lines
        ):
            name = getattr(owner, "name", "<module>")
            issues.append(f"{name} has inconsistently indented docstring content")
    return sorted(set(issues))


def _incomplete_generated_type_hints(
    tree: ast.AST, *, reject_public_object: bool = False,
    only_names: set[str] | None = None,
) -> list[str]:
    """Return generated callables with missing or invalid annotation surfaces."""

    parent_by_node = {
        id(child): parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }

    def qualified_name(function: ast.AST) -> str:
        parent = parent_by_node.get(id(function))
        if isinstance(parent, ast.ClassDef):
            return f"{parent.name}.{function.name}"
        return str(function.name)

    def invalid_annotation(
        annotation: ast.AST | None,
        *,
        reject_any: bool = False,
        reject_object: bool = False,
    ) -> bool:
        if annotation is None:
            return True
        if reject_any and any(
            (isinstance(child, ast.Name) and child.id == "Any")
            or (
                isinstance(child, ast.Attribute)
                and child.attr == "Any"
                and isinstance(child.value, ast.Name)
                and child.value.id in {"typing", "typing_extensions"}
            )
            for child in ast.walk(annotation)
        ):
            return True
        if reject_object and any(
            isinstance(child, ast.Name) and child.id == "object"
            for child in ast.walk(annotation)
        ):
            return True
        if any(
            isinstance(child, ast.Name) and child.id == "callable"
            for child in ast.walk(annotation)
        ):
            return True
        if isinstance(annotation, ast.Tuple):
            return True
        return any(
            isinstance(child, ast.Subscript)
            and isinstance(child.slice, ast.Tuple)
            and any(
                isinstance(element, ast.Tuple)
                for element in child.slice.elts
            )
            for child in ast.walk(annotation)
        )

    failures: list[str] = []
    for function in (
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ):
        if (
            only_names is not None
            and qualified_name(function) not in only_names
            and function.name not in only_names
        ):
            continue
        arguments = [
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
        ]
        if function.args.vararg:
            arguments.append(function.args.vararg)
        if function.args.kwarg:
            arguments.append(function.args.kwarg)
        parent = parent_by_node.get(id(function))
        public_surface = (
            not function.name.startswith("_")
            or (
                function.name == "__init__"
                and isinstance(parent, ast.ClassDef)
                and not parent.name.startswith("_")
            )
        )
        missing_parameters = [
            argument.arg
            for argument in arguments
            if argument.arg not in {"self", "cls"}
            and invalid_annotation(
                argument.annotation,
                reject_any=public_surface
                and argument is not function.args.vararg
                and argument is not function.args.kwarg,
                reject_object=reject_public_object and public_surface,
            )
        ]
        reasons: list[str] = []
        if missing_parameters:
            reasons.append("parameters " + "/".join(missing_parameters))
        if invalid_annotation(
            function.returns,
            reject_any=public_surface,
            reject_object=reject_public_object and public_surface,
        ):
            reasons.append("return")
        invalid_local_annotations = [
            node
            for node in ast.walk(function)
            if isinstance(node, ast.AnnAssign)
            and invalid_annotation(node.annotation)
        ]
        if invalid_local_annotations:
            reasons.append("local annotations")
        typed_self_attributes: set[str] = set()
        if isinstance(parent, ast.ClassDef):
            for member in parent.body:
                if isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name):
                    typed_self_attributes.add(member.target.id)
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) and member.name == "__init__":
                    typed_self_attributes.update(
                        annotated.target.attr
                        for annotated in ast.walk(member)
                        if isinstance(annotated, ast.AnnAssign)
                        and isinstance(annotated.target, ast.Attribute)
                        and isinstance(annotated.target.value, ast.Name)
                        and annotated.target.value.id == "self"
                    )
        untyped_empty_collection_attributes = [
            node
            for node in ast.walk(function)
            if isinstance(node, ast.Assign)
            and isinstance(node.value, (ast.List, ast.Dict, ast.Set))
            and not getattr(node.value, "elts", None)
            and not getattr(node.value, "keys", None)
            and any(
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
                and target.attr not in typed_self_attributes
                for target in node.targets
            )
        ]
        if untyped_empty_collection_attributes:
            reasons.append("empty collection attributes")
        if reasons:
            failures.append(
                f"{qualified_name(function)} ({'; '.join(reasons)})"
            )
    return sorted(failures)
