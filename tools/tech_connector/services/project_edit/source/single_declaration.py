"""Constrain a direct code response to one already approved declaration."""
from __future__ import annotations

import ast
import re


def input_owner(source, request):
    """Ground an implicit replacement in unique input names from the approved file."""
    from ...prompt.request_evidence import mask_literals, request_evidence

    text = mask_literals(request)
    if request_evidence(request).declarations(source) or re.search(
        r"\b(?:new|add|create|define|write|rename|extract|introduce)\b.{0,48}"
        r"\b(?:method|function|class|helper|module|wrapper|api)s?\b", text, re.I
    ):
        return None
    words = set(re.findall(r"\b[A-Za-z_]\w{2,}\b", text))
    matches = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef):
            return None  # could refer to a method
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = node.args
            hits = words.intersection(a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs])
            if hits:
                matches.append((node.name, hits))
    if len(matches) == 1 and len(matches[0][1]) >= 2:
        owner = direct_owner(source, request, bound=[matches[0][0]])
        if owner is None:
            return None
        body = owner.body[1:] if ast.get_docstring(owner) is not None else owner.body
        # Input mentions are insufficient authority to bypass resolution of
        # existing business logic, even when only one signature matches.
        if len(body) == 1:
            stmt = body[0]
            if isinstance(stmt, ast.Pass) or (
                    isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
                    and stmt.value.value is Ellipsis):
                return owner
            if isinstance(stmt, ast.Return) and (
                    stmt.value is None or isinstance(stmt.value, ast.Constant) and stmt.value.value is None
                    or isinstance(stmt.value, (ast.List, ast.Tuple)) and not stmt.value.elts
                    or isinstance(stmt.value, ast.Dict) and not stmt.value.keys):
                return owner
    return None


def direct_owner(source, request, *, bound=()):
    """Keep an approved or already resolved owner attached to its source declaration."""
    from ...prompt.request_evidence import request_evidence
    from ...explicit_edit_scope_service import protected_declarations

    candidates = request_evidence(request).declarations(source)
    if bound:
        if len(bound) != 1 or any(fn.name not in bound for fn in candidates):
            return None
        candidates = [fn for fn in ast.parse(source).body
                      if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                      and fn.name in bound]
    if protected_declarations(request, [fn.name for fn in candidates]):
        return None
    if len(candidates) != 1:
        return None
    fn = candidates[0]
    if isinstance(fn, ast.ClassDef) or fn.decorator_list or getattr(fn, "type_params", None):
        return None
    return fn


def writer_source(source, owner, request, *, revision=""):
    """Show unreferenced neighbors as signatures, never as examples of current behavior."""
    module = ast.parse(source)
    declarations = (ast.FunctionDef, ast.AsyncFunctionDef)
    names = {node.name for node in module.body if isinstance(node, declarations)}
    if len(names) < 2:
        return source
    keep = {owner.name}
    # A common noun can name both a field and an unrelated neighbor. Require
    # syntactic or verbal evidence of a callable for a dependency outside the AST.
    for name in names:
        term = re.escape(name)
        if re.search(rf"\b{term}\s*\(|\x60{term}\x60|"
                     rf"(?i:\b(?:call|use|via|invoke|using|function|helper|reuse|from)\s+(?:the\s+)?){term}\b",
                     request):
            keep.add(name)
    pending = list(module.body)
    if revision:
        # A valid edit can introduce calls absent from the original stub.
        # Resolve their transitive library dependencies from actual source.
        try:
            pending.append(ast.parse(revision))
        except (ValueError, SyntaxError):
            return source
    while pending:
        item = pending.pop()
        if isinstance(item, declarations) and item.name not in keep and not item.decorator_list:
            continue
        used = {node.id for node in ast.walk(item) if isinstance(node, ast.Name)}
        if used.intersection({"globals", "locals", "getattr", "eval", "exec"}):
            return source
        new = (used & names) - keep
        if new:
            keep.update(new)
            pending.extend(n for n in module.body if isinstance(n, declarations) and n.name in new)
    lines = source.splitlines(keepends=True)
    for node in reversed(module.body):
        if (isinstance(node, declarations) and node.name not in keep and not node.decorator_list
                and node.body and node.body[0].lineno > node.lineno):
            start = node.body[0].lineno - 1
            if lines[start][:node.body[0].col_offset].strip():
                continue
            lines[start:node.end_lineno] = [" " * node.body[0].col_offset + "...  # unrelated body omitted\n"]
    return "".join(lines)


def single_change(path, fn, response, *, original="", extract=None, findings=None, rejected=None):
    """Wrap exactly one replacement with the original interface, or decline it."""
    code = response.strip()
    fence = re.fullmatch(r"```(?:python|py)?\s*\n(.*?)\n```", code, flags=re.S)
    if fence:
        code = fence.group(1).strip()
    if original and extract:
        code = extract(original, code, fn.name)
    try:
        body = ast.parse(code).body
    except (SyntaxError, ValueError, RecursionError) as exc:
        if findings is not None:
            if isinstance(exc, SyntaxError):
                findings.append(f"SyntaxError on line {exc.lineno}: {exc.msg}. "
                                f"Source: {(exc.text or '').strip()[:200]}")
            else:
                findings.append(type(exc).__name__)
        return None
    if len(body) != 1 or type(body[0]) is not type(fn):
        if rejected is not None:
            rejected.add("scope")
        if findings is not None:
            others = [getattr(item, "name", type(item).__name__) for item in body
                      if not (type(item) is type(fn) and item.name == fn.name)]
            findings.append(f"Expected one declaration of {fn.name}, received {len(body)} "
                            f"top-level statements. Inline any extra definitions: {', '.join(others[:8])}.")
        return None
    replacement = body[0]
    if (replacement.name != fn.name or replacement.decorator_list
            or getattr(replacement, "type_params", None)
            or ast.dump(fn.args) != ast.dump(replacement.args)
            or (ast.dump(fn.returns) if fn.returns else None)
            != (ast.dump(replacement.returns) if replacement.returns else None)):
        if rejected is not None:
            rejected.add("interface")
        if findings is not None:
            findings.append(f"The declaration of {replacement.name} does not match the "
                            f"approved name, parameters, annotations or decorators of {fn.name}.")
        return None
    return {"action": "propose_changes", "changes": [
        {"action": "replace_symbol", "target_symbol": fn.name, "path": path, "new_content": code}
    ]}
