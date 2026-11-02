"""Headless checks for choosing a per-proxy material preview."""

import types
import unittest
from unittest.mock import patch

from PySide6.QtGui import QColor

from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_03 import ThreeDMeshPainterViewportMixin03


class MixedMaterialPreviewTests(unittest.TestCase):
    def test_distinct_visible_proxy_colors_need_per_proxy_path(self):
        viewer = types.SimpleNamespace(
            mesh=types.SimpleNamespace(scene_proxy_objects=[
                {"visible": True, "material_color": QColor("red")},
                {"visible": True, "material_color": QColor("blue")},
            ]),
            show_texture=True,
        )
        self.assertTrue(ThreeDMeshPainterViewportMixin03._scene_has_distinct_proxy_materials(viewer))

    def test_hidden_proxy_does_not_change_material_choice(self):
        viewer = types.SimpleNamespace(
            mesh=types.SimpleNamespace(scene_proxy_objects=[
                {"visible": True, "material_color": QColor("red")},
                {"visible": False, "material_color": QColor("blue")},
            ]),
            show_texture=True,
        )
        self.assertFalse(ThreeDMeshPainterViewportMixin03._scene_has_distinct_proxy_materials(viewer))

    def test_maya_uses_evaluated_snapshot_mesh_instead_of_second_skin_pass(self):
        viewer = types.SimpleNamespace(_dcc_deformation_bindings={
            "maya:7001": {"skin": "maya"},
            "blender:7021": {"skin": "blender"},
            "native_fbx": {"skin": "fbx"},
        })
        with patch.dict("os.environ", {"TECH_CONNECTOR_MAYA_GPU_SKINNING": ""}):
            bindings = ThreeDMeshPainterViewportMixin03._gpu_render_deformation_bindings(viewer)
        self.assertNotIn("maya:7001", bindings)
        self.assertIn("blender:7021", bindings)
        self.assertIn("native_fbx", bindings)

    def test_experimental_maya_gpu_skinning_can_be_enabled_explicitly(self):
        viewer = types.SimpleNamespace(_dcc_deformation_bindings={"maya:7001": {"skin": "maya"}})
        with patch.dict("os.environ", {"TECH_CONNECTOR_MAYA_GPU_SKINNING": "1"}):
            bindings = ThreeDMeshPainterViewportMixin03._gpu_render_deformation_bindings(viewer)
        self.assertIn("maya:7001", bindings)


if __name__ == "__main__":
    unittest.main()
