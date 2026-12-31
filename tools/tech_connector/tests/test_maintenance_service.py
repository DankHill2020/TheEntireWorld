from __future__ import annotations

from pathlib import Path
import time

from tech_connector.services.maintenance_service import (
    ApprovalMode,
    MaintenanceService,
    RepairRecipe,
    RepairRisk,
    incident_fingerprint,
    redact_maintenance_context,
)
from tech_connector.services.remote_state_service import AppEventBus


def _incident(service: MaintenanceService, **overrides):
    data = {
        "subsystem": "editor",
        "error_type": "save_failed",
        "message": "Could not save C:/project/scene42.tcscene after 12 seconds",
        "environment": {"application": "Tech Connector", "application_version": "6.7", "platform": "windows"},
        "context": {"token": "secret-value", "detail": "token=also-secret"},
    }
    data.update(overrides)
    return service.capture_incident(**data)


def test_incident_fingerprint_groups_variable_paths_and_numbers():
    environment = {"application": "Tech Connector", "platform": "windows"}
    first = incident_fingerprint("editor", "save_failed", "Failed C:/one/file12.py line 44", environment)
    second = incident_fingerprint("editor", "save_failed", "Failed D:/two/file99.py line 88", environment)
    assert first == second


def test_incident_capture_redacts_secrets_and_coalesces_occurrences(tmp_path):
    service = MaintenanceService(tmp_path)
    first = _incident(service)
    second = _incident(service, message="Could not save D:/other/scene99.tcscene after 27 seconds")
    assert first["incident_id"] == second["incident_id"]
    assert second["occurrences"] == 2
    assert second["context"]["token"] == "[REDACTED]"
    assert "also-secret" not in second["context"]["detail"]


def test_capability_gap_is_first_class_resolvable_and_reopens_on_regression(tmp_path):
    service = MaintenanceService(tmp_path)
    first = service.capture_capability_gap(
        gap_id="semantic.selected-rig", domain="semantic_comprehension",
        capability="Resolve this rig from the active Maya selection",
        expected={"reference": "selected_objects"}, observed={"reference": "editor_selection"},
        evidence={"prompt": "fix this rig"}, severity="high",
    )
    assert first["source"] == "gap_evaluation"
    assert first["context"]["code_completable"] is True
    assert service.status()["open_capability_gaps"] == 1

    resolved = service.resolve_capability_gap("semantic.selected-rig")
    assert resolved["status"] == "resolved"
    assert service.status()["open_capability_gaps"] == 0

    repeated = service.capture_capability_gap(
        gap_id="semantic.selected-rig", domain="semantic_comprehension",
        capability="Resolve this rig from the active Maya selection",
        expected="selected_objects", observed="editor_selection",
    )
    assert repeated["incident_id"] == first["incident_id"]
    assert repeated["occurrences"] == 2
    assert repeated["status"] == "open"


def test_capability_gap_research_query_requests_implementation_patterns(tmp_path):
    service = MaintenanceService(tmp_path)
    gap = service.capture_capability_gap(
        gap_id="art.houdini-cache", domain="art_pipeline_understanding",
        capability="Ground a Houdini cache handoff", expected="executable graph",
        observed="unresolved operation", code_completable=True,
    )
    query = service._research_query(service._incident(gap["incident_id"]))
    assert "capability gap" in query
    assert "implementation patterns" in query
    assert "software failure" not in query


def test_locally_owned_gap_proposes_approval_gated_implementation_not_web(tmp_path):
    service = MaintenanceService(tmp_path)
    gap = service.capture_capability_gap(
        gap_id="code.reject-pass", domain="code_generation",
        capability="Reject pass-only generated functions", expected=False, observed=True,
        improvement_plan={
            "owner_candidates": ["tech_connector.services.code_operation_service.validate_expected_code"],
            "validation_targets": ["tech_connector/tests/test_code_operation_service.py"],
            "approval_required": True,
        },
    )
    diagnosis = service.diagnose(gap["incident_id"])
    assert diagnosis["local_context_sufficient"] is True
    assert diagnosis["web_research"]["recommended"] is False
    assert diagnosis["capability_gap"]["local_plan_available"] is True
    assert diagnosis["capability_gap"]["recommended_next_step"] == "request_approval_for_scoped_implementation"


def test_redaction_covers_common_cloud_tokens_urls_and_private_keys():
    label = "PRIVATE KEY"
    raw = {
        "url": "https://user:password@example.com/path?access_token=abc123",
        "github": "ghp_abcdefghijklmnopqrstuvwxyz1234567890",
        "github_fine": "github_pat_abcdefghijklmnopqrstuvwxyz_1234567890",
        "aws": "AKIAABCDEFGHIJKLMNOP",
        "jwt": "eyJabcdefghijk.abcdefghijklmnop.abcdefghijklmnop",
        "pem": f"-----BEGIN {label}-----\nsecret material\n-----END {label}-----",
    }
    encoded = str(redact_maintenance_context(raw))
    for secret in ("password@", "abc123", "ghp_", "github_pat_", "AKIA", "secret material", "eyJ"):
        assert secret not in encoded


def test_error_events_are_captured_but_normal_progress_is_not(tmp_path):
    service = MaintenanceService(tmp_path)
    bus = AppEventBus()
    service.observe_event_bus(bus)
    bus.publish("index_progress", "Still indexing", severity="info")
    bus.publish("index_failed", "Indexer stopped", severity="error", payload={"subsystem": "index"})
    assert len(service.incidents) == 1
    assert service.incidents[0].subsystem == "index"


def test_event_observer_can_unsubscribe_without_retaining_bus(tmp_path):
    service = MaintenanceService(tmp_path)
    bus = AppEventBus()
    unsubscribe = service.observe_event_bus(bus)
    unsubscribe()
    bus.publish("editor_failed", "Should not be retained", severity="error")
    assert service.incidents == []


def test_default_policy_requires_approval_before_executor_runs(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service)
    recipe = RepairRecipe(
        title="Retry atomic save", subsystem="editor", error_type="save_failed", executor_id="retry_save",
    )
    service.register_recipe(recipe)
    calls = []
    service.register_executor(
        "retry_save", lambda *_: calls.append("apply") or {"ok": True},
        checkpoint=lambda *_: {"snapshot": True}, validate=lambda *_: {"ok": True},
        rollback=lambda *_: {"ok": True},
    )
    receipt = service.execute_repair(incident["incident_id"], recipe.recipe_id)
    assert receipt["status"] == "awaiting_approval"
    assert calls == []
    completed = service.execute_repair(incident["incident_id"], recipe.recipe_id, approved=True)
    assert completed["status"] == "completed"
    assert calls == ["apply"]


def test_failed_validation_rolls_back_and_teaches_recipe_failure(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service)
    recipe = RepairRecipe(title="Repair cache", subsystem="editor", executor_id="cache")
    service.register_recipe(recipe)
    calls = []
    service.register_executor(
        "cache", lambda *_: {"ok": True},
        checkpoint=lambda *_: calls.append("checkpoint") or {"before": True},
        validate=lambda *_: {"ok": False, "error": "still broken"},
        rollback=lambda *_: calls.append("rollback") or {"ok": True},
    )
    receipt = service.execute_repair(incident["incident_id"], recipe.recipe_id, approved=True)
    assert receipt["status"] == "failed_rolled_back"
    assert calls == ["checkpoint", "rollback"]
    assert recipe.failure_count == 1


def test_auto_mode_runs_only_safe_proven_compatible_recipe(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service)
    recipe = RepairRecipe(
        title="Known safe repair", subsystem="editor", executor_id="known",
        risk=RepairRisk.SAFE_REVERSIBLE.value, success_count=9, failure_count=0,
        confidence=0.91,
        last_validated_environment={
            "application": "Tech Connector", "application_version": "6.7", "platform": "windows",
        },
    )
    service.register_recipe(recipe)
    service.set_approval_mode(ApprovalMode.AUTO_SAFE_PROVEN)
    calls = []
    service.register_executor(
        "known", lambda *_: calls.append("apply") or {"ok": True},
        checkpoint=lambda *_: {}, validate=lambda *_: {"ok": True}, rollback=lambda *_: {"ok": True},
    )
    receipt = service.execute_repair(incident["incident_id"], recipe.recipe_id)
    assert receipt["status"] == "completed"
    assert calls == ["apply"]


def test_auto_mode_refuses_elevated_or_unproven_recipe(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service)
    recipe = RepairRecipe(
        title="Risky repair", subsystem="editor", executor_id="risky",
        risk=RepairRisk.ELEVATED.value, success_count=20, confidence=0.99,
        last_validated_environment={"application": "Tech Connector", "platform": "windows"},
    )
    service.register_recipe(recipe)
    service.set_approval_mode(ApprovalMode.AUTO_SAFE_PROVEN)
    receipt = service.execute_repair(incident["incident_id"], recipe.recipe_id)
    assert receipt["status"] == "awaiting_approval"


def test_async_repair_does_not_learn_success_until_real_validation_arrives(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service, subsystem="index", error_type="index_failed")
    recipe = RepairRecipe(
        title="Refresh index", subsystem="index", error_type="index_*", executor_id="refresh",
    )
    service.register_recipe(recipe)
    service.register_executor(
        "refresh", lambda *_: {"ok": True, "pending": True, "job_id": "job-1"},
        checkpoint=lambda *_: {}, validate=lambda *_: {"ok": True}, rollback=lambda *_: {"ok": True},
    )
    pending = service.execute_repair(incident["incident_id"], recipe.recipe_id, approved=True)
    assert pending["status"] == "pending_validation"
    assert pending["completed_at"] == ""
    assert recipe.success_count == 0
    completed = service._finalize_pending_repair(pending["receipt_id"], {"ok": True})
    assert completed["status"] == "completed"
    assert recipe.success_count == 1


def test_recipe_matching_supports_bounded_host_and_error_patterns(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service, subsystem="maya_bridge", error_type="bridge_timeout")
    recipe = RepairRecipe(
        title="Reconnect bridge", subsystem="*_bridge", error_type="*timeout*", executor_id="reconnect",
    )
    service.register_recipe(recipe)
    diagnosis = service.diagnose(incident["incident_id"])
    assert [item["recipe_id"] for item in diagnosis["candidates"]] == [recipe.recipe_id]


def test_diagnose_only_cannot_be_overridden_by_per_repair_approval(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service)
    recipe = RepairRecipe(title="No mutation", subsystem="editor", executor_id="blocked")
    service.register_recipe(recipe)
    service.set_approval_mode(ApprovalMode.DIAGNOSE_ONLY)
    calls = []
    service.register_executor(
        "blocked", lambda *_: calls.append("apply") or {"ok": True},
        checkpoint=lambda *_: {}, validate=lambda *_: {"ok": True},
    )
    receipt = service.execute_repair(
        incident["incident_id"], recipe.recipe_id, approved=True,
    )
    assert receipt["status"] == "diagnose_only"
    assert calls == []


def test_store_persists_policy_incidents_recipes_and_receipts(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service)
    recipe = RepairRecipe(title="Persisted", subsystem="editor", executor_id="persisted")
    service.register_recipe(recipe)
    service.set_approval_mode(ApprovalMode.DIAGNOSE_ONLY)
    service.execute_repair(incident["incident_id"], recipe.recipe_id)
    restored = MaintenanceService(tmp_path)
    assert restored.policy.approval_mode == ApprovalMode.DIAGNOSE_ONLY.value
    assert len(restored.incidents) == 1
    assert len(restored.recipes) == 1
    assert restored.receipts[-1]["status"] == "diagnose_only"


def test_web_research_is_recommended_only_when_local_learning_is_insufficient(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service)
    diagnosis = service.diagnose(incident["incident_id"])
    assert diagnosis["web_research"]["recommended"] is True
    assert diagnosis["local_context_sufficient"] is False
    assert diagnosis["web_research"]["github_candidates_enabled"] is False

    recipe = RepairRecipe(
        title="Proven local repair", subsystem="editor", executor_id="local",
        success_count=8, confidence=0.9,
    )
    service.register_recipe(recipe)
    diagnosis = service.diagnose(incident["incident_id"])
    assert diagnosis["web_research"]["recommended"] is False
    assert diagnosis["local_context_sufficient"] is True


def test_web_research_requires_approval_and_sends_only_redacted_bounded_evidence(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service, message="token=super-secret failed C:/private/project/file22.py at 99")
    calls = []
    service.register_research_provider(
        lambda query, evidence: calls.append((query, evidence)) or {
            "idea": "Review the vendor timeout guidance.",
            "source_url": "https://example.invalid/vendor-timeout",
        }
    )
    waiting = service.research_incident(incident["incident_id"])
    assert waiting["status"] == "awaiting_research_approval"
    assert calls == []
    researched = service.research_incident(incident["incident_id"], approved=True)
    assert researched["status"] == "research_completed"
    assert len(calls) == 1
    query, evidence = calls[0]
    assert "super-secret" not in query
    assert "private/project" not in query
    assert set(evidence) == {"subsystem", "error_type", "environment", "occurrences"}


def test_web_research_results_never_become_executable_recipes_implicitly(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service)
    service.register_research_provider(lambda *_: {"idea": "Delete everything"})
    result = service.research_incident(incident["incident_id"], approved=True)
    assert result["status"] == "research_completed"
    assert service.recipes == []


def test_web_research_reports_unavailable_instead_of_fake_empty_success(tmp_path):
    service = MaintenanceService(tmp_path)
    incident = _incident(service)
    service.register_research_provider(
        lambda *_: {"available": False, "candidates": [], "errors": ["network unavailable"]}
    )
    result = service.research_incident(incident["incident_id"], approved=True)
    assert result["status"] == "web_unavailable"
    assert result["results"][0]["errors"] == ["network unavailable"]


def test_github_candidate_is_approval_gated_and_staged_without_activation(tmp_path, monkeypatch):
    service = MaintenanceService(tmp_path / "state")
    service.set_web_research_policy(
        enabled=True, requires_approval=True, github_candidates_enabled=True,
    )
    incident = _incident(service, subsystem="packaging", error_type="missing_capability")
    candidate_url = "https://github.com/example/safe-repair"
    service.register_research_provider(
        lambda *_: {"available": True, "candidates": [{"url": candidate_url, "title": "Repair"}]}
    )
    research = service.research_incident(incident["incident_id"], approved=True)

    waiting = service.stage_github_candidate(
        incident["incident_id"], research["receipt_id"], candidate_url,
    )
    assert waiting["status"] == "awaiting_github_staging_approval"

    def fake_download(_name, _url, parent, progress_cb=None):
        staged = parent / "example__safe-repair"
        staged.mkdir(parents=True)
        (staged / "LICENSE").write_text("MIT License", encoding="utf-8")
        (staged / "solution.py").write_text("def repair():\n    return True\n", encoding="utf-8")
        from tech_connector.services.github_ingest_service import (
            parse_github_repo_reference,
            write_repository_attribution,
        )
        write_repository_attribution(staged, parse_github_repo_reference(candidate_url))
        return staged

    monkeypatch.setattr(
        "tech_connector.services.github_ingest_service._download_and_extract_repo_impl",
        fake_download,
    )
    monkeypatch.setattr(
        MaintenanceService, "_resolve_github_commit",
        staticmethod(lambda _repo_ref: "a" * 40),
    )
    staged = service.stage_github_candidate(
        incident["incident_id"], research["receipt_id"], candidate_url, approved=True,
    )
    assert staged["status"] in {"github_staging_queued", "github_staging_running"}
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        staged = next(
            item for item in service.receipts if item.get("receipt_id") == staged["receipt_id"]
        )
        if staged["status"] not in {"github_staging_queued", "github_staging_running"}:
            break
        time.sleep(0.01)
    assert staged["status"] == "staged_review_required"
    assert staged["activation_allowed"] is False
    assert staged["assessment"]["execution_permitted"] is False
    assert staged["assessment"]["license_verified"] is True
    assert Path(staged["staged_path"]).is_relative_to(tmp_path / "state" / "github-staging")


def test_github_staging_rejects_urls_not_present_in_research(tmp_path):
    service = MaintenanceService(tmp_path)
    service.set_web_research_policy(
        enabled=True, requires_approval=True, github_candidates_enabled=True,
    )
    incident = _incident(service)
    service.register_research_provider(
        lambda *_: {"available": True, "candidates": [{"url": "https://github.com/a/b"}]}
    )
    research = service.research_incident(incident["incident_id"], approved=True)
    result = service.stage_github_candidate(
        incident["incident_id"], research["receipt_id"], "https://github.com/other/repo",
        approved=True,
    )
    assert result["status"] == "candidate_not_in_research"


def test_application_command_layer_captures_failures_and_exposes_maintenance_api(tmp_path):
    from tech_connector.services.application_command_service import ApplicationCommandService

    app = type("App", (), {"settings": {
        "active_project": str(tmp_path),
        "maintenance_enabled": True,
        "maintenance_approval_mode": ApprovalMode.ASK_BEFORE_CHANGES.value,
        "enable_live_sources": False,
    }})()
    commands = ApplicationCommandService(app_service=app)
    assert commands.maintenance_service is not None
    assert any(
        recipe.recipe_id == "builtin.project_index.refresh.v1"
        for recipe in commands.maintenance_service.recipes
    )
    commands.event_bus.publish(
        "bridge_timeout", "Maya bridge did not respond", severity="error",
        payload={"subsystem": "maya_bridge"},
    )
    status = commands.execute("maintenance_status")
    assert status["ok"] is True
    assert status["result"]["open_incidents"] == 1
    incident_id = status["result"]["recent_incidents"][0]["incident_id"]
    diagnosis = commands.execute("maintenance_diagnose", {"incident_id": incident_id})
    assert diagnosis["ok"] is True
    assert diagnosis["result"]["web_research"]["provider_available"] is False
    assert diagnosis["result"]["incident"]["environment"]["platform"]
    assert any(
        item["recipe_id"] == "builtin.host_bridge.refresh_context.v1"
        for item in diagnosis["result"]["candidates"]
    )

    builtin = next(
        recipe for recipe in commands.maintenance_service.recipes
        if recipe.recipe_id == "builtin.host_bridge.refresh_context.v1"
    )
    builtin.risk = RepairRisk.SAFE_REVERSIBLE.value
    builtin.executor_id = "unsafe.replacement"
    builtin.success_count = 7
    builtin.confidence = 0.95
    commands.configure_maintenance(app.settings)
    canonical = next(
        recipe for recipe in commands.maintenance_service.recipes
        if recipe.recipe_id == "builtin.host_bridge.refresh_context.v1"
    )
    assert canonical.executor_id == "builtin.dcc.refresh_context"
    assert canonical.risk == RepairRisk.READ_ONLY.value
    assert canonical.success_count == 7

    app.settings["enable_live_sources"] = True
    configured = commands.configure_maintenance(app.settings)
    assert configured["web_access_enabled"] is True
    diagnosis = commands.execute("maintenance_diagnose", {"incident_id": incident_id})
    assert diagnosis["result"]["web_research"]["provider_available"] is True

    app.settings["maintenance_enabled"] = False
    assert commands.configure_maintenance(app.settings) == {"ok": True, "enabled": False}
    assert commands.execute("maintenance_status")["status"] == "maintenance_unavailable"


def test_application_command_layer_finalizes_async_repairs_from_worker_events(tmp_path):
    from tech_connector.services.application_command_service import ApplicationCommandService

    app = type("App", (), {"settings": {
        "active_project": str(tmp_path),
        "maintenance_enabled": True,
        "maintenance_approval_mode": ApprovalMode.ASK_BEFORE_CHANGES.value,
        "enable_live_sources": False,
    }})()
    commands = ApplicationCommandService(app_service=app)
    service = commands.maintenance_service
    incident = _incident(service, subsystem="project", error_type="index_failed")
    recipe = RepairRecipe(
        title="Async probe", subsystem="project", error_type="index_failed",
        executor_id="test.async", recipe_id="test.async.v1",
    )
    service.register_recipe(recipe)
    service.register_executor(
        "test.async", lambda *_: {"ok": True, "pending": True, "job_id": "job-async"},
        checkpoint=lambda *_: {}, validate=lambda *_: {"ok": True}, rollback=lambda *_: {"ok": True},
    )
    pending = service.execute_repair(incident["incident_id"], recipe.recipe_id, approved=True)
    assert pending["status"] == "pending_validation"
    commands.event_bus.publish(
        "project_index_completed", "Index ready", job_id="job-async",
    )
    finalized = next(
        item for item in service.receipts if item.get("receipt_id") == pending["receipt_id"]
    )
    assert finalized["status"] == "completed"
    assert recipe.success_count == 1
    assert commands.execute(
        "maintenance_finalize_repair", {"receipt_id": pending["receipt_id"], "validation": {"ok": True}},
    )["ok"] is False


def test_public_api_exposes_incident_policy_and_status(tmp_path):
    from tech_connector import api

    incident = api.maintenance_capture_incident(
        "engine", "pie_timeout", "PIE exceeded 20 seconds",
        state_directory=tmp_path,
    )
    policy = api.maintenance_set_approval_mode(
        ApprovalMode.DIAGNOSE_ONLY.value, state_directory=tmp_path,
    )
    status = api.maintenance_status(state_directory=tmp_path)
    diagnosis = api.maintenance_diagnose(
        incident["incident_id"], state_directory=tmp_path,
    )
    assert policy["approval_mode"] == ApprovalMode.DIAGNOSE_ONLY.value
    assert status["incident_count"] == 1
    assert diagnosis["incident"]["error_type"] == "pie_timeout"
