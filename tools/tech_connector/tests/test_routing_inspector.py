"""Local, offscreen tests for the developer routing inspector."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from tech_connector.ui.main_menu import build_main_menu_bar
from tech_connector.ui.routing_inspector import RoutingInspectorDialog, _report, _snapshot


def test_menu_inspects_one_result_and_refreshes_without_mixing_requests():
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window._last_prompt_route_decision = {"routing_inspector": {"request": "old prompt"}}
    trace = {
        "request": "Review the <b>lighting</b> tool",
        "objective": "Find the color transform",
        "deliverable": "Source references",
        "target": {"host": "houdini", "files": ["lighting.py"], "symbols": ["remap"]},
        "permissions": {"read": True, "write": False, "execute": False},
        "constraints": ["Preserve the scene"],
        "context": [{"kind": "symbol", "source": "project index", "contents": "private source"}],
        "stages": [{"id": "lookup", "action": "search", "depends_on": ["index"], "status": "ready"}],
        "selected_route": "inspect",
        "alternatives": ["edit"],
        "reasons": ["User requested a review"],
        "conflicts": ["Rejected legacy scene edit"],
        "dispatch": "project.search",
    }
    decision = {
        "routing_inspector": trace,
        "route_diagnostics": {"candidates": [{"route": "inspect", "score": 0.91, "reasons": ["source match"]}]},
    }
    window._last_engine_result_metadata = {"route_decision": decision, "provider_request": "private payload"}
    bar = build_main_menu_bar(window)
    tools = next(a for a in bar.actions() if a.text() == "Tools")
    studio = next(a for a in tools.menu().actions() if a.text() == "Tech Connector Tools")
    action = next(a for a in studio.menu().actions() if a.text() == "Routing Inspector...")
    action.trigger()
    dialog = window.findChild(RoutingInspectorDialog)
    assert dialog.report.isReadOnly()
    text = dialog.report.toPlainText()
    for expected in ("<b>lighting</b>", "color transform", "Source references", "houdini", "lighting.py",
                     "remap", "Write · no", "Preserve the scene", "project index", "lookup", "ready",
                     "User requested a review", "Rejected legacy scene edit", "project.search", "0.91", "source match"):
        assert expected in text
    assert "private" not in text and "old prompt" not in text
    action.trigger()
    assert window.findChildren(RoutingInspectorDialog) == [dialog]
    window._last_engine_result_metadata = {"result_type": "request_preparation_error"}
    next(b for b in dialog.findChildren(QPushButton) if b.text() == "Refresh").click()
    assert "No routing record" in dialog.report.toPlainText()
    assert "lighting" not in dialog.report.toPlainText() and "old prompt" not in dialog.report.toPlainText()
    dialog.close()
    window.close()
    app.processEvents()


def test_context_fallback_and_untrusted_or_oversized_fields():
    trace = {
        "request": "<img src='local-file'>" + "x" * 50000,
        "stages": [None],
        "constraints": ["A"] * 300,
        "context": [{"kind": "project", "contents": "hidden"}],
        "dispatch": "engine.answer",
    }
    window = SimpleNamespace(_last_prompt_execution_context={"extras": {"routing_inspector": trace}})
    report = _report(*_snapshot(window))
    assert "<img" not in report and "hidden" not in report
    assert "truncated" in report and "284 more omitted" in report
    assert "engine.answer" in report and len(report) < 6000


def test_legacy_diagnostics_do_not_claim_dispatch():
    diagnostics = {"selected_route": "planning", "execution_route": "engine.plan"}
    result = {"route_decision": {"route_diagnostics": diagnostics}}
    report = _report(*_snapshot(SimpleNamespace(_last_engine_result_metadata=result)))
    assert "planning" in report and "engine.plan" in report
    assert "Limited record" in report and "Final dispatch" not in report


def test_blocked_plan_shows_only_its_current_review_and_outstanding_work():
    from tech_connector.engine.request_engine import RequestEngine

    request = SimpleNamespace(text="Keep the existing hierarchy and update the material.")
    completion = {"diagnosis": {"cause": "missing_dependency", "evidence": ["private"]},
                  "attempts": [{"arguments": {"secret": "private"}}],
                  "unresolved_clause_ids": ["material-change"], "elapsed_ms": 123}
    plan = {"planning_failure": "private details",
            "request_plan_verification": {"plan_completion": completion}}
    trace = RequestEngine._stopped_request_trace(request, {"planning_result": plan}, "planning_incomplete")
    assert trace["dispatch"] == "blocked"
    assert trace["plan_review"] == {"status": "blocked", "cause": "missing_dependency", "repairs": 1,
                                    "outstanding": ["material-change"], "elapsed_ms": 123}
    report = _report(trace, {})
    assert all(word in report for word in ("material-change", "missing_dependency", "Plan review"))
    assert "private" not in report and "private" not in str(trace)

    fresh = RequestEngine._stopped_request_trace(request, {}, "clarification_required")
    assert not fresh["plan_review"]
    assert "material-change" not in _report(fresh, {})
