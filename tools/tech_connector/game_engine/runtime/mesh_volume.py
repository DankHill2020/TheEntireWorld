"""Portable cell occupancy from indexed geometry in original XYZ units.

Solids sample cell centers with odd-even parity, independent of face winding.
Surfaces conservatively include every cell whose closed box touches a triangle.
Binary occupancy is not an exact subcell volume fraction or a moving collider.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
from collections.abc import Mapping
from numbers import Integral, Real

import numpy as np


_ENCODING = "bits-zyx-little-base64"
_FIELDS = {"shape", "bounds", "mode", "occupied_cells", "encoding", "data", "checksum"}
_EPS = np.finfo(np.float64).eps * 32


def _shape(values):
    if (not isinstance(values, (list, tuple)) or len(values) != 3
            or any(isinstance(n, bool) or not isinstance(n, Integral) or n < 1 for n in values)):
        raise ValueError("Provide three positive integer mesh cell counts in XYZ order.")
    dims = tuple(map(int, values))
    if math.prod(dims) * 8 > 128 * 1024**2:
        raise ValueError("Decoded occupancy would exceed the 128 MiB scalar field budget.")
    return dims


def _coordinates(values, label):
    a = np.asarray(values)
    if a.dtype.kind not in "iuf" or a.ndim != 2 or a.shape[1] != 3 or not len(a) or not np.isfinite(a).all():
        raise ValueError(f"{label} must contain finite XYZ triples.")
    return a.astype(np.float64, copy=False)


def _bounds(values):
    a = _coordinates(values, "Bounds")
    if len(a) != 2 or not (a[1] > a[0]).all() or not np.isfinite(a[1]-a[0]).all():
        raise ValueError("Require finite lower and upper XYZ bounds with strictly positive extent.")
    return a


def _require_solid(triangles, count):
    """Require two incident faces per edge and a single cycle at every vertex."""
    corners = np.arange(triangles.size).reshape(triangles.shape)
    edges = np.stack((triangles, np.roll(triangles, -1, axis=1)), axis=-1).reshape(-1, 2)
    ends = np.stack((corners, np.roll(corners, -1, axis=1)), axis=-1).reshape(-1, 2)
    reverse = edges[:, 0] > edges[:, 1]
    edges[reverse] = edges[reverse, ::-1]
    ends[reverse] = ends[reverse, ::-1]
    order = np.lexsort((edges[:, 0], edges[:, 1]))
    pairs = edges[order]
    if (len(pairs) % 2 or not np.array_equal(pairs[0::2], pairs[1::2])
            or np.all(pairs[1:-1:2] == pairs[2::2], axis=1).any()):
        raise ValueError("Solid seeds need a closed two-manifold. Repair open or shared edges or use surface mode.")
    # Join the two corners at each endpoint across each edge. A pinched
    # vertex splits into several unrelated cycles, even when every edge pairs.
    a, b = ends[order[0::2]].ravel(), ends[order[1::2]].ravel()
    roots = np.arange(triangles.size)
    while True:
        first, last = roots[a], roots[b]
        if np.array_equal(first, last):
            break
        np.minimum.at(roots, np.maximum(first, last), np.minimum(first, last))
        roots = roots[roots]
    if np.count_nonzero(roots == np.arange(len(roots))) != count:
        raise ValueError("Non-manifold vertex joins disconnected shells. Separate them or use surface mode.")


def _scanlines(start, stop):
    """Yield bounded batches of candidate YZ rows and their triangle indices."""
    width, height = np.maximum(stop[:, 1:]-start[:, 1:]+1, 0).T
    offsets = np.cumsum(width*height)
    for first in range(0, int(offsets[-1]), 32768):
        row = np.arange(first, min(first+32768, offsets[-1]))
        i = np.searchsorted(offsets, row, side="right")
        y, z = start[i, 1:].T
        z_offset, y_offset = np.divmod(row - offsets[i] + width[i]*height[i], width[i])
        yield i, y+y_offset, z+z_offset


def _solid(points, shape):
    nx, ny, nz = shape
    toggles = np.zeros((nz, ny, nx+1), dtype=np.uint8)
    # A half-open edge rule assigns a ray through a shared diagonal to one
    # side only. Tangent pairs cancel instead of opening a spurious interior.
    projected = np.cross(points[:, 1]-points[:, 0], points[:, 2]-points[:, 0])[:, 0]
    visible = projected != 0.
    points, projected = points[visible], projected[visible]
    if not len(points):
        raise ValueError("Closed mesh has no projected volume.")
    start = np.ceil(points.min(axis=1)-.5).astype(np.int64)
    stop = np.floor(points.max(axis=1)-.5).astype(np.int64)
    for i, y, z in _scanlines(start, stop):
        sign = np.sign(projected[i])
        include = np.ones(len(i), dtype=bool)
        crossing = np.zeros(len(i))
        for j in range(3):
            a, b = points[i, (j+1)%3], points[i, (j+2)%3]
            dy, dz = (b[:, 1:]-a[:, 1:]).T
            forward = (dz > 0.) | ((dz == 0.) & (dy < 0.))
            anchor = np.where(forward[:, None], a, b)
            edge = sign*(dy*(z+.5-anchor[:, 2])-dz*(y+.5-anchor[:, 1]))
            include &= (edge > 0.) | ((edge == 0.) & (forward == (sign > 0.)))
            crossing += edge * points[i, j, 0]
        x = crossing[include] / np.abs(projected[i[include]])
        cut = np.clip(np.ceil(x-.5-_EPS*nx), 0, nx).astype(np.int64)
        np.bitwise_xor.at(toggles, (z[include], y[include], cut), 1)
    np.bitwise_xor.accumulate(toggles, axis=2, out=toggles)
    if toggles[:, :, -1].any():
        raise ValueError("Unmatched scanline crossings. Check for intersecting or ill-conditioned faces.")
    return toggles[:, :, :-1]


def _surface(points, shape):
    """Triangle/box separating axes clipped to a run of cells in each YZ row."""
    nx, ny, nz = shape
    runs = np.zeros((nz, ny, nx+1), dtype=np.int32)
    eps = _EPS * max(shape)
    for first in range(0, len(points), 2048):
        batch = points[first:first+2048]
        start = np.maximum(0, np.ceil(batch.min(axis=1)-1.-eps).astype(np.int64))
        stop = np.minimum(np.array(shape)-1, np.floor(batch.max(axis=1)+eps).astype(np.int64))
        # Three box axes are accounted for by the index ranges. Test the
        # triangle normal and nine edge/box-axis cross products in batches.
        edges = np.roll(batch, -1, axis=1)-batch
        normal = np.cross(edges[:, 0], edges[:, 1])[:, None, :]
        edge_axes = np.cross(edges[:, :, None, :], np.eye(3)).reshape(len(batch), 9, 3)
        axes = np.concatenate((normal, edge_axes), axis=1)
        projections = batch @ axes.transpose(0, 2, 1)
        radius = (.5+eps) * np.abs(axes).sum(axis=2)
        minimum = projections.min(axis=1)-radius
        maximum = projections.max(axis=1)+radius
        for i, y, z in _scanlines(start, stop):
            u, v, w = axes[i].transpose(2, 0, 1)
            shift = v*(y[:, None]+.5) + w*(z[:, None]+.5)
            lo, hi = minimum[i]-shift, maximum[i]-shift
            parallel = u == 0.
            keep = ~np.any(parallel & ((lo > 0.) | (hi < 0.)), axis=1)
            u[parallel] = 1.
            a, b = lo/u, hi/u
            left = np.where(parallel, -np.inf, np.minimum(a, b)).max(axis=1)
            right = np.where(parallel, np.inf, np.maximum(a, b)).min(axis=1)
            lower = np.maximum(start[i, 0], np.ceil(left-.5))
            upper = np.minimum(stop[i, 0], np.floor(right-.5))
            keep &= lower <= upper
            row = z[keep], y[keep]
            np.add.at(runs, (*row, lower[keep].astype(np.int64)), 1)
            np.add.at(runs, (*row, upper[keep].astype(np.int64)+1), -1)
    np.cumsum(runs, axis=2, out=runs)
    return runs[:, :, :-1] > 0

def _checksum(source):
    fields = {name: value for name, value in source.items() if name != "checksum"}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode("utf8")).hexdigest()


def from_mesh(vertices, triangles, shape, *, mode="solid", bounds=None, padding=0.0) -> dict:
    """Sample an indexed triangle mesh. Padding is a fraction of the largest span per side.

    Explicit bounds must enclose the mesh. Preserve their physical dimensions
    when authoring the simulation to retain the source scale and aspect ratio.
    Coincident UV and hard-normal seams are welded exactly, never by distance.
    """
    dims = _shape(shape)
    if mode not in ("solid", "surface"):
        raise ValueError("Choose solid or surface for a triangle seed.")
    if not isinstance(padding, Real) or isinstance(padding, bool) or not math.isfinite(padding) or padding < 0.:
        raise ValueError("Mesh padding must be a finite nonnegative fraction.")
    if bounds is not None and padding != 0.:
        raise ValueError("Specify explicit bounds or automatic padding, not both.")
    coords = _coordinates(vertices, "Mesh vertices")
    indices = np.asarray(triangles)
    if (indices.ndim != 2 or indices.shape[1] != 3 or not len(indices) or indices.dtype.kind not in "iu"
            or indices.min() < 0 or indices.max() >= len(coords)):
        raise ValueError("Mesh triangles require valid zero-based integer vertex triples.")
    # Only referenced coordinates participate in fitting, including project meshes.
    if mode == "solid":
        used, remapped = np.unique(coords[indices.ravel()], axis=0, return_inverse=True)
        faces = remapped.reshape(-1, 3)
    else:
        ids, remapped = np.unique(indices.ravel(), return_inverse=True)
        used, faces = coords[ids], remapped.reshape(-1, 3)
    lower, upper = used.min(axis=0), used.max(axis=0)
    if bounds is None:
        span = upper-lower
        margin = span.max() * padding
        # Open planar geometry needs one finite cell of thickness.
        extra = np.where((span == 0.) & (margin == 0.), .5*span.max()/max(dims), margin)
        bounds = (lower-extra, upper+extra)
    domain = _bounds(bounds)
    if (lower < domain[0]).any() or (upper > domain[1]).any():
        raise ValueError("Mesh extends outside the specified domain. Enlarge the bounds to avoid cropping.")
    points = ((used-domain[0])/(domain[1]-domain[0])*dims)[faces]
    normal = np.cross(points[:, 1]-points[:, 0], points[:, 2]-points[:, 0])
    if np.any(np.all(normal == 0., axis=1)):
        raise ValueError("Mesh contains a zero-area triangle.")
    if mode == "solid":
        _require_solid(faces, len(used))
        occupied = _solid(points, dims)
    else:
        occupied = _surface(points, dims)
    count = int(np.count_nonzero(occupied))
    if not count:
        raise ValueError("Mesh seed is empty at this resolution. Refine the grid or use surface mode.")
    packed = np.packbits(occupied, bitorder="little")
    source = dict(shape=list(dims), mode=mode, bounds=domain.tolist(), occupied_cells=count,
                  encoding=_ENCODING, data=base64.b64encode(packed).decode("ascii"))
    source["checksum"] = _checksum(source)
    return source


def from_asset(api, asset_id, shape, *, mode="solid", bounds=None, padding=0.0) -> dict:
    """Resolve a registered Garden static mesh once via its canonical OBJ decoder."""
    if not isinstance(asset_id, str) or not asset_id.strip():
        raise ValueError("Specify a registered static mesh asset ID.")
    mesh = api.inspect_static_mesh_runtime(asset_id)
    source = from_mesh([vertex["position"] for vertex in mesh["vertices"]], mesh["triangles"], shape,
                       mode=mode, bounds=bounds, padding=padding)
    source["asset_id"] = asset_id
    source["checksum"] = _checksum(source)
    return source


def occupancy(source, shape) -> np.ndarray:
    """Validate and decode a portable binary mask to a contiguous FP64 ZYX field."""
    dims = _shape(shape)
    if not isinstance(source, Mapping) or set(source) - {"asset_id"} != _FIELDS:
        raise ValueError("Expected a complete mesh volume source record.")
    if "asset_id" in source and (not isinstance(source["asset_id"], str) or not source["asset_id"].strip()):
        raise ValueError("Invalid source asset identifier.")
    if source["encoding"] != _ENCODING or source["mode"] not in ("solid", "surface"):
        raise ValueError("Unknown mesh seed encoding or sampling mode.")
    if _shape(source["shape"]) != dims:
        raise ValueError("Mesh seed and simulation resolutions differ. Rebuild the mesh seed for this grid.")
    _bounds(source["bounds"])
    total = math.prod(dims)
    count = source["occupied_cells"]
    if type(count) is not int or not 0 < count <= total:
        raise ValueError("Invalid mesh occupied-cell count.")
    data = source["data"]
    byte_count = (total+7)//8
    if not isinstance(data, str) or len(data) != 4*((byte_count+2)//3):
        raise ValueError("Invalid mesh seed payload length.")
    if source["checksum"] != _checksum(source):
        raise ValueError("Mesh seed checksum mismatch.")
    raw = base64.b64decode(data, validate=True)
    if len(raw) != byte_count or (total%8 and raw[-1] >> (total%8)):
        raise ValueError("Invalid mesh seed bit count or padding.")
    bits = np.unpackbits(np.frombuffer(raw, dtype=np.uint8), bitorder="little", count=total)
    if np.count_nonzero(bits) != count:
        raise ValueError("Mesh seed count disagrees with its payload.")
    return bits.reshape(dims[::-1]).astype(np.float64)
