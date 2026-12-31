"""Check the bounded interpreter's loop-else semantics on non-benchmark inputs."""
import pytest
from tech_connector.services.prompt.literal_function_probe import observe_literal_calls


def trace(body, value):
    source = "def scan(values):\n    " + body.replace("\n", "\n    ")
    row, = observe_literal_calls(source, "scan", [f"scan({value!r})"])
    return row.observed


@pytest.mark.parametrize("loop", ["for x in list(values):", "while values:"])
def test_loop_else_only_after_normal_exhaustion(loop):
    body = f"""values = list(values)
{loop}
    if values.pop() < 0:
        break
else:
    return True
return False"""
    assert trace(body, []) == "True"
    assert trace(body, [1, 0]) == "True"
    assert trace(body, [-1, 2]) == "False"


def test_inner_else_break_exits_enclosing_loop():
    assert trace("""for x in values:
    while x > 0:
        break
    else:
        break
else:
    return True
return False""", [1, 0, 1]) == "False"


@pytest.mark.parametrize("body", [
    "return sorted(values, key=lambda x: x[0], reverse=True)",
    "items = list(values)\nitems.sort(reverse=True, key=lambda x: x[0])\nreturn items",
])
def test_reverse_preserves_tied_rows(body):
    assert trace(body, [(1, 2), (2, 3), (2, 5)]) == "[(2, 3), (2, 5), (1, 2)]"


@pytest.mark.parametrize("option", ["reverse=values", "reverse=1", "reverse=True, reverse=False", "other=True"])
def test_only_one_literal_boolean_reverse_is_supported(option):
    with pytest.raises(ValueError):
        trace(f"return sorted(values, {option})", [3, 1])


def test_argument_mutations_still_rejected_on_exhaustion():
    with pytest.raises(ValueError):
        trace("for x in values:\n    continue\nelse:\n    values.append(5)\nreturn values", [])
