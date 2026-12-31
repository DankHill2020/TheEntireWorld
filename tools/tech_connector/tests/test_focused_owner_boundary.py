"""A single symbol cannot introduce unrelated module-level declarations."""
import pytest

from tech_connector.services.project_edit_tool_loop_service import _normalize_changes


def normalize(tmp_path, content, symbol="scale"):
    path = tmp_path / "owner.py"
    path.write_text("def scale(x): return x\n\ndef current(): return 17\n", encoding="utf8")
    reasons = []
    result = _normalize_changes(tmp_path, {path}, [
        dict(action="replace_symbol", path=path.name, target_symbol=symbol, new_content=content)
    ], reasons)
    return result, reasons


@pytest.mark.parametrize("content", [
    "def scale(x): return x\n\ndef _other(): return 1",
    "def scale(x): return 2*x\n\ndef current(): return 18",
    "def scale(x): return x\n\ncurrent = None",
    "def current(): return 19",
    "def scale(x): return 2*x\n\nrun()",
])
def test_extra_scope_rejected_before_review(tmp_path, content):
    assert normalize(tmp_path, content) == (None, ["replacement_outside_symbol"])


def test_whole_file_echo_with_unchanged_neighbor_retains_local_helper(tmp_path):
    owner = "def scale(x):\n    def twice(y): return y*2\n    return twice(x)"
    changed, reasons = normalize(tmp_path, owner + "\n\ndef current(): return 17")
    assert not reasons and changed[0]["new_content"] == owner
