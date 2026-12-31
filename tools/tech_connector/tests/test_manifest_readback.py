"""Independent source, publication, and restart checks for the three Garden manifests."""
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.integration import manifest_readback as manifests
from tech_connector.game_engine.integration import shipping_package_service as shipping
from tech_connector.services.project_edit import publication


@pytest.fixture(params=["create_shipping_package_manifest", "create_symbol_manifest", "create_release_channel_manifest"])
def request_data(tmp_path, request):
    api = open_editor_api(tmp_path)
    op = request.param
    package = tmp_path / "staged"
    package.mkdir()
    source = package / "Scene.PDB"
    source.write_bytes(b"first")
    nested = package / "textures"
    nested.mkdir()
    (nested / "empty.bin").touch()
    (nested / "assets.map").write_bytes(b"second")
    settings = dict(product_id="catalog", version="1.5.0")
    if op == "create_shipping_package_manifest":
        params = dict(package_directory=str(package), **settings)
    elif op == "create_symbol_manifest":
        params = dict(build_directory=str(package), build_id="beta", **settings)
    else:
        package_info = shipping.create_shipping_package_manifest(package, **settings)
        params = dict(package_manifest=package_info["manifest_path"], channel="beta",
                      rollout_salt="private-release-salt", rollout_percent=12.5)
    return op, params, getattr(api, op), source


def _projection(row):
    return {key: value for key, value in row.items() if key != "sha256"}


def test_recover_without_receipt_and_reject_drift(tmp_path, request_data):
    op, params, invoke, source = request_data
    before = manifests.read(tmp_path, params, "editor." + op)
    path = Path(before["path"])
    assert not before["exists"] and before["sha256"] == "" and not path.exists()
    expected = manifests.expected(before, params, op)
    with pytest.raises(InterruptedError), manifests.guard(tmp_path, params, op, before):
        invoke(**params)
        raise InterruptedError("acknowledgement lost")
    after = manifests.read(tmp_path, params, op)
    assert after["sha256"] and _projection(after) == expected
    assert "private-release-salt" not in json.dumps(after)
    document = json.loads(path.read_text(encoding="utf-8"))
    if op == "create_symbol_manifest":
        assert {item["path"] for item in document["symbols"]} == {"Scene.PDB", "textures/assets.map"}
    elif op == "create_shipping_package_manifest":
        assert {item["path"] for item in document["files"]} == {
            "Scene.PDB", "textures/assets.map", "textures/empty.bin"}
        assert shipping.verify_shipping_package(path.parent)["checks"]["all_hashes_match"]
    else:
        assert document["rollout_percent"] == 12.5
    with manifests.guard(tmp_path, params, op, after):
        invoke(**params)
    assert _projection(manifests.read(tmp_path, params, op)) == expected
    original = path.read_bytes()
    document["product_id"] = "another"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert _projection(manifests.read(tmp_path, params, op)) != expected
    path.write_bytes(original)
    source.write_bytes(b"third")
    if op == "create_release_channel_manifest":
        with pytest.raises(ValueError, match="does not match"):
            manifests.read(tmp_path, params, op)
    else:
        assert _projection(manifests.read(tmp_path, params, op)) != expected


def test_changed_input_during_dispatch_prevents_publication(tmp_path, request_data):
    op, params, invoke, source = request_data
    before = manifests.read(tmp_path, params, op)
    with pytest.raises(ValueError), manifests.guard(tmp_path, params, op, before):
        source.write_bytes(b"drift")
        invoke(**params)
    assert not Path(before["path"]).exists()


@pytest.mark.parametrize("overwrite", [False, True])
def test_competing_publication_survives_last_moment_race(tmp_path, request_data, overwrite, monkeypatch):
    op, params, invoke, _ = request_data
    if overwrite:
        invoke(**params)
    before = manifests.read(tmp_path, params, op)
    original_write = publication.write_reviewed_file

    def race(path, old, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"competing writer")
        original_write(path, old, data)

    monkeypatch.setattr(publication, "write_reviewed_file", race)
    with pytest.raises(OSError), manifests.guard(tmp_path, params, op, before):
        invoke(**params)
    assert Path(before["path"]).read_bytes() == b"competing writer"
    current = manifests.read(tmp_path, params, op)
    assert not current["content"]
    with pytest.raises(ValueError, match="unrelated"), manifests.guard(tmp_path, params, op, current):
        pytest.fail("Must not overwrite unrelated content")


def test_independent_inventory_rejects_incomplete_writer(tmp_path, monkeypatch):
    package = tmp_path / "staged"
    package.mkdir()
    (package / "level.bin").write_bytes(b"level")
    params = dict(package_directory=str(package), product_id="demo", version="1.0.0")
    op = "create_shipping_package_manifest"
    monkeypatch.setattr(shipping, "_package_files", lambda *_: ())
    before = manifests.read(tmp_path, params, op)
    with pytest.raises(ValueError, match="payload"), manifests.guard(tmp_path, params, op, before):
        shipping.create_shipping_package_manifest(**params)
    assert not Path(before["path"]).exists()


def test_nested_review_cannot_replace_or_consume_the_approval_twice(tmp_path, request_data):
    op, params, invoke, _ = request_data
    before = manifests.read(tmp_path, params, op)
    with manifests.guard(tmp_path, params, op, before):
        with manifests.guard(tmp_path, params, "editor." + op, before):
            invoke(**params)
        after = manifests.read(tmp_path, params, op)
        with pytest.raises(ValueError, match="outer review"), manifests.guard(tmp_path, params, op, after):
            pytest.fail("A nested approval must not accept changed state")
        with pytest.raises(ValueError, match="repeated publication"):
            invoke(**params)
        assert manifests.read(tmp_path, params, op) == after


def test_reject_misdirected_output_and_mismatched_settings(tmp_path):
    package = tmp_path / "build"
    package.mkdir()
    op = "create_symbol_manifest"
    api = open_editor_api(tmp_path)
    params = dict(build_directory=str(package), product_id="demo", version="1.0.0", build_id="1")
    for target in ("relative.json", tmp_path / ".." / "outside.json", tmp_path.parent / "outside.json"):
        with pytest.raises(ValueError):
            manifests.read(tmp_path, dict(params, output_path=target), op)
    before = manifests.read(tmp_path, params, op)
    for replacement in ({"version": "1.1.0"}, {"build_id": "2"}):
        with pytest.raises(ValueError), manifests.guard(tmp_path, params, op, before):
            api.create_symbol_manifest(**{**params, **replacement})
    assert not Path(before["path"]).exists()


@pytest.mark.parametrize("method,params", [
    ("create_template_playtest_session", {"template_id": "actor", "player_id": "offline"}),
    ("create_animation_fx_human_review", {"build_id": "offline", "participant_id": "offline",
                                          "scenario": "new effect"}),
    ("create_template_playtest_campaign", {"sessions_per_template": 2}),
    ("create_combat_playtest_campaign", {"sessions_per_template": 3}),
])
@pytest.mark.parametrize("event", ["reply_lost", "race", "wrong_output", "edit"])
def test_empty_collection_publication_has_one_auditable_identity(tmp_path, monkeypatch, method, params, event):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import prepare_submission, reconcile

    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    root = tmp_path / "project"
    api = open_editor_api(root)
    args = {"host": "tech_connector", "operation": "editor." + method, "params": params}
    plan = {"host_session_snapshot": {"host": "tech_connector", "project_dir": str(root)},
            "actions": [{"id": "create", "type": "execute_dcc", "args": args}]}
    review = prepare_submission(plan, project_root=str(root))
    assert review["ready"] and "state:garden.document.v1" in review["readers"]["create"], review
    graph = review["graph"]
    reservation = graph["reviewed_document_versions"]["create"]
    assert set(reservation) == {"original", "publication_id", "expected"}
    path = manifests.CollectionPlan(root, method, params, reservation["publication_id"]).target[0]
    assert not path.exists()
    calls = []
    execute = engine._handle_execute_dcc
    publish = publication.write_reviewed_file

    def handler(action, context, **opts):
        if action["type"] == "query_dcc":
            return execute(action, context, **opts)
        calls.append(action["id"])
        result = execute(action, context, **opts)
        if event == "reply_lost":
            raise InterruptedError("Exit before returning the saved record")
        return result

    def competing_write(target, original, data):
        target.write_bytes(b"artist")
        publish(target, original, data)

    def incorrect(path, doc, writer):
        doc["ratings"] = {"invalid": 1}
        save(path, doc, writer)

    def context():
        return engine.ExecutionContext(project_root=str(root), approved=True, policy=review["policy"])

    monkeypatch.setattr(engine, "_handle_execute_dcc", handler)
    save = manifests.publish_collection
    if event == "race":
        monkeypatch.setattr(publication, "write_reviewed_file", competing_write)
    if event == "wrong_output":
        monkeypatch.setattr(manifests, "publish_collection", incorrect)
    result = engine.ActionExecutionEngine().execute_plan(graph, context())

    def recover():
        report = reconcile(engine.ActionExecutionEngine(), graph, context(), review["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"] and calls == ["create"]
        return report["status"]

    assert result["acceptance"]["verified"] == (event == "edit"), result.get("action_statuses")
    if event in {"race", "wrong_output"}:
        assert recover() != "postconditions_observed"
        if event == "race":
            assert path.read_bytes() == b"artist"
        else:
            assert not path.exists()
        return
    assert path.is_file() and recover() == "postconditions_observed"
    body = json.loads(path.read_bytes())
    if "campaign" in method:
        assert body["publication_id"] == reservation["publication_id"]
        assert body["required_session_count"] == len(body["templates"]) * params["sessions_per_template"]
        assert ("required_observations" in body) == ("combat" in method)
    else:
        assert body["session_id"] == path.stem and not body.get("ratings") and not body.get("events")
        assert not body.get("participant_attestation")
    if event == "edit":
        import os
        stamp = path.stat()
        replacement = path.with_suffix(".competing")
        replacement.write_bytes(path.read_bytes())
        os.utime(replacement, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        replacement.replace(path)
        assert path.stat().st_ino != stamp.st_ino
        assert recover() != "postconditions_observed"
    body["notes"] = "subsequent participant edit"
    later = json.dumps(body).encode()
    path.write_bytes(later)
    assert recover() != "postconditions_observed" and path.read_bytes() == later
    assert not api.database.list_assets()
