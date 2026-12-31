"""Physical GLB evidence and whole-generation recovery for character mesh authoring."""
import json
from pathlib import Path
import struct

import pytest

from tech_connector.game_engine.assets import editor_python_api as editor
from tech_connector.game_engine.assets.mesh_lod_readback import inspect_glb
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.project_edit import publication
from tech_connector.tests.test_asset_batch_recovery import dispatch
from tech_connector.tests.test_native_development_context_and_lods import mesh
from tech_connector.tests.test_sequence_import_recovery import project, review

CONFIGURE = "configure_character_distance_lods"
GENERATE = "generate_mesh_lod_geometry"


def geometry(n, defect=""):
    data = bytearray()
    views, accessors = [], []

    def store(shape, component, fmt, values):
        offset = len(data)
        for value in values:
            data.extend(struct.pack(fmt, *value))
        views.append(dict(buffer=0, byteOffset=offset, byteLength=len(data) - offset))
        accessors.append(dict(bufferView=len(views) - 1, type=shape, componentType=component, count=len(values)))
        return len(accessors) - 1

    x = float("nan") if defect == "nan" else 1.0
    attrs = {
        "POSITION": store("VEC3", 5126, "<3f", [(0, 0, 0), (x, 0, 0), (0, 1, 0)]),
        "JOINTS_0": store("VEC4", 5121, "<4B", [(int(defect == "palette"), 0, 0, 0)] * 3),
        "WEIGHTS_0": store("VEC4", 5126, "<4f", [(2 if defect == "oversized" else int(defect != "empty"), 0, 0, 0)] * 3),
    }
    indices = store("SCALAR", 5125, "<I", [(0,), (1,), (3 if defect == "range" else 2,)] * n)
    doc = dict(asset={"version": "2.0"}, scene=0, scenes=[dict(nodes=[0, 1])],
               nodes=[dict(mesh=0, skin=0), dict(name="peer" if defect == "rig" else "root")],
               meshes=[dict(primitives=[dict(attributes=attrs, indices=indices)])],
               skins=[dict(joints=[1])], buffers=[dict(byteLength=len(data))],
               bufferViews=views, accessors=accessors)
    if defect == "bind":
        doc["skins"][0]["inverseBindMatrices"] = 999
    if defect == "secondary":
        attrs["WEIGHTS_1"] = attrs["WEIGHTS_0"]
    if defect == "disconnected":
        doc["scenes"][0]["nodes"] = [0]
    if defect == "normalize":
        accessors[2]["normalized"] = True
    if defect == "external":
        doc["buffers"][0]["uri"] = "other.bin"
    if defect == "short":
        views[0]["byteLength"] = 8
    if defect == "cycle":
        doc["nodes"][1]["children"] = [0]
    if defect == "unbound":
        del doc["nodes"][0]["skin"]
    if defect in {"animated", "reversed"}:
        times = store("SCALAR", 5126, "<f", [(0,), (-1 if defect == "reversed" else 1,)])
        frames = store("VEC3", 5126, "<3f", [(0, 0, 0), (0, 1, 0)])
        doc["buffers"][0]["byteLength"] = len(data)
        doc["animations"] = [dict(channels=[dict(sampler=0, target=dict(node=1, path="translation"))],
                                  samplers=[dict(input=times, output=frames)])]
    header = json.dumps(doc).encode()
    header += b" " * (-len(header) % 4)
    start = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(header) + len(data), len(header), b"JSON")
    return start + header + struct.pack("<I4s", len(data), b"BIN\0") + data


def export(request, *, defect="", **options):
    rows = []
    for level in request.levels:
        path = Path(request.output_dir) / (level.name + ".glb")
        size = max(1, round(32 * level.triangle_ratio))
        path.write_bytes(geometry(size, defect) if defect != "text" else b"unverified")
        rows.append(dict(name=level.name, output_path=str(path), output_triangles=size + int(defect == "count"),
                         triangle_ratio=level.triangle_ratio, skinning_preserved=True))
    return {"levels": rows, "backend": "offline"}


def params(api, method):
    source = api.project_root.parent / "character.fbx"
    source.write_bytes(b"immutable source")
    args = dict(asset_id=mesh(api), source_path=str(source))
    if method == CONFIGURE:
        args.update(lod_count=2, screen_sizes=[1.0, 0.4])
    return args


@pytest.mark.parametrize("method", [CONFIGURE, GENERATE])
@pytest.mark.parametrize("lost", [False, True])
def test_mesh_submission_reads_the_saved_generation(project, monkeypatch, method, lost):
    args = params(project, method)
    approved = review(project, method, args)
    assert approved["ready"], approved
    assert "state:garden.reimport.v1" in approved["readers"]["create"]
    submit = engine._handle_execute_dcc
    calls = []

    def run(action, context, **options):
        calls.append(action["id"])
        result = submit(action, context, **options)
        if lost:
            raise ConnectionError("Reply was lost")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", run)
    monkeypatch.setattr(editor, "generate_character_mesh_lods", export)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost), result.get("error")
    assert recover() == "postconditions_observed"
    saved = project.inspect_character_distance_lods(args["asset_id"])
    assert saved["independent_geometry_verified"]
    assert saved["lod_count"] == (2 if method == CONFIGURE else 4)
    path = project.project_root / saved["lods"][0]["path"]
    assert inspect_glb(path) == (32, ["root"])
    peer = path.with_suffix(".other")
    peer.write_bytes(path.read_bytes())
    peer.replace(path)
    assert recover() != "postconditions_observed"
    assert len(calls) == 1


@pytest.mark.parametrize("defect", ["count", "nan", "palette", "empty", "range", "cycle", "short", "text",
                                    "rig", "external", "unbound", "disconnected", "normalize", "oversized", "secondary", "bind"])
def test_worker_success_cannot_override_invalid_geometry(project, monkeypatch, defect):
    args = params(project, CONFIGURE)
    original = project.database.asset(args["asset_id"])
    payload = original.source_path.read_bytes()
    monkeypatch.setattr(editor, "generate_character_mesh_lods", lambda request, **kw: export(request, defect=defect))
    with pytest.raises(ValueError):
        project.configure_character_distance_lods(**args)
    assert project.database.asset(args["asset_id"]) == original
    assert original.source_path.read_bytes() == payload
    assert not (project.project_root / "Derived").exists()


@pytest.mark.parametrize("position", range(1, 7))
def test_interrupted_exchange_restores_all_owned_files(project, monkeypatch, position):
    args = params(project, CONFIGURE)
    record = project.database.asset(args["asset_id"])
    original = record.source_path.read_bytes()
    moves = []
    move = publication._publish_if_vacant

    def interrupt(source, destination):
        move(source, destination)
        moves.append(destination)
        if len(moves) == position:
            raise OSError("lost move acknowledgement")

    monkeypatch.setattr(editor, "generate_character_mesh_lods", export)
    monkeypatch.setattr(publication, "_publish_if_vacant", interrupt)
    with pytest.raises(RuntimeError):
        project.configure_character_distance_lods(**args)
    assert len(moves) >= position
    assert project.database.asset(args["asset_id"]) == record
    assert record.source_path.read_bytes() == original
    assert not list((project.project_root / "Derived").rglob("*.glb"))
    assert not project.database.pending_imports()


@pytest.mark.parametrize("change", ["source", "rig", "mesh"])
def test_stale_approval_never_runs_the_exporter(project, monkeypatch, change):
    args = params(project, GENERATE)
    approved = review(project, GENERATE, args)
    assert approved["ready"]
    key = args["asset_id"]
    if change == "source":
        Path(args["source_path"]).write_bytes(b"replacement")
    else:
        if change == "rig":
            key = project.properties(key)["skeleton_id"]
        project.set_properties(key, {"note": "newer edit"})
    calls = []
    monkeypatch.setattr(editor, "generate_character_mesh_lods", lambda *a, **kw: calls.append(a))
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"]
    assert not calls and recover() != "postconditions_observed"
    if change != "source":
        assert project.properties(key)["note"] == "newer edit"



def test_repeated_full_resolution_mesh_cannot_pass_a_distance_review(project, monkeypatch):
    args = params(project, CONFIGURE)
    approved = review(project, CONFIGURE, args)
    assert approved["ready"]
    key = args["asset_id"]
    original = project.database.asset(key)
    calls = []

    def duplicate(request, **options):
        calls.append(request)
        result = export(request)
        for row in result["levels"]:
            Path(row["output_path"]).write_bytes(geometry(32))
            row["output_triangles"] = 32
        return result

    monkeypatch.setattr(editor, "generate_character_mesh_lods", duplicate)
    result, recover = dispatch(project, approved)
    assert calls and not result["acceptance"]["verified"]
    assert recover() != "postconditions_observed"
    assert project.database.asset(key) == original
    assert not (project.project_root / "Derived").exists()


@pytest.mark.parametrize("mode", ["animated", "reversed", "missing"])
def test_requested_animation_needs_a_sampled_joint_track(project, monkeypatch, mode):
    args = dict(params(project, GENERATE), include_animation=True)
    approved = review(project, GENERATE, args)
    assert approved["ready"]
    monkeypatch.setattr(editor, "generate_character_mesh_lods", lambda r, **kw: export(r, defect=mode))
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (mode == "animated")
    assert (recover() == "postconditions_observed") == (mode == "animated")


@pytest.mark.parametrize("member", ["buffers", "images"])
@pytest.mark.parametrize("suffix", [".gltf", ".glb"])
def test_linked_gltf_input_changes_before_execution(project, monkeypatch, member, suffix):
    args = params(project, CONFIGURE)
    source = Path(args["source_path"]).with_suffix(suffix)
    linked = source.parent / "referenced file.bin"
    linked.write_bytes(b"immutable reviewed input")
    header = json.dumps({member: [{"uri": "referenced%20file.bin"}]}).encode()
    if suffix == ".glb":
        header += b" " * (-len(header) % 4)
        header = struct.pack("<4sIII4s", b"glTF", 2, len(header) + 20, len(header), b"JSON") + header
    source.write_bytes(header)
    args["source_path"] = str(source)
    approved = review(project, CONFIGURE, args)
    assert approved["ready"]
    linked.write_bytes(b"replacement")
    calls = []
    monkeypatch.setattr(editor, "generate_character_mesh_lods", lambda *a, **kw: calls.append(a))
    result, recover = dispatch(project, approved)
    assert not calls and not result["acceptance"]["verified"]
    assert recover() != "postconditions_observed"


@pytest.mark.parametrize("location", ["stage", "output"])
def test_interrupted_folder_requires_new_review(project, location):
    from tech_connector.game_engine.assets.mesh_lod_publication import LodPlan

    args = params(project, CONFIGURE)
    plan = LodPlan(project.project_root, args, CONFIGURE)
    plan.require_vacant()
    path = getattr(plan, location)
    path.mkdir(parents=True)
    with pytest.raises(OSError, match="interrupted"):
        plan.read()
    with pytest.raises(ValueError, match="fresh review"):
        plan.require_vacant()
    LodPlan(project.project_root, args, CONFIGURE).require_vacant()
    assert path.is_dir()


def test_inputs_must_remain_unchanged_during_mesh_readback(project, monkeypatch):
    from tech_connector.game_engine.assets import mesh_lod_publication as publication_service

    args = params(project, CONFIGURE)
    approved = review(project, CONFIGURE, args)
    monkeypatch.setattr(editor, "generate_character_mesh_lods", export)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"]
    observe = publication_service._observe

    def compete(*a, **kw):
        result = observe(*a, **kw)
        Path(args["source_path"]).write_bytes(b"new mesh")
        return result

    monkeypatch.setattr(publication_service, "_observe", compete)
    assert recover() != "postconditions_observed"
    other = project.create_skeleton("Other", bones=[{"name": "different", "parent": ""}])
    project.set_properties(args["asset_id"], {"skeleton_id": other.asset_id})
    assert not project.inspect_character_distance_lods(args["asset_id"])["independent_geometry_verified"]


@pytest.mark.parametrize("alter", ["unchanged", "identical_replacement", "missing", "modified"])
def test_native_redo_requires_the_published_geometry(project, monkeypatch, alter):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

    args = params(project, CONFIGURE)
    key = args["asset_id"]
    monkeypatch.setattr(editor, "generate_character_mesh_lods", export)
    result = execute_native_editor_operation(str(project.project_root), project.database, "native." + CONFIGURE, args)
    journal = NativeEditorUndoJournal(project.project_root, project.database)
    path = project.project_root / project.properties(key)["lod_artifacts"][0]["path"]
    assert journal.undo(result["undo_token"])["verified"]
    assert path.is_file() and not project.properties(key).get("lod_artifacts")
    if alter == "unchanged":
        assert journal.redo(result["undo_token"])["verified"]
        assert project.inspect_character_distance_lods(key)["independent_geometry_verified"]
        return
    if alter == "missing":
        path.unlink()
    else:
        other = path.with_suffix(".other")
        other.write_bytes(path.read_bytes() if alter == "identical_replacement" else b"peer edit")
        other.replace(path)
    with pytest.raises(RuntimeError, match="retained mesh outputs"):
        journal.redo(result["undo_token"])
    assert not project.properties(key).get("lod_artifacts")


def test_ignored_triangle_target_fails_even_when_each_file_is_smaller(project, monkeypatch):
    args = params(project, CONFIGURE)
    approved = review(project, CONFIGURE, args)
    assert approved["ready"]

    def under_reduced(request, **kw):
        result = export(request)
        row = result["levels"][1]
        Path(row["output_path"]).write_bytes(geometry(31))
        row["output_triangles"] = 31
        return result

    monkeypatch.setattr(editor, "generate_character_mesh_lods", under_reduced)
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert not project.properties(args["asset_id"]).get("lod_artifacts")
