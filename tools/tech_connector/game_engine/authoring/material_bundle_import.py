"""Restore a project-local procedural export as one independent, editable Garden material."""
from __future__ import annotations

import hashlib
import json
import ntpath
import re
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..assets.asset_batch_readback import _publish
from ..assets.asset_batch_recovery import StreamedFile, _restore_unregistered
from ..assets.asset_database_service import _file_hash
from ..assets.asset_operations_service import _import_file, _safe_asset_name
from ..assets.material_asset_service import MATERIAL_SCHEMA, _material_references
from ..rendering.procedural_shader_service import bake_procedural_textures, surface_texture_graph
from .material_assignment import _gltf_swatch, _json_bytes, _project_asset, _resolve


def _export_path(root, source):
    path = root / source
    try:
        parts = path.relative_to(root / "Exports" / "Materials").parts
    except ValueError as exc:
        raise ValueError("Choose a material.json inside this project's Exports/Materials.") from exc
    if (len(parts) != 3 or parts[2] != "material.json"
            or not re.fullmatch("[0-9a-f]{64}", parts[0])
            or not re.fullmatch("tc_texture_[0-9a-f]{32}", parts[1])):
        raise ValueError("Choose the original material.json in its exported recipe directory.")
    return path


def _reserved(name):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def _destination(api, folder, name):
    if not isinstance(name, str) or _safe_asset_name(name) != name or _reserved(name):
        raise ValueError("Use a valid asset name without a path.")
    relative = PureWindowsPath(folder)
    if (relative.anchor or not relative.parts or any(
            part in ("..", ".") or part.endswith((" ", ".")) or ":" in part
            or _reserved(part) for part in relative.parts)):
        raise ValueError("Use a local folder within the project's Assets directory.")
    parts = relative.parts
    if parts[0].casefold() == "assets":
        parts = parts[1:]
    descriptor = api.assets.registry.require("tc.material")
    path = api.project_root.joinpath("Assets", *parts, name + descriptor.extensions[0])
    if not descriptor.creatable or path.resolve() != path or path.is_symlink():
        raise ValueError("The material destination is unavailable or redirected.")
    if path.exists():
        raise FileExistsError(path)
    return descriptor, path


def _pin(path, expected=None):
    """Give the asset transaction the identity and digest it must recheck before commit."""
    if path.resolve() != path or path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or redirected material input {path.name}.")
    state = _import_file(path)
    if not state or (expected and expected != state[1]):
        raise ValueError(f"The exported {path.name} has changed. Bake the material again.")
    return StreamedFile(path, *state)


def _pin_material_chain(api, key, pins):
    """Require the source and each inherited material to live in this project before resolving."""
    seen = set()
    while key not in seen:
        seen.add(key)
        record = _project_asset(api, key)
        pins.append(_pin(record.source_path, record.content_hash))
        if record.asset_type == "tc.material":
            return
        if record.asset_type != "tc.material_instance":
            raise ValueError("Expected an original material or material instance.")
        _, instance = api.materials._load(key)
        key = str(instance.get("parent_material_id") or instance.get("parent") or "")
    raise ValueError("The source material has a cyclic inheritance chain.")


def _load_snapshot(api, path, pins):
    pin = _pin(path)
    pins.append(pin)
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("The material source document exceeds 16 MiB.")
    try:
        bundle = json.loads(path.read_bytes().decode("utf8"))
        if hashlib.sha256(_json_bytes(bundle)).hexdigest() != pin.sha256:
            raise ValueError("Expected the unedited material export.")
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Unreadable material bundle.") from exc
    keys = {"schema", "asset_id", "material", "material_fingerprint", "graph", "normal_convention",
            "channels", "width", "height", "limitations"}
    if (not isinstance(bundle, dict) or set(bundle) != keys
            or bundle["schema"] != "tech_connector.material_bundle.v1"
            or not isinstance(bundle["asset_id"], str)
            or not isinstance(bundle["limitations"], list)
            or not all(isinstance(line, str) for line in bundle["limitations"])):
        raise ValueError("Unsupported or incomplete material bundle.")
    if (bundle["normal_convention"] not in ("opengl", "directx")
            or any(type(n) is not int or not 1 <= n <= 4096 for n in (bundle["width"], bundle["height"]))):
        raise ValueError("Invalid normal orientation or texture dimensions.")
    _pin_material_chain(api, bundle["asset_id"], pins)
    material, properties = _resolve(api, bundle["asset_id"])
    if (properties.get("domain") != "surface" or material.fingerprint != path.parent.parent.name
            or material.fingerprint != bundle["material_fingerprint"]
            or _json_bytes(material.properties) != _json_bytes(bundle["material"])):
        raise ValueError("Stale or edited surface snapshot. Bake the current material again.")
    # Bundle v1 records image IDs, not the bytes of the images at export time.
    if properties.get("texture_bindings") or _material_references(material.properties):
        raise ValueError("Only self-contained procedural surfaces can be restored. Remove image bindings first.")
    graph = surface_texture_graph(properties)
    if _json_bytes(graph) != _json_bytes(bundle["graph"]):
        raise ValueError("The procedural graph differs from the saved material.")
    return bundle, material, graph


def _verify_maps(path, bundle, graph, pins):
    # A matching pair of edited manifests is not evidence of a valid bake.
    # Derive all file names and expected bytes from the local source, never from imported paths.
    with TemporaryDirectory(prefix="tc_check_material_") as scratch:
        baked = bake_procedural_textures(
            graph, scratch, width=bundle["width"], height=bundle["height"],
            normal_convention=bundle["normal_convention"], pack_orm=True,
        )
        manifest = Path(baked["manifest"])
        if path.parent.name != manifest.parent.name:
            raise ValueError("The exported recipe, dimensions or normal orientation changed.")
        pins.append(_pin(path.with_name("bake.json"), _file_hash(manifest)))
        channels = {key: dict(row, path=Path(row["path"]).name) for key, row in baked["channels"].items()}
    if _json_bytes(channels) != _json_bytes(bundle["channels"]):
        raise ValueError("Exported channels, color spaces, map names or checksums differ from the procedural bake.")
    for row in channels.values():
        pins.append(_pin(path.with_name(row["path"]), row["sha256"]))
    if bundle["normal_convention"] == "opengl":
        expected = hashlib.sha256(_json_bytes(_gltf_swatch(channels))).hexdigest()
        pins.append(_pin(path.with_name("sample.gltf"), expected))
    return sorted(channels)


def _publish_copy(api, target, document, pins):
    marker = uuid4().hex
    try:
        return _publish(api.database, {target: (document, {}, [])}, marker, shared_inputs=pins)[target]
    except (OSError, ValueError, RuntimeError):
        # Recover only this reservation. A competing or externally edited file stays untouched.
        with api.database.recovery_batch() as batch:
            intent = dict(batch.pending_asset_sets()).get(marker)
            if intent is not None:
                if not batch.finish_asset_set(marker, intent):
                    raise RuntimeError("The material reservation changed during recovery.")
                _restore_unregistered(api.project_root, batch, marker, intent)
        raise


def import_bundle(api, source: str, name: str, *, folder: str = "Materials") -> dict:
    """Check the entire original export and restore its resolved properties without linking to the parent."""
    descriptor, target = _destination(api, folder, name)
    path = _export_path(api.project_root, source)
    pins = []
    bundle, material, graph = _load_snapshot(api, path, pins)
    channels = _verify_maps(path, bundle, graph, pins)
    document = {"schema": MATERIAL_SCHEMA, "type_id": descriptor.type_id,
                "name": name, "properties": material.properties}
    record = _publish_copy(api, target, document, pins)
    api.assets._creation_receipt(descriptor, record, target, name)
    restored, properties = _resolve(api, record.asset_id)
    if (restored.inheritance_chain != (record.asset_id,) or restored.dependencies
            or _json_bytes(restored.properties) != _json_bytes(material.properties)
            or _json_bytes(surface_texture_graph(properties)) != _json_bytes(graph)):
        raise RuntimeError("The saved material differs from the verified source. Inspect the new asset before retrying.")
    return dict(operation="import_material_bundle", asset_id=record.asset_id, source_asset_id=material.asset_id,
                source_fingerprint=material.fingerprint, material_fingerprint=restored.fingerprint,
                binding="snapshot", normal_convention=bundle["normal_convention"], channels=channels,
                verified=True, verification="regenerated_maps_and_reopened_material")
