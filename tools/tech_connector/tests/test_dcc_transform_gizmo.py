"""Headless regression checks for selected DCC transform handles."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QImage, QPainter

# The public facade wires shared geometry helpers into the viewport mixins.
from tech_connector.ui.dcc_viewer.mesh_painter import widget  # noqa: F401
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import MayaViewportCamera, ThreeDMeshCanvas
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_05 import ThreeDMeshPainterViewportMixin05
from tech_connector.ui.dcc_viewer.mesh_painter.workers import SceneProxyInstance


class _Canvas:
    def dcc_viewport_projection_rect(self):
        return QRectF(0, 0, 1200, 800)

    def update(self):
        pass


class _SelectedMayaControl(ThreeDMeshPainterViewportMixin05):
    def __init__(self):
        self.canvas = _Canvas()
        self.viewport_camera = MayaViewportCamera()
        self.transform_orientation_mode = "world"
        self.viewport_mode = "Translate"
        self.active_transform_axis = "X"
        self._transform_snap_settings = {}
        self._dcc_scene_snapshots = {}
        self.mesh = type("Mesh", (), {"scene_scale": 1.0, "vertices": []})()
        self._selected_scene_proxy = SceneProxyInstance(
            0, "maya:7001", "|rig|pelvis_ctrl", "pelvis_ctrl", center=(0, 0, 0)
        )
        self._selected_scene_proxy.local_transform = {
            "translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]
        }
        self._selected_scene_proxy.source_key = "maya:7001:|rig|pelvis_ctrl"
        self.mesh.scene_proxy_objects = [self._selected_scene_proxy]
        self.committed = None

    def shared_local_to_display_local(self, point):
        return point

    def display_local_to_shared_local(self, point):
        return point

    def transform_pivot_display(self, proxy=None):
        return (0, 0, 0)

    def _axis_mask_from_label(self, axis):
        value = str(axis or "XYZ").upper()
        return tuple(name in value for name in ("X", "Y", "Z"))

    def update_viewport_status(self):
        pass

    def apply_shared_translation_to_native_object(self, provider, native_id, delta):
        self.committed = (provider, native_id, delta)

    def _load_dcc_scene_providers(self, *args, **kwargs):
        pass

    def refresh_scene_outliner(self):
        pass

    def auto_key_committed_transform(self, *args):
        pass


class DccTransformGizmoTests(unittest.TestCase):
    def test_maya_control_handles_hit_and_commit_translation(self):
        owner = _SelectedMayaControl()
        for orientation in ("world", "object", "parent"):
            owner.transform_orientation_mode = orientation
            handles = owner.transform_gizmo_screen_handles()
            self.assertEqual(set(handles), {"X", "Y", "Z"})
            self.assertEqual(owner.hit_test_transform_gizmo_axis(handles["X"]["end"]), "X")

        owner.transform_orientation_mode = "world"
        owner.canvas.owner = owner
        with patch("tech_connector.ui.dcc_viewer.mesh_painter.geometry.TransformManipulatorGizmo") as gizmo:
            ThreeDMeshCanvas._draw_selected_transform_gizmo(owner.canvas, object())
            self.assertEqual(set(gizmo.return_value.draw_gizmo.call_args.kwargs["handles"]), {"X", "Y", "Z"})
        owner.preview_translate_selected_proxy_from_screen_delta(90, 0)
        self.assertGreater(abs(owner._selected_scene_proxy.pending_shared_delta[0]), 0.1)
        owner.isVisible = lambda: False
        success, _message = owner.commit_selected_proxy_translation()
        self.assertTrue(success)
        self.assertEqual(owner.committed[:2], ("maya:7001", "|rig|pelvis_ctrl"))
        self.assertGreater(abs(owner.committed[2][0]), 0.1)

    def test_maya_rig_control_drag_uses_fixed_precision_calibration(self):
        owner = _SelectedMayaControl()
        owner._selected_scene_proxy.shape_types = ["nurbsCurve"]
        handle = owner.transform_gizmo_screen_handles()["X"]
        full_handle_dx = handle["end"].x() - handle["start"].x()
        full_handle_dy = handle["end"].y() - handle["start"].y()
        owner.begin_selected_proxy_transform_drag()
        owner.preview_translate_selected_proxy_from_screen_delta(full_handle_dx, full_handle_dy)
        moved = owner._selected_scene_proxy.pending_shared_delta[0]
        camera_handle_world = max(0.25, min(2.0, owner.viewport_camera.distance * 0.12))
        self.assertAlmostEqual(moved, camera_handle_world * 0.10, places=5)

        # Preview motion changes the pivot, but not the calibration captured at press.
        owner.preview_translate_selected_proxy_from_screen_delta(full_handle_dx, full_handle_dy)
        self.assertAlmostEqual(owner._selected_scene_proxy.pending_shared_delta[0], moved * 2.0, places=5)
        owner.end_selected_proxy_transform_drag()
        self.assertIsNone(owner._transform_drag_calibration)

    def test_maya_rig_control_free_drag_uses_precision_sensitivity(self):
        precise = _SelectedMayaControl()
        precise._selected_scene_proxy.shape_types = ["nurbsCurve"]
        precise.active_transform_axis = "XYZ"
        precise.preview_translate_selected_proxy_from_screen_delta(100.0, 40.0)

        ordinary = _SelectedMayaControl()
        ordinary.active_transform_axis = "XYZ"
        ordinary.preview_translate_selected_proxy_from_screen_delta(100.0, 40.0)

        precise_length = sum(value * value for value in precise._selected_scene_proxy.pending_shared_delta) ** 0.5
        ordinary_length = sum(value * value for value in ordinary._selected_scene_proxy.pending_shared_delta) ** 0.5
        self.assertAlmostEqual(precise_length, ordinary_length * 0.10, places=6)

    def test_rotate_and_scale_preview_keep_control_curve_on_pivot(self):
        owner = _SelectedMayaControl()
        proxy = owner._selected_scene_proxy
        proxy.curve_paths = [[(1.0, 0.0, 0.0)]]
        owner._axis_mask_from_label = lambda axis: tuple(axis == name for name in ("X", "Y", "Z"))
        owner.viewport_mode = "Rotate"
        owner.active_transform_axis = "Z"
        owner.preview_selected_proxy_transform_from_screen_delta(100.0, 0.0)
        rotated = proxy.curve_paths[0][0]
        self.assertAlmostEqual(sum(value * value for value in rotated) ** 0.5, 1.0, places=6)
        self.assertNotAlmostEqual(rotated[1], 0.0, places=6)

        owner.viewport_mode = "Scale"
        owner.active_transform_axis = "X"
        before_x = proxy.curve_paths[0][0][0]
        owner.preview_selected_proxy_transform_from_screen_delta(50.0, 0.0)
        self.assertGreater(abs(proxy.curve_paths[0][0][0]), abs(before_x))
        self.assertEqual(proxy.center, (0, 0, 0))

    def test_offset_maya_rotate_pivot_drives_curve_preview(self):
        owner = _SelectedMayaControl()
        proxy = owner._selected_scene_proxy
        proxy.center = (0.0, 0.0, 0.0)
        proxy.transform_pivot = (2.0, 0.0, 0.0)
        proxy.curve_paths = [[(3.0, 0.0, 0.0)]]
        owner.viewport_mode = "Rotate"
        owner.active_transform_axis = "Z"
        owner.preview_selected_proxy_transform_from_screen_delta(100.0, 0.0)
        point = proxy.curve_paths[0][0]
        distance = ((point[0] - 2.0) ** 2 + point[1] ** 2 + point[2] ** 2) ** 0.5
        self.assertAlmostEqual(distance, 1.0, places=6)
        self.assertEqual(proxy.transform_pivot, (2.0, 0.0, 0.0))

    def test_grid_snap_uses_absolute_world_grid(self):
        owner = _SelectedMayaControl()
        owner.mesh.scene_center = (0.0, 0.0, 0.0)
        owner.active_transform_axis = "XYZ"
        owner._selected_scene_proxy.center = (0.23, 0.31, 0.0)
        owner._transient_snap_target = "grid"
        owner.begin_selected_proxy_transform_drag()
        owner.preview_translate_selected_proxy_from_screen_delta(80.0, 40.0)
        center = owner._selected_scene_proxy.center
        self.assertAlmostEqual(center[0], round(center[0]), places=6)
        self.assertAlmostEqual(center[1], round(center[1]), places=6)

    def test_vertex_and_curve_snap_move_pivot_to_cursor_target(self):
        owner = _SelectedMayaControl()
        owner.mesh.scene_center = (0.0, 0.0, 0.0)
        owner.active_transform_axis = "XYZ"
        owner._component_screen_index = SimpleNamespace(nearest_vertex=lambda *args, **kwargs: 0)
        owner._project_mesh_component_data = lambda: (
            SimpleNamespace(vertices=[(2.0, 3.0, 4.0)]), [], [(100.0, 100.0, 1.0)], owner.viewport_camera
        )
        self.assertTrue(owner.preview_snap_selected_proxy_to_viewport_target(QPointF(100, 100), "point"))
        self.assertEqual(owner._selected_scene_proxy.center, (2.0, 3.0, 4.0))

        curve = SceneProxyInstance(1, "maya:7001", "|rig|curve", "curve", center=(0, 0, 0))
        curve.curve_paths = [[(-1.0, 0.0, 0.0), (1.0, 0.0, 0.0)]]
        owner.mesh.scene_proxy_objects.append(curve)
        sx, sy, _depth = owner.viewport_camera.project_world_to_screen((0.0, 0.0, 0.0), 1200, 800)
        self.assertTrue(owner.preview_snap_selected_proxy_to_viewport_target(QPointF(sx, sy), "curve"))
        self.assertLessEqual(abs(owner._selected_scene_proxy.center[0]), 1.0)
        self.assertAlmostEqual(owner._selected_scene_proxy.center[1], 0.0, places=5)
        self.assertAlmostEqual(owner._selected_scene_proxy.center[2], 0.0, places=5)

    def test_static_control_curves_reuse_projected_path_cache(self):
        owner = _SelectedMayaControl()
        proxy = owner._selected_scene_proxy
        proxy.curve_paths = [[(-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)]]
        proxy.wire_color = None
        owner.viewport_display_source = "compiled"
        owner.viewer_coord_space = "maya"
        owner.viewer_coord_up_axis = "y"
        owner.show_dcc_context_wire = True
        owner.is_scene_proxy_selected = lambda candidate: candidate is proxy
        calls = []
        original_project = owner.viewport_camera.project_world_to_screen
        owner.viewport_camera.project_world_to_screen = lambda *args: (
            calls.append(args[0]) or original_project(*args)
        )
        canvas = type("CurveCanvas", (), {
            "owner": owner,
            "dcc_viewport_projection_rect": lambda self: QRectF(0, 0, 1200, 800),
        })()
        image = QImage(1200, 800, QImage.Format_ARGB32)
        painter = QPainter(image)
        ThreeDMeshCanvas._draw_scene_control_curves(canvas, painter)
        first_count = len(calls)
        ThreeDMeshCanvas._draw_scene_control_curves(canvas, painter)
        painter.end()
        self.assertEqual(first_count, 3)
        self.assertEqual(len(calls), first_count)


class TestUnrealViewportCommands(unittest.TestCase):
    def setUp(self):
        from unittest.mock import Mock
        from tech_connector.ui.dcc_viewer.mesh_painter.host_viewport_commands import HostViewportCommandsMixin

        self.commands = HostViewportCommandsMixin()
        self.path = "/Game/Courtyard:Level.Hero's Lamp"
        self.actor = Mock()
        self.actor.get_path_name.return_value = self.path
        self.actor.get_actor_location.return_value = SimpleNamespace(x=8, y=4, z=9)
        self.editor = Mock()
        self.editor.get_all_level_actors.return_value = [self.actor]
        self.unreal = SimpleNamespace(
            EditorLevelLibrary=self.editor,
            Vector=lambda *values: values,
            Rotator=lambda *values: values,
            MathLibrary=Mock(),
        )

    def run_command(self, source):
        with patch.dict("sys.modules", unreal=self.unreal):
            exec(compile(source, "<viewport command>", "exec"), {})

    def test_translate_and_select_only_the_requested_actor(self):
        self.run_command(self.commands._unreal_translate_actor_code(self.path, (-3, 7, 4)))
        self.actor.set_actor_location.assert_called_once_with((5, 11, 13), False, False)
        self.run_command(self.commands._unreal_select_actor_code(self.path))
        self.editor.set_selected_level_actors.assert_called_with([self.actor])

    def test_set_only_present_channels(self):
        self.run_command(self.commands._unreal_set_actor_transform_code(
            self.path, None, None, (1, 2, 3), None, (1, 0, 0), (0, 0, 1)
        ))
        self.actor.set_actor_scale3d.assert_called_once_with((1, 2, 3))
        self.actor.set_actor_location.assert_not_called()
        self.actor.set_actor_rotation.assert_not_called()

    def test_missing_actor_leaves_selection_untouched(self):
        self.editor.get_all_level_actors.return_value = []
        with self.assertRaisesRegex(RuntimeError, "Actor does not exist"):
            self.run_command(self.commands._unreal_select_actor_code("absent"))
        self.editor.set_selected_level_actors.assert_not_called()


if __name__ == "__main__":
    unittest.main()
