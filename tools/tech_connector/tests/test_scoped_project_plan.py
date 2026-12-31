"""The planner can propose a query, but only the controller can bind file references."""
import copy

import pytest

from tech_connector.services.prompt.planning_result_checks import _validate_planning_result
from tech_connector.services.prompt.prompt_execution_context_service import (
    PromptExecutionContext, validate_prompt_understanding,
)


def proposed():
    return {"primary_route": "project_search", "goal_type": "locate", "deliverable": "file",
            "scope": "project", "target": "stale/same.py", "confidence": 0.97,
            "resolved_references": {"that_function": {"value": "fabricated"}},
            "function_calls": [{"action_type": "search_project", "call_id": "lookup",
                "arguments": {"scope": "project", "query": "handler",
                              "target_file": "stale/same.py", "target_files": ["outside.py"]}}]}


@pytest.mark.parametrize("plural", [True, False])
def test_controller_replaces_proposed_scope_without_losing_identity(plural):
    paths = ["a/same.py", "b/same.py"]
    refs = {"those_files": {"value": paths}} if plural else {"that_file": {"value": paths[1]}}
    source = proposed()
    original = copy.deepcopy(source)
    plan = _validate_planning_result(source, [{"action_type":"search_project"}], refs)
    assert plan["resolved_references"] == refs
    call, = plan["function_calls"]
    assert call["call_id"] == "lookup" and call["arguments"]["query"] == "handler"
    if plural:
        assert not plan.get("target")
        assert call["arguments"] == {"scope": "selected_files", "target_files": paths, "query": "handler"}
    else:
        assert plan["target"] == paths[1]
        assert call["arguments"] == {"scope": "exact_file", "target_file": paths[1], "query": "handler"}
    assert source == original


@pytest.mark.parametrize("selection", [None, [], "", ["a.py", ""]])
def test_one_proposed_target_cannot_stand_in_for_a_missing_selection(selection):
    plan = {**proposed(), "scope": "selected_files"}
    refs = {"those_files": {"value": selection}} if selection is not None else {}
    ctx = PromptExecutionContext(prompt="Inspect those files", planning_result=plan, resolved_references=refs)
    assert not validate_prompt_understanding(ctx).valid


def test_project_query_without_a_selection_remains_unscoped():
    source = proposed()
    source.update(target="", function_calls=[])
    plan = _validate_planning_result(source, [{"action_type":"search_project"}], {})
    assert plan["resolved_references"] == {}
    assert plan["function_calls"][0]["arguments"]["scope"] == "project"


def test_missing_reference_cannot_be_replaced_by_a_planner_path():
    for prompt, refs in [("Read that file", {"that_file": {"value": ""}}),
                         ("Read those files", {"those_files": {"value": []}})]:
        plan = proposed()
        ctx = PromptExecutionContext(prompt=prompt, planning_result=plan, resolved_references=refs)
        assert not validate_prompt_understanding(ctx).valid
        checked = _validate_planning_result(plan, [{"action_type": "search_project"}], refs)
        assert checked.get("planning_failure") and not checked["function_calls"]


def test_existing_exact_reference_overrides_a_proposed_plural_scope():
    refs = {"that_file": {"value": "right/same.py"}}
    plan = _validate_planning_result({**proposed(), "scope": "selected_files"},
                                     [{"action_type": "search_project"}], refs)
    assert plan["scope"] == "exact_file"
    assert plan["function_calls"][0]["arguments"]["target_file"] == "right/same.py"


def test_selected_files_survive_planning_and_execution_in_order(tmp_path):
    from tech_connector.services.action_execution_engine import ExecutionContext, _handle_search_project

    for name in ("first", "second", "other"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "same.py").write_text("disk_" + name)
    files = ["second/same.py", "first/same.py"]
    ctx = ExecutionContext(project_root=str(tmp_path), active_file=str(tmp_path / "other/same.py"),
                           services={"active_editor": {"path": str(tmp_path / files[0]), "buffer_text": "unsaved_second"}})
    for ref, expected in (({"those_files": {"value": files}}, ["unsaved_second", "disk_first"]),
                          ({"that_file": {"value": files[1]}}, ["disk_first"])):
        plan = _validate_planning_result(proposed(), [{"action_type": "search_project"}], ref)
        action = {"args": plan["function_calls"][0]["arguments"]}
        result = _handle_search_project(action, ctx)
        assert result["ok"] and not result["truncated"]
        assert len(result["files"]) == len(expected)
        for field in ("evidence", "answer"):
            text = result[field]
            offsets = [text.index(term) for term in expected]
            assert offsets == sorted(offsets)
            assert "disk_other" not in text and "disk_second" not in text


@pytest.mark.parametrize("defect", ["escape", "missing", "duplicate", "ambiguous", "mixed", "truncated"])
def test_scoped_read_never_falls_back_to_active_tab_or_other_projects(tmp_path, defect):
    from tech_connector.services.action_execution_engine import ExecutionContext, _handle_search_project

    roots = [tmp_path / "left", tmp_path / "right"]
    for root in roots:
        root.mkdir()
        (root / "same.py").write_text("unrelated")
    (tmp_path / "outside.py").write_text("outside")
    target = str(roots[0] / "same.py")
    ctx = ExecutionContext(project_roots=list(map(str, roots)), active_file=target)
    args = {"scope": "selected_files", "target_files": [target]}
    if defect == "mixed":
        args["target_file"] = target
    elif defect == "truncated":
        ctx.services["active_editor"] = {"path": target, "buffer_text": "partial", "buffer_truncated": True}
    else:
        args["target_files"].append({"escape": "../outside.py", "ambiguous": "same.py",
                                     "missing": "missing.py", "duplicate": target}[defect])
    result = _handle_search_project({"args": args}, ctx)
    assert result["ok"] is False and "evidence" not in result


def test_one_explicit_project_cannot_expand_to_other_indexed_projects(tmp_path):
    from types import SimpleNamespace
    from tech_connector.services.action_execution_engine import ExecutionContext, _handle_search_project

    owned, other = tmp_path / "owned", tmp_path / "other"
    for root in (owned, other):
        root.mkdir()
        (root / "same.py").write_text("def run(): pass")
    service = SimpleNamespace(all_roots=lambda: [str(owned), str(other)])
    ctx = ExecutionContext(project_root=str(owned), app_service=service)
    args = {"scope": "exact_file", "target_file": str(other / "same.py")}
    assert _handle_search_project({"args": args}, ctx)["ok"] is False
    args["target_file"] = "same.py"
    assert _handle_search_project({"args": args}, ctx)["ok"] is True
