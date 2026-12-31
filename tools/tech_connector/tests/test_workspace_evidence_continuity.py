"""Offline checks for authoritative follow-up evidence and selection replacement."""
import copy

import pytest

from tech_connector.services.conversation_workspace_service import (
    compatibility_snapshot, merge_workspace_update, resolve_reference, workspace_update_from_legacy_metadata,
)
from tech_connector.services.operation_memory_service import (
    apply_operation_memory_to_decision, update_operation_memory,
)


@pytest.mark.parametrize("host", ["unreal", "tech_connector", "maya", "blender", "houdini"])
def test_uncertain_nested_receipt_cannot_supply_a_target(host):
    prior = update_operation_memory({},route_decision={"host":host},result={"selected_file":"approved.py"})
    result = {"execution_report":{"status":"partial_failure","execution_id":"e",
              "outcome":{"state":"reconciliation_required"},"acceptance":{"verified":False}},
              "selected_file":"unknown.py","selected_assets":["/Game/Unverified"]}
    assert workspace_update_from_legacy_metadata(result) == {}
    memory = update_operation_memory(prior,route_decision={"host":host,"file":"unknown.py"},result=result)
    assert memory["status"] == "reconciliation_required"
    assert memory["selected_file"] == "approved.py"
    assert memory["selected_assets"] == []
    assert memory["recent_results"][-1]["execution_id"] == "e"
    request = {"host":host,"prompt":"Inspect that file"}
    assert apply_operation_memory_to_decision(request,memory) == request


def test_new_selection_replaces_primary_and_preserves_order():
    w = merge_workspace_update(None,{"selected_files":["old.py"],"edits":[{"file_entity_ids":["historic"]}]})
    payload = {"selected_files":["iris.py","display.py"],"selected_entity_ids":[]}
    before = copy.deepcopy(payload)
    w = merge_workspace_update(w,payload)
    assert payload==before
    assert compatibility_snapshot(w)["selected_file"]=="iris.py"
    for text in ("Edit the second file", "Change the second file", "Show the second file in the editor"):
        result = resolve_reference(w,text)
        assert result.kind == "file"
        assert w["entities"][result.entity_id]["ref"]=="display.py"
    assert resolve_reference(w,"Inspect that last edit").entity_id=="historic"


def test_explicit_scope_survives_import_and_no_invented_file_binding():
    result = {"execution_report":{"status":"completed","outcome":{"state":"checks_passed"}},
              "selected_files":["c.py","d.py"]}
    memory = update_operation_memory({},route_decision={"host":"maya"},result=result)
    scene = apply_operation_memory_to_decision({"host":"maya","prompt":"Inspect the scene"},memory)
    assert not scene.get("reference_scope_locked")
    follow = {"host":"maya","prompt":"Update the second file"}
    assert apply_operation_memory_to_decision(follow,memory)["file"]=="d.py"
    assert apply_operation_memory_to_decision(dict(follow,file="explicit.py"),memory)["file"]=="explicit.py"
    cleared = update_operation_memory(memory,result={"selected_files":[]})
    assert not cleared["selected_file"]
    assert resolve_reference(cleared["conversation_workspace"],"the second file").status=="unresolved"
    assert not apply_operation_memory_to_decision(follow,cleared).get("file")


@pytest.mark.parametrize("kind", ["asset","component","actor","object"])
def test_explicit_ranked_set_outranks_cached_entity_metadata(kind):
    entities = [{"entity_id":str(i),"ref":str(i),"kind":kind,"host":"blender"} for i in range(3)]
    w = merge_workspace_update(None,{"entities":entities,"selected_entity_sets":{kind:["2","1"]}})
    assert resolve_reference(w,"Change the first one",kind=kind).entity_id=="2"
    assert resolve_reference(w,"those",kind=kind).entity_ids==["2","1"]
    w = merge_workspace_update(w,{"selected_entity_sets":{kind:[]}})
    assert resolve_reference(w,"those",kind=kind).status=="unresolved"
    w = merge_workspace_update(w,{"selected_entity_sets":{kind:["1"]}})
    assert resolve_reference(w,"that",kind=kind).entity_id=="1"


@pytest.mark.parametrize("confirmed",[False,True])
def test_ui_receipt_controls_workspace_and_knowledge(monkeypatch,confirmed):
    from types import SimpleNamespace as Obj
    from tech_connector.app.main_window_chat_capability_mixin import MainWindowChatCapabilityMixin
    from tech_connector.services import ai_work_memory_service as knowledge

    learned,remembered,errors=[],[],[]
    monkeypatch.setattr(knowledge,"record_contextual_knowledge",lambda *a,**kw:learned.append(a))
    window=Obj(_context_momentum=Obj(remember=lambda ref,*a,**kw:remembered.append(ref)),
               _log_ui_diagnostic=lambda name,**kw:errors.append((name,kw)))
    receipt={"status":"completed" if confirmed else "partial_failure",
             "outcome":{"state":"checks_passed" if confirmed else "reconciliation_required"}}
    metadata={"execution_report":receipt,"workspace_update":{"selected_files":["proposed.py"]},
              "operation_memory":{"selected_file":"proposed.py"} if not confirmed else {},
              "contextual_knowledge_update":[{"topic":"entire project"}]}
    MainWindowChatCapabilityMixin._update_active_operation_memory_from_result(window,Obj(metadata=metadata))
    assert not errors
    memory=window._active_operation_memory
    assert remembered==(["proposed.py"] if confirmed else [])
    assert len(learned)==int(confirmed)
    assert memory["selected_file"]==("proposed.py" if confirmed else "")
    assert len(memory["conversation_workspace"].get("result_frames",[]))==int(confirmed)
    if not confirmed:
        assert memory["status"]=="reconciliation_required"
        assert not getattr(window,"_active_conversation_workspace",None)
