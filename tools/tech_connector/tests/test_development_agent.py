"""Exercise the in-process agent with simulated providers and real, disposable disk inputs."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tech_connector.api import TechConnectorHeadlessAPI
from tech_connector.services import llm_router_service as router
from tech_connector.services.development_agent import preview_edit
from tech_connector.services.prompt import prompt_context_request_service as readers


def action(tool, **kwargs):
    return json.dumps({"tc_tool": tool, "arguments": kwargs})


def edit(before, after, path="driver.py"):
    return action("project.replace", path=path, before=before, after=after)


REVIEW = '{"status":"review","summary":"Everything is verified."}'


def fake(monkeypatch, replies):
    calls = []
    stream = iter(replies)

    def generated(**kwargs):
        calls.append(kwargs)
        reply = next(stream)
        return reply() if callable(reply) else reply

    monkeypatch.setattr(router, "generate_llm_response", generated)
    return calls


def draft(root, **kwargs):
    return preview_edit("Adapt this workspace", project_root=root, targets=["driver.py"], **kwargs)


def test_api_keeps_provider_pinned_and_repairs_in_place(tmp_path, monkeypatch):
    (tmp_path / "driver.py").write_bytes(b"x = 1\r\n")
    (tmp_path / "ref.py").write_text("name = 'Unity'")
    calls = fake(monkeypatch, [
        action("project.read", path="ref.py"), edit("1", "("), REVIEW,
        edit("(", "2"), edit("", '{"key":"value"}', "new.json"), REVIEW,
    ])
    api = SimpleNamespace(settings={"model": "offline", "local_only": True},
                          project_root=tmp_path, _require_unlocked=lambda: None)
    result = TechConnectorHeadlessAPI.preview_development_edit(
        api, "Use reference and fix", targets=["driver.py", "new.json"], references=["ref.py"])
    assert result["ok"] and result["status"] == "draft_ready", result
    assert not result["verified_behavior"] and not result["applied"]
    assert all(c["allow_cloud_fallback"] is False for c in calls)
    assert len({c["model"] for c in calls}) == 1
    assert "missing_changes" in calls[3]["prompt"] and "Unity" in calls[3]["prompt"]
    assert "Use reference and fix" in calls[-1]["prompt"]
    assert result["changes"][0]["before"] == "x = 1\n"
    assert result["changes"][0]["after"] == "x = 2\n"
    assert result["changes"][1]["action"] == "create"
    assert (tmp_path / "driver.py").read_bytes() == b"x = 1\r\n"
    assert not (tmp_path / "new.json").exists()


def test_user_profile_and_scope_cannot_be_broadened(tmp_path, monkeypatch):
    calls = fake(monkeypatch, [])
    result = draft(tmp_path, settings={"code_prompt_permission": "read_only"})
    assert not result["ok"] and not calls
    assert not draft(tmp_path, references=["driver.py"])["ok"]
    assert not draft(tmp_path, host="blender", inspections={"result": {
        "operation": "scene.inspect_dependencies", "params": {}}})["ok"]
    assert not draft(tmp_path, host="unreal", session_port=17131, inspections={"result": {
        "operation": "script.run", "params": {"code": "pass"}}})["ok"]
    assert not calls


def test_only_independent_syntax_claims_on_unknown_language(tmp_path, monkeypatch):
    fake(monkeypatch, [edit("", "sample", path="draft.cpp"), REVIEW])
    result = preview_edit("Build a draft", project_root=tmp_path, targets=["draft.cpp"])
    assert not result["ok"] and result["status"] == "validation_required"
    assert result["validation"]["results"][0]["status"] == "unchecked"
    assert not result["verified_behavior"] and not result["applied"]


def test_claim_without_edits_cannot_complete(tmp_path, monkeypatch):
    calls = fake(monkeypatch, [REVIEW, REVIEW])
    result = draft(tmp_path)
    assert len(calls) == 2 and "missing_changes" in calls[1]["prompt"]
    assert not result["ok"] and not result["changes"] and not result["verified_behavior"]


def test_stale_read_only_reference_invalidates_review(tmp_path, monkeypatch):
    reference = tmp_path / "source.py"
    reference.write_bytes(b"initial = True")

    def concurrent():
        reference.write_bytes(b"initial = False")
        return REVIEW

    fake(monkeypatch, [edit("", "x=2"), concurrent])
    result = draft(tmp_path, references=["source.py"])
    assert not result["ok"] and not result["changes"] and "source.py" in result["error"]


@pytest.mark.parametrize("stale", [True, False])
def test_host_inspection_has_no_model_supplied_port_and_rechecks(tmp_path, monkeypatch, stale):
    inspected = []

    def read(requests, **kwargs):
        req, = requests
        inspected.append(req)
        assert req["session_port"] == 17819 and req["host"] == "blender"
        result = {"schema": "tech_connector.registered_inspection_context.v1",
                  "host": "blender", "operation": req["target"], "session_port": 17819,
                  "requested_port": 17819, "params": req["params"], "ok": True,
                  "read_only": True, "execution_permission": False, "read_completed": True,
                  "result": {"marker": "changed" if stale and len(inspected) > 1 else "live-name"}}
        result["result_fingerprint"] = readers._inspection_fingerprint(result)
        key = readers._inspection_key("blender", 17819, req["target"], req["params"])
        return {key: result}

    monkeypatch.setattr(readers, "read_registered_inspection_context", read)
    calls = fake(monkeypatch, [edit("", "x=1"), REVIEW, action("host.inspect", name="dependencies"), REVIEW])
    result = draft(tmp_path, host="blender", session_port=17819,
                   inspections={"dependencies": {"operation": "scene.inspect_dependencies", "params": {}}})
    assert len(inspected) == 2, result
    assert "live-name" in calls[-1]["prompt"] and "17819" not in json.dumps(calls[-1])
    assert result["ok"] is not stale and bool(result["changes"]) is not stale
    assert not result["applied"]


def test_authorized_python_check_is_bound_to_each_revision(tmp_path, monkeypatch):
    test = tmp_path / "test_output.py"
    test.write_text("import unittest\nimport driver\nclass Test(unittest.TestCase):\n"
                    "    def test_reading(self): self.assertEqual(driver.value, 12)\n")
    receipts = []
    calls = fake(monkeypatch, [edit("", "value=11"), REVIEW, edit("11", "12"), REVIEW])
    result = draft(tmp_path, references=[test.name], test_files=[test.name],
                   approve_test_run=lambda request: receipts.append(request) is None)
    assert result["ok"], result
    assert len(receipts) == 2 and receipts[0]["sha256"] != receipts[1]["sha256"]
    assert "failed_checks" in calls[2]["prompt"]
    assert result["checks"]["python_tests"]["passed"] == 1
    assert result["checks"]["python_tests"]["sha256"] == receipts[-1]["sha256"]
    assert not result["applied"] and not result["verified_behavior"]
    assert not (tmp_path / "driver.py").exists()


@pytest.mark.parametrize("permission", [False, "yes", 1, None])
def test_receipt_or_truthy_value_cannot_approve_a_test(tmp_path, monkeypatch, permission):
    from tech_connector.services import project_edit_codex_preview_service as staged

    monkeypatch.setattr(staged, "_prove_staged_files", lambda *a: pytest.fail("unexpected execution"))
    test = tmp_path / "test_output.py"
    test.write_text("raise RuntimeError('must not run')")
    fake(monkeypatch, [edit("", "value=11"), REVIEW])
    result = draft(tmp_path, references=[test.name], test_files=[test.name],
                   approve_test_run=lambda request: permission)
    assert not result["ok"] and "not approved" in result["error"]


@pytest.mark.parametrize("unsaved", [False, True])
def test_editor_uses_the_shared_agent_for_selected_data_files(tmp_path, monkeypatch, unsaved):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.providers import TargetDiscoveryEditProvider
    from tech_connector.services import settings_service

    target = tmp_path / "config.json"
    target.write_bytes(b'{"offset":2}')
    settings = {"local_only": True, "code_model": "offline"}
    monkeypatch.setattr(settings_service, "load_settings", lambda: settings)
    calls = fake(monkeypatch, [edit("2", "8", path=target.name), REVIEW])
    context = RequestContext(text="Change the offset to 8 in the current file.",
                             project_roots=(str(tmp_path),), current_file_path=str(target),
                             extras={"edit_safety": {"has_unsaved_active_buffer": unsaved}})
    result = TargetDiscoveryEditProvider().handle(context, lambda event: None)
    if unsaved:
        assert not calls and result.metadata["result_type"] == "project_changes_rejected"
    else:
        assert len(calls) == 2 and result.metadata["result_type"] == "project_changes"
        assert result.metadata["changes"][0]["after"] == '{"offset":8}'
        assert result.metadata["diff_request"]["prompt"] == context.text
        assert result.metadata["verified_behavior"] is False
    assert target.read_bytes() == b'{"offset":2}'


def test_same_source_new_requirement_must_be_reviewed_again():
    from tech_connector.services.project_edit.workflow.review import _requirement_source_hash

    def signature(value):
        return _requirement_source_hash("R1", implementation_plan={
            "requirements": [{"id": "R1", "text": value}],
        }, generated_files=[("launcher.py", "", "rate = 1")])

    assert signature("Keep rate") != signature("Change rate")


def test_compiler_choice_stays_with_controller(tmp_path, monkeypatch):
    from tech_connector.services import development_checks as parsers

    requests = []
    def compiler(data, suffix):
        requests.append((data, suffix))
        return {"status": "passed"}

    monkeypatch.setattr(parsers, "_clang", compiler)
    for opt_in in (False, True):
        fake(monkeypatch, [edit("", "int count = 4;", "unit.cpp"), REVIEW])
        api = SimpleNamespace(settings={"model": "offline", "local_only": True},
                              project_root=tmp_path, _require_unlocked=lambda: None)
        report = TechConnectorHeadlessAPI.preview_development_edit(
            api, "Create one C++ file", targets=["unit.cpp"], compiler=opt_in)
        assert report["status"] == ("draft_ready" if opt_in else "validation_required"), report
        assert not report["verified_behavior"]
    assert requests == [(b"int count = 4;", ".cpp")]
    assert not (tmp_path / "unit.cpp").exists()


def test_runtime_check_uses_only_approved_javascript_references(tmp_path, monkeypatch):
    from tech_connector.services import development_javascript as checks

    calls = []
    def approved(tests, approve):
        assert tests == ["unit.test.js"]
        def run(files):
            calls.append(files)
            return {"ok": True, "verified_behavior": False}
        return run

    monkeypatch.setattr(checks, "approved_javascript_tests", approved)
    (tmp_path / "unit.test.js").write_bytes(b"// read-only")
    fake(monkeypatch, [edit("", "const n = 4;", "unit.js"), REVIEW])
    result = preview_edit("Stage an update", project_root=tmp_path, targets=["unit.js"],
                          references=["unit.test.js"], test_files=["unit.test.js"],
                          approve_test_run=lambda proposal: True)
    assert result["checks"]["javascript_tests"]["ok"], result
    assert len(calls) == 1 and {p.name for p in calls[0]} == {"unit.js", "unit.test.js"}
    assert not (tmp_path / "unit.js").exists()


def _project(tmp_path):
    import sys
    from pathlib import Path

    (tmp_path / "driver.py").write_bytes(b"x = 0\r\n")
    (tmp_path / "deps").mkdir()
    (tmp_path / "deps" / "source.dat").write_bytes(b"\x00\xff")
    (tmp_path / "deps" / "build.py").write_text(
        "from pathlib import Path\n"
        "import runpy\n"
        "value = runpy.run_path('driver.py')['x']\n"
        "if value < 2:\n"
        "    print('error: unsupported protocol revision')\n"
        "    raise SystemExit(1)\n"
        "Path('out/app').write_bytes(Path('deps/source.dat').read_bytes() + bytes([value]))\n"
        "# local-manifest-only\n"
    )
    exe = str(Path(sys._base_executable).resolve())
    return {"commands": [[exe, "-I", "-B", "-S", "deps/build.py"]], "artifacts": ["out/app"]}


def test_project_build_fails_then_repairs_without_giving_provider_more_files(tmp_path, monkeypatch):
    import hashlib
    recipe = _project(tmp_path)
    calls = fake(monkeypatch, [edit("0", "1"), REVIEW, edit("1", "2"), REVIEW])
    reviews = []
    api = SimpleNamespace(settings={"model": "offline", "local_only": True},
                          project_root=tmp_path, _require_unlocked=lambda: None)
    report = TechConnectorHeadlessAPI.preview_development_edit(
        api, "Update the driver", targets=["driver.py"], build=recipe, build_inputs=["deps"],
        approve_build_run=lambda view: reviews.append(view) is None)
    assert report["ok"] and not report["verified_behavior"], report
    result = report["checks"]["project_build"]
    assert result["ok"] and result["input_count"] == 3
    assert result["artifacts"] == {"out/app": hashlib.sha256(b"\0\xff\x02").hexdigest()}
    assert [v["files"]["driver.py"] for v in reviews] == ["x = 1\r\n", "x = 2\r\n"]
    assert all("local-manifest-only" in v["files"]["deps/build.py"] for v in reviews)
    assert "unsupported protocol revision" in calls[2]["prompt"]
    assert all("local-manifest-only" not in c["prompt"] for c in calls)
    assert (tmp_path / "driver.py").read_bytes() == b"x = 0\r\n"
    assert not (tmp_path / "out").exists()


def test_cached_build_invalid_when_model_cannot_see_changed_dependency(tmp_path, monkeypatch):
    recipe = _project(tmp_path)

    def change_dependency():
        (tmp_path / "deps" / "added.txt").write_text("late")
        return REVIEW

    fake(monkeypatch, [edit("0", "3"), action("project.check", name="project_build"), change_dependency])
    report = draft(tmp_path, build=recipe, build_inputs=["deps"], approve_build_run=lambda proposal: True)
    assert not report["ok"] and not report["changes"] and "error" in report, report
    assert "checks" not in report and "validation" not in report
    assert not (tmp_path / "out").exists()


def test_controller_can_build_without_provider_or_project_writes(tmp_path, monkeypatch):
    recipe = _project(tmp_path)
    (tmp_path / "driver.py").write_bytes(b"x = 2\n")
    calls = fake(monkeypatch, [])
    api = SimpleNamespace(project_root=tmp_path, _require_unlocked=lambda: None)
    result = TechConnectorHeadlessAPI.build_development_project(
        api, build=recipe, build_inputs=["."], approve_build_run=lambda view: len(view["sha256"]) == 3)
    assert result["ok"] and not result["verified_behavior"] and not calls, result
    assert not (tmp_path / "out").exists()
    denied = TechConnectorHeadlessAPI.build_development_project(
        api, build=recipe, build_inputs=["."], approve_build_run=lambda view: 1)
    assert not denied["ok"] and denied["status"] == "blocked"


@pytest.mark.parametrize("scenario", ["passing", "wrong_build", "source_changed", "refused", "missing_approver"])
def test_editor_multifile_readiness_requires_selected_project_build(tmp_path, monkeypatch, scenario):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.providers import TargetDiscoveryEditProvider
    from tech_connector.services import project_edit_workflow_service as workflows, settings_service

    recipe = _project(tmp_path)
    target = tmp_path / "driver.py"
    changes = [{"path": str(target), "before": "x = 0\n", "after": "x = 2\n", "action": "modify"},
               {"path": str(tmp_path / "extra.py"), "before": "", "after": "value = 1\n", "action": "create"}]
    if scenario == "wrong_build":
        changes[0]["after"] = "x = 1\n"
    if scenario == "source_changed":
        changes[0]["before"] = "# unrelated file"
    workflow = SimpleNamespace(
        status="ready", errors=[], approval_id="", implementation_plan={}, preview=SimpleNamespace(changes=changes),
        readiness_snapshot=lambda: {"ready": True},
    )
    from tech_connector.services.prompt import project_edit_result_context_service as rendering

    monkeypatch.setattr(workflows, "run_multi_file_project_edit_workflow", lambda *args, **kwargs: workflow)
    monkeypatch.setattr(rendering, "render_project_edit_result_context", lambda *a, **kw: "ready")
    monkeypatch.setattr(settings_service, "load_settings", lambda: {"local_only": True, "code_model": "offline"})
    calls = []
    services = {"project_build": recipe, "build_inputs": ["deps"]}
    if scenario != "missing_approver":
        services["approve_build_run"] = lambda view: calls.append(view) is None and scenario != "refused"
    context = RequestContext(text="Update the protocol in the current file.", project_roots=(str(tmp_path),),
                             current_file_path=str(target), extras={"services": services})
    result = TargetDiscoveryEditProvider().handle(context, lambda event: None)
    if scenario == "passing":
        assert result.metadata["result_type"] == "project_changes", result
        assert result.metadata["checks"]["project_build"]["ok"]
        assert "extra.py" in calls[0]["files"]
    else:
        assert result.metadata["result_type"] == "project_changes_rejected", result
        assert not result.metadata.get("production_readiness", {}).get("ready")
    if scenario in ("source_changed", "missing_approver"):
        assert not calls
    assert target.read_bytes() == b"x = 0\r\n" and not (tmp_path / "extra.py").exists()
