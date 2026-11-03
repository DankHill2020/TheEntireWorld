"""Headless checks for compiled DCC viewport bounds placeholders."""

import ast
import array
import json
from pathlib import Path
import re
import unittest
from types import SimpleNamespace

from PySide6.QtGui import QColor, QImage

from tech_connector.ui.dcc_viewer.mesh_painter.geometry import (
    FBXMeshModel, active_dcc_plate_provider, frameable_scene_points,
    scene_proxy_bounds_visible, scene_proxy_needs_control_marker,
    scene_proxy_uses_live_source,
)
from tech_connector.ui.dcc_viewer.gpu_viewport import (
    DynamicSceneGeometry, DynamicSceneWireGeometry, static_scene_excluded_proxy_keys,
)
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_05 import ThreeDMeshPainterViewportMixin05
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_04 import (
    ThreeDMeshPainterViewportMixin04, maya_dag_parent_segments,
)
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_03 import (
    maya_oversize_mesh_targets,
    merge_scene_detail_snapshot,
)
from tech_connector.bridges.maya.maya_bridge import MayaBridge
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph
from tech_connector.game_engine.scene.native_fbx_service import (
    build_native_fbx_deformation_pose,
    build_rig_graph_deformation_binding,
)


class SceneProxyBoundsVisibilityTests(unittest.TestCase):
    def test_converted_skin_archive_becomes_executable_local_gpu_binding(self):
        graph = EditableRigGraph()
        graph.add_joint("root", joint_id="tc.node.root")
        graph.add_joint("child", parent_id="tc.node.root", joint_id="tc.node.child")
        graph.add_skin(
            "tc.node.mesh",
            ["tc.node.root", "tc.node.child"],
            skin_id="tc.skin.body",
            inverse_bind_blob="rig/inverse.f32",
            weights_blob="rig/weights.f32",
        )
        graph.skins["tc.skin.body"].update({
            "vertex_count": 1,
            "rest_positions_blob": "rig/rest.f32",
            "influence_offsets_blob": "rig/offsets.u32",
            "joint_indices_blob": "rig/indices.u32",
            "max_influences_per_vertex": 2,
            "deformation_mode": "linear_blend_skinning",
        })
        blobs = {
            "rig/inverse.f32": array.array("f", [
                1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1,
                1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1,
            ]).tobytes(),
            "rig/rest.f32": array.array("f", [1, 2, 3]).tobytes(),
            "rig/offsets.u32": array.array("I", [0, 2]).tobytes(),
            "rig/indices.u32": array.array("I", [0, 1]).tobytes(),
            # Small negative normalization noise must not disable a whole skin.
            "rig/weights.f32": array.array("f", [1.0, -1.0e-8]).tobytes(),
        }

        binding = build_rig_graph_deformation_binding(graph, blobs)
        pose = build_native_fbx_deformation_pose(graph, binding)

        self.assertEqual(binding["provider_id"], "tech_connector")
        self.assertEqual(binding["contract_errors"], [])
        self.assertEqual(binding["meshes"][0]["gpu_runtime_mode"], "skeletal")
        self.assertEqual(binding["meshes"][0]["native_id"], "tc.node.mesh")
        self.assertEqual(pose["provider_id"], "tech_connector")
        self.assertEqual(len(pose["skeletons"]), 1)

    def test_only_live_dcc_proxies_auto_select_in_source(self):
        self.assertTrue(scene_proxy_uses_live_source({"provider_id": "maya:7001"}))
        self.assertTrue(scene_proxy_uses_live_source({"provider_id": "blender:7021"}))
        self.assertFalse(scene_proxy_uses_live_source({"provider_id": "tech_connector"}))
        self.assertFalse(scene_proxy_uses_live_source({"provider_id": "tc_native_converted"}))

    def test_converted_proxy_source_selection_stays_local(self):
        status = []
        source = SimpleNamespace(
            _selected_scene_proxy={
                "provider_id": "tech_connector",
                "native_id": "tc:node:pelvis_ctrl",
                "name": "pelvis_ctrl",
                "source_ref": {"provider_id": "maya:7001", "native_id": "|rig|pelvis_ctrl"},
            },
            _scene_snapshot_bridge=lambda _provider: self.fail("Converted content must not request a bridge"),
            update_viewport_status=lambda: status.append(True),
        )

        ok, message = ThreeDMeshPainterViewportMixin04.select_selected_proxy_in_source(source)

        self.assertTrue(ok)
        self.assertEqual(message, "Selected local TC object pelvis_ctrl")
        self.assertEqual(status, [True])

    def test_converted_rig_node_uses_tc_provider_instead_of_origin_bridge(self):
        node = {
            "id": "tc:node:pelvis_ctrl",
            "native_id": "tc:node:pelvis_ctrl",
            "name": "pelvis_ctrl",
            "source_type": "transform",
            "ownership": "native",
            "edit_policy": "full",
            "source_ref": {"provider_id": "maya:7001", "native_id": "|rig|pelvis_ctrl"},
            "attributes": {
                "worldMatrix[0]": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 12, 34, 56, 1],
                "translate": [12, 34, 56], "rotate": [0, 0, 0], "scale": [1, 1, 1],
            },
        }
        source = SimpleNamespace(
            mesh=SimpleNamespace(scene_proxy_objects=[], scene_center=(0, 0, 0), scene_scale=1.0),
            _dcc_scene_snapshots={"tc_native_converted": {"provider_id": "tech_connector", "unit_linear": "cm", "up_axis": "y", "objects": []}},
            _scene_snapshot_bridge=lambda _provider: self.fail("Converted rig nodes must not request the origin bridge"),
        )

        proxy = ThreeDMeshPainterViewportMixin04._scene_proxy_for_rig_node(source, node)

        self.assertEqual(proxy["provider_id"], "tech_connector")
        self.assertEqual(proxy["native_id"], "tc:node:pelvis_ctrl")

    def test_converted_rig_transform_persists_in_local_graph_and_snapshot(self):
        graph = EditableRigGraph()
        graph.nodes["tc:node:pelvis_ctrl"] = {
            "id": "tc:node:pelvis_ctrl", "name": "pelvis_ctrl", "edit_policy": "full",
            "evaluation_mode": "local", "attributes": {},
        }
        snapshot_object = {"native_id": "tc:node:pelvis_ctrl", "translation": [0, 0, 0]}
        lifecycle = SimpleNamespace(mark_dirty=lambda: setattr(lifecycle, "dirty", True), dirty=False)
        source = SimpleNamespace(
            editable_rig_graph=graph,
            _selected_rig_node_id="tc:node:pelvis_ctrl",
            _tc_native_scene_snapshot={"provider_id": "tech_connector", "objects": [snapshot_object]},
            _scene_lifecycle=lifecycle,
        )
        proxy = {"provider_id": "tech_connector", "native_id": "tc:node:pelvis_ctrl", "name": "pelvis_ctrl"}

        name = ThreeDMeshPainterViewportMixin05._commit_tc_native_proxy_channels(
            source, proxy, translation=(1.0, 2.0, 3.0), rotation=(4.0, 5.0, 6.0)
        )

        self.assertEqual(name, "pelvis_ctrl")
        self.assertEqual(graph.nodes["tc:node:pelvis_ctrl"]["attributes"]["translate"], [1.0, 2.0, 3.0])
        self.assertEqual(snapshot_object["rotation"], [4.0, 5.0, 6.0])
        self.assertTrue(lifecycle.dirty)

    def test_shaded_scene_compile_defers_uv_seam_vertex_expansion(self):
        snapshot = {
            "provider_id": "maya:7001", "unit_linear": "cm", "up_axis": "y",
            "objects": [{
                "native_id": "|mesh", "name": "mesh", "type": "mesh",
                "bbox": [0, 0, 0, 1, 1, 0],
                "geometry": {
                    "representation": "mesh",
                    "vertices": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
                    "faces": [[0, 1, 2], [0, 2, 3]],
                    "uvs": [[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]],
                    "face_uv_indices": [[0, 1, 2], [3, 4, 5]],
                },
            }],
        }
        shaded = FBXMeshModel.from_scene_snapshot(snapshot, use_texture_coordinates=False)
        textured = FBXMeshModel.from_scene_snapshot(snapshot, use_texture_coordinates=True)
        self.assertEqual(len(shaded.vertices), 4)
        self.assertEqual(len(textured.vertices), 6)
        self.assertFalse(shaded.texture_coordinates_compiled)
        self.assertTrue(textured.texture_coordinates_compiled)

    def test_large_maya_mesh_is_selected_for_progressive_hydration(self):
        snapshots = {
            "maya:7001": {"objects": [
                {"native_id": "|rig|body", "geometry": {"representation": "mesh"}},
                {"native_id": "|rig|necklace", "geometry": {
                    "representation": "bounds", "reason": "mesh_too_large",
                }},
            ]},
            "blender:7021": {"objects": [{
                "native_id": "Cube", "geometry": {
                    "representation": "bounds", "reason": "mesh_too_large",
                },
            }]},
        }
        self.assertEqual(maya_oversize_mesh_targets(snapshots), {"maya:7001": ["|rig|necklace"]})

    def test_progressive_detail_replaces_only_matching_maya_object(self):
        body = {"native_id": "|rig|body", "geometry": {"representation": "mesh"}}
        necklace_bounds = {"native_id": "|rig|necklace", "geometry": {"representation": "bounds"}}
        necklace_mesh = {"native_id": "|rig|necklace", "geometry": {"representation": "mesh"}}
        merged = merge_scene_detail_snapshot(
            {"objects": [body, necklace_bounds], "active_camera": "persp"},
            {"objects": [necklace_mesh]},
        )
        self.assertEqual(merged["objects"], [body, necklace_mesh])
        self.assertEqual(merged["active_camera"], "persp")

    def test_maya_full_path_recreates_omitted_outliner_groups(self):
        self.assertEqual(
            maya_dag_parent_segments("|origin_ctrl_pad|origin_ctrl|pelvis_ctrl"),
            [
                ("|origin_ctrl_pad", "origin_ctrl_pad"),
                ("|origin_ctrl_pad|origin_ctrl", "origin_ctrl"),
            ],
        )

    def test_outliner_signature_ignores_live_values_but_detects_structure(self):
        owner = object.__new__(ThreeDMeshPainterViewportMixin04)
        proxy = {
            "provider_id": "maya:7001", "native_id": "|rig|pelvis_ctrl",
            "parent_native_id": "|rig", "name": "pelvis_ctrl", "type": "nurbsCurve",
            "visible": True, "sync_state": "clean",
            "local_transform": {"translation": [0.0, 0.0, 0.0]},
        }
        owner.mesh = SimpleNamespace(scene_proxy_objects=[proxy])
        owner._dcc_scene_snapshots = {}
        owner._runtime_world_state = {}
        owner.editable_rig_graph = None
        initial = owner._scene_outliner_structure_signature()
        proxy["local_transform"]["translation"] = [42.0, 1.0, -7.0]
        proxy["visible"] = False
        proxy["sync_state"] = "dirty"
        self.assertEqual(owner._scene_outliner_structure_signature(), initial)
        proxy["name"] = "renamed_ctrl"
        self.assertNotEqual(owner._scene_outliner_structure_signature(), initial)

    def test_large_maya_dag_materializes_one_branch_at_a_time(self):
        owner = object.__new__(ThreeDMeshPainterViewportMixin04)
        owner._scene_outliner_item_records = {}
        owner._scene_outliner_items_by_token = {}
        owner._scene_outliner_next_token = 0
        proxies = [
            {
                "provider_id": "maya:7001",
                "native_id": f"|rig|controls|ctrl_{index}",
                "name": f"ctrl_{index}",
                "type": "nurbsCurve",
                "visible": True,
            }
            for index in range(200)
        ]
        registry = owner._build_lazy_source_dag_registry("maya:7001", proxies)
        owner._scene_outliner_lazy_registry = {"maya:7001": registry}
        owner._scene_outliner_lazy_items = {"maya:7001": {}}
        self.assertEqual(registry["roots"], ["|rig"])
        self.assertEqual(len(registry["nodes"]), 202)
        root = owner._create_lazy_source_dag_item("maya:7001", "|rig")
        self.assertEqual(root.childCount(), 1)  # placeholder, not 200 controls
        owner._populate_lazy_source_dag_item(root)
        self.assertEqual(root.childCount(), 1)
        controls = root.child(0)
        self.assertEqual(controls.text(0), "controls")
        self.assertEqual(controls.childCount(), 1)  # still a placeholder

    def test_unselected_rig_bounds_are_hidden(self):
        proxy = {"representation": "bounds", "object_type": "nurbsCurve", "name": "wheel_ctrl"}
        self.assertFalse(scene_proxy_bounds_visible(proxy))
        self.assertTrue(scene_proxy_bounds_visible(proxy, selected=True))

    def test_mesh_and_mesh_fallback_remain_visible(self):
        self.assertTrue(scene_proxy_bounds_visible({"representation": "mesh", "object_type": "mesh"}))
        self.assertTrue(scene_proxy_bounds_visible({"representation": "bounds", "object_type": "mesh"}))
        group = {"provider_id": "maya:7001", "representation": "bounds", "object_type": "transform"}
        self.assertFalse(scene_proxy_bounds_visible(group))
        self.assertTrue(scene_proxy_bounds_visible(group, selected=True))

    def test_sampled_control_curve_replaces_bounds_box(self):
        snapshot = {
            "provider_id": "maya:7001", "unit_linear": "cm", "up_axis": "y",
            "objects": [{
                "native_id": "|rig|ctrl", "name": "ctrl", "type": "nurbsCurve",
                "bbox": [-1, -1, -1, 1, 1, 1],
                "rotate_pivot": [0.5, 0.0, 0.0],
                "curve_paths": [[[-1, 0, 0], [0, 1, 0], [1, 0, 0]]],
                "display_color": [0.8, 0.1, 0.2],
            }],
        }
        model = FBXMeshModel.from_scene_snapshot(snapshot)
        proxy = model.scene_proxy_objects[0]
        self.assertEqual(len(proxy.curve_paths[0]), 3)
        self.assertFalse(scene_proxy_bounds_visible(proxy, selected=True))
        self.assertFalse(scene_proxy_needs_control_marker(proxy))
        self.assertEqual((proxy.wire_color.red(), proxy.wire_color.green(), proxy.wire_color.blue()), (204, 26, 51))
        self.assertIsNotNone(proxy.transform_pivot)
        self.assertNotEqual(proxy.transform_pivot, proxy.center)

    def test_unsampled_maya_control_has_small_marker(self):
        self.assertTrue(scene_proxy_needs_control_marker({
            "provider_id": "maya:7001", "representation": "bounds", "object_type": "nurbsCurve",
        }))
        self.assertFalse(scene_proxy_needs_control_marker({
            "provider_id": "maya:7001", "representation": "bounds", "object_type": "mesh",
        }))
        model = FBXMeshModel.from_scene_snapshot({
            "provider_id": "maya:7001", "unit_linear": "cm", "up_axis": "y",
            "objects": [{"native_id": "|rig|ctrl", "name": "ctrl", "type": "nurbsCurve",
                         "bbox": [-2, -2, -2, 2, 2, 2]}],
        })
        self.assertTrue(frameable_scene_points(model))

    def test_stale_or_absent_dcc_plate_uses_compiled_scene(self):
        source = SimpleNamespace(
            viewport_display_source="dcc", active_dcc_view_provider="maya:7001",
            _dcc_stream_provider="maya:7001", _dcc_stream_frame=QImage(),
        )
        self.assertEqual(active_dcc_plate_provider(source), "")
        source._dcc_stream_frame = QImage(2, 2, QImage.Format_RGB32)
        self.assertEqual(active_dcc_plate_provider(source), "maya:7001")
        source._dcc_stream_provider = "blender:7021"
        self.assertEqual(active_dcc_plate_provider(source), "")

    def test_camera_framing_excludes_hidden_rig_bounds(self):
        snapshot = {
            "provider_id": "maya:7001", "unit_linear": "cm", "up_axis": "y",
            "objects": [
                {"native_id": "|rig|ctrl", "name": "ctrl", "type": "nurbsCurve",
                 "bbox": [-10000, -10000, -10000, 10000, 10000, 10000]},
                {"native_id": "|rig|mesh", "name": "mesh", "type": "mesh",
                 "bbox": [-1, -1, -1, 1, 1, 1]},
            ],
        }
        model = FBXMeshModel.from_scene_snapshot(snapshot)
        points = frameable_scene_points(model)
        self.assertTrue(points)
        self.assertGreater(max(abs(value) for point in points for value in point), 1.0)
        self.assertLess(max(abs(value) for point in points for value in point), 3.0)

    def test_federated_mesh_and_control_survive_compilation(self):
        maya = {
            "provider_id": "maya:7001", "unit_linear": "cm", "up_axis": "y",
            "objects": [{"native_id": "|rig|steer_CTRL", "name": "steer_CTRL", "type": "nurbsCurve",
                         "bbox": [-10000, -10000, -10000, 10000, 10000, 10000],
                         "curve_paths": [[[-1, 0, 0], [0, 1, 0], [1, 0, 0]]]}],
        }
        blender = {
            "provider_id": "blender:7021", "unit_linear": "centimeters", "up_axis": "z",
            "objects": [{"native_id": "Cube", "name": "Cube", "type": "mesh",
                         "bbox": [-1, -1, -1, 1, 1, 1],
                         "geometry": {"representation": "mesh",
                                      "vertices": [[-1, -1, 0], [1, -1, 0], [0, 1, 0]],
                                      "faces": [[0, 1, 2]]}}],
        }
        model = FBXMeshModel.from_scene_snapshots([maya, blender])
        self.assertTrue(model.faces)
        self.assertEqual({p.provider_id for p in model.scene_proxy_objects}, {"maya:7001", "blender:7021"})
        self.assertTrue(next(p for p in model.scene_proxy_objects if p.provider_id.startswith("maya")).curve_paths)
        self.assertGreater(model.scene_scale, 1.0)

    def test_imported_faces_keep_their_scene_proxy_index(self):
        snapshot = {
            "provider_id": "blender:7021", "unit_linear": "cm", "up_axis": "z",
            "objects": [
                {"native_id": "CubeA", "name": "CubeA", "type": "mesh",
                 "bbox": [-2, -1, -1, 0, 1, 1],
                 "geometry": {"representation": "mesh",
                              "vertices": [[-2, -1, 0], [0, -1, 0], [-1, 1, 0]],
                              "faces": [[0, 1, 2]]}},
                {"native_id": "CubeB", "name": "CubeB", "type": "mesh",
                 "bbox": [0, -1, -1, 2, 1, 1],
                 "geometry": {"representation": "mesh",
                              "vertices": [[0, -1, 0], [2, -1, 0], [1, 1, 0]],
                              "faces": [[0, 1, 2]]}},
            ],
        }
        model = FBXMeshModel.from_scene_snapshot(snapshot)
        self.assertEqual(model.face_proxy_indices, [0, 1])
        self.assertTrue(all(0 <= index < len(model.scene_proxy_objects) for index in model.face_proxy_indices))

    def test_missing_proxy_mapping_does_not_abort_canvas_selection_query(self):
        owner = SimpleNamespace(_selected_scene_proxy=None)
        self.assertFalse(ThreeDMeshPainterViewportMixin05.is_scene_proxy_selected(owner, None))

    def test_shaded_buffer_keeps_mesh_while_excluding_rig_helper(self):
        model = FBXMeshModel.from_scene_snapshots([
            {"provider_id": "maya:7001", "unit_linear": "cm", "up_axis": "y", "objects": [
                {"native_id": "|rig|ctrl", "name": "ctrl", "type": "nurbsCurve",
                 "bbox": [-100, -100, -100, 100, 100, 100]},
            ]},
            {"provider_id": "blender:7021", "unit_linear": "cm", "up_axis": "z", "objects": [
                {"native_id": "Cube", "name": "Cube", "type": "mesh",
                 "bbox": [-1, -1, -1, 1, 1, 1],
                 "geometry": {"representation": "mesh", "vertices": [[-1, -1, 0], [1, -1, 0], [0, 1, 0]],
                              "faces": [[0, 1, 2]]}},
            ]},
        ])
        excluded = static_scene_excluded_proxy_keys(model)
        self.assertIn(("maya:7001", "|rig|ctrl"), excluded)
        self.assertNotIn(("blender:7021", "Cube"), excluded)
        buffer = DynamicSceneGeometry()
        buffer.upload_mesh(model, excluded_proxy_keys=excluded)
        self.assertEqual(buffer.index_count, 3)

    def test_gpu_scene_buffer_keeps_per_object_colors(self):
        model = FBXMeshModel.from_scene_snapshot({
            "provider_id": "blender:7021", "unit_linear": "cm", "up_axis": "z", "objects": [
                {"native_id": "A", "name": "A", "type": "mesh", "bbox": [-2, -1, 0, 0, 1, 0],
                 "geometry": {"representation": "mesh", "vertices": [[-2, -1, 0], [0, -1, 0], [-1, 1, 0]], "faces": [[0, 1, 2]]}},
                {"native_id": "B", "name": "B", "type": "mesh", "bbox": [0, -1, 0, 2, 1, 0],
                 "geometry": {"representation": "mesh", "vertices": [[0, -1, 0], [2, -1, 0], [1, 1, 0]], "faces": [[0, 1, 2]]}},
            ],
        })
        model.scene_proxy_objects[0].material_color = QColor("#ff0000")
        model.scene_proxy_objects[1].material_color = QColor("#0000ff")
        model.scene_proxy_objects[0].materials[0].color = QColor("#ff0000")
        model.scene_proxy_objects[1].materials[0].color = QColor("#0000ff")
        buffer = DynamicSceneGeometry(); buffer.upload_mesh(model)
        colors = {tuple(float(value) for value in row) for row in buffer._vertex_matrix[:, 8:12]}
        self.assertEqual(buffer._vertex_matrix.shape[1], 12)
        self.assertGreaterEqual(len(colors), 2)

    def test_gpu_fast_snapshot_rejects_mismatched_maya_packet_atomically(self):
        model = FBXMeshModel.from_scene_snapshot({
            "provider_id": "maya:7001", "unit_linear": "cm", "up_axis": "y", "objects": [{
                "native_id": "|character|body", "name": "body", "type": "mesh",
                "bbox": [-1, -1, 0, 1, 1, 0],
                "geometry": {
                    "representation": "mesh",
                    "vertices": [[-1, -1, 0], [1, -1, 0], [0, 1, 0]],
                    "faces": [[0, 1, 2]],
                },
            }],
        })
        buffer = DynamicSceneGeometry(); buffer.upload_mesh(model)
        before = buffer._vertex_matrix.copy()
        changed = buffer.upload_fast_snapshots({"maya:7001": {
            "provider_id": "maya", "unit_linear": "cm", "up_axis": "y",
            "objects": [{
                "native_id": "|character|body",
                "geometry": {
                    "representation": "mesh", "coordinate_space": "world",
                    "vertex_count": 2,
                    "vertices_f32": array.array("f", [0, 0, 0, 1, 1, 1]),
                },
            }],
        }})
        self.assertFalse(changed)
        self.assertIn("vertex count", buffer.last_fast_snapshot_error)
        self.assertTrue((buffer._vertex_matrix == before).all())

    def test_gpu_fast_snapshot_accepts_evaluated_maya_world_points(self):
        model = FBXMeshModel.from_scene_snapshot({
            "provider_id": "maya:7001", "unit_linear": "cm", "up_axis": "y", "objects": [{
                "native_id": "|character|body", "name": "body", "type": "mesh",
                "bbox": [-1, -1, 0, 1, 1, 0],
                "geometry": {
                    "representation": "mesh",
                    "vertices": [[-1, -1, 0], [1, -1, 0], [0, 1, 0]],
                    "faces": [[0, 1, 2]],
                },
            }],
        })
        buffer = DynamicSceneGeometry(); buffer.upload_mesh(model)
        changed = buffer.upload_fast_snapshots({"maya:7001": {
            "provider_id": "maya", "unit_linear": "cm", "up_axis": "y",
            "objects": [{
                "native_id": "|character|body",
                "geometry": {
                    "representation": "mesh", "coordinate_space": "world",
                    "vertex_count": 3,
                    "vertices_f32": array.array("f", [-1, -1, 0, 1, -1, 0, 0, 2, 0]),
                },
            }],
        }})
        self.assertTrue(changed)
        self.assertEqual(buffer.last_fast_snapshot_error, "")

    def test_gpu_fast_snapshot_uploads_only_the_changed_proxy_range(self):
        model = FBXMeshModel.from_scene_snapshot({
            "provider_id": "maya:7001", "unit_linear": "cm", "up_axis": "y", "objects": [
                {
                    "native_id": "|character|body", "name": "body", "type": "mesh",
                    "bbox": [-1, -1, 0, 1, 1, 0],
                    "geometry": {"representation": "mesh", "vertices": [[-1, -1, 0], [1, -1, 0], [0, 1, 0]], "faces": [[0, 1, 2]]},
                },
                {
                    "native_id": "|character|dress", "name": "dress", "type": "mesh",
                    "bbox": [2, -1, 0, 4, 1, 0],
                    "geometry": {"representation": "mesh", "vertices": [[2, -1, 0], [4, -1, 0], [3, 1, 0]], "faces": [[0, 1, 2]]},
                },
            ],
        })
        buffer = DynamicSceneGeometry(); buffer.upload_mesh(model)
        full_buffer_bytes = int(buffer._vertex_matrix.nbytes)
        changed = buffer.upload_fast_snapshots({"maya:7001": {
            "provider_id": "maya", "unit_linear": "cm", "up_axis": "y",
            "objects": [{
                "native_id": "|character|body",
                "geometry": {
                    "representation": "mesh", "coordinate_space": "world",
                    "vertex_count": 3,
                    "vertices_f32": array.array("f", [-1, -1, 0, 1, -1, 0, 0, 1.5, 0]),
                },
            }],
        }})
        self.assertTrue(changed)
        self.assertEqual(buffer.last_position_upload_bytes, 3 * buffer.STRIDE)
        self.assertLess(buffer.last_position_upload_bytes, full_buffer_bytes)

    def test_gpu_editor_state_tracks_selected_proxy_and_transform_tool(self):
        class FakeGpu:
            def set_editor_selection(self, actor_id, actor_ids): self.selection = (actor_id, list(actor_ids))
            def set_editor_mode(self, mode): self.mode = mode
            def set_editor_axis(self, axis): self.axis = axis
            def set_editor_orientation(self, orientation): self.orientation = orientation
            def set_editor_snap_target(self, target): self.snap_target = target
            def set_editor_snap_increment(self, increment): self.snap_increment = increment

        class Owner(ThreeDMeshPainterViewportMixin05):
            def selected_level_actor_proxies(self): return [self._selected_scene_proxy]

        owner = Owner()
        owner.gpu_viewport = FakeGpu()
        owner._selected_scene_proxy = {"provider_id": "blender:7021", "native_id": "Cube"}
        owner.viewport_mode = "Rotate"
        owner.active_transform_axis = "Y"
        owner.transform_orientation_mode = "object"
        owner._transform_snap_settings = {"target": "point", "translation": 0.25}
        owner.sync_gpu_editor_state()
        self.assertEqual(owner.gpu_viewport.selection, ("Cube", ["Cube"]))
        self.assertEqual(owner.gpu_viewport.mode, "rotate")
        self.assertEqual(owner.gpu_viewport.axis, "y")
        self.assertEqual(owner.gpu_viewport.orientation, "object")
        self.assertEqual(owner.gpu_viewport.snap_target, "vertex")
        self.assertEqual(owner.gpu_viewport.snap_increment, 0.25)

    def test_gpu_wireframe_buffer_contains_unique_mesh_edges(self):
        model = FBXMeshModel.from_scene_snapshot({
            "provider_id": "blender:7021", "unit_linear": "cm", "up_axis": "z", "objects": [{
                "native_id": "Quad", "name": "Quad", "type": "mesh", "bbox": [-1, -1, 0, 1, 1, 0],
                "geometry": {"representation": "mesh", "vertices": [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]],
                             "faces": [[0, 1, 2], [0, 2, 3]]},
            }],
        })
        wire = DynamicSceneWireGeometry(); wire.upload_mesh(model)
        self.assertEqual(wire.index_count, 12)  # Three indexed edges for each source triangle.

    def test_large_maya_snapshot_uses_file_handoff_instead_of_command_output(self):
        class FakeMayaBridge(MayaBridge):
            def __init__(self): pass

            def execute(self, code, timeout=0):
                match = re.search(r"^output_path = (.+)$", code, re.MULTILINE)
                self.assert_path = ast.literal_eval(match.group(1))
                payload = {"provider_id": "maya", "objects": [], "large_marker": "x" * 10000}
                Path(self.assert_path).write_text(json.dumps(payload), encoding="utf-8")
                return True, json.dumps({"snapshot_path": self.assert_path, "bytes": 10000})

        bridge = FakeMayaBridge()
        ok, snapshot = bridge.get_scene_snapshot(include_geometry=False)
        self.assertTrue(ok)
        self.assertEqual(snapshot["provider_id"], "maya")
        self.assertEqual(len(snapshot["large_marker"]), 10000)
        self.assertFalse(Path(bridge.assert_path).exists())


if __name__ == "__main__":
    unittest.main()
