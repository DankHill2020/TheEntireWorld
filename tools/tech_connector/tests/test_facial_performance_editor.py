from __future__ import annotations

import os
from time import perf_counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector.game_engine.authoring.facial_performance_service import evaluate_wrinkle_drivers
from tech_connector.ui.game_engine.asset_specialized_editors import (
    CharacterSurfaceMaterialSetEditorWidget, FacialCalibrationEditorWidget, FacialPerformanceEditorWidget,
    FacialCorrectivesEditorWidget,
)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_facial_performance_editor_previews_complete_facs_and_mirrors_sides() -> None:
    _app(); started = perf_counter()
    widget = FacialPerformanceEditorWidget(); widget.load_settings({})
    elapsed_ms = (perf_counter() - started) * 1000.0

    assert len(widget._spins) >= 52
    assert elapsed_ms < 500.0
    widget._spins["smile_L"].setValue(0.8)

    assert widget._spins["smile_R"].value() == 0.8
    assert "2 controls" in widget.summary.text()
    assert "corrective-joint drivers" in widget.summary.text()
    assert widget.result_tree.topLevelItemCount() == 3


def test_facial_performance_editor_authors_expression_and_round_trips_it() -> None:
    _app(); widget = FacialPerformanceEditorWidget(); widget.load_settings({})
    widget._spins["jaw_open"].setValue(0.65)
    widget.pose_name.setText("Hero Shout")
    widget.capture_expression()

    saved = widget.settings()
    assert saved["poses"] == [{"name": "Hero Shout", "controls": {"jaw_open": 0.65}, "kind": "expression"}]

    restored = FacialPerformanceEditorWidget(); restored.load_settings(saved)
    restored.pose_combo.setCurrentText("Hero Shout"); restored.apply_selected_pose()
    assert restored._spins["jaw_open"].value() == 0.65


def test_facial_performance_editor_applies_reviewable_collision_safe_gaze() -> None:
    _app(); widget = FacialPerformanceEditorWidget(); widget.load_settings({})
    widget.gaze_x.setValue(0.35); widget.gaze_y.setValue(0.22); widget.gaze_z.setValue(1.0)
    widget.apply_gaze_target()

    assert widget._spins["eye_look_in_L"].value() > 0.0
    assert widget._spins["eye_look_out_R"].value() > 0.0
    assert widget._spins["eye_look_up_L"].value() > 0.0
    assert widget._last_eye_region["collision_safe"] is True
    assert "Lids safe" in widget.eye_safety.text()
    assert widget.result_tree.topLevelItemCount() == 4
    assert widget.settings()["eye_gaze_preview"]["target"] == [0.35, 0.22, 1.0]


def test_facial_performance_editor_lod_disables_corrective_joint_work() -> None:
    _app(); widget = FacialPerformanceEditorWidget(); widget.load_settings({})
    widget._spins["jaw_open"].setValue(0.9)
    assert "corrective-joint drivers" in widget.summary.text()

    widget.lod.setCurrentIndex(3)
    assert "0 corrective-joint drivers" in widget.summary.text()
    assert "LOD 3" in widget.summary.text()


def test_facial_performance_editor_previews_and_persists_safe_tongue_contact() -> None:
    _app(); widget = FacialPerformanceEditorWidget(); widget.load_settings({})
    widget.tongue_curl.setValue(1.0)
    widget.tongue_side.setValue(1.0)
    widget.tongue_extension.setValue(1.0)

    assert "Oral contact safe" in widget.tongue_safety.text()
    assert widget.result_tree.topLevelItemCount() == 4
    assert widget.result_tree.topLevelItem(3).text(0) == "Tongue oral contact"
    saved = widget.settings()["tongue_preview"]
    assert saved == {"curl": 1.0, "side": 1.0, "extension": 1.0}
    assert widget.settings()["oral_cavity_profile"] == {
        "cavity_width_m": 0.065, "cavity_height_m": 0.028,
        "cavity_depth_m": 0.085, "minimum_clearance_m": 0.0015,
    }


def test_default_wrinkle_drivers_accept_canonical_facs_control_ids() -> None:
    wrinkles = evaluate_wrinkle_drivers({"smile_L": 1.0, "cheek_raise_L": 0.5, "nose_wrinkle_R": 0.75})

    assert wrinkles["nasolabial_l"]["activation"] == 0.8
    assert wrinkles["crow_feet_l"]["activation"] > 0.0
    assert wrinkles["nose"]["activation"] == 0.75


def test_character_surface_editor_round_trips_skin_eye_mouth_and_hair_profile() -> None:
    _app(); widget = CharacterSurfaceMaterialSetEditorWidget(); widget.load_settings({})

    assert widget.surfaces.count() == 15
    assert widget.validation_issues() == []
    assert "eye optics" in widget.status.text()
    widget.surfaces.setCurrentRow(3)  # Cornea
    roughness_row = next(
        row for row in range(widget.parameters.rowCount())
        if widget.parameters.item(row, 0).data(256) == "roughness"
    )
    widget.parameters.item(roughness_row, 1).setText("0.04")

    saved = widget.settings()["surface_material_profile"]
    assert saved["eye_cornea"]["roughness"] == 0.04
    assert saved["skin"]["shading_model"] == "subsurface_profile"
    assert saved["eye_iris"]["iris_parallax"] > 0.0
    assert saved["tearline"]["blend_mode"] == "translucent"
    assert saved["tongue"]["wetness"] > 0.0
    assert saved["hair"]["dual_scattering"] > 0.0


def test_character_surface_editor_maps_imported_slots_and_requires_ambiguous_eye_review() -> None:
    _app(); widget = CharacterSurfaceMaterialSetEditorWidget(); widget.load_settings({})
    widget.binding_input.setPlainText(
        "HeroHead | FaceSkin | M_Skin\n"
        "HeroEye | Eye | M_Eye\n"
        "HeroLashes | EyeLashes | M_Lashes"
    )
    widget._auto_map_bindings()

    assert widget.binding_table.rowCount() == 3
    assert "need review" in widget.binding_status.text()
    ambiguous_row = next(
        row for row in range(widget.binding_table.rowCount())
        if widget.binding_table.item(row, 2).text() == "needs_review"
    )
    widget.binding_table.item(ambiguous_row, 1).setText("eye_sclera")
    assert "mapped safely" in widget.binding_status.text()
    saved = widget.settings()["surface_bindings"]
    assert not [issue for issue in saved["issues"] if issue["severity"] == "error"]
    assert {row["surface"] for row in saved["bindings"]} == {"skin", "eye_sclera", "eyelashes"}


def test_facial_calibration_editor_fits_identity_without_replacing_driver_contract() -> None:
    _app(); widget = FacialCalibrationEditorWidget(); widget.load_settings({})
    before = widget.settings()["corrective_joint_rig"]
    widget.fit()
    saved = widget.settings()

    assert saved["corrective_joint_rig"]["calibration"]["matched_count"] == len(widget.DEFAULT_LANDMARKS)
    assert len(saved["corrective_joint_rig"]["drivers"]) == len(before["drivers"])
    assert saved["facial_calibration_landmarks"]["eye_left"] == [0.04, 0.08, 0.1]
    assert "Save Asset" in widget.status.text()


def test_facial_calibration_editor_previews_and_persists_anatomical_limits() -> None:
    _app(); widget = FacialCalibrationEditorWidget(); widget.load_settings({})
    cheek_row = next(
        row for row in range(widget.limits_table.rowCount())
        if widget.limits_table.item(row, 0).data(256) == "cheek"
    )
    widget.limits_table.item(cheek_row, 1).setText("0.010")
    widget.stress_test()

    assert widget.validation_issues() == []
    assert "Stress test passed" in widget.status.text()
    assert "saturated joint" in widget.status.text()
    saved = widget.settings()["corrective_joint_rig"]
    assert saved["deformation_limits"]["cheek"]["translation_m"] == 0.01

    widget.limits_table.item(cheek_row, 2).setText("nan")
    assert any("Cheek rotation limit" in issue for issue in widget.validation_issues())


def test_facial_correctives_editor_authors_and_validates_multi_control_rbf_pose() -> None:
    _app(); widget = FacialCorrectivesEditorWidget(); widget.load_settings({})
    widget.add_example()

    saved = widget.settings()["correctives"]
    assert widget.validation_issues() == []
    assert len(saved) == 1
    assert set(saved[0]["center"]) == {"smile_L", "smile_R", "blink_L", "blink_R"}
    assert saved[0]["kernel"] == "wendland"
    assert "full weight" in widget.status.text()

    widget.table.item(0, 3).setText("0")
    assert any("radius" in issue for issue in widget.validation_issues())
