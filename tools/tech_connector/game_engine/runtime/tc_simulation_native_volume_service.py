"""Persistent vectorized sparse-volume state kernels."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
import time
import weakref
from typing import Any

import numpy as np

from .tc_simulation_service import SparseVolumeCell, _VOLUME_EPSILON


@dataclass
class NativeSparseVolumeBuffers:
    keys: tuple[tuple[int, int, int], ...] = ()
    reallocations: int = 0

    def __post_init__(self) -> None:
        self._owner = None
        self._allocate(0)

    def _allocate(self, count: int) -> None:
        self.density = np.empty(count, dtype=np.float64)
        self.temperature = np.empty(count, dtype=np.float64)
        self.fuel = np.empty(count, dtype=np.float64)
        self.flame = np.empty(count, dtype=np.float64)
        self.emission = np.empty(count, dtype=np.float64)
        self.velocity = np.empty((count, 3), dtype=np.float64)
        self.neighbors = np.empty((0, 6), dtype=np.int64)
        self.pressure = np.empty(0, dtype=np.float64)
        self.divergence = np.empty(0, dtype=np.float64)

    def _resize(self, keys: tuple[tuple[int, int, int], ...]) -> None:
        if keys != self.keys:
            if len(keys) != len(self.keys):
                self._allocate(len(keys))
                self.reallocations += 1
            else:
                # An integer translation can reuse storage, but adjacency must be refreshed.
                self.neighbors = np.empty((0, 6), dtype=np.int64)
            self.keys = keys

    def upload(self, volume: Any) -> None:
        self._owner = weakref.ref(volume)
        keys = tuple(sorted(volume.cells))
        self._resize(keys)
        cells = [volume.cells[key] for key in keys]
        if not cells:
            return
        self.density[:] = [cell.density for cell in cells]
        self.temperature[:] = [cell.temperature for cell in cells]
        self.fuel[:] = [cell.fuel for cell in cells]
        self.flame[:] = [cell.flame for cell in cells]
        self.emission[:] = [cell.emission for cell in cells]
        self.velocity[:] = [cell.velocity for cell in cells]

    def active(self) -> np.ndarray:
        return ((self.density > _VOLUME_EPSILON) | (self.fuel > _VOLUME_EPSILON)
                | (self.flame > _VOLUME_EPSILON) | (self.emission > _VOLUME_EPSILON))

    def _advect(self, volume: Any, scale: float) -> None:
        """Forward trilinear deposition onto sparse occupied destinations, including new keys."""
        if not self.keys or (volume.bounds is None and not np.any(self.velocity)):
            return
        sources = np.flatnonzero(self.active())
        if not sources.size:
            self._resize(())
            return
        positions = np.asarray(self.keys, dtype=np.float64)[sources] + self.velocity[sources] * scale
        if not np.isfinite(positions).all():
            raise ValueError("Non-finite sparse volume displacement.")
        if volume.bounds is not None:
            np.clip(positions, *volume.bounds, out=positions)
        if np.any(np.abs(positions) >= 2**53):
            raise ValueError("Sparse volume coordinates exceed exact floating-point voxel indices.")
        lower = np.floor(positions).astype(np.int64)
        frac = positions - lower
        destinations, indices, weights = [], [], []
        choices = [(0, 1) if np.any(axis) else (0,) for axis in frac.T]
        for offset in product(*choices):
            weight = np.prod(np.where(offset, frac, 1.0 - frac), axis=1)
            valid = weight > 0
            if valid.any():
                destinations.append(lower[valid] + offset)
                indices.append(sources[valid])
                weights.append(weight[valid])
        keys, inverse = np.unique(np.concatenate(destinations), axis=0, return_inverse=True)
        inverse = inverse.ravel()
        indices = np.concatenate(indices)
        weights = np.concatenate(weights)

        def deposit(values: np.ndarray) -> np.ndarray:
            return np.bincount(inverse, weights=values[indices] * weights)

        fields = (self.density, self.fuel, self.flame, self.emission)
        carrier = np.where(self.density > _VOLUME_EPSILON, self.density, np.maximum.reduce(fields[1:]))
        deposited = deposit(carrier)
        keep = deposited > _VOLUME_EPSILON
        amounts = [deposit(values)[keep] for values in fields]
        mixed = [deposit(carrier * values)[keep] / deposited[keep]
                 for values in (self.temperature, *self.velocity.T)]
        self._resize(tuple(map(tuple, keys[keep].tolist())))
        self.density[:], self.fuel[:], self.flame[:], self.emission[:] = amounts
        self.temperature[:] = mixed[0]
        self.velocity[:] = np.column_stack(mixed[1:])

    def step(self, volume: Any, dt: float) -> None:
        self._advect(volume, volume.transport_scale(dt))
        self.density *= max(0.0, 1.0 - float(volume.dissipation) * dt)
        self.fuel = np.maximum(0.0, self.fuel - self.flame * dt)
        self.flame = np.clip(self.flame + self.fuel * dt - float(volume.cooling) * dt, 0.0, 1.0)
        self.temperature += (20.0 - self.temperature) * min(1.0, float(volume.cooling) * dt)
        self.velocity[:, 1] += (
            float(volume.buoyancy) * np.maximum(0.0, self.temperature - 20.0) * 0.001 * dt
        )
        if int(getattr(volume, "pressure_iterations", 0)) > 0 and len(self.velocity):
            self._project_velocity(volume)

    def _project_velocity(self, volume: Any) -> None:
        # Rebuild adjacency only after a topology change and only when projection is enabled.
        if len(self.neighbors) != len(self.keys):
            lookup = {key: index for index, key in enumerate(self.keys)}
            self.neighbors = np.full((len(self.keys), 6), -1, dtype=np.int64)
            for index, key in enumerate(self.keys):
                for axis in range(3):
                    for side, offset in enumerate((-1, 1)):
                        neighbor = list(key)
                        neighbor[axis] += offset
                        self.neighbors[index, axis * 2 + side] = lookup.get(tuple(neighbor), -1)
            self.pressure = np.zeros(len(self.keys), dtype=np.float64)
            self.divergence = np.zeros(len(self.keys), dtype=np.float64)
        spacing = max(1.0e-6, float(volume.voxel_size))
        self.divergence.fill(0.0)
        for axis in range(3):
            negative = self.neighbors[:, axis * 2]
            positive = self.neighbors[:, axis * 2 + 1]
            negative_velocity = np.where(negative >= 0, self.velocity[np.maximum(negative, 0), axis], self.velocity[:, axis])
            positive_velocity = np.where(positive >= 0, self.velocity[np.maximum(positive, 0), axis], self.velocity[:, axis])
            self.divergence += (positive_velocity - negative_velocity) / (2.0 * spacing)
        self.pressure.fill(0.0)
        valid = self.neighbors >= 0
        neighbor_count = np.sum(valid, axis=1)
        for _ in range(max(1, int(volume.pressure_iterations))):
            gathered = self.pressure[np.maximum(self.neighbors, 0)] * valid
            self.pressure = np.where(
                neighbor_count > 0,
                (np.sum(gathered, axis=1) - self.divergence * spacing * spacing)
                / np.maximum(1, neighbor_count),
                0.0,
            )
        strength = max(0.0, min(1.0, float(volume.projection_strength)))
        for axis in range(3):
            negative = self.neighbors[:, axis * 2]
            positive = self.neighbors[:, axis * 2 + 1]
            negative_pressure = np.where(negative >= 0, self.pressure[np.maximum(negative, 0)], self.pressure)
            positive_pressure = np.where(positive >= 0, self.pressure[np.maximum(positive, 0)], self.pressure)
            self.velocity[:, axis] -= strength * (positive_pressure - negative_pressure) / (2.0 * spacing)

    def download(self, volume: Any) -> int:
        retained = self.active()
        next_cells: dict[tuple[int, int, int], Any] = {}
        for index in np.flatnonzero(retained).tolist():
            key = self.keys[index]
            cell = volume.cells.get(key) or SparseVolumeCell()
            cell.density = float(self.density[index])
            cell.temperature = float(self.temperature[index])
            cell.fuel = float(self.fuel[index])
            cell.flame = float(self.flame[index])
            cell.emission = float(self.emission[index])
            cell.velocity = tuple(float(value) for value in self.velocity[index])
            next_cells[key] = cell
        volume.cells = next_cells
        return len(next_cells)

    @property
    def memory_bytes(self) -> int:
        return sum(
            int(value.nbytes) for value in (
                self.density, self.temperature, self.fuel, self.flame, self.emission, self.velocity,
                self.neighbors, self.pressure, self.divergence,
            )
        )


def step_native_sparse_volumes(
    world: Any, dt: float, *, resident_output: bool = False
) -> dict[str, Any]:
    buffers = getattr(world, "_native_sparse_volume_buffers", None)
    if not isinstance(buffers, dict):
        buffers = {}
        world._native_sparse_volume_buffers = buffers
    started = time.perf_counter()
    active_cells = 0
    memory_bytes = 0
    reallocations = 0
    authoritative = getattr(world, "_native_volumes_authoritative", False)
    reused_resident_state = False
    uploaded = False
    for name, volume in world.volumes.items():
        state = buffers.get(name)
        if not isinstance(state, NativeSparseVolumeBuffers):
            state = NativeSparseVolumeBuffers()
            buffers[name] = state
        if authoritative and state._owner is not None and state._owner() is volume:
            reused_resident_state = True
        else:
            state.upload(volume)
            uploaded = True
        state.step(volume, float(dt))
        if resident_output:
            active_cells += int(np.count_nonzero(state.active()))
        else:
            active_cells += state.download(volume)
        memory_bytes += state.memory_bytes
        reallocations += state.reallocations
    stale = set(buffers) - set(world.volumes)
    for name in stale:
        del buffers[name]
    world._native_volumes_authoritative = bool(resident_output)
    return {
        "volume_ms": (time.perf_counter() - started) * 1000.0,
        "volume_cells": active_cells,
        "volume_memory_bytes": memory_bytes,
        "volume_buffer_reallocations": reallocations,
        "volume_residency": "persistent_host_soa",
        "volume_resident_output": bool(resident_output),
        "volume_reused_resident_state": reused_resident_state,
        "volume_synchronization_points": int(uploaded) + int(bool(world.volumes) and not resident_output),
        "volume_projection_iterations": sum(
            max(0, int(getattr(volume, "pressure_iterations", 0))) for volume in world.volumes.values()
        ),
    }


def synchronize_native_sparse_volumes(world: Any) -> bool:
    states = getattr(world, "_native_sparse_volume_buffers", None)
    if not isinstance(states, dict) or not getattr(world, "_native_volumes_authoritative", False):
        return False
    for name, volume in world.volumes.items():
        state = states.get(name)
        if isinstance(state, NativeSparseVolumeBuffers) and state._owner is not None and state._owner() is volume:
            state.download(volume)
    world._native_volumes_authoritative = False
    return True


__all__ = [
    "NativeSparseVolumeBuffers", "step_native_sparse_volumes", "synchronize_native_sparse_volumes",
]
