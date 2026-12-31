"""Resolve explicitly mentioned local dependency interfaces without adding edit targets."""
from __future__ import annotations
import ast
import re
from pathlib import Path


def _named_modules(prompt: str):
    """Yield literal project-relative module names, never suffixes of other paths."""
    pattern = r"(?<![\w./\\:])([A-Za-z_]\w*(?:/[A-Za-z_]\w*)+\.py)(?![\w/\\])"
    return dict.fromkeys(re.findall(pattern, prompt.replace("\\", "/")))


def _nearby_modules(prompt: str, owner: Path):
    """Decline ambiguous imports instead of taking the first matching basename."""
    for relative in _named_modules(prompt):
        candidates = set()
        for parent in list(owner.parents)[:8]:
            path = parent / relative
            if path.is_file() and path.resolve() == path:
                candidates.add(path)
        if len(candidates) == 1 and owner not in candidates:
            yield relative, candidates.pop()


def _explicit_references(prompt: str):
    """Recognize affirmative read instructions and their contiguous path lists."""
    from tech_connector.services.prompt.request_evidence import mask_literals

    text = prompt.replace("\\", "/")
    marker = re.compile(
        r"(?:^|[.;\n])\s*(?:[-*]\s+)?(?:please\s+)?"
        r"(?:(?:use\s+(?:the\s+)?)?read[- ]only\b(?:\s+(?:references?|files?)\b)?"
        r"|(?:read|consult|inspect)\b(?:\s+(?:the\s+)?(?:files?|references?)\b)?)"
        r"(?:[ \t]*:[ \t]*|[ \t]+)", re.I,
    )
    path = re.compile(
        r"""(?P<quote>['"\x60]?)(?:\./)?(?P<path>[a-z_][\w-]*(?:/[a-z_][\w-]*)*\.py)"""
        r"(?P=quote)(?=$|[\s,;]|\.(?:$|\s))", re.I,
    )
    separator = re.compile(r"(?:[ \t]*,[ \t]*(?:and[ \t]+)?|[ \t]+and[ \t]+)", re.I)
    # Locate directives outside quoted text and code. Match only the paths
    # immediately governed by each directive in the original unmasked text.
    for instruction in marker.finditer(mask_literals(text)):
        if re.search(r"(?:\bdo not|\bdon['’]t|\bnever|\bavoid)\s*:?[ \t]*$", text[:instruction.start()], re.I):
            continue
        explicit = bool(re.search(r"read[- ]only", instruction.group(), re.I))
        position = instruction.end()
        while match := path.match(text, position):
            # A following clause may mention a second file for a different
            # purpose. A list continuation must end as a path or context note.
            if position != instruction.end() and not re.match(
                r"[ \t]*(?:$|[.;,\n]|and\b|for\s+context\b|as\s+(?:a\s+)?(?:reference|read[- ]only)\b)",
                text[match.end():], re.I,
            ):
                break
            yield Path(match["path"]), explicit
            join = separator.match(text, match.end())
            if not join:
                break
            position = join.end()


class ReferenceBudgetExceeded(ValueError):
    """A requested dependency would exceed the caller's approved byte budget."""


def read_only_project_sources(
    root: Path, prompt: str, targets: set[Path], *, max_bytes: int
) -> dict[Path, bytes]:
    """Load explicitly designated read-only Python references under the project root.

    A path occurrence, import, or generated plan alone does not authorize staging
    another file. Keep the original bytes so evidence can be checked after the turn.
    """
    sources = {}
    for relative, explicit in _explicit_references(prompt):
        if relative in targets and not explicit:
            continue
        if relative in targets or relative.parts[0].casefold() == "_tc_validation":
            raise ValueError("Read-only reference overlaps a writable path")
        if relative in sources:
            continue
        path = root / relative
        if path.resolve() != path or not path.is_file():
            raise ValueError("Read-only reference must be an existing local project file")
        if path.stat().st_size > max_bytes:
            raise ReferenceBudgetExceeded("Read-only references exceed the preview workspace budget")
        with path.open("rb") as stream:
            data = stream.read(max_bytes + 1)
        max_bytes -= len(data)
        if max_bytes < 0:
            raise ReferenceBudgetExceeded("Read-only references exceed the preview workspace budget")
        data.decode("utf-8-sig")
        sources[relative] = data
    return sources


def dependency_interfaces(prompt: str, owner_path: str) -> str:
    """Return verified import evidence for explicitly named nearby Python modules.

    :param prompt: User request containing relative Python paths.
    :param owner_path: Existing repair target path.
    :return: Verified import and signature evidence; dependency files remain unchanged.
    """
    owner=Path(owner_path).resolve();evidence=[]
    for relative, path in _nearby_modules(prompt, owner):
        try:tree=ast.parse(path.read_text(encoding='utf-8'))
        except (OSError,SyntaxError,UnicodeError):continue
        module=relative[:-3].replace('/','.')
        for node in tree.body:
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and not node.name.startswith('_'):
                evidence.append(f'Verified read-only dependency: from {module} import {node.name}; signature {node.name}({ast.unparse(node.args)}). Import inside the replacement function if module imports cannot be changed.')
    return '\n'.join(evidence)[:6000]

def original_dependency_sources(prompt: str, files: list[tuple[str,str,str]], owner: str) -> list[dict[str,str]]:
    """Read original dependency definitions while excluding candidate owner code.

    :param prompt: Request naming local dependency modules.
    :param files: Original and candidate overlay sources.
    :param owner: Candidate function whose implementation is excluded.
    :return: Original dependency definitions for independent modeling.
    """
    originals={Path(path).resolve():original for path,original,_ in files};result=[]
    for owner_path,original,candidate in files:
        try:has_owner=any(isinstance(node,ast.FunctionDef) and node.name==owner for node in ast.parse(candidate).body)
        except SyntaxError:continue
        if not has_owner:continue
        base=Path(owner_path).resolve()
        for relative, path in _nearby_modules(prompt, base):
            if path in originals:
                continue
            try:
                source=path.read_text(encoding='utf-8')
                definitions=[ast.unparse(node) for node in ast.parse(source).body if isinstance(node,ast.FunctionDef) and not node.name.startswith('_') and node.name!=owner]
            except (OSError,SyntaxError,UnicodeError):continue
            if definitions:result.append({'module':relative[:-3].replace('/','.'),'original_definitions':'\n\n'.join(definitions)[:5000]})
    return result
