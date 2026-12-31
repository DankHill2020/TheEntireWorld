"""Offline effect proofs. The writer never supplies the measured value."""
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest

from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.state_inspection import StateReader, inspect_project_output
from tech_connector.services.submission_recovery import prepare_submission, reconcile


def _graph(args):
    host = args["host"]
    return {"host_session_snapshot": {"host": host, "pid": 43}, "dcc_session_ports": {host: 9020},
            "actions": [{"id": "save", "type": "execute_dcc", "args": args}]}


def _context(prepared, tmp_path, readers=None):
    session = {"pid": 43, "port": 9020, "ok": True}
    return engine.ExecutionContext(
        project_root=str(tmp_path), approved=True, policy=copy.deepcopy(prepared["policy"]),
        services={"state_readers": readers or {},
                  "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})


@pytest.fixture(autouse=True)
def private_history(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)


def _file_plan(path, content, host="blender", operation="io.export_fbx", field="filepath"):
    args = {"host": host, "operation": operation, "params": {field: str(path)}}
    original = inspect_project_output(path.parent, str(path))
    contract = {"write_args": copy.deepcopy(args), "target": str(path), "reader": "project.file.v1",
                "before": original["state"], "before_revision": original["revision"],
                "after": {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}}
    return _graph(args), {"save": contract}


@pytest.mark.parametrize("event", ["complete", "lost_reply", "wrong_contents", "late_create", "no_write", "replacement"])
def test_artifact_verification_survives_a_new_controller(tmp_path, monkeypatch, event):
    output = tmp_path / "take.fbx"
    content = b"\x00\xff\nindependent contents"
    graph, contracts = _file_plan(output, content)
    prepared = prepare_submission(graph, project_root=str(tmp_path), state_contracts=contracts)
    assert prepared["ready"], prepared
    assert not output.exists()
    prepared = json.loads(json.dumps(prepared))
    calls = []

    def send(action, context, **kwargs):
        calls.append(action["id"])
        if event != "no_write":
            output.write_bytes(content if event != "wrong_contents" else bytes(len(content)))
        if event == "lost_reply":
            raise ConnectionError("interrupted after writing")
        return engine._synchronous_dcc_receipt("blender", "io.export_fbx",
                                             {"ok": True, "sha256": contracts["save"]["after"]["sha256"]},
                                             session_port=9020)

    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    if event == "late_create":
        output.write_bytes(b"another editor")
    first = engine.ActionExecutionEngine().execute_plan(prepared["graph"], _context(prepared, tmp_path))
    assert first["acceptance"]["verified"] is (event in {"complete", "replacement"}), first
    if event == "replacement":
        later = tmp_path / "other"
        later.write_bytes(content)
        later.replace(output)  # Even identical bytes do not establish the same file identity.
    restarted = engine.ActionExecutionEngine()
    verdict = reconcile(restarted, prepared["graph"], _context(prepared, tmp_path), prepared["submission_id"])
    assert not verdict["replay_authorized"] and not verdict["verified"] and not verdict["writes_dispatched"]
    assert (verdict["status"] == "postconditions_observed") is (event in {"complete", "lost_reply"}), verdict
    if event == "late_create":
        assert output.read_bytes() == b"another editor" and verdict["steps"]["save"]["state"] == "not_dispatched"
    if event == "replacement":
        assert verdict["steps"]["save"]["state"] == "conflict"
    assert restarted.execute_plan(prepared["graph"], _context(prepared, tmp_path))["status"] == "blocked"
    assert calls == ([] if event == "late_create" else ["save"])


@pytest.mark.parametrize("host,operation,field", [
    ("3dsmax", "io.export", "filepath"), ("blender", "render.render_scene", "output_path"),
    ("blender", "blender.export_fbx", "output_path"), ("maya", "animation.export", "export_path"),
    ("motionbuilder", "io.export_fbx", "filepath"), ("houdini", "usd.export", "filepath"),
    ("houdini", "geometry.export", "filepath"), ("gimp", "texture.pack_pbr", "output_path"),
])
def test_file_observation_binds_the_registered_output_only(tmp_path, host, operation, field):
    graph, contracts = _file_plan(tmp_path / "export.fbx", b"data", host, operation, field)
    params = graph["actions"][0]["args"]["params"]
    if operation == "geometry.export":
        params.update(node_path="/obj/main")
    if operation == "texture.pack_pbr":
        params.update(roughness_path="rough.png", metallic_path="metal.png", ao_path="ao.png")
    contracts["save"]["write_args"]["params"] = copy.deepcopy(params)
    prepared = prepare_submission(graph, project_root=str(tmp_path), state_contracts=contracts)
    assert prepared["ready"], prepared
    contracts["save"]["target"] = str(tmp_path / "unrelated.fbx")
    assert not prepare_submission(graph, project_root=str(tmp_path), state_contracts=contracts)["ready"]


def test_never_read_outside_scope_or_accept_an_acknowledgement(tmp_path):
    with pytest.raises(ValueError):
        inspect_project_output(tmp_path, str(tmp_path.parent / "other.fbx"))
    graph, contracts = _file_plan(tmp_path / "file.fbx", b"output")
    for fake in ({"ok": True}, {"exists": True}, {"sha256": "invented", "size": 3}, {"status": "done"}):
        contracts["save"]["after"] = fake
        assert not prepare_submission(graph, project_root=str(tmp_path), state_contracts=contracts)["ready"]
    graph["_state_checks"] = {"save": "forged"}
    assert not prepare_submission(graph, project_root=str(tmp_path))["ready"]


@pytest.mark.parametrize("event", ["complete", "reader_missing", "changed_version", "wrong_target",
                                   "preserve_failed", "stale", "concurrent", "malformed", "no_change"])
def test_host_reader_cannot_use_a_write_receipt_or_hide_other_edits(tmp_path, monkeypatch, event):
    args = {"host": "maya", "operation": "api.call",
            "params": {"function": "maya.cmds.select", "args": ["branch"]}}
    graph = _graph(args)
    old, new = {"selection": [], "frame": 4}, {"selection": ["branch"], "frame": 4}
    contract = {"reader": "selection.v1", "target": "branch", "write_args": args,
                "before_revision": "1", "before": old, "after": new}
    source = {"target": "branch", "revision": "1", "state": copy.deepcopy(old)}
    dispatched = []
    reads = []

    def read(*, session, target, port, project_root):
        assert (session["pid"], port, target) == (43, 9020, "branch")
        reads.append(source["revision"])
        if event == "concurrent" and len(reads) > 2:
            source["revision"] = "3"
        return dict(source)

    readers = {("maya", "api.call"): StateReader("selection.v1", lambda p: p["args"][0], read)}
    prepared = prepare_submission(graph, project_root=str(tmp_path), state_readers=readers,
                                  state_contracts={"save": contract})
    assert prepared["ready"] and not reads, prepared

    def send(action, context, **kwargs):
        dispatched.append(action["id"])
        if event != "no_change":
            source.update(revision="2", state=copy.deepcopy(new))
        if event == "preserve_failed":
            source["state"]["frame"] = 9
        return engine._synchronous_dcc_receipt("maya", "api.call", {"ok": True, **new}, session_port=9020)

    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    if event == "reader_missing":
        readers.clear()
    if event == "changed_version":
        readers[("maya", "api.call")] = StateReader("selection.v2", lambda p: p["args"][0], read)
    if event == "wrong_target":
        source.update(target="another")
    if event == "stale":
        source.update(revision="7")
    if event == "malformed":
        source["ok"] = True
    report = engine.ActionExecutionEngine().execute_plan(prepared["graph"], _context(prepared, tmp_path, readers))
    assert report["acceptance"]["verified"] is (event == "complete"), report
    assert dispatched == (["save"] if event in {"complete", "preserve_failed", "concurrent", "no_change"} else [])
    if event == "complete":
        restored = _context(prepared, tmp_path, readers)
        restored.policy["state_contracts"]["save"]["after"]["frame"] = 5
        result = reconcile(engine.ActionExecutionEngine(), graph, restored, prepared["submission_id"])
        assert result["status"] == "scope_mismatch"


@pytest.mark.parametrize("case", ["complete", "external", "wrong_dependency", "interrupted", "drift", "invalid_sidecar"])
def test_garden_effect_is_read_from_saved_source_and_index(tmp_path, monkeypatch, case):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.services.state_inspection import inspect_garden_asset

    api = open_editor_api(tmp_path)
    parent = api.create_asset("tc.material", "Parent")
    target = api.create_asset("tc.material_instance", "Panel", properties={"parent_material_id":parent.asset_id})
    root = str(tmp_path)
    before = inspect_garden_asset(root, target.asset_id)
    expected = copy.deepcopy(before["state"])
    expected["document"]["properties"]["overrides"] = {"roughness": 0.4}
    expected["dependencies"] = [[parent.asset_id, "parent_material"]]
    args = {"host":"tech_connector", "operation":"editor.set_material_instance_overrides",
            "params":{"asset_id":target.asset_id,"overrides":{"roughness":0.4}}}
    graph = {"host_session_snapshot":{"host":"tech_connector","project_dir":root},
             "actions":[{"id":"update","type":"execute_dcc","args":args}]}
    if case == "wrong_dependency":
        expected["dependencies"] = []
    review = {"reader":"garden.asset.v1", "target":target.asset_id, "write_args":args,
              "before":before["state"], "before_revision":before["revision"], "after":expected}
    prepared = prepare_submission(graph, project_root=root, state_contracts={"update": review})
    assert prepared["ready"], prepared.get("errors")
    assert prepared["readers"]["update"][-2:] == ["state:garden.edit.v1", "state:garden.asset.v1"]
    if case == "external":
        api.set_material_instance_overrides(target.asset_id, {"roughness":0.3})
    if case == "invalid_sidecar":
        source = api.database.asset(target.asset_id).source_path
        source.with_name(source.name+".tcmeta").write_text('{"asset_id":"someone-else"}')
    if case == "interrupted":
        dispatch = engine._handle_execute_dcc

        def lose_reply(action, *positional, **kwargs):
            result = dispatch(action, *positional, **kwargs)
            if action["args"].get("operation") == args["operation"]:
                raise ConnectionError("lost write reply")
            return result

        monkeypatch.setattr(engine, "_handle_execute_dcc", lose_reply)
    context = engine.ExecutionContext(project_root=root, approved=True, policy=prepared["policy"])
    result = engine.ActionExecutionEngine().execute_plan(prepared["graph"], context)
    assert result["acceptance"]["verified"] is (case in {"complete", "drift"}), result["validation"]["errors"]
    if case == "drift":
        api.set_material_instance_overrides(target.asset_id, {"roughness":0.6})
        api.set_material_instance_overrides(target.asset_id, {"roughness":0.4})
    if case == "external":
        assert inspect_garden_asset(root,target.asset_id)["state"]["document"]["properties"]["overrides"] == {"roughness":0.3}
    verdict = reconcile(engine.ActionExecutionEngine(),prepared["graph"],context,prepared["submission_id"])
    assert verdict["writes_dispatched"] == 0
    assert (verdict["status"] == "postconditions_observed") is (case in {"complete","interrupted"}), verdict
    if case == "drift":
        assert verdict["steps"]["update"]["state"] == "conflict"


def test_inspection_creates_no_native_project(tmp_path):
    from tech_connector.services.state_inspection import inspect_garden_asset
    with pytest.raises((ValueError, OSError)):
        inspect_garden_asset(tmp_path, "tc.asset.absent")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("host,operation,field", [
    ("maya", "scene.move", "objects"), ("3dsmax", "scene.move", "nodes"),
    ("maya", "pipeline.translate_imported_meshes", "objects")])
@pytest.mark.parametrize("scenario", [
    "relative", "absolute", "lost_reply", "no_op", "partial", "protected",
    "renamed", "stale", "missing_reader", "duplicate", "forged_preflight", "late_edit"])
def test_translation_recovery_recomputes_expected_positions(tmp_path,monkeypatch,host,operation,field,scenario):
    args = {"host":host,"operation":operation,"params":{
        field:["Rail","Bolt"],"translation":[2,1,0],"relative":scenario != "absolute"}}
    graph = _graph(args)
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    assert prepared["readers"]["save"] == ["state:transform.translation.v1"]
    state = {"positions":[[1,1,4],[3,3,6]], "identities":["Rail@1","Bolt@2"], "scene":"Workshop",
             "time":"24","basis":[[1,0,0,0,1,0,0,0,1] for _ in range(2)]}
    writes = []
    reads = []

    def send(action,context,**kwargs):
        op = action["args"]["operation"]
        if action["type"] == "query_dcc":
            assert action["args"]["params"] == {field:["Rail","Bolt"]}
            reads.append(op)
            if scenario == "missing_reader":
                raise RuntimeError("host too old")
            if scenario == "stale" and len(reads)==2:
                state["positions"][0][2] += 1
            if scenario == "duplicate":
                state["identities"][1] = state["identities"][0]
            return engine._synchronous_dcc_receipt(host,op,copy.deepcopy(state),mutating=False,session_port=9020)
        writes.append(op)
        if scenario == "forged_preflight":
            return {"ok":False,"state_preflight_failed":True,"retryable":True}
        if scenario != "no_op":
            state["positions"] = [[2,1,0],[2,1,0]] if scenario == "absolute" else [[3,2,4],[5,4,6]]
        if scenario == "lost_reply":
            raise ConnectionError("interrupted after move")
        if scenario == "partial":
            state["positions"][1] = [3,3,6]
        if scenario == "protected":
            state["basis"][0][0] = 0.9
        if scenario == "renamed":
            state["identities"][0] = "Rail@4"
        return engine._synchronous_dcc_receipt(host,op,{"ok":True},session_port=9020)

    monkeypatch.setattr(engine,"_handle_execute_dcc",send)
    report = engine.ActionExecutionEngine().execute_plan(prepared["graph"],_context(prepared,tmp_path))
    assert report["acceptance"]["verified"] is (scenario in {"absolute","relative","late_edit"}), report
    if scenario == "late_edit":
        state["time"] = "25"
    restarted = engine.ActionExecutionEngine()
    verdict = reconcile(restarted,prepared["graph"],_context(prepared,tmp_path),prepared["submission_id"])
    assert (verdict["status"] == "postconditions_observed") is (scenario in {"relative","absolute","lost_reply"}), verdict
    assert not verdict["writes_dispatched"] and not verdict["replay_authorized"]
    assert writes == ([] if scenario in {"duplicate","stale","missing_reader"} else [operation])
    if scenario == "forged_preflight":
        assert verdict["steps"]["save"]["prior_state"] != "not_dispatched"


@pytest.mark.parametrize("interruption", ["between", "during", "external", "unrelated", "damaged", "repeated"])
def test_interrupted_group_never_replays_or_adopts_foreign_assets(tmp_path, interruption):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
    api = open_editor_api(tmp_path)
    target = api.create_asset("tc.material","Beam")
    group = NativeEditorUndoJournal(tmp_path,api.database)
    before = target.asset_id
    original = api.database.asset(before).source_path.read_bytes()
    token = group.begin("native.operation_sequence",{"steps":[
        {"operation":"native.set_properties","arguments":{"asset_id":before}},
        {"operation":"native.create_asset","arguments":{"name":"Another"}}]})
    group.start_sequence_step(token,1)
    api.set_properties(before,{"roughness":0.77})
    group.finish_sequence_step(token,1,created=set(),expected_states={before:group.expected_state(before)})
    stranger = api.create_asset("tc.material","Outside")
    if interruption == "during":
        group.start_sequence_step(token,2)
    if interruption == "external":
        api.set_properties(before,{"roughness":0.78})
    if interruption == "damaged":
        next((group.root / token / "assets").glob("*.bin")).write_bytes(b"damaged backup")
    reopened = open_editor_api(tmp_path)
    journal = NativeEditorUndoJournal(tmp_path,reopened.database)
    current = reopened.database.asset(before).source_path.read_bytes()
    record, = journal.inspect_interrupted_sequences()
    assert not record["replay_authorized"]
    if interruption in {"during", "external", "damaged"}:
        assert record["status"] == ("conflict" if interruption == "external" else "inspection_required")
        with pytest.raises((ValueError,RuntimeError)):
            journal.prepare_interrupted_undo(token)
        assert reopened.database.asset(before).source_path.read_bytes() == current
    else:
        assert record["confirmed_assets"] == [before] and record["last_confirmed_step"] == 1
        journal.prepare_interrupted_undo(token)
        assert reopened.database.asset(before).source_path.read_bytes() == current
        assert not journal.inspect_interrupted_sequences()
        if interruption == "repeated":
            with pytest.raises(ValueError):
                journal.prepare_interrupted_undo(token)
        journal.undo(token)
        assert reopened.database.asset(before).source_path.read_bytes() == original
    assert reopened.database.asset(stranger.asset_id).source_path.is_file()


@pytest.mark.parametrize("scenario", ["complete", "lost", "protected", "changed"])
def test_saved_level_transform_recovery(tmp_path, monkeypatch, scenario):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    api = open_editor_api(tmp_path)
    level = api.create_asset("tc.level","Stage")
    actor_ids = api.create_level_actor(level.asset_id, location=[13.0,27.0,0.0], select_created=False)["actor_ids"]
    args = {"host":"tech_connector","operation":"editor.transform_level_actors","params":{
        "level_asset_id":level.asset_id,"actor_ids":actor_ids,"translation":[2.0,2.0,0.0],
        "translation_snap":10.0,"snap_mode":"grid","rotation":[0.0,10.0,0.0],
        "scale_multiplier":[2.0,1.0,1.0]}}
    graph = {"actions":[{"id":"change","type":"execute_dcc","args":args}],
             "host_session_snapshot":{"host":"tech_connector","project_dir":str(tmp_path)}}
    prepared = prepare_submission(graph,project_root=str(tmp_path))
    assert prepared["ready"], prepared
    context = engine.ExecutionContext(project_root=str(tmp_path),approved=True,policy=prepared["policy"])
    dispatch = engine._handle_execute_dcc
    calls = []

    def run(action,context,**kwargs):
        result = dispatch(action,context,**kwargs)
        if action["type"]=="execute_dcc":
            calls.append(action["id"])
            if scenario=="lost":
                raise ConnectionError("reply lost")
        return result

    monkeypatch.setattr(engine,"_handle_execute_dcc",run)
    answer = engine.ActionExecutionEngine().execute_plan(prepared["graph"],context)
    assert answer["acceptance"]["verified"] is (scenario!="lost"), (answer["status"],answer["validation"]["errors"],answer.get("error"))
    assert api.level_actors(level.asset_id)[0]["transform"]["position"] == [20.0,30.0,0.0]
    if scenario=="changed":
        api.transform_level_actors(level.asset_id,actor_ids,translation=[1.0,0.0,0.0])
    if scenario=="protected":
        api.create_level_actor(level.asset_id,location=[4.0,6.0,8.0],select_created=False)
    verdict = reconcile(engine.ActionExecutionEngine(),prepared["graph"],context,prepared["submission_id"])
    assert (verdict["status"]=="postconditions_observed") is (scenario in {"complete","lost"}),verdict
    assert not verdict["writes_dispatched"] and calls == ["change"]


@pytest.mark.parametrize("drift", ["none","later_write","after_restart","identity_after_restart"])
def test_independent_reader_detects_later_changes(tmp_path, monkeypatch, drift):
    plan = _graph({"host":"maya","operation":"node.connect_attr",
                   "params":{"source_attr":"a.tx","destination_attr":"first.ty"}})
    other = copy.deepcopy(plan["actions"][0])
    other.update(id="other", depends_on=["save"])
    other["args"]["params"]["destination_attr"] = "second.ty"
    plan["actions"].append(other)
    prepared = prepare_submission(plan)
    assert prepared["ready"], prepared["errors"]
    context = _context(prepared,tmp_path)
    results = {}
    writes = []

    def run(action,context,**kwargs):
        args = action["args"]
        target = args["params"]["destination_attr"]
        writing = action["type"] == "execute_dcc"
        if writing:
            writes.append(target)
            results[target] = {"connected":True,"owner":target}
            if drift == "later_write" and len(writes) == 2:
                results["first.ty"]["owner"] = "another"
        return engine._synchronous_dcc_receipt("maya",args["operation"],copy.deepcopy(results[target]),
                                                mutating=writing,session_port=9020)

    monkeypatch.setattr(engine,"_handle_execute_dcc",run)
    report = engine.ActionExecutionEngine().execute_plan(prepared["graph"],context)
    assert report["acceptance"]["verified"] is (drift != "later_write"),report
    if drift == "after_restart":
        results["first.ty"]["connected"] = False
    if drift == "identity_after_restart":
        results["first.ty"]["owner"] = "another"
    recovered = reconcile(engine.ActionExecutionEngine(), prepared["graph"],context,prepared["submission_id"])
    assert (recovered["status"] == "postconditions_observed") is (drift == "none"),recovered
    if drift in {"later_write","identity_after_restart"}:
        assert recovered["steps"]["save"]["state"] == "conflict"
    assert writes == ["first.ty","second.ty"] and not recovered["replay_authorized"]


def test_nested_acknowledgements_are_not_new_evidence():
    from tech_connector.services.state_inspection import bind_state_checks
    args = {"host":"maya","operation":"api.call","params":{"function":"maya.cmds.select","args":["Owner"]}}
    graph = _graph(args)
    graph["actions"][0]["requires_approval"] = True
    reader = StateReader("review.v1",lambda p:p["args"][0],lambda: None)
    review = {"target":"Owner","reader":reader.version,"write_args":args,
              "before_revision":"1","before":{"object":{"ok":False}},"after":{"object":{"ok":True}}}
    with pytest.raises(ValueError,match="substantive"):
        bind_state_checks(graph,{"save":review},None,{("maya","api.call"):reader})


@pytest.mark.parametrize("change", ["preapproval","after","restore_same_values","none"])
def test_review_pins_actual_garden_revision(tmp_path, monkeypatch, change):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    api = open_editor_api(tmp_path)
    asset = api.create_asset("tc.material", "Sheet",properties={"roughness":0.1})
    args = {"operation":"editor.set_properties","host":"tech_connector",
            "params":{"asset_id":asset.asset_id,"values":{"roughness":0.2}}}
    plan = {"host_session_snapshot":{"host":"tech_connector","project_dir":str(tmp_path)},
            "actions":[{"id":"update","type":"execute_dcc","args":args}]}
    prepared=prepare_submission(plan,project_root=str(tmp_path))
    assert prepared["ready"] and asset.asset_id in prepared["graph"]["reviewed_asset_versions"]
    context = engine.ExecutionContext(project_root=str(tmp_path),approved=True,policy=prepared["policy"])
    if change=="preapproval":
        api.set_properties(asset.asset_id,{"roughness":0.6})
        assert not prepare_submission(prepared["graph"],project_root=str(tmp_path))["ready"]
    result=engine.ActionExecutionEngine().execute_plan(prepared["graph"],context)
    assert result["acceptance"]["verified"] is (change!="preapproval"),result.get("error")
    if change=="after":
        api.set_properties(asset.asset_id,{"roughness":0.3})
    if change=="restore_same_values":
        api.set_properties(asset.asset_id,{"roughness":0.9})
        api.set_properties(asset.asset_id,{"roughness":0.2})
    verdict = reconcile(engine.ActionExecutionEngine(),prepared["graph"],context,prepared["submission_id"])
    assert not verdict["writes_dispatched"]
    expected = {"preapproval":"not_dispatched","none":"postconditions_observed"}.get(change,"conflict")
    assert verdict["steps"]["update"]["state"] == expected,verdict
    if change=="preapproval":
        assert api.properties(asset.asset_id)["roughness"] == 0.6


@pytest.mark.parametrize("scenario", ["normal", "lost", "different_package", "unrelated", "restart"])
def test_unreal_open_map_scope_survives_only_the_reviewed_transition(tmp_path,monkeypatch,scenario):
    session = {"port":9020,"pid":43,"ok":True,"scene":"Old"}
    args = {"host":"unreal", "operation":"navigation.load_level", "params":{"level_path":"/Game/Maps/Next"}}
    graph = _graph(args)
    graph["host_session_snapshot"]["scene"] = "Old"
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    context = _context(prepared,tmp_path)
    context.services["host_mcp_facade_factory"] = lambda _:SimpleNamespace(sessions=lambda:{"sessions":[dict(session)]})
    writes = []

    def execute(action,context,**kwargs):
        op = action["args"]["operation"]
        writing = action["type"] == "execute_dcc"
        if writing:
            writes.append(op)
            session["scene"] = "Next"
            if scenario == "lost":
                raise ConnectionError("editor loaded the map but response was lost")
        package = "/Game/Another/Next" if scenario == "different_package" else "/Game/Maps/Next"
        from unreal_tools.change_inspection import _observation, inspect_effect
        payload = {"facts": {"map": package}} if writing else _observation(
            inspect_effect, action["args"]["params"], {"map": package})
        return engine._synchronous_dcc_receipt("unreal",op,payload,mutating=writing,session_port=9020)

    monkeypatch.setattr(engine,"_handle_execute_dcc",execute)
    result = engine.ActionExecutionEngine().execute_plan(prepared["graph"],context)
    assert result["acceptance"]["verified"] is (scenario not in {"lost","different_package"}),result["validation"]["errors"]
    if scenario == "unrelated":
        session["scene"] = "Other"
    if scenario == "restart":
        session["pid"] += 1
    verdict = reconcile(engine.ActionExecutionEngine(),prepared["graph"],context,prepared["submission_id"])
    assert (verdict["status"]=="postconditions_observed") is (scenario in {"normal","lost"}), verdict
    assert writes == ["navigation.load_level"] and not verdict["writes_dispatched"]
    assert prepared["graph"]["host_session_snapshot"]["scene"] == "Old"


@pytest.mark.parametrize("conflict", ["missing", "cycle"])
def test_failed_restore_leaves_file_and_database_untouched(tmp_path, conflict):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
    api = open_editor_api(tmp_path)
    owner = api.create_asset("tc.material","Owner").asset_id
    dep = api.create_asset("tc.material","Dependency").asset_id
    db = api.database
    journal = NativeEditorUndoJournal(tmp_path,db)
    db.set_dependencies(owner,[dep])
    token = journal.begin("native.set_properties",{"asset_id":owner})
    api.set_properties(owner,{"roughness":0.72})
    db.set_dependencies(owner,[])
    journal.commit(token)
    if conflict == "missing":
        db.unregister_asset(dep)
    else:
        db.set_dependencies(dep,[owner])
    current = db.asset(owner)
    original = current.source_path.read_bytes()
    with pytest.raises(RuntimeError,match="cycle|Missing asset"):
        journal.undo(token)
    assert current.source_path.read_bytes() == original
    assert db.asset(owner) == current and db.dependencies(owner) == ()
    assert journal.describe(token)["status"] == "committed"


def test_revision_handoff_survives_consecutive_undo_and_redo(tmp_path):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
    api = open_editor_api(tmp_path)
    db = api.database
    key = api.create_asset("tc.material","Surface",properties={"roughness":0.05}).asset_id
    history = NativeEditorUndoJournal(tmp_path,db)
    tokens = []
    for value in [0.2,0.3,0.4]:
        token = history.begin("native.set_properties",{"asset_id":key})
        api.set_properties(key,{"roughness":value})
        history.commit(token)
        tokens.append(token)
    for token, value in zip(reversed(tokens),[0.3,0.2,0.05]):
        NativeEditorUndoJournal(tmp_path,db).undo(token)
        assert api.properties(key)["roughness"] == value
    for token, value in zip(tokens,[0.2,0.3,0.4]):
        NativeEditorUndoJournal(tmp_path,db).redo(token)
        assert api.properties(key)["roughness"] == value
    history.undo(tokens[-1])
    api.set_properties(key,{"roughness":0.54})
    api.set_properties(key,{"roughness":0.3})
    with pytest.raises(RuntimeError,match="changed"):
        history.undo(tokens[-2])

@pytest.mark.parametrize("registered", [False, True])
def test_material_edit_preserves_concurrent_changes(tmp_path, registered):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.game_engine.assets.material_asset_service import MATERIAL_SCHEMA, MaterialService

    api = open_editor_api(tmp_path)
    materials = MaterialService(tmp_path, api.database)
    parent = materials.create_material("Brushed")
    target = materials.create_instance("Plate", parent.asset_id)
    original, previous = materials._load(target.asset_id)
    assert json.loads(original.source_path.read_bytes())["schema"] == MATERIAL_SCHEMA
    if registered:
        materials.set_instance_overrides(target.asset_id, {"metallic": 0.8})
    else:
        original.source_path.write_bytes(original.source_path.read_bytes() + b" ")
    other_edit = original.source_path.read_bytes()
    with pytest.raises(ValueError, match="changed"):
        materials._save(target.asset_id, previous, original=original)
    assert original.source_path.read_bytes() == other_edit

def test_cancellation_before_handler_cannot_claim_another_edit(tmp_path, monkeypatch):
    path = tmp_path / "Export.fbx"
    graph, contracts = _file_plan(path, b"matched")
    reviewed = prepare_submission(graph, project_root=str(tmp_path), state_contracts=contracts)
    ctx = _context(reviewed, tmp_path)

    def cancel(event):
        if event.event_type == "action_started":
            ctx.cancellation_token.cancel("cancelled before dispatch")

    ctx.event_sink = cancel
    monkeypatch.setattr(engine, "_handle_execute_dcc", lambda *a, **k: pytest.fail("cancelled"))
    result = engine.ActionExecutionEngine().execute_plan(reviewed["graph"], ctx)
    assert not result["acceptance"]["verified"] and not path.exists()
    path.write_bytes(b"matched")
    report = reconcile(engine.ActionExecutionEngine(), reviewed["graph"], _context(reviewed, tmp_path), reviewed["submission_id"])
    assert report["steps"]["save"]["state"] == "not_dispatched"
    assert report["status"] != "postconditions_observed"


def test_payload_binding_is_shared_by_writer_and_inspector():
    graph = _graph({"host": "maya", "operation": "scene.create_locator",
                    "payload": {"name": "CustomLocation", "select": True}})
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared.get("errors")
    writer, query = prepared["graph"]["actions"]
    assert writer["args"]["params"]["name"] == query["args"]["params"]["name"] == "CustomLocation"
    assert "payload" not in writer["args"]
    query["args"]["params"]["name"] = "locator"
    from tech_connector.services.submission_recovery import require_recoverable
    checked = engine.ActionExecutionEngine().validate_plan(prepared["graph"])["graph"]
    with pytest.raises(ValueError, match="No independent"):
        require_recoverable(checked, "review", None)
    repaired = prepare_submission(prepared["graph"])
    assert repaired["ready"] and query["id"] not in repaired["readers"]["save"]
    assert [a["args"]["params"]["name"] for a in repaired["graph"]["actions"]
            if a["id"] in repaired["readers"]["save"]] == ["CustomLocation"]


@pytest.mark.parametrize("alias", ["arguments", "payload", "input"])
def test_editor_alias_cannot_bypass_revision_guard(tmp_path, alias):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    api = open_editor_api(tmp_path)
    asset_id = api.create_asset("tc.material", "Panel").asset_id
    root = str(tmp_path)
    args = {"host":"tech_connector", "operation":"editor.set_properties",
            "payload":{"asset_id":asset_id,"values":{"roughness":0.3}}}
    graph = {"host_session_snapshot":{"host":"tech_connector","project_dir":root},
             "actions":[{"id":"edit","type":"execute_dcc",alias:args}]}
    reviewed = prepare_submission(graph, project_root=root)
    assert reviewed["ready"], reviewed.get("errors")
    assert asset_id in reviewed["graph"]["reviewed_asset_versions"]
    api.set_properties(asset_id, {"roughness":0.8})
    result = engine.ActionExecutionEngine().execute_plan(reviewed["graph"], _context(reviewed, tmp_path))
    assert not result["acceptance"]["verified"]
    assert api.properties(asset_id)["roughness"] == 0.8
    reviewed["graph"].pop("reviewed_asset_versions")
    result = engine.ActionExecutionEngine().execute_plan(reviewed["graph"], _context(reviewed, tmp_path))
    assert result["status"] == "rejected"


@pytest.mark.parametrize("where", ["inner", "envelope", "code"])
def test_disagreeing_dcc_arguments_are_rejected(where):
    graph = _graph({"host":"maya", "operation":"scene.create_locator","params":{"name":"A"}})
    row = graph["actions"][0]
    if where == "inner":
        row["args"]["payload"] = {"name":"B"}
    elif where == "code":
        row["args"].update(operation="script.run", params={"code":"pass"}, code="x = 1")
    else:
        row["input"] = dict(row["args"], params={"name":"B"})
    assert not prepare_submission(graph)["ready"]
    assert not engine.ActionExecutionEngine().validate_plan(graph)["valid"]
    result = engine.ActionExecutionEngine().execute_plan(graph, engine.ExecutionContext(approved=True))
    assert result["status"] == "rejected"


@pytest.mark.parametrize("during", ["source", "sidecar"])
def test_concurrent_identical_replacement_invalidates_asset_view(tmp_path, monkeypatch, during):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.services import state_inspection as inspection
    api = open_editor_api(tmp_path)
    key = api.create_asset("tc.material", "Sky").asset_id
    path = api.database.asset(key).source_path
    if during == "sidecar":
        path = path.with_name(path.name + ".tcmeta")
    actual = inspection._read_document

    def interleave(root, filename):
        snapshot = actual(root, filename)
        if filename.endswith(".tcmeta"):
            replacement = tmp_path / "alternate"
            replacement.write_bytes(path.read_bytes())
            replacement.replace(path)
        return snapshot

    monkeypatch.setattr(inspection, "_read_document", interleave)
    with pytest.raises(ValueError, match="changed during inspection"):
        inspection.inspect_garden_asset(tmp_path, key)


@pytest.mark.parametrize("case", [
    "complete", "lost", "no_change", "other_session", "other_target", "other_config",
    "concurrent", "unreviewed", "ack_only", "wrong_value", "another_revision",
])
def test_reviewed_mcp_write_requires_an_independent_session_and_object(tmp_path, monkeypatch, case):
    config = tmp_path / "fixture.json"
    config.write_bytes(b"{}")
    binding = {"server": "fixture"}
    snapshot = dict(binding, host="mcp", session_id="project-a", config=str(config),
                    config_sha256=hashlib.sha256(config.read_bytes()).hexdigest())
    write = dict(binding, tool="edit", arguments={"object": "mesh-A", "count": 42})
    read = dict(binding, tool="inspect", arguments={"id": "mesh-A"})
    checks = [{"path":"structured_content.state.count", "equals":42}]
    graph = {"host_session_snapshot": snapshot, "actions":[
        {"id":"edit", "type":"mcp_call_tool", "args":write},
        {"id":"check", "type":"mcp_read_tool", "args":read,
         "depends_on":["edit"], "expected_outcomes":checks}]}
    contract = {"edit":{"write_args":write, "read_args":read, "reader":"check",
                        "expected_outcomes":checks, "target_fields":{"object":"id"}}}
    spec = {"edit":{"reader":"mcp.structured.v1", "write_args":write, "target":"mesh-A",
                    "before_revision":"r0", "before":{"count":4, "owner":"A"},
                    "after":{"count":42, "owner":"A"}}}
    if case == "unreviewed":
        contract.clear()
    ready = prepare_submission(graph, project_root=str(tmp_path), readback_contracts=contract,
                               state_contracts=spec)
    if case == "unreviewed":
        assert not ready["ready"]
        return
    assert ready["ready"], ready.get("errors")
    ready["policy"]["mcp_config_path"] = str(config)
    store = {"session_id":"project-a", "target":"mesh-A", "revision":"r0",
             "state":{"count":4, "owner":"A"}}
    if case == "other_session":
        store["session_id"] = "project-b"
    if case == "other_target":
        store["target"] = "mesh-B"
    if case == "other_config":
        config.write_bytes(b'{"changed":true}')
    if case == "concurrent":
        store["revision"] = "r1"
    writes = []

    def call(action, context):
        args = action["args"]
        reading = action["type"] == "mcp_read_tool"
        if not reading:
            writes.append(args["tool"])
            if case != "no_change":
                store["state"]["count"] = args["arguments"]["count"]
                if case == "wrong_value":
                    store["state"]["owner"] = "B"
                store["revision"] = "r2"
            if case == "lost":
                raise ConnectionError("lost acknowledgement")
        body = copy.deepcopy(store) if reading and case != "ack_only" else {"ok":True}
        return {"ok":True, "status":"completed", "server":args["server"], "tool":args["tool"],
                "read_only":reading, "arguments":args["arguments"], "structured_content":body}

    monkeypatch.setattr(engine, "_handle_mcp_call_tool", call)
    monkeypatch.setattr(engine, "_handle_mcp_read_tool", call)
    result = engine.ActionExecutionEngine().execute_plan(ready["graph"], _context(ready,tmp_path))
    assert result["acceptance"]["verified"] is (case in {"complete","another_revision"}), result["validation"]["errors"]
    if case == "another_revision":
        store["revision"] = "r3"
    followup = reconcile(engine.ActionExecutionEngine(), ready["graph"], _context(ready,tmp_path), ready["submission_id"])
    assert not followup["writes_dispatched"]
    assert (followup["status"] == "postconditions_observed") is (case in {"complete","lost"}), followup
    assert len(writes) == int(case not in {"other_target","other_config","other_session","ack_only","concurrent"})


@pytest.mark.parametrize("case", ["save", "delete", "interrupted", "concurrent", "late_edit", "drift"])
def test_collection_write_and_recovery_compare_the_full_document(tmp_path, monkeypatch, case):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.game_engine.assets import collection_state

    api = open_editor_api(tmp_path)
    params = {"name":"Landscape"}
    if case == "delete":
        api.save_content_browser_collection(**params)
    else:
        params["asset_ids"] = [api.create_asset("tc.material", "Stone").asset_id]
    root = str(tmp_path)
    op = "editor." + (collection_state.DELETE if case == "delete" else collection_state.SAVE)
    graph = {"host_session_snapshot":{"host":"tech_connector","project_dir":root},
             "actions":[{"id":"change","type":"execute_dcc",
                         "args":{"host":"tech_connector","operation":op,"params":params}}]}
    ready = prepare_submission(graph, project_root=root)
    assert ready["ready"], ready.get("errors")
    ready = json.loads(json.dumps(ready))
    ctx = _context(ready,tmp_path)
    path = tmp_path / ".tech_connector" / "content_browser.json"
    if case == "concurrent":
        api.save_content_browser_collection("Unrelated")
    dispatch = engine._handle_execute_dcc

    def wrapped(action, context, **kwargs):
        if case == "late_edit":
            path.write_text(json.dumps({"collections":[{"name":"Unrelated"}],
                                       "schema":collection_state.CONTENT_BROWSER_STATE_SCHEMA}))
        result = dispatch(action, context, **kwargs)
        if case == "interrupted":
            raise ConnectionError("saved but response lost")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", wrapped)
    result = engine.ActionExecutionEngine().execute_plan(ready["graph"], ctx)
    assert result["acceptance"]["verified"] is (case in {"save", "delete", "drift"}), str(result.get("action_statuses"))[:500]
    if case in {"concurrent", "late_edit"}:
        assert [r["name"] for r in json.loads(path.read_bytes())["collections"]] == ["Unrelated"]
    if case == "drift":
        api.save_content_browser_collection("Unrelated")
    from tech_connector import api as public
    client = object.__new__(public.TechConnectorHeadlessAPI)
    client.settings, client.project_root = {}, root
    client._require_unlocked = lambda: SimpleNamespace(tier="offline")
    monkeypatch.setattr(public, "TechConnectorHeadlessAPI", lambda **kw: client)
    followup = public.reconcile_submission(ready["graph"], submission_id=ready["submission_id"], policy=ready["policy"])
    assert (followup["status"] == "postconditions_observed") is (case in {"save", "delete", "interrupted"}), followup
    assert followup["writes_dispatched"] == 0


@pytest.mark.parametrize("family", ["shipping_package", "release_channel", "symbol"])
@pytest.mark.parametrize("case", ["complete","lost_reply","changed_input","changed_destination","late_input"])
def test_manifest_approval_covers_inputs_and_destination(tmp_path, monkeypatch, family, case):
    from tech_connector.game_engine.integration.shipping_package_service import create_shipping_package_manifest

    package = tmp_path / "package"
    package.mkdir()
    content = package / "Player.pdb"
    content.write_bytes(b"Example build")
    root = str(tmp_path)
    output = tmp_path / "data.json"
    if family == "shipping_package":
        output = package / "shipping-manifest.json"
        params = {"product_id":"Example","version":"1.2.3","package_directory":str(package)}
    elif family == "release_channel":
        receipt = create_shipping_package_manifest(package, product_id="Example", version="1.2.3")
        params = {"package_manifest":receipt["manifest_path"], "channel":"beta",
                  "rollout_salt":"test-only-channel-v1", "output_path":str(output)}
    else:
        params = {"product_id":"Example","version":"1.2.3","build_id":"test1",
                  "output_path":str(output), "build_directory":str(package)}
    args = {"host":"tech_connector","operation":"editor.create_" + family + "_manifest", "params":params}
    graph = {"host_session_snapshot":{"host":"tech_connector","project_dir":root},
             "actions":[{"id":"build","type":"execute_dcc","args":args}]}
    prepared = prepare_submission(graph, project_root=root)
    assert prepared["ready"], prepared.get("errors")
    assert not output.exists()
    if case == "changed_input":
        content.write_bytes(b"Another build")
    if case == "changed_destination":
        output.write_bytes(b"reserved")
    dispatch = engine._handle_execute_dcc

    def deliver(action, context, **kwargs):
        if case == "late_input":
            content.write_bytes(b"Changed after final approval")
        response = dispatch(action, context, **kwargs)
        if case == "lost_reply":
            raise ConnectionError("reply lost")
        return response

    monkeypatch.setattr(engine, "_handle_execute_dcc", deliver)
    ctx = _context(prepared,tmp_path)
    result = engine.ActionExecutionEngine().execute_plan(prepared["graph"], ctx)
    assert result["acceptance"]["verified"] is (case == "complete"), str(result.get("action_statuses"))[:550]
    report = reconcile(engine.ActionExecutionEngine(), prepared["graph"], ctx, prepared["submission_id"])
    assert (report["status"] == "postconditions_observed") is (case in {"complete","lost_reply"}), report
    if case == "changed_destination":
        assert output.read_bytes() == b"reserved"
    elif case in {"changed_input", "late_input"}:
        assert not output.exists()
    else:
        content.write_bytes(b"modified after verification")
        changed = reconcile(engine.ActionExecutionEngine(), prepared["graph"], ctx, prepared["submission_id"])
        assert changed["status"] == "reconciliation_required" and changed["writes_dispatched"] == 0


@pytest.mark.parametrize("case", ["saved","stale","lost","root_replaced","legacy","wrong_bytes"])
def test_godot_scene_save_rechecks_disk_and_editor_identity(tmp_path, monkeypatch, case):
    from tech_connector.bridges.godot import godot_bridge

    scene = tmp_path / "Main.tscn"
    scene.write_bytes(b"original")
    expected = b"reviewed"
    before = inspect_project_output(tmp_path, str(scene))
    args = {"host":"godot", "operation":"scene.save", "params":{}}
    session = {"port":9020,"active_port":9020,"process_id":55,"scene":"res://Main.tscn",
               "project_path":str(tmp_path),"session_id":"editor1","scene_root_id":"777","ok":True}
    graph = _graph(args)
    graph["host_session_snapshot"] = {k:session[k] for k in ("process_id","scene","project_path")}
    graph["host_session_snapshot"]["host"] = "godot"
    if case != "legacy":
        session["scene_save_protocol"] = "scene.save_reviewed.v1"
    review = {"write_args":args, "target":str(scene), "reader":"project.file.v1",
              "before":before["state"], "before_revision":before["revision"],
              "after":{"size":len(expected),"sha256":hashlib.sha256(expected).hexdigest()}}
    ready = prepare_submission(graph, project_root=str(tmp_path), state_contracts={"save":review})
    assert ready["ready"], ready.get("errors")
    context = _context(ready,tmp_path)
    context.services["host_mcp_facade_factory"] = lambda _: SimpleNamespace(sessions=lambda: {"sessions":[session.copy()]})
    monkeypatch.setattr(godot_bridge.GodotBridge,"session_info",lambda *a, **kw: session.copy())
    writes = []

    def write(action, context):
        review = godot_bridge._SAVE_REVIEW.get()
        assert review and review["sha256"] == before["state"]["sha256"]
        writes.append(review["scene_path"])
        scene.write_bytes(expected if case != "wrong_bytes" else b"other")
        if case == "lost":
            raise ConnectionError("no reply")
        return engine._synchronous_dcc_receipt("godot", "scene.save",
            {"saved":True,"absolute_path":str(scene),"scene_path":session["scene"]},session_port=9020)

    monkeypatch.setattr(engine, "_handle_execute_dcc", write)
    if case == "stale":
        scene.write_bytes(b"outside edit")
    result = engine.ActionExecutionEngine().execute_plan(ready["graph"], context)
    assert result["acceptance"]["verified"] is (case in {"saved","root_replaced"}), str(result["action_statuses"])[:440]
    assert godot_bridge._SAVE_REVIEW.get() is None
    if case == "root_replaced":
        session["scene_root_id"] = "new"
    verdict = reconcile(engine.ActionExecutionEngine(), ready["graph"], context, ready["submission_id"])
    assert (verdict["status"] == "postconditions_observed") is (case in {"saved","lost"}), verdict
    assert writes == ([] if case in {"legacy","stale"} else ["res://Main.tscn"])


def test_asset_reference_alone_does_not_offer_document_verification():
    from tech_connector.services.execution_contracts import describe_operation_contract

    def offers_document_check(operation):
        details = describe_operation_contract("tech_connector", operation)
        return any(row["reader"] == "garden.asset.v1"
                   for row in details.get("reviewed_state_options", ()))

    assert not offers_document_check("editor.open_native_asset")
    assert not offers_document_check("editor.begin_native_play_session")
    assert offers_document_check("editor.auto_setup_ik_rig")
    assert offers_document_check("editor.set_material_instance_overrides")


@pytest.mark.parametrize("race", ["registration", "file", "stale", "clean"])
def test_level_actor_publication_respects_concurrent_writers(tmp_path, monkeypatch, race):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.game_engine.authoring import level_actor_authoring_service as authoring
    from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene

    editor = open_editor_api(tmp_path)
    level = editor.create_asset("tc.level", "Stage")
    level = editor.database.asset(level.asset_id)
    path = level.source_path
    first = path.read_bytes()
    save = authoring.save_federated_scene
    competing = load_federated_scene(path)[0]
    competing.metadata["external_revision"] = 17
    disk_version = []

    def save_while_editing(*args, **kwargs):
        stage = save(*args, **kwargs)
        if race == "file":
            save(path, competing)
            disk_version.append(path.read_bytes())
        if race == "registration":
            editor.database.register_asset(path, level.asset_type, asset_id=level.asset_id, metadata={"tag":"new"})
        return stage

    if race == "stale":
        save(path, competing)
        disk_version.append(path.read_bytes())
    monkeypatch.setattr(authoring, "save_federated_scene", save_while_editing)
    with editor.database.track_registrations() as captured:
        if race == "clean":
            editor.create_level_actor(level.asset_id, "camera")
            assert captured[level.asset_id]["content_hash"] == hashlib.sha256(path.read_bytes()).hexdigest()
            assert captured[level.asset_id]["created"] is False
        else:
            with pytest.raises((ValueError, OSError), match="changed"):
                editor.create_level_actor(level.asset_id, "camera")
            assert path.read_bytes() == (disk_version[0] if disk_version else first)
            if race == "registration":
                assert editor.database.asset(level.asset_id).metadata["tag"] == "new"
            else:
                assert not captured
    assert not list(path.parent.glob(".tc-level-*"))


@pytest.mark.parametrize("kind", [
    "empty", "cube", "point_light", "directional_light", "player_start", "trigger", "camera",
    "duplicate", "delete",
])
@pytest.mark.parametrize("scenario", ["clean", "lost", "foreign"])
def test_actor_changes_verify_reserved_identities_and_all_siblings(tmp_path, monkeypatch, scenario, kind):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.game_engine.authoring import level_actor_authoring_service as authoring

    api = open_editor_api(tmp_path)
    level = api.create_asset("tc.level", "Stage")
    unrelated = api.create_level_actor(level.asset_id, name="Keeper")["actor_ids"][0]
    source = api.create_level_actor(level.asset_id, "camera", name="Source")["actor_ids"][0]
    params = {"level_asset_id": level.asset_id}
    if kind in {"duplicate", "delete"}:
        name = kind + "_level_actors"
        params["actor_ids"] = [source]
    else:
        name = "create_level_actor"
        params.update(actor_type=kind, location=[1, 11, -1], placement_snap=3.0, name="Spawned")
    args = {"host":"tech_connector", "operation":"editor." + name, "params":params}
    graph = {"actions":[{"id":"edit","type":"execute_dcc","args":args}],
             "host_session_snapshot":{"host":"tech_connector","project_dir":str(tmp_path)}}
    prepared = prepare_submission(graph, project_root=str(tmp_path))
    assert prepared["ready"], prepared
    context = engine.ExecutionContext(project_root=str(tmp_path), approved=True, policy=prepared["policy"])
    dispatch = engine._handle_execute_dcc
    calls = []

    def run(action, context, **kwargs):
        if action["type"] != "execute_dcc":
            return dispatch(action, context, **kwargs)
        calls.append(action["id"])
        if scenario == "foreign":
            # Same operation, but another writer in another context owns it.
            token = authoring._placement.set(None)
            try:
                getattr(api, name)(**params)
                if kind == "delete":
                    api.transform_level_actors(level.asset_id, [unrelated], translation=[0, 0, 2])
            finally:
                authoring._placement.reset(token)
            raise ConnectionError("Interrupted before publication")
        result = dispatch(action, context, **kwargs)
        if scenario == "lost":
            raise ConnectionError("Disconnected after publication")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", run)
    answer = engine.ActionExecutionEngine().execute_plan(prepared["graph"], context)
    assert answer["acceptance"]["verified"] is (scenario == "clean"), (
        answer["status"], answer["validation"]["errors"], answer.get("error"))
    verdict = reconcile(engine.ActionExecutionEngine(), prepared["graph"], context, prepared["submission_id"])
    assert (verdict["status"] == "postconditions_observed") is (scenario != "foreign"), verdict
    assert not verdict["writes_dispatched"] and calls == ["edit"]
    rows = api.level_actors(level.asset_id)
    assert len(rows) == (1 if kind == "delete" else 3)
    if kind == "delete":
        assert source not in api.selected_level_actors(level.asset_id)
    if scenario != "foreign":
        api.transform_level_actors(level.asset_id, [unrelated], translation=[3, 0, 0])
        again = reconcile(engine.ActionExecutionEngine(), prepared["graph"], context, prepared["submission_id"])
        assert again["status"] != "postconditions_observed"
        assert not again["writes_dispatched"] and calls == ["edit"]
