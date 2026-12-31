"""Bounded, side-effect-free numeric subscript updates during source review."""
import pytest

from tech_connector.services.prompt.literal_function_probe import observe_literal_calls


def _trace(body, argument="{}"):
    code = "def sample(data):\n    " + body.replace("\n", "\n    ")
    row, = observe_literal_calls(code, "sample", [f"sample({argument})"])
    return row.observed


def test_accumulation_on_local_slots_and_owned_shallow_copies():
    body = """totals = {}
for name, n in data:
    if name not in totals:
        totals[name] = 0
    totals[name] += n
return totals"""
    assert _trace(body, "[('b', 3), ('a', 1.5), ('b', -2)]") == "{'b': 1, 'a': 1.5}"
    assert _trace("out = list(data)\nout[-1] *= 3\nreturn out, data", "[1, 2]") == "([1, 6], [1, 2])"
    assert _trace("out = dict(data)\nout['k'] -= 2\nreturn out, data",
                  "{'k': 7}") == "({'k': 5}, {'k': 7})"


def test_receiver_slot_is_read_before_rhs_and_index_evaluates_once():
    body = """items = [7, 4]
indices = [1, 0]
items[indices.pop()] += indices.pop()
return items, indices"""
    assert _trace(body) == "([8, 4], [])"
    assert _trace("out = {'x': 8}\nout['x'] /= out.pop('x')\nreturn out") == "{'x': 1.0}"


@pytest.mark.parametrize("body,argument", [
    ("data[0] += 1", "[1]"),
    ("copy = data\ncopy['x'] += 2", "{'x': 4}"),
    ("copy = list(data)\nnested = copy[0]\nnested[0] += 1", "[[5]]"),
    ("tmp = [1]\nother = tmp\nother[0] += 1", "{}"),
    ("tmp = [1]\nother = {'x': (tmp,)}\ntmp[0] += 1", "{}"),
    ("tmp = [1]\nother = {}\ntmp[0] += len(other.setdefault('x', tmp))", "{}"),
    ("tmp = [1]\nfor item in tmp:\n    tmp[0] += item", "{}"),
    ("tmp = {'a': 1}\nfor k in tmp.keys():\n    tmp[k] += 1", "{}"),
    ("tmp = [[1]]\ntmp[0][0] += 1", "{}"),
    ("tmp = [[1]]\ntmp[0] += [2]", "{}"),
    ("tmp = [2]\ntmp[0] += True", "{}"),
    ("tmp = [False]\ntmp[0] += 1", "{}"),
    ("tmp = [1]\ntmp[0] *= 1e16", "{}"),
    ("tmp = [1e10]\ntmp[0] *= 1e10", "{}"),
    ("tmp = [1]\ntmp[:] += [2]", "{}"),
    ("tmp = [1]\ntmp[data.pop()] += 2", "[0]"),
    ("tmp = [1]\ntmp[0] += data.pop()", "[4]"),
    ("tmp = [1]\ntmp[0] += custom()", "{}"),
    ("tmp = [1]\nif False:\n    tmp[0][1] += 2", "{}"),
])
def test_numeric_slot_updates_reject_unsafe_targets_and_values(body, argument):
    with pytest.raises(ValueError):
        _trace(body + "\nreturn data", argument)


def test_missing_or_invalid_slots_do_not_produce_fabricated_observations():
    with pytest.raises(KeyError):
        _trace("tmp = {}\ntmp[3] += 2\nreturn tmp")
    with pytest.raises(IndexError):
        _trace("tmp = []\ntmp[0] += 2\nreturn tmp")
    with pytest.raises(ZeroDivisionError):
        _trace("tmp = [1]\ntmp[0] /= 0\nreturn tmp")
