"""Budgeted World Partition residency with deterministic source prioritization."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
import math
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class StreamingSource:
    source_id: str
    position: tuple[float, float]
    loading_range: float
    priority: int = 0
    velocity: tuple[float, float] = (0.0, 0.0)


@dataclass
class StreamingCellState:
    cell_id: str
    bounds: tuple[float, float, float, float]
    memory_mb: float
    members: tuple[str, ...] = ()
    resident: bool = False
    requested: bool = False
    last_required_frame: int = -1
    hlod_asset_id: str = ""
    data_layers: tuple[str, ...] = ()
    active: bool = False
    layers_loaded: bool = True

    @property
    def center(self) -> tuple[float, float]:
        return ((self.bounds[0] + self.bounds[2]) * 0.5, (self.bounds[1] + self.bounds[3]) * 0.5)


@dataclass(frozen=True)
class StreamingFrameReceipt:
    frame: int
    loaded: tuple[str, ...]
    unloaded: tuple[str, ...]
    resident: tuple[str, ...]
    queued: tuple[str, ...]
    memory_mb: float
    budget_memory_mb: float
    budget_cells: int
    dropped_requests: int
    activated: tuple[str, ...] = ()
    deactivated: tuple[str, ...] = ()
    active: tuple[str, ...] = ()
    hlod_visible: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class WorldStreamingRuntime:
    def __init__(
        self, cells: Sequence[StreamingCellState], *, maximum_loaded_cells: int = 256,
        memory_mb: float = 2048.0, maximum_requests: int = 16, unload_hysteresis_frames: int = 8,
        preload_seconds: float = 0.35,
        data_layers: Mapping[str, str] | None = None,
    ) -> None:
        self.cells = {cell.cell_id: cell for cell in cells}
        self.maximum_loaded_cells = max(1, int(maximum_loaded_cells))
        self.memory_budget_mb = max(1.0, float(memory_mb))
        self.maximum_requests = max(1, int(maximum_requests))
        self.unload_hysteresis_frames = max(0, int(unload_hysteresis_frames))
        self.preload_seconds = max(0.0, float(preload_seconds))
        self.data_layers = {str(key): _data_layer_state(value) for key, value in dict(data_layers or {}).items()}
        self.frame = 0

    @classmethod
    def from_manifest(cls, manifest: Mapping[str, Any]) -> "WorldStreamingRuntime":
        cells = []
        for row in manifest.get("cells") or ():
            source = dict(row); bounds = tuple(float(value) for value in source.get("bounds") or (0, 0, 0, 0))
            members = tuple(str(item.get("asset_id") or "") for item in source.get("members") or () if str(item.get("asset_id") or ""))
            cells.append(StreamingCellState(
                str(source.get("id") or ""), bounds[:4],
                float(source.get("memory_mb", max(1.0, len(members) * 4.0))), members,
                hlod_asset_id=str(source.get("hlod_asset_id") or source.get("hlod_entity") or ""),
                data_layers=tuple(str(value) for value in source.get("data_layers") or ()),
            ))
        budgets = dict(manifest.get("budgets") or {})
        layers = {
            str(row.get("id") or ""): str(row.get("state") or "activated")
            for row in manifest.get("data_layers") or () if isinstance(row, Mapping) and str(row.get("id") or "")
        }
        return cls(cells, maximum_loaded_cells=int(budgets.get("maximum_loaded_cells", 256)),
                   memory_mb=float(budgets.get("memory_mb", 2048)),
                   maximum_requests=int(budgets.get("maximum_requests", 16)),
                   unload_hysteresis_frames=int(budgets.get("unload_hysteresis_frames", 8)),
                   preload_seconds=float(budgets.get("preload_seconds", 0.35)), data_layers=layers)

    def set_data_layer_state(self, layer_id: str, state: str) -> None:
        key = str(layer_id)
        if key not in self.data_layers:
            raise KeyError(f"Unknown streaming data layer: {key}")
        self.data_layers[key] = _data_layer_state(state)

    def tick(self, sources: Sequence[StreamingSource], *, delta_seconds: float = 1 / 60) -> StreamingFrameReceipt:
        self.frame += 1
        ranked: list[tuple[int, float, str]] = []
        forecasts = []
        for source in sources:
            if source.loading_range < 0 or not all(
                math.isfinite(value) for value in (*source.position, *source.velocity, source.loading_range)
            ):
                continue
            # Match native streaming. A jump beyond the loading radius in one
            # frame invalidates the velocity estimate for that frame.
            travel = math.hypot(*source.velocity) * delta_seconds
            lead = self.preload_seconds if 0 <= travel <= source.loading_range else 0.0
            predicted = (source.position[0] + source.velocity[0] * lead,
                         source.position[1] + source.velocity[1] * lead)
            forecasts.append((source, predicted))
        for cell in self.cells.values():
            cell.layers_loaded = all(self.data_layers.get(layer) in {"loaded", "activated"} for layer in cell.data_layers)
            if not cell.layers_loaded:
                cell.requested = False
                continue
            best: tuple[int, float] | None = None
            for source, predicted in forecasts:
                distance = _distance_to_bounds(predicted, cell.bounds)
                if distance > source.loading_range:
                    if (predicted == source.position or
                            _distance_to_bounds(source.position, cell.bounds) > source.loading_range):
                        continue
                    distance = source.loading_range
                candidate = (-int(source.priority), distance)
                if best is None or candidate < best:
                    best = candidate
            cell.requested = best is not None
            if best is not None:
                cell.last_required_frame = self.frame
                ranked.append((best[0], best[1], cell.cell_id))
        ranked.sort()
        selected: list[str] = []; selected_memory = 0.0; dropped = 0
        for _priority, _distance, cell_id in ranked:
            cell = self.cells[cell_id]
            if len(selected) >= self.maximum_loaded_cells or selected_memory + cell.memory_mb > self.memory_budget_mb:
                dropped += 1; continue
            selected.append(cell_id); selected_memory += cell.memory_mb
        selected_set = set(selected)
        loaded: list[str] = []; unloaded: list[str] = []
        residents = [cell for cell in self.cells.values() if cell.resident]
        resident_count = len(residents)
        resident_memory = sum(cell.memory_mb for cell in residents)
        eviction = sorted((cell for cell in residents if cell.cell_id not in selected_set),
                          key=lambda cell: (cell.last_required_frame, cell.cell_id))

        def evict(cell: StreamingCellState) -> None:
            nonlocal resident_count, resident_memory
            cell.resident = False
            resident_count -= 1
            resident_memory -= cell.memory_mb
            unloaded.append(cell.cell_id)

        # Keep hysteresis when there is room. A handoff may never exceed
        # these hard residency budgets just to keep an older cell warm.
        retained = []
        for cell in eviction:
            if self.frame - cell.last_required_frame > self.unload_hysteresis_frames:
                evict(cell)
            else:
                retained.append(cell)
        candidates = deque(retained)
        while candidates and (resident_count > self.maximum_loaded_cells or resident_memory > self.memory_budget_mb):
            evict(candidates.popleft())
        request_budget = self.maximum_requests
        for cell_id in selected:
            cell = self.cells[cell_id]
            if cell.resident or request_budget <= 0:
                continue
            while (resident_count >= self.maximum_loaded_cells
                   or resident_memory + cell.memory_mb > self.memory_budget_mb):
                if not candidates:
                    break
                evict(candidates.popleft())
            if resident_count < self.maximum_loaded_cells and resident_memory + cell.memory_mb <= self.memory_budget_mb:
                cell.resident = True
                resident_count += 1
                resident_memory += cell.memory_mb
                loaded.append(cell_id)
                request_budget -= 1
        activated: list[str] = []; deactivated: list[str] = []
        for cell in self.cells.values():
            next_active = cell.resident and all(self.data_layers.get(layer) == "activated" for layer in cell.data_layers)
            if next_active and not cell.active: activated.append(cell.cell_id)
            if cell.active and not next_active: deactivated.append(cell.cell_id)
            cell.active = next_active
        resident = tuple(sorted(cell.cell_id for cell in self.cells.values() if cell.resident))
        active = tuple(sorted(cell.cell_id for cell in self.cells.values() if cell.active))
        hlod_visible = tuple(sorted(cell.cell_id for cell in self.cells.values()
                                    if cell.hlod_asset_id and cell.layers_loaded and not cell.resident))
        queued = tuple(cell_id for cell_id in selected if not self.cells[cell_id].resident)
        memory = sum(cell.memory_mb for cell in self.cells.values() if cell.resident)
        return StreamingFrameReceipt(self.frame, tuple(loaded), tuple(unloaded), resident, queued,
                                     memory, self.memory_budget_mb, self.maximum_loaded_cells, dropped,
                                     tuple(sorted(activated)), tuple(sorted(deactivated)), active, hlod_visible)

    def diagnostics(self) -> dict[str, Any]:
        resident = [cell for cell in self.cells.values() if cell.resident]
        return {"frame": self.frame, "cell_count": len(self.cells), "resident_cells": len(resident),
                "resident_memory_mb": sum(cell.memory_mb for cell in resident),
                "memory_budget_mb": self.memory_budget_mb, "cell_budget": self.maximum_loaded_cells,
                "requested_cells": sum(cell.requested for cell in self.cells.values()),
                "active_cells": sum(cell.active for cell in self.cells.values()),
                "visible_hlod_cells": sum(bool(cell.hlod_asset_id and cell.layers_loaded and not cell.resident)
                                           for cell in self.cells.values()),
                "data_layers": dict(sorted(self.data_layers.items()))}


def _distance_to_bounds(position: tuple[float, float], bounds: tuple[float, float, float, float]) -> float:
    x = max(bounds[0], min(bounds[2], position[0])); z = max(bounds[1], min(bounds[3], position[1]))
    return math.hypot(position[0] - x, position[1] - z)


def _data_layer_state(value: Any) -> str:
    state = str(value or "").strip().lower()
    if state not in {"unloaded", "loaded", "activated"}:
        raise ValueError(f"Invalid streaming data-layer state: {value!r}")
    return state


__all__ = ["StreamingCellState", "StreamingFrameReceipt", "StreamingSource", "WorldStreamingRuntime"]
