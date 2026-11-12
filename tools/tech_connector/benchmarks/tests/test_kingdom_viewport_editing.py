"""Contracts for the consolidated Garden world editor and legacy entry points."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem

from tech_connector.app.main_window_ui import MainWindowUiMixin
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument, save_federated_scene
from tech_connector.ui.dcc_viewer.gpu_viewport import ThreeDGpuViewport


class _Viewer:
    def __init__(self) -> None:
        self.calls = []
        self.viewport_camera = SimpleNamespace(
            eye=(1.0, 2.0, 3.0), target=(0.0, 0.0, 0.0), fov_degrees=45.0, aspect_ratio=1.6,
        )
        self._selected = [{"entity_id": "actor-a", "provider_id": "tech_connector"}]

    def set_selected_level_actor_ids(self, values, *, primary_id=""):
        self.calls.append(("select", list(values), primary_id)); return len(values)

    def selected_level_actor_proxies(self): return list(self._selected)
    def set_viewport_interaction_mode(self, mode): self.calls.append(("mode", mode))
    def transform_selected_level_actors(self, **values): self.calls.append(("transform", values)); return 1
    def undo_viewer_action(self): self.calls.append(("undo",))
    def redo_viewer_action(self): self.calls.append(("redo",))
    def duplicate_selected_level_actors(self): self.calls.append(("duplicate",)); return 1
    def delete_selected_level_actors(self): self.calls.append(("delete",)); return 1
    def focus_selected_scene_element(self): self.calls.append(("frame",)); return True


class _Preview:
    def __init__(self) -> None:
        self.mode = ""; self.axis = ""; self.camera = None
        self.orientation = ""; self.snap = 0.0; self.snap_target = ""
        self.parent_rotation = None; self.pivot = None; self.selection = None
    def set_editor_mode(self, mode): self.mode = mode
    def set_editor_axis(self, axis): self.axis = axis
    def set_camera(self, *values): self.camera = values
    def set_editor_orientation(self, value): self.orientation = value
    def set_editor_snap_increment(self, value): self.snap = value
    def set_editor_snap_target(self, value): self.snap_target = value
    def set_editor_parent_rotation(self, value): self.parent_rotation = value
    def set_editor_pivot(self, mode, position): self.pivot = (mode, position)
    def set_editor_selection(self, primary, values): self.selection = (primary, list(values))


class _Inspector:
    def __init__(self) -> None: self.refresh_count = 0
    def refresh(self): self.refresh_count += 1
    def request_refresh(self): self.refresh_count += 1


class _UnifiedWorkspace:
    def __init__(self): self.contexts = []; self.garden_viewer = object(); self.hidden = False
    def set_authoring_context(self, value): self.contexts.append(value); return value
    def hide(self): self.hidden = True


class _UnifiedOpenHarness(MainWindowUiMixin):
    def __init__(self): self.settings = {}; self.calls = []; self._garden_workspace_tab = None
    def _find_workspace_tab(self, _title): return None
    def _build_the_garden_workspace_tab(self): return _UnifiedWorkspace()
    def _build_garden_workspace_tab(self): raise AssertionError("The legacy Garden builder was used")
    def _build_the_kingdom_workspace_tab(self): raise AssertionError("A duplicate Kingdom viewport was constructed")
    def _show_workspace_tab(self, title, cache_name, builder):
        self.calls.append((title, cache_name))
        if getattr(self, cache_name, None) is None: setattr(self, cache_name, builder())
    def _restore_last_garden_level(self): return False


class _Harness(MainWindowUiMixin):
    def __init__(self) -> None:
        self.viewer = _Viewer(); self.kingdom_runtime_viewport = _Preview(); self.kingdom_actor_details = _Inspector()
        self.kingdom_details_title = QLabel("Nothing selected")
        self.kingdom_editor_mode_buttons = {key: QPushButton(key) for key in ("select", "translate", "rotate", "scale")}
        self.kingdom_editor_axis_buttons = {key: QPushButton(key) for key in ("x", "y", "z")}
        for button in (*self.kingdom_editor_mode_buttons.values(), *self.kingdom_editor_axis_buttons.values()): button.setCheckable(True)
        self.kingdom_world_outliner = QTreeWidget(); item = QTreeWidgetItem(["Actor A", "Static Mesh"]); item.setData(0, Qt.UserRole, "actor-a"); self.kingdom_world_outliner.addTopLevelItem(item)
        self.sync_count = 0

    def _garden_viewer_widget(self): return self.viewer
    def _sync_kingdom_preview_from_garden(self): self.sync_count += 1; return True


class KingdomViewportEditingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None: cls.app = QApplication.instance() or QApplication([])
    def setUp(self) -> None: self.harness = _Harness()

    def test_all_entry_points_open_the_single_authoritative_garden_editor(self) -> None:
        window = _UnifiedOpenHarness()
        window.open_the_garden_workspace_tab()
        window.open_garden_workspace_tab()
        original = window._garden_workspace_tab
        window.open_the_kingdom_workspace_tab()
        self.assertIs(window._garden_workspace_tab, original)
        self.assertIs(window._the_kingdom_workspace_tab, original)
        self.assertEqual({call[0] for call in window.calls}, {"The Garden"})
        self.assertTrue(all(call[1] == "_garden_workspace_tab" for call in window.calls))
        self.assertEqual(original.contexts, ["all", "all", "all"])

    def test_hidden_startup_prewarms_garden_without_activating_a_tab(self) -> None:
        window = _UnifiedOpenHarness()
        window._find_workspace_tab = lambda _title: None
        self.assertTrue(window._prewarm_the_garden_workspace_tab())
        workspace = window._garden_workspace_tab
        self.assertTrue(workspace.hidden)
        self.assertEqual(window.calls, [])
        self.assertTrue(window._prewarm_the_garden_workspace_tab())
        self.assertIs(window._garden_workspace_tab, workspace)

    def test_garden_waits_for_real_mcphost_readiness_before_heavy_construction(self) -> None:
        window = _UnifiedOpenHarness()
        window.bridge = SimpleNamespace(running=True)
        window.mcphost_ready = False
        callbacks = []
        with patch("tech_connector.app.main_window_ui.QTimer.singleShot", side_effect=lambda _delay, fn: callbacks.append(fn)):
            window.open_the_garden_workspace_tab()
        self.assertEqual(window.calls, [])
        self.assertEqual(len(callbacks), 1)

        window.mcphost_ready = True
        callbacks[0]()
        self.assertEqual(window.calls, [("The Garden", "_garden_workspace_tab")])

    def test_selection_and_modes_target_the_shared_garden_viewer(self) -> None:
        self.assertTrue(self.harness._select_kingdom_actor("actor-a", False))
        self.assertEqual(self.harness.viewer.calls[-1], ("select", ["actor-a"], "actor-a"))
        self.assertEqual(self.harness.kingdom_details_title.text(), "Actor A")
        self.assertEqual(self.harness._set_kingdom_editor_mode("move"), "translate")
        self.assertEqual(self.harness.kingdom_runtime_viewport.mode, "translate")
        self.assertIn(("mode", "Translate"), self.harness.viewer.calls)
        self.assertEqual(self.harness._set_kingdom_editor_axis("x"), "x")
        self.assertEqual(self.harness.kingdom_runtime_viewport.axis, "x")
        self.assertEqual(self.harness.viewer.active_transform_axis, "X")
        self.assertEqual(self.harness.kingdom_runtime_viewport.selection, ("actor-a", ["actor-a"]))

    def test_translate_rotate_scale_and_history_share_one_document(self) -> None:
        self.assertTrue(self.harness._apply_kingdom_viewport_transform("translate", (1, 2, 3)))
        self.assertEqual(self.harness.viewer.calls[-1], ("transform", {"translation": (1.0, 2.0, 3.0)}))
        self.assertTrue(self.harness._apply_kingdom_viewport_transform("rotate", (5, 10, 0)))
        self.assertTrue(self.harness._apply_kingdom_viewport_transform("scale", (1.1, 1.1, 1.1)))
        for action in ("undo", "redo", "duplicate", "delete"): self.assertTrue(self.harness._run_kingdom_editor_action(action))
        self.assertGreaterEqual(self.harness.sync_count, 7)
        self.assertGreaterEqual(self.harness.kingdom_actor_details.refresh_count, 7)

    def test_outliner_projects_actor_hierarchy_and_editor_state(self) -> None:
        self.harness.viewer.mesh = SimpleNamespace(vertices=[], faces=[], scene_proxy_objects=[
            {"entity_id": "parent", "name": "Parent", "provider_id": "tech_connector", "visible": True},
            {"entity_id": "child", "name": "Child", "provider_id": "tech_connector", "visible": True},
        ])
        self.harness.viewer._runtime_world_state = {"entities": [
            {"entity_id": "parent", "name": "Parent", "visible": True},
            {"entity_id": "child", "name": "Child", "parent_entity_id": "parent", "editor_locked": True},
        ]}
        self.harness.viewer._scene_lifecycle = SimpleNamespace(dirty=True); self.harness.viewer._federated_scene_path = ""
        self.harness.kingdom_level_label = QLabel(); self.harness.kingdom_viewport_status = QLabel(); self.harness._kingdom_outliner_signature = None; self.harness._kingdom_preview_error = ""
        self.harness._update_kingdom_level_context()
        self.assertEqual(self.harness.kingdom_world_outliner.topLevelItemCount(), 1)
        parent = self.harness.kingdom_world_outliner.topLevelItem(0)
        self.assertEqual(parent.text(0), "Parent"); self.assertEqual(parent.childCount(), 1)
        self.assertEqual(parent.child(0).text(0), "Child"); self.assertEqual(parent.child(0).text(2), "Locked")

    def test_frame_selected_uses_editor_camera_without_mutating_runtime_state(self) -> None:
        self.assertTrue(self.harness._run_kingdom_editor_action("frame_selected"))
        self.assertEqual(self.harness.kingdom_runtime_viewport.camera[:2], ((1.0, 2.0, 3.0), (0.0, 0.0, 0.0)))

    def test_gpu_picking_prefers_the_rendered_triangle_surface(self) -> None:
        viewport = ThreeDGpuViewport()
        try:
            viewport.resize(800, 600)
            vertices = [SimpleNamespace(x=-1.0, y=-1.0, z=0.0), SimpleNamespace(x=1.0, y=-1.0, z=0.0), SimpleNamespace(x=0.0, y=1.0, z=0.0)]
            viewport._scene_mesh = SimpleNamespace(vertices=vertices, faces=[(0, 1, 2)], scene_proxy_objects=[{
                "entity_id": "triangle", "visible": True, "center": (100.0, 100.0, 100.0),
                "local_transform": {"rotation": [0.0, 0.0, 90.0]},
                "mesh_data": {"face_start": 0, "face_count": 1},
            }])
            viewport.set_camera((0.0, 0.0, 6.0), (0.0, 0.0, 0.0), 45.0, 4.0 / 3.0)
            self.assertEqual(viewport.actor_at(QPointF(400.0, 300.0)), "triangle")
            viewport.set_editor_selection("triangle"); viewport.set_editor_mode("translate")
            center, endpoints = viewport._selected_gizmo_geometry()
            self.assertAlmostEqual(center.x(), 400.0, delta=1.0)
            self.assertEqual(set(endpoints), {"x", "y", "z"})
            self.assertIn(viewport._gizmo_axis_at(endpoints["x"]), {"x", "z"})
            viewport.set_editor_orientation("local")
            oriented = viewport._orient_translation((1.0, 0.0, 0.0))
            self.assertAlmostEqual(oriented[0], 0.0, delta=0.001); self.assertAlmostEqual(oriented[1], 1.0, delta=0.001)
            viewport.set_editor_snap_increment(5.0)
            self.assertEqual(viewport._snap_transform_payload("translate", (2.6, 7.4, -1.0)), (5.0, 5.0, 0.0))
        finally: viewport.close()

    def test_gpu_parent_pivot_snap_marquee_and_fly_navigation(self) -> None:
        viewport = ThreeDGpuViewport()
        try:
            viewport.resize(800, 600)
            vertices = [
                SimpleNamespace(x=-1.0, y=-1.0, z=0.0), SimpleNamespace(x=0.0, y=-1.0, z=0.0),
                SimpleNamespace(x=-0.5, y=0.0, z=0.0), SimpleNamespace(x=1.0, y=-1.0, z=0.0),
                SimpleNamespace(x=2.0, y=-1.0, z=0.0), SimpleNamespace(x=1.5, y=0.0, z=0.0),
            ]
            viewport._scene_mesh = SimpleNamespace(vertices=vertices, faces=[(0, 1, 2), (3, 4, 5)], scene_proxy_objects=[
                {"entity_id": "left", "visible": True, "center": (-0.5, -0.67, 0.0), "mesh_data": {"face_start": 0, "face_count": 1}},
                {"entity_id": "right", "visible": True, "center": (1.5, -0.67, 0.0), "mesh_data": {"face_start": 1, "face_count": 1}},
            ])
            viewport.set_camera((0.0, 0.0, 6.0), (0.0, 0.0, 0.0), 45.0, 4.0 / 3.0)
            viewport.set_editor_selection("left", ["left"])
            viewport.set_editor_parent_rotation((0.0, 0.0, 90.0)); viewport.set_editor_orientation("parent")
            parent_axis = viewport._orient_translation((1.0, 0.0, 0.0))
            self.assertAlmostEqual(parent_axis[0], 0.0, delta=0.001); self.assertAlmostEqual(parent_axis[1], 1.0, delta=0.001)
            viewport.set_editor_pivot("custom", (2.0, 3.0, 4.0))
            self.assertEqual(viewport._editor_pivot_position(), (2.0, 3.0, 4.0))
            viewport.set_editor_pivot("object"); viewport.set_editor_orientation("world")
            viewport.set_editor_mode("rotate")
            center, _endpoints = viewport._selected_gizmo_geometry()
            self.assertEqual(viewport._gizmo_axis_at(QPointF(center.x() + 36.0, center.y())), "x")
            viewport.set_editor_mode("select")
            left_screen = viewport._project_point((-0.5, -0.67, 0.0))
            self.assertEqual(viewport._actors_in_rect(QRectF(left_screen[0] - 20.0, left_screen[1] - 20.0, 40.0, 40.0)), ["left"])
            right_vertex_screen = viewport._project_point((1.5, 0.0, 0.0))
            self.assertEqual(viewport._vertex_snap_point(QPointF(right_vertex_screen[0], right_vertex_screen[1])), (1.5, 0.0, 0.0))
            right_surface_screen = viewport._project_point((1.5, -0.67, 0.0))
            self.assertIsNotNone(viewport._surface_snap_point(QPointF(right_surface_screen[0], right_surface_screen[1])))
            before = viewport._camera_eye
            viewport._pointer_navigation = "orbit"; viewport._fly_keys = {Qt.Key_W}; viewport._fly_tick()
            self.assertNotEqual(viewport._camera_eye, before)
        finally:
            viewport._fly_timer.stop(); viewport.close()

    def test_gpu_e_shortcut_recovers_from_stale_orbit_and_selects_rotate(self) -> None:
        viewport = ThreeDGpuViewport()
        actions = []
        viewport.editor_action_requested.connect(actions.append)
        try:
            # A lost QQuickWidget mouse release used to leave this cached state
            # behind, causing E to fly upward forever instead of choosing the
            # Maya-style rotate tool.
            viewport._pointer_navigation = "orbit"
            viewport._pointer_button = Qt.NoButton
            viewport.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_E, Qt.NoModifier))
            self.assertEqual(viewport._editor_mode, "rotate")
            self.assertEqual(actions, ["rotate"])
            self.assertFalse(viewport._fly_keys)
        finally:
            viewport._fly_timer.stop(); viewport.close()

    def test_compiled_play_snapshot_is_isolated_from_editor_memory(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); scene = root / "shared.tcscene"
            document = FederatedSceneDocument(name="Shared", metadata={"runtime_world": {"entities": [{
                "entity_id": "actor", "name": "SavedActor", "transform": {"position": [0.0, 0.0, 0.0]},
            }]}})
            save_federated_scene(scene, document)
            receipt = compile_tcscene_for_runtime(scene, root / "play-snapshot.tcruntime"); before = receipt.runtime_manifest.read_bytes()
            document.metadata["runtime_world"]["entities"][0]["name"] = "UnsavedEditorMutation"
            self.assertEqual(receipt.runtime_manifest.read_bytes(), before)
            self.assertIn(b"SavedActor", before); self.assertNotIn(b"UnsavedEditorMutation", before)


if __name__ == "__main__": unittest.main()
