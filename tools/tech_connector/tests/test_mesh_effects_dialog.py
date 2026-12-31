"""Offscreen Garden actions with real level, mesh and effect assets."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QScrollArea, QWidget

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow
from tech_connector.ui.game_engine.mesh_effects import (
    MeshEffectsDialog, WaveSurfaceDialog, _active_level, show_mesh_effects,
)


class Host(QWidget):
    _check_saved_level = EngineWorkspaceWindow._check_saved_level
    _reload_bound_level = EngineWorkspaceWindow._reload_bound_level

    def __init__(self, api, level):
        super().__init__()
        self.api, self.level = api, level
        self.database, self.registry, self.project_root = api.database, api.registry, api.project_root
        self.current_level_path = level.source_path
        self._mode = "edit"
        self._pending_level_load_path = ""
        self.viewport = SimpleNamespace(_scene_lifecycle=SimpleNamespace(dirty=False))
        self.reloads, self.messages = [], []

    def load_level(self, path, *, show_viewport):
        self.reloads.append((Path(path), show_viewport))
        return True

    def _status(self, message):
        self.messages.append(message)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def host(app, tmp_path):
    api = TCEditorAPI(tmp_path / "garden")
    level = api.create_asset("tc.level", "Study", folder="Assets/Levels")
    window = Host(api, api.database.asset(level.asset_id))
    yield window
    window.close()
    window.deleteLater()
    app.processEvents()


def _mesh(host, tmp_path):
    src = tmp_path / "Tetra.obj"
    src.write_text("v 1 0 0\nv 0 1 0\nv 0 0 1\nv 0 0 0\nf 1 2 3\nf 2 1 4\nf 3 2 4\nf 1 3 4\n")
    return host.api.import_asset(src, type_id="tc.static_mesh")


def _answer(monkeypatch, result):
    monkeypatch.setattr(QMessageBox, "question", lambda *args: result)


def test_physics_menu_opens_saved_level_action(app, tmp_path, monkeypatch):
    def viewport(parent):
        view = QWidget(parent)
        view.selected_level_actor_proxies = lambda: []
        return view

    alerts = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, message: alerts.append(message))
    window = EngineWorkspaceWindow(tmp_path, viewport_factory=viewport)
    try:
        physics = next(menu for menu in window.menuBar().findChildren(QMenu)
                       if menu.title() == "Physics" and menu.parentWidget() == window.menuBar())
        for title in ("Mesh Effects", "Wave Surface"):
            action, = (item for item in physics.actions() if item.text().startswith(title))
            action.trigger()
        assert len(alerts) == 2 and all("saved Garden level" in message for message in alerts)
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_empty_project_guidance_and_guards(host, monkeypatch):
    dialog = MeshEffectsDialog(host, host.api, _active_level(host))
    assert not dialog.save.isEnabled() and "Import an OBJ" in dialog.issue.text()
    dialog.mode.setCurrentIndex(1)
    assert not dialog.save.isEnabled() and "skinned OBJ" in dialog.issue.text()
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    host._mode = "play"
    show_mesh_effects(host)
    assert "stop Play" in host.messages[-1]
    host._mode = "edit"
    host.current_level_path = ""
    show_mesh_effects(host)
    assert "saved Garden level" in host.messages[-1] and not host.reloads


def test_melt_confirmation_cook_and_reload(host, app, monkeypatch, tmp_path):
    mesh = _mesh(host, tmp_path)
    source = host.database.asset(mesh.asset_id).source_path
    original = source.read_bytes()
    before = host.current_level_path.read_bytes()

    def interact(dialog):
        dialog.resize(490, 420)
        dialog.show()
        app.processEvents()
        scroll = dialog.findChild(QScrollArea)
        assert scroll.verticalScrollBar().maximum() > 0
        assert dialog.save.isVisible() and dialog.save.isEnabled()
        assert dialog.mesh.currentData() == mesh.asset_id
        dialog.name.setText("Wax")
        dialog.amount.setValue(44)
        dialog.threshold.setValue(10)
        dialog.reform.setValue(3.5)
        dialog.scale.setValue(.5)
        dialog.xyz[2].setValue(-2)
        _answer(monkeypatch, QMessageBox.Cancel)
        dialog.save.click()
        assert host.current_level_path.read_bytes() == before
        _answer(monkeypatch, QMessageBox.Save)
        dialog.save.click()
        assert dialog.result() == QDialog.Accepted, dialog.issue.text()
        return dialog.result()

    monkeypatch.setattr(MeshEffectsDialog, "exec", interact)
    EngineWorkspaceWindow.show_mesh_effects(host)
    assert host.reloads == [(host.current_level_path, False)]
    assert "Wax" in host.messages[-1] and source.read_bytes() == original
    actor = next(a for a in host.api.level_actors(host.level.asset_id) if a["name"] == "Wax")
    assert actor["transform"]["position"] == [0, 1, -2]
    assert actor["collider"]["half_extents"] == [.25] * 3
    stage, = actor["mesh_deformers"]
    assert stage["amount"] == .44 and stage["threshold"] == .1 and stage["return_duration"] == 3.5
    assert stage["kind"] == "melt" and actor["source_mesh_asset_id"] == mesh.asset_id
    manifest = tmp_path / "result.tcruntime"
    compile_tcscene_for_runtime(host.current_level_path, manifest)
    assert "\tmelt\t" in manifest.read_text() and "\treform\t" in manifest.read_text()


def test_actor_filtering_formation_and_runtime_binding(host, monkeypatch, tmp_path):
    api, level = host.api, host.level.asset_id
    mesh = _mesh(host, tmp_path)
    api.create_level_actor(level, "cube", name="Base")
    target = api.create_level_actor(level, "cube", name="Figure")["actor_ids"][0]
    api.set_level_actor_render_mesh(level, "Figure", mesh.asset_id)
    api.set_level_actor_lock(level, [target], True)
    fx = api.create_effect_system("Motes", preset="sparks")
    dialog = MeshEffectsDialog(host, api, _active_level(host))
    dialog.mode.setCurrentIndex(1)
    assert dialog.source.findData(target) == -1
    assert dialog.target.count() == 1 and dialog.target.currentData() == "Figure"
    assert dialog.effect.currentData() == fx.asset_id
    dialog.source.setCurrentIndex(dialog.source.findText("Base"))
    dialog.start.setValue(80)
    assert not dialog.save.isEnabled()
    dialog.start.setValue(20)
    dialog.finish.setValue(95)
    _answer(monkeypatch, QMessageBox.Save)
    dialog.save.click()
    assert dialog.result() == QDialog.Accepted, dialog.issue.text()
    row = next(actor for actor in api.level_actors(level) if actor["name"] == "Base")
    fx_component, = (c for c in row["components"] if c["type"] == "effect")
    assert fx_component["parameters"]["formation"] == {"target": "Figure", "start": .2, "finish": .95}
    manifest = tmp_path / "formation.tcruntime"
    compile_tcscene_for_runtime(host.current_level_path, manifest)
    binding, = (line for line in manifest.read_text().splitlines() if line.startswith("FX_BIND\t"))
    assert binding.split("\t")[-3:] == ["Figure", "0.2", "0.95"]


def test_rechecks_dirty_and_external_edit_after_confirmation(host, tmp_path, monkeypatch):
    _mesh(host, tmp_path)
    dialog = MeshEffectsDialog(host, host.api, _active_level(host))
    _answer(monkeypatch, QMessageBox.Save)
    host.viewport._scene_lifecycle.dirty = True
    dialog.save.click()
    assert "Save the open level" in dialog.issue.text()
    host.viewport._scene_lifecycle.dirty = False
    host.api.create_level_actor(host.level.asset_id, "cube", name="OtherEdit")
    before = host.current_level_path.read_bytes()
    dialog.save.click()
    assert "level changed" in dialog.issue.text()
    assert host.current_level_path.read_bytes() == before and not host.reloads


def test_wave_dialog_uses_selected_actor_and_saved_values_then_restores(host, monkeypatch):
    api, level = host.api, host.level.asset_id
    api.create_level_actor(level, "cube", name="Base")
    actor_id = api.create_level_actor(level, "cube", name="Pool", scale=(6., .2, 3.))["actor_ids"][0]
    host.viewport.selected_level_actor_proxies = lambda: [{"native_id": actor_id}]
    original = api.level_actors(level)
    dialog = WaveSurfaceDialog(host, api, _active_level(host))
    assert dialog.target.currentData() == actor_id
    assert dialog.width_field.value() == 6. and dialog.depth.value() == 3.
    assert dialog.restore.isHidden()
    dialog.phase.setValue(90.)
    dialog.direction.setValue(-90.)
    dialog.amplitude.setValue(.25)
    dialog.divisions.setValue(24)
    assert "1,152 triangles" in dialog.issue.text()
    _answer(monkeypatch, QMessageBox.Cancel)
    dialog.save.click()
    assert api.level_actors(level) == original
    _answer(monkeypatch, QMessageBox.Save)
    dialog.save.click()
    assert dialog.result() == QDialog.Accepted, dialog.issue.text()
    assert api.sample_wave_surface(level, actor_id)["height"] == pytest.approx(.25)
    reopened = WaveSurfaceDialog(host, api, _active_level(host))
    assert not reopened.restore.isHidden()
    assert reopened.direction.value() == -90. and reopened.amplitude.value() == .25
    assert reopened.divisions.value() == 24
    reopened.restore.click()
    assert reopened.result() == QDialog.Accepted, reopened.issue.text()
    assert api.level_actors(level) == original


def test_wave_dialog_guides_empty_selection_and_refuses_stale_level(host, monkeypatch):
    api, level = host.api, host.level.asset_id
    dialog = WaveSurfaceDialog(host, api, _active_level(host))
    assert not dialog.save.isEnabled() and "horizontal cube" in dialog.issue.text()
    api.create_level_actor(level, "cube", name="Layer")
    pending = WaveSurfaceDialog(host, api, _active_level(host))
    api.create_level_actor(level, "cube", name="Unexpected")
    _answer(monkeypatch, QMessageBox.Save)
    pending.save.click()
    assert "level changed" in pending.issue.text()
    assert all("wave_surface" not in actor for actor in api.level_actors(level))


def test_wave_dialog_opt_in_current_reopens_and_switches_to_solid(host, monkeypatch):
    api, level = host.api, host.level.asset_id
    api.create_level_actor(level, "cube", name="Lake")
    api.create_level_actor(level, "cube", name="Solid")
    dialog = WaveSurfaceDialog(host, api, _active_level(host))
    assert dialog.water_panel.isHidden() and not dialog.interaction.currentData()
    dialog.interaction.setCurrentIndex(1)
    assert not dialog.water_panel.isHidden()
    assert dialog.water_controls["density"].value() == 1000.
    dialog.water_controls["density"].setValue(1025.)
    dialog.water_controls["flow_z"].setValue(-.54)
    dialog.water_controls["wake_strength"].setValue(.07)
    _answer(monkeypatch, QMessageBox.Save)
    dialog.save.click()
    assert dialog.result() == QDialog.Accepted, dialog.issue.text()
    lake, dry = api.level_actors(level)
    assert lake["collider"]["water"]["flow"] == [0., -.54]
    assert "water" not in dry["collider"]
    reopened = WaveSurfaceDialog(host, api, _active_level(host))
    assert reopened.interaction.currentData() and not reopened.water_panel.isHidden()
    assert reopened.water_controls["density"].value() == 1025.
    assert reopened.water_controls["wake_strength"].value() == .07
    reopened.target.setCurrentIndex(1)
    assert reopened.water_panel.isHidden()
    assert reopened.water_controls["density"].value() == 1000.
    reopened.target.setCurrentIndex(0)
    reopened.interaction.setCurrentIndex(0)
    reopened.save.click()
    assert reopened.result() == QDialog.Accepted, reopened.issue.text()
    collider = api.level_actors(level)[0]["collider"]
    assert "water" not in collider and collider["terrain_wave"]["surface_grid"]
