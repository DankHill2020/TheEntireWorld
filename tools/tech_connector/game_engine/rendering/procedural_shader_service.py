"""Portable procedural shader graphs, presets, validation, and preview baking."""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile
from uuid import uuid4
from typing import Any

import numpy as np

from .procedural_texture_patterns import ELEMENT_PATTERNS, PATTERNS, _hash2, _value_noise, surface_pattern
from .surface_authoring import ANIMATED_FAMILIES, ELEMENT_CONTROLS, SURFACE_CONTROLS, TRANSMISSIVE_FAMILIES


PROCEDURAL_SHADER_SCHEMA = "tech_connector.procedural_shader_graph.v1"


@dataclass(frozen=True)
class ShaderNodeSpec:
    key: str
    category: str
    output_type: str
    inputs: tuple[str, ...]
    cost: int
    description: str
    portable: bool = True


NODE_SPECS = {
    item.key: item for item in (
        ShaderNodeSpec("uv", "Coordinates", "vector2", (), 0, "Mesh UV coordinates."),
        ShaderNodeSpec("position", "Coordinates", "vector3", (), 0, "Object or world position."),
        ShaderNodeSpec("time", "Animation", "float", (), 0, "Timeline time in seconds."),
        ShaderNodeSpec("constant", "Input", "dynamic", (), 0, "Scalar, vector, or color constant."),
        ShaderNodeSpec("transform2d", "Coordinates", "vector2", ("coordinate",), 4, "Scale, rotate, and offset 2D coordinates."),
        ShaderNodeSpec("panner", "Coordinates", "vector2", ("coordinate", "time"), 2, "Animate coordinates at a controlled speed."),
        ShaderNodeSpec("linear_gradient", "Gradient", "float", ("coordinate",), 2, "Linear U/V or arbitrary-axis gradient."),
        ShaderNodeSpec("radial_gradient", "Gradient", "float", ("coordinate",), 6, "Radial gradient with controllable center and falloff."),
        ShaderNodeSpec("angular_gradient", "Gradient", "float", ("coordinate",), 7, "Polar angle normalized to zero through one."),
        ShaderNodeSpec("ramp", "Gradient", "color4", ("value",), 8, "Artist-authored float or color ramp."),
        ShaderNodeSpec("checker", "Pattern", "float", ("coordinate",), 5, "Tileable checker pattern."),
        ShaderNodeSpec("brick", "Pattern", "float", ("coordinate",), 9, "Offset brick bond with controllable mortar."),
        ShaderNodeSpec("dots", "Pattern", "float", ("coordinate",), 7, "Repeating circular dot field."),
        ShaderNodeSpec("hexagons", "Pattern", "float", ("coordinate",), 11, "Repeating hexagonal cell field."),
        ShaderNodeSpec("wave", "Pattern", "float", ("coordinate", "time"), 6, "Sine, saw, triangle, or rings."),
        ShaderNodeSpec("value_noise", "Noise", "float", ("coordinate",), 24, "Deterministic tile-friendly value noise."),
        ShaderNodeSpec("gradient_noise", "Noise", "float", ("coordinate",), 38, "Smooth Perlin-style gradient noise."),
        ShaderNodeSpec("voronoi", "Noise", "float", ("coordinate",), 48, "Worley/Voronoi nearest-cell distance."),
        ShaderNodeSpec("fbm", "Fractal", "float", ("coordinate",), 35, "Fractional Brownian motion with bounded octaves."),
        ShaderNodeSpec("turbulence", "Fractal", "float", ("coordinate",), 38, "Absolute-value multi-octave turbulence."),
        ShaderNodeSpec("ridged", "Fractal", "float", ("coordinate",), 42, "Ridged multifractal noise."),
        ShaderNodeSpec("add", "Math", "dynamic", ("a", "b"), 1, "Add values."),
        ShaderNodeSpec("subtract", "Math", "dynamic", ("a", "b"), 1, "Subtract values."),
        ShaderNodeSpec("multiply", "Math", "dynamic", ("a", "b"), 1, "Multiply values."),
        ShaderNodeSpec("power", "Math", "dynamic", ("value", "exponent"), 3, "Raise a value to a power."),
        ShaderNodeSpec("clamp", "Math", "dynamic", ("value",), 2, "Clamp to an authored range."),
        ShaderNodeSpec("smoothstep", "Mask", "float", ("value",), 3, "Create an antialiased threshold mask."),
        ShaderNodeSpec("remap", "Math", "dynamic", ("value",), 4, "Remap one numeric range to another."),
        ShaderNodeSpec("invert", "Math", "dynamic", ("value",), 1, "One minus the input."),
        ShaderNodeSpec("mix", "Layer", "dynamic", ("a", "b", "factor"), 3, "Blend two values with a mask."),
        ShaderNodeSpec("overlay", "Layer", "dynamic", ("a", "b"), 6, "Overlay compositing blend mode."),
        ShaderNodeSpec("hsv_adjust", "Color", "color4", ("color",), 12, "Adjust hue, saturation, and value."),
        ShaderNodeSpec("fresnel", "Surface", "float", (), 5, "View-angle edge mask."),
        ShaderNodeSpec("normal_from_height", "Surface", "vector3", ("height",), 10, "Derive a tangent-space normal from height."),
        ShaderNodeSpec("height_mask", "Layer", "float", ("a", "b", "factor"), 3, "Favor raised detail along a masked transition."),
        ShaderNodeSpec("normal_mix", "Layer", "vector3", ("a", "b", "factor"), 5, "Blend encoded normals and normalize."),
        ShaderNodeSpec("color_mix", "Layer", "color4", ("a", "b", "factor", "alpha"), 9, "Blend sRGB colors in linear light."),
        ShaderNodeSpec("layer_mask", "Layer", "float", ("coordinate",), 32, "Evaluate a material mask and its UV field snapshot.", False),
        ShaderNodeSpec("over_weight", "Layer", "float", ("factor", "alpha"), 2, "Upper layer contribution to a straight-alpha pixel."),
        ShaderNodeSpec("linear_to_srgb", "Color", "color4", ("color", "alpha"), 4, "Encode linear RGB with optional straight alpha."),
        ShaderNodeSpec("distort_uv", "Coordinates", "vector2", ("coordinate", "x", "y"), 3, "Offset UV by two centered masks."),
        ShaderNodeSpec("channel", "Math", "float", ("value",), 1, "Extract one component of a linked vector."),
        *(ShaderNodeSpec(key, "Surface", "float", ("coordinate",), cost, description, False)
          for key, (cost, description) in PATTERNS.items()),
        *(ShaderNodeSpec(key, "Surface", "float", ("coordinate", "time") if key in ANIMATED_FAMILIES
                          else ("coordinate",), cost, description, False)
          for key, (cost, description) in ELEMENT_PATTERNS.items()),
        ShaderNodeSpec("triplanar", "Projection", "color4", ("position", "normal"), 30, "Blend three axis projections without authored UVs."),
    )
}


_CHANNEL_WIDTHS = {
    "base_color": (1, 3, 4), "emissive": (1, 3, 4), "emission": (1, 3, 4),
    "subsurface_color": (1, 3, 4), "normal": (3,),
    "metalness": (1,), "roughness": (1,), "height": (1,), "ambient_occlusion": (1,),
    "mask": (1,), "opacity": (1,),
}
_COLOR_SLOTS = frozenset({"base_color", "emission", "emissive", "subsurface_color"})
_WIDTH_NAMES = {1: "float", 2: "vector2", 3: "vector3", 4: "color4"}
_SOCKET_WIDTHS = {
    "coordinate": (2,), "time": (1,), "alpha": (1,), "factor": (1,), "height": (1,), "x": (1,), "y": (1,),
    "color": (3, 4), "position": (3,), "normal": (3,),
}
_QT_OUTPUTS = {"base_color", "roughness", "metalness", "emission", "emissive", "opacity"}


def _socket_types(spec):
    inputs = {}
    for name in spec.inputs:
        allowed = _SOCKET_WIDTHS.get(name, (1, 2, 3, 4))
        if name == "value" and spec.key in {"ramp", "smoothstep"}:
            allowed = (1,)
        if name in {"a", "b"}:
            allowed = {"height_mask": (1,), "normal_mix": (3,), "color_mix": (1, 3, 4)}.get(spec.key, allowed)
        inputs[name] = allowed
    return inputs


def _literal_width(value):
    components = value if isinstance(value, (list, tuple)) else [value]
    if (not 1 <= len(components) <= 4 or
            not all(isinstance(x, (int, float)) and math.isfinite(x) for x in components)):
        raise ValueError("use a finite number, a numeric vector of 2–4 components or a node link")
    if isinstance(value, (list, tuple)) and len(value) == 1:
        raise ValueError("a scalar must be a number, not a single-item list")
    return len(components)


def _check_parameters(kind, params):
    if kind == "layer_mask":
        from .material_layers import validate_mask

        if params.keys() - {"parameters", "functions", "mask", "state", "weight", "animation"}:
            raise ValueError("Expected mask, functions, parameters, weight, animation or state.")
        validate_mask(params)
    if kind in ELEMENT_PATTERNS:
        allowed = {"scale", "seed"}
        if kind != "water":
            allowed.add("width")
        if kind in ANIMATED_FAMILIES:
            allowed.update(("speed", "phase"))
        unknown = params.keys() - allowed
        if unknown:
            raise ValueError(f"unknown {kind} parameter(s) {sorted(unknown)}")
        for key, value in params.items():
            _, low, high, *_ = (ELEMENT_CONTROLS if key in ELEMENT_CONTROLS else SURFACE_CONTROLS)[key]
            if type(value) not in (int, float) or not low <= value <= high:
                raise ValueError(f"{key} must be in [{low}, {high}]")
    if kind in PATTERNS:
        traits = {"weave": {"thread_width"}, "weft": {"thread_width"}, "weave_gap": {"thread_width"}, "carpet": {"pile", "compression"},
                  "freckles": {"density"}, "patina": {"wear"}}
        names = traits.get(kind, set())
        unknown = set(params) - names - {"scale", "seed"}
        if unknown:
            raise ValueError(f"unknown {kind} parameter(s) {sorted(unknown)}")
        if not .1 <= float(params.get("scale", 32.)) <= 4096:
            raise ValueError("scale must be in [0.1, 4096]")
        if not 0 <= int(params.get("seed", 0)) <= 2**31-1 or int(params.get("seed", 0)) != params.get("seed", 0):
            raise ValueError("seed must be a nonnegative 31-bit integer")
        for name in names.intersection(params):
            if not 0 <= float(params[name]) <= 1:
                raise ValueError(f"{name} must be in [0, 1]")
    if kind in {"normal_from_height", "distort_uv"}:
        if set(params) - {"strength"} or not math.isfinite(float(params.get("strength", .005))):
            raise ValueError("expected a finite strength")
    if kind == "height_mask" and not 0. <= float(params.get("strength", 1.)) <= 1.:
        raise ValueError("Height mask strength must be between 0 and 1.")
    if kind == "channel" and params.get("component", 0) not in (0, 1, 2, 3):
        raise ValueError("component must be 0, 1, 2 or 3")
    if kind == "ramp":
        points = params.get("points")
        if points is not None:
            if not isinstance(points, (list, tuple)) or not points:
                raise ValueError("ramp requires at least one stop")
            stops = [p[0] for p in points]
            if any(_literal_width(t) != 1 for t in stops) or len(set(stops)) != len(stops):
                raise ValueError("ramp stop positions must be distinct numbers")
            if any(_literal_width(p[1]) not in (1, 3, 4) for p in points):
                raise ValueError("ramp stops require numeric, RGB or RGBA values")


def _infer_types(graph, nodes, order, errors):
    widths = {}
    fixed = {name: width for width, name in _WIDTH_NAMES.items()}

    def width(value):
        ref = _reference_id(value)
        return widths[ref] if ref else _literal_width(value)

    for node_id in order:
        node = nodes[node_id]
        kind, inputs, params = node["type"], node["inputs"], node["parameters"]
        spec = NODE_SPECS[kind]
        try:
            _check_parameters(kind, params)
            sockets = _socket_types(spec)
            actual = {}
            for name, value in inputs.items():
                if name not in sockets:
                    raise ValueError(f"no input named '{name}' on {kind}")
                actual[name] = width(value)
                if actual[name] not in sockets[name]:
                    expected = " or ".join(_WIDTH_NAMES[n] for n in sockets[name])
                    raise ValueError(f"input '{name}' expects {expected}, received {_WIDTH_NAMES[actual[name]]}")
            if kind == "channel" and int(params.get("component", 0)) >= actual.get("value", 1):
                raise ValueError("component lies outside the source vector")
            if kind == "constant":
                widths[node_id] = _literal_width(params.get("value", 0.))
            elif kind == "overlay" or spec.output_type == "dynamic":
                # Broadcast scalars, never pad mismatched vectors or truncate color to roughness.
                vectors = {n for n in actual.values() if n > 1}
                if len(vectors) > 1:
                    raise ValueError("incompatible vector sizes, use an explicit channel node")
                widths[node_id] = next(iter(vectors), 1)
            else:
                widths[node_id] = fixed[spec.output_type]
        except (KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
            errors.append(f"Node '{node_id}' ({kind}): {exc}")
            widths[node_id] = 1
    for slot, target in graph["outputs"].items():
        try:
            if slot not in _CHANNEL_WIDTHS:
                raise ValueError(f"unknown surface output, choose from {', '.join(_CHANNEL_WIDTHS)}")
            if width(target) not in _CHANNEL_WIDTHS[slot]:
                allowed = " or ".join(_WIDTH_NAMES[n] for n in _CHANNEL_WIDTHS[slot])
                raise ValueError(f"expected {allowed}, received {_WIDTH_NAMES[width(target)]}")
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            errors.append(f"Output '{slot}': {exc}")
    return {key: _WIDTH_NAMES[n] for key, n in widths.items()}


def shader_node_catalog() -> dict[str, dict[str, Any]]:
    return {
        key: {
            "key": spec.key, "category": spec.category, "output_type": spec.output_type,
            "inputs": list(spec.inputs), "cost": spec.cost, "description": spec.description,
            "portable": spec.portable,
            "input_types": {k: [_WIDTH_NAMES[n] for n in allowed] for k, allowed in _socket_types(spec).items()},
            "qt_native": key in _QT_NATIVE_NODE_TYPES,
            "cpu_bake": key not in {"fresnel", "triplanar", "position"},
        }
        for key, spec in NODE_SPECS.items()
    }


def normalize_procedural_shader_graph(payload: dict[str, Any]) -> dict[str, Any]:
    graph = dict(payload or {})
    nodes = []
    seen: set[str] = set()
    for index, raw in enumerate(graph.get("nodes") or []):
        node = dict(raw or {})
        node_id = str(node.get("id") or f"node_{index}")
        if node_id in seen:
            raise ValueError(f"Duplicate procedural shader node id: {node_id}")
        seen.add(node_id)
        node_type = str(node.get("type") or "constant")
        nodes.append({
            "id": node_id, "type": node_type,
            "inputs": dict(node.get("inputs") or {}),
            "parameters": dict(node.get("parameters") or {}),
            "label": str(node.get("label") or NODE_SPECS.get(node_type, ShaderNodeSpec(node_type, "Unknown", "dynamic", (), 0, "")).description),
        })
    return {
        "schema": PROCEDURAL_SHADER_SCHEMA,
        "name": str(graph.get("name") or "Procedural Material"),
        "nodes": nodes,
        "outputs": dict(graph.get("outputs") or {}),
        "parameters": dict(graph.get("parameters") or {}),
        "metadata": dict(graph.get("metadata") or {}),
    }


def validate_procedural_shader_graph(payload: dict[str, Any], *, maximum_cost: int = 512) -> dict[str, Any]:
    try:
        if payload.get("schema", PROCEDURAL_SHADER_SCHEMA) != PROCEDURAL_SHADER_SCHEMA:
            raise ValueError("Unsupported procedural shader graph version.")
        graph = normalize_procedural_shader_graph(payload)
        json.dumps(graph, allow_nan=False)
    except (AttributeError, ValueError, TypeError, OverflowError) as exc:
        return {"schema": "tech_connector.procedural_shader_validation.v1", "valid": False,
                "errors": [str(exc)], "warnings": [], "estimated_cost": 0, "maximum_cost": maximum_cost,
                "within_budget": False, "node_count": 0, "graph": normalize_procedural_shader_graph({})}
    nodes = {node["id"]: node for node in graph["nodes"]}
    errors: list[str] = []
    warnings: list[str] = []
    dependencies: dict[str, set[str]] = {node_id: set() for node_id in nodes}
    cost = 0
    for node in graph["nodes"]:
        spec = NODE_SPECS.get(node["type"])
        if spec is None:
            errors.append(f"Node '{node['id']}' has unknown type '{node['type']}'.")
            continue
        multiplier = 1
        if node["type"] in {"fbm", "turbulence", "ridged"}:
            try:
                octaves = max(1, min(12, int(node["parameters"].get("octaves", 5))))
            except (TypeError, ValueError, OverflowError):
                errors.append(f"Node '{node['id']}' requires a numeric octave count.")
                continue
            multiplier = octaves
            if octaves > 8:
                warnings.append(f"Node '{node['id']}' uses {octaves} octaves; consider baking for real-time use.")
        cost += spec.cost * multiplier
        for input_name, value in node["inputs"].items():
            reference = _reference_id(value)
            if reference:
                if reference not in nodes:
                    errors.append(f"Node '{node['id']}' input '{input_name}' references unknown node '{reference}'.")
                else:
                    dependencies[node["id"]].add(reference)
    for output_name, value in graph["outputs"].items():
        reference = _reference_id(value)
        if reference and reference not in nodes:
            errors.append(f"Output '{output_name}' references unknown node '{reference}'.")
    order = []
    try:
        order = list(TopologicalSorter({key: sorted(refs) for key, refs in dependencies.items()}).static_order())
    except CycleError as exc:
        errors.append("Procedural shader graph contains a cycle: " + " -> ".join(exc.args[1]))
    types = _infer_types(graph, nodes, order, errors) if not errors else {}
    if "emission" in graph["outputs"] and "emissive" in graph["outputs"]:
        errors.append("Select one emissive output, not both emission and emissive.")
    if cost > maximum_cost:
        warnings.append(f"Estimated shader cost {cost} exceeds interactive budget {maximum_cost}.")
    return {
        "schema": "tech_connector.procedural_shader_validation.v1",
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "estimated_cost": cost,
        "maximum_cost": maximum_cost,
        "within_budget": cost <= maximum_cost,
        "node_count": len(nodes), "types": types, "evaluation_order": order,
        "graph": graph,
    }


def compile_procedural_shader_graph(payload: dict[str, Any], *, target: str = "glsl") -> dict[str, Any]:
    validation = validate_procedural_shader_graph(payload)
    if not validation["valid"]:
        return {"schema": "tech_connector.procedural_shader_compile.v1", "compiled": False,
                "target": target, "diagnostics": validation["errors"], "source": "", "validation": validation}
    graph = validation["graph"]
    target_key = str(target).lower()
    if target_key not in {"glsl", "hlsl", "materialx"}:
        raise ValueError(f"Unknown procedural shader target: {target}")
    if target_key == "materialx":
        source = _compile_materialx(graph)
    else:
        source = _compile_code(graph, target_key)
    # The portable code is a lowering input. It has no executable node library.
    identity = json.dumps({"target": target_key, "graph": graph, "source": source},
                          sort_keys=True, allow_nan=False, separators=(",", ":"))
    return {
        "schema": "tech_connector.procedural_shader_compile.v1", "compiled": False,
        "portable_source_generated": True, "status": "needs_backend_lowering",
        "runtime_executable": False,
        "requires_backend_lowering": True,
        "target": target_key,
        "diagnostics": validation["warnings"] + ["Portable source requires target-native node-library lowering before runtime execution."],
        "source": source,
        "fingerprint": hashlib.sha256(identity.encode("utf-8")).hexdigest(), "validation": validation,
    }


_QT_NATIVE_NODE_TYPES = frozenset({
    "uv", "time", "constant", "transform2d", "panner", "linear_gradient", "radial_gradient",
    "angular_gradient", "ramp", "checker", "brick", "dots", "hexagons", "wave", "value_noise",
    "gradient_noise", "voronoi", "fbm", "turbulence", "ridged", "add", "subtract", "multiply",
    "power", "clamp", "smoothstep", "remap", "invert", "mix", "overlay",
})


def lower_qt_quick3d_shader(payload: dict[str, Any], *, cache_root: str | Path | None = None) -> dict[str, Any]:
    """Lower a supported graph into a live Qt Quick 3D CustomMaterial fragment shader."""
    validation = validate_procedural_shader_graph(payload)
    blockers = list(validation["errors"])
    graph = validation["graph"]
    unsupported = sorted({node["type"] for node in graph["nodes"] if node["type"] not in _QT_NATIVE_NODE_TYPES})
    missing = set(graph["outputs"]) - _QT_OUTPUTS
    if missing:
        blockers.append("qt_native_unsupported_channels: " + ", ".join(sorted(missing)))
    if unsupported:
        blockers.append("qt_native_unsupported_nodes: " + ", ".join(unsupported))
    identifiers = [_qt_var(node["id"]) for node in graph["nodes"]]
    if len(set(identifiers)) != len(identifiers):
        blockers.append("Qt node symbols collide after identifier normalization.")
    if blockers:
        return {
            "schema": "tech_connector.qt_procedural_shader.v1", "native_executable": False,
            "blockers": blockers, "unsupported_nodes": unsupported, "fallback": "cpu_baked_preview",
            "validation": validation,
        }
    source = _compile_qt_quick3d_fragment(graph, validation["evaluation_order"])
    fingerprint = hashlib.sha256(source.encode("utf-8")).hexdigest()
    destination = Path(cache_root) if cache_root is not None else Path(tempfile.gettempdir()) / "tech_connector" / "shader_cache"
    destination.mkdir(parents=True, exist_ok=True)
    shader_path = destination / f"tc_procedural_{fingerprint[:24]}.frag"
    cache_hit = shader_path.is_file() and shader_path.read_text(encoding="utf-8") == source
    if not cache_hit:
        temporary = destination / f".{shader_path.name}.tmp"
        temporary.write_text(source, encoding="utf-8")
        temporary.replace(shader_path)
    manifest_path = destination / f"tc_procedural_{fingerprint[:24]}.json"
    manifest = {
        "schema": "tech_connector.qt_procedural_shader_cache.v1", "fingerprint": fingerprint,
        "shader_path": str(shader_path), "graph_name": graph["name"],
        "estimated_cost": validation["estimated_cost"], "node_count": validation["node_count"],
        "backend_compilation": "qt_quick3d_rhi_deferred", "cache_hit": cache_hit,
    }
    if not manifest_path.is_file():
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return {
        "schema": "tech_connector.qt_procedural_shader.v1", "native_executable": True,
        "gpu_execution": True,
        "pipeline_qualification": "deferred_to_first_rhi_draw",
        "blockers": [], "unsupported_nodes": [], "fallback": "", "source": source,
        "fingerprint": fingerprint, "shader_path": str(shader_path), "manifest_path": str(manifest_path),
        "cache_hit": cache_hit, "backend_compilation": "qt_quick3d_rhi_deferred",
        "validation": validation,
    }


def _surface_tiles(validation, width, height, time_seconds, normal_convention, channels):
    graph = validation["graph"]
    if not validation["valid"]:
        raise ValueError("; ".join(validation["errors"]))
    if normal_convention not in {"opengl", "directx"}:
        raise ValueError("Normal convention must be opengl (+V) or directx (-V).")
    if not math.isfinite(time_seconds):
        raise ValueError("Time must be finite.")
    if any(type(n) is not int or not 1 <= n <= 4096 for n in (width, height)):
        raise ValueError("Texture bake dimensions must be integers between 1 and 4096.")
    outputs = {key: graph["outputs"][key] for key in channels}
    if not outputs:
        raise ValueError("Connect at least one procedural texture output.")

    nodes = {node["id"]: node for node in graph["nodes"]}
    needed = {_reference_id(ref) for ref in outputs.values()}
    order = []
    last_use = {}
    for name in reversed(validation["evaluation_order"]):
        if name not in needed:
            continue
        node = nodes[name]
        if node["type"] in {"fresnel", "triplanar", "position"}:
            raise ValueError(f"Node '{name}' ({node['type']}) requires scene data for a UV bake.")
        order.append(name)
        for link in node["inputs"].values():
            source = _reference_id(link)
            if source and source not in needed:
                last_use.setdefault(name, []).append(source)
                needed.add(source)
    order.reverse()
    # Each derivative needs a row on either side of a strip. Independent
    # material layers share the same border, so count only nested derivatives.
    borders = {}
    for name in order:
        upstream = (borders.get(_reference_id(value), 0) for value in nodes[name]["inputs"].values())
        borders[name] = max(upstream, default=0) + int(nodes[name]["type"] == "normal_from_height")
    halo = max(borders.values(), default=0)
    rows = max(1, 65536 // width)
    u = (np.arange(width, dtype=np.float32) + .5) / width
    for y in range(0, height, rows):
        bottom = min(height, y + rows)
        v = ((np.arange(y-halo, bottom+halo, dtype=np.float32) % height) + .5) / height
        uv = np.stack(np.broadcast_arrays(u[None, :], v[:, None]), axis=-1)
        values = {}
        for name in order:
            try:
                with np.errstate(divide="raise", invalid="raise", over="raise"):
                    result = _texture_node(nodes[name], values, uv, time_seconds, width, height)
                    result = np.asarray(result, dtype=np.float32)
                    if not np.isfinite(result).all():
                        raise ValueError("nonfinite output")
                    values[name] = result
            except (KeyError, TypeError, ValueError, ArithmeticError, IndexError) as exc:
                raise ValueError(f"Node '{name}' ({nodes[name]['type']}): {exc}") from exc
            for expired in last_use.get(name, ()):
                del values[expired]
        tile = {}
        for slot, target in outputs.items():
            array = _resolve_preview_value(target, values.__getitem__, uv.shape[:2])[halo:halo+bottom-y]
            if slot in _COLOR_SLOTS:
                array = _as_rgba(array)
            if slot == "normal" and normal_convention == "directx":
                array = array.copy()
                array[..., 1] = 1.-array[..., 1]
            tile[slot] = np.clip(array, 0., 1.).astype(np.float32, copy=False)
        yield y, tile


def _collect_channels(validation, width, height, time_seconds, normal_convention, channels, *, quantize=False):
    buffers = {}
    for y, tile in _surface_tiles(validation, width, height, time_seconds, normal_convention, channels):
        for key, array in tile.items():
            if key not in buffers:
                shape = (height, *array.shape[1:])
                buffers[key] = np.empty(shape, dtype=np.uint8 if quantize else np.float32)
            buffers[key][y:y+len(array)] = np.rint(array*255) if quantize else array
    return buffers


def render_procedural_channels(payload: dict[str, Any], *, width: int = 256, height: int = 256,
                               time_seconds: float = 0., normal_convention: str = "opengl") -> dict[str, np.ndarray]:
    """Evaluate each contributing node once per tile. Return [0,1] float32 H×W arrays.

    Colors are sRGB RGBA, normal RGB uses the encoded 0..1 convention, other maps are scalar.
    """
    validation = validate_procedural_shader_graph(payload)
    return _collect_channels(validation, width, height, time_seconds, normal_convention,
                             validation["graph"]["outputs"])


def _texture_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as image:
        for block in iter(lambda: image.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@contextmanager
def _staged_texture_directory(root):
    # tempfile.TemporaryDirectory uses owner-only permissions. Renaming it on
    # Windows preserves those ACLs and blocks other project members or DCCs.
    pending = root / f".tc_texture_{uuid4().hex}"
    pending.mkdir()
    try:
        yield pending
    finally:
        if pending.exists() and not pending.is_symlink():
            for file in pending.iterdir():
                file.unlink()
            pending.rmdir()


def bake_procedural_textures(
    payload: dict[str, Any], output_directory: str | Path, *,
    width: int = 512, height: int = 512, time_seconds: float = 0.,
    normal_convention: str = "opengl", pack_orm: bool = False,
) -> dict[str, Any]:
    """Publish validated immutable 8-bit PNGs and an editable recipe as one folder.

    The optional RGB packing follows occlusion, roughness, metalness order. An
    absent occlusion map means fully unoccluded. Existing bakes are read-only.
    """
    from PIL import Image, PngImagePlugin

    validation = validate_procedural_shader_graph(payload)
    if not validation["valid"]:
        raise ValueError("; ".join(validation["errors"]))
    graph = validation["graph"]
    slots = list(graph["outputs"])
    if pack_orm:
        if not {"metalness", "roughness"}.issubset(slots):
            raise ValueError("Channel packing requires both roughness and metalness.")
        slots.append("orm")
    recipe = {
        "schema": "tech_connector.procedural_texture_bake.v1",
        "width": width, "height": height, "graph": graph,
        "normal_convention": normal_convention, "time_seconds": float(time_seconds),
        "pack_orm": bool(pack_orm),
    }
    serialized = json.dumps(recipe, allow_nan=False, sort_keys=True, separators=(",", ":"))
    fingerprint = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    root = Path(output_directory).resolve()
    folder = root / ("tc_texture_" + fingerprint[:32])

    def read_bake(hit):
        manifest = folder / "bake.json"
        if folder.is_symlink() or manifest.is_symlink() or not manifest.is_file():
            raise ValueError(f"Invalid procedural texture manifest at {manifest}")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if data.get("fingerprint") != fingerprint or data.get("recipe") != json.loads(serialized):
            raise ValueError(f"Procedural recipe mismatch at {manifest}")
        channels = {}
        for slot in slots:
            path = folder / f"{slot}.png"
            sha = data["hashes"].get(slot)
            if path.is_symlink() or not path.is_file() or _texture_sha256(path) != sha:
                raise ValueError(f"Missing or edited baked map {path}. Preserve edits and bake to a new folder.")
            space = "srgb" if slot in _COLOR_SLOTS else "linear"
            channels[slot] = {"path": str(path), "sha256": sha, "color_space": space}
        return {
            **recipe, "fingerprint": fingerprint, "channels": channels, "manifest": str(manifest),
            "estimated_cost": validation["estimated_cost"], "cache_hit": hit,
            "warnings": validation["warnings"] + ([graph["metadata"]["scope"]]
                         if graph["metadata"].get("scope") else []),
        }

    if folder.exists():
        return read_bake(True)
    maps = _collect_channels(validation, width, height, time_seconds, normal_convention,
                             graph["outputs"], quantize=True)
    if pack_orm:
        occlusion = maps.get("ambient_occlusion")
        if occlusion is None:
            occlusion = np.full_like(maps["roughness"], 255)
        maps["orm"] = np.stack((occlusion, maps["roughness"], maps["metalness"]), axis=-1)
    root.mkdir(parents=True, exist_ok=True)
    hashes = {}
    with _staged_texture_directory(root) as pending:
        for key in slots:
            destination = pending / f"{key}.png"
            info = PngImagePlugin.PngInfo()
            if key in _COLOR_SLOTS:
                info.add(b"sRGB", bytes([0]))
            with Image.fromarray(maps.pop(key)) as image:
                image.save(destination, format="PNG", pnginfo=info, compress_level=3)
            hashes[key] = _texture_sha256(destination)
        manifest = {"recipe": recipe, "hashes": hashes, "fingerprint": fingerprint}
        (pending / "bake.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False), encoding="utf-8")
        try:
            pending.rename(folder)
        except OSError:
            # A concurrent writer may have finished the identical recipe first.
            if folder.is_dir():
                return read_bake(True)
            raise
    return read_bake(False)


def render_procedural_preview(payload: dict[str, Any], *, width: int = 256, height: int = 256,
                              time_seconds: float = 0.0, channel: str = "base_color") -> tuple[np.ndarray, dict[str, Any]]:
    validation = validate_procedural_shader_graph(payload)
    if not validation["valid"]:
        raise ValueError("; ".join(validation["errors"]))
    graph = validation["graph"]
    width, height = max(1, min(2048, int(width))), max(1, min(2048, int(height)))
    if channel not in graph["outputs"]:
        if graph["outputs"] or channel != "base_color":
            raise ValueError(f"No procedural output '{channel}'.")
        # Legacy graphs often contain just a last node and no explicit output.
        graph["outputs"]["base_color"] = {"node": graph["nodes"][-1]["id"]} if graph["nodes"] else .5
    data = _collect_channels(validation, width, height, time_seconds, "opengl", [channel])
    rgba = _as_rgba(data[channel])
    receipt = {
        "schema": "tech_connector.procedural_shader_preview.v1", "width": width, "height": height,
        "time_seconds": float(time_seconds), "estimated_cost": validation["estimated_cost"],
        "within_budget": validation["within_budget"], "fallback": "cpu_baked_preview", "channel": channel,
    }
    return np.rint(rgba * 255.).astype(np.uint8), receipt


def _encode_srgb(value):
    result = _as_rgba(value).copy()
    rgb = np.maximum(result[..., :3], 0.)
    result[..., :3] = np.where(rgb <= .0031308, 12.92*rgb, 1.055*np.power(rgb, 1/2.4)-.055)
    return result


def _texture_node(node, values, uv, time_seconds, width, height):
    kind, params, inputs = node["type"], node["parameters"], node["inputs"]

    def get(name, default=0.0):
        if name == "coordinate" and name not in inputs:
            return uv
        return _resolve_preview_value(inputs.get(name, default), values.__getitem__, uv.shape[:2])

    if kind == "uv": result = uv
    elif kind == "time": result = _full(uv.shape[:2], time_seconds)
    elif kind == "constant": result = _full(uv.shape[:2], params.get("value", 0.0))
    elif kind in {"transform2d", "panner"}:
        coord = get("coordinate")
        scale = np.asarray(params.get("scale", [1.0, 1.0]), dtype=np.float32)
        offset = np.asarray(params.get("offset", [0.0, 0.0]), dtype=np.float32)
        result = coord * scale
        if kind == "transform2d" and float(params.get("rotation_degrees", 0.0)):
            angle = math.radians(float(params.get("rotation_degrees", 0.0))); cosine, sine = math.cos(angle), math.sin(angle); centered = result - 0.5
            result = np.stack((centered[..., 0] * cosine - centered[..., 1] * sine, centered[..., 0] * sine + centered[..., 1] * cosine), axis=-1) + 0.5
        result = result + offset
        if kind == "panner": result = result + np.asarray(params.get("speed", [0.1, 0.0])) * get("time", time_seconds)[..., None]
    elif kind in {"linear_gradient", "radial_gradient", "angular_gradient"}:
        coord = get("coordinate")
        centered = coord - np.asarray(params.get("center", [0.5, 0.5]))
        if kind == "linear_gradient":
            axis = np.asarray(params.get("axis", [1.0, 0.0]), dtype=np.float32); axis /= max(1e-6, float(np.linalg.norm(axis)))
            result = np.clip(np.sum(centered * axis, axis=-1) + 0.5, 0.0, 1.0)
        elif kind == "radial_gradient": result = np.clip(np.linalg.norm(centered, axis=-1) / max(1e-6, float(params.get("radius", 0.5))), 0.0, 1.0)
        else: result = (np.arctan2(centered[..., 1], centered[..., 0]) / (2.0 * math.pi) + 1.0) % 1.0
    elif kind == "ramp": result = _evaluate_ramp(get("value"), params.get("points"))
    elif kind in {"checker", "brick", "dots", "hexagons"}:
        coord = get("coordinate") * float(params.get("scale", 8.0))
        if kind == "checker": result = ((np.floor(coord[..., 0]) + np.floor(coord[..., 1])) % 2.0).astype(np.float32)
        elif kind == "brick":
            row = np.floor(coord[..., 1]); shifted_x = coord[..., 0] + (row % 2.0) * float(params.get("offset", 0.5)); local_x = np.mod(shifted_x, 1.0); local_y = np.mod(coord[..., 1], 1.0); mortar = float(params.get("mortar", 0.06)); result = ((local_x > mortar) & (local_y > mortar)).astype(np.float32)
        elif kind == "dots":
            local = np.mod(coord, 1.0) - 0.5; result = (np.linalg.norm(local, axis=-1) <= float(params.get("radius", 0.28))).astype(np.float32)
        else:
            qx = np.abs(np.mod(coord[..., 0], 1.5) - 0.75); qy = np.abs(np.mod(coord[..., 1] + (np.floor(coord[..., 0] / 1.5) % 2.0) * 0.5, 1.0) - 0.5); result = np.clip(1.0 - np.maximum(qx / 0.75, qy + qx * 0.35) / 0.62, 0.0, 1.0)
    elif kind == "wave":
        coord = get("coordinate"); frequency = float(params.get("frequency", 8.0))
        phase = float(params.get("phase", 0.0)) + get("time", time_seconds) * float(params.get("speed", 0.0))
        signal = (np.linalg.norm(coord - 0.5, axis=-1) if params.get("mode") == "rings" else coord[..., int(params.get("axis", 0))]) * frequency + phase
        result = np.sin(signal * 2.0 * math.pi) * 0.5 + 0.5
    elif kind in {"value_noise", "gradient_noise", "voronoi", "fbm", "turbulence", "ridged"}:
        coord = get("coordinate") * float(params.get("scale", 5.0))
        if kind == "voronoi": result = _voronoi(coord, int(params.get("seed", 0)))
        elif kind in {"fbm", "turbulence", "ridged"}: result = _fractal(coord, params, kind)
        elif kind == "gradient_noise": result = _gradient_noise(coord, int(params.get("seed", 0)))
        else: result = _value_noise(coord, int(params.get("seed", 0)))
    elif kind in {"add", "subtract", "multiply", "power", "mix", "overlay"}:
        if kind == "power":
            a, b = get("value"), get("exponent", 1.)
        else:
            a, b = get("a"), get("b")
        if a.ndim != b.ndim:
            if a.ndim == 2:
                a = a[..., None]
            else:
                b = b[..., None]
        if kind == "add": result = a + b
        elif kind == "subtract": result = a - b
        elif kind == "multiply": result = a * b
        elif kind == "power": result = np.power(np.maximum(0.0, a), b)
        elif kind == "mix": result = _mix(a, b, get("factor", 0.5))
        else: result = np.where(a <= 0.5, 2.0 * a * b, 1.0 - 2.0 * (1.0 - a) * (1.0 - b))
    elif kind in {"clamp", "smoothstep", "remap", "invert"}:
        value = get("value")
        if kind == "invert": result = 1.0 - value
        elif kind == "clamp": result = np.clip(value, float(params.get("minimum", 0.0)), float(params.get("maximum", 1.0)))
        elif kind == "remap":
            low, high = float(params.get("input_min", 0.0)), float(params.get("input_max", 1.0))
            result = (value - low) / max(1e-6, high - low) * (float(params.get("output_max", 1.0)) - float(params.get("output_min", 0.0))) + float(params.get("output_min", 0.0))
        else:
            low, high = float(params.get("edge0", 0.25)), float(params.get("edge1", 0.75)); t = np.clip((value - low) / max(1e-6, high - low), 0.0, 1.0); result = t * t * (3.0 - 2.0 * t)
    elif kind in ELEMENT_PATTERNS:
        time = get("time", time_seconds) if kind in ANIMATED_FAMILIES else 0.
        result = surface_pattern(kind, get("coordinate"), params, width, height, time_seconds=time)
    elif kind in PATTERNS:
        result = surface_pattern(kind, get("coordinate"), params, width, height)
    elif kind == "distort_uv":
        offsets = np.stack((get("x", .5), get("y", .5)), axis=-1) - .5
        result = get("coordinate") + float(params.get("strength", .1)) * offsets
    elif kind == "normal_from_height":
        z = get("height")
        k = float(params.get("strength", .005)) * .5
        dx = (np.roll(z, 1, axis=1) - np.roll(z, -1, axis=1)) * (width*k)
        dy = (np.roll(z, 1, axis=0) - np.roll(z, -1, axis=0)) * (height*k)
        n = np.stack((dx, dy, np.ones_like(dx)), axis=-1)
        result = .5 + .5 * n / np.linalg.norm(n, axis=-1, keepdims=True)
    elif kind == "channel":
        source = get("value")
        result = source if source.ndim == 2 else source[..., int(params.get("component", 0))]
    elif kind == "layer_mask":
        from .material_layers import sample_mask

        coord = get("coordinate")
        result = sample_mask(params, coord[..., 0], coord[..., 1], time_seconds)
    elif kind == "over_weight":
        factor, alpha = get("factor"), get("alpha", 1.)
        result = np.divide(factor, alpha, out=np.zeros_like(factor), where=alpha > 0.)
    elif kind == "height_mask":
        factor = np.clip(get("factor", .5), 0., 1.)
        difference = get("b") - get("a")
        # Keep fully masked and fully uncovered regions unchanged at either extreme.
        result = np.clip(factor + difference * float(params.get("strength", 1.)) * 4.*factor*(1.-factor), 0., 1.)
    elif kind == "normal_mix":
        up = np.array([.5, .5, 1.], dtype=np.float32)
        n = _mix(get("a", up), get("b", up), np.clip(get("factor", .5), 0., 1.)) * 2. - 1.
        length = np.linalg.norm(n, axis=-1, keepdims=True)
        result = np.where(length > 1.e-8, .5 + .5*n/np.maximum(1.e-8, length), up)
    elif kind == "color_mix":
        def linear(value):
            rgba = _as_rgba(np.clip(value, 0., 1.))
            rgb = rgba[..., :3]
            rgba[..., :3] = np.where(rgb <= .04045, rgb / 12.92, ((rgb+.055)/1.055)**2.4)
            return rgba

        result = _encode_srgb(_mix(linear(get("a")), linear(get("b")), np.clip(get("factor", .5), 0., 1.)))
        if "alpha" in inputs:
            result[..., 3] = get("alpha")
    elif kind == "linear_to_srgb":
        result = _encode_srgb(get("color"))
        if "alpha" in inputs:
            result[..., 3] = get("alpha")
    elif kind == "hsv_adjust":
        # Vectorized RGB-to-HSV and inverse with hue turns, matching the ramp units.
        result = _as_rgba(get("color")).copy()
        rgb = np.clip(result[..., :3], 0., 1.)
        value, low = rgb.max(axis=-1), rgb.min(axis=-1)
        delta = value - low
        r, g, b = np.moveaxis(rgb, -1, 0)
        denom = np.maximum(delta, 1e-10)
        hue = np.where(value == r, (g-b)/denom, np.where(value == g, 2.+(b-r)/denom, 4.+(r-g)/denom))
        hue = hue / 6. + float(params.get("hue", 0.))
        sat = np.clip(delta / np.maximum(value, 1e-10) * float(params.get("saturation", 1.)), 0., 1.)
        wheel = np.abs((hue[..., None] * 6. + np.array([0., 4., 2.], dtype=np.float32)) % 6. - 3.)
        result[..., :3] = (value * float(params.get("value", 1.)))[..., None] * (
            1. + (np.clip(wheel - 1., 0., 1.)-1.) * sat[..., None])
    else:
        raise ValueError(f"'{kind}' has no CPU evaluator.")
    return result


def _copy_texture_layer(source, prefix, nodes):
    result = validate_procedural_shader_graph(deepcopy(source))
    if not result["valid"]:
        raise ValueError(prefix + ": " + "; ".join(result["errors"]))
    graph = result["graph"]

    def link(value):
        node_id = _reference_id(value)
        return {"node": prefix + node_id} if node_id else value

    for node in graph["nodes"]:
        node["id"] = prefix + node["id"]
        node["inputs"] = {key: link(value) for key, value in node["inputs"].items()}
        nodes.append(node)
    return {key: link(value) for key, value in graph["outputs"].items()}


def blend_procedural_layers(
    base: dict[str, Any], layer: dict[str, Any], *, mask: float | str = 1.,
    height_strength: float = 0., channels: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Merge two editable recipes, preserving node links and compositing selected maps.

    A mask is either a scalar or the name of a scalar output in the upper layer.
    By default every material output in the layer except the utility mask is used.
    """
    if type(height_strength) not in (float, int) or not 0 <= height_strength <= 1:
        raise ValueError("Height strength must lie between 0 and 1.")
    nodes = []

    outputs = _copy_texture_layer(base, "base_", nodes)
    upper = _copy_texture_layer(layer, "layer_", nodes)
    selected = tuple(channels) or tuple(key for key in upper if key != "mask")
    if not selected or len(set(selected)) != len(selected) or set(selected) - upper.keys():
        raise ValueError("Choose distinct outputs present in the upper layer.")
    if isinstance(mask, str):
        if _CHANNEL_WIDTHS.get(mask) != (1,) or mask not in upper:
            raise ValueError(f"Choose an existing scalar layer mask, received '{mask}'.")
        coverage = upper[mask]
    elif type(mask) in (float, int) and 0 <= mask <= 1:
        coverage = mask
    else:
        raise ValueError("Layer mask must be in [0,1] or name a scalar output.")
    if height_strength:
        if "height" not in outputs or "height" not in upper:
            raise ValueError("Height blending requires both height channels.")
        nodes.append({"id": "coverage", "type": "height_mask", "parameters": {"strength": height_strength},
                      "inputs": {"a": outputs["height"], "b": upper["height"], "factor": coverage}})
        coverage = {"node": "coverage"}
    for source in selected:
        key = source
        if key == "opacity":
            outputs.setdefault(key, 1.)
        elif key in {"emission", "emissive"}:
            # Preserve the spelling already used by the base material.
            alternate = "emission" if key == "emissive" else "emissive"
            if alternate in outputs:
                key = alternate
            outputs.setdefault(key, [0., 0., 0.])
        if key not in outputs:
            raise ValueError(f"Add a '{key}' base output before compositing that channel.")
        kind = "normal_mix" if key == "normal" else "color_mix" if key in _COLOR_SLOTS else "mix"
        nodes.append({"id": "mix_" + key, "type": kind,
                      "inputs": {"a": outputs[key], "b": upper[source], "factor": coverage}})
        outputs[key] = {"node": "mix_" + key}
    combined = {
        "name": f"{base.get('name', 'Base')} + {layer.get('name', 'Layer')}",
        "nodes": nodes, "outputs": outputs,
        "metadata": {"scope": "UV channels only. Light response and unselected channels stay in their source materials."},
    }
    result = validate_procedural_shader_graph(combined)
    if not result["valid"]:
        raise ValueError("; ".join(result["errors"]))
    return result["graph"]


def _layered_texture_graph(properties, seconds):
    """Combine independent surface graphs using the same draw order as Garden.

    A translucent layer covers mask * opacity of the substrate. For an already
    translucent substrate, renormalize the contribution by the resulting alpha,
    keeping the exported base color straight and the normal unit length.
    """
    from .material_layers import LAYER_KEYS, compiled_layers

    def graph_for(source):
        if (source.get("graph") or {}).get("nodes"):
            from ..assets.material_asset_service import resolve_surface_graph
            source = resolve_surface_graph(source)
        graph = surface_texture_graph(source, time_seconds=seconds)
        # Generic panes have no pattern to supply an opacity map.
        if source.get("shading_model") == "thin_translucent" and "opacity" not in graph["outputs"]:
            alpha = 1. - source.get("transmission", 1.) * (1. - source.get("opacity", 0.))
            graph["outputs"]["opacity"] = alpha
            next(row for row in graph["nodes"] if row["id"] == "albedo")["inputs"]["alpha"] = alpha
        return graph

    graph = graph_for({k: v for k, v in properties.items() if k not in LAYER_KEYS})
    nodes, outputs = graph["nodes"], graph["outputs"]
    for number, layer in enumerate(compiled_layers(properties, include_source=True), 1):
        prefix = f"layer{number}_"
        upper = _copy_texture_layer(graph_for(layer["source"]), prefix, nodes)

        def link(key, kind, params=None, **inputs):
            name = prefix + key
            nodes.append({"id": name, "type": kind, "label": layer["name"] + " / " + key,
                          "inputs": inputs, "parameters": params or {}})
            return {"node": name}

        # Nested groups multiply masks. Their surfaces have already been drawn.
        coverage = upper.pop("opacity", 1.)
        for index, source in enumerate(layer["masks"]):
            mask = link(f"mask{index}", "layer_mask", deepcopy(source))
            coverage = mask if coverage == 1. else link(f"weight{index}", "multiply", a=coverage, b=mask)

        alpha = 1.
        if "opacity" in outputs:
            alpha = link("over_alpha", "mix", a=outputs["opacity"], b=1., factor=coverage)
            outputs["opacity"] = alpha
            coverage = link("weight", "over_weight", factor=coverage, alpha=alpha)
        if "emissive" in outputs or "emissive" in upper:
            upper.setdefault("emissive", [0., 0., 0.])
            outputs.setdefault("emissive", [0., 0., 0.])
        for key, top in upper.items():
            kind = "normal_mix" if key == "normal" else "color_mix" if key in _COLOR_SLOTS else "mix"
            extra = {"alpha": alpha} if key == "base_color" else {}
            outputs[key] = link("over_" + key, kind, a=outputs[key], b=top, factor=coverage, **extra)

    graph["metadata"].update(
        source="material_layers", keyframe_seconds=seconds,
        scope="Flat UV snapshot with camera facing the surface. Scene coordinates, slope and distance "
              "are zero. Fields use their source and paint without prior simulation. Lighting, refraction, "
              "scattering, HDR emission, geometry and bound images require the original material.",
    )
    return graph


def surface_texture_graph(properties: dict[str, Any], *, time_seconds: float = 0.) -> dict[str, Any]:
    """Build editable UV data for the *procedural layer* of a Garden material.

    Lighting, existing texture bindings, skin transport and silhouettes need the
    original material. A map export is a deliberately narrower representation.
    Set time_seconds here for keyed material properties and pass the same time
    to the rasterizer for animated patterns, expression masks and UV fields.
    """
    from .surface_authoring import linear_rgb, normalized_detail

    if properties.get("material_layers"):
        return _layered_texture_graph(properties, time_seconds)
    if properties.get("material_animation"):
        from .material_animation import sample_material
        properties = sample_material(properties, time_seconds)
    detail = normalized_detail(properties.get("surface_detail", {}))
    family, scale = detail["family"], detail["scale"]
    nodes = []

    def node(key, kind, inputs=None, **params):
        nodes.append({"id": key, "type": kind, "inputs": inputs or {}, "parameters": params})
        return {"node": key}

    def mix(key, a, b, factor):
        return node(key, "mix", {"a": a, "b": b, "factor": factor})

    def mul(key, a, b):
        return node(key, "multiply", {"a": a, "b": b})

    def unit(name, default):
        value = properties.get(name, default)
        if type(value) not in (float, int) or not 0. <= value <= 1.:
            raise ValueError(f"Expected {name} in [0, 1].")
        return value

    metallic = unit("metalness", 0.)
    roughness = unit("roughness", .5)
    color = linear_rgb(properties.get("base_color", "#ffffff"))
    accent = linear_rgb(detail["secondary_color"])
    height = .5
    emission = opacity = None
    if family in ELEMENT_PATTERNS:
        inputs = {"coordinate": node("direction", "transform2d", {"coordinate": node("uv", "uv")},
                                     rotation_degrees=-detail["angle"])}
        controls = {"scale": scale, "seed": detail["seed"]}
        if family != "water":
            controls["width"] = detail["width"]
        if family in ANIMATED_FAMILIES:
            inputs["time"] = node("time", "time")
            controls.update(speed=detail["speed"], phase=detail["phase"])
        field = node("pattern", family, inputs, **controls)
        variation, intensity = detail["variation"], detail["intensity"]
        if family in TRANSMISSIVE_FAMILIES:
            coverage = 1. - (1.-unit("opacity", 0.))*unit("transmission", 1.)

        def threshold(key, source, low, high):
            return node(key, "smoothstep", {"value": source}, edge0=low, edge1=high)

        if family in {"fire", "laser"}:
            edge = .06 if family == "fire" else .012
            opacity = threshold("coverage", field, edge, .49)
            hotspot = threshold("core", field, .28 if family == "fire" else .48, .95)
            color = mix("hot_color", color, accent, mul("core_tint", hotspot, variation))
            emission = mul("radiance", color, mul("heat", field, intensity))
            if coverage:
                opacity = mix("backing", opacity, 1., coverage)
        else:
            relief = field
            if family == "lava":
                relief = node("plates", "invert", {"value": field})
                emission = mul("radiance", accent, mul("heat", field, intensity))
                roughness = mix("molten_finish", roughness, .22, field)
                tint = mul("fissures", field, variation)
            else:
                if family == "water":
                    foam = threshold("foam", field, .84 - .34*detail["width"], .97 - .24*detail["width"])
                    edge = mix("foam_color", field, foam, .77)
                    roughness = mix("froth", roughness, .49, foam)
                    opacity = mix("coverage", coverage, 1., foam)
                elif family == "rock":
                    veins = node("seams", "invert", {"value": field})
                    edge = threshold("veins", veins, .41, .94)
                    roughness = mix("weathering", roughness, .98, edge)
                else:
                    edge = field
                    opacity = mix("coverage", coverage, 1., mul("inclusions", edge, .48))
                tint = node("tint", "clamp", {"value": mul("contrast", edge, variation*intensity)})
            color = mix("mineral_tint" if family == "rock" else "color", color, accent, tint)
            height = mix("height", .5, relief, detail["detail"])
        if detail["wear"]:
            weather = node("weather", "patina", {"coordinate": inputs["coordinate"]}, scale=scale, wear=detail["wear"])
            roughness = mix("weathered_roughness", roughness, .87, weather)
            color = mix("weathered_color", color, accent, weather)
    elif family != "plain":
        angle = math.radians(detail["angle"])
        c, s = math.cos(angle), math.sin(angle)
        offset = [.5*(c+s-1.) + detail["seed"]*37.7/scale, .5*(c-s-1.) + detail["seed"]*113.1/scale]
        coord = node("grain", "transform2d", {"coordinate": node("uv", "uv")},
                     rotation_degrees=-detail["angle"], offset=offset)
        pattern = {"skin": "pores", "wood": "wood_grain", "brushed": "brushing"}.get(family, family)
        controls = {"carpet": ("pile", "compression"), "weave": ("thread_width",)}.get(family, ())
        pattern_params = {k: detail[k] for k in controls}
        def mask(name, kind, **options):
            return node(name, kind, {"coordinate": coord}, scale=scale, **options)

        def remap(name, source, minimum, maximum):
            return node(name, "remap", {"value": source}, output_min=minimum, output_max=maximum)

        def add(name, a, b):
            return node(name, "add", {"a": a, "b": b})

        relief = node("pattern", pattern, {"coordinate": coord}, scale=scale, **pattern_params)
        strength, variation = detail["detail"], detail["variation"]
        if family == "velvet":
            strength *= .25 + .75 * detail["pile"] * (1.-detail["compression"])
        height = mix("height", .5, relief, strength)
        mottling = mask("mottling", "mottling")
        if family == "skin":
            freckles = mask("freckles", "freckles", density=detail["freckles"])
            pigment = mul("pigment", freckles, .84)
            vessels = mul("flush", remap("tissue", mottling, -.5, .5), [.19, .31, .30])
            pores = remap("pores", relief, -.24, 0.)
            tone = mul("skin_tone", add("veins", vessels, pores), variation)
            color = mix("freckling", mul("dermis", color, add("tone", tone, 1.)), accent, pigment)
            roughness = add("oils", roughness, remap("pore_roughness", relief, .14*strength, 0.))
            roughness = add("skin_roughness", roughness, remap("oil_variation", mottling,
                                                               -.04*variation, .04*variation))
        elif family == "brushed":
            grain = remap("machining", relief, -.2, .2)
            modulation = add("polish", grain, remap("oxide", mottling, -.055, .055))
            color = mul("sheen_tint", color, add("streaks", mul("grain_tint", modulation, variation), 1.))
            roughness = add("grain_finish", roughness, remap("streak_finish", height, -.16, .16))
        elif family == "weave":
            weft = mask("weft", "weft", **pattern_params)
            gap = mask("gaps", "weave_gap", **pattern_params)
            color = mix("thread_color", color, accent, mul("weft_color", weft, variation))
            color = mul("thread_shadow", color, remap("thread_gaps", gap, 1., .52))
            color = mul("thread_dye", color, remap("thread_tint", mottling, 1.-.06*variation, 1.+.06*variation))
            roughness = add("weave_finish", roughness, mul("gap_finish", gap, .08))
        elif family in {"carpet", "velvet"}:
            tint = remap("dye", mottling, .055*variation, .405*variation)
            modulation = remap("nap", relief, .71, 1.21)
            color = mul("nap_shadow", mix("fiber_tint", color, accent, tint), modulation)
            roughness = add("compressed", roughness, -.19*detail["compression"])
        elif family == "leather":
            cracks = node("cracks", "invert", {"value": relief})
            color = mix("creases", color, accent, mul("stain", cracks, variation*.58))
            color = mul("leather_dye", color, add("dye_grain", remap("darkening", cracks, 1., .81),
                                                  remap("dye", mottling, -.19*variation, .19*variation)))
            roughness = add("leather_finish", roughness, mul("crack_finish", cracks, .08))
        else:
            color = mix("grain_tint", color, accent, mul("tint", relief, variation))

        if detail["wear"]:
            wear = mask("wear", "patina", wear=detail["wear"])
            color = mix("weathered_color", color, accent, wear)
            metallic = mix("weathered_metal", metallic, 0., wear)
            smooth = node("remaining_finish", "clamp", {"value": roughness}, minimum=.76)
            roughness = mix("weathered_roughness", roughness, smooth, wear)
            if family == "brushed":
                height = mix("worn_relief", height, .5, wear)

    wetness = detail["wetness"]
    if wetness:
        dielectric = node("dielectric", "invert", {"value": metallic})
        film = mul("film", dielectric, wetness)
        color = mul("moisture", color, mix("darkening", 1., .67, film))
        # Preserve a finish that's already smoother than the wet surface.
        smooth = node("film_limit", "clamp", {"value": roughness}, maximum=.085)
        roughness = mix("wet_roughness", roughness, smooth, wetness)

    albedo = {"color": color}
    if opacity is not None:
        albedo["alpha"] = opacity
    outputs = {
        "base_color": node("albedo", "linear_to_srgb", albedo),
        "roughness": node("roughness", "clamp", {"value": roughness}),
        "metalness": node("metalness", "clamp", {"value": metallic}),
        "height": height,
        "normal": node("normal", "normal_from_height", {"height": height}, strength=.8 * (1.-.8*wetness) / max(scale, 1.)),
    }
    if opacity is not None:
        outputs["opacity"] = opacity
    glow = properties.get("emissive_intensity", 0.)
    if type(glow) not in (float, int) or not 0. <= glow <= 10000.:
        raise ValueError("Expected emissive_intensity in [0, 10000].")
    if glow:
        tint = mul("self_illumination", linear_rgb(properties.get("emissive_color", "#000000")), glow)
        emission = tint if emission is None else node("combined_glow", "add", {"a": emission, "b": tint})
    if emission is not None:
        outputs["emissive"] = node("emissive", "linear_to_srgb", {"color": emission})
    name = str(properties.get("preset") or family).replace("_", " ").title()
    return {
        "schema": PROCEDURAL_SHADER_SCHEMA, "name": name, "nodes": nodes, "outputs": outputs,
        "metadata": {
            "surface_family": family, "source": "surface_detail", "transfer": "texture_approximation",
            **({"field_revision": 1} if family in ELEMENT_PATTERNS else {}),
            "scope": "UV color and data maps only. Lighting, scattering, native filtering, authored maps, "
                     "shader code and graph connections remain in the original material.",
        },
    }


def _surface_presets():
    from .surface_authoring import SURFACE_PRESETS

    aliases = {
        "lava": "molten_lava", "woven_linen": "woven_fabric", "wool_carpet": "carpet_pile", "freckled_skin": "skin_detail",
        "brushed_steel": "brushed_metal", "oxidized_copper": "patinated_copper",
    }
    return {aliases.get(name, name): surface_texture_graph(dict(values, preset=name))
            for name, values in SURFACE_PRESETS.items()
            if values["surface_detail"]["family"] != "plain" and not values["surface_detail"]["toon"]}


def procedural_shader_presets() -> dict[str, dict[str, Any]]:
    def graph(name: str, nodes: list[dict[str, Any]], output: str) -> dict[str, Any]:
        return {"schema": PROCEDURAL_SHADER_SCHEMA, "name": name, "nodes": nodes, "outputs": {"base_color": {"node": output}}}
    uv = {"id": "uv", "type": "uv"}
    return {
        **_surface_presets(),
        "sunset_ramp": graph("Sunset Ramp", [uv, {"id": "gradient", "type": "linear_gradient", "inputs": {"coordinate": {"node": "uv"}}}, {"id": "color", "type": "ramp", "inputs": {"value": {"node": "gradient"}}, "parameters": {"points": [[0, [0.03, 0.01, 0.12, 1]], [0.45, [0.85, 0.08, 0.18, 1]], [1, [1, 0.72, 0.18, 1]]]}}], "color"),
        "fractal_marble": graph("Fractal Marble", [uv, {"id": "noise", "type": "fbm", "inputs": {"coordinate": {"node": "uv"}}, "parameters": {"scale": 5, "octaves": 6, "lacunarity": 2.1, "gain": 0.52}}, {"id": "veins", "type": "ramp", "inputs": {"value": {"node": "noise"}}, "parameters": {"points": [[0, [0.02, 0.025, 0.04, 1]], [0.48, [0.08, 0.12, 0.18, 1]], [0.55, [0.8, 0.88, 0.95, 1]], [1, [0.05, 0.07, 0.1, 1]]]}}], "veins"),
        "lava": graph("Animated Lava", [uv, {"id": "flow", "type": "panner", "inputs": {"coordinate": {"node": "uv"}, "time": {"node": "time"}}, "parameters": {"speed": [0.04, -0.08]}}, {"id": "time", "type": "time"}, {"id": "crust", "type": "ridged", "inputs": {"coordinate": {"node": "flow"}}, "parameters": {"scale": 4, "octaves": 5}}, {"id": "color", "type": "ramp", "inputs": {"value": {"node": "crust"}}, "parameters": {"points": [[0, [0.01, 0, 0, 1]], [0.4, [0.25, 0.01, 0, 1]], [0.7, [1, 0.08, 0, 1]], [1, [1, 0.8, 0.05, 1]]]}}], "color"),
        "electric_voronoi": graph("Electric Cells", [uv, {"id": "cells", "type": "voronoi", "inputs": {"coordinate": {"node": "uv"}}, "parameters": {"scale": 10}}, {"id": "edge", "type": "smoothstep", "inputs": {"value": {"node": "cells"}}, "parameters": {"edge0": 0.02, "edge1": 0.18}}, {"id": "color", "type": "ramp", "inputs": {"value": {"node": "edge"}}, "parameters": {"points": [[0, [0, 0.9, 1, 1]], [0.3, [0.1, 0.05, 0.5, 1]], [1, [0.005, 0.005, 0.02, 1]]]}}], "color"),
        "water_ripples": graph("Water Ripples", [uv, {"id": "rings", "type": "wave", "inputs": {"coordinate": {"node": "uv"}}, "parameters": {"mode": "rings", "frequency": 12}}, {"id": "color", "type": "ramp", "inputs": {"value": {"node": "rings"}}, "parameters": {"points": [[0, [0.01, 0.08, 0.12, 1]], [0.5, [0.02, 0.35, 0.48, 1]], [1, [0.45, 0.9, 1, 1]]]}}], "color"),
        "clouds": graph("Layered Clouds", [uv, {"id": "cloud", "type": "turbulence", "inputs": {"coordinate": {"node": "uv"}}, "parameters": {"scale": 3, "octaves": 7, "gain": 0.58}}, {"id": "color", "type": "ramp", "inputs": {"value": {"node": "cloud"}}, "parameters": {"points": [[0, [0.08, 0.16, 0.32, 1]], [0.52, [0.45, 0.62, 0.78, 1]], [0.72, [0.95, 0.97, 1, 1]], [1, [1, 1, 1, 1]]]}}], "color"),
        "brick_wall": graph("Procedural Brick", [uv, {"id": "brick", "type": "brick", "inputs": {"coordinate": {"node": "uv"}}, "parameters": {"scale": 7, "mortar": 0.075}}, {"id": "color", "type": "ramp", "inputs": {"value": {"node": "brick"}}, "parameters": {"points": [[0, [0.12, 0.11, 0.1, 1]], [0.48, [0.18, 0.17, 0.16, 1]], [0.52, [0.42, 0.07, 0.025, 1]], [1, [0.75, 0.2, 0.06, 1]]]}}], "color"),
        "hologram_grid": graph("Hologram Grid", [uv, {"id": "grid", "type": "hexagons", "inputs": {"coordinate": {"node": "uv"}}, "parameters": {"scale": 14}}, {"id": "color", "type": "ramp", "inputs": {"value": {"node": "grid"}}, "parameters": {"points": [[0, [0.005, 0.01, 0.04, 0.25]], [0.72, [0.02, 0.18, 0.32, 0.7]], [1, [0.1, 0.95, 1, 1]]]}}], "color"),
    }


def _reference_id(value: Any) -> str:
    if isinstance(value, dict): return str(value.get("node") or value.get("node_id") or "")
    if isinstance(value, str) and value.startswith("@"): return value[1:]
    return ""


def _full(shape: tuple[int, int], value: Any) -> np.ndarray:
    array = np.asarray(value, dtype=np.float32)
    return np.broadcast_to(array, shape + array.shape)


def _resolve_preview_value(value: Any, evaluate: Any, shape: tuple[int, int]) -> np.ndarray:
    reference = _reference_id(value)
    return evaluate(reference) if reference else _full(shape, value)


def _gradient_noise(p: np.ndarray, seed: int = 0) -> np.ndarray:
    cell = np.floor(p); fraction = p - cell; smooth = fraction * fraction * fraction * (fraction * (fraction * 6.0 - 15.0) + 10.0)
    dots = []
    for oy, ox in ((0, 0), (0, 1), (1, 0), (1, 1)):
        angle = _hash2(cell[..., 0] + ox, cell[..., 1] + oy, seed) * (2.0 * math.pi)
        gradient = np.stack((np.cos(angle), np.sin(angle)), axis=-1)
        dots.append(np.sum(gradient * (fraction - np.asarray([ox, oy], dtype=np.float32)), axis=-1))
    x0 = dots[0] * (1.0 - smooth[..., 0]) + dots[1] * smooth[..., 0]
    x1 = dots[2] * (1.0 - smooth[..., 0]) + dots[3] * smooth[..., 0]
    return np.clip((x0 * (1.0 - smooth[..., 1]) + x1 * smooth[..., 1]) * 0.7 + 0.5, 0.0, 1.0)


def _fractal(p: np.ndarray, params: dict[str, Any], kind: str) -> np.ndarray:
    octaves = max(1, min(12, int(params.get("octaves", 5)))); lacunarity = float(params.get("lacunarity", 2.0)); gain = float(params.get("gain", 0.5)); seed = int(params.get("seed", 0))
    result = np.zeros(p.shape[:2], dtype=np.float32); amplitude = 0.5; normalization = 0.0; coordinate = p
    for octave in range(octaves):
        noise = _value_noise(coordinate, seed + octave)
        if kind == "turbulence": noise = np.abs(noise * 2.0 - 1.0)
        elif kind == "ridged": noise = np.square(1.0 - np.abs(noise * 2.0 - 1.0))
        result += noise * amplitude; normalization += amplitude; amplitude *= gain; coordinate = coordinate * lacunarity
    return result / max(1e-6, normalization)


def _voronoi(p: np.ndarray, seed: int = 0) -> np.ndarray:
    cell = np.floor(p); fraction = p - cell; distance = np.full(p.shape[:2], 10.0, dtype=np.float32)
    for oy in (-1, 0, 1):
        for ox in (-1, 0, 1):
            cx, cy = cell[..., 0] + ox, cell[..., 1] + oy
            point = np.stack((ox + _hash2(cx, cy, seed), oy + _hash2(cx, cy, seed + 17)), axis=-1)
            distance = np.minimum(distance, np.linalg.norm(point - fraction, axis=-1))
    return np.clip(distance, 0.0, 1.0)


def _evaluate_ramp(value: np.ndarray, points: Any) -> np.ndarray:
    authored = sorted(points or [[0, [0, 0, 0, 1]], [1, [1, 1, 1, 1]]], key=lambda item: float(item[0]))
    colors = []
    for _, sample in authored:
        components = list(sample) if isinstance(sample, (list, tuple)) else [sample]*3
        if len(components) == 3:
            components.append(1.)
        colors.append(np.asarray(components, dtype=np.float32))
    result = np.broadcast_to(colors[0], value.shape + colors[0].shape).copy()
    for index in range(len(authored) - 1):
        start, end = float(authored[index][0]), float(authored[index + 1][0]); t = np.clip((value - start) / max(1e-6, end - start), 0, 1)
        mixed = colors[index] * (1 - t[..., None]) + colors[index + 1] * t[..., None]
        mask = (value >= start) & (value <= end); result[mask] = mixed[mask]
    result[value >= float(authored[-1][0])] = colors[-1]
    return result


def _mix(a: np.ndarray, b: np.ndarray, factor: np.ndarray) -> np.ndarray:
    while factor.ndim < max(a.ndim, b.ndim): factor = factor[..., None]
    return a * (1.0 - factor) + b * factor


def _as_rgba(value: np.ndarray) -> np.ndarray:
    if value.ndim == 2: return np.stack((value, value, value, np.ones_like(value)), axis=-1)
    if value.shape[-1] == 2: return np.concatenate((value, np.zeros(value.shape[:2] + (1,), dtype=np.float32), np.ones(value.shape[:2] + (1,), dtype=np.float32)), axis=-1)
    if value.shape[-1] == 3: return np.concatenate((value, np.ones(value.shape[:2] + (1,), dtype=np.float32)), axis=-1)
    return value[..., :4]


def _compile_code(graph: dict[str, Any], target: str) -> str:
    # The portable source is intentionally explicit; native backends replace helper calls with optimized libraries.
    lines = [f"// {PROCEDURAL_SHADER_SCHEMA} target={target}", "// Generated portable procedural material", "float4 tc_procedural(float2 uv, float3 position, float3 normal, float time) {"]
    for node in graph["nodes"]:
        lines.append("    // " + json.dumps(node, sort_keys=True, allow_nan=False))
    output = re.sub(r"[^A-Za-z0-9_]", "_", _reference_id(graph["outputs"].get("base_color")))
    lines.append(f"    return tc_eval_{output}(uv, position, normal, time);" if output else "    return float4(0.5, 0.5, 0.5, 1.0);")
    lines.append("}")
    if target == "glsl": lines = [line.replace("float4", "vec4").replace("float3", "vec3").replace("float2", "vec2") for line in lines]
    return "\n".join(lines)


def _compile_materialx(graph: dict[str, Any]) -> str:
    import xml.etree.ElementTree as etree

    root = etree.Element("materialx", version="1.38")
    definition = etree.SubElement(root, "nodedef", name=graph["name"])
    for node in graph["nodes"]:
        etree.SubElement(definition, "node", name=node["id"], category=node["type"])
    return etree.tostring(root, encoding="unicode")


def _compile_qt_quick3d_fragment(graph: dict[str, Any], order: list[str]) -> str:
    nodes = {node["id"]: node for node in graph["nodes"]}
    ramp_helpers = [_qt_ramp_function(nodes[node_id]) for node_id in order if nodes[node_id]["type"] == "ramp"]
    statements: list[str] = []
    for node_id in order:
        statements.extend(_qt_node_statements(nodes[node_id]))
    outputs = graph["outputs"]
    base = _qt_input(outputs.get("base_color"), "vec4(0.5, 0.5, 0.5, 1.0)")
    roughness = _qt_input(outputs.get("roughness"), "vec4(0.5)")
    metalness = _qt_input(outputs.get("metalness"), "vec4(0.0)")
    emission = _qt_input(outputs.get("emission", outputs.get("emissive")), "vec4(0.0)")
    opacity = _qt_input(outputs.get("opacity"), "vec4(1.0)")
    helpers = r"""
float tc_hash(vec2 p, float seed) { return fract(sin(dot(p, vec2(127.1, 311.7)) + seed * 74.7) * 43758.5453); }
float tc_value_noise(vec2 p, float seed) {
    vec2 i=floor(p), f=fract(p); f=f*f*(3.0-2.0*f);
    return mix(mix(tc_hash(i,seed),tc_hash(i+vec2(1,0),seed),f.x),mix(tc_hash(i+vec2(0,1),seed),tc_hash(i+vec2(1),seed),f.x),f.y);
}
float tc_gradient_noise(vec2 p, float seed) {
    vec2 i=floor(p), f=fract(p), u=f*f*f*(f*(f*6.0-15.0)+10.0);
    vec2 g00=vec2(cos(tc_hash(i,seed)*6.2831853),sin(tc_hash(i,seed)*6.2831853));
    vec2 g10=vec2(cos(tc_hash(i+vec2(1,0),seed)*6.2831853),sin(tc_hash(i+vec2(1,0),seed)*6.2831853));
    vec2 g01=vec2(cos(tc_hash(i+vec2(0,1),seed)*6.2831853),sin(tc_hash(i+vec2(0,1),seed)*6.2831853));
    vec2 g11=vec2(cos(tc_hash(i+vec2(1),seed)*6.2831853),sin(tc_hash(i+vec2(1),seed)*6.2831853));
    return clamp(mix(mix(dot(g00,f),dot(g10,f-vec2(1,0)),u.x),mix(dot(g01,f-vec2(0,1)),dot(g11,f-vec2(1)),u.x),u.y)*0.7+0.5,0.0,1.0);
}
float tc_voronoi(vec2 p, float seed) {
    vec2 i=floor(p), f=fract(p); float d=10.0;
    for(int y=-1;y<=1;++y) for(int x=-1;x<=1;++x) { vec2 o=vec2(x,y); vec2 q=o+vec2(tc_hash(i+o,seed),tc_hash(i+o,seed+17.0))-f; d=min(d,length(q)); }
    return clamp(d,0.0,1.0);
}
float tc_fractal(vec2 p, float seed, int octaves, float lacunarity, float gain, int mode) {
    float sum=0.0, amp=0.5, norm=0.0;
    for(int octave=0;octave<12;++octave) { if(octave>=octaves) break; float n=tc_value_noise(p,seed+float(octave)); if(mode==1)n=abs(n*2.0-1.0); else if(mode==2)n=pow(1.0-abs(n*2.0-1.0),2.0); sum+=n*amp; norm+=amp; amp*=gain; p*=lacunarity; }
    return sum/max(norm,0.00001);
}
"""
    body = "\n".join("    " + statement for statement in statements)
    ramps = "\n".join(ramp_helpers)
    return f"""// {PROCEDURAL_SHADER_SCHEMA}\n// Generated executable Qt Quick 3D procedural fragment\n{helpers}\n{ramps}\nvoid MAIN()\n{{\n{body}\n    vec4 tcBase = {base};\n    BASE_COLOR = vec4(tcBase.rgb, tcBase.a * ({opacity}).x);\n    ROUGHNESS = clamp(({roughness}).x, 0.0, 1.0);\n    METALNESS = clamp(({metalness}).x, 0.0, 1.0);\n    EMISSIVE_COLOR = ({emission}).rgb;\n}}\n"""


def _qt_var(node_id: str) -> str:
    return "tc_" + re.sub(r"[^A-Za-z0-9_]", "_", str(node_id))


def _qt_float(value: Any, default: float = 0.0) -> str:
    try: result = float(value)
    except (TypeError, ValueError): result = float(default)
    if not math.isfinite(result): result = float(default)
    number = f"{result:.9g}"
    return number if "." in number or "e" in number else number + ".0"


def _qt_vec(value: Any, size: int = 4) -> str:
    values = list(value) if isinstance(value, (list, tuple)) else [value] * min(3, size)
    defaults = [0.0, 0.0, 0.0, 1.0]
    values.extend(defaults[len(values):size])
    return f"vec{size}(" + ", ".join(_qt_float(values[index], defaults[index]) for index in range(size)) + ")"


def _qt_input(value: Any, default: str = "vec4(0.0)") -> str:
    reference = _reference_id(value)
    if reference: return _qt_var(reference)
    if value is None: return default
    if isinstance(value, (list, tuple)): return _qt_vec(value, 4)
    if isinstance(value, bool): return "vec4(1.0)" if value else "vec4(0.0)"
    if isinstance(value, (int, float)): return f"vec4({_qt_float(value)})"
    return default


def _qt_node_statements(node: dict[str, Any]) -> list[str]:
    kind, params, inputs = node["type"], node["parameters"], node["inputs"]
    var = _qt_var(node["id"])
    get = lambda name, default=None: _qt_input(inputs.get(name), _qt_input(default))
    uv_default = "vec4(UV0, 0.0, 1.0)"
    if kind == "uv": return [f"vec4 {var} = {uv_default};"]
    if kind == "time": return [f"vec4 {var} = vec4(tcTime);"]
    if kind == "constant": return [f"vec4 {var} = {_qt_input(params.get('value', 0.0))};"]
    if kind in {"transform2d", "panner"}:
        coord = _qt_input(inputs.get("coordinate"), uv_default); scale = _qt_vec(params.get("scale", [1, 1]), 2); offset = _qt_vec(params.get("offset", [0, 0]), 2)
        lines = [f"vec2 {var}_uv = ({coord}).xy * {scale};"]
        if kind == "transform2d":
            angle = _qt_float(math.radians(float(params.get("rotation_degrees", 0.0)))); lines.append(f"{var}_uv = mat2(cos({angle}), sin({angle}), -sin({angle}), cos({angle})) * ({var}_uv - 0.5) + 0.5;")
        else:
            time_value = _qt_input(inputs.get("time"), "vec4(tcTime)"); speed = _qt_vec(params.get("speed", [0.1, 0]), 2); lines.append(f"{var}_uv += {speed} * ({time_value}).x;")
        lines.extend([f"{var}_uv += {offset};", f"vec4 {var} = vec4({var}_uv, 0.0, 1.0);"]); return lines
    if kind in {"linear_gradient", "radial_gradient", "angular_gradient"}:
        coord = get("coordinate", None) if "coordinate" in inputs else uv_default; center = _qt_vec(params.get("center", [0.5, 0.5]), 2)
        if kind == "linear_gradient": scalar = f"clamp(dot(({coord}).xy - {center}, normalize({_qt_vec(params.get('axis',[1,0]),2)})) + 0.5, 0.0, 1.0)"
        elif kind == "radial_gradient": scalar = f"clamp(length(({coord}).xy - {center}) / max({_qt_float(params.get('radius',0.5))},0.00001), 0.0, 1.0)"
        else: scalar = f"fract(atan(({coord}).y-{center}.y, ({coord}).x-{center}.x) / 6.2831853 + 1.0)"
        return [f"vec4 {var} = vec4({scalar});"]
    if kind == "ramp": return [f"vec4 {var} = {_qt_var('ramp_' + node['id'])}(({get('value')}).x);"]
    if kind in {"checker", "brick", "dots", "hexagons"}:
        coord = get("coordinate", None) if "coordinate" in inputs else uv_default; scale = _qt_float(params.get("scale", 8.0)); local = f"({coord}).xy * {scale}"
        if kind == "checker": scalar = f"mod(floor(({local}).x)+floor(({local}).y),2.0)"
        elif kind == "brick": scalar = f"step({_qt_float(params.get('mortar',0.06))},fract(({local}).x+mod(floor(({local}).y),2.0)*{_qt_float(params.get('offset',0.5))})) * step({_qt_float(params.get('mortar',0.06))},fract(({local}).y))"
        elif kind == "dots": scalar = f"1.0-step({_qt_float(params.get('radius',0.28))},length(fract({local})-0.5))"
        else: scalar = f"clamp(1.0-length(fract({local})-0.5)*1.8,0.0,1.0)"
        return [f"vec4 {var} = vec4({scalar});"]
    if kind == "wave":
        clock = _qt_input(inputs.get("time"), "vec4(tcTime)")
        coord = get("coordinate", None) if "coordinate" in inputs else uv_default; frequency = _qt_float(params.get("frequency", 8.0)); phase = _qt_float(params.get("phase", 0.0)); speed = _qt_float(params.get("speed", 0.0)); signal = f"length(({coord}).xy-0.5)" if params.get("mode") == "rings" else f"({coord})[{max(0,min(1,int(params.get('axis',0))))}]"; return [f"vec4 {var} = vec4(sin(({signal}*{frequency}+{phase}+({clock}).x*{speed})*6.2831853)*0.5+0.5);"]
    if kind in {"value_noise", "gradient_noise", "voronoi", "fbm", "turbulence", "ridged"}:
        coord = get("coordinate", None) if "coordinate" in inputs else uv_default; p = f"({coord}).xy*{_qt_float(params.get('scale',5.0))}"; seed = _qt_float(params.get("seed",0))
        if kind == "value_noise": scalar = f"tc_value_noise({p},{seed})"
        elif kind == "gradient_noise": scalar = f"tc_gradient_noise({p},{seed})"
        elif kind == "voronoi": scalar = f"tc_voronoi({p},{seed})"
        else: scalar = f"tc_fractal({p},{seed},{max(1,min(12,int(params.get('octaves',5))))},{_qt_float(params.get('lacunarity',2.0))},{_qt_float(params.get('gain',0.5))},{0 if kind=='fbm' else (1 if kind=='turbulence' else 2)})"
        return [f"vec4 {var} = vec4({scalar});"]
    if kind in {"add", "subtract", "multiply", "power", "mix", "overlay"}:
        a, b = get("a", 0.0), get("b", 0.0)
        if kind == "add": expression = f"{a}+{b}"
        elif kind == "subtract": expression = f"{a}-{b}"
        elif kind == "multiply": expression = f"{a}*{b}"
        elif kind == "power": expression = f"pow(max({get('value',0.0)},vec4(0.0)),{get('exponent',1.0)})"
        elif kind == "mix": expression = f"mix({a},{b},clamp({get('factor',0.5)},0.0,1.0))"
        else: expression = f"mix(2.0*{a}*{b},1.0-2.0*(1.0-{a})*(1.0-{b}),step(vec4(0.5),{a}))"
        return [f"vec4 {var} = {expression};"]
    value = get("value", 0.0)
    if kind == "invert": expression = f"1.0-{value}"
    elif kind == "clamp": expression = f"clamp({value},vec4({_qt_float(params.get('minimum',0))}),vec4({_qt_float(params.get('maximum',1))}))"
    elif kind == "smoothstep": expression = f"smoothstep(vec4({_qt_float(params.get('edge0',0.25))}),vec4({_qt_float(params.get('edge1',0.75))}),{value})"
    else:
        low, high = _qt_float(params.get("input_min",0)), _qt_float(params.get("input_max",1)); out_low, out_high = _qt_float(params.get("output_min",0)), _qt_float(params.get("output_max",1)); expression = f"(({value}-vec4({low}))/max(vec4({high}-{low}),vec4(0.00001)))*({out_high}-{out_low})+{out_low}"
    return [f"vec4 {var} = {expression};"]


def _qt_ramp_function(node: dict[str, Any]) -> str:
    points = sorted(node["parameters"].get("points") or [[0,[0,0,0,1]],[1,[1,1,1,1]]], key=lambda item: float(item[0]))
    name = _qt_var("ramp_" + node["id"]); lines = [f"vec4 {name}(float t) {{", f"    vec4 result = {_qt_vec(points[0][1],4)};"]
    for index in range(len(points)-1):
        start, end = _qt_float(points[index][0]), _qt_float(points[index+1][0]); a, b = _qt_vec(points[index][1],4), _qt_vec(points[index+1][1],4); lines.append(f"    result = mix(result, mix({a}, {b}, clamp((t-({start}))/({end}-({start})),0.0,1.0)), step({start}, t));")
    lines.extend(["    return result;", "}"]); return "\n".join(lines)


__all__ = ["NODE_SPECS", "PROCEDURAL_SHADER_SCHEMA", "ShaderNodeSpec", "compile_procedural_shader_graph", "lower_qt_quick3d_shader",
           "normalize_procedural_shader_graph", "procedural_shader_presets", "render_procedural_preview",
           "shader_node_catalog", "validate_procedural_shader_graph", "render_procedural_channels",
           "surface_texture_graph", "bake_procedural_textures", "blend_procedural_layers"]
