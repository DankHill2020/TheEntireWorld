"""The Maya bridge must deliver large scene meshes without truncation."""

import base64
import json
import unittest
import zlib

from tech_connector.bridges.maya.maya_bridge import MayaBridge, decode_maya_snapshot_geometry


class MayaSnapshotCompactGeometryTests(unittest.TestCase):
    def test_compact_geometry_preserves_faces_and_uvs(self):
        geometry = {
            "representation": "mesh",
            "vertices": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
            "faces": [[0, 1, 2]],
            "uvs": [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]],
            "face_uv_indices": [[0, 1, 2]],
            "topology_included": True,
        }
        packed = base64.b64encode(zlib.compress(json.dumps(geometry).encode("utf-8"))).decode("ascii")
        snapshot = {"objects": [{"type": "mesh", "geometry": {"packed_geometry_zlib_base64": packed}}]}

        decoded = decode_maya_snapshot_geometry(snapshot)
        self.assertEqual(decoded["objects"][0]["geometry"], geometry)

    def test_generated_maya_script_includes_compact_full_mesh_path(self):
        source = MayaBridge().get_scene_snapshot_code(max_vertices_per_object=250000)
        compile(source, "maya_snapshot.py", "exec")
        self.assertIn("packed_geometry_zlib_base64", source)
        self.assertIn("max_vertices_per_object = int(250000)", source)

    def test_generated_maya_script_excludes_intermediate_shapes_from_bounds(self):
        source = MayaBridge().get_scene_snapshot_code(max_vertices_per_object=250000)
        self.assertIn('cmds.getAttr(_tc_bbox_shape + ".intermediateObject")', source)
        self.assertIn('cmds.exactWorldBoundingBox(_tc_bbox_shapes or transform)', source)

    def test_generated_maya_script_keeps_channels_local_and_pivots_world_space(self):
        source = MayaBridge().get_scene_snapshot_code(max_vertices_per_object=250000)
        self.assertIn('cmds.getAttr(transform + ".translate")[0]', source)
        self.assertIn('cmds.getAttr(transform + ".rotate")[0]', source)
        self.assertIn('cmds.getAttr(transform + ".scale")[0]', source)
        self.assertIn('cmds.xform(transform, q=True, ws=True, rotatePivot=True)', source)


if __name__ == "__main__":
    unittest.main()
