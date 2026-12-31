"""Format generated Python signatures, statements, and documentation."""
from __future__ import annotations

import ast
import inspect
import re
import sys
import textwrap
from pathlib import Path


def _format_generated_docstring_layout(source: str) -> str:
    """Indent structured docstring content consistently with its owner.

    :param source: parseable Python source
    :return: source with readable multi-line docstrings
    """

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    lines = source.splitlines()
    expressions: dict[int, ast.Expr] = {}
    owners: list[ast.AST] = [tree]
    owners.extend(
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    )
    for owner in owners:
        body = getattr(owner, "body", None)
        if not body:
            continue
        expression = body[0]
        if (
            isinstance(expression, ast.Expr)
            and isinstance(expression.value, ast.Constant)
            and isinstance(expression.value.value, str)
        ):
            expressions[id(expression)] = expression
    for expression in sorted(
        expressions.values(),
        key=lambda item: item.lineno,
        reverse=True,
    ):
        content = str(expression.value.value)
        if "\\" in content or '"""' in content:
            continue
        cleaned = inspect.cleandoc(content)
        content_lines = [line.rstrip() for line in cleaned.splitlines()]
        if not content_lines:
            continue
        summary_lines = textwrap.wrap(
            content_lines[0],
            width=max(48, 92 - int(expression.col_offset or 0)),
            break_long_words=False,
            break_on_hyphens=False,
        ) or [content_lines[0]]
        content_lines = [*summary_lines, *content_lines[1:]]
        wrapped_content: list[str] = []
        available_width = max(48, 92 - int(expression.col_offset or 0))
        for content_line in content_lines:
            if not content_line.lstrip().startswith(":"):
                stripped = content_line.lstrip()
                prose_prefix = content_line[: len(content_line) - len(stripped)]
                if (
                    len(content_line) > available_width
                    and stripped
                    and not stripped.startswith(("-", "*", ">>>", "..", "|", "@", "```", "#"))
                ):
                    wrapped_content.extend(
                        textwrap.wrap(
                            stripped,
                            width=available_width,
                            initial_indent=prose_prefix,
                            subsequent_indent=prose_prefix,
                            break_long_words=False,
                            break_on_hyphens=False,
                        ) or [content_line]
                    )
                else:
                    wrapped_content.append(content_line)
                continue
            wrapped_content.extend(
                textwrap.wrap(
                    content_line.strip(),
                    width=available_width,
                    subsequent_indent="    ",
                    break_long_words=False,
                    break_on_hyphens=False,
                )
                or [content_line]
            )
        content_lines = wrapped_content
        first_field = next(
            (
                index
                for index, line in enumerate(content_lines)
                if line.lstrip().startswith(":")
            ),
            -1,
        )
        if first_field > 0 and content_lines[first_field - 1].strip():
            content_lines.insert(first_field, "")
        indent = " " * int(expression.col_offset or 0)
        if len(content_lines) == 1:
            rendered = [f'{indent}"""{content_lines[0]}"""']
        else:
            rendered = [f'{indent}"""{content_lines[0]}']
            rendered.extend(
                indent + line if line else ""
                for line in content_lines[1:]
            )
            rendered.append(f'{indent}"""')
        start = expression.lineno - 1
        end = int(expression.end_lineno or expression.lineno)
        lines[start:end] = rendered
    return "\n".join(lines).rstrip() + "\n"


def _split_python_parameters(parameters: str) -> list[str]:
    """Split one generated signature without breaking nested expressions.

    :param parameters: text between the signature parentheses
    :return: ordered top-level parameter fragments
    """

    values: list[str] = []
    start = 0
    depth = 0
    quote = ""
    escaped = False
    for index, character in enumerate(parameters):
        if quote:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = ""
            continue
        if character in {'"', "'"}:
            quote = character
        elif character in "([{":
            depth += 1
        elif character in ")]}":
            depth = max(0, depth - 1)
        elif character == "," and depth == 0:
            values.append(parameters[start:index].strip())
            start = index + 1
    tail = parameters[start:].strip()
    if tail:
        values.append(tail)
    return values


def _format_generated_function_signatures(source: str) -> str:
    """Normalize default spacing and wrap long one-line signatures.

    :param source: parseable Python source
    :return: source with stable generated signatures
    """

    formatted: list[str] = []
    pattern = re.compile(
        r"^(?P<indent>\s*)(?P<async>async\s+)?def\s+"
        r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\((?P<params>.*)\)"
        r"(?P<return>\s*->\s*.+)?\s*:\s*$"
    )
    for line in source.splitlines():
        match = pattern.match(line)
        if match is None:
            formatted.append(line)
            continue
        parameters = _split_python_parameters(match.group("params"))
        normalized: list[str] = []
        for parameter in parameters:
            assignment = re.match(r"^(.*?)(?<![=!<>])=(?!=)(.*)$", parameter)
            normalized.append(
                f"{assignment.group(1).rstrip()} = {assignment.group(2).lstrip()}"
                if assignment
                else parameter
            )
        prefix = (
            f"{match.group('indent')}{match.group('async') or ''}"
            f"def {match.group('name')}"
        )
        suffix = match.group("return") or ""
        single_line = f"{prefix}({', '.join(normalized)}){suffix}:"
        if len(single_line) <= 100:
            formatted.append(single_line)
            continue
        formatted.append(prefix + "(")
        formatted.extend(
            f"{match.group('indent')}    {parameter},"
            for parameter in normalized
        )
        formatted.append(f"{match.group('indent')}){suffix}:")
    return "\n".join(formatted).rstrip() + "\n"


def _format_generated_long_signature_annotations(source: str) -> str:
    """Wrap individual long annotation lines in multiline signatures."""

    def render_subscript(
        node: ast.Subscript, *, prefix: str, indent: int
    ) -> list[str] | None:
        opening = prefix + ast.unparse(node.value) + "["
        if len(opening) > 100:
            return None
        elements = (
            node.slice.elts
            if isinstance(node.slice, ast.Tuple)
            else [node.slice]
        )
        wrapped = [opening]
        for element in elements:
            suffix = "," if isinstance(node.slice, ast.Tuple) else ""
            child_prefix = " " * (indent + 4)
            child_line = child_prefix + ast.unparse(element) + suffix
            if len(child_line) <= 100:
                wrapped.append(child_line)
            elif isinstance(element, ast.Subscript):
                child = render_subscript(
                    element, prefix=child_prefix, indent=indent + 4
                )
                if child is None:
                    return None
                child[-1] += suffix
                wrapped.extend(child)
            else:
                return None
        wrapped.append(" " * indent + "]")
        return wrapped

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    lines = source.splitlines()
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        arguments = [
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
        ]
        for argument in arguments:
            annotation = argument.annotation
            if annotation is None or argument.lineno != annotation.end_lineno:
                continue
            index = argument.lineno - 1
            line = lines[index]
            if len(line) <= 100:
                continue
            match = re.match(
                rf"(?P<indent>\s+){re.escape(argument.arg)}:\s*",
                line,
            )
            if match is None or annotation.lineno != annotation.end_lineno:
                continue
            indent = match.group("indent")
            annotation_text = line[
                annotation.col_offset:annotation.end_col_offset
            ]
            suffix = line[annotation.end_col_offset:].strip()
            if not suffix or not (suffix.startswith("=") or suffix.startswith(",")):
                continue
            closing_suffix = " " + suffix if suffix.startswith("=") else suffix
            replacement = [
                f"{indent}{argument.arg}: (",
                f"{indent}    {annotation_text}",
                f"{indent}){closing_suffix}",
            ]
            if max(map(len, replacement)) <= 100:
                lines[index] = "\n".join(replacement)
            elif isinstance(annotation, ast.Subscript):
                replacement = render_subscript(
                    annotation,
                    prefix=f"{indent}{argument.arg}: ",
                    indent=len(indent),
                )
                if replacement is not None:
                    replacement[-1] += closing_suffix
                    candidate = list(lines)
                    candidate[index] = "\n".join(replacement)
                    try:
                        candidate_tree = ast.parse("\n".join(candidate) + "\n")
                    except SyntaxError:
                        candidate_tree = None
                    if candidate_tree is not None and ast.dump(
                        tree, include_attributes=False
                    ) == ast.dump(candidate_tree, include_attributes=False):
                        lines[index] = candidate[index]
    return "\n".join(lines).rstrip() + "\n"


def _format_generated_long_constant_mappings(source: str) -> str:
    """Wrap long top-level constant mappings without changing their AST.

    :param source: Parseable Python source.
    :return: Source with long call-valued constant entries expanded.
    """

    formatted: list[str] = []
    for line in source.splitlines():
        if len(line) <= 100 or not re.match(r"^[A-Z][A-Z0-9_]*\s*=\s*\{", line):
            formatted.append(line)
            continue
        try:
            statement = ast.parse(line).body[0]
        except SyntaxError:
            formatted.append(line)
            continue
        if not (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and isinstance(statement.value, ast.Dict)
            and all(key is not None for key in statement.value.keys)
        ):
            formatted.append(line)
            continue
        target = statement.targets[0].id
        replacement = [f"{target} = {{"]
        for key, value in zip(statement.value.keys, statement.value.values):
            key_text = ast.unparse(key)
            if isinstance(value, ast.Call):
                replacement.append(
                    f"    {key_text}: {ast.unparse(value.func)}("
                )
                replacement.extend(
                    f"        {ast.unparse(argument)},"
                    for argument in value.args
                )
                replacement.extend(
                    f"        {keyword.arg}={ast.unparse(keyword.value)},"
                    for keyword in value.keywords
                    if keyword.arg is not None
                )
                replacement.append("    ),")
            else:
                replacement.append(f"    {key_text}: {ast.unparse(value)},")
        replacement.append("}")
        formatted.extend(replacement)
    return "\n".join(formatted).rstrip() + "\n"


def _render_generated_dict(
    value: ast.Dict,
    *,
    prefix: str,
    indent: int,
) -> list[str]:
    """Render a generated dictionary with one reviewable entry per line.

    :param value: Dictionary expression to render.
    :param prefix: Text preceding the dictionary opening brace.
    :param indent: Indentation of the containing statement.
    :return: Rendered source lines.
    """

    lines = [prefix + "{"]
    child_indent = " " * (indent + 4)
    for key, item in zip(value.keys, value.values):
        if key is None:
            lines.append(f"{child_indent}**{ast.unparse(item)},")
            continue
        entry_prefix = f"{child_indent}{ast.unparse(key)}: "
        if isinstance(item, ast.Dict):
            nested = _render_generated_dict(
                item,
                prefix=entry_prefix,
                indent=indent + 4,
            )
            nested[-1] += ","
            lines.extend(nested)
        elif isinstance(item, ast.IfExp) and len(
            entry_prefix + ast.unparse(item) + ","
        ) > 100:
            lines.extend([
                entry_prefix + "(",
                child_indent + "    " + ast.unparse(item.body),
                child_indent + "    if " + ast.unparse(item.test),
                child_indent + "    else " + ast.unparse(item.orelse),
                child_indent + "),",
            ])
        else:
            lines.append(f"{entry_prefix}{ast.unparse(item)},")
    lines.append(" " * indent + "}")
    return lines


def wrap_delimited_expressions(source, width=100):
    """Break at real Python delimiters only. Never alter string or comment contents."""
    import io
    import tokenize

    output = []
    for line in source.splitlines(keepends=True):
        if len(line.rstrip("\r\n")) <= width:
            output.append(line)
            continue
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(line).readline))
        except (tokenize.TokenError, IndentationError, SyntaxError):
            output.append(line)
            continue
        depth, start = 0, 0
        indent = " " * (len(line) - len(line.lstrip()) + 4)
        breaks = []
        for token in tokens:
            if token.type != tokenize.OP:
                continue
            if token.string in ("(", "[", "{"):
                depth += 1
            elif token.string in (")", "]", "}"):
                depth -= 1
            if depth > 0 and token.string in ("(", "[", "{", ","):
                breaks.append(token.end[1])
        chunks = []
        while len(line[start:].rstrip()) + (len(indent) if start else 0) > width:
            end = start + width - (len(indent) if start else 0)
            cut = max((n for n in breaks if start < n <= end), default=None)
            if cut is None:
                break
            chunks.append(line[start:cut].strip() if start else line[:cut].rstrip())
            start = cut
        chunks.append(line[start:].lstrip() if start else line)
        output.append(("\n" + indent).join(chunks))
    revised = "".join(output)
    if revised != source:
        try:
            if ast.dump(ast.parse(source)) == ast.dump(ast.parse(revised)):
                return revised
        except (SyntaxError, ValueError, RecursionError):
            pass
    return source


def _wrap_preserves_statement(
    statement: ast.stmt, wrapped: list[str], indent_text: str,
) -> bool:
    """Parse a proposed line wrap inside a function and compare syntax without locations."""
    try:
        parsed = ast.parse(
            "def _wrapper():\n"
            + "\n".join("    " + part[len(indent_text):] for part in wrapped)
        ).body[0].body[0]
    except SyntaxError:
        return False
    return ast.dump(statement, include_attributes=False) == ast.dump(
        parsed, include_attributes=False
    )


def _format_generated_long_statements(source: str) -> str:
    """Wrap long generated returns and comprehension assignments.

    :param source: Parseable Python source.
    :return: Source with common long AST statements expanded.
    """

    def render_boolean_expression(
        expression: ast.AST, indent: str, prefix: str = ""
    ) -> list[str]:
        """Recursively wrap nested boolean terms without changing precedence."""

        inline = indent + prefix + ast.unparse(expression)
        if isinstance(expression, ast.BoolOp):
            inline = indent + prefix + "(" + ast.unparse(expression) + ")"
        if (
            len(inline) > 100
            and isinstance(expression, ast.Call)
            and isinstance(expression.func, ast.Name)
            and expression.func.id in {"all", "any"}
            and len(expression.args) == 1
            and not expression.keywords
            and isinstance(expression.args[0], ast.GeneratorExp)
            and len(expression.args[0].generators) == 1
            and not expression.args[0].generators[0].is_async
        ):
            generator = expression.args[0]
            clause = generator.generators[0]
            return [
                indent + prefix + expression.func.id + "(",
                indent + "    " + ast.unparse(generator.elt),
                indent + "    for " + ast.unparse(clause.target)
                + " in " + ast.unparse(clause.iter),
                *(
                    indent + "    if " + ast.unparse(condition)
                    for condition in clause.ifs
                ),
                indent + ")",
            ]
        if len(inline) > 100 and isinstance(expression, ast.UnaryOp) and isinstance(
            expression.op, ast.Not
        ) and isinstance(expression.operand, ast.BoolOp):
            return [
                indent + prefix + "not (",
                *render_boolean_expression(expression.operand, indent + "    "),
                indent + ")",
            ]
        if (
            len(inline) > 100
            and isinstance(expression, ast.Compare)
            and len(expression.ops) == len(expression.comparators) == 1
            and isinstance(expression.left, ast.BinOp)
        ):
            binary_symbols = {
                ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/",
                ast.FloorDiv: "//", ast.Mod: "%", ast.Pow: "**",
            }
            comparison_symbols = {
                ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=",
                ast.Gt: ">", ast.GtE: ">=", ast.Is: "is", ast.IsNot: "is not",
                ast.In: "in", ast.NotIn: "not in",
            }
            binary = binary_symbols.get(type(expression.left.op))
            comparison = comparison_symbols.get(type(expression.ops[0]))
            if binary and comparison:
                nested = indent + "    "
                return [
                    indent + prefix + "(",
                    nested + ast.unparse(expression.left.left),
                    nested + binary + " " + ast.unparse(expression.left.right),
                    nested + comparison + " " + ast.unparse(expression.comparators[0]),
                    indent + ")",
                ]
        if len(inline) <= 100 or not isinstance(expression, ast.BoolOp):
            return [inline]
        operator = "and " if isinstance(expression.op, ast.And) else "or "
        nested = indent + "    "
        return [
            indent + prefix + "(",
            *(
                line
                for index, value in enumerate(expression.values)
                for line in render_boolean_expression(
                    value, nested, operator if index else ""
                )
            ),
            indent + ")",
        ]

    def render_nested_generator_call(
        expression: ast.AST, prefix: str, indent: int
    ) -> list[str] | None:
        """Expand a single-argument call chain around a generator expression."""

        if not isinstance(expression, ast.Call) or len(expression.args) != 1 or expression.keywords:
            return None
        argument = expression.args[0]
        opening = prefix + ast.unparse(expression.func) + "("
        inner_indent = indent + 4
        if isinstance(argument, ast.Call):
            inner = render_nested_generator_call(
                argument, " " * inner_indent, inner_indent
            )
        elif isinstance(argument, (ast.GeneratorExp, ast.ListComp)) and len(argument.generators) == 1:
            generator = argument.generators[0]
            if generator.is_async:
                return None
            element_indent = inner_indent + (4 if isinstance(argument, ast.ListComp) else 0)
            rendered_element = (
                _render_generated_dict(
                    argument.elt,
                    prefix=" " * element_indent,
                    indent=element_indent,
                )
                if isinstance(argument.elt, ast.Dict)
                else [
                    " " * element_indent + ast.unparse(argument.elt.func) + "(",
                    *(" " * (element_indent + 4) + ast.unparse(value) + ","
                      for value in argument.elt.args),
                    *(" " * (element_indent + 4) + keyword.arg + "="
                      + ast.unparse(keyword.value) + ","
                      for keyword in argument.elt.keywords),
                    " " * element_indent + ")",
                ] if isinstance(argument.elt, ast.Call)
                and all(keyword.arg is not None for keyword in argument.elt.keywords)
                else [" " * element_indent + ast.unparse(argument.elt)]
            )
            if isinstance(argument.elt, ast.IfExp):
                conditional = argument.elt
                nested_indent = element_indent + 4
                rendered_element = [
                    " " * element_indent + "(",
                    " " * nested_indent + ast.unparse(conditional.body),
                    *render_boolean_expression(conditional.test, " " * nested_indent, "if "),
                    " " * nested_indent + "else " + ast.unparse(conditional.orelse),
                    " " * element_indent + ")",
                ]
            for_clause = (
                " " * element_indent + "for " + ast.unparse(generator.target)
                + " in " + ast.unparse(generator.iter)
            )
            inner = (
                [" " * inner_indent + "[", *rendered_element, for_clause]
                if isinstance(argument, ast.ListComp)
                else [*rendered_element, for_clause]
            )
            for condition in generator.ifs:
                clause = " " * element_indent + "if " + ast.unparse(condition)
                if len(clause) <= 100 or not isinstance(condition, ast.BoolOp):
                    inner.append(clause)
                    continue
                operator = "and" if isinstance(condition.op, ast.And) else "or"
                inner.extend([
                    " " * element_indent + "if (",
                    " " * (element_indent + 4) + ast.unparse(condition.values[0]),
                    *(
                        " " * (element_indent + 4) + operator + " "
                        + ast.unparse(value)
                        for value in condition.values[1:]
                    ),
                    " " * element_indent + ")",
                ])
            if isinstance(argument, ast.ListComp):
                inner.append(" " * inner_indent + "]")
        else:
            return None
        if inner is None:
            return None
        return [opening, *inner, " " * indent + ")"]

    formatted: list[str] = []
    for line in source.splitlines():
        if len(line) <= 100:
            formatted.append(line)
            continue
        indent_text = line[: len(line) - len(line.lstrip())]
        stripped = line.strip()
        if stripped.startswith("while ") and stripped.endswith(":") and "#" not in line:
            try:
                parsed_while = ast.parse(
                    "def _wrapper():\n    " + stripped + "\n        pass"
                ).body[0].body[0]
                condition = parsed_while.test
                wrapped = [
                    indent_text + "while (",
                    *render_boolean_expression(condition, indent_text + "    "),
                    indent_text + "):",
                ]
                if max(map(len, wrapped)) <= 100:
                    formatted.extend(wrapped)
                    continue
            except (SyntaxError, ValueError):
                pass
        if (
            stripped.startswith(("if ", "elif "))
            and stripped.endswith(":")
            and "#" not in line
        ):
            try:
                keyword = "elif" if stripped.startswith("elif ") else "if"
                parseable_if = "if " + stripped[len(keyword) + 1:]
                original_if = ast.parse(
                    "def _wrapper():\n    " + parseable_if + "\n        pass"
                ).body[0].body[0]
                condition = original_if.test
                negated_aggregate = isinstance(condition, ast.UnaryOp) and isinstance(condition.op, ast.Not)
                aggregate_condition = condition.operand if negated_aggregate else condition
                if (
                    keyword == "if"
                    and isinstance(aggregate_condition, ast.Call)
                    and isinstance(aggregate_condition.func, ast.Name)
                    and aggregate_condition.func.id in {"any", "all"}
                    and len(aggregate_condition.args) == 1
                    and not aggregate_condition.keywords
                    and isinstance(aggregate_condition.args[0], ast.GeneratorExp)
                    and len(aggregate_condition.args[0].generators) == 1
                    and not aggregate_condition.args[0].generators[0].is_async
                ):
                    generator = aggregate_condition.args[0]
                    clause = generator.generators[0]
                    wrapped = [
                        indent_text + ("if not " if negated_aggregate else "if ") + aggregate_condition.func.id + "(",
                        *render_boolean_expression(generator.elt, indent_text + "    "),
                        indent_text + "    for " + ast.unparse(clause.target)
                        + " in " + ast.unparse(clause.iter),
                        *(
                            indent_text + "    if " + ast.unparse(test)
                            for test in clause.ifs
                        ),
                        indent_text + "):",
                    ]
                    if max(map(len, wrapped)) <= 100:
                        wrapped_if = ast.parse(
                            "def _wrapper():\n"
                            + "\n".join("    " + part for part in wrapped)
                            + "\n" + " " * (8 + len(indent_text)) + "pass"
                        ).body[0].body[0]
                        if ast.dump(condition, include_attributes=False) == ast.dump(
                            wrapped_if.test, include_attributes=False
                        ):
                            formatted.extend(wrapped)
                            continue
                if isinstance(condition, ast.BoolOp) or (
                    isinstance(condition, ast.UnaryOp)
                    and isinstance(condition.op, ast.Not)
                    and isinstance(condition.operand, ast.BoolOp)
                ):
                    recursive_wrapped = [
                        indent_text + keyword + " (",
                        *render_boolean_expression(condition, indent_text + "    "),
                        indent_text + "):",
                    ]
                    if max(map(len, recursive_wrapped)) <= 100:
                        recursive_source = "def _wrapper():\n" + "\n".join(
                            "    " + (
                                "if" + part[len(indent_text) + 4:]
                                if keyword == "elif" and index == 0
                                else part[len(indent_text):]
                            )
                            for index, part in enumerate(recursive_wrapped)
                        ) + "\n        pass"
                        recursive_if = ast.parse(recursive_source).body[0].body[0]
                        if ast.dump(condition, include_attributes=False) == ast.dump(
                            recursive_if.test, include_attributes=False
                        ):
                            formatted.extend(recursive_wrapped)
                            continue
                    if not isinstance(condition, ast.BoolOp):
                        formatted.append(line)
                        continue
                    operator = "and" if isinstance(condition.op, ast.And) else "or"
                    wrapped = [indent_text + keyword + " ("]
                    for index, value in enumerate(condition.values):
                        lead = indent_text + "    " + (operator + " " if index else "")
                        value_line = lead + "(" + ast.unparse(value) + ")"
                        nested_call = (
                            value.operand
                            if isinstance(value, ast.UnaryOp)
                            and isinstance(value.op, ast.Not)
                            else None
                        )
                        if len(value_line) > 100 and isinstance(value, ast.BoolOp):
                            nested_operator = (
                                "and" if isinstance(value.op, ast.And) else "or"
                            )
                            wrapped.append(lead + "(")
                            for nested_index, nested_value in enumerate(value.values):
                                nested_lead = (
                                    indent_text + "        "
                                    + (nested_operator + " " if nested_index else "")
                                )
                                nested_line = (
                                    nested_lead + "(" + ast.unparse(nested_value) + ")"
                                )
                                nested_call_lines = (
                                    render_nested_generator_call(
                                        nested_value, nested_lead, len(indent_text) + 8
                                    )
                                    if len(nested_line) > 100 else None
                                )
                                if (
                                    nested_call_lines
                                    and max(map(len, nested_call_lines)) <= 100
                                ):
                                    wrapped.extend(nested_call_lines)
                                else:
                                    wrapped.append(nested_line)
                            wrapped.append(indent_text + "    )")
                        elif (
                            len(value_line) > 100
                            and isinstance(value, ast.Compare)
                            and len(value.ops) == len(value.comparators) == 1
                            and isinstance(value.ops[0], (ast.In, ast.NotIn))
                            and isinstance(value.comparators[0], ast.SetComp)
                            and len(value.comparators[0].generators) == 1
                            and not value.comparators[0].generators[0].is_async
                            and not value.comparators[0].generators[0].ifs
                        ):
                            generator = value.comparators[0].generators[0]
                            operator_text = (
                                "not in" if isinstance(value.ops[0], ast.NotIn)
                                else "in"
                            )
                            wrapped.extend([
                                lead + "(",
                                indent_text + "        " + ast.unparse(value.left)
                                + " " + operator_text + " {",
                                indent_text + "            "
                                + ast.unparse(value.comparators[0].elt),
                                indent_text + "            for "
                                + ast.unparse(generator.target) + " in "
                                + ast.unparse(generator.iter),
                                indent_text + "        }",
                                indent_text + "    )",
                            ])
                        elif (
                            len(value_line) > 100
                            and isinstance(nested_call, ast.Call)
                            and isinstance(nested_call.func, ast.Name)
                            and nested_call.func.id in {"any", "all"}
                            and len(nested_call.args) == 1
                            and not nested_call.keywords
                            and isinstance(nested_call.args[0], ast.GeneratorExp)
                            and len(nested_call.args[0].generators) == 1
                            and not nested_call.args[0].generators[0].is_async
                        ):
                            generator = nested_call.args[0]
                            clause = generator.generators[0]
                            wrapped.extend([
                                lead + "(",
                                indent_text + "        not " + nested_call.func.id + "(",
                                indent_text + "            " + ast.unparse(generator.elt),
                                indent_text + "            for "
                                + ast.unparse(clause.target) + " in "
                                + ast.unparse(clause.iter),
                                *(
                                    indent_text + "            if " + ast.unparse(test)
                                    for test in clause.ifs
                                ),
                                indent_text + "        )",
                                indent_text + "    )",
                            ])
                        else:
                            wrapped.append(value_line)
                    wrapped.append(indent_text + "):")
                    rendered_if = ast.parse(
                        "def _wrapper():\n"
                        + "\n".join(
                            "    " + (
                                "if" + part[len(indent_text) + 4:]
                                if keyword == "elif" and index == 0
                                else part[len(indent_text):]
                            )
                            for index, part in enumerate(wrapped)
                        )
                        + "\n        pass"
                    ).body[0].body[0]
                    if (
                        max(map(len, wrapped)) <= 100
                        and ast.dump(condition, include_attributes=False)
                        == ast.dump(rendered_if.test, include_attributes=False)
                    ):
                        formatted.extend(wrapped)
                        continue
            except (SyntaxError, ValueError):
                pass
        if stripped.startswith("raise ") and "#" not in line:
            try:
                raised = ast.parse(stripped).body[0]
                call = raised.exc if isinstance(raised, ast.Raise) else None
                if (
                    isinstance(call, ast.Call)
                    and len(call.args) == 1
                    and not call.keywords
                    and isinstance(call.args[0], ast.Constant)
                    and isinstance(call.args[0].value, str)
                ):
                    message = call.args[0].value
                    pieces = re.findall(r"\S+\s*", message)
                    chunks: list[str] = []
                    current = ""
                    for piece in pieces:
                        if current and len(indent_text + "    " + repr(current + piece)) > 100:
                            chunks.append(current)
                            current = piece
                        else:
                            current += piece
                    if current:
                        chunks.append(current)
                    wrapped_raise = [
                        indent_text + "raise " + ast.unparse(call.func) + "(",
                        *(indent_text + "    " + repr(chunk) for chunk in chunks),
                        indent_text + ")",
                    ]
                    if len(chunks) > 1 and max(map(len, wrapped_raise)) <= 100:
                        parsed_raise = ast.parse("\n".join(
                            part[len(indent_text):] for part in wrapped_raise
                        )).body[0]
                        if ast.dump(raised, include_attributes=False) == ast.dump(
                            parsed_raise, include_attributes=False
                        ):
                            formatted.extend(wrapped_raise)
                            continue
            except (SyntaxError, ValueError):
                pass
        try:
            parsed = ast.parse(
                "def _wrapper():\n    " + stripped
                if stripped.startswith("return ") else stripped
            )
            if not parsed.body:
                formatted.append(line)
                continue
            statement = (
                parsed.body[0].body[0]
                if stripped.startswith("return ") else parsed.body[0]
            )
        except SyntaxError:
            formatted.append(line)
            continue
        if (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Attribute)
            and statement.value.func.attr == "append"
            and len(statement.value.args) == 1
            and isinstance(statement.value.args[0], ast.Dict)
            and not statement.value.keywords
            and "#" not in line
        ):
            wrapped = [
                *_render_generated_dict(
                    statement.value.args[0],
                    prefix=indent_text + ast.unparse(statement.value.func) + "(",
                    indent=len(indent_text) + 4,
                ),
                indent_text + ")",
            ]
            if max(map(len, wrapped)) <= 100:
                if _wrap_preserves_statement(statement, wrapped, indent_text):
                    formatted.extend(wrapped)
                    continue
        if (
            isinstance(statement, ast.Raise)
            and isinstance(statement.exc, ast.Call)
            and len(statement.exc.args) == 1
            and not statement.exc.keywords
            and isinstance(statement.exc.args[0], ast.JoinedStr)
            and statement.cause is None
            and "#" not in line
        ):
            fragments: list[str] = []
            for part in statement.exc.args[0].values:
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    fragments.extend(
                        repr(part.value[start:start + 60])
                        for start in range(0, len(part.value), 60)
                    )
                else:
                    fragments.append(ast.unparse(ast.JoinedStr(values=[part])))
            wrapped = [
                indent_text + "raise " + ast.unparse(statement.exc.func) + "(",
                *(indent_text + "    " + fragment for fragment in fragments),
                indent_text + ")",
            ]
            if len(fragments) > 1 and all(len(part) <= 100 for part in wrapped):
                if _wrap_preserves_statement(statement, wrapped, indent_text):
                    formatted.extend(wrapped)
                    continue
        if (
            isinstance(statement, ast.Raise)
            and isinstance(statement.exc, ast.Call)
            and "#" not in line
        ):
            call = statement.exc
            cause_suffix = (
                " from " + ast.unparse(statement.cause)
                if statement.cause is not None else ""
            )
            wrapped = [
                indent_text + "raise " + ast.unparse(call.func) + "(",
                *(
                    indent_text + "    " + ast.unparse(argument) + ","
                    for argument in call.args
                ),
                *(
                    indent_text + "    " + keyword.arg + "="
                    + ast.unparse(keyword.value) + ","
                    for keyword in call.keywords
                    if keyword.arg is not None
                ),
                indent_text + ")" + cause_suffix,
            ]
            if all(len(part) <= 100 for part in wrapped):
                if _wrap_preserves_statement(statement, wrapped, indent_text):
                    formatted.extend(wrapped)
                    continue
        if isinstance(statement, ast.Return) and isinstance(statement.value, ast.Dict):
            formatted.extend(_render_generated_dict(
                statement.value,
                prefix=indent_text + "return ",
                indent=len(indent_text),
            ))
            continue
        if (
            isinstance(statement, ast.Return)
            and isinstance(statement.value, ast.BoolOp)
            and "#" not in line
        ):
            wrapped = [
                indent_text + "return (",
                *render_boolean_expression(statement.value, indent_text + "    "),
                indent_text + ")",
            ]
            if all(len(part) <= 100 for part in wrapped):
                if _wrap_preserves_statement(statement, wrapped, indent_text):
                    formatted.extend(wrapped)
                    continue
        if (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Dict)
            and "#" not in line
        ):
            wrapped = _render_generated_dict(
                statement.value,
                prefix=indent_text,
                indent=len(indent_text),
            )
            if all(len(part) <= 100 for part in wrapped):
                try:
                    rendered = ast.parse(
                        textwrap.dedent("\n".join(wrapped))
                    ).body[0]
                except SyntaxError:
                    rendered = None
                if rendered is not None and ast.dump(
                    statement, include_attributes=False
                ) == ast.dump(rendered, include_attributes=False):
                    formatted.extend(wrapped)
                    continue
        if (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and len(statement.value.args) == 1
            and not statement.value.keywords
            and isinstance(statement.value.args[0], ast.Dict)
            and "#" not in line
        ):
            call = statement.value
            wrapped = [
                indent_text + ast.unparse(call.func) + "(",
                *_render_generated_dict(
                    call.args[0],
                    prefix=indent_text + "    ",
                    indent=len(indent_text) + 4,
                ),
                indent_text + ")",
            ]
            if all(len(part) <= 100 for part in wrapped):
                try:
                    wrapped_statement = ast.parse(
                        "def _wrapper():\n"
                        + "\n".join("    " + part[len(indent_text):] for part in wrapped)
                    ).body[0].body[0]
                except SyntaxError:
                    wrapped_statement = None
                if wrapped_statement is not None and ast.dump(
                    statement, include_attributes=False
                ) == ast.dump(wrapped_statement, include_attributes=False):
                    formatted.extend(wrapped)
                    continue
        if (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and (statement.value.args or statement.value.keywords)
            and all(keyword.arg is not None for keyword in statement.value.keywords)
            and "#" not in line
        ):
            call = statement.value
            wrapped = [
                indent_text + ast.unparse(call.func) + "(",
                *(
                    indent_text + "    " + ast.unparse(argument) + ","
                    for argument in call.args
                ),
                *(
                    indent_text + "    " + keyword.arg + "="
                    + ast.unparse(keyword.value) + ","
                    for keyword in call.keywords
                ),
                indent_text + ")",
            ]
            if all(len(part) <= 100 for part in wrapped):
                if _wrap_preserves_statement(statement, wrapped, indent_text):
                    formatted.extend(wrapped)
                    continue
        if (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and len(statement.value.args) == 1
            and not statement.value.keywords
            and "#" not in line
        ):
            call = statement.value
            wrapped = [
                indent_text + ast.unparse(call.func) + "(",
                indent_text + "    " + ast.unparse(call.args[0]) + ",",
                indent_text + ")",
            ]
            if all(len(part) <= 100 for part in wrapped):
                if _wrap_preserves_statement(statement, wrapped, indent_text):
                    formatted.extend(wrapped)
                    continue
        if isinstance(statement, ast.Return) and "#" not in line:
            outer_call = statement.value
            chained_inner = (
                outer_call.func.value
                if isinstance(outer_call, ast.Call)
                and isinstance(outer_call.func, ast.Attribute)
                and isinstance(outer_call.func.value, ast.Call)
                else None
            )
            if (
                isinstance(chained_inner, ast.Call)
                and all(keyword.arg is not None for keyword in chained_inner.keywords)
                and all(keyword.arg is not None for keyword in outer_call.keywords)
            ):
                rendered_arguments: list[str] = []
                for argument in chained_inner.args:
                    if isinstance(argument, ast.Dict):
                        rendered_dict = _render_generated_dict(
                            argument,
                            prefix=indent_text + "    ",
                            indent=len(indent_text) + 4,
                        )
                        rendered_dict[-1] += ","
                        rendered_arguments.extend(rendered_dict)
                    else:
                        rendered_arguments.append(
                            indent_text + "    " + ast.unparse(argument) + ","
                        )
                rendered_arguments.extend(
                    indent_text + "    " + keyword.arg + "="
                    + ast.unparse(keyword.value) + ","
                    for keyword in chained_inner.keywords
                )
                chained = [
                    indent_text + "return " + ast.unparse(chained_inner.func) + "(",
                    *rendered_arguments,
                    indent_text + ")." + outer_call.func.attr + "(",
                    *(
                        indent_text + "    " + ast.unparse(argument) + ","
                        for argument in outer_call.args
                    ),
                    *(
                        indent_text + "    " + keyword.arg + "="
                        + ast.unparse(keyword.value) + ","
                        for keyword in outer_call.keywords
                    ),
                    indent_text + ")",
                ]
                if all(len(part) <= 100 for part in chained):
                    try:
                        rendered_statement = ast.parse(
                            "def _wrapper():\n"
                            + "\n".join(
                                "    " + part[len(indent_text):]
                                for part in chained
                            )
                        ).body[0].body[0]
                    except SyntaxError:
                        rendered_statement = None
                    if rendered_statement is not None and ast.dump(
                        statement, include_attributes=False
                    ) == ast.dump(rendered_statement, include_attributes=False):
                        formatted.extend(chained)
                        continue
            nested = render_nested_generator_call(
                statement.value, indent_text + "return ", len(indent_text)
            )
            if nested is not None and all(len(part) <= 100 for part in nested):
                try:
                    original_ast = ast.dump(statement, include_attributes=False)
                    rendered_ast = ast.dump(
                        ast.parse(
                            "def _wrapper():\n"
                            + "\n".join("    " + part[len(indent_text):] for part in nested)
                        ).body[0].body[0],
                        include_attributes=False,
                    )
                except SyntaxError:
                    rendered_ast = ""
                if original_ast == rendered_ast:
                    formatted.extend(nested)
                    continue
        if isinstance(statement, ast.Return) and isinstance(
            statement.value,
            (ast.ListComp, ast.SetComp, ast.GeneratorExp),
        ):
            expression = statement.value
            generator = expression.generators[0]
            opening, closing = (
                ("[", "]") if isinstance(expression, ast.ListComp)
                else ("{", "}") if isinstance(expression, ast.SetComp)
                else ("(", ")")
            )
            formatted.extend([
                indent_text + "return " + opening,
                f"{indent_text}    {ast.unparse(expression.elt)}",
                f"{indent_text}    for {ast.unparse(generator.target)} "
                f"in {ast.unparse(generator.iter)}",
                *(
                    f"{indent_text}    if {ast.unparse(condition)}"
                    for condition in generator.ifs
                ),
                indent_text + closing,
            ])
            continue
        if (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and isinstance(statement.value, ast.Dict)
            and "#" not in line
        ):
            assignment_prefix = (
                f"{indent_text}{statement.target.id}: "
                f"{ast.unparse(statement.annotation)} = "
            )
            wrapped = _render_generated_dict(
                statement.value,
                prefix=assignment_prefix,
                indent=len(indent_text),
            )
            if all(len(part) <= 100 for part in wrapped):
                if _wrap_preserves_statement(statement, wrapped, indent_text):
                    formatted.extend(wrapped)
                    continue
        if (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], (ast.Name, ast.Tuple, ast.List, ast.Subscript, ast.Attribute))
        ):
            assignment_prefix = f"{indent_text}{ast.unparse(statement.targets[0])} = "
            if isinstance(statement.value, ast.DictComp) and "#" not in line:
                comp = statement.value
                wrapped = [assignment_prefix + "{",
                           f"{indent_text}    {ast.unparse(comp.key)}: {ast.unparse(comp.value)}"]
                for clause in comp.generators:
                    wrapped.append(indent_text + "    " + ast.unparse(clause).strip())
                wrapped.append(indent_text + "}")
                if all(len(part) <= 100 for part in wrapped):
                    try:
                        block = "\n".join(part[len(indent_text):] for part in wrapped)
                        output, = ast.parse(block).body
                        if ast.dump(output) == ast.dump(statement):
                            formatted.extend(wrapped)
                            continue
                    except (SyntaxError, ValueError):
                        pass
            if isinstance(statement.value, ast.IfExp) and "#" not in line:
                expression = statement.value
                wrapped = [
                    assignment_prefix + "(",
                    indent_text + "    " + ast.unparse(expression.body),
                    indent_text + "    if " + ast.unparse(expression.test),
                    indent_text + "    else " + ast.unparse(expression.orelse),
                    indent_text + ")",
                ]
                if all(len(part) <= 100 for part in wrapped):
                    if _wrap_preserves_statement(statement, wrapped, indent_text):
                        formatted.extend(wrapped)
                        continue
            if isinstance(statement.value, ast.Dict) and "#" not in line:
                wrapped = _render_generated_dict(
                    statement.value,
                    prefix=assignment_prefix,
                    indent=len(indent_text),
                )
                if all(len(part) <= 100 for part in wrapped):
                    if _wrap_preserves_statement(statement, wrapped, indent_text):
                        formatted.extend(wrapped)
                        continue
            if isinstance(statement.value, (ast.List, ast.Tuple)) and "#" not in line:
                opening, closing = (
                    ("[", "]") if isinstance(statement.value, ast.List) else ("(", ")")
                )
                wrapped = [
                    assignment_prefix + opening,
                    *(
                        indent_text + "    " + ast.unparse(item) + ","
                        for item in statement.value.elts
                    ),
                    indent_text + closing,
                ]
                if all(len(part) <= 100 for part in wrapped):
                    if _wrap_preserves_statement(statement, wrapped, indent_text):
                        formatted.extend(wrapped)
                        continue
            if isinstance(statement.value, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
                generator = statement.value.generators[0]
                opening, closing = (
                    ("[", "]") if isinstance(statement.value, ast.ListComp)
                    else ("{", "}") if isinstance(statement.value, ast.SetComp)
                    else ("(", ")")
                )
                formatted.extend([
                    assignment_prefix + opening,
                    f"{indent_text}    {ast.unparse(statement.value.elt)}",
                    f"{indent_text}    for {ast.unparse(generator.target)} "
                    f"in {ast.unparse(generator.iter)}",
                    *(
                        f"{indent_text}    if {ast.unparse(condition)}"
                        for condition in generator.ifs
                    ),
                    indent_text + closing,
                ])
                continue
            if (
                isinstance(statement.value, ast.Call)
                and isinstance(statement.value.func, ast.Attribute)
                and (len(statement.value.args) > 1 or statement.value.keywords)
            ):
                formatted.extend([
                    assignment_prefix + ast.unparse(statement.value.func) + "(",
                    *(
                        f"{indent_text}    {ast.unparse(argument)},"
                        for argument in statement.value.args
                    ),
                    *(
                        f"{indent_text}    {keyword.arg}="
                        f"{ast.unparse(keyword.value)},"
                        for keyword in statement.value.keywords
                        if keyword.arg
                    ),
                    indent_text + ")",
                ])
                continue
            if (
                isinstance(statement.value, ast.Call)
                and len(statement.value.args) == 1
                and isinstance(statement.value.args[0], ast.GeneratorExp)
            ):
                generator_expression = statement.value.args[0]
                generator = generator_expression.generators[0]
                formatted.extend([
                    assignment_prefix + ast.unparse(statement.value.func) + "(",
                    f"{indent_text}    {ast.unparse(generator_expression.elt)}",
                    f"{indent_text}    for {ast.unparse(generator.target)} "
                    f"in {ast.unparse(generator.iter)}",
                    *(
                        f"{indent_text}    if {ast.unparse(condition)}"
                        for condition in generator.ifs
                    ),
                    indent_text + ")",
                ])
                continue
            if (
                isinstance(statement.value, ast.Call)
                and statement.value.args
                and isinstance(statement.value.args[0], ast.GeneratorExp)
                and len(statement.value.args[0].generators) == 1
                and not statement.value.keywords
                and "#" not in line
            ):
                call = statement.value
                generator = call.args[0].generators[0]
                if not generator.is_async:
                    wrapped = [
                        assignment_prefix + ast.unparse(call.func) + "(",
                        indent_text + "    (",
                        indent_text + "        " + ast.unparse(call.args[0].elt),
                        indent_text + "        for " + ast.unparse(generator.target)
                        + " in " + ast.unparse(generator.iter),
                        *(
                            indent_text + "        if " + ast.unparse(condition)
                            for condition in generator.ifs
                        ),
                        indent_text + "    ),",
                        *(
                            indent_text + "    " + ast.unparse(argument) + ","
                            for argument in call.args[1:]
                        ),
                        indent_text + ")",
                    ]
                    if all(len(part) <= 100 for part in wrapped):
                        if _wrap_preserves_statement(statement, wrapped, indent_text):
                            formatted.extend(wrapped)
                            continue
            wrapped_expression = [
                assignment_prefix + "(",
                indent_text + "    " + ast.unparse(statement.value),
                indent_text + ")",
            ]
            if "#" not in line and all(len(part) <= 100 for part in wrapped_expression):
                if _wrap_preserves_statement(statement, wrapped_expression, indent_text):
                    formatted.extend(wrapped_expression)
                    continue
        formatted.append(line)
    return "\n".join(formatted).rstrip() + "\n"


def _format_generated_long_call_prefixes(source: str) -> str:
    """Split long assignment call prefixes without changing executable syntax."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    lines = source.splitlines()
    assignments = sorted(
        (
            node for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call)
            and int(node.end_lineno or node.lineno) > node.lineno
        ),
        key=lambda node: node.lineno,
        reverse=True,
    )
    for statement in assignments:
        start = statement.lineno - 1
        end = int(statement.end_lineno or statement.lineno) - 1
        first_line = lines[start]
        indent = first_line[: len(first_line) - len(first_line.lstrip())]
        target = statement.targets[0].id
        if (
            len(first_line) <= 100
            or not first_line.strip().endswith("(")
            or not first_line.strip().startswith(target + " = ")
            or lines[end].strip() != ")"
            or "#" in first_line
        ):
            continue
        replacement = [
            f"{indent}{target} = (",
            f"{indent}    {ast.unparse(statement.value.func)}(",
        ]
        if max(map(len, replacement)) > 100:
            member = statement.value.func
            imported = member.value if isinstance(member, ast.Attribute) else None
            if not (
                isinstance(imported, ast.Call)
                and isinstance(imported.func, ast.Name)
                and imported.func.id == "__import__"
            ):
                continue
            replacement = [
                f"{indent}{target} = (",
                f"{indent}    __import__(",
                *(f"{indent}        {ast.unparse(argument)}," for argument in imported.args),
                *(
                    f"{indent}        {keyword.arg}={ast.unparse(keyword.value)},"
                    for keyword in imported.keywords if keyword.arg is not None
                ),
                f"{indent}    ).{member.attr}(",
            ]
            if max(map(len, replacement)) > 100:
                continue
        candidate = list(lines)
        candidate[start] = "\n".join(replacement)
        candidate[end] += "\n" + indent + ")"
        try:
            candidate_tree = ast.parse("\n".join(candidate) + "\n")
        except SyntaxError:
            continue
        if ast.dump(tree, include_attributes=False) == ast.dump(
            candidate_tree, include_attributes=False
        ):
            lines = candidate
    return "\n".join(lines).rstrip() + "\n"


def format_project_edit_generated_python(
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Normalize complete generated Python files before final validation."""

    updated = list(generated_files)
    fixes: list[str] = []
    for index, (path_text, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path_text)
            has_redundant_suite_indent = any(
                node.body
                and int(node.body[0].col_offset or 0) > int(node.col_offset or 0) + 4
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            )
            if has_redundant_suite_indent:
                encoding_line = (
                    source.splitlines()[0]
                    if re.match(r"^#.*coding[:=]", source)
                    else ""
                )
                formatted = ast.unparse(tree).rstrip() + "\n"
                if encoding_line:
                    formatted = encoding_line + "\n" + formatted
            else:
                formatted = source.rstrip() + "\n"
            formatted_tree = ast.parse(formatted, filename=path_text)
            lines = formatted.splitlines()
            top_imports = [
                node for node in formatted_tree.body
                if isinstance(node, (ast.Import, ast.ImportFrom))
            ]
            if top_imports:
                import_lines = [ast.unparse(node) for node in top_imports]
                import_lines.sort(
                    key=lambda line: (
                        0 if line.startswith("from __future__") else
                        1 if (
                            line.split()[1].split(".", 1)[0]
                            if line.startswith(("import ", "from "))
                            else ""
                        ) in getattr(sys, "stdlib_module_names", sys.builtin_module_names) else 2,
                        0 if line.startswith("import ") else 1,
                        line,
                    )
                )
                start = top_imports[0].lineno - 1
                end = int(top_imports[-1].end_lineno or top_imports[-1].lineno)
                lines[start:end] = import_lines
                formatted_tree = ast.parse("\n".join(lines) + "\n", filename=path_text)
            for node in sorted(
                (
                    node for node in formatted_tree.body
                    if not isinstance(node, (ast.Import, ast.ImportFrom))
                ),
                key=lambda item: item.lineno,
                reverse=True,
            ):
                insertion = node.lineno - 1
                while insertion > 0 and not lines[insertion - 1].strip():
                    del lines[insertion - 1]
                    insertion -= 1
                lines[insertion:insertion] = ["", ""]
            formatted = "\n".join(lines).rstrip() + "\n"
            formatted = _format_generated_docstring_layout(formatted)
            formatted = _format_generated_function_signatures(formatted)
            formatted = _format_generated_long_signature_annotations(formatted)
            formatted = _format_generated_long_constant_mappings(formatted)
            formatted = _format_generated_long_statements(formatted)
            formatted = _format_generated_long_call_prefixes(formatted)
            if not re.match(r"^#.*coding[:=]", source):
                formatted = formatted.lstrip("\n")
            compile(ast.parse(formatted, filename=path_text), path_text, "exec")
        except (SyntaxError, ValueError):
            continue
        if formatted != source:
            updated[index] = (path_text, original, formatted)
            fixes.append(f"{Path(path_text).name}: normalized generated Python formatting")
    return updated, fixes
