"""Topology checks for long-lived skin indices and the generated starter OBJ."""

from collections import Counter, defaultdict
import math
import unittest

from tech_connector.game_engine.assets import starter_character_service as starter


def _check_surface(vertices, triangles):
    """Each directed edge is unique and paired, and the shell faces out."""
    counts = Counter()
    neighbors = defaultdict(set)
    signed_volume = 0.
    for triangle in triangles:
        for a, b in zip(triangle, triangle[1:] + triangle[:1]):
            counts[a, b] += 1
            neighbors[a].add(b)
        (a, b, c), (d, e, f), (g, h, i) = (vertices[index] for index in triangle)
        signed_volume += a*(e*i - f*h) - b*(d*i - f*g) + c*(d*h - e*g)
    if any(count != 1 or counts[b, a] != 1 for (a, b), count in counts.items()):
        raise ValueError("Unpaired or inconsistent directed edge.")
    if not signed_volume > 0:
        raise ValueError("Inverted shell.")
    pending, seen = [0], set()
    while pending:
        current = pending.pop()
        if current not in seen:
            seen.add(current)
            pending.extend(neighbors[current] - seen)
    if len(seen) != len(vertices):
        raise ValueError("Disconnected shell.")


class StarterSurfaceTests(unittest.TestCase):
    def test_generated_body_and_serialized_obj_are_one_outward_surface(self):
        mesh = starter.generate_starter_mannequin_geometry()
        _check_surface(mesh.vertices, mesh.triangles)
        self.assertEqual(len(mesh.vertices), len(mesh.influences))
        self.assertTrue(all(abs(math.hypot(*n) - 1) < 1e-6 for n in mesh.normals))
        lines = starter._obj_bytes(mesh, "standard").decode("ascii").splitlines()
        vertices = [tuple(map(float, line.split()[1:])) for line in lines if line.startswith("v ")]
        faces = [tuple(int(value.split("/")[0]) - 1 for value in line.split()[1:])
                 for line in lines if line.startswith("f ")]
        self.assertEqual(tuple(faces), mesh.triangles)
        _check_surface(vertices, faces)
        # Counting only undirected edges misses this realistic corruption.
        with self.assertRaisesRegex(ValueError, "directed edge"):
            _check_surface(vertices, [faces[0][::-1], *faces[1:]])
        with self.assertRaisesRegex(ValueError, "Inverted"):
            _check_surface(vertices, [face[::-1] for face in faces])

    def test_offset_overlapping_capsules_keep_seams_oriented(self):
        vertices, faces = starter._march_implicit_humanoid((
            ((-.25, 1.1, .05), (.12, 1.35, .04), (.084, .17, .085), "a"),
            ((-.09, 1.36, .03), (.22, 1.2, .08), (.12, .10, .09), "b"),
        ))
        _check_surface(vertices, faces)
