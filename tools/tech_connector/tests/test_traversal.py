import ast
import random

import pytest

from tech_connector.services.project_edit.source import input_coverage, traversal
from tech_connector.services.prompt.literal_function_probe import observe_literal_calls


@pytest.mark.parametrize("parameters,returns",[
    ("connections: dict","tuple"),
    ("controls: list, children_by_id: dict","list"),
    ("links: dict, hidden: set, seeds: list","list")])
def test_directed_walk_policy_combinations(parameters, returns):
    fn = ast.parse(f"def expand({parameters}) -> {returns}: pass").body[0]
    rng = random.Random(313)
    options = traversal.operators(fn)
    for _ in range(48):
        plan = {k:rng.choice(values) for k,values in options.items()}
        source = input_coverage.complete_body(fn,"",traversal.emit(fn,plan))
        probes = traversal.checks(fn,plan,"Expand links.")
        rows = observe_literal_calls(source,"expand",[p["example"] for p in probes],check_types=True)
        assert [x.observed for x in rows] == [p["expected"] for p in probes]


def test_relative_role_order_in_both_directions():
    from tech_connector.services.prompt.role_order import first_role
    roles = {"start":{"load"}, "end":{"display"}}
    assert first_role("Display after load.", roles) == "start"
    assert first_role("Display before load.", roles) == "end"
    assert first_role("Do not display before load.", roles) is None
    assert first_role("Load before display. Display before load.", roles) is None
    fn = ast.parse("def expand(links: dict) -> list: pass").body[0]
    for expected, sentence in [("on entry before children", "Export parents prior to children."),
                               ("on exit after children", "Export the container after its descendants.")]:
        options = traversal.bind(fn, sentence)
        assert options["emit"] == [expected]
        schema = traversal.contract(options, [sentence])
        assert "emit" not in schema["properties"]
        reply = {k: v[0] for k, v in options.items() if len(v) > 1}
        reply.update(evidence=sentence, supported=True)
        assert traversal.unpack(fn, [sentence], reply, options)["emit"] == expected
    assert traversal.bind(fn, "Process the tree.") == traversal.operators(fn)


def test_containers_do_not_imply_a_graph():
    fn = ast.parse("def combine(prices: dict, products: list, tags: set) -> tuple: pass").body[0]
    assert traversal.operators(fn)
    assert not traversal.bind(fn, "Apply the price table to each product. Return totals in source order.")
    assert not traversal.bind(fn, 'Use the value "tree" as a display label.')
    assert traversal.bind(fn, "Visit the dependency tree from each product.")


def test_hidden_scene_node_can_omit_only_itself_or_an_entire_subtree():
    fn = ast.parse("def expand(links: dict, hidden: set, seeds: list) -> list: pass").body[0]
    plan = {k:v[0] for k,v in traversal.operators(fn).items()}
    plan["start"] = "only from seeds"
    children = {"world":["a","b"],"a":["light"],"light":[],"b":[]}
    assert traversal.visit(plan,children,["world"],{"a"}) == ["world","b"]
    plan["members"] = "hide node but visit children"
    assert traversal.visit(plan,children,["world"],{"a"}) == ["world","light","b"]
    with pytest.raises(ValueError):
        traversal.emit(fn,dict(plan,order="unregistered"))
