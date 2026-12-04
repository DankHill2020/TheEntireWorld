"""Regression checks for stable image quality during viewport navigation."""

from pathlib import Path
from types import SimpleNamespace
import unittest

from tech_connector.ui.dcc_viewer.gpu_viewport import scene_requires_interactive_performance_mode
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_03 import ThreeDMeshPainterViewportMixin03


class GpuViewportInteractiveClarityTests(unittest.TestCase):
    @staticmethod
    def _display_preset_harness():
        viewer = SimpleNamespace(
            viewport_display_source="compiled",
            active_dcc_view_provider="",
            show_resolved_shaded_frames=False,
            canvas=None,
            stop_dcc_viewport_stream=lambda: None,
            schedule_resolved_shaded_refresh=lambda _reason: None,
            material_preview_active=lambda: False,
            _stop_material_refresh_work=lambda: None,
            sync_gpu_viewport=lambda **_kwargs: True,
            _sync_display_button_states=lambda: None,
            update_viewport_status=lambda: None,
        )
        return viewer

    def test_shaded_preset_uses_lit_materials_without_textures(self):
        viewer = self._display_preset_harness()
        ThreeDMeshPainterViewportMixin03.set_viewport_display_preset(viewer, "shaded")
        self.assertEqual(viewer.viewport_shading_mode, "Shaded")
        self.assertFalse(viewer.show_texture)
        self.assertFalse(viewer.show_wireframe)

    def test_maya_style_display_hotkeys_keep_distinct_render_paths(self):
        viewer = self._display_preset_harness()
        ThreeDMeshPainterViewportMixin03.set_viewport_display_preset(viewer, "wire")
        self.assertEqual(viewer._viewport_display_preset, "wireframe")
        self.assertTrue(viewer.show_wireframe)
        ThreeDMeshPainterViewportMixin03.set_viewport_display_preset(viewer, "shader")
        self.assertEqual(viewer._viewport_display_preset, "textured")
        self.assertTrue(viewer.show_texture)

    def test_editor_viewport_does_not_accumulate_temporal_frames(self):
        qml_path = (
            Path(__file__).resolve().parents[1]
            / "ui" / "dcc_viewer" / "qml" / "ThreeDMeshGpuViewport.qml"
        )
        source = qml_path.read_text(encoding="utf-8")
        self.assertIn("antialiasingMode: SceneEnvironment.MSAA", source)
        self.assertIn("? SceneEnvironment.Medium : SceneEnvironment.High", source)
        self.assertIn("temporalAAEnabled: false", source)
        self.assertNotIn("temporalAAEnabled: true", source)

    def test_editor_viewport_previews_the_runtime_procedural_sky(self):
        qml_path = (
            Path(__file__).resolve().parents[1]
            / "ui" / "dcc_viewer" / "qml" / "ThreeDMeshGpuViewport.qml"
        )
        source = qml_path.read_text(encoding="utf-8")
        self.assertIn("property bool realisticSky: false", source)
        self.assertIn("id: skyCanvas", source)
        self.assertIn("root.realisticSky ? SceneEnvironment.Transparent", source)
        self.assertIn("root.cloudCoverage", source)
        self.assertIn("root.cloudDensity", source)

    def test_dense_scene_selects_interactive_performance_profile(self):
        dense = SimpleNamespace(vertices=[None] * 200_000, faces=[])
        ordinary = SimpleNamespace(vertices=[None] * 20_000, faces=[None] * 30_000)
        self.assertTrue(scene_requires_interactive_performance_mode(dense))
        self.assertFalse(scene_requires_interactive_performance_mode(ordinary))

    def test_dense_profile_disables_expensive_realtime_effects(self):
        qml_path = (
            Path(__file__).resolve().parents[1]
            / "ui" / "dcc_viewer" / "qml" / "ThreeDMeshGpuViewport.qml"
        )
        source = qml_path.read_text(encoding="utf-8")
        self.assertIn("aoEnabled: !root.largeScenePerformanceMode", source)
        self.assertIn("castsShadow: !root.largeScenePerformanceMode", source)
        self.assertIn("castsShadows: !root.largeScenePerformanceMode", source)

    def test_default_closed_mesh_is_opaque_and_backface_culled(self):
        qml_path = (
            Path(__file__).resolve().parents[1]
            / "ui" / "dcc_viewer" / "qml" / "ThreeDMeshGpuViewport.qml"
        )
        source = qml_path.read_text(encoding="utf-8")
        self.assertIn("property bool twoSidedScene: false", source)
        self.assertIn(
            "cullMode: root.twoSidedScene ? Material.NoCulling : Material.BackFaceCulling",
            source,
        )
        self.assertIn(
            "opacityMap: root.opacityTexture.toString().length > 0 || opacityMedia.animated ? sceneOpacityMap : null",
            source,
        )
        self.assertIn(
            "normalMap: root.normalTexture.toString().length > 0 || normalMedia.animated ? sceneNormalMap : null",
            source,
        )

    def test_world_outliner_has_widget_scoped_frame_shortcut(self):
        source_path = (
            Path(__file__).resolve().parents[1]
            / "ui" / "dcc_viewer" / "mesh_painter" / "viewport_mixin_01.py"
        )
        source = source_path.read_text(encoding="utf-8")
        self.assertIn("self.scene_outliner.installEventFilter(self)", source)

    def test_world_outliner_materializes_external_dag_on_expand(self):
        source = Path("tech_connector/ui/dcc_viewer/mesh_painter/viewport_mixin_01.py").read_text(encoding="utf-8")
        self.assertIn("itemExpanded.connect(self.on_scene_outliner_item_expanded)", source)
        self.assertIn("event.key() == Qt.Key_F", source)
        self.assertIn("self.focus_selected_scene_element()", source)


if __name__ == "__main__":
    unittest.main()
