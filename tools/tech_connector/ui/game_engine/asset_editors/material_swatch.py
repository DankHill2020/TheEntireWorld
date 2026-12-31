"""Small, renderer-independent CPU swatch for Garden's material editor.

Preview the same procedural maps a bake produces. Shading is an approximation
for editing under several lights. The native renderer evaluates scene lighting.
"""

from __future__ import annotations

from functools import lru_cache
import math

import numpy as np
from PySide6.QtGui import QImage

from tech_connector.game_engine.rendering.surface_authoring import normalized_detail


# Key direction, direct color and hemispheric fill in linear space.
_LIGHTS = {
    "Studio": ((-.46, .62, .63), (1.42, 1.34, 1.27), (.17, .2, .26)),
    "Neutral": ((.0, .23, .97), (.9, .9, .9), (.35, .35, .35)),
    "Night": ((.64, .57, -.51), (.33, .54, 1.85), (.055, .075, .16)),
    "Outdoor": ((.28, .86, .43), (1.65, 1.38, .96), (.24, .36, .48)),
    "Grazing": ((-.98, .16, .07), (1.66, 1.59, 1.51), (.11, .11, .13)),
}


def _linear(encoded):
    return np.where(encoded <= .04045, encoded / 12.92, ((encoded + .055) / 1.055) ** 2.4)


def _rgb(color):
    return _linear(np.asarray(list(bytes.fromhex(color.lstrip("#"))), dtype=np.float32) / 255.)


def _unit(v):
    return v / np.sqrt(np.maximum(1.e-8, np.sum(v * v, axis=-1, keepdims=True)))


def _dot(v, direction):
    return np.sum(v * direction, axis=-1, keepdims=True)


@lru_cache(maxsize=4)
def _geometry(shape, size):
    """Orthographic surface points, normals, UV coordinates and coverage."""
    axis = (np.arange(size, dtype=np.float32) + .5) * (2.2 / size) - 1.1
    x, y = np.meshgrid(axis, -axis)
    zero = np.zeros_like(x)
    if shape == "Plane":
        mask = (np.abs(x) < 1.) & (np.abs(y) < 1.)
        n = np.stack((zero, zero, zero + 1), axis=-1)
        u, v = x, -y
        xyz = np.stack((x, y, zero), axis=-1)
    elif shape == "Pool":
        # An inclined UV card reveals reflections at a lower viewing angle.
        u, v = x, -y / .6
        mask = (np.abs(u) < 1.) & (np.abs(v) < 1.)
        n = np.stack((zero, zero + .8, zero + .6), axis=-1)
        xyz = np.stack((x, y, v * .8), axis=-1)
    elif shape == "Cube":
        # Intersect view rays with the front-facing planes of an oriented box.
        a, b = math.radians(32), math.radians(-19)
        ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
        rotation = np.array([[ca, 0, sa], [sa * sb, cb, -ca * sb], [-sa * cb, sb, ca * cb]], np.float32)
        origins = np.stack((x, y, zero), axis=-1) @ rotation
        front = rotation[2]
        z = (.67 * np.sign(front) - origins) / front
        face = z.argmin(axis=2)
        xyz = np.stack((x, y, z.min(axis=2)), axis=-1)
        point = (origins + z.min(axis=2, keepdims=True) * front) / .67
        mask = np.max(np.abs(point), axis=-1) < 1.0001
        n = (rotation.T * np.sign(front)[:, None])[face]
        u = np.where(face == 0, point[:, :, 2], point[:, :, 0])
        v = np.where(face == 1, point[:, :, 2], -point[:, :, 1])
    else:
        r2 = x*x + y*y
        z = np.sqrt(np.maximum(0., 1. - r2))
        mask = r2 <= 1.
        n = xyz = np.stack((x, y, z), axis=-1)
        u = np.arctan2(x, z) * (2. / np.pi)
        v = -np.arcsin(np.clip(y, -1., 1.)) * (2. / np.pi)
    return n[mask], (v[mask] + 1.) * .5, (u[mask] + 1.) * .5, mask, xyz[mask]


def _shade(properties, channels, shape, light, size):
    detail = normalized_detail(properties.get("surface_detail") or {})
    n, v, u, mask, _ = _geometry(shape, size)
    dimension = channels["base_color"].shape[0]
    iy, ix = [np.clip((coord * dimension).astype(np.int32), 0, dimension - 1) for coord in (v, u)]
    base = _linear(channels["base_color"][iy, ix, :3])
    rough = np.clip(channels["roughness"][iy, ix, None], .045, 1.)
    metal = channels["metalness"][iy, ix, None]
    tile_n = channels["normal"][iy, ix, :3] * 2. - 1.
    tangent = _unit(np.column_stack([n[:, 2], np.zeros_like(u), -n[:, 0]]))
    bitangent = np.cross(tangent, n)
    n = _unit(tangent * tile_n[:, :1] + bitangent * tile_n[:, 1:2] + n * tile_n[:, 2:3])
    key, color, ambient = (np.array(a, np.float32) for a in _LIGHTS.get(light, _LIGHTS["Studio"]))
    key = _unit(key)
    half = _unit(key + np.array([0, 0, 1], np.float32))
    ndl = _dot(n, key)
    ndv = np.clip(n[:, 2:], 0., 1.)
    ndh = np.clip(_dot(n, half), 0., 1.)
    lit = np.maximum(ndl, 0.)
    # An elliptical highlight makes fiber direction and coating width easy to inspect.
    angle = np.deg2rad(float(detail["angle"]))
    alignment = tangent * math.cos(angle) + bitangent * math.sin(angle)
    stretch = float(properties.get("anisotropy", 0.))
    width = .11 + rough * rough * .75
    major = 1. + 1.8 * abs(stretch)
    aspect = major if stretch >= 0 else 1./major
    h_u = _dot(alignment, half)
    h_v = _dot(np.cross(alignment, n), half)
    spec = np.exp(-((h_u / aspect)**2 + (h_v * aspect)**2) / width**2) * ndh
    fresnel = ((float(properties.get("ior", 1.5)) - 1) / (float(properties.get("ior", 1.5)) + 1)) ** 2
    f0 = fresnel * (1 - metal) + base * metal
    reflected = f0 + (1. - f0) * (1. - ndv) ** 5
    sky = np.clip(.5 + n[:, 1:2] * ndv, 0., 1.)
    environment = ambient * (.7 + sky) + (.55 + .4 * metal) * sky**3
    response = base * (1. - metal) * (ambient + color * lit * .82)
    response += reflected * (spec * color * (1.8 - rough) + environment * (1. - .6 * rough))
    if detail["family"] == "skin" or properties.get("shading_model") in ("subsurface", "subsurface_profile"):
        weight = float(detail["scatter"]) + float(properties.get("subsurface_weight", 0.))
        tint = _rgb(properties.get("subsurface_color") or "#ff8a71")
        response += base * tint * color * min(weight, 1.) * np.maximum(.5 - ndl, 0.) * (1. - .6*detail["thickness"])
    sheen = min(1., detail["fuzz"] + float(properties.get("sheen", 0.)))
    response += sheen * (base + .32) * (1. - ndv)**2 * (.3 + lit)
    coat = min(1., float(properties.get("clear_coat", 0.)) + detail["wetness"] * .5)
    coat_width = .07 + float(properties.get("clear_coat_roughness", .1)) * .5
    response += coat * color * ndh**(2. / coat_width**2) * .6
    if properties.get("shading_model") == "unlit":
        response = base.copy()

    if detail["toon"] > 0:
        cuts = max(1, int(detail["bands"]) - 1)
        level = lit * cuts
        width = max(.005, detail["softness"] * .5)
        band = np.floor(level)
        amount = np.clip((level-band-.5) / width, -1., 1.)
        stepped = (band + (amount + 1.) * .5) / cuts
        stepped = np.clip(stepped, 0., 1.)
        style = base * (stepped * color + (1.-stepped) * _rgb(detail["shadow_color"]))
        style += detail["highlight"] * (spec > .45) * color
        response += (style - response) * detail["toon"]
    response += detail["rim"] * (1. - ndv)**3 * color
    if detail["halftone"]:
        pitch = 2. * np.pi * 30.
        dot = (np.sin(v*pitch) * np.sin(u*pitch))[:, None]
        response *= 1. - .82 * detail["halftone"] * (dot > lit)
    response *= 1. - detail["ink"] * (ndv < .24)
    response += _rgb(properties.get("emissive_color") or "#000000") * float(properties.get("emissive_intensity", 0.))
    if "emissive" in channels:
        response += _linear(channels["emissive"][iy, ix, :3])
    canvas = np.zeros((size, size, 4), dtype=np.float32)
    canvas[mask, :3] = response
    if "opacity" in channels:
        canvas[mask, 3] = channels["opacity"][iy, ix]
    else:
        canvas[mask, 3] = 1. - float(properties.get("transmission", 0.)) * (
            1. - float(properties.get("opacity", 1.))) * np.clip(ndv[:, 0] * 1.2, 0., 1.)
    return canvas


def _mask_values(properties, layer, shape, size, time):
    """Approximate geometric inputs on the swatch. Stateful field history lives in the player."""
    from tech_connector.game_engine.rendering.material_layers import effective_layer, sample_mask

    layer = effective_layer(properties, layer)
    if shape is None:
        v, u = (np.indices((size, size), dtype=np.float32) + .5) / size
        return np.broadcast_to(sample_mask(layer, u, v, time), u.shape)
    n, v, u, inside, point = _geometry(shape, size)
    weights = np.zeros((size, size), dtype=np.float32)
    delta = point - np.array([0., 0., 3.], dtype=np.float32)
    weights[inside] = sample_mask(layer, u, v, time, x=point[:, 0], y=point[:, 1], z=point[:, 2],
                                  slope=1. - np.abs(n[:, 1]), facing=np.abs(_dot(n, _unit(delta))[:, 0]),
                                  distance=np.linalg.norm(delta, axis=1))
    return weights


def _surface(values, channel, shape, light, size, time):
    from tech_connector.game_engine.assets.material_asset_service import resolve_surface_graph
    from tech_connector.game_engine.rendering.material_animation import sample_material
    from tech_connector.game_engine.rendering.procedural_shader_service import (
        render_procedural_channels, surface_texture_graph,
    )

    values = resolve_surface_graph(values)
    if values.get("material_animation"):
        values = sample_material(values, time)
    graph = surface_texture_graph(values, time_seconds=time)
    maps = render_procedural_channels(graph, width=size, height=size, time_seconds=time)
    if channel == "lit":
        return _shade(values, maps, shape, light, size)
    pixels = np.ones((size, size, 4), dtype=np.float32)
    if channel in maps:
        data = maps[channel]
        pixels[..., :3] = data[..., None] if data.ndim == 2 else data[..., :3]
    elif channel == "opacity":
        pixels[..., :3] = float(values.get("opacity", 1.))
    elif channel == "emissive":
        pixels[..., :3] = 0.
    return pixels


def _composite(values, channel, shape, light, size, time):
    """Data channels use the bake graph. Lit swatches shade every pass before blending."""
    from tech_connector.game_engine.rendering.material_layers import LAYER_KEYS, compiled_layers

    if channel != "lit" or not values.get("material_layers"):
        return _surface(values, channel, shape, light, size, time)

    base = {key: value for key, value in values.items() if key not in LAYER_KEYS}
    pixels = _surface(base, channel, shape, light, size, time)
    for layer in compiled_layers(values, include_source=True):
        coverage = 1.
        for mask in layer["masks"]:
            coverage = coverage * _mask_values({}, mask, shape, size, time)
        if not np.any(coverage):
            continue
        top = _surface(layer["source"], channel, shape, light, size, time)
        alpha = coverage[..., None] * top[..., 3:]
        remaining = pixels[..., 3:] * (1. - alpha)
        pixels[..., 3:] = alpha + remaining
        pixels[..., :3] = (top[..., :3] * alpha + pixels[..., :3] * remaining) / np.maximum(pixels[..., 3:], 1e-8)
    return pixels


def render_swatch(values, channel, size, *, time_seconds=0., layer_preview=("All", -1)):
    """Blend lit surfaces before display mapping. Inspect data channels in UV space."""
    mode, index = layer_preview
    shape = values.get("preview_mesh", "Sphere") if channel == "lit" else None
    if mode == "Mask":
        mask = _mask_values(values, values["material_layers"][index], None, size, time_seconds)
        pixels = np.ones((size, size, 4), dtype=np.float32)
        pixels[..., :3] = mask[..., None]
    else:
        source = values["material_layers"][index]["surface"] if mode == "Solo" else values
        pixels = _composite(source, channel, shape, values.get("preview_environment"), size, time_seconds)
        if channel == "lit":
            rgb = np.maximum(0., pixels[..., :3] * 2.**float(values.get("preview_exposure", 0.)))
            rgb = rgb / (1. + .55 * rgb)
            pixels[..., :3] = np.where(rgb <= .0031308, rgb * 12.92, 1.055 * rgb ** (1/2.4) - .055)
        else:
            pixels[..., 3] = 1.
    rgba = np.ascontiguousarray(np.clip(pixels*255. + .5, 0., 255.), dtype=np.uint8)
    return QImage(rgba.data, size, size, rgba.strides[0], QImage.Format_RGBA8888).copy()
