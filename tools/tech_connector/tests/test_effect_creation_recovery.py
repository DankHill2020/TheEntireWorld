"""Offline deterministic FX creation, reviewed publication and interruption tests."""
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.assets.effect_asset_service import (
    EFFECT_SYSTEM_SCHEMA, effect_system_defaults, estimate_effect_cost,
)
from tech_connector.game_engine.assets.effect_creation_service import EffectCreationReview, METHOD
from tech_connector.game_engine.authoring import ai_fx_creation_service as compiler
from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.project_edit import publication
from tech_connector.tests.test_asset_batch_recovery import dispatch
from tech_connector.tests.test_sequence_import_recovery import review
from tech_connector.tests.test_source_import_recovery import replace_identical


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    return open_editor_api(tmp_path / "Project")


def request(**changes):
    return {"name": "Study", "prompt": "blue sparks", "seed": 7, **changes}


def assert_blue_sparks(path):
    data = json.loads(path.read_bytes())
    assert data["schema"] == EFFECT_SYSTEM_SCHEMA and data["type_id"] == "tc.effect_system"
    assert data["name"] == "Study"
    values = data["properties"]
    assert values["preset"] == "ai_authored" and values["simulation"]["seed"] == 7
    colors = [m["parameters"]["color"] for e in values["emitters"]
              for m in e["modules"] if m["type"] == "initialize"]
    assert colors and all(color == [0.08, 0.35, 1.0, 1.0] for color in colors)
    return values


@pytest.mark.parametrize("lost", [False, True])
def test_blue_sparks_review_publishes_only_final_properties_once(project, monkeypatch, lost):
    approved = review(project, METHOD, request())
    assert approved["ready"], approved
    assert "state:garden.creation.v1" in approved["readers"]["create"]
    assert not project.database.asset_ids() and not (project.project_root / "Assets").exists()
    execute = engine._handle_execute_dcc
    write = publication.write_reviewed_file
    calls, saved = [], []

    def observe(path, before, after):
        write(path, before, after)
        saved.append((path, before, after))

    def submit(action, context, **options):
        calls.append(action["id"])
        value = execute(action, context, **options)
        if lost:
            raise ConnectionError("Lost reply after effect publication")
        return value

    monkeypatch.setattr(publication, "write_reviewed_file", observe)
    monkeypatch.setattr(engine, "_handle_execute_dcc", submit)
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] == (not lost), result.get("error")
    record, = project.database.list_assets()
    path = record.source_path
    assert path == project.project_root / "Assets/Effects/Study.tcfx"
    assert record.revision == 1 and not project.database.dependency_edges(record.asset_id)
    assert [item[0] for item in saved] == [path, Path(str(path) + ".tcmeta")]
    assert all(before is None and file.read_bytes() == data for file, before, data in saved)
    values = assert_blue_sparks(path)
    for _ in range(2):
        fresh = open_editor_api(project.project_root)
        assert fresh.effect_properties(record.asset_id) == values
        assert not fresh.database.pending_asset_sets() and not fresh.database.derived_artifacts(record.asset_id)
        assert recover() == "postconditions_observed"
    assert calls == ["create"]


@pytest.mark.parametrize("changes", [
    {"prompt": ""}, {"prompt": " \n "}, {"prompt": None}, {"prompt": {"color": "blue"}},
    {"name": ""}, {"name": 2}, {"folder": ""}, {"folder": "../Outside"}, {"folder": ".tech_connector"},
    {"platform": ""}, {"platform": 7}, {"quality": "unknown"}, {"quality": False},
    {"seed": True}, {"seed": "7"}, {"seed": 2.5}, {"asset_id": "tc.asset.unknown"},
])
def test_malformed_request_never_creates_a_starter(project, changes):
    params = request(**changes)
    assert not review(project, METHOD, params)["ready"]
    with pytest.raises((ValueError, TypeError)):
        project.create_ai_effect(**params)
    assert not project.database.asset_ids() and not project.database.pending_asset_sets()
    assert not (project.project_root / "Assets").exists()
    assert not project.effects.operations.can_undo


@pytest.mark.parametrize("prompt,quality,platform", [
    ("One-shot cyan explosion with collision lasting for 2.5 seconds", "high", "desktop"),
    ("Dense cinematic fog", "mobile", "android"),
    ("Make this effect purple, subtle, looping, and lasting for 8 seconds", "medium", "desktop"),
    ("Chain lightning #4488cc for CPU", "cinematic", "desktop"),
    ("Large meteor", "low", "desktop"),
])
def test_direct_editable_receipt_matches_the_existing_preview_and_undo_contract(project, prompt, quality, platform):
    params = request(prompt=prompt, quality=quality, platform=platform)
    starter = json.loads(json.dumps(effect_system_defaults(preset="sparks", quality=quality, seed=7)))
    expected = compiler.propose_fx_from_prompt(prompt, existing=starter, platform=platform, quality=quality, seed=7)
    result = project.create_ai_effect(**params)
    key = result["asset_id"]
    proposal, receipt = result["proposal"], result["receipt"]
    assert proposal == {**expected, "proposal_id": proposal["proposal_id"]}
    assert receipt["proposal_id"] == proposal["proposal_id"] and receipt["asset_id"] == key
    assert receipt["before"] == starter
    assert receipt["before_fingerprint"] == proposal["source_fingerprint"] == compiler.effect_fingerprint(starter)
    graph = project.effect_properties(key)
    assert graph == proposal["properties"] == receipt["properties"]
    assert compiler.effect_fingerprint(graph) == receipt["after_fingerprint"]
    assert estimate_effect_cost(graph, quality=quality).to_dict() == proposal["cost"]
    assert project.database.asset(key).revision == 1
    assert project.undo_ai_effect(key, receipt) == starter
    assert project.effect_properties(key) == starter


@pytest.mark.parametrize("words,preset", compiler._INTENT_PRESETS)
def test_preset_inventory_is_compatible_with_the_editor_compiler(project, words, preset):
    prompt = words[0]
    expected = compiler.propose_fx_from_prompt(prompt, existing=effect_system_defaults(), seed=7)
    assert expected["preset_basis"] == preset
    if not expected["safe_to_apply"]:
        with pytest.raises(ValueError):
            project.create_ai_effect(**request(prompt=prompt))
        assert not project.database.asset_ids()
        return
    actual = project.create_ai_effect(**request(prompt=prompt))
    assert actual["proposal"]["properties"] == expected["properties"]
    assert project.effect_properties(actual["asset_id"]) == expected["properties"]


def test_native_undo_redo_restores_complete_effect_and_original_id(project):
    params = request(prompt="An intense looping purple explosion lasting 3 seconds with collision",
                     folder="Assets/Impact")
    outcome = execute_native_editor_operation(str(project.project_root), project.database, "native." + METHOD, params)
    assert outcome["verified"] and outcome["undo_available"], outcome
    key = outcome["result"]["asset_id"]
    path = project.database.asset(key).source_path
    assert path == project.project_root / "Assets/Impact/Study.tcfx"
    sidecar = Path(str(path) + ".tcmeta")
    originals = path.read_bytes(), sidecar.read_bytes()
    graph = project.effect_properties(key)
    assert graph["duration"] == 3.0 and graph["loop"] is True
    assert len(graph["emitters"]) >= 3 and all(row["loop"] for row in graph["emitters"])
    assert all(any(m["type"] == "collision" for m in row["modules"]) for row in graph["emitters"])
    assert outcome["result"]["proposal"]["preset_basis"] == "explosion"
    assert outcome["result"]["receipt"]["properties"] == graph
    journal = NativeEditorUndoJournal(project.project_root, project.database)
    assert journal.undo(outcome["undo_token"])["verified"]
    assert not project.database.asset_ids() and not path.exists() and not sidecar.exists()
    assert journal.redo(outcome["undo_token"])["verified"]
    assert project.database.asset_ids() == (key,) and project.effect_properties(key) == graph
    assert (path.read_bytes(), sidecar.read_bytes()) == originals


@pytest.mark.parametrize("mode", ["exception", "budget", "diagnostics", "safe", "preset", "color", "seed", "asset"])
def test_writer_deviations_are_rejected_without_any_publication(project, monkeypatch, mode):
    approved = review(project, METHOD, request())
    assert approved["ready"]
    propose = compiler.propose_fx_from_prompt

    def changed(*args, **kwargs):
        if mode == "exception":
            raise ValueError("Proposal interrupted")
        item = propose(*args, **kwargs)
        if mode == "budget":
            item["cost"]["status"] = "over_budget"
        elif mode == "diagnostics":
            item["diagnostics"].append({"severity": "error"})
        elif mode == "safe":
            item["safe_to_apply"] = False
        elif mode == "preset":
            item["preset_basis"] = "portal"
        elif mode == "color":
            item["properties"]["emitters"][0]["modules"][0]["parameters"]["color"] = [0.0] * 4
        elif mode == "seed":
            item["properties"]["simulation"]["seed"] = 654
        elif mode == "asset":
            item["properties"]["emitters"][0]["renderers"][0]["mesh_asset_id"] = "tc.asset.unknown"
        return item

    monkeypatch.setattr(compiler, "propose_fx_from_prompt", changed)
    with pytest.raises(ValueError):
        project.create_ai_effect(**request())
    result, recover = dispatch(project, approved)
    assert not result["acceptance"]["verified"] and recover() != "postconditions_observed"
    assert not project.database.asset_ids() and not (project.project_root / "Assets").exists()


@pytest.mark.parametrize("prompt,field", [
    ("blue sparks", "color"), ("#bc9144 sparks", "color"), ("dense sparks", "density"),
    ("sparse explosion", "density"), ("sparks lasting 9 seconds", "duration"),
    ("sparks with bounce", "collision"),
])
def test_independent_features_reject_missing_prompt_fields_during_preflight(project, monkeypatch, prompt, field):
    monkeypatch.setattr(compiler, "_apply_prompt_modifiers", lambda *_: None)
    assert not review(project, METHOD, request(prompt=prompt))["ready"]
    with pytest.raises(ValueError, match=field):
        project.create_ai_effect(**request(prompt=prompt))
    assert not project.database.asset_ids()


def test_same_graph_does_not_transfer_an_approval_or_proposal_identity(project, monkeypatch):
    first = EffectCreationReview(project.project_root, METHOD, request())
    again = EffectCreationReview(project.project_root, METHOD, request(), first.publication)
    assert first.expected() == again.expected() and first.matches_result(again.conversion)
    another = EffectCreationReview(project.project_root, METHOD, request())
    assert first.proposal_id != another.proposal_id
    equivalent = request(prompt="Please create blue sparks")
    changed = EffectCreationReview(project.project_root, METHOD, equivalent, first.publication)
    assert first.documents == changed.documents and first.expected() != changed.expected()
    def wrong(*args, **kwargs):
        pytest.fail("A changed request reached the effect compiler.")

    monkeypatch.setattr(compiler, "propose_fx_from_prompt", wrong)
    for params in (equivalent, request(folder="Assets/Impact"), request(seed=17)):
        with pytest.raises(ValueError, match="reviewed creation"), first.guard():
            project.create_ai_effect(**params)
    assert not project.database.asset_ids()


@pytest.mark.parametrize("cut", ["effect", "sidecar", "registry"])
@pytest.mark.parametrize("peer", [False, True])
def test_interrupted_save_only_cleans_provably_owned_files(project, cut, peer, monkeypatch):
    from tech_connector.game_engine.assets.asset_database_service import _RecoveryBatch

    approved = review(project, METHOD, request())
    assert approved["ready"]
    write, register = publication.write_reviewed_file, _RecoveryBatch.record_publication
    saved, stops = [], []

    def interrupt():
        stops.append(cut)
        if peer:
            saved[0].write_bytes(b"artist revision")
        raise InterruptedError("Interrupted effect creation")

    def save(path, before, after):
        write(path, before, after)
        saved.append(path)
        if len(saved) == 1:
            assert_blue_sparks(path)
        if len(saved) == {"effect": 1, "sidecar": 2}.get(cut):
            interrupt()

    def stop(batch, marker, revision):
        register(batch, marker, revision)
        if cut == "registry":
            row, = batch.list_assets()
            assert row.source_path == saved[0]
            interrupt()

    monkeypatch.setattr(publication, "write_reviewed_file", save)
    monkeypatch.setattr(_RecoveryBatch, "record_publication", stop)
    result, recover = dispatch(project, approved)
    assert stops == [cut] and len(saved) == (1 if cut == "effect" else 2)
    assert not result["acceptance"]["verified"] and not project.database.asset_ids()
    assert project.database.pending_asset_sets() and recover() != "postconditions_observed"
    for _ in range(2):
        fresh = open_editor_api(project.project_root)
        assert not fresh.database.asset_ids()
        if peer:
            assert fresh.database.creation_recovery_pending and saved[0].read_bytes() == b"artist revision"
        else:
            assert not any(path.exists() for path in saved) and not fresh.database.pending_asset_sets()


@pytest.mark.parametrize("part", ["effect", "sidecar"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_foreign_effect_or_sidecar_is_never_claimed(project, part, when):
    approved = review(project, METHOD, request())
    assert approved["ready"]
    path = project.project_root / "Assets/Effects/Study.tcfx"
    if part == "sidecar":
        path = Path(str(path) + ".tcmeta")
    if when == "before":
        path.parent.mkdir(parents=True)
        path.write_bytes(b"artist revision")
    result, recover = dispatch(project, approved)
    if when == "before":
        assert not result["acceptance"]["verified"] and not project.database.asset_ids()
        assert path.read_bytes() == b"artist revision"
    else:
        assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
        replace_identical(path)
    initial = path.stat().st_ino, path.read_bytes()
    assert recover() != "postconditions_observed"
    assert (path.stat().st_ino, path.read_bytes()) == initial


@pytest.mark.parametrize("change", ["graph", "effect", "sidecar"])
def test_direct_undo_does_not_discard_a_newer_edit(project, change):
    result = project.create_ai_effect(**request())
    key = result["asset_id"]
    path = project.database.asset(key).source_path
    sidecar = Path(str(path) + ".tcmeta")
    if change == "graph":
        open_editor_api(project.project_root).effects.update(key, {"duration": 12.0})
        with pytest.raises(RuntimeError, match="newer edits"):
            project.undo_ai_effect(key, result["receipt"])
    else:
        replace_identical(path if change == "effect" else sidecar)
    record = project.database.asset(key)
    initial = [(item.stat().st_ino, item.read_bytes()) for item in (path, sidecar)]
    with pytest.raises(ValueError):
        project.effects.operations.undo_last()
    assert project.database.asset(key) == record
    assert [(item.stat().st_ino, item.read_bytes()) for item in (path, sidecar)] == initial


def test_direct_asset_undo_removes_only_this_creation(project):
    first = project.create_ai_effect(**request())
    second = project.create_ai_effect(**request(name="Second"))
    path = project.database.asset(second["asset_id"]).source_path
    project.effects.operations.undo_last()
    assert project.database.asset_ids() == (first["asset_id"],)
    assert not path.exists() and not Path(str(path) + ".tcmeta").exists()
    assert project.effect_properties(first["asset_id"]) == first["receipt"]["properties"]


@pytest.mark.parametrize("mutation", ["drop_color", "ignore_color_name", "dangling_dependency"])
def test_bad_shared_compiler_output_fails_before_publication(project, monkeypatch, mutation):
    apply = compiler._apply_prompt_modifiers

    def changed(graph, text, decisions):
        apply(graph, text, decisions)
        emitter = graph["emitters"][0]
        if mutation == "drop_color":
            for module in emitter["modules"]:
                module["parameters"].pop("color", None)
        else:
            emitter["renderers"][0]["texture_asset_id"] = "unregistered-texture"

    if mutation == "ignore_color_name":
        monkeypatch.setattr(compiler, "_prompt_color", lambda text: None)
    else:
        monkeypatch.setattr(compiler, "_apply_prompt_modifiers", changed)
    assert not review(project, METHOD, request())["ready"]
    with pytest.raises(ValueError, match="color|dependency"):
        project.create_ai_effect(**request())
    assert not project.database.asset_ids() and not project.database.pending_asset_sets()


def test_recovery_does_not_accept_a_later_registered_graph(project):
    approved = review(project, METHOD, {"name": "Study", "prompt": "blue sparks"})
    result, recover = dispatch(project, approved)
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    key, = project.database.asset_ids()
    assert project.effect_properties(key)["simulation"]["seed"] == 1
    changed = open_editor_api(project.project_root).effects.update(key, {"duration": 28.0})
    assert recover() != "postconditions_observed"
    assert project.effect_properties(key) == changed and changed["duration"] == 28.0
