"""Transfer an inspected SI field to Garden's compact world-space volume texture."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import struct
import uuid

import numpy as np

BLOB = "simulation/volume.tcvol"
HEADER = struct.Struct("<8sIII")
MAGIC = b"TCVOL1\0\0"
SEQUENCE = b"TCVOL2\0\0"


def export_grid(result, path):
    """Keep the full history in CSV/JSON. VTK samples are at cell centers."""
    frames = result["frames"]
    grid = frames[-1]["volume"]
    nx, ny, nz = grid["shape"]
    spacing = [s/n for s, n in zip(grid["size"], grid["shape"])]
    fields = grid["fields"]
    with path.open("w", encoding="utf-8", newline="") as stream:
        if path.suffix.lower() == ".json":
            json.dump(result, stream, allow_nan=False)
        elif path.suffix.lower() == ".csv":
            writer = csv.writer(stream)
            writer.writerow(("step", "time_s", "x_m", "y_m", "z_m", *fields))
            dx, dy, dz = spacing
            for frame in frames:
                samples = frame["volume"]["fields"]
                for i, values in enumerate(zip(*(samples[k] for k in fields))):
                    writer.writerow((frame["step"], frame["time_s"], (i % nx+.5)*dx,
                                     (i//nx % ny+.5)*dy, (i//(nx*ny)+.5)*dz, *values))
        else:
            stream.write(f"# vtk DataFile Version 3.0\nGarden SI cells at t={frames[-1]['time_s']} s\n")
            stream.write(f"ASCII\nDATASET STRUCTURED_POINTS\nDIMENSIONS {nx} {ny} {nz}\n")
            print("ORIGIN", *(h*.5 for h in spacing), file=stream)
            print("SPACING", *spacing, file=stream)
            print("POINT_DATA", nx*ny*nz, file=stream)
            for name, values in fields.items():
                stream.write(f"SCALARS {name} double\nLOOKUP_TABLE default\n")
                stream.writelines(f"{x}\n" for x in values)
    return str(path)


def _numbers(values, n, name):
    if (not isinstance(values, (list, tuple)) or len(values) != n or
            any(type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 3.e38 for x in values)):
        raise ValueError(f"Provide {n} finite numbers for {name}.")
    return list(map(float, values))


def _placement(center, size, extinction):
    center = _numbers(center, 3, "center")
    size = _numbers(size, 3, "size")
    rate, = _numbers([extinction], 1, "extinction")
    if min(size) < 1.e-9 or rate < 1.e-37:
        raise ValueError("Volume dimensions and extinction must be positive and representable.")
    return dict(center=center, size=size, extinction=rate)


def volume_appearance(*, transfer_layers=None, visible=True):
    """Validate a bottom-to-top stack operating on the original normalized samples.

    Empty stacks use the legacy physical sample palette. Thresholds may descend,
    and matching thresholds produce a hard step. Hiding the volume does not
    unbind its two fields from surface materials.
    """
    from ..rendering.surface_authoring import linear_rgb

    if transfer_layers is None:
        transfer_layers = []
    if not isinstance(transfer_layers, (list, tuple)) or type(visible) is not bool:
        raise ValueError("Use an ordered transfer layer list and a boolean volume visibility.")
    layers = []
    allowed = {"name", "enabled", "channel", "low", "high", "tint", "opacity", "emission"}
    for index, layer in enumerate(transfer_layers, 1):
        if not isinstance(layer, dict) or set(layer) - allowed:
            raise ValueError(f"Volume layer {index} is invalid or has unknown controls.")
        name = layer.get("name", f"Layer {index}")
        enabled = layer.get("enabled", True)
        channel = layer.get("channel", "density")
        if not isinstance(name, str) or not name.strip() or type(enabled) is not bool:
            raise ValueError(f"Volume layer {index} needs a name and boolean enabled flag.")
        if channel not in ("density", "temperature", "heat"):
            raise ValueError(f"Choose density or heat for {name}.")
        tint = layer.get("tint", "#ffffff")
        if not isinstance(tint, str):
            raise ValueError(f"Use a #RRGGBB tint for {name}.")
        linear_rgb(tint)
        low, high, opacity, emission = _numbers(
            [layer.get("low", 0.), layer.get("high", 1.), layer.get("opacity", 1.),
             layer.get("emission", 0.)], 4, name,
        )
        if not (0 <= low <= 1 and 0 <= high <= 1 and 0 <= opacity <= 1 and 0 <= emission <= 16):
            raise ValueError(f"Use thresholds and opacity from 0 to 1 and emission from 0 to 16 for {name}.")
        layers.append(dict(name=name.strip(), enabled=enabled, channel="heat" if channel == "temperature" else channel,
                           low=low, high=high, tint=tint, opacity=opacity, emission=emission))
    if sum(layer["enabled"] for layer in layers) > 16:
        raise ValueError("The GPU transfer stack supports up to 16 enabled volume layers.")
    return {"transfer_layers": layers, "visible": visible}


def _transfer_record(metadata):
    from ..rendering.surface_authoring import linear_rgb

    appearance = volume_appearance(transfer_layers=metadata.get("transfer_layers"),
                                   visible=metadata.get("visible", True))
    layers = appearance["transfer_layers"]
    if not layers and appearance["visible"]:
        return ()
    active = [layer for layer in layers if layer["enabled"]]
    draw = appearance["visible"] and (not layers or bool(active))
    controls = ["TRANSFER_V1", "1" if draw else "0"]
    for layer in active:
        controls.extend((int(layer["channel"] == "heat"), layer["low"], layer["high"],
                         *linear_rgb(layer["tint"]), layer["opacity"], layer["emission"]))
    return controls


def _normalized(frames, index, key, limits):
    if key not in frames[index]["volume"]["fields"]:
        raise ValueError(f"Unknown volume field {key!r}.")
    if limits is None:
        # Fix the range over the complete sequence so frame-to-frame changes are physical.
        low = min(min(frame["volume"]["fields"][key]) for frame in frames)
        high = max(max(frame["volume"]["fields"][key]) for frame in frames)
        if math.isclose(low, high, rel_tol=1.e-12, abs_tol=1.e-12):
            low, high = min(0., low), max(high, 1.)
    else:
        low, high = _numbers(limits, 2, key)
    if high <= low:
        raise ValueError(f"Set an increasing range for {key}.")
    data = np.asarray(frames[index]["volume"]["fields"][key], dtype=np.float64)
    if data.ndim != 1 or not np.isfinite(data).all():
        raise ValueError("Expected a finite scalar volume.")
    return np.clip((data-low)/(high-low), 0., 1.).astype("<f4").tobytes(), [low, high]


def preview_planes(frame, placement):
    """Normalize one live solver sample with the same physical ranges used for playback."""
    grid = frame.get("volume") or {}
    shape = placement.get("shape")
    if (not isinstance(shape, (list, tuple)) or len(shape) != 3
            or any(type(n) is not int or not 1 <= n <= 2048 for n in shape)
            or math.prod(shape) > 16777216 or tuple(grid.get("shape", ())) != tuple(shape)):
        raise ValueError("Match the baked grid dimensions or bake the new grid to this level first.")
    channels = (placement.get("channel"), "temperature")
    limits = (placement.get("value_range"), placement.get("temperature_range"))
    planes = []
    for channel, bounds in zip(channels, limits):
        field = grid.get("fields", {}).get(channel)
        if field is None or len(field) != math.prod(shape) or bounds is None:
            raise ValueError(f"Use an experiment that supplies the level's {channel} grid and range.")
        planes.append(_normalized([frame], 0, channel, bounds)[0])
    return HEADER.pack(b"TCVLIVE1", *shape), *planes, b"TCVEND01"


def _ordered_cells(density, shape):
    """Order nonempty cells on a Morton curve to pair nearby regions without a dense cost matrix."""
    indices = np.flatnonzero(density)
    if not len(indices):
        raise ValueError("The chosen opacity field is empty. Select a visible channel or an earlier sample.")
    xyz = np.column_stack(np.unravel_index(indices, shape[::-1]))[:, ::-1]
    code = np.zeros(len(indices), dtype=np.int64)
    for bit in range(max(shape).bit_length()):
        for axis in range(3):
            code |= ((xyz[:, axis] >> bit) & 1) << (3*bit+axis)
    order = np.argsort(code)
    weight = density[indices[order]].astype(np.float64)
    cumulative = weight.cumsum()
    return indices[order], xyz[order], cumulative/cumulative[-1], cumulative[-1]


def _form_frames(opacity, heat, shape, target, steps):
    # Couple the cumulative mass distributions, then move each packet through
    # the grid with trilinear deposition. No nearest-point all-pairs search.
    density = np.frombuffer(opacity, dtype="<f4")
    src, xyz, a, total = _ordered_cells(density, shape)
    _, dest, b, end_total = _ordered_cells(target, shape)
    boundaries = np.union1d(a, b)
    weights = np.diff(boundaries, prepend=0.)
    origins = np.searchsorted(a, boundaries)
    start = xyz[origins]
    offset = dest[np.searchsorted(b, boundaries)] - start
    energy = weights * np.frombuffer(heat, dtype="<f4")[src[origins]]
    nx, ny, nz = shape
    for i in range(1, steps+1):
        u = i / steps
        u = u*u*(3.-2.*u)
        points = start + offset*u
        base = np.floor(points).astype(np.int64)
        fraction = points-base
        mass, color = np.zeros_like(density, dtype=float), np.zeros_like(density, dtype=float)
        for corner in range(8):
            bit = np.array([corner & 1, (corner >> 1) & 1, (corner >> 2) & 1])
            w = np.prod(np.where(bit, fraction, 1.-fraction), axis=1)
            x, y, z = np.minimum(base+bit, (nx-1, ny-1, nz-1)).T
            ids = x+nx*(y+ny*z)
            mass += np.bincount(ids, w*weights, minlength=len(mass))
            color += np.bincount(ids, w*energy, minlength=len(mass))
        np.divide(color, mass, out=color, where=mass>0.)
        opacity = np.clip(mass*((1.-u)*total+u*end_total), 0., 1.)
        yield opacity.astype("<f4").tobytes(), np.clip(color, 0., 1.).astype("<f4").tobytes()


def fit_target(target, shape, size):
    """Fit without distorting a posed target, with a small border for the interpolation footprint."""
    from .mesh_volume import from_mesh, occupancy

    vertices = np.asarray(target["vertices"], dtype=float)
    mid = (vertices.min(axis=0)+vertices.max(axis=0))*.5
    span = np.ptp(vertices, axis=0)
    if not np.isfinite(span).all() or span.max() <= 0.:
        raise ValueError("Target geometry has no usable extent.")
    extent = np.asarray(size)*np.max(span/size)*1.1
    source = from_mesh(vertices, target["triangles"], shape, mode="surface",
                       bounds=[(mid-.5*extent).tolist(), (mid+.5*extent).tolist()])
    return occupancy(source, shape).ravel()


def bake(result, *, sample=-1, channel="temperature", value_range=None, temperature_range=None,
         center=(0., 1.5, 2.), size=None, extinction=3., playback_seconds=0.,
         target=None, form_seconds=0., transfer_layers=None, visible=True):
    """Return editable placement metadata and two contiguous x-fastest float32 scalar planes."""
    if result.get("domain") != "volume_3d" or not result.get("verified") or not result.get("complete"):
        raise ValueError("Complete and verify a 3D simulation before placing a sample.")
    appearance = volume_appearance(transfer_layers=transfer_layers, visible=visible)
    frames = result["frames"]
    if type(sample) is not int or not -len(frames) <= sample < len(frames):
        raise ValueError("Select an existing sample index.")
    frame = frames[sample]
    grid = frame["volume"]
    shape = grid["shape"]
    opacity, value_range = _normalized(frames, sample, channel, value_range)
    heat, temperature_range = _normalized(frames, sample, "temperature", temperature_range)
    duration, = _numbers([playback_seconds], 1, "playback_seconds")
    if duration < 0:
        raise ValueError("Use zero for a static volume or a positive duration for animated playback.")
    form, = _numbers([form_seconds], 1, "form_seconds")
    if form < 0 or bool(form) != (target is not None):
        raise ValueError("Select a target mesh and positive formation time together.")
    placement = _placement(center, grid["size"] if size is None else size, extinction)
    count = len(frames) if duration else 1
    # Interpolate in space as well as time. Motion is sampled about once per cell.
    extra = max(shape) if form else 0
    if math.prod(shape)*(count+extra) > 16777216:
        raise ValueError("Volume playback exceeds 16 Mi voxels. Increase sample_every or reduce the grid.")
    if duration or form:
        if duration and (count < 2 or frames[0]["step"] != 0):
            raise ValueError("Animated playback needs the full sequence from step zero.")
        times = [f["step"]/frames[-1]["step"]*duration for f in frames] if duration else [0.]
        times.extend(duration+form*(i+1)/extra for i in range(extra))
        times = np.asarray(times, dtype="<f4")
        if not np.isfinite(times).all() or np.any(np.diff(times) <= 0.):
            raise ValueError("Playback times must increase at float32 precision.")
        chunks = [HEADER.pack(SEQUENCE, *shape), struct.pack("<I", count+extra), times.tobytes()]
        for i in range(count) if duration else (sample,):
            chunks.extend((_normalized(frames, i, channel, value_range)[0],
                           _normalized(frames, i, "temperature", temperature_range)[0]))
        if form:
            mask = fit_target(target, shape, placement["size"])
            for density_plane, heat_plane in _form_frames(chunks[-2], chunks[-1], shape, mask, extra):
                chunks.extend((density_plane, heat_plane))
        blob = b"".join(chunks)
        if duration:
            frame = frames[-1]
    else:
        blob = HEADER.pack(MAGIC, *shape) + opacity + heat
    metadata = dict(experiment=result["experiment"], step=frame["step"], time_s=frame["time_s"],
                    channel=channel, value_range=value_range, temperature_range=temperature_range,
                    shape=shape, playback_seconds=duration, samples=count+extra, sha256=hashlib.sha256(blob).hexdigest(),
                    **placement, **appearance)
    if form:
        metadata.update(target_mesh_asset_id=target["asset_id"], target_kind=target["kind"],
                        target_clip=target["clip"], target_time_s=target["time_s"], form_seconds=form,
                        target_cells=int(mask.sum()))
    return metadata, blob


def compile_volume(metadata, blobs, destination):
    """Create a movable, content-addressed asset. Never accept a file path from the scene."""
    blob = blobs.get(BLOB)
    if not blob or len(blob) < HEADER.size or hashlib.sha256(blob).hexdigest() != metadata.get("sha256"):
        raise ValueError("Missing or damaged baked volume. Bake the volume again.")
    magic, *shape = HEADER.unpack_from(blob)
    if (shape != metadata.get("shape") or min(shape) < 1 or max(shape) > 2048
            or math.prod(shape) > 16777216 or magic not in (MAGIC, SEQUENCE)):
        raise ValueError("Invalid volume dimensions.")
    offset, count = HEADER.size, 1
    if magic == SEQUENCE:
        if len(blob) < 24:
            raise ValueError("Incomplete volume animation.")
        count, = struct.unpack_from("<I", blob, offset)
        offset += 4*(count+1)
        if count < 2 or offset > len(blob):
            raise ValueError("Incomplete volume timeline.")
        times = np.frombuffer(blob, dtype="<f4", offset=24, count=count)
        if times[0] != 0 or not np.isfinite(times).all() or not (np.diff(times) > 0.).all():
            raise ValueError("Invalid volume timestamps.")
    cells = math.prod(shape)*count
    if count != metadata.get("samples", 1) or cells > 16777216 or len(blob) != offset + cells*8:
        raise ValueError("Invalid volume sample count.")
    data = np.frombuffer(blob, dtype="<f4", offset=offset)
    if not (data.min() >= 0. and data.max() <= 1.):
        raise ValueError("Invalid normalized volume.")
    placement = _placement(metadata["center"], metadata["size"], metadata["extinction"])
    asset_id = "volume_" + metadata["sha256"]
    params = (*placement["center"], *placement["size"], placement["extinction"], *_transfer_record(metadata))
    relative = materialize(destination, f"{asset_id}.tcvol", blob)
    return (dict(id=asset_id, type="data", source=relative, content_hash=metadata["sha256"]),
            "\t".join(("SCIENTIFIC_VOLUME", relative, *map(str, params))))


def materialize(destination, filename, blob):
    """Publish compiler-named resources beside the manifest."""
    relative = f"Assets/{filename}"
    target = destination.parent / relative
    if target.resolve().parent != destination.resolve().parent / "Assets":
        raise ValueError("The resource must stay inside the build.")
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file() or target.read_bytes() != blob:
        temp = target.with_suffix("." + uuid.uuid4().hex + ".tmp")
        try:
            temp.write_bytes(blob)
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    return relative
