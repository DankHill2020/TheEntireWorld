"""Negative scope and signature tests for direct edits."""
import pytest

from tech_connector.services.project_edit.source.single_declaration import direct_owner, single_change

SOURCE = "def brighten(a: int, b: int = 2) -> int:\n    return a + b"
OWNER = direct_owner(SOURCE, "Update brighten.")


@pytest.mark.parametrize("code", [
    SOURCE.replace("brighten", "darken"),
    SOURCE.replace("int = 2", "int = 3"),
    SOURCE.replace("int", "float"),
    SOURCE.replace("def ", "async def "),
    "@decorate\n" + SOURCE,
    SOURCE + "\nrun()",
    SOURCE + "\n" + SOURCE,
    "import os\n" + SOURCE,
    "def brighten(",
    "Example:\n" + SOURCE,
])
def test_invalid_response_does_not_become_edit(code):
    assert single_change("unit.py", OWNER, code) is None


def test_whole_module_requires_unchanged_siblings():
    from tech_connector.services.project_edit_tool_loop_service import _extract_echoed_owner
    module = SOURCE + "\ndef sibling(): return 8"
    changed = module.replace("a + b", "a - b")
    kwargs = dict(original=module, extract=_extract_echoed_owner)
    assert single_change("unit.py", OWNER, changed.replace("return 8", "return 9"), **kwargs) is None
    reply = single_change("unit.py", OWNER, f"```python\n{changed}\n```", **kwargs)
    assert reply["changes"][0]["new_content"] == SOURCE.replace("a + b", "a - b")


def test_comprehension_reflow_preserves_the_tree():
    import ast
    from tech_connector.services.project_edit.source.formatting import _format_generated_long_statements

    line = ("transformed = {key: sum(v for v in values if v >= threshold) "
            "for key, values in readings_by_channel.items() if values}")
    formatted = _format_generated_long_statements(line)
    assert max(map(len, formatted.splitlines())) <= 100
    assert ast.dump(ast.parse(line)) == ast.dump(ast.parse(formatted))


def test_reflow_preserves_unpacking_targets():
    import ast
    from tech_connector.services.project_edit.source.formatting import _format_generated_long_statements
    line = ("invoice_number, outstanding_balance, region, status = "
            "records[max(number for number in records if number < latest_invoice)]")
    formatted = _format_generated_long_statements(line)
    assert max(map(len, formatted.splitlines())) <= 100
    assert ast.dump(ast.parse(line)) == ast.dump(ast.parse(formatted))


def test_bind_only_named_unique_declaration():
    assert direct_owner(SOURCE, "Update brighten_all") is None
    assert direct_owner(SOURCE + "\n" + SOURCE, "Update brighten") is None
    assert direct_owner(SOURCE + "\ndef draw(): pass", "Update brighten and draw") is None
    assert direct_owner("@cached\n" + SOURCE, "Update brighten") is None
    wrapped = single_change("unit.py", OWNER, "```python\n" + SOURCE + "\n```")
    assert wrapped["changes"] == [{"action":"replace_symbol","path":"unit.py",
                                  "target_symbol":"brighten","new_content":SOURCE}]
