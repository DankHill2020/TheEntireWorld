"""Exercise the real simulation editor and solver offscreen, without the native viewport."""

from __future__ import annotations

import csv
import json
import os
from threading import Event
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QPointF, QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QDoubleSpinBox, QLineEdit, QMenu, QWidget
from PySide6.QtTest import QTest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime import scientific_simulation as simulation
from tech_connector.ui.game_engine.scientific_workspace import SimulationWorkspace


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def workspace(app, tmp_path):
    editor = SimulationWorkspace(TCEditorAPI(tmp_path))
    editor.show()
    app.processEvents()
    try:
        yield editor
    finally:
        editor.stop()
        editor.hide()
        editor.deleteLater()
        app.processEvents()


def _until(app, condition):
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "UI did not receive the expected solver event"
        app.processEvents()
        time.sleep(.002)


def _solve(app, editor):
    editor.run_button.click()
    assert editor.worker and not editor.export.isEnabled()
    _until(app, lambda: editor.worker is None)
    assert editor.result and editor.result["verified"], editor.status.text()
    assert editor.progress.value() == 100
    assert editor.export.isEnabled()
    assert editor.slider.maximum() == len(editor.result["frames"]) - 1
    app.processEvents()


@pytest.mark.parametrize("key", tuple(simulation.templates()))
def test_templates_solve_and_replay_actual_measurements(app, workspace, key):
    editor = workspace
    editor.new_template(key)
    assert editor.spec == simulation.template(key)
    initial = editor.initial
    assert editor.slider.maximum() == 0 and not editor.export.isEnabled()
    _solve(app, editor)
    assert editor.result["frames"][0] == initial
    assert "elapsed_ms" in editor.diagnostics.toPlainText()
    assert "Peak energy error" in editor.summary.text()
    if "max_relative_state_difference" in editor.result["diagnostics"]:
        grid = not editor.in_volume and editor.plot.cells
        assert ("Grid sensitivity" if grid else "Step sensitivity") in editor.summary.text()
    editor.slider.setValue(0)
    assert editor.plot.index == 0
    editor.play.click()
    assert editor.timer.isActive()
    editor._next()
    assert editor.plot.index == 1
    editor.play.click()
    assert not editor.timer.isActive()
    editor.slider.setValue(editor.slider.maximum() // 2)
    frame = editor.result["frames"][editor.slider.value()]
    assert editor.plot.frames[editor.plot.index] == frame
    if "volume" in frame:
        assert editor.in_volume and editor.plot is editor.volume_view
        assert not editor.body.isVisible() and editor.backend.isVisible()
        assert editor.volume_view.measurement()["name"] in editor.readout.text()
        _until(app, lambda: editor.plot._raster and editor.plot._raster[0].width() > 96)
        assert not editor.plot._error and not editor.grab().isNull()
        return
    editor.body.setCurrentIndex(editor.body.count() - 1)
    assert frame["bodies"][-1]["name"] in editor.readout.text()
    if key == "heated_rod":
        assert editor.plot.quantity == "temperature"
        assert editor.plot.ranges["temperature"] == pytest.approx([300, 400])
        assert len(editor.plot.links) == 11
        assert frame["bodies"][0]["temperature"] < 400
    if key == "orbit":
        assert editor.plot.span[0] > 7.e8
        assert editor.plot.span[1] > 7.e8
    if "pressure" in frame["bodies"][0]:
        assert not editor.fields["mass"].isEnabled()
        assert "Pa" in editor.readout.text()
        assert "kg/m³" in editor.readout.text()
        for key in ("density", "pressure", "temperature"):
            editor.colors.setCurrentIndex(editor.colors.findData(key))
            assert editor.plot.quantity == key
    assert not editor.grab().isNull()


def _enter(editor, field, text):
    box = editor.fields[field]
    box.setFocus()
    box.selectAll()
    QTest.keyClicks(box, text)
    return editor._apply_fields()


def test_units_undo_save_reload_conflict_and_invalid_draft(app, workspace, tmp_path):
    editor = workspace
    editor.new_template("projectile")
    assert _enter(editor, "position", "3 km, 4 m, 0")
    assert editor.spec["bodies"][0]["position"] == [3000, 4, 0]
    assert editor.save(name="TravelStudy")
    asset_id = editor.asset_id
    assert not editor.has_unsaved_changes()
    assert _enter(editor, "mass", "2 kg")
    assert editor.spec["bodies"][0]["mass"] == 2.
    editor.undo.click()
    assert editor.spec["bodies"][0]["mass"] == 1. and not editor.has_unsaved_changes()
    editor.redo.click()
    assert editor.save()
    editor.new_template("binary_star")
    assert editor.open_asset(asset_id)
    assert editor.spec["bodies"][0]["mass"] == 2.
    assert not _enter(editor, "mass", "8 m")
    editor.run()
    assert not editor.worker and not editor.save()
    editor.revert_fields.click()
    assert not editor.has_unsaved_changes() and editor.fields["mass"].isEnabled()
    editor.inspector.setCurrentIndex(1)
    editor.json.setPlainText('{"bodies": []}')
    assert not editor._apply_fields()
    assert editor.spec["bodies"][0]["mass"] == 2.
    editor._revert()
    editor.inspector.setCurrentIndex(0)
    assert _enter(editor, "steps", "25")
    api = TCEditorAPI(tmp_path)
    api.update_scientific_simulation(asset_id, simulation.template("orbit"))
    assert not editor.save()
    assert editor.has_unsaved_changes()
    assert api.inspect_scientific_simulation(asset_id)["spec"]["bodies"][0]["name"] == "Planet"
    assert editor.save(as_new=True, name="Shorter")
    assert editor.asset_id != asset_id


def test_recording_export_uses_cached_trajectory_and_invalidates_on_edit(workspace, app, tmp_path):
    editor = workspace
    editor.new_template("heat_exchange")
    _solve(app, editor)
    editor.slider.setValue(2)
    frames = editor.result["frames"]
    for suffix in ("csv", "json", "vtk"):
        assert editor.export_frames(tmp_path / f"heat.{suffix}")
    with (tmp_path / "heat.csv").open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
        assert len(rows) == sum(len(frame["bodies"]) for frame in frames)
        assert float(rows[-1]["temperature_K"]) == frames[-1]["bodies"][-1]["temperature"]
    assert json.loads((tmp_path / "heat.json").read_text(encoding="utf-8"))["frames"] == frames
    assert f'time_s={frames[-1]["time_s"]}' in (tmp_path / "heat.vtk").read_text(encoding="utf-8")
    assert _enter(editor, "temperature", "340 K")
    assert not editor.export.isEnabled() and not editor.result
    assert not editor.export_frames(tmp_path / "stale.csv")
    assert not (tmp_path / "stale.csv").exists()


def test_edit_gas_units_and_compare_cell_values(app, workspace):
    editor = workspace
    editor.new_template("shock_tube")
    editor.colors.setCurrentIndex(editor.colors.findData("pressure"))
    editor.palette_box.setCurrentText("Ocean")
    editor.compare.click()
    assert _enter(editor, "left.pressure", "70 kPa")
    assert _enter(editor, "right.density", "0.55 kg/m3")
    assert editor.spec["gas"]["left"]["pressure"] == 70000.
    assert editor.spec["gas"]["right"]["density"] == .55
    assert editor.spec["bodies"] == []
    assert editor.comparison.isVisible() and "-30000 Pa" in editor.comparison.text()
    assert editor.plot.quantity == "pressure"
    assert editor.palette_box.currentText() == "Ocean"
    assert not _enter(editor, "cells", "1")
    editor.revert_fields.click()
    assert editor.fields["cells"].text() == str(editor.spec["gas"]["cells"])
    editor.compare.click()
    assert not editor.comparison.isVisible()


def test_volume_authoring_rotation_and_exact_cell_measurements(workspace, app):
    editor = workspace
    editor.new_template("thermal_diffusion")
    assert editor.in_volume and not editor.backend.model().item(editor.backend.findData("gpu")).isEnabled()
    assert _enter(editor, "volume.shape", "9, 8, 7")
    assert _enter(editor, "volume.size", "8 cm, 0.1 m, 12 cm")
    assert _enter(editor, "volume.thermal_conductivity", "37 W/m/K")
    assert _enter(editor, "volume.temperature_delta", "-10 K")
    assert not _enter(editor, "volume.temperature_delta", "-400 K")
    editor.revert_fields.click()
    assert editor.spec["volume"]["temperature_delta"] == -10.
    editor.undo.click()
    editor.redo.click()
    assert editor.save(name="ColdVolume")
    asset = editor.asset_id
    editor.new_template("projectile")
    assert editor.plot is editor.trajectory and not editor.in_volume
    assert editor.open_asset(asset)
    assert editor.spec["volume"]["shape"] == [9, 8, 7]
    assert editor.spec["volume"]["thermal_conductivity"] == 37.
    assert editor.spec["volume"]["size"] == pytest.approx([.08, .1, .12])
    _solve(app, editor)
    view = editor.volume_view
    camera = view.camera
    QTest.keyClick(view, Qt.Key_Right)
    QTest.keyClick(view, Qt.Key_Up)
    assert view.camera.elevation > camera.elevation and view.camera.yaw != camera.yaw
    frame = editor.result["frames"][-1]["volume"]
    values = frame["fields"]["temperature"]
    for mode, cell in (("XY", (0, 7, 1)), ("XZ", (0, 1, 6)), ("YZ", (1, 0, 6))):
        view.plane.setCurrentIndex(view.plane.findData(mode))
        view.layer.setValue(2)
        app.processEvents()
        pos = (view._rect.topLeft() + QPointF(3, 3)).toPoint()
        QTest.mouseClick(view, Qt.LeftButton, pos=pos)
        assert view.probe == cell
        x, y, z = cell
        assert view.measurement()["temperature"] == values[x + 9*(y + 8*z)]
        assert view.measurement()["position"] == pytest.approx([
            (x+.5)*.08/9, (y+.5)*.1/8, (z+.5)*.12/7])
    editor.compare.click()
    editor.slider.setValue(0)
    assert editor.name.text() in editor.comparison.text() and "coldvolume" in editor.name.text().lower()
    view.plane.setCurrentIndex(0)
    view.reverse.click()
    view.opacity.setValue(37)
    view.cutoff.setValue(19)
    view.lighting.click()
    assert not editor.has_unsaved_changes() and not editor.grab().isNull()


def test_volume_ray_opacity_and_cache_do_not_rewrite_measurements(workspace, app):
    editor = workspace
    editor.new_template("gas_cloud")
    assert editor.backend.model().item(editor.backend.findData("gpu")).isEnabled()
    view = editor.volume_view
    _until(app, lambda: view._raster and view._raster[0].width() > 96)
    image, hits = view._raster
    assert (hits >= 0).any()
    raw = view.measurement()
    view.opacity.setValue(0)
    app.processEvents()
    assert (view._raster[1] == -1).all()
    assert view.measurement() == raw
    view.opacity.setValue(60)
    app.processEvents()
    assert view._raster[0].cacheKey() == image.cacheKey()
    view.reverse.click()
    app.processEvents()
    assert view._raster[0].cacheKey() != image.cacheKey()
    assert view.measurement() == raw and not editor.has_unsaved_changes()


def test_volume_bakes_only_selected_verified_frame_to_confirmed_level(workspace, app, monkeypatch, tmp_path):
    from tech_connector.ui.game_engine import scientific_volume_dialogs as dialogs

    editor = workspace
    editor.new_template("heated_liquid")
    assert not editor.bake.isEnabled()
    level = editor.api.create_asset("tc.level", "TemperatureStudy", folder="Assets/Levels")
    path = editor.api.database.asset(level.asset_id).source_path
    _solve(app, editor)
    assert editor.bake.isEnabled()
    old = path.read_bytes()
    editor.bake.click()
    assert path.read_bytes() == old and "Save this experiment" in editor.status.text()
    assert editor.save(name="RisingDye")
    editor.slider.setValue(1)
    monkeypatch.setattr(editor, "_pick_asset", lambda *a: level.asset_id)
    monkeypatch.setattr(dialogs, "placement_options", lambda *a: None)
    editor.bake.click()
    assert path.read_bytes() == old
    options = dict(center=(2., 3., 4.), size=(.7, .8, .9), extinction=4., replace_existing=False)
    monkeypatch.setattr(dialogs, "placement_options", lambda *a: options)
    editor.bake.click()
    saved = path.read_bytes()
    assert saved != old, editor.status.text()
    _, _, _, world = editor.api.level_authoring._load(level.asset_id)
    volume = world["scientific_volume"]
    assert volume["step"] == editor.result["frames"][1]["step"]
    assert tuple(volume["center"]) == options["center"]
    assert volume["channel"] == "tracer"
    editor.bake.click()
    assert path.read_bytes() == saved and "Confirm replacement" in editor.status.text()
    options["replace_existing"] = True
    options["playback_seconds"] = 3.
    editor.bake.click()
    _, _, _, world = editor.api.level_authoring._load(level.asset_id)
    volume = world["scientific_volume"]
    assert volume["playback_seconds"] == 3. and volume["samples"] == len(editor.result["frames"])
    saved = path.read_bytes()
    editor.api.update_scientific_simulation(editor.asset_id, simulation.template("gas_cloud"))
    editor.bake.click()
    assert path.read_bytes() == saved and "changed" in editor.status.text()
    assert editor.export_frames(tmp_path / "test.vtk")
    vtk = (tmp_path / "test.vtk").read_text(encoding="utf-8")
    assert "DATASET STRUCTURED_POINTS" in vtk and "SCALARS tracer" in vtk


def test_mesh_source_survives_edits_undo_save_and_phase_changes(workspace, app, monkeypatch, tmp_path):
    from tech_connector.ui.game_engine import scientific_volume_dialogs as dialogs

    editor = workspace
    path = tmp_path / "wedge.obj"
    path.write_text("v 0 0 0\nv 0.1 0 0\nv 0 0.1 0\nv 0 0 0.1\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n")
    original = path.read_bytes()
    source = editor.api.import_asset(path, type_id="tc.static_mesh")
    editor.new_template("thermal_diffusion")
    monkeypatch.setattr(editor, "_pick_asset", lambda *a: source.asset_id)
    monkeypatch.setattr(dialogs, "mesh_options", lambda *a: dict(mode="solid", padding=.2))
    editor.mesh.click()
    _until(app, lambda: editor.worker is None)
    volume = editor.spec["volume"]
    assert volume["profile"] == "mesh", editor.status.text()
    mask = volume["source"]
    assert mask["occupied_cells"] > 0
    assert editor.fields["volume.shape"].isReadOnly() and editor.fields["volume.size"].isReadOnly()
    assert _enter(editor, "volume.temperature", "400 K")
    assert _enter(editor, "volume.temperature_delta", "-140 K")
    monkeypatch.setattr(dialogs, "phase_options", lambda *a: dict(melting_point=340., latent_heat=14000.))
    editor.phase.click()
    assert editor.spec["volume"]["source"] == mask
    editor.clear_mesh.click()
    assert editor.spec["volume"]["profile"] == "gaussian" and "source" not in editor.spec["volume"]
    editor.undo.click()
    assert editor.spec["volume"]["source"] == mask
    assert editor.save(name="WedgeTest")
    asset_id = editor.asset_id
    editor.new_template("orbit")
    assert editor.open_asset(asset_id) and editor.spec["volume"]["source"] == mask
    _solve(app, editor)
    frames = editor.result["frames"]
    initial, final = [frame["volume"]["fields"] for frame in (frames[0], frames[-1])]
    assert sum(initial["solid_fraction"]) == mask["occupied_cells"]
    assert sum(final["liquid_fraction"]) > 0
    assert sum(final["liquid_fraction"]) + sum(final["solid_fraction"]) == pytest.approx(mask["occupied_cells"])
    assert path.read_bytes() == original


def test_volume_dialogs_collect_units_and_explicit_animation_choices(app, workspace):
    from tech_connector.ui.game_engine import scientific_volume_dialogs as dialogs

    def set_material():
        dialog = app.activeModalWidget()
        inputs = dialog.findChildren(QLineEdit)
        inputs[0].setText("340 K")
        inputs[1].setText("29 kJ/kg")
        dialog.accept()

    def set_animation():
        dialog = app.activeModalWidget()
        dialog.findChildren(QCheckBox)[0].click()
        dialog.findChild(QDoubleSpinBox).setValue(2.5)
        dialog.accept()

    QTimer.singleShot(0, set_material)
    assert dialogs.phase_options(workspace, {}) == {"melting_point": 340., "latent_heat": 29000.}
    QTimer.singleShot(0, set_animation)
    options = dialogs.placement_options(workspace, "Level", .02, "temperature", [1., 2., 3.])
    assert options["playback_seconds"] == 2.5 and not options["replace_existing"]
    assert options["size"] == (1., 2., 3.)
    assert options["form_seconds"] == 0. and not options["target_mesh_asset_id"]
    QTimer.singleShot(0, lambda: app.activeModalWidget().accept())
    assert dialogs.mesh_options(workspace) == {"mode": "solid", "padding": .2}
    QTimer.singleShot(0, lambda: app.activeModalWidget().reject())
    assert dialogs.placement_options(workspace, "Level", .02, "temperature", [1., 2., 3.]) is None


def test_volume_dialog_can_target_a_pose_and_clears_pose_when_changing_mesh(app, workspace, monkeypatch):
    from PySide6.QtWidgets import QPushButton
    from tech_connector.ui.game_engine.scientific_volume_dialogs import placement_options

    api = workspace.api
    skeleton = api.create_skeleton("Rig", bones=[{"name": "root"}]).asset_id
    skinned = api.create_skeletal_mesh_asset("Actor", skeleton_id=skeleton).asset_id
    clip = api.create_animation_clip("Reach", skeleton_id=skeleton, duration_seconds=3.).asset_id
    path = api.project_root / "Column.obj"
    path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    static = api.import_asset(path, type_id="tc.static_mesh").asset_id
    choices = iter((skinned, clip, skinned, clip, static))
    monkeypatch.setattr(workspace, "_pick_asset", lambda *args: next(choices))

    def select_pose(change_mesh=False):
        dialog = app.activeModalWidget()
        try:
            buttons = dialog.findChildren(QPushButton)
            target = next(button for button in buttons if button.text().startswith("Choose a mesh"))
            pose = next(button for button in buttons if button.text().startswith("Reference pose"))
            target.click()
            pose.click()
            duration, transition, sample = dialog.findChildren(QDoubleSpinBox)
            transition.setValue(1.25)
            sample.setValue(1.5)
            if change_mesh:
                target.click()
        finally:
            dialog.accept()

    QTimer.singleShot(0, select_pose)
    options = placement_options(workspace, "Level", .02, "temperature", [1., 2., 3.])
    assert options["target_mesh_asset_id"] == skinned and options["form_seconds"] == 1.25
    assert options["target_clip"] == clip and options["target_time_s"] == 1.5
    QTimer.singleShot(0, lambda: select_pose(True))
    options = placement_options(workspace, "Level", .02, "temperature", [1., 2., 3.])
    assert options["target_mesh_asset_id"] == static and options["form_seconds"] == 1.25
    assert not options["target_clip"] and options["target_time_s"] == 0.


def test_pause_cancel_close_and_late_completion_preserve_previous_result(app, workspace, monkeypatch):
    editor = workspace
    editor.new_template("heat_exchange")
    _solve(app, editor)
    previous = editor.result
    real = simulation.simulate
    release, started, done = Event(), Event(), Event()

    def busy(spec, **kwargs):
        if kwargs.get("until_step") == 0:
            return real(spec, **kwargs)
        started.set()
        assert release.wait(5)
        done.set()
        return previous

    monkeypatch.setattr(simulation, "simulate", busy)
    editor.run()
    _until(app, started.is_set)
    editor.pause.click()
    job = editor.worker
    assert not job.resume.is_set()
    editor.cancel.click()
    assert job.cancel.is_set() and job.resume.is_set()
    release.set()
    _until(app, lambda: not editor.worker)
    assert editor.result is previous and "Cancelled" in editor.status.text()
    release.clear()
    started.clear()
    done.clear()
    editor.run()
    _until(app, started.is_set)
    job = editor.worker
    editor.close()
    assert not editor.worker and job.cancel.is_set()
    editor.new_template("projectile")
    editor.show()
    release.set()
    _until(app, done.is_set)
    app.processEvents()
    assert not editor.result and editor.plot.frames == [editor.initial]


def test_garden_tools_and_saved_asset_share_one_workspace(app, tmp_path):
    from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow

    def viewport(parent):
        panel = QWidget(parent)
        panel.selected_level_actor_proxies = lambda: []
        return panel

    window = EngineWorkspaceWindow(tmp_path, viewport_factory=viewport)
    try:
        menus = window.menuBar().findChildren(QMenu)
        for label in ("Tools", "Physics"):
            menu = next(child for child in menus if child.title() == label and child.parentWidget() == window.menuBar())
            item = next(action for action in menu.actions() if action.text().startswith("Physics and Simulation"))
            item.trigger()
            editor = window._simulation_workspace
            assert editor.isVisible()
        editor.new_template("radiative_cooling")
        assert editor.save(name="Radiator")
        asset = editor.asset_id
        editor.new_template("orbit")
        assert window.open_asset_id(asset)
        assert window._simulation_workspace is editor
        assert editor.spec["bodies"][0]["name"] == "Plate"
        assert _enter(editor, "temperature", "850 K")
        assert window.save_all()
        assert editor.api.inspect_scientific_simulation(asset)["spec"]["bodies"][0]["temperature"] == 850.
        window.close()
        assert not editor.isVisible()
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()
