"""End-to-end recovery of single and multi-document Garden authoring."""
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets import asset_batch_readback as batches
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.project_edit import publication
from tech_connector.services.submission_recovery import prepare_submission, reconcile

FACE = "create_facs_facial_rig"
POSE = "create_pose_space_deformer"
MATERIALS = "create_character_surface_materials"


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    return open_editor_api(tmp_path / "project")


def plan(api, method=MATERIALS, **options):
    params = {"name": "Hero", "folder": "Assets/Created", **options}
    if method == POSE:
        params["correctives"] = [{"corrective_id": "jaw_open", "target_id": "jaw_shape",
                                  "center": {"jaw": 0.5}, "radius": 0.25}]
    return {"host_session_snapshot": {"host": "tech_connector", "project_dir": str(api.project_root)},
            "actions": [{"id": "create", "type": "execute_dcc",
                         "args": {"host": "tech_connector", "operation": "editor." + method, "params": params}}]}


def prepare(api, method=MATERIALS, **options):
    reviewed = prepare_submission(plan(api, method, **options), project_root=str(api.project_root))
    assert reviewed["ready"], reviewed
    assert "state:garden.creation.v1" in reviewed["readers"]["create"]
    return reviewed


def dispatch(api, reviewed):
    def context():
        return engine.ExecutionContext(project_root=str(api.project_root), approved=True, policy=reviewed["policy"])

    result = engine.ActionExecutionEngine().execute_plan(reviewed["graph"], context())

    def recover():
        report = reconcile(engine.ActionExecutionEngine(), reviewed["graph"], context(), reviewed["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        return report["status"]

    return result, recover


@pytest.mark.parametrize("method", [MATERIALS, FACE, POSE])
@pytest.mark.parametrize("lost_ack", [False, True])
def test_complete_creation_can_be_reinspected_without_repeating_the_writer(project, monkeypatch, method, lost_ack):
    approved = prepare(project, method)
    execute = engine._handle_execute_dcc
    calls = []

    def interrupt(action, context, **options):
        calls.append(action["id"])
        value = execute(action, context, **options)
        if lost_ack:
            raise ConnectionError("Reply lost after registration.")
        return value

    monkeypatch.setattr(engine, "_handle_execute_dcc", interrupt)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost_ack), (result.get("error"), result.get("action_statuses"))
    records = project.database.list_assets()
    assert len(records) == (14 if method == MATERIALS else 1), result.get("error")
    assert recover() == "postconditions_observed"
    if method == MATERIALS:
        assert {r.metadata["character_surface"] for r in records} == {
            "skin", "eye_sclera", "eye_iris", "eye_cornea", "tearline", "eye_occlusion", "eye_caruncle",
            "teeth", "tongue", "gums", "saliva", "hair", "eyelashes", "eyebrows"}
        assert all(r.metadata["quality"] == "cinematic" and r.revision == 1 for r in records)
    path = records[-1].source_path
    path.write_bytes(b"concurrent edit")
    assert recover() != "postconditions_observed"
    assert path.read_bytes() == b"concurrent edit"
    assert calls == ["create"]


def destinations(api, method=MATERIALS):
    return batches.Review(api.project_root, method, plan(api, method)["actions"][0]["args"]["params"]).documents


@pytest.mark.parametrize("kind", ["source", "sidecar", "registry", "after_review"])
def test_occupied_last_destination_blocks_the_entire_set(project, kind):
    last = list(destinations(project))[-1]
    approved = prepare(project) if kind == "after_review" else None
    last.parent.mkdir(parents=True, exist_ok=True)
    path = batches.asset_metadata_path(last) if kind == "sidecar" else last
    path.write_bytes(b"existing artist data")
    if kind == "registry":
        old = project.database.register_asset(last, "tc.material")
        last.unlink()
        batches.asset_metadata_path(last).unlink()
    if approved:
        result, recover = dispatch(project, approved)
        assert not result["acceptance"]["verified"]
    else:
        assert not prepare_submission(plan(project), project_root=str(project.project_root))["ready"]
    if kind == "registry":
        assert project.database.asset(old.asset_id) == old and not list(last.parent.iterdir())
    else:
        assert path.read_bytes() == b"existing artist data" and list(last.parent.iterdir()) == [path]
        assert not project.database.asset_ids()


@pytest.mark.parametrize("phase", ["partial", "late_source", "late_sidecar", "replacement"])
def test_competing_writes_and_partial_publication_cannot_be_replayed(project, phase, monkeypatch):
    approved = prepare(project)
    targets = list(destinations(project))
    writer = publication.write_reviewed_file
    written = []

    def race(path, before, after):
        if len(written) == 7 and phase == "partial":
            raise ConnectionError("Interrupted after a subset of files")
        if path == targets[3] and phase == "late_source":
            path.write_bytes(b"another source")
        if path == batches.asset_metadata_path(targets[4]) and phase == "late_sidecar":
            path.write_bytes(b"another sidecar")
        writer(path, before, after)
        written.append(path)
        if phase == "replacement" and path == targets[-1]:
            targets[0].write_bytes(b"another author")

    monkeypatch.setattr(publication, "write_reviewed_file", race)
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"]
    assert written and not project.database.asset_ids()
    snapshot = {p: p.read_bytes() for p in targets[0].parent.iterdir()}
    assert recover() != "postconditions_observed"
    assert {p: p.read_bytes() for p in targets[0].parent.iterdir()} == snapshot
    if phase == "partial":
        assert len(written) == 7
    elif phase == "replacement":
        assert targets[0].read_bytes() == b"another author"
    elif phase == "late_source":
        assert targets[3].read_bytes() == b"another source"
    else:
        assert batches.asset_metadata_path(targets[4]).read_bytes() == b"another sidecar"


@pytest.mark.parametrize("change", ["sidecar", "role", "dependency", "revision", "missing", "alternate"])
def test_every_output_and_binding_is_required(project, change):
    approved = prepare(project, quality="mobile")
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"]
    records = project.database.list_assets()
    record = records[-1]
    path = record.source_path
    assert record.metadata["quality"] == "mobile" and recover() == "postconditions_observed"
    if change == "role":
        project.database.register_asset(path, "tc.material", metadata={**record.metadata, "character_surface": "fake"})
    elif change == "sidecar":
        batches.asset_metadata_path(path).write_bytes(b"{}")
    elif change == "revision":
        data = path.read_bytes()
        path.write_bytes(data + b" ")
        project.database.register_asset(path, "tc.material", metadata=record.metadata)
        path.write_bytes(data)
        project.database.register_asset(path, "tc.material", metadata=record.metadata)
    elif change == "dependency":
        project.database.set_dependencies(record.asset_id, [(records[0].asset_id, "not_requested")])
    elif change == "missing":
        path.unlink()
    elif change == "alternate":
        different = json.loads(records[0].source_path.read_bytes())
        different["name"] = json.loads(path.read_bytes())["name"]
        path.write_text(json.dumps(different))
        project.database.register_asset(path, "tc.material", metadata=record.metadata)
    assert recover() != "postconditions_observed"


@pytest.mark.parametrize("source_type", ["tc.skeleton", "tc.skeletal_mesh"])
@pytest.mark.parametrize("event", ["lost_reply", "input_changed", "missing_edge", "replaced_input"])
def test_control_rig_tracks_the_selected_source_and_exact_skeleton(project, source_type, event, monkeypatch):
    skeleton = project.create_asset("tc.skeleton", "Biped")
    source = (project.create_asset(source_type, "Body", properties={"skeleton_id": skeleton.asset_id})
              if source_type != "tc.skeleton" else skeleton)
    approved = prepare(project, "create_control_rig_from_asset", source_asset_id=source.asset_id)
    execute = engine._handle_execute_dcc
    calls = []

    def interrupt(action, context, **options):
        calls.append(action["id"])
        execute(action, context, **options)
        raise ConnectionError("Closed after dispatch")

    if event == "lost_reply":
        monkeypatch.setattr(engine, "_handle_execute_dcc", interrupt)
    if event == "input_changed":
        Path(source.destination_path).write_bytes(b"changed during review")
    result, recover = dispatch(project, approved)
    rig = [r for r in project.database.list_assets() if r.asset_type == "tc.control_rig"]
    if event == "input_changed":
        assert not result["acceptance"]["verified"] and not rig
        return
    assert len(rig) == 1, (result.get("error"), result.get("action_statuses"))
    assert project.database.dependency_edges(rig[0].asset_id) == ((skeleton.asset_id, "skeleton"),)
    assert recover() == "postconditions_observed"
    if event == "lost_reply":
        assert calls == ["create"] and not result["acceptance"]["verified"]
    else:
        assert result["acceptance"]["verified"]
        if event == "missing_edge":
            project.database.set_dependencies(rig[0].asset_id, [])
        else:
            source_path = Path(skeleton.destination_path)
            source_path.write_bytes(b"new skeleton")
        assert recover() != "postconditions_observed"


def test_no_receipt_can_stand_in_for_the_batch(project, monkeypatch):
    approved = prepare(project)
    monkeypatch.setattr(type(project), MATERIALS, lambda *a, **k: {"materials": {}, "verified": True})
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"]
    assert recover() != "postconditions_observed"
    assert not project.database.list_assets()


def test_unreviewed_rig_links_require_separate_inspection(project):
    assert not prepare_submission(plan(project, FACE, rig_definition_asset_id="external"),
                                  project_root=str(project.project_root))["ready"]


def test_inventory_queries_are_read_only_and_reserve_room_for_numeric_suffixes(project, monkeypatch):
    from tech_connector.services import engine_editor_operation_service as service

    root = project.project_root
    owner = project.create_asset("tc.material", "X" * 80)
    ids = project.database.asset_ids()
    check = service.call_game_project_name_availability(project_root=root, project_name="X" * 80)
    assert not check["available"]
    alternative = service.call_available_game_project_name(project_root=root, requested="X" * 80)
    assert alternative == "X" * 79 + "2"
    review = service.call_plan_bulk_asset_operation(project_root=root, operation="rename", asset_ids=list(ids),
                                                    options={"prefix": "New_"})
    assert review["operation"] == "rename" and project.database.asset_ids() == ids
    assert Path(owner.destination_path).is_file()
    ocean = service.call_create_ocean_surface(project_root=root, wave_count=5)
    assert len(ocean["waves"]) == 5


def test_same_folder_and_name_can_only_be_reserved_once(project):
    graph = plan(project)
    graph["actions"].append({**plan(project)["actions"][0], "id": "second"})
    reviewed = prepare_submission(graph, project_root=str(project.project_root))
    assert not reviewed["ready"] and not project.database.asset_ids()


def test_direct_native_call_identifies_each_returned_surface(project, monkeypatch):
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        execute_native_editor_operation, NativeRollbackIncomplete,
    )

    method = getattr(type(project), MATERIALS)

    def swapped(self, **params):
        result = method(self, **params)
        items = result["materials"]
        items["skin"], items["teeth"] = items["teeth"], items["skin"]
        return result

    monkeypatch.setattr(type(project), MATERIALS, swapped)
    with pytest.raises(NativeRollbackIncomplete, match="returned asset references"):
        execute_native_editor_operation(str(project.project_root), project.database,
                                        "native." + MATERIALS, {"name": "Character"})
    assert len(project.database.asset_ids()) == 14


def test_racing_generic_create_does_not_install_our_metadata_on_a_foreign_file(project, monkeypatch):
    writer = publication.write_reviewed_file
    other = []

    def race(path, before, after):
        if not str(path).endswith(".tcmeta"):
            path.write_bytes(b"original author")
            other.append(path)
        writer(path, before, after)

    monkeypatch.setattr(publication, "write_reviewed_file", race)
    with pytest.raises(FileExistsError):
        project.create_asset("tc.material", "Skin")
    assert other[0].read_bytes() == b"original author"
    assert not batches.asset_metadata_path(other[0]).exists()
    assert not project.database.asset_ids()


def test_generic_creator_never_adopts_an_orphan_sidecar(project):
    a = project.create_asset("tc.material", "Late")
    path = Path(a.destination_path)
    meta = batches.asset_metadata_path(path)
    prior = meta.read_bytes()
    project.database.unregister_asset(a.asset_id)
    path.unlink()
    with pytest.raises(FileExistsError):
        project.create_asset("tc.material", "Late")
    assert not path.exists() and meta.read_bytes() == prior
    assert not project.database.asset_ids()


def test_competing_creation_during_first_read_is_detected(project, monkeypatch):
    from tech_connector.services import state_inspection as inspection

    approved = prepare(project)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"]
    original = inspection.inspect_project_output
    paths = list(destinations(project))
    touched = []

    def replaced(root, target, **options):
        measured = original(root, target, **options)
        if Path(target) == paths[-1]:
            paths[0].write_bytes(b"new work")
            touched.append(target)
        return measured

    monkeypatch.setattr(inspection, "inspect_project_output", replaced)
    assert recover() != "postconditions_observed" and touched
    assert paths[0].read_bytes() == b"new work"


def _skeleton(project):
    return project.create_asset("tc.skeleton", "Actor", properties={"bones": [
        {"name": "hand", "parent_id": "elbow", "reference_translation": [12, 1, 0]},
        {"name": "upper arm", "id": "elbow", "parent": "spine"},
        {"name": "root"},
        {"name": "spine", "parent_id": "root"},
    ]}).asset_id


def _setup_creation(project, method):
    if method == batches.PROTOTYPE:
        return {"template": "stamina_character", "parameters": {"sprint_action": "SprintHold"}}
    skeleton = _skeleton(project)
    if method == batches.FK_RIG:
        mesh = project.create_asset("tc.skeletal_mesh", "Body", properties={"skeleton_id": skeleton})
        return {"source_asset_id": mesh.asset_id, "include_root": False}
    rig_params = {"skeleton_id": skeleton, "retarget_root": "spine",
                  "chains": [{"name": "Reach", "start_bone": "spine", "end_bone": "hand", "solver": "full_body"}]}
    if method == batches.IK_RIG:
        return rig_params
    rigs = {f"{role}_ik_rig_id": project.create_verified_ik_rig(role, **rig_params)["asset_id"]
            for role in ("source", "target")}
    template = project.create_ik_retargeter("Original", **rigs)
    project.set_properties(template.asset_id, {"profiles": {"run": {"scale": 0.75}}})
    return {"template_asset_id": template.asset_id, **rigs}


@pytest.mark.parametrize("method", [batches.PROTOTYPE, batches.FK_RIG, batches.IK_RIG, batches.RETARGET])
@pytest.mark.parametrize("event", ["lost_reply", "after", "conflict", "wrong_content"])
def test_complete_graph_is_the_first_and_only_revision(project, method, event, monkeypatch):
    params = _setup_creation(project, method)
    review = prepare(project, method, **params)
    originals = {r.asset_id for r in project.database.list_assets()}
    calls = []
    execute = engine._handle_execute_dcc
    write = publication.write_reviewed_file

    def intercept(action, context, **options):
        if action["type"] == "query_dcc":
            return execute(action, context, **options)
        calls.append(action["id"])
        response = execute(action, context, **options)
        if event == "lost_reply":
            raise ConnectionError("Exit before the response")
        return response

    def conflict(path, before, after):
        if event == "conflict":
            path.write_bytes(b"artist")
        return write(path, before, after)

    def changed_request(self, *args, **kwargs):
        kwargs.update({"name": "Other"})
        return original(self, *args, **kwargs)

    monkeypatch.setattr(engine, "_handle_execute_dcc", intercept)
    monkeypatch.setattr(publication, "write_reviewed_file", conflict)
    if event == "wrong_content":
        original = getattr(type(project), method)
        monkeypatch.setattr(type(project), method, changed_request)
    result, recover = dispatch(project, review)
    created = [r for r in project.database.list_assets() if r.asset_id not in originals]
    if event in {"conflict", "wrong_content"}:
        assert not created and not result["acceptance"]["verified"]
        assert recover() != "postconditions_observed"
        if event == "conflict":
            paths = list((project.project_root / "Assets/Created").glob("*"))
            assert len(paths) == 1 and paths[0].read_bytes() == b"artist"
        return
    assert len(created) == 1, (result.get("error"), result["action_statuses"])
    record = created[0]
    assert record.revision == 1 and json.loads(record.source_path.read_bytes())["name"] == "Hero"
    props = json.loads(record.source_path.read_bytes())["properties"]
    if method == batches.FK_RIG:
        assert [(row["id"], row["parent_id"]) for row in props["controls"]] == [
            ("FK_spine", ""), ("FK_upper_arm", "FK_spine"), ("FK_hand", "FK_upper_arm")]
        assert props["controls"][-1]["default_value"]["translation"] == [12, 1, 0]
        assert [node["id"] for node in props["graph"]["nodes"]] == [
            "OutputPose", "FK_spine", "FK_upper_arm", "FK_hand"]
    elif method == batches.IK_RIG:
        assert props["chains"] == params["chains"] and props["retarget_root"] == "spine"
    elif method == batches.RETARGET:
        assert props["profiles"] == {"run": {"scale": 0.75}}
        assert props["chain_mapping"][0]["target"] == "Reach"
        assert set(project.database.dependency_edges(record.asset_id)) == {
            (params[role + "_ik_rig_id"], role + "_ik_rig") for role in ("source", "target")}
    else:
        assert props["event_graph"]["nodes"][0]["parameters"] == {"axis": "SprintHold"}
        assert len(props["variables"]) == 2 and props["components"][1]["type"] == "stamina"
    assert result["acceptance"]["verified"] == (event == "after"), result.get("error")
    assert recover() == "postconditions_observed" and calls == ["create"]
    record.source_path.write_bytes(b"new edit")
    assert recover() != "postconditions_observed" and calls == ["create"]
    assert record.source_path.read_bytes() == b"new edit"


@pytest.mark.parametrize("method", [batches.FK_RIG, batches.IK_RIG, batches.RETARGET])
def test_rig_creation_checks_deep_inputs_even_after_registration(project, method):
    approved = prepare(project, method, **_setup_creation(project, method))
    _, recover = dispatch(project, approved)
    assert recover() == "postconditions_observed"
    skeleton = next(record for record in project.database.list_assets() if record.asset_type == "tc.skeleton")
    skeleton.source_path.write_bytes(b"another user replaced the skeleton")
    assert recover() != "postconditions_observed"


@pytest.mark.parametrize("bones", [
    [{"name": "A", "parent": "B"}, {"name": "B", "parent": "A"}],
    [{"name": "A", "parent_id": "gone"}],
    [{"name": "hand l"}, {"name": "hand_l"}],
    [{"name": "A", "id": "B"}, {"name": "B"}],
    [{"name": "A"}, {"name": "B"}, {"name": "H", "parent": "A", "parent_id": "B"}],
])
def test_ambiguous_bones_cannot_leave_a_partial_rig(project, bones):
    source = project.create_asset("tc.skeleton", "Skeleton", properties={"bones": bones}).asset_id
    request = plan(project, batches.FK_RIG, source_asset_id=source)
    assert not prepare_submission(request, project_root=str(project.project_root))["ready"]
    with pytest.raises(ValueError):
        project.build_modular_fk_control_rig(source)
    assert len(project.database.list_assets()) == 1


@pytest.mark.parametrize("template", ["actor", "pawn", "character", "component", "controller"])
def test_gameplay_prototype_checks_referenced_inputs(project, template):
    key = project.create_asset("tc.material", "Tint").asset_id
    options = {"components": [{"id": "root", "name": "Root", "type": "transform", "parent_id": "",
                               "properties": {"material_asset_id": key}}],
               "variables": [{"name": "Range", "type": "float", "default": 2.75}]}
    approved = prepare(project, batches.PROTOTYPE, template=template, parameters=options)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"], result["action_statuses"]
    new = next(r for r in project.database.list_assets() if r.asset_type == "tc.gameplay_class")
    assert project.database.dependency_edges(new.asset_id) == ((key, "class_reference"),)
    assert project.properties(new.asset_id)["variables"] == options["variables"]
    assert recover() == "postconditions_observed"
    project.database.asset(key).source_path.write_bytes(b"another user's material")
    assert recover() != "postconditions_observed"


@pytest.mark.parametrize("method", [batches.FK_RIG, batches.IK_RIG, batches.RETARGET, batches.PROTOTYPE])
def test_graph_creation_default_folders(project, method):
    request = plan(project, method, **_setup_creation(project, method))
    request["actions"][0]["args"]["params"].pop("folder")
    approved = prepare_submission(request, project_root=str(project.project_root))
    assert approved["ready"], approved.get("blockers")
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"


def test_automatic_ik_uses_side_markers_and_checks_the_saved_hierarchy(project):
    bones = [{"name": "tc_hips"}, {"name": "tc_head", "parent": "tc_hips"}]
    for side in ("l", "r"):
        upper = f"tc_{side}_upperarm"
        bones.extend([{"name": upper, "parent": "tc_hips"}, {"name": f"tc_{side}_hand", "parent": upper}])
    key = project.create_skeleton("Body", bones=bones).asset_id
    result, recover = dispatch(project, prepare(project, batches.IK_RIG, skeleton_id=key))
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    record = next(r for r in project.database.list_assets() if r.asset_type == "tc.ik_rig")
    chains = project.properties(record.asset_id)["chains"]
    assert [(row["start_bone"], row["end_bone"]) for row in chains] == [
        ("tc_l_upperarm", "tc_l_hand"), ("tc_r_upperarm", "tc_r_hand"), ("tc_hips", "tc_head")]


@pytest.mark.parametrize("start,end", [("hand", "spine"), ("spine", "absent"), ("gone", "hand")])
def test_ik_endpoints_must_be_resolved_against_the_selected_skeleton(project, start, end):
    key = _skeleton(project)
    request = plan(project, batches.IK_RIG, skeleton_id=key,
                   chains=[{"name": "Limb", "start_bone": start, "end_bone": end}])
    assert not prepare_submission(request, project_root=str(project.project_root))["ready"]
    assert len(project.database.list_assets()) == 1


@pytest.mark.parametrize("method", [batches.IK_RIG, batches.FK_RIG, batches.PROTOTYPE, batches.RETARGET])
def test_altered_internal_graph_rejected_before_first_publication(project, method, monkeypatch):
    params = _setup_creation(project, method)
    approved = prepare(project, method, **params)
    initial = sorted(project.database.asset_ids())
    create = type(project.assets)._create_document

    def altered(self, kind, name, folder, values, edges):
        if kind == "tc.control_rig":
            values["controls"][-1]["parent_id"] = ""
        elif kind == "tc.ik_rig":
            values["chains"][0]["end_bone"] = "spine"
        elif kind == "tc.gameplay_class":
            values["event_graph"]["connections"] = []
        else:
            values["chain_mapping"][0]["weight"] = 0.01
        return create(self, kind, name, folder, values, edges)

    monkeypatch.setattr(type(project.assets), "_create_document", altered)
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert sorted(project.database.asset_ids()) == initial
    assert not list((project.project_root / "Assets/Created").glob("*"))


@pytest.mark.parametrize("replace_sidecar", [True, False])
def test_byte_identical_replacement_cannot_inherit_confirmed_file_identity(project, replace_sidecar):
    import os

    result, recover = dispatch(project, prepare(project, batches.PROTOTYPE, template="actor"))
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    target = project.database.list_assets()[0].source_path
    if replace_sidecar:
        target = batches.asset_metadata_path(target)
    pinned = target.stat()
    replacement = target.with_suffix(target.suffix + ".replacement")
    replacement.write_bytes(target.read_bytes())
    os.utime(replacement, ns=(pinned.st_atime_ns, pinned.st_mtime_ns))
    replacement.replace(target)
    assert target.stat().st_ino != pinned.st_ino and target.stat().st_mtime_ns == pinned.st_mtime_ns
    assert recover() != "postconditions_observed"


@pytest.mark.parametrize("target", ["geometry", "document", "sidecar", "untouched"])
def test_starter_cleanup_requires_the_authored_data(project, monkeypatch, target):
    from types import SimpleNamespace
    from tech_connector.game_engine.assets import starter_character_service as starter
    from tech_connector.game_engine.integration.native_editor_operation_service import NativeRollbackIncomplete

    service = starter.StarterCharacterService(project.project_root, project.database)
    geometry = SimpleNamespace(vertices=[(0, 0, 0)], uvs=[(0, 0)], normals=[(0, 1, 0)], triangles=[])
    obj = project.project_root / "Assets/Starter/Source/Figure_standard.obj"
    conflicts = []

    def interrupt(_folder):
        if target != "untouched":
            data = project.database.list_assets()[0].source_path
            path = {"geometry": obj, "document": data, "sidecar": batches.asset_metadata_path(data)}[target]
            path.write_bytes(b"concurrent work")
            conflicts.append(path)
        raise InterruptedError("Interrupted before texture creation")

    monkeypatch.setattr(starter, "generate_starter_mannequin_geometry", lambda: geometry)
    monkeypatch.setattr(service, "_shared_starter_texture", interrupt)
    with pytest.raises(InterruptedError if target == "untouched" else NativeRollbackIncomplete):
        service.create("Figure", folder="Assets/Starter")
    if target == "untouched":
        assert not obj.exists() and not project.database.list_assets()
    else:
        assert len(conflicts) == 1 and conflicts[0].read_bytes() == b"concurrent work"


@pytest.mark.parametrize("conflict", ["destination", "sidecar", "none"])
def test_texture_import_reserves_identity_before_registration(project, conflict):
    from tech_connector.game_engine.assets.starter_character_service import STARTER_ALBEDO_SOURCE
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

    destination = project.project_root / "Assets/Images" / STARTER_ALBEDO_SOURCE.name
    other = destination if conflict == "destination" else batches.asset_metadata_path(destination)

    def progress(*args):
        if conflict != "none":
            other.write_bytes(b"competing work")

    def create():
        return project.assets.import_asset(STARTER_ALBEDO_SOURCE, type_id="tc.texture", folder="Assets/Images",
                                           progress_callback=progress)

    if conflict != "none":
        with pytest.raises(OSError):
            create()
        assert other.read_bytes() == b"competing work"
        assert not project.database.list_assets()
        return
    with project.database.track_registrations() as registrations:
        receipt = create()
    evidence = NativeEditorUndoJournal(project.project_root, project.database).expected_state(receipt.asset_id)
    assert registrations[receipt.asset_id]["sidecar_hash"] == evidence["sidecar_hash"]


def _replacement_fixture(project, tmp_path):
    source = tmp_path / "Cliff.png"
    source.write_bytes(b"original pixels")
    receipt = project.assets.import_asset(source, folder="Assets/Textures")
    source.write_bytes(b"new pixels")
    destination = Path(receipt.destination_path)
    return source, destination, batches.asset_metadata_path(destination), receipt.asset_id


@pytest.mark.parametrize("change", [
    "payload", "sidecar", "same_bytes", "same_sidecar", "registry", "edges", "referencer",
])
def test_replace_import_rechecks_original_after_streaming(project, tmp_path, change):
    import os

    source, target, sidecar, key = _replacement_fixture(project, tmp_path)
    linked = project.create_material("Reference").asset_id
    database = project.database
    observed = []

    def state():
        return (target.read_bytes(), sidecar.read_bytes(), database.asset(key),
                database.dependency_edges(key), database.referencer_edges(key))

    def competing_edit(*_):
        if change in {"payload", "sidecar"}:
            (target if change == "payload" else sidecar).write_bytes(b"independent work")
        elif change in {"same_bytes", "same_sidecar"}:
            path = target if change == "same_bytes" else sidecar
            before = path.stat()
            other = path.with_suffix(".competing")
            other.write_bytes(path.read_bytes())
            os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
            other.replace(path)
        elif change == "registry":
            database.register_asset(target, "tc.texture", asset_id=key, metadata={"artist": "changed"})
        elif change == "referencer":
            database.set_dependencies(linked, [(key, "sample")])
        else:
            database.set_dependencies(key, [(linked, "reference")])
        observed.append(state())

    with pytest.raises(OSError):
        project.assets.import_asset(source, folder="Assets/Textures", conflict_policy="replace",
                                    progress_callback=competing_edit)
    assert observed == [state()]


def test_replace_import_cancellation_leaves_no_partial_destination(project, tmp_path):
    from threading import Event
    from tech_connector.game_engine.assets.asset_operations_service import AssetImportCancelled

    source, target, sidecar, key = _replacement_fixture(project, tmp_path)
    before = target.read_bytes(), sidecar.read_bytes(), project.database.asset(key)
    cancelled = Event()
    with pytest.raises(AssetImportCancelled):
        project.assets.import_asset(source, folder="Assets/Textures", conflict_policy="replace",
                                    cancellation_event=cancelled, progress_callback=lambda *_: cancelled.set())
    assert (target.read_bytes(), sidecar.read_bytes(), project.database.asset(key)) == before
    assert set(target.parent.iterdir()) == {target, sidecar}


def test_replace_import_cannot_move_a_different_asset_through_a_copied_sidecar(project, tmp_path):
    source, target, sidecar, key = _replacement_fixture(project, tmp_path)
    elsewhere = project.project_root / "Assets" / source.name
    elsewhere.write_bytes(b"original local file")
    batches.asset_metadata_path(elsewhere).write_bytes(sidecar.read_bytes())
    with pytest.raises(ValueError, match="identities disagree"):
        project.assets.import_asset(source, conflict_policy="replace")
    assert elsewhere.read_bytes() == b"original local file"
    assert project.database.asset(key).source_path == target and not project.database.asset_for_path(elsewhere)


@pytest.mark.parametrize("change", ["payload", "sidecar", "registry", "edges"])
def test_replace_import_rolls_back_only_owned_changes_on_bad_readback(project, tmp_path, monkeypatch, change):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase

    source, target, sidecar, key = _replacement_fixture(project, tmp_path)
    linked = project.create_material("Dependency").asset_id
    before = project.database.asset(key)
    original = {target: target.read_bytes(), sidecar: sidecar.read_bytes()}
    record = AssetDatabase._record_asset
    changed = []

    def interrupt(db, path, kind, identity, persisted, asset_id, metadata, dependencies):
        if change == "registry":
            metadata = {**metadata, "unexpected": True}
        result = record(db, path, kind, identity, persisted, asset_id, metadata, dependencies)
        if change == "edges":
            db.set_dependencies(key, [(linked, "another_connection")])
        if change in {"payload", "sidecar"}:
            path = target if change == "payload" else sidecar
            path.write_bytes(b"later version")
            changed.append(path)
        return result

    monkeypatch.setattr(AssetDatabase, "_record_asset", interrupt)
    with project.database.track_registrations() as registrations, pytest.raises(OSError):
        project.assets.import_asset(source, folder="Assets/Textures", conflict_policy="replace")
    assert not registrations
    assert project.database.asset(key) == before and project.database.dependency_edges(key) == ()
    for path, data in original.items():
        if path in changed:
            assert path.read_bytes() == b"later version"
            retained, = (project.project_root / ".tech_connector/trash").glob("import-*/" + path.name)
            assert retained.read_bytes() == data
        else:
            assert path.read_bytes() == data


def test_replace_import_streams_and_undo_restores_original_asset(project, tmp_path, monkeypatch):
    source, target, sidecar, key = _replacement_fixture(project, tmp_path)
    linked = project.create_material("Reference").asset_id
    edges = ((linked, "reference"),)
    project.database.set_dependencies(key, edges)
    prior, original_sidecar = project.database.asset(key), sidecar.read_bytes()
    content = b"chunk" * 500_000
    source.write_bytes(content)
    progress = []
    read = Path.read_bytes

    def reject_buffering(path):
        if path.suffix.lower() == ".png":
            pytest.fail("Binary imports must stream the file")
        return read(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", reject_buffering)
        with project.database.track_registrations() as registrations:
            receipt = project.assets.import_asset(
                source, folder="Assets/Textures", conflict_policy="replace", importer_settings={"generate_mips": False},
                progress_callback=lambda done, total: progress.append((done, total)))
        assert receipt.asset_id == key and not registrations[key]["created"]
        assert len(progress) >= 3 and progress[-1] == (len(content), len(content))
        assert read(target) == content and project.database.asset(key).revision == prior.revision + 1
        assert project.database.dependency_edges(key) == edges
        assert not json.loads(read(sidecar))["importer_settings"]["generate_mips"]
        project.assets.undo_last()
    assert project.database.asset(key).metadata == prior.metadata and project.database.dependency_edges(key) == edges
    assert target.read_bytes() == b"original pixels" and sidecar.read_bytes() == original_sidecar


@pytest.mark.parametrize("edited", [False, True])
def test_replace_import_preserves_unregistered_file_and_later_work(project, tmp_path, edited):
    source = tmp_path / "Existing.png"
    source.write_bytes(b"incoming")
    target = project.project_root / "Assets" / source.name
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(b"preexisting")
    with pytest.raises(FileExistsError):
        project.assets.import_asset(source)
    receipt = project.assets.import_asset(source, conflict_policy="replace")
    if edited:
        target.write_bytes(b"artist edit")
        with pytest.raises(OSError):
            project.assets.undo_last()
        assert target.read_bytes() == b"artist edit" and project.database.asset(receipt.asset_id)
    else:
        project.assets.undo_last()
        assert target.read_bytes() == b"preexisting" and not batches.asset_metadata_path(target).exists()
        assert not project.database.asset(receipt.asset_id)


STARTER = "create_starter_character"


@pytest.mark.parametrize("reuse", [False, True])
def test_character_graph_recovers_from_lost_reply_and_rejects_late_changes(project, monkeypatch, reuse):
    options = {"visual_style": "pixel_8bit"} if reuse else {"dimensionality": "2.5d"}
    if reuse:
        initial = project.create_starter_character("Other", folder="Assets/Created")
    reviewed = prepare(project, STARTER, **options)
    execute = engine._handle_execute_dcc
    calls = []

    def lost_reply(action, context, **kwargs):
        calls.append(action["id"])
        execute(action, context, **kwargs)
        raise ConnectionError("Connection lost after creation")

    monkeypatch.setattr(engine, "_handle_execute_dcc", lost_reply)
    result, recover = dispatch(project, reviewed)
    assert not result["acceptance"]["verified"]
    assert recover() == "postconditions_observed", result.get("error")
    assets = project.database.list_assets()
    assert len(assets) == (15 if reuse else 8)
    texture, = [item for item in assets if item.asset_type == "tc.texture"]
    if reuse:
        assert texture.asset_id == initial["texture_asset_id"]
    by_role = {item.asset_type: item for item in assets if "hero" in item.source_path.stem.lower()}
    assert len(by_role) == 7 and all(item.revision == 1 for item in by_role.values())
    mesh = by_role["tc.skeletal_mesh"]
    props = json.loads(mesh.source_path.read_bytes())["properties"]
    assert props["skin_binding_id"] == by_role["tc.skin_binding"].asset_id
    assert props["active_presentation_variant"] == ("pixel_8bit" if reuse else "side_2_5d")
    assert set(project.database.dependency_edges(mesh.asset_id)) == {
        (by_role["tc.skeleton"].asset_id, "skeleton"), (props["skin_binding_id"], "skin_binding"),
        (by_role["tc.material"].asset_id, "material")}
    source = Path(props["source_geometry"])
    vertices = source.read_bytes().count(b"\nv ")
    assert vertices == len(json.loads(by_role["tc.skin_binding"].source_path.read_bytes())["properties"]["vertex_weights"])
    changed = texture.source_path if reuse else source
    replacement = changed.with_suffix(".concurrent")
    replacement.write_bytes(changed.read_bytes())
    replacement.replace(changed)
    assert recover() != "postconditions_observed"
    assert calls == ["create"]


@pytest.mark.parametrize("kind", ["sidecar", "registered", "altered_input", "stale_texture"])
def test_character_preflight_preserves_unrelated_data(project, kind):
    root = project.project_root / "Assets/Created"
    obj = root / "Source/Hero_standard.obj"
    if kind in ("altered_input", "stale_texture"):
        first = project.create_starter_character("Player", folder="Assets/Created")
    reviewed = prepare(project, STARTER)
    if kind == "sidecar":
        path = batches.asset_metadata_path(obj)
    elif kind == "registered":
        path = obj
    else:
        path = Path(first["texture_source_path"])
        if kind == "stale_texture":
            path = batches.asset_metadata_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"separate edit")
    if kind == "registered":
        project.database.register_asset(path, "tc.static_mesh")
    before = set(project.database.asset_ids())
    result, recover = dispatch(project, reviewed)
    assert not result["acceptance"]["verified"]
    assert recover() != "postconditions_observed" and path.read_bytes() == b"separate edit"
    assert set(project.database.asset_ids()) == before
    assert not list(root.rglob("*Hero*")) or kind in ("sidecar", "registered")


@pytest.mark.parametrize("target", ["skin", "skeleton", "texture", "source"])
def test_incomplete_character_creation_never_adopts_foreign_outputs(project, monkeypatch, target):
    reviewed = prepare(project, STARTER)
    write = publication.write_reviewed_file
    touched = []

    def conflict(path, before, after):
        if not touched and path.suffix != ".tcmeta" and (
                (target == "texture" and path.suffix == ".png")
                or (target == "skin" and path.name.startswith("SKIN_"))
                or (target == "skeleton" and path.name.startswith("SK_"))
                or (target == "source" and path.suffix == ".obj")):
            touched.append(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"foreign data")
        write(path, before, after)

    monkeypatch.setattr(publication, "write_reviewed_file", conflict)
    result, recover = dispatch(project, reviewed)
    assert not result["acceptance"]["verified"]
    assert len(touched) == 1 and touched[0].read_bytes() == b"foreign data"
    assert not project.database.asset_ids()
    assert not batches.asset_metadata_path(touched[0]).exists()
    assert recover() != "postconditions_observed"
    assert len(touched) == 1


@pytest.mark.parametrize("edit", ["source", "metadata", "none"])
def test_character_undo_requires_ownership_of_generated_geometry(project, edit):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

    journal = NativeEditorUndoJournal(project.project_root, project.database)
    reply = execute_native_editor_operation(str(project.project_root), project.database, "native." + STARTER, {})
    obj = Path(reply["result"]["mesh_source_path"])
    assert reply["verified"] and list(reply["created_sources"]) == [str(obj)]
    key = reply["undo_token"]
    ids = set(project.database.asset_ids())
    content = obj.read_bytes()
    if edit == "none":
        def filenames():
            return {str(path.relative_to(project.project_root))
                    for path in (project.project_root / "Assets").rglob("*") if path.is_file()}

        original = filenames()
        assert journal.undo(key)["verified"] and not obj.exists()
        assert journal.redo(key)["verified"] and obj.read_bytes() == content
        assert filenames() == original
        assert set(project.database.asset_ids()) == ids
        assert journal.undo(key)["verified"] and not obj.exists()
        return
    target = obj if edit == "source" else batches.asset_metadata_path(obj)
    target.write_bytes(b"separate edit")
    with pytest.raises(RuntimeError):
        journal.undo(key)
    assert set(project.database.asset_ids()) == ids and target.read_bytes() == b"separate edit"
    assert all(item.source_path.is_file() for item in project.database.list_assets())


@pytest.mark.parametrize("destination", ["document", "sidecar"])
def test_lost_replacement_before_first_reconciliation_cannot_inherit_identity(project, monkeypatch, destination):
    import os

    execute = engine._handle_execute_dcc

    def lost_reply(action, context, **kwargs):
        execute(action, context, **kwargs)
        raise ConnectionError("No successful response")

    monkeypatch.setattr(engine, "_handle_execute_dcc", lost_reply)
    result, recover = dispatch(project, prepare(project, FACE))
    assert not result["acceptance"]["verified"]
    target = project.database.list_assets()[0].source_path
    if destination == "sidecar":
        target = batches.asset_metadata_path(target)
    before = target.stat()
    replacement = target.with_suffix(".new")
    replacement.write_bytes(target.read_bytes())
    os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
    replacement.replace(target)
    assert target.stat().st_ino != before.st_ino and target.stat().st_mtime_ns == before.st_mtime_ns
    assert recover() != "postconditions_observed"


@pytest.mark.parametrize("conflict", ["geometry", "mesh", "none"])
def test_template_rollback_checks_the_complete_character_before_cleanup(project, monkeypatch, conflict):
    from tech_connector.game_engine.authoring.game_template_service import GameTemplateService
    from tech_connector.game_engine.integration.native_editor_operation_service import NativeRollbackIncomplete

    service = GameTemplateService(project.project_root, project.database, project.registry)
    affected = []
    registered = set()

    def interrupted_level(*args, **kwargs):
        registered.update(project.database.asset_ids())
        mesh, = [row for row in project.database.list_assets() if row.asset_type == "tc.skeletal_mesh"]
        source = Path(json.loads(mesh.source_path.read_bytes())["properties"]["source_geometry"])
        if conflict != "none":
            path = source if conflict == "geometry" else mesh.source_path
            path.write_bytes(b"separate edit")
            affected.append(path)
        raise InterruptedError("Interrupted before level publication")

    monkeypatch.setattr(service, "_author_level", interrupted_level)
    with pytest.raises(InterruptedError if conflict == "none" else NativeRollbackIncomplete):
        service.create_project(project_name="Cypress")
    if conflict == "none":
        assert registered and not project.database.asset_ids()
        assert not list(project.project_root.rglob("*.obj"))
    else:
        assert affected[0].read_bytes() == b"separate edit"
        assert set(project.database.asset_ids()) == registered
        assert all(item.source_path.is_file() for item in project.database.list_assets())


@pytest.mark.parametrize("identical", [True, False])
def test_same_basename_in_two_sections_gets_distinct_stable_asset_ids(project, identical):
    import uuid

    root = project.project_root / "Assets"
    paths = [root / section / "Base.tcasset" for section in ("FX", "Materials")]
    marker = uuid.uuid4().hex
    expected = batches._publication_keys(marker, paths)
    assert len(set(expected.values())) == 2
    assert batches._publication_keys(marker, reversed(paths)) == expected
    assert batches._publication_keys(marker, paths[:1])[paths[0]] == batches._key(marker, paths[0])
    docs = {
        path: ({"name": "Base", "type_id": "tc.material", "properties": {"variant": 1 if identical else i}}, {}, [])
        for i, path in enumerate(paths)
    }
    records = batches.publish(project.database, docs)
    assert len({record.asset_id for record in records.values()}) == 2
    for path, record in records.items():
        assert record == project.database.asset_for_path(path) == project.database.asset(record.asset_id)
        assert json.loads(path.read_bytes()) == docs[path][0]
        assert json.loads(batches.asset_metadata_path(path).read_bytes())["asset_id"] == record.asset_id


@pytest.mark.parametrize("nested", [True, False])
def test_colliding_output_names_are_rejected_before_publishing_any_file(project, nested):
    first = project.project_root / "Assets" / "Base.tcasset"
    other = first / "Another.tcasset" if nested else batches.asset_metadata_path(first)
    document = ({"name": "Base", "type_id": "tc.material", "properties": {}}, {}, [])
    with pytest.raises(ValueError, match="Overlapping"):
        batches.publish(project.database, {first: document, other: document})
    assert not first.exists() and not other.exists()
    assert not project.database.asset_ids()



@pytest.mark.parametrize("step", [1, 2, 3, 4])
@pytest.mark.parametrize("reopen", [False, True])
def test_import_recovers_a_lost_move_acknowledgement(project, tmp_path, monkeypatch, step, reopen):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase

    source, target, sidecar, key = _replacement_fixture(project, tmp_path)
    original = project.database.asset(key)
    paths = (target, sidecar)
    before = {p.name: (p.stat().st_ino, p.read_bytes()) for p in paths}
    move = publication._publish_if_vacant
    exchanges = []

    def lost_reply(old, new):
        if old in paths or new in paths:
            exchanges.append((old, new))
            if reopen and len(exchanges) > step:
                raise InterruptedError("recovery also interrupted")
            move(old, new)
            if len(exchanges) == step:
                raise InterruptedError("loss after successful move")
        else:
            move(old, new)

    with monkeypatch.context() as patch, pytest.raises(OSError):
        patch.setattr(publication, "_publish_if_vacant", lost_reply)
        project.assets.import_asset(source, folder="Assets/Textures", conflict_policy="replace")
    pending = project.database.pending_imports()
    assert len(pending) == int(reopen)
    with AssetDatabase.read_only_snapshot(project.database.database_path) as read:
        assert read.asset(key) == original
    assert project.database.pending_imports() == pending
    api = open_editor_api(project.project_root)
    assert api.database.asset(key) == original and not api.database.pending_imports()
    assert [r["status"] for r in api.assets.import_recovery] == (["restored"] if reopen else [])
    assert api.assets.recover_interrupted_imports() == ()
    assert {p.name: (p.stat().st_ino, p.read_bytes()) for p in target.parent.iterdir()} == before


@pytest.mark.parametrize("conflict", ["payload", "sidecar", "incoming", "outgoing"])
def test_reopening_an_interrupted_reimport_never_overwrites_independent_work(
    project, tmp_path, monkeypatch, conflict
):
    _, target, sidecar, key = _replacement_fixture(project, tmp_path)
    link = project.create_material("Linked").asset_id
    move = publication._publish_if_vacant
    stopped = False

    def stop_after_publish(old, new):
        nonlocal stopped
        if stopped:
            raise InterruptedError("interrupted during recovery")
        move(old, new)
        if new == target:
            stopped = True
            raise InterruptedError("interrupted after publication")

    with monkeypatch.context() as patch, pytest.raises(OSError):
        patch.setattr(publication, "_publish_if_vacant", stop_after_publish)
        project.assets.reimport_asset(key)

    if conflict in {"payload", "sidecar"}:
        (target if conflict == "payload" else sidecar).write_bytes(b"independent edit")
    elif conflict == "incoming":
        project.database.set_dependencies(link, [(key, "manual")])
    else:
        project.database.set_dependencies(key, [(link, "manual")])

    def current(api):
        return ({p.name: p.read_bytes() for p in target.parent.iterdir()},
                api.database.pending_imports(), api.database.asset(key),
                api.database.referencer_edges(key), api.database.dependency_edges(key))

    expected = current(project)
    for _ in range(2):
        reopened = open_editor_api(project.project_root)
        assert [r["status"] for r in reopened.assets.import_recovery] == ["inspection_required"]
        assert current(reopened) == expected
        with pytest.raises(OSError, match="interrupted import"):
            reopened.assets.reimport_asset(key)


def test_reimport_and_undo_stream_payload_and_preserve_identity_settings_and_dependencies(
    project, tmp_path, monkeypatch
):
    source, target, sidecar, key = _replacement_fixture(project, tmp_path)
    other = project.create_material("Other").asset_id
    edges = ((other, "manual"),)
    project.database.set_dependencies(key, edges)
    source.write_bytes(b"new" * 720_000)
    prior = project.database.asset(key)
    identity = sidecar.read_bytes()
    read = Path.read_bytes

    def stream_only(path):
        assert path.suffix.lower() != ".png"
        return read(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", stream_only)
        assert project.assets.reimport_asset(key).operation == "reimport"
        assert read(target) == read(source)
        assert sidecar.read_bytes() == identity
        assert project.database.asset(key).revision == prior.revision + 1
        assert project.assets.undo_last().operation == "undo_reimport"
    assert project.database.asset(key).metadata == prior.metadata
    assert project.database.dependency_edges(key) == edges
    assert target.read_bytes() == b"original pixels" and sidecar.read_bytes() == identity
    assert {p.name for p in target.parent.iterdir()} == {"Cliff.png", "Cliff.png.tcmeta"}


@pytest.mark.parametrize("change", ["source", "protected", "none"])
def test_native_reimport_compares_to_before_image(project, tmp_path, monkeypatch, change):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation

    source, target, sidecar, key = _replacement_fixture(project, tmp_path)
    prior = project.database.asset(key)
    metadata = sidecar.read_bytes()
    method = TCEditorAPI.reimport_asset

    def competing_edit(self, asset_id):
        if change == "source":
            source.write_bytes(b"unreviewed source")
        if change == "protected":
            sidecar.write_bytes(metadata + b" ")
        return method(self, asset_id)

    def invoke():
        return execute_native_editor_operation(str(project.project_root), project.database,
                                               "native.reimport_asset", {"asset_id": key})

    if change == "none":
        result = invoke()
        assert result["verified"] and result["effect_inspection"] == {"reader": "garden.reimport.v1", "passed": True}
        assert result["undo_available"] and target.read_bytes() == source.read_bytes()
        assert prior.revision + 1 == project.database.asset(key).revision
        assert sidecar.read_bytes() == metadata
    else:
        with monkeypatch.context() as patch, pytest.raises(OSError):
            patch.setattr(TCEditorAPI, "reimport_asset", competing_edit)
            invoke()
        assert target.read_bytes() == b"original pixels"
        assert sidecar.read_bytes() == (metadata + b" " if change == "protected" else metadata)
        assert project.database.asset(key) == prior
    assert not project.database.pending_imports()


@pytest.mark.parametrize("event", ["normal", "lost", "unchanged_source", "stale", "unsealed", "wrong_return"])
def test_reviewed_reimport_requires_matching_bytes_and_committed_ownership(project, tmp_path, monkeypatch, event):
    import os

    source, target, sidecar, key = _replacement_fixture(project, tmp_path)
    identity = sidecar.read_bytes()
    if event == "unchanged_source":
        source.write_bytes(target.read_bytes())
    request = plan(project, "reimport_asset")
    request["actions"][0]["args"]["params"] = {"asset_id": key}
    approved = prepare_submission(request, project_root=str(project.project_root))
    assert approved["ready"] and "state:garden.reimport.v1" in approved["readers"]["create"], approved
    execute = engine._handle_execute_dcc
    calls = []

    def interrupt(action, context, **options):
        calls.append(action["id"])
        if event == "wrong_return":
            return {"verified": True, "asset_id": key}
        result = execute(action, context, **options)
        if event in {"lost", "unchanged_source"}:
            raise ConnectionError("Lost acknowledgement")
        return result

    if event == "stale":
        source.write_bytes(b"different input")
    elif event == "unsealed":
        # Another importer produced even the same bytes and revision.
        project.assets.reimport_asset(key)
    monkeypatch.setattr(engine, "_handle_execute_dcc", interrupt)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (event == "normal"), result.get("error")
    if event in {"stale", "unsealed", "wrong_return"}:
        assert recover() != "postconditions_observed"
        assert calls == (["create"] if event == "wrong_return" else [])
        assert target.read_bytes() == (source.read_bytes() if event == "unsealed" else b"original pixels")
        return
    assert recover() == "postconditions_observed" and calls == ["create"]
    assert target.read_bytes() == source.read_bytes() and sidecar.read_bytes() == identity
    copy = target.with_suffix(".other")
    copy.write_bytes(target.read_bytes())
    os.utime(copy, ns=(target.stat().st_atime_ns, target.stat().st_mtime_ns))
    copy.replace(target)
    assert recover() != "postconditions_observed" and calls == ["create"]


def _interrupt_asset_set(api, monkeypatch, stop_after=3):
    paths = [api.project_root / "Assets" / "Group" / name for name in ("Wet.tcasset", "Dry.tcasset")]
    documents = {p: ({"type_id": "tc.material", "name": p.stem, "properties": {}}, {}, []) for p in paths}
    published = []
    publish = publication._publish_if_vacant

    def interrupt(source, target):
        publish(source, target)
        if target.parent == paths[0].parent:
            published.append(target)
            if len(published) == stop_after:
                raise InterruptedError("Lost reply after a file move")

    with monkeypatch.context() as patch, pytest.raises(InterruptedError):
        patch.setattr(publication, "_publish_if_vacant", interrupt)
        batches.publish(api.database, documents)
    assert len(published) == stop_after and not api.database.asset_ids()
    assert len(api.database.pending_asset_sets()) == 1
    return published


@pytest.mark.parametrize("stop_after", [1, 2, 3, 4])
def test_writable_reopen_reclaims_an_uncommitted_set_without_replaying_the_writer(project, monkeypatch, stop_after):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase

    files = _interrupt_asset_set(project, monkeypatch, stop_after)
    before = {(p.stat().st_ino, p.read_bytes()) for p in files}
    with AssetDatabase.read_only_snapshot(project.database.database_path) as view:
        api = open_editor_api(project.project_root, database=view)
        assert not api.database.asset_ids() and not api.assets.creation_recovery
    assert {(p.stat().st_ino, p.read_bytes()) for p in files} == before
    reopened = open_editor_api(project.project_root)
    result, = reopened.assets.creation_recovery
    assert result["status"] == "restored"
    assert not reopened.database.pending_asset_sets() and not reopened.database.asset_ids()
    assert not list(files[0].parent.iterdir())
    retained = list(Path(result["retained"]).iterdir())
    assert len(retained) == 4
    assert before <= {(p.stat().st_ino, p.read_bytes()) for p in retained}
    assert reopened.assets.recover_interrupted_creations() == ()


@pytest.mark.parametrize("change", ["partial", "identical", "deleted", "unpublished", "other_asset", "staged"])
def test_batch_conflict_freezes_all_other_files_across_reopens(project, monkeypatch, change):
    import os

    files = _interrupt_asset_set(project, monkeypatch)
    marker, raw = project.database.pending_asset_sets()[0]
    info = json.loads(raw)
    stage = project.project_root / ".tech_connector" / "trash" / info["stage"]
    if change == "partial":
        files[1].write_bytes(b"foreign edit")
    elif change == "identical":
        other = project.project_root / "same"
        first = files[0].stat()
        other.write_bytes(files[0].read_bytes())
        os.utime(other, ns=(first.st_atime_ns, first.st_mtime_ns))
        other.replace(files[0])
        assert files[0].stat().st_ino != first.st_ino
    elif change == "deleted":
        files[-1].unlink()
    elif change == "unpublished":
        batches.asset_metadata_path(files[-1]).write_bytes(b"someone else")
    elif change == "other_asset":
        project.database.register_asset(files[0], "tc.material")
    else:
        next(stage.iterdir()).write_bytes(b"changed")

    def state(api):
        return ({p: (p.stat().st_ino, p.read_bytes()) for folder in [files[0].parent, stage]
                 for p in folder.iterdir()}, api.database.list_assets(), api.database.pending_asset_sets())

    protected = state(project)
    for _ in range(2):
        reopened = open_editor_api(project.project_root)
        result, = reopened.assets.creation_recovery
        assert result["status"] == "inspection_required" and result["publication"] == marker
        assert state(reopened) == protected


def test_recovery_of_asset_set_can_itself_be_interrupted(project, monkeypatch):
    files = _interrupt_asset_set(project, monkeypatch, 4)
    move = publication._publish_if_vacant

    def stop(source, dest):
        move(source, dest)
        raise KeyboardInterrupt("Exit in recovery")

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(publication, "_publish_if_vacant", stop)
        open_editor_api(project.project_root)
    assert sum(path.exists() for path in files) == 3
    assert project.database.pending_asset_sets()
    api = open_editor_api(project.project_root)
    assert api.assets.creation_recovery[0]["status"] == "restored"
    assert not api.database.pending_asset_sets() and not api.database.asset_ids()
    assert not any(path.exists() for path in files)


@pytest.mark.parametrize("method", ["execute_static_mesh_runtime", "execute_video_runtime", "execute_font_runtime"])
def test_portable_runtime_queries_only_open_a_snapshot(project, method, monkeypatch):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation
    from tech_connector.services import engine_editor_operation_service as service

    key = "editor." + method
    for op in (service.editor_operation_registry(only=key)[key], native_editor_operation("native." + method)):
        assert op.context_read_safe and not op.mutates_project

    def writable(*args, **kwargs):
        pytest.fail("Read-only execution opened a mutable database")

    monkeypatch.setattr(AssetDatabase, "__init__", writable)
    with pytest.raises((ValueError, KeyError, FileNotFoundError)):
        getattr(service, "call_" + method)(project_root=project.project_root, asset_id="tc.asset.absent")


def test_unexplained_output_in_reservation_cannot_move_a_project_file(project, monkeypatch):
    from tech_connector.game_engine.assets.asset_operations_service import _directory_id, _import_file

    files = _interrupt_asset_set(project, monkeypatch)
    marker, raw = project.database.pending_asset_sets()[0]
    owner = project.project_root / "notes.txt"
    owner.write_bytes(b"Unrelated working file")
    identity, digest = _import_file(owner)
    info = json.loads(raw)
    info["files"].append([str(owner), _directory_id(owner.parent), identity[:4], digest])
    with project.database.recovery_batch() as batch:
        assert batch.finish_asset_set(marker, raw)
        batch.reserve_asset_set(marker, json.dumps(info))
    result, = open_editor_api(project.project_root).assets.creation_recovery
    assert result["status"] == "inspection_required" and "not owned" in result["reason"]
    assert _import_file(owner) == (identity, digest) and all(path.exists() for path in files)


def test_earlier_output_is_reread_before_commit_even_if_its_timestamp_is_restored(project, monkeypatch):
    import os

    folder = project.project_root / "Assets" / "Group"
    first, last = folder / "Dark.tcasset", folder / "Light.tcasset"
    docs = {p: ({"type_id": "tc.material", "name": p.stem, "properties": {}}, {}, []) for p in (first, last)}
    publish = publication._publish_if_vacant

    def competing_edit(source, target):
        publish(source, target)
        if target == last:
            stamp = first.stat()
            first.write_bytes(first.read_bytes().replace(b"Dark", b"Grey"))
            os.utime(first, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

    monkeypatch.setattr(publication, "_publish_if_vacant", competing_edit)
    with pytest.raises((ValueError, OSError)):
        batches.publish(project.database, docs)
    assert not project.database.asset_ids()
    result, = open_editor_api(project.project_root).assets.creation_recovery
    assert result["status"] == "inspection_required"
    assert json.loads(first.read_bytes())["name"] == "Grey"


@pytest.mark.parametrize("event", ["edit", "replace", "new_owner"])
def test_late_competing_change_preserves_other_documents_and_sidecars(project, monkeypatch, event):
    files = _interrupt_asset_set(project, monkeypatch, 4)
    versions = {path: (path.stat().st_ino, path.read_bytes()) for path in files}
    move = publication._publish_if_vacant
    changed = []

    def compete(source, target):
        move(source, target)
        if changed or source != files[-1]:
            return
        victim = files[0] if event != "new_owner" else files[-1]
        if event == "replace":
            replacement = project.project_root / "edit"
            replacement.write_bytes(b"competing replace")
            replacement.replace(victim)
        else:
            victim.write_bytes(b"competing save")
        changed.append(victim)
        versions[victim] = victim.stat().st_ino, victim.read_bytes()

    monkeypatch.setattr(publication, "_publish_if_vacant", compete)
    for _ in range(2):
        api = open_editor_api(project.project_root)
        result, = api.assets.creation_recovery
        assert result["status"] == "inspection_required" and changed
        assert api.database.pending_asset_sets() and not api.database.asset_ids()
        assert {p: (p.stat().st_ino, p.read_bytes()) for p in files} == versions


@pytest.mark.parametrize("filename", ["Adopted.tcskin", "Adopted.tcskin.json", "Variant.skmesh.tcasset"])
def test_unregistered_mesh_or_skin_binding_can_claim_an_interrupted_source(project, filename):
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

    root = project.project_root
    geometry = root / "Borrowed.obj"
    geometry.write_bytes(b"v 1 2 3")
    binding = root / filename
    if filename.endswith(".tcasset"):
        properties = {"source_geometry": "Other.obj", "presentation_variants": {"proxy": {"mesh": geometry.name}}}
        kind = "tc.skeletal_mesh"
    else:
        properties = {"topology": {"source": geometry.name}}
        kind = "tc.skin_binding"
    binding.write_text(json.dumps({"type_id": kind, "properties": properties}))
    journal = NativeEditorUndoJournal(root, project.database)
    with pytest.raises(RuntimeError, match="generated character source"):
        journal._check_shared_sources(project.database, [geometry], {})
    assert geometry.read_bytes() == b"v 1 2 3"
