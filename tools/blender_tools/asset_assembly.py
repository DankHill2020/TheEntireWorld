"""Build editable assemblies and measure their geometry and shaders in the active scene."""

from __future__ import annotations

import json
import math
import re
import struct
from functools import lru_cache

from blender_tools.asset_profiles import PROFILE_SHAPES, _profile_mesh
from blender_tools.figure_profiles import FIGURE_SHAPES, figure_mesh, is_smooth_figure


_MEMBERS = "tc_assembly_members_v1"
_PRIMITIVES = ("box", "cylinder", "sphere", "cone", "torus")
_SHAPES = _PRIMITIVES + PROFILE_SHAPES + FIGURE_SHAPES
_MATERIAL = {"name", "color", "roughness", "metallic"}
_PART = {"name", "shape", "location", "size", "material"}


def surface_layout_schema():
    """Small, model-facing grammar for details attached to faces of a solid."""
    unit = {"type": "number", "minimum": 0, "maximum": 1}
    positive = {"type": "number", "minimum": 0.0001, "maximum": 10000}
    name = {"type": "string", "pattern": r"^[A-Za-z](?:[A-Za-z0-9 _-]{0,26}[A-Za-z0-9_-])?$"}

    def record(**fields):
        return {"type": "object", "required": list(fields), "properties": fields, "additionalProperties": False}

    def vector(item, n):
        return {"type": "array", "minItems": n, "maxItems": n, "items": item}

    def choice(*values):
        return {"type": "string", "enum": list(values)}

    finish = record(srgb_hex={"type": "string", "pattern": "^#[A-Fa-f0-9]{6}$"},
                    metallic=unit, roughness=unit, bump=unit,
                    emission={"type": "number", "minimum": 0, "maximum": 1000}, rounding=unit)
    detail = record(name=name, on=name, face=choice("front", "back", "left", "right", "top", "bottom"),
                    shape=choice(*_PRIMITIVES), horizontal=choice("left", "center", "right"),
                    vertical=choice("top", "center", "bottom"),
                    span=vector({**unit, "minimum": 0.0001}, 2), depth=positive,
                    count={"type": "integer", "minimum": 1, "maximum": 64},
                    pattern=choice("row", "column"), finish=finish)
    return record(name=name, body_size=vector(positive, 3), body_finish=finish,
                  details={"type": "array", "minItems": 1, "maxItems": 63, "items": detail})


# Face-relative right, up and outward directions in signed, one-based XYZ.
# Cylinders, cones and tori start along Z. Rotate their bases onto the face.
_FACES = {
    "front": (1, 3, -2, [90, 0, 0]), "back": (-1, 3, 2, [90, 0, 180]),
    "left": (-2, 3, -1, [90, 0, -90]), "right": (2, 3, 1, [90, 0, 90]),
    "top": (1, 2, 3, [0, 0, 0]), "bottom": (1, -2, -3, [180, 0, 0]),
}


_IDENTITY = ((1, 0, 0), (0, 1, 0), (0, 0, 1))


def _cross(a, b):
    x, y, z = a
    u, v, w = b
    return (y * w - z * v, z * u - x * w, x * v - y * u)


def _unit(vector):
    length = math.hypot(*vector)
    return tuple(v / length for v in vector)


def _axis(columns, axis):
    vector = columns[abs(axis) - 1]
    return vector if axis > 0 else tuple(-x for x in vector)


def _transform(columns, point):
    return [sum(a * b for a, b in zip(row, point)) for row in zip(*columns)]


def _xyz_angles(columns):
    """Convert orthonormal local axes to Blender's XYZ Euler angles."""
    x, y, z = columns
    horizontal = math.hypot(x[0], x[1])
    pitch = math.atan2(-x[2], horizontal)
    if horizontal < 1e-10:
        roll, yaw = 0.0, math.atan2(-y[0], y[1])
    else:
        roll, yaw = math.atan2(y[2], z[2]), math.atan2(x[1], x[0])
    # The scene stores single-precision radians. Use the same precision
    # that _degrees can recover exactly from a saved Blender transform.
    return [round(math.degrees(v), 4) for v in (roll, pitch, yaw)]


@lru_cache(maxsize=2)
def _support_planes(shape):
    """Outward planes of the actual convex mesh, including its faceted silhouette."""
    vertices, faces = _unit_mesh(shape)
    planes = []
    for face in faces:
        a, b, c = (vertices[i] for i in face[:3])
        ab = tuple(x - y for x, y in zip(b, a))
        ac = tuple(x - y for x, y in zip(c, a))
        normal = _unit(_cross(ab, ac))
        planes.append((normal, sum(x * y for x, y in zip(normal, a))))
    return tuple(planes)


def _visible_planes(shape, size, mesh_axes, axes):
    """Express the support mesh planes in this viewing frame once per array."""
    # The mesh axes are a signed permutation of nominal XYZ, even when
    # the whole frame tilts to follow an earlier curved mount.
    frame = tuple(mesh_axes.index(a) + 1 if a in mesh_axes else -(mesh_axes.index(-a) + 1) for a in axes)
    for local, distance in _support_planes(shape):
        normal = tuple(local[abs(i)-1] * (1 if i > 0 else -1) / size[abs(i)-1] for i in frame)
        if normal[2] > 0:
            yield normal, distance


def _surface_contact(planes, x, y, repeat):
    """Intersect a face-normal ray with a convex support in its local mesh frame.

    Every touching plane bounds the parent. At edges and vertices their average
    also supports the child, so a centered detail stays upright at a pole.
    """
    top, touching = math.inf, []
    for normal, distance in planes:
        height = (distance - normal[0] * x - normal[1] * y) / normal[2]
        if math.isclose(height, top, rel_tol=1e-9, abs_tol=1e-13):
            touching.append(normal)
        elif height < top:
            touching = [normal]
            top = height
    if not touching or top <= 0:
        raise ValueError("The requested mount falls outside the visible support surface.")
    outward = _unit(tuple(sum(axis) for axis in zip(*touching)))
    # Align the long edge perpendicular to the array axis in projection.
    # This keeps neighboring cells from drifting across one another.
    if repeat == 0:
        up = _unit(_cross(outward, (1, 0, 0)))
        right = _cross(up, outward)
    else:
        right = _unit(_cross((0, 1, 0), outward))
        up = _cross(outward, right)
    return top, (right, up, outward)


def _fit_footprint(base, rim, support, cap, row):
    """Fit the whole group inside the usable face before distributing its members."""
    width, height = base[:2]
    spans = [base[i] * ratio for i, ratio in enumerate(row["span"])]
    directions = ({"left": -1, "center": 0, "right": 1}[row["horizontal"]],
                  {"bottom": -1, "center": 0, "top": 1}[row["vertical"]])
    available = [max(length - 2 * rim, 0) for length in (width, height)]
    spans = [min(span, limit) for span, limit in zip(spans, available)]
    # A packing pass can place the group explicitly within this face. The
    # offsets are normalized positions measured from the lower-left corner.
    if "center_uv" in row:
        u, v = row["center_uv"]
        for value in (u, v):
            _number(value, "center_uv", 0, 1)
        desired = [(u - 0.5) * width, (v - 0.5) * height]
    else:
        desired = [direction * (length - span) * 0.45
                   for direction, span, length in zip(directions, spans, base)]
    offsets = [math.copysign(min(abs(offset), (limit - span) / 2), offset)
               for offset, limit, span in zip(desired, available, spans)]
    if cap or support == "sphere":
        # A circumscribed rectangle centered on a disk may protrude at
        # all four corners. Fit against the inscribed polygon, reserving
        # a margin for the second angular dimension of a sphere.
        if cap and row["shape"] == "cylinder" and row["count"] == 1 and not any(offsets):
            return spans, offsets
        radius = math.cos(math.pi / 32) if cap else 0.95
        pos = [2 * abs(delta) / limit for delta, limit in zip(offsets, available)]
        move = radius * 0.9 / max(radius * 0.9, math.hypot(*pos))
        offsets = [value * move for value in offsets]
        # Solve |offset + scale * corner| = radius for the largest
        # admissible rectangle, preserving proportions and pitch.
        pos = [v * move for v in pos]
        corner = [span / limit for span, limit in zip(spans, available)]
        a = sum(x * x for x in corner)
        b = sum(x * y for x, y in zip(corner, pos))
        c = sum(x * x for x in pos) - radius * radius
        scale = min(1.0, -c / (math.sqrt(b * b - a * c) + b))
        spans = [value * scale for value in spans]
    return spans, offsets


def compile_surface_layout(name, body_size, body_finish, details):
    """Convert a schema-checked spatial design to ordinary, inspectable mesh arguments."""
    materials, parts = [], []
    supports = {}

    def add(key, shape, size, center, finish, rotation=None, count=1, step=None):
        channels = (value / 255 for value in bytes.fromhex(finish["srgb_hex"][1:]))
        shader = {k: v for k, v in finish.items()
                  if k not in ("srgb_hex", "rounding") and (k not in ("bump", "emission") or v)}
        shader["color"] = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
        shared = next((m["name"] for m in materials if m == dict(shader, name=m["name"])), None)
        if shared is None:
            materials.append(dict(shader, name=key))
        part = dict(name=key, shape=shape, material=shared or key, size=size, location=center)
        if rotation and any(rotation):
            part["rotation"] = rotation
        bevel = min(size) * 0.45 * finish["rounding"]
        # A sphere already has a smooth curvature. Beveling its facets
        # moves the contact surface away from the tangent calculated here.
        if bevel > 0 and shape != "sphere":
            part["bevel"] = max(0.00001, bevel)
        if count > 1:
            part.update(count=count, step=step)
        parts.append(part)
        return part

    body = add("Body", "box", body_size, [0, 0, body_size[2] / 2], body_finish)
    supports["Body"] = (body, _IDENTITY, (1, 2, 3), 0)
    labels = {row["name"].casefold(): row["name"] for row in details}
    if "body" in labels or len(labels) != len(details):
        raise ValueError("Each feature needs a unique name. Body is reserved for the base.")
    labels["body"] = "Body"
    # These references name only this design's local parts, never scene objects.
    pending = [dict(row, on=labels.get(row["on"].casefold(), row["on"])) for row in details]
    while pending:
        row = next((r for r in pending if r["on"] in supports), None)
        if row is None:
            blocked = ", ".join(f"{item['name']} on {item['on']}" for item in pending)
            raise ValueError(f"Unresolved mount or cycles: {blocked}. Use a single box, cylinder or sphere. "
                             f"Available supports: {sorted(supports)}.")
        pending.remove(row)
        parent, basis, mesh_axes, attached = supports[row["on"]]
        parent_shape = parent["shape"]
        axes = _FACES[row["face"]][:3]
        if axes[2] == -attached:
            raise ValueError(f"{row['name']} is on the hidden mounting face of {row['on']}.")
        lengths = {abs(axis): value for axis, value in zip(mesh_axes, parent["size"])}
        base = [lengths[abs(axis)] for axis in axes]
        cap = parent_shape == "cylinder" and abs(axes[2]) == abs(mesh_axes[2])
        curved = parent_shape == "sphere" or (parent_shape == "cylinder" and not cap)
        if curved and row["shape"] == "torus":
            raise ValueError("A hollow mount needs a flat contact surface or a solid backing.")
        count = row["count"]
        repeat = 0 if row["pattern"] == "row" else 1
        spans, offsets = _fit_footprint(base, parent.get("bevel", 0), parent_shape, cap, row)
        dimensions = [*spans, row["depth"]]
        pitch = spans[repeat] / count
        if count > 1:
            dimensions[repeat] = pitch * 0.72
        face = tuple(_axis(basis, axis) for axis in axes)
        split = curved and count > 1 and (parent_shape == "sphere" or abs(axes[repeat]) != abs(mesh_axes[2]))
        records = count if split else 1
        if len(parts) + records > 128:
            raise ValueError("Curved arrays need one part per orientation. Use at most 128 part records.")
        planes = tuple(_visible_planes(parent_shape, parent["size"], mesh_axes, axes)) if curved else ()
        for index in range(records):
            x, y = offsets
            lateral = (index - (count - 1) / 2) * pitch
            x, y = (x + lateral, y) if repeat == 0 else (x, y + lateral)
            height, oriented = base[2] / 2, face
            if curved:
                height, tangent = _surface_contact(planes, x, y, repeat)
                oriented = tuple(_transform(face, v) for v in tangent)
            anchor = _transform(face, (x, y, height))
            location = [a + delta + normal * row["depth"] / 2
                        for a, delta, normal in zip(parent["location"], anchor, oriented[2])]
            # Carry the tilted local coordinate frame to all descendants.
            columns, aligned_size = [None] * 3, [0.0] * 3
            for axis, vector, length in zip(axes, oriented, dimensions):
                columns[abs(axis)-1] = tuple(v if axis > 0 else -v for v in vector)
                aligned_size[abs(axis)-1] = length
            box = row["shape"] == "box"
            size = aligned_size if box else dimensions
            if not curved and basis == _IDENTITY:
                angles = None if box else list(_FACES[row["face"]][3])
            else:
                angles = _xyz_angles(columns if box else oriented)
            key = row["name"]
            if split and index:
                suffix = f"_{index + 1:02d}"
                key = key[:28-len(suffix)] + suffix
                if key.casefold() in labels:
                    raise ValueError(f"Name {key} conflicts with a curved array member.")
                labels[key.casefold()] = key
            step = [v * pitch for v in face[repeat]]
            part = add(key, row["shape"], size, location, row["finish"], angles, 1 if split else count, step)
            if count == 1 and row["shape"] in ("box", "cylinder", "sphere"):
                supports[key] = part, tuple(columns), (1, 2, 3) if box else axes, axes[2]
    validate_asset(name, materials, parts)
    return {"name": name, "parts": parts, "materials": materials}


def _name(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9 _-]{0,27}", value)
            or value.endswith(" ")):
        raise ValueError("Names must start with a letter and use up to 28 letters, digits, spaces, _ or -.")
    return value


def _number(value, key, low, high):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError(f"{key} must be a finite number between {low} and {high}.")


def _vector(value, key, low, high):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{key} requires an array of three numbers.")
    for item in value:
        _number(item, key, low, high)


def _check_rows(rows, label, required, extra, limit):
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit:
        raise ValueError(f"Supply 1 to {limit} {label} entries.")
    names = set()
    for row in rows:
        if not isinstance(row, dict) or not required <= row.keys() <= required | extra:
            raise ValueError(f"Each {label} requires {sorted(required)} and allows only {sorted(extra)} as extras.")
        name = _name(row["name"])
        if name in names:
            raise ValueError(f"Duplicate {label} name: {name}")
        names.add(name)
    return names


def validate_asset(name: str, materials: list, parts: list) -> None:
    """Check all values and local references without importing Blender or changing a scene."""
    _name(name)
    names = _check_rows(materials, "material", _MATERIAL, {"bump", "emission"}, 64)
    for row in materials:
        _vector(row["color"], "color", 0, 1)
        for key in ("metallic", "roughness"):
            _number(row[key], key, 0, 1)
        for key, high in (("bump", 1), ("emission", 1000)):
            if key in row:
                _number(row[key], key, 0.00001, high)
        if row.get("emission") and not any(row["color"]):
            raise ValueError(f"Material {row['name']} emits no light. Use a non-black emission color or remove emission.")
    _check_rows(parts, "part", _PART, {"rotation", "bevel", "count", "step"}, 128)
    used = set()
    total = 0
    for part in parts:
        if part["shape"] not in _SHAPES:
            raise ValueError(f"Choose a shape from {_SHAPES}.")
        if _name(part["material"]) not in names:
            raise ValueError(f"Unknown material on {part['name']}: {part['material']}")
        used.add(part["material"])
        _vector(part["size"], "size", 0.00001, 10000)
        _vector(part["location"], "location", -10000, 10000)
        if "rotation" in part:
            _vector(part["rotation"], "rotation", -360, 360)
        if "bevel" in part:
            if part["shape"] not in _PRIMITIVES:
                raise ValueError("Profile meshes already define their edge transitions.")
            _number(part["bevel"], "bevel", 0.00001, 5000)
            if 2 * part["bevel"] >= min(part["size"]):
                raise ValueError("Bevel width must be less than half the smallest part dimension.")
        if "count" in part or "step" in part:
            count = part.get("count")
            if type(count) is not int or not 2 <= count <= 64:
                raise ValueError("A repeated part needs count from 2 to 64 and a step vector.")
            _vector(part.get("step"), "step", -10000, 10000)
            if not any(part["step"]):
                raise ValueError("A repeat must advance along at least one axis.")
        total += part.get("count", 1)
    if names != used:
        raise ValueError("Assign every material to at least one part: " + ", ".join(sorted(names - used)))
    if total > 512:
        raise ValueError("An asset may contain up to 512 mesh objects including repeats.")


@lru_cache(maxsize=len(_SHAPES))
def _unit_mesh(shape):
    """Return centered, unit-bounds vertices and outward faces without using context operators."""
    vertices, faces = [], []
    if shape in PROFILE_SHAPES:
        return _profile_mesh(shape)
    if shape in FIGURE_SHAPES:
        return figure_mesh(shape)
    n = 4 if shape == "box" else 32
    circle = [(math.cos(math.tau * i / n), math.sin(math.tau * i / n)) for i in range(n)]
    if shape == "torus":
        for x, y in circle:
            for j in range(12):
                angle = math.tau * j / 12
                radius = 0.375 + 0.125 * math.cos(angle)
                vertices.append((radius * x, radius * y, 0.5 * math.sin(angle)))
        for i in range(n):
            a, b = i * 12, (i + 1) % n * 12
            for j in range(12):
                k = (j + 1) % 12
                faces.append((a + j, b + j, b + k, a + k))
    else:
        if shape == "box":
            circle = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
        if shape == "sphere":
            angles = [math.pi * j / 16 for j in range(-7, 8)]
            rings = [(math.cos(a), math.sin(a)) for a in angles]
        else:
            rings = [(1, -1)] if shape == "cone" else [(1, -1), (1, 1)]
        for radius, z in rings:
            vertices.extend((0.5 * radius * x, 0.5 * radius * y, 0.5 * z) for x, y in circle)
        top = len(vertices) - n
        for base in range(0, top, n):
            for i in range(n):
                a, b = base + i, base + (i + 1) % n
                faces.append((a, b, b + n, a + n))
        if shape == "sphere":
            pole = len(vertices)
            vertices.append((0, 0, -0.5))
            faces.extend(((i + 1) % n, i, pole) for i in range(n))
        else:
            faces.append(tuple(reversed(range(n))))
        if shape in ("cone", "sphere"):
            pole = len(vertices)
            vertices.append((0, 0, 0.5))
            faces.extend((top + i, top + (i + 1) % n, pole) for i in range(n))
        else:
            faces.append(tuple(range(top, top + n)))
    return tuple(vertices), tuple(faces)


_FINISH_GRAPH = "tc_surface_profile_v2"


def _surface_profile(spec):
    """Use generated coordinates so the finish follows each part without a UV unwrap."""
    metal = spec["metallic"] >= .5
    coated = not metal and spec["roughness"] <= .32
    spread = .095 if metal else .045 if coated else .075
    grain = (135., 9., 9.) if metal else (58., 58., 58.)
    controls = {
        "Base Color": (*spec["color"], 1.), "Metallic": spec["metallic"],
        "Anisotropic": .42 if metal else 0., "Coat Weight": .34 if coated else 0.,
        "Coat Roughness": .16, "Alpha": 1.,
    }
    # Each row declares a node, its controlled inputs and its upstream links.
    # Ordering from the output back to the texture allows inspection to follow
    # actual sockets, independent of translated node names or user labels.
    nodes = {
        "Surface": ("BsdfPrincipled", (0, 0), {}, controls,
                    {"Roughness": ("Finish", "Value")}),
        "Finish": ("Math", (-230, 150), dict(operation="ADD", use_clamp=True),
                   {0: spec["roughness"]}, {1: ("Variation", "Result")}),
        "Variation": ("MapRange", (-470, 150), dict(clamp=True, interpolation_type="LINEAR"),
                      {"From Min": .22, "From Max": .78, "To Min": -spread, "To Max": spread},
                      {"Value": ("Grain", "Fac")}),
        "Grain": ("TexNoise", (-720, 100), dict(noise_dimensions="3D"),
                  {"Scale": 1., "Detail": 3., "Roughness": .6, "Distortion": 0.},
                  {"Vector": ("Direction", "Vector")}),
        "Direction": ("VectorMath", (-960, 100), dict(operation="MULTIPLY"),
                      {1: grain}, {0: ("Coordinates", "Generated")}),
        "Coordinates": ("TexCoord", (-1200, 100), {}, {}, {}),
    }
    inputs = nodes["Surface"][-1]
    if "bump" in spec:
        inputs["Normal"] = ("Relief", "Normal")
        nodes["Relief"] = ("Bump", (-230, -100), dict(invert=False),
                           {"Strength": spec["bump"], "Distance": .00055}, {"Height": ("Grain", "Fac")})
    if "emission" in spec:
        controls["Emission Color"] = controls["Base Color"]
        inputs["Emission Strength"] = ("Luminance", "Value")
        nodes.update({
            "Luminance": ("Math", (-230, -410), dict(operation="MULTIPLY", use_clamp=False),
                          {0: spec["emission"]}, {1: ("Falloff", "Result")}),
            "Falloff": ("MapRange", (-470, -410), dict(clamp=True, interpolation_type="LINEAR"),
                        {"From Min": .5, "From Max": .78, "To Min": 1., "To Max": .12},
                        {"Value": ("Radius", "Value")}),
            "Radius": ("VectorMath", (-720, -410), dict(operation="DISTANCE"),
                       {1: (.5, .5, .5)}, {0: ("Coordinates", "Generated")}),
        })
    else:
        controls["Emission Strength"] = 0.
    return nodes


def _set_shader(material, spec):
    material.use_nodes = True
    material.diffuse_color = (*spec["color"], 1.)
    material.metallic = spec["metallic"]
    material.roughness = spec["roughness"]
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (360, 0)
    nodes = {}
    profile = _surface_profile(spec)
    for label, (kind, position, settings, defaults, _) in profile.items():
        node = tree.nodes.new("ShaderNode" + kind)
        nodes[label] = node
        node.label = label
        node.location = position
        for key, setting in settings.items():
            setattr(node, key, setting)
        for key, value in defaults.items():
            node.inputs[key].default_value = value
    for label, (_, _, _, _, sources) in profile.items():
        node = nodes[label]
        for key, (source, port) in sources.items():
            tree.links.new(nodes[source].outputs[port], node.inputs[key])
    tree.links.new(nodes["Surface"].outputs["BSDF"], output.inputs["Surface"])
    material[_FINISH_GRAPH] = True


def _read_surface_profile(tree, shader, key, value):
    """Read the authored controls, then validate the complete connected surface."""
    finish = _linked_node(shader.inputs["Roughness"], "ShaderNodeMath", "Value")
    spec = dict(name=key, color=list(value(shader, "Base Color"))[:3],
                metallic=value(shader, "Metallic"), roughness=value(finish, 0))
    if shader.inputs["Normal"].is_linked:
        bump = _linked_node(shader.inputs["Normal"], "ShaderNodeBump", "Normal")
        spec["bump"] = value(bump, "Strength")
    if shader.inputs["Emission Strength"].is_linked:
        light = _linked_node(shader.inputs["Emission Strength"], "ShaderNodeMath", "Value")
        spec["emission"] = value(light, 0)
    profile = _surface_profile(spec)
    nodes = {"Surface": shader}
    links = 1
    for label, (_, _, settings, defaults, sources) in profile.items():
        node = nodes[label]
        if any(getattr(node, name) != expected for name, expected in settings.items()):
            raise ValueError(f"Changed {label} node configuration on {key}")
        for port, expected in defaults.items():
            actual = value(node, port)
            if isinstance(expected, tuple):
                matches = len(actual) == len(expected) and all(
                    math.isclose(a, b, abs_tol=1e-6) for a, b in zip(actual, expected))
            else:
                matches = math.isclose(actual, expected, abs_tol=1e-6)
            if not matches:
                raise ValueError(f"Unexpected {label}.{port} on {key}")
        for port, (source, socket) in sources.items():
            upstream = _linked_node(node.inputs[port], "ShaderNode" + profile[source][0], socket)
            if nodes.setdefault(source, upstream) != upstream:
                raise ValueError(f"Inconsistent {source} connections on {key}")
            links += 1
    if len(tree.nodes) != len(nodes) + 1 or len(tree.links) != links:
        raise ValueError("Unexpected shader nodes or disconnected links on " + key)
    return {"name": key, "color": [round(x, 5) for x in spec["color"]],
            **{k: round(v, 5) for k, v in spec.items() if k not in ("name", "color")}}


def _members(parts):
    for part in parts:
        count = part.get("count", 1)
        for i in range(count):
            local = part["name"] + (f".{i + 1:03}" if count > 1 else "")
            yield part, i, local


def build_asset(name: str, materials: list, parts: list) -> dict:
    """Create a new assembly without replacing existing data or changing the selection."""
    validate_asset(name, materials, parts)
    import bpy

    scene = bpy.context.scene
    if scene is None or bpy.context.mode != "OBJECT" or scene.library:
        raise ValueError("Use a writable local scene in Object Mode.")
    prefix = name + "."
    objects, meshes, shaders = bpy.data.objects, bpy.data.meshes, bpy.data.materials
    if objects.get(name) or any(shaders.get(prefix + row["name"]) for row in materials):
        raise ValueError("A root or material name already exists. Choose a fresh asset name.")
    for _, _, key in _members(parts):
        if objects.get(prefix + key) or meshes.get(prefix + key):
            raise ValueError("Object or mesh name already exists: " + prefix + key)
    created = []

    def new(collection, key, *args):
        item = collection.new(key, *args)
        created.append((collection, item))
        if item.name != key:
            raise ValueError("Could not reserve exact Blender name: " + key)
        return item

    try:
        root = new(objects, name, None)
        scene.collection.objects.link(root)
        palette = {}
        for row in materials:
            material = new(shaders, prefix + row["name"])
            _set_shader(material, row)
            palette[row["name"]] = material
        order = []
        for part, i, key in _members(parts):
            if i == 0:
                order.append([part["name"], "rotation" in part, []])
            order[-1][2].append(key)
            mesh = new(meshes, prefix + key)
            vertices, faces = _unit_mesh(part["shape"])
            mesh.from_pydata([tuple(a * b for a, b in zip(v, part["size"])) for v in vertices], [], faces)
            smooth = (part["shape"] in ("cone", "sphere", "torus", "cylinder", "turned", "collar")
                      or is_smooth_figure(part["shape"]))
            for poly in mesh.polygons:
                poly.use_smooth = smooth and len(poly.vertices) <= 4
            mesh.materials.append(palette[part["material"]])
            mesh.update()
            obj = new(objects, prefix + key, mesh)
            obj.parent = root
            obj.location = tuple(x + i * d for x, d in zip(part["location"], part.get("step", (0, 0, 0))))
            if "rotation" in part:
                obj.rotation_euler = tuple(map(math.radians, part["rotation"]))
            if "bevel" in part:
                bevel = obj.modifiers.new("Edge rounding", "BEVEL")
                bevel.width = part["bevel"]
                # Broad rolled corners catch studio reflections across the entire arc.
                ratio = part["bevel"] / min(part["size"])
                bevel.segments = 20 if ratio >= .12 else 8 if ratio >= .06 else 3
                bevel.limit_method = "NONE" if part["shape"] in ("sphere", "torus") else "ANGLE"
            scene.collection.objects.link(obj)
        root[_MEMBERS] = json.dumps([list(palette), order])
        bpy.context.view_layer.update()
        return inspect_asset(name)
    except Exception:
        for collection, item in reversed(created):
            collection.remove(item, do_unlink=True)
        raise


def _linked_node(socket, node_type, output_name):
    links = list(socket.links)
    if len(links) != 1:
        raise ValueError("Expected a single connected shader input: " + socket.name)
    link = links[0]
    # Blender may translate or rename a socket label while preserving
    # its lookup alias. Check the actual endpoint used by the writer.
    if (not link.is_valid or link.is_muted or link.from_node.mute or link.from_node.bl_idname != node_type
            or link.from_node.outputs[output_name] != link.from_socket):
        raise ValueError(f"Expected enabled {node_type}.{output_name} link to {socket.name}, "
                         f"found {link.from_node.bl_idname}.{link.from_socket.name}.")
    return link.from_node


def _read_shader(mat, key):
    if not mat or not mat.use_nodes or not mat.node_tree or mat.library:
        raise ValueError("Missing local node material: " + key)
    tree = mat.node_tree
    output = tree.get_output_node("ALL")
    if not output or output.mute or not output.is_active_output:
        raise ValueError("No active material output on " + key)
    shader = _linked_node(output.inputs["Surface"], "ShaderNodeBsdfPrincipled", "BSDF")

    def value(node, label):
        socket = node.inputs[label]
        if socket.is_linked:
            raise ValueError(f"Expected an unlinked parameter on {key}: {label}")
        return socket.default_value

    if mat.get(_FINISH_GRAPH):
        return _read_surface_profile(tree, shader, key, value)

    color = list(value(shader, "Base Color"))
    result = {"name": key, "color": [round(v, 5) for v in color[:3]],
              "metallic": round(value(shader, "Metallic"), 5),
              "roughness": round(value(shader, "Roughness"), 5)}
    strength = value(shader, "Emission Strength")
    if strength:
        if list(value(shader, "Emission Color")) != color:
            raise ValueError("Emission color differs from the base color on " + key)
        result["emission"] = round(strength, 5)
    if shader.inputs["Normal"].is_linked:
        bump = _linked_node(shader.inputs["Normal"], "ShaderNodeBump", "Normal")
        noise = _linked_node(bump.inputs["Height"], "ShaderNodeTexNoise", "Fac")
        if (value(bump, "Distance") <= 0 or value(noise, "Scale") != 28
                or value(noise, "Detail") != 4 or bump.invert):
            raise ValueError("Unexpected procedural bump settings on " + key)
        result["bump"] = round(value(bump, "Strength"), 5)
    if len(tree.nodes) != (4 if "bump" in result else 2) or len(tree.links) != len(tree.nodes) - 1:
        raise ValueError("Unexpected shader nodes or disconnected links on " + key)
    return result


def _read_geometry(mesh):
    for shape in _SHAPES:
        unit, faces = _unit_mesh(shape)
        if len(mesh.vertices) == len(unit) and len(mesh.polygons) == len(faces):
            break
    else:
        raise ValueError("Unrecognized part topology: " + mesh.name)
    coords = [tuple(v.co) for v in mesh.vertices]
    size = [max(axis) - min(axis) for axis in zip(*coords)]
    if (any(tuple(p.vertices) != f for p, f in zip(mesh.polygons, faces))
            or any(not math.isclose(x, scale * expected, abs_tol=1e-9, rel_tol=1e-6)
                   for v, ref in zip(coords, unit) for x, scale, expected in zip(v, size, ref))):
        raise ValueError("Part mesh no longer matches its measured shape: " + mesh.name)
    if shape in FIGURE_SHAPES and any(
            bool(p.use_smooth) != (is_smooth_figure(shape) and len(p.vertices) <= 4)
            for p in mesh.polygons):
        raise ValueError("The figure shading changed on " + mesh.name)
    return shape, [round(n, 5) for n in size]


def _degrees(radians):
    """Recover the shortest degree value encoding the measured single-precision angle."""
    degrees = math.degrees(radians)
    for precision in range(5):
        candidate = round(degrees, precision)
        if struct.pack("f", math.radians(candidate)) == struct.pack("f", radians):
            return candidate
    return round(degrees, 5)


def _read_part(obj, root, key, include_rotation, palette):
    if (not obj or obj.type != "MESH" or obj.mode != "OBJECT" or obj.parent != root
            or obj.constraints or obj.hide_viewport or obj.hide_render or obj.data.shape_keys
            or obj.rotation_mode != "XYZ" or tuple(obj.scale) != (1.0, 1.0, 1.0)
            or not obj.matrix_parent_inverse.is_identity):
        raise ValueError("Missing or altered assembly part: " + key)
    mesh = obj.data
    if (len(obj.material_slots) != 1 or obj.material_slots[0].link != "DATA"
            or mesh.materials[0] not in palette or any(p.material_index for p in mesh.polygons)):
        raise ValueError("Invalid material assignment on " + obj.name)
    shape, size = _read_geometry(mesh)
    result = {"name": key, "shape": shape, "size": size, "material": palette[mesh.materials[0]]}
    if include_rotation or any(obj.rotation_euler):
        result["rotation"] = [_degrees(v) for v in obj.rotation_euler]
    if obj.modifiers:
        bevel = obj.modifiers[0]
        if (len(obj.modifiers) != 1 or bevel.type != "BEVEL" or not bevel.show_viewport
                or not bevel.show_render or bevel.segments not in (3, 8, 20)):
            raise ValueError("Unexpected or disabled bevel on " + obj.name)
        result["bevel"] = round(bevel.width, 5)
    return result


def inspect_asset(name: str) -> dict:
    """Read actual local parts, their connected shaders and evaluated world bounds."""
    _name(name)
    import bpy
    from mathutils import Matrix, Vector

    scene = bpy.context.scene
    root = scene.objects.get(name)
    if not root or root.type != "EMPTY" or _MEMBERS not in root:
        raise ValueError("Assembly root does not exist in this scene: " + name)
    if root.parent or root.constraints or not root.matrix_world.is_identity or root.hide_render or root.hide_viewport:
        raise ValueError("The assembly root was transformed, hidden or reparented.")
    material_keys, order = json.loads(root[_MEMBERS])
    prefix = name + "."
    palette, materials = {}, []
    for key in material_keys:
        mat = bpy.data.materials.get(prefix + key)
        materials.append(_read_shader(mat, key))
        palette[mat] = key
    objects = {obj.name: obj for obj in root.children}
    if set(objects) != {prefix + local for _, _, aliases in order for local in aliases}:
        raise ValueError("Assembly membership changed: " + name)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    vertices = polygons = 0
    parts, corners = [], []
    for key, include_rotation, aliases in order:
        part, locations = None, []
        for local in aliases:
            obj = scene.objects.get(prefix + local)
            actual = _read_part(obj, root, key, include_rotation, palette)
            if part is not None and actual != part:
                raise ValueError("Repeated parts no longer match: " + key)
            part = actual
            locations.append(list(obj.location))
            evaluated = obj.evaluated_get(depsgraph)
            # Delta transforms and dependency-graph effects can leave the editable
            # location and Euler channels intact while moving the visible mesh.
            expected = Matrix.Translation(obj.location) @ obj.rotation_euler.to_matrix().to_4x4()
            if any(not math.isclose(a, b, abs_tol=1e-5, rel_tol=1e-7)
                   for row, ref in zip(evaluated.matrix_world, expected) for a, b in zip(row, ref)):
                raise ValueError("Evaluated transform differs from the editable channels on " + local)
            mesh = evaluated.data
            if not mesh.vertices or not mesh.polygons or ("bevel" in actual and len(mesh.polygons) <= len(obj.data.polygons)):
                raise ValueError("Missing evaluated geometry or ineffective bevel on " + local)
            vertices += len(mesh.vertices)
            polygons += len(mesh.polygons)
            corners.extend(evaluated.matrix_world @ Vector(c) for c in evaluated.bound_box)
        if part is None:
            raise ValueError("Missing part: " + key)
        part["location"] = [round(n, 5) for n in locations[0]]
        if len(locations) > 1:
            step = [(b - a) / (len(locations) - 1) for a, b in zip(locations[0], locations[-1])]
            if any(not math.isclose(x, a + i * delta, abs_tol=1e-5, rel_tol=1e-6)
                   for i, loc in enumerate(locations) for x, a, delta in zip(loc, locations[0], step)):
                raise ValueError("Uneven part spacing: " + key)
            part.update(count=len(locations), step=[round(n, 5) for n in step])
        parts.append(part)
    validate_asset(name, materials, parts)
    bounds = [[fn(axis) for axis in zip(*corners)] for fn in (min, max)]
    if not all(math.isfinite(v) for corner in bounds for v in corner):
        raise ValueError("Nonfinite evaluated bounds.")
    return {"ok": True, "name": root.name, "materials": materials, "parts": parts,
            "part_count": len(parts), "material_count": len(materials), "object_count": len(objects),
            "has_geometry": vertices > 0 and polygons > 0, "vertices": vertices, "polygons": polygons,
            "world_bounds": bounds}
