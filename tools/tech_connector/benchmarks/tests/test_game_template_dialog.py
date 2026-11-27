from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from tech_connector.ui.game_engine.game_template_dialog import GameTemplateDialog


class _DatabaseStub:
    def __init__(self, stems: tuple[str, ...] = ()) -> None:
        self._records = [SimpleNamespace(source_path=Path(f"C:/project/Assets/{stem}.tcasset")) for stem in stems]

    def list_assets(self):
        return list(self._records)


class _TemplateApiStub:
    def __init__(self, stems: tuple[str, ...] = ()) -> None:
        self.database = _DatabaseStub(stems)
        self.calls: list[dict] = []

    def available_game_templates(self):
        return ({
            "template_id": "playable_sandbox", "variant_id": "standard",
            "display_name": "Playable Sandbox", "description": "A playable starter game.",
            "dimensionality": "3d", "camera_mode": "third_person", "movement_mode": "free_3d",
            "default_visual_style": "stylized_pbr", "maturity": "production",
        },)

    def available_game_quality_profiles(self):
        return ()

    def game_project_name_availability(self, project_name):
        token = str(project_name).casefold()
        stems = {record.source_path.stem.casefold() for record in self.database.list_assets()}
        used = any(token == stem or f"_{token}_" in f"_{stem}_" for stem in stems)
        return {"project_name": project_name, "available": not used, "conflicts": []}

    def create_game_project_from_template(self, **arguments):
        self.calls.append(dict(arguments))
        return {
            "template_id": arguments["template_id"], "variant_id": arguments["variant_id"],
            "level_asset_id": "level-1", "ready_to_play": True,
            "validation": {"ready_to_play": True, "issues": []},
        }


def _wait_for_creation(dialog: GameTemplateDialog, timeout_ms: int = 3000) -> None:
    elapsed = 0
    while dialog._creation_task is not None and elapsed < timeout_ms:
        QTest.qWait(20)
        elapsed += 20
    assert dialog._creation_task is None


def test_template_dialog_chooses_a_collision_free_default_name(tmp_path):
    app = QApplication.instance() or QApplication([])
    api = _TemplateApiStub(("IM_StarterGame", "L_StarterGame2_Default"))
    dialog = GameTemplateDialog(tmp_path, api=api)
    try:
        assert dialog.name_edit.text() == "StarterGame3"
    finally:
        dialog.close()
        app.processEvents()


def test_template_creation_runs_off_ui_thread_and_finishes_safely(tmp_path):
    app = QApplication.instance() or QApplication([])
    api = _TemplateApiStub()
    dialog = GameTemplateDialog(tmp_path, api=api)
    dialog.show()
    try:
        dialog._create()
        assert dialog._creation_task is not None
        assert dialog.create_button.isEnabled() is False
        dialog.reject()
        assert dialog.result() == 0
        _wait_for_creation(dialog)
        assert dialog.result() == QDialog.Accepted
        assert api.calls[0]["project_name"] == "StarterGame"
        assert dialog.receipt["ready_to_play"] is True
    finally:
        dialog.close()
        app.processEvents()


def test_template_collision_race_is_recovered_inline_without_an_error_dialog(tmp_path):
    app = QApplication.instance() or QApplication([])
    api = _TemplateApiStub(("IM_StarterGame",))
    dialog = GameTemplateDialog(tmp_path, api=api)
    try:
        dialog.name_edit.setText("StarterGame")
        dialog._creation_task = None
        dialog._creation_finished({
            "receipt": None, "error_type": "FileExistsError", "error": "race",
        })
        assert dialog.name_edit.text() == "StarterGame2"
        assert "Ready to create StarterGame2" in dialog.status_label.text()
        assert dialog.result() == 0
    finally:
        dialog.close()
        app.processEvents()


def test_non_name_file_collision_reports_the_real_resource_error(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    api = _TemplateApiStub()
    shown = []
    monkeypatch.setattr(
        "tech_connector.ui.game_engine.game_template_dialog.QMessageBox.critical",
        lambda _parent, title, message: shown.append((title, message)),
    )
    dialog = GameTemplateDialog(tmp_path, api=api)
    try:
        dialog._creation_finished({
            "receipt": None, "error_type": "FileExistsError",
            "error": "Shared starter texture differs from the built-in resource.",
        })
        assert dialog.name_edit.text() == "StarterGame"
        assert "resource conflicted" in dialog.status_label.text()
        assert shown == [(
            "Starter game was not created",
            "Shared starter texture differs from the built-in resource.",
        )]
    finally:
        dialog.close()
        app.processEvents()
