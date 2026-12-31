"""Read-only local calculations use the same input, scope and cost limits as their caller."""
import pytest

from tech_connector.services.prompt.literal_function_probe import observe_literal_calls


def observe(source, *examples):
    return [row.observed for row in observe_literal_calls(source, "measure", examples)]


def test_helper_uses_current_closure_and_isolates_frame_locals():
    source = '''
def measure(rows):
    weight = 1
    total = 100
    def weighted(offset: int) -> int:
        """Compute a weighted sum."""
        total = offset
        for x, y in rows:
            total += x * y * weight
        return total
    first = weighted(1)
    weight = 2
    return first, weighted(0), total
'''
    assert observe(source, "measure([(2, 3), (1, 4)])", "measure([])") == [
        "(11, 20, 100)", "(1, 0, 100)"
    ]


def test_early_return_and_shadowing_do_not_escape_between_calls():
    source = '''
def measure(rows):
    base = 50
    def first_above(base):
        for value in rows:
            if value > base:
                return value
        return 0
    return first_above(2), first_above(5), base
'''
    assert observe(source, "measure([1, 4, 8])") == ["(4, 8, 50)"]


@pytest.mark.parametrize("declarations", [
    "def local(a):\n        return a\n        return local(a)",
    "def local(a):\n        if False:\n            a.append(4)\n        return 1",
    "def local(a):\n        b = a\n        if False:\n            b[0] = 7\n        return 1",
    "def local(a):\n        return sum(x for x in a)",
    "def local(a):\n        return a",
    "def local(a):\n        return next(iter(set(a)))",
    "def local(a):\n        b = rows\n        rows = 3\n        return b[0]",
    "def local(a):\n        return a[0]\n    alias = local",
    "def local(a):\n        return a[0]\n    local = 2",
    "def local(len):\n        return 1",
    "def len(a):\n        return 0\n    def local(a):\n        return len(a)",
    "def other(a):\n        return 0\n    def local(a):\n        return other(a, a)",
    "def local(a):\n        def inner():\n            return 2\n        return 1",
    "@bad\n    def local(a):\n        return a[0]",
    "def local(a=1):\n        return a[0]",
    "def local(*a):\n        return 1",
])
def test_unverifiable_helpers_require_external_review(declarations):
    source = f"def measure(rows):\n    {declarations}\n    return local(rows)"
    with pytest.raises(ValueError):
        observe(source, "measure([1])")


def test_sibling_and_recursive_calls_use_lexical_bindings_and_owned_containers():
    source = """
def measure(rows):
    base = 3
    seen = []
    lookup = {}
    def scale(n):
        if n < 1:
            return base
        return 1 + scale(n - 1)
    def local(a):
        base = 7
        result = []
        for item in a:
            seen.append(item)
            lookup[item] = scale(item)
            result.append(lookup[item])
        return result
    return local(rows), seen
"""
    assert observe(source, "measure([0, 2])", "measure([1])") == ["([3, 5], [0, 2])", "([4], [1])"]
    for unsafe in (source.replace("seen = []", "seen = rows"),
                   source.replace("seen.append", "a.append"),
                   source.replace("lookup = {}", "lookup = rows[0]"),
                   source.replace("base = 7", "seen = a")):
        with pytest.raises(ValueError):
            observe(unsafe, "measure([])")


def test_helper_cannot_reset_shared_work_budget(monkeypatch):
    source = '''
def measure(rows):
    def count(items):
        total = 0
        for item in items:
            total += item
        return total
    total = 0
    for item in rows:
        total += count(rows[:])
    return total
'''
    assert observe(source, "measure([1, 2])") == ["6"]
    assert observe(source, f"measure({[1] * 50})") == ["2500"]
    from tech_connector.services.prompt import literal_function_probe as trace
    # Neither each child nor the outer loop gets a fresh CPU allowance.
    clock = iter([0.0, 4.0])
    monkeypatch.setattr(trace, "thread_time", lambda: next(clock))
    with pytest.raises(trace.TraceUnavailable, match="CPU"):
        observe(source, f"measure({[1] * 50})")
