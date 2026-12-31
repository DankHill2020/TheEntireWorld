"""The selected edit owner must reach both preview and production planning."""
from pathlib import Path
from unittest.mock import patch

import pytest

from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine.providers import TargetDiscoveryEditProvider


def _request(root, decision, *, text="Repair the import", other_roots=(), preview=True):
    active = root / "unrelated.py"
    active.touch()
    return RequestContext(
        text=text, current_file_path=str(active),
        project_roots=tuple(map(str, (root, *other_roots))),
        extras={"prompt_route_decision": decision, "dispatch_preview_only": preview},
    )


def _dispatch(context):
    with patch("tech_connector.services.settings_service.load_settings", return_value={}):
        return TargetDiscoveryEditProvider().handle(context, lambda _: None)


@pytest.mark.parametrize("target_key", ["target_file", "resolved_target_file", "target_identifier"])
def test_explicit_source_beats_the_active_buffer(tmp_path, target_key):
    selected = tmp_path / "tools" / "convert.py"
    selected.parent.mkdir()
    selected.touch()
    result = _dispatch(_request(tmp_path, {"target_type": "code", target_key: "tools/convert.py"}))
    assert Path(result.metadata["selected_target"]) == selected


def test_unqualified_filename_must_have_one_owner(tmp_path):
    nested = tmp_path / "nested" / "convert.py"
    nested.parent.mkdir()
    nested.touch()
    context = _request(tmp_path, {"target_file": "convert.py"})
    first = _dispatch(context)
    assert Path(first.metadata["selected_target"]) == nested
    (tmp_path / "convert.py").touch()
    second = _dispatch(context)
    assert second.action == "clarify"
    assert str(nested) in second.text
    assert second.metadata["result_type"] == "unresolved_edit_target"


def test_resolved_file_selects_the_right_root_for_the_edit_workflow(tmp_path):
    first, second = tmp_path / "one", tmp_path / "two"
    first.mkdir()
    second.mkdir()
    (first / "module.py").touch()
    owner = second / "module.py"
    owner.touch()
    request = _request(first, {"resolved_target_file": str(owner)}, other_roots=(second,), preview=False)

    class WorkflowStarted(Exception):
        pass

    with patch("tech_connector.services.project_edit_workflow_service.run_multi_file_project_edit_workflow",
               side_effect=WorkflowStarted) as workflow:
        with pytest.raises(WorkflowStarted):
            _dispatch(request)
    assert Path(workflow.call_args.kwargs["active_path"]) == owner
    assert Path(workflow.call_args.kwargs["project_root"]) == second
    assert workflow.call_args.kwargs["dry_run"] is True


@pytest.mark.parametrize("target", ["../elsewhere.py", "renamed/unrelated.py", "deleted.py", "directory"])
def test_stale_or_unsafe_source_never_falls_back_to_open_file(tmp_path, target):
    (tmp_path / "directory").mkdir()
    result = _dispatch(_request(tmp_path, {"target_file": target, "goal_type": "modify"}))
    assert result.action == "clarify"
    assert result.metadata["requested_target"] == target


def test_active_reference_retains_the_editor_target(tmp_path):
    context = _request(tmp_path, {}, text="Improve the current editor file")
    assert _dispatch(context).metadata["selected_target"] == context.current_file_path


def test_new_source_destination_is_preserved_without_creating_it(tmp_path):
    destination = tmp_path / "tools" / "new_module.py"
    request = _request(tmp_path, {"target_file": "tools/new_module.py", "goal_type": "generate"})
    assert Path(_dispatch(request).metadata["selected_target"]) == destination
    assert not destination.exists()

