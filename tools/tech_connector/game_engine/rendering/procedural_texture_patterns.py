"""Surface relief and masks in texture space, independent of lighting and geometry."""

from __future__ import annotations

import math

import numpy as np


PATTERNS = {
    "weave": (16, "Interlaced warp and weft height. Width is a fraction of a cell."),
    "weft": (12, "Visible weft between crossing warp threads."),
    "weave_gap": (12, "Open fraction of the weave for darkening and roughness."),
    "carpet": (32, "Comb tufted pile into groups with shorter compressed fibers."),
    "pores": (20, "Jittered skin relief. Recesses indicate pore centers."),
    "freckles": (22, "Sparse pigment islands."),
    "brushing": (18, "Directional metal polishing and machining lines."),
    "patina": (30, "Weathering mask with fine corrosion at island edges."),
    "velvet": (22, "Directional fine nap and variation in fiber tilt."),
    "leather": (16, "Irregular creases along the edges of pebbled grain."),
    "wood_grain": (25, "Long fibers with warped growth rings."),
    "stone": (30, "Layered mineral veins."),
    "mottling": (10, "Low-frequency variations beneath fine detail."),
}


def _hash2(x: np.ndarray, y: np.ndarray, seed: int) -> np.ndarray:
    # Preserve the historical procedural noise for saved graphs.
    return np.mod(np.sin(x * 127.1 + y * 311.7 + seed * 74.7) * 43758.5453, 1.0).astype(np.float32)


def _cell_random(x, y, *, both=False):
    """Unsigned wrapping arithmetic shared with CellRandom in tc_runtime_shaders.h."""
    hx = x.astype(np.int32).view(np.uint32) * np.uint32(1664525)
    hy = y.astype(np.int32).view(np.uint32) * np.uint32(1013904223)
    seed = hx ^ hy

    def component(first, second):
        h = seed * np.uint32(first)
        h = (h ^ (h >> 16)) * np.uint32(second)
        return ((h ^ (h >> 13)) >> 8).astype(np.float32) * (1./16777216.)

    a = component(2246822519, 3266489917)
    if both:
        return a, component(3266489917, 2246822519)
    return a


def _interpolate_noise(x, y, sample):
    i, j = np.floor(x), np.floor(y)
    u, v = x - i, y - j
    u, v = u*u*(3.-2.*u), v*v*(3.-2.*v)
    a, b = sample(i, j), sample(i+1, j)
    c, d = sample(i, j+1), sample(i+1, j+1)
    return (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v


def _value_noise(p: np.ndarray, seed: int = 0) -> np.ndarray:
    return _interpolate_noise(p[..., 0], p[..., 1], lambda x, y: _hash2(x, y, seed))


def _smooth(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _filter(footprint):
    return float(1. - _smooth((footprint - .18)/.47))


def _weave(kind, x, y, width, pixel):
    over = (np.floor(x) + np.floor(y)) % 2
    u, v = x - np.floor(x) - .5, y - np.floor(y) - .5
    radius = max(.025, width * .5)
    edge = max(.006, min(.52, pixel * .56))
    a = _smooth((radius+edge-np.abs(u))/(2*edge))
    b = _smooth((radius+edge-np.abs(v))/(2*edge))
    warp = a * (1.-over*b)
    weft = b * (1.-(1.-over)*a)
    coverage = warp + weft
    fine = _filter(pixel)
    if kind == "weft":
        return .5 + (weft/np.maximum(.001, coverage)-.5) * fine
    if kind == "weave_gap":
        return (1.-width)**2 * (1.-fine) + (1.-coverage)*fine
    # Integrate the live thread arch into a continuous height profile for normal conversion.
    top = warp*np.cos(u*math.pi/radius) + weft*np.cos(v*math.pi/radius)
    return .5 + (.67*coverage + .33*top - .5)*fine


ELEMENT_PATTERNS = {
    "water": (46, "Crossing swell and capillary wave height. Width controls crest formation."),
    "lava": (95, "Moving heat along the edges of warped rock plates."),
    "fire": (64, "Flame coverage, rooted at the bottom of the UV card and rising toward the top."),
    "rock": (88, "Stratified rock with eroded edges and fine mineral deposits."),
    "crystal": (72, "Prismatic facets and light-catching inclusions."),
    "laser": (24, "Travelling energy along U, centered at V = 0.5. Width controls beam thickness."),
}


def _cell_boundaries(x, y):
    """Return distance between the nearest two sites and an identity per facet."""
    i, j = np.floor(x), np.floor(y)
    nearest = np.full_like(x, np.inf)
    second = nearest.copy()
    facet = np.zeros_like(x)
    for row in (-1, 0, 1):
        for column in (-1, 0, 1):
            rx, ry = _cell_random(i + column, j + row, both=True)
            dx = i + column + .17 + .66 * rx - x
            dy = j + row + .17 + .66 * ry - y
            distance = dx * dx + dy * dy
            facet = np.where(distance < nearest, rx, facet)
            second = np.minimum(np.maximum(distance, nearest), second)
            nearest = np.minimum(nearest, distance)
    return np.sqrt(second) - np.sqrt(nearest), facet


def _element_field(kind, coord, params, time_seconds, width, height):
    """Sample one scalar field for all channels. UV card bounds never move with the seed."""
    u, v = coord[..., 0], coord[..., 1]
    scale = float(params.get("scale", 5.))
    feature = float(params.get("width", .35))
    seed = float(params.get("seed", 0.))
    t = time_seconds * float(params.get("speed", 1.)) + float(params.get("phase", 0.))
    footprint = scale / min(width, height)
    x, y = u * scale + 37.7 * seed, v * scale + 113.1 * seed

    def noise(a, b):
        return _interpolate_noise(a, b, _cell_random) - .5

    def fractal(a, b):
        # Rotate successive octaves to break up the regular texture grid. Attenuate
        # unresolved frequencies in zoomed-out previews and at small bake sizes.
        return (noise(a, b)*_filter(footprint)
                + .55*noise(1.7*a + 1.2*b, 1.7*b - 1.2*a)*_filter(2.1*footprint)
                + .31*noise(4.2*b - 1.8*a, 4.2*a + 1.8*b)*_filter(4.6*footprint))

    if kind == "water":
        bend = fractal(.83*x + .2*t, .73*y - .35*t)
        swell = np.sin(math.tau * (.75*x + .34*y - .48*t + .51*bend))
        cross = np.sin(math.tau * (.41*x - 1.3*y + .85*t - .39*bend))
        ripple = np.sin(math.tau * (1.52*x + 2.52*y - 1.7*t + 1.4*bend))
        chop = fractal(1.4*x-.67*t, 2.6*y+.21*t)
        return np.clip(.5 + .18*swell*_filter(.85*footprint) + .115*cross*_filter(1.4*footprint)
                       + .086*ripple*_filter(3.*footprint) + .20*bend + .23*chop, 0., 1.)
    if kind == "fire":
        rise = np.clip(1.-v, 0., 1.)
        bend = fractal(.85*x, 1.12*y + 1.63*t)
        plume = x + (.28 + 1.24*rise)*bend
        billow = fractal(plume*2.4, y*.95 + 1.82*t)
        wisps = noise(plume*8.2, y*3.55 + 5.3*t)*_filter(5.2*footprint)
        radius = .022 + .53*feature
        extent = np.abs(u-.5 + rise*.22*bend)/radius
        heat = 1.-rise*1.17-extent*extent + (.72*billow+.36*wisps+.56*bend)*(.54+rise)
        fade = _smooth(v/.19)*_smooth(rise/.04)*_smooth(np.minimum(u, 1.-u)/.045)
        return _smooth((heat+.23)/1.24)*fade
    if kind == "laser":
        radius = max(1. / height, .22*feature)
        distance = abs(v-.5)/radius
        pulse = .5 + .5*np.cos(math.tau*(x*.32-t))*_filter(.32*footprint)
        modulation = .89 + .16*pulse + .11*noise(.7*x-t, .5*y)*_filter(.7*footprint)
        beam = .7*np.exp2(-4.4*distance*distance) + .3*np.exp2(-.17*distance*distance)
        return np.clip(beam * modulation * _smooth(np.minimum(v, 1.-v)/.04), 0., 1.)

    if kind == "lava":
        x, y = x - .26*t, y + .48*t
        x, y = x + .85*fractal(x, y + .5*t), y + .69*fractal(y, x - .4*t)
    elif kind == "rock":
        x, y = .72*x + .62*fractal(x, y), 1.2*y + .68*fractal(y, x)
    else:
        x, y = x*(1.5-feature), y*.62 + .22*x
    edge, facet = _cell_boundaries(x, y)
    blur = max(.015, .6*footprint)
    grain = noise(7.1*x, 7.1*y)*_filter(7.1*footprint)
    if kind == "lava":
        mineral = fractal(2.1*x-.19*t, 2.3*y + .47*t)
        cracks = edge + .14*mineral + .092*grain
        seam = _smooth((.01 + .33*feature + blur - cracks)/(2.*blur + .19*feature))
        value = seam*(.94 + .36*mineral + .16*grain)
    elif kind == "rock":
        deposits = fractal(1.6*x, 2.7*y)
        ridge = _smooth((.46*feature+blur-edge+.28*deposits)/(2.*blur+.16))
        strata = np.sin(math.tau*(y + .57*deposits))
        value = .47 + .17*(facet-.5) - .23*ridge + .102*strata + .32*grain + .44*deposits
    else:
        seam = _smooth((.015 + .055*feature + blur-edge)/(2.*blur))
        value = .08 + .45*facet + .35*seam + .49*(.43 - edge)
    average = .29*feature if kind == "lava" else .43
    return np.clip(average + (value-average)*_filter(footprint), 0., 1.)


def surface_pattern(kind, coord, params, width, height, *, time_seconds=0.):
    """Filtered UV-space approximation of the native detail pass for a flat patch."""
    if kind in ELEMENT_PATTERNS:
        return _element_field(kind, coord, params, time_seconds, width, height)
    scale = float(params.get("scale", 32.))
    seed = int(params.get("seed", 0))
    x = coord[..., 0] * scale + (seed % 4096)
    y = coord[..., 1] * scale + (seed // 4096)
    pixel = scale / min(width, height)
    fine, medium, broad = _filter(pixel), _filter(.18*pixel), _filter(.043*pixel)

    def noise(fx, fy=None, offset=0.):
        return _interpolate_noise(x*fx + offset, y*(fx if fy is None else fy) + offset, _cell_random)

    if kind in {"weave", "weft", "weave_gap"}:
        return _weave(kind, x, y, float(params.get("thread_width", .88)), pixel)
    if kind in {"pores", "freckles", "leather", "velvet", "carpet"}:
        if kind == "freckles":
            x, y = x*.21, y*.21
        i, j = np.floor(x), np.floor(y)
        a, b = _cell_random(i, j, both=True)
        jitter = {"pores": .52, "freckles": .49, "leather": .25}.get(kind, .27)
        u, v = x-i-.5 + jitter*(a-.5), y-j-.5 + jitter*(b-.5)
        d2 = u*u + v*v
        if kind == "pores":
            return 1. - np.exp2(-78.*d2) * fine
        if kind == "freckles":
            coverage = float(params.get("density", .15))
            mask = _smooth((.12+.071*a-np.sqrt(d2))/(.102+.071*a))
            return mask * medium * _smooth((b - 1. + coverage)/.24)
        if kind == "leather":
            return 1. - _smooth((d2 - .11)/.12)*fine
        nap = (noise(.28, .09)-.5)*medium
        if kind == "velvet":
            return .5 + .42*nap + .52*(b-.5)*fine
        tuft = float(params.get("pile", .8)) * (1.-float(params.get("compression", 0.)))
        fibers = .095 * np.cos(math.tau * (y*3. + 2.*nap + a)) * _filter(pixel*2)
        return .5 + tuft * (.64 * (.5-np.minimum(d2*2., 1.))*fine + fibers + .16*nap)
    if kind == "brushing":
        grain = (noise(.026, 1.)-.5)*fine
        scratches = (noise(.12, 3.7, 7.)-.5)*_filter(pixel*3.7)
        return .5 + .70*grain + .30*scratches
    mottling = (noise(.043) - .5) * broad
    if kind == "mottling":
        return .5 + mottling
    if kind == "patina":
        wear = float(params.get("wear", .4))
        surface = .5+.72*mottling+.48*(noise(.18)-.5)*medium+.19*(noise(1.)-.5)*fine
        edge = min(.48, max(.045, pixel*.06))
        return wear*(1.-broad) + broad*_smooth((surface-1.+wear+edge)/(2.*edge))
    if kind == "wood_grain":
        phase = y*.31 + 1.8*mottling + .36*medium*noise(.13)
        lines = np.cos(math.tau * phase) * _filter(.46*pixel)
        return np.clip(.46 + .48*lines + .72*mottling, 0., 1.)
    if kind == "stone":
        veins = np.abs(mottling+.33*(noise(.18)-.5)*medium)
        return .18*(1.-broad) + _smooth((.083-veins)/.074)*broad
    raise ValueError(f"Unsupported surface pattern {kind!r}.")
