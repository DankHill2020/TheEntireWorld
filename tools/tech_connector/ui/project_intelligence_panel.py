"""Visible, low-cost project intelligence surface."""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class ProjectIntelligencePanel(QWidget):
    """Render shared context and health contracts without polling live hosts."""

    refreshRequested = Signal()

    def __init__(
        self,
        dashboard_provider: Callable[[str], Mapping[str, Any]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._dashboard_provider = dashboard_provider
        self._dashboard: dict[str, Any] = {}
        self.setObjectName("projectIntelligencePanel")

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("Project Intelligence")
        title.setStyleSheet("font-size:18px; font-weight:700; color:#eef8ff;")
        header.addWidget(title)
        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("color:#79d9a8;")
        header.addWidget(self.status_label)
        header.addStretch(1)
        pin = QPushButton("Pin selected")
        pin.setToolTip("Keep the selected context card in project memory with its source evidence.")
        pin.clicked.connect(self.pin_selected_context)
        header.addWidget(pin)
        save = QPushButton("Save snapshot")
        save.setToolTip("Save this context as a project-local checkpoint for later comparison.")
        save.clicked.connect(self.save_snapshot)
        header.addWidget(save)
        compare = QPushButton("Compare last")
        compare.setToolTip("Compare the current context with the most recently saved checkpoint.")
        compare.clicked.connect(self.compare_last_snapshot)
        header.addWidget(compare)
        refresh = QPushButton("Refresh context")
        refresh.setToolTip("Capture the current editor, application, selection, and project state. No live host probe is run.")
        refresh.clicked.connect(self.refresh)
        header.addWidget(refresh)
        root.addLayout(header)

        subtitle = QLabel(
            "See what Tech Connector is using, check what a request needs, and review project health before anything changes."
        )
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color:#9fb7c7;")
        root.addWidget(subtitle)

        request_row = QHBoxLayout()
        self.request_edit = QLineEdit()
        self.request_edit.setPlaceholderText("Ask what works, or describe an outcome to check its context and safety…")
        self.request_edit.returnPressed.connect(self.refresh)
        request_row.addWidget(self.request_edit, 1)
        check = QPushButton("Check request")
        check.clicked.connect(self.refresh)
        request_row.addWidget(check)
        root.addLayout(request_row)

        self.summary = QLabel("No context captured yet.")
        self.summary.setWordWrap(True)
        self.summary.setFrameShape(QFrame.StyledPanel)
        self.summary.setStyleSheet("padding:8px; color:#d9ecf7; background:#0b1722;")
        root.addWidget(self.summary)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        context_page = QWidget()
        context_layout = QVBoxLayout(context_page)
        self.context_list = QListWidget()
        self.context_list.currentItemChanged.connect(self._show_context_detail)
        self.context_detail = QTextEdit()
        self.context_detail.setReadOnly(True)
        context_split = QSplitter()
        context_split.addWidget(self.context_list)
        context_split.addWidget(self.context_detail)
        context_split.setSizes([340, 650])
        context_layout.addWidget(context_split)
        self.tabs.addTab(context_page, "What I can see")

        self.request_detail = QTextEdit()
        self.request_detail.setReadOnly(True)
        self.tabs.addTab(self.request_detail, "Request & capability")

        self.health_list = QListWidget()
        self.tabs.addTab(self.health_list, "Project health")

        self.memory_list = QListWidget()
        self.tabs.addTab(self.memory_list, "Project memory")

        self.creative_detail = QTextEdit()
        self.creative_detail.setReadOnly(True)
        self.tabs.addTab(self.creative_detail, "Creative direction")

        self.review_list = QListWidget()
        self.tabs.addTab(self.review_list, "Reviews & handoffs")

        self.onboarding_list = QListWidget()
        self.tabs.addTab(self.onboarding_list, "First hour")

    def refresh(self) -> None:
        self.status_label.setText("Refreshing…")
        try:
            self._dashboard = dict(self._dashboard_provider(self.request_edit.text().strip()) or {})
        except Exception as exc:
            self.status_label.setText("Context unavailable")
            self.summary.setText(f"Project Intelligence could not refresh: {exc}")
            return
        self._render()
        self.status_label.setText("Current")
        self.refreshRequested.emit()

    def dashboard(self) -> dict[str, Any]:
        return dict(self._dashboard)

    def pin_selected_context(self) -> None:
        item = self.context_list.currentItem()
        project_root = str(self._dashboard.get("project_root") or "")
        if item is None or not project_root:
            self.status_label.setText("Select context to pin")
            return
        card = dict(item.data(256) or {})
        try:
            from tech_connector import api

            api.remember_project_knowledge(
                project_root,
                kind="pinned_context",
                subject=str(card.get("label") or card.get("id") or "Pinned context"),
                value=card.get("value") or {},
                source=str(card.get("source") or "active_context"),
                evidence=[str(card.get("captured_at") or "")],
            )
        except Exception as exc:
            self.status_label.setText(f"Pin failed: {exc}")
            return
        self.status_label.setText("Context pinned")

    def save_snapshot(self) -> None:
        project_root = str(self._dashboard.get("project_root") or "")
        context = dict(self._dashboard.get("context") or {})
        if not project_root or not context:
            self.status_label.setText("Refresh context first")
            return
        try:
            from tech_connector import api

            saved = api.save_project_context_snapshot(project_root, context)
        except Exception as exc:
            self.status_label.setText(f"Save failed: {exc}")
            return
        self.status_label.setText(f"Snapshot saved · {saved.get('name', 'Context')}")

    def compare_last_snapshot(self) -> None:
        project_root = str(self._dashboard.get("project_root") or "")
        current = dict(self._dashboard.get("context") or {})
        if not project_root or not current:
            self.status_label.setText("Refresh context first")
            return
        try:
            from tech_connector import api
            from tech_connector.services.project_intelligence_service import ProjectIntelligenceStore

            snapshots = ProjectIntelligenceStore(project_root).load().get("snapshots") or []
            if not snapshots:
                self.status_label.setText("No saved snapshot to compare")
                return
            comparison = api.compare_project_context_snapshots(
                dict(snapshots[-1].get("context") or {}),
                current,
            )
        except Exception as exc:
            self.status_label.setText(f"Compare failed: {exc}")
            return
        if comparison.get("changed"):
            lines = [
                "Context changed since the last snapshot.",
                f"Added: {', '.join(comparison.get('added') or []) or 'none'}",
                f"Removed: {', '.join(comparison.get('removed') or []) or 'none'}",
                f"Updated: {', '.join(comparison.get('updated') or []) or 'none'}",
            ]
        else:
            lines = ["Context matches the last saved snapshot."]
        self.context_detail.setPlainText("\n".join(lines))
        self.tabs.setCurrentIndex(0)
        self.status_label.setText("Comparison ready")

    def _render(self) -> None:
        dashboard = self._dashboard
        context = dict(dashboard.get("context") or {})
        self.summary.setText(
            str(context.get("summary") or "Project context is available; no active editor or selection was captured.")
        )
        self.context_list.clear()
        for card in context.get("cards") or []:
            label = str(card.get("label") or card.get("id") or "Context")
            source = str(card.get("source") or "context")
            item = QListWidgetItem(f"{label}  ·  {source}")
            item.setData(256, dict(card))
            self.context_list.addItem(item)
        if self.context_list.count():
            self.context_list.setCurrentRow(0)
        else:
            self.context_detail.setPlainText("Open a file, select an object, or connect an application, then refresh.")

        intent = dict(dashboard.get("intent") or {})
        capability = dict(dashboard.get("capability") or {})
        workflow = dict(dashboard.get("workflow") or {})
        request_lines: list[str] = []
        if intent:
            request_lines.extend(
                [
                    f"Outcome: {intent.get('action', 'answer')}",
                    f"Targets: {', '.join(intent.get('targets') or []) or 'Resolved from project context'}",
                    f"Confidence: {float(intent.get('confidence') or 0.0):.0%}",
                ]
            )
            if intent.get("clarification_required"):
                request_lines.append(f"Needs input: {intent.get('clarification_question')}")
            checks = intent.get("success_checks") or []
            if checks:
                request_lines.append("\nSuccess means:\n- " + "\n- ".join(str(item) for item in checks))
        if capability:
            request_lines.extend(
                [
                    f"\nCapability: {capability.get('status', 'unknown')}",
                    str(capability.get("answer") or ""),
                    f"Route: {capability.get('execution_route', 'none')}",
                ]
            )
            if capability.get("requirements"):
                request_lines.append("Needs:\n- " + "\n- ".join(capability["requirements"]))
            if capability.get("alternatives"):
                request_lines.append("Alternatives:\n- " + "\n- ".join(capability["alternatives"]))
            if capability.get("evidence"):
                request_lines.append("Why this route:\n- " + "\n- ".join(capability["evidence"]))
        if workflow:
            mutating_steps = [step for step in workflow.get("steps") or [] if step.get("mutates")]
            if mutating_steps:
                approval = any(step.get("approval_required") for step in mutating_steps)
                request_lines.append(
                    f"\nChanges: preview first · approval {'required' if approval else 'managed by policy'}"
                )
            request_lines.append(f"Rollback: {workflow.get('rollback')}")
        self.request_detail.setPlainText("\n".join(request_lines) or "Describe a request above to check it.")

        self.health_list.clear()
        health = dict(dashboard.get("health") or {})
        causes = health.get("root_causes") or []
        if not causes:
            self.health_list.addItem("No supplied project-health findings.")
        for cause in causes:
            count = len(cause.get("occurrences") or [])
            self.health_list.addItem(
                f"{str(cause.get('severity') or 'warning').upper()} · {cause.get('root_cause')} · {count} occurrence(s)\n"
                f"Impact: {cause.get('impact')}\nRepair: {cause.get('repair')}"
            )

        self.memory_list.clear()
        memory = dashboard.get("memory") or []
        if not memory:
            self.memory_list.addItem("No relevant saved project knowledge for this request.")
        for row in memory:
            self.memory_list.addItem(f"{row.get('kind', 'fact')} · {row.get('subject')}\n{row.get('value')}")

        creative = dict(dashboard.get("creative_direction") or {})
        profile = dict(creative.get("profile") or {})
        if profile:
            self.creative_detail.setPlainText(json.dumps(profile, indent=2, default=str))
        else:
            self.creative_detail.setPlainText(
                "No creative direction profile is saved yet. Describe the project's visual, audio, and motion direction in Chat, then save the approved profile through Project Intelligence."
            )

        self.review_list.clear()
        reviews = dashboard.get("recent_reviews") or []
        if not reviews:
            self.review_list.addItem("No saved review or teammate handoff packets.")
        for record in reversed(reviews):
            review = dict(record.get("review") or {})
            ready = "Ready" if review.get("ready_for_handoff") else "Needs follow-up"
            self.review_list.addItem(
                f"{ready} · {review.get('outcome', 'Review')}\n"
                f"Open items: {len(review.get('unresolved') or [])}"
            )

        self.onboarding_list.clear()
        for step in (dashboard.get("onboarding") or {}).get("steps") or []:
            mark = "✓" if step.get("completed") else "○"
            self.onboarding_list.addItem(f"{mark}  {step.get('label')}")

    def _show_context_detail(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        payload = current.data(256) or {}
        self.context_detail.setPlainText(json.dumps(payload, indent=2, default=str))


__all__ = ["ProjectIntelligencePanel"]
