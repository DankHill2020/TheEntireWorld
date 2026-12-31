"""Sample the rig's facial ribbons once, without adding surfaces to the scene.

A driver moves its own mapped pivot exactly. The other pivots follow the
translation field at their original follicle parameters, preserving edits
made with the individual handles between drags.
"""
import json
from pathlib import Path

import maya.api.OpenMaya as om

from maya_tools.Rigging import rig_surfaces


# Driver order on the production eyelid loop, independent of skin influence order.
_LID_DRIVERS = {
    0: "inner_eyelid", 3: "upper_inner_eyelid", 6: "upper_eyelid",
    9: "upper_outer_eyelid", 12: "outer_eyelid", 15: "lower_outer_eyelid",
    18: "lower_eyelid", 20: "lower_inner_eyelid",
}
_LIP_DRIVERS = (0, 2, 5, 8, 10, 12, 15, 18)


def _ribbon(rows):
    """Equivalent to the cubic loft in create_surface_from_joints_original."""
    count = len(rows)
    end = count - 3
    knots = [0, 0] + list(range(end + 1)) + [end, end]
    cvs = [om.MPoint(*row[u]) for u in range(4) for row in rows]
    surface = om.MFnNurbsSurface()
    data = om.MFnNurbsSurfaceData().create()
    surface.create(cvs, [0, 0, 0, 1, 1, 1], knots, 3, 3,
                   surface.kOpen, surface.kOpen, False, data)
    return surface, data  # Keep the owning data alive while sampling.


def _sample(chain, points, grid, closed):
    """Evaluate the CV influence field at each mapped pivot on the rest loft."""
    if not all(key in points for key in chain):
        # Sparse arcs must retain the original row numbers, including gaps.
        return {k: grid[i][0] for i, k in enumerate(chain) if k in points}

    path = [om.MVector(points[k]) for k in chain]
    width = om.MVector(0, 1, 0)
    if closed:
        path.append(path[0])
    else:
        tangent = (path[-1] - path[0]).normal()
        width -= tangent * (width * tangent)
        if width.length() < 1e-6:
            width = om.MVector(0, 0, 1)
        width.normalize()
    rows = [[tuple(p + width * (0.1 * u / 3.0)) for u in range(4)] for p in path]
    ribbon, owner = _ribbon(rows)
    uv = {key: ribbon.closestPoint(om.MPoint(path[i]))[1:] for i, key in enumerate(chain)}
    result = {key: [] for key in chain}
    # A NURBS surface is linear in its CV positions. Sample three scalar
    # weight fields per pass using X, Y and Z as independent channels.
    count = len(grid[0][0])
    for first in range(0, count, 3):
        padding = (0.,) * max(0, first + 3 - count)
        values = [[tuple(cell[first:first + 3]) + padding for cell in row] for row in grid]
        field, field_owner = _ribbon(values)
        for key, params in uv.items():
            result[key].extend(tuple(field.getPointAtParam(*params))[:min(3, count - first)])
    return result


def _profile(section, chain, points, profile):
    """Combine the studio skin profile with the full rig's secondary pad follows."""
    role = rig_surfaces._face_surface_weight_role
    if section == "eyelid":
        drivers = {label: chain[i] for i, label in _LID_DRIVERS.items()}
        blends = {
            "upper_inner_eyelid": ("inner_eyelid", "upper_eyelid", .45),
            "upper_outer_eyelid": ("outer_eyelid", "upper_eyelid", .35),
            "lower_inner_eyelid": ("inner_eyelid", "lower_eyelid", .5),
            "lower_outer_eyelid": ("outer_eyelid", "lower_eyelid", .5),
        }
    else:
        drivers = {role(chain[i], section): chain[i] for i in _LIP_DRIVERS}
        blends = {prefix + part: (prefix + "lip_corner", "c_" + part, corner)
                  for prefix in ("l_", "r_")
                  for part, corner in (("upper_lip", .1), ("lower_lip", .3))}
    order = [role(name, section) for name in profile["influences"]]
    grid = profile["weights_v_u"]
    if (len(grid) != len(chain) + 1 or set(order) != set(drivers)
            or any(len(row) != 4 or any(len(cell) != len(order) for cell in row) for row in grid)):
        raise ValueError("Face surface profile does not match " + section)
    sampled = _sample(chain, points, grid, True)
    follows = {}
    for label, source in drivers.items():
        if source not in points:
            continue
        channels = {label: 1.0}
        for child, (a, b, weight) in blends.items():
            if label in (a, b):
                channels[child] = weight if label == a else 1.0 - weight
        weights = {}
        for target, values in sampled.items():
            if source == target:
                continue
            # A unilateral mouth edit stops at the centers.
            if section == "mouth" and not source.startswith("c_") and target[:2] != source[:2]:
                continue
            value = sum(channels.get(name, 0.0) * w for name, w in zip(order, values))
            if value > 1e-6:
                weights[target] = min(value, 1.0)
        if weights:
            follows[source] = weights
    return follows


def _brow(chain, points):
    """Sample an open strip with one influence per brow station."""
    if len(chain) < 4:
        return {}
    grid = [[[float(i == j) for j in range(len(chain))]] * 4 for i in range(len(chain))]
    sampled = _sample(chain, points, grid, False)
    result = {}
    for i, source in enumerate(chain):
        if source not in sampled:
            continue
        peak = sampled[source][i]
        if peak < 1e-6:
            continue
        weights = {k: min(v[i] / peak, 1.0) for k, v in sampled.items()
                   if k != source and v[i] > 1e-6}
        if weights:
            result[source] = weights
    return result


def face_weights(defaults, points):
    """Return driver-to-follower weights for surface and whole-section controls."""
    surface, main = {}, {}
    sections = [("mouth", "mouth", defaults["LipChain"]["joints"])]
    for label, prefix in (("Left", "l_"), ("Right", "r_")):
        brow = defaults[label + "Brow"]["joints"]
        if any(key in points for key in brow):
            surface.update(_brow(brow, points))
            center = brow[len(brow) // 2]
            if center in points:
                main[center] = {k: w for k, w in zip(brow, (1., 1., 1., 2/3, 1/3))
                                if k in points and k != center}
            end = prefix + "brow_end"
            if end in points:
                for group in (surface, main):
                    for key in brow:
                        if key in group:
                            weight = 1.0 if key == brow[-1] else group[key].get(brow[-1])
                            if weight:
                                group[key][end] = weight
        sections.append(("eyelid", prefix + "eyelid", defaults[label + "Eyelid"]["joints"]))
    profiles = None
    for region, name, chain in sections:
        if not any(key in points for key in chain):
            continue
        if profiles is None:
            path = Path(rig_surfaces.__file__).with_name("face_surface_weight_templates.json")
            profiles = json.loads(path.read_text(encoding="utf-8"))["regions"]
        surface.update(_profile(region, chain, points, profiles[region][name]))
        if region == "mouth":
            center = defaults["LowerLipCenter"]["joint"]
            if center in points:
                main[center] = {k: 1.0 for k in chain if k != center and k in points}
    return surface, {key: weights for key, weights in main.items() if weights}
