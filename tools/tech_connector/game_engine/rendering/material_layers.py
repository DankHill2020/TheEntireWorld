"""Compile artist mask expressions into data for the Garden pixel shader and UV field solver.

Only the expression nodes below are legal. Graphs never execute Python or inject
source into a shader. Instructions address earlier rows, so common subexpressions
such as a moving wave front cost one evaluation per pixel.
"""
from __future__ import annotations

import ast
import math
from collections.abc import Mapping

_FIELDS = {"volume_density": 27, "volume_heat": 28}
_INPUTS = ("u", "v", "time", "x", "y", "z", "slope", "facing", "distance")
_FUNCTIONS = {
    "min": (14, 2), "max": (15, 2), "abs": (16, 1), "sin": (17, 1), "cos": (18, 1),
    "saturate": (19, 1), "smoothstep": (20, 3), "mix": (21, 3), "noise": (22, 2),
    "floor": (23, 1), "fract": (24, 1), "step": (25, 2), "field": (26, 2),
}
_BINARY = {ast.Add: 10, ast.Sub: 11, ast.Mult: 12, ast.Div: 13}
LAYER_KEYS = ("material_layers", "material_layer_parameters", "material_layer_functions")


def mask_language():
    from .material_shader import SHADER_INPUTS

    return {
        "shader_inputs": dict(SHADER_INPUTS),
        "volume_inputs": "Normalized world samples from the level volume, zero outside its bounds.",
        "inputs": [*_INPUTS, *_FIELDS], "functions": {k: spec[1] for k, spec in _FUNCTIONS.items()},
        "operators": ["+", "-", "*", "/"], "max_instructions_per_draw": 64,
        "layer": {"name": "Top coat", "surface": {"base_color": "#aaccff"},
                  "mask": "smoothstep(0.1, 0.9, u)", "weight": 1., "enabled": True},
        "state": {"resolution": 64, "source": "smoothstep(0.3,0.5,v + 0.2*sin(time))",
                  "decay": .4, "flow": [0., .05]},
        "state_input": "field(u,v) reads this layer's stored coverage. Optional initial values are row-major.",
    }


def _number(value, low=-1e8, high=1e8):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"Expected a finite layer value from {low:g} to {high:g}.")
    return float(value)


def effective_layer(properties, layer):
    if not isinstance(layer, Mapping):
        raise ValueError("Each material layer must be an object.")
    result = dict(layer)
    for key in ("parameters", "functions"):
        defaults = properties.get("material_layer_" + key, {})
        local = layer.get(key, {})
        if not isinstance(defaults, Mapping) or not isinstance(local, Mapping):
            raise ValueError(f"Layer {key} must be a dictionary.")
        result[key] = {**defaults, **local}
    return result


def _parse(source):
    if not isinstance(source, str) or not source.strip() or len(source) > 4096:
        raise ValueError("Enter a mask expression of 1–4096 characters.")
    try:
        return ast.parse(source.strip(), mode="eval").body
    except (SyntaxError, RecursionError, ValueError) as exc:
        raise ValueError(f"Invalid mask syntax in {source[:80]!r}.") from exc


def _program(layer, source, *, field_source=False):
    params = {name: _number(value) for name, value in layer.get("parameters", {}).items()}
    functions = layer.get("functions", {})
    if params.keys() & functions.keys():
        raise ValueError("Use distinct names for parameters and functions.")
    symbols = set(params) | set(functions)
    if any(not isinstance(n, str) or not n.isidentifier() or n in _INPUTS or n in _FIELDS or n in _FUNCTIONS for n in symbols):
        raise ValueError("Choose identifiers distinct from mask functions and coordinates.")
    slots = {k:i for i,k in enumerate(sorted((layer.get("animation") or {}).get("tracks", {})), 1)}
    code, lookup, named = [], {}, {}
    visiting = set()

    def emit(op, *args):
        row = (op, *args, *([0] * (3 - len(args))))
        if row not in lookup:
            if len(code) >= 64:
                raise ValueError("A D3D11 mask supports 64 instructions. Simplify or bake part of this expression.")
            lookup[row] = len(code)
            code.append(row)
        return lookup[row]

    def visit(node):
        if isinstance(node, ast.Constant):
            return emit(0, _number(node.value))
        if isinstance(node, ast.Name):
            key = node.id
            if key in _FIELDS:
                if field_source:
                    raise ValueError("World volume samples require a surface point. Use them in the mask.")
                return emit(_FIELDS[key])
            if key in _INPUTS:
                if field_source and key not in ("u", "v", "time"):
                    raise ValueError("UV field sources can only use u, v, time and numeric parameters.")
                return emit(_INPUTS.index(key)+1)
            if key in params:
                return emit(0, params[key], slots.get("parameters."+key, 0))
            if key in visiting:
                raise ValueError(f"Function cycle through {key!r}.")
            if key not in functions:
                raise ValueError(f"Unknown mask symbol {key!r}.")
            if key not in named:
                visiting.add(key)
                named[key] = visit(_parse(functions[key]))
                visiting.remove(key)
            return named[key]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return emit(11, emit(0, 0.), visit(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            return emit(_BINARY[type(node.op)], visit(node.left), visit(node.right))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = node.func.id
            if name in _FUNCTIONS:
                op, count = _FUNCTIONS[name]
                if node.keywords or len(node.args) != count:
                    raise ValueError(f"{name} takes {count} positional arguments.")
                if op == 26 and (field_source or not layer.get("state")):
                    raise ValueError("field(u, v) needs a state and cannot drive its own source.")
                return emit(op, *(visit(a) for a in node.args))
        raise ValueError("Use numeric inputs, named functions, + - * / or a supported mask function.")

    try:
        index = visit(_parse(source))
        weight = _number(layer.get("weight", 1.), 0, 1)
        if not field_source and (weight != 1. or "weight" in slots):
            index = emit(12, emit(19, index), emit(0, weight, slots.get("weight", 0)))
    except RecursionError as exc:
        raise ValueError("This mask is too deeply nested.") from exc
    return [list(row) for row in code[:index+1]]


def _state(layer):
    state = layer.get("state")
    if state is None:
        return None
    if not isinstance(state, Mapping) or set(state) - {"source", "resolution", "flow", "decay", "initial"}:
        raise ValueError("A surface field needs a UV source, resolution, flow, decay or initial values.")
    side = state.get("resolution", 64)
    if type(side) is not int or not 2 <= side <= 256:
        raise ValueError("Set the field resolution between 2 and 256.")
    initial = state.get("initial", [])
    if not isinstance(initial, (list, tuple)) or (initial and len(initial) != side*side):
        raise ValueError("A painted mask needs one number per UV texel.")
    flow = state.get("flow", [0., 0.])
    if not isinstance(flow, (list, tuple)) or len(flow) != 2:
        raise ValueError("Set UV flow in units per second [du, dv].")
    return dict(resolution=side, flow=[_number(v, -100, 100) for v in flow],
                initial=[_number(v, 0, 1) for v in initial], decay=_number(state.get("decay", 0.), 0, 1000),
                program=_program(layer, state.get("source", "0"), field_source=True))


def _intersect(parent, code):
    """Apply a group's coverage to each child pass. Child symbols stay local."""
    if not parent:
        return code
    if len(code)+len(parent)+3 > 64:
        raise ValueError("Group and child masks together exceed the 64-instruction draw budget.")
    result = list(parent)
    for op, *args in code:
        count = 0 if op < 10 or op in _FIELDS.values() else 3 if op in (20, 21) else 1 if op in (16,17,18,19,23,24) else 2
        result.append([op, *(v+len(parent) if i < count else v for i,v in enumerate(args))])
    end = len(result)
    return result + [[19, len(parent)-1, 0, 0], [19, end-1, 0, 0], [12, end, end+1, 0]]


def validate_mask(layer):
    """Validate both mask programs and bind each animated input to a separate constant."""
    from .material_animation import normalize_animation

    layer = effective_layer({}, layer)
    clip = normalize_animation(layer.get("animation", {}), dict(layer, surface={}))
    mask = _program(layer, layer.get("mask", "1"))
    state = _state(layer)
    if state and not any(row[0] == 26 for row in mask):
        raise ValueError("Use field(u, v) in the mask to sample the surface state.")
    if clip:
        used = {row[2] for row in mask + (state or {}).get("program", []) if row[0] == 0}
        tracks = {}
        for index, name in enumerate(sorted(clip["tracks"]), 1):
            if index not in used or index > 64:
                raise ValueError(f"Animated input {name!r} must drive this layer's mask or state.")
            tracks[str(index)] = clip["tracks"][name]
        clip["tracks"] = tracks
    return mask, state, clip


def compiled_layers(properties, *, include_source=False, _parent=(), _depth=0):
    """Flatten authored groups to ordered, independently shaded passes on one mesh."""
    from ..assets.material_asset_service import material_finish

    layers = properties.get("material_layers", [])
    if not isinstance(layers, list) or _depth > 32:
        raise ValueError("Use a layer list and avoid recursive groups.")
    result = []
    for i, entry in enumerate(layers, 1):
        layer = effective_layer(properties, entry)
        name = layer.get("name", f"Layer {i}")
        surface = layer.get("surface")
        if not isinstance(name, str) or not name.strip() or not isinstance(surface, Mapping) or not surface:
            raise ValueError(f"Layer {i} needs a name and a surface.")
        if set(layer) - {"name", "surface", "weight", "enabled", "mask", "parameters", "functions", "state", "animation", "shader"}:
            raise ValueError(f"{name} has unknown layer controls.")
        if surface.get("texture_bindings"):
            raise ValueError(f"{name} has bound maps. Put texture bindings on the base or use a painted mask.")
        if type(layer.get("enabled", True)) is not bool:
            raise ValueError(f"{name} needs an on/off switch.")
        try:
            if "shader" in layer:
                from .material_shader import shader_inputs
                shader_inputs(layer["shader"])
            mask, state, clip = validate_mask(layer)
            mask = _intersect(_parent, mask)
            if (state or clip) and surface.get("material_layers"):
                raise ValueError("Attach field history and keyframes to individual passes, not a group mask.")
            source = {k:v for k,v in surface.items() if k not in LAYER_KEYS}
            finish = material_finish(source)
            children = compiled_layers(surface, include_source=include_source, _parent=mask, _depth=_depth+1) if surface.get("material_layers") else []
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from exc
        if layer.get("enabled", True) and (layer.get("weight", 1.) > 0 or clip):
            result.append(dict(name=name, surface=finish, mask=mask, state=state))
            if "shader" in layer:
                result[-1]["shader"] = layer["shader"]
            if clip:
                result[-1]["mask_animation"] = clip
            if include_source:
                layer_mask = {k:v for k,v in layer.items() if k not in ("name", "enabled", "surface", "shader")}
                result[-1].update(source=source, masks=[layer_mask])
                for child in children:
                    child["masks"].insert(0, layer_mask)
            result.extend(children)
    return result


def layer_statistics(properties):
    """Workload counts, independent of render resolution, never inferred GPU timings."""
    layers = compiled_layers(properties)
    fields = [p["state"] for p in layers if p["state"]]
    return {
        "additional_surface_draws": len(layers),
        "mask_instructions": sum(len(p["mask"]) for p in layers),
        "field_texels": sum(f["resolution"]**2 for f in fields),
        "layer_inputs": [
            {"name": p["name"], "mask_instructions": len(p["mask"]),
             "field_side": (p["state"] or {}).get("resolution", 0),
             "animated_mask": bool(p.get("mask_animation")) or any(r[0] == 3 for r in p["mask"])}
            for p in layers
        ],
    }


def sample_uniforms(properties, seconds):
    """Sample nested layer and surface keys without advancing the native UV histories."""
    from ..assets.material_asset_service import resolve_surface_graph
    from .material_animation import sample_material

    resolved = resolve_surface_graph(properties)
    sampled = sample_material(resolved, seconds)
    sampled.pop("graph", None)
    for index, layer in enumerate(sampled.get("material_layers", ())):
        if layer.get("animation"):
            layer = sample_material(effective_layer(sampled, layer), seconds)
            sampled["material_layers"][index] = layer
        layer["surface"] = sample_uniforms(layer["surface"], seconds)
    return sampled


def _noise(np, x, y):
    def hash2(a, b):
        h = a.astype("uint32")*np.uint32(0x8da6b343)+b.astype("uint32")*np.uint32(0xd8163841)+np.uint32(0x9e3779b9)
        h = (h ^ (h >> np.uint32(16))) * np.uint32(0x7feb352d)
        h = (h ^ (h >> np.uint32(15))) * np.uint32(0x846ca68b)
        return ((h ^ (h >> np.uint32(16))) >> np.uint32(8)) / 16777216.
    i, j = np.floor(x), np.floor(y)
    a, b = x-i, y-j
    a, b = a*a*(3-2*a), b*b*(3-2*b)
    return (1-b)*((1-a)*hash2(i,j)+a*hash2(i+1,j))+b*((1-a)*hash2(i,j+1)+a*hash2(i+1,j+1))


def sample_mask(layer, u, v, seconds=0., *, x=0., y=0., z=0., slope=0., facing=1., distance=0.,
                volume_density=0., volume_heat=0.):
    """Evaluate a swatch at the requested instant. Only native playback accumulates history."""
    import numpy as np

    if layer.get("animation"):
        from .material_animation import sample_material
        layer = sample_material(dict(layer, surface={}), seconds)

    def saturate(n):
        return np.clip(n, 0., 1.)

    def divide(a, b):
        return np.where(np.abs(b)<1e-6, 0., a/np.where(np.abs(b)<1e-6, 1., b))

    def smooth(a, b, c):
        t = np.where(a==b, np.greater_equal(c, a)*1., saturate(divide(c-a, b-a)))
        return t*t*(3.-2.*t)

    def field(a, b):
        state = _state(layer)
        a, b = saturate(a), saturate(b)
        current = evaluate(state["program"], a, b)
        if state["initial"]:
            n = state["resolution"]
            grid = np.asarray(state["initial"]).reshape(n, n)
            p, q = a*(n-1), b*(n-1)
            i, j = p.astype(int).clip(0, n-2), q.astype(int).clip(0, n-2)
            tx, ty = p-i, q-j
            painted = ((1-tx)*grid[j,i]+tx*grid[j,i+1])*(1-ty)+((1-tx)*grid[j+1,i]+tx*grid[j+1,i+1])*ty
            current = np.maximum(current, painted*np.exp(-seconds*state["decay"]))
        return current

    unary = {16:np.abs, 17:np.sin, 18:np.cos, 19:saturate, 23:np.floor, 24:lambda a:a-np.floor(a)}
    binary = {10:np.add, 11:np.subtract, 12:np.multiply, 13:divide, 14:np.minimum, 15:np.maximum,
              22:lambda a,b:_noise(np,a,b), 25:lambda a,b:np.greater_equal(b,a)*1., 26:field}

    def evaluate(program, u, v):
        inputs = (u, v, seconds, x, y, z, slope, facing, distance)
        values = []
        with np.errstate(over="ignore", invalid="ignore"):
            for op, a, b, c in program:
                if op == 0:
                    value = np.float64(a)
                elif op < 10:
                    value = np.asarray(inputs[op-1], dtype=float)
                elif op in (27, 28):
                    value = np.asarray(volume_density if op == 27 else volume_heat, dtype=float)
                elif op in unary:
                    value = unary[op](values[a])
                elif op in binary:
                    value = binary[op](values[a], values[b])
                elif op == 20:
                    value = smooth(values[a], values[b], values[c])
                else:
                    value = values[a]+(values[b]-values[a])*values[c]
                values.append(np.where(np.isfinite(value), value, 0.))
        return saturate(values[-1])

    coverage = evaluate(_program(layer, layer.get("mask", "1")), u, v) if layer.get("enabled", True) else 0.
    return np.broadcast_to(coverage, np.broadcast(u,v,coverage).shape).astype(np.float32, copy=False)
