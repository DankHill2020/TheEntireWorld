"""Behavioral checks for the Garden viewport and structured asset inspector."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QThread, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QWidget
from PySide6.QtGui import QPixmap

from tech_connector.game_engine.assets import AssetDatabase, builtin_asset_type_registry
from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor
from tech_connector.ui.game_engine.asset_structure_view import (
    AssetStructureViewerWidget, has_structure, structure_rows,
)
from tech_connector.ui.dcc_viewer.mesh_painter.widget import ThreeDMeshPainterViewport
from tech_connector.ui.dcc_viewer.mesh_painter.workers import FederatedSceneLoadWorker
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_02 import ThreeDMeshPainterViewportMixin02
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import FBXMeshModel, interactive_frame_sample_ms
from tech_connector.ui.dcc_viewer.gpu_viewport import DynamicEffectGeometry
from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow, GARDEN_FEATURE_CAPABILITIES
from tech_connector.ui.game_engine.recovery_center import EngineRecoveryCenter
from tech_connector.ui.game_engine.asset_browser import AssetBrowserWidget
from tech_connector.game_engine.scene.federated_scene_service import (
    FederatedSceneDocument, save_federated_scene,
)
from tech_connector.game_engine.assets.effect_asset_service import effect_system_defaults, effect_world_from_properties
from tech_connector.game_engine.runtime.tc_simulation_render_bridge_service import build_simulation_render_stream
from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance


class GardenViewportAndStructureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_former_garden_features_are_present_in_the_single_world_editor(self) -> None:
        missing = {
            group: [name for name in capabilities if not callable(getattr(ThreeDMeshPainterViewport, name, None))]
            for group, capabilities in GARDEN_FEATURE_CAPABILITIES.items()
        }
        self.assertTrue(GARDEN_FEATURE_CAPABILITIES)
        self.assertFalse({group: names for group, names in missing.items() if names})

    def test_animation_and_physics_workflows_are_discoverable_from_top_level_menus(self) -> None:
        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=lambda parent: QWidget(parent))
            try:
                menus = {menu.title().replace("&", ""): menu for menu in window.menuBar().findChildren(QMenu)}
                self.assertIn("Animation", menus)
                self.assertIn("Physics", menus)
                animation_actions = {action.text().replace("&", "") for action in menus["Animation"].actions()}
                physics_actions = {action.text().replace("&", "") for action in menus["Physics"].actions()}
                self.assertIn("Open Animation Asset…", animation_actions)
                self.assertIn("Rigging  Retargeting", animation_actions)
                self.assertIn("Open Sequence Editor", animation_actions)
                self.assertIn("Animation  Physics Qualification…", animation_actions)
                self.assertIn("Open Physics Asset…", physics_actions)
                self.assertIn("Open Runtime Profiler", physics_actions)
                self.assertIn("Animation  Physics Qualification…", physics_actions)
            finally:
                window.close()

    def test_hidden_or_stale_frame_samples_do_not_become_viewport_latency(self) -> None:
        self.assertEqual(0.0, interactive_frame_sample_ms(10.0, 566.178, visible=True))
        self.assertEqual(0.0, interactive_frame_sample_ms(10.0, 10.010, visible=False))
        self.assertAlmostEqual(10.0, interactive_frame_sample_ms(10.0, 10.010, visible=True))

    def test_hidden_garden_defers_native_gpu_surface_until_first_show(self) -> None:
        previous = os.environ.get("TECH_CONNECTOR_GPU_VIEWPORT")
        os.environ["TECH_CONNECTOR_GPU_VIEWPORT"] = "1"
        viewport = ThreeDMeshPainterViewport()
        try:
            self.assertTrue(viewport.gpu_viewport_enabled)
            self.assertIsNone(viewport.gpu_viewport)
            self.assertFalse(viewport._initial_gpu_install_scheduled)
        finally:
            viewport.close()
            if previous is None:
                os.environ.pop("TECH_CONNECTOR_GPU_VIEWPORT", None)
            else:
                os.environ["TECH_CONNECTOR_GPU_VIEWPORT"] = previous

    def test_playable_character_preview_stays_upright_grounded_and_uses_round_pickups(self) -> None:
        with TemporaryDirectory() as directory:
            source = Path(directory) / "TallHero.obj"
            source.write_text(
                "v -0.08 -1.5 -0.08\n"
                "v 0.08 -1.5 -0.08\n"
                "v 0.08 1.5 0.08\n"
                "v -0.08 1.5 0.08\n"
                "f 1 2 3\n"
                "f 1 3 4\n",
                encoding="utf-8",
            )
            preview = FBXMeshModel.from_obj(str(source))
            viewport = ThreeDMeshPainterViewport()
            try:
                viewport._runtime_world_state = {
                    "template_contract": {"template_id": "side_scroller"},
                    "entities": [
                        {
                            "entity_id": "player",
                            "name": "Player",
                            "transform": {
                                "position": [0.0, 0.04, 0.0],
                                "rotation": [-90.0, 90.0, 0.0],
                                "scale": [1.0, 1.0, 1.0],
                            },
                            "render": {"mesh": str(source), "skin_binding": "hero::skin"},
                        },
                        {
                            "entity_id": "coin",
                            "name": "Coin",
                            "transform": {"position": [2.0, 1.5, 0.0], "scale": [0.28, 0.28, 0.28]},
                            "render": {"mesh": "builtin:sphere"},
                        },
                    ],
                }
                self.assertEqual(2, viewport._restore_runtime_world_proxies({str(source): preview}))
                player, coin = viewport.mesh.scene_proxy_objects
                self.assertAlmostEqual(0.04, player.source_bbox[1], places=4)
                self.assertGreater(player.source_bbox[4] - player.source_bbox[1], 2.9)
                self.assertGreater(player.source_bbox[3] - player.source_bbox[0], 0.4)
                self.assertGreater(coin.mesh_data.vertex_count, 100)
                self.assertGreater(coin.source_bbox[3] - coin.source_bbox[0], 0.25)
            finally:
                viewport.close()

    def test_effect_geometry_consumes_one_shared_render_stream(self) -> None:
        world = effect_world_from_properties(effect_system_defaults(preset="sparks"))
        runtime = SimulationRuntimeInstance(world)
        runtime.advance(1.0 / 60.0, materialize_streams=False, include_state_hash=False)
        stream = build_simulation_render_stream(
            world, consumer="qt_quick3d", allow_synchronization=True,
        )
        indices = [index for index, particle in enumerate(world.particles) if particle.alive]
        geometry = DynamicEffectGeometry()
        try:
            geometry.upload_world(
                world, (0.0, 2.0, 6.0), (0.0, 1.0, 0.0),
                render_stream=stream, particle_indices=indices,
            )
            self.assertEqual(geometry.particle_count, len(indices))
            self.assertEqual(geometry.vertexData().size(), len(indices) * 4 * geometry.STRIDE)
            self.assertEqual(geometry.last_stream_receipt["source_backend"], stream.source_backend)
        finally:
            geometry.deleteLater()

    def test_simulation_cache_capture_is_explicit_and_preserved_after_stop(self) -> None:
        class CaptureHost:
            simulation_world = effect_world_from_properties(effect_system_defaults(preset="sparks"))
            simulation_frame_rate = 24.0
            simulation_frame = 7
            viewer_coord_up_axis = "Y"
            simulation_cache = None
            simulation_cache_recording = False
            _resolved_shaded_status = ""

            def update_viewport_status(self) -> None:
                pass

        host = CaptureHost()
        started = ThreeDMeshPainterViewportMixin02.start_simulation_cache_capture(host, 30.0)
        self.assertTrue(started["recording"])
        self.assertTrue(host.simulation_cache_recording)
        self.assertEqual([7], list(host.simulation_cache.frames))
        stopped = ThreeDMeshPainterViewportMixin02.stop_simulation_cache_capture(host)
        self.assertFalse(stopped["recording"])
        self.assertFalse(host.simulation_cache_recording)
        self.assertEqual(1, stopped["frame_count"])

    def test_garden_playback_configuration_and_engine_aliases_share_one_runtime(self) -> None:
        class RuntimeStub:
            fixed_dt = 1.0 / 30.0
            accumulator = 0.5

        class PlaybackHost:
            simulation_frame_rate = 30.0
            simulation_time_scale = 1.0
            simulation_fixed_step = True
            simulation_runtime = RuntimeStub()
            simulation_timer = QTimer()

        host = PlaybackHost()
        configured = ThreeDMeshPainterViewportMixin02.configure_simulation_playback(
            host, frame_rate=60.0, time_scale=0.25, fixed_step=True,
        )
        self.assertEqual(60.0, configured["frame_rate"])
        self.assertEqual(0.25, configured["time_scale"])
        self.assertLessEqual(abs(host.simulation_timer.interval() - 17), 1)
        self.assertAlmostEqual(1.0 / 60.0, host.simulation_runtime.fixed_dt)
        self.assertLessEqual(host.simulation_runtime.accumulator, host.simulation_runtime.fixed_dt)
        host.step_active_simulation = lambda: {"stepped": True, "frame": 2}
        self.assertTrue(ThreeDMeshPainterViewportMixin02.step_simulation(host)["stepped"])

    def test_feature_migration_report_is_machine_checkable(self) -> None:
        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=lambda parent: QWidget(parent))
            try:
                for capabilities in GARDEN_FEATURE_CAPABILITIES.values():
                    for name in capabilities:
                        setattr(window.viewport, name, lambda: None)
                report = window.garden_feature_migration_report()
                self.assertTrue(report["complete"])
                self.assertTrue(report["single_viewport"])
                self.assertTrue(all(group["complete"] for group in report["groups"].values()))
            finally:
                window.close()

    def test_garden_opens_with_clear_template_view_and_play_choices(self) -> None:
        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=lambda parent: QWidget(parent))
            try:
                self.assertIs(window.central_pages.currentWidget(), window.game_home)
                self.assertEqual("Make Game Template…", window.game_home.make_template_button.text())
                self.assertEqual("View Level", window.game_home.view_level_button.text())
                self.assertEqual("Play in Editor", window.game_home.play_button.text())
                self.assertFalse(window.game_home.view_level_button.isEnabled())
                self.assertFalse(window.game_home.play_button.isEnabled())
                self.assertEqual("Game Home", window.game_home_action.text())
            finally:
                window.close()

    def test_recovery_discovery_is_deferred_and_prunes_generated_trees(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            valid = root / "Assets" / "Levels" / ".Garden.autosave.tcscene"
            ignored = root / "node_modules" / "deep" / ".Vendor.autosave.tcscene"
            valid.parent.mkdir(parents=True)
            ignored.parent.mkdir(parents=True)
            valid.write_text("recovery", encoding="utf-8")
            ignored.write_text("not a project document", encoding="utf-8")
            center = EngineRecoveryCenter(root, defer_initial_refresh=True)
            try:
                self.assertFalse(center._has_refreshed)
                self.assertEqual(0, center.tree.topLevelItemCount())
                found = center._project_autosave_paths()
                self.assertEqual((valid,), found)
                center.refresh()
                self.assertTrue(center._has_refreshed)
                listed = {
                    Path(center.tree.topLevelItem(index).text(4))
                    for index in range(center.tree.topLevelItemCount())
                }
                self.assertIn(valid, listed)
                self.assertNotIn(ignored, listed)
            finally:
                center.close()

    def test_content_inventory_scans_project_assets_not_vendor_trees(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            asset = root / "Assets" / "Levels" / "Garden.tcscene"
            vendor = root / "node_modules" / "sample" / "Vendor.tcscene"
            asset.parent.mkdir(parents=True)
            vendor.parent.mkdir(parents=True)
            asset.write_text("project level", encoding="utf-8")
            vendor.write_text("vendor fixture", encoding="utf-8")
            browser = AssetBrowserWidget(root, defer_initial_refresh=True)
            try:
                inventory = browser._collect_refresh_inventory()["discovered"]
                paths = {Path(row[0]) for row in inventory.values()}
                self.assertIn(asset.absolute(), paths)
                self.assertNotIn(vendor.absolute(), paths)
            finally:
                browser.close()

    def test_async_scene_apply_returns_to_the_qt_ui_thread(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            scene = root / "Assets" / "Levels" / "ThreadSafe.tcscene"
            scene.parent.mkdir(parents=True)
            save_federated_scene(scene, FederatedSceneDocument(name="ThreadSafe"))
            window = EngineWorkspaceWindow(root, embedded=True)
            loop = QEventLoop()
            result = []

            def finished(ok, path, message, elapsed):
                result.append((bool(ok), str(path), QThread.currentThread() is self.app.thread()))
                loop.quit()

            try:
                window.viewport.scene_load_finished.connect(finished)
                self.assertTrue(window.load_level(scene))
                QTimer.singleShot(5000, loop.quit)
                loop.exec()
                self.assertEqual([(True, str(scene), True)], result)
                QTest.qWait(50)
            finally:
                window.close()

    def test_native_level_materializes_runtime_actors_and_uses_its_active_camera(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            scene = root / "Fighting.tcscene"
            character = root / "fighter.obj"
            character.write_text(
                "v -1 0 0\nv 1 0 0\nv 0 2 0\nf 1 2 3\n", encoding="utf-8",
            )
            document = FederatedSceneDocument(name="Fighting")
            document.metadata["runtime_world"] = {
                "entities": [
                    {"name": "Player", "role": "player", "transform": {"position": [-3, 0, 0]},
                     "render": {"mesh": str(character), "base_color": [0.2, 0.5, 0.9]}},
                    {"name": "Opponent", "role": "fighter_opponent", "transform": {"position": [3, 0, 0]},
                     "render": {"mesh": str(character), "base_color": [0.9, 0.2, 0.1]}},
                    {"name": "Stage", "role": "walkable_surface",
                     "transform": {"position": [0, -0.5, 0], "scale": [14, 1, 6]},
                     "render": {"mesh": "builtin:cube", "base_color": [0.1, 0.1, 0.2]}},
                    {"name": "Camera", "role": "player_camera", "transform": {"position": [0, 3, -13]},
                     "camera": {"active": True, "look_at": [0, 1, 0], "field_of_view": 58}},
                ],
            }
            save_federated_scene(scene, document)
            viewport = ThreeDMeshPainterViewport()
            try:
                loaded, _message = viewport.load_federated_scene_file(str(scene), interactive=False)
                self.assertTrue(loaded)
                self.assertEqual(
                    {"Player", "Opponent", "Stage"},
                    {str(proxy.get("name") or "") for proxy in viewport.mesh.scene_proxy_objects},
                )
                self.assertEqual((0.0, 3.0, -13.0), viewport.viewport_camera.eye)
                self.assertEqual((0.0, 1.0, 0.0), viewport.viewport_camera.target)
                self.assertEqual((0.0, 1.0, 0.0), viewport.viewport_camera.up)
                self.assertNotEqual("Sphere_Primitive_Demo", viewport.mesh.name)
            finally:
                viewport.close()

    def test_scene_load_rejects_late_apply_and_reports_apply_exceptions_once(self) -> None:
        viewport = ThreeDMeshPainterViewport()
        results = []
        viewport.scene_load_finished.connect(lambda ok, path, message, elapsed: results.append((ok, message)))
        try:
            viewport._pending_federated_scene_revision = viewport._scene_lifecycle.revision
            viewport._scene_lifecycle.mark_dirty()
            with patch.object(viewport, "load_federated_scene_file", side_effect=ValueError("Invalid mesh")) as apply:
                viewport._capture_federated_scene_load("Level.tcscene", True, {}, "", 4.0)
                apply.assert_not_called()
                self.assertTrue(viewport._scene_lifecycle.dirty)
                self.assertEqual(1, len(results))
                self.assertFalse(results[0][0])
                self.assertIn("edits were kept", results[0][1])
                viewport._pending_federated_scene_revision = viewport._scene_lifecycle.revision
                with self.assertLogs(level="ERROR"):
                    viewport._capture_federated_scene_load("Level.tcscene", True, {}, "", 4.0)
                self.assertEqual([(False, "Invalid mesh")], results[1:])
        finally:
            # Never publish this test's synthetic unsaved edits to the user's recovery area.
            viewport._scene_lifecycle.mark_clean()
            viewport.close()

    def test_multilayer_scene_uses_authored_transforms_and_does_not_rewrite_asset_records(self) -> None:
        with TemporaryDirectory() as directory:
            source = Path(directory) / "Part.obj"
            source.write_text("v 0 0 120\nv 10 0 120\nv 0 10 130\nf 1 2 3\n", encoding="utf-8")
            scene = source.with_suffix(".tcscene")
            document = FederatedSceneDocument(name="Layered")
            entities = [
                {
                    "name": "CharacterPart", "entity_id": "one",
                    "asset_instance": {"asset_id": "keep", "source": str(source)},
                    "render": {"mesh": str(source), "skin_binding": "rig", "surface_role": "cloth"},
                    "transform": {"rotation": [-90, 0, 0], "scale": [0.01] * 3},
                },
                {"name": "Standalone", "entity_id": "two", "render": {"mesh": str(source)}},
            ]
            document.metadata["runtime_world"] = {"figure": {}, "entities": entities}
            save_federated_scene(scene, document)
            worker = FederatedSceneLoadWorker(str(scene))
            payload = {}
            worker.finished.connect(lambda ok, data, msg, ms: payload.update(data))
            worker.run()
            self.assertIn(str(source), payload["runtime_source_models"])
            self.assertIn(str(source), payload["runtime_preview_models"])
            viewport = ThreeDMeshPainterViewport()
            try:
                viewport.viewport_camera.target = (800, 100, 500)
                viewport.gpu_viewport_enabled = True
                with patch.object(FBXMeshModel, "from_obj", side_effect=AssertionError("re-read on UI thread")):
                    loaded, message = viewport.load_federated_scene_file(str(scene), interactive=False, _preloaded=payload)
                self.assertTrue(loaded, message)
                self.assertEqual(entities, viewport._runtime_world_state["entities"])
                self.assertEqual(2, len(viewport.mesh.scene_proxy_objects))
                self.assertEqual("keep", viewport.mesh.scene_proxy_objects[0]["asset_id"])
                self.assertAlmostEqual(1.2, viewport.mesh.vertices[0].y)
                self.assertAlmostEqual(1.3, viewport.mesh.vertices[2].y)
                self.assertLess(abs(viewport.viewport_camera.target[0]), 2)
                self.assertTrue(viewport.mesh.default_pose_matches_topology())
                self.assertEqual(1, viewport.mesh.default_pose.revision)
                self.assertFalse(getattr(viewport.mesh, "sample_albedo_path", ""))
            finally:
                viewport.close()

    def test_legacy_runtime_actor_ids_survive_reopen_and_duplicate_names(self) -> None:
        viewport = ThreeDMeshPainterViewport()
        try:
            def load(path):
                viewport._federated_scene_path = path
                viewport._runtime_world_state = {"entities": [
                    {"name": "Actor", "role": "prop", "entity_id": "original", "render": {"mesh": "builtin:cube"}},
                    {"name": "Actor", "role": "prop", "render": {"mesh": "builtin:cube"}},
                    {"name": "Actor", "role": "prop", "render": {"mesh": "builtin:cube"}},
                    {"name": "Actor", "role": "pickup", "render": {"mesh": "builtin:cube"}},
                ]}
                viewport._assign_missing_scene_actor_ids()
                return [row["entity_id"] for row in viewport._runtime_world_state["entities"]]

            first = load("Level.tcscene")
            self.assertEqual(first, load("Level.tcscene"))
            self.assertEqual(4, len(set(first)))
            self.assertEqual("original", first[0])
            self.assertNotEqual(first[1:], load("Other.tcscene")[1:])
        finally:
            viewport.close()

    def test_software_viewport_keeps_floor_spanning_the_near_plane(self) -> None:
        viewport = ThreeDMeshPainterViewport()
        try:
            viewport.gpu_viewport_enabled = False
            viewport.canvas.resize(600, 400)
            viewport.viewport_camera.eye = (0.0, 3.0, -6.0)
            viewport.viewport_camera.target = (0.0, 0.0, 0.0)
            viewport.viewport_camera.up = (0.0, 1.0, 0.0)
            viewport._runtime_world_state = {
                "template_contract": {},
                "entities": [{
                    "name": "Floor", "render": {"mesh": "builtin:cube", "base_color": [0.95, 0.1, 0.1]},
                    "transform": {"position": [0, -0.5, 0], "scale": [80, 1, 80]},
                }],
            }
            viewport._restore_runtime_world_proxies()
            image = viewport.canvas.grab().toImage()
            sample = image.pixelColor(image.width() // 3, image.height() * 2 // 3)
            self.assertGreater(sample.red(), sample.blue() * 2)
        finally:
            viewport.close()

    def test_game_template_runtime_level_replaces_stale_scene_proxies(self) -> None:
        viewport = ThreeDMeshPainterViewport()
        try:
            viewport._runtime_world_state = {
                "template_contract": {"runtime_status": "playable_fighting_core"},
                "entities": [
                    {"name": "Player", "role": "player",
                     "transform": {"position": [-3, 0, 0], "rotation": [-90, 90, 0],
                                   "scale": [0.01, 0.01, 0.01]},
                     "render": {"mesh": "fighter.obj", "skin_binding": "fighter::skin"}},
                    {"name": "Opponent", "role": "fighter_opponent",
                     "transform": {"position": [3, 0, 0], "rotation": [-90, -90, 0],
                                   "scale": [0.01, 0.01, 0.01]},
                     "render": {"mesh": "fighter.obj", "skin_binding": "fighter::skin"}},
                    {"name": "FightingStage", "role": "walkable_surface",
                     "transform": {"position": [0, -0.5, 0], "scale": [14, 1, 6]},
                     "render": {"mesh": "builtin:cube"}},
                ],
            }
            stale = {"name": "StaleRigPreview"}
            viewport.mesh.scene_proxy_objects = [stale]

            self.assertEqual(3, viewport._restore_runtime_world_proxies())
            self.assertEqual(
                {"Player", "Opponent", "FightingStage"},
                {str(proxy.get("name") or "") for proxy in viewport.mesh.scene_proxy_objects},
            )
            fighters = [proxy for proxy in viewport.mesh.scene_proxy_objects
                        if proxy.get("name") in {"Player", "Opponent"}]
            self.assertEqual({(-3.0, 0.0, 0.0), (3.0, 0.0, 0.0)},
                             {tuple(proxy.get("center") or ()) for proxy in fighters})
            self.assertTrue(all(proxy["source_transform"]["rotation"] == [0.0, 0.0, 0.0]
                                for proxy in fighters))
            self.assertTrue(all(proxy["source_transform"]["scale"] == [1.0, 1.0, 1.0]
                                for proxy in fighters))
            self.assertNotIn(stale, viewport.mesh.scene_proxy_objects)
        finally:
            viewport.close()

    def test_game_home_suspends_covered_viewport_and_level_view_resumes_it(self) -> None:
        class PerformanceViewport(QWidget):
            def __init__(self, parent=None):
                super().__init__(parent)
                self.rendering_states = []

            def set_viewport_rendering_suspended(self, suspended):
                self.rendering_states.append(bool(suspended))

        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=PerformanceViewport)
            try:
                self.assertTrue(window.viewport.rendering_states[-1])
                window._show_level_viewport()
                self.assertFalse(window.viewport.rendering_states[-1])
                window.show_game_home()
                self.assertTrue(window.viewport.rendering_states[-1])
            finally:
                window.close()

    def test_home_view_level_and_play_use_the_authoritative_garden_level(self) -> None:
        class LevelViewport(QWidget):
            def __init__(self, parent=None):
                super().__init__(parent)
                self._federated_scene_path = ""
                self._engine_world_settings = {}

            def load_federated_scene_file(self, path: str, *, interactive: bool = True):
                self._federated_scene_path = str(path)
                return True, "Opened level"

            def _save_federated_scene_to_path(self, path: str) -> bool:
                return bool(path and Path(path).is_file())

        with TemporaryDirectory() as directory:
            root = Path(directory)
            level_path = root / "Assets" / "StarterWorld.tcscene"
            level_path.parent.mkdir(parents=True)
            level_path.write_text("{}", encoding="utf-8")
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            database.register_asset(level_path, "tc.level")
            window = EngineWorkspaceWindow(root, database=database, viewport_factory=LevelViewport)
            played: list[str] = []
            window.playRequested.connect(played.append)
            try:
                self.assertTrue(window.game_home.view_level_button.isEnabled())
                self.assertTrue(window.game_home.play_button.isEnabled())
                self.assertTrue(window.view_current_level())
                self.assertIs(window.central_pages.currentWidget(), window.viewport)
                self.assertEqual(str(level_path), window.current_level_path)
                self.assertTrue(window.show_game_home())
                self.assertTrue(window.play_current_level_in_editor())
                self.assertEqual([str(level_path)], played)
                self.assertEqual("play", window._mode)
            finally:
                window.close()

    def test_effect_preview_uses_existing_garden_viewport_without_placing_placeholder(self) -> None:
        calls = []

        class EffectPreviewViewport(QWidget):
            def preview_effect_asset(self, path: str, asset_id: str = ""):
                calls.append((path, asset_id))
                self._active_effect_asset = {"path": path, "asset_id": asset_id}
                return {"message": "Live FX in Garden"}

            def place_asset_from_browser(self, payload):
                raise AssertionError("Effect preview must not place a placeholder actor")

        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=EffectPreviewViewport)
            try:
                window._preview_asset("C:/project/Assets/Sparks.tcfx", "tc.effect_system", "fx-1")
                self.assertEqual(calls, [("C:/project/Assets/Sparks.tcfx", "fx-1")])
                self.assertIn("Live FX", window.status_label.text())
                window._refresh_active_asset_preview(
                    "C:/project/Assets/Sparks.tcfx", "tc.effect_system", "fx-1",
                )
                self.assertEqual(len(calls), 2)
                window._refresh_active_asset_preview(
                    "C:/project/Assets/Other.tcfx", "tc.effect_system", "fx-2",
                )
                self.assertEqual(len(calls), 2)
            finally:
                window.close()

    def test_embedded_garden_does_not_auto_present_recovery_surface(self) -> None:
        previous_platform = os.environ.pop("QT_QPA_PLATFORM", None)
        calls = []

        class ProbeWorkspace(EngineWorkspaceWindow):
            def _show_startup_recovery_if_needed(self):
                calls.append("recovery")
                return False

        try:
            with TemporaryDirectory() as directory:
                window = ProbeWorkspace(
                    Path(directory), embedded=True,
                    viewport_factory=lambda parent: QWidget(parent),
                )
                try:
                    window.show()
                    self.app.processEvents()
                    self.app.processEvents()
                    self.assertEqual([], calls)
                finally:
                    window.close()
        finally:
            if previous_platform is not None:
                os.environ["QT_QPA_PLATFORM"] = previous_platform

    def test_viewport_has_space_and_focus_restores_prior_docks(self) -> None:
        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=lambda parent: QWidget(parent))
            try:
                window.resize(1400, 900)
                window.show()
                self.app.processEvents()
                self.app.processEvents()
                # The viewport-first default keeps Content Browser closed.
                # Explicitly request it before testing focus restoration.
                window.show_content_browser()
                self.app.processEvents()
                before = window.viewport.size()
                self.assertGreater(before.width(), 700)
                self.assertGreater(before.height(), 400)
                window.details_dock.hide()
                self.app.processEvents()
                window.toggle_viewport_focus()
                self.app.processEvents()
                self.assertGreater(window.viewport.width(), before.width())
                self.assertGreater(window.viewport.height(), before.height())
                self.assertFalse(window.content_dock.isVisible())
                window.toggle_viewport_focus()
                self.app.processEvents()
                self.assertTrue(window.world_outliner_dock.isVisible())
                self.assertTrue(window.content_dock.isVisible())
                self.assertFalse(window.details_dock.isVisible())
            finally:
                window.close()

    def test_short_embedded_layout_collapses_and_restores_content_browser(self) -> None:
        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=lambda parent: QWidget(parent))
            try:
                window.resize(1400, 900)
                window.show()
                self.app.processEvents()
                window.show_content_browser()
                self.app.processEvents()
                window.resize(1400, 460)
                self.app.processEvents()
                self.app.processEvents()
                self.assertFalse(window.content_dock.isVisible())
                self.assertGreater(window.viewport.height(), 350)
                window.resize(1400, 900)
                self.app.processEvents()
                self.app.processEvents()
                self.assertTrue(window.content_dock.isVisible())
                self.assertLessEqual(window.content_dock.height(), 230)
            finally:
                window.close()

    def test_authoring_context_switch_is_idempotent_and_preserves_dock_visibility(self) -> None:
        class ContextViewport(QWidget):
            def __init__(self, parent=None):
                super().__init__(parent)
                self.context_calls = []

            def set_dcc_toolbar_expanded(self, expanded):
                self.context_calls.append(bool(expanded))

        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=ContextViewport)
            try:
                window.details_dock.hide()
                window.world_outliner_dock.hide()
                window.set_authoring_context("dcc")
                self.assertEqual([True], window.viewport.context_calls)
                self.assertFalse(window.details_dock.isVisible())
                self.assertFalse(window.world_outliner_dock.isVisible())

                window.set_authoring_context("dcc")
                self.assertEqual([True], window.viewport.context_calls)

                window.set_authoring_context("engine")
                self.assertEqual([True, False], window.viewport.context_calls)
                self.assertFalse(window.details_dock.isVisible())
                self.assertFalse(window.world_outliner_dock.isVisible())
            finally:
                window.close()

    def test_structure_projects_components_and_authored_transforms(self) -> None:
        values = {
            "entities": [{"name": "Hero", "transform": {"location": [1, 2, 3]},
                          "components": [{"name": "Camera", "translation": [0, 2, 0]}]},
                         {"name": "Sidekick", "components": [{"name": "Camera"}]}],
            "transform": {"scale": [2, 2, 2]},
        }
        self.assertTrue(has_structure(values))
        rows, truncated = structure_rows(values)
        self.assertFalse(truncated)
        self.assertEqual([row["kind"] for row in rows],
                         ["entity", "component", "entity", "component", "transform"])
        self.assertEqual(rows[1]["parent"], "Hero")
        self.assertEqual(rows[3]["parent"], "Sidekick")
        self.assertNotEqual(rows[1]["key"], rows[3]["key"])
        viewer = AssetStructureViewerWidget()
        viewer.load_structure(values)
        self.assertEqual(viewer.tree.topLevelItemCount(), 2)
        viewer.close()

    def test_control_rig_opens_linked_skeleton_structure(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            skeleton_id = "tc.asset.0123456789abcdef01234567"
            skeleton = root / "test.skeleton.tcasset"
            skeleton.write_text(json.dumps({"type_id": "tc.skeleton", "properties": {"bones": [
                {"name": "root", "reference_translation": [0, 0, 0]},
                {"name": "hand", "parent": "root", "reference_translation": [1, 0, 0]},
            ]}}), encoding="utf-8")
            rig = root / "test.controlrig.tcasset"
            rig.write_text(json.dumps({"type_id": "tc.control_rig", "properties": {
                "skeleton_id": skeleton_id,
                "controls": [{"name": "hand_ctrl", "bone": "hand", "shape": "cube"}],
                "graph": {"nodes": [], "connections": []},
            }}), encoding="utf-8")
            database = AssetDatabase(root / "assets.sqlite3")
            database.register_asset(skeleton, "tc.skeleton", asset_id=skeleton_id)
            record = database.register_asset(rig, "tc.control_rig")
            editor = DedicatedAssetEditor(root, database, builtin_asset_type_registry())
            try:
                self.assertTrue(editor.open_asset(record.asset_id))
                self.assertEqual(editor.pages.tabText(0), "Structure")
                viewer = editor.pages.widget(0).findChild(AssetStructureViewerWidget)
                self.assertIsNotNone(viewer)
                self.assertEqual(len(viewer.viewport._bones), 2)
                self.assertEqual(len(viewer.viewport._controls), 1)
                self.assertIn("control:hand_ctrl", viewer._items)
                viewer.tree.setCurrentItem(viewer._items["control:hand_ctrl"])
                self.assertEqual(viewer.viewport._selected, "hand")
                self.assertEqual(viewer.viewport._selected_control, "hand_ctrl")
                viewer.viewport.resize(500, 400)
                viewer.viewport.render(QPixmap(500, 400))
            finally:
                editor.close()
            window = EngineWorkspaceWindow(root, database=database,
                                           viewport_factory=lambda parent: QWidget(parent))
            try:
                window.resize(1400, 900)
                window.show()
                self.app.processEvents()
                self.app.processEvents()
                self.assertTrue(window.open_asset_id(record.asset_id))
                self.app.processEvents()
                self.assertEqual(window.width(), 1400)
                self.assertGreater(window.viewport.x(), 0)
                self.assertGreater(window.viewport.width(), 600)
                self.assertGreaterEqual(window.asset_editor_dock.width(), 500)
                dock_viewer = window.asset_editor.findChild(AssetStructureViewerWidget)
                self.assertIsNotNone(dock_viewer)
                self.assertGreater(dock_viewer.width(), 400)
                self.assertGreaterEqual(dock_viewer.viewport.width(), 200)
                self.assertFalse(window.asset_editor.properties.isVisible())
                window.asset_editor.properties_toggle.setChecked(True)
                self.app.processEvents()
                self.assertTrue(window.asset_editor.properties.isVisible())
                window.asset_editor.properties_toggle.setChecked(False)
                window.toggle_viewport_focus()
                self.app.processEvents()
                self.assertGreater(window.viewport.width(), 1000)
                window.toggle_viewport_focus()
                self.app.processEvents()
                self.assertTrue(window.asset_editor_dock.isVisible())
                self.assertGreater(window.viewport.width(), 600)
            finally:
                window.close()


if __name__ == "__main__":
    unittest.main()
