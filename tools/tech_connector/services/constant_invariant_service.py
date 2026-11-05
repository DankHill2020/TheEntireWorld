"""Verify explicitly preserved immutable module constants without runtime tests."""
import ast
import re


def constant_invariant_status(requirement: str, files: list[tuple[str, str, str]]) -> str:
    """Classify an exact immutable constant preservation clause.

    :param requirement: Original requirement, not derived mechanic prose.
    :param files: Original and candidate module source overlay.
    :return: proven, changed, or unavailable when static proof cannot decide.
    """
    match = re.fullmatch(r'Keep\s+([A-Z][A-Z0-9_]*)\s+unchanged\.?', requirement.strip())
    if not match:
        return 'unavailable'
    name = match.group(1)

    def value(source: str):
        tree = ast.parse(source)
        declarations = [node for node in tree.body
                        if isinstance(node, (ast.Assign, ast.AnnAssign))
                        and isinstance(node.value, ast.Constant)
                        and any(isinstance(target, ast.Name) and target.id == name
                                for target in (node.targets if isinstance(node, ast.Assign) else [node.target]))]
        if len(declarations) != 1:
            return None
        writes = sum(isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
                     and node.id == name for node in ast.walk(tree))
        if writes != 1:
            return None
        return ast.dump(declarations[0].value, include_attributes=False)

    originals = []
    try:
        for _path, original, candidate in files:
            before = value(original)
            if before is not None:
                originals.append((before, value(candidate)))
    except (SyntaxError, ValueError):
        return 'unavailable'
    if len(originals) != 1:
        return 'unavailable'
    return 'proven' if originals[0][0] == originals[0][1] else 'changed'
