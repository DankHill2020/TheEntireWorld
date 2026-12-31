"""Read-only view of the current window's recorded routing evidence."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QTextEdit, QVBoxLayout


def _record(value) -> dict:
    return value if isinstance(value, dict) else {}


def _snapshot(window) -> tuple[dict, dict]:
    """Never fill missing evidence on a result from an earlier prompt."""
    metadata = getattr(window, "_last_engine_result_metadata", None)
    if metadata is None:
        metadata = {
            "route_decision": getattr(window, "_last_prompt_route_decision", None),
            "prompt_execution_context": getattr(window, "_last_prompt_execution_context", None),
        }
    result = _record(metadata)
    decision = _record(result.get("route_decision") or result.get("prompt_route_decision"))
    context = _record(result.get("prompt_execution_context") or decision.get("execution_context"))
    diagnostics = _record(decision.get("route_diagnostics") or result.get("route_diagnostics"))
    for owner in (result, decision, context):
        for source in (owner, _record(owner.get("extras")), _record(owner.get("metadata"))):
            trace = _record(source.get("routing_inspector"))
            if trace:
                return trace, diagnostics
    return {}, diagnostics


def _text(value, limit=500) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return str(value)
    if not isinstance(value, str):
        return ""
    return value if len(value) <= limit else value[:limit] + " … [truncated]"


def _items(values, render=_text, separator="\n") -> str:
    if not isinstance(values, (list, tuple)):
        return _text(values)
    lines = [render(value) for value in values[:16]]
    if len(values) > 16:
        lines.append(f"… {len(values) - 16} more omitted")
    return separator.join(filter(None, lines))


def _fields(value, keys) -> str:
    data = _record(value)
    parts = []
    for key in keys:
        field = _items(data.get(key), separator=", ")
        if field:
            parts.append(f"{key.replace('_', ' ').capitalize()} · {field}")
    return _text("   /   ".join(parts), 1600)


def _report(trace: dict, diagnostics: dict) -> str:
    """Render only display fields. Do not include raw context or provider payloads."""
    if not trace and not diagnostics:
        return "<p>No routing record is available. Send a request, then refresh this view.</p>"
    rows = []

    def row(label, text, empty=""):
        if text or empty:
            body = escape(_text(text, 3000) or empty).replace("\n", "<br>")
            rows.append(f'<tr><td width="26%"><b>{label}</b></td><td>{body}</td></tr>')

    if trace:
        row("Original request", _text(trace.get("request"), 3000), "Not recorded")
        row("Semantic intent", _text(trace.get("objective")), "Not recorded")
        row("Deliverable", _text(trace.get("deliverable")))
        row("Target", _fields(trace.get("target"), ("host", "project", "files", "symbols", "assets", "objects")))
        row("Constraints", _items(trace.get("constraints")), "None recorded")
        row("Permissions", _fields(trace.get("permissions"), ("read", "write", "execute")))
        row("Context discovery", _items(trace.get("context"), lambda v: _fields(v, ("kind", "source"))),
            "No context recorded")
        stage_fields = ("id", "action", "host", "depends_on", "status", "text")
        row("Planned stages", _items(trace.get("stages"), lambda v: _fields(v, stage_fields)))
        review = _record(trace.get("plan_review"))
        if review:
            row("Plan review", _fields(review, ("status", "cause", "repairs", "elapsed_ms")))
            row("Unresolved requirements", _items(review.get("outstanding")))
    else:
        row("Limited record", "The result contains route diagnostics only.")

    row("Selected route", _text(trace.get("selected_route") or diagnostics.get("selected_route")), "Not recorded")
    row("Reasons", _items(trace.get("reasons")) or _text(diagnostics.get("selected_reason")), "Not recorded")
    row("Alternatives", _items(trace.get("alternatives") or diagnostics.get("rejected_routes")), "None recorded")
    if trace:
        row("Overrides and conflicts", _items(trace.get("conflicts")), "None recorded")
        row("Final dispatch", _text(trace.get("dispatch")), "Not recorded")
    else:
        row("Execution route", _text(diagnostics.get("execution_route")))
    row("Handler", _text(diagnostics.get("handler_id")))
    row("Confidence", _text(diagnostics.get("confidence")))
    row("Candidate scores", _items(diagnostics.get("candidates"), lambda v: _fields(v, ("route", "score", "reasons"))))
    row("Warnings", _items(diagnostics.get("warnings")))
    return '<table width="100%" cellpadding="5" cellspacing="0">' + "".join(rows) + "</table>"


class RoutingInspectorDialog(QDialog):
    """Modeless snapshot. Opening or refreshing never reruns routing or writes logs."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("Routing Inspector")
        self.resize(820, 640)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Latest routing decision in this window"))
        self.report = QTextEdit()
        self.report.setReadOnly(True)
        self.report.setAccessibleName("Routing decision details")
        layout.addWidget(self.report, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.close)
        refresh = buttons.addButton("Refresh", QDialogButtonBox.ActionRole)
        refresh.clicked.connect(self.refresh)
        layout.addWidget(buttons)

    def refresh(self) -> None:
        self.report.setHtml(_report(*_snapshot(self.parent())))
