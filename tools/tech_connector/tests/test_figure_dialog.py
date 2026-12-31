"""Offline review, approval and variant behavior without model calls."""
from contextlib import nullcontext
from copy import deepcopy
import threading
import time

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QMainWindow

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.services.prompt import prompt_execution_context_service
from tech_connector.ui.game_engine import figure_dialog


def test_review_before_build_and_reuse_design(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    window.project_root = tmp_path
    window.database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    calls = []
    ui = threading.get_ident()

    class Stub:
        settings = {}
        project_root = tmp_path

        def plan_figure(self, prompt, *, host, style, figure_design, progress_callback):
            assert threading.get_ident() != ui
            calls.append(("review", host, prompt, style, figure_design))
            progress_callback({"message": "Planning"})
            design = deepcopy(figure_design) if figure_design else dict(
                name="Bird", kind="creature", form={"wings": True},
                style=dict(preset="vinyl", palette="berry", head_scale=1., eye_scale=1.))
            design["style"].update(style)
            name = design["name"]
            return {"ok": True, "visual_review": {"design": design}, "graph": {"actions": [
                {"type": "execute_dcc", "id": "build", "args": {"operation": "editor.build_figure",
                    "host": host, "params": {"name": name, "parts": [{"count": 2}]}}},
                {"type": "query_dcc", "id": "check", "args": {"operation": "editor.inspect_figure",
                    "host": host, "params": {"name": name}}},
            ]}}

        def execute_action_graph(self, graph, *, approved, policy):
            assert threading.get_ident() != ui
            calls.append(("execute", approved, policy))
            name = graph["actions"][0]["args"]["params"]["name"]
            path = tmp_path / "Assets" / "Figures" / name / (name + ".tcscene")
            path.parent.mkdir(parents=True)
            path.write_bytes(b"fixture")
            return {"status": "completed", "acceptance": {"verified": True}, "results": {
                "check": {"ok": True, "raw_result": {"ok": True, "host": "tech_connector",
                    "operation": "editor.inspect_figure", "result": {
                        "ok": True, "name": name, "has_geometry": True, "path": str(path)}}}}}

    monkeypatch.setattr(figure_dialog, "_api", lambda root, licensing: Stub())
    monkeypatch.setattr(prompt_execution_context_service, "_development_route_lock", lambda _: nullcontext())
    dialog = figure_dialog.show_figure_dialog(window)

    def wait():
        until = time.monotonic() + 5
        while dialog.busy and time.monotonic() < until:
            app.processEvents()
            time.sleep(.005)
        assert not dialog.busy, dialog.status.text()

    try:
        assert figure_dialog.show_figure_dialog(window) is dialog
        assert not dialog.approve.isEnabled() and not dialog.variant.isEnabled()
        dialog.prompt.setPlainText("Design a winged creature.")
        dialog.plan.click()
        wait()
        assert dialog.approve.isEnabled(), dialog.status.text()
        assert calls == [("review", "tech_connector", "Design a winged creature.", {}, None)]
        dialog.options["head_scale"].setValue(1.15)
        assert not dialog.approve.isEnabled()
        dialog.variant.click()
        dialog.name.setText("Bird")
        dialog.plan.click()
        assert not dialog.busy and "new name" in dialog.status.text()
        dialog.name.setText("NewBird")
        palette = dialog.options["palette"]
        palette.setCurrentIndex(palette.findData("coastal"))
        dialog.plan.click()
        wait()
        assert calls[-1][3] == {"palette": "coastal", "head_scale": 1.15}
        assert calls[-1][4]["form"]["wings"] and calls[-1][4]["name"] == "NewBird"
        assert not any(row[0] == "execute" for row in calls)
        dialog.approve.click()
        wait()
        assert calls[-1] == ("execute", True, {"original_prompt": calls[-2][2], "require_recoverable_writes": True})
        assert "NewBird.tcscene" in dialog.status.text(), dialog.status.text()
        assert not dialog.approve.isEnabled()
        dialog.plan.click()
        wait()
        assert not dialog.approve.isEnabled() and "already exists" in dialog.status.text()
        dialog.name.setText("NextBird")
        dialog.plan.click()
        wait()
        window.project_root = tmp_path.parent
        dialog.approve.click()
        assert "project changed" in dialog.status.text()
        assert sum(row[0] == "execute" for row in calls) == 1
    finally:
        dialog.close()
        # The test has no running event loop. Finish WA_DeleteOnClose while
        # the dialog and its workspace still have live Python owners.
        QCoreApplication.sendPostedEvents(dialog, QEvent.DeferredDelete)
        window.close()
