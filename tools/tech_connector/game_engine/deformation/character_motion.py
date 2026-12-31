"""Check the motion between each approved pose and neutral using the playback palette."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

import numpy as np

from ..authoring.character_limbs import iter_pose_samples
from .character_binding import _Surface, _evaluate, _matrix_table
from .character_correctives import _rotations
from ..authoring.pose_space_deformer_service import evaluate_pose_space_correctives
from .blend_shape import evaluate_blend_shape


_motion_cache = ContextVar("character_motion", default=None)


@contextmanager
def share_motion_samples():
    """Share only immutable interpolation inputs within one fit or export."""
    token = _motion_cache.set({})
    try:
        yield
    finally:
        _motion_cache.reset(token)


def _samples(fit, matrices):
    names = {joint: i for i, joint in enumerate(fit["positions"])}
    cache = _motion_cache.get()
    key = (tuple((k, fit["parents"][k], tuple(fit["positions"][k])) for k in names),
           _matrix_table(names, matrices).tobytes())
    if cache is not None and key in cache:
        return cache[key]
    frames = [(_matrix_table(names, sample), _rotations(fit, sample))
              for sample in iter_pose_samples(fit, matrices)]
    if cache is not None:
        cache[key] = frames
    return frames


def _moving_patch(surface, packed, tables, offsets):
    """After the first full sample, remeasure every potentially changing edge and face.

    Include all corners of incident faces. Only faces whose joint palettes
    are bit-identical for every sample and which have no shape deltas can
    retain their initial result. A failing first frame forces a full pass.
    """
    varied = np.any(tables[1:] != tables[0], axis=(0, 2, 3))
    joints, weights = packed
    active = np.any(varied[joints] & (weights != 0.), axis=1)
    for delta in offsets.values():
        active |= np.any(delta != 0., axis=1)
    mask = active[surface.triangles].any(axis=1)
    if mask.all():
        return None
    ids = np.flatnonzero(np.bincount(surface.triangles[mask].ravel(), minlength=len(active)))
    if not len(ids):
        return ()
    remap = np.empty(len(active), dtype=np.intp)
    remap[ids] = np.arange(len(ids))
    edge_mask = active[surface.edges].any(axis=1)
    patch = _Surface(surface.points[ids], remap[surface.triangles[mask]],
                     remap[surface.edges[edge_mask]], surface.lengths[edge_mask], surface.areas[mask])
    return ids, patch, (joints[ids], weights[ids]), {k: delta[ids] for k, delta in offsets.items()}


def inspect_transition(fit, surface, packed, document, matrices):
    """Measure the forward half. The reverse half of the exported take retraces it."""
    drivers = document.get("pose_space_deformers", ())
    targets = {row["target_id"]: row for row in document.get("blend_shapes", ())}
    samples = _samples(fit, matrices)
    tables = np.array([table for table, _ in samples])
    gains = [evaluate_pose_space_correctives(drivers, channels) for _, channels in samples]
    offsets = {}
    for weights in gains:
        for key, gain in weights.items():
            if gain and key not in offsets:
                unit = evaluate_blend_shape(surface.points, [targets[key]], weights={key: 1.})
                offsets[key] = np.asarray(unit) - surface.points
    failed, affected, count = [], set(), 0
    minimum, shortest, longest = 1., 1., 1.
    ids = None
    for frame, (table, weights) in enumerate(zip(tables, gains), start=1):
        if frame == 2 and not failed:
            patch = _moving_patch(surface, packed, tables, offsets)
            if patch == ():
                break
            if patch is not None:
                ids, surface, packed, offsets = patch
        points = surface.points.copy()
        for key, gain in weights.items():
            if gain:
                points += offsets[key] * gain
        posed = _evaluate(points, packed, table)
        report = surface.measure(posed)
        minimum = min(minimum, report["min_area_ratio"])
        shortest = min(shortest, report["min_edge_ratio"])
        longest = max(longest, report["max_stretch"])
        if report["distortion_count"]:
            failed.append(frame)
            vertices = report["affected_vertices"]
            affected.update(vertices if ids is None else ids[vertices].tolist())
            count += report["distortion_count"]
    return dict(ok=not failed, failed_frames=failed, affected_vertices=sorted(affected),
                min_area_ratio=minimum, min_edge_ratio=shortest, max_stretch=longest, distortion_count=count)
