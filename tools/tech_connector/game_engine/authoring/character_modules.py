"""Attach copies of fitted limb chains to a character, keeping body slots unique."""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import re

import numpy as np

from .character_fitting import _Surface, fit_character_template, report_topology
from .character_limbs import _SEGMENTS, _vector, character_limbs


def _separate_shell(vertices, neighbors, tip):
    """Follow welded connectivity. Do not guess the boundary on a continuous character."""
    seed = int(np.argmin(np.linalg.norm(vertices - tip, axis=1)))
    found = {seed}
    stack = [seed]
    while stack:
        for other in neighbors[stack.pop()]:
            if other not in found:
                found.add(other)
                stack.append(other)
    return np.asarray(sorted(found))


def _module_regions(specs, vertices, faces, family):
    if not isinstance(specs, (list, tuple)):
        raise ValueError("Supply a list of limb modules.")
    base = {side + "_" + part: len(segments) for side in ("left", "right")
            for part, segments in _SEGMENTS[family].items()}
    taken = set(base) | {"spine"}
    neighbors = None
    selected = np.zeros(len(vertices), dtype=bool)
    modules = []
    for spec in specs:
        if not isinstance(spec, Mapping) or spec.keys() - {"name", "copy_from", "points", "parent", "vertices"}:
            raise ValueError("Specify name, copy_from, points, parent and optional vertex indices per limb.")
        name, source, parent = (spec.get(k) for k in ("name", "copy_from", "parent"))
        if not isinstance(name, str) or not re.fullmatch("[A-Za-z][A-Za-z0-9_]*", name) or name.lower() in taken:
            raise ValueError("Give each new limb a unique identifier starting with a letter.")
        if not isinstance(source, str) or source not in base or not isinstance(parent, str) or not parent:
            raise ValueError(f"Choose an existing template limb and an attachment joint for {name}.")
        marks = spec.get("points")
        if not isinstance(marks, (list, tuple)) or len(marks) != base[source]:
            raise ValueError(f"Provide {base[source]} joint positions in root to tip order for {name}.")
        points = np.array([_vector(p, name) for p in marks])
        if len(np.unique(points, axis=0)) < len(points) or np.any(np.linalg.norm(np.diff(points, axis=0), axis=1) < 1.e-8):
            raise ValueError(f"Separate the joint pivots for {name}.")
        if "vertices" in spec:
            region = np.asarray(spec["vertices"])
            if (region.ndim != 1 or region.dtype.kind not in "iu" or len(region) < 4 or region.min() < 0
                    or region.max() >= len(vertices) or len(np.unique(region)) != len(region)
                    or any(isinstance(i, (bool, np.bool_)) for i in spec["vertices"])):
                raise ValueError(f"Select distinct welded vertex indices on {name}.")
        else:
            if neighbors is None:
                from ..deformation.skinning_tool_service import _skin_surface
                neighbors = _skin_surface(vertices.tolist(), faces.tolist())
            region = _separate_shell(vertices, neighbors, points[-1])
        if selected[region].any():
            raise ValueError("Two extra limbs cannot own the same skin vertices.")
        selected[region] = True
        taken.add(name.lower())
        inside = np.isin(faces, region).all(axis=1)
        ids, patch_faces = np.unique(faces[inside], return_inverse=True)
        if len(ids) != len(region):
            raise ValueError(f"Choose a full skin patch for {name}, including the bend and tip.")
        patch = _Surface(vertices[ids], patch_faces.reshape(-1, 3))
        sections = [patch.clearance(p) for p in points]
        if any(section["verified_axes"] < 2 for section in sections):
            raise ValueError(f"Place each {name} pivot inside the selected limb, away from its boundary.")
        modules.append((name, source, parent, region.tolist(), points, sections))
    body = faces[~selected[faces].any(axis=1)]
    if not len(body):
        raise ValueError("Select the extra limb vertices explicitly on connected geometry. Keep the base body separate.")
    return modules, body


def fit_character_with_modules(family, vertices, faces, *, landmarks=None, template_id=None, limb_modules=None):
    """Fit the base template without extra branches and attach measured copies of its chains."""
    options = dict(landmarks=landmarks, template_id=template_id)
    if limb_modules is None or (isinstance(limb_modules, (tuple, list)) and not limb_modules):
        return fit_character_template(family, vertices, faces, **options)
    if family not in ("biped", "quadruped"):
        raise ValueError("Choose a biped or quadruped template.")
    surface = _Surface(vertices, faces)
    xyz = np.asarray(vertices, dtype=float)
    triangles = np.asarray(faces).reshape(-1, 3)
    modules, body = _module_regions(limb_modules, xyz, triangles, family)
    ids, faces = np.unique(body, return_inverse=True)
    fit = fit_character_template(family, xyz[ids], faces.reshape(-1, 3), **options)
    fit["modules"] = []
    report_topology(fit, surface)
    templates = character_limbs(fit)
    originals = {row["name"]: row for row in fit["joints"]}
    for name, source, parent, region, points, sections in modules:
        parent = fit["slots"].get(parent, parent)
        if parent not in originals:
            raise ValueError(f"Choose a base joint or slot for {name}.")
        chain = []
        for i, original in enumerate(templates[source]):
            key = f"{name}_{i + 1}"
            if key in fit["parents"] or key in fit["slots"]:
                raise ValueError(f"Rename {name}. Its generated joint {key} already exists.")
            bone = deepcopy(originals[original])
            for field in ("slot", "face_slot"):
                bone.pop(field, None)
            bone.update(name=key, parent=parent, position=points[i].tolist())
            fit["joints"].append(bone)
            fit["parents"][key] = parent
            fit["positions"][key] = bone["position"]
            fit["sections"][key] = sections[i]
            chain.append(key)
            parent = key
        fit["modules"].append(dict(name=name, chain=chain, copy_from=source, vertices=region))
    return fit


def limb_motion_probes(fit, points):
    """Compare tip movement with a separate limb, including each new chain and its source."""
    limbs = character_limbs(fit)
    modules = {module["name"]: module for module in fit.get("modules", ())}
    body = np.ones(len(points), dtype=bool)
    for module in modules.values():
        body[module["vertices"]] = False
    base = np.flatnonzero(body)
    regions = {}
    for limb, chain in limbs.items():
        ids = np.asarray(modules[limb]["vertices"]) if limb in modules else base
        distance = np.linalg.norm(points[ids] - fit["positions"][chain[-1]], axis=1)
        regions[limb] = ids[np.argsort(distance, kind="stable")[:8]]
    probes = {}
    for limb, chain in limbs.items():
        if limb in modules:
            other = modules[limb]["copy_from"]
        else:
            side, part = limb.split("_")
            other = ("right_" if side == "left" else "left_") + part
        for action in ("bend", "lift"):
            probes[limb + "_" + action] = chain[-1], regions[limb], regions[other]
    return probes


def module_influences(fit, module):
    chain = module["chain"]
    return frozenset((*chain, fit["parents"][chain[0]]))


def influence_regions(fit, influences, count):
    """Use the binder's existing region restrictions to prevent cross-branch leakage."""
    if not fit.get("modules"):
        return None
    names = {j.name for j in influences}
    extras = {joint for m in fit["modules"] for joint in m["chain"]}
    body = frozenset(names - extras)
    regions = dict.fromkeys(range(count), body)
    for module in fit["modules"]:
        allowed = module_influences(fit, module) & names
        regions.update(dict.fromkeys(module["vertices"], allowed))
    return regions
