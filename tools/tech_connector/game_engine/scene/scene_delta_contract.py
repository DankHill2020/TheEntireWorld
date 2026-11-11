"""Provider-neutral contracts for low-latency DCC scene frame deltas."""

from __future__ import annotations

from typing import Any


FRAME_DELTA_SCHEMA = "tech_connector.scene_frame_delta.v1"
SUPPORTED_VERTEX_ENCODINGS = {
    "f32-array",
    "f32-base64",
    "f32-file-array",
    "f32-memoryview",
    "f32-shared-memory",
    "f32-zlib-base64",
}
SUPPORTED_COORDINATE_SPACES = {"object", "world", "shared"}
SEMANTIC_UPDATE_KINDS = {
    "transform",
    "hierarchy",
    "visibility",
    "material_parameters",
    "skeleton_pose",
    "morph_weights",
    "camera",
    "deformation_points",
    "topology",
    "structure",
}


def object_update_kinds(item: dict[str, Any]) -> tuple[str, ...]:
    """Classify an object delta without inspecting or copying large buffers."""
    raw_explicit = item.get("update_kinds") or ()
    if isinstance(raw_explicit, str):
        raw_explicit = (raw_explicit,)
    explicit = [str(value) for value in raw_explicit]
    kinds = {value for value in explicit if value in SEMANTIC_UPDATE_KINDS}
    if any(key in item for key in ("translation", "rotation", "scale", "world_matrix", "rotate_pivot")):
        kinds.add("transform")
    if any(key in item for key in ("parent_native_id", "dag_parent_native_id")):
        kinds.add("hierarchy")
    if "visible" in item:
        kinds.add("visibility")
    if any(key in item for key in ("material", "material_parameters", "display_color")):
        kinds.add("material_parameters")
    if any(key in item for key in ("blend_shape_weights", "morph_weights")):
        kinds.add("morph_weights")
    geometry = item.get("geometry")
    if isinstance(geometry, dict):
        if bool(geometry.get("topology_included")):
            kinds.add("topology")
        elif geometry.get("vertices_f32") is not None or geometry.get("vertices") is not None:
            kinds.add("deformation_points")
    return tuple(sorted(kinds))


def normalize_frame_delta(snapshot: dict[str, Any], provider_id: str = "") -> dict[str, Any]:
    """Promote a provider packet to the shared delta schema without copying buffers."""
    if not isinstance(snapshot, dict):
        raise TypeError("A scene frame delta must be a dictionary.")
    packet = dict(snapshot)
    source_schema = str(packet.get("schema") or "")
    if source_schema and source_schema != FRAME_DELTA_SCHEMA:
        packet["source_schema"] = source_schema
    packet["schema"] = FRAME_DELTA_SCHEMA
    packet["packet_kind"] = "frame_delta"
    packet["provider_id"] = str(provider_id or packet.get("provider_id") or "").strip().lower()
    packet.setdefault("topology_included", False)
    packet.setdefault("materials_included", False)

    objects = []
    for source_object in packet.get("objects") or []:
        if not isinstance(source_object, dict):
            continue
        item = dict(source_object)
        geometry = item.get("geometry")
        if isinstance(geometry, dict):
            geometry = dict(geometry)
            encoding = str(geometry.get("vertex_encoding") or "")
            if geometry.get("vertices_f32") is not None and not encoding:
                geometry["vertex_encoding"] = "f32-array"
            geometry.setdefault("coordinate_space", "world")
            geometry.setdefault("topology_included", False)
            item["geometry"] = geometry
        item["update_kinds"] = list(object_update_kinds(item))
        objects.append(item)
    packet["objects"] = objects
    packet_kinds = {
        kind for item in objects for kind in item.get("update_kinds") or ()
    }
    if packet.get("deformation_pose"):
        packet_kinds.add("skeleton_pose")
    if packet.get("structure_changed"):
        packet_kinds.add("structure")
    if packet.get("topology_changed_native_ids"):
        packet_kinds.add("topology")
    if packet.get("cameras"):
        packet_kinds.add("camera")
    packet["update_kinds"] = sorted(packet_kinds)
    packet["contract_errors"] = validate_frame_delta(packet)
    return packet


def validate_frame_delta(packet: dict[str, Any]) -> list[str]:
    """Return bounded validation errors suitable for telemetry and fallbacks."""
    errors: list[str] = []
    if str(packet.get("schema") or "") != FRAME_DELTA_SCHEMA:
        errors.append("unsupported schema")
    if not str(packet.get("provider_id") or ""):
        errors.append("provider_id is required")
    for index, item in enumerate(packet.get("objects") or []):
        if not isinstance(item, dict):
            errors.append(f"object[{index}] is not a dictionary")
            continue
        native_id = str(item.get("native_id") or "")
        if not native_id:
            errors.append(f"object[{index}] has no native_id")
        geometry = item.get("geometry")
        if not isinstance(geometry, dict):
            continue
        encoding = str(geometry.get("vertex_encoding") or "")
        if encoding and encoding not in SUPPORTED_VERTEX_ENCODINGS:
            errors.append(f"{native_id or index}: unsupported vertex encoding {encoding}")
        coordinate_space = str(geometry.get("coordinate_space") or "world").lower()
        if coordinate_space not in SUPPORTED_COORDINATE_SPACES:
            errors.append(f"{native_id or index}: unsupported coordinate space {coordinate_space}")
        vertex_count = int(geometry.get("vertex_count", 0) or 0)
        if vertex_count < 0:
            errors.append(f"{native_id or index}: negative vertex_count")
        if coordinate_space == "object":
            matrix = item.get("world_matrix")
            if not isinstance(matrix, (list, tuple)) or len(matrix) < 16:
                errors.append(f"{native_id or index}: object-space points require world_matrix")
        packed = geometry.get("vertices_f32")
        if packed is not None and vertex_count > 0:
            float_offset = max(0, int(geometry.get("vertex_float_offset", 0) or 0))
            try:
                available = len(packed) - float_offset
            except TypeError:
                available = -1
            if available < vertex_count * 3:
                errors.append(f"{native_id or index}: packed vertex buffer is truncated")
        if len(errors) >= 32:
            errors.append("additional contract errors omitted")
            break
    return errors


def frame_delta_has_gpu_points(packet: dict[str, Any]) -> bool:
    """Whether at least one valid object contains a directly uploadable float buffer."""
    if packet.get("contract_errors"):
        return False
    for item in packet.get("objects") or []:
        geometry = item.get("geometry") if isinstance(item, dict) else None
        if isinstance(geometry, dict) and geometry.get("vertices_f32") is not None:
            return True
    return False


def remap_frame_delta_to_tc(
    packet: dict[str, Any],
    round_trip_contract: dict[str, Any],
) -> dict[str, Any]:
    """Retarget a source-native live delta to compiled TC object identities.

    Unmapped entries remain in the packet with explicit status so callers can
    refresh structure or request a reconversion instead of losing an update.
    """
    if not isinstance(packet, dict):
        raise TypeError("A scene frame delta must be a dictionary.")
    if not isinstance(round_trip_contract, dict):
        raise TypeError("A round-trip contract must be a dictionary.")
    source_provider = str(
        packet.get("provider_id")
        or round_trip_contract.get("source_provider")
        or ""
    ).strip().lower()
    mapping = round_trip_contract.get("source_to_tc_object_ids")
    if not isinstance(mapping, dict):
        mapping = {}
    result = dict(packet)
    result["source_provider_id"] = source_provider
    result["provider_id"] = "tech_connector"
    result["round_trip_schema"] = str(round_trip_contract.get("schema") or "")
    result["source_packet_sha256"] = str(round_trip_contract.get("source_packet_sha256") or "")
    objects: list[dict[str, Any]] = []
    unmapped: list[str] = []
    for source in packet.get("objects") or []:
        if not isinstance(source, dict):
            continue
        item = dict(source)
        native_id = str(item.get("native_id") or item.get("id") or "")
        target_id = str(mapping.get(native_id) or "")
        item["source_native_id"] = native_id
        if target_id:
            item["native_id"] = target_id
            item["id"] = target_id
            item["round_trip_status"] = "mapped"
        else:
            item["round_trip_status"] = "unmapped"
            if native_id:
                unmapped.append(native_id)
        for parent_key in ("parent_native_id", "dag_parent_native_id", "parent_id"):
            parent = str(item.get(parent_key) or "")
            if parent and parent in mapping:
                item[f"source_{parent_key}"] = parent
                item[parent_key] = str(mapping[parent])
        objects.append(item)
    result["objects"] = objects
    changed = result.get("topology_changed_native_ids")
    if isinstance(changed, list):
        result["source_topology_changed_native_ids"] = list(changed)
        result["topology_changed_native_ids"] = [str(mapping.get(str(value)) or value) for value in changed]
    result["unmapped_native_ids"] = list(dict.fromkeys(unmapped))
    result["requires_structure_refresh"] = bool(unmapped)
    result["contract_errors"] = list(packet.get("contract_errors") or [])
    if unmapped:
        result["contract_errors"].append(
            f"{len(result['unmapped_native_ids'])} source object(s) have no TC round-trip mapping"
        )
    return result
