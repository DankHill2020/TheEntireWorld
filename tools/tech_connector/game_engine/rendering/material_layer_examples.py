"""Editable Garden materials made from ordinary surfaces, expressions and UV fields.

Each call returns a standalone material. The runtime needs no example key or
generator, and an artist can replace a component without inheriting edits made
to another material. All sample masks use texture coordinates in [0, 1].
"""
from __future__ import annotations


def _surface(preset: str, color: str, *, detail: dict | None = None, **properties) -> dict:
    from ..assets.material_asset_service import material_preset

    surface = material_preset(preset)
    surface.update(base_color=color, **properties)
    if detail:
        surface["surface_detail"].update(detail)
    return surface


def _layer(name: str, surface: dict, mask: str, **settings) -> dict:
    return {
        "name": name, "surface": surface, "enabled": True, "weight": 1.,
        "parameters": {}, "functions": {}, "mask": mask, **settings,
    }


def _history(source: str, decay: float, drift_u: float = 0., drift_v: float = 0., *, resolution: int = 64) -> dict:
    return {"source": source, "decay": decay, "flow": [drift_u, drift_v], "resolution": resolution}


def _shoreline() -> dict:
    # Sand grains remain in register as the film darkens and smooths them.
    grains = dict(secondary_color="#a3713d", scale=72., width=.08, variation=.29, detail=.145, angle=-24.)
    beach = _surface("rock", "#efcc90", roughness=.84, detail=grains)
    beach["material_layer_parameters"] = {
        "waterline": .43, "wave_height": .12, "wave_rate": 1.38, "current": .072, "sediment": .57,
    }
    beach["material_layer_functions"] = {
        "clock": "time * wave_rate",
        "flow": "u - current * time",
        "swell": "sin(clock + 0.67 * sin(8 * u))",
        "depth": "v - waterline + wave_height * swell + 0.09 * (noise(12 * flow, 5 * v) - 0.5)",
    }
    beach["material_layers"] = [
        _layer(
            "Wet sand",
            _surface("rock", "#a37349", roughness=.42, detail={**grains, "wetness": .85}),
            "max(smoothstep(-0.12, 0.01, depth), field(u, v))",
            state=_history("smoothstep(-0.03, 0.01, depth)", .34),
        ),
        _layer(
            "Shallows and sediment",
            _surface("water", "#34b9a8", opacity=.65, transmission=.91,
                     detail=dict(scale=7., angle=66., width=.072, speed=.63, variation=.53,
                                 secondary_color="#b0e9d7", intensity=.66)),
            "smoothstep(-0.01, 0.04, depth) * (1 - sediment * suspended)",
            functions={"suspended": "0.57 * noise(10 * flow, 18 * v + clock)"},
        ),
        _layer(
            "Deep water",
            _surface("water", "#074371", opacity=.974, transmission=.82,
                     detail=dict(scale=8.7, angle=48., width=.018, speed=.69, variation=.63,
                                 secondary_color="#4a9bab", intensity=.54)),
            "smoothstep(0.09, deep_at, depth)",
            parameters={"deep_at": .35},
        ),
        _layer(
            "Breaking and receding foam",
            _surface("default_lit", "#e8fbf6", roughness=.61, emissive_color="#baf9fa", emissive_intensity=.115),
            "max(breaker, field(u, v) * bubbles)",
            weight=.89, parameters={"foam_width": .036},
            functions={
                "bubbles": "noise(130 * flow - 47 * v, 109 * v + 47 * u + clock)",
                "breaker": "1 - smoothstep(0.001, 0.019, abs(depth) - foam_width * bubbles)",
            },
            state=_history("breaker", 1.43, .03, .065, resolution=128),
        ),
    ]
    return beach


def _cooling_lava() -> dict:
    # A narrow layer of glowing fissures is still visible through the cooled crust.
    lava = _surface("lava", "#311424", detail=dict(scale=7., width=.53, speed=.095, secondary_color="#ff6312"))
    lava["material_animation"] = {
        "duration": 9., "loop": False, "interpolation": "smooth",
        "tracks": {
            "surface_detail.intensity": [[0., 5.2], [3., 3.5], [9., 2.]],
            "surface_detail.width": [[0., .53], [9., .18]],
        },
    }
    lava["material_layers"] = [
        _layer(
            "Basalt crust",
            _surface("rock", "#292630", roughness=.89,
                     detail=dict(scale=9., secondary_color="#87786b", variation=.39, width=.19)),
            "smoothstep(0.13, 0.85, cooling) * (1 - embers)",
            parameters={"cooling_rate": .108, "embers": .19},
            functions={"cooling": "time * cooling_rate + 0.64 * noise(6 * u, 5 * v) - 0.21"},
        ),
    ]
    return lava


def _thawing_snow() -> dict:
    ground = _surface("rock", "#584632", detail=dict(secondary_color="#aa9773", scale=7., width=.39))
    ground["material_layer_parameters"] = {"cold": .52, "season_rate": .72}
    ground["material_layer_functions"] = {
        "frost": ("cold + 0.55 * sin(time * season_rate) + 0.54 * (noise(5 * u, 7 * v) - 0.5)"
                  " + 0.22 * (noise(28 * u - 12 * v, 12 * u + 31 * v) - 0.5)"),
        "snowfall": "smoothstep(0.48, 0.65, frost)",
        "shelter": "1 - smoothstep(0.07, 0.73, slope)",
    }
    ground["material_layers"] = [
        _layer(
            "Meltwater",
            _surface("rock", "#3c332e", roughness=.42,
                     detail=dict(secondary_color="#77654e", scale=7., width=.39, wetness=.84)),
            "shelter * max(field(u, v), snowfall)", state=_history("snowfall", .28, 0., .045),
        ),
        _layer(
            "Accumulated snow",
            _surface("granite", "#f3fcff", roughness=.73, shading_model="subsurface",
                     subsurface_color="#94ccef", subsurface_weight=.25,
                     detail=dict(secondary_color="#b1cce4", scale=68., variation=.51, detail=.37)),
            "shelter * max(field(u, v), snowfall)", state=_history("snowfall", 1.36),
        ),
    ]
    return ground


def _oxidizing_metal() -> dict:
    steel = _surface("brushed_steel", "#a3b5bd", detail=dict(scale=130., angle=56.))
    steel["material_layers"] = [
        _layer(
            "Rust and pitting",
            _surface("rock", "#933c19", roughness=.87,
                     detail=dict(secondary_color="#f89c42", scale=17., width=.42, detail=.82)),
            "smoothstep(0.6, 0.69, exposure + corrosion * saturate(time / 12))",
            parameters={"corrosion": .43},
            functions={"exposure": "0.72 * noise(5 * u, 6 * v) + 0.28 * noise(41 * u, 39 * v)"},
        ),
    ]
    return steel


def _pressed_carpet() -> dict:
    pile = dict(secondary_color="#f0b584", scale=70., seed=.27, compression=0.)
    carpet = _surface("wool_carpet", "#b1433b", detail=pile)
    carpet["material_layers"] = [
        _layer(
            "Pressed fibers",
            _surface("wool_carpet", "#762538", roughness=.56, detail={**pile, "compression": .93}),
            "max(pressure, field(u, v))",
            parameters={"speed": 1.34},
            functions={
                "du": "(u - 0.5 - 0.24 * sin(time * speed)) / 0.16",
                "dv": "(v - 0.5 - 0.32 * cos(time * speed)) / 0.11",
                "pressure": "1 - smoothstep(0.52, 1, du * du + dv * dv)",
            },
            state=_history("pressure", .66),
        ),
        _layer(
            "Absorbed moisture",
            _surface("wool_carpet", "#69243b", detail={**pile, "wetness": .87, "fuzz": .24}),
            "smoothstep(0.51, 0.82, noise(3 * u, 4 * v) + 0.11 * noise(27 * u, 28 * v))",
            weight=.73,
        ),
    ]
    return carpet


def _flushed_skin() -> dict:
    skin = _surface("freckled_skin", "#bf8567", scatter_radius_mm=[1.25, .62, .34])
    skin["material_layers"] = [
        _layer(
            "Warm circulation",
            _surface("freckled_skin", "#c45d48", subsurface_weight=.75, hemoglobin=.72,
                     detail=dict(scatter=.86, thickness=.34)),
            "saturate(heat + 0.24 * (1 - facing) + 0.29 * (noise(5 * u, 5 * v) - 0.5))",
            parameters={"temperature": .41},
            functions={"heat": "temperature + 0.21 * sin(time * 1.36)"},
        ),
        _layer(
            "Sweat droplets",
            _surface("freckled_skin", "#bd7b60", clear_coat=.94, clear_coat_roughness=.07,
                     roughness=.19, detail=dict(wetness=.79)),
            "smoothstep(0.67, 0.84, noise(78 * u, 80 * v))",
        ),
    ]
    return skin


def _stylized_water() -> dict:
    water = _surface("water", "#1678c4", opacity=.88, transmission=.78, detail=dict(
        toon=1., bands=3, softness=.018, rim=.41, highlight=.87, shadow_color="#32367b",
        secondary_color="#8be8e2", width=.17, angle=72., speed=.48, scale=4.))
    water["material_layers"] = [
        _layer(
            "Foam shapes",
            _surface("cel_ink", "#fffee1", detail=dict(shadow_color="#76cbe8", ink=.22, bands=2)),
            "smoothstep(0.78, 0.85, crest + bubbles)",
            parameters={"speed": .72, "frequency": 21.},
            functions={
                "drift": "time * speed",
                "crest": "0.52 * sin(v * frequency + 1.8 * sin(9 * u - drift) + drift)",
                "bubbles": "0.61 * noise(15 * u - drift, 14 * v + drift)",
            },
        ),
    ]
    return water


def _nebula() -> dict:
    # A luminous card, not a gas volume. It has no ray integration or depth.
    space = _surface("unlit", "#070921")
    space["material_layer_parameters"] = {"drift": .087}
    space["material_layer_functions"] = {
        "cloud": "noise(3 * u - time * drift, 4 * v)",
        "filament": "noise(13 * u + 7 * v + 1.7 * cloud, 11 * v - 7 * u - 2.5 * cloud)",
        "density": ("0.5 * cloud + 0.34 * noise(9 * u + cloud, 7 * v - time * drift)"
                    " + 0.16 * smoothstep(0.27, 0, abs(filament - 0.5))"),
        "temperature": "noise(5 * u + density, 4 * v + time * drift)",
    }
    space["material_layers"] = [
        _layer(
            "Dust",
            _surface("unlit", "#4933ae", emissive_color="#401480", emissive_intensity=.55),
            "smoothstep(0.16, 0.71, density)",
        ),
        _layer(
            "Radiant gas",
            _surface("unlit", "#f87885", emissive_color="#da4675", emissive_intensity=1.2),
            "smoothstep(0.43, 0.83, density) * smoothstep(0.19, 0.76, temperature)",
        ),
        _layer(
            "Stars",
            _surface("unlit", "#b2ecff", emissive_color="#b2ecff", emissive_intensity=2.),
            "smoothstep(0.92, 0.98, noise(85 * u, 85 * v))",
        ),
    ]
    return space


_EXAMPLES = {
    "shoreline": ("Shoreline", _shoreline),
    "cooling_lava": ("Cooling lava", _cooling_lava),
    "thawing_snow": ("Snow and meltwater", _thawing_snow),
    "oxidizing_metal": ("Rusting steel", _oxidizing_metal),
    "pressed_carpet": ("Carpet under pressure", _pressed_carpet),
    "flushed_skin": ("Skin, circulation and sweat", _flushed_skin),
    "stylized_water": ("Cel water and foam", _stylized_water),
    "nebula": ("Nebula (emissive sheet)", _nebula),
}


def layer_examples() -> dict[str, str]:
    """List sample IDs and artist-facing titles without constructing any materials."""
    return {key: title for key, (title, _) in _EXAMPLES.items()}


def layer_example(key: str) -> dict:
    """Expand a sample into independent, editable material properties."""
    _, build = _EXAMPLES[key]
    properties = build()
    if key in {"shoreline", "thawing_snow", "pressed_carpet", "stylized_water", "nebula"}:
        properties["preview_mesh"] = "Pool" if key == "thawing_snow" else "Plane"
    return properties
