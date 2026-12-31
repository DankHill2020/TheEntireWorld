"""Exercise Garden's editable vehicle traction settings through the Qt asset editor."""
import os
from copy import deepcopy

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import normalize_vehicle_rig, vehicle_rig_preset


@pytest.fixture
def editor_types():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QCoreApplication, QEvent
    from tech_connector.ui.game_engine.asset_editors.rigs import VehicleDriveDialog, VehicleRigEditorWidget

    app = widgets.QApplication.instance() or widgets.QApplication([])
    yield app, VehicleDriveDialog, VehicleRigEditorWidget
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_optional_traction_settings_and_radial_entry_on_legacy_rig(editor_types):
    app, Drive, Page = editor_types
    original = vehicle_rig_preset(2)
    page = Page()
    try:
        page.load_linkage(original)
        page.load_wheels(original["wheels"])
        before = {"wheels": page.wheels()}
        page.apply_linkage(before)
        assert normalize_vehicle_rig(before) == original
        assert not page.use_drive.isChecked()
        dialog = Drive({}, page)
        assert not dialog.use_split.isChecked() and not dialog.use_abs.isChecked()
        dialog.accept()
        assert dialog.abs_settings is None and dialog.torque_split is None
        page.table.setCurrentCell(2, 0)
        page._focus_tire_stiffness()
        app.processEvents()
        cell = page.table.currentItem()
        assert cell.row() == 2 and "N/m" in page.table.horizontalHeaderItem(cell.column()).text()
        cell.setText("-4")
        assert page.validation_issues()
        cell.setText("250000")
        assert not page.validation_issues()
        assert [w["radial_stiffness"] for w in page.wheels()] == [0., 0., 250000., 0.]
    finally:
        page.deleteLater()


def test_drive_dialog_rejects_wrong_percentages_and_invalid_abs_thresholds(editor_types):
    _, Drive, Page = editor_types
    page = Page()
    try:
        page.create_six_wheel_rig()
        dialog = Drive({}, page)
        dialog.use_split.setChecked(True)
        dialog.use_abs.setChecked(True)
        assert not dialog.fields["differential_lock"].isEnabled()
        assert dialog.axles.rowCount() == 3
        dialog.axles.item(0, 2).setText("21")
        dialog.accept()
        assert dialog.result() != Drive.DialogCode.Accepted and "100%" in dialog.problem.text()
        dialog.balance.click()
        assert sum(float(dialog.axles.item(i, 2).text()) for i in range(3)) == pytest.approx(100.)
        for i, share in enumerate((32, 34, 34)):
            dialog.axles.item(i, 2).setText(str(share))
        dialog.center_lock.setText("0.45")
        dialog.axles.item(0, 3).setText("0.2")
        dialog.abs_fields["slip_restore"].setText("0.4")
        dialog.accept()
        assert dialog.result() != Drive.DialogCode.Accepted and "ABS" in dialog.problem.text()
        dialog.abs_fields["slip_restore"].setText("0.12")
        dialog.accept()
        assert dialog.result() == Drive.DialogCode.Accepted, dialog.problem.text()
        assert dialog.abs_settings["slip_restore"] == .12
        assert dialog.torque_split["center_lock"] == .45
        assert [row["share"] for row in dialog.torque_split["axles"]] == [.32, .34, .34]
        assert dialog.torque_split["axles"][0]["lock"] == .2
        assert page.abs_settings is None and page.torque_split is None
    finally:
        page.deleteLater()


@pytest.mark.parametrize("reference", ["mx5_2020_at", "mtvr_mk23"])
def test_editor_preserves_traction_across_cancel_undo_save_reopen(tmp_path, monkeypatch, editor_types, reference):
    app, Drive, Page = editor_types
    from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor

    api = TCEditorAPI(tmp_path)
    original = api.vehicle_reference_rig(reference)
    asset = api.create_asset("tc.vehicle_rig", "Road", properties=original)
    editor = DedicatedAssetEditor(tmp_path, api.database)
    try:
        assert editor.open_asset(asset.asset_id)
        app.processEvents()
        page = editor.findChild(Page)
        assert editor._collect_editor_values() == original
        page.use_drive.setChecked(False)
        disabled = editor._collect_editor_values()
        assert all(k not in disabled for k in ("abs", "drivetrain", "torque_split", "traction_control"))
        assert editor.undo()
        assert editor._collect_editor_values() == original

        def cancel(dialog):
            dialog.use_abs.setChecked(False)
            return Drive.DialogCode.Rejected

        monkeypatch.setattr(Drive, "exec", cancel)
        page._edit_drive()
        assert editor._collect_editor_values() == original

        def apply(dialog):
            assert dialog.use_abs.isChecked()
            dialog.abs_fields["release_rate"].setText("18")
            dialog.accept()
            assert dialog.result() == Drive.DialogCode.Accepted, dialog.problem.text()
            return dialog.result()

        monkeypatch.setattr(Drive, "exec", apply)
        page._edit_drive()
        expected = deepcopy(original)
        expected["abs"]["release_rate"] = 18.
        assert editor._collect_editor_values() == expected
        assert editor.undo() and editor._collect_editor_values() == original
        assert editor.redo() and editor._collect_editor_values() == expected
        page.table.setCurrentCell(0, 0)
        page._focus_tire_stiffness()
        page.table.currentItem().setText("325000")
        expected["wheels"][0]["radial_stiffness"] = 325000.
        assert editor.save(), editor.diagnostics.text()
        assert editor.open_asset(asset.asset_id)
        app.processEvents()
        assert editor._collect_editor_values() == expected
    finally:
        editor.deleteLater()


@pytest.mark.parametrize("reference", ["mx5_2020_at", "mtvr_mk23"])
def test_calibrated_reference_preserves_bindings_as_one_undoable_change(tmp_path, editor_types, reference):
    app, _, Page = editor_types
    from tech_connector.game_engine.runtime.vehicle_linkage import with_vehicle_linkage
    from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor

    api = TCEditorAPI(tmp_path)
    source = vehicle_rig_preset()
    front = source["wheels"][0]
    front.update(wheel_id="wheel_LF", mesh_binding="leftMesh", collision_mask="all", custom="keep")
    source["chassis_binding"] = "bodyMesh"
    source = with_vehicle_linkage(source, bindings={"wheel_LF": {"upper_arm": "leftUpper"}})
    asset = api.create_asset("tc.vehicle_rig", "Base", properties=source)
    editor = DedicatedAssetEditor(tmp_path, api.database)
    try:
        assert editor.open_asset(asset.asset_id)
        app.processEvents()
        page = editor.findChild(Page)
        page.table.item(0, 14).setText("editedMesh")
        before = editor._collect_editor_values()
        page.reference.setCurrentIndex(page.reference.findData(reference))
        page.apply_reference.click()
        app.processEvents()
        after = editor._collect_editor_values()
        expected = api.vehicle_reference_rig(reference, fit_published_turn=True)
        assert len(after["wheels"]) == len(expected["wheels"]), editor.diagnostics.text()
        for key in ("mass", "center_of_mass_offset", "maximum_steer_angle", "drivetrain", "abs", "torque_split"):
            assert after[key] == expected[key]
        assert after["linkage"]["rack_travel"] == expected["linkage"]["rack_travel"]
        assert after["linkage"]["bindings"] == before["linkage"]["bindings"]
        assert after["chassis_binding"] == "bodyMesh"
        assert after["wheels"][0]["mesh_binding"] == "editedMesh"
        assert after["wheels"][0]["wheel_id"] == "wheel_LF"
        assert after["wheels"][0]["collision_mask"] == "all"
        assert after["wheels"][0]["custom"] == "keep"
        assert page.table.verticalHeaderItem(0).text() == "wheel_LF"
        assert editor.undo() and editor._collect_editor_values() == before
        assert editor.redo() and editor._collect_editor_values() == after
        assert editor.save(), editor.diagnostics.text()
        assert api.get_vehicle_rig(asset.asset_id) == after
    finally:
        editor.deleteLater()


def test_reference_refuses_to_drop_or_reassign_an_unsupported_binding(editor_types):
    _, _, Page = editor_types
    source = vehicle_rig_preset(3)
    source["wheels"][2]["mesh_binding"] = "middleLeftMesh"
    with pytest.raises(ValueError, match="middle_l"):
        Page.reference_settings(source, "mx5_2020_at")
    source = vehicle_rig_preset()
    source["linkage"] = {"bindings": {"front_l": {"halfshaft": "frontLeftShaft"}}}
    with pytest.raises(ValueError, match="halfshaft"):
        Page.reference_settings(source, "mx5_2020_at")
    assert len(Page.reference_settings({"wheels": []}, "mtvr_mk23")["wheels"]) == 6


def test_empty_draft_restores_missing_properties_on_undo(tmp_path, editor_types):
    app, _, Page = editor_types
    from PySide6.QtCore import Qt
    from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor

    api = TCEditorAPI(tmp_path)
    asset = api.create_asset("tc.vehicle_rig", "Draft", properties={"wheels": []})
    editor = DedicatedAssetEditor(tmp_path, api.database)
    try:
        assert editor.open_asset(asset.asset_id)
        app.processEvents()
        page = editor.findChild(Page)
        before = editor._collect_editor_values()
        assert not before["wheels"] and "drivetrain" not in before
        page.reference.setCurrentIndex(page.reference.findData("mx5_2020_at"))
        page.apply_reference.click()
        assert editor._collect_editor_values() == api.vehicle_reference_rig("mx5_2020_at", fit_published_turn=True)
        rows = [editor.properties.topLevelItem(i) for i in range(editor.properties.topLevelItemCount())]
        managed = {"wheels", "drivetrain", "abs", "linkage", "torque_split"}
        locked = {r.data(0, Qt.UserRole) for r in rows if not r.flags() & Qt.ItemIsEditable}
        assert managed <= locked
        assert editor.undo()
        assert editor._collect_editor_values() == before
        assert not page.use_drive.isChecked()
        assert editor.redo() and page.use_drive.isChecked()
        assert editor.save(), editor.diagnostics.text()
    finally:
        editor.deleteLater()


def test_traction_controls_catch_invalid_inputs_and_restore_viscous_settings(editor_types):
    from PySide6.QtCore import Qt
    from tech_connector.game_engine.runtime.vehicle_drivetrain import normalize_traction_control

    _, Drive, Page = editor_types
    page = Page()
    try:
        page.create_six_wheel_rig()
        dialog = Drive({}, page)
        dialog.use_split.setChecked(True)
        dialog.center_lock.setText("0.3")
        dialog.axles.item(2, 3).setText("0.75")
        dialog.center_locked.setChecked(True)
        dialog.axles.item(2, 4).setCheckState(Qt.Checked)
        assert not dialog.center_lock.isEnabled()
        assert not dialog.axles.item(2, 3).flags() & Qt.ItemIsEnabled
        dialog.use_traction.setChecked(True)
        assert {k: float(v.text()) for k, v in dialog.traction_fields.items()} == normalize_traction_control({})
        for invalid in ("broken", "0", "nan"):
            dialog.traction_fields["apply_rate"].setText(invalid)
            dialog.accept()
            assert dialog.result() != Drive.DialogCode.Accepted and dialog.problem.text()
            assert dialog.tabs.currentWidget() is dialog.use_traction.parentWidget()
        dialog.traction_fields["apply_rate"].setText("3")
        dialog.traction_fields["slip_restore"].setText("0.25")
        dialog.accept()
        assert "Traction control" in dialog.problem.text()
        dialog.traction_fields["slip_restore"].setText("0.09")
        dialog.accept()
        assert dialog.result() == Drive.DialogCode.Accepted, dialog.problem.text()
        assert dialog.traction_control["apply_rate"] == 3
        split = dialog.torque_split
        assert split["center_locked"] and split["center_lock"] == .3
        assert split["axles"][2]["locked"] and split["axles"][2]["lock"] == .75
        assert "locked" not in split["axles"][0]
        reopened = Drive(dialog.drive, wheels=page.wheels(), torque_split=split)
        try:
            reopened.center_locked.setChecked(False)
            reopened.axles.item(2, 4).setCheckState(Qt.Unchecked)
            assert reopened.center_lock.isEnabled()
            assert reopened.axles.item(2, 3).flags() & Qt.ItemIsEnabled
            reopened.accept()
            assert not reopened.torque_split["center_locked"]
            assert not reopened.torque_split["axles"][2]["locked"]
            assert reopened.torque_split["center_lock"] == .3 and reopened.torque_split["axles"][2]["lock"] == .75
        finally:
            reopened.deleteLater()
    finally:
        page.deleteLater()


def test_optional_pressure_pair_and_footprint_use_validated_tire_values(editor_types):
    from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import tire_footprint
    from tech_connector.ui.game_engine.asset_editors.rigs import VehicleTireDialog

    rig = vehicle_rig_preset()
    original = deepcopy(rig["wheels"])
    dialog = VehicleTireDialog(original, rig["mass"])
    try:
        dialog.accept()
        assert dialog.wheels == original
    finally:
        dialog.deleteLater()
    dialog = VehicleTireDialog(original, rig["mass"])
    try:
        def cell(col):
            return dialog.table.item(0, col)

        for column, text in ((3, "210"), (4, "200"), (1, "0.22"), (2, "-1"), (3, "nan"), (2, "250000")):
            cell(column).setText(text)
            dialog.accept()
            assert dialog.result() != dialog.DialogCode.Accepted
            assert dialog.problem.text() and original == rig["wheels"]
        cell(3).setText("210")
        expected = dict(original[0], pressure_kpa=210., reference_pressure_kpa=200.,
                        tire_width=.22, radial_stiffness=250000.)
        patch = tire_footprint(expected, rig["mass"] * 9.81 / len(original))
        assert f"{patch['area_m2'] * 10000:.1f} cm²" in cell(5).text()
        assert f"{patch['length_m'] * 1000:.0f} mm" in cell(5).text()
        dialog.accept()
        assert dialog.result() == dialog.DialogCode.Accepted, dialog.problem.text()
        assert dialog.wheels == [expected, *original[1:]]
        assert original == rig["wheels"]
        cell(3).setText("0")
        cell(4).setText("0")
        assert cell(5).text() == "Pressure off"
    finally:
        dialog.deleteLater()


@pytest.mark.parametrize("reference", ["mx5_2020_at", "mtvr_mk23"])
def test_locks_pressure_and_traction_save_undo_and_reopen(tmp_path, monkeypatch, editor_types, reference):
    from PySide6.QtCore import Qt
    from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor
    from tech_connector.ui.game_engine.asset_editors.rigs import VehicleTireDialog

    app, Drive, Page = editor_types
    api = TCEditorAPI(tmp_path)
    original = api.vehicle_reference_rig(reference)
    original.pop("traction_control", None)
    asset = api.create_asset("tc.vehicle_rig", "Drive", properties=original)
    editor = DedicatedAssetEditor(tmp_path, api.database)
    try:
        assert editor.open_asset(asset.asset_id)
        page = editor.findChild(Page)
        wheel_count = len(original["wheels"])

        def apply_powertrain(dialog):
            dialog.use_traction.setChecked(True)
            dialog.traction_fields["slip_limit"].setText("0.31")
            assert dialog.center_locked.isEnabled() == (wheel_count == 6)
            if wheel_count == 6:
                dialog.center_locked.setChecked(True)
            dialog.axles.item(0, 4).setCheckState(Qt.Checked)
            dialog.accept()
            assert dialog.result() == Drive.DialogCode.Accepted, dialog.problem.text()
            return dialog.result()

        monkeypatch.setattr(Drive, "exec", apply_powertrain)
        page._edit_drive()
        powertrain = editor._collect_editor_values()
        assert powertrain["traction_control"]["slip_limit"] == .31
        assert powertrain["torque_split"]["axles"][0]["locked"]
        assert powertrain["abs"] == original["abs"]
        rows = [editor.properties.topLevelItem(i) for i in range(editor.properties.topLevelItemCount())]
        assert any(r.data(0, Qt.UserRole) == "traction_control" and not r.flags() & Qt.ItemIsEditable for r in rows)
        assert editor.undo() and editor._collect_editor_values() == original
        assert editor.redo() and editor._collect_editor_values() == powertrain

        def edit_pressure(dialog):
            assert dialog.table.rowCount() == wheel_count
            assert dialog.load == pytest.approx(original["mass"] * 9.81 / wheel_count)
            dialog.table.item(0, 1).setText(".234")
            dialog.table.item(0, 3).setText("230")
            dialog.table.item(0, 4).setText("210")
            dialog.accept()
            assert dialog.result() == dialog.DialogCode.Accepted, dialog.problem.text()
            return dialog.result()

        monkeypatch.setattr(VehicleTireDialog, "exec", lambda dialog: dialog.DialogCode.Rejected)
        page._edit_tires()
        assert editor._collect_editor_values() == powertrain
        monkeypatch.setattr(VehicleTireDialog, "exec", edit_pressure)
        page._edit_tires()
        expected = deepcopy(powertrain)
        expected["wheels"][0].update(tire_width=.234, pressure_kpa=230., reference_pressure_kpa=210.)
        assert editor._collect_editor_values() == expected
        assert editor.undo() and editor._collect_editor_values() == powertrain
        assert editor.redo() and editor._collect_editor_values() == expected
        page.use_drive.setChecked(False)
        assert "traction_control" not in editor._collect_editor_values()
        assert editor.undo() and editor._collect_editor_values() == expected
        assert editor.save(), editor.diagnostics.text()
        assert api.get_vehicle_rig(asset.asset_id) == expected
        assert editor.open_asset(asset.asset_id)
        app.processEvents()
        assert editor._collect_editor_values() == expected
    finally:
        editor.deleteLater()
