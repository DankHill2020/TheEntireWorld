"""Houdini geometry interchange operations."""

from __future__ import annotations

from array import array
import hashlib
import math
import os
from pathlib import Path
import tempfile
from threading import Lock
from typing import Any


def import_file(filepath: str, parent: str = "/obj", name: str = "ai_import") -> dict[str, Any]:
    import hou

    source = Path(filepath).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Geometry does not exist: {source}")
    network = hou.node(parent)
    if network is None:
        raise ValueError(f"Houdini network does not exist: {parent}")
    object_network = network.childTypeCategory().name() == "Object"
    child_name = str(name or "ai_import") if object_network else f"{name}_file"
    if hou.node(network.path().rstrip("/") + "/" + child_name) is not None:
        raise ValueError("The geometry destination is already in use: " + child_name)
    container = network.createNode("geo", node_name=child_name) if object_network else network
    node = container.createNode("file", node_name=f"{name}_file")
    node.parm("file").set(str(source))
    node.cook(force=True)
    return {"ok": True, "filepath": str(source), "node_path": node.path()}


_EXPORT_LOCK = Lock()


def _geometry_counts(geometry):
    return tuple(geometry.intrinsicValue(key) for key in ("pointcount", "primitivecount", "vertexcount"))


def _mesh_signature(geometry):
    """Observe positions and ordered primitive connectivity independently of the exporter."""
    if geometry is None:
        raise RuntimeError("No cooked geometry at the requested frame")
    points, primitives, vertices = _geometry_counts(geometry)
    if any(type(count) is not int or count < 0 for count in (points, primitives, vertices)) or not points:
        raise RuntimeError("Empty or incomplete geometry")
    positions = memoryview(geometry.pointFloatAttribValuesAsString("P"))
    if positions.nbytes != 12 * points or not all(math.isfinite(v) for v in positions.cast("f")):
        raise RuntimeError("Incomplete or nonfinite Houdini positions")
    digest = hashlib.sha256(positions)
    prim_count = vertex_count = 0
    for prim in geometry.iterPrims():
        # A packed mesh or a volume may have just one representative
        # point. Its coordinates say nothing about the data it contains.
        if prim.type().name() != "Polygon":
            raise RuntimeError("Independent geometry export requires unpacked polygons or a point set")
        is_closed = getattr(prim, "isClosed", None)
        closed = is_closed() if callable(is_closed) else None
        if type(closed) is not bool:
            raise RuntimeError("Missing polygon closure evidence")
        indices = [vertex.point().number() for vertex in prim.vertices()]
        if not indices or any(type(i) is not int or not 0 <= i < points for i in indices):
            raise RuntimeError("Invalid Houdini primitive or vertex reference")
        digest.update(array("q", [int(closed), len(indices), *indices]))
        prim_count += 1
        vertex_count += len(indices)
    if (prim_count, vertex_count) != (primitives, vertices):
        raise RuntimeError("Incomplete Houdini topology")
    return points, primitives, vertices, digest.digest()


def _check_directory(path, original):
    if path.resolve(strict=True) != path or not os.path.samestat(original, path.lstat()):
        raise RuntimeError(f"Geometry output directory was replaced: {path}")


def _save_geometry(hou, source, expected, target, check_owner, check_source):
    """Reload an isolated native file and publish that exact revision only to a free name."""
    from tech_connector.services.project_edit.publication import _hold_source, _publish_if_vacant
    from tech_connector.services.state_inspection import inspect_project_output

    directory = Path(tempfile.mkdtemp(prefix=".tc-hou-", dir=str(target.parent)))
    owner = directory.lstat()
    staged = directory / target.name
    observed = None
    try:
        source.saveToFile(str(staged))
        check_owner()
        _check_directory(directory, owner)
        revision = inspect_project_output(directory, str(staged))
        if not revision["state"].get("size"):
            raise RuntimeError("Houdini did not write a geometry file")
        loaded = hou.Geometry()
        if loaded is source or _geometry_counts(loaded) != (0, 0, 0):
            raise RuntimeError("Geometry readback requires a fresh empty object")
        loaded.loadFromFile(str(staged))
        check_owner()
        if _mesh_signature(loaded) != expected:
            raise RuntimeError("Exported positions or primitive topology differ from the requested geometry")
        check_source()
        _check_directory(directory, owner)
        if list(directory.iterdir()) != [staged]:
            raise RuntimeError(f"Unexpected secondary output. Review the staging directory: {directory}")
        with _hold_source(staged, binary=True) as stream:
            held = os.fstat(stream.fileno())
            if (held.st_nlink != 1 or not os.path.samestat(held, staged.lstat())
                    or inspect_project_output(directory, str(staged)) != revision):
                raise RuntimeError("The staged geometry changed during verification")
            observed = revision
            _publish_if_vacant(staged, target)
            result = inspect_project_output(target.parent, str(target))
            published = target.lstat()
            if (result["state"] != revision["state"] or published.st_nlink != 1
                    or not os.path.samestat(held, published)):
                raise RuntimeError("Geometry output replaced after publication. Review the destination.")
    finally:
        # Never recursively remove a folder, a foreign sidecar, or an unrecognized partial write.
        _check_directory(directory, owner)
        if (observed is not None and staged.is_file() and staged.lstat().st_nlink == 1
                and inspect_project_output(directory, str(staged)) == observed):
            staged.unlink()
        if not any(directory.iterdir()):
            directory.rmdir()


def export_file(node_path: str, filepath: str, frame: int = 1) -> dict[str, Any]:
    """Write an unpacked SOP mesh or point set to a new single-file destination.

    The native loader must preserve float32 positions and ordered topology.
    Attributes, materials and other metadata are outside this measurement.
    """
    import hou
    from houdini_tools.operations import _bind_path, _bound_node, _take

    if type(frame) is not int:
        raise ValueError("Expected an integer frame number")
    target = Path(filepath).expanduser().absolute()
    if (not target.suffix or ".." in target.parts or target.resolve() != target
            or (os.name == "nt" and ":" in str(target)[len(target.anchor):])):
        raise ValueError("Choose a literal, unredirected geometry file path")
    if not _EXPORT_LOCK.acquire(blocking=False):
        raise RuntimeError("A Houdini geometry export is already in progress")
    try:
        if os.path.lexists(target):
            raise FileExistsError(f"Choose an unused geometry destination: {target}")
        timeline, take = hou.frame(), _take()
        binding = _bind_path(node_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        parent = target.parent.lstat()

        def owner():
            node = _bound_node(binding)
            if hou.frame() != timeline or _take() != take:
                raise RuntimeError("The active Houdini frame or take changed during export")
            _check_directory(target.parent, parent)
            return node

        def sample():
            node = owner()
            if frame == timeline:
                return node.geometry()
            cook = getattr(node, "geometryAtFrame", None)
            if not callable(cook):
                raise RuntimeError("This SOP cannot evaluate a different frame without moving the timeline")
            return cook(frame)

        def check_source():
            if _mesh_signature(sample()) != expected:
                raise RuntimeError("The source geometry changed during export")
            owner()

        source = sample()
        expected = _mesh_signature(source)
        owner()
        _save_geometry(hou, source, expected, target, owner, check_source)
        return {"ok": True, "node_path": binding.path, "filepath": str(target), "frame": frame}
    finally:
        _EXPORT_LOCK.release()


__all__ = ["export_file", "import_file"]
