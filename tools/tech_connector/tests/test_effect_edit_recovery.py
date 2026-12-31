"""Offline evidence for applying and undoing reviewed native effect proposals."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.assets.effect_asset_service import EFFECT_SYSTEM_SCHEMA
from tech_connector.game_engine.authoring.ai_fx_creation_service import (
    apply_fx_proposal, effect_fingerprint, propose_fx_from_prompt, undo_fx_proposal,
)
from tech_connector.services import action_execution_engine as engine
from tech_connector.tests.test_asset_batch_recovery import dispatch
from tech_connector.tests.test_sequence_import_recovery import project, review
from tech_connector.tests.test_source_import_recovery import replace_identical


APPLY = "apply_ai_effect"
UNDO = "undo_ai_effect"
EDIT = "Make this effect purple and looping, lasting for 8 seconds with collision"
REPLACE = "One-shot cyan portal with collision"
MISSING = object()


def snapshot(api, key):
    """Compare saved bytes with the actual registry, independently of the operation reply."""
    db = api.database
    record = db.asset(key)
    path = record.source_path
    sidecar = Path(str(path) + ".tcmeta")
    raw, identity = path.read_bytes(), sidecar.read_bytes()
    doc, meta = json.loads(raw), json.loads(identity)
    assert doc["schema"] == EFFECT_SYSTEM_SCHEMA
    assert doc["type_id"] == record.asset_type == meta["type_id"] == "tc.effect_system"
    assert record.asset_id == meta["asset_id"] == key
    assert record.content_hash == hashlib.sha256(raw).hexdigest()
    assert record.size == len(raw) and record.modified_ns == path.stat().st_mtime_ns
    assert doc["properties"] == api.effect_properties(key)
    assert not db.pending_imports()
    return {
        "record": record, "bytes": raw, "identity": identity, "document": doc,
        # Windows keeps directory entry casing even though the registry folds it.
        "names": (path.resolve(strict=True).name, sidecar.resolve(strict=True).name),
        "files": [(p.stat().st_ino, p.stat().st_mtime_ns) for p in (path, sidecar)],
        "ids": db.asset_ids(), "edges": db.dependency_edges(key), "users": db.referencer_edges(key),
    }


def assert_saved(api, key, before, properties, *, edges=None):
    current = snapshot(open_editor_api(api.project_root), key)
    assert current["document"] == {**before["document"], "properties": properties}
    assert current["record"].revision == before["record"].revision + 1
    assert current["record"].source_path == before["record"].source_path
    assert current["record"].metadata == before["record"].metadata
    assert current["bytes"] != before["bytes"]
    assert current["edges"] == (before["edges"] if edges is None else edges)
    for field in ("identity", "names", "ids", "users"):
        assert current[field] == before[field]
    return current


def linked_effect(api):
    key = api.create_effect_system("Cloud", seed=7).asset_id
    material = api.create_material("Particle").asset_id
    graph = api.effect_properties(key)
    graph["emitters"][0]["renderers"][0]["material_asset_id"] = material
    api.effects.update(key, graph, replace=True)
    assert api.database.dependency_edges(key) == ((material, "effect_material"),)
    return key, material


def arguments(api, method, *, linked=False):
    key = linked_effect(api)[0] if linked else api.create_effect_system("Cloud", seed=7).asset_id
    before = api.effect_properties(key)
    preview = api.preview_ai_effect(key, EDIT if linked else REPLACE, seed=13)
    if method == APPLY:
        return {"asset_id": key, "proposal": preview}, deepcopy(preview["properties"])
    receipt = api.apply_ai_effect(key, preview)
    return {"asset_id": key, "receipt": receipt}, before


def assert_rejected(api, method, params):
    key = params["asset_id"]
    before = snapshot(api, key)
    assert not review(api, method, deepcopy(params))["ready"]
    direct = apply_fx_proposal if method == APPLY else undo_fx_proposal
    with pytest.raises((ValueError, RuntimeError)):
        getattr(api, method)(**deepcopy(params))
    assert snapshot(api, key) == before
    with pytest.raises((ValueError, RuntimeError)):
        direct(api.effects, **deepcopy(params))
    assert snapshot(open_editor_api(api.project_root), key) == before


@pytest.mark.parametrize("route", ["editor", "standalone"])
def test_preview_apply_and_undo_preserve_the_effect_and_its_material(project, route):
    key, material = linked_effect(project)
    original = snapshot(project, key)
    before = original["document"]["properties"]
    material_before = project.database.asset(material)
    if route == "editor":
        proposal = project.preview_ai_effect(key, EDIT, seed=13)
    else:
        proposal = propose_fx_from_prompt(EDIT, existing=deepcopy(before), seed=13)
    assert snapshot(project, key) == original
    assert proposal["safe_to_apply"] is True and proposal["seed"] == 13
    after = deepcopy(proposal["properties"])
    assert before["simulation"]["seed"] == 7 and after["simulation"]["seed"] == 13
    assert after["duration"] == 8.0 and after["loop"] is True
    assert after["emitters"][0]["renderers"][0]["material_asset_id"] == material
    colors = [module["parameters"]["color"] for emitter in after["emitters"]
              for module in emitter["modules"] if module["type"] == "initialize"]
    assert colors and all(color == [0.62, 0.15, 1.0, 1.0] for color in colors)
    assert all(any(module["type"] == "collision" for module in emitter["modules"]) for emitter in after["emitters"])
    wire = json.loads(json.dumps(proposal))
    if route == "editor":
        receipt = project.apply_ai_effect(key, wire)
    else:
        receipt = apply_fx_proposal(project.effects, key, wire)
    applied = assert_saved(project, key, original, after)
    assert receipt["asset_id"] == key and receipt["proposal_id"] == proposal["proposal_id"]
    assert receipt["before"] == before and receipt["properties"] == after
    assert receipt["before_fingerprint"] == proposal["source_fingerprint"] == effect_fingerprint(before)
    assert receipt["after_fingerprint"] == effect_fingerprint(after)
    fresh = open_editor_api(project.project_root)
    proof = json.loads(json.dumps(receipt))
    if route == "editor":
        restored = fresh.undo_ai_effect(key, proof)
    else:
        restored = undo_fx_proposal(fresh.effects, key, proof)
    assert restored == before
    assert_saved(fresh, key, applied, before)
    assert fresh.database.asset(material) == material_before


@pytest.mark.parametrize("method", [APPLY, UNDO])
@pytest.mark.parametrize("lost_reply", [False, True])
def test_reviewed_effect_edit_is_observable_without_repeating_the_writer(project, method, lost_reply, monkeypatch):
    params, expected = arguments(project, method, linked=not lost_reply)
    key = params["asset_id"]
    before = snapshot(project, key)
    approved = review(project, method, params)
    assert approved["ready"], approved
    assert "state:garden.reimport.v1" in approved["readers"]["create"]
    assert snapshot(project, key) == before
    execute = engine._handle_execute_dcc
    calls = []

    def submit(action, context, **options):
        calls.append(action["id"])
        result = execute(action, context, **options)
        if lost_reply:
            raise ConnectionError("Lost the reply after the effect edit")
        return result

    monkeypatch.setattr(engine, "_handle_execute_dcc", submit)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost_reply), result.get("error")
    saved = assert_saved(project, key, before, expected)
    assert saved["document"]["properties"]["simulation"]["seed"] == (13 if method == APPLY else 7)
    for _ in range(2):
        assert recover() == "postconditions_observed"
        assert snapshot(open_editor_api(project.project_root), key) == saved
    # Neither the completed journal nor the lost reply can credit another file
    # with the same bytes, even when the replacement preserves the mtime.
    path = saved["record"].source_path
    replace_identical(path if lost_reply else Path(str(path) + ".tcmeta"))
    peer = snapshot(project, key)
    assert peer["files"] != saved["files"]
    assert recover() != "postconditions_observed"
    assert snapshot(project, key) == peer and calls == ["create"]


@pytest.mark.parametrize("seed", [None, True, 13.0, "13"])
def test_seed_is_an_integer_in_both_the_preview_and_the_submitted_proposal(project, seed):
    params, _ = arguments(project, APPLY)
    key = params["asset_id"]
    before = snapshot(project, key)
    with pytest.raises((ValueError, TypeError)):
        project.preview_ai_effect(key, REPLACE, seed=seed)
    assert snapshot(project, key) == before
    params["proposal"]["seed"] = seed
    assert_rejected(project, APPLY, params)


@pytest.mark.parametrize("field,value", [
    ("safe_to_apply", False), pytest.param("safe_to_apply", "false", id="truthy"),
    ("safe_to_apply", 1), ("schema", "unrelated"), ("proposal_id", MISSING),
    ("asset_id", MISSING), ("source_revision", MISSING),
    ("seed", MISSING), ("source_fingerprint", MISSING), ("source_fingerprint", ""),
    ("source_fingerprint", "0" * 64), ("source_revision", "0" * 64),
    ("prompt", "A green explosion"), ("cost", {"status": "over_budget"}),
    ("diagnostics", [{"severity": "error"}]),
])
def test_inconsistent_preview_fields_cannot_authorize_a_write(project, field, value):
    params, _ = arguments(project, APPLY)
    proposal = params["proposal"]
    if value is MISSING:
        del proposal[field]
    else:
        proposal[field] = value
    assert_rejected(project, APPLY, params)


@pytest.mark.parametrize("case", ["graph_seed", "duration", "foreign_asset"])
def test_saved_graph_must_be_the_graph_requested_in_the_preview(project, case):
    params, _ = arguments(project, APPLY)
    graph = params["proposal"]["properties"]
    if case == "graph_seed":
        graph["simulation"]["seed"] = 699
    elif case == "duration":
        graph["duration"] = 3.5
    else:
        graph["emitters"][0]["renderers"][0]["texture_asset_id"] = "tc.asset.unknown"
    assert_rejected(project, APPLY, params)


@pytest.mark.parametrize("field,value", [
    ("schema", "unrelated"), ("before_fingerprint", MISSING), ("after_fingerprint", ""),
    ("publication_id", MISSING), ("publication_id", "0" * 32),
    ("proposal_id", "654e9975-4b50-43b9-8543-4ece17bcaf65"), ("asset_id", "tc.asset.unknown"),
])
def test_undo_requires_the_original_receipt_and_its_publication(project, field, value):
    params, _ = arguments(project, UNDO)
    receipt = params["receipt"]
    if value is MISSING:
        del receipt[field]
    else:
        receipt[field] = value
    assert_rejected(project, UNDO, params)


@pytest.mark.parametrize("case", ["wrong_after", "wrong_before", "rehashed_before"])
def test_undo_rejects_a_changed_graph_even_if_the_before_hash_is_recomputed(project, case):
    params, _ = arguments(project, UNDO)
    receipt = params["receipt"]
    if case == "wrong_after":
        receipt["properties"]["simulation"]["seed"] = 699
    else:
        receipt["before"]["simulation"]["seed"] = 699
        if case == "rehashed_before":
            receipt["before_fingerprint"] = effect_fingerprint(receipt["before"])
    assert_rejected(project, UNDO, params)


@pytest.mark.parametrize("method", [APPLY, UNDO])
def test_approval_is_bound_to_the_selected_effect_even_if_another_effect_has_identical_properties(project, method):
    params, _ = arguments(project, method)
    owner = params["asset_id"]
    other = project.create_effect_system("Twin", seed=7).asset_id
    if method == UNDO:
        project.apply_ai_effect(other, project.preview_ai_effect(other, REPLACE, seed=13))
    assert project.effect_properties(owner) == project.effect_properties(other)
    saved = snapshot(project, owner)
    params["asset_id"] = other
    assert_rejected(project, method, params)
    row = params["proposal" if method == APPLY else "receipt"]
    assert row["asset_id"] == owner
    row["asset_id"] = other
    assert_rejected(project, method, params)
    assert snapshot(project, owner) == saved


def test_a_later_identical_apply_cannot_reuse_an_earlier_undo_receipt(project):
    params, expected_original = arguments(project, UNDO)
    key = params["asset_id"]
    first = params["receipt"]
    assert project.undo_ai_effect(key, deepcopy(first)) == expected_original
    second = project.apply_ai_effect(key, project.preview_ai_effect(key, REPLACE, seed=13))
    assert first["before"] == second["before"] and first["properties"] == second["properties"]
    assert first["publication_id"] != second["publication_id"]
    assert_rejected(project, UNDO, params)
    assert project.undo_ai_effect(key, second) == expected_original


def test_editor_preview_expires_after_the_source_graph_round_trips(project):
    params, _ = arguments(project, APPLY)
    key, proposal = params["asset_id"], params["proposal"]
    receipt = project.apply_ai_effect(key, deepcopy(proposal))
    restored = project.undo_ai_effect(key, receipt)
    assert effect_fingerprint(restored) == proposal["source_fingerprint"]
    assert_rejected(project, APPLY, params)
    fresh = project.preview_ai_effect(key, REPLACE, seed=13)
    assert fresh["source_revision"] != proposal["source_revision"]
    assert project.apply_ai_effect(key, fresh)["properties"] == proposal["properties"]


def test_standalone_preview_without_source_properties_is_not_an_edit_approval(project):
    key = project.create_effect_system("Cloud", seed=7).asset_id
    proposal = propose_fx_from_prompt(REPLACE, seed=13)
    assert proposal["safe_to_apply"] is True
    assert_rejected(project, APPLY, {"asset_id": key, "proposal": proposal})


@pytest.mark.parametrize("changed", [False, True])
def test_undo_of_a_replaced_preset_still_needs_the_original_material(project, changed):
    key, material = linked_effect(project)
    original = snapshot(project, key)
    proposal = project.preview_ai_effect(key, REPLACE, seed=13)
    receipt = project.apply_ai_effect(key, proposal)
    applied = assert_saved(project, key, original, proposal["properties"], edges=())
    assert not project.database.referencer_edges(material)
    params = {"asset_id": key, "receipt": receipt}
    approved = review(project, UNDO, deepcopy(params))
    assert approved["ready"], approved
    path = project.database.asset(material).source_path
    if changed:
        replace_identical(path)
    peer = path.stat().st_ino, path.read_bytes()
    result, recover = dispatch(project, approved)
    if changed:
        assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
        assert snapshot(project, key) == applied
        assert_rejected(project, UNDO, params)
    else:
        assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
        assert_saved(project, key, applied, original["document"]["properties"], edges=original["edges"])
        assert project.database.referencer_edges(material) == ((key, "effect_material"),)
    assert (path.stat().st_ino, path.read_bytes()) == peer


@pytest.mark.parametrize("method", [APPLY, UNDO])
@pytest.mark.parametrize("change", ["graph", "document", "sidecar", "dependency", "material"])
def test_stale_approval_preserves_newer_work_after_reopen(project, method, change):
    params, _ = arguments(project, method, linked=change == "material")
    key = params["asset_id"]
    approved = review(project, method, deepcopy(params))
    assert approved["ready"], approved
    peer = open_editor_api(project.project_root)
    path = peer.database.asset(key).source_path
    if change == "graph":
        peer.effects.update(key, {"duration": 28.0})
    elif change == "dependency":
        linked = peer.create_material("NewMaterial").asset_id
        peer.database.set_dependencies(key, [(linked, "effect_material")])
    elif change == "material":
        (linked, _), = peer.database.dependency_edges(key)
        material = peer.database.asset(linked).source_path
        replace_identical(material)
        owner = material.stat().st_ino, material.read_bytes()
    else:
        replace_identical(path if change == "document" else Path(str(path) + ".tcmeta"))
    saved = snapshot(peer, key)
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"]
    assert recover() != "postconditions_observed"
    assert snapshot(open_editor_api(project.project_root), key) == saved
    assert_rejected(project, method, params)
    if change == "material":
        assert (material.stat().st_ino, material.read_bytes()) == owner


def test_reviewed_undo_of_a_new_effect_restores_the_editable_starter_after_reopen(project):
    creation = project.create_ai_effect("Cloud", REPLACE, seed=13)
    key, receipt = creation["asset_id"], creation["receipt"]
    before = snapshot(project, key)
    assert receipt["properties"] == before["document"]["properties"]
    assert receipt["before"]["preset"] == "sparks" and receipt["before"]["simulation"]["seed"] == 13
    fresh = open_editor_api(project.project_root)
    forged = deepcopy(receipt)
    forged["before"]["simulation"]["seed"] = 699
    forged["before_fingerprint"] = effect_fingerprint(forged["before"])
    assert_rejected(fresh, UNDO, {"asset_id": key, "receipt": forged})
    params = {"asset_id": key, "receipt": json.loads(json.dumps(receipt))}
    approved = review(fresh, UNDO, params)
    assert approved["ready"], approved
    assert "state:garden.reimport.v1" in approved["readers"]["create"]
    result, recover = dispatch(fresh, approved)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    assert_saved(project, key, before, receipt["before"])


@pytest.mark.parametrize("method", [APPLY, UNDO])
@pytest.mark.parametrize("sidecar", [False, True])
def test_rollback_inspects_the_whole_pair_before_restoring_either_member(project, method, sidecar, monkeypatch):
    import shutil

    from tech_connector.game_engine.assets.effect_edit_service import EffectEdit
    from tech_connector.services.project_edit.publication import RecoveryRequired

    params, _ = arguments(project, method)
    path = project.database.asset(params["asset_id"]).source_path
    identity = Path(str(path) + ".tcmeta")
    peer = {}
    check_inputs = EffectEdit.check_inputs

    def observe():
        return {p.name: (p.stat().st_ino, p.read_bytes()) for p in (path, identity)}

    def compete(plan, db):
        check_inputs(plan, db)
        if path.stat().st_ino == plan.before.files[0][0][1]:
            return
        target = identity if sidecar else path
        replica = target.with_suffix(".other")
        shutil.copy2(target, replica)
        target.rename(target.with_suffix(".retained"))
        replica.rename(target)
        peer.update(observe())
        raise ValueError("Lost the edit after both moves, before registration")

    monkeypatch.setattr(EffectEdit, "check_inputs", compete)
    with pytest.raises(RecoveryRequired):
        getattr(project, method)(**params)
    assert peer and observe() == peer
    for _ in range(2):
        fresh = open_editor_api(project.project_root)
        assert len(fresh.database.pending_imports(path)) == 1
        assert observe() == peer


@pytest.mark.parametrize("method", [APPLY, UNDO])
@pytest.mark.parametrize("field, value", [
    ("asset_id", "tc.asset.unrelated"), ("type_id", "tc.material"), ("source", "other.tcfx"),
])
def test_mismatched_sidecar_blocks_review_before_moving_the_source(project, method, field, value):
    params, _ = arguments(project, method)
    key = params["asset_id"]
    path = project.database.asset(key).source_path
    sidecar = Path(str(path) + ".tcmeta")
    identity = json.loads(sidecar.read_bytes())
    identity[field] = value
    sidecar.write_text(json.dumps(identity), encoding="utf-8")
    saved = [(p.stat().st_ino, p.read_bytes()) for p in (path, sidecar)]
    assert not review(project, method, params)["ready"]
    with pytest.raises(ValueError, match="asset identity"):
        getattr(project, method)(**params)
    assert saved == [(p.stat().st_ino, p.read_bytes()) for p in (path, sidecar)]
    assert not project.database.pending_imports()
