from __future__ import annotations

import json
import time

from tech_connector import api
from tech_connector.services.project_intelligence_service import (
    ProjectIntelligenceStore,
    accessibility_profile,
    build_change_preview,
    build_context_snapshot,
    build_creative_direction_profile,
    build_project_intelligence_dashboard,
    build_review_packet,
    compare_context_snapshots,
    creative_consistency_report,
    explain_capability,
    first_hour_onboarding,
    group_project_health_findings,
    plan_outcome_workflow,
    understand_intent,
)


def test_intent_uses_active_context_without_reasking() -> None:
    intent = understand_intent(
        "Fix this function without changing its public signature",
        context={"path": "C:/project/tool.py", "current_function": "build_rig"},
    )

    assert intent.action == "modify"
    assert intent.clarification_required is False
    assert "C:/project/tool.py" in intent.targets
    assert "build_rig" in intent.targets
    assert "this" in intent.context_references
    assert any("without changing" in item for item in intent.constraints)


def test_intent_only_clarifies_materially_missing_reference() -> None:
    intent = understand_intent("Delete this and publish it")

    assert intent.clarification_required is True
    assert "Which file" in intent.clarification_question
    assert intent.confidence <= 0.45


def test_intent_recognizes_correction() -> None:
    intent = understand_intent(
        "No, I meant update the selected object instead",
        context={"selected_object": "Dog_Rig"},
        previous_request="Update the active file",
    )
    assert intent.correction is True
    assert intent.clarification_required is False


def test_project_memory_is_bounded_relevant_and_invalidates_stale_facts(tmp_path) -> None:
    store = ProjectIntelligenceStore(tmp_path)
    store.remember(
        kind="convention",
        subject="Rig naming",
        value="Use _ctrl for animator controls",
        fingerprints={"rig_schema": "v1"},
    )
    store.remember(kind="decision", subject="Renderer", value="Use deferred lighting")

    relevant = store.relevant_memory("rig control", current_fingerprints={"rig_schema": "v1"})
    assert len(relevant) == 1
    assert relevant[0]["subject"] == "Rig naming"

    stale = store.relevant_memory("rig control", current_fingerprints={"rig_schema": "v2"})
    assert stale == []
    persisted = json.loads(store.path.read_text(encoding="utf-8"))
    assert persisted["memory"][0]["valid"] is False


def test_context_snapshot_is_visible_bounded_and_comparable(tmp_path) -> None:
    before = build_context_snapshot(
        project_root=tmp_path,
        editor={"path": "C:/project/setup_hik.py", "current_function": "set_t_pose"},
        application={"id": "maya", "name": "Maya"},
        selection={"name": "origin"},
        pinned=[{"label": "HIK mapping", "value": "User-defined"}],
    )
    after = build_context_snapshot(
        project_root=tmp_path,
        editor={"path": "C:/project/setup_hik.py", "current_function": "set_t_pose"},
        application={"id": "maya", "name": "Maya"},
        selection={"name": "pelvis"},
        pinned=[{"label": "HIK mapping", "value": "User-defined"}],
    )
    comparison = compare_context_snapshots(before, after)

    assert "Editor: C:/project/setup_hik.py" in before["summary"]
    assert "selection" in comparison["updated"]
    assert comparison["changed"] is True
    assert any(card["pinned"] for card in before["cards"])


def test_context_snapshots_can_be_saved_and_retrieved(tmp_path) -> None:
    store = ProjectIntelligenceStore(tmp_path)
    snapshot = build_context_snapshot(project_root=tmp_path, editor={"path": "demo.py"})
    saved = store.save_snapshot(snapshot, name="Before edit")

    assert store.snapshot(saved["id"])["name"] == "Before edit"


def test_outcome_workflow_has_preview_validation_and_rollback() -> None:
    workflow = plan_outcome_workflow(
        "Update the current file and keep it fast",
        context={"path": "C:/project/demo.py"},
        permission_mode="manual",
    )
    ids = [step["id"] for step in workflow["steps"]]

    assert ids == ["understand", "inspect", "plan", "preview", "execute", "validate", "present"]
    assert workflow["steps"][4]["approval_required"] is True
    assert "checkpoint" in workflow["rollback"]
    assert any(
        check.startswith("Performance is measured")
        for check in workflow["intent"]["success_checks"]
    )


def test_read_only_outcome_workflow_never_claims_mutation() -> None:
    workflow = plan_outcome_workflow("Explain the selected nodes", context={"selected_object": "Graph"})
    assert all(not step["mutates"] for step in workflow["steps"])
    assert workflow["demo_safe"] is True


def test_change_preview_guards_target_context_and_rollback() -> None:
    preview = build_change_preview(
        intent={"action": "modify", "request": "Update this file"},
        changes=[{"path": "demo.py", "kind": "modify", "summary": "Add validation"}],
        permission_level="manual",
        context_fingerprint="abc123",
        validation=["Compile demo.py", "Run focused tests"],
    )

    assert preview["targets"] == ["demo.py"]
    assert preview["approval_required"] is True
    assert preview["context_guard"]["required"] is True
    assert preview["can_execute_without_review"] is False
    assert "Restore" in preview["rollback"]


def test_health_findings_group_by_root_cause_and_preserve_occurrences() -> None:
    report = group_project_health_findings(
        [
            {"code": "bridge.timeout.12", "message": "Maya timed out", "severity": "warning"},
            {"code": "bridge.timeout.34", "message": "Maya timed out again", "severity": "error"},
            {"code": "index.stale", "message": "Index is stale", "severity": "info"},
        ]
    )

    assert report["finding_count"] == 3
    assert len(report["root_causes"]) == 2
    assert report["root_causes"][0]["severity"] == "error"
    assert len(report["root_causes"][0]["occurrences"]) == 2


def test_creative_profile_and_consistency_are_evidence_labeled() -> None:
    profile = build_creative_direction_profile(
        name="Night horror",
        palette=["cold blue", "rust red"],
        lighting=["low key moonlight"],
        rules=["Avoid saturated daylight"],
    )
    report = creative_consistency_report(
        profile,
        {"material_tags": "cold blue metal", "lighting": "low key moonlight"},
    )

    assert profile["fingerprint"]
    assert 0.0 <= report["score"] <= 1.0
    assert "not a subjective quality verdict" in report["note"]


def test_creative_profiles_and_reviews_persist_with_bounded_project_data(tmp_path) -> None:
    profile = build_creative_direction_profile(name="Stylized", palette=["amber", "navy"])
    review = build_review_packet(outcome="Lighting pass", decisions=["Keep warm key light"])

    saved_profile = api.save_project_creative_direction(tmp_path, profile)
    saved_review = api.record_project_review(tmp_path, review)
    stored = ProjectIntelligenceStore(tmp_path).load()

    assert saved_profile["profile"]["name"] == "Stylized"
    assert saved_review["review"]["outcome"] == "Lighting pass"
    assert len(stored["creative_profiles"]) == 1
    assert len(stored["reviews"]) == 1


def test_review_packet_marks_unresolved_handoff() -> None:
    packet = build_review_packet(
        outcome="Created an inventory system",
        changes=[{"path": "inventory.py", "kind": "added"}],
        validation=[{"name": "unit tests", "status": "passed"}],
        unresolved=["Live gamepad test"],
    )
    assert packet["ready_for_handoff"] is False
    assert packet["unresolved"] == ["Live gamepad test"]


def test_accessibility_contract_combines_input_and_presentation_needs() -> None:
    profile = accessibility_profile(
        reduced_motion=True, keyboard_only=True, screen_reader=True, voice_input=True,
    )
    assert profile["disable_nonessential_animation"] is True
    assert profile["require_keyboard_reachable_actions"] is True
    assert profile["announce_dynamic_updates"] is True
    assert profile["show_voice_transcript_before_send"] is True


def test_first_hour_onboarding_is_progressive_and_host_optional() -> None:
    disconnected = first_hour_onboarding(project_exists=True)
    connected = first_hour_onboarding(project_exists=True, connected_hosts=["maya"])

    assert any(step["id"] == "host" for step in disconnected["steps"])
    assert not any(step["id"] == "host" for step in connected["steps"])
    assert disconnected["promise"].startswith("Start with a visible outcome")


def test_capability_discovery_is_honest_about_host_and_fallback() -> None:
    blocked = explain_capability(
        "Create a Maya rig",
        registered_operations=["maya.rig.create"],
        required_host="maya",
        connected_hosts=[],
        controlled_script=True,
    )
    supported = explain_capability(
        "Create a Maya rig",
        registered_operations=["maya.rig.create"],
        required_host="maya",
        connected_hosts=["maya"],
    )

    assert blocked.status == "needs_context"
    assert blocked.execution_route == "plan_only"
    assert "Connect maya" in blocked.requirements
    assert supported.status == "supported"
    assert supported.evidence == ("maya.rig.create",)


def test_capability_discovery_does_not_pretend_missing_dependency_works() -> None:
    answer = explain_capability(
        "Run neural animation",
        registered_operations=["animation.neural.complete_pose"],
        missing_dependencies=["ONNX Runtime"],
    )
    assert answer.status == "blocked"
    assert answer.execution_route == "dependency_setup"


def test_dashboard_is_fast_bounded_and_has_no_live_probes(tmp_path) -> None:
    store = ProjectIntelligenceStore(tmp_path)
    store.save_creative_profile(build_creative_direction_profile(name="Project style"))
    store.save_review(build_review_packet(outcome="First review"))
    started = time.perf_counter()
    dashboard = build_project_intelligence_dashboard(
        project_root=tmp_path,
        request="Explain the current file",
        context={"path": "demo.py"},
        registered_operations=["editor.explain"],
    )
    elapsed = time.perf_counter() - started

    assert elapsed < 0.25
    assert dashboard["performance"]["live_probes"] is False
    assert dashboard["performance"]["ui_thread_safe"] is True
    assert dashboard["intent"]["clarification_required"] is False
    assert dashboard["creative_direction"]["profile"]["name"] == "Project style"
    assert dashboard["recent_reviews"][0]["review"]["outcome"] == "First review"


def test_public_api_exposes_the_shared_project_intelligence_contract(tmp_path) -> None:
    intent = api.understand_project_intent("Analyze this file", context={"path": "demo.py"})
    snapshot = api.build_project_context_snapshot(tmp_path, editor={"path": "demo.py"})
    saved = api.save_project_context_snapshot(tmp_path, snapshot, name="Demo")
    memory = api.remember_project_knowledge(
        tmp_path, kind="decision", subject="Quality", value="No score regressions",
    )
    dashboard = api.project_intelligence_dashboard(tmp_path, request="Analyze this file", context={"path": "demo.py"})

    assert intent["action"] == "analyze"
    assert saved["name"] == "Demo"
    assert memory["subject"] == "Quality"
    assert dashboard["schema"] == "tech_connector.project_intelligence_dashboard.v1"
