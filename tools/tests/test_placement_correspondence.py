"""Topology correspondence contracts using synthetic indexed geometry, without Maya."""

import json
import random
import unittest

from maya_tools.Rigging.joint_placement_topology import connectivity_fingerprint
from maya_tools.Rigging.vertex_correspondence import capture_vertex_order, recover_vertex_order


def _tetrahedron(splits=()):
    points = [(0, 0, 0), (1, 0, 0), (0, 2, 0), (0, 0, 3)]
    faces = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)]
    return _subdivide(points, faces, splits)


def _subdivide(points, faces, splits):
    """Split selected triangles at their barycentres without changing the surface."""
    for index in splits:
        face = faces.pop(index)
        center = len(points)
        points.append(tuple(sum(axis) / 3 for axis in zip(*(points[v] for v in face))))
        faces.extend((face[i - 1], vertex, center) for i, vertex in enumerate(face))
    return points, faces


def _stream(faces):
    return [len(face) for face in faces], [v for face in faces for v in face]


class CorrespondenceTests(unittest.TestCase):
    def setUp(self):
        self.points, self.faces = _tetrahedron((0, 1, 2, 4, 7, 10))
        self.counts, self.indices = _stream(self.faces)
        self.signature = connectivity_fingerprint(len(self.points), self.counts, self.indices)
        self.record = capture_vertex_order(self.counts, self.indices, self.points, self.signature)

    def test_record_round_trip_contains_only_index_evidence(self):
        record = json.loads(json.dumps(self.record, allow_nan=False))
        self.assertEqual(set(record), {"schema_version", "signature", "order"})
        self.assertEqual(record["signature"], self.signature)
        self.assertEqual(sorted(record["order"]), list(range(len(self.points))))
        recovered = recover_vertex_order(self.counts, self.indices, self.points, record)
        self.assertEqual(recovered, list(range(len(self.points))))

    def test_atlas_to_live_mapping_survives_vertex_face_and_winding_permutations(self):
        for seed in (0, 3, 178):
            rng = random.Random(seed)
            live_to_atlas = list(range(len(self.points)))
            rng.shuffle(live_to_atlas)
            expected = [live_to_atlas.index(i) for i in range(len(self.points))]
            # A reversal alone cannot catch a solver returning the inverse mapping.
            self.assertNotEqual(expected, live_to_atlas)
            live = [self.points[i] for i in live_to_atlas]
            live = [(3 + x, -4 + 5 * y, 2 * z) for x, y, z in live]
            faces = []
            for face in self.faces:
                start = rng.randrange(len(face))
                faces.append(tuple(expected[v] for v in face[start:] + face[:start]))
            rng.shuffle(faces)
            for reverse in (False, True):
                with self.subTest(seed=seed, reverse=reverse):
                    stream = _stream([face[::-1] if reverse else face for face in faces])
                    self.assertNotEqual(connectivity_fingerprint(len(live), *stream), self.signature)
                    self.assertEqual(recover_vertex_order(*stream, live, self.record), expected)

    def test_mixed_polygon_sizes_and_cyclic_corner_offset(self):
        points, faces = _subdivide(
            [(0, 0, 0), (1, 0, 0), (1, 2, 0), (0, 2, 0), (0.5, 1, 3)],
            [(0, 3, 2, 1), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)],
            (1, 2, 4, 3),
        )
        signature = connectivity_fingerprint(len(points), *_stream(faces))
        record = capture_vertex_order(*_stream(faces), points, signature)
        loops = [face[1:] + face[:1] for face in reversed(faces)]
        self.assertEqual(connectivity_fingerprint(len(points), *_stream(loops)), signature)
        self.assertEqual(recover_vertex_order(*_stream(loops), points, record), list(range(len(points))))

    def test_wrong_connectivity_rejected_even_with_matching_counts_and_surface(self):
        points, faces = _tetrahedron((0, 1, 2, 4, 7, 1))
        counts, indices = _stream(faces)
        self.assertEqual(len(points), len(self.points))
        self.assertEqual(counts, self.counts)
        other_signature = connectivity_fingerprint(len(points), counts, indices)
        self.assertNotEqual(self.signature, other_signature)
        # Confirm the alternate mesh is itself valid and unambiguous.
        capture_vertex_order(counts, indices, points, other_signature)
        with self.assertRaisesRegex(ValueError, "connectivity"):
            capture_vertex_order(counts, indices, points, self.signature)
        self.assertIsNone(recover_vertex_order(counts, indices, points, self.record))

    def test_ambiguous_and_disconnected_meshes_cannot_claim_correspondence(self):
        points, faces = _tetrahedron()
        offset = len(self.points)
        disconnected = self.faces + [tuple(v + offset for v in face) for face in faces]
        for vertices, polygons in ((points, faces), (self.points + points, disconnected),
                                   (self.points + [(1, 2, 3)], self.faces)):
            with self.subTest(vertex_count=len(vertices)):
                counts, indices = _stream(polygons)
                signature = connectivity_fingerprint(len(vertices), counts, indices)
                with self.assertRaisesRegex(ValueError, "unambiguous"):
                    capture_vertex_order(counts, indices, vertices, signature)
                forged = dict(self.record, signature=signature, order=list(range(len(vertices))))
                self.assertIsNone(recover_vertex_order(counts, indices, vertices, forged))

    def test_malformed_geometry_and_local_winding_change_rejected(self):
        a, b, c = self.indices[:3]
        bad = {
            "one reversed triangle": [c, b, a] + self.indices[3:],
            "degenerate triangle": [a, a, c] + self.indices[3:],
            "missing corner": self.indices[:-1],
            "trailing corner": self.indices + [0],
            "negative vertex": [-1] + self.indices[1:],
            "missing vertex": [len(self.points)] + self.indices[1:],
            "duplicate triangle": self.indices[3:6] + self.indices[3:],
        }
        for reason, indices in bad.items():
            with self.subTest(reason=reason):
                self.assertIsNone(recover_vertex_order(self.counts, indices, self.points, self.record))
        for z in (0, float("nan"), float("inf")):
            points = [(x, y, z) for x, y, _ in self.points]
            self.assertIsNone(recover_vertex_order(self.counts, self.indices, points, self.record))

    def test_malformed_order_and_forged_digest_rejected(self):
        order = self.record["order"]
        bad = [
            dict(self.record, schema_version=0),
            dict(self.record, order=order[:-1]),
            dict(self.record, order=[order[1]] + order[1:]),
            dict(self.record, order=[True if i == 1 else i for i in order]),
            dict(self.record, order=[order[1], order[0]] + order[2:]),
            dict(self.record, signature=dict(self.signature, connectivity_sha256="0" * 64)),
        ]
        for record in bad:
            with self.subTest(record=record):
                self.assertIsNone(recover_vertex_order(self.counts, self.indices, self.points, record))
