"""Editable, closed profiles for organic assemblies, facing -Y with Z up."""
from __future__ import annotations

import math

from blender_tools.asset_profiles import _sweep

__all__ = ("FIGURE_SHAPES", "figure_mesh", "is_smooth_figure", "figure_parents")

# Each profile holds (smooth sides, faceted sides, cross-section exponent, sections).
# Sections are (height, half-width, half-depth, depth offset), from sole to crown.
# Keep (side count, section count) distinct so geometry can be recognized without tags.
_PROFILES = {
    "head": (32, 12, .88, (
        (-.50, .00, .00, 0), (-.49, .19, .17, 0), (-.41, .34, .30, 0),
        (-.26, .46, .42, 0), (-.12, .51, .48, 0), (.03, .50, .51, 0),
        (.19, .475, .47, 0), (.33, .40, .39, 0), (.43, .29, .28, 0),
        (.50, .14, .14, 0), (.505, 0, 0, 0))),
    "tunic": (28, 12, .81, (
        (-.500, 0, 0, 0), (-.497, .43, .43, 0), (-.476, .50, .50, 0),
        (-.41, .50, .50, 0), (-.37, .48, .48, 0), (-.17, .395, .417, 0),
        (-.01, .35, .375, 0), (.14, .39, .446, 0), (.25, .48, .465, 0),
        (.34, .47, .412, 0), (.425, .355, .335, 0), (.488, .18, .22, 0),
        (.50, 0, 0, 0))),
    "limb": (20, 8, 1., (
        (-.50, 0, 0, 0), (-.47, .26, .26, 0), (-.39, .39, .39, 0),
        (-.23, .40, .40, 0), (.15, .49, .49, 0), (.31, .51, .51, 0),
        (.44, .37, .37, 0), (.495, .17, .17, 0), (.50, 0, 0, 0))),
    "paw": (24, 12, .74, (
        (-.50, 0, 0, 0), (-.497, .36, .41, 0), (-.462, .46, .48, 0),
        (-.33, .50, .50, 0), (-.15, .50, .50, 0), (.015, .465, .45, .034),
        (.13, .416, .345, .109), (.31, .365, .285, .145),
        (.47, .23, .185, .147), (.50, 0, 0, .15))),
    "ear": (24, 8, 1., (
        (-.50, 0, 0, .04), (-.46, .30, .33, .01), (-.34, .475, .475, 0),
        (-.19, .52, .52, 0), (.02, .445, .437, .01), (.30, .234, .242, .04),
        (.485, .079, .10, .08), (.50, 0, 0, .09))),
    "horn": (20, 8, 1., (
        (-.50, 0, 0, -.20), (-.472, .46, .28, -.20), (-.396, .52, .30, -.20),
        (-.155, .406, .257, -.18), (.112, .264, .177, -.06),
        (.338, .14, .10, .17), (.50, 0, 0, .50))),
    "plume": (28, 8, 1., (
        (-.5, 0, 0, -.36), (-.44, .14, .126, -.36), (-.318, .23, .175, -.305),
        (-.18, .37, .256, -.154), (-.03, .466, .29, .044), (.106, .52, .30, .18),
        (.26, .47, .274, .23), (.386, .34, .174, .19), (.474, .13, .067, .22),
        (.50, 0, 0, .28))),
    "tuft": (20, 8, .96, (
        (-.50, 0, 0, .05), (-.46, .295, .251, .075), (-.29, .50, .403, .093),
        (-.09, .52, .425, .08), (.065, .438, .35, .027), (.224, .295, .22, -.12),
        (.335, .17, .155, -.31), (.426, .08, .07, -.43), (.473, .039, .033, -.454),
        (.50, .014, .009, -.46), (.505, 0, 0, -.465))),
    "oval": (28, 12, 1., (
        (-.50, 0, 0, 0), (-.46, .22, .22, 0), (-.34, .38, .38, 0),
        (-.18, .478, .478, 0), (0, .515, .515, 0), (.18, .478, .478, 0),
        (.34, .38, .38, 0), (.46, .22, .22, 0), (.50, 0, 0, 0))),
}
FIGURE_SHAPES = tuple(_PROFILES) + tuple("facet_" + name for name in _PROFILES)


def is_smooth_figure(shape: str) -> bool:
    """Return whether a shape uses continuous shading across its faces."""
    return shape in _PROFILES


def _round_sections(sections):
    """Round the profile with two passes of corner cutting, preserving its endpoints."""
    for _ in range(2):
        rounded = [sections[0]]
        for first, second in zip(sections, sections[1:]):
            for weight in (.25, .75):
                rounded.append(tuple(a + weight * (b - a) for a, b in zip(first, second)))
        rounded.append(sections[-1])
        sections = rounded
    return sections


def _center_and_fit(vertices):
    bounds = [(min(axis), max(axis)) for axis in zip(*vertices)]
    return tuple(tuple((x - low) / (high - low) - .5 for x, (low, high) in zip(v, bounds))
                 for v in vertices)


def figure_mesh(shape: str) -> tuple:
    """Build outward faces with single pole vertices and exact unit bounds."""
    if shape not in FIGURE_SHAPES:
        raise ValueError("Unknown figure profile")
    key = shape.removeprefix("facet_")
    smooth_sides, coarse_sides, power, sections = _PROFILES[key]
    sides = coarse_sides
    if is_smooth_figure(shape):
        sides = smooth_sides
        sections = _round_sections(sections)

    outline = []
    for i in range(sides):
        angle = math.tau * i / sides
        x, y = (math.copysign(abs(v) ** power, v) for v in (math.cos(angle), math.sin(angle)))
        if key == "ear" and y < 0:
            # A shallow bowl inside the rim on the front side.
            y += .64 * y ** 6
        outline.append((x, y))
    contours = [[(width * x, shift + depth * y, z) for x, y in outline]
                for z, width, depth, shift in sections[1:-1]]
    rings, closed = _sweep(contours, closed=False)
    # Replace flat caps with triangle fans so rounds and tips have clean normals.
    bottom, top = len(rings), len(rings) + 1
    poles = tuple((0., row[3], row[0]) for row in (sections[0], sections[-1]))
    last = len(rings) - sides
    faces = list(closed[:-2])
    for index in range(sides):
        following = (index + 1) % sides
        faces.append((following, index, bottom))
        faces.append((last + index, last + following, top))
    return _center_and_fit(rings + poles), tuple(faces)


def figure_parents(part_names):
    """Return a rigid hierarchy only for a complete native figure signature.

    Mesh size and contact distance are unreliable when a hat or a tail
    overlaps several unrelated links. Unknown assemblies retain their own
    parent selection, even if a few of their labels match these profiles.
    """
    from blender_tools.biped_form import biped_parents
    from blender_tools.creature_form import creature_parents

    labels = list(part_names)
    names = set(labels)
    if len(names) != len(labels) or not {"Body", "Head"} <= names:
        return {}
    links = {"Body": "", "Head": "Body"}
    for part in ("Tail", "Scarf"):
        if part in names:
            links[part] = "Body"
    for suffix in ("_L", "_R"):
        links["Eye" + suffix] = "Head"
        links["Iris" + suffix] = "Eye" + suffix
        links["Pupil" + suffix] = "Iris" + suffix
        links["Brow" + suffix] = "Head"
        for part in ("Ear", "Horn"):
            if part + "_L" in names:
                links[part + suffix] = "Head"
    links.update(creature_parents(names) if "Bib" in names else biped_parents(names))
    return links if links.keys() == names else {}
