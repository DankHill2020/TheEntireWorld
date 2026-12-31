"""Active evidence must survive into planning without losing identity, order or scope."""
import pytest

from tech_connector.services.prompt import prompt_context_request_service as discovery
from tech_connector.services.prompt import prompt_execution_context_service as planning
from tech_connector.services.prompt.prompt_intent_service import _bounded_semantic_conversation_context


@pytest.mark.parametrize("host", ["unreal", "blender", "maya", "tech_connector"])
def test_active_targets_are_complete_ordered_and_distinct_from_history(host):
    ids = [f"item-{n}" for n in range(39, -1, -1)]
    files = [i + ".py" for i in ids]
    context = {"selected_files":files, "conversation_workspace":{
        "entities":{i:{"host":host,"name":i,"payload":"not for language parsing"} for i in [*ids,"old","primary"]},
        "primary_entities":{"object":"primary"}, "selected_entity_sets":{"object":ids}}}
    first = _bounded_semantic_conversation_context(context)
    assert first["selected_files"] == files
    assert [v["entity_id"] for v in first["workspace"]["entities"]] == ids + ["primary"]
    assert "not for language parsing" not in str(first)
    ids.reverse()
    assert _bounded_semantic_conversation_context(context) != first
    context["conversation_workspace"]["primary_entities"]["object"] = ids[0]
    assert _bounded_semantic_conversation_context(context)["workspace"]["primary_entities"]["object"] == ids[0]


@pytest.mark.parametrize("missing", [False, True])
def test_script_preflight_pages_all_references_and_stops_if_no_progress(monkeypatch, missing):
    # Distinct paths can legitimately have identical signatures.
    calls = []
    paths = [f"bpy.ops.object.fn_{i}" for i in range(79)]
    plan = {"function_calls":[{"action_type":"execute_dcc","arguments":{
        "host":"blender","operation":"script.run","params":{"code":"\n".join(f"{p}()" for p in paths)}}}]}

    def read(batch, **kwargs):
        calls.append([row["target"] for row in batch])
        return {(s["host"],s["session_port"],s["target"]):
                ({"ok":True, "native_api":{"callable":True}},s["session_port"])
                for s in batch if not missing or s["target"] != paths[45]}

    monkeypatch.setattr(discovery, "read_native_schema_context", read)
    _, failures, reports = planning._preflight_script_apis(plan, [], prompt="",
        facts={"application_selection":{"host":"blender","port":2345}})
    assert len(calls) == 1 and set(calls[0]) == set(paths)
    assert reports[0]["behavior_verified"] is False
    if missing:
        assert len(failures) == 1 and paths[45] in failures[0]
    else:
        assert failures == []
        assert reports[0]["checked_paths"] == sorted(paths)


def test_schema_identity_includes_origin_host_port_and_path():
    items = []
    for port, path in [(1, "a"), (2, "a"), (1, "b"), (1, "a")]:
        planning._add_context_candidate(items, kind="dcc_native_api_schema",
            value={"ok":True,"native_api":{"callable":True}}, source="live_native_api", confidence=1,
            metadata={"host":"blender", "session_port":port,"path":path})
    assert len(items) == 3
