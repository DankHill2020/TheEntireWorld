"""Offline recovery checks for Unreal. No editor or model process is started."""
from __future__ import annotations

import inspect
import json
import sys
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.integration.dcc_operation_service import (
    dcc_operation_registry,
    validate_dcc_operation_arguments,
)
from tech_connector.services.action_execution_engine import ActionExecutionEngine, _matches_registered_inspection
from tech_connector.services.execution_progress import _registry_checks_match
from tech_connector.services.prompt.dcc_call_preparation import _attach_registered_inspections
from unreal_tools import blueprint
from unreal_tools.change_inspection import inspect_effect, inspect_project_settings


def _query(operation, params):
    steps, added = _attach_registered_inspections([{
        "action_type": "execute_dcc", "arguments": {
            "operation": operation, "host": "unreal", "params": params, "session_port": 42002,
        },
    }], "", read_only_additions=True)
    assert added == 1
    source, query = [
        {"id": str(i), "type": step["action_type"], "args": step["arguments"],
         "expected_outcomes": step.get("expected_outcomes", [])}
        for i, step in enumerate(steps, 1)
    ]
    assert _matches_registered_inspection(query, source, evidence_only=True)
    assert _registry_checks_match(query, source)
    assert not _registry_checks_match({**query, "expected_outcomes": []}, source)
    args = query["args"]
    assert args["operation"] in {"verification.inspect_effect", "verification.inspect_project_settings"}
    assert not validate_dcc_operation_arguments("unreal", args["operation"], args["params"])
    reader = inspect_effect if args["operation"] == "verification.inspect_effect" else inspect_project_settings
    inspect.signature(reader).bind(**args["params"])
    for replacement in ({"session_port": 42003}, {"params": {**args["params"], "kind": "unrelated"}}):
        assert not _matches_registered_inspection({**query, "args": {**args, **replacement}},
                                                  source, evidence_only=True)
    return query


def _verified(query, result):
    from tech_connector.services.observation_report import inspection_conflict

    if inspection_conflict(query["args"], {"result": result}, {"unreal": 42002}):
        return False
    checks = ActionExecutionEngine._validate_expected_outcomes(
        query, {"result": result}, SimpleNamespace(expected_outcomes=query["expected_outcomes"]))
    return bool(checks and all(check["passed"] for check in checks))


def test_each_registered_reader_uses_approved_input_and_rejects_an_acknowledgment():
    registry = dcc_operation_registry("unreal")
    reader = registry["verification.inspect_effect"]
    assert reader.context_read_safe and not reader.mutates_project
    kinds = set()
    for name, operation in registry.items():
        if operation.inspection.get("operation") != reader.key:
            continue
        params = {key: "/Game/Asset" for key in operation.required}
        params.update({key: [] for key in {"actor_specs", "keys", "rows", "animation_paths"} & params.keys()})
        if name in {"control_rig.set_control_default", "control_rig.set_control_property"}:
            params.update(control_name="Finger", value=1)
            if "property_name" in params:
                params["property_name"] = "initial_value"
        if name == "behavior_tree.author_wait_graph":
            params.update(composite_type="sequence", wait_seconds=[1.0])
        if name == "behavior_tree.author_task_graph":
            params.update(blackboard_path="/Game/Memory", tasks=[{"type": "wait", "seconds": 1.0}])
        if name == "physics.set_body_property":
            params.update(body_name="Wheel", property_name="linear_damping", value=0.25)
        if name == "physics.set_constraint_property":
            params.update(constraint_name="Joint", property_name="parent_dominates", value=False)
        if name == "niagara.set_emitter_property":
            params.update(emitter_name="Plume", property_name="SimTarget", value="CPUSim")
        if name == "niagara.set_module_input":
            params.update(emitter_name="Plume", script_usage="EmitterUpdateScript", module_name="Burst",
                          input_name="Count", value=5)
        if name == "unreal.create_blendspace":
            params.update(skeleton_path="/Game/Hero", animation_paths=["/Game/Run"])
        if name == "blueprint.set_boolean_expression":
            params.update(graph_name="CanOpen", expression="False", save=True)
            expression = _query(name, {**params, "expression": "not Locked", "variables": [{"name": "Locked"}]})
            assert expression["args"]["params"]["kind"] == "expression_gate"
            assert not _verified(expression, {"ok": True, "status": "completed"})
            kinds.add(expression["args"]["params"]["kind"])
        if name == "project.debug":
            params.update(paths=["/Game/Hero.Hero"], save=True)
        if name == "widget.author_from_spec":
            params.update(widgets=[{"id": "Root", "class": "CanvasPanel"},
                                   {"id": "Title", "class": "TextBlock", "parent": "Root",
                                    "text": "Ready", "position": [0, 0], "auto_size": True}])
        if name == "skeletal.import_fbx":
            params.update(source_file="C:/Exports/Hero.fbx", rig_name="Hero")
        if name == "asset.import_fbx_verified":
            params.update(source_file="C:/Exports/Dive.fbx", skeleton_path="/Game/Hero", subject="animation")
        if name == "animation.import_verified":
            params.update(anim_path="C:/Exports/Dive.fbx", destination_path="/Game/Actions", skeleton_path="/Game/Hero")
        if name == "asset.import_textures_verified":
            params.update(source_files=["C:/Exports/Brick.png"])
        query = _query(name, params)
        assert not _verified(query, {"ok": True, "success": True, "status": "completed"})
        kinds.add(query["args"]["params"]["kind"])
    assert kinds == set(reader.input_schema["properties"]["kind"]["enum"])
    assert {"pawn", "pins", "body", "grid", "sound", "table", "ik_setting", "action"}.issubset(kinds)


def _named(path):
    return SimpleNamespace(get_path_name=lambda: path, get_name=lambda: path.rsplit(".", 1)[-1])


class Blueprint:
    def __init__(self):
        self.path = "/Game/Character.Character"
        self.status = "<BlueprintStatus.BS_UP_TO_DATE: 3>"
        self.dirty = False
        self.on_disk = True

    def get_path_name(self):
        return self.path

    def get_outermost(self):
        return SimpleNamespace(is_dirty=lambda: self.dirty, get_path_name=lambda: self.path.split(".")[0])

    def get_editor_property(self, name):
        assert name == "status"
        return self.status

    def generated_class(self):
        return _named(self.path + "_C")


@pytest.fixture
def editor(monkeypatch):
    asset = Blueprint()

    def asset_data(path, disk_only):
        return SimpleNamespace(is_valid=lambda: path == asset.path and (asset.on_disk or not disk_only),
                               package_name=path.split(".")[0],
                               asset_name=path.split(".")[1])

    registry = SimpleNamespace(get_asset_by_object_path=asset_data)
    unreal = SimpleNamespace(
        Blueprint=Blueprint,
        EditorAssetLibrary=SimpleNamespace(load_asset=lambda path: asset),
        AssetRegistryHelpers=SimpleNamespace(get_asset_registry=lambda: registry),
        BlueprintEditorLibrary=SimpleNamespace(compile_blueprint=lambda _: pytest.fail("Reader mutated Blueprint")),
    )
    monkeypatch.setitem(sys.modules, "unreal", unreal)
    return unreal, asset


@pytest.fixture
def replication(editor):
    from enum import IntEnum

    unreal, asset = editor
    unreal.Actor = type("Actor", (), {})
    unreal.BlueprintStatus = IntEnum("BlueprintStatus", ["BS_UP_TO_DATE", "BS_DIRTY", "BS_ERROR"])
    modes = IntEnum("BlueprintVariableReplication", ["NONE", "REPLICATED", "REP_NOTIFY"])
    unreal.BlueprintVariableReplication = modes
    asset.status = unreal.BlueprintStatus.BS_UP_TO_DATE
    package = asset.get_outermost()
    asset.get_outermost = lambda: package
    asset.get_class = lambda: _named("/Script/Engine.Blueprint")
    generated = _named("/Game/Character.Character_C")
    generated.get_class = lambda: _named("/Script/Engine.BlueprintGeneratedClass")
    generated.get_outermost = asset.get_outermost
    asset.generated_class = lambda: generated
    actor = unreal.Actor()
    actor.get_class = lambda: generated
    actor.get_path_name = lambda: "/Game/Character.Default__Character_C"
    actor.get_outermost = asset.get_outermost
    actor.props = {"replicates": True}
    actor.get_editor_property = actor.props.__getitem__
    unreal.get_default_object = lambda cls: actor if cls is generated else None
    declared, inherited = ["Fuel", "HasBoost", "Color"], ["/Script/Engine.Actor.Owner"]
    flags = {"Fuel": modes.REPLICATED, "HasBoost": modes.REPLICATED, "Color": modes.NONE}
    types = {"Fuel": "int", "HasBoost": "bool", "Color": "string"}
    api = unreal.BlueprintEditorLibrary
    api.list_member_variable_names = lambda bp, include: declared + (inherited if include else [])
    api.get_blueprint_variable_replication = lambda bp, name: flags[name]
    api.get_member_variable_type = lambda bp, name: SimpleNamespace(export_text=lambda: f'(PinCategory="{types[name]}")')
    return SimpleNamespace(unreal=unreal, asset=asset, actor=actor, generated=generated, declared=declared,
                           inherited=inherited, flags=flags, modes=modes, types=types,
                           args={"blueprint_path": "/Game/Character", "replicated_variables": ["Fuel", "HasBoost"]})


@pytest.fixture
def animation_fbx(editor, tmp_path):
    import hashlib

    unreal, _ = editor
    folder = "/Game/Movement"
    source = tmp_path / "Slide.fbx"
    # Only the header and provenance are read. The editor double supplies the imported sequence.
    source.write_bytes(b"Kaydara FBX Binary  \x00\x1a\x00" + (7400).to_bytes(4, "little") + bytes(128))
    current = {}
    for name in ("AnimSequence", "Skeleton", "AssetImportData"):
        setattr(unreal, name, type(name, (), {}))

    def register(cls, path):
        asset = cls()
        package = _named(path)
        package.is_dirty = lambda: asset.dirty
        name = path.rsplit("/", 1)[1]
        asset.dirty, asset.on_disk, asset.props = False, True, {}
        asset.get_path_name = lambda: path + "." + name
        asset.get_class = lambda: _named("/Script/Engine." + cls.__name__)
        asset.get_outermost = lambda: package
        asset.get_editor_property = asset.props.__getitem__
        asset.tags = {}
        asset.data = SimpleNamespace(package_name=path, asset_name=name, is_valid=lambda: True,
                                     is_redirector=lambda: False, get_tag_value=asset.tags.get,
                                     asset_class_path=SimpleNamespace(package_name="/Script/Engine", asset_name=cls.__name__))
        current[path] = asset
        return asset

    sequence = register(unreal.AnimSequence, folder + "/Slide")
    rig = register(unreal.Skeleton, "/Game/Player")
    importer = unreal.AssetImportData()
    importer.get_outer = lambda: sequence
    importer.get_outermost = sequence.get_outermost
    importer.get_path_name = lambda: sequence.get_path_name() + ":FbxAnimSequenceImportData_0"
    importer.extract_filenames = lambda: [source.as_posix()]
    importer.get_first_filename = lambda: source.as_posix()
    sequence.props.update(skeleton=rig, asset_import_data=importer)
    record = {"RelativeFilename": source.as_posix(), "FileMD5": hashlib.md5(
        source.read_bytes(), usedforsecurity=False).hexdigest()}
    sequence.tags.update(AssetImportData=json.dumps([record]), NumberOfSampledKeys="31", SequenceLength="1.000000",
                         Skeleton="/Script/Engine.Skeleton'/Game/Player.Player'", TargetFrameRate="(Numerator=30,Denominator=1)")
    registry = unreal.AssetRegistryHelpers.get_asset_registry()

    def lookup(path, disk):
        asset = current.get(path.split(".")[0])
        return asset.data if asset and (not disk or asset.on_disk) and asset.get_path_name() == path else None

    registry.get_asset_by_object_path = lookup
    registry.is_loading_assets = lambda: False
    registry.get_assets_by_path = lambda where, recursive, disk: [
        asset.data for p, asset in current.items() if p.rsplit("/", 1)[0] == where and (not disk or asset.on_disk)]
    unreal.load_asset = unreal.EditorAssetLibrary.load_asset = current.get
    unreal.EditorAssetLibrary.does_asset_exist = lambda path: path.split(".")[0] in current
    unreal.AnimationLibrary = SimpleNamespace(
        get_animation_track_names=lambda asset: ["root", "hips"], get_num_frames=lambda asset: 30,
        get_num_keys=lambda asset: 31, get_sequence_length=lambda asset: 1.0,
        does_bone_name_exist=lambda asset, name: asset is sequence and name in ("root", "hips"))
    base = {"skeleton_path": "/Game/Player", "destination_path": folder}
    args = {"animation.import_verified": {**base, "anim_path": str(source)},
            "asset.import_fbx_verified": {**base, "source_file": str(source), "subject": "animation"}}
    return SimpleNamespace(unreal=unreal, registry=registry, rig=rig, sequence=sequence, current=current,
                           importer=importer, source=source, record=record, args=args, register=register)


@pytest.mark.parametrize("operation", ["animation.import_verified", "asset.import_fbx_verified"])
def test_animation_fbx_checks_saved_metadata_tracks_and_selected_skeleton(animation_fbx, operation):
    from copy import copy

    state = animation_fbx
    query = _query(operation, state.args[operation])
    params = query["args"]["params"]
    observed = inspect_effect(**params)
    assert _verified(query, observed)
    assert observed["facts"]["tracks"] == ["root", "hips"]
    lib = state.unreal.AnimationLibrary
    for obj, key, wrong in (
        (state.sequence, "on_disk", False), (state.rig, "dirty", True), (state.rig, "on_disk", False),
        (state.sequence, "get_class", lambda: _named("/Script/Engine.AnimMontage")),
        (state.sequence.data, "is_redirector", lambda: True),
        (state.importer, "get_outer", lambda: state.rig), (state.importer, "get_first_filename", lambda: "Other.fbx"),
        (state.importer, "extract_filenames", lambda: [state.source.as_posix()] * 2),
        (lib, "get_animation_track_names", lambda _: []), (lib, "get_animation_track_names", lambda _: ["root", "ROOT"]),
        (lib, "does_bone_name_exist", lambda *_: 1), (lib, "get_num_keys", lambda _: 30),
        (lib, "get_num_frames", lambda _: 0), (lib, "get_sequence_length", lambda _: 1.1),
    ):
        original = getattr(obj, key)
        setattr(obj, key, wrong)
        with pytest.raises(ValueError):
            inspect_effect(**params)
        setattr(obj, key, original)
    state.sequence.props["skeleton"] = copy(state.rig)
    with pytest.raises(ValueError, match="Skeleton"):
        inspect_effect(**params)
    state.sequence.props["skeleton"] = state.rig
    tags = state.sequence.tags
    for key, bad in (("NumberOfSampledKeys", "30"), ("SequenceLength", "0.5"),
                     ("TargetFrameRate", "(Numerator=60,Denominator=1)"),
                     ("Skeleton", "/Script/Engine.Skeleton'/Game/Other.Other'"),
                     ("AssetImportData", json.dumps([state.record, state.record])),
                     ("AssetImportData", json.dumps([{**state.record, "FileMD5": ""}]))):
        original = tags[key]
        tags[key] = bad
        with pytest.raises(ValueError):
            inspect_effect(**params)
        tags[key] = original


def test_animation_fbx_disallows_other_import_modes_and_forged_measurements(animation_fbx):
    from unreal_tools.change_inspection import _observation

    for operation, args in animation_fbx.args.items():
        query = _query(operation, args)
        params = query["args"]["params"]
        facts = inspect_effect(**params)["facts"]
        for bad in ({"field": ""}, {"subject": "Slide.fbx"}, {"subject": "C:/%TEMP%/Slide.fbx"},
                    {"detail": "static_mesh"}, {"require_saved": False}, {"extra": 1}, {"slot": True}):
            assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
            with pytest.raises(ValueError):
                inspect_effect(**{**params, **bad})
        for bad in ({"skeleton": "/Game/Other.Other"}, {"saved_package": "/Game/Other"},
                    {"registry_keys": "30"}, {"duration": True}, {"frames": 30.0}, {"keys": False},
                    {"current_targets": []}, {"registry_duration": "NaN"}, {"binary_version": "7400"},
                    {"file_md5": "0" * 32}, {"tracks": ["root"]}, {"bones": {"root": True, "hips": 1}}):
            assert not _verified(query, _observation(inspect_effect, params, {**facts, **bad}))


@pytest.mark.parametrize("filename", ["../../Slide.fbx", "../Slide.fbx"])
def test_animation_fbx_resolves_relative_registry_tag_without_reading_a_metadata_path(animation_fbx, filename):
    from unreal_tools.change_inspection import _observation

    state = animation_fbx
    query = _query("animation.import_verified", state.args["animation.import_verified"])
    params = query["args"]["params"]
    root = state.source.parent
    bases = {".": str(root / "Bin"), "Content": str(root / "Content")}
    state.unreal.Paths = SimpleNamespace(project_content_dir=lambda: "Content", convert_relative_path_to_full=bases.__getitem__)
    state.sequence.tags["AssetImportData"] = json.dumps([{**state.record, "RelativeFilename": filename}])
    observed = inspect_effect(**params)
    assert _verified(query, observed)
    invalid = {**observed["facts"], "path_roots": {"content": "Unknown", "base": "Unknown"}}
    assert not _verified(query, _observation(inspect_effect, params, invalid))
    state.sequence.tags["AssetImportData"] = json.dumps([{**state.record, "RelativeFilename": "../Other/Slide.fbx"}])
    with pytest.raises(ValueError, match="registered FBX source"):
        inspect_effect(**params)


def test_animation_fbx_source_edit_during_last_native_read_is_not_credited(animation_fbx):
    state = animation_fbx
    params = _query("animation.import_verified", state.args["animation.import_verified"])["args"]["params"]
    reads = iter((1, 2))

    def read_length(asset):
        if next(reads) == 2:
            state.source.write_bytes(b"changed while inspecting the imported clip")
        return 1.0

    state.unreal.AnimationLibrary.get_sequence_length = read_length
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_effect(**params)


def test_animation_fbx_rejects_duplicate_destinations_and_track_drift(animation_fbx):
    state = animation_fbx
    params = _query("animation.import_verified", state.args["animation.import_verified"])["args"]["params"]
    duplicate = SimpleNamespace(**{**vars(state.sequence.data), "asset_name": "Slide_1",
                                   "package_name": "/Game/Movement/Slide_1"})
    state.current[duplicate.package_name] = SimpleNamespace(data=duplicate, on_disk=False)
    with pytest.raises(ValueError, match="ambiguous"):
        inspect_effect(**params)
    del state.current[duplicate.package_name]
    tracks = iter((["root", "hips"], ["hips", "root"]))
    state.unreal.AnimationLibrary.get_animation_track_names = lambda _: next(tracks)
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_effect(**params)


@pytest.mark.parametrize("operation", ["animation.import_verified", "asset.import_fbx_verified"])
def test_lost_animation_fbx_reply_rechecks_saved_sequence_without_reimporting(
        animation_fbx, monkeypatch, tmp_path, operation):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools.animation_import_adapter import import_animation_verified
    from unreal_tools.asset_transfer_adapter import import_fbx_verified

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = animation_fbx
    args = state.args[operation]
    session = {"host": "unreal", "port": 42002, "pid": 415, "scene": "/Game/Maps/Play", "ok": True}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "clip", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": args}}]}
    bad = {"destination_name": "NewSlide"} if "anim_path" in args else {"assemble_lods": True, "save": False}
    for key, value in bad.items():
        args[key] = value
        assert not prepare_submission(graph)["ready"]
        del args[key]
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    query = _query(operation, args)
    package = state.sequence.data.package_name
    del state.current[package]
    with pytest.raises(ValueError, match="registry entry"):
        inspect_effect(**query["args"]["params"])
    calls, saves = [], []

    class Options(dict):
        get_editor_property = dict.__getitem__
        set_editor_property = dict.__setitem__

    def import_tasks(tasks):
        task, = tasks
        calls.append(task["filename"])
        assert task["save"] is True and task["options"]["skeleton"] is state.rig
        assert task["options"]["import_mesh"] is False and task["options"]["import_animations"] is True
        state.current[package] = state.sequence
        task["imported_object_paths"] = [state.sequence.get_path_name()]

    def save(path, only_if_is_dirty):
        saves.append(path)
        return True

    def send(action, context, **kwargs):
        request = action["args"]
        if request["operation"] == operation:
            writer = import_animation_verified if "anim_path" in args else import_fbx_verified
            writer(**request["params"])
            raise ConnectionError("Lost response after FBX save")
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    state.unreal.AssetImportTask = state.unreal.FbxImportUI = Options
    state.unreal.FBXImportType = SimpleNamespace(FBXIT_ANIMATION="animation")
    state.unreal.AssetToolsHelpers = SimpleNamespace(get_asset_tools=lambda: SimpleNamespace(import_asset_tasks=import_tasks))
    state.unreal.EditorAssetLibrary.save_asset = save
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    assert _verified(query, inspect_effect(**query["args"]["params"]))
    original = state.source.read_bytes()
    for dirty, data, observed in ((False, original, True), (True, original, False),
                                  (False, original[:-1] + b"X", False), (False, b"invalid", False)):
        state.source.write_bytes(data)
        state.sequence.dirty = dirty
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        assert (report["status"] == "postconditions_observed") == observed, report
    state.source.write_bytes(original)
    session["pid"] += 1
    report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
    assert report["status"] == "session_changed" and not report["writes_dispatched"]
    assert calls == [str(state.source)] and saves == [state.sequence.get_path_name()]


@pytest.fixture
def skeletal_fbx(animation_fbx):
    state = animation_fbx
    unreal = state.unreal
    folder = "/Game/Characters/Lynx"
    for name in ("SkeletalMesh", "PhysicsAsset", "SkeletalMeshEditorSubsystem"):
        setattr(unreal, name, type(name, (), {}))
    mesh = state.register(unreal.SkeletalMesh, folder + "/SKM_Lynx")
    rig = state.register(unreal.Skeleton, folder + "/SK_Lynx")
    collision = state.register(unreal.PhysicsAsset, folder + "/PHYS_Lynx")
    owner = unreal.AssetImportData()
    owner.get_outer = lambda: mesh
    owner.get_outermost = mesh.get_outermost
    owner.get_path_name = lambda: mesh.get_path_name() + ":FbxSkeletalMeshImportData_0"
    owner.extract_filenames = state.importer.extract_filenames
    owner.get_first_filename = state.importer.get_first_filename
    mesh.props.update(skeleton=rig, physics_asset=collision, asset_import_data=owner)
    parents = {"root": "None", "hips": "root", "spine": "hips"}
    rig.get_reference_pose = state.rig.get_reference_pose = lambda: SimpleNamespace(get_bone_names=lambda: list(parents))
    mesh.get_bone_parent = parents.__getitem__
    mesh.get_bone_children = lambda name: [child for child, parent in parents.items() if parent == name]
    mesh.tags.update(AssetImportData=json.dumps([state.record]), LODs="1", Bones="3", Vertices="120", Triangles="90",
                     Skeleton=f"/Script/Engine.Skeleton'{rig.get_path_name()}'",
                     PhysicsAsset=f"/Script/Engine.PhysicsAsset'{collision.get_path_name()}'")
    collision.tags.update(Bodies="2", Constraints="1")
    render = {"ok": True, "skeletal_mesh_path": mesh.get_path_name(), "lod_count": 1,
              "lods": [{"vertex_count": 120, "triangle_count": 90, "lod_index": 0}]}
    physics = {"ok": True, "status": "inspected", "asset_path": collision.get_path_name(),
               "body_count": 2, "constraint_count": 1,
               "bodies": [{"index": i, "name": f"Body_{i}", "bone_name": name, "capsule_count": 0, "capsules": [],
                           "sphere_count": 1, "box_count": 0, "convex_count": 0} for i, name in enumerate(("hips", "spine"))],
               "constraints": [{"index": 0, "name": "Joint_0", "bone_name_a": "hips", "bone_name_b": "spine"}]}
    unreal.AIStudioBridgeLibrary = SimpleNamespace(
        inspect_skeletal_mesh_lo_ds=lambda p: json.dumps(render) if p == mesh.data.package_name else "{}",
        inspect_physics_asset=lambda p: json.dumps(physics) if p == collision.data.package_name else "{}")
    editor = SimpleNamespace(get_lod_count=lambda m: 1, get_num_sections=lambda m, i: 1,
                             get_num_verts=lambda m, i: 120,
                             is_physics_asset_compatible=lambda m, p: m is mesh and p is collision)
    unreal.get_editor_subsystem = lambda cls: editor if cls is unreal.SkeletalMeshEditorSubsystem else None
    return SimpleNamespace(unreal=unreal, mesh=mesh, rig=rig, collision=collision, importer=owner, render=render,
                           physics=physics, current=state.current, existing=state.rig, parents=parents, editor=editor,
                           source=state.source, args={"source_file": str(state.source), "rig_name": "Lynx"})


def test_skeletal_fbx_checks_saved_import_links_bones_and_render_geometry(skeletal_fbx):
    from copy import copy

    state = skeletal_fbx
    query = _query("skeletal.import_fbx", state.args)
    params = query["args"]["params"]
    result = inspect_effect(**params)
    assert _verified(query, result)
    assert result["facts"]["physics"]["path"] == state.collision.get_path_name()
    for obj in (state.mesh, state.rig, state.collision):
        obj.dirty = True
        with pytest.raises(ValueError, match="outstanding"):
            inspect_effect(**params)
        obj.dirty, obj.on_disk = False, False
        with pytest.raises(ValueError, match="on-disk"):
            inspect_effect(**params)
        obj.on_disk = True
    for table, key, bad in (
        (state.mesh.props, "skeleton", copy(state.rig)), (state.mesh.props, "physics_asset", copy(state.collision)),
        (state.mesh.tags, "PhysicsAsset", "None"), (state.mesh.tags, "Skeleton", "/Game/Player.Player"),
        (state.parents, "spine", "spine"), (state.parents, "hips", "None"), (state.parents, "root", None),
        (vars(state.rig.data.asset_class_path), "asset_name", "SkeletalMesh"),
        (state.mesh.tags, "Bones", "4"), (state.mesh.tags, "LODs", "2"),
        (state.render, "skeletal_mesh_path", "/Game/Other.Other"), (state.render["lods"][0], "triangle_count", 0),
        (state.render["lods"][0], "vertex_count", 119), (state.render["lods"][0], "lod_index", False),
        (state.physics["bodies"][0], "bone_name", "other"), (state.physics["bodies"][1], "sphere_count", 0),
        (state.physics["bodies"][0], "capsule_count", 1), (state.physics["bodies"][1], "name", "Body_0"),
        (state.physics["constraints"][0], "bone_name_b", "root"), (state.collision.tags, "Bodies", "1"),
        (state.physics, "asset_path", "/Game/Other.Other"), (state.physics, "constraint_count", True),
    ):
        original = table[key]
        table[key] = bad
        with pytest.raises(ValueError):
            inspect_effect(**params)
        table[key] = original
    state.editor.is_physics_asset_compatible = lambda *_: False
    with pytest.raises(ValueError, match="incompatible"):
        inspect_effect(**params)


def test_skeletal_fbx_rechecks_capsule_dimensions_and_dependency_replacement(skeletal_fbx):
    from copy import copy

    state = skeletal_fbx
    params = _query("skeletal.import_fbx", state.args)["args"]["params"]
    capsule = {"radius": 2.0, "cylinder_length": 3.0, "total_length": 7.0}
    state.physics["bodies"][0].update(capsule_count=1, sphere_count=0, capsules=[capsule])
    assert inspect_effect(**params)["facts"]["physics"]["compatible"] is True
    capsule["radius"] = 0
    with pytest.raises(ValueError, match="capsule dimensions"):
        inspect_effect(**params)
    capsule["radius"] = 2.0
    passes = iter((1, 2))

    def sections(*_):
        if next(passes) == 2:
            state.current[state.rig.data.package_name] = copy(state.rig)
        return 1

    state.editor.get_num_sections = sections
    with pytest.raises(ValueError, match="dependency replaced"):
        inspect_effect(**params)


def test_skeletal_fbx_rejects_unsupported_requests_and_rebound_facts(skeletal_fbx):
    from unreal_tools.change_inspection import _observation

    query = _query("skeletal.import_fbx", skeletal_fbx.args)
    params = query["args"]["params"]
    for bad in ({"field": "SKM_Lynx"}, {"subject": "Lynx.fbx"}, {"target": "/Game/Characters/.."},
                {"detail": "/Game/Existing"}, {"extra": "update"}, {"slot": "/Game/Player"},
                {"extra": "use_existing", "slot": "/Game/Player"}, {"options": 1}, {"require_saved": False}):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **bad})
    facts = inspect_effect(**params)["facts"]
    root, *others = facts["hierarchy"]
    for bad in ({"object_path": "/Game/Other.Other"}, {"current_targets": []}, {"saved_skeleton": "/Game/Other"},
                {"file_md5": "0" * 32}, {"levels": [{"vertices": 120, "sections": True}]},
                {"hierarchy": [{**root, "children": []}, *others]}, {"registry_triangles": "1"},
                {"physics": {**facts["physics"], "compatible": 1}}, {"physics": None}):
        assert not _verified(query, _observation(inspect_effect, params, {**facts, **bad}))


def test_skeletal_fbx_fails_when_geometry_or_import_ownership_changes_between_reads(skeletal_fbx):
    state = skeletal_fbx
    params = _query("skeletal.import_fbx", state.args)["args"]["params"]
    sections = iter((1, 2))
    state.editor.get_num_sections = lambda *_: next(sections)
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_effect(**params)

    def change_owner(*args):
        state.mesh.props["asset_import_data"] = state.unreal.AssetImportData()
        return 1

    state.editor.get_num_sections = change_owner
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_effect(**params)


@pytest.mark.parametrize("mode", ["new_physics", "new_skeleton", "selected_skeleton"])
def test_lost_skeletal_fbx_reply_requires_every_saved_dependency_without_reimporting(
        skeletal_fbx, mode, monkeypatch, tmp_path):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools.skeletal_mesh_import import import_skeletal_mesh_fbx

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = skeletal_fbx
    args, operation = dict(state.args), "skeletal.import_fbx"
    creates_physics = mode == "new_physics"
    if not creates_physics:
        args["create_physics_asset"] = False
        state.mesh.props["physics_asset"] = None
        state.mesh.tags["PhysicsAsset"] = "None"
    if mode == "selected_skeleton":
        args.update(skeleton_mode="use_existing", existing_skeleton_path="/Game/Player",
                    destination_path="/Game/Characters/Lynx")
        state.rig = state.existing
        state.mesh.props["skeleton"] = state.rig
        state.mesh.tags["Skeleton"] = "/Script/Engine.Skeleton'/Game/Player.Player'"
    session = {"host": "unreal", "port": 42002, "pid": 419, "scene": "/Game/Maps/Run", "ok": True}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "rig", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": args}}]}
    args["existing_skeletal_mesh_path"] = "/Game/Previous"
    assert not prepare_submission(graph)["ready"]
    del args["existing_skeletal_mesh_path"]
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    query = _query(operation, args)
    for path in list(state.current):
        if path.startswith("/Game/Characters/"):
            del state.current[path]
    with pytest.raises(ValueError, match="registry entry"):
        inspect_effect(**query["args"]["params"])
    calls, saves = [], []
    destinations = [state.mesh, state.rig] + ([state.collision] if creates_physics else [])

    class Options(dict):
        get_editor_property = dict.__getitem__
        set_editor_property = dict.__setitem__

    def import_tasks(tasks):
        task, = tasks
        calls.append(task["filename"])
        assert task["destination_path"] + "/" + task["destination_name"] == state.mesh.data.package_name
        assert task["options"]["create_physics_asset"] is creates_physics and task["replace_existing"] is False
        for asset in destinations:
            state.current[asset.data.package_name] = asset

    def save(path, only_if_is_dirty):
        saves.append(path)
        return True

    def send(action, context, **kwargs):
        request = action["args"]
        if request["operation"] == operation:
            import_skeletal_mesh_fbx(**request["params"])
            raise ConnectionError("Lost response after importing mesh and dependencies")
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    state.unreal.AssetImportTask = state.unreal.FbxImportUI = Options
    state.unreal.FBXImportType = SimpleNamespace(FBXIT_SKELETAL_MESH="skeletal_mesh")
    state.unreal.AssetToolsHelpers = SimpleNamespace(get_asset_tools=lambda: SimpleNamespace(import_asset_tasks=import_tasks))
    state.unreal.EditorAssetLibrary.does_directory_exist = lambda path: True
    state.unreal.EditorAssetLibrary.save_asset = save
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    assert _verified(query, inspect_effect(**query["args"]["params"]))
    original = state.source.read_bytes()
    for changed in ("none", "dependency", "source", "assignment"):
        destinations[-1].dirty = changed == "dependency"
        state.source.write_bytes(original[:-1] + b"!" if changed == "source" else original)
        if changed == "assignment":
            state.mesh.props["physics_asset"] = None if creates_physics else state.collision
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        assert (report["status"] == "postconditions_observed") == (changed == "none"), report
    session["pid"] += 1
    report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
    assert report["status"] == "session_changed" and not report["writes_dispatched"]
    assert calls == [str(state.source)] and saves == [obj.data.package_name for obj in destinations]


def _texture_test_png(width, height, value):
    import struct
    import zlib

    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    pixels = (b"\x00" + bytes([value]) * width) * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


@pytest.fixture
def texture_set(tmp_path, monkeypatch):
    import hashlib

    destination = "/Game/Materials/Rock"
    sources = [tmp_path / "Rock_Rough.png", tmp_path / "Rock_Mask.png"]
    current = {}

    class ImportData:
        def __init__(self, owner, source):
            self.owner, self.files = owner, [source.as_posix()]
            self.get_outer = lambda: self.owner
            self.get_outermost = lambda: self.owner.outer
            self.get_path_name = lambda: self.owner.path + ":AssetImportData"
            self.extract_filenames = lambda: self.files
            self.get_first_filename = lambda: self.files[0]

    class Texture:
        def __init__(self, source, width, height):
            self.package = destination + "/" + source.stem
            self.path = self.package + "." + source.stem
            self.width, self.height = width, height
            self.outer = _named(self.package)
            self.dirty, self.on_disk, self.redirected = False, True, False
            self.outer.is_dirty = lambda: self.dirty
            self.importer = ImportData(self, source)
            self.record = {"RelativeFilename": source.as_posix(), "Timestamp": "1730346400",
                           "FileMD5": hashlib.md5(source.read_bytes(), usedforsecurity=False).hexdigest()}
            self.tags = {"Dimensions": f"{width}x{height}", "AssetImportData": json.dumps([self.record])}
            self.data = SimpleNamespace(package_name=self.package, asset_name=source.stem, is_valid=lambda: True,
                                        is_redirector=lambda: self.redirected, get_tag_value=self.tags.get,
                                        asset_class_path=SimpleNamespace(package_name="/Script/Engine", asset_name="Texture2D"))

            self.get_path_name = lambda: self.path
            self.get_class = lambda: _named("/Script/Engine.Texture2D")
            self.get_outermost = lambda: self.outer
            self.blueprint_get_size_x = lambda: self.width
            self.blueprint_get_size_y = lambda: self.height

        def get_editor_property(self, name):
            assert name == "asset_import_data"
            return self.importer

    def lookup(path, disk_only):
        asset = current.get(path)
        return asset.data if asset and (not disk_only or asset.on_disk) else None

    def load(package):
        return current.get(package + "." + package.rsplit("/", 1)[-1])

    for i, source in enumerate(sources, 1):
        source.write_bytes(_texture_test_png(i, 2, i))
        texture = Texture(source, i, 2)
        current[texture.path] = texture
    registry = SimpleNamespace(get_asset_by_object_path=lookup, is_loading_assets=lambda: False,
                               get_assets_by_path=lambda folder, recursive, disk_only: [
                                   t.data for t in current.values() if t.on_disk or not disk_only])
    unreal = SimpleNamespace(Texture2D=Texture, Texture=Texture, AssetImportData=ImportData,
                             AssetRegistryHelpers=SimpleNamespace(get_asset_registry=lambda: registry),
                             EditorAssetLibrary=SimpleNamespace(load_asset=load, does_asset_exist=current.__contains__))
    monkeypatch.setitem(sys.modules, "unreal", unreal)
    return SimpleNamespace(unreal=unreal, sources=sources, current=current, textures=list(current.values()),
                           args={"source_files": list(map(str, sources)), "destination_path": destination})


def test_texture_set_requires_every_imported_png_and_its_saved_registry_entry(texture_set):
    state = texture_set
    query = _query("asset.import_textures_verified", state.args)
    params = query["args"]["params"]
    result = inspect_effect(**params)
    assert _verified(query, result)
    assert [row["object_path"] for row in result["facts"]["textures"]] == list(state.current)
    first, last = state.textures
    one = _query("asset.import_textures_verified", {**state.args, "source_files": str(state.sources[0])})
    assert _verified(one, inspect_effect(**one["args"]["params"]))
    del state.current[last.path]
    with pytest.raises(ValueError, match="registry entry"):
        inspect_effect(**params)
    state.current[last.path] = last
    duplicate = SimpleNamespace(**{**vars(last.data), "asset_name": "Rock_Mask_1", "package_name": last.package + "_1"})
    state.current[duplicate.package_name] = SimpleNamespace(data=duplicate, on_disk=False)
    with pytest.raises(ValueError, match="ambiguous"):
        inspect_effect(**params)
    duplicate.get_tag_value = lambda _: "[]"
    with pytest.raises(ValueError, match="Unidentified"):
        inspect_effect(**params)
    duplicate.get_tag_value = lambda _: json.dumps([{"RelativeFilename": "Other.png"}])
    assert _verified(query, inspect_effect(**params))
    del state.current[duplicate.package_name]
    for obj, key, wrong in (
        (state.unreal.AssetRegistryHelpers.get_asset_registry(), "is_loading_assets", lambda: True),
        (last, "redirected", True), (first, "dirty", True), (last, "on_disk", False),
        (last, "get_class", lambda: _named("/Script/Engine.TextureCube")),
        (last.data.asset_class_path, "asset_name", "TextureCube"), (last.importer, "owner", first),
        (last.importer, "files", first.importer.files), (last.importer, "files", last.importer.files * 2),
        (last, "width", 1), (first, "width", True), (first.importer, "get_first_filename", lambda: "other.png"),
    ):
        original = getattr(obj, key)
        setattr(obj, key, wrong)
        with pytest.raises(ValueError):
            inspect_effect(**params)
        setattr(obj, key, original)
    for bad in ("", "[]", "[{}]", json.dumps([last.record, last.record]), first.tags["AssetImportData"],
                json.dumps([{**last.record, "FileMD5": "0" * 32}]),
                json.dumps([{**last.record, "RelativeFilename": "Rock_Mask.png"}]),
                '[{"FileMD5":"0","FileMD5":"1"}]'):
        last.tags["AssetImportData"] = bad
        with pytest.raises(ValueError):
            inspect_effect(**params)


def test_texture_set_rejects_nonlocal_aliased_or_unverifiable_selectors(texture_set):
    query = _query("asset.import_textures_verified", texture_set.args)
    params = query["args"]["params"]
    for bad in ({"subject": []}, {"subject": "relative.png"}, {"subject": ["//server/share/X.png"]},
                {"subject": ["C:/Folder/../X.png"]}, {"subject": ["C:/Art/X.tga"]},
                {"target": "/Game/Textures/"}, {"require_saved": False}, {"field": True}, {"detail": "unused"}):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **bad})
    with pytest.raises(ValueError, match="Ambiguous texture packages"):
        inspect_effect(**{**params, "subject": ["C:/One/A.png", "C:/Two/a.png"]})


def test_texture_set_controller_rejects_rebound_sources_dimensions_and_registry_data(texture_set):
    from unreal_tools.change_inspection import _observation

    query = _query("asset.import_textures_verified", texture_set.args)
    params = query["args"]["params"]
    facts = inspect_effect(**params)["facts"]
    first, second = facts["textures"]
    assert not _verified(query, _observation(inspect_effect, params, {**facts, "disk_targets": []}))
    for rows in ([first], [second, first], [first, first], [first, second, second]):
        assert not _verified(query, _observation(inspect_effect, params, {**facts, "textures": rows}))
    for bad in ({"file_md5": second["file_md5"]}, {"source": second["source"]}, {"registry_size": "2x2"},
                {"png_size": [True, 2]}, {"texture_size": [2, 2]}, {"filenames": []}, {"import_tag": "[]"},
                {"registry_class": "/Script/Engine.TextureCube"}, {"saved_package": second["saved_package"]}):
        forged = _observation(inspect_effect, params, {**facts, "textures": [{**first, **bad}, second]})
        assert not _verified(query, forged)


@pytest.mark.parametrize("late_source_edit", [False, True])
def test_texture_set_rechecks_prior_assets_after_the_last_source_is_read(texture_set, late_source_edit):
    from copy import copy

    first, last = texture_set.textures
    query = _query("asset.import_textures_verified", texture_set.args)

    passes = iter((1, 2))

    def change_prior_texture():
        if not late_source_edit:
            first.importer = copy(first.importer)
        elif next(passes) == 2:
            texture_set.sources[0].write_bytes(b"changed during second pass")
        return last.height

    last.blueprint_get_size_y = change_prior_texture
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_effect(**query["args"]["params"])


def test_lost_texture_import_reply_reconciles_only_the_current_complete_batch(texture_set, monkeypatch, tmp_path):
    from pathlib import Path
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools.texture_import_adapter import import_textures_verified

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = texture_set
    operation, args = "asset.import_textures_verified", state.args
    session = {"host": "unreal", "port": 42002, "pid": 408, "scene": "/Game/Maps/Test", "ok": True}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "textures", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": args}}]}
    for key, invalid in (("replace_existing", True), ("save", False)):
        args[key] = invalid
        assert not prepare_submission(graph)["ready"]
        del args[key]
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    query = _query(operation, args)
    state.current.clear()
    with pytest.raises(ValueError, match="registry entry"):
        inspect_effect(**query["args"]["params"])
    calls = []

    class Task(dict):
        get_editor_property = dict.__getitem__
        set_editor_property = dict.__setitem__

    def import_tasks(tasks):
        calls.append([Path(task["filename"]) for task in tasks])
        for task, texture in zip(tasks, state.textures):
            assert task["save"] is True and task["replace_existing"] is False
            assert task["destination_path"] == args["destination_path"]
            state.current[texture.path] = texture
            task["imported_object_paths"] = [texture.path]

    def send(action, context, **kwargs):
        request = action["args"]
        if request["operation"] == operation:
            result = import_textures_verified(**request["params"])
            assert result["asset_count"] == 2
            raise ConnectionError("Lost response after texture import")
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    state.unreal.AssetImportTask = Task
    state.unreal.AssetToolsHelpers = SimpleNamespace(get_asset_tools=lambda: SimpleNamespace(import_asset_tasks=import_tasks))
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    assert _verified(query, inspect_effect(**query["args"]["params"]))
    last = state.sources[-1]
    original = last.read_bytes()
    for dirty, data, observed in ((False, original, True), (True, original, False),
                                  (False, _texture_test_png(2, 2, 99), False), (False, b"invalid", False)):
        last.write_bytes(data)
        state.textures[0].dirty = dirty
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        assert (report["status"] == "postconditions_observed") == observed, report
    last.write_bytes(original)
    session["pid"] += 1
    report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
    assert report["status"] == "session_changed" and not report["writes_dispatched"]
    assert calls == [state.sources]


@pytest.fixture
def literal_gate(replication):
    from enum import IntEnum

    unreal, asset = replication.unreal, replication.asset
    direction = IntEnum("EdGraphPinDirection", ["EGPD_INPUT", "EGPD_OUTPUT"])
    unreal.EdGraphPinDirection = direction
    graph = _named(asset.path + ":MayJump")
    graph.get_outer = lambda: asset
    graph.get_name = lambda: "MayJump"

    def node(kind):
        item = _named(graph.get_path_name() + ".K2Node_" + kind + "_0")
        item.get_class = lambda: _named("/Script/BlueprintGraph.K2Node_" + kind)
        item.get_outer = lambda: graph
        return item

    entry, result = node("FunctionEntry"), node("FunctionResult")
    start = SimpleNamespace(name="then", owner=entry, direction=direction.EGPD_OUTPUT, category="exec")
    end = SimpleNamespace(name="execute", owner=result, direction=direction.EGPD_INPUT, category="exec")
    returned = SimpleNamespace(name="ReturnValue", owner=result, direction=direction.EGPD_INPUT,
                               category="bool", value="true", links=[])
    start.links, end.links = [end], [start]
    entry.pins, result.pins = [start], [end, returned]
    functions = [SimpleNamespace(name="MayJump", is_implemented=True)]
    nodes = [entry, result]
    editor_api = SimpleNamespace(get_graph=lambda: graph, list_all_nodes=lambda: nodes, list_nodes_with_errors=lambda: [])
    unreal.BlueprintGraphEditor = SimpleNamespace(get_graph_editor_by_name=lambda *_: editor_api)
    api = unreal.BlueprintEditorLibrary
    api.list_graphs = lambda _: [graph]
    api.list_functions = lambda _: functions
    api.list_all_pins = lambda item: item.pins
    api.get_basic_type_by_name = lambda name: SimpleNamespace(export_text=lambda: f'(PinCategory="{name}")')
    unreal.BlueprintGraphPinLibrary = SimpleNamespace(
        is_valid=lambda pin: pin is not None, get_pin_name=lambda pin: pin.name,
        get_pin_type=lambda pin: api.get_basic_type_by_name(pin.category),
        get_pin_direction=lambda pin: pin.direction, get_owning_node=lambda pin: pin.owner,
        list_connected_pins=lambda pin: pin.links, is_same_native_pin=lambda a, b: a is b,
        get_pin_value=lambda pin: pin.value)
    return SimpleNamespace(unreal=unreal, asset=asset, generated=replication.generated, graph=graph, editor=editor_api,
                           entry=entry, result=result, functions=functions, nodes=nodes, start=start, end=end,
                           returned=returned, args={"blueprint_path": "/Game/Character", "graph_name": "MayJump",
                                                   "expression": "True", "save": True})


def test_literal_gate_requires_the_exact_saved_function_and_single_direct_boolean_return(literal_gate):
    from copy import copy

    state = literal_gate
    query = _query("blueprint.set_boolean_expression", state.args)
    params = query["args"]["params"]
    observed = inspect_effect(**params)
    assert _verified(query, observed) and observed["facts"]["literal"] == "true"
    for obj, key, bad in (
        (state.functions[0], "name", "mayjump"), (state.functions[0], "is_implemented", 1),
        (state.graph, "get_outer", lambda: state.generated), (state.editor, "get_graph", lambda: state.asset),
        (state.editor, "list_nodes_with_errors", lambda: [state.entry]),
        (state.unreal.BlueprintEditorLibrary, "list_graphs", lambda _: [state.graph, state.graph]),
        (state.result, "get_outer", lambda: state.asset), (state.entry, "pins", [state.start, state.start]),
        (state.end, "links", []), (state.start, "links", [copy(state.end)]),
        (state.returned, "links", [state.start]), (state.returned, "owner", state.entry),
        (state.returned, "name", "returnvalue"), (state.returned, "direction", state.start.direction),
        (state.returned, "category", "int"), (state.returned, "category", 'bool",ContainerType=Array,Name="'),
        (state.returned, "value", True), (state.returned, "value", ""), (state.returned, "value", "false"),
        (state.asset, "dirty", True), (state.asset, "on_disk", False),
        (state.asset, "status", state.unreal.BlueprintStatus.BS_DIRTY),
        (state.generated, "get_path_name", lambda: "/Game/Other.Other_C"),
    ):
        original = getattr(obj, key)
        setattr(obj, key, bad)
        with pytest.raises(ValueError):
            inspect_effect(**params)
        setattr(obj, key, original)
    for items in (state.functions, state.nodes):
        items.append(items[0])
        with pytest.raises(ValueError):
            inspect_effect(**params)
        items.pop()


def test_literal_gate_rejects_other_graph_operations_and_rebound_measurements(literal_gate):
    from unreal_tools.change_inspection import _observation

    query = _query("blueprint.set_boolean_expression", literal_gate.args)
    params = query["args"]["params"]
    facts = inspect_effect(**params)["facts"]
    for bad in ({"subject": "None"}, {"field": "not True"}, {"field": True}, {"field": "HasBoost"},
                {"detail": [{"name": "Flag"}]}, {"extra": True}, {"slot": "extra"}, {"require_saved": False}):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **bad})
    pins = facts["pins"]
    for bad in ({"compiled": 1}, {"implemented": 1}, {"function": "Other"}, {"graph": "/Game/Other.Other:MayJump"},
                {"saved_package": "/Game/Other"}, {"entry": facts["result"]}, {"literal": "false"}, {"literal": True},
                {"pin_types": {**facts["pin_types"], "ReturnValue": '(PinCategory="bool",ContainerType=Array)'}},
                {"pin_types": {**facts["pin_types"], "ReturnValue": '(PinCategory="bool",bIsReference=True)'}},
                {"pin_types": {**facts["pin_types"], "execute": '(PinCategory="string")'}},
                {"pins": {**pins, "ReturnValue": {**pins["ReturnValue"], "links": [["Bypass", "value"]]}}},
                {"pins": {**pins, "execute": {**pins["execute"], "links": []}}}):
        assert not _verified(query, _observation(inspect_effect, params, {**facts, **bad}))


def test_literal_gate_checks_compile_status_after_pin_read(literal_gate):
    state = literal_gate
    params = _query("blueprint.set_boolean_expression", state.args)["args"]["params"]
    reads = []

    def changed(pin):
        reads.append(pin.name)
        if len(reads) == 2:
            state.asset.status = state.unreal.BlueprintStatus.BS_DIRTY
        return pin.value

    state.unreal.BlueprintGraphPinLibrary.get_pin_value = changed
    with pytest.raises(ValueError, match="compile state changed"):
        inspect_effect(**params)
    assert reads == ["ReturnValue", "ReturnValue"]


def test_literal_gate_detects_replaced_native_pin_at_the_same_address(literal_gate):
    from copy import copy

    state = literal_gate
    params = _query("blueprint.set_boolean_expression", state.args)["args"]["params"]
    values = iter((state.returned, copy(state.returned)))
    state.unreal.BlueprintEditorLibrary.list_all_pins = lambda node: (
        node.pins if node is state.entry else [state.end, next(values)])
    with pytest.raises(ValueError, match="changed during"):
        inspect_effect(**params)


@pytest.mark.parametrize("expression", ["True", "False"])
def test_lost_literal_gate_reply_reads_the_saved_return_without_running_the_gate_again(
        literal_gate, monkeypatch, tmp_path, expression):
    from contextlib import nullcontext
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools.boolean_graph import set_boolean_expression

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = literal_gate
    operation = "blueprint.set_boolean_expression"
    args = {**state.args, "expression": expression}
    session = {"host": "unreal", "port": 42002, "pid": 406, "scene": "/Game/Maps/Test", "ok": True}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "gate", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": args}}]}
    for update in ({"save": False}, {"expression": "HasBoost"}, {"preserve_existing": True},
                   {"variables": [{"name": "Switch"}]}):
        args.update(update)
        assert not prepare_submission(graph)["ready"]
        args.clear()
        args.update(state.args, expression=expression)
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    query = _query(operation, args)
    previous = "true" if expression == "False" else "false"
    state.returned.value = previous
    with pytest.raises(ValueError, match="return literal"):
        inspect_effect(**query["args"]["params"])
    writes, evaluations, saves, compiles = [], [], [], []

    def save(bp, only_if_dirty):
        saves.append(bp)
        return bp is state.asset

    def compile_asset(bp):
        compiles.append(bp)
        return bp is state.asset

    def set_value(pin, value):
        assert pin is state.returned
        writes.append(value)
        pin.value = value
        return True

    def evaluate(asset, name, cases):
        evaluations.append(state.returned.value)
        return json.dumps({"ok": True, "source_unchanged": True})

    def send(action, context, **kwargs):
        request = action["args"]
        if request["operation"] == operation:
            result = json.loads(set_boolean_expression(**request["params"]))
            assert result["saved"] is True
            raise ConnectionError("Lost response after literal gate save")
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    state.unreal.ScopedEditorTransaction = nullcontext
    state.unreal.BlueprintGraphPinLibrary.set_pin_value = set_value
    state.unreal.BlueprintEditorLibrary.compile_blueprint = compile_asset
    state.unreal.BlueprintEditorLibrary.list_member_variable_names = lambda bp: []
    state.unreal.EditorAssetLibrary.save_loaded_asset = save
    monkeypatch.setattr(blueprint, "evaluate_boolean_gate", evaluate)
    monkeypatch.setattr(blueprint, "_snapshot_graph_edit_state", lambda *_: {})
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    assert _verified(query, inspect_effect(**query["args"]["params"]))
    for dirty, value, observed in ((False, expression.lower(), True), (True, expression.lower(), False),
                                   (False, previous, False)):
        state.asset.dirty, state.returned.value = dirty, value
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        assert (report["status"] == "postconditions_observed") == observed, report
    state.returned.value = expression.lower()
    session["pid"] += 1
    report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
    assert report["status"] == "session_changed" and not report["writes_dispatched"]
    assert writes == [expression.lower()] and evaluations == [previous, expression.lower()]
    assert saves == [state.asset] and compiles == [state.asset, state.asset]


def test_replication_requires_both_an_actor_default_and_exact_local_variable_modes(replication):
    state = replication
    query = _query("blueprint.configure_replication", state.args)
    params = query["args"]["params"]
    read = inspect_effect(**params)
    assert _verified(query, read)
    assert [(row["name"], row["mode"]) for row in read["facts"]["variables"]] == [
        ("Fuel", "REPLICATED"), ("HasBoost", "REPLICATED")]
    assert state.flags["Color"] is state.modes.NONE
    for mode in (state.modes.NONE, state.modes.REP_NOTIFY, int(state.modes.REPLICATED)):
        state.flags["HasBoost"] = mode
        with pytest.raises(ValueError, match="replication mode"):
            inspect_effect(**params)
    state.flags["HasBoost"] = state.modes.REPLICATED
    for invalid in (["Owner"], ["fuel"], ["HasBoost", "Missing"], ["Fuel", "FUEL"]):
        with pytest.raises(ValueError):
            inspect_effect(**{**params, "subject": invalid})
    for alias in ("FUEL", "/Game/Vehicle.Vehicle_C.Fuel", "/Game/Vehicle.Vehicle_C:fuel"):
        state.inherited.append(alias)
        with pytest.raises(ValueError, match="locally declared"):
            inspect_effect(**params)
        state.inherited.pop()
    state.actor.props["replicates"] = False
    with pytest.raises(ValueError, match="disabled"):
        inspect_effect(**params)


def test_replication_without_variables_still_checks_generated_actor_identity_and_compile(replication):
    state = replication
    query = _query("blueprint.configure_replication", {"blueprint_path": "/Game/Character.Character"})
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    state.asset.dirty = True
    with pytest.raises(ValueError, match="outstanding edits"):
        inspect_effect(**params)
    state.asset.dirty, state.asset.on_disk = False, False
    with pytest.raises(ValueError, match="on-disk"):
        inspect_effect(**params)
    state.asset.on_disk = True
    state.asset.status = state.unreal.BlueprintStatus.BS_ERROR
    with pytest.raises(ValueError, match="compile"):
        inspect_effect(**params)
    state.asset.status = state.unreal.BlueprintStatus.BS_UP_TO_DATE
    for obj, attr, bad in ((state.generated, "get_outermost", lambda: _named("/Game/Other")),
                           (state.actor, "get_class", lambda: _named("/Game/Other.Other_C")),
                           (state.actor, "get_path_name", lambda: "/Game/Character.Character_0"),
                           (state.generated, "get_class", lambda: _named("/Script/Engine.AnimBlueprintGeneratedClass")),
                           (state.unreal, "get_default_object", lambda _: _named("/Game/Other.Default__Other_C"))):
        original = getattr(obj, attr)
        setattr(obj, attr, bad)
        with pytest.raises(ValueError):
            inspect_effect(**params)
        setattr(obj, attr, original)
    state.actor.props["replicates"] = 1
    with pytest.raises(ValueError, match="disabled"):
        inspect_effect(**params)


def test_replication_selector_excludes_notifications_rpc_and_unsafe_fields(replication):
    query = _query("blueprint.configure_replication", replication.args)
    params = query["args"]["params"]
    for bad in ({"subject": "Fuel"}, {"subject": ["Fuel", "Fuel"]}, {"subject": ["None"]},
                {"subject": ["Owner.Fuel"]}, {"field": ["Fuel"]}, {"detail": ["ServerBoost"]},
                {"extra": False}, {"require_saved": False}, {"slot": "override"}):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **bad})


def test_replication_controller_rechecks_rebound_actor_and_member_facts(replication):
    from unreal_tools.change_inspection import _observation

    query = _query("blueprint.configure_replication", replication.args)
    params = query["args"]["params"]
    facts = inspect_effect(**params)["facts"]
    first, last = facts["variables"]
    for bad in ({"compiled": 1}, {"actor_replicates": 1}, {"is_actor": False},
                {"default_class": "/Game/Other.Other_C"}, {"object_path": "/Game/Other.Other"},
                {"declared": ["Fuel"]}, {"available": [*facts["available"], "fuel"]},
                {"variables": [first]}, {"variables": [first, {**last, "name": "Other"}]},
                {"variables": [first, {**last, "mode": True}]},
                {"variables": [first, {**last, "mode": "REP_NOTIFY"}]},
                {"variables": [first, {**last, "pin_type": "untyped"}]}):
        assert not _verified(query, _observation(inspect_effect, params, {**facts, **bad}))


def test_replication_rejects_reinstancing_or_type_drift_between_reads(replication):
    from copy import copy

    state = replication
    query = _query("blueprint.configure_replication", state.args)
    params = query["args"]["params"]
    actors = iter((state.actor, copy(state.actor)))
    state.unreal.get_default_object = lambda _: next(actors)
    with pytest.raises(ValueError, match="changed during"):
        inspect_effect(**params)
    state.unreal.get_default_object = lambda _: state.actor
    types = iter(("int", "bool", "string", "bool"))
    state.unreal.BlueprintEditorLibrary.get_member_variable_type = lambda *_: SimpleNamespace(
        export_text=lambda: f'(PinCategory="{next(types)}")')
    with pytest.raises(ValueError, match="changed during"):
        inspect_effect(**params)


@pytest.mark.parametrize("with_members", [True, False])
def test_lost_replication_reply_observes_saved_metadata_without_replaying(
        replication, monkeypatch, tmp_path, with_members):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools.networking import configure_blueprint_replication

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = replication
    operation = "blueprint.configure_replication"
    args = state.args if with_members else {"blueprint_path": "/Game/Character"}
    session = {"host": "unreal", "port": 42002, "pid": 403, "scene": "/Game/Maps/Test", "ok": True}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "replicate", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": args}}]}
    for key, invalid in (("save", False), ("reliable", False),
                         ("server_rpc_functions", ["ServerBoost"]), ("rep_notify_variables", ["Fuel"])):
        args[key] = invalid
        assert not prepare_submission(graph)["ready"]
        del args[key]
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    state.actor.props["replicates"] = with_members
    state.flags["Fuel"] = state.modes.NONE
    calls = []

    def write(asset, variables, notify, functions, reliable, save):
        calls.append((asset, variables, notify, functions, reliable, save))
        state.actor.props["replicates"] = True
        for name in variables:
            state.flags[name] = state.modes.REPLICATED
        raise ConnectionError("Lost response after replication save")

    def send(action, context, **kwargs):
        request = action["args"]
        if request["operation"] == operation:
            return configure_blueprint_replication(**request["params"])
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    state.unreal.AIStudioBridgeLibrary = SimpleNamespace(configure_blueprint_replication=write)
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    query = _query(operation, args)
    with pytest.raises(ValueError, match="replication"):
        inspect_effect(**query["args"]["params"])
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    assert _verified(query, inspect_effect(**query["args"]["params"]))
    for dirty, changed, observed in ((False, False, True), (True, False, False), (False, True, False)):
        state.asset.dirty = dirty
        if changed:
            if with_members:
                state.flags["Fuel"] = state.modes.REP_NOTIFY
            else:
                state.actor.props["replicates"] = False
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        assert (report["status"] == "postconditions_observed") == observed, report
    state.flags["Fuel"], state.actor.props["replicates"] = state.modes.REPLICATED, True
    session["pid"] += 1
    report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
    assert report["status"] == "session_changed" and not report["writes_dispatched"]
    assert calls == [(state.asset, args.get("replicated_variables", []), [], [], True, True)]


def test_blueprint_inspection_does_not_recompile_or_accept_a_stale_class(editor):
    _, asset = editor
    query = _query("blueprint.compile_and_save", {"asset_path": "/Game/Character"})
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    assert json.loads(blueprint.get_compile_errors("/Game/Character"))["ok"]
    asset.generated_class = lambda: _named("/Game/Other.Other_C")
    with pytest.raises(ValueError, match="different Blueprint"):
        inspect_effect(**params)
    for status in ("BS_DIRTY", "BS_ERROR", "unknown", "not_up_to_date"):
        asset.status = status
        assert not json.loads(blueprint.get_compile_errors("/Game/Character"))["ok"]
        with pytest.raises(ValueError, match="stale"):
            inspect_effect(**params)


def test_saved_asset_rejects_dirty_never_saved_and_redirected_packages(editor):
    _, asset = editor
    query = _query("asset.save", {"asset_paths": ["/Game/Character"]})
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    asset.dirty = True
    with pytest.raises(ValueError, match="outstanding edits"):
        inspect_effect(**params)
    asset.dirty, asset.on_disk = False, False
    with pytest.raises(ValueError, match="on-disk"):
        inspect_effect(**params)
    asset.path = "/Game/Moved.Moved"
    with pytest.raises(ValueError, match="redirected"):
        inspect_effect(**params)


def test_recovery_re_reads_actual_profile_without_replaying_the_change(editor):
    unreal, _ = editor
    current = {"alpha": 0.25}
    settings = SimpleNamespace(get_editor_property=current.__getitem__)
    controller = SimpleNamespace(get_root_settings=lambda: settings)
    unreal.IKRetargeterController = SimpleNamespace(get_controller=lambda _: controller)
    query = _query("retarget.set_profile_property", {
        "retargeter_path": "/Game/Character", "profile_name": "root", "property_name": "alpha", "value": 0.25,
    })
    params = query["args"]["params"]
    assert "value" not in params and _verified(query, inspect_effect(**params))
    current["alpha"] = 0.75
    assert not _verified(query, inspect_effect(**params))


def test_exact_actor_identity_and_every_organization_edit_are_required(editor):
    unreal, asset = editor
    actors = []
    subsystem = SimpleNamespace(get_all_level_actors=lambda: actors, get_editor_world=lambda: asset,
                                is_in_play_in_editor=lambda: False)
    unreal.UnrealEditorSubsystem = unreal.EditorActorSubsystem = unreal.LevelEditorSubsystem = object()
    unreal.get_editor_subsystem = lambda _: subsystem
    for name in ("Lift", "Shelf"):
        actor = _named("/Game/Map.Map:PersistentLevel." + name)
        actor.get_actor_label = actor.get_name
        actor.is_hidden_ed = lambda: False
        actor.get_folder_path = lambda: "Workshop"
        actor.get_editor_property = lambda _: ["Puzzle"]
        actors.append(actor)
    query = _query("level.organize_actors", {
        "save": False,
        "actor_specs": [{"query": a.get_name(), "folder": "Workshop", "hidden": False,
                         "add_tags": ["Puzzle"], "remove_tags": ["Debug"]} for a in actors],
    })
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    actors[1].get_actor_label = lambda: "Lift"
    with pytest.raises(ValueError, match="found 2"):
        inspect_effect(**params)
    actors[1].get_actor_label = actors[1].get_name
    actors[1].get_editor_property = lambda _: ["Debug"]
    with pytest.raises(ValueError, match="tag mismatch"):
        inspect_effect(**params)


def test_physics_rejects_partial_assignment_and_incomplete_negative_observation(editor):
    unreal, _ = editor
    profile = {"name": "Joint", "assignment_count": 1}
    profiles = {"asset_path": "/Game/Rig.Rig", "ok": True, "constraint_profiles": [profile]}
    unreal.AIStudioBridgeLibrary = SimpleNamespace(
        inspect_physics_asset=lambda _: {"ok": True, "asset_path": "/Game/Rig.Rig", "constraint_count": 2},
        list_physics_profiles=lambda _: json.dumps(profiles),
    )
    params = {"asset_path": "/Game/Rig", "profile_type": "constraint", "profile_name": "Joint"}
    query = _query("physics.add_profile", {**params, "assign_all": True})
    with pytest.raises(ValueError, match="Partial profile"):
        inspect_effect(**query["args"]["params"])
    profile["assignment_count"] = 2
    assert _verified(query, inspect_effect(**query["args"]["params"]))
    query = _query("physics.remove_profile", params)
    with pytest.raises(ValueError, match="still registered"):
        inspect_effect(**query["args"]["params"])
    profiles["constraint_profiles"] = []
    assert _verified(query, inspect_effect(**query["args"]["params"]))
    profiles["ok"] = False
    with pytest.raises(ValueError, match="Unconfirmed"):
        inspect_effect(**query["args"]["params"])


def test_project_inspections_verify_exact_registered_settings_offline(tmp_path):
    path = tmp_path / "Example.uproject"
    script = tmp_path / "tools.py"
    script.write_text("pass", encoding="utf8")
    descriptor = {"Plugins": [{"Name": "PythonScriptPlugin", "Enabled": True}]}
    path.write_text(json.dumps(descriptor), encoding="utf8")
    folder = tmp_path / "Config"
    folder.mkdir()
    ini = folder / "DefaultEngine.ini"
    header = "[/Script/PythonScriptPlugin.PythonScriptPluginSettings]\n"
    settings = f"StartupScripts[0]={script.as_posix()}\n"
    ini.write_text(header + settings, encoding="utf8")
    args = {"uproject_path": str(path)}
    enable = _query("project.ensure_unreal_python_plugin", args)
    startup = _query("project.add_unreal_startup_script", {**args, "script_path": str(script)})
    install = _query("project.install_unreal_bridge", args)
    assert _verified(enable, inspect_project_settings(**enable["args"]["params"]))
    assert _verified(startup, inspect_project_settings(**startup["args"]["params"]))
    assert not _verified(install, {"ok": True, "python_enabled": True})
    for invalid in ("[Other]\n" + settings, header + settings + settings, header + settings.rstrip() + ".bak"):
        ini.write_text(invalid, encoding="utf8")
        with pytest.raises(ValueError):
            inspect_project_settings(**startup["args"]["params"])
    descriptor["Plugins"][0]["Enabled"] = False
    path.write_text(json.dumps(descriptor), encoding="utf8")
    with pytest.raises(ValueError, match="not enabled"):
        inspect_project_settings(**enable["args"]["params"])


def test_existing_graph_nodes_are_reinspected_for_connections_and_pin_defaults(editor, monkeypatch):
    unreal, _ = editor
    nodes = [_named("/Game/Character.Character:Graph." + name) for name in ("First", "Second")]
    pins = [SimpleNamespace(name=name, owner=node, value="11") for name, node in zip(("A", "B"), nodes)]
    for pin, other in zip(pins, reversed(pins)):
        pin.links = [other]
        pin.owner.pins = [pin]
        pin.owner.get_class = lambda: _named("/Script/BlueprintGraph.K2Node_CallFunction")
    monkeypatch.setattr(blueprint, "_graph_editor", lambda *_: SimpleNamespace(list_all_nodes=lambda: nodes))
    unreal.EditorAssetLibrary.get_metadata_tag = lambda *_: ""
    unreal.BlueprintEditorLibrary.list_all_pins = lambda node: node.pins
    unreal.BlueprintGraphPinLibrary = SimpleNamespace(
        get_pin_name=lambda p: p.name, get_pin_value=lambda p: p.value, get_owning_node=lambda p: p.owner,
        list_connected_pins=lambda p: p.links)
    query = _query("blueprint.apply_graph_spec", {
        "blueprint_path": "/Game/Character", "graph_name": "Graph", "graph_spec": {
            "nodes": [{"id": "origin", "existing_node": "First", "pin_values": {"A": 11}},
                      {"id": "destination", "existing_node": "Second"}],
            "links": [{"source_node": "origin", "source_pin": "A",
                       "target_node": "destination", "target_pin": "B"}],
        },
    })
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    pins[0].value = "15"
    with pytest.raises(ValueError, match="Different pin"):
        inspect_effect(**params)
    pins[0].value = "11"
    pins[1].links.clear()
    with pytest.raises(ValueError, match="disconnected"):
        inspect_effect(**params)


def test_lod_reader_requires_real_geometry_not_just_reduction_settings(editor, monkeypatch):
    from unreal_tools import skeletal

    unreal, asset = editor
    unreal.SkeletalMesh = Blueprint
    rows = [{"lod_index": 0, "vertex_count": 800, "triangle_count": 1000, "triangle_ratio": 1, "screen_size": .8},
            {"lod_index": 1, "vertex_count": 240, "triangle_count": 250, "triangle_ratio": .25, "screen_size": .3}]
    monkeypatch.setattr(skeletal, "inspect_lods", lambda _: json.dumps({
        "ok": True, "skeletal_mesh_path": asset.path, "lod_count": 2, "lods": rows,
    }))
    query = _query("skeletal.configure_distance_lods", {
        "skeletal_mesh_path": "/Game/Character", "lod_count": 2, "triangle_ratios": [1, .25], "screen_sizes": [.8, .3],
    })
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    rows[1]["triangle_count"] = 980
    with pytest.raises(ValueError, match="rendered geometry"):
        inspect_effect(**params)


def test_named_state_owner_and_complete_state_graph_required_for_removal(editor):
    unreal, asset = editor
    unreal.AnimBlueprint = Blueprint
    machine = {"name": "Gait", "class": "AnimationStateMachineGraph", "node_count": 1,
               "nodes": [{"class": "AnimStateEntryNode", "name": "Entry"}]}
    parent = {"name": "AnimGraph", "class": "AnimationGraph",
              "nodes": [{"name": "Machine_0", "class": "AnimGraphNode_StateMachine", "title": "Gait"}]}
    unreal.AIStudioBridgeLibrary = SimpleNamespace(inspect_anim_blueprint_graph=lambda _: json.dumps({
        "ok": True, "asset_path": asset.path, "graphs": [machine, parent],
    }))
    query = _query("animation.delete_state", {
        "anim_bp_path": "/Game/Character", "state_machine_name": "Gait", "state_name": "Turn",
    })
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    machine["node_count"] += 1
    with pytest.raises(ValueError, match="Incomplete"):
        inspect_effect(**params)
    machine["nodes"].append({"class": "AnimStateNode", "title": "Turn"})
    with pytest.raises(ValueError, match="still present"):
        inspect_effect(**params)


def test_control_rename_does_not_match_a_second_existing_control(editor):
    _, asset = editor
    controls = [SimpleNamespace(name="Hand", type=SimpleNamespace(name="CONTROL"))]
    asset.hierarchy = SimpleNamespace(get_all_keys=lambda: controls)
    query = _query("control_rig.rename_control", {
        "rig_path": "/Game/Character", "old_name": "Palm", "new_name": "Hand",
    })
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    controls.append(SimpleNamespace(name="Palm", type=SimpleNamespace(name="CONTROL")))
    with pytest.raises(ValueError, match="still present"):
        inspect_effect(**params)


def test_material_outputs_are_verified_against_actual_expression_identity(editor, monkeypatch):
    from unreal_tools import materials

    unreal, material = editor
    cls = _named("/Script/Engine.MaterialExpressionConstant3Vector")
    expression = _named("/Game/Character.Character:Color")
    expression.get_class = lambda: cls
    expression.get_editor_property = {"parameter_name": "Skin"}.__getitem__
    material.get_editor_property = {"material_domain": "Surface"}.__getitem__
    unreal.Material = Blueprint
    unreal.Name = str
    unreal.LinearColor = type("LinearColor", (), {})
    unreal.MaterialDomain = SimpleNamespace(MD_SURFACE="Surface")
    unreal.MaterialProperty = SimpleNamespace(MP_BASE_COLOR="Color")
    monkeypatch.setattr(materials, "_resolve_expression_class", lambda *_: SimpleNamespace(static_class=lambda: cls))
    outputs = {"Color": expression}
    unreal.MaterialEditingLibrary = SimpleNamespace(
        get_material_expressions=lambda _: [expression],
        get_material_property_input_node=lambda _, field: outputs[field],
        get_material_property_input_node_output_name=lambda *_: "",
    )
    query = _query("material.create_from_spec", {
        "asset_path": "/Game/Character",
        "nodes": [{"id": "tint", "class": "MaterialExpressionConstant3Vector",
                   "properties": {"parameter_name": "Skin"}}],
        "outputs": [{"source": "tint", "property": "base_color"}],
    })
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    outputs["Color"] = _named("/Game/Character.Character:Other")
    with pytest.raises(ValueError, match="output connection differs"):
        inspect_effect(**params)


def test_an_empty_or_truncated_niagara_listing_cannot_prove_deletion(editor, monkeypatch):
    from unreal_tools import niagara

    unreal, _ = editor
    unreal.NiagaraSystem = Blueprint
    report = {"ok": True, "status": "inspected", "emitter_count": 1, "emitters": [{"emitter_name": "Steam"}]}
    monkeypatch.setattr(niagara, "list_module_inputs", lambda *_args, **_kwargs: json.dumps(report))
    query = _query("niagara.delete_emitter", {"system_path": "/Game/Character", "emitter_name": "Rain"})
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    report["emitters"].clear()
    with pytest.raises(ValueError, match="Incomplete"):
        inspect_effect(**params)
    report["emitter_count"] = 0
    with pytest.raises(ValueError, match="Incomplete"):
        inspect_effect(**params)


def test_navigation_checks_geometric_bounds_after_spawn(editor):
    unreal, asset = editor
    volume = Blueprint()
    volume.get_actor_location = lambda: SimpleNamespace(x=0, y=0, z=0)
    extent = SimpleNamespace(x=50, y=40, z=30)
    volume.get_actor_bounds = lambda _: (volume.get_actor_location(), extent)
    unreal.NavMeshBoundsVolume = Blueprint
    unreal.UnrealEditorSubsystem = unreal.EditorActorSubsystem = unreal.LevelEditorSubsystem = object()
    unreal.get_editor_subsystem = lambda _: SimpleNamespace(
        get_all_level_actors=lambda: [volume], get_editor_world=lambda: asset, is_in_play_in_editor=lambda: False)
    query = _query("navigation.add_nav_mesh_bounds", {"location": [0, 0, 0], "extent": [50, 40, 30]})
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    extent.z = 0
    with pytest.raises(ValueError, match="actual volume"):
        inspect_effect(**params)


@pytest.mark.parametrize("key,params", [
    ("navigation.load_level", {"level_path": "/Game/Maps/Forest"}),
    ("validate.references", {"paths": ["/Game/Asset"]}),
    ("project.debug", {"paths": ["/Game/Hero.Hero"], "save": True}),
    ("gameplay.validate_stamina_feature", {}),
])
def test_mutating_checks_require_approval_and_never_retry_on_transport_loss(key, params):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
    from tech_connector.game_engine.integration.dcc_execution_service import DccExecutionRequest, UnrealExecutionAdapter
    from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

    operation = dcc_operation_registry("unreal")[key]
    assert operation.mutates_project
    assert not UnrealBridge._is_safe_retry(operation.function, explicitly_safe=True)
    prompt = f"In Unreal, run {key} {json.dumps(params)}"
    decision = classify_prompt_route(prompt)
    assert decision.target_identifier == key
    assert decision.requires_confirmation and decision.mutation_scope != "read_only"
    if key.startswith("navigation."):
        natural = classify_prompt_route("In Unreal, open the level /Game/Maps/Forest")
        assert natural.target_identifier == key and natural.requires_confirmation
        assert natural.mutation_scope != "read_only" and not natural.can_execute_directly
    router = SimpleNamespace(execute_unreal_operation=lambda *_: pytest.fail("Mutation without approval"))
    context = RequestContext(text=prompt, extras={"window": SimpleNamespace(command_router=router)})
    request = DccExecutionRequest(
        execution_environment="unreal", operation_mode="execute", target_type="dcc_callable",
        target_identifier=key, callable_name=operation.function, keyword_args=params, approved=False,
    )
    adapter = UnrealExecutionAdapter(host="unreal")
    assert adapter.execute(request, context).status == "confirmation_required"
    # Older queued calls can carry a read-only scope, only a function name, or stale approval.
    request.operation_mode = "query"
    request.approved = True
    assert adapter.query(request, context).status == "blocked"
    request.target_identifier = ""
    assert adapter.execute(request, context).status == "blocked"
    request.operation_mode = "execute"
    request.approved = False
    assert adapter.execute(request, context).status == "confirmation_required"
    request.approved = True
    calls = []

    def run(operation_key, arguments):
        calls.append((operation_key, arguments))
        return "Unreal", True, '{"ok":true}'

    router.execute_unreal_operation = run
    assert adapter.execute(request, context).status == "completed"
    assert calls == [(key, params)]



@pytest.fixture
def play_session(editor):
    unreal, world = editor
    world.path = "/Game/Maps/Test.Test"
    state = SimpleNamespace(active=False, local=[], all=[], world=world)
    unreal.LevelEditorSubsystem = unreal.UnrealEditorSubsystem = object()
    unreal.get_editor_subsystem = lambda _: SimpleNamespace(
        get_editor_world=lambda: state.world, is_in_play_in_editor=lambda: state.active,
        editor_request_end_play=lambda: pytest.fail("Inspection attempted a second shutdown"))
    unreal.EditorLevelLibrary = SimpleNamespace(
        get_pie_worlds=lambda include: state.all if include else state.local)
    return unreal, state


@pytest.mark.parametrize("change", ["active", "local", "all", "unknown", "missing", "malformed",
                                    "exception", "switch_map", "restart"])
def test_play_shutdown_requires_stable_inactive_editor_and_empty_worlds(play_session, change):
    from unreal_tools.runtime import pie_status

    unreal, state = play_session
    query = _query("runtime.pie_end", {})
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    if change in ("active", "local", "all"):
        setattr(state, change, True if change == "active" else [_named("/Game/UEDPIE_0_Test")])
        assert not _verified(query, inspect_effect(**params))
        return
    if change == "unknown":
        state.active = None
    elif change in ("missing", "malformed"):
        state.local = None if change == "missing" else {}
    else:
        def interrupted(include):
            if change == "exception":
                raise RuntimeError("Cannot enumerate worlds")
            if change == "switch_map":
                state.world = Blueprint()
            else:
                state.active = True
            return []
        unreal.EditorLevelLibrary.get_pie_worlds = interrupted
    with pytest.raises((ValueError, RuntimeError)):
        inspect_effect(**params)
    if change in ("exception", "unknown", "missing", "malformed"):
        with pytest.raises(RuntimeError):
            pie_status()


@pytest.mark.parametrize("change", [{"active": 0}, {"pie_worlds": None}, {"all_pie_worlds": ["world"]},
                                    {"map": ""}, {"stopped": "yes"}])
def test_shutdown_flag_cannot_override_fresh_conflicting_evidence(play_session, change):
    from unreal_tools.change_inspection import _observation

    query = _query("runtime.pie_end", {})
    params = query["args"]["params"]
    facts = inspect_effect(**params)["facts"]
    facts.update(change)
    assert not _verified(query, _observation(inspect_effect, params, facts))


def test_interrupted_shutdown_is_only_reinspected_in_reviewed_session(play_session, tmp_path, monkeypatch):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    from unreal_tools.runtime import end_pie

    unreal, state = play_session
    requests = []
    subsystem = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    subsystem.editor_request_end_play = lambda: requests.append("end")
    unreal.get_editor_subsystem = lambda _: subsystem
    session = {"host": "unreal", "port": 42002, "pid": 87, "scene": "/Game/Maps/Test", "ok": True}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "end", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": "runtime.pie_end", "params": {}}}]}
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    calls = []

    def send(action, context, **kwargs):
        args = action["args"]
        calls.append(args["operation"])
        if args["operation"] == "runtime.pie_end":
            assert json.loads(end_pie())["requested"] is True
            raise ConnectionError("Connection lost after request")
        return engine._synchronous_dcc_receipt("unreal", args["operation"], inspect_effect(**args["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    def recover():
        row = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not row["writes_dispatched"] and not row["replay_authorized"]
        return row["status"]

    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    state.active = True
    report = ActionExecutionEngine().execute_plan(prepared["graph"], context())
    assert calls.count("runtime.pie_end") == 1, report
    assert recover() != "postconditions_observed"
    state.active = False
    state.local = [_named("/Game/UEDPIE_0_Test")]
    assert recover() != "postconditions_observed"
    state.local.clear()
    assert recover() == "postconditions_observed"
    state.active = True
    assert recover() != "postconditions_observed"
    count = len(calls)
    session["scene"] = "/Game/Other"
    assert recover() == "session_changed"
    session["scene"] = "/Game/Maps/Test"
    session["pid"] += 1
    assert recover() == "session_changed"
    assert len(calls) == count and calls.count("runtime.pie_end") == 1
    assert requests == ["end"]


def test_level_load_reconciles_active_map_without_loading_again(editor):
    unreal, world = editor
    unreal.UnrealEditorSubsystem = unreal.LevelEditorSubsystem = object()
    unreal.get_editor_subsystem = lambda _: SimpleNamespace(
        get_editor_world=lambda: world, is_in_play_in_editor=lambda: False)
    world.path = "/Game/Maps/Forest.Forest"
    query = _query("navigation.load_level", {"level_path": "/Game/Maps/Forest"})
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    world.path = "/Game/Elsewhere/Forest.Forest"
    assert not _verified(query, inspect_effect(**params))


def test_reference_check_reconciles_registry_and_current_class_without_recompilation(editor):
    from unreal_tools.validate import references

    unreal, asset = editor
    unreal.AssetRegistryDependencyOptions = object
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    deps = []
    registry.get_dependencies = lambda *_: deps
    registry.get_referencers = lambda *_: []
    unreal.EditorAssetLibrary.does_asset_exist = lambda path: path == "/Game/Character"
    unreal.EditorAssetLibrary.does_directory_exist = lambda _: False
    asset.get_class = lambda: SimpleNamespace(get_name=lambda: "Blueprint")
    target = ["/Game/Character"]
    query = _query("validate.references", {"paths": target})
    params = query["args"]["params"]
    result = inspect_effect(**params)
    assert _verified(query, result)
    assert result["facts"]["blueprints"][target[0]]["generated_class"] == asset.path + "_C"
    registry.is_loading_assets = lambda: True
    with pytest.raises(ValueError, match="indexing"):
        inspect_effect(**params)
    registry.is_loading_assets = lambda: False
    registry.get_referencers = lambda *_: None
    with pytest.raises(ValueError, match="dependency data unavailable"):
        inspect_effect(**params)
    registry.get_referencers = lambda *_: []
    deps.append("/Game/Deleted")
    with pytest.raises(ValueError, match="Deleted"):
        inspect_effect(**params)
    deps.clear()
    asset.status = "BS_DIRTY"
    with pytest.raises(ValueError, match="stale"):
        inspect_effect(**params)
    assert json.loads(references(target, compile_blueprints=False))["ok"]
    calls = []
    unreal.BlueprintEditorLibrary.compile_blueprint = lambda obj: calls.append(obj)
    assert not json.loads(references(target))["ok"]
    asset.status = "BS_UP_TO_DATE"
    assert json.loads(references(target))["ok"]
    assert calls == [asset, asset]


@pytest.fixture
def widget_design(editor):
    from enum import IntEnum

    unreal, _ = editor
    unreal.Name, unreal.Text = str, type("Text", (str,), {})
    unreal.BlueprintStatus = IntEnum("BlueprintStatus", ["BS_UP_TO_DATE", "BS_ERROR"])
    unreal.WidgetBlueprint = type("WidgetBlueprint", (Blueprint,), {})
    asset = unreal.WidgetBlueprint()
    asset.path = "/Game/UI/HUD.HUD"
    package = asset.get_outermost()
    asset.get_outermost = lambda: package
    asset.get_name = lambda: "HUD"
    asset.get_class = lambda: _named("/Script/UMGEditor.WidgetBlueprint")
    asset.status = unreal.BlueprintStatus.BS_UP_TO_DATE
    objects = {}

    class Template:
        def __init__(self, owner, name, cls):
            self.outer = owner
            self.get_name = lambda: name
            self.get_class = lambda: _named("/Script/UMG." + cls)
            self.get_outermost = lambda: package
            self.get_outer = lambda: self.outer
            separator = ":" if owner == asset else "."
            self.get_path_name = lambda: owner.get_path_name() + separator + name
            objects[id(owner), name] = self

    generated = Template(package, "HUD_C", "WidgetBlueprintGeneratedClass")
    asset.generated_class = lambda: generated
    tree = Template(asset, "WidgetTree", "WidgetTree")
    root = Template(tree, "RootCanvas", "CanvasPanel")
    label = Template(tree, "TitleText", "TextBlock")
    slot = Template(root, "CanvasPanelSlot_0", "CanvasPanelSlot")
    root.children = [label]
    root.get_parent = lambda: None
    root.get_all_children = lambda: list(root.children)
    root.get_children_count = lambda: len(root.children)
    root.get_child_at = lambda index: root.children[index]
    label.text = "Tech Connector"
    label.get_text = lambda: unreal.Text(label.text)
    label.get_parent = lambda: root
    slot.get_position = lambda: SimpleNamespace(x=64.0, y=64.0)
    slot.get_size = lambda: SimpleNamespace(x=180.0, y=40.0)
    slot.get_auto_size = lambda: True
    unreal.find_object = lambda owner, name: objects.get((id(owner), name))
    unreal.WidgetLayoutLibrary = SimpleNamespace(slot_as_canvas_slot=lambda child: slot if child == label else None)
    unreal.EditorAssetLibrary.load_asset = lambda path: asset if path == "/Game/UI/HUD" else None
    data = SimpleNamespace(
        package_name="/Game/UI/HUD", asset_name="HUD", is_valid=lambda: True, is_redirector=lambda: False,
        get_asset=lambda: asset, asset_class_path=SimpleNamespace(package_name="/Script/UMGEditor", asset_name="WidgetBlueprint"),
        get_tag_value=lambda tag: {"GeneratedClass": "/Script/UMG.WidgetBlueprintGeneratedClass'/Game/UI/HUD.HUD_C'"}[tag])
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    registry.is_loading_assets = lambda: False
    registry.get_asset_by_object_path = lambda path, disk: (
        data if path == asset.path and (not disk or asset.on_disk) else None)
    references = {
        asset.path: (asset, [{"name": "WidgetTree", "type": "UWidgetTree*",
                             "value": "/Script/UMG.WidgetTree'/Game/UI/HUD.HUD:WidgetTree'"}]),
        tree.get_path_name(): (tree, [
            {"name": "RootWidget", "type": "UWidget*",
             "value": "/Script/UMG.CanvasPanel'/Game/UI/HUD.HUD:WidgetTree.RootCanvas'"},
            {"name": "NamedSlotBindings", "type": "TMap", "value": "()"}]),
    }
    reads = []

    def inspect_properties(path, requested):
        reads.append((path, requested))
        owner, rows = references[path]
        return json.dumps({"ok": True, "status": "inspected", "capability": "inspect_reflected_asset",
                           "asset_path": path, "asset_name": owner.get_name(),
                           "asset_class": owner.get_class().get_path_name(), "properties": rows})

    unreal.AIStudioBridgeLibrary = SimpleNamespace(inspect_reflected_asset=inspect_properties)
    widgets = [{"id": "main", "class": "CanvasPanel", "name": "RootCanvas"},
               {"id": "title", "class": "TextBlock", "parent": "main", "name": "TitleText",
                "text": label.text, "position": [64, 64], "size": [180, 40], "auto_size": True}]
    return SimpleNamespace(unreal=unreal, asset=asset, generated=generated, tree=tree, root=root, label=label, slot=slot,
                           data=data, registry=registry, objects=objects, reads=reads, references=references,
                           args={"widget_blueprint_path": "/Game/UI/HUD"}, widgets=widgets)


def test_widget_design_measures_the_owned_saved_canvas_for_both_writers(widget_design):
    state = widget_design
    for operation, args in (("widget.author_canvas_text", state.args),
                            ("widget.author_from_spec", {**state.args, "widgets": state.widgets}),
                            ("widget.author_from_spec", {**state.args, "widgets": {"widgets": state.widgets}})):
        query = _query(operation, args)
        result = inspect_effect(**query["args"]["params"])
        assert _verified(query, result)
        facts = result["facts"]
        assert facts["root"] == state.root.get_path_name()
        assert facts["children"] == [state.label.get_path_name()]
        assert facts["text"] == state.label.text and facts["position"] == [64.0, 64.0]
        assert facts["size"] == [180.0, 40.0] and facts["auto_size"] is True
        assert state.reads[-4:] == [(state.asset.path, ["WidgetTree"]),
                                    (state.tree.get_path_name(), ["RootWidget", "NamedSlotBindings"])] * 2


def test_widget_spec_compares_exact_narrowed_coordinates_and_names(widget_design):
    state = widget_design
    root_ref, slots = state.references[state.tree.get_path_name()][1]
    root_ref["type"] = "TObjectPtr<UWidget>"
    slots["type"] = "TMap<FName, TObjectPtr<UWidget>>"
    rows = [{"id": "RootCanvas", "class": "CanvasPanel"},
            {"id": "TitleText", "parent": "RootCanvas", "class": "TextBlock",
             "position": [-1.2, 0], "auto_size": False, "text": "Start"}]
    query = _query("widget.author_from_spec", {**state.args, "widgets": rows})
    params = query["args"]["params"]
    state.label.text = "Start"
    state.slot.get_auto_size = lambda: False
    state.slot.get_position = lambda: SimpleNamespace(x=-1.2000000476837158, y=0.0)
    assert _verified(query, inspect_effect(**params))
    state.slot.get_position = lambda: SimpleNamespace(x=-1.2, y=0.0)
    with pytest.raises(ValueError, match="position"):
        inspect_effect(**params)


def test_widget_inspection_rejects_unsupported_layouts_and_rebound_facts(widget_design):
    from unreal_tools.change_inspection import _observation

    state = widget_design
    query = _query("widget.author_from_spec", {**state.args, "widgets": state.widgets})
    params = query["args"]["params"]
    root, label = state.widgets
    for bad in ({"require_saved": False}, {"subject": []}, {"subject": [root, label, label]},
                {"subject": {"widgets": state.widgets, "extra": True}}, {"detail": "ignored"},
                {"subject": [root, {**label, "unknown": 1}]}, {"subject": [root, {**label, "position": [True, 2]}]},
                {"subject": [root, {**label, "auto_size": 1}]}, {"subject": [root, {**label, "class": "Button"}]}):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **bad})
    for edit in ({"parent": "other"}, {"name": "rootcanvas"}, {"id": "MAIN"},
                 {"position": [1e-100, 0]}, {"size": [float("inf"), 5]}):
        with pytest.raises(ValueError):
            inspect_effect(**{**params, "subject": [root, {**label, **edit}]})
    facts = inspect_effect(**params)["facts"]
    for changed in ({"children": []}, {"children": facts["children"] * 2}, {"parent": ""}, {"named_slots": "(other)"},
                    {"generated_class": "/Game/Other.Other_C"}, {"saved_generated_class": "None"}, {"up_to_date": 1},
                    {"tree_reference": "WidgetTree"}, {"root_reference": "RootCanvas"}, {"label_class": "TextBlock"},
                    {"text": "Other"}, {"slot": "/Game/UI/Other.CanvasPanelSlot_0"}, {"auto_size": 1},
                    {"position": [64, 64]}, {"size": [180.0, 41.0]}):
        assert not _verified(query, _observation(inspect_effect, params, {**facts, **changed}))


def test_widget_requires_saved_identity_and_exact_design_membership(widget_design):
    state = widget_design
    params = _query("widget.author_canvas_text", state.args)["args"]["params"]
    for owner, field, bad in (
            (state.asset, "dirty", True), (state.asset, "on_disk", False),
            (state.asset, "status", state.unreal.BlueprintStatus.BS_ERROR),
            (state.registry, "is_loading_assets", lambda: True),
            (state.data, "is_redirector", lambda: True), (state.data, "get_tag_value", lambda _: "None"),
            (state.data.asset_class_path, "package_name", "/Script/Engine"),
            (state.generated, "get_outermost", lambda: _named("/Game/Other")),
            (state.tree, "outer", state.generated), (state.label, "outer", state.root),
            (state.root, "children", []), (state.root, "children", [state.label, state.label]),
            (state.root, "get_child_at", lambda _: state.tree), (state.root, "get_parent", lambda: state.tree),
            (state.label, "get_parent", lambda: None), (state.label, "text", "Not requested"),
            (state.slot, "outer", state.tree), (state.slot, "get_auto_size", lambda: 1),
            (state.slot, "get_position", lambda: SimpleNamespace(x=64.0, y=65.0))):
        previous = getattr(owner, field)
        setattr(owner, field, bad)
        with pytest.raises(ValueError):
            inspect_effect(**params)
        setattr(owner, field, previous)
    state.tree.get_path_name = lambda: "/Game/Foreign.Foreign:WidgetTree"
    state.reads.clear()
    with pytest.raises(ValueError, match="foreign"):
        inspect_effect(**params)
    assert not state.reads


def test_widget_inspection_does_not_load_redirectors_or_run_without_reflection(widget_design):
    state = widget_design
    params = _query("widget.author_canvas_text", state.args)["args"]["params"]
    state.unreal.EditorAssetLibrary.load_asset = lambda _: pytest.fail("Loaded an unverified target")
    state.data.get_asset = lambda: pytest.fail("Loaded an unverified registry entry")
    state.data.is_redirector = lambda: True
    with pytest.raises(ValueError, match="redirected"):
        inspect_effect(**params)
    state.data.is_redirector = lambda: False
    state.unreal.AIStudioBridgeLibrary = None
    with pytest.raises(ValueError, match="bridge unavailable"):
        inspect_effect(**params)
    assert not state.reads


def test_widget_rejects_orphan_canvas_and_ambiguous_native_references(widget_design):
    state = widget_design
    params = _query("widget.author_canvas_text", state.args)["args"]["params"]
    tree_path = state.tree.get_path_name()
    tree_ref, = state.references[state.asset.path][1]
    root_ref, slots = state.references[tree_path][1]
    for row, key, value in ((tree_ref, "value", "WidgetTree'/Game/Other.Other:WidgetTree'"),
                            (root_ref, "value", "CanvasPanel'/Game/UI/HUD.HUD:WidgetTree.Other'"),
                            (root_ref, "type", "FString"), (slots, "type", "TArray"), (slots, "value", "(Foreign)")):
        old, row[key] = row[key], value
        with pytest.raises(ValueError):
            inspect_effect(**params)
        row[key] = old
    assert {path for path, _ in state.reads} == {state.asset.path, tree_path}
    state.references[tree_path][1].append(root_ref)
    with pytest.raises(ValueError, match="ambiguous"):
        inspect_effect(**params)
    state.references[tree_path][1].pop()
    bridge = state.unreal.AIStudioBridgeLibrary
    original = bridge.inspect_reflected_asset
    bridge.inspect_reflected_asset = lambda *args: json.dumps({**json.loads(original(*args)), "asset_name": "Other"})
    with pytest.raises(ValueError, match="owner"):
        inspect_effect(**params)


def test_widget_detects_same_path_slot_replacement_and_mid_read_drift(widget_design):
    from copy import copy

    state = widget_design
    params = _query("widget.author_canvas_text", state.args)["args"]["params"]
    slots = iter((state.slot, copy(state.slot)))
    state.unreal.WidgetLayoutLibrary.slot_as_canvas_slot = lambda _: next(slots)
    with pytest.raises(ValueError, match="changed during"):
        inspect_effect(**params)
    state.unreal.WidgetLayoutLibrary.slot_as_canvas_slot = lambda _: state.slot
    sizes = iter((180.0, 181.0))
    state.slot.get_size = lambda: SimpleNamespace(x=next(sizes), y=40.0)
    with pytest.raises(ValueError, match="changed during"):
        inspect_effect(**params)
    state.slot.get_size = lambda: SimpleNamespace(x=180.0, y=40.0)
    passes = iter((False, True))

    def read_auto_size():
        state.asset.dirty = next(passes)
        return True

    state.slot.get_auto_size = read_auto_size
    with pytest.raises(ValueError, match="outstanding edits"):
        inspect_effect(**params)


@pytest.mark.parametrize("operation", ["widget.author_canvas_text", "widget.author_from_spec"])
@pytest.mark.parametrize("partial", [False, True])
def test_lost_widget_reply_rechecks_saved_design_only_in_original_session(
        widget_design, monkeypatch, tmp_path, operation, partial):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools import widget

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = widget_design
    canvas = operation == "widget.author_canvas_text"
    writer = widget.author_canvas_text if canvas else widget.author_from_spec
    args = {**state.args, **({"text": "Start"} if canvas else {"widgets": {"widgets": state.widgets}})}
    session = {"host": "unreal", "port": 42002, "pid": 403, "scene": "/Game/Maps/Test", "ok": True}
    action = {"host": "unreal", "operation": operation, "params": args}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "widget", "type": "execute_dcc", "args": action}]}
    action["params"] = {**args, "save": False}
    assert not prepare_submission(graph)["ready"]
    action["params"] = args
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    state.label.text = "Before"
    calls = []

    def author(path, *values):
        calls.append(path)
        if canvas:
            root, label, text, save = values
            assert (root, label, text) == ("RootCanvas", "TitleText", "Start")
        else:
            spec, save = values
            assert json.loads(spec) == args["widgets"]
            text = json.loads(spec)["widgets"][1]["text"]
        assert save is True
        state.label.text = text
        if partial:
            state.root.children.clear()
        raise ConnectionError("Lost widget reply")

    def send(step, context, **kwargs):
        request = step["args"]
        if request["operation"] == operation:
            return writer(**request["params"])
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    def observe():
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        return report["status"]

    bridge = state.unreal.AIStudioBridgeLibrary
    bridge.author_widget_blueprint = bridge.author_widget_blueprint_from_json = author
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    query = _query(operation, args)
    with pytest.raises(ValueError, match="text"):
        inspect_effect(**query["args"]["params"])
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    assert (observe() == "postconditions_observed") is (not partial)
    state.asset.dirty = True
    assert observe() != "postconditions_observed"
    state.asset.dirty = False
    state.label.text = "Rival edit"
    assert observe() != "postconditions_observed"
    session["pid"] += 1
    state.reads.clear()
    assert observe() == "session_changed"
    assert not state.reads and calls == ["/Game/UI/HUD"]


@pytest.fixture
def debug_blueprints(editor):
    from enum import IntEnum

    unreal, _ = editor
    unreal.BlueprintStatus = IntEnum("BlueprintStatus", ["BS_UP_TO_DATE", "BS_ERROR", "BS_UP_TO_DATE_WITH_WARNINGS"])
    unreal.AssetRegistryDependencyOptions = object
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    assets, live, disk = {}, {}, {}
    deps = {"/Game/Character": ["/Game/AI/Bot", "/Script/Engine", "/Game/Brick"], "/Game/AI/Bot": []}

    def register(package, cls):
        name = package.rsplit("/", 1)[1]
        path = package + "." + name
        if cls == "Blueprint":
            asset = assets[package] = Blueprint()
            asset.path, asset.status = path, unreal.BlueprintStatus.BS_UP_TO_DATE
            outer = asset.get_outermost()
            asset.get_outermost = lambda: outer
            asset.get_class = lambda: _named("/Script/Engine.Blueprint")
            generated = _named(path + "_C")
            generated.get_class = lambda: _named("/Script/Engine.BlueprintGeneratedClass")
            generated.get_outermost = asset.get_outermost
            asset.generated_class = lambda: generated
        for table in (live, disk):
            table[path] = SimpleNamespace(
                is_valid=lambda: True, is_redirector=lambda: False, package_name=package, asset_name=name,
                asset_class_path=SimpleNamespace(package_name="/Script/Engine", asset_name=cls),
                get_asset=lambda: assets[package],
                get_tag_value=lambda tag: {"GeneratedClass": f"/Script/Engine.BlueprintGeneratedClass'{path}_C'"}[tag])
        return path

    paths = [register(name, "Blueprint") for name in deps]
    material = register("/Game/Brick", "Material")
    registry.get_asset_by_object_path = lambda path, saved=False: (disk if saved else live).get(path)
    registry.get_dependencies = lambda package, options: deps[package]
    registry.is_loading_assets = lambda: False
    unreal.EditorAssetLibrary.load_asset = assets.get
    unreal.EditorAssetLibrary.does_asset_exist = lambda package: package in {*assets, "/Game/Brick"}
    unreal.EditorAssetLibrary.save_loaded_asset = lambda *_: pytest.fail("Reader saved the Blueprint")
    return SimpleNamespace(unreal=unreal, registry=registry, live=live, disk=disk, assets=assets, deps=deps,
                           material=material, paths=paths, args={"paths": paths, "save": True})


def test_debug_requires_exact_saved_blueprints_and_complete_disk_dependencies(debug_blueprints):
    state = debug_blueprints
    query = _query("project.debug", state.args)
    params = query["args"]["params"]
    result = inspect_effect(**params)
    assert _verified(query, result)
    first, second = result["facts"]["blueprints"]
    assert [first["object_path"], second["object_path"]] == state.paths
    assert first["dependencies"] == sorted(state.deps["/Game/Character"])
    assert first["resolved"] == [{"path": state.paths[1], "class": "/Script/Engine.Blueprint"},
                                 {"path": state.material, "class": "/Script/Engine.Material"}]
    assert second["dependencies"] == second["resolved"] == []
    asset = state.assets["/Game/AI/Bot"]
    status = state.unreal.BlueprintStatus
    for owner, field, bad in (
            (asset, "dirty", True), (asset, "status", status.BS_ERROR),
            (asset, "status", status.BS_UP_TO_DATE_WITH_WARNINGS), (asset, "status", int(status.BS_UP_TO_DATE)),
            (asset.generated_class(), "get_outermost", lambda: _named("/Game/Other")),
            (asset.generated_class(), "get_path_name", lambda: "/Game/Other.Other_C"),
            (state.registry, "is_loading_assets", lambda: True),
            (state.registry, "get_dependencies", lambda *_: None),
            (state.registry, "get_dependencies", lambda *_: ["/Game/Missing"]),
            (state.registry, "get_dependencies", lambda *_: ["/Game/Brick", "/Game/Brick"]),
            (state.registry, "get_dependencies", lambda *_: [None]),
            (state.live[state.paths[1]], "get_asset", lambda: state.assets["/Game/Character"]),
            (state.disk[state.paths[1]], "get_tag_value", lambda _: "/Game/Other.Other_C"),
            (state.disk[state.paths[0]].asset_class_path, "asset_name", "AnimBlueprint"),
            (state.disk[state.material], "is_redirector", lambda: True),
            (state.live[state.material].asset_class_path, "asset_name", "Texture")):
        previous = getattr(owner, field)
        setattr(owner, field, bad)
        with pytest.raises(ValueError):
            inspect_effect(**params)
        setattr(owner, field, previous)
    for table, path in ((state.live, state.paths[1]), (state.disk, state.paths[1]), (state.disk, state.material)):
        entry = table.pop(path)
        with pytest.raises(ValueError):
            inspect_effect(**params)
        table[path] = entry


def test_debug_rejects_scans_aliases_and_rebound_partial_measurements(debug_blueprints):
    from unreal_tools.change_inspection import _observation

    state = debug_blueprints
    query = _query("project.debug", state.args)
    params = query["args"]["params"]
    for bad in ({"target": []}, {"target": ["/Game/Character"]}, {"target": ["/Game/Character.Other"]},
                {"target": state.paths * 2}, {"target": ["/Engine/Other.Other"]}, {"subject": False},
                {"field": "/Game/AI/"}, {"require_saved": False}, {"detail": "override"}):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **bad})
    with pytest.raises(ValueError):
        inspect_effect(**{**params, "target": ["/Game/Character.Character", "/Game/character.character"]})
    first, last = inspect_effect(**params)["facts"]["blueprints"]
    for rows in ([first], [last, first], [first, first], [{**first, "up_to_date": 1}, last],
                 [{**first, "resolved": []}, last], [{**first, "saved_package": "/Game/Other"}, last],
                 [{**first, "generated_class": last["generated_class"]}, last],
                 [{**first, "saved_generated_class": last["saved_generated_class"]}, last]):
        assert not _verified(query, _observation(inspect_effect, params, {"blueprints": rows}))


def test_debug_rejects_reinstancing_and_dependency_drift_between_reads(debug_blueprints):
    from copy import copy

    state = debug_blueprints
    params = _query("project.debug", state.args)["args"]["params"]
    original = state.assets["/Game/Character"]
    reads = iter((original, copy(original)))

    def load(package):
        if package == "/Game/Character":
            state.assets[package] = next(reads)
        return state.assets[package]

    state.unreal.EditorAssetLibrary.load_asset = load
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_effect(**params)
    state.unreal.EditorAssetLibrary.load_asset = state.assets.get
    listings = iter(([state.material.split(".")[0]], [], [], []))
    state.registry.get_dependencies = lambda *_: next(listings)
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_effect(**params)


def test_debug_detects_earlier_blueprint_invalidated_by_last_asset_load(debug_blueprints):
    state = debug_blueprints
    params = _query("project.debug", state.args)["args"]["params"]
    original = state.unreal.EditorAssetLibrary.load_asset
    passes = iter((False, True))

    def load(package):
        if package == "/Game/AI/Bot" and next(passes):
            state.assets["/Game/Character"].status = state.unreal.BlueprintStatus.BS_ERROR
        return original(package)

    state.unreal.EditorAssetLibrary.load_asset = load
    with pytest.raises(ValueError, match="changed after batch load"):
        inspect_effect(**params)


@pytest.mark.parametrize("interrupted_mid_batch", [False, True])
def test_lost_debug_reply_rechecks_every_saved_blueprint_without_replay(
        debug_blueprints, monkeypatch, tmp_path, interrupted_mid_batch):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools.project import project_debug

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = debug_blueprints
    session = {"host": "unreal", "port": 42002, "pid": 403, "scene": "/Game/Maps/Test", "ok": True}
    action = {"host": "unreal", "operation": "project.debug", "params": state.args}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "debug", "type": "execute_dcc", "args": action}]}
    for override in ({"save": False}, {"paths": []}, {"compile_blueprints": False}, {"directory": "/Game/AI/"}):
        action["params"] = {**state.args, **override}
        assert not prepare_submission(graph)["ready"]
    action["params"] = state.args
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    for asset in state.assets.values():
        asset.status = state.unreal.BlueprintStatus.BS_ERROR
    calls = []

    def compile_asset(asset):
        calls.append(("compile", asset.path))
        asset.status, asset.dirty = state.unreal.BlueprintStatus.BS_UP_TO_DATE, True

    def save(asset, only_if_dirty):
        calls.append(("save", asset.path))
        assert only_if_dirty is False
        asset.dirty = False
        return True

    def send(step, context, **kwargs):
        request = step["args"]
        if request["operation"] == "project.debug":
            if interrupted_mid_batch:
                # The writer silently skips missing registry rows and reports success.
                omitted = state.live.pop(state.paths[1])
            result = json.loads(project_debug(**request["params"]))
            if interrupted_mid_batch:
                state.live[state.paths[1]] = omitted
            assert result["ok"] and result["scanned"] == (1 if interrupted_mid_batch else 2)
            raise ConnectionError("Lost reply after Blueprint save")
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    def observe():
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        return report["status"]

    state.unreal.BlueprintEditorLibrary.compile_blueprint = compile_asset
    state.unreal.EditorAssetLibrary.save_loaded_asset = save
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    query = _query("project.debug", state.args)
    with pytest.raises(ValueError, match="compile"):
        inspect_effect(**query["args"]["params"])
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    assert (observe() == "postconditions_observed") is (not interrupted_mid_batch)
    state.assets["/Game/Character"].dirty = True
    assert observe() != "postconditions_observed"
    state.assets["/Game/Character"].dirty = False
    removed = state.disk.pop(state.material)
    assert observe() != "postconditions_observed"
    state.disk[state.material] = removed
    session["pid"] += 1
    assert observe() == "session_changed"
    written = state.paths[:1] if interrupted_mid_batch else state.paths
    assert calls == [(step, path) for path in written for step in ("compile", "save")]


def test_router_only_opens_tabs_for_successful_edits(monkeypatch):
    from tech_connector.router.command_router import CommandRouter
    from tech_connector.services.unreal import capability_graph_service

    router = object.__new__(CommandRouter)
    opened = []
    router.unreal = SimpleNamespace(execute_python=lambda *args, **kwargs: opened.append(args))
    router._execute_unreal_operation_impl = lambda *_: ("Unreal", True, "{}")
    params = {"asset_path": "/Game/Character"}
    router.execute_unreal_operation("asset.dependencies", params)
    router.execute_unreal_operation("assets.dependencies", params)
    router.execute_unreal_operation("blueprint.compile", params)
    assert len(opened) == 1
    monkeypatch.setattr(capability_graph_service, "execute_unreal_capability",
                        lambda *a, **kw: {"success": True, "execution_payload": {"operation": "assets.dependencies"}})
    _, ok, _ = router.execute_unreal_capability_pipeline("read the current dependencies", params)
    assert ok and len(opened) == 1


def test_inspection_requires_fresh_transport_and_exact_reviewed_selectors(editor, monkeypatch):
    from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
    from unreal_tools.change_inspection import _editor_observation
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import _execute_pipeline_operation_once
    from unreal_tools.change_inspection import _observation

    query = _query("blueprint.compile_and_save", {"asset_path": "/Game/Character"})
    params = query["args"]["params"]
    packets = []

    def run_probe(self, function, *, kwargs, **options):
        assert function == "unreal_tools.change_inspection._editor_observation"
        packets.append({"ok": True, "data": json.loads(json.dumps(_editor_observation(**kwargs)))})
        return packets[-1]

    def read_compile_status():
        return _execute_pipeline_operation_once("unreal", "verification.inspect_effect",
                                                "unreal_tools.change_inspection.inspect_effect", params,
                                                session_port=42002)

    monkeypatch.setattr(UnrealBridge, "safe_call", run_probe)
    observation = read_compile_status()
    assert observation == read_compile_status()
    assert _verified(query, observation)
    bridge = UnrealBridge(forced_port=42002)
    function = "unreal_tools.change_inspection.inspect_effect"
    ok, value = bridge.call(function, kwargs=params)
    assert ok and json.loads(value) == observation
    monkeypatch.setattr(UnrealBridge, "safe_call", lambda *a, **kw: packets[0])
    ok, reason = bridge.call(function, kwargs=params)
    assert not ok and "stale" in reason
    with pytest.raises(ValueError, match="stale"):
        read_compile_status()
    assert not _verified(query, {"ok": True, "facts": observation["facts"]})
    assert not _verified(query, _observation(inspect_effect, {**params, "target": "/Game/Other"}, observation["facts"]))
    bad = {**observation["facts"], "generated_class": "/Game/Other.Other_C"}
    assert not _verified(query, {**observation, "facts": bad})
    assert not _verified(query, _observation(inspect_effect, params, bad))


def test_bridge_verification_requires_the_editor_selected_binary_and_matching_build(tmp_path):
    import os
    import shutil

    project = tmp_path / "Test.uproject"
    project.write_text(json.dumps({"Plugins": [{"Name": name, "Enabled": True}
                                                for name in ("PythonScriptPlugin", "AIStudioBridge")]}))
    source = tmp_path / "Original"
    target = tmp_path / "Plugins" / "AIStudioBridge"
    (source / "Source").mkdir(parents=True)
    (source / "AIStudioBridge.uplugin").write_text("{}")
    (source / "Source" / "main.cpp").write_text("source")
    shutil.copytree(source, target)
    binaries = target / "Binaries" / "Win64"
    binaries.mkdir(parents=True)
    binary = binaries / "UnrealEditor-AIStudioBridge.dll"
    manifest = binaries / "UnrealEditor.modules"
    project_modules = tmp_path / "Binaries" / "Win64" / "UnrealEditor.modules"
    project_modules.parent.mkdir(parents=True)
    project_modules.write_text(json.dumps({"BuildId": "v1"}))
    binary.write_bytes(b"older")
    os.utime(binary, (5, 5))
    (binaries / "IgnoredAIStudioBridge.dll").write_bytes(b"newer")
    manifest.write_text(json.dumps({"BuildId": "v1", "Modules": {"AIStudioBridge": binary.name}}))

    def inspect_build():
        return inspect_project_settings("bridge", str(project), source_plugin_root=str(source))

    with pytest.raises(ValueError, match="needs a build"):
        inspect_build()
    binary.write_bytes(b"newer")
    facts = inspect_build()["facts"]
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import _execute_pipeline_operation_once

    read = _execute_pipeline_operation_once(
        "unreal", "verification.inspect_project_settings", "unreal_tools.change_inspection.inspect_project_settings",
        {"kind": "bridge", "uproject_path": str(project), "source_plugin_root": str(source)},
    )
    assert read["facts"] == facts
    assert facts["module_build_id"] == "v1"
    binary.write_bytes(b"different")
    assert facts["binary_hash"] != inspect_build()["facts"]["binary_hash"]
    for changed in ({"BuildId": "v2", "Modules": {"AIStudioBridge": binary.name}},
                    {"BuildId": "v1", "Modules": {"AIStudioBridge": "IgnoredAIStudioBridge.dll"}},
                    {"BuildId": "v1", "Modules": {"WrongPlugin": binary.name}}, {}):
        manifest.write_text(json.dumps(changed))
        with pytest.raises(ValueError, match="needs a build"):
            inspect_build()


@pytest.fixture
def animation_assets(editor):
    unreal, _ = editor
    assets = {}

    def register(asset_type, name, **properties):
        if not hasattr(unreal, asset_type):
            setattr(unreal, asset_type, type(asset_type, (), {}))
        obj = getattr(unreal, asset_type)()
        package = _named("/Game/" + name)
        obj.dirty = False
        obj.props = properties
        obj.on_disk = True
        obj.get_editor_property = properties.__getitem__
        package.is_dirty = lambda: obj.dirty
        obj.get_outermost = lambda: package
        obj.get_path_name = lambda: "/Game/" + name + "." + name
        assets["/Game/" + name] = obj
        return obj

    def asset_data(path, disk_only):
        package, name = path.split(".")
        return SimpleNamespace(package_name=package, asset_name=name,
                               is_valid=lambda: package in assets and (not disk_only or assets[package].on_disk))

    unreal.AssetRegistryHelpers.get_asset_registry().get_asset_by_object_path = asset_data
    unreal.EditorAssetLibrary.load_asset = assets.__getitem__
    return register


@pytest.fixture
def pose_data(animation_assets):
    skeleton = animation_assets("Skeleton", "Hero")
    role = SimpleNamespace(get_editor_property={"skeleton": skeleton}.__getitem__)
    schema = animation_assets("PoseSearchSchema", "Stride_Schema", channels=[], sample_rate=30, skeletons=[role])
    walk = animation_assets("AnimationAsset", "Walk", skeleton=skeleton)
    jog = animation_assets("AnimationAsset", "Jog", skeleton=skeleton)
    database = animation_assets("PoseSearchDatabase", "Stride", tags=["Travel"], schema=schema)
    sequence = [walk, jog]
    database.get_num_animation_assets = sequence.__len__
    database.get_animation_asset = sequence.__getitem__
    return schema, database, sequence


def _read_animation(operation, **params):
    query = _query(operation, params)
    read = inspect_effect(**query["args"]["params"])
    assert _verified(query, read)
    return read["facts"]


@pytest.fixture
def behavior_tree(editor, animation_assets):
    unreal, _ = editor

    def record(**props):
        return SimpleNamespace(props=props, get_editor_property=props.__getitem__)

    def node(name, cls, **props):
        obj = record(**props)
        obj.get_outermost = tree.get_outermost
        obj.get_class = lambda: _named("/Script/AIModule." + cls)
        obj.get_path_name = lambda: tree.get_path_name() + ":" + name
        return obj

    def value(number):
        return record(key="None", default_value=number)

    def child(task):
        return record(child_task=task, child_composite=None, decorators=[], decorator_ops=[])

    tree = animation_assets("BehaviorTree", "Patrol", blackboard_asset=None, root_decorators=[])
    tree.get_blackboard_asset = lambda: tree.props["blackboard_asset"]
    tree.get_class = lambda: _named("/Script/AIModule.BehaviorTree")
    first = node("Wait_0", "BTTask_Wait", wait_time=value(1.0), random_deviation=value(0.0))
    second = node("Wait_1", "BTTask_Wait", wait_time=value(0.10000000149011612), random_deviation=value(0.0))
    root = node("Select_0", "BTComposite_Selector", children=[child(first)], services=[])
    tree.props["root_node"] = root
    key_class = _named("/Script/AIModule.BlackboardKeyType_Vector")
    key_type = record()
    key_type.get_class = lambda: key_class
    board = animation_assets("BlackboardData", "Route", parent=None,
                             keys=[record(entry_name="Goal", key_type=key_type)])
    selector = record(selected_key_name="Goal", selected_key_type=key_class, selected_key_id=0)
    move = node("Move_0", "BTTask_MoveTo", acceptable_radius=value(50.0), blackboard_key=selector)
    return SimpleNamespace(tree=tree, root=root, board=board, first=first, second=second,
                           move=move, selector=selector, key_type=key_type, child=child, unreal=unreal)


def test_behavior_baseline_requires_a_constant_wait_on_the_exact_tree(behavior_tree):
    state = behavior_tree
    query = _query("behavior_tree.author_baseline", {"behavior_tree_path": "/Game/Patrol.Patrol"})
    params = query["args"]["params"]
    read = inspect_effect(**params)
    assert _verified(query, read) and read["facts"]["tasks"][0]["seconds"] == 1.0
    state.first.props["wait_time"].props["key"] = "Delay"
    with pytest.raises(ValueError, match="bound to a Blackboard key"):
        inspect_effect(**params)
    state.first.props["wait_time"].props["key"] = "None"
    state.first.props["random_deviation"].props["default_value"] = 0.01
    with pytest.raises(ValueError, match="random deviation"):
        inspect_effect(**params)
    state.first.props["random_deviation"].props["default_value"] = 0.0
    state.tree.props["blackboard_asset"] = state.board
    with pytest.raises(ValueError, match="Blackboard mismatch"):
        inspect_effect(**params)
    state.tree.props["blackboard_asset"] = None
    state.root.get_outermost = state.board.get_outermost
    with pytest.raises(ValueError, match="Wrong Behavior Tree root"):
        inspect_effect(**params)


def test_behavior_waits_reject_reordering_aliases_and_incomplete_inventories(behavior_tree):
    state = behavior_tree
    args = {"behavior_tree_path": "/Game/Patrol", "composite_type": "sequence", "wait_seconds": [1, 0.1]}
    params = _query("behavior_tree.author_wait_graph", args)["args"]["params"]
    children = state.root.props["children"]
    children.append(state.child(state.second))
    with pytest.raises(ValueError, match="composite"):
        inspect_effect(**params)
    state.root.get_class = lambda: _named("/Script/AIModule.BTComposite_Sequence")
    facts = _read_animation("behavior_tree.author_wait_graph", **args)
    assert [r["seconds"] for r in facts["tasks"]] == [1.0, 0.10000000149011612]
    children.reverse()
    with pytest.raises(ValueError, match="duration"):
        inspect_effect(**params)
    children.reverse()
    children[1] = state.child(state.first)
    with pytest.raises(ValueError, match="Aliased"):
        inspect_effect(**{**params, "field": [1, 1]})
    children.pop()
    with pytest.raises(ValueError, match="number"):
        inspect_effect(**params)
    children[0].props["decorators"] = [object()]
    with pytest.raises(ValueError, match="undecorated"):
        inspect_effect(**params)
    children[0].props["decorators"] = None
    with pytest.raises(ValueError, match="inventory"):
        inspect_effect(**params)


def test_behavior_tasks_require_the_resolved_blackboard_key_and_matching_radius(behavior_tree):
    state = behavior_tree
    state.tree.props["blackboard_asset"] = state.board
    state.root.props["children"].append(state.child(state.move))
    args = {"behavior_tree_path": "/Game/Patrol", "blackboard_path": "/Game/Route.Route",
            "tasks": [{"type": "wait", "wait_seconds": 1.0}, {"type": "move_to", "blackboard_key": "Goal"}],
            "composite_type": "selector"}
    query = _query("behavior_tree.author_task_graph", args)
    params = query["args"]["params"]
    read = inspect_effect(**params)
    assert _verified(query, read)
    assert read["facts"]["tasks"][1]["key"] == "Goal"
    state.board.dirty = True
    with pytest.raises(ValueError, match="outstanding edits"):
        inspect_effect(**params)
    state.board.dirty = False
    for key, bad in (("selected_key_name", "Missing"), ("selected_key_id", 1),
                     ("selected_key_type", _named("/Script/AIModule.BlackboardKeyType_Float"))):
        prior = state.selector.props[key]
        state.selector.props[key] = bad
        with pytest.raises(ValueError, match="Blackboard key"):
            inspect_effect(**params)
        state.selector.props[key] = prior
    state.move.props["acceptable_radius"].props["default_value"] = 49.999996185302734
    with pytest.raises(ValueError, match="radius"):
        inspect_effect(**params)
    state.move.props["acceptable_radius"].props.update(default_value=50.0, key="Radius")
    with pytest.raises(ValueError, match="bound to a Blackboard key"):
        inspect_effect(**params)


def test_behavior_move_to_requires_an_actor_object_or_vector_key(behavior_tree):
    state = behavior_tree
    state.tree.props["blackboard_asset"] = state.board
    state.root.props["children"] = [state.child(state.move)]
    actor = _named("/Script/Engine.Actor")
    state.unreal.Actor = SimpleNamespace(static_class=lambda: actor)
    state.unreal.MathLibrary = SimpleNamespace(class_is_child_of=lambda obj, base: obj is base is actor)
    object_type = _named("/Script/AIModule.BlackboardKeyType_Object")
    state.selector.props["selected_key_type"] = object_type
    state.key_type.get_class = lambda: object_type
    state.key_type.props["base_class"] = actor
    args = {"behavior_tree_path": "/Game/Patrol", "blackboard_path": "/Game/Route", "composite_type": "selector",
            "tasks": [{"type": "moveto", "blackboard_key": "Goal", "acceptable_radius": 50}]}
    query = _query("behavior_tree.author_task_graph", args)
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    state.key_type.props["base_class"] = _named("/Script/CoreUObject.Object")
    with pytest.raises(ValueError, match="Actor object"):
        inspect_effect(**params)
    state.board.props["parent"] = _named("/Game/Inherited.Inherited")
    with pytest.raises(ValueError, match="local Blackboard"):
        inspect_effect(**params)
    for invalid in ([], [{"type": "wait", "seconds": 1, "wait_seconds": 2}],
                    [{"type": "move_to", "blackboard_key": "Goal", "seconds": 3}],
                    [{"type": "move_to", "blackboard_key": "Goal", "acceptable_radius": True}]):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, "field": invalid})


def test_behavior_rejects_replacement_at_an_unchanged_tree_path(behavior_tree):
    from copy import copy

    state = behavior_tree
    trees = iter((state.tree, copy(state.tree)))
    state.unreal.EditorAssetLibrary.load_asset = lambda _: next(trees)
    with pytest.raises(ValueError, match="changed during"):
        _read_animation("behavior_tree.author_baseline", behavior_tree_path="/Game/Patrol")


def test_behavior_inspection_rejects_rebound_or_malformed_results(behavior_tree):
    from unreal_tools.change_inspection import _observation

    state = behavior_tree
    query = _query("behavior_tree.author_baseline", {"behavior_tree_path": "/Game/Patrol"})
    params = query["args"]["params"]
    facts = inspect_effect(**params)["facts"]
    task = facts["tasks"][0]
    for bad in ({"object_path": "/Game/Other.Other"}, {"tasks": []}, {"tasks": [{**task, "seconds": True}]},
                {"tasks": [{**task, "key": "Override"}]},
                {"tasks": [{**task, "path": facts["root"]}]}, {"composite": "/Script/AIModule.BTComposite_Sequence"}):
        assert not _verified(query, _observation(inspect_effect, params, {**facts, **bad}))
    for bad in ({"field": True}, {"field": -1}, {"require_saved": False}):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **bad})
    state.tree.on_disk = False
    with pytest.raises(ValueError, match="on-disk"):
        inspect_effect(**params)
    state.tree.on_disk = True
    durations = iter((1.0, 2.0))
    state.first.props["wait_time"].get_editor_property = lambda key: "None" if key == "key" else next(durations)
    with pytest.raises(ValueError, match="changed during"):
        inspect_effect(**params)


def test_interrupted_behavior_tree_write_is_checked_without_rebuilding(behavior_tree, tmp_path, monkeypatch):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools.behavior_tree import author_wait_graph

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = behavior_tree
    operation = "behavior_tree.author_wait_graph"
    args = {"behavior_tree_path": "/Game/Patrol", "composite_type": "selector", "wait_seconds": [1.0, 0.1]}
    session = {"host": "unreal", "port": 42002, "pid": 171, "scene": "/Game/Maps/Arena", "ok": True}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "build", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": args}}]}
    args["save"] = False
    assert not prepare_submission(graph)["ready"]
    args["save"] = True
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    calls = []

    def build(*request):
        calls.append(request)
        state.root.props["children"].append(state.child(state.second))
        raise ConnectionError("Response lost after authoring")

    def send(action, context, **kwargs):
        request = action["args"]
        if request["operation"] == operation:
            return author_wait_graph(**request["params"])
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    state.unreal.AIStudioBridgeLibrary = SimpleNamespace(author_behavior_tree_wait_graph=build)
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    with pytest.raises(ValueError, match="number"):
        inspect_effect(**_query(operation, args)["args"]["params"])
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    for seconds in (0.10000000149011612, 0.0):
        state.second.props["wait_time"].props["default_value"] = seconds
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        assert (report["status"] == "postconditions_observed") == bool(seconds), report
    session["pid"] += 1
    assert reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])[
        "status"] == "session_changed"
    assert calls == [("/Game/Patrol", "", "selector", [1.0, 0.1], True)]


@pytest.fixture
def niagara_inputs(editor, animation_assets):
    unreal, _ = editor
    unreal.Name = str
    system = animation_assets("NiagaraSystem", "Burn")
    system.get_class = lambda: _named("/Script/Niagara.NiagaraSystem")
    script = animation_assets("NiagaraScript", "SpawnBurst")
    script.get_class = lambda: _named("/Script/Niagara.NiagaraScript")
    inputs = [{"name": name, "bIsEditable": True, "bIsVisible": True, "bIsDynamic": False,
               "bIsStaticSwitch": False} for name in ("Count", "Delay")]
    module = {"moduleName": "Burst", "enabled": True, "bIsSetParametersModule": False, "inputs": inputs,
              "moduleScript": "/Script/Niagara.NiagaraScript'/Game/SpawnBurst.SpawnBurst'"}
    topology = {"emitterName": "Plume", "bEnabled": True, "simTarget": "CPUSim"}
    for stack in ("EmitterSpawnScript", "EmitterUpdateScript", "ParticleSpawnScript", "ParticleUpdateScript"):
        topology[stack[0].lower() + stack[1:]] = {"scriptName": stack, "modules": []}
    topology["emitterUpdateScript"]["modules"].append(module)
    values = [{"moduleName": "Burst", "inputs": []}]

    def literal(name, cls, value):
        payload = {"value": value}
        return {"name": name, "value": {"type": "/Script/Niagara." + cls, "value": payload,
                                        "exported_json": json.dumps(payload)}}

    values[0]["inputs"] = [literal("Count", "NiagaraInt32", 3), literal("Delay", "NiagaraFloat", 0.10000000149011612)]
    report = {"capability": "list_niagara_module_inputs", "status": "inspected", "errors": [], "ok": True,
              "emitter_count": 1, "emitters": [{"emitter_name": "Plume", "input_values": values}]}
    seen = []

    def read(path, emitter):
        seen.append((path, emitter))
        report["emitters"][0]["topology_json"] = json.dumps(topology)
        return json.dumps(report)

    unreal.AIStudioBridgeLibrary = SimpleNamespace(list_niagara_module_inputs=read)
    args = {"asset_path": "/Game/Burn", "emitter_name": "Plume", "script_usage": "EmitterUpdateScript",
            "module_name": "Burst", "input_name": "Count", "value": 3}
    emitter = {"system_path": "/Game/Burn.Burn", "emitter_name": "Plume",
               "property_name": "SimTarget", "value": "CPUSim"}
    return SimpleNamespace(unreal=unreal, asset=system, topology=topology, report=report, seen=seen, literal=literal,
                           script=script,
                           values=values, module=module, args=args, emitter=emitter, read=read)


def test_niagara_requires_the_exact_saved_system_and_live_emitter(niagara_inputs):
    state = niagara_inputs
    query = _query("niagara.set_emitter_property", state.emitter)
    params = query["args"]["params"]
    result = inspect_effect(**params)
    assert _verified(query, result) and state.seen == [("/Game/Burn.Burn", "")] * 2
    for row, field, invalid in ((state.report, "status", "emitter_property_set_and_saved"),
                                (state.report, "capability", "set_niagara_emitter_property"),
                                (state.report, "emitter_count", True), (state.report, "errors", ["partial"]),
                                (state.topology, "emitterName", "plume"), (state.topology, "bEnabled", 1),
                                (state.topology, "simTarget", "GPUComputeSim")):
        previous, row[field] = row[field], invalid
        with pytest.raises(ValueError):
            inspect_effect(**params)
        row[field] = previous
    state.report["emitters"].append({"emitter_name": "PLUME"})
    state.report["emitter_count"] += 1
    with pytest.raises(ValueError, match="found 2"):
        inspect_effect(**params)
    state.asset.on_disk = False
    with pytest.raises(ValueError, match="on-disk"):
        inspect_effect(**params)


def test_niagara_pairs_flat_values_with_unambiguous_editable_stack_inputs(niagara_inputs):
    state = niagara_inputs
    query = _query("niagara.set_module_input", state.args)
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    for row, key, bad in ((state.module, "enabled", False), (state.module, "bIsSetParametersModule", True),
                          (state.topology["emitterUpdateScript"], "scriptName", "EmitterSpawnScript"),
                          (state.values[0], "inputs", state.values[0]["inputs"][::-1]),
                          (state.values[0], "moduleName", "burst"), (state.module["inputs"][0], "bIsVisible", False),
                          (state.module["inputs"][0], "bIsDynamic", True),
                          (state.module["inputs"][0], "bIsStaticSwitch", True),
                          (state.module["inputs"][0], "bIsEditable", False)):
        previous, row[key] = row[key], bad
        with pytest.raises(ValueError):
            inspect_effect(**params)
        row[key] = previous
    with pytest.raises(ValueError, match="module"):
        inspect_effect(**{**params, "field": "ParticleUpdateScript"})
    extra = state.topology["particleSpawnScript"]["modules"]
    extra.append({**state.module, "moduleName": "BURST"})
    with pytest.raises(ValueError, match="found 2"):
        inspect_effect(**params)
    extra.clear()
    state.values[0]["inputs"].append(state.literal("COUNT", "NiagaraInt32", 3))
    with pytest.raises(ValueError, match="found 2"):
        inspect_effect(**params)


def test_niagara_float_and_int_literals_and_selector_validation(niagara_inputs):
    state = niagara_inputs
    args = {**state.args, "input_name": "Delay", "value": 0.1, "value_type": "float"}
    query = _query("niagara.set_module_input", args)
    params = query["args"]["params"]
    assert _verified(query, inspect_effect(**params))
    for bad in ({"require_saved": False}, {"subject": ""}, {"field": "SystemUpdateScript"},
                {"detail": "None"}, {"extra": "Delay\0other"},
                {"extra": ""}, {"slot": True}, {"options": "dynamic"}, {"slot": 2147483648, "options": "int"}):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **bad})
    for cls, value in (("NiagaraFloat", 0.10000000894069672), ("NiagaraFloat", float("nan")),
                       ("NiagaraFloat", True), ("NiagaraInt32", 0.1), ("NiagaraFloat", "0.1")):
        state.values[0]["inputs"][1] = state.literal("Delay", cls, value)
        with pytest.raises(ValueError):
            inspect_effect(**params)
    state.values[0]["inputs"][1] = state.literal("Delay", "NiagaraFloat", 0.1)
    state.values[0]["inputs"][1]["value"]["exported_json"] = '{"value":0.2,"value":0.1}'
    with pytest.raises(ValueError, match="Duplicate"):
        inspect_effect(**params)


def test_niagara_controller_rechecks_digest_bound_inventory(niagara_inputs):
    from unreal_tools.change_inspection import _observation

    state = niagara_inputs
    query = _query("niagara.set_module_input", state.args)
    params = query["args"]["params"]
    facts = inspect_effect(**params)["facts"]
    for bad in ({"object_path": "/Game/Fake.Fake"}, {"class_path": "/Script/Niagara.NiagaraEmitter"},
                {"saved_package": "/Game/Other"}, {"emitters": ["plume"]}, {"resolved_module": "Burst_1"},
                {"script_class": "/Script/Niagara.NiagaraSystem"}, {"module_script": "/Game/Other.Other"},
                {"saved_script": "/Game/Elsewhere"},
                {"stacks": {**facts["stacks"], "EmitterSpawnScript": ["Burst"]}}, {"resolved_inputs": ["Count"]},
                {"value": 3.0}, {"type": "/Script/Niagara.NiagaraFloat"}, {"dynamic": 0}, {"editable": False}):
        assert not _verified(query, _observation(inspect_effect, params, {**facts, **bad}))
    other = _query("niagara.set_emitter_property", state.emitter)
    params = other["args"]["params"]
    facts = inspect_effect(**params)["facts"]
    assert not _verified(other, _observation(inspect_effect, params, {**facts, "sim_target": "GPUComputeSim"}))


def test_niagara_requires_the_same_saved_module_source_across_snapshots(niagara_inputs):
    from copy import copy

    state = niagara_inputs
    params = _query("niagara.set_module_input", state.args)["args"]["params"]
    state.module["moduleScript"] = "/Game/SpawnBurst.SpawnBurst"
    state.script.dirty = True
    with pytest.raises(ValueError, match="outstanding edits"):
        inspect_effect(**params)
    state.script.dirty = False
    state.script.on_disk = False
    with pytest.raises(ValueError, match="on-disk"):
        inspect_effect(**params)
    state.script.on_disk = True
    load = state.unreal.EditorAssetLibrary.load_asset
    replacements = iter((state.script, copy(state.script)))
    state.unreal.EditorAssetLibrary.load_asset = lambda p: next(replacements) if p == "/Game/SpawnBurst" else load(p)
    with pytest.raises(ValueError, match="changed during"):
        inspect_effect(**params)


def test_niagara_inventory_drift_aborts_the_read(niagara_inputs):
    state = niagara_inputs

    def read(path, emitter):
        result = state.read(path, emitter)
        state.report["emitter_count"] += 1
        state.report["emitters"].append({"emitter_name": "Flare"})
        return result

    state.unreal.AIStudioBridgeLibrary.list_niagara_module_inputs = read
    with pytest.raises(ValueError, match="changed during"):
        inspect_effect(**_query("niagara.set_module_input", state.args)["args"]["params"])


@pytest.mark.parametrize("module", [True, False])
def test_lost_niagara_reply_recovers_only_fresh_typed_values_without_replay(niagara_inputs, monkeypatch, tmp_path, module):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools import niagara

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = niagara_inputs
    operation = "niagara.set_module_input" if module else "niagara.set_emitter_property"
    args = state.args if module else state.emitter
    expected = 7 if module else "GPUComputeSim"
    original = args["value"]
    session = {"host": "unreal", "port": 42002, "pid": 361, "scene": "/Game/Maps/Airfield", "ok": True}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "adjust", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": args}}]}
    key = "script_usage" if module else "property_name"
    args[key] = "unknown"
    assert not prepare_submission(graph)["ready"]
    args[key] = "EmitterUpdateScript" if module else "SimTarget"
    args["value"] = expected
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    calls = []

    def update(value):
        if module:
            state.values[0]["inputs"][0] = state.literal("Count", "NiagaraInt32", value)
        else:
            state.topology["simTarget"] = value

    def write(*request):
        calls.append(request)
        update(json.loads(request[-1]))
        raise ConnectionError("Lost the Niagara response after saving")

    def send(action, context, **kwargs):
        request = action["args"]
        if request["operation"] == operation:
            return getattr(niagara, operation.split(".")[1])(**request["params"])
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    bridge = state.unreal.AIStudioBridgeLibrary
    bridge.set_niagara_module_input = bridge.set_niagara_emitter_property = write
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    query = _query(operation, args)
    with pytest.raises(ValueError, match="Different Niagara"):
        inspect_effect(**query["args"]["params"])
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    assert _verified(query, inspect_effect(**query["args"]["params"]))
    for dirty, value, observed in ((False, expected, True), (True, expected, False), (False, original, False)):
        state.asset.dirty = dirty
        update(value)
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        assert (report["status"] == "postconditions_observed") == observed, report
    update(expected)
    session["pid"] += 1
    report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
    assert report["status"] == "session_changed" and not report["writes_dispatched"]
    request = (("/Game/Burn", "Plume", "EmitterUpdateScript", "Burst", "Count", "7") if module else
               ("/Game/Burn.Burn", "Plume", "SimTarget", json.dumps(expected)))
    assert calls == [request]


@pytest.fixture
def blendspace(editor, animation_assets):
    unreal, _ = editor

    def asset(cls, name, **properties):
        obj = animation_assets(cls, name, **properties)
        obj.get_class = lambda: _named("/Script/Engine." + cls)
        return obj

    def record(**props):
        return SimpleNamespace(props=props, get_editor_property=props.__getitem__)

    def axis(name, low, high):
        return record(display_name=name, min=low, max=high, grid_num=4, snap_to_grid=False, wrap_input=False)

    rig = asset("Skeleton", "Pilot")
    first, second = (asset("AnimSequence", name, skeleton=rig) for name in ("Glide", "Dive"))
    axes = (axis("Speed", 0.0, 150.0), axis("Direction", -180.0, 180.0), axis("None", 0.0, 100.0))
    data = [record(animation=seq, sample_value=SimpleNamespace(x=x, y=0.0, z=0.0), rate_scale=1.0,
                   mirror=False, use_single_frame_for_blending=False) for seq, x in ((first, 0.0), (second, 150.0))]
    space = asset("BlendSpace", "Flight", skeleton=rig, blend_parameters=axes, sample_data=data)
    args = {"asset_path": "/Game/Flight", "skeleton_path": "/Game/Pilot",
            "animation_paths": ["/Game/Glide", "/Game/Dive"]}
    return SimpleNamespace(unreal=unreal, space=space, axes=axes, rig=rig, first=first, second=second,
                           data=data, args=args)


def test_blendspace_explicit_layout_compares_both_axes_and_typed_sample_data(blendspace):
    from unreal_tools.change_inspection import _observation

    state = blendspace
    state.axes[1].props.update(display_name="Yaw", grid_num=8, wrap_input=True)
    state.data[1].props["sample_value"].y = 0.10000000149011612
    args = {"asset_path": "/Game/Flight.Flight", "skeleton_path": "/Game/Pilot.Pilot",
            "axis_y": {"name": "Yaw", "min": -180, "max": 180, "grid_num": 8, "wrap_input": True},
            "samples": [{"animation_path": "/Game/Glide.Glide", "position": [0, 0]},
                        {"animation_path": "/Game/Dive", "position": [150, 0.1, 0]}]}
    query = _query("unreal.create_blendspace", args)
    params = query["args"]["params"]
    result = inspect_effect(**params)
    assert _verified(query, result)
    facts = result["facts"]
    assert facts["samples"][1]["position"] == [150.0, 0.10000000149011612, 0.0]
    for bad in ({"object_path": "/Game/Dive.Dive"}, {"skeleton": "/Game/Other.Other"},
                {"saved_package": "/Game/Other"}, {"class_path": "/Script/Engine.BlendSpace1D"},
                {"samples": facts["samples"][::-1]}, {"axes": facts["axes"][::-1]},
                {"axes": [{**facts["axes"][0], "min": False}, facts["axes"][1]]}):
        assert not _verified(query, _observation(inspect_effect, params, {**facts, **bad}))
    for bad in ({"position": [False, 0.0, 0.0]}, {"saved_package": "/Game/Dive"}, {"rate_scale": True},
                {"animation": "/Game/Dive.Dive"}, {"use_single_frame_for_blending": True}, {"mirror": 0}):
        changed = [{**facts["samples"][0], **bad}, facts["samples"][1]]
        assert not _verified(query, _observation(inspect_effect, params, {**facts, "samples": changed}))
    state.axes[1].props["wrap_input"] = False
    with pytest.raises(ValueError, match="axes"):
        inspect_effect(**params)
    state.axes[1].props["wrap_input"] = True
    state.data[1].props["sample_value"].y = 0.10000000894069672
    with pytest.raises(ValueError, match="position"):
        inspect_effect(**params)


def test_blendspace_selector_rejects_conflicting_and_incomplete_layouts(blendspace):
    query = _query("unreal.create_blendspace", blendspace.args)
    params = query["args"]["params"]
    row = {"animation_path": "/Game/Glide", "position": [0, 0]}
    for bad in ({"require_saved": False}, {"detail": []}, {"field": [row]},
                {"slot": {"name": "Yaw"}}, {"extra": {"ignored": True}},
                {"field": [row, row], "detail": []},
                {"field": [{**row, "position": [True, 0]}], "detail": []},
                {"field": [{**row, "position": [0, 0, 1]}], "detail": []},
                {"field": [{**row, "rate_scale": 0.5}], "detail": []}):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **bad})
    for point in ([0, 0], [10, 0, 1], [-1, 0], [0, 190], [float("nan"), 0], [0, 1e-100]):
        with pytest.raises(ValueError):
            inspect_effect(**{**params, "field": [row, {**row, "position": point}], "detail": []})


def test_blendspace_generated_layout_uses_the_reviewed_range_and_each_clip(blendspace):
    state = blendspace
    state.axes[0].props.update(display_name="Bank", min=-45.0, max=25.0)
    state.data[0].props["sample_value"].x = -45.0
    state.data[1].props["sample_value"].x = -10.0
    last = {**state.data[0].props, "sample_value": SimpleNamespace(x=25.0, y=0.0, z=0.0)}
    state.data.append(SimpleNamespace(get_editor_property=last.__getitem__))
    state.args["animation_paths"].append("/Game/Glide")
    state.args["axis_x"] = {"name": "Bank", "min": -45, "max": 25, "grid_num": 4}
    facts = _read_animation("unreal.create_blendspace", **state.args)
    assert [s["position"][0] for s in facts["samples"]] == [-45.0, -10.0, 25.0]
    last["animation"] = state.second
    with pytest.raises(ValueError, match="animation binding"):
        _read_animation("unreal.create_blendspace", **state.args)


def test_blendspace_rejects_extra_samples_wrong_bindings_and_unsaved_dependencies(blendspace):
    state = blendspace
    params = _query("unreal.create_blendspace", state.args)["args"]["params"]
    assert len(inspect_effect(**params)["facts"]["samples"]) == 2
    for obj in (state.space, state.rig, state.second):
        obj.on_disk = False
        with pytest.raises(ValueError, match="on-disk"):
            inspect_effect(**params)
        obj.on_disk = True
        obj.dirty = True
        with pytest.raises(ValueError, match="outstanding edits"):
            inspect_effect(**params)
        obj.dirty = False
    for obj, field, other in ((state.space, "skeleton", _named("/Game/Other.Other")),
                              (state.second, "skeleton", _named("/Game/Other.Other")),
                              (state.space, "blend_parameters", state.axes[:1]),
                              (state.space, "sample_data", state.data + state.data[:1]),
                              (state.data[0], "animation", state.second),
                              (state.data[1], "mirror", True), (state.axes[0], "min", False)):
        previous, obj.props[field] = obj.props[field], other
        with pytest.raises(ValueError):
            inspect_effect(**params)
        obj.props[field] = previous


def test_blendspace_rejects_concurrent_replacement_with_the_same_path_and_values(blendspace):
    from copy import copy

    state = blendspace
    params = _query("unreal.create_blendspace", state.args)["args"]["params"]
    load = state.unreal.EditorAssetLibrary.load_asset
    replacements = iter((state.space, copy(state.space)))
    state.unreal.EditorAssetLibrary.load_asset = lambda p: next(replacements) if p == "/Game/Flight" else load(p)
    with pytest.raises(ValueError, match="changed during"):
        inspect_effect(**params)


def test_lost_blendspace_reply_rechecks_generated_layout_without_replaying(blendspace, monkeypatch, tmp_path):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools.animation import create_blendspace

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = blendspace
    operation = "unreal.create_blendspace"
    session = {"host": "unreal", "port": 42002, "pid": 438, "scene": "/Game/Maps/Airfield", "ok": True}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "layout", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": state.args}}]}
    state.args["save"] = False
    assert not prepare_submission(graph)["ready"]
    state.args["save"] = True
    state.args["sample_layout"] = "unsupported"
    assert not prepare_submission(graph)["ready"]
    del state.args["sample_layout"]
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    state.space.props["sample_data"] = state.data[:1]
    calls = []

    def configure(obj, samples, axis_x, axis_y, save):
        calls.append((obj, json.loads(samples), json.loads(axis_x), json.loads(axis_y), save))
        obj.props["sample_data"] = state.data
        return {"ok": True, "sample_count": len(state.data)}

    def send(action, context, **kwargs):
        request = action["args"]
        if request["operation"] == operation:
            create_blendspace(**request["params"])
            raise ConnectionError("Lost the BlendSpace write response")
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    state.unreal.BlendSpaceFactoryNew = object
    state.unreal.AIStudioBridgeLibrary = SimpleNamespace(configure_blend_space=configure)
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    with pytest.raises(ValueError, match="sample count"):
        inspect_effect(**_query(operation, state.args)["args"]["params"])
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    for dirty, x, observed in ((False, 150.0, True), (True, 150.0, False), (False, 149.0, False)):
        state.space.dirty = dirty
        state.data[1].props["sample_value"].x = x
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        assert (report["status"] == "postconditions_observed") == observed, report
    state.data[1].props["sample_value"].x = 150.0
    session["pid"] += 1
    report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
    assert report["status"] == "session_changed" and not report["writes_dispatched"]
    assert calls == [(state.space, [{"animation_path": "/Game/Glide", "position": [0, 0, 0]},
                                    {"animation_path": "/Game/Dive", "position": [150, 0, 0]}],
                      {"name": "Speed", "min": 0, "max": 150, "grid_num": 4},
                      {"name": "Direction", "min": -180, "max": 180, "grid_num": 4}, True)]


@pytest.fixture
def base_anim_blueprint(editor, animation_assets):
    unreal, _ = editor
    unreal.AnimBlueprint = type("AnimBlueprint", (Blueprint,), {})
    skeleton = animation_assets("Skeleton", "Pilot")
    skeleton.get_class = lambda: _named("/Script/Engine.Skeleton")
    asset = animation_assets("AnimBlueprint", "Flight", target_skeleton=skeleton, status="BS_UpToDate")
    asset.get_class = lambda: _named("/Script/Engine.AnimBlueprint")
    generated = _named(asset.get_path_name() + "_C")
    generated.get_class = lambda: _named("/Script/Engine.AnimBlueprintGeneratedClass")
    asset.generated_class = lambda: generated
    return asset, skeleton, {"asset_path": "/Game/Flight", "skeleton_path": "/Game/Pilot.Pilot"}


def test_anim_blueprint_checks_saved_classes_skeleton_and_default_scope(base_anim_blueprint):
    from unreal_tools.change_inspection import _observation

    asset, skeleton, args = base_anim_blueprint
    query = _query("animation.create_anim_bp", args)
    params = query["args"]["params"]
    assert params["field"] == "locomotion" and params["require_saved"] is True
    read = inspect_effect(**params)
    assert _verified(query, read)
    facts = read["facts"]
    assert facts["target_skeleton"] == skeleton.get_path_name()
    assert facts["generated_class"] == asset.get_path_name() + "_C"
    assert not {"created", "template", "graph_names"} & facts.keys()
    for key, bad in (("target_skeleton", "/Game/Other.Other"), ("compile_status", "BS_ERROR"),
                     ("generated_class", "/Game/Other.Other_C"), ("class_path", "/Script/Engine.Blueprint"),
                     ("generated_type", "/Script/Engine.BlueprintGeneratedClass"), ("saved_packages", []),
                     ("compile_status", "<BlueprintStatus.BS_UP_TO_DATE")):
        assert not _verified(query, _observation(inspect_effect, params, {**facts, key: bad}))
    for invalid in ({"field": "custom"}, {"require_saved": False}):
        unsupported = {**params, **invalid}
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], unsupported)
        with pytest.raises(ValueError, match="default"):
            inspect_effect(**unsupported)
        forged = {**query, "args": {**query["args"], "params": unsupported}}
        assert not _verified(forged, _observation(inspect_effect, unsupported, facts))


def test_anim_blueprint_rejects_missing_dirty_redirected_or_stale_assets(base_anim_blueprint):
    asset, skeleton, args = base_anim_blueprint
    params = _query("animation.create_anim_bp", args)["args"]["params"]
    for obj in (asset, skeleton):
        obj.dirty = True
        with pytest.raises(ValueError, match="outstanding edits"):
            inspect_effect(**params)
        obj.dirty, obj.on_disk = False, False
        with pytest.raises(ValueError, match="on-disk"):
            inspect_effect(**params)
        obj.on_disk = True
    for changed in ({"subject": "/Game/Flight"}, {"target": "/Game/Flight.Other"},
                    {"subject": "/Game/Unknown"}):
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **changed})
    asset.props["target_skeleton"] = _named(skeleton.get_path_name())
    with pytest.raises(ValueError, match="another Skeleton"):
        inspect_effect(**params)
    asset.props.update(target_skeleton=skeleton, status="BS_DIRTY")
    with pytest.raises(ValueError, match="stale"):
        inspect_effect(**params)
    asset.props["status"] = "<BlueprintStatus.BS_UP_TO_DATE: 3>"
    asset.generated_class().get_class = lambda: _named("/Script/Engine.BlueprintGeneratedClass")
    with pytest.raises(ValueError, match="Unexpected animation class"):
        inspect_effect(**params)


def test_anim_blueprint_rejects_same_path_replacement_and_mid_read_edits(base_anim_blueprint):
    asset, skeleton, args = base_anim_blueprint
    params = _query("animation.create_anim_bp", args)["args"]["params"]
    original = asset.generated_class()
    replacement = _named(original.get_path_name())
    replacement.get_class = original.get_class
    snapshots = iter([original, replacement])
    asset.generated_class = lambda: next(snapshots)
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_effect(**params)

    def changed():
        skeleton.dirty = True
        return original

    asset.generated_class = changed
    with pytest.raises(ValueError, match="outstanding edits"):
        inspect_effect(**params)


def test_interrupted_anim_blueprint_rechecks_current_state_without_resending(base_anim_blueprint, monkeypatch, tmp_path):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    asset, skeleton, args = base_anim_blueprint
    session = {"host": "unreal", "port": 42002, "pid": 42, "scene": "/Game/Maps/Hangar", "ok": True}
    operation = "animation.create_anim_bp"
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "author", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": args}}]}
    args["template"] = "custom"
    assert not prepare_submission(graph)["ready"]
    del args["template"]
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    calls = []

    def send(action, context, **kwargs):
        request = action["args"]
        calls.append(request["operation"])
        if request["operation"] == operation:
            raise ConnectionError("Reply lost")
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    for assigned in (None, skeleton, None):
        asset.props["target_skeleton"] = assigned
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        assert (report["status"] == "postconditions_observed") == (assigned is skeleton), report
    assert calls.count(operation) == 1


def test_pose_database_requires_saved_schema_compatible_skeletons_and_ordered_membership(pose_data):
    schema, database, sequence = pose_data
    args = {"skeleton_path": "/Game/Hero", "animation_paths": ["/Game/Walk", "/Game/Jog"],
            "asset_path": "/Game/Stride"}
    operation = "motion_matching.create_database"
    facts = _read_animation(operation, **args)
    assert facts["schema"] == "/Game/Stride_Schema" and facts["sample_rate"] == 30
    assert facts["animations"] == args["animation_paths"]
    sequence.reverse()
    with pytest.raises(ValueError, match="order"):
        _read_animation(operation, **args)
    sequence.reverse()
    schema.dirty = True
    with pytest.raises(ValueError, match="outstanding edits"):
        _read_animation(operation, **args)
    schema.dirty = False
    database.props["schema"] = _named("/Game/Alt.Alt")
    with pytest.raises(ValueError, match="different schema"):
        _read_animation(operation, **args)
    database.props["schema"] = schema
    sequence[1].props["skeleton"] = _named("/Game/Other.Other")
    with pytest.raises(ValueError, match="skeleton"):
        _read_animation(operation, **args)


def test_pose_edits_check_membership_absence_and_the_exact_saved_state_tag(pose_data):
    _, database, sequence = pose_data
    args = {"database_path": "/Game/Stride", "animation_path": "/Game/Jog"}
    state = {"database_path": "/Game/Stride", "animation_paths": ["/Game/Walk", "/Game/Jog"], "state_tag": "Travel"}
    assert _read_animation("motion_matching.add_animation", **args)["animation"] == "/Game/Jog"
    assert _read_animation("motion_matching.add_state_animations", **state)["state_tag"] == "Travel"
    database.props["tags"] = ["TravelWithoutFootsteps"]
    with pytest.raises(ValueError, match="state tag"):
        _read_animation("motion_matching.add_state_animations", **state)
    database.props["tags"] = ["Travel"]
    with pytest.raises(ValueError, match="still present"):
        _read_animation("motion_matching.remove_animation", **args)
    jog = sequence.pop()
    assert _read_animation("motion_matching.remove_animation", **args)["absence_confirmed"]
    with pytest.raises(ValueError, match="Missing or duplicate"):
        _read_animation("motion_matching.add_state_animations", **state)
    sequence.append(None)
    with pytest.raises(ValueError, match="Missing animation"):
        _read_animation("motion_matching.remove_animation", **args)
    sequence[1:] = [jog, jog]
    with pytest.raises(ValueError, match="duplicate"):
        _read_animation("motion_matching.add_animation", **args)
    database.on_disk = False
    with pytest.raises(ValueError, match="on-disk"):
        _read_animation("motion_matching.remove_animation", **args)


def test_pose_schema_readback_checks_channel_type_settings_and_identity(pose_data):
    schema, _, _ = pose_data
    channels = schema.props["channels"]
    props = {"weight": 0.75}
    channel = SimpleNamespace(get_name=lambda: "Position_0", get_outermost=schema.get_outermost,
                              get_class=lambda: _named("/Script/PoseSearch.PoseSearchFeatureChannel_Position"),
                              get_editor_property=props.__getitem__)
    channels.append(channel)
    args = {"asset_path": "/Game/Stride_Schema", "skeleton_path": "/Game/Hero",
            "channels": [{"type": "Position", "name": "Position", "settings": {"weight": 0.75}}]}
    change = {"schema_path": args["asset_path"], "channel_name": "Position", "channel_type": "Position",
              "settings": {"weight": 0.75}}
    assert _read_animation("motion_matching.create_schema", **args)["channels"][0]["name"] == "Position_0"
    assert _read_animation("motion_matching.add_schema_channel", **change)["channel"]["settings"] == props
    with pytest.raises(ValueError, match="Unknown Pose Search channel type"):
        _read_animation("motion_matching.add_schema_channel", **{**change, "channel_name": "CustomName"})
    for value in (True, 0.750001):
        props["weight"] = value
        with pytest.raises(ValueError, match="settings"):
            _read_animation("motion_matching.create_schema", **args)
    channels.append(channel)
    with pytest.raises(ValueError, match="found 2"):
        _read_animation("motion_matching.add_schema_channel", **change)
    channels.clear()
    with pytest.raises(ValueError, match="channel count"):
        _read_animation("motion_matching.create_schema", **args)


def test_rig_link_requires_owning_graph_and_exact_directed_edge(animation_assets):
    asset = animation_assets("ControlRigBlueprint", "HeroRig")
    left = SimpleNamespace(get_pin_path=lambda: "Read.X")
    right = SimpleNamespace(get_pin_path=lambda: "Apply.Arg.Y")
    forward = SimpleNamespace(get_source_pin=lambda: left, get_target_pin=lambda: right)
    back = SimpleNamespace(get_source_pin=lambda: right, get_target_pin=lambda: left)
    links = [forward]
    graph = SimpleNamespace(get_outermost=asset.get_outermost, get_links=lambda: links,
                            get_path_name=lambda: "/Game/HeroRig.HeroRig:Model",
                            find_pin={"Read.X": left, "Apply.Arg.Y": right}.get)
    asset.get_controller = lambda: SimpleNamespace(get_graph=lambda: graph)
    args = {"rig_path": "/Game/HeroRig", "source_node": "Read", "source_pin": "X",
            "target_node": "Apply", "target_pin": "Arg.Y"}
    assert _read_animation("control_rig.connect_rig_nodes", **args)["target"] == "Apply.Arg.Y"
    links[:] = [back]
    with pytest.raises(ValueError, match="directed"):
        _read_animation("control_rig.connect_rig_nodes", **args)
    links[:] = [forward, forward]
    with pytest.raises(ValueError, match="found 2"):
        _read_animation("control_rig.connect_rig_nodes", **args)
    graph.get_outermost = lambda: _named("/Game/OtherRig")
    with pytest.raises(ValueError, match="Incorrect Control Rig graph"):
        _read_animation("control_rig.connect_rig_nodes", **args)


@pytest.fixture
def physics_settings(editor, animation_assets):
    unreal, _ = editor
    asset = animation_assets("PhysicsAsset", "LandingGear", constraint_profiles=[])
    asset.get_class = lambda: _named("/Script/Engine.PhysicsAsset")
    members = {}

    def record(**props):
        return SimpleNamespace(props=props, get_editor_property=props.__getitem__)

    def member(name, cls, **props):
        item = record(**props)
        item.get_class = lambda: _named("/Script/Engine." + cls)
        item.get_outer = lambda: asset
        item.get_outermost = asset.get_outermost
        item.get_path_name = lambda: asset.get_path_name() + ":" + name
        members[name] = item
        return item

    body = record(linear_damping=0.10000000149011612, use_ccd=True)
    front = member("Setup_0", "SkeletalBodySetup", bone_name="Front", default_instance=body)
    member("Setup_1", "SkeletalBodySetup", bone_name="Rear", default_instance=record(linear_damping=0.25))
    profile = record(parent_dominates=True, projection_linear_alpha=0.5)
    joint = record(ConstraintBone1="Front", ConstraintBone2="Rear", profile_instance=profile,
                   parent_dominates=False)
    member("Joint_0", "PhysicsConstraintTemplate", default_instance=joint)
    inventory = {"ok": True, "status": "inspected", "asset_path": asset.get_path_name(),
                 "body_count": 2, "bodies": [{"index": 0, "name": "Setup_0", "bone_name": "Front"},
                                            {"index": 1, "name": "Setup_1", "bone_name": "Rear"}],
                 "constraint_count": 1, "constraints": [
                     {"index": 0, "name": "Joint_0", "bone_name_a": "Front", "bone_name_b": "Rear", "profile_count": 0}]}
    unreal.Name = str
    unreal.AIStudioBridgeLibrary = SimpleNamespace(inspect_physics_asset=lambda _: json.dumps(inventory))
    unreal.find_object = lambda outer, name: members.get(name) if outer is asset else None
    return SimpleNamespace(unreal=unreal, asset=asset, inventory=inventory, front=front, body=body,
                           joint=joint, profile=profile, members=members)


@pytest.mark.parametrize("owner", ["body", "constraint"])
def test_physics_readers_and_independent_planning_schema_agree_on_scalar_types(physics_settings, owner):
    from tech_connector.services.unreal.unreal_readback_contracts import _physics_inspection_schema
    from unreal_tools.change_inspection import _PHYSICS_SCALARS

    state = physics_settings
    body = owner == "body"
    projected = _physics_inspection_schema()["then"]["then" if body else "else"]
    fields = _PHYSICS_SCALARS[owner + "_setting"]
    assert set(projected["properties"]["field"]["enum"]) == set(fields)
    for name, scalar in fields.items():
        value = False if scalar is bool else 0.25
        source = state.body if body else state.joint if name == "scale_linear_limits" else state.profile
        source.props[name] = value
        args = {"asset_path": "/Game/LandingGear", owner + "_name": "Front" if body else "Joint_0",
                "property_name": name, "value": value, "value_type": scalar.__name__}
        query = _query(f"physics.set_{owner}_property", args)
        params = query["args"]["params"]
        read = inspect_effect(**params)
        assert read["facts"]["value"] == value and _verified(query, read)
        for bad in ({"field": "unsupported"}, {"extra": "string"}, {"require_saved": False},
                    {"detail": 0 if scalar is bool else False}):
            assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
            with pytest.raises(ValueError):
                inspect_effect(**{**params, **bad})


def test_physics_bone_and_object_addresses_must_resolve_unambiguously(physics_settings):
    state = physics_settings
    args = {"asset_path": "/Game/LandingGear.LandingGear", "body_name": "Front",
            "property_name": "linear_damping", "value": 0.1}
    operation = "physics.set_body_property"
    query = _query(operation, args)
    params = query["args"]["params"]
    facts = inspect_effect(**params)["facts"]
    assert facts["value"] == 0.10000000149011612 and facts["owner_path"].endswith(":Setup_0")
    assert _read_animation(operation, **{**args, "body_name": "Setup_0"}) == facts
    state.body.props["linear_damping"] = 0.10000000894069672
    with pytest.raises(ValueError, match="Physics value differs"):
        inspect_effect(**params)
    state.body.props["linear_damping"] = facts["value"]
    state.inventory["bodies"][1]["bone_name"] = "Setup_0"
    with pytest.raises(ValueError, match="found 2"):
        inspect_effect(**{**params, "subject": "Setup_0"})
    state.inventory["bodies"][1]["bone_name"] = "Rear"
    state.front.props["bone_name"] = "Rear"
    with pytest.raises(ValueError, match="bone binding"):
        inspect_effect(**params)
    state.front.props["bone_name"] = "Front"
    state.front.get_outer = lambda: _named("/Game/Other.Other")
    with pytest.raises(ValueError, match="Foreign"):
        inspect_effect(**params)


def test_constraint_defaults_exclude_named_profiles_wrong_bones_and_rebound_facts(physics_settings):
    from unreal_tools.change_inspection import _observation

    state = physics_settings
    args = {"asset_path": "/Game/LandingGear", "constraint_name": "Joint_0",
            "property_name": "parent_dominates", "value": True}
    query = _query("physics.set_constraint_property", args)
    params = query["args"]["params"]
    read = inspect_effect(**params)
    assert _verified(query, read)
    for bad in ({"value": 1}, {"scope": "default_instance"}, {"bones": ["Rear", "Front"]},
                {"owner_path": "/Game/Other.Other:Joint_0"}, {"count": True}, {"constraint_profiles": ["Flying"]}):
        assert not _verified(query, _observation(inspect_effect, params, {**read["facts"], **bad}))
    with pytest.raises(ValueError, match="found 0"):
        inspect_effect(**{**params, "subject": "Front"})
    state.asset.props["constraint_profiles"] = ["Flying"]
    with pytest.raises(ValueError, match="Named constraint profiles"):
        inspect_effect(**params)
    state.asset.props["constraint_profiles"] = []
    state.inventory["constraints"][0]["profile_count"] = 1
    with pytest.raises(ValueError, match="Named constraint profiles"):
        inspect_effect(**params)
    state.inventory["constraints"][0]["profile_count"] = 0
    state.joint.props["ConstraintBone1"] = "Rear"
    with pytest.raises(ValueError, match="bone binding"):
        inspect_effect(**params)
    state.inventory["constraints"][0]["bone_name_a"] = "Rear"
    with pytest.raises(ValueError, match="bone pair"):
        inspect_effect(**params)


def test_constraint_instance_fields_never_use_the_profile_value(physics_settings):
    state = physics_settings
    state.joint.props["scale_linear_limits"] = True
    state.profile.props["scale_linear_limits"] = False
    args = {"asset_path": "/Game/LandingGear", "constraint_name": "Joint_0",
            "property_name": "scale_linear_limits", "value": True}
    query = _query("physics.set_constraint_property", args)
    params = query["args"]["params"]
    read = inspect_effect(**params)
    assert read["facts"]["scope"] == "default_instance" and _verified(query, read)
    state.joint.props["scale_linear_limits"], state.profile.props["scale_linear_limits"] = False, True
    with pytest.raises(ValueError, match="Physics value differs"):
        inspect_effect(**params)


def test_physics_read_rejects_incomplete_and_unstable_native_objects(physics_settings):
    from copy import copy

    state = physics_settings
    args = {"asset_path": "/Game/LandingGear", "body_name": "Front", "property_name": "use_ccd", "value": True}
    params = _query("physics.set_body_property", args)["args"]["params"]
    state.asset.on_disk = False
    with pytest.raises(ValueError, match="on-disk"):
        inspect_effect(**params)
    state.asset.on_disk = True
    for key, bad in (("status", "property_set_and_saved"), ("asset_path", "/Game/Other.Other"),
                     ("body_count", 1), ("bodies", [])):
        original = state.inventory[key]
        state.inventory[key] = bad
        with pytest.raises(ValueError, match="inventory"):
            inspect_effect(**params)
        state.inventory[key] = original
    replacement = copy(state.front)
    replacement.get_outer = lambda: state.asset
    reads = iter((state.front, replacement))
    state.unreal.find_object = lambda *_: next(reads)
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_effect(**params)


@pytest.mark.parametrize("owner", ["body", "constraint"])
def test_interrupted_physics_edits_use_fresh_saved_values_without_replay(physics_settings, owner, monkeypatch, tmp_path):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile
    from unreal_tools import physics

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = physics_settings
    body = owner == "body"
    operation = f"physics.set_{owner}_property"
    name, field, value = ("Front", "linear_damping", 0.25) if body else ("Joint_0", "parent_dominates", False)
    destination = state.body if body else state.profile
    previous = destination.props[field]
    args = {"asset_path": "/Game/LandingGear", owner + "_name": name, "property_name": field, "value": value}
    session = {"host": "unreal", "port": 42002, "pid": 32, "scene": "/Game/Maps/Test", "ok": True}
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "adjust", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": args}}]}
    args["property_name"] = "unknown"
    assert not prepare_submission(graph)["ready"]
    args["property_name"] = field
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared
    calls = []

    def change(path, target, setting, encoded):
        calls.append((path, target, setting, encoded))
        destination.props[setting] = json.loads(encoded)
        raise ConnectionError("Reply lost after physics save")

    def send(action, context, **kwargs):
        request = action["args"]
        if request["operation"] == operation:
            return getattr(physics, f"set_{owner}_property")(**request["params"])
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    setattr(state.unreal.AIStudioBridgeLibrary, f"set_physics_{owner}_property", change)
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    with pytest.raises(ValueError, match="Physics value differs"):
        inspect_effect(**_query(operation, args)["args"]["params"])
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    for dirty, current, expected in ((False, value, True), (True, value, False), (False, previous, False)):
        state.asset.dirty = dirty
        destination.props[field] = current
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        assert (report["status"] == "postconditions_observed") == expected, report
    destination.props[field] = value
    session["pid"] += 1
    report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
    assert report["status"] == "session_changed" and not report["writes_dispatched"]
    assert calls == [("/Game/LandingGear", name, field, json.dumps(value))]


@pytest.mark.parametrize("owner", ["body", "constraint", "profile"])
def test_physics_property_transient_edits_never_reach_a_persisting_bridge(editor, owner):
    from unreal_tools import physics

    unreal, _ = editor
    writes = []
    operation = f"physics.set_{owner}_property"
    unreal.Name = str
    unreal.AIStudioBridgeLibrary = SimpleNamespace(
        **{f"set_physics_{owner}_property": lambda *args: writes.append(args) or '{"ok":true}'})
    params = {"asset_path": "/Game/Vehicle", owner + "_name": "Wheel", "property_name": "damping", "value": 0.35}
    writer = getattr(physics, f"set_{owner}_property")
    for invalid in (False, 0, "false", None):
        with pytest.raises(ValueError, match="always saves"):
            writer(**params, save=invalid)
        assert validate_dcc_operation_arguments("unreal", operation, {**params, "save": invalid})
    assert writes == []
    assert not validate_dcc_operation_arguments("unreal", operation, params)
    assert json.loads(writer(**params))["ok"]
    assert writes == [("/Game/Vehicle", "Wheel", "damping", "0.35")]


@pytest.fixture
def control_editor(editor, animation_assets):
    return _make_control_editor(editor, animation_assets)


def _make_control_editor(editor, animation_assets):
    import importlib.util
    from pathlib import Path

    unreal, _ = editor
    unreal.RigVMGraph = object
    unreal.Vector2D = lambda x, y: (x, y)
    unreal.RigElementType = SimpleNamespace(BONE="Bone", CONTROL="Control")
    unreal.RigControlType = SimpleNamespace(INTEGER="Integer", FLOAT="Float", SCALE_FLOAT="ScaleFloat")
    unreal.RigControlValueType = SimpleNamespace(INITIAL="Initial")
    source = Path(__file__).resolve().parents[2] / "unreal_tools" / "control_rig.py"
    spec = importlib.util.spec_from_file_location("offline_control_rig", source)
    controls = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(controls)

    rig = animation_assets("ControlRigBlueprint", "HeroRig")
    rig.set_editor_property = lambda *a: pytest.fail("Edited a rig-wide property")
    writes = []
    settings = {"Hand": {"shape_visible": True, "control_type": "Float"},
                "Elbow": {"shape_visible": True, "control_type": "Integer"}}
    keys = [SimpleNamespace(name=name, type="Control") for name in settings]
    keys.append(SimpleNamespace(name="Hand", type="Bone"))
    values = {("Hand", "Initial"): 0.5, ("Hand", "Current"): 0.8, ("Elbow", "Initial"): 1}

    def detached_settings(key):
        fields = settings[key.name].copy()
        return SimpleNamespace(fields=fields, get_editor_property=fields.__getitem__,
                               set_editor_property=fields.__setitem__)

    def apply_settings(key, snapshot, undo):
        assert key.type == "Control" and undo is True
        writes.append((key.name, "settings"))
        settings[key.name] = snapshot.fields.copy()
        return True

    def apply_value(key, encoded, mode, undo):
        assert key.type == "Control" and undo is True
        writes.append((key.name, mode))
        values[key.name, mode] = encoded

    rig.hierarchy = SimpleNamespace(
        get_all_keys=lambda: keys, get_control_settings=detached_settings,
        get_controller=lambda: SimpleNamespace(set_control_settings=apply_settings),
        get_control_value=lambda key, mode: values[key.name, mode], set_control_value=apply_value,
        make_control_value_from_float=float, get_float_from_control_value=float,
        make_control_value_from_int=int, get_int_from_control_value=int,
    )
    unreal.EditorAssetLibrary.save_loaded_asset = lambda asset, _: writes.append(("save", asset)) or True
    rig.get_class = lambda: _named("/Script/ControlRigDeveloper.ControlRigBlueprint")
    rig.hierarchy.get_outermost = rig.get_outermost
    rig.hierarchy.get_path_name = lambda: rig.get_path_name() + ":Hierarchy"
    return SimpleNamespace(unreal=unreal, rig=rig, controls=controls, settings=settings,
                           values=values, writes=writes, keys=keys)


def test_control_edits_use_the_named_control_and_initial_channel_only(editor, animation_assets):
    control_editor = _make_control_editor(editor, animation_assets)
    unreal, rig, controls = control_editor.unreal, control_editor.rig, control_editor.controls
    settings, values, writes = control_editor.settings, control_editor.values, control_editor.writes
    path = "/Game/HeroRig"
    for control, field, value in (("Missing", "shape_visible", False), ("Hand", "shape_visible", 1),
                                  ("Hand", "unknown", 0), ("Hand", "initial_value", True),
                                  ("Elbow", "initial_value", 1.1)):
        failed = json.loads(controls.set_control_property(path, control, field, value))
        assert not failed["ok"] and failed["status"] == "rejected"
    assert writes == []
    assert json.loads(controls.set_control_property(path, "Hand", "shape_visible", False, save=False))["ok"]
    assert settings["Hand"]["shape_visible"] is False and settings["Elbow"]["shape_visible"] is True
    assert writes == [("Hand", "settings")]
    assert json.loads(controls.set_control_default(path, "Hand", 0.25))["ok"]
    assert json.loads(controls.set_control_default(path, "Elbow", 4))["ok"]
    assert values == {("Hand", "Initial"): 0.25, ("Hand", "Current"): 0.8, ("Elbow", "Initial"): 4}
    assert writes[1:] == [("Hand", "Initial"), ("save", rig), ("Elbow", "Initial"), ("save", rig)]
    unreal.EditorAssetLibrary.save_loaded_asset = lambda *args: False
    failed = json.loads(controls.set_control_default(path, "Hand", 0.5))
    assert not failed["ok"] and failed["status"] == "outcome_unknown"
    rig.hierarchy.set_control_value = lambda *args: None
    failed = json.loads(controls.set_control_default(path, "Hand", 0.125, save=False))
    assert not failed["ok"] and "did not retain" in failed["error"]
    assert validate_dcc_operation_arguments("unreal", "control_rig.set_control_default", {
        "rig_path": path, "control_name": "Hand", "value": True,
    })


def test_control_reader_uses_initial_channel_and_exact_single_precision(control_editor):
    state = control_editor
    operation = "control_rig.set_control_default"
    args = {"rig_path": "/Game/HeroRig.HeroRig", "control_name": "Hand", "value": 0.1}
    state.settings["Hand"]["control_type"] = "ScaleFloat"
    state.values["Hand", "Current"] = 0.1
    state.values["Hand", "Initial"] = 0.10000000149011612
    state.rig.hierarchy.get_controller = lambda: pytest.fail("Reader requested an editing controller")
    facts = _read_animation(operation, **args)
    assert facts["value"] == 0.10000000149011612 and facts["control_type"] == "SCALE_FLOAT"
    assert _read_animation("control_rig.set_control_property", property_name="initial_value", **args) == facts
    state.values["Hand", "Initial"] = 0.10000000894069672
    with pytest.raises(ValueError, match="Control value differs"):
        _read_animation(operation, **args)
    state.values["Hand", "Initial"] = 0.0
    with pytest.raises(ValueError, match="underflows"):
        _read_animation(operation, **{**args, "value": 1e-60})
    state.settings["Hand"]["control_type"] = "Transform"
    with pytest.raises(ValueError, match="Unsupported"):
        _read_animation(operation, **args)
    assert not state.writes


def test_control_setting_rejects_wrong_types_and_substituted_measurements(control_editor):
    from unreal_tools.change_inspection import _observation

    state = control_editor
    args = {"rig_path": "/Game/HeroRig", "control_name": "Hand", "property_name": "shape_visible", "value": False}
    state.settings["Hand"]["shape_visible"] = False
    query = _query("control_rig.set_control_property", args)
    params = query["args"]["params"]
    read = inspect_effect(**params)
    assert read["facts"]["value"] is False and _verified(query, read)
    for key, bad in (("value", 0), ("value", True), ("channel", "INITIAL"), ("control", "Elbow"),
                     ("setting", "enabled"), ("hierarchy", "/Game/Other.Other:Hierarchy"),
                     ("hierarchy", state.rig.get_path_name() + ":"),
                     ("saved_package", "/Game/Other"), ("class_name", "Blueprint")):
        assert not _verified(query, _observation(inspect_effect, params, {**read["facts"], key: bad}))
    for bad in ({"field": "_internal"}, {"field": "initial_value"}, {"require_saved": False}):
        assert validate_dcc_operation_arguments("unreal", query["args"]["operation"], {**params, **bad})
        with pytest.raises(ValueError):
            inspect_effect(**{**params, **bad})
    state.settings["Hand"]["shape_visible"] = 0
    with pytest.raises(ValueError, match="Control value differs"):
        inspect_effect(**params)
    assert not state.writes


def test_control_lookup_rejects_ambiguous_foreign_and_unstable_hierarchies(control_editor):
    state = control_editor
    args = {"rig_path": "/Game/HeroRig", "control_name": "Elbow", "value": 1}
    params = _query("control_rig.set_control_default", args)["args"]["params"]
    assert inspect_effect(**params)["facts"]["value"] == 1
    state.keys.append(SimpleNamespace(name="ELBOW", type="Control"))
    with pytest.raises(ValueError, match="found 2"):
        inspect_effect(**params)
    state.keys.pop()
    hierarchy = state.rig.hierarchy
    hierarchy.get_outermost = lambda: _named("/Game/Other")
    with pytest.raises(ValueError, match="Wrong Control Rig hierarchy"):
        inspect_effect(**params)
    hierarchy.get_outermost = state.rig.get_outermost
    state.rig.on_disk = False
    with pytest.raises(ValueError, match="on-disk"):
        inspect_effect(**params)
    state.rig.on_disk = True
    with pytest.raises(ValueError, match="Control value differs"):
        inspect_effect(**{**params, "field": 1.0})
    state.values["Elbow", "Initial"] = None
    with pytest.raises(ValueError, match="unavailable"):
        inspect_effect(**params)
    values = iter((1, 2))
    hierarchy.get_control_value = lambda *_: next(values)
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_effect(**params)
    assert not state.writes


def test_control_rejects_rig_replaced_at_the_same_path(control_editor):
    from copy import copy

    state = control_editor
    rigs = iter((state.rig, copy(state.rig)))
    state.unreal.EditorAssetLibrary.load_asset = lambda _: next(rigs)
    with pytest.raises(ValueError, match="changed during inspection"):
        _read_animation("control_rig.set_control_default", rig_path="/Game/HeroRig", control_name="Hand", value=0.5)
    assert not state.writes


@pytest.mark.parametrize("setting", ["shape_visible", "initial_value"])
def test_lost_control_reply_reconciles_only_the_saved_setting(control_editor, setting, monkeypatch, tmp_path):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    state = control_editor
    session = {"host": "unreal", "port": 42002, "pid": 39, "scene": "/Game/Maps/Studio", "ok": True}
    default = setting == "initial_value"
    operation = "control_rig.set_control_default" if default else "control_rig.set_control_property"
    args = {"rig_path": "/Game/HeroRig", "control_name": "Hand", "value": 0.25 if default else False}
    if not default:
        args["property_name"] = setting
    with pytest.raises(ValueError, match="Control value differs"):
        inspect_effect(**_query(operation, args)["args"]["params"])
    assert not state.writes
    graph = {"dcc_session_ports": {"unreal": 42002}, "host_session_snapshot": dict(session),
             "actions": [{"id": "edit", "type": "execute_dcc",
                          "args": {"host": "unreal", "operation": operation, "params": args}}]}
    prepared = prepare_submission(graph)
    assert prepared["ready"], prepared

    def send(action, context, **kwargs):
        request = action["args"]
        if request["operation"] == operation:
            writer = getattr(state.controls, operation.split(".")[-1])
            assert json.loads(writer(**request["params"]))["ok"]
            raise ConnectionError("Reply lost after save")
        return engine._synchronous_dcc_receipt("unreal", request["operation"], inspect_effect(**request["params"]),
                                               mutating=False, session_port=42002)

    def context():
        return engine.ExecutionContext(approved=True, policy=prepared["policy"], services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})

    def observed():
        report = reconcile(ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        return report["status"] == "postconditions_observed"

    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    ActionExecutionEngine().execute_plan(prepared["graph"], context())
    assert observed()
    session["pid"] += 1
    assert not observed()
    session["pid"] -= 1
    state.rig.dirty = True
    assert not observed()
    state.rig.dirty = False
    if default:
        state.values["Hand", "Initial"] = 0.5
        state.values["Hand", "Current"] = 0.25
    else:
        state.settings["Hand"][setting] = True
        state.settings["Elbow"][setting] = False
    assert not observed()
    assert state.writes == [("Hand", "Initial" if default else "settings"), ("save", state.rig)]


def test_rename_rejects_occupied_unconfirmed_or_redirected_paths_without_dispatch(editor, monkeypatch):
    from unreal_tools.assets import rename_asset

    unreal, original = editor
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    data = SimpleNamespace(package_name="/Game/Character", asset_name="Character",
                           is_valid=lambda: True, is_redirector=lambda: False, get_asset=lambda: original)
    monkeypatch.setattr(registry, "get_asset_by_object_path", lambda *args: data)
    moves = []
    library = unreal.EditorAssetLibrary
    library.rename_asset = lambda *args: moves.append(args) or True
    source = "/Game/Character"
    for occupied in (True, None):
        library.does_asset_exist = lambda path: occupied
        assert not json.loads(rename_asset(source, new_name="Rival"))["ok"]
        assert not json.loads(rename_asset(source, new_name="Rival", dry_run=True))["ok"]
    with pytest.raises(ValueError, match="same package"):
        rename_asset(source, new_name="CHARACTER")
    library.does_asset_exist = lambda path: False
    data.is_redirector = lambda: True
    assert not json.loads(rename_asset(source, new_name="Rival"))["ok"]
    data.is_redirector = lambda: False
    assert json.loads(rename_asset(source, new_name="Rival", dry_run=True))["ok"]
    assert not moves
    # A success flag plus a newly occupied path is insufficient when the
    # original object is still at its prior path.
    library.does_asset_exist = lambda path: bool(moves)
    result = json.loads(rename_asset(source, new_name="Rival"))
    assert not result["ok"] and result["status"] == "outcome_unknown"
    assert moves == [(source, "/Game/Rival")]


@pytest.fixture
def actor_deletion(editor, monkeypatch):
    from unreal_tools import level

    unreal, _ = editor
    monkeypatch.setattr(level, "resolve_actor", lambda *a, **k: pytest.fail("Used ranked discovery for deletion"))
    world = _named("/Game/Islands.Islands")

    def actor(name, label):
        item = _named(world.get_path_name() + ":PersistentLevel." + name)
        item.get_name = lambda: name
        item.get_actor_label = lambda: label
        item.get_editor_property = lambda prop: SimpleNamespace(export_text=lambda: name + "_guid")
        return item

    target = actor("Tree_89", "Old tree")
    other = actor("Tree_891", "Old tree near village")
    state = SimpleNamespace(actors=[target, other], calls=[], world=world, playing=False)

    def destroy(item):
        state.calls.append(item)
        state.actors.remove(item)
        return True

    state.destroy = destroy
    state.inventory = lambda: list(state.actors)
    unreal.UnrealEditorSubsystem = SimpleNamespace(get_editor_world=lambda: state.world)
    unreal.LevelEditorSubsystem = SimpleNamespace(is_in_play_in_editor=lambda: state.playing)
    unreal.EditorActorSubsystem = SimpleNamespace(get_all_level_actors=lambda: state.inventory(),
                                                 destroy_actor=lambda item: state.destroy(item))
    unreal.get_editor_subsystem = lambda subsystem: subsystem
    return state, target, other, level.delete_actor


@pytest.mark.parametrize("selector", ["name", "label", "path"])
def test_actor_delete_uses_exact_live_target_and_preserves_similar_names(actor_deletion, selector):
    state, target, other, delete = actor_deletion
    name = {"name": target.get_name(), "label": target.get_actor_label(), "path": target.get_path_name()}[selector]
    preview = json.loads(delete(name, dry_run=True))
    assert preview["ok"] and not preview["deleted"] and not state.calls
    result = json.loads(delete(name))
    assert result["ok"] and result["deleted"] and result["actor_path"] == target.get_path_name()
    assert state.calls == [target] and state.actors == [other]


def test_actor_delete_rejects_fuzzy_selected_ambiguous_and_changed_matches(actor_deletion):
    state, target, other, delete = actor_deletion
    for query in ("selected", "it", "Tree_8", "old", "missing"):
        assert not json.loads(delete(query))["ok"]
    other.get_actor_label = target.get_name
    assert not json.loads(delete(target.get_name()))["ok"]
    state.playing = True
    assert not json.loads(delete(target.get_path_name()))["ok"]
    state.playing = False
    snapshots = iter(([target, other], [other]))
    state.inventory = lambda: next(snapshots)
    assert not json.loads(delete(target.get_path_name()))["ok"]
    assert not state.calls


def test_actor_delete_does_not_accept_a_noop_or_removal_of_another_actor(actor_deletion):
    state, target, other, delete = actor_deletion
    for remaining in ([target, other], [target], []):
        def unexpected(item):
            state.actors = remaining
            return True

        state.actors = [target, other]
        state.destroy = unexpected
        result = json.loads(delete(target.get_path_name()))
        assert not result["ok"] and result["status"] == "outcome_unknown"
