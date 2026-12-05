from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector.ui.project_intelligence_panel import ProjectIntelligencePanel
from tech_connector.services.project_intelligence_service import ProjectIntelligenceStore


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_panel_renders_context_capability_health_and_onboarding() -> None:
    app = _app()

    def provider(request: str):
        return {
            "context": {
                "summary": "Editor: demo.py · Application: Maya · Selection: origin",
                "cards": [
                    {
                        "id": "editor",
                        "label": "Active editor",
                        "source": "editor",
                        "value": {"path": "demo.py"},
                    }
                ],
            },
            "intent": {
                "action": "modify",
                "targets": ["demo.py"],
                "confidence": 0.95,
                "success_checks": ["Relevant validation passes"],
            },
            "capability": {
                "status": "supported",
                "answer": "A typed route is available.",
                "execution_route": "typed_operation",
            },
            "health": {
                "root_causes": [
                    {
                        "severity": "warning",
                        "root_cause": "Index stale",
                        "impact": "Search may miss files",
                        "repair": "Refresh index",
                        "occurrences": [{"path": "demo.py"}],
                    }
                ]
            },
            "memory": [{"kind": "decision", "subject": "Quality", "value": "No regressions"}],
            "creative_direction": {"profile": {"name": "Night horror", "palette": ["navy"]}},
            "recent_reviews": [
                {"review": {"outcome": "Lighting pass", "ready_for_handoff": True, "unresolved": []}}
            ],
            "onboarding": {"steps": [{"id": "project", "label": "Open a project", "completed": True}]},
        }

    panel = ProjectIntelligencePanel(provider)
    panel.request_edit.setText("Fix this file")
    panel.refresh()
    app.processEvents()

    assert "Editor: demo.py" in panel.summary.text()
    assert panel.context_list.count() == 1
    assert "supported" in panel.request_detail.toPlainText()
    assert panel.health_list.count() == 1
    assert panel.memory_list.count() == 1
    assert "Night horror" in panel.creative_detail.toPlainText()
    assert "Lighting pass" in panel.review_list.item(0).text()
    assert panel.onboarding_list.item(0).text().startswith("✓")


def test_panel_does_not_poll_provider_until_user_refreshes() -> None:
    _app()
    calls: list[str] = []
    panel = ProjectIntelligencePanel(lambda request: calls.append(request) or {})

    assert calls == []
    panel.refresh()
    assert calls == [""]


def test_panel_can_pin_save_and_compare_context(tmp_path) -> None:
    _app()
    context = {
        "summary": "Editor: demo.py",
        "fingerprint": "one",
        "cards": [
            {
                "id": "editor",
                "label": "Active editor",
                "source": "editor",
                "captured_at": "now",
                "value": {"path": "demo.py"},
            }
        ],
    }
    panel = ProjectIntelligencePanel(
        lambda _request: {
            "project_root": str(tmp_path),
            "context": context,
            "health": {"root_causes": []},
            "memory": [],
            "onboarding": {"steps": []},
        }
    )
    panel.refresh()
    panel.pin_selected_context()
    panel.save_snapshot()
    panel.compare_last_snapshot()

    stored = ProjectIntelligenceStore(tmp_path).load()
    assert stored["memory"][0]["kind"] == "pinned_context"
    assert stored["snapshots"][0]["context"]["summary"] == "Editor: demo.py"
    assert panel.status_label.text() == "Comparison ready"
    assert "matches" in panel.context_detail.toPlainText()
