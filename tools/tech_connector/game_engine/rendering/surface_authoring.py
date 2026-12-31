"""View-independent surface structure plus an optional lighting treatment.

All colors in the authored document are sRGB. Scalar controls are linear. This
extension lives inside the regular material's properties and instance hierarchy.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

SURFACE_SCHEMA = "tech_connector.surface_detail.v1"
# Family positions are part of the compiled player format. Append only.
ELEMENT_FAMILIES = ("water", "lava", "fire", "rock", "crystal", "laser")
ANIMATED_FAMILIES = frozenset(("water", "lava", "fire", "laser"))
TRANSMISSIVE_FAMILIES = frozenset(("water", "fire", "crystal", "laser"))
SURFACE_FAMILIES = ("plain", "skin", "brushed", "weave", "velvet", "carpet", "leather", "wood", "stone",
                    *ELEMENT_FAMILIES)

ELEMENT_CONTROLS = {
    "speed": ("Motion speed", -4., 4., 1., "Set to zero to freeze. Negative values reverse the flow."),
    "intensity": ("Intensity", 0., 16., 1., "Strength of glow or reflective detail."),
    "width": ("Feature width", 0., 1., .35, "Width of crests, fissures, flame, veins, facets or the beam."),
    "phase": ("Time offset", 0., 1., 0., "Offset the motion to vary nearby copies or choose a frozen frame."),
}

# Label, minimum, maximum, default, help. Shared by editing and headless validation.
SURFACE_CONTROLS = {
    "scale": ("Repeats per UV", .1, 4096., 64., "How many cells or threads fit across one UV tile."),
    "detail": ("Relief", 0., 1., .5, "Strength of fine surface normals."),
    "angle": ("Grain angle", -360., 360., 0., "Degrees from the U axis toward V."),
    "variation": ("Color variation", 0., 1., .5, "Mix in the secondary color across the pattern."),
    "wear": ("Wear", 0., 1., 0., "Break up the finish with local weathering."),
    "wetness": ("Wetness", 0., 1., 0., "Darken and smooth the surface film."),
    "fuzz": ("Fuzz", 0., 1., 0., "Light caught by fibers at grazing angles."),
    "pile": ("Pile height", 0., 1., 0., "Relative relief of raised fibers."),
    "thread_width": ("Thread width", 0., 1., .6, "Fraction of a weave cell occupied by a thread."),
    "compression": ("Compression", 0., 1., 0., "Flatten raised fibers."),
    "thickness": ("Skin thickness", 0., 1., .5, "Relative depth for local scattering, independent of mesh thickness."),
    "scatter": ("Skin scatter", 0., 1., 0., "Balance between surface and deeper light response."),
    "freckles": ("Freckles", 0., 1., 0., "Coverage of localized pigmentation."),
    "seed": ("Pattern variation", 0., 1., 0., "Offset the generated pattern without moving image maps."),
    "toon": ("Cel shading", 0., 1., 0., "Mix banded light with the base shading."),
    "bands": ("Light bands", 2, 12, 3, "Number of distinct lighting levels."),
    "softness": ("Band softness", 0., 1., .05, "Feather transitions across lighting levels."),
    "rim": ("Rim light", 0., 1., 0., "Highlight the grazing edge."),
    "halftone": ("Halftone", 0., 1., 0., "Strength of the printed dot pattern."),
    "ink": ("Ink", 0., 1., 0., "Darken grazing angles within the silhouette."),
    "highlight": ("Cel highlight", 0., 1., .4, "Strength of the shaped highlight in cel lighting."),
}


def linear_rgb(color) -> list[float]:
    """String colors use sRGB. Graph parameters can supply a linear RGB(A) vector."""
    if isinstance(color, (list, tuple)) and len(color) in (3, 4):
        if all(type(item) in (int, float) and 0 <= item <= 1 for item in color):
            return list(map(float, color[:3]))
        raise ValueError("Linear color components must be between 0 and 1.")
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
        raise ValueError("Use an sRGB color such as #606974.")
    rgb = (channel / 255.0 for channel in bytes.fromhex(color[1:]))
    return [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in rgb]


def normalized_detail(surface_detail: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve all defaults, rejecting typos, nonfinite values and incompatible revisions."""
    if not isinstance(surface_detail, Mapping) or surface_detail.get("schema", SURFACE_SCHEMA) != SURFACE_SCHEMA:
        raise ValueError("Expected a surface_detail object using " + SURFACE_SCHEMA)
    family = surface_detail.get("family", "plain")
    if family not in SURFACE_FAMILIES:
        raise ValueError(f"Unsupported surface family {family!r}. Choose from {', '.join(SURFACE_FAMILIES)}.")
    controls = SURFACE_CONTROLS
    if family in ELEMENT_FAMILIES:
        controls = {**controls, **ELEMENT_CONTROLS}
    unknown = set(surface_detail).difference(controls, ("schema", "family", "secondary_color", "shadow_color"))
    if unknown:
        raise ValueError("Unknown surface_detail controls: " + ", ".join(sorted(map(str, unknown))))
    result = {"schema": SURFACE_SCHEMA, "family": family}
    for key, default in (("secondary_color", "#956f4b"), ("shadow_color", "#957683")):
        color = surface_detail.get(key, default)
        if not isinstance(color, str):
            raise ValueError(f'{key} requires an sRGB hex color.')
        linear_rgb(color)
        result[key] = color.lower()
    for key, (label, low, high, default, _) in controls.items():
        value = surface_detail.get(key, default)
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(f"surface_detail.{key} ({label}) must be between {low} and {high}.")
        if key == "bands" and value != int(value):
            raise ValueError("surface_detail.bands requires a whole number.")
        result[key] = int(value) if key == "bands" else float(value)
    return result


def surface_fields(detail: Mapping[str, Any]) -> tuple:
    """Keep the original 28 fields stable. The V2 suffix is exclusive to the new families."""
    s = normalized_detail(detail)
    fields = (
        SURFACE_FAMILIES.index(s["family"]), s["scale"], s["detail"], s["angle"],
        *linear_rgb(s["secondary_color"]), s["variation"], s["wear"], s["wetness"], s["fuzz"],
        s["pile"], s["thread_width"], s["compression"], s["thickness"], s["scatter"],
        s["toon"], s["bands"], s["softness"], s["rim"], *linear_rgb(s["shadow_color"]),
        s["halftone"], s["ink"], s["highlight"], s["freckles"], s["seed"],
    )
    if s["family"] in ELEMENT_FAMILIES:
        return fields + (s["speed"], s["intensity"], s["width"], s["phase"])
    return fields


def surface_record_type(family: str) -> str:
    return "SURFACE_V2" if family in ELEMENT_FAMILIES else "SURFACE_V1"


def _surface(family, color, accent, roughness, *, metal=0., brushing=0., sheen=0., **detail):
    skin = family == "skin"
    textile = family in ("weave", "velvet", "carpet")
    values = {
        "base_color": color, "roughness": roughness, "metalness": metal,
        "shading_model": "subsurface_profile" if skin else "cloth" if textile else "pbr",
        "anisotropy": brushing, "sheen": sheen,
        "surface_detail": normalized_detail(dict(family=family, secondary_color=accent, **detail)),
    }
    if family in ("fire", "laser", "water"):
        values["preview_mesh"] = "Pool" if family == "water" else "Plane"
    if family in TRANSMISSIVE_FAMILIES:
        ior, opacity = {"water": (1.333, .35), "crystal": (1.56, .27)}.get(family, (1., 0.))
        values.update(shading_model="thin_translucent", blend_mode="translucent",
                      two_sided=True, ior=ior, opacity=opacity, transmission=1.)
    if skin:
        values.update(subsurface_weight=.52, subsurface_color="#fd7256", dual_lobe_specular=True,
                      micro_normal_strength=.45, detail_normal_strength=.6)
    return values


# Artistic starting points. A preset is expanded into ordinary, editable data at creation.
SURFACE_PRESETS = {
    "water": _surface("water", "#087892", "#dafbff", .12, scale=5., detail=.56, variation=.56,
                      speed=.66, width=.23, intensity=1., angle=18.),
    "lava": _surface("lava", "#25171d", "#ff4805", .79, scale=6., detail=.78, variation=.75,
                     speed=.33, width=.32, intensity=3.8),
    "fire": _surface("fire", "#fa3305", "#fff5ab", .6, scale=4., detail=.67, variation=.8,
                     speed=1., width=.62, intensity=3.4),
    "rock": _surface("rock", "#524745", "#d1b894", .87, scale=6., detail=.78, variation=.73,
                     speed=0., width=.21, intensity=.85, angle=17.),
    "crystal": _surface("crystal", "#6334aa", "#94f2ff", .085, scale=4., detail=.63, variation=.68,
                        speed=0., width=.34, intensity=1.3),
    "laser": _surface("laser", "#ed063f", "#fff5ea", .11, scale=11., detail=.38, variation=.48,
                      speed=1.45, width=.17, intensity=3.9),
    "freckled_skin": _surface("skin", "#c98662", "#713221", .44, scale=125, detail=.47, scatter=.62,
                              freckles=.34, variation=.25, fuzz=.13, wetness=.11),
    "deep_skin": _surface("skin", "#76422f", "#431e18", .43, scale=155, detail=.53, scatter=.41,
                          freckles=.13, variation=.32, thickness=.66, wetness=.14),
    "porcelain_skin": _surface("skin", "#e5b497", "#b86954", .49, scale=142, scatter=.7, thickness=.36,
                               detail=.36, variation=.19, fuzz=.17),
    "brushed_steel": _surface("brushed", "#acb5bb", "#566371", .29, scale=190, metal=1., brushing=.69,
                              detail=.46, variation=.2),
    "oxidized_copper": _surface("brushed", "#d78858", "#378678", .32, scale=175, metal=1., brushing=.41,
                                detail=.52, variation=.53, wear=.61),
    "spun_gold": _surface("brushed", "#ffcf72", "#b36d36", .21, scale=240, metal=1., brushing=.52,
                          angle=65, variation=.14, detail=.22),
    "woven_linen": _surface("weave", "#d6b581", "#fbecd3", .82, scale=61, detail=.64, fuzz=.24,
                             thread_width=.72, sheen=.2, brushing=.22),
    "denim": _surface("weave", "#244575", "#88a6c2", .75, scale=85, angle=36, detail=.68,
                      thread_width=.85, variation=.65, fuzz=.26, sheen=.25, brushing=.32),
    "silk": _surface("weave", "#195966", "#72b5aa", .32, scale=195, angle=30, detail=.22,
                     thread_width=.88, variation=.24, sheen=.62, brushing=.78),
    "velvet": _surface("velvet", "#771133", "#f6697b", .62, scale=120, detail=.36, fuzz=.77,
                       pile=.53, brushing=.37, sheen=.57, variation=.26),
    "wool_carpet": _surface("carpet", "#a62824", "#f68a4d", .81, scale=56, detail=.87, fuzz=.64,
                            pile=.92, variation=.47, compression=.14, brushing=.25, sheen=.27),
    "saddle_leather": _surface("leather", "#8d4f2d", "#372114", .48, scale=58, detail=.69,
                               variation=.48, wear=.19),
    "oak": _surface("wood", "#b97c4f", "#673815", .54, scale=12, detail=.43, variation=.72),
    "granite": _surface("stone", "#676771", "#ddd9c8", .76, scale=36, detail=.69, variation=.75),
    "cel_ink": _surface("plain", "#f69724", "#ffdb73", .5, shadow_color="#4e3172", toon=1.,
                        bands=3, softness=.012, rim=.28, ink=.8, highlight=.65),
    "comic_print": _surface("plain", "#1cb6b9", "#c7eea6", .61, shadow_color="#232253", toon=1.,
                            bands=3, halftone=.92, ink=.85, rim=.13),
    "anime_skin": _surface("skin", "#ffc6a6", "#c46050", .51, scale=110, detail=.14, variation=.08,
                           scatter=.38, shadow_color="#ae5165", toon=.88, bands=2, softness=.025,
                           rim=.33, ink=.5, highlight=.31),
}
