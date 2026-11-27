"""Compile ``.tcscene`` archives into native TC player packages."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import tempfile
from typing import Any, Iterable, Mapping

from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene
from tech_connector.game_engine.rendering.upscaling_service import create_upscaling_profile
from tech_connector.game_engine.rendering.lighting_profile_service import resolve_lighting_settings
from tech_connector.game_engine.runtime.runtime_participation_service import (
    runtime_entity_copy,
    runtime_participation_audit,
)
from tech_connector.game_engine.runtime.android_toolchain_service import discover_android_toolchain
from tech_connector.game_engine.runtime.emscripten_toolchain_service import discover_emscripten_toolchain


RUNTIME_MANIFEST_SCHEMA = "tech_connector.runtime_manifest.v1"
SUPPORTED_RUNTIME_GRAPH_OPERATIONS = frozenset({
    "variable.set",
    "variable.add",
    "branch.greater",
    "event.emit",
    "entity.spawn",
    "component.set_position",
    "component.get_position",
    "input.move",
    "character.move",
    "character.jump",
    "character.ragdoll",
    "character.recover",
    "vehicle.drive",
    "vehicle.suspension",
    "race.time_trial",
    "xr.teleport",
    "xr.grab",
    "ar.place",
    "ar.reset_session",
    "combat.fire_hitscan",
    "combat.fire_projectile",
    "combat.weapon_state",
    "combat.weapon_inventory",
    "combat.weapon_pickup",
    "gameplay.proximity_interactions",
    "gameplay.interact_nearby",
    "ai.chase",
    "ai.navigate_to",
    "ai.patrol",
    "ai.guard_behavior",
    "ai.evaluate_behavior",
    "ai.evaluate_environment_query",
    "ai.move_to_environment_query",
    "ai.respawn_enemy",
    "gameplay.arena_match",
    "gameplay.player_respawn",
    "character.aim",
    "survival.stamina",
    "light.toggle",
    "interaction.automatic_doors",
    "combat.target_lock",
    "combat.melee_combo",
    "combat.dodge",
    "ai.melee_attack",
    "ai.ranged_attack",
    "ai.keep_range",
    "ai.perception",
    "fighting.versus",
    "camera.frame_pair",
    "character.dash",
    "character.wall_jump",
    "gameplay.collect_pickups",
    "platform.drop_through",
    "navigation.project_point",
    "navigation.click_move",
    "strategy.select_units",
    "strategy.control_groups",
    "strategy.command_move",
    "strategy.camera_zoom",
    "camera.follow",
    "input.read_axis",
    "movement.calculate_velocity",
    "actor.set_velocity",
    "time.accumulate",
    "ui.set_text",
    "audio.play",
    "save.write",
    "animation.play",
    "animation.locomotion",
    "animation.stop",
    "animation.set_speed",
    "world.set_data_layer_state",
})


@dataclass(frozen=True)
class PlayerBuildReceipt:
    scene: Path
    runtime_manifest: Path
    player_executable: Path | None = None
    output_directory: Path | None = None
    assets: tuple[str, ...] = ()
    entities: int = 0
    graph_operations: int = 0
    warnings: tuple[str, ...] = ()
    validation: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene": str(self.scene),
            "runtime_manifest": str(self.runtime_manifest),
            "player_executable": str(self.player_executable) if self.player_executable else "",
            "output_directory": str(self.output_directory) if self.output_directory else "",
            "assets": list(self.assets),
            "entities": self.entities,
            "graph_operations": self.graph_operations,
            "warnings": list(self.warnings),
            "validation": dict(self.validation),
        }


@dataclass(frozen=True)
class PlayInEditorSession:
    process: subprocess.Popen[str]
    receipt: PlayerBuildReceipt
    profile_log: Path

    def stop(self, timeout: float = 3.0) -> None:
        if self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()


def stable_runtime_asset_id(asset_type: str, source: str) -> str:
    payload = f"{asset_type.casefold()}\0{_canonical_asset_source(source)}".encode("utf-8")
    value = 1469598103934665603
    for byte in payload:
        value ^= byte
        value = (value * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return f"tc.asset.{value:016x}"


def compile_tcscene_for_runtime(
    scene_path: str | Path,
    output_path: str | Path | None = None,
) -> PlayerBuildReceipt:
    """Compile bounded player data from the authoritative scene archive."""

    source = Path(scene_path).expanduser().resolve()
    document, blobs = load_federated_scene(source)
    destination = Path(output_path).expanduser().resolve() if output_path else source.with_suffix(".tcruntime")
    destination.parent.mkdir(parents=True, exist_ok=True)
    runtime = dict(document.metadata.get("runtime_world") or {})
    rendering, sun_defaults = resolve_lighting_settings(runtime.get("rendering"))
    runtime["rendering"] = rendering
    rig_graph = document.rig_graph.to_dict()
    _materialize_rig_blobs(rig_graph, blobs, destination)
    graphs = _runtime_graphs(document.metadata, runtime)
    participation_audit = runtime_participation_audit(list(runtime.get("entities") or ()))
    entities = _runtime_entities(rig_graph, runtime)
    hlod_validation = _generate_streaming_hlod_entities(runtime, entities, destination, blobs)
    for entity in entities:
        if not isinstance(entity.get("light"), dict):
            continue
        light = dict(sun_defaults)
        light.update(entity["light"])
        entity["light"] = light
    assets = _runtime_assets(entities, runtime, blobs, graphs, rig_graph)
    warnings: list[str] = []
    if participation_audit["excluded_count"]:
        warnings.append(
            f"Excluded {participation_audit['excluded_count']} editor-only/source-reference "
            "actor(s) from the isolated runtime snapshot."
        )
    scene_key = hashlib.sha256(str(document.scene_id).encode("utf-8")).hexdigest()[:24]
    records = ["TCRUNTIME\t1", f"SCENEID\t{scene_key}"]
    for asset in assets:
        records.append("\t".join((
            "ASSET", asset["id"], asset["type"], _encode(asset["source"]), asset["content_hash"],
        )))
    for entity in entities:
        records.extend(_entity_records(entity, assets, warnings))
    records.extend(_attachment_records(entities))
    records.extend(_navigation_records(runtime, entities))
    records.extend(_behavior_tree_records(runtime, entities))
    records.extend(_environment_query_records(runtime, entities))
    records.extend(_physics_joint_records(
        runtime,
        {str(item.get("name") or item.get("id") or "Entity") for item in entities},
        warnings,
    ))
    records.extend(_world_streaming_records(
        runtime,
        {str(item.get("name") or item.get("id") or "Entity") for item in entities},
    ))
    records.extend(_rig_animation_records(rig_graph, warnings))
    records.extend(_motion_database_records(runtime.get("motion_database")))
    records.extend(_skin_binding_records(rig_graph, assets, warnings))
    records.extend(_physical_animation_records(entities, rig_graph, warnings))
    records.append("HUD\t" + _encode(str(runtime.get("hud_text") or document.name)))
    input_bindings = dict(runtime.get("input_bindings") or {})
    key_codes = {
        "BACKSPACE": 8, "SPACE": 32,
        "SHIFT": 16, "LEFT_SHIFT": 16, "RIGHT_SHIFT": 16,
        "CTRL": 17, "CONTROL": 17, "LEFT_CTRL": 17, "RIGHT_CTRL": 17,
        "ALT": 18, "LEFT_ALT": 18, "RIGHT_ALT": 18,
    }
    for action in ("move_right", "move_left", "move_forward", "move_backward", "jump", "crouch", "crawl",
                   "walk", "sprint", "melee", "reload", "flashlight", "interact", "dodge", "dash", "drop_through",
                   "guard", "throw", "handbrake", "headlights", "reset_vehicle", "control_group_assign",
                   "teleport", "grab", "place_object", "reset_ar_session",
                   "player2_move_left", "player2_move_right", "player2_jump",
                   "player2_attack", "player2_guard", "player2_throw",
                   "control_group_1", "control_group_2", "control_group_3", "control_group_4",
                   "control_group_5", "control_group_6", "control_group_7", "control_group_8",
                   "control_group_9"):
        if action not in input_bindings:
            continue
        key = str(input_bindings[action]).upper()
        if key not in key_codes and (len(key) != 1 or not key.isascii() or not key.isalnum()):
            raise ValueError(f"Unsupported keyboard binding for {action}: {key!r}")
        records.append(f"INPUTBIND\t{action}\t{key_codes[key] if key in key_codes else ord(key)}")
    gamepad_defaults = {
        "jump": "SOUTH", "crouch": "LEFT_STICK", "crawl": "RIGHT_STICK",
        "ui_confirm": "SOUTH", "ui_cancel": "EAST", "ui_menu": "MENU",
    }
    gamepad_buttons = {
        "SOUTH", "EAST", "WEST", "NORTH", "LEFT_SHOULDER", "RIGHT_SHOULDER",
        "LEFT_STICK", "RIGHT_STICK", "MENU",
    }
    supplied_gamepad = runtime.get("gamepad_bindings") or {}
    if not isinstance(supplied_gamepad, dict):
        raise ValueError("gamepad_bindings must be an action-to-button object.")
    unknown_gamepad = set(supplied_gamepad) - set(gamepad_defaults)
    if unknown_gamepad:
        raise ValueError(f"Unknown gamepad action: {sorted(unknown_gamepad)[0]!r}")
    effective_gamepad = dict(gamepad_defaults)
    for action, value in supplied_gamepad.items():
        button = str(value).strip().upper()
        if button not in gamepad_buttons:
            raise ValueError(f"Unsupported gamepad button for {action}: {value!r}")
        effective_gamepad[action] = button
    for group in (("jump", "crouch", "crawl"), ("ui_confirm", "ui_cancel", "ui_menu")):
        chosen = [effective_gamepad[action] for action in group]
        if len(chosen) != len(set(chosen)):
            raise ValueError(f"Gamepad bindings conflict in {', '.join(group)}.")
    for action in gamepad_defaults:
        if action in supplied_gamepad:
            records.append(f"GAMEPADBIND\t{action}\t{effective_gamepad[action]}")
    ui_document = runtime.get("ui_document")
    if ui_document:
        from ..assets.ui_document_asset_service import layout_ui_document

        ui_layout = layout_ui_document(ui_document)
        ui_sources = {str(item["id"]): item for item in ui_document["widgets"]}
        packaged_textures = {asset["id"] for asset in assets if asset["type"] == "texture"}
        records.append("UICANVAS\t" + "\t".join(_number(part) for part in ui_layout["viewport"]))
        if any(ui_layout["safe_area"]):
            records.append("UISAFEAREA\t" + "\t".join(_number(part) for part in ui_layout["safe_area"]))
        for widget in ui_layout["widgets"]:
            rect = widget["rect"]
            source_widget = ui_sources[widget["id"]]
            image_asset_id = str(widget["image_asset_id"])
            if widget["type"] == "image" and image_asset_id not in packaged_textures:
                raise ValueError(f"UI image {widget['id']!r} needs a packaged texture asset: {image_asset_id!r}")
            records.append("\t".join((
                "UIWIDGET", _encode(widget["id"]), _encode(widget["type"]),
                *(_number(part) for part in rect), _encode(widget["text"]),
                _encode(widget["accessible_name"]), _encode(widget["on_activate"]),
                _encode(image_asset_id),
                _encode(widget["parent_id"]),
                *(_number(part) for part in source_widget["anchor"]),
                *(_number(part) for part in source_widget["pivot"]),
                *(_number(part) for part in source_widget["offset"]),
                *(_number(part) for part in source_widget["size"]),
                _number(source_widget.get("min_viewport_width", 0)),
                _encode(str(source_widget.get("binding") or "")),
                _encode(str(source_widget.get("prefix") or "")),
                _encode(str(source_widget.get("suffix") or "")),
                str(max(0, min(6, int(source_widget.get("precision", 0))))),
                _encode(str(source_widget.get("secondary_binding") or "")),
                _encode(str(source_widget.get("separator") or "")),
                _encode(str(source_widget.get("value_format") or "number")),
            )))
    records.append("SAVE\t" + _encode(str(runtime.get("save_slot") or "autosave")))
    rendering = dict(runtime.get("rendering") or {})
    profile_options: dict[str, Any] = {
        "sharpness": float(rendering.get("sharpness", 0.2)),
        "dynamic_resolution": bool(rendering.get("dynamic_resolution", False)),
        "minimum_scale": float(rendering.get("minimum_render_scale", 0.5)),
        "maximum_scale": float(rendering.get("maximum_render_scale", 1.0)),
    }
    if "render_scale" in rendering:
        profile_options["render_scale"] = float(rendering["render_scale"])
    profile = create_upscaling_profile(
        backend=str(rendering.get("upscaler") or "native"), quality=str(rendering.get("quality") or "native"),
        output_width=max(1, int(rendering.get("output_width") or 1920)), output_height=max(1, int(rendering.get("output_height") or 1080)),
        **profile_options,
    )
    environment_source = str(rendering.get("environment_texture") or "")
    environment_id = stable_runtime_asset_id("texture", environment_source) if environment_source else ""
    records.append("\t".join((
        "RENDERSETTINGS", _encode(profile.backend), _encode(profile.quality), _number(profile.render_scale),
        _number(rendering.get("exposure", 1.0)), _number(profile.sharpness), environment_id,
        _number(rendering.get("environment_intensity", 1.0)), _flag(profile.dynamic_resolution),
        _number(profile.minimum_scale), _number(profile.maximum_scale), _number(rendering.get("target_frame_ms", 16.6667)),
        _encode(str(rendering.get("lighting_model") or "physically_based")),
        _encode(str(rendering.get("global_illumination") or "probe")),
        *map(_number, _vector(rendering.get("sky_color"), 3, (0.08, 0.18, 0.42))),
        *map(_number, _vector(rendering.get("ground_color"), 3, (0.025, 0.035, 0.045))),
        _number(rendering.get("indirect_intensity", 1.0)), _number(rendering.get("toon_bands", 4.0)),
        _number(rendering.get("rim_intensity", 0.15)),
        _flag(rendering.get("dynamic_diffuse_gi", False)),
        _number(rendering.get("dynamic_gi_intensity", 0.35)),
        _number(rendering.get("dynamic_gi_distance", 12.0)),
        str(max(0, min(8, int(rendering.get("maximum_dynamic_gi_sources", 8))))),
        _flag(rendering.get("atmosphere_enabled", True)),
        _number(rendering.get("atmosphere_density", 1.0)),
        _number(rendering.get("atmospheric_haze", 1.0)),
        _number(rendering.get("horizon_falloff", 4.0)),
        str(max(1, int(rendering.get("output_width") or 1920))),
        str(max(1, int(rendering.get("output_height") or 1080))),
        _encode(str(rendering.get("texture_filter") or "linear")),
        _flag(rendering.get("integer_scale", False)),
        _flag(rendering.get("motion_blur", True)),
    )))
    simulation = dict(runtime.get("simulation") or {})
    gravity = _vector(simulation.get("gravity_meters_per_second_squared"), 3, (0.0, -9.80665, 0.0))
    records.append("\t".join((
        "SIMULATION", _encode(str(simulation.get("domain") or "everyday")),
        _real(simulation.get("meters_per_world_unit", 1.0)), _real(simulation.get("time_scale", 1.0)),
        *map(_real, gravity), _real(simulation.get("fixed_timestep_seconds", 1.0 / 120.0)),
        str(max(1, int(simulation.get("maximum_substeps", 8)))),
        _real(simulation.get("render_origin_threshold_world_units", 10000.0)),
        _real(simulation.get("gravity_softening_meters", 1.0)), _flag(simulation.get("floor_enabled", True)),
        _real(simulation.get("temperature_kelvin", 293.15)),
        _real(simulation.get("medium_viscosity_pascal_seconds", 0.001)),
        _real(simulation.get("relative_permittivity", 1.0)), str(max(0, int(simulation.get("random_seed", 1)))),
        _real(simulation.get("long_range_approximation_theta", 0.6)),
        str(max(1, int(simulation.get("joint_solver_iterations", 12)))),
        _real(simulation.get("sleep_linear_threshold", 0.05)),
        _real(simulation.get("sleep_angular_threshold", 0.05)),
        _real(simulation.get("sleep_delay_seconds", 0.5)),
        str(max(1, min(16, int(simulation.get("contact_solver_iterations", 4))))),
        _real(max(0.0, min(1.0, float(simulation.get("shock_propagation_factor", 0.35))))),
    )))
    operation_count = 0
    for phase, instruction in graphs:
        operation = str(instruction.get("operation") or "")
        if operation not in SUPPORTED_RUNTIME_GRAPH_OPERATIONS:
            warnings.append(f"Graph node {instruction.get('node_id') or '?'} uses unsupported runtime operation '{operation}'.")
            continue
        arguments = _graph_arguments(operation, instruction)
        source_location = dict(instruction.get("source") or {})
        records.append("\t".join((
            "GRAPH", phase,
            _encode(str(instruction.get("node_id") or f"node_{operation_count + 1}")),
            operation,
            _encode(str(source_location.get("file") or source.name)),
            str(max(0, int(source_location.get("line") or 0))),
            *(_encode(_graph_argument_text(item)) for item in arguments),
        )))
        operation_count += 1
    destination.write_text("\n".join(records) + "\n", encoding="utf-8")
    return PlayerBuildReceipt(
        scene=source,
        runtime_manifest=destination,
        assets=tuple(asset["id"] for asset in assets),
        entities=len(entities),
        graph_operations=operation_count,
        warnings=tuple(warnings),
        validation=hlod_validation,
    )


def _generate_streaming_hlod_entities(
    runtime: dict[str, Any], entities: list[dict[str, Any]], destination: Path, blobs: dict[str, bytes],
) -> dict[str, int]:
    """Create deterministic render-only cell proxies before asset collection."""

    raw_streaming = runtime.get("world_streaming")
    if not raw_streaming:
        return {"generated_hlods": 0, "merged_hlod_meshes": 0, "bounds_hlods": 0,
                "extracted_scene_hlods": 0,
                "hlod_material_atlases": 0, "hlod_atlas_textures": 0,
                "hlod_source_textures_resampled": 0,
                "hlod_source_vertices": 0, "hlod_output_vertices": 0,
                "hlod_source_triangles": 0, "hlod_output_triangles": 0}
    if not isinstance(raw_streaming, dict):
        raise ValueError("world_streaming must be an object.")
    streaming = dict(raw_streaming)
    cells = [dict(cell) if isinstance(cell, dict) else cell for cell in streaming.get("cells") or ()]
    streaming["cells"] = cells
    runtime["world_streaming"] = streaming
    by_name = {str(entity.get("name") or entity.get("id") or "Entity"): entity for entity in entities}
    names = set(by_name)
    generated = 0
    merged_meshes = 0
    bounds_proxies = 0
    extracted_scene_hlods = 0
    material_atlases = atlas_textures = 0
    source_textures_resampled = 0
    source_vertex_total = output_vertex_total = 0
    source_triangle_total = output_triangle_total = 0
    for cell in cells:
        if not isinstance(cell, dict) or not bool(cell.get("generate_hlod")) or cell.get("hlod_entity"):
            continue
        cell_id = str(cell.get("id") or "").strip()
        bounds = list(cell.get("bounds") or ())
        if not cell_id or len(bounds) != 4 or not all(math.isfinite(float(value)) for value in bounds):
            raise ValueError(f"Generated HLOD cell {cell_id!r} needs four finite XZ bounds.")
        renderables = []
        for member in cell.get("entities") or ():
            entity = by_name.get(str(member))
            if entity is not None and isinstance(entity.get("render"), dict):
                renderables.append(entity)
        if not renderables:
            raise ValueError(f"Generated HLOD cell {cell_id!r} has no renderable members.")
        minimum_x, minimum_z, maximum_x, maximum_z = map(float, bounds)
        minimum_x, maximum_x = sorted((minimum_x, maximum_x))
        minimum_z, maximum_z = sorted((minimum_z, maximum_z))
        minimum_y = math.inf
        maximum_y = -math.inf
        colors: list[tuple[float, float, float]] = []
        metallic: list[float] = []
        roughness: list[float] = []
        base_color_textures: list[str] = []
        metallic_textures: list[str] = []
        roughness_textures: list[str] = []
        normal_textures: list[str] = []
        emission_textures: list[str] = []
        for entity in renderables:
            transform = dict(entity.get("transform") or {})
            position = _vector(transform.get("position"), 3, (0.0, 0.0, 0.0))
            scale = _vector(transform.get("scale"), 3, (1.0, 1.0, 1.0))
            half_height = max(0.005, abs(float(scale[1])) * 0.5)
            minimum_y = min(minimum_y, float(position[1]) - half_height)
            maximum_y = max(maximum_y, float(position[1]) + half_height)
            render = dict(entity["render"])
            color = _vector(render.get("base_color"), 3, (0.18, 0.62, 0.82))
            colors.append(tuple(float(value) for value in color))
            metallic.append(float(render.get("metallic", 0.0)))
            roughness.append(float(render.get("roughness", 0.45)))
            base_color_textures.append(str(render.get("base_color_texture") or ""))
            metallic_textures.append(str(render.get("metallic_texture") or ""))
            roughness_textures.append(str(render.get("roughness_texture") or ""))
            normal_textures.append(str(render.get("normal_texture") or ""))
            emission_textures.append(str(render.get("emission_texture") or ""))
        safe_id = "".join(character if character.isalnum() or character == "_" else "_" for character in cell_id)
        name = f"__HLOD__{safe_id or 'Cell'}"
        if name in names:
            suffix = hashlib.sha256(cell_id.encode("utf-8")).hexdigest()[:8]
            name = f"{name}_{suffix}"
        if name in names:
            raise ValueError(f"Could not allocate a unique generated HLOD entity for {cell_id!r}.")
        names.add(name)
        count = float(len(colors))
        color = [sum(row[index] for row in colors) / count for index in range(3)]
        geometries = [
            _hlod_source_geometry(
                str(dict(entity["render"]).get("mesh") or "builtin:cube"), destination, blobs,
            )
            for entity in renderables
        ]
        uses_scene_extraction = any(
            Path(str(dict(entity["render"]).get("mesh") or "")).suffix.casefold()
            in {".fbx", ".glb", ".gltf", ".blend", ".usd", ".usda", ".usdc", ".usdz", ".abc", ".stl"}
            for entity in renderables
        )
        mergeable = all(geometry is not None for geometry in geometries)
        mesh_source = "builtin:cube"
        proxy_transform = {
            "position": [(minimum_x + maximum_x) * 0.5, (minimum_y + maximum_y) * 0.5, (minimum_z + maximum_z) * 0.5],
            "scale": [max(0.01, maximum_x - minimum_x), max(0.01, maximum_y - minimum_y), max(0.01, maximum_z - minimum_z)],
        }
        if mergeable:
            combined_vertices: list[tuple[float, float, float]] = []
            combined_faces: list[tuple[int, int, int]] = []
            combined_materials: list[int] = []
            combined_uvs: list[tuple[float, float]] = []
            vertex_offset = 0
            for material_index, (entity, geometry) in enumerate(zip(renderables, geometries)):
                assert geometry is not None
                source_vertices, source_faces, source_uvs = geometry
                transform = dict(entity.get("transform") or {})
                position = tuple(float(value) for value in _vector(transform.get("position"), 3, (0.0, 0.0, 0.0)))
                scale = tuple(float(value) for value in _vector(transform.get("scale"), 3, (1.0, 1.0, 1.0)))
                rotation = tuple(math.radians(float(value)) for value in _vector(transform.get("rotation"), 3, (0.0, 0.0, 0.0)))
                cx, sx = math.cos(rotation[0]), math.sin(rotation[0])
                cy, sy = math.cos(rotation[1]), math.sin(rotation[1])
                cz, sz = math.cos(rotation[2]), math.sin(rotation[2])
                for source_vertex in source_vertices:
                    x, y, z = (source_vertex[index] * scale[index] for index in range(3))
                    y, z = y * cx - z * sx, y * sx + z * cx
                    x, z = x * cy + z * sy, -x * sy + z * cy
                    x, y = x * cz - y * sz, x * sz + y * cz
                    combined_vertices.append((x + position[0], y + position[1], z + position[2]))
                    combined_materials.append(material_index)
                combined_uvs.extend(source_uvs)
                for face in source_faces:
                    combined_faces.append(tuple(vertex_offset + index for index in face))
                vertex_offset += len(source_vertices)
            source_vertex_total += len(combined_vertices)
            source_triangle_total += len(combined_faces)
            ratio = float(cell.get("hlod_reduction_ratio", cell.get("reduction_ratio", 1.0)))
            if not math.isfinite(ratio) or not 0.0 < ratio <= 1.0:
                raise ValueError(f"Generated HLOD cell {cell_id!r} reduction ratio must be above zero and at most one.")
            combined_vertices, combined_faces, combined_materials, combined_uvs = _simplify_hlod_geometry(
                combined_vertices, combined_faces, ratio, combined_materials, combined_uvs,
            )
            output_vertex_total += len(combined_vertices)
            output_triangle_total += len(combined_faces)
            lines = [f"o {name}"]
            lines.extend(f"v {_real(x)} {_real(y)} {_real(z)}" for x, y, z in combined_vertices)
            _atlas_size, atlas_layout, atlas_payloads, sampled_textures = _build_hlod_material_atlases(
                colors, metallic, roughness, int(cell.get("hlod_atlas_tile_size", 16)),
                {"base_color": base_color_textures, "metallic": metallic_textures,
                 "roughness": roughness_textures, "normal": normal_textures,
                 "emission": emission_textures}, destination, blobs,
            )
            columns, rows = atlas_layout
            atlas_uvs = [
                ((material % columns + max(0.0, min(1.0, uv[0]))) / columns,
                 (rows - material // columns - 1 + max(0.0, min(1.0, uv[1]))) / rows)
                for material, uv in zip(combined_materials, combined_uvs)
            ]
            lines.extend(f"vt {_real(uv[0])} {_real(uv[1])}" for uv in atlas_uvs)
            face_normals = _hlod_face_normals(combined_vertices, combined_faces)
            lines.extend(f"vn {_real(normal[0])} {_real(normal[1])} {_real(normal[2])}" for normal in face_normals)
            lines.extend(
                "f " + " ".join(f"{index}/{index}/{normal_index}" for index in face)
                for normal_index, face in enumerate(combined_faces, 1)
            )
            payload = ("\n".join(lines) + "\n").encode("utf-8")
            digest = hashlib.sha256(payload).hexdigest()[:16]
            logical_source = f"RuntimeAssets/hlod_{digest}.obj"
            target = destination.parent / logical_source
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
            blobs[logical_source] = payload
            mesh_source = logical_source
            proxy_transform = {"position": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]}
            atlas_sources: dict[str, str] = {}
            for channel, atlas_payload in atlas_payloads.items():
                atlas_digest = hashlib.sha256(atlas_payload).hexdigest()[:16]
                atlas_source = f"RuntimeAssets/hlod_{channel}_{atlas_digest}.bmp"
                atlas_target = destination.parent / atlas_source
                atlas_target.write_bytes(atlas_payload)
                blobs[atlas_source] = atlas_payload
                atlas_sources[channel] = atlas_source
            material_atlases += 1
            atlas_textures += len(atlas_sources)
            source_textures_resampled += sampled_textures
            merged_meshes += 1
            extracted_scene_hlods += int(uses_scene_extraction)
        else:
            bounds_proxies += 1
        proxy = {
            "name": name,
            "transform": proxy_transform,
            "render": {
                "mesh": mesh_source, "material": "builtin:default_pbr",
                "base_color": [1.0, 1.0, 1.0] if mergeable else color,
                "metallic": 1.0 if mergeable else sum(metallic) / count,
                "roughness": 1.0 if mergeable else sum(roughness) / count,
                "base_color_texture": atlas_sources.get("base_color", "") if mergeable else "",
                "metallic_texture": atlas_sources.get("metallic", "") if mergeable else "",
                "roughness_texture": atlas_sources.get("roughness", "") if mergeable else "",
                "normal_texture": atlas_sources.get("normal", "") if mergeable else "",
                "emission_texture": atlas_sources.get("emission", "") if mergeable else "",
                "casts_shadow": True,
            },
        }
        entities.append(proxy)
        by_name[name] = proxy
        cell["hlod_entity"] = name
        generated += 1
    return {"generated_hlods": generated, "merged_hlod_meshes": merged_meshes,
            "bounds_hlods": bounds_proxies, "extracted_scene_hlods": extracted_scene_hlods,
            "hlod_material_atlases": material_atlases, "hlod_atlas_textures": atlas_textures,
            "hlod_source_textures_resampled": source_textures_resampled,
            "hlod_source_vertices": source_vertex_total,
            "hlod_output_vertices": output_vertex_total,
            "hlod_source_triangles": source_triangle_total,
            "hlod_output_triangles": output_triangle_total}


def _hlod_face_normals(
    vertices: list[tuple[float, float, float]], faces: list[tuple[int, int, int]],
) -> list[tuple[float, float, float]]:
    """Return deterministic flat normals so reduced hard features shade correctly."""

    normals: list[tuple[float, float, float]] = []
    for face in faces:
        first, second, third = (vertices[index - 1] for index in face)
        ab = tuple(second[axis] - first[axis] for axis in range(3))
        ac = tuple(third[axis] - first[axis] for axis in range(3))
        normal = (
            ab[1] * ac[2] - ab[2] * ac[1],
            ab[2] * ac[0] - ab[0] * ac[2],
            ab[0] * ac[1] - ab[1] * ac[0],
        )
        length = math.sqrt(sum(value * value for value in normal))
        normals.append(
            tuple(value / length for value in normal) if length > 1.0e-12 else (0.0, 1.0, 0.0)
        )
    return normals


def _build_hlod_material_atlases(
    colors: list[tuple[float, float, float]], metallic: list[float], roughness: list[float],
    tile_size: int, texture_sources: Mapping[str, list[str]], destination: Path, blobs: Mapping[str, bytes],
) -> tuple[tuple[int, int], tuple[int, int], dict[str, bytes], int]:
    tile = max(2, min(128, int(tile_size)))
    columns = max(1, int(math.ceil(math.sqrt(len(colors)))))
    rows = max(1, int(math.ceil(len(colors) / columns)))
    width, height = columns * tile, rows * tile
    sampled_textures = 0

    def bmp(values: list[tuple[float, float, float]]) -> bytes:
        pixels = bytearray(width * height * 4)
        for index, value in enumerate(values):
            column, row = index % columns, index // columns
            red, green, blue = (max(0, min(255, int(round(float(channel) * 255.0)))) for channel in value)
            for y in range(row * tile, (row + 1) * tile):
                target_y = height - 1 - y
                for x in range(column * tile, (column + 1) * tile):
                    offset = (target_y * width + x) * 4
                    pixels[offset:offset + 4] = bytes((blue, green, red, 255))
        file_size = 54 + len(pixels)
        header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
        dib = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 32, 0, len(pixels), 2835, 2835, 0, 0)
        return header + dib + bytes(pixels)

    atlas_payloads = {
        "base_color": bmp(colors),
        "metallic": bmp([(value, value, value) for value in metallic]),
        "roughness": bmp([(value, value, value) for value in roughness]),
    }
    if any(texture_sources.get("normal") or ()):
        atlas_payloads["normal"] = bmp([(0.5, 0.5, 1.0) for _ in colors])
    if any(texture_sources.get("emission") or ()):
        atlas_payloads["emission"] = bmp([(0.0, 0.0, 0.0) for _ in colors])
    try:
        from PIL import Image
        from io import BytesIO
        for channel, sources in texture_sources.items():
            if channel not in atlas_payloads:
                continue
            atlas = Image.open(BytesIO(atlas_payloads[channel])).convert("RGBA")
            for index, source in enumerate(sources):
                if not source:
                    continue
                payload = blobs.get(source) or blobs.get(source.removeprefix("blobs/"))
                if payload is None:
                    path = Path(source).expanduser()
                    candidates = (path,) if path.is_absolute() else (destination.parent / path, Path.cwd() / path)
                    resolved = next((candidate for candidate in candidates if candidate.is_file()), None)
                    if resolved is None:
                        continue
                    payload = resolved.read_bytes()
                try:
                    image = Image.open(BytesIO(payload)).convert("RGBA").resize((tile, tile), Image.Resampling.LANCZOS)
                except (OSError, ValueError):
                    continue
                atlas.paste(image, ((index % columns) * tile, (index // columns) * tile))
                sampled_textures += 1
            output = BytesIO()
            atlas.save(output, format="BMP")
            atlas_payloads[channel] = output.getvalue()
    except ImportError:
        sampled_textures = 0

    return (width, height), (columns, rows), atlas_payloads, sampled_textures


def _simplify_hlod_geometry(
    vertices: list[tuple[float, float, float]], faces: list[tuple[int, int, int]], ratio: float,
    materials: list[int], uvs: list[tuple[float, float]],
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]], list[int], list[tuple[float, float]]]:
    target = max(4, int(math.ceil(len(vertices) * float(ratio))))
    if target >= len(vertices) or len(vertices) < 5:
        return vertices, faces, materials, uvs
    minimum = tuple(min(vertex[axis] for vertex in vertices) for axis in range(3))
    maximum = tuple(max(vertex[axis] for vertex in vertices) for axis in range(3))
    spans = tuple(maximum[axis] - minimum[axis] for axis in range(3))
    edge_counts: dict[tuple[int, int], int] = {}
    normal_sums = [[0.0, 0.0, 0.0] for _ in vertices]
    for face in faces:
        indices = [index - 1 for index in face]
        first, second, third = (vertices[index] for index in indices)
        ab = tuple(second[axis] - first[axis] for axis in range(3))
        ac = tuple(third[axis] - first[axis] for axis in range(3))
        normal = (ab[1] * ac[2] - ab[2] * ac[1], ab[2] * ac[0] - ab[0] * ac[2],
                  ab[0] * ac[1] - ab[1] * ac[0])
        length = math.sqrt(sum(value * value for value in normal))
        if length > 1.0e-12:
            normal = tuple(value / length for value in normal)
            for index in indices:
                for axis in range(3):
                    normal_sums[index][axis] += normal[axis]
        for start, end in zip(indices, indices[1:] + indices[:1]):
            edge = tuple(sorted((start, end)))
            edge_counts[edge] = edge_counts.get(edge, 0) + 1
    boundary_vertices = {index for edge, count in edge_counts.items() if count == 1 for index in edge}
    vertex_normals = []
    for values in normal_sums:
        length = math.sqrt(sum(value * value for value in values))
        vertex_normals.append(tuple(value / length for value in values) if length > 1.0e-12 else (0.0, 1.0, 0.0))
    maximum_resolution = max(2, int(math.ceil(target ** (1.0 / 3.0))) + 1)
    best: tuple[list[tuple[float, float, float]], list[tuple[int, int, int]], list[int], list[tuple[float, float]]] | None = None
    for resolution in range(maximum_resolution, 1, -1):
        clusters: dict[tuple[int, ...], list[int]] = {}
        vertex_keys: list[tuple[int, ...]] = []
        for index, vertex in enumerate(vertices):
            spatial = tuple(
                0 if spans[axis] <= 1.0e-12 else min(
                    resolution - 1,
                    int(math.floor((vertex[axis] - minimum[axis]) / spans[axis] * resolution)),
                )
                for axis in range(3)
            )
            normal_signature = tuple(int(round(value * 2.0)) for value in vertex_normals[index])
            uv_signature = tuple(int(round(max(0.0, min(1.0, value)) * resolution)) for value in uvs[index])
            key = (materials[index], int(index in boundary_vertices), *normal_signature, *uv_signature, *spatial)
            vertex_keys.append(key)
            clusters.setdefault(key, []).append(index)
        if len(clusters) > target or len(clusters) < 4:
            continue
        ordered_keys = sorted(clusters)
        cluster_index = {key: index + 1 for index, key in enumerate(ordered_keys)}
        simplified_vertices = [
            tuple(sum(vertices[index][axis] for index in clusters[key]) / len(clusters[key]) for axis in range(3))
            for key in ordered_keys
        ]
        simplified_materials = [key[0] for key in ordered_keys]
        simplified_uvs = [
            tuple(sum(uvs[index][axis] for index in clusters[key]) / len(clusters[key]) for axis in range(2))
            for key in ordered_keys
        ]
        simplified_faces: list[tuple[int, int, int]] = []
        seen_faces: set[tuple[int, int, int]] = set()
        for face in faces:
            remapped = tuple(cluster_index[vertex_keys[index - 1]] for index in face)
            if len(set(remapped)) < 3:
                continue
            canonical = tuple(sorted(remapped))
            if canonical in seen_faces:
                continue
            seen_faces.add(canonical)
            simplified_faces.append(remapped)
        if simplified_faces:
            best = (simplified_vertices, simplified_faces, simplified_materials, simplified_uvs)
            break
    return best if best is not None else (vertices, faces, materials, uvs)


def _hlod_source_geometry(
    source: str, destination: Path, blobs: Mapping[str, bytes],
) -> tuple[tuple[tuple[float, float, float], ...], tuple[tuple[int, int, int], ...], tuple[tuple[float, float], ...]] | None:
    if source == "builtin:cube":
        return (
            (
                (-0.5, -0.5, -0.5), (0.5, -0.5, -0.5), (0.5, 0.5, -0.5), (-0.5, 0.5, -0.5),
                (-0.5, -0.5, 0.5), (0.5, -0.5, 0.5), (0.5, 0.5, 0.5), (-0.5, 0.5, 0.5),
            ),
            (
                (1, 2, 3), (1, 3, 4), (5, 7, 6), (5, 8, 7),
                (1, 5, 6), (1, 6, 2), (4, 3, 7), (4, 7, 8),
                (1, 4, 8), (1, 8, 5), (2, 6, 7), (2, 7, 3),
            ),
            ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0),
             (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
        )
    suffix = Path(source).suffix.casefold()
    payload = blobs.get(source) or blobs.get(source.removeprefix("blobs/"))
    file_path: Path | None = None
    if payload is None:
        path = Path(source).expanduser()
        candidates = (path,) if path.is_absolute() else (destination.parent / path, Path.cwd() / path)
        file_path = next((candidate.resolve() for candidate in candidates if candidate.is_file()), None)
        if file_path is None:
            return None
        payload = file_path.read_bytes()
    if suffix in {".fbx", ".glb", ".gltf", ".blend", ".usd", ".usda", ".usdc", ".usdz", ".abc", ".stl"}:
        if file_path is None:
            cache_source = destination.parent / ".tech_connector" / "hlod_source_materialization"
            cache_source.mkdir(parents=True, exist_ok=True)
            file_path = cache_source / f"{hashlib.sha256(payload).hexdigest()}{suffix}"
            if not file_path.is_file():
                file_path.write_bytes(payload)
        return _hlod_native_scene_geometry(file_path, destination)
    if suffix != ".obj":
        return None
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    source_vertices: list[tuple[float, float, float]] = []
    source_uvs: list[tuple[float, float]] = []
    vertices: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    faces: list[tuple[int, int, int]] = []
    expanded: dict[tuple[int, int], int] = {}
    try:
        for line in text.splitlines():
            row = line.strip().split()
            if not row or row[0].startswith("#"):
                continue
            if row[0] == "v" and len(row) >= 4:
                vertex = tuple(float(value) for value in row[1:4])
                if not all(math.isfinite(value) for value in vertex):
                    return None
                source_vertices.append(vertex)
                if len(source_vertices) > 1_000_000:
                    return None
            elif row[0] == "vt" and len(row) >= 3:
                uv = tuple(float(value) for value in row[1:3])
                if not all(math.isfinite(value) for value in uv):
                    return None
                source_uvs.append(uv)
            elif row[0] == "f" and len(row) >= 4:
                polygon: list[int] = []
                for token in row[1:]:
                    parts = token.split("/")
                    raw_index = int(parts[0])
                    index = raw_index if raw_index > 0 else len(source_vertices) + raw_index + 1
                    if index <= 0 or index > len(source_vertices):
                        return None
                    uv_index = 0
                    if len(parts) > 1 and parts[1]:
                        raw_uv = int(parts[1])
                        uv_index = raw_uv if raw_uv > 0 else len(source_uvs) + raw_uv + 1
                        if uv_index <= 0 or uv_index > len(source_uvs):
                            return None
                    key = (index, uv_index)
                    if key not in expanded:
                        expanded[key] = len(vertices) + 1
                        vertices.append(source_vertices[index - 1])
                        uvs.append(source_uvs[uv_index - 1] if uv_index else (0.5, 0.5))
                    polygon.append(expanded[key])
                for offset in range(1, len(polygon) - 1):
                    faces.append((polygon[0], polygon[offset], polygon[offset + 1]))
                    if len(faces) > 2_000_000:
                        return None
    except (ValueError, OverflowError):
        return None
    return (tuple(vertices), tuple(faces), tuple(uvs)) if vertices and faces else None


def _hlod_native_scene_geometry(
    source: Path, destination: Path,
) -> tuple[tuple[tuple[float, float, float], ...], tuple[tuple[int, int, int], ...], tuple[tuple[float, float], ...]] | None:
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    cache_directory = destination.parent / ".tech_connector" / "hlod_geometry_cache"
    cache = cache_directory / f"{digest}.json"
    if cache.is_file():
        try:
            payload = json.loads(cache.read_text(encoding="utf-8"))
            if payload.get("schema") == "tech_connector.hlod_geometry_cache.v1":
                vertices = tuple(tuple(float(value) for value in row) for row in payload["vertices"])
                faces = tuple(tuple(int(value) for value in row) for row in payload["faces"])
                if vertices and faces:
                    uvs = tuple(tuple(float(value) for value in row) for row in payload.get("uvs") or ())
                    if len(uvs) != len(vertices):
                        uvs = _planar_hlod_uvs(vertices)
                    return vertices, faces, uvs
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            pass
    try:
        from tech_connector.game_engine.scene.native_fbx_service import import_native_scene
        snapshot = import_native_scene(source).to_scene_snapshot(source_provider="hlod_extractor")
    except (OSError, RuntimeError, ValueError, TimeoutError):
        return None
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    for item in snapshot.get("objects") or ():
        geometry = dict(item.get("geometry") or {}) if isinstance(item, Mapping) else {}
        source_vertices = list(geometry.get("vertices") or ())
        source_faces = list(geometry.get("faces") or ())
        offset = len(vertices)
        for row in source_vertices:
            vertex = tuple(float(value) for value in list(row)[:3])
            if len(vertex) != 3 or not all(math.isfinite(value) for value in vertex):
                return None
            vertices.append(vertex)
            if len(vertices) > 1_000_000:
                return None
        for row in source_faces:
            polygon = [int(value) + 1 + offset for value in row]
            if any(index <= offset or index > len(vertices) for index in polygon):
                return None
            for index in range(1, len(polygon) - 1):
                faces.append((polygon[0], polygon[index], polygon[index + 1]))
                if len(faces) > 2_000_000:
                    return None
    if not vertices or not faces:
        return None
    uvs = _planar_hlod_uvs(vertices)
    payload = {"schema": "tech_connector.hlod_geometry_cache.v1", "source_hash": digest,
               "vertices": vertices, "faces": faces, "uvs": uvs}
    cache_directory.mkdir(parents=True, exist_ok=True)
    temporary = cache.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    temporary.replace(cache)
    return tuple(vertices), tuple(faces), tuple(uvs)


def _planar_hlod_uvs(vertices: Iterable[tuple[float, float, float]]) -> tuple[tuple[float, float], ...]:
    rows = tuple(vertices)
    minimum_x = min(row[0] for row in rows); maximum_x = max(row[0] for row in rows)
    minimum_z = min(row[2] for row in rows); maximum_z = max(row[2] for row in rows)
    span_x = max(1.0e-9, maximum_x - minimum_x); span_z = max(1.0e-9, maximum_z - minimum_z)
    return tuple(((row[0] - minimum_x) / span_x, (row[2] - minimum_z) / span_z) for row in rows)


def _physical_animation_records(
    entities: list[dict[str, Any]], rig_graph: dict[str, Any], warnings: list[str]
) -> list[str]:
    skeleton_id = str(dict(rig_graph.get("metadata") or {}).get("runtime_skeleton_id") or "tc.skeleton.scene")
    joint_rows = rig_graph.get("joints") or ()
    joint_values = joint_rows.values() if isinstance(joint_rows, dict) else joint_rows
    joint_ids = {
        str(item.get("id") or item.get("native_id") or "")
        for item in joint_values if isinstance(item, dict)
    }
    records: list[str] = []
    for entity in entities:
        settings = dict(entity.get("physical_animation") or {})
        if not settings:
            continue
        joint_id = str(settings.get("joint_id") or "")
        if joint_id not in joint_ids:
            warnings.append(f"Physical-animation body {entity.get('name') or '?'} references unknown joint '{joint_id}'.")
            continue
        records.append("\t".join((
            "PHYSANIM", _encode(skeleton_id), _encode(joint_id), _encode(str(entity.get("name") or "")),
            _real(settings.get("pose_drive_strength", 0.8)), _real(settings.get("damping", 0.5)),
            _real(settings.get("maximum_force", 10000.0)), _real(settings.get("physics_blend", 1.0)),
            _real(settings.get("muscle_strength", 1.0)), _real(settings.get("ragdoll_weight", 1.0)),
        )))
    return records


def _motion_database_records(raw_database: Any) -> list[str]:
    if not raw_database:
        return []
    frames = list(dict(raw_database).get("frames") or ())
    if len(frames) > 1_000_000:
        raise ValueError("Motion database exceeds the native frame limit.")
    records: list[str] = []
    for feature in frames:
        clip_id = str(feature.get("clip_id") or "")
        family = str(feature.get("family") or "")
        frame = int(feature.get("frame", -1))
        values = [*feature.get("velocity", ()), feature.get("pelvis_height")]
        joints = dict(feature.get("joints") or {})
        for joint in ("l_hand", "r_hand", "l_ankle", "r_ankle"):
            values.extend(joints.get(joint) or ())
        if (not clip_id or family not in {"stand", "crouch", "crawl", "start", "air", "land"}
                or frame < 0 or frame > 10_000 or len(values) != 15
                or not all(math.isfinite(float(value)) for value in values)):
            raise ValueError(f"Invalid motion-search feature for {clip_id!r} frame {frame}.")
        records.append("\t".join((
            "MOTIONFRAME", _encode(clip_id), str(frame), family,
            *(_real(value) for value in values),
        )))
    return records


def _rig_animation_records(rig_graph: dict[str, Any], warnings: list[str]) -> list[str]:
    raw_joints = rig_graph.get("joints") or ()
    joint_rows = raw_joints.values() if isinstance(raw_joints, dict) else raw_joints
    joints = {
        str(joint.get("id") or joint.get("native_id") or ""): dict(joint)
        for joint in joint_rows if isinstance(joint, dict) and str(joint.get("id") or joint.get("native_id") or "")
    }
    if not joints:
        return []
    if len(joints) > 65535:
        raise ValueError("Native runtime skeletons support at most 65,535 joints.")
    skeleton_id = str(dict(rig_graph.get("metadata") or {}).get("runtime_skeleton_id") or "tc.skeleton.scene")
    ordered: list[str] = []
    remaining = set(joints)
    while remaining:
        ready = sorted(joint_id for joint_id in remaining if not str(joints[joint_id].get("parent_id") or "") or str(joints[joint_id].get("parent_id") or "") in ordered)
        if not ready:
            raise ValueError("The runtime skeleton contains a parent cycle or missing parent joint.")
        ordered.extend(ready)
        remaining.difference_update(ready)
    records = ["\t".join(("SKELETON", _encode(skeleton_id), str(len(ordered))))]
    for joint_id in ordered:
        joint = joints[joint_id]
        matrix = list(joint.get("local_matrix") or ())
        if len(matrix) != 16:
            raise ValueError(f"Joint {joint_id} has no valid 4x4 local matrix.")
        records.append("\t".join((
            "JOINT", _encode(skeleton_id), _encode(joint_id),
            _encode(str(joint.get("parent_id") or "")), _encode(str(joint.get("name") or joint_id)),
            *(_real(value) for value in matrix),
        )))
    raw_animation = rig_graph.get("animation") or ()
    animation_rows = raw_animation.values() if isinstance(raw_animation, dict) else raw_animation
    takes = {
        str(item.get("id") or ""): dict(item)
        for item in animation_rows if isinstance(item, dict) and str(item.get("id") or "")
    }
    for take_id, raw_take in sorted(takes.items()):
        take = dict(raw_take or {})
        if str(take.get("type") or "") != "animation_take":
            continue
        start = int(take.get("start_frame", 1) or 1)
        end = int(take.get("end_frame", start) or start)
        fps = max(1.0e-6, float(take.get("frame_rate", 24.0) or 24.0))
        records.append("\t".join((
            "ANIMATION", _encode(str(take_id)), _encode(str(take.get("name") or take_id)),
            _encode(skeleton_id), str(start), str(max(start, end)), _real(fps), _flag(take.get("loop", True)), _real(take.get("reference_speed", 0.0)), _real(take.get("direction_degrees", 0.0)), _real(((take.get("contact_windows") or {}).get("left") or [0.0, 0.5])[1]),
        )))
        for event in take.get("events") or ():
            if not isinstance(event, dict) or not str(event.get("name") or ""):
                raise ValueError(f"Animation {take_id} has an unnamed contact event.")
            event_frame = float(event.get("frame", start))
            if not math.isfinite(event_frame) or not start <= event_frame <= end:
                raise ValueError(f"Animation {take_id} event is outside the clip range.")
            records.append("\t".join(("ANIMEVENT", _encode(str(take_id)), _real(event_frame), _encode(str(event["name"])))))
        pose_cache = dict(take.get("pose_cache") or {})
        if pose_cache:
            source = str(pose_cache.get("source") or "")
            joint_ids = [str(value) for value in pose_cache.get("joint_ids") or ()]
            frames = int(pose_cache.get("frame_count", 0) or 0)
            if not source or frames <= 0 or set(joint_ids) != set(joints) or len(joint_ids) != len(joints):
                raise ValueError(f"Animation {take_id} has an invalid pose-cache joint map.")
            records.append("\t".join((
                "ANIMPOSE", _encode(take_id), stable_runtime_asset_id("pose_cache", source),
                str(frames), str(len(joint_ids)), *(_encode(joint_id) for joint_id in joint_ids),
            )))
        layers = dict(take.get("layers") or {})
        soloed = {name for name, layer in layers.items() if isinstance(layer, dict) and bool(layer.get("solo"))}
        for layer_name, raw_layer in layers.items():
            layer = dict(raw_layer or {})
            if bool(layer.get("muted")) or (soloed and layer_name not in soloed):
                continue
            weight = max(0.0, min(1.0, float(layer.get("weight", 1.0) or 0.0)))
            for curve_id, raw_curve in sorted(dict(layer.get("curves") or {}).items()):
                curve = dict(raw_curve or {})
                node_id = str(curve.get("node_id") or "")
                if node_id not in joints:
                    warnings.append(f"Animation curve {curve_id} targets non-joint node {node_id}; bake the control rig to joints for runtime.")
                    continue
                keys = sorted((dict(item) for item in curve.get("keys") or () if isinstance(item, dict)), key=lambda item: float(item.get("frame", 0.0)))
                if not keys:
                    continue
                if len(keys) > 1_000_000:
                    raise ValueError(f"Animation curve {curve_id} exceeds the runtime key limit.")
                key_values: list[str] = []
                for key in keys:
                    key_values.extend((
                        _real(key.get("frame", 0.0)), _real(key.get("value", 0.0)),
                        _encode(str(key.get("interpolation") or "auto")),
                    ))
                records.append("\t".join((
                    "ANIMCURVE", _encode(str(take_id)), _encode(node_id),
                    _encode(str(curve.get("attribute") or "")), _real(weight),
                    _flag(layer.get("additive", False)), str(len(keys)), *key_values,
                )))
    return records


_RIG_BLOB_FIELDS = (
    "inverse_bind_blob", "rest_positions_blob", "influence_offsets_blob", "joint_indices_blob", "weights_blob",
)


def _rig_rows(rig_graph: dict[str, Any], key: str) -> list[dict[str, Any]]:
    values = rig_graph.get(key) or ()
    rows = values.values() if isinstance(values, dict) else values
    return [dict(item) for item in rows if isinstance(item, dict)]


def _materialize_rig_blobs(rig_graph: dict[str, Any], blobs: dict[str, bytes], destination: Path) -> None:
    # Sidecars use a manifest-relative, content-addressed name. Absolute output
    # paths made identical scene compiles produce different asset IDs and bytes.
    asset_directory = destination.parent / "RuntimeAssets"
    for skin in _rig_rows(rig_graph, "skins"):
        source_skin = next((item for item in rig_graph.get("skins", ()) if isinstance(item, dict) and str(item.get("id")) == str(skin.get("id"))), None) if not isinstance(rig_graph.get("skins"), dict) else rig_graph["skins"].get(str(skin.get("id")))
        if not isinstance(source_skin, dict):
            continue
        for field_name in _RIG_BLOB_FIELDS:
            key = str(source_skin.get(field_name) or "").removeprefix("blobs/")
            payload = blobs.get(key)
            if payload is None:
                continue
            asset_directory.mkdir(parents=True, exist_ok=True)
            target = asset_directory / f"{hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]}_{Path(key).name}"
            target.write_bytes(payload)
            logical_source = f"RuntimeAssets/{target.name}"
            blobs[logical_source] = payload
            source_skin[field_name] = logical_source


def _skin_binding_records(rig_graph: dict[str, Any], assets: list[dict[str, str]], warnings: list[str]) -> list[str]:
    asset_ids = {(item["type"], _canonical_asset_source(item["source"])): item["id"] for item in assets}
    skeleton_id = str(dict(rig_graph.get("metadata") or {}).get("runtime_skeleton_id") or "tc.skeleton.scene")
    records: list[str] = []
    for skin in _rig_rows(rig_graph, "skins"):
        joint_ids = [str(item) for item in skin.get("joint_ids") or ()]
        if not joint_ids:
            warnings.append(f"Skin {skin.get('id') or '?'} has no joints and was omitted from the runtime.")
            continue
        paths = [str(skin.get(field_name) or "") for field_name in _RIG_BLOB_FIELDS]
        if any(not value for value in paths):
            warnings.append(f"Skin {skin.get('id') or '?'} is missing one or more runtime sidecars.")
            continue
        ids = [asset_ids.get(("rig_blob", _canonical_asset_source(value)), "") for value in paths]
        if any(not value for value in ids):
            warnings.append(f"Skin {skin.get('id') or '?'} could not resolve its runtime sidecar assets.")
            continue
        records.append("\t".join((
            "SKIN", _encode(str(skin.get("id") or "")), _encode(str(skin.get("mesh_id") or "")),
            _encode(skeleton_id), _encode(str(skin.get("deformation_mode") or "linear_blend_skinning")),
            str(max(0, int(skin.get("vertex_count", 0) or 0))),
            str(max(0, int(skin.get("max_influences_per_vertex", 0) or 0))), str(len(joint_ids)),
            *(_encode(joint_id) for joint_id in joint_ids), *ids,
        )))
    return records


def build_windows_player(
    scene_path: str | Path,
    output_directory: str | Path,
    *,
    player_executable: str | Path | None = None,
    compiled_receipt: PlayerBuildReceipt | None = None,
) -> PlayerBuildReceipt:
    """Create a self-contained Windows player folder from a ``.tcscene``."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    executable = _resolve_player_executable(player_executable)
    compiled = compiled_receipt or compile_tcscene_for_runtime(scene_path, output / "Content" / "main.tcruntime")
    expected_manifest = (output / "Content" / "main.tcruntime").resolve()
    expected_scene = Path(scene_path).expanduser().resolve()
    if compiled.scene.resolve() != expected_scene:
        raise ValueError("A resumed package checkpoint belongs to a different source scene.")
    if compiled.runtime_manifest.resolve() != expected_manifest or not compiled.runtime_manifest.is_file():
        raise ValueError("A resumed package requires the compiled runtime manifest in the selected build output.")
    _collect_player_assets(compiled.runtime_manifest, output)
    asset_validation = validate_packaged_assets(compiled.runtime_manifest, output)
    target_executable = output / "TCPlayer.exe"
    shutil.copy2(executable, target_executable)
    runtime_dll = executable.with_name("tc_graph_runtime.dll")
    if not runtime_dll.is_file():
        raise FileNotFoundError(f"Native runtime DLL is missing beside the player: {runtime_dll}")
    shutil.copy2(runtime_dll, output / runtime_dll.name)
    launch_script = output / "Play.cmd"
    launch_script.write_text('@echo off\r\n"%~dp0TCPlayer.exe" --scene "%~dp0Content\\main.tcruntime"\r\n', encoding="ascii")
    validation = validate_player_package(output)
    validation["assets"] = asset_validation
    build_info = {
        "schema": "tech_connector.windows_player_build.v1",
        "target": "windows_pc",
        "controller_backend": "XInput",
        "source_scene": str(compiled.scene),
        "runtime_manifest": "Content/main.tcruntime",
        "player": "TCPlayer.exe",
        "entities": compiled.entities,
        "assets": list(compiled.assets),
        "graph_operations": compiled.graph_operations,
        "warnings": list(compiled.warnings),
        "platform_capabilities": runtime_platform_capabilities(),
        "validation": validation,
    }
    (output / "TC_PLAYER_BUILD.json").write_text(json.dumps(build_info, indent=2), encoding="utf-8")
    return PlayerBuildReceipt(
        scene=compiled.scene,
        runtime_manifest=compiled.runtime_manifest,
        player_executable=target_executable,
        output_directory=output,
        assets=compiled.assets,
        entities=compiled.entities,
        graph_operations=compiled.graph_operations,
        warnings=compiled.warnings,
        validation=validation,
    )


def _host_runtime_target(system: str | None = None) -> str:
    host = str(system or platform.system()).strip().casefold()
    if host == "windows":
        return "windows"
    if host == "linux":
        return "linux"
    if host in {"darwin", "macos"}:
        return "macos"
    return host


def build_portable_headless_player(
    scene_path: str | Path,
    output_directory: str | Path,
    *,
    target: str,
    player_executable: str | Path | None = None,
    compiled_receipt: PlayerBuildReceipt | None = None,
) -> PlayerBuildReceipt:
    """Package the shared native runtime for its Linux or macOS build host.

    This is deliberately headless until a native Vulkan/Metal window and
    renderer backend passes qualification. It still packages and executes the
    same gameplay, physics, networking, save, audio-state, and graph runtime.
    """
    normalized = str(target or "").strip().casefold().replace("-", "_")
    if normalized not in {"linux", "macos"}:
        raise ValueError("Portable native packages currently target linux or macos.")
    host = _host_runtime_target()
    if host != normalized:
        raise RuntimeError(
            f"{normalized} packages must be built on a {normalized} host; current host is {host or 'unknown'}."
        )
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    executable = _resolve_player_executable(player_executable, target=normalized)
    compiled = compiled_receipt or compile_tcscene_for_runtime(
        scene_path, output / "Content" / "main.tcruntime",
    )
    expected_manifest = (output / "Content" / "main.tcruntime").resolve()
    expected_scene = Path(scene_path).expanduser().resolve()
    if compiled.scene.resolve() != expected_scene:
        raise ValueError("A resumed package checkpoint belongs to a different source scene.")
    if compiled.runtime_manifest.resolve() != expected_manifest or not compiled.runtime_manifest.is_file():
        raise ValueError("A resumed package requires the compiled runtime manifest in the selected build output.")
    _collect_player_assets(compiled.runtime_manifest, output)
    asset_validation = validate_packaged_assets(compiled.runtime_manifest, output)
    target_executable = output / "TCPlayer"
    shutil.copy2(executable, target_executable)
    target_executable.chmod(target_executable.stat().st_mode | 0o111)
    runtime_names = (
        ("libtc_graph_runtime.so", "libtc_graph_runtime.so.1")
        if normalized == "linux" else ("libtc_graph_runtime.dylib",)
    )
    copied_runtime: list[str] = []
    for name in runtime_names:
        source = executable.with_name(name)
        if source.is_file():
            shutil.copy2(source, output / name)
            copied_runtime.append(name)
    if not copied_runtime:
        expected = " or ".join(runtime_names)
        raise FileNotFoundError(f"Native runtime library is missing beside the player: {expected}")
    launch_script = output / "Play.sh"
    launch_script.write_text(
        '#!/bin/sh\nset -eu\nHERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
        'exec "$HERE/TCPlayer" --scene "$HERE/Content/main.tcruntime" "$@"\n',
        encoding="utf-8",
    )
    launch_script.chmod(launch_script.stat().st_mode | 0o111)
    validation = validate_player_package(output)
    validation["assets"] = asset_validation
    build_info = {
        "schema": "tech_connector.portable_headless_player_build.v1",
        "target": normalized, "headless_only": True,
        "renderer": "null", "source_scene": str(compiled.scene),
        "runtime_manifest": "Content/main.tcruntime", "player": "TCPlayer",
        "runtime_libraries": copied_runtime, "entities": compiled.entities,
        "assets": list(compiled.assets), "graph_operations": compiled.graph_operations,
        "warnings": list(compiled.warnings),
        "platform_capabilities": runtime_platform_capabilities(normalized),
        "validation": validation,
    }
    (output / "TC_PLAYER_BUILD.json").write_text(
        json.dumps(build_info, indent=2) + "\n", encoding="utf-8",
    )
    return PlayerBuildReceipt(
        scene=compiled.scene, runtime_manifest=compiled.runtime_manifest,
        player_executable=target_executable, output_directory=output,
        assets=compiled.assets, entities=compiled.entities,
        graph_operations=compiled.graph_operations, warnings=compiled.warnings,
        validation=validation,
    )


_ANDROID_ABI_MACHINES = {
    "arm64-v8a": (183, "aarch64"),
    "armeabi-v7a": (40, "arm"),
    "x86": (3, "x86"),
    "x86_64": (62, "x86_64"),
}


def _android_native_artifacts(
    toolchain: Mapping[str, Any], build_directory: Path, *, abi: str, api_level: int,
) -> tuple[Path, Path]:
    native_source = Path(__file__).resolve().parents[1] / "native"
    configure = [
        str(toolchain["cmake"]), "-S", str(native_source), "-B", str(build_directory),
        "-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={toolchain['ninja']}",
        f"-DCMAKE_TOOLCHAIN_FILE={toolchain['toolchain_file']}",
        f"-DANDROID_ABI={abi}", f"-DANDROID_PLATFORM=android-{api_level}",
        "-DANDROID_STL=c++_static", "-DCMAKE_BUILD_TYPE=Release", "-DTC_GRAPH_BUILD_TESTS=OFF",
    ]
    for command, label in ((configure, "configure"), (
        [str(toolchain["cmake"]), "--build", str(build_directory), "--target", "tc_player"],
        "compile",
    )):
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
        if completed.returncode:
            diagnostic = "\n".join(part for part in (completed.stdout, completed.stderr) if part).strip()
            raise RuntimeError(f"Android NDK {label} failed:\n{diagnostic[-12000:]}")
    executable = build_directory / "tc_player"
    library = build_directory / "libtc_graph_runtime.so"
    if not executable.is_file() or not library.is_file():
        raise FileNotFoundError(
            "Android NDK build completed without tc_player and libtc_graph_runtime.so."
        )
    return executable, library


def _validate_android_elf(path: Path, *, abi: str) -> dict[str, Any]:
    header = path.read_bytes()[:64]
    if len(header) < 20 or header[:4] != b"\x7fELF":
        raise ValueError(f"Android artifact is not ELF: {path.name}")
    if header[4] != 2:
        raise ValueError(f"Android artifact is not ELF64: {path.name}")
    if header[5] not in {1, 2}:
        raise ValueError(f"Android artifact has an unsupported ELF byte order: {path.name}")
    byte_order = "little" if header[5] == 1 else "big"
    machine = int.from_bytes(header[18:20], byte_order)
    expected_machine, architecture = _ANDROID_ABI_MACHINES[abi]
    if machine != expected_machine:
        raise ValueError(
            f"Android artifact {path.name} targets ELF machine {machine}, expected {expected_machine} for {abi}."
        )
    return {
        "path": str(path), "format": "ELF64", "byte_order": byte_order,
        "machine": machine, "architecture": architecture, "size_bytes": path.stat().st_size,
    }


def build_android_headless_player(
    scene_path: str | Path,
    output_directory: str | Path,
    *,
    abi: str = "arm64-v8a",
    api_level: int = 28,
    compiled_receipt: PlayerBuildReceipt | None = None,
    toolchain: Mapping[str, Any] | None = None,
) -> PlayerBuildReceipt:
    """Build an adb-pushable Android runtime bundle without claiming APK or device parity."""
    normalized_abi = str(abi or "arm64-v8a").strip().casefold()
    if normalized_abi not in _ANDROID_ABI_MACHINES:
        raise ValueError("Android ABI must be arm64-v8a, armeabi-v7a, x86, or x86_64.")
    normalized_api = int(api_level)
    if normalized_api < 24:
        raise ValueError("Android API level 24 or newer is required.")
    resolved_toolchain = dict(toolchain or discover_android_toolchain())
    if not resolved_toolchain.get("available"):
        raise RuntimeError(
            "Android SDK/NDK toolchain is unavailable: "
            + str(resolved_toolchain.get("reason") or "CMake, Ninja, SDK, and NDK are required.")
        )

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    compiled = compiled_receipt or compile_tcscene_for_runtime(
        scene_path, output / "Content" / "main.tcruntime",
    )
    expected_manifest = (output / "Content" / "main.tcruntime").resolve()
    expected_scene = Path(scene_path).expanduser().resolve()
    if compiled.scene.resolve() != expected_scene:
        raise ValueError("A resumed package checkpoint belongs to a different source scene.")
    if compiled.runtime_manifest.resolve() != expected_manifest or not compiled.runtime_manifest.is_file():
        raise ValueError("A resumed package requires the compiled runtime manifest in the selected build output.")
    _collect_player_assets(compiled.runtime_manifest, output)
    asset_validation = validate_packaged_assets(compiled.runtime_manifest, output)

    with tempfile.TemporaryDirectory(prefix="tc_android_build_") as temporary:
        built_player, built_runtime = _android_native_artifacts(
            resolved_toolchain, Path(temporary), abi=normalized_abi, api_level=normalized_api,
        )
        target_player = output / "TCPlayer"
        target_runtime = output / "libtc_graph_runtime.so"
        shutil.copy2(built_player, target_player)
        shutil.copy2(built_runtime, target_runtime)
    target_player.chmod(target_player.stat().st_mode | 0o111)
    target_runtime.chmod(target_runtime.stat().st_mode | 0o111)
    launch_script = output / "PlayAndroid.sh"
    with launch_script.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(
            '#!/system/bin/sh\nset -eu\nHERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
            'export LD_LIBRARY_PATH="$HERE${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"\n'
            'exec "$HERE/TCPlayer" --scene "$HERE/Content/main.tcruntime" --headless "$@"\n'
        )
    launch_script.chmod(launch_script.stat().st_mode | 0o111)
    elf_validation = {
        "player": _validate_android_elf(target_player, abi=normalized_abi),
        "runtime_library": _validate_android_elf(target_runtime, abi=normalized_abi),
    }
    validation = {
        "status": "passed_build_only", "target": "android", "abi": normalized_abi,
        "api_level": normalized_api, "headless_only": True, "executed_on_device": False,
        "device_qualified": False, "apk_or_aab": False, "application_lifecycle": False,
        "elf": elf_validation, "assets": asset_validation,
    }
    build_info = {
        "schema": "tech_connector.android_headless_player_build.v1",
        "target": "android", "abi": normalized_abi, "api_level": normalized_api,
        "headless_only": True, "renderer": "null", "device_qualified": False,
        "installable_package": False, "source_scene": str(compiled.scene),
        "runtime_manifest": "Content/main.tcruntime", "player": "TCPlayer",
        "runtime_libraries": ["libtc_graph_runtime.so"],
        "sdk_root": str(resolved_toolchain.get("sdk_root") or ""),
        "ndk_version": str(resolved_toolchain.get("ndk_version") or ""),
        "entities": compiled.entities, "assets": list(compiled.assets),
        "graph_operations": compiled.graph_operations, "warnings": list(compiled.warnings),
        "validation": validation,
        "limitations": [
            "Headless native runtime bundle only; no Android application lifecycle or window.",
            "Not an APK/AAB and not signed, installed, launched, or qualified on Android hardware.",
            "Vulkan/GLES, touch, mobile audio, storage, suspend/resume, and store flows remain unqualified.",
        ],
    }
    (output / "TC_PLAYER_BUILD.json").write_text(
        json.dumps(build_info, indent=2) + "\n", encoding="utf-8",
    )
    return PlayerBuildReceipt(
        scene=compiled.scene, runtime_manifest=compiled.runtime_manifest,
        player_executable=target_player, output_directory=output,
        assets=compiled.assets, entities=compiled.entities,
        graph_operations=compiled.graph_operations, warnings=compiled.warnings,
        validation=validation,
    )


def build_web_player(
    scene_path: str | Path,
    output_directory: str | Path,
    *,
    compiled_receipt: PlayerBuildReceipt | None = None,
    toolchain: Mapping[str, Any] | None = None,
) -> PlayerBuildReceipt:
    """Build the shared runtime as a self-contained WebAssembly/WebGL 2 package."""
    resolved_toolchain = dict(toolchain or discover_emscripten_toolchain())
    if not resolved_toolchain.get("available"):
        raise RuntimeError(
            "Emscripten toolchain is unavailable: "
            + str(resolved_toolchain.get("reason") or "Python, Node, CMake, Ninja, and emsdk are required.")
        )
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    compiled = compiled_receipt or compile_tcscene_for_runtime(
        scene_path, output / "Content" / "main.tcruntime",
    )
    expected_manifest = (output / "Content" / "main.tcruntime").resolve()
    expected_scene = Path(scene_path).expanduser().resolve()
    if compiled.scene.resolve() != expected_scene:
        raise ValueError("A resumed package checkpoint belongs to a different source scene.")
    if compiled.runtime_manifest.resolve() != expected_manifest or not compiled.runtime_manifest.is_file():
        raise ValueError("A resumed package requires the compiled runtime manifest in the selected build output.")
    _collect_player_assets(compiled.runtime_manifest, output)
    asset_validation = validate_packaged_assets(compiled.runtime_manifest, output)
    native_source = Path(__file__).resolve().parents[1] / "native"
    environment = dict(os.environ)
    environment["EM_CONFIG"] = str(resolved_toolchain["em_config"])
    environment["EMSDK_QUIET"] = "1"
    search = (
        str(Path(str(resolved_toolchain["python"])).parent),
        str(Path(str(resolved_toolchain["node"])).parent),
        str(Path(str(resolved_toolchain["emcmake"])).parent),
    )
    environment["PATH"] = os.pathsep.join((*search, environment.get("PATH", "")))
    with tempfile.TemporaryDirectory(prefix="tc_web_build_") as temporary:
        build_directory = Path(temporary)
        configure = [
            str(resolved_toolchain["python"]), str(resolved_toolchain["emcmake"]),
            str(resolved_toolchain["cmake"]), "-S", str(native_source), "-B", str(build_directory),
            "-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={resolved_toolchain['ninja']}",
            "-DTC_GRAPH_BUILD_TESTS=OFF", "-DTC_RUNTIME_BUILD_PLAYER=OFF",
            f"-DTC_WEB_CONTENT_DIR={output / 'Content'}", "-DCMAKE_BUILD_TYPE=Release",
        ]
        commands = (
            (configure, "configure"),
            ([str(resolved_toolchain["cmake"]), "--build", str(build_directory), "--target", "tc_web_app"], "compile"),
        )
        for command, label in commands:
            completed = subprocess.run(
                command, capture_output=True, text=True, check=False, env=environment,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if completed.returncode:
                diagnostic = "\n".join(part for part in (completed.stdout, completed.stderr) if part).strip()
                raise RuntimeError(f"Emscripten {label} failed:\n{diagnostic[-12000:]}")
        artifacts: dict[str, dict[str, Any]] = {}
        for suffix in ("html", "js", "wasm", "data"):
            source = build_directory / f"tc_web_app.{suffix}"
            if not source.is_file():
                raise FileNotFoundError(f"Emscripten completed without tc_web_app.{suffix}.")
            target = output / source.name
            shutil.copy2(source, target)
            artifacts[suffix] = {
                "path": target.name, "size_bytes": target.stat().st_size,
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            }
    validation = {
        "status": "passed_build_only", "target": "web", "renderer": "webgl2",
        "executed_in_browser": False, "browser_qualified": False,
        "assets": asset_validation, "artifacts": artifacts,
    }
    build_info = {
        "schema": "tech_connector.web_player_build.v1",
        "target": "web", "renderer": "webgl2", "source_scene": str(compiled.scene),
        "runtime_manifest": "Content/main.tcruntime", "entry": "tc_web_app.html",
        "entities": compiled.entities, "assets": list(compiled.assets),
        "graph_operations": compiled.graph_operations, "warnings": list(compiled.warnings),
        "emscripten_version": str(resolved_toolchain.get("version") or ""),
        "validation": validation,
        "limitations": [
            "Browser execution, WebGL 2, and pointer input require a separate qualification run.",
            "Web audio, persistent browser storage, hardware graphics, and the browser matrix remain unqualified.",
        ],
    }
    (output / "TC_PLAYER_BUILD.json").write_text(
        json.dumps(build_info, indent=2) + "\n", encoding="utf-8",
    )
    return PlayerBuildReceipt(
        scene=compiled.scene, runtime_manifest=compiled.runtime_manifest,
        player_executable=output / "tc_web_app.html", output_directory=output,
        assets=compiled.assets, entities=compiled.entities,
        graph_operations=compiled.graph_operations, warnings=compiled.warnings,
        validation=validation,
    )


def runtime_platform_capabilities(platform_name: str | None = None) -> dict[str, Any]:
    """Report shipped runtime support without implying unimplemented renderer backends."""
    current = _host_runtime_target(platform_name)
    windows_native = current == "windows"
    linux_native = current == "linux"
    macos_native = current == "macos"
    android_toolchain = discover_android_toolchain()
    android_builder = bool(android_toolchain.get("available"))
    web_toolchain = discover_emscripten_toolchain()
    web_builder = bool(web_toolchain.get("available"))
    return {
        "schema": "tech_connector.runtime_platform_capabilities.v1",
        "build_host": current,
        "targets": {
            "windows": {
                "package_builder": windows_native,
                "windowed_player": windows_native,
                "headless_player": windows_native,
                "renderer": "Direct3D 11" if windows_native else "none",
                "requirements": [] if windows_native else [
                    "Windows build host with the native Direct3D player toolchain",
                ],
            },
            "xbox_series_xs": {
                "package_builder": False,
                "windowed_player": False,
                "headless_player": False,
                "renderer": "none",
                "requirements": [
                    "GDKX project and Xbox-compatible platform services",
                    "Xbox D3D12 renderer and shader pipeline",
                    "console input, audio, storage, lifecycle, and packaging adapters",
                    "Xbox development hardware and acceptance runs",
                ],
            },
            "ps5": {
                "package_builder": False,
                "windowed_player": False,
                "headless_player": False,
                "renderer": "none",
                "requirements": [
                    "PlayStation partner SDK and project",
                    "PS5 graphics and shader backend",
                    "console input, audio, storage, lifecycle, and packaging adapters",
                    "PS5 development hardware and acceptance runs",
                ],
            },
            "linux": {
                "package_builder": linux_native,
                "windowed_player": False,
                "headless_player": linux_native,
                "renderer": "Null (headless)" if linux_native else "none",
                "requirements": [
                    "Linux native toolchain and dependency bundle",
                    "Vulkan renderer and shader pipeline",
                    "Linux input, audio, windowing, packaging, and hardware qualification",
                ],
            },
            "macos": {
                "package_builder": macos_native,
                "windowed_player": False,
                "headless_player": macos_native,
                "renderer": "Null (headless)" if macos_native else "none",
                "requirements": [
                    "macOS native toolchain and notarization pipeline",
                    "Metal renderer and shader pipeline",
                    "macOS input, audio, windowing, packaging, and hardware qualification",
                ],
            },
            "android": {
                "package_builder": android_builder, "windowed_player": android_builder,
                "headless_player": android_builder,
                "renderer": "OpenGL ES 3" if android_builder else "none",
                "requirements": [
                    *([] if android_builder else ["Android SDK/NDK with CMake and Ninja"]),
                    "production signing, real-device, and store qualification",
                ],
                "build_only": android_builder,
                "device_qualified": False,
                "toolchain": {
                    "sdk_root": str(android_toolchain.get("sdk_root") or ""),
                    "ndk_version": str(android_toolchain.get("ndk_version") or ""),
                },
            },
            "ios": {
                "package_builder": False, "windowed_player": False,
                "headless_player": False, "renderer": "none",
                "requirements": [
                    "Xcode/iOS package builder and application lifecycle",
                    "Metal renderer and mobile shader pipeline",
                    "touch, audio, storage, signing, device, and App Store qualification",
                ],
            },
            "web": {
                "package_builder": web_builder, "windowed_player": web_builder,
                "headless_player": False, "renderer": "WebGL 2" if web_builder else "none",
                "requirements": [
                    *([] if web_builder else ["Emscripten WebAssembly compiler and browser package builder"]),
                    "web audio qualification",
                    "persistent browser storage qualification",
                    "hardware graphics qualification",
                    "browser-matrix qualification",
                ],
                "build_only": web_builder,
                "toolchain": {
                    "emsdk_root": str(web_toolchain.get("emsdk_root") or ""),
                    "version": str(web_toolchain.get("version") or ""),
                },
            },
            "openxr": {
                "package_builder": False, "windowed_player": False,
                "headless_player": False, "renderer": "none",
                "requirements": [
                    "OpenXR runtime integration and stereo renderer",
                    "tracked pose, controller, haptics, composition, and real-headset qualification",
                ],
            },
            "handheld_ar": {
                "package_builder": False, "windowed_player": False,
                "headless_player": False, "renderer": "none",
                "requirements": [
                    "ARKit/ARCore session, camera, tracking, anchors, and composition adapters",
                    "real iOS and Android AR-device qualification",
                ],
            },
        },
        "limitations": [
            "Packaged graphical builds currently target Windows and Direct3D 11 only.",
            "Xbox Series X|S and PS5 console packages are not implemented or qualified.",
            "Linux and macOS provide native headless packages on their matching build hosts; graphical packages remain unqualified.",
            "Android can cross-compile an ARM64 headless bundle when the SDK/NDK is installed, but it is not an APK/AAB or device-qualified graphical build.",
            "WebAssembly/WebGL 2 packages are buildable when Emscripten is installed; broad browser and hardware qualification remains incomplete.",
            "iOS, XR, and AR package builders are not implemented or qualified.",
        ],
    }


def build_player_for_target(
    scene_path: str | Path,
    output_directory: str | Path,
    *,
    target: str,
    player_executable: str | Path | None = None,
    compiled_receipt: PlayerBuildReceipt | None = None,
) -> PlayerBuildReceipt:
    """Build an explicitly selected platform, never relabeling a Windows binary as console-ready."""
    normalized = target.strip().casefold().replace("-", "_")
    if normalized in {"windows_pc", "pc"}:
        normalized = "windows"
    if normalized == "windows" and _host_runtime_target() == "windows":
        return build_windows_player(
            scene_path, output_directory, player_executable=player_executable,
            compiled_receipt=compiled_receipt,
        )
    if normalized in {"linux", "macos"} and _host_runtime_target() == normalized:
        return build_portable_headless_player(
            scene_path, output_directory, target=normalized,
            player_executable=player_executable, compiled_receipt=compiled_receipt,
        )
    if normalized == "android" and discover_android_toolchain().get("available"):
        if player_executable is not None:
            raise ValueError("Android cross-builds use the selected NDK toolchain, not player_executable.")
        return build_android_headless_player(
            scene_path, output_directory, compiled_receipt=compiled_receipt,
        )
    if normalized == "web" and discover_emscripten_toolchain().get("available"):
        if player_executable is not None:
            raise ValueError("Web builds use the selected Emscripten toolchain, not player_executable.")
        return build_web_player(
            scene_path, output_directory, compiled_receipt=compiled_receipt,
        )
    capabilities = runtime_platform_capabilities()["targets"]
    if normalized in capabilities:
        missing = "; ".join(capabilities[normalized]["requirements"])
        raise NotImplementedError(f"{normalized} packaging is unavailable: {missing}")
    raise ValueError(
        f"Unknown player target {target!r}; choose one of: " +
        ", ".join(sorted(capabilities)) + "."
    )


def validate_player_package(output_directory: str | Path, *, frames: int = 2, timeout: float = 30.0) -> dict[str, Any]:
    """Run the packaged executable headlessly and reject loader or graph failures."""
    output = Path(output_directory).expanduser().resolve()
    executable = output / ("TCPlayer.exe" if (output / "TCPlayer.exe").is_file() else "TCPlayer")
    manifest = output / "Content" / "main.tcruntime"
    profile = output / "Content" / "build-validation-profile.jsonl"
    if not executable.is_file() or not manifest.is_file():
        raise FileNotFoundError("Player package validation requires TCPlayer/TCPlayer.exe and Content/main.tcruntime.")
    profile.unlink(missing_ok=True)
    completed = subprocess.run(
        [str(executable), "--scene", str(manifest), "--headless", "--frames", str(max(1, int(frames))), "--trace-graph", "--log", str(profile)],
        cwd=output,
        capture_output=True,
        text=True,
        timeout=max(1.0, float(timeout)),
        check=False,
    )
    diagnostic = "\n".join(part for part in (completed.stdout, completed.stderr) if part).strip()
    profile_lines = profile.read_text(encoding="utf-8").splitlines() if profile.is_file() else []
    graph_errors = [line for line in diagnostic.splitlines() + profile_lines if "error:" in line.casefold()]
    if completed.returncode != 0 or "TC_PLAYER_OK" not in completed.stdout or graph_errors:
        detail = "\n".join(graph_errors or diagnostic.splitlines()[-20:])
        raise RuntimeError(f"Packaged player validation failed (exit {completed.returncode}).\n{detail}")
    summary = summarize_player_profile(profile)
    frame_profiles = summary["frame_profiles"]
    if len(frame_profiles) < max(1, int(frames)):
        raise RuntimeError("Packaged player validation did not produce the expected frame profiles.")
    return {
        "status": "passed",
        "frames": len(frame_profiles),
        "exit_code": completed.returncode,
        "profile": "Content/build-validation-profile.jsonl",
        "profile_summary": {key: value for key, value in summary.items() if key != "frame_profiles"},
    }


def validate_windowed_player(
    output_directory: str | Path, *, frames: int = 30, timeout: float = 60.0,
    scripted_input: bool = False, scripted_ragdoll: bool = False,
) -> dict[str, Any]:
    """Require a rendered D3D11 frame from the packaged Windows player."""
    output = Path(output_directory).expanduser().resolve()
    executable = output / "TCPlayer.exe"
    manifest = output / "Content" / "main.tcruntime"
    profile = output / "Content" / "windowed-validation-profile.jsonl"
    screenshot = output / "Content" / "windowed-validation.bmp"
    debug_snapshot = output / "Content" / "windowed-debug-snapshot.json"
    if not executable.is_file() or not manifest.is_file():
        raise FileNotFoundError("Windowed validation requires TCPlayer.exe and Content/main.tcruntime.")
    if os.name != "nt":
        raise RuntimeError("Windowed D3D11 validation requires a Windows host.")
    frame_count = max(3, int(frames))
    warmup_frames = 15
    total_frames = frame_count + warmup_frames
    profile.unlink(missing_ok=True)
    screenshot.unlink(missing_ok=True)
    debug_snapshot.unlink(missing_ok=True)
    arguments = [
        str(executable), "--scene", str(manifest), "--renderer", "d3d11", "--require-renderer",
        "--frames", str(total_frames), "--log", str(profile), "--screenshot", str(screenshot),
        "--screenshot-frame", str(warmup_frames + (max(2, frame_count // 3) if scripted_ragdoll else 2)),
        "--debug-snapshot", str(debug_snapshot),
    ]
    if scripted_input:
        arguments.append("--scripted-input")
    if scripted_ragdoll:
        arguments.append("--scripted-ragdoll")
    completed = subprocess.run(
        arguments,
        cwd=output, capture_output=True, text=True, timeout=max(1.0, float(timeout)), check=False,
    )
    if completed.returncode != 0:
        diagnostic = "\n".join(part for part in (completed.stdout, completed.stderr) if part).strip()
        raise RuntimeError(f"Windowed D3D11 validation failed (exit {completed.returncode}).\n{diagnostic[-2000:]}")
    summary = summarize_player_profile(profile, warmup_frames=warmup_frames)
    rows = summary["frame_profiles"]
    if len(rows) < frame_count or summary["diagnostics"]:
        raise RuntimeError("Windowed player did not produce clean profiles for every requested frame.")
    if not all("gpu_ms" in row and int(row.get("render_width", 0)) > 0 and int(row.get("render_height", 0)) > 0 for row in rows):
        raise RuntimeError("Windowed player did not report an active GPU renderer on every frame.")
    if not screenshot.is_file() or screenshot.stat().st_size <= 54:
        raise RuntimeError("Windowed player did not capture a valid rendered BMP frame.")
    with screenshot.open("rb") as stream:
        if stream.read(2) != b"BM":
            raise RuntimeError("Windowed player did not capture a valid rendered BMP frame.")
    return {
        "status": "passed", "renderer": "d3d11", "frames": len(rows),
        "warmup_frames": warmup_frames,
        "scripted_input": bool(scripted_input),
        "scripted_ragdoll": bool(scripted_ragdoll),
        "ui_activations": [line for line in completed.stdout.splitlines() if line.startswith("TC_UI_ACTIVATED ")],
        "input_bindings_used": [line for line in completed.stdout.splitlines() if line.startswith("TC_INPUT_BINDING_USED ")],
        "ragdoll_events": [line.removeprefix("TC_RAGDOLL_EVENT ") for line in completed.stdout.splitlines()
                            if line.startswith("TC_RAGDOLL_EVENT ")],
        "debug_snapshot_written": "TC_DEBUG_SNAPSHOT_OK" in completed.stdout and debug_snapshot.is_file(),
        "debug_snapshot": "Content/windowed-debug-snapshot.json",
        "skinned_draws_min": min(
            int(row.get("gpu_skinned_draws", 0)) + int(row.get("cpu_skinned_draws", 0))
            for row in rows
        ),
        "profile": "Content/windowed-validation-profile.jsonl",
        "screenshot": "Content/windowed-validation.bmp",
        "profile_summary": {key: value for key, value in summary.items() if key != "frame_profiles"},
    }


def summarize_player_profile(profile_path: str | Path, *, warmup_frames: int = 0) -> dict[str, Any]:
    """Parse mixed JSON frame profiles and graph diagnostics into useful timing evidence."""
    path = Path(profile_path)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    frame_profiles: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    graph_trace: list[str] = []
    for line in lines:
        if not line.startswith("{"):
            stripped = line.strip()
            if stripped.startswith("OK "):
                graph_trace.append(stripped)
            elif stripped:
                diagnostics.append(stripped)
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            diagnostics.append(f"Malformed profile row: {line[:240]}")
            continue
        if isinstance(row, dict) and row.get("type") == "frame":
            frame_profiles.append(row)
    discarded_warmup_frames = min(max(0, int(warmup_frames)), len(frame_profiles))
    if discarded_warmup_frames:
        frame_profiles = frame_profiles[discarded_warmup_frames:]
    def timing(name: str) -> dict[str, float]:
        values = sorted(float(row.get(name, 0.0) or 0.0) for row in frame_profiles)
        if not values:
            return {"average_ms": 0.0, "p95_ms": 0.0, "maximum_ms": 0.0}
        p95_index = min(len(values) - 1, max(0, int((len(values) * 0.95) + 0.999999) - 1))
        return {
            "average_ms": sum(values) / len(values),
            "p95_ms": values[p95_index],
            "maximum_ms": values[-1],
        }
    return {
        "frames": len(frame_profiles),
        "warmup_frames": discarded_warmup_frames,
        "frame": timing("frame_ms"),
        "graph": timing("graph_ms"),
        "physics": timing("physics_ms"),
        "gpu": timing("gpu_ms"),
        "diagnostics": diagnostics,
        "graph_trace": graph_trace,
        "frame_profiles": frame_profiles,
    }


def validate_packaged_assets(manifest_path: str | Path, output_directory: str | Path) -> dict[str, Any]:
    """Verify every copied content asset against the compiler's content hash."""
    manifest = Path(manifest_path)
    output = Path(output_directory).resolve()
    asset_root = (output / "Content" / "Assets").resolve()
    verified: list[str] = []
    seen_ids: set[str] = set()
    total_bytes = 0
    for line in manifest.read_text(encoding="utf-8").splitlines():
        row = line.split("\t")
        if row[0] != "ASSET":
            continue
        if len(row) != 5 or any(not value for value in row[1:]):
            raise RuntimeError("Packaged asset has an incomplete ASSET receipt.")
        if row[1] in seen_ids:
            raise RuntimeError(f"Packaged asset has a duplicate id: {row[1]}")
        seen_ids.add(row[1])
        source = _decode(row[3]).replace("\\", "/")
        if source.startswith("builtin:"):
            continue
        if source.startswith("Assets/"):
            target = (manifest.parent / Path(source)).resolve()
        elif source.startswith("Content/Assets/"):
            # Accept receipts from packages created before paths became manifest-relative.
            target = (output / Path(source)).resolve()
        else:
            raise RuntimeError(f"Packaged asset has an unsupported source path: {source}")
        try:
            target.relative_to(output)
            target.relative_to(asset_root)
        except ValueError as exc:
            raise RuntimeError(f"Packaged asset escapes the content asset directory: {source}") from exc
        if not target.is_file():
            raise FileNotFoundError(f"Packaged asset is missing: {source}")
        actual_hash = _source_hash(str(target), {})
        if actual_hash != row[4]:
            raise RuntimeError(f"Packaged asset hash mismatch: {row[1]}")
        verified.append(row[1])
        total_bytes += target.stat().st_size
    return {"status": "passed", "verified_assets": verified, "verified_count": len(verified), "verified_bytes": total_bytes}


def launch_play_in_editor(
    scene_path: str | Path,
    *,
    player_executable: str | Path | None = None,
    working_directory: str | Path | None = None,
) -> PlayInEditorSession:
    """Launch PIE through the standalone player executable, never an editor-only loop."""

    executable = _resolve_player_executable(player_executable)
    workspace = Path(working_directory).expanduser().resolve() if working_directory else Path(scene_path).resolve().parent / ".tech_connector" / "pie"
    workspace.mkdir(parents=True, exist_ok=True)
    receipt = compile_tcscene_for_runtime(scene_path, workspace / "current.tcruntime")
    profile_log = workspace / "runtime-profile.jsonl"
    profile_log.unlink(missing_ok=True)
    process = subprocess.Popen(
        [str(executable), "--scene", str(receipt.runtime_manifest), "--pie", "--log", str(profile_log)],
        cwd=executable.parent,
        text=True,
    )
    return PlayInEditorSession(process=process, receipt=receipt, profile_log=profile_log)


def _runtime_entities(rig_graph: dict[str, Any], runtime: dict[str, Any]) -> list[dict[str, Any]]:
    explicit = [
        runtime_row for item in runtime.get("entities") or ()
        if isinstance(item, dict) and (runtime_row := runtime_entity_copy(item)) is not None
    ]
    if explicit:
        return explicit
    entities: list[dict[str, Any]] = []
    for node_id, node in dict(rig_graph.get("nodes") or {}).items():
        node = dict(node or {})
        node_policy = dict(node.get("participation") or {})
        if not bool(node_policy.get("play", False)):
            # A DCC rig graph is authoring data, not an implicit runtime asset.
            # TC assets materialize explicit runtime entities when placed.
            continue
        node_type = str(node.get("node_type") or node.get("contract_node_type") or "")
        if "mesh" not in node_type and "transform" not in node_type:
            continue
        transform = dict(node.get("transform") or node.get("local_transform") or {})
        entities.append({
            "name": str(node.get("name") or node_id),
            "transform": transform,
            "render": {"mesh": str(node.get("mesh_asset") or "builtin:cube")},
            "collider": {"half_extents": [0.5, 0.5, 0.5]},
        })
    # An empty runtime world remains empty. Never replace connected DCC
    # references with a synthetic playable cube.
    names = {str(item.get("name") or "") for item in entities}
    if "RuntimeCamera" not in names:
        entities.append({"name": "RuntimeCamera", "transform": {"position": [0.0, 4.0, -14.0]}, "camera": {"active": True}})
    if "Sun" not in names:
        entities.append({"name": "Sun", "light": {"direction": [-0.4, -1.0, -0.25], "intensity": 4.0, "casts_shadow": True}})
    return entities


def _runtime_assets(
    entities: list[dict[str, Any]],
    runtime: dict[str, Any],
    blobs: dict[str, bytes],
    graphs: list[tuple[str, dict[str, Any]]],
    rig_graph: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    rows: dict[str, dict[str, str]] = {}
    declared = [dict(item) for item in runtime.get("assets") or () if isinstance(item, dict)]
    for item in declared:
        asset_type = str(item.get("type") or "data")
        source = str(item.get("source") or "")
        asset_id = str(item.get("id") or stable_runtime_asset_id(asset_type, source))
        rows[asset_id] = {
            "id": asset_id, "type": asset_type, "source": source,
            "content_hash": str(item.get("content_hash") or _source_hash(source, blobs)),
        }
    for entity in entities:
        render = dict(entity.get("render") or {})
        for key, asset_type, default in (("mesh", "mesh", "builtin:cube"), ("material", "material", "builtin:default_pbr")):
            source = str(render.get(key) or default)
            asset_id = stable_runtime_asset_id(asset_type, source)
            rows.setdefault(asset_id, {"id": asset_id, "type": asset_type, "source": source, "content_hash": _source_hash(source, blobs)})
        for key in ("base_color_texture", "normal_texture", "roughness_texture", "metallic_texture", "emission_texture"):
            source = str(render.get(key) or "")
            if source:
                asset_id = stable_runtime_asset_id("texture", source)
                rows.setdefault(asset_id, {"id": asset_id, "type": "texture", "source": source, "content_hash": _source_hash(source, blobs)})
        collider_source = str(dict(entity.get("collider") or {}).get("collision_asset") or "")
        if collider_source:
            asset_id = stable_runtime_asset_id("collision", collider_source)
            rows.setdefault(asset_id, {
                "id": asset_id, "type": "collision", "source": collider_source,
                "content_hash": _source_hash(collider_source, blobs),
            })
        probe_source = str(dict(entity.get("reflection_probe") or {}).get("environment_texture") or "")
        if probe_source:
            asset_id = stable_runtime_asset_id("texture", probe_source)
            rows.setdefault(asset_id, {"id": asset_id, "type": "texture", "source": probe_source, "content_hash": _source_hash(probe_source, blobs)})
    environment_source = str(dict(runtime.get("rendering") or {}).get("environment_texture") or "")
    if environment_source:
        asset_id = stable_runtime_asset_id("texture", environment_source)
        rows.setdefault(asset_id, {"id": asset_id, "type": "texture", "source": environment_source, "content_hash": _source_hash(environment_source, blobs)})
    for _, instruction in graphs:
        if str(instruction.get("operation") or "") != "audio.play":
            continue
        raw = instruction.get("arguments")
        source = str(raw[0]) if isinstance(raw, list) and raw else str(dict(dict(instruction.get("inputs") or {}).get("asset") or {}).get("literal") or "")
        if source:
            asset_id = stable_runtime_asset_id("audio", source)
            rows.setdefault(asset_id, {"id": asset_id, "type": "audio", "source": source, "content_hash": _source_hash(source, blobs)})
    for skin in _rig_rows(dict(rig_graph or {}), "skins"):
        for field_name in _RIG_BLOB_FIELDS:
            source = str(skin.get(field_name) or "")
            if not source:
                continue
            asset_id = stable_runtime_asset_id("rig_blob", source)
            rows.setdefault(asset_id, {"id": asset_id, "type": "rig_blob", "source": source, "content_hash": _source_hash(source, blobs)})
    raw_animation = dict(rig_graph or {}).get("animation") or ()
    animation_rows = raw_animation.values() if isinstance(raw_animation, dict) else raw_animation
    for take in animation_rows:
        if not isinstance(take, dict):
            continue
        source = str(dict(take.get("pose_cache") or {}).get("source") or "")
        if source:
            asset_id = stable_runtime_asset_id("pose_cache", source)
            rows.setdefault(asset_id, {"id": asset_id, "type": "pose_cache", "source": source,
                                       "content_hash": _source_hash(source, blobs)})
    return [rows[key] for key in sorted(rows)]


def _runtime_graphs(metadata: dict[str, Any], runtime: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    result: list[tuple[str, dict[str, Any]]] = []
    for phase_key, phase in (("begin_play", "begin"), ("tick", "tick")):
        for instruction in runtime.get(phase_key) or ():
            if isinstance(instruction, dict):
                result.append((phase, dict(instruction)))
    stored_programs = metadata.get("engine_graph_programs") or ()
    program_values = stored_programs.values() if isinstance(stored_programs, dict) else stored_programs
    for stored_program in program_values:
        if not isinstance(stored_program, dict):
            continue
        program = stored_program.get("program", stored_program)
        if not isinstance(program, dict):
            continue
        phase = "begin" if str(program.get("entry_event") or "").casefold() == "on begin play" else "tick"
        nodes = {str(item.get("node_id") or ""): item for item in program.get("nodes") or () if isinstance(item, dict)}
        for node_id in program.get("flow") or nodes:
            if str(node_id) in nodes:
                result.append((phase, dict(nodes[str(node_id)])))
    return result


def _physics_joint_records(
    runtime: dict[str, Any], entity_names: set[str], warnings: list[str],
) -> list[str]:
    """Compile body constraints separately from skeletal rig joints."""

    records: list[str] = []
    supported = {"fixed", "ball", "hinge", "slider", "distance", "spring", "cone_twist", "six_dof"}
    seen: set[str] = set()
    for index, source in enumerate(runtime.get("physics_joints") or ()):
        if not isinstance(source, dict):
            warnings.append(f"Physics joint {index + 1} is not an object and was skipped.")
            continue
        joint = dict(source)
        joint_id = str(joint.get("id") or f"physics_joint_{index + 1}")
        kind = str(joint.get("type") or "fixed").casefold().replace("-", "_")
        first = str(joint.get("first") or joint.get("body_a") or "")
        second = str(joint.get("second") or joint.get("body_b") or "")
        if joint_id in seen:
            warnings.append(f"Duplicate physics joint id '{joint_id}' was skipped.")
            continue
        if kind not in supported:
            warnings.append(f"Physics joint '{joint_id}' has unsupported type '{kind}' and was skipped.")
            continue
        if not first or not second or first == second or first not in entity_names or second not in entity_names:
            warnings.append(f"Physics joint '{joint_id}' must connect two different runtime entities and was skipped.")
            continue
        seen.add(joint_id)
        first_anchor = _vector(joint.get("first_anchor") or joint.get("anchor_a"), 3, (0.0, 0.0, 0.0))
        second_anchor = _vector(joint.get("second_anchor") or joint.get("anchor_b"), 3, (0.0, 0.0, 0.0))
        axis = _vector(joint.get("axis"), 3, (1.0, 0.0, 0.0))
        records.append("\t".join((
            "PHYSICSJOINT", _encode(joint_id), kind, _encode(first), _encode(second),
            *map(_real, first_anchor + second_anchor + axis),
            _real(joint.get("minimum_limit", joint.get("min_limit", 0.0))),
            _real(joint.get("maximum_limit", joint.get("max_limit", 0.0))),
            _number(joint.get("stiffness", 1.0)), _number(joint.get("damping", 0.1)),
            _real(joint.get("motor_target_velocity", 0.0)), _real(joint.get("motor_maximum_force", 0.0)),
            _real(joint.get("break_force", 0.0)), _real(joint.get("break_torque", 0.0)),
            _flag(joint.get("limits_enabled", False)), _flag(joint.get("motor_enabled", False)),
            _flag(joint.get("collision_enabled", False)), _flag(joint.get("enabled", True)),
        )))
        if kind == "six_dof":
            records.append("\t".join((
                "JOINT6DOF", _encode(joint_id),
                *map(_real, _vector(joint.get("linear_lower_limit"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("linear_upper_limit"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_lower_limit"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_upper_limit"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("linear_spring_stiffness"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("linear_spring_damping"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_spring_stiffness"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_spring_damping"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("linear_drive_velocity"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_drive_velocity"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("linear_drive_maximum_force"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_drive_maximum_force"), 3, (0.0, 0.0, 0.0))),
            )))
    return records


def _world_streaming_records(runtime: dict[str, Any], entity_names: set[str]) -> list[str]:
    source = runtime.get("world_streaming")
    if not source:
        return []
    if not isinstance(source, dict):
        raise ValueError("world_streaming must be an object.")
    budgets = source.get("budgets") or {}
    if not isinstance(budgets, dict):
        raise ValueError("world_streaming.budgets must be an object.")
    maximum_cells = max(1, int(budgets.get("maximum_loaded_cells", 256)))
    memory_mb = max(1.0, float(budgets.get("memory_mb", 2048.0)))
    maximum_requests = max(1, int(budgets.get("maximum_requests", 16)))
    hysteresis = max(0, int(budgets.get("unload_hysteresis_frames", 8)))
    preload = max(0.0, float(budgets.get("preload_seconds", 0.35)))
    loading_range = max(0.0, float(budgets.get("loading_range", 100.0)))
    records = ["\t".join((
        "STREAMSETTINGS", str(maximum_cells), _number(memory_mb), str(maximum_requests),
        str(hysteresis), _number(preload), _number(loading_range),
    ))]
    data_layer_ids: set[str] = set()
    for raw in source.get("data_layers") or ():
        if not isinstance(raw, dict):
            raise ValueError("world_streaming data_layers must be objects.")
        layer_id = str(raw.get("id") or "").strip()
        state = str(raw.get("state") or "activated").strip().lower()
        if not layer_id or layer_id in data_layer_ids:
            raise ValueError(f"Duplicate or empty world-streaming data layer: {layer_id!r}")
        if state not in {"unloaded", "loaded", "activated"}:
            raise ValueError(f"Invalid world-streaming data-layer state: {state!r}")
        data_layer_ids.add(layer_id)
        records.append("\t".join(("STREAMDATALAYER", _encode(layer_id), state)))
    source_entities: set[str] = set()
    for raw in source.get("sources") or ():
        if not isinstance(raw, dict):
            raise ValueError("world_streaming sources must be objects.")
        entity = str(raw.get("entity") or "").strip()
        if entity not in entity_names:
            raise ValueError(f"World-streaming source references unknown entity: {entity!r}")
        if entity in source_entities:
            raise ValueError(f"Duplicate world-streaming source: {entity!r}")
        source_entities.add(entity)
        source_range = max(0.0, float(raw.get("loading_range", loading_range)))
        priority = int(raw.get("priority", 0))
        records.append("\t".join((
            "STREAMSOURCE", _encode(entity), _number(source_range), str(priority),
        )))
    cell_ids: set[str] = set()
    assigned: set[str] = set()
    for raw in source.get("cells") or ():
        if not isinstance(raw, dict):
            raise ValueError("world_streaming cells must be objects.")
        cell_id = str(raw.get("id") or "").strip()
        if not cell_id or cell_id in cell_ids:
            raise ValueError(f"Duplicate or empty world-streaming cell: {cell_id!r}")
        cell_ids.add(cell_id)
        bounds = list(raw.get("bounds") or ())
        if len(bounds) != 4 or not all(math.isfinite(float(value)) for value in bounds):
            raise ValueError(f"World-streaming cell {cell_id!r} needs four finite XZ bounds.")
        members = [str(value).strip() for value in raw.get("entities") or ()]
        missing = sorted(set(members) - entity_names)
        if missing:
            raise ValueError(f"World-streaming cell {cell_id!r} references unknown entity: {missing[0]!r}")
        overlap = sorted(set(members) & assigned)
        if overlap:
            raise ValueError(f"Runtime entity belongs to multiple world-streaming cells: {overlap[0]!r}")
        assigned.update(members)
        records.append("\t".join((
            "STREAMCELL", _encode(cell_id), *(_number(float(value)) for value in bounds),
            _number(max(0.001, float(raw.get("memory_mb", max(1.0, len(members) * 4.0))))),
            *(_encode(member) for member in members),
        )))
        cell_layers = [str(value).strip() for value in raw.get("data_layers") or ()]
        unknown_layers = sorted(set(cell_layers) - data_layer_ids)
        if unknown_layers:
            raise ValueError(f"World-streaming cell {cell_id!r} references unknown data layer: {unknown_layers[0]!r}")
        if len(set(cell_layers)) != len(cell_layers):
            raise ValueError(f"World-streaming cell {cell_id!r} repeats a data layer.")
        if cell_layers:
            records.append("\t".join((
                "STREAMCELLLAYER", _encode(cell_id), *(_encode(layer) for layer in cell_layers),
            )))
        hlod_entity = str(raw.get("hlod_entity") or "").strip()
        if hlod_entity:
            if hlod_entity not in entity_names:
                raise ValueError(f"World-streaming cell {cell_id!r} references unknown HLOD entity: {hlod_entity!r}")
            if hlod_entity in assigned:
                raise ValueError(f"HLOD entity has conflicting world-streaming membership: {hlod_entity!r}")
            assigned.add(hlod_entity)
            records.append("\t".join(("STREAMHLOD", _encode(cell_id), _encode(hlod_entity))))
    return records


def _behavior_tree_records(runtime: dict[str, Any], entities: list[dict[str, Any]]) -> list[str]:
    raw_trees = list(runtime.get("behavior_trees") or ())
    if len(raw_trees) > 128:
        raise ValueError("Runtime supports at most 128 behavior trees.")
    entity_names = {str(item.get("name") or item.get("id") or "Entity") for item in entities}
    records: list[str] = []
    tree_ids: set[str] = set()
    allowed_kinds = {"selector", "sequence", "utility_selector", "action"}
    allowed_comparisons = {"equal", "not_equal", "greater", "greater_equal", "less", "less_equal"}
    for raw_tree in raw_trees:
        if not isinstance(raw_tree, Mapping):
            raise ValueError("Runtime behavior trees must be objects.")
        tree = dict(raw_tree)
        tree_id = str(tree.get("id") or "").strip()
        actor = str(tree.get("actor") or "").strip()
        root = str(tree.get("root") or "root").strip()
        if not tree_id or tree_id in tree_ids:
            raise ValueError(f"Duplicate or empty runtime behavior tree ID: {tree_id!r}")
        if actor not in entity_names:
            raise ValueError(f"Runtime behavior tree references unknown actor: {actor!r}")
        tree_ids.add(tree_id)
        raw_nodes = list(tree.get("nodes") or ())
        if not raw_nodes or len(raw_nodes) > 256:
            raise ValueError(f"Runtime behavior tree {tree_id!r} needs 1 to 256 nodes.")
        nodes: dict[str, dict[str, Any]] = {}
        for raw_node in raw_nodes:
            if not isinstance(raw_node, Mapping):
                raise ValueError(f"Runtime behavior tree {tree_id!r} nodes must be objects.")
            node = dict(raw_node)
            node_id = str(node.get("id") or "").strip()
            kind = str(node.get("kind") or "action").strip().casefold()
            if not node_id or node_id in nodes:
                raise ValueError(f"Runtime behavior tree {tree_id!r} has duplicate or empty node IDs.")
            if kind not in allowed_kinds:
                raise ValueError(f"Runtime behavior node {node_id!r} has unsupported kind {kind!r}.")
            nodes[node_id] = node | {"kind": kind}
        if root not in nodes:
            raise ValueError(f"Runtime behavior tree {tree_id!r} root is missing: {root!r}")
        records.append("\t".join(("BEHAVIORTREE", _encode(tree_id), _encode(actor), _encode(root))))
        for node_id in sorted(nodes, key=str.casefold):
            node = nodes[node_id]
            children = [str(value).strip() for value in node.get("children") or ()]
            missing = [child for child in children if child not in nodes]
            if missing:
                raise ValueError(f"Runtime behavior node {node_id!r} references missing child {missing[0]!r}.")
            action = float(node.get("action", 0.0))
            utility = float(node.get("utility", 0.0))
            if not math.isfinite(action) or not math.isfinite(utility):
                raise ValueError(f"Runtime behavior node {node_id!r} action and utility must be finite.")
            records.append("\t".join((
                "BEHAVIORNODE", _encode(tree_id), _encode(node_id), node["kind"],
                _number(action), _number(utility), *(_encode(child) for child in children),
            )))
            for raw_condition in node.get("conditions") or ():
                if not isinstance(raw_condition, Mapping):
                    raise ValueError(f"Runtime behavior node {node_id!r} conditions must be objects.")
                condition = dict(raw_condition)
                variable = str(condition.get("variable") or "").strip()
                comparison = str(condition.get("comparison") or "equal").strip().casefold()
                value = float(condition.get("value", 0.0))
                if not variable or comparison not in allowed_comparisons or not math.isfinite(value):
                    raise ValueError(f"Runtime behavior node {node_id!r} has an invalid condition.")
                records.append("\t".join((
                    "BEHAVIORCOND", _encode(tree_id), _encode(node_id), _encode(variable),
                    comparison, _number(value),
                )))
    return records


def _environment_query_records(runtime: dict[str, Any], entities: list[dict[str, Any]]) -> list[str]:
    raw_queries = list(runtime.get("environment_queries") or ())
    if len(raw_queries) > 128:
        raise ValueError("Runtime supports at most 128 environment queries.")
    entity_names = {str(item.get("name") or item.get("id") or "Entity") for item in entities}
    query_ids: set[str] = set()
    records: list[str] = []
    for raw_query in raw_queries:
        if not isinstance(raw_query, Mapping):
            raise ValueError("Runtime environment queries must be objects.")
        query = dict(raw_query)
        query_id = str(query.get("id") or "").strip()
        actor = str(query.get("actor") or "").strip()
        target = str(query.get("target") or "").strip()
        result_mode = str(query.get("result_mode") or "best").strip().casefold()
        if not query_id or query_id in query_ids:
            raise ValueError(f"Duplicate or empty runtime environment query ID: {query_id!r}")
        if actor not in entity_names or (target and target not in entity_names):
            raise ValueError(f"Runtime environment query {query_id!r} references an unknown entity.")
        if result_mode not in {"best", "all"}:
            raise ValueError(f"Runtime environment query {query_id!r} has an invalid result mode.")
        query_ids.add(query_id)
        records.append("\t".join((
            "EQS", _encode(query_id), _encode(actor), _encode(target), result_mode,
        )))
        generators = list(query.get("generators") or ())
        tests = list(query.get("tests") or ())
        if not generators or len(generators) > 16 or len(tests) > 32:
            raise ValueError(f"Runtime environment query {query_id!r} has invalid generator/test counts.")
        for raw_generator in generators:
            if not isinstance(raw_generator, Mapping):
                raise ValueError(f"Runtime environment query {query_id!r} generators must be objects.")
            generator = dict(raw_generator)
            kind = str(generator.get("kind") or "navigation_obstacle_edges").strip().casefold()
            radius = float(generator.get("radius", 12.0))
            count = int(generator.get("count", 16))
            offset = float(generator.get("offset", 0.75))
            if kind not in {"navigation_obstacle_edges", "circle"} or not all(
                math.isfinite(value) for value in (radius, offset)
            ) or not 0.0 < radius <= 1000.0 or not 1 <= count <= 256 or not 0.0 <= offset <= 100.0:
                raise ValueError(f"Runtime environment query {query_id!r} has an invalid generator.")
            records.append("\t".join((
                "EQSGEN", _encode(query_id), kind, _number(radius), str(count), _number(offset),
            )))
        for raw_test in tests:
            if not isinstance(raw_test, Mapping):
                raise ValueError(f"Runtime environment query {query_id!r} tests must be objects.")
            test = dict(raw_test)
            kind = str(test.get("kind") or "distance").strip().casefold()
            reference = str(test.get("reference") or "").strip()
            weight = float(test.get("weight", 1.0))
            ideal = float(test.get("ideal", 0.0))
            required = bool(test.get("require", False))
            if kind not in {"cover", "distance", "reachable"} or (
                reference and reference not in entity_names
            ) or not math.isfinite(weight) or not math.isfinite(ideal):
                raise ValueError(f"Runtime environment query {query_id!r} has an invalid test.")
            records.append("\t".join((
                "EQSTEST", _encode(query_id), kind, _encode(reference), _number(weight),
                _number(ideal), _flag(required),
            )))
    return records


def _navigation_records(runtime: dict[str, Any], entities: list[dict[str, Any]]) -> list[str]:
    navigation = dict(runtime.get("navigation") or {})
    if not navigation or not bool(navigation.get("enabled", False)):
        return []
    bounds = list(navigation.get("bounds") or ())
    if len(bounds) != 4 or not all(math.isfinite(float(value)) for value in bounds):
        raise ValueError("Runtime navigation needs four finite XZ bounds.")
    minimum_x, minimum_z, maximum_x, maximum_z = (float(value) for value in bounds)
    if maximum_x <= minimum_x or maximum_z <= minimum_z:
        raise ValueError("Runtime navigation bounds must have positive X and Z extents.")
    cell_size = float(navigation.get("cell_size", 0.5))
    agent_radius = float(navigation.get("agent_radius", 0.35))
    tile_size_cells = int(navigation.get("tile_size_cells", 16))
    if not math.isfinite(cell_size) or not 0.1 <= cell_size <= 10.0:
        raise ValueError("Runtime navigation cell_size must be finite and between 0.1 and 10 meters.")
    if not math.isfinite(agent_radius) or not 0.0 <= agent_radius <= 10.0:
        raise ValueError("Runtime navigation agent_radius must be finite and between 0 and 10 meters.")
    if not 4 <= tile_size_cells <= 128:
        raise ValueError("Runtime navigation tile_size_cells must be between 4 and 128.")
    columns = int(math.ceil((maximum_x - minimum_x) / cell_size))
    rows = int(math.ceil((maximum_z - minimum_z) / cell_size))
    if columns * rows > 262_144:
        raise ValueError("Runtime navigation grid exceeds the 262144-cell safety limit.")
    entity_names = {str(item.get("name") or item.get("id") or "Entity") for item in entities}
    obstacles = {
        str(value).strip() for value in navigation.get("obstacles") or () if str(value).strip()
    }
    obstacles.update(
        str(item.get("name") or item.get("id") or "Entity")
        for item in entities if bool(item.get("navigation_obstacle", False))
    )
    missing = sorted(obstacles - entity_names)
    if missing:
        raise ValueError(f"Runtime navigation obstacle references unknown entity: {missing[0]!r}")
    records = ["\t".join((
        "NAVIGATION", *(_number(value) for value in bounds), _number(cell_size), _number(agent_radius),
        str(tile_size_cells),
    ))]
    records.extend("\t".join(("NAVOBSTACLE", _encode(name))) for name in sorted(obstacles))
    raw_areas = list(navigation.get("areas") or ())
    if len(raw_areas) > 256:
        raise ValueError("Runtime navigation supports at most 256 cost areas.")
    areas: list[tuple[str, list[float], float, int]] = []
    area_names: set[str] = set()
    for index, raw_area in enumerate(raw_areas):
        if not isinstance(raw_area, Mapping):
            raise ValueError(f"Runtime navigation area {index} must be an object.")
        area = dict(raw_area)
        name = str(area.get("name") or "").strip()
        if not name:
            raise ValueError(f"Runtime navigation area {index} needs a name.")
        if name in area_names:
            raise ValueError(f"Runtime navigation area name is duplicated: {name!r}")
        area_names.add(name)
        area_bounds = list(area.get("bounds") or ())
        if len(area_bounds) != 4 or not all(math.isfinite(float(value)) for value in area_bounds):
            raise ValueError(f"Runtime navigation area {name!r} needs four finite XZ bounds.")
        normalized_bounds = [float(value) for value in area_bounds]
        area_minimum_x, area_minimum_z, area_maximum_x, area_maximum_z = normalized_bounds
        if area_maximum_x <= area_minimum_x or area_maximum_z <= area_minimum_z:
            raise ValueError(f"Runtime navigation area {name!r} must have positive X and Z extents.")
        if (area_maximum_x <= minimum_x or area_minimum_x >= maximum_x or
                area_maximum_z <= minimum_z or area_minimum_z >= maximum_z):
            raise ValueError(f"Runtime navigation area {name!r} does not intersect the navigation bounds.")
        cost = float(area.get("cost", 1.0))
        if not math.isfinite(cost) or not 1.0 <= cost <= 1000.0:
            raise ValueError(f"Runtime navigation area {name!r} cost must be finite and between 1 and 1000.")
        priority = int(area.get("priority", 0))
        if not -10_000 <= priority <= 10_000:
            raise ValueError(f"Runtime navigation area {name!r} priority must be between -10000 and 10000.")
        areas.append((name, normalized_bounds, cost, priority))
    for name, area_bounds, cost, priority in sorted(areas, key=lambda row: row[0].casefold()):
        records.append("\t".join((
            "NAVAREA", _encode(name), *(_number(value) for value in area_bounds),
            _number(cost), str(priority),
        )))
    raw_links = list(navigation.get("links") or ())
    if len(raw_links) > 256:
        raise ValueError("Runtime navigation supports at most 256 off-mesh links.")
    links: list[tuple[
        str, list[float], list[float], float, float, float, bool, str, float, float, float,
    ]] = []
    link_names: set[str] = set()
    for index, raw_link in enumerate(raw_links):
        if not isinstance(raw_link, Mapping):
            raise ValueError(f"Runtime navigation link {index} must be an object.")
        link = dict(raw_link)
        name = str(link.get("name") or "").strip()
        if not name:
            raise ValueError(f"Runtime navigation link {index} needs a name.")
        if name in link_names:
            raise ValueError(f"Runtime navigation link name is duplicated: {name!r}")
        link_names.add(name)
        start = list(link.get("start") or ())
        end = list(link.get("end") or ())
        if (len(start) not in {2, 3} or len(end) not in {2, 3} or
                not all(math.isfinite(float(value)) for value in (*start, *end))):
            raise ValueError(f"Runtime navigation link {name!r} needs finite start and end XZ or XYZ points.")
        normalized_start = [float(start[0]), float(start[-1])]
        normalized_end = [float(end[0]), float(end[-1])]
        start_y = float(start[1]) if len(start) == 3 else float(link.get("start_height", 0.0))
        end_y = float(end[1]) if len(end) == 3 else float(link.get("end_height", 0.0))
        for label, point in (("start", normalized_start), ("end", normalized_end)):
            if not (minimum_x <= point[0] <= maximum_x and minimum_z <= point[1] <= maximum_z):
                raise ValueError(f"Runtime navigation link {name!r} {label} is outside navigation bounds.")
        if math.sqrt(
            (normalized_end[0] - normalized_start[0]) ** 2 +
            (end_y - start_y) ** 2 +
            (normalized_end[1] - normalized_start[1]) ** 2
        ) < 1.0e-6:
            raise ValueError(f"Runtime navigation link {name!r} endpoints must be distinct.")
        cost = float(link.get("cost", 1.0))
        if not math.isfinite(cost) or not 0.01 <= cost <= 1000.0:
            raise ValueError(f"Runtime navigation link {name!r} cost must be finite and between 0.01 and 1000.")
        traversal_mode = str(link.get("traversal_mode") or "walk").strip().casefold()
        if traversal_mode not in {"walk", "jump", "teleport", "climb", "vault"}:
            raise ValueError(
                f"Runtime navigation link {name!r} traversal_mode must be walk, jump, teleport, climb, or vault."
            )
        traversal_impulse = float(link.get("traversal_impulse", 0.0))
        if not math.isfinite(traversal_impulse) or not 0.0 <= traversal_impulse <= 100.0:
            raise ValueError(
                f"Runtime navigation link {name!r} traversal_impulse must be finite and between 0 and 100."
            )
        if traversal_mode == "jump" and traversal_impulse <= 0.0:
            raise ValueError(f"Runtime navigation jump link {name!r} needs a positive traversal_impulse.")
        traversal_duration = float(link.get(
            "traversal_duration", 0.6 if traversal_mode in {"climb", "vault"} else 0.0,
        ))
        traversal_height = float(link.get(
            "traversal_height", 0.8 if traversal_mode == "vault" else 0.0,
        ))
        if (not math.isfinite(traversal_duration) or
                not 0.0 <= traversal_duration <= 60.0):
            raise ValueError(
                f"Runtime navigation link {name!r} traversal_duration must be between 0 and 60 seconds."
            )
        if traversal_mode in {"climb", "vault"} and traversal_duration < 0.05:
            raise ValueError(f"Runtime navigation timed link {name!r} needs a positive traversal_duration.")
        if not math.isfinite(traversal_height) or not 0.0 <= traversal_height <= 100.0:
            raise ValueError(
                f"Runtime navigation link {name!r} traversal_height must be between 0 and 100."
            )
        if traversal_mode == "vault" and traversal_height <= 0.0:
            raise ValueError(f"Runtime navigation vault link {name!r} needs a positive traversal_height.")
        links.append((
            name, normalized_start, normalized_end, start_y, end_y, cost,
            bool(link.get("bidirectional", True)), traversal_mode, traversal_impulse,
            traversal_duration, traversal_height,
        ))
    for (name, start, end, start_y, end_y, cost, bidirectional, traversal_mode,
         traversal_impulse, traversal_duration, traversal_height) in sorted(
        links, key=lambda row: row[0].casefold(),
    ):
        records.append("\t".join((
            "NAVLINK", _encode(name), *(_number(value) for value in (*start, *end)),
            _number(cost), _flag(bidirectional), traversal_mode, _number(traversal_impulse),
            _number(start_y), _number(end_y), _number(traversal_duration),
            _number(traversal_height),
        )))
    navigation_agents: list[tuple[
        str, float, set[str], list[str], list[tuple[str, float]], bool, float, float, int, float,
    ]] = []
    for entity in entities:
        raw_profile = entity.get("navigation_agent")
        if raw_profile is None:
            continue
        if not isinstance(raw_profile, Mapping):
            raise ValueError("Runtime navigation_agent must be an object.")
        profile = dict(raw_profile)
        entity_name = str(entity.get("name") or entity.get("id") or "Entity")
        radius = float(profile.get("radius", agent_radius))
        if not math.isfinite(radius) or not 0.0 <= radius <= 10.0:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} radius must be finite and between 0 and 10."
            )
        allowed_modes = {
            str(value).strip().casefold() for value in
            profile.get("allowed_link_modes", ("walk", "jump", "teleport", "climb", "vault"))
            if str(value).strip()
        }
        unknown_modes = sorted(allowed_modes - {"walk", "jump", "teleport", "climb", "vault"})
        if unknown_modes:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} has an unknown link mode: {unknown_modes[0]!r}"
            )
        excluded_areas = sorted({
            str(value).strip() for value in profile.get("excluded_areas", ()) if str(value).strip()
        }, key=str.casefold)
        unknown_areas = sorted(set(excluded_areas) - area_names)
        if unknown_areas:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} excludes an unknown area: {unknown_areas[0]!r}"
            )
        raw_costs = profile.get("area_costs") or {}
        if not isinstance(raw_costs, Mapping):
            raise ValueError(f"Runtime navigation agent {entity_name!r} area_costs must be an object.")
        area_costs: list[tuple[str, float]] = []
        for raw_name, raw_cost in raw_costs.items():
            area_name = str(raw_name).strip()
            if area_name not in area_names:
                raise ValueError(
                    f"Runtime navigation agent {entity_name!r} overrides an unknown area: {area_name!r}"
                )
            cost = float(raw_cost)
            if not math.isfinite(cost) or not 0.01 <= cost <= 1000.0:
                raise ValueError(
                    f"Runtime navigation agent {entity_name!r} area cost must be between 0.01 and 1000."
                )
            area_costs.append((area_name, cost))
        avoidance_enabled = bool(profile.get("avoidance_enabled", True))
        avoidance_horizon = float(profile.get("avoidance_horizon", 1.5))
        avoidance_weight = float(profile.get("avoidance_weight", 1.0))
        avoidance_priority = int(profile.get("avoidance_priority", 50))
        avoidance_radius_multiplier = float(profile.get("avoidance_radius_multiplier", 1.0))
        if not math.isfinite(avoidance_horizon) or not 0.1 <= avoidance_horizon <= 10.0:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} avoidance_horizon must be between 0.1 and 10."
            )
        if not math.isfinite(avoidance_weight) or not 0.0 <= avoidance_weight <= 5.0:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} avoidance_weight must be between 0 and 5."
            )
        if not 0 <= avoidance_priority <= 100:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} avoidance_priority must be between 0 and 100."
            )
        if (not math.isfinite(avoidance_radius_multiplier) or
                not 0.1 <= avoidance_radius_multiplier <= 5.0):
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} avoidance_radius_multiplier must be between 0.1 and 5."
            )
        navigation_agents.append((
            entity_name, radius, allowed_modes, excluded_areas,
            sorted(area_costs, key=lambda row: row[0].casefold()),
            avoidance_enabled, avoidance_horizon, avoidance_weight, avoidance_priority,
            avoidance_radius_multiplier,
        ))
    for (entity_name, radius, allowed_modes, excluded_areas, area_costs, avoidance_enabled,
         avoidance_horizon, avoidance_weight, avoidance_priority,
         avoidance_radius_multiplier) in sorted(
        navigation_agents, key=lambda row: row[0].casefold(),
    ):
        records.append("\t".join((
            "NAVAGENT", _encode(entity_name), _number(radius),
            _flag("walk" in allowed_modes), _flag("jump" in allowed_modes),
            _flag("teleport" in allowed_modes), str(len(excluded_areas)),
            *(_encode(name) for name in excluded_areas), str(len(area_costs)),
            *(value for name, cost in area_costs for value in (_encode(name), _number(cost))),
            _flag("climb" in allowed_modes), _flag("vault" in allowed_modes),
            _flag(avoidance_enabled), _number(avoidance_horizon), _number(avoidance_weight),
            str(avoidance_priority), _number(avoidance_radius_multiplier),
        )))
    return records


def _attachment_records(entities: list[dict[str, Any]]) -> list[str]:
    names = {str(item.get("name") or item.get("id") or "Entity") for item in entities}
    attachments: dict[str, tuple[str, list[float], list[float], bool]] = {}
    for entity in entities:
        raw_attachment = entity.get("attachment")
        if raw_attachment is None:
            continue
        if not isinstance(raw_attachment, Mapping):
            raise ValueError("Runtime attachment must be an object.")
        attachment = dict(raw_attachment)
        child = str(entity.get("name") or entity.get("id") or "Entity")
        parent = str(attachment.get("parent") or "").strip()
        if not parent or parent not in names:
            raise ValueError(f"Runtime attachment for {child!r} references an unknown parent: {parent!r}")
        if parent == child:
            raise ValueError(f"Runtime attachment cannot parent {child!r} to itself.")
        position = _vector(
            attachment.get("position_offset", attachment.get("offset")), 3, (0.0, 0.0, 0.0),
        )
        rotation = _vector(attachment.get("rotation_offset"), 3, (0.0, 0.0, 0.0))
        if not all(math.isfinite(float(value)) for value in (*position, *rotation)):
            raise ValueError(f"Runtime attachment for {child!r} contains non-finite offsets.")
        attachments[child] = (
            parent, [float(value) for value in position], [float(value) for value in rotation],
            bool(attachment.get("inherit_rotation", True)),
        )
    for child in attachments:
        visited: set[str] = set()
        current = child
        while current in attachments:
            if current in visited:
                raise ValueError(f"Runtime attachment hierarchy contains a cycle at {child!r}.")
            visited.add(current)
            current = attachments[current][0]
            if len(visited) > 128:
                raise ValueError("Runtime attachment hierarchy exceeds 128 levels.")
    return [
        "\t".join((
            "ATTACH", _encode(child), _encode(parent),
            *(_number(value) for value in position), *(_number(value) for value in rotation),
            _flag(inherit_rotation),
        ))
        for child, (parent, position, rotation, inherit_rotation) in sorted(
            attachments.items(), key=lambda row: row[0].casefold(),
        )
    ]


def _entity_records(entity: dict[str, Any], assets: list[dict[str, str]], warnings: list[str]) -> list[str]:
    name = str(entity.get("name") or entity.get("id") or "Entity")
    transform = dict(entity.get("transform") or {})
    position = _vector(transform.get("position"), 3, (0.0, 0.0, 0.0))
    rotation = _vector(transform.get("rotation"), 3, (0.0, 0.0, 0.0))
    scale = _vector(transform.get("scale"), 3, (1.0, 1.0, 1.0))
    records = ["ENTITY\t" + _encode(name)]
    role = str(entity.get("role") or "")
    if role:
        records.append("\t".join(("ROLE", _encode(name), _encode(role))))
    records.append("\t".join((
        "TRANSFORM", _encode(name), *map(_real, position), *map(_number, rotation + scale),
    )))
    render = dict(entity.get("render") or {})
    if render:
        mesh = str(render.get("mesh") or "builtin:cube")
        material = str(render.get("material") or "builtin:default_pbr")
        base = _vector(render.get("base_color"), 3, (0.18, 0.62, 0.82))
        texture_ids = [stable_runtime_asset_id("texture", str(render.get(key))) if render.get(key) else "" for key in (
            "base_color_texture", "normal_texture", "roughness_texture", "metallic_texture", "emission_texture",
        )]
        records.append("\t".join((
            "RENDER", _encode(name), stable_runtime_asset_id("mesh", mesh), stable_runtime_asset_id("material", material),
            *map(_number, base), _number(render.get("metallic", 0.0)), _number(render.get("roughness", 0.45)), _flag(render.get("casts_shadow", True)), *texture_ids,
            _encode(str(render.get("skin_binding") or "")),
        )))
    rigid = dict(entity.get("rigid_body") or {})
    if rigid:
        velocity = _vector(rigid.get("velocity"), 3, (0.0, 0.0, 0.0))
        angular_velocity = _vector(rigid.get("angular_velocity"), 3, (0.0, 0.0, 0.0))
        records.append("\t".join((
            "RIGID", _encode(name), *map(_real, velocity), _real(rigid.get("mass", 1.0)),
            _number(rigid.get("restitution", 0.2)), _flag(rigid.get("dynamic", True)),
            *map(_real, angular_velocity), _number(rigid.get("linear_damping", 0.01)),
            _number(rigid.get("angular_damping", 0.05)), _number(rigid.get("gravity_scale", 1.0)),
            _flag(rigid.get("kinematic", False)), _flag(rigid.get("continuous_collision", False)),
            *map(_real, _vector(rigid.get("inertia_diagonal"), 3, (1.0, 1.0, 1.0))),
            _flag(rigid.get("allow_sleep", True)), _flag(rigid.get("start_sleeping", False)),
        )))
    collider = dict(entity.get("collider") or {})
    if collider:
        extents = _vector(collider.get("half_extents"), 3, (0.5, 0.5, 0.5))
        collision_source = str(collider.get("collision_asset") or "")
        records.append("\t".join((
            "COLLIDER", _encode(name), *map(_real, extents), _flag(collider.get("trigger", False)),
            _encode(str(collider.get("shape") or "box")), _real(collider.get("radius", 0.5)),
            _real(collider.get("half_height", 0.5)), str(max(0, int(collider.get("layer", 1)))),
            str(max(0, int(collider.get("mask", 0xFFFFFFFF)))), _number(collider.get("friction", 0.5)),
            _number(collider.get("restitution", 0.2)),
            stable_runtime_asset_id("collision", collision_source) if collision_source else "",
            _flag(collider.get("world_up", False)),
            *map(_real, _vector(collider.get("center_offset"), 3, (0.0, 0.0, 0.0))),
        )))
    particle = dict(entity.get("particle_physics") or {})
    if particle:
        records.append("\t".join((
            "PARTICLE", _encode(name), _real(particle.get("radius_meters", 1.0e-9)),
            _real(particle.get("charge_coulombs", 0.0)), _real(particle.get("lennard_jones_epsilon_joules", 0.0)),
            _real(particle.get("lennard_jones_sigma_meters", 1.0e-9)),
            _real(particle.get("rest_density_kg_per_m3", 1000.0)),
            _real(particle.get("viscosity_pascal_seconds", 0.001)),
            _real(particle.get("pressure_stiffness", 2000.0)), _flag(particle.get("thermal_motion", True)), "0",
        )))
    camera = dict(entity.get("camera") or {})
    if camera:
        look_at = _vector(camera.get("look_at"), 3, (0.0, 1.0, 0.0))
        records.append("\t".join(("CAMERA", _encode(name), _number(camera.get("field_of_view", 55.0)), _number(camera.get("near_plane", 0.05)), _number(camera.get("far_plane", 5000.0)), _flag(camera.get("active", True)), *map(_real, look_at))))
    light = dict(entity.get("light") or {})
    if light:
        light_type = str(light.get("type") or "directional").strip().casefold()
        if light_type not in {"directional", "point", "spot"}:
            raise ValueError(f"Runtime light {name!r} type must be directional, point, or spot.")
        direction = _vector(light.get("direction"), 3, (-0.4, -1.0, -0.25))
        color = _vector(light.get("color"), 3, (1.0, 0.95, 0.85))
        intensity = float(light.get("intensity", 4.0))
        light_range = float(light.get("range", 10.0))
        outer_cone = float(light.get("outer_cone_degrees", light.get("cone_degrees", 36.0)))
        inner_cone = float(light.get("inner_cone_degrees", max(0.0, outer_cone * 0.67)))
        if not math.isfinite(intensity) or not 0.0 <= intensity <= 100_000.0:
            raise ValueError(f"Runtime light {name!r} intensity must be between 0 and 100000.")
        if not math.isfinite(light_range) or not 0.01 <= light_range <= 100_000.0:
            raise ValueError(f"Runtime light {name!r} range must be between 0.01 and 100000.")
        if (not math.isfinite(inner_cone) or not math.isfinite(outer_cone) or
                not 0.0 <= inner_cone <= outer_cone <= 179.0):
            raise ValueError(f"Runtime light {name!r} cone angles must satisfy 0 <= inner <= outer <= 179.")
        records.append("\t".join((
            "LIGHT", _encode(name), *map(_number, direction + color), _number(intensity),
            _flag(light.get("casts_shadow", True)),
            _number(light.get("angular_radius_degrees", 0.266)), light_type,
            _number(light_range), _number(inner_cone), _number(outer_cone),
            _flag(light.get("enabled", True)),
        )))
    probe = dict(entity.get("reflection_probe") or {})
    if probe:
        source = str(probe.get("environment_texture") or "")
        extents = _vector(probe.get("half_extents"), 3, (5.0, 5.0, 5.0))
        records.append("\t".join((
            "PROBE", _encode(name), stable_runtime_asset_id("texture", source) if source else "",
            *map(_number, extents), _number(probe.get("intensity", 1.0)), str(int(probe.get("priority", 0))),
        )))
    return records


def _graph_arguments(operation: str, instruction: dict[str, Any]) -> list[Any]:
    raw = instruction.get("arguments")
    if isinstance(raw, list):
        values = raw
        if operation == "audio.play" and values:
            return [stable_runtime_asset_id("audio", str(values[0]))]
        return values
    inputs = dict(instruction.get("inputs") or {})
    def binding_value(key: str, default: Any = "") -> Any:
        binding = dict(inputs.get(key) or {})
        if str(binding.get("mode") or "").casefold() == "link" and binding.get("source_node"):
            output = str(binding.get("source_output") or "result")
            return f"@graph:{binding['source_node']}:{output}"
        return binding.get("literal", default)

    keys = {
        "variable.set": ("name", "value"), "variable.add": ("name", "amount"),
        "branch.greater": ("name", "threshold", "event"), "event.emit": ("event",),
        "entity.spawn": ("name", "x", "y", "z"), "component.set_position": ("target", "x", "y", "z"),
        "component.get_position": ("target", "variable"), "input.move": ("target", "speed"),
        "character.move": ("target", "speed", "acceleration", "deceleration", "air_control", "movement_mode"),
        "vehicle.drive": ("target", "maximum_speed", "acceleration", "braking", "steering_rate", "drag", "handbrake_deceleration"),
        "vehicle.suspension": ("target", "wheel_radius", "rest_length", "travel", "spring_stiffness", "spring_damping", "anti_roll_stiffness"),
        "race.time_trial": ("target", "checkpoint_radius"),
        "xr.teleport": ("origin", "distance"),
        "xr.grab": ("origin", "radius"),
        "ar.place": ("session", "placeable", "distance"),
        "ar.reset_session": ("session",),
        "combat.fire_hitscan": ("shooter", "damage", "range", "magazine_capacity", "cooldown"),
        "combat.fire_projectile": ("shooter", "damage", "speed", "lifetime", "magazine_capacity", "cooldown"),
        "combat.weapon_state": (
            "shooter", "magazine_capacity", "reserve_capacity", "reload_seconds", "auto_reload",
            "camera", "hip_fov", "aim_fov", "aim_transition_speed", "hip_spread", "aim_spread",
        ),
        "combat.weapon_inventory": (
            "shooter", "primary_id", "primary_capacity", "primary_reserve",
            "secondary_id", "secondary_capacity", "secondary_reserve",
            "secondary_damage", "secondary_speed", "secondary_cooldown",
        ),
        "combat.weapon_pickup": ("shooter", "pickup", "weapon_id", "radius"),
        "gameplay.proximity_interactions": ("player", "pickup_radius", "jump_pad_radius", "jump_impulse", "magazine_capacity"),
        "gameplay.interact_nearby": ("player", "radius"),
        "ai.chase": ("target", "speed", "stop_distance"),
        "ai.navigate_to": ("actor", "target", "speed", "stop_distance", "repath_distance"),
        "ai.patrol": (
            "actor", "speed", "arrival_tolerance", "wait_seconds", "loop", "waypoints_xyz",
        ),
        "ai.guard_behavior": (
            "actor", "target", "speed", "stop_distance", "repath_distance", "patrol_wait_seconds",
            "patrol_waypoints_xyz",
        ),
        "ai.evaluate_behavior": ("tree_id",),
        "ai.evaluate_environment_query": ("query_id",),
        "ai.move_to_environment_query": ("query_id", "speed", "stop_distance", "repath_distance"),
        "ai.respawn_enemy": ("enemy", "x", "y", "z", "health", "respawn_seconds"),
        "gameplay.arena_match": ("player", "duration", "score_limit", "restart_delay"),
        "gameplay.player_respawn": (
            "player", "maximum_health", "respawn_delay", "invulnerability", "x", "y", "z",
        ),
        "character.aim": ("target",),
        "survival.stamina": ("target", "maximum", "drain_per_second", "regeneration_per_second", "resume_threshold"),
        "light.toggle": ("light",),
        "interaction.automatic_doors": ("target", "activation_radius", "open_height", "speed"),
        "combat.target_lock": ("target", "radius"),
        "combat.melee_combo": ("attacker", "damage", "range", "combo_window"),
        "combat.dodge": ("target", "speed", "cooldown"),
        "ai.melee_attack": ("target", "range", "damage", "cooldown"),
        "ai.ranged_attack": ("attacker", "target", "range", "damage", "cooldown", "projectile_speed"),
        "ai.keep_range": (
            "attacker", "target", "minimum_range", "maximum_range", "speed", "avoidance_distance",
        ),
        "ai.perception": (
            "observer", "target", "sight_range", "memory_seconds", "field_of_view_degrees",
            "hearing_range", "hearing_threshold",
        ),
        "fighting.versus": (
            "player", "opponent", "round_seconds", "rounds_to_win",
            "attack_damage", "throw_damage", "range", "opponent_attack_cooldown",
        ),
        "camera.frame_pair": (
            "camera", "first", "second", "height", "depth", "minimum_width", "smoothing",
        ),
        "character.dash": ("target", "speed", "cooldown"),
        "character.wall_jump": ("target", "horizontal_impulse", "vertical_impulse", "cooldown"),
        "gameplay.collect_pickups": ("target", "radius"),
        "platform.drop_through": ("target", "duration"),
        "navigation.project_point": ("target", "x", "y", "z", "search_radius", "result"),
        "navigation.click_move": ("target", "speed", "stop_distance", "projection_distance"),
        "strategy.select_units": ("origin", "selection_radius", "projection_distance"),
        "strategy.control_groups": ("origin",),
        "strategy.command_move": ("speed", "stop_distance", "projection_distance"),
        "strategy.camera_zoom": ("camera", "minimum_height", "maximum_height", "step"),
        "character.jump": ("target", "impulse", "coyote_time", "jump_buffer"),
        "character.ragdoll": ("target", "skeleton", "blend_seconds", "muscle_strength"),
        "character.recover": ("target", "skeleton", "recovery_seconds", "get_up_seconds", "face_up_clip", "face_down_clip"),
        "camera.follow": ("camera", "target", "offset_x", "offset_y", "offset_z", "look_height", "look_distance", "smoothing"),
        "input.read_axis": ("axis",),
        "movement.calculate_velocity": ("direction", "speed", "acceleration", "target"),
        "actor.set_velocity": ("target", "velocity"),
        "time.accumulate": ("name",),
        "world.set_data_layer_state": ("layer", "state"),
        "ui.set_text": ("text",), "audio.play": ("asset",), "save.write": (),
        "animation.play": ("clip", "restart"), "animation.stop": (), "animation.set_speed": ("speed",),
        "animation.locomotion": (
            "target", "idle", "walk_forward", "walk_forward_right", "walk_right", "walk_backward_right",
            "walk_backward", "walk_backward_left", "walk_left", "walk_forward_left", "run", "jump", "land",
            "walk_threshold", "run_threshold", "blend_seconds",
            "crouch_idle", "crouch_move", "crawl_idle", "crawl_move",
        ),
    }[operation]
    if operation == "character.move" and "step_height" in inputs:
        keys += ("step_height", "ground_snap", "maximum_slope")
    if operation == "animation.locomotion":
        # Append optional phase clips only when authored; preserve legacy arity.
        if "jump_start" in inputs or "fall" in inputs or any(key.startswith("run_") for key in inputs):
            keys += ("jump_start", "fall")
        if any(key in inputs for key in ("run_forward_right", "run_right", "run_backward_right", "run_backward", "run_backward_left", "run_left", "run_forward_left")):
            keys += ("run_forward_right", "run_right", "run_backward_right", "run_backward", "run_backward_left", "run_left", "run_forward_left")
    values = [binding_value(key) for key in keys]
    if operation == "character.move" and len(values) > 6:
        for index, fallback in ((6, "0.25"), (7, "0.25"), (8, "45.0")):
            if values[index] is None or values[index] == "":
                values[index] = fallback
    if operation == "animation.locomotion" and len(values) > 20:
        values[20] = values[20] or values[11]
        values[21] = values[21] or values[11]
        if len(values) > 22:
            values[22:] = [value or values[10] for value in values[22:]]
    if operation == "audio.play" and values:
        return [stable_runtime_asset_id("audio", str(values[0]))]
    return values


def _graph_argument_text(value: Any) -> str:
    """Serialize graph booleans in the native runtime's numeric scalar form."""
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def _collect_player_assets(manifest: Path, output: Path) -> None:
    lines = manifest.read_text(encoding="utf-8").splitlines()
    changed = False
    assets_directory = output / "Content" / "Assets"
    for index, line in enumerate(lines):
        row = line.split("\t")
        if len(row) < 5 or row[0] != "ASSET":
            continue
        source = Path(_decode(row[3])).expanduser()
        if not source.is_absolute():
            source = manifest.parent / source
        if not source.is_file():
            continue
        assets_directory.mkdir(parents=True, exist_ok=True)
        target = assets_directory / f"{row[1]}{source.suffix.lower()}"
        shutil.copy2(source, target)
        row[3] = _encode(f"Assets/{target.name}")
        lines[index] = "\t".join(row)
        changed = True
    if changed:
        manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _resolve_player_executable(
    value: str | Path | None, *, target: str = "windows",
) -> Path:
    if value:
        candidate = Path(value).expanduser().resolve()
        if candidate.is_file():
            return candidate
        raise FileNotFoundError(f"TC player executable does not exist: {candidate}")
    native = Path(__file__).resolve().parents[1] / "native"
    executable_name = "tc_player.exe" if target == "windows" else "tc_player"
    candidates = sorted(
        native.glob(f".tech_connector/cmake/**/{executable_name}"),
        key=lambda path: path.stat().st_mtime_ns, reverse=True,
    )
    if candidates:
        return candidates[0]
    packaged = native / "bin" / executable_name
    if packaged.is_file():
        return packaged
    raise FileNotFoundError(f"Build tc_player first; no {target} native player executable was found.")


def _canonical_asset_source(source: str) -> str:
    text = str(source).replace("\\", "/").strip()
    return text.casefold() if len(text) > 1 and text[1:2] == ":" else text


def _source_hash(source: str, blobs: dict[str, bytes]) -> str:
    key = source.removeprefix("blobs/")
    payload = blobs.get(key)
    if payload is not None:
        return hashlib.sha256(payload).hexdigest()
    path = Path(source)
    if path.is_file():
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def _encode(value: str) -> str:
    return str(value).replace("%", "%25").replace("\t", "%09").replace("\r", "%0D").replace("\n", "%0A")


def _decode(value: str) -> str:
    result = str(value)
    for encoded, plain in (("%0A", "\n"), ("%0D", "\r"), ("%09", "\t"), ("%25", "%")):
        result = result.replace(encoded, plain)
    return result


def _vector(value: Any, size: int, default: tuple[float, ...]) -> tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != size:
        return default
    return tuple(float(item) for item in value)


def _number(value: Any) -> str:
    return format(float(value), ".9g")


def _real(value: Any) -> str:
    return format(float(value), ".17g")


def _flag(value: Any) -> str:
    return "1" if bool(value) else "0"


__all__ = [
    "PlayInEditorSession", "PlayerBuildReceipt", "RUNTIME_MANIFEST_SCHEMA",
    "SUPPORTED_RUNTIME_GRAPH_OPERATIONS", "build_android_headless_player", "build_player_for_target",
    "build_web_player",
    "build_portable_headless_player", "build_windows_player", "compile_tcscene_for_runtime",
    "launch_play_in_editor", "runtime_platform_capabilities", "stable_runtime_asset_id",
    "summarize_player_profile", "validate_packaged_assets", "validate_player_package", "validate_windowed_player",
]
