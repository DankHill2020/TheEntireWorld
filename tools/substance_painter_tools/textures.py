"""Substance Painter texture export operations."""

from __future__ import annotations

from collections import OrderedDict
from hashlib import sha256
from pathlib import Path
from typing import Any


_EXPORTS = OrderedDict()


def _texture_inventory(target, preset_name, resolution):
    import substance_painter.export as painter_export
    import substance_painter.project as project
    import substance_painter.resource as resource
    import substance_painter.textureset as textureset

    if not project.is_open():
        raise RuntimeError("No Substance Painter project is open.")
    size = int(resolution)
    if type(resolution) is not int or size <= 0 or size & (size - 1):
        raise ValueError("Painter export resolution must be a positive power of two.")
    texture_sets = list(textureset.all_texture_sets())
    if not texture_sets:
        raise RuntimeError("The Painter project contains no texture sets.")
    stack_rows = []
    for texture_set in texture_sets:
        stacks = list(texture_set.all_stacks())
        stack_rows.append({
            "name": _display_name(texture_set),
            "stacks": [str(stack) for stack in stacks],
        })
    active_stack = textureset.get_active_stack()
    if active_stack is None:
        raise RuntimeError("Painter has no active paintable layer stack.")
    preset = resource.ResourceID(context="starter_assets", name=str(preset_name)).url()
    config = {
        "exportPath": str(target),
        "exportList": [{"rootPath": stack} for row in stack_rows for stack in row["stacks"]],
        "defaultExportPreset": preset,
        "exportParameters": [{"parameters": {"sizeLog2": int(round(size.bit_length() - 1))}}],
        "exportShaderParams": False,
    }
    outputs = painter_export.list_project_textures(config)
    if not isinstance(outputs, dict) or not outputs or any(not names for names in outputs.values()):
        raise ValueError("Painter did not resolve every requested texture stack to output maps")
    expected_sets = {row["name"] for row in stack_rows}
    actual_sets = {key[0] for key in outputs if isinstance(key, tuple) and key}
    if expected_sets != actual_sets or len(outputs) != len(config["exportList"]):
        raise ValueError("Incomplete Painter texture set or layer stack coverage")
    paths = []
    for names in outputs.values():
        if not isinstance(names, (list, tuple)):
            raise ValueError("Unrecognized Painter texture map inventory")
        for name in names:
            raw = Path(name)
            path = raw if raw.is_absolute() else target / raw
            real = path.resolve()
            if target not in real.parents or real != path or real in paths or path.is_symlink():
                raise ValueError("Ambiguous Painter output path " + str(path))
            paths.append(real)
    identity = (str(project.file_path() or ""), str(preset), tuple(row["rootPath"] for row in config["exportList"]))
    return config, identity, stack_rows, tuple(sorted(paths))


def _read_textures(paths, size):
    """Decode all declared maps, then detect substitutions and concurrent file changes."""
    try:
        from PySide6.QtGui import QImage
    except ImportError:
        from PySide2.QtGui import QImage
    hashes = []
    for path in paths:
        if path.is_symlink() or path.resolve() != path or not path.is_file():
            raise ValueError("Missing or redirected texture map: " + str(path))
        before = path.stat()
        image = QImage(str(path))
        if image.isNull() or (image.width(), image.height()) != (size, size):
            raise ValueError("Cannot decode the expected texture dimensions: " + str(path))
        del image
        digest = sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        after = path.stat()
        if (after.st_ino, after.st_size, after.st_mtime_ns) != (before.st_ino, before.st_size, before.st_mtime_ns):
            raise ValueError("Texture changed during inspection: " + str(path))
        hashes.append(digest.digest())
    return tuple(hashes)


def inspect_exported_textures(output_path: str, preset_name: str = "PBR Metallic Roughness",
                              resolution: int = 2048) -> dict:
    """Predict exact current outputs through Painter, then reopen and measure each map."""
    target = Path(output_path).expanduser().resolve()
    key = (target, preset_name, resolution)
    if key not in _EXPORTS:
        raise ValueError("No completed export snapshot for this Painter session")
    identity, expected, hashes = _EXPORTS[key]
    _, current, _, paths = _texture_inventory(target, preset_name, resolution)
    if not identity[0] or identity != current or expected != paths:
        raise ValueError("Project identity, texture stacks or the preset map inventory changed")
    return {"all_maps_match": _read_textures(paths, int(resolution)) == hashes,
            "decoded_resolution": int(resolution)}


def export_textures(output_path: str, preset_name: str = "PBR Metallic Roughness", resolution: int = 2048) -> dict[str, Any]:
    import substance_painter.export as painter_export
    target = Path(output_path).expanduser().resolve()
    config, identity, stack_rows, paths = _texture_inventory(target, preset_name, resolution)
    if any(path.exists() or path.is_symlink() for path in paths):
        raise ValueError("Choose new texture map destinations to avoid replacing existing outputs")
    target.mkdir(parents=True, exist_ok=True)
    result = painter_export.export_project_textures(config)
    size = int(resolution)
    hashes = _read_textures(paths, size)
    key = (target, preset_name, resolution)
    _EXPORTS[key] = (identity, paths, hashes)
    _EXPORTS.move_to_end(key)
    while len(_EXPORTS) > 16:
        _EXPORTS.popitem(last=False)
    files = list(map(str, paths))
    return {
        "ok": True,
        "output_path": str(target),
        "preset_name": str(preset_name),
        "preset_url": identity[1],
        "resolution": size,
        "texture_sets": stack_rows,
        "files": files,
        "dimensions": [[size, size] for _ in paths],
        "result": str(result),
        "parity_checks": {
            "texture-set names": all(row["name"] for row in stack_rows),
            "stack and UV-tile coverage": all(row["stacks"] for row in stack_rows),
            "requested channel resolution": bool(hashes),
            "exported map inventory": bool(files),
        },
    }


def _display_name(value: Any) -> str:
    candidate = getattr(value, "name", None)
    if callable(candidate):
        try:
            return str(candidate())
        except Exception:
            pass
    return str(candidate or value)


__all__ = ["export_textures", "inspect_exported_textures"]
