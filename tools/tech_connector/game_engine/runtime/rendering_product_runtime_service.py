"""Portable, deterministic execution semantics for first-class rendering products."""

from __future__ import annotations

from copy import deepcopy
import math
from typing import Any, Mapping


def execute_rendering_product(
    type_id: str, properties: Mapping[str, Any], context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    values = deepcopy(dict(properties or {}))
    runtime = deepcopy(dict(context or {}))
    handlers = {
        "tc.material_function": _graph_product,
        "tc.shader_function": _graph_product,
        "tc.material_parameter_collection": _parameters,
        "tc.texture_2d": _texture_2d,
        "tc.texture_cube": _texture_cube,
        "tc.texture_array": _texture_array,
        "tc.volume_texture": _volume_texture,
        "tc.virtual_texture": _virtual_texture,
        "tc.render_target": _render_target,
        "tc.texture_atlas": _texture_atlas,
        "tc.channel_pack": _channel_pack,
        "tc.color_lut": _color_lut,
        "tc.environment_hdri": _environment,
        "tc.light_profile": _light_profile,
        "tc.decal_material": _graph_product,
        "tc.post_process_material": _graph_product,
        "tc.light_function": _graph_product,
        "tc.render_pipeline_profile": _render_pipeline,
        "tc.color_management_profile": _color_management,
        "tc.shader_library": _shader_library,
        "tc.bake_set": _bake_set,
    }
    resolved = str(type_id).casefold()
    handler = handlers.get(resolved)
    if handler is None:
        raise ValueError(f"No portable rendering runtime is registered for {type_id}.")
    result = handler(values, runtime)
    return {
        "schema": "tech_connector.rendering_product_execution.v1",
        "type_id": resolved,
        "status": "succeeded",
        "runtime_state": runtime,
        **result,
    }


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def _map_binary(first: Any, second: Any, operation: str) -> Any:
    if isinstance(first, (list, tuple)) or isinstance(second, (list, tuple)):
        left = list(first) if isinstance(first, (list, tuple)) else [first]
        right = list(second) if isinstance(second, (list, tuple)) else [second]
        count = max(len(left), len(right)); left += [left[-1] if left else 0.0] * (count - len(left)); right += [right[-1] if right else 0.0] * (count - len(right))
        return [_map_binary(a, b, operation) for a, b in zip(left, right)]
    a, b = _number(first), _number(second)
    return a + b if operation == "add" else a * b


def _evaluate_graph(graph: Mapping[str, Any], inputs: Mapping[str, Any]) -> dict[str, Any]:
    state = deepcopy(dict(inputs)); outputs: dict[str, Any] = {}
    for index, source in enumerate(graph.get("nodes") or ()):
        if not isinstance(source, Mapping):
            continue
        node = dict(source); node_id = str(node.get("id") or node.get("name") or f"node_{index}")
        operation = str(node.get("operation") or node.get("type") or "constant").casefold()
        def resolve(key: str, default: Any = 0.0) -> Any:
            value = node.get(key, default)
            return state.get(str(value)[1:], default) if isinstance(value, str) and value.startswith("$") else value
        if operation in {"input", "parameter"}: result = state.get(str(node.get("name") or node_id), resolve("default"))
        elif operation in {"add", "multiply"}: result = _map_binary(resolve("a"), resolve("b"), operation)
        elif operation == "lerp":
            alpha = max(0.0, min(1.0, _number(resolve("alpha"))))
            result = _map_binary(_map_binary(resolve("a"), 1.0 - alpha, "multiply"), _map_binary(resolve("b"), alpha, "multiply"), "add")
        elif operation == "clamp": result = max(_number(resolve("minimum")), min(_number(resolve("maximum", 1.0)), _number(resolve("value"))))
        elif operation in {"output", "return"}: result = resolve("value", state.get(str(node.get("source") or ""), 0.0))
        else: result = resolve("value", node.get("default", 0.0))
        state[node_id] = deepcopy(result)
        if operation in {"output", "return"}: outputs[str(node.get("name") or "result")] = deepcopy(result)
    if not outputs and state:
        outputs["result"] = deepcopy(state[next(reversed(state))])
    return outputs


def _graph_product(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    outputs = _evaluate_graph(dict(values.get("graph") or {}), dict(runtime.get("inputs") or {}))
    runtime["graph_outputs"] = deepcopy(outputs)
    return {"outputs": outputs, "render_state": {key: deepcopy(values[key]) for key in ("blend_mode", "stage", "priority", "sort_order", "domain", "scale") if key in values}}


def _parameters(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    overrides = dict(runtime.get("overrides") or {})
    parameters = {str(row.get("name")): deepcopy(overrides.get(str(row.get("name")), row.get("default"))) for row in values.get("parameters") or () if isinstance(row, Mapping) and row.get("name")}
    runtime["material_parameters"] = deepcopy(parameters)
    return {"parameters": parameters, "update_frequency": str(values.get("update_frequency") or "per_frame")}


def _dimensions(values: Mapping[str, Any], count: int) -> list[int]:
    row = list(values.get("dimensions") or ()); row += [1] * (count - len(row))
    return [max(1, int(value)) for value in row[:count]]


def _sample_grid(pixels: Any, dimensions: list[int], coordinates: list[float]) -> Any:
    if not isinstance(pixels, (list, tuple)) or not pixels: return None
    indexes = [max(0, min(size - 1, int(round(max(0.0, min(1.0, coordinate)) * (size - 1))))) for size, coordinate in zip(dimensions, coordinates)]
    flat = indexes[0]
    if len(indexes) == 2: flat = indexes[1] * dimensions[0] + indexes[0]
    if len(indexes) == 3: flat = (indexes[2] * dimensions[1] + indexes[1]) * dimensions[0] + indexes[0]
    return deepcopy(pixels[min(flat, len(pixels) - 1)])


def _texture_2d(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    dimensions = _dimensions(values, 2); uv = list(runtime.get("uv") or (0.0, 0.0)); uv += [0.0] * (2 - len(uv))
    return {"dimensions": dimensions, "sample": _sample_grid(runtime.get("pixels"), dimensions, uv[:2]), "uv": uv[:2], "format": str(values.get("format") or "rgba8")}


def _texture_cube(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    direction = [float(value) for value in list(runtime.get("direction") or (0, 0, 1))[:3]]; direction += [0.0] * (3 - len(direction))
    axis = max(range(3), key=lambda i: abs(direction[i])); face = ("px", "py", "pz")[axis] if direction[axis] >= 0 else ("nx", "ny", "nz")[axis]
    return {"face": face, "direction": direction, "resolution": max(1, int(values.get("resolution") or 1)), "irradiance_ready": bool(values.get("generate_irradiance")), "reflection_ready": bool(values.get("generate_reflection"))}


def _texture_array(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    layers = list(values.get("layers") or ()); layer = max(0, min(len(layers) - 1, int(runtime.get("layer", 0)))) if layers else 0
    return {"layer_count": len(layers), "selected_layer": layer, "asset_id": deepcopy(layers[layer]) if layers else None, "dimensions": _dimensions(values, 2)}


def _volume_texture(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    dimensions = _dimensions(values, 3); uvw = list(runtime.get("uvw") or (0, 0, 0)); uvw += [0.0] * (3 - len(uvw))
    return {"dimensions": dimensions, "sample": _sample_grid(runtime.get("voxels"), dimensions, uvw[:3]), "uvw": uvw[:3], "address_mode": str(values.get("address_mode") or "clamp")}


def _virtual_texture(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    tile = max(1, int(values.get("tile_size") or 1)); dimensions = list(runtime.get("source_dimensions") or (tile, tile)); dimensions += [tile] * (2 - len(dimensions)); uv = list(runtime.get("uv") or (0, 0)); uv += [0.0] * (2 - len(uv))
    page = [min(max(0, math.ceil(int(dimensions[i]) / tile) - 1), int(max(0.0, min(0.999999, float(uv[i]))) * math.ceil(int(dimensions[i]) / tile))) for i in range(2)]
    return {"page": page, "tile_size": tile, "page_count": [math.ceil(int(value) / tile) for value in dimensions[:2]], "cache_mb": int(values.get("cache_mb") or 0)}


def _render_target(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    descriptor = {"dimensions": _dimensions(values, 2), "format": str(values.get("format") or "rgba8"), "samples": max(1, int(values.get("samples") or 1)), "usage": list(values.get("usage") or ()), "clear_value": deepcopy(values.get("clear_value"))}
    runtime["render_target"] = deepcopy(descriptor); return {"descriptor": descriptor, "allocation_bytes": descriptor["dimensions"][0] * descriptor["dimensions"][1] * 4 * descriptor["samples"]}


def _texture_atlas(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    padding = max(0, int(values.get("padding") or 0)); maximum = max(1, int(values.get("maximum_size") or 1)); dimensions = dict(runtime.get("entry_dimensions") or {}); x = y = row_height = 0; placements = []
    for index, source in enumerate(values.get("entries") or ()):
        row = dict(source) if isinstance(source, Mapping) else {"asset_id": source}; key = str(row.get("name") or row.get("asset_id") or f"entry_{index}"); size = list(row.get("dimensions") or dimensions.get(key) or (1, 1)); width, height = max(1, int(size[0])), max(1, int(size[1]))
        if x and x + width + padding > maximum: x = 0; y += row_height + padding; row_height = 0
        placements.append({"name": key, "asset_id": str(row.get("asset_id") or ""), "rect": [x, y, width, height]}); x += width + padding; row_height = max(row_height, height)
    used = [max((row["rect"][0] + row["rect"][2] for row in placements), default=0), max((row["rect"][1] + row["rect"][3] for row in placements), default=0)]
    return {"placements": placements, "used_dimensions": used, "fits": used[0] <= maximum and used[1] <= maximum}


def _channel_pack(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    samples = dict(runtime.get("samples") or {}); channels = dict(values.get("channels") or {}); packed = []
    for channel in "rgba":
        source = channels.get(channel); key = str(dict(source).get("asset_id") or dict(source).get("value") or channel) if isinstance(source, Mapping) else str(source or channel)
        packed.append(_number(samples.get(key, source if isinstance(source, (int, float)) else 1.0 if channel == "a" else 0.0)))
    return {"sample": packed, "dimensions": _dimensions(values, 2), "format": str(values.get("format") or "rgba8")}


def _color_lut(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    color = [max(0.0, min(1.0, _number(value))) for value in list(runtime.get("color") or (0, 0, 0))[:3]]; color += [0.0] * (3 - len(color)); size = max(2, int(values.get("size") or 2)); samples = list(values.get("values") or ())
    index = [min(size - 1, int(round(value * (size - 1)))) for value in color]; flat = (index[2] * size + index[1]) * size + index[0]
    result = deepcopy(samples[flat]) if flat < len(samples) else color
    return {"input": color, "output": result, "index": index}


def _environment(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    yaw = math.radians(float(values.get("rotation") or 0.0)); direction = list(runtime.get("direction") or (0, 0, 1)); direction += [0.0] * (3 - len(direction)); rotated = [direction[0] * math.cos(yaw) - direction[2] * math.sin(yaw), direction[1], direction[0] * math.sin(yaw) + direction[2] * math.cos(yaw)]
    return {"sample_direction": rotated, "intensity_scale": 2.0 ** float(values.get("exposure") or 0.0), "lighting_ready": bool(values.get("generate_lighting")), "projection": str(values.get("projection") or "latlong")}


def _light_profile(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    samples = [float(value) for value in values.get("samples") or ()]; angle = max(0.0, min(180.0, float(runtime.get("angle_degrees", 0.0)))); position = angle / 180.0 * max(0, len(samples) - 1); low = int(math.floor(position)); high = min(len(samples) - 1, low + 1); alpha = position - low; intensity = (samples[low] * (1 - alpha) + samples[high] * alpha) if samples else 1.0
    return {"angle_degrees": angle, "intensity": intensity * float(values.get("brightness_scale") or 1.0), "sample_count": len(samples)}


def _render_pipeline(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    passes = [deepcopy(dict(row)) for row in values.get("passes") or () if isinstance(row, Mapping) and bool(row.get("enabled", True))]; names = [str(row.get("name") or f"pass_{index}") for index, row in enumerate(passes)]
    runtime["render_passes"] = deepcopy(names); return {"renderer": str(values.get("renderer") or "deferred"), "passes": passes, "execution_order": names, "features": deepcopy(dict(values.get("features") or {}))}


def _color_management(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    color = [_number(value) for value in list(runtime.get("color") or (0, 0, 0))[:3]]; color += [0.0] * (3 - len(color)); display = str(values.get("display") or "sRGB").casefold()
    converted = [12.92 * value if value <= 0.0031308 else 1.055 * max(value, 0.0) ** (1 / 2.4) - 0.055 for value in color] if "srgb" in display else color
    return {"input": color, "display_color": converted, "config": str(values.get("config") or ""), "working_space": str(values.get("working_space") or "")}


def _shader_library(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    roots = list(map(str, values.get("root_asset_ids") or ())); platforms = list(map(str, values.get("platforms") or ("desktop",))); qualities = list(map(str, values.get("quality_levels") or ("high",)))
    permutations = [{"root_asset_id": root, "platform": platform, "quality": quality} for root in roots for platform in platforms for quality in qualities]
    return {"permutations": permutations, "permutation_count": len(permutations), "filter": deepcopy(dict(values.get("permutation_filter") or {}))}


def _bake_set(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    resolution = list(values.get("resolution") or (1, 1)); resolution += [1] * (2 - len(resolution)); jobs = [{"name": str(row.get("name") or f"output_{index}"), "format": str(row.get("format") or "rgba8"), "color_space": str(row.get("color_space") or "linear"), "dimensions": [int(resolution[0]), int(resolution[1])], "samples": int(values.get("samples") or 1)} for index, row in enumerate(values.get("outputs") or ()) if isinstance(row, Mapping)]
    runtime["bake_jobs"] = deepcopy(jobs); return {"jobs": jobs, "job_count": len(jobs), "padding": int(values.get("padding") or 0)}


__all__ = ["execute_rendering_product"]
