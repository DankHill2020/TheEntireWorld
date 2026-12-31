"""Closed unit meshes for editable mechanical details. No Blender context required."""

from __future__ import annotations

import math

__all__ = ()

PROFILE_SHAPES = ("turned", "fluted", "collar", "surround", "graduations", "louvers")


def _sweep(contours, *, closed):
    """Join like-oriented contours. A closed sweep has a through hole."""
    n = len(contours[0])
    verts = [v for contour in contours for v in contour]
    faces = []
    for j in range(len(contours) if closed else len(contours) - 1):
        a, b = j * n, (j + 1) * n % len(verts)
        for i in range(n):
            k = (i + 1) % n
            faces.append((a + i, a + k, b + k, b + i))
    if not closed:
        faces.append(tuple(reversed(range(n))))
        faces.append(tuple(range(len(verts) - n, len(verts))))
    return tuple(verts), tuple(faces)


def _lathe(shape):
    # The turning profile starts at the back. Its outside radii define the
    # silhouette, leaving a small recessed face with two concentric shoulders.
    if shape == "collar":
        profile = ((.475, -.5), (.5, -.32), (.5, .14), (.47, .45), (.46, .5),
                   (.43, .5), (.414, .32), (.414, -.5))
    elif shape == "turned":
        profile = ((.46, -.5), (.5, -.42), (.5, .21), (.49, .34), (.46, .45),
                   (.414, .5), (.382, .5), (.37, .463), (.357, .483), (.332, .488))
    else:
        profile = ((.448, -.5), (.484, -.46), (.484, -.39), (.46, -.35),
                   (.5, -.31), (.5, .255), (.464, .29), (.474, .337),
                   (.442, .444), (.42, .5), (.383, .5), (.368, .434),
                   (.353, .434), (.341, .47), (.31, .47))
    segments = 128 if shape == "fluted" else 64
    rings = []
    for radius, z in profile:
        ring = []
        for i in range(segments):
            angle = math.tau * i / segments
            recessed = shape == "fluted" and radius == .5 and i % 2
            r = radius - .028 if recessed else radius
            ring.append((r * math.cos(angle), r * math.sin(angle), z))
        rings.append(ring)
    return _sweep(rings, closed=shape == "collar")


def _surround():
    """A rounded rectangular frame in the XZ plane, open in the middle."""
    contours = []
    for extent, elevation in ((.493, -.5), (.5, -.32), (.5, .18), (.493, .41),
                              (.483, .5), (.463, .5), (.451, .32), (.451, -.5)):
        ring = []
        for corner, (dx, dz) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
            for j in range(9):
                theta = (corner + j / 8) * math.pi / 2
                radius = extent - .419
                ring.append((dx * .419 + radius * math.cos(theta), -elevation,
                             dz * .419 + radius * math.sin(theta)))
        contours.append(ring)
    return _sweep(contours, closed=True)


def _relief(shape):
    """One editable relief with isolated, solid strokes on a flat support."""
    vertices, polygons = [], []

    def stroke(x0, z0, x1, z1):
        outline = ((x0, z0), (x1, z0), (x1, z1), (x0, z1))
        points, quads = _sweep([[(x, y, z) for x, z in outline] for y in (.5, -.5)], closed=False)
        start = len(vertices)
        vertices.extend(points)
        polygons.extend(tuple(start + i for i in face) for face in quads)

    if shape == "graduations":
        for i in range(41):
            x = -.495 + i * .99 / 40
            half_width = .005 if i % 5 == 0 else .0022
            length = .53 if i % 10 == 0 else .32 if i % 5 == 0 else .145
            stroke(x - half_width, .5 - length, x + half_width, .5)
        stroke(-.5, -.16, .5, -.126)
        for i in range(11):
            x = -.495 + i * .099
            stroke(x - .005, -.5, x + .005, -.33)
    elif shape == "louvers":
        for i in range(12):
            z = -.5 + i * .94 / 11
            stroke(-.5, z, -.02, z + .06)
            stroke(.02, z, .5, z + .06)
    else:
        raise ValueError("Unknown relief shape")
    return tuple(vertices), tuple(polygons)


def _profile_mesh(shape):
    if shape in ("fluted", "turned", "collar"):
        return _lathe(shape)
    if shape == "surround":
        return _surround()
    return _relief(shape)
