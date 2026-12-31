"""Offline effect media publication, ownership, graph wiring and recovery."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import wave

from PIL import Image, UnidentifiedImageError
import pytest

from tech_connector.game_engine.assets.asset_database_service import _RecoveryBatch
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.assets.material_asset_service import MATERIAL_SCHEMA
from tech_connector.game_engine.authoring import ai_fx_media_service as generators
from tech_connector.game_engine.authoring.ai_fx_creation_service import effect_fingerprint
from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.project_edit import publication
from tech_connector.tests.test_asset_batch_recovery import dispatch
from tech_connector.tests.test_effect_edit_recovery import linked_effect, snapshot
from tech_connector.tests.test_sequence_import_recovery import project, review
from tech_connector.tests.test_source_import_recovery import replace_identical


GENERATE = "generate_ai_effect_media"
UNDO = "undo_ai_effect_media"
PROMPT = "Green mesh glow flipbook flow texture"
TYPES = {"flipbook": "tc.texture", "texture": "tc.texture", "mesh": "tc.static_mesh",
         "material": "tc.material", "audio": "tc.audio_clip"}


def request(api, key=None, prompt=PROMPT):
    key = key or api.create_effect_system("Burst", seed=5).asset_id
    proposal = api.preview_ai_effect_media(key, prompt, resolution=64, frame_count=4, seed=42)
    return {"asset_id": key, "proposal": proposal, "folder": "Assets/Test Media"}


def files(api):
    """Capture user content including loose files, excluding the private journal and staging area."""
    root = api.project_root
    private = root / ".tech_connector"
    # Failed generation used to strand source files in this legacy location.
    legacy = private / "generated_fx_sources"
    return {p: (p.stat().st_ino, p.read_bytes()) for p in root.rglob("*")
            if p.is_file() and (not p.is_relative_to(private) or p.is_relative_to(legacy))}


def inventory(api):
    db = api.database
    assert not db.pending_imports() and not db.pending_asset_sets()
    return files(api), [(row, db.dependency_edges(row.asset_id)) for row in db.list_assets()]


def media_files(api, key):
    path = api.database.asset(key).source_path
    return {p: item for p, item in files(api).items() if p not in {path, Path(str(path) + ".tcmeta")}}


def assert_format(path, role):
    if role in {"texture", "flipbook"}:
        with Image.open(path) as image:
            assert image.format == "PNG" and image.mode == "RGBA" and image.size == (64, 64)
            red, green, blue, alpha = image.getextrema()
            assert green[1] > max(red[1], blue[1]) and alpha[0] < alpha[1]
    elif role == "mesh":
        lines = path.read_text(encoding="utf-8").splitlines()
        vertices = [row for row in lines if row.startswith("v ")]
        faces = [list(map(int, row.split()[1:])) for row in lines if row.startswith("f ")]
        assert vertices and faces and all(len(face) >= 3 for face in faces)
        assert all(1 <= index <= len(vertices) for face in faces for index in face)
    else:
        assert role == "audio"
        with wave.open(str(path), "rb") as audio:
            assert (audio.getnchannels(), audio.getframerate(), audio.getsampwidth()) == (1, 44100, 2)
            assert audio.getnframes() == 66150
            samples = audio.readframes(audio.getnframes())
            assert len(samples) == 2 * audio.getnframes() and any(samples)


def inspect_outputs(api, before, proposal, receipt):
    db = api.database
    rows = receipt["created_assets"]
    by_role = {row["kind"]: row["asset_id"] for row in rows}
    assert len(by_role) == len(rows) == len(set(by_role.values()))
    assert set(by_role) == {item["kind"] for item in proposal["artifacts"]}
    assert set(db.asset_ids()) - set(before["ids"]) == set(by_role.values())
    for row in rows:
        role = row["kind"]
        record = db.asset(row["asset_id"])
        path = record.source_path
        data = path.read_bytes()
        meta = json.loads(Path(str(path) + ".tcmeta").read_bytes())
        assert record.asset_type == meta["type_id"] == TYPES[role]
        assert record.asset_id == meta["asset_id"] and record.revision == 1
        assert record.content_hash == hashlib.sha256(data).hexdigest() and record.size == len(data)
        if role == "material":
            doc = json.loads(data)
            assert doc["schema"] == MATERIAL_SCHEMA and doc["type_id"] == "tc.material"
            material = doc["properties"]
            assert material["blend_mode"] == "additive" and material["shading_model"] == "unlit"
            assert material["two_sided"] is True and material["ai_generated"] is True
            assert material["generation_prompt"] == proposal["prompt"]
            assert material["provenance"] == proposal["provenance"]
            continue
        source = Path(row["source_path"])
        assert source.parent == Path(receipt["source_directory"])
        assert source.is_relative_to(api.project_root)
        assert not source.is_relative_to(api.project_root / ".tech_connector")
        assert source.resolve(strict=True) == source and not source.samefile(path)
        assert not db.asset_for_path(source) and not Path(str(source) + ".tcmeta").exists()
        assert path == Path(row["destination_path"]) and Path(record.metadata["import_source"]) == source
        assert record.metadata["import_source_modified_ns"] == source.stat().st_mtime_ns
        assert data == source.read_bytes() and record.content_hash == row["content_sha256"]
        assert meta["importer_settings"] == record.metadata["importer_settings"]
        if role in {"texture", "flipbook"}:
            assert meta["importer_settings"]["srgb"] == (role == "flipbook")
            if role == "flipbook":
                assert meta["importer_settings"]["flipbook_frames"] == 4
        assert_format(source, role)
    return by_role


def test_direct_generation_and_wiring_undo_keep_unrelated_links_and_all_media(project):
    key, old_material = linked_effect(project)
    other = project.create_material("Guide").asset_id
    project.database.set_dependencies(key, [(old_material, "effect_material"), (other, "reference")])
    before = snapshot(project, key)
    original = before["document"]["properties"]
    untouched = inventory(project)
    params = request(project, key, PROMPT + " with whoosh audio")
    proposal = params["proposal"]
    assert proposal["asset_id"] == key and proposal["source_revision"]
    assert (proposal["seed"], proposal["resolution"], proposal["frame_count"]) == (42, 64, 4)
    assert proposal["source_fingerprint"] == effect_fingerprint(original)
    assert inventory(project) == untouched
    receipt = project.generate_ai_effect_media(**json.loads(json.dumps(params)))
    fresh = open_editor_api(project.project_root)
    roles = inspect_outputs(fresh, before, proposal, receipt)
    assert set(roles) == set(TYPES)
    saved = snapshot(fresh, key)
    graph = saved["document"]["properties"]
    assert saved["record"].revision == before["record"].revision + 1
    assert receipt["asset_id"] == key and receipt["proposal_id"] == proposal["proposal_id"]
    assert receipt["publication_id"] and receipt["before"] == original
    assert receipt["before_fingerprint"] == effect_fingerprint(original)
    assert receipt["properties"] == graph and receipt["after_fingerprint"] == effect_fingerprint(graph)
    assert graph["simulation"]["seed"] == original["simulation"]["seed"]
    for emitter in graph["emitters"]:
        for renderer in emitter["renderers"]:
            assert renderer["material_asset_id"] == roles["material"]
            assert renderer["texture_asset_id"] == roles["flipbook"]
            assert renderer["flipbook"] == {"frames": 4, "mode": "over_life"}
        assert any(m["parameters"].get("audio_asset_id") == roles["audio"] for m in emitter["modules"])
    # Sparks consume the flipbook. The additional noise texture and mesh are
    # generated assets even though this graph has no available slots for them.
    assert set(saved["edges"]) == {(other, "reference"), (roles["material"], "effect_material"),
                                   (roles["flipbook"], "effect_texture"), (roles["audio"], "effect_module_resource")}
    assert not fresh.database.referencer_edges(old_material)
    retained = media_files(fresh, key)
    restored = fresh.undo_ai_effect_media(key, json.loads(json.dumps(receipt)))
    reopened = open_editor_api(project.project_root)
    undone = snapshot(reopened, key)
    assert restored == original and undone["document"] == before["document"]
    assert undone["record"].revision == saved["record"].revision + 1
    assert undone["identity"] == before["identity"] == saved["identity"]
    assert undone["edges"] == before["edges"] and undone["ids"] == saved["ids"]
    assert all(not reopened.database.referencer_edges(child) for child in roles.values())
    assert media_files(reopened, key) == retained


def arguments(api, method):
    params = request(api)
    if method == GENERATE:
        return params
    return {"asset_id": params["asset_id"], "receipt": api.generate_ai_effect_media(**params)}


def prepare(api, method, params):
    original = inventory(api)
    approved = review(api, method, deepcopy(params))
    assert approved["ready"], approved
    assert "state:garden.reimport.v1" in approved["readers"]["create"]
    assert inventory(api) == original
    return approved


@pytest.mark.parametrize("method", [GENERATE, UNDO])
@pytest.mark.parametrize("lost", [False, True])
def test_reviewed_edit_and_reply_loss_reconcile_from_disk_without_replay(project, method, lost, monkeypatch):
    params = arguments(project, method)
    key = params["asset_id"]
    before = snapshot(project, key)
    original_media = media_files(project, key)
    approved = prepare(project, method, params)
    execute = engine._handle_execute_dcc
    calls = []

    def submit(action, context, **options):
        calls.append(action["id"])
        result = execute(action, context, **options)
        if lost:
            raise ConnectionError("Reply lost after media commit")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", submit)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost), result.get("error")
    fresh = open_editor_api(project.project_root)
    saved = snapshot(fresh, key)
    assert saved["record"].revision == before["record"].revision + 1
    assert saved["identity"] == before["identity"]
    if method == GENERATE:
        children = [fresh.database.asset(k) for k in set(saved["ids"]) - set(before["ids"])]
        assert len(children) == 4 and all(child.revision == 1 for child in children)
        material, = [c for c in children if c.asset_type == "tc.material"]
        mesh, = [c for c in children if c.asset_type == "tc.static_mesh"]
        flipbook, = [c for c in children if c.metadata.get("importer_settings", {}).get("flipbook_frames") == 4]
        texture, = [c for c in children if c.asset_type == "tc.texture" and c != flipbook]
        renderer = saved["document"]["properties"]["emitters"][0]["renderers"][0]
        assert renderer["material_asset_id"] == material.asset_id
        assert renderer["texture_asset_id"] == flipbook.asset_id
        assert set(saved["edges"]) == {(material.asset_id, "effect_material"), (flipbook.asset_id, "effect_texture")}
        for child in (mesh, texture, flipbook):
            assert Path(child.metadata["import_source"]).read_bytes() == child.source_path.read_bytes()
        # Both unused media and their source copies still belong to the publication.
        target = Path(mesh.metadata["import_source"]) if lost else texture.source_path
    else:
        assert saved["document"]["properties"] == params["receipt"]["before"]
        assert not saved["edges"] and saved["ids"] == before["ids"]
        assert media_files(fresh, key) == original_media
        target = saved["record"].source_path
        if not lost:
            target = Path(str(target) + ".tcmeta")
    committed = inventory(fresh)
    for _ in range(2):
        assert recover() == "postconditions_observed"
        assert inventory(open_editor_api(project.project_root)) == committed
    replace_identical(target)
    peer = inventory(fresh)
    assert recover() != "postconditions_observed"
    assert inventory(fresh) == peer and calls == ["create"]


def test_native_checkpoint_owns_the_graph_imports_and_loose_sources(project):
    params = request(project)
    key = params["asset_id"]
    before = snapshot(project, key)
    outcome = execute_native_editor_operation(
        str(project.project_root), project.database, "native." + GENERATE, params)
    assert outcome["verified"] and outcome["undo_available"], outcome
    receipt = outcome["result"]
    roles = inspect_outputs(project, before, params["proposal"], receipt)
    assert set(outcome["created_asset_ids"]) == set(roles.values())
    assert set(outcome["expected_states"]) == {key, *roles.values()}
    sources = {Path(row["source_path"]) for row in receipt["created_assets"] if row["kind"] != "material"}
    assert set(map(Path, outcome["created_sources"])) == sources
    saved = snapshot(project, key)
    media = {p: content for p, (_, content) in media_files(project, key).items()}
    journal = NativeEditorUndoJournal(project.project_root, project.database)
    assert journal.undo(outcome["undo_token"])["verified"]
    restored = snapshot(open_editor_api(project.project_root), key)
    assert restored["bytes"] == before["bytes"] and restored["identity"] == before["identity"]
    assert restored["ids"] == before["ids"] and restored["edges"] == before["edges"]
    assert all(not path.exists() for path in media)
    assert journal.redo(outcome["undo_token"])["verified"]
    fresh = open_editor_api(project.project_root)
    redone = snapshot(fresh, key)
    assert redone["ids"] == saved["ids"] and redone["edges"] == saved["edges"]
    assert redone["bytes"] == saved["bytes"] and redone["identity"] == saved["identity"]
    assert {p: content for p, (_, content) in media_files(fresh, key).items()} == media
    inspect_outputs(fresh, before, params["proposal"], receipt)


@pytest.mark.parametrize("change", ["new_owner", "replacement"])
def test_native_undo_preserves_a_source_acquired_by_another_editor(project, change):
    params = request(project)
    outcome = execute_native_editor_operation(
        str(project.project_root), project.database, "native." + GENERATE, params)
    assert outcome["verified"] and outcome["undo_available"]
    mesh, = [row for row in outcome["result"]["created_assets"] if row["kind"] == "mesh"]
    path = Path(mesh["source_path"])
    if change == "new_owner":
        other = open_editor_api(project.project_root)
        other.assets.import_asset(path, type_id="tc.static_mesh", folder="Assets/Reuse")
    else:
        replace_identical(path)
    before = inventory(project)
    journal = NativeEditorUndoJournal(project.project_root, project.database)
    with pytest.raises(RuntimeError, match="source"):
        journal.undo(outcome["undo_token"])
    assert inventory(open_editor_api(project.project_root)) == before


@pytest.mark.parametrize("kind", ["texture", "mesh"])
def test_individual_assets_are_wired_to_compatible_renderers(project, kind):
    key = project.create_effect_system("Burst", seed=5).asset_id
    if kind == "mesh":
        graph = project.effect_properties(key)
        graph["emitters"][0]["renderers"][0]["type"] = "mesh"
        project.effects.update(key, graph, replace=True)
    before = snapshot(project, key)
    params = request(project, key, "green " + kind)
    receipt = project.generate_ai_effect_media(**params)
    roles = inspect_outputs(project, before, params["proposal"], receipt)
    assert set(roles) == {kind}
    saved = snapshot(project, key)
    renderer = saved["document"]["properties"]["emitters"][0]["renderers"][0]
    assert renderer[kind + "_asset_id"] == roles[kind]
    assert saved["edges"] == ((roles[kind], "effect_" + kind),)
    assert project.undo_ai_effect_media(key, receipt) == before["document"]["properties"]
    assert not project.database.dependency_edges(key)


def assert_refused(api, method, params, errors, *, match=None):
    original = inventory(api)
    assert not review(api, method, deepcopy(params))["ready"]
    assert inventory(api) == original
    with pytest.raises(errors, match=match):
        getattr(api, method)(**deepcopy(params))
    assert inventory(api) == original
    assert inventory(open_editor_api(api.project_root)) == original


@pytest.mark.parametrize("field,value", [
    ("safe_to_generate", "false"), ("safe_to_generate", 1), ("safe_to_generate", False),
    ("schema", "foreign"), ("proposal_id", "invalid"), ("seed", True),
    ("frame_count", 12), ("resolution", 128), ("prompt", "Orange texture"),
    ("artifacts", []), ("provenance", {"model": "unknown"}), ("source_revision", "0" * 64),
])
def test_malformed_or_inconsistent_preview_is_rejected_before_any_write(project, field, value):
    params = request(project)
    params["proposal"][field] = value
    assert_refused(project, GENERATE, params, ValueError)


@pytest.mark.parametrize("change", ["dropped", "duplicate", "shape", "format", "role"])
def test_artifact_list_must_match_the_requested_media(project, change):
    params = request(project)
    artifacts = params["proposal"]["artifacts"]
    if change == "dropped":
        artifacts.pop()
    elif change == "duplicate":
        artifacts.append(deepcopy(artifacts[0]))
    elif change == "shape":
        next(row for row in artifacts if row["kind"] == "flipbook")["resolution"] = [64, 128]
    elif change == "format":
        next(row for row in artifacts if row["kind"] == "texture")["format"] = "wav"
    else:
        artifacts[0]["kind"] = "unknown"
    assert_refused(project, GENERATE, params, ValueError)


def test_same_graph_does_not_authorize_a_different_effect(project):
    params = request(project)
    other = project.create_effect_system("Other", seed=5).asset_id
    assert project.effect_properties(other) == project.effect_properties(params["asset_id"])
    params["asset_id"] = other
    assert_refused(project, GENERATE, params, ValueError)


@pytest.mark.parametrize("change", [
    "before", "rehashed", "asset", "publication", "omitted", "wrong_hash", "source", "after",
])
def test_undo_does_not_trust_mutated_or_incomplete_receipts(project, change):
    params = arguments(project, UNDO)
    receipt = params["receipt"]
    if change in {"before", "rehashed"}:
        receipt["before"]["simulation"]["seed"] = 699
        if change == "rehashed":
            receipt["before_fingerprint"] = effect_fingerprint(receipt["before"])
    elif change == "asset":
        receipt["asset_id"] = "tc.asset.unknown"
    elif change == "publication":
        receipt["publication_id"] = "0" * 32
    elif change == "omitted":
        receipt["created_assets"].pop()
    elif change == "wrong_hash":
        next(row for row in receipt["created_assets"] if row["kind"] == "mesh")["content_sha256"] = "0" * 64
    elif change == "source":
        receipt["source_directory"] = str(project.project_root / "AnotherFolder")
    else:
        receipt["properties"]["simulation"]["seed"] = 699
    assert_refused(project, UNDO, params, (ValueError, RuntimeError))


@pytest.mark.parametrize("method", [GENERATE, UNDO])
@pytest.mark.parametrize("change", ["profile", "file", "sidecar"])
def test_approval_cannot_overwrite_another_edit_or_equal_content_replacement(project, method, change):
    params = arguments(project, method)
    key = params["asset_id"]
    approved = prepare(project, method, params)
    peer = open_editor_api(project.project_root)
    if change == "profile":
        peer.set_effect_properties(key, {"duration": 28.0})
    else:
        path = peer.database.asset(key).source_path
        replace_identical(path if change == "file" else Path(str(path) + ".tcmeta"))
    saved = inventory(peer)
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert inventory(open_editor_api(project.project_root)) == saved
    assert_refused(peer, method, params, (ValueError, RuntimeError))


def test_second_generation_cannot_replace_an_existing_media_set_or_publish_a_subset(project):
    params = request(project)
    project.generate_ai_effect_media(**params)
    other = project.create_effect_system("Second", seed=5).asset_id
    again = request(project, other, "purple mesh glow flipbook flow texture")
    assert_refused(project, GENERATE, again, (FileExistsError, ValueError))


def test_existing_legacy_source_directory_is_not_reused_or_overwritten(project):
    params = request(project)
    legacy = project.project_root / ".tech_connector" / "generated_fx_sources" / params["proposal"]["proposal_id"]
    legacy.mkdir(parents=True)
    peer = legacy / "AI_Flipbook.png"
    peer.write_bytes(b"artist content from an earlier generation")
    assert_refused(project, GENERATE, params, FileExistsError)
    assert peer.read_bytes() == b"artist content from an earlier generation"


@pytest.mark.parametrize("method,cut", [
    (GENERATE, "first_file"), (GENERATE, "registration"), (GENERATE, "effect"),
    (GENERATE, "commit"), (UNDO, "effect"), (UNDO, "commit"),
])
def test_interrupted_publication_restores_the_whole_project_content(project, monkeypatch, method, cut):
    params = arguments(project, method)
    key = params["asset_id"]
    approved = prepare(project, method, params)
    original = inventory(project)
    saved = project.database.asset(key)
    write = publication.write_reviewed_file
    register = _RecoveryBatch._record_asset
    seal = _RecoveryBatch.record_publication
    stopped = []

    def interrupt(point):
        if point == cut and not stopped:
            stopped.append(point)
            raise InterruptedError("Stopped before the media transaction committed")

    def save(path, before, after):
        write(path, before, after)
        if (method == GENERATE and before is None and path.suffix in {".png", ".obj"}
                and path.is_relative_to(project.project_root / params["folder"])):
            interrupt("first_file")

    def record(batch, *args, **options):
        row = register(batch, *args, **options)
        if row.asset_id != key:
            interrupt("registration")
        elif row.content_hash != saved.content_hash:
            interrupt("effect")
        return row

    def finish(batch, marker, revision):
        seal(batch, marker, revision)
        if (batch.asset(key).content_hash != saved.content_hash
                and bool(batch.dependency_edges(key)) == (method == GENERATE)):
            interrupt("commit")

    monkeypatch.setattr(publication, "write_reviewed_file", save)
    monkeypatch.setattr(_RecoveryBatch, "_record_asset", record)
    monkeypatch.setattr(_RecoveryBatch, "record_publication", finish)
    result, recover = dispatch(project, approved)
    assert stopped == [cut]
    assert not result["acceptance"]["verified"]
    for _ in range(2):
        fresh = open_editor_api(project.project_root)
        assert inventory(fresh) == original
        assert recover() != "postconditions_observed"


def test_peer_ownership_of_an_unregistered_output_keeps_recovery_pending(project, monkeypatch):
    params = request(project)
    key = params["asset_id"]
    approved = prepare(project, GENERATE, params)
    original = snapshot(project, key)
    write = publication.write_reviewed_file
    peer = []

    def conflict(path, before, after):
        write(path, before, after)
        if (not peer and before is None and path.suffix == ".png"
                and path.is_relative_to(project.project_root / params["folder"])):
            path.write_bytes(b"artist content")
            peer.append((path, path.stat().st_ino))
            raise InterruptedError("Another editor claimed a staged output")

    monkeypatch.setattr(publication, "write_reviewed_file", conflict)
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"]
    (path, inode), = peer
    checkpoint = project.database.pending_imports(original["record"].source_path)
    assert len(checkpoint) == 1
    for _ in range(2):
        fresh = open_editor_api(project.project_root)
        db = fresh.database
        assert db.asset_ids() == original["ids"] and not db.asset_for_path(path)
        assert db.asset(key) == original["record"] and db.dependency_edges(key) == original["edges"]
        assert db.asset(key).source_path.read_bytes() == original["bytes"]
        assert db.pending_imports(original["record"].source_path) == checkpoint
        assert db.import_recovery_pending and not db.pending_asset_sets()
        assert (path.stat().st_ino, path.read_bytes()) == (inode, b"artist content")
        assert recover() != "postconditions_observed"


@pytest.mark.parametrize("defect,worker", [
    ("not_png", "_generate_noise_texture"),
    ("wrong_layout", "_generate_flipbook"),
    ("missing_vertex", "_generate_fx_mesh"),
    ("truncated", "_generate_fx_audio"),
    ("silent", "_generate_fx_audio"),
])
def test_consistently_broken_generator_cannot_approve_its_own_bytes(project, monkeypatch, defect, worker):
    params = request(project, prompt=PROMPT + " with whoosh audio")
    original = getattr(generators, worker)
    observed = []

    def invalid(path, *args):
        observed.append(path)
        if defect == "not_png":
            path.write_bytes(b"not a PNG")
        elif defect == "wrong_layout":
            prompt, seed, size, frames = args
            original(path, prompt, seed, 2 * size, frames)
        else:
            original(path, *args)
            if defect == "missing_vertex":
                lines = path.read_text(encoding="utf-8").splitlines()
                lines[-1] = "f 1 2 999"
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            elif defect == "truncated":
                path.write_bytes(path.read_bytes()[:-2])
            else:
                # Keep the valid PCM header and frame count.
                data = path.read_bytes()
                path.write_bytes(data[:-132300] + bytes(132300))

    monkeypatch.setattr(generators, worker, invalid)
    assert_refused(project, GENERATE, params, (ValueError, UnidentifiedImageError))
    assert observed


@pytest.mark.parametrize("change", ["pixels", "wiring"])
def test_valid_but_different_generation_cannot_inherit_approval(project, monkeypatch, change):
    params = request(project)
    approved = prepare(project, GENERATE, params)
    before = inventory(project)
    texture = generators._generate_noise_texture
    wire = generators._wire_media
    observed = []

    def recolor(path, prompt, seed, resolution):
        observed.append("pixels")
        texture(path, "purple texture", seed, resolution)

    def rewire(graph, proposal, ids):
        observed.append("wiring")
        altered = wire(graph, proposal, ids)
        altered["emitters"][0]["renderers"][0]["texture_asset_id"] = ids["texture"]
        return altered

    if change == "pixels":
        monkeypatch.setattr(generators, "_generate_noise_texture", recolor)
    else:
        monkeypatch.setattr(generators, "_wire_media", rewire)
    result, recover = dispatch(project, approved)
    assert change in observed and not result["acceptance"]["verified"]
    assert recover() != "postconditions_observed"
    assert inventory(open_editor_api(project.project_root)) == before


@pytest.mark.parametrize("part", ["source", "document", "sidecar"])
def test_undo_checks_generated_media_even_when_the_current_renderer_does_not_use_it(project, part):
    params = arguments(project, UNDO)
    mesh, = [row for row in params["receipt"]["created_assets"] if row["kind"] == "mesh"]
    assert not project.database.referencer_edges(mesh["asset_id"])
    path = Path(mesh["source_path"] if part == "source" else mesh["destination_path"])
    if part == "sidecar":
        path = Path(str(path) + ".tcmeta")
    replace_identical(path)
    assert_refused(project, UNDO, params, OSError, match="changed since creation")
