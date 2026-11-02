"""Headless checks for the full DCC refresh worker/UI handoff."""

import unittest
import time
from types import SimpleNamespace
from unittest.mock import patch

from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_01 import ThreeDMeshPainterViewportMixin01
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_03 import ThreeDMeshPainterViewportMixin03
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_04 import ThreeDMeshPainterViewportMixin04
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_05 import ThreeDMeshPainterViewportMixin05
from tech_connector.ui.dcc_viewer.mesh_painter.workers import DccCameraPossessionWorker
from tech_connector.bridges.maya.maya_bridge import MayaBridge


class DccSceneRefreshHandoffTests(unittest.TestCase):
    def test_open_dcc_endpoint_remains_importable_when_preview_probe_fails(self):
        class PreviewFailingBridge:
            def find_ports(self):
                return [7001]

            def get_scene_snapshot(self, **kwargs):
                self.kwargs = kwargs
                return False, "Maya was busy evaluating the scene"

        bridge = PreviewFailingBridge()
        source = SimpleNamespace(_scene_snapshot_bridge=lambda provider: bridge)

        sources = ThreeDMeshPainterViewportMixin05.discover_importable_dcc_scene_sources(source, ["maya"])

        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["status"], "connected")
        self.assertEqual(sources[0]["status_detail"], "Maya was busy evaluating the scene")
        self.assertFalse(bridge.kwargs["include_geometry"])
        self.assertFalse(bridge.kwargs["include_materials"])
        self.assertFalse(bridge.kwargs["include_cameras"])
        self.assertFalse(bridge.kwargs["include_faces"])
        self.assertEqual(bridge.kwargs["timeout"], 8.0)

    def test_manual_refresh_reuses_loaded_scene_and_probes_for_structure_changes(self):
        fast = []
        full = []
        source = SimpleNamespace(
            dcc_scene_provider_combo=SimpleNamespace(currentData=lambda: "maya:7001"),
            resolve_dcc_session_key=lambda provider, **kwargs: provider,
            _scene_snapshot_provider_keys=lambda provider: [provider],
            _loaded_scene_providers=["maya:7001"],
            _request_async_fast_dcc_scene_refresh=lambda providers: fast.extend(providers),
            _request_async_full_dcc_scene_refresh=lambda providers, **kwargs: full.extend(providers),
            update_viewport_status=lambda: None,
        )
        ThreeDMeshPainterViewportMixin03.load_selected_dcc_scene_snapshot(source)
        self.assertEqual(fast, ["maya:7001"])
        self.assertEqual(full, [])

    def test_outliner_focus_frames_selected_source_bounds(self):
        framed = []
        proxy = {
            "provider_id": "maya:7001",
            "native_id": "|character|body",
            "center": (0.0, 0.0, 0.0),
            "source_bbox": (-2.0, -1.0, -3.0, 4.0, 5.0, 6.0),
        }
        camera = SimpleNamespace(
            frame_bounds=lambda low, high: framed.append((low, high)),
            focus=lambda point: self.fail(f"Bounds should frame, not pivot-focus: {point}"),
        )
        source = SimpleNamespace(
            selected_level_actor_proxies=lambda: [],
            _selected_scene_proxy=proxy,
            _proxy_center_display=lambda item: tuple(item["center"]),
            _proxy_source_key=lambda item: "maya:7001:|character|body",
            mesh=SimpleNamespace(scene_center=(0.0, 0.0, 0.0), scene_scale=1.0),
            shared_local_to_display_local=lambda point: point,
            viewport_camera=camera,
            sync_gpu_camera=lambda: None,
            schedule_dcc_camera_drive=lambda reason: None,
            schedule_resolved_shaded_refresh=lambda reason: None,
            update_viewport_status=lambda: None,
            canvas=SimpleNamespace(update=lambda: None),
        )
        self.assertTrue(ThreeDMeshPainterViewportMixin04.focus_selected_scene_element(source))
        self.assertEqual(framed, [((-2.0, -1.0, -3.0), (4.0, 5.0, 6.0))])

    def test_viewing_maya_scene_does_not_eagerly_build_rig_cache(self):
        started = []
        source = SimpleNamespace(
            isVisible=lambda: True,
            _loaded_scene_providers=["maya:7001"],
            _start_maya_deformation_binding=lambda provider: started.append(provider),
        )
        with patch.dict("os.environ", {"TECH_CONNECTOR_AUTO_MAYA_RIG_CACHE": ""}):
            ThreeDMeshPainterViewportMixin03._start_maya_deformation_bindings_for_loaded_scenes(source)
        self.assertEqual(started, [])

    def test_maya_rig_cache_can_still_be_explicitly_opted_in(self):
        started = []
        source = SimpleNamespace(
            isVisible=lambda: True,
            _loaded_scene_providers=["maya:7001", "blender:7021"],
            _dcc_full_scene_refresh_thread=None,
            _dcc_async_scene_refresh_thread=None,
            _dcc_scene_model_thread=None,
            _start_maya_deformation_binding=lambda provider: started.append(provider),
        )
        with patch.dict("os.environ", {"TECH_CONNECTOR_AUTO_MAYA_RIG_CACHE": "1"}):
            ThreeDMeshPainterViewportMixin03._start_maya_deformation_bindings_for_loaded_scenes(source)
        self.assertEqual(started, ["maya:7001"])

    def test_frame_loaded_mesh_syncs_gpu_camera_after_cpu_camera(self):
        events = []
        source = SimpleNamespace(
            mesh=SimpleNamespace(
                vertices=[SimpleNamespace(x=-1.0, y=-1.0, z=-1.0), SimpleNamespace(x=1.0, y=1.0, z=1.0)],
                scene_proxy_objects=[],
            ),
            shared_local_to_display_local=lambda point: point,
            viewport_camera=SimpleNamespace(frame_bounds=lambda low, high: events.append(("frame", low, high))),
            sync_gpu_camera=lambda: events.append(("gpu_sync",)),
            schedule_dcc_camera_drive=lambda reason: events.append(("drive", reason)),
        )

        ThreeDMeshPainterViewportMixin01.frame_mesh_camera(source)
        self.assertEqual([event[0] for event in events], ["frame", "gpu_sync", "drive"])
        self.assertEqual(events[0][1:], ((-1.0, -1.0, -1.0), (1.0, 1.0, 1.0)))

    def test_compiled_model_is_applied_only_after_worker_thread_finishes(self):
        events = []
        thread = object()
        model = object()
        source = SimpleNamespace(
            _dcc_scene_model_thread=thread,
            _dcc_scene_model_worker=object(),
            _dcc_scene_model_context={"show_message": True},
            _dcc_scene_model_result=None,
            _pending_restored_live_snapshots={},
            sender=lambda: thread,
            _apply_scene_model_compile_result=lambda result, context: events.append((result, context)),
        )

        ThreeDMeshPainterViewportMixin03._on_scene_model_compiled(source, model, "", 12.5)
        self.assertEqual(events, [])
        ThreeDMeshPainterViewportMixin03._finish_scene_model_compile(source)
        self.assertEqual(events, [((model, "", 12.5), {"show_message": True})])
        self.assertIsNone(source._dcc_scene_model_thread)
        self.assertIsNone(source._dcc_scene_model_result)

    def test_live_refresh_does_not_race_full_scene_fetch(self):
        source = SimpleNamespace(_dcc_full_scene_refresh_thread=object())
        ThreeDMeshPainterViewportMixin04._request_async_fast_dcc_scene_refresh(source, ["maya:7001"])
        self.assertEqual(vars(source).keys(), {"_dcc_full_scene_refresh_thread"})

    def test_live_refresh_yields_frame_budget_during_camera_navigation(self):
        source = SimpleNamespace(
            isVisible=lambda: True,
            is_orbiting=True,
            is_panning=False,
            is_zooming=False,
            _loaded_scene_providers=["maya:7001"],
            _request_async_fast_dcc_scene_refresh=lambda providers: self.fail(
                f"unexpected live refresh during navigation: {providers}"
            ),
        )
        ThreeDMeshPainterViewportMixin04.refresh_loaded_dcc_scenes(source)

    def test_live_refresh_yields_frame_budget_during_control_drag(self):
        source = SimpleNamespace(
            isVisible=lambda: True,
            is_orbiting=False,
            is_panning=False,
            is_zooming=False,
            is_transform_dragging=True,
            _loaded_scene_providers=["maya:7001"],
            _request_async_fast_dcc_scene_refresh=lambda providers: self.fail(
                f"unexpected live refresh during transform drag: {providers}"
            ),
        )
        ThreeDMeshPainterViewportMixin04.refresh_loaded_dcc_scenes(source)

    def test_control_curve_follows_local_move_preview(self):
        proxy = {
            "center": (0.0, 0.0, 0.0),
            "curve_paths": [[(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)]],
            "local_transform": {},
            "source_key": "maya:ctrl",
        }
        source = SimpleNamespace(
            mesh=SimpleNamespace(scene_scale=1.0, vertices=[]),
            _dcc_scene_snapshots={},
            _camera_pivot_source_key="",
            _shared_delta_to_view_delta=lambda value: value,
            canvas=SimpleNamespace(update=lambda: None),
        )
        ThreeDMeshPainterViewportMixin05._offset_proxy_preview(source, proxy, (2.0, -1.0, 0.5))
        self.assertEqual(proxy["center"], (2.0, -1.0, 0.5))
        self.assertEqual(proxy["curve_paths"][0][0], (3.0, 1.0, 3.5))
        self.assertEqual(proxy["curve_paths"][0][1], (6.0, 4.0, 6.5))

    def test_control_curve_preview_uses_normalized_view_delta(self):
        proxy = {
            "center": (0.0, 0.0, 0.0),
            "curve_paths": [[(1.0, 2.0, 3.0)]],
            "local_transform": {},
            "source_key": "maya:ctrl",
        }
        source = SimpleNamespace(
            mesh=SimpleNamespace(scene_scale=0.1, vertices=[]),
            _dcc_scene_snapshots={},
            _camera_pivot_source_key="",
            _shared_delta_to_view_delta=lambda value: tuple(component * 0.1 for component in value),
            canvas=SimpleNamespace(update=lambda: None),
        )
        ThreeDMeshPainterViewportMixin05._offset_proxy_preview(source, proxy, (10.0, 0.0, 0.0))
        self.assertEqual(proxy["center"], (1.0, 0.0, 0.0))
        self.assertEqual(proxy["curve_paths"][0][0], (2.0, 2.0, 3.0))

    def test_live_timeline_frame_refresh_stays_off_ui_thread(self):
        requests = []
        source = SimpleNamespace(
            isVisible=lambda: True,
            _loaded_scene_providers=["maya:7001"],
            _current_dcc_frame=24,
            _cached_timeline_snapshots=lambda providers, frame: None,
            _apply_cached_timeline_snapshots=lambda snapshots, frame: False,
            live_dcc_refresh_btn=SimpleNamespace(isChecked=lambda: True),
            drive_dcc_time_enabled=True,
            _request_async_fast_dcc_scene_refresh=lambda providers, **kwargs: requests.append(
                (list(providers), dict(kwargs))
            ),
            _load_dcc_scene_providers=lambda *args, **kwargs: self.fail(
                "live timeline refresh performed synchronous scene I/O"
            ),
        )
        ThreeDMeshPainterViewportMixin04.refresh_loaded_dcc_scenes_for_current_frame(source)
        self.assertEqual(requests, [(["maya:7001"], {"sample_frame": 24})])

    def test_authoritative_control_curve_and_pivot_share_transform_space(self):
        proxy = {
            "provider_id": "maya:7001",
            "native_id": "|rig|pelvis_ctrl",
            "center": (0.0, 0.0, 0.0),
            "curve_paths": [[(50.0, 0.0, 0.0)]],
            "source_transform": {"translation": [0.0, 0.0, 0.0]},
            "mesh_data": {"topology_state": "curve", "vertex_start": 0, "vertex_count": 0},
        }
        source = SimpleNamespace(
            mesh=SimpleNamespace(
                scene_center=(0.0, 0.0, 0.0),
                scene_scale=0.1,
                scene_proxy_objects=[proxy],
                vertices=[],
            ),
            invalidate_paint_raycast_cache=lambda: None,
        )
        changed = ThreeDMeshPainterViewportMixin03._apply_fast_transform_snapshot_updates(
            source,
            {
                "maya:7001": {
                    "unit_linear": "cm",
                    "up_axis": "y",
                    "objects": [{
                        "native_id": "|rig|pelvis_ctrl",
                        "translation": [10.0, 0.0, 0.0],
                        "rotate_pivot": [20.0, 0.0, 0.0],
                        "rotation": [0.0, 0.0, 0.0],
                        "scale": [1.0, 1.0, 1.0],
                        "curve_paths": [[[10.0, 0.0, 0.0]]],
                    }],
                }
            },
        )
        self.assertTrue(changed)
        self.assertEqual(proxy["center"], (1.0, 0.0, 0.0))
        self.assertEqual(proxy["curve_paths"], [[(1.0, 0.0, 0.0)]])
        self.assertEqual(proxy["transform_pivot"], (2.0, 0.0, 0.0))

    def test_background_dcc_worker_runs_transform_callable(self):
        events = []
        results = []
        worker = DccCameraPossessionWorker(
            [{"provider": "maya:7001", "operation": lambda: events.append("committed")}]
        )
        worker.finished.connect(results.append)
        worker.run()
        self.assertEqual(events, ["committed"])
        self.assertTrue(results[0]["maya:7001"]["ok"])

    def test_background_dcc_worker_preserves_affected_mesh_result(self):
        results = []
        worker = DccCameraPossessionWorker(
            [{
                "provider": "maya:7001",
                "operation": lambda: {
                    "affected_native_ids": ["|character|body"],
                    "dependency_resolved": True,
                },
            }]
        )
        worker.finished.connect(results.append)
        worker.run()
        self.assertEqual(
            results[0]["maya:7001"]["affected_native_ids"],
            ["|character|body"],
        )

    def test_maya_transform_commit_skips_dependency_graph_walk(self):
        events = []
        source = SimpleNamespace(
            _query_maya_affected_meshes=lambda *args: self.fail(
                "Maya dependency graph was walked on the transform commit path"
            )
        )
        result = ThreeDMeshPainterViewportMixin05._execute_transform_and_resolve_affected_meshes(
            source,
            "maya:7001",
            "|rig|pelvis_ctrl",
            lambda: events.append("pelvis authored"),
            ["|character|body", "|rig|pelvis_ctrl"],
        )
        self.assertEqual(events, ["pelvis authored"])
        self.assertEqual(result["affected_native_ids"], ["|character|body", "|rig|pelvis_ctrl"])
        self.assertTrue(result["dependency_resolved"])

    def test_maya_post_edit_uses_bounded_fast_sample_targets(self):
        source = SimpleNamespace(
            _fast_dcc_snapshot_kwargs_for_provider=lambda provider: {
                "target_native_ids": ["|character|body", "|character|eyes"],
            },
        )
        targets = ThreeDMeshPainterViewportMixin05._post_edit_sample_targets(
            source, "maya:7001", "|rig|pelvis_ctrl"
        )
        self.assertEqual(
            targets,
            ["|character|body", "|character|eyes", "|rig|pelvis_ctrl"],
        )

    def test_maya_dependency_query_filters_to_loaded_meshes(self):
        captured = []
        bridge = SimpleNamespace(
            execute=lambda code, timeout: (
                captured.append(code) or True,
                '{"affected_native_ids":["|character|body","|not-loaded"],'
                '"node_transform":{"translation":[1,2,3],"rotation":[4,5,6],"scale":[1,1,1]}}',
            )
        )
        source = SimpleNamespace(_scene_snapshot_bridge=lambda provider: bridge)
        affected = ThreeDMeshPainterViewportMixin05._query_maya_affected_meshes(
            source,
            "maya:7001",
            "|rig|pelvis_ctrl",
            ["|character|body"],
        )
        self.assertEqual(affected["affected_native_ids"], ["|character|body"])
        self.assertEqual(affected["node_transform"]["translation"], [1, 2, 3])
        self.assertIn("_tech_connector_dependency_mesh_index", captured[0])
        self.assertIn("listConnections", captured[0])
        self.assertIn("world_matrix", captured[0])

    def test_maya_channel_reset_uses_authored_defaults_and_one_undo_chunk(self):
        captured = []
        bridge = SimpleNamespace(
            execute=lambda code, timeout: (captured.append(code) or True, "OK:translateX")
        )
        source = SimpleNamespace(_scene_snapshot_bridge=lambda provider: bridge)
        ThreeDMeshPainterViewportMixin04._reset_maya_transform_channels(
            source, "maya:7001", "|rig|pelvis_ctrl"
        )
        self.assertIn("attributeQuery(attr, node=node, listDefault=True)", captured[0])
        self.assertIn("Tech Connector Reset Channels", captured[0])
        self.assertIn("undoInfo(closeChunk=True)", captured[0])

    def test_fast_sample_structural_delta_requests_background_reconcile(self):
        scheduled = []
        source = SimpleNamespace(
            _schedule_structural_dcc_scene_refresh=lambda providers: scheduled.extend(providers),
        )
        ThreeDMeshPainterViewportMixin04._apply_async_fast_dcc_scene_snapshots(
            source,
            {"maya:7001": {"structure_changed": True, "objects": []}},
            [],
        )
        self.assertEqual(scheduled, ["maya:7001"])

    def test_unchanged_live_sample_does_not_reupload_gpu_geometry(self):
        source = SimpleNamespace(
            _dcc_scene_snapshots={
                "maya:7001": {"scene_revision": 42, "current_time": 1.0, "objects": [{"native_id": "body"}]},
            },
            _dcc_live_geometry_apply_times={"maya:7001": time.monotonic()},
            _dcc_expected_transform_echoes={},
            _schedule_structural_dcc_scene_refresh=lambda providers: self.fail(
                f"Unexpected structural refresh: {providers}"
            ),
            gpu_surface_active=lambda: self.fail("Unchanged geometry reached the GPU upload path"),
        )
        ThreeDMeshPainterViewportMixin04._apply_async_fast_dcc_scene_snapshots(
            source,
            {"maya:7001": {"scene_revision": 42, "current_time": 1.0, "objects": [{"native_id": "body"}]}},
            [],
        )

    def test_revision_only_live_sample_never_reaches_gpu_geometry(self):
        source = SimpleNamespace(
            _schedule_structural_dcc_scene_refresh=lambda providers: self.fail(
                f"Unexpected structural refresh: {providers}"
            ),
            gpu_surface_active=lambda: self.fail("Metadata-only poll reached GPU upload path"),
        )
        ThreeDMeshPainterViewportMixin04._apply_async_fast_dcc_scene_snapshots(
            source,
            {"maya:7001": {
                "scene_revision": 42,
                "current_time": 1.0,
                "objects": [],
                "unchanged": True,
            }},
            [],
        )

    def test_maya_fast_sampler_tracks_inventory_and_topology(self):
        captured = []
        bridge = MayaBridge()
        bridge.execute_on_port = lambda code, **kwargs: (captured.append(code) or True, "OK")
        ok, _message = bridge.prepare_fast_timeline_sampler(
            port=7001,
            target_native_ids=["|character|body"],
        )
        self.assertTrue(ok)
        self.assertIn("_tech_connector_timeline_mesh_inventory", captured[0])
        self.assertIn("topology_changed_native_ids", captured[0])
        self.assertIn("structure_changed", captured[0])
        self.assertIn("evaluated-raw-object-v7", captured[0])
        self.assertIn("_tc_mesh_fn.getPoints(om.MSpace.kObject)", captured[0])
        self.assertLess(
            captured[0].index("_tc_mesh_fn.getPoints(om.MSpace.kObject)"),
            captured[0].index("_tc_mesh_fn1.getRawPoints()"),
        )
        self.assertIn("since_revision", captured[0])
        self.assertIn('"unchanged": True', captured[0])
        self.assertIn('authorable-controls-v1', captured[0])
        self.assertIn('cmds.ls(type="nurbsCurve"', captured[0])
        self.assertIn('_tech_connector_dirty_native_ids', captured[0])
        self.assertIn('_tech_connector_last_transaction_id', captured[0])
        self.assertIn('"transaction_id": _tc_transaction_id', captured[0])
        self.assertIn('rotatePivot=True', captured[0])
        self.assertNotIn('cmds.listHistory(_tc_target', captured[0])

    def test_maya_outbound_move_marks_transaction_around_only_the_authored_edit(self):
        captured = []
        bridge = SimpleNamespace(execute=lambda code, timeout: (captured.append(code) or True, "OK"))
        source = SimpleNamespace(
            _allow_dcc_outbound=lambda *args, **kwargs: True,
            _dcc_scene_snapshots={"maya:7001": {"unit_linear": "cm", "up_axis": "y"}},
            _scene_snapshot_bridge=lambda provider: bridge,
        )
        ThreeDMeshPainterViewportMixin05.apply_shared_translation_to_native_object(
            source,
            "maya:7001",
            "|rig|pelvis_ctrl",
            (1.0, 2.0, 3.0),
            transaction_id="tc-maya-42",
        )
        self.assertIn("transaction_id = 'tc-maya-42'", captured[0])
        self.assertIn("_tech_connector_active_transaction_id", captured[0])
        self.assertEqual(captured[0].count("cmds.xform(node, ws=True, translation="), 1)

    def test_maya_fast_sample_can_request_revision_only_poll(self):
        captured = []
        bridge = MayaBridge()

        def execute(code, **kwargs):
            captured.append(code)
            return True, '{"objects":[],"unchanged":true,"scene_revision":8,"current_time":1}'

        bridge.execute_on_port = execute
        ok, sample = bridge.get_fast_timeline_sample(
            port=7001,
            frame=None,
            since_revision=8,
            since_time=1.0,
        )
        self.assertTrue(ok)
        self.assertTrue(sample["unchanged"])
        self.assertIn(", 8, 1.0, 'live'))", captured[0])

    def test_maya_fast_sample_uses_named_sampler_session(self):
        captured = []
        bridge = MayaBridge()

        def execute(code, **kwargs):
            captured.append(code)
            return True, '{"objects":[],"sampler_session":"timeline_cache"}'

        bridge.execute_on_port = execute
        ok, sample = bridge.get_fast_timeline_sample(
            port=7001,
            frame=12,
            session_key="timeline_cache",
        )
        self.assertTrue(ok)
        self.assertEqual(sample["sampler_session"], "timeline_cache")
        self.assertIn("'timeline_cache'))", captured[0])

    def test_maya_sampler_identity_check_does_not_sample_geometry(self):
        captured = []
        bridge = MayaBridge()
        bridge.execute_on_port = lambda code, **kwargs: (
            captured.append(code) or True,
            '{"ready":true,"schema":"evaluated-raw-object-v7","targets":["|character|body"],"max_vertices":200000}',
        )
        self.assertTrue(bridge.fast_timeline_sampler_matches(
            port=7001,
            target_native_ids=["|character|body"],
            max_vertices_per_object=200000,
        ))
        self.assertNotIn("_tech_connector_fast_timeline_sample(", captured[0])

    def test_maya_live_batch_is_stable_between_ticks(self):
        proxies = [
            {
                "provider_id": "maya:7001",
                "native_id": f"|asset|mesh_{index}",
                "visible": True,
                "mesh_data": {
                    "topology_state": "mesh",
                    "source_vertex_count": vertex_count,
                },
            }
            for index, vertex_count in enumerate((25000, 30000, 45000, 180000))
        ]
        source = SimpleNamespace(
            maya_selected_only_checkbox=None,
            mesh=SimpleNamespace(scene_proxy_objects=proxies),
        )
        first = ThreeDMeshPainterViewportMixin04._fast_dcc_snapshot_kwargs_for_provider(
            source, "maya:7001"
        )
        second = ThreeDMeshPainterViewportMixin04._fast_dcc_snapshot_kwargs_for_provider(
            source, "maya:7001"
        )
        self.assertEqual(first["target_native_ids"], second["target_native_ids"])
        self.assertEqual(first["target_native_ids"], [
            "|asset|mesh_0", "|asset|mesh_1", "|asset|mesh_2"
        ])

    def test_maya_live_batch_includes_selected_control(self):
        mesh_proxy = {
            "provider_id": "maya:7001",
            "native_id": "|asset|body",
            "visible": True,
            "mesh_data": {"topology_state": "mesh", "source_vertex_count": 1000},
        }
        control_proxy = {
            "provider_id": "maya:7001",
            "native_id": "|rig|pelvis_ctrl",
            "visible": True,
            "mesh_data": {"topology_state": "curve", "source_vertex_count": 0},
        }
        source = SimpleNamespace(
            maya_selected_only_checkbox=None,
            mesh=SimpleNamespace(scene_proxy_objects=[mesh_proxy, control_proxy]),
            _selected_scene_proxy=control_proxy,
        )
        request = ThreeDMeshPainterViewportMixin04._fast_dcc_snapshot_kwargs_for_provider(
            source, "maya:7001"
        )
        self.assertEqual(
            request["target_native_ids"],
            ["|asset|body", "|rig|pelvis_ctrl"],
        )

    def test_targeted_transform_refresh_is_not_lost_behind_live_sample(self):
        source = SimpleNamespace(
            is_orbiting=False,
            is_panning=False,
            is_zooming=False,
            is_transform_dragging=False,
            _dcc_full_scene_refresh_thread=None,
            _dcc_scene_model_thread=None,
            _dcc_async_scene_refresh_thread=object(),
            _dcc_async_scene_refresh_pending=False,
            _dcc_async_scene_refresh_pending_targets={},
        )
        ThreeDMeshPainterViewportMixin04._request_async_fast_dcc_scene_refresh(
            source,
            ["maya:7001"],
            target_native_ids={"maya:7001": ["|character|body"]},
        )
        self.assertTrue(source._dcc_async_scene_refresh_pending)
        self.assertEqual(
            source._dcc_async_scene_refresh_pending_targets,
            {"maya:7001": ["|character|body"]},
        )

    def test_tc_transform_echo_does_not_rebuild_maya_rig_cache(self):
        binding = {"cached": True}
        source = SimpleNamespace(
            _dcc_scene_snapshots={"maya:7001": {"scene_revision": 1, "objects": []}},
            _dcc_expected_transform_echoes={"maya:7001": time.monotonic() + 2.0},
            _dcc_deformation_bindings={"maya:7001": binding},
            _dcc_deformation_binding_fingerprints={"maya:7001": "fingerprint"},
            _snapshot_for_viewer_scale_policy=lambda provider, snapshot: snapshot,
            gpu_surface_active=lambda: False,
            _apply_fast_transform_snapshot_updates=lambda snapshots, **kwargs: False,
            _merged_fast_transform_snapshot=lambda provider, snapshot: snapshot,
            update_viewport_status=lambda: None,
        )
        ThreeDMeshPainterViewportMixin04._apply_async_fast_dcc_scene_snapshots(
            source,
            {"maya:7001": {"scene_revision": 2, "objects": []}},
            [],
        )
        self.assertIs(source._dcc_deformation_bindings["maya:7001"], binding)
        self.assertEqual(source._dcc_deformation_binding_fingerprints["maya:7001"], "fingerprint")
        self.assertEqual(source._dcc_expected_transform_echoes, {})
        self.assertIn("Acknowledged TC transform", source._dcc_timeline_cache_status)

    def test_matching_maya_transaction_ack_is_not_treated_as_source_edit(self):
        binding = {"cached": True}
        source = SimpleNamespace(
            _dcc_scene_snapshots={"maya:7001": {"scene_revision": 1, "objects": []}},
            _dcc_expected_transform_echoes={},
            _dcc_expected_transform_transactions={"maya:7001": "tc-maya-42"},
            _dcc_deformation_bindings={"maya:7001": binding},
            _dcc_deformation_binding_fingerprints={"maya:7001": "fingerprint"},
            _snapshot_for_viewer_scale_policy=lambda provider, snapshot: snapshot,
            gpu_surface_active=lambda: False,
            _apply_fast_transform_snapshot_updates=lambda snapshots, **kwargs: False,
            _merged_fast_transform_snapshot=lambda provider, snapshot: snapshot,
            update_viewport_status=lambda: None,
        )
        ThreeDMeshPainterViewportMixin04._apply_async_fast_dcc_scene_snapshots(
            source,
            {"maya:7001": {
                "scene_revision": 2,
                "transaction_id": "tc-maya-42",
                "dirty_native_ids": ["|rig|pelvis_ctrl"],
                "objects": [],
            }},
            [],
        )
        self.assertEqual(source._dcc_expected_transform_transactions, {})
        self.assertIs(source._dcc_deformation_bindings["maya:7001"], binding)
        self.assertIn("Acknowledged TC transform", source._dcc_timeline_cache_status)

    def test_synchronous_refresh_does_not_race_full_scene_fetch(self):
        source = SimpleNamespace(
            _dcc_full_scene_refresh_thread=object(),
            update_viewport_status=lambda: None,
        )
        accepted = ThreeDMeshPainterViewportMixin03._load_dcc_scene_providers(source, ["maya:7001"])
        self.assertFalse(accepted)
        self.assertEqual(source._resolved_shaded_status, "DCC scene refresh already running")


if __name__ == "__main__":
    unittest.main()
