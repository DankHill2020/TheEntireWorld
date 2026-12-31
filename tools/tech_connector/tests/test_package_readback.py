"""Reviewed exports are verified from the whole package, including lost replies."""
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets import package_readback as packages
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.assets.asset_export_service import AssetExportService
from tech_connector.models import constants
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.submission_recovery import prepare_submission, reconcile


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path / "history")
    api = open_editor_api(tmp_path / "project")
    source = api.project_root / "triangle.obj"
    source.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    other = source.with_name("second.obj")
    other.write_bytes(source.read_bytes())
    api.second = api.database.register_asset(other, "tc.static_mesh")
    api.first = api.database.register_asset(source, "tc.static_mesh",
                                            dependencies=[(api.second.asset_id, "linked")])
    return api


def plan(api, target="generic", *, bulk=False, closed=True):
    options = {"destination": str(api.project_root / "Export"), "target": target, "include_dependencies": closed}
    params = {"asset_ids": [api.first.asset_id]}
    if bulk:
        params.update(operation="export", options=options)
    else:
        params.update(options)
    args = {"host":"tech_connector", "operation":"editor.execute_bulk_asset_operation" if bulk else "editor.export_assets",
            "params":params}
    return {"host_session_snapshot":{"host":"tech_connector","project_dir":str(api.project_root)},
            "actions":[{"id":"publish","type":"execute_dcc","args":args}]}


def prepare(api, **options):
    prepared = prepare_submission(plan(api, **options), project_root=str(api.project_root))
    assert prepared["ready"], prepared
    assert prepared["readers"]["publish"] == ["state:garden.package.v1"]
    return prepared


def dispatch(api, prepared):
    runner = engine.ActionExecutionEngine()
    def context():
        return engine.ExecutionContext(project_root=str(api.project_root), approved=True, policy=prepared["policy"])

    response = runner.execute_plan(prepared["graph"], context())

    def recover():
        report = reconcile(engine.ActionExecutionEngine(), prepared["graph"], context(), prepared["submission_id"])
        assert not report["writes_dispatched"] and not report["replay_authorized"]
        return report["status"]

    return response, recover


@pytest.mark.parametrize("provider", ["generic", "blender", "maya", "unreal", "unity", "houdini"])
@pytest.mark.parametrize("bulk", [False, True])
def test_complete_package_and_fresh_observation(project, provider, bulk):
    prepared = prepare(project, target=provider, bulk=bulk)
    result, recover = dispatch(project, prepared)
    assert result["acceptance"]["verified"], (result.get("error"), result.get("validation"), result.get("action_statuses"))
    root = project.project_root / "Export"
    data = json.loads((root / "tech_connector_export.json").read_bytes())
    assert [row["asset_id"] for row in data["assets"]] == [project.second.asset_id, project.first.asset_id]
    assert data["publication_id"] == prepared["policy"]["reviewed_document_versions"]["publish"]["publication_id"]
    assert data["target"] == provider and data["conversion_ready"]
    assert recover() == "postconditions_observed"
    (root / "Content" / "second.obj").write_bytes(b"foreign edit")
    assert recover() != "postconditions_observed"


@pytest.mark.parametrize("tamper", [
    "lost_reply", "content_missing", "sidecar", "manifest", "report", "adapter", "extra_file",
    "empty_folder", "changed_source", "changed_dependencies", "changed_revision",
])
def test_recovery_only_accepts_the_complete_published_revision(project, monkeypatch, tamper):
    prepared = prepare(project, target="unreal")
    execute = engine._handle_execute_dcc
    calls = []

    def interrupted(action, context, **options):
        execute(action, context, **options)
        calls.append(action["id"])
        raise ConnectionError("Lost contact after publication.")

    monkeypatch.setattr(engine, "_handle_execute_dcc", interrupted)
    result, recover = dispatch(project, prepared)
    assert not result["acceptance"]["verified"]
    root = project.project_root / "Export"
    if tamper == "lost_reply":
        assert recover() == "postconditions_observed"
    elif tamper == "content_missing":
        (root / "Content" / "second.obj").unlink()
    elif tamper == "sidecar":
        (root / "Content" / "second.obj.tcmeta").write_text("{}")
    elif tamper == "manifest":
        path = root / "tech_connector_export.json"
        manifest = json.loads(path.read_bytes())
        manifest["publication_id"] = "a" * 32
        path.write_text(json.dumps(manifest, indent=2, sort_keys=True))
    elif tamper == "report":
        (root / "conversion_report.json").write_text("{}")
    elif tamper == "adapter":
        (root / "ImportToUnreal.py").write_text("# replaced")
    elif tamper == "extra_file":
        (root / "Content" / "another.obj").write_bytes(b"other")
    elif tamper == "empty_folder":
        (root / "unexpected").mkdir()
    elif tamper == "changed_source":
        project.second.source_path.write_bytes(b"not reviewed")
    elif tamper == "changed_dependencies":
        project.database.set_dependencies(project.first.asset_id, [])
    elif tamper == "changed_revision":
        source = project.first.source_path
        temporary = source.with_suffix(".new")
        temporary.write_bytes(source.read_bytes())
        temporary.replace(source)
    assert (recover() == "postconditions_observed") is (tamper == "lost_reply")
    assert calls == ["publish"]


@pytest.mark.parametrize("scenario", ["absent_input", "existing_empty", "foreign", "missing_sidecar",
                                      "wrong_type", "stale_source", "redirect", "unreviewed_branch"])
def test_review_rejects_unknown_sources_or_occupied_destinations(project, scenario):
    graph = plan(project)
    args = graph["actions"][0]["args"]
    params = args["params"]
    target = Path(params["destination"])
    sidecar = Path(str(project.first.source_path) + ".tcmeta")
    if scenario == "absent_input":
        params["asset_ids"].append("not_a_registered_id")
    elif scenario == "existing_empty":
        target.mkdir()
    elif scenario == "foreign":
        target.mkdir()
        (target / "owned").write_text("other")
    elif scenario == "missing_sidecar":
        sidecar.unlink()
    elif scenario == "wrong_type":
        content = json.loads(sidecar.read_bytes())
        content["type_id"] = "tc.motion"
        sidecar.write_text(json.dumps(content))
    elif scenario == "stale_source":
        project.first.source_path.write_bytes(b"changed")
    elif scenario == "redirect":
        params["destination"] = str(project.project_root / ".." / "elsewhere")
    elif scenario == "unreviewed_branch":
        args.update(operation="editor.execute_bulk_asset_operation",
                    params={"operation":"rename","asset_ids":[project.first.asset_id],"options":{}})
    result = prepare_submission(graph, project_root=str(project.project_root))
    assert not result["ready"]
    assert not (target / "Content").exists()


@pytest.mark.parametrize("event", ["partial", "dependency", "source", "stage", "destination", "empty_destination"])
def test_interrupted_export_cannot_publish_over_other_work(project, monkeypatch, event):
    prepared = prepare(project)
    target = project.project_root / "Export"
    publish = packages._publish_directory
    export = AssetExportService._export_package

    def stage(self, *args, **kwargs):
        receipt = export(self, *args, **kwargs)
        if event == "partial":
            raise InterruptedError("Interrupted before publication")
        if event == "stage":
            (receipt.destination / "Content" / "second.obj").write_bytes(b"corrupted")
        if event == "source":
            project.second.source_path.write_bytes(b"changed while staging")
        return receipt

    def race(stage, destination):
        if event in {"destination", "empty_destination"}:
            destination.mkdir()
            if event == "destination":
                (destination / "other").write_text("owned by someone else")
        publish(stage, destination)

    if event == "dependency":
        monkeypatch.setattr(AssetExportService, "_dependency_closure", lambda self, roots: roots)
    monkeypatch.setattr(packages, "_publish_directory", race)
    monkeypatch.setattr(AssetExportService, "_export_package", stage)
    result, recover = dispatch(project, prepared)
    assert not result["acceptance"]["verified"]
    assert recover() != "postconditions_observed"
    assert not list(project.project_root.glob(".tc-export-*"))
    if event == "destination":
        assert (target / "other").read_text() == "owned by someone else"
    elif event == "empty_destination":
        assert target.is_dir() and not list(target.iterdir())
    else:
        assert not target.exists()


def test_occupied_destination_is_not_traversed_at_review(project, monkeypatch):
    def unexpected_scan(*args):
        pytest.fail("An occupied export destination must be rejected without scanning it")

    (project.project_root / "Export").mkdir()
    monkeypatch.setattr(packages, "_observed", unexpected_scan)
    result = prepare_submission(plan(project), project_root=str(project.project_root))
    assert not result["ready"]


def test_staged_edit_during_last_input_check_prevents_publication(project, monkeypatch):
    prepared = prepare(project)
    original = packages.read
    changed = []

    def concurrent_edit(*args, **kwargs):
        state = original(*args, **kwargs)
        for asset in project.project_root.glob(".tc-export-*/payload/Content/second.obj"):
            asset.write_bytes(b"replacement after package verification")
            changed.append(asset)
        return state

    monkeypatch.setattr(packages, "read", concurrent_edit)
    result, recover = dispatch(project, prepared)
    assert changed and not result["acceptance"]["verified"]
    assert not (project.project_root / "Export").exists()
    assert recover() != "postconditions_observed"


def test_review_cannot_be_reused_for_a_different_bulk_action(project):
    args = plan(project, bulk=True)["actions"][0]["args"]
    op, params = args["operation"], args["params"]
    original = packages.read(project.project_root, params, op)
    with packages.guard(project.project_root, params, op, original, "unique"):
        package = packages.current_export()
        with pytest.raises(ValueError, match="Only the export branch"):
            package.require_match("execute_bulk_asset_operation", dict(params, operation="rename"))
        with pytest.raises(ValueError, match="another operation"):
            package.require_match("execute_bulk_asset_operation", dict(params, asset_ids=[project.second.asset_id]))


def test_explicit_single_asset_export_omits_dependencies_and_preserves_source(project):
    before = project.second.source_path.read_bytes()
    result, recover = dispatch(project, prepare(project, closed=False))
    assert result["acceptance"]["verified"] and recover() == "postconditions_observed"
    root = project.project_root / "Export"
    assert not (root / "Content" / "second.obj").exists()
    manifest = json.loads((root / "tech_connector_export.json").read_bytes())
    assert not manifest["dependency_closed"]
    assert manifest["assets"][0]["dependencies"] == [project.second.asset_id]
    assert project.second.source_path.read_bytes() == before


def test_ordinary_export_keeps_existing_interface_and_has_no_review_claim(project):
    target = project.project_root / "Ordinary"
    target.mkdir()
    receipt = project.export_assets([project.first.asset_id], target, target="maya")
    assert Path(receipt["destination"]) == target
    assert "publication_id" not in json.loads(Path(receipt["manifest_path"]).read_bytes())
    assert all((target / path).is_file() for path in receipt["copied_files"])
    assert packages.current_export() is None
