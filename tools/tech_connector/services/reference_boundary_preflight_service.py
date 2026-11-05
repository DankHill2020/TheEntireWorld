"""Keep reference-only fixture checks available after model audits rewrite a harness."""
from __future__ import annotations
import ast
from tech_connector.services.executable_reference_service import reference_fixture_source
from tech_connector.services.reference_fixture_preflight_service import reference_fixture_preflight


def preflight_reference_bound_harness(source: str, files: list[tuple[str,str,str]],
                                      reference_source: str) -> list[str]:
    """Check repaired tests against the current reference without executing production.

    :param source: Audited disposable harness, unchanged by this function.
    :param files: Candidate public interfaces used only for alias verification.
    :param reference_source: Previously validated independent reference program.
    :return: Fixture errors; a missing reference leaves existing behavior unchanged.
    """
    if not reference_source:
        return []
    try:
        tree=ast.parse(source)
        prefix=ast.parse(reference_fixture_source(reference_source)).body
    except SyntaxError:
        return ['Independent reference fixture preflight could not parse the repaired harness.']
    def uses_patch(node: ast.AST) -> bool:
        return any(isinstance(item, ast.Call) and (
            isinstance(item.func, ast.Name) and item.func.id in {'patch', 'patch_object'}
            or isinstance(item.func, ast.Attribute) and item.func.attr in {'patch', 'object'}
            and 'patch' in ast.unparse(item.func)) for item in ast.walk(node))
    # Delegation tests intentionally patch collaborators. They still run in
    # the real harness, but cannot validate reference-only arithmetic. Keep
    # independent non-mock tests eligible instead of skipping the whole suite.
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        if any(isinstance(child, ast.FunctionDef) and child.name in
               {'setUp', 'setUpClass'} and uses_patch(child) for child in node.body):
            node.body = [ast.Pass()]
        else:
            node.body = [child for child in node.body if not (
                isinstance(child, ast.FunctionDef) and child.name.startswith('test_')
                and uses_patch(child))] or [ast.Pass()]
    index=next((i for i,node in enumerate(tree.body) if isinstance(node,ast.ClassDef)
        and any(isinstance(child,ast.FunctionDef) and child.name.startswith('test_')
                for child in node.body)),None)
    if index is None:
        return []  # No non-mock reference fixture is eligible; full checks still apply.
    # Insert after any previous reference loader and future imports. Every
    # verified target alias is rebound by the isolated preflight after this.
    tree.body[index:index]=prefix
    prepared=ast.unparse(ast.fix_missing_locations(tree))
    return reference_fixture_preflight(prepared,files)
