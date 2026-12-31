import ast
import pytest
from tech_connector.services.prompt.literal_function_probe import observe_literal_calls, TraceUnavailable
from tech_connector.services.prompt.request_evidence import tie_precedence
from tech_connector.services.project_edit.source.tuple_contracts import bind_literals


def test_aliases_in_nested_outputs():
    args = ["f({'data': [{'k': 1}]})"]
    with pytest.raises(TraceUnavailable, match="aliases"):
        observe_literal_calls("def f(a): return dict(a)","f",args,request="Return a detached snapshot.")
    src = "def f(a):\n    from copy import deepcopy\n    return deepcopy(a)"
    rows = observe_literal_calls(src,"f",args,request="Return a detached snapshot.")
    assert rows[0].observed=="{'data': [{'k': 1}]}"
    for replacement in ["from other import deepcopy", "from .copy import deepcopy",
                         "from copy import deepcopy as custom", "from copy import deepcopy, copy"]:
        with pytest.raises(TraceUnavailable):
            observe_literal_calls(src.replace("from copy import deepcopy",replacement),"f",args)


def test_preserve_named_row_bindings_and_types():
    fn = ast.parse("def calc(query:str, things:list, config:dict): pass").body[0]
    result = bind_literals(fn,"Things are (params,tag).",{
        "config":"{'q': [0]}", "query":"0", "things":"[{'tag': 2, 'params': {'v': [3]}}]"})
    assert result=={"config":"{'q': [0]}", "query":"'0'", "things":"[({'v': [3]}, 2)]"}


def test_residual_order_is_not_a_tie_breaker():
    assert tie_precedence("Archived last for equal lengths, preserve input order otherwise.")[1]=="last"
    assert not tie_precedence("Never put archived last for equal lengths.")
    assert not tie_precedence("Take the first item.")


def test_compound_sort_key_constant_comparison():
    src = "def f(rows): return sorted(rows,key=lambda r: (-r[1], r[0] == 'X'))"
    rows = observe_literal_calls(src,"f",["f([('X',4), ('A',4), ('B',2)])"])
    assert rows[0].observed=="[('A', 4), ('X', 4), ('B', 2)]"

