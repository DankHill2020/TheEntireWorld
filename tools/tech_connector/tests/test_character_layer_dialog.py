"""Check layered rig workflows through the offscreen Garden dialog."""
import numpy as np
from PySide6.QtGui import QImage

from tech_connector.tests.test_character_fitting import character_dialog


def _garment(api, name, width, depth):
    mesh = api.project_root / "Assets" / (name + ".obj")
    points = [(x, y, depth) for y in (.82, 1.02) for x in (-width, width)]
    mesh.write_text("".join("v %g %g %g\n" % point for point in points)
                    + "f 1 2 3\nf 3 2 4\n", encoding="utf-8")
    return api.database.register_asset(mesh, "tc.static_mesh").asset_id


def _outfit(character_dialog):
    dialog, wait, api, _ = character_dialog
    body = dialog.asset.currentData()
    assert not dialog.add_layer.isEnabled()
    inner = _garment(api, "Vest", .12, .16)
    outer = _garment(api, "Trim", .06, .17)
    dialog.refresh.click()
    wait()
    assert dialog.asset.currentData() == body
    assert dialog.garment.findData(body) == -1
    for key in (outer, inner):
        dialog.garment.setCurrentIndex(dialog.garment.findData(key))
        dialog.add_layer.click()
        assert dialog.garment.findData(key) == -1
        assert not dialog.save.isEnabled()
    assert not dialog.add_layer.isEnabled()
    assert dialog.layer_ids() == [outer, inner]
    assert not dialog.move_out.isEnabled()
    dialog.move_in.click()
    assert dialog.layer_ids() == [inner, outer]
    assert not dialog.move_in.isEnabled()
    dialog.move_out.click()
    dialog.move_in.click()
    dialog.refresh.click()
    wait()
    assert dialog.layer_ids() == [inner, outer]
    return dialog, wait, inner, outer


def test_changing_the_body_clears_stale_garments(character_dialog):
    dialog, _, inner, outer = _outfit(character_dialog)
    dialog.asset.setCurrentIndex(dialog.asset.findData(inner))
    assert dialog.layer_ids() == []
    assert dialog.garment.findData(inner) == -1
    assert dialog.garment.findData(outer) >= 0


def test_ordered_garments_stay_in_the_tested_rig(character_dialog):
    dialog, wait, inner, outer = _outfit(character_dialog)
    dialog.run.click()
    wait()
    assert dialog.save.isEnabled(), dialog.status.text()
    assert len(dialog.preview["layers"]) == 2
    # Both garments must actually be visible, with different tones on the front view.
    for pair in dialog.images[:2]:
        image = pair[0].convertToFormat(QImage.Format_RGB888)
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape((-1, 3)).astype(int)
        red, green, blue = pixels.T
        assert ((red > green+10) & (green > blue)).sum() > 50
        assert ((red > green+5) & (blue > red)).sum() > 50
    dialog.mode.setCurrentIndex(1)
    joint = dialog.preview["fit"]["slots"]["LeftForeArm"]
    dialog.target.setCurrentIndex(dialog.target.findData(joint))
    dialog.channels[1].setValue(15.)
    dialog.apply_edit.click()
    wait()
    assert dialog.save.isEnabled(), dialog.status.text()
    assert [row["layer_asset_id"] for row in dialog.preview["document"]["deformers"][1:]] == [inner, outer]
    dialog.save.click()
    wait()
    assert dialog.saved, dialog.status.text()
    saved = character_dialog[2].export_rig_document(dialog.saved)
    assert saved["capture_metadata"]["options"]["layer_asset_ids"] == [inner, outer]
    assert [row["layer_asset_id"] for row in saved["deformers"][1:]] == [inner, outer]
    dialog.remove_layer.click()
    assert not dialog.save.isEnabled() and dialog.garment.currentData() == inner
