from __future__ import annotations

import ast

from tech_connector.services.docstring_service import add_missing_docstrings


def _doc(source: str, name: str) -> str:
    tree = ast.parse(source)
    node = next(item for item in ast.walk(tree) if isinstance(item, ast.FunctionDef) and item.name == name)
    return ast.get_docstring(node) or ""


def test_generated_docstring_describes_every_argument_and_return_contract() -> None:
    source = """\
def export_asset(source_path: str, destination_path: str, overwrite: bool = False) -> str:
    if overwrite:
        return destination_path
    return source_path
"""

    result = add_missing_docstrings(source)

    assert result.changed
    doc = _doc(result.source, "export_asset")
    assert "Exports asset." in doc
    assert ":param source_path: Filesystem path of the source resource. Expected type: ``str``." in doc
    assert ":param destination_path: Filesystem path where the result is written. Expected type: ``str``." in doc
    assert (
        ":param overwrite: Whether an existing destination may be replaced. "
        "Expected type: ``bool``. Defaults to ``False``."
    ) in doc
    assert ":return: The asset produced by the function as ``str``." in doc


def test_vague_existing_contract_fields_are_upgraded_but_prose_is_preserved() -> None:
    source = '''\
def load_scene(path: str, timeout: float = 5.0):
    """Load a scene without changing the current selection.

    :param path: path
    :param timeout: Maximum wait in seconds.
    :return: result
    """
    return {"path": path, "timeout": timeout}
'''

    result = add_missing_docstrings(source)

    doc = _doc(result.source, "load_scene")
    assert "Load a scene without changing the current selection." in doc
    assert ":param path: Filesystem or project path to the target resource. Expected type: ``str``." in doc
    assert ":param timeout: Maximum wait in seconds." in doc
    assert ":return: The scene produced by the function." in doc


def test_side_effect_function_gets_an_explicit_none_description() -> None:
    result = add_missing_docstrings("def clear_cache(project_root):\n    project_root.clear()\n")
    doc = _doc(result.source, "clear_cache")
    assert ":param project_root: Root directory that bounds project discovery." in doc
    assert ":return: None. The function completes its work through side effects." in doc
