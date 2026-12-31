"""Offline replay of a cloud plan, independent calculation and review.

Only the model transport, scene context and external host are fixtures. Route
selection, dependency construction, execution and postconditions run normally.
"""
from __future__ import annotations

import copy
import json
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from reasoning_runtime.models import ModelProviderRoute, locked_model_provider_route
from tech_connector.engine.providers import ActionGraphProvider
from tech_connector.services import action_execution_engine as engine
from tech_connector.services import llm_router_service as router
from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route


REQUEST = (
    "In Blender, make the two selected display plinths twice as tall while keeping their bases exactly "
    "where they are. Keep the widths, materials and the rest of the scene untouched. Check the result "
    "from the front and tell me what changed."
)
SCENE = (
    "Synthetic scene measured in metres, Z up. Both selected boxes are unparented with centered origins, "
    "unit scale and zero rotation. East is at (2,0,0.5) with dimensions (1,1,1). West is at (-2,0,2) "
    "with dimensions (1,1,2). The backdrop is unselected."
)


def scene_context(*args, **kwargs):
    selection = {
        "application": "blender", "up_axis": "Z", "units": "metres",
        "selected_objects": [
            {"name": name, "location": [x, 0, z], "dimensions": [1, 1, height],
             "scale": [1, 1, 1], "rotation_euler": [0, 0, 0], "parent": ""}
            for name, x, z, height in (("East", 2, 0.5, 1), ("West", -2, 2, 2))
        ],
    }
    return [
        {"kind": "application_selection", "source": "fixture", "value": selection},
        {"kind": "development_context", "source": "request_context",
         "value": {"host": "blender", "description": SCENE, "application_selection": selection}},
    ], {}


def tools():
    def tool(name, description, inputs, outputs=None):
        row = {
            "name": name, "description": description, "read_only": outputs is not None,
            "input_schema": {"type": "object", "properties": inputs, "required": list(inputs),
                             "additionalProperties": False},
        }
        if outputs:
            row["output_schema"] = {"type": "object", "properties": outputs}
        return row

    vector = {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}}
    name = {"type": "string"}
    fields = {k: {"type": "number"} for k in ("x", "y", "z", "width", "depth", "height", "base_z")}
    fields.update(materials={"type": "string"}, other_objects={"type": "object"})
    return {"configured": True, "selected_server": "Sandbox", "tools": [
        tool("object_set_transform", "Set absolute world location and absolute scale on a named object.",
             {"name": name, "location": vector, "scale": vector}),
        tool("object_inspect", "Measure a single object by name using the current geometry, world transform "
             "and materials.", {"name": name}, fields),
        tool("view_orthographic", "Measure orthographic projected bounds for every visible object.",
             {"axis": {"type": "string", "enum": ["front", "side", "top"]}}, {"bounds": {"type": "object"}}),
    ]}


class Scene:
    """Use actual applied transforms for reads, including ignored and misdirected writes."""

    def __init__(self, fault):
        self.state = {
            name: {"location": loc, "scale": [1, 1, 1], "size": [1, 1, height], "material": "paint"}
            for name, loc, height in (("East", [2, 0, 0.5], 1), ("West", [-2, 0, 2], 2),
                                      ("Backdrop", [0, 5, 4], 8))
        }
        self.fault = fault
        self.writes = []
        self.front = {}

    def call_tool(self, server, tool, arguments, **kwargs):
        assert server == "Sandbox"
        target = arguments.get("name")
        if tool == "object_set_transform":
            self.writes.append(target)
            if self.fault != "ignored" or target != "West":
                self.state[target].update(location=arguments["location"], scale=arguments["scale"])
            if self.fault == "collateral":
                self.state["Backdrop"]["material"] = "incorrect"
            if self.fault == "material":
                self.state[target]["material"] = "incorrect"
            content = {}
        elif tool == "object_inspect":
            assert kwargs["require_read_only"]
            item = self.state[target]
            x, y, z = item["location"]
            width, depth, height = (a * b for a, b in zip(item["size"], item["scale"]))
            content = dict(x=x, y=y, z=z, width=width, depth=depth, height=height, base_z=z-height/2,
                           materials=item["material"], other_objects=copy.deepcopy(self.state["Backdrop"]))
            if self.fault == "misdirected" and self.writes:
                arguments = {"name": "Wrong object"}
        else:
            assert kwargs["require_read_only"] and tool == "view_orthographic" and arguments == {"axis": "front"}
            for key, row in self.state.items():
                half = row["size"][2] * row["scale"][2] / 2
                self.front[key] = [row["location"][2] - half, row["location"][2] + half]
            content = {"bounds": self.front}
        return dict(ok=True, server=server, tool=tool, arguments=arguments, status="completed",
                    read_only=bool(kwargs.get("require_read_only")), structured_content=content)


def independent_checks(initial, actions):
    """Derive expected values from the original scene outside the planning loop."""
    contracts = {}
    for name in ("East", "West"):
        row = initial[name]
        x, y, z = row["location"]
        width, depth, height = row["size"]
        expected = dict(x=x, y=y, z=z+height/2, width=width, depth=depth, height=height*2, base_z=z-height/2)
        writer, reader = [a for a in actions if a["args"]["arguments"].get("name") == name
                          and (a["type"] == "mcp_call_tool" or a.get("expected_outcomes"))]
        assert writer["args"]["tool"] == "object_set_transform" and reader["args"]["tool"] == "object_inspect"
        assert writer["args"]["arguments"] == dict(name=name, location=[x, y, z+height/2], scale=[1, 1, 2])
        comparisons = [{"path": "structured_content." + k, "equals": v} for k, v in expected.items()]
        assert reader["expected_outcomes"] == comparisons
        contracts[writer["id"]] = {
            "reader": reader["id"], "write_args": copy.deepcopy(writer["args"]),
            "read_args": copy.deepcopy(reader["args"]), "target_fields": {"name": "name"},
            "expected_outcomes": comparisons,
            "protected_fields": {"widths": "structured_content.width", "materials": "structured_content.materials",
                                 "rest of the scene": "structured_content.other_objects"},
        }
    return contracts


@pytest.fixture(scope="module")
def reviewed_graph():
    route = ModelProviderRoute("openai", "gpt-6-astra", cloud_active=True, transport="account")
    settings = {"planning_model": "openai:" + route.model, "auto_select_openai_model_by_depth": False}
    with locked_model_provider_route(route), \
            patch.object(planner, "gather_prompt_context_candidates", side_effect=scene_context), \
            patch.object(planner, "_mcp_prompt_context", return_value=tools()), \
            patch.object(router, "generate_llm_response", side_effect=recorded_responses()) as generate:
        ctx = planner.build_prompt_execution_context(
            REQUEST, host_hint="blender", decision_facts={"settings": settings, "explicit_plan_review": True})
        decision = classify_prompt_route(REQUEST, execution_context=ctx)
    assert generate.call_count == 3
    assert ctx.planning_result["request_plan_verification"]["matches_request"]
    assert decision.requires_confirmation and decision.route == "action_graph"
    graph = ActionGraphProvider()._plan_from_route_decision(SimpleNamespace(text=REQUEST, extras={}), asdict(decision))
    assert graph["intent"] == "native_mcp_execution" and len(graph["actions"]) == 7
    return graph


@pytest.mark.parametrize("fault", ["none", "ignored", "collateral", "material", "misdirected", "unapproved"])
def test_scene_edit_requires_observed_changes_and_preservation(fault, reviewed_graph):
    scene, graph = Scene(fault), copy.deepcopy(reviewed_graph)
    original = copy.deepcopy(scene.state)
    policy = {}
    if fault != "unapproved":
        policy["readback_contracts"] = independent_checks(original, graph["actions"])
    with patch("tech_connector.services.native_mcp_client_service.NativeMcpClientService", return_value=scene), \
            patch.object(engine, "_mcp_config_path", return_value="fixture"):
        context = engine.ExecutionContext(approved=True, current_dcc_host="blender", policy=policy)
        report = engine.ActionExecutionEngine().execute_plan(graph, context)
    if fault == "unapproved":
        assert not scene.writes and report["status"] == "rejected"
        return
    assert sorted(scene.writes) == ["East", "West"]
    if fault == "none":
        assert report["status"] == "completed" and report["outcome"]["state"] == "checks_passed"
        assert scene.front == {"East": [0, 2], "West": [1, 5], "Backdrop": [0, 8]}
        assert scene.state["Backdrop"] == original["Backdrop"]
    else:
        assert report["status"] != "completed" and report["outcome"]["state"] != "checks_passed"
        if fault in ("collateral", "material"):
            assert report["outcome"]["state"] == "reconciliation_required"



def recorded_responses():
    """Separate recorded planner, numeric review and alignment responses. No live calls."""
    return [
        json.dumps({'calls': [{'op': 't1', 'args': {'name': 'East'}},
                              {'op': 't1', 'args': {'name': 'West'}},
                              {'op': 't0', 'args': {'name': 'East', 'location': [2, 0, 1], 'scale': [1, 1, 2]}},
                              {'op': 't0', 'args': {'name': 'West', 'location': [-2, 0, 3], 'scale': [1, 1, 2]}},
                              {'op': 't1',
                               'args': {'name': 'East'},
                               'expected_outcomes': [{'path': 'structured_content.x', 'equals': 2},
                                                     {'path': 'structured_content.y', 'equals': 0},
                                                     {'path': 'structured_content.z', 'equals': 1},
                                                     {'path': 'structured_content.width', 'equals': 1},
                                                     {'path': 'structured_content.depth', 'equals': 1},
                                                     {'path': 'structured_content.height', 'equals': 2},
                                                     {'path': 'structured_content.base_z', 'equals': 0}]},
                              {'op': 't1',
                               'args': {'name': 'West'},
                               'expected_outcomes': [{'path': 'structured_content.x', 'equals': -2},
                                                     {'path': 'structured_content.y', 'equals': 0},
                                                     {'path': 'structured_content.z', 'equals': 3},
                                                     {'path': 'structured_content.width', 'equals': 1},
                                                     {'path': 'structured_content.depth', 'equals': 1},
                                                     {'path': 'structured_content.height', 'equals': 4},
                                                     {'path': 'structured_content.base_z', 'equals': 1}]},
                              {'op': 't2', 'args': {'axis': 'front'}}]}),
        json.dumps({'n0': 'c2:2',
                    'n1': 'c2:0',
                    'n2': 'c1:0.5+1*(n5/1-1)/2',
                    'n3': 'c2:1',
                    'n4': 'c2:1',
                    'n5': 'c1:1*2',
                    'n6': 'c2:-2',
                    'n7': 'c2:0',
                    'n8': 'c1:2+2*(n11/1-1)/2',
                    'n9': 'c2:1',
                    'n10': 'c2:1',
                    'n11': 'c1:1*2'}),
        json.dumps({'clause_coverage': {'c1': {'status': 'covered',
                                               'evidence': 'East: height=1×2=2 m, base=1−2/2=0 m. West: '
                                                           'height=2×2=4 m, base=3−4/2=1 m. Named transforms '
                                                           'and exact readbacks preserve both bases.',
                                               'call_ids': ['mcp_3', 'mcp_4', 'mcp_5', 'mcp_6']},
                                        'c2': {'status': 'covered',
                                               'evidence': 'Only East/West transforms change; scale X/Y stays 1 '
                                                           'and positions X/Y stay fixed. Width/depth readbacks '
                                                           'equal 1 m; materials and backdrop untouched.',
                                               'call_ids': ['mcp_3', 'mcp_4', 'mcp_5', 'mcp_6']},
                                        'c3': {'status': 'covered',
                                               'evidence': 'view_orthographic with axis="front" measures '
                                                           'projected bounds for every visible object after the '
                                                           'transform readbacks.',
                                               'call_ids': ['mcp_5', 'mcp_6', 'mcp_7']},
                                        'c4': {'status': 'covered',
                                               'evidence': 'Success output reports confirmed locations, '
                                                           'dimensions and bases: East height 1→2 m, origin Z '
                                                           '0.5→1 m; West height 2→4 m, origin Z 2→3 m.',
                                               'call_ids': ['mcp_5', 'mcp_6']}}}),
    ]
