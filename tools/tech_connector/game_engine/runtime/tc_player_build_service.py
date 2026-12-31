"""Compile ``.tcscene`` archives into native TC player packages."""

from __future__ import annotations

from dataclasses import dataclass, field
import copy
from functools import lru_cache
import hashlib
import json
from array import array
import math
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import tempfile
import time
from typing import Any, Iterable, Mapping

from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene
from tech_connector.game_engine.rendering.upscaling_service import create_upscaling_profile
from tech_connector.game_engine.rendering.lighting_profile_service import (
    ENVIRONMENT_DEFAULTS, resolve_lighting_settings,
)
from tech_connector.game_engine.runtime.player_renderer import DEFAULT_RENDERER, checked_adapter, player_renderer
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
    "logic.boolean_gate",
    "event.emit",
    "event.impact",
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
    "combat.fire_penetrating_hitscan",
    "combat.fire_projectile",
    "combat.resolve_hit",
    "combat.detach_body_zone",
    "combat.restore_body_zones",
    "combat.directional_hit_reaction",
    "combat.melee_sweep",
    "combat.weapon_state",
    "combat.weapon_inventory",
    "combat.weapon_pickup",
    "gameplay.item_pickup",
    "combat.equipped_item",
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
    "gameplay.spatial_match",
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
    "ai.react_to_damage",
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
    "presentation.event_fx",
    "save.write",
    "animation.play",
    "animation.locomotion",
    "animation.stop",
    "animation.set_speed",
    "facial.set_control",
    "facial.look_at",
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
    startup_timings: dict[str, float] = field(default_factory=dict)
    launched_at_monotonic: float = field(default_factory=time.monotonic)

    def stop(self, timeout: float = 3.0) -> None:
        if self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()


from tech_connector.game_engine.runtime._player_hlod import (
    _empty_hlod_validation as _empty_hlod_validation,
    _generate_streaming_hlod_entities as _generate_streaming_hlod_entities,
    _hlod_face_normals as _hlod_face_normals,
    _build_hlod_material_atlases as _build_hlod_material_atlases,
    _simplify_hlod_geometry as _simplify_hlod_geometry,
    _hlod_source_geometry as _hlod_source_geometry,
    _hlod_native_scene_geometry as _hlod_native_scene_geometry,
    _planar_hlod_uvs as _planar_hlod_uvs,
)
from tech_connector.game_engine.runtime.player_record_values import (
    stable_runtime_asset_id as stable_runtime_asset_id,
    _canonical_asset_source as _canonical_asset_source,
    _encode as _encode,
    _decode as _decode,
    _vector as _vector,
    _number as _number,
    _real as _real,
    _flag as _flag,
)


def _resolve_sky_texture(scene: Path, reference: str) -> str:
    """Resolve IDs saved by the editor before relocating a scene for preview or packaging."""
    if reference.startswith("tc.asset."):
        from tech_connector.game_engine.assets.asset_database_service import AssetDatabase

        for parent in scene.parents:
            database = parent / ".tech_connector" / "assets.sqlite3"
            if not database.is_file():
                continue
            with AssetDatabase.read_only_snapshot(database) as registry:
                record = registry.asset(reference)
                if record is not None and record.asset_type == "tc.texture":
                    return str(record.source_path)
            break  # Never substitute a different project's asset.
        raise ValueError(f"Sky texture {reference} is unavailable. Choose a texture from this project or clear the sky texture.")
    if reference and not reference.startswith(("builtin:", "blobs/")):
        path = Path(reference).expanduser()
        if not path.is_absolute() and (scene.parent / path).is_file():
            return str((scene.parent / path).resolve())
    return reference


def _apply_sun_defaults(entities: list[dict[str, Any]], sun_defaults: dict[str, Any]) -> None:
    for entity in entities:
        if not isinstance(entity.get("light"), dict):
            continue
        authored_light = dict(entity["light"])
        light = dict(sun_defaults) if str(authored_light.get("type") or "directional").casefold() == "directional" else {}
        light.update(authored_light)
        entity["light"] = light


def _render_settings_record(rendering: Mapping[str, Any]) -> str:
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
    # Preserve the original manifest record byte-for-byte on legacy scenes.
    look = (rendering.get("tone_mapper", "classic"), int(rendering.get("palette_limit", 0)),
            rendering.get("dithering", "none"))
    contact = float(rendering.get("contact_occlusion", 0.0))
    look_columns = ()
    pixel_sky = rendering.get("pixel_sky", False)
    environment_columns = ()
    if any(key in rendering for key in ENVIRONMENT_DEFAULTS):
        settings = {**ENVIRONMENT_DEFAULTS, **rendering}
        environment_columns = (
            _flag(settings["sky_lighting"]), _number(settings["reflection_strength"]),
            _number(settings["distance_fog"]), _flag(settings["skybox_visible"]),
            _number(settings["skybox_rotation"]), settings["weather"],
            _number(settings["weather_intensity"]), _number(settings["wind_speed"]),
            _number(settings["surface_wetness"]),
        )
        snow = (settings["weather_shelter"], settings["initial_snow_cover"], settings["snow_accumulation_seconds"])
        if settings["screen_space_reflections"] or settings["screen_space_bounce"] or any(snow):
            environment_columns += (
                _flag(settings["screen_space_reflections"]), _flag(settings["screen_space_bounce"]),
            )
        if any(snow):
            environment_columns += (_flag(snow[0]), _number(snow[1]), _number(snow[2]))
    if look != ("classic", 0, "none") or contact or pixel_sky or environment_columns:
        look_columns = (look[0], str(look[1]), look[2], _number(contact), _flag(pixel_sky))
    return "\t".join((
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
        _number(max(0.0, min(2.0, float(rendering.get("bloom_intensity", 0.14))))),
        _number(max(0.0, min(16.0, float(rendering.get("bloom_threshold", 1.05))))),
        _number(max(0.0, min(2.0, float(rendering.get("color_saturation", 1.05))))),
        _number(max(0.25, min(2.0, float(rendering.get("color_contrast", 1.04))))),
        _number(max(0.0, min(1.0, float(rendering.get("vignette_intensity", 0.07))))),
        _flag(rendering.get("realistic_sky", True)),
        _number(max(0.0, min(1.0, float(rendering.get("cloud_coverage", 0.42))))),
        _number(max(0.0, min(2.0, float(rendering.get("cloud_density", 0.72))))),
        _number(max(0.1, min(8.0, float(rendering.get("cloud_scale", 1.35))))),
        _number(max(0.0, min(1.0, float(rendering.get("cloud_speed", 0.018))))),
        *map(_number, _vector(rendering.get("horizon_color"), 3, (0.47, 0.50, 0.60))),
        *look_columns, *environment_columns,
    ))


def compile_preview_lighting(scene: str | Path, document: Any, output: Path) -> bool:
    """Write just the lights and the same display record used by PIE.

    Only for a lighting-only change on the current editor revision. An asset
    change needs a complete manifest and its associated dependency checks.
    """
    runtime = dict(document.metadata.get("runtime_world") or {})
    rendering, sun_defaults = resolve_lighting_settings(runtime.get("rendering"))
    if not runtime.get("entities") or not scene:
        return False
    if rendering.get("environment_texture"):
        rendering["environment_texture"] = _resolve_sky_texture(
            Path(scene).expanduser().resolve(), str(rendering["environment_texture"])
        )
    lights = []
    for row in runtime["entities"]:
        if not isinstance(row, dict) or not isinstance(row.get("light"), dict):
            continue
        light = runtime_entity_copy(row)
        if light:
            lights.append({"name": light.get("name"), "light": light["light"]})
    _apply_sun_defaults(lights, sun_defaults)
    records = ["TCRUNTIME\t1", _render_settings_record(rendering)]
    for light in lights:
        records.extend(record for record in _entity_records(light, [], []) if record.startswith("LIGHT\t"))
    output.write_text("\n".join(records) + "\n", encoding="utf-8")
    return True


@lru_cache(maxsize=16)
def _has_mask_record(player: Path, revision: tuple[int, int]) -> bool:
    # The parser embeds its literal record names. Inspect only the chosen executable
    # without running it. A stripped or unknown binary keeps the interpreted masks.
    import mmap

    with player.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as binary:
        return binary.find(b"LAYER_KERNEL_V1\0") >= 0


def _player_supports_mask_kernels(player: str | Path | None) -> bool:
    try:
        path = _resolve_player_executable(None) if player is None else Path(player).expanduser().resolve()
        stamp = path.stat()
        return _has_mask_record(path, (stamp.st_size, stamp.st_mtime_ns))
    except (OSError, ValueError, OverflowError):
        return False


def compile_tcscene_for_runtime(
    scene_path: str | Path,
    output_path: str | Path | None = None,
    *,
    _document: Any | None = None,
    _blobs: Mapping[str, bytes | bytearray | memoryview] | None = None,
    _pie_fast: bool = False,
    _pie_effect_sources: dict[str, dict[str, str]] | None = None,
    _pie_material_sources: dict[str, dict[str, str]] | None = None,
    _mask_kernels: bool | None = None,
) -> PlayerBuildReceipt:
    """Compile bounded player data from the authoritative scene archive."""

    source = Path(scene_path).expanduser().resolve()
    if _document is None:
        document, blobs = load_federated_scene(source)
    else:
        # PIE can compile the editor's isolated in-memory snapshot directly.
        # This avoids saving and reopening a multi-megabyte archive merely to
        # enter play, while leaving the editable world and dirty state intact.
        document = _document
        blobs = {str(key): bytes(value) for key, value in dict(_blobs or {}).items()}
    destination = Path(output_path).expanduser().resolve() if output_path else source.with_suffix(".tcruntime")
    destination.parent.mkdir(parents=True, exist_ok=True)
    runtime = dict(document.metadata.get("runtime_world") or {})
    rendering, sun_defaults = resolve_lighting_settings(runtime.get("rendering"))
    if rendering.get("environment_texture"):
        rendering["environment_texture"] = _resolve_sky_texture(source, str(rendering["environment_texture"]))
    runtime["rendering"] = rendering
    rig_graph = document.rig_graph.to_dict()
    _materialize_rig_blobs(rig_graph, blobs, destination)
    graphs = _runtime_graphs(document.metadata, runtime)
    participation_audit = runtime_participation_audit(list(runtime.get("entities") or ()))
    entities = _runtime_entities(rig_graph, runtime)
    from ..authoring.material_assignment import material_sources_match, resolve_actor_materials
    material_sources = resolve_actor_materials(source, entities)
    if "scientific_volume" not in runtime:
        from ..rendering.material_shader import shader_inputs
        for entity in entities:
            for layer in (entity.get("render") or {}).get("material_layers", ()):
                if (any(row[0] in (27, 28) for row in layer["mask"])
                        or ("shader" in layer and "volume" in shader_inputs(layer["shader"]))):
                    raise ValueError(f'{entity.get("name")} / {layer.get("name")} needs a 3D field. '
                                     "Bake a simulation to this level or remove its volume inputs.")
    groom_entities, groom_warnings = _runtime_groom_entities(
        runtime, source, destination, blobs, rig_graph,
        existing_names={str(item.get("name") or "") for item in entities},
    )
    entities.extend(groom_entities)
    graphs.extend(_implicit_item_graphs(entities, graphs))
    if any("vehicle_rig" in e or "vehicle_rig_source" in e for e in entities):
        from .player_vehicle_records import prepare_vehicle_rigs
        prepare_vehicle_rigs(source, runtime, entities, graphs)
    hlod_validation = (
        _empty_hlod_validation()
        if _pie_fast else _generate_streaming_hlod_entities(runtime, entities, destination, blobs)
    )
    _apply_sun_defaults(entities, sun_defaults)
    from .player_effect_records import effect_sources_match, prepare_effects
    effect_sources: dict[str, dict[str, str]] = {}
    effect_records, effect_notes = prepare_effects(source, runtime, entities, graphs, sources=effect_sources)
    # FX_SYSTEM contains the actual compiled program. Keep the editable
    # authoring file and its local path out of the packaged ASSET list.
    if effect_sources and runtime.get("assets"):
        runtime["assets"] = [
            item for item in runtime["assets"]
            if str(item.get("id")) not in effect_sources or item.get("type") not in ("effect", "tc.effect_system")
        ]
    assets = _runtime_assets(entities, runtime, blobs, graphs, rig_graph)
    warnings: list[str] = [*groom_warnings, *effect_notes]
    if participation_audit["excluded_count"]:
        warnings.append(
            f"Excluded {participation_audit['excluded_count']} editor-only/source-reference "
            "actor(s) from the isolated runtime snapshot."
        )
    scene_key = hashlib.sha256(str(document.scene_id).encode("utf-8")).hexdigest()[:24]
    records = ["TCRUNTIME\t1", f"SCENEID\t{scene_key}"]
    if "scientific_volume" in runtime:
        from .volume_playback import compile_volume
        volume_asset, placement = compile_volume(runtime["scientific_volume"], blobs, destination)
        assets.append(volume_asset)
        records.append(placement)
    for asset in assets:
        if asset["type"] == "collision" and asset["source"].startswith("blobs/simulation/mesh-"):
            from .volume_playback import materialize
            payload = blobs.get(asset["source"][6:])
            if not payload or asset["source"] != f"blobs/simulation/mesh-{hashlib.sha256(payload).hexdigest()}.tccollider":
                raise ValueError("Damaged embedded deformation geometry.")
            # Derive the filename from the verified payload, never the editable asset id.
            asset["source"] = materialize(destination, f"mesh-{hashlib.sha256(payload).hexdigest()}.tccollider", payload)
        records.append("\t".join((
            "ASSET", asset["id"], asset["type"], _encode(asset["source"]), asset["content_hash"],
        )))
    shader_table = {}
    for entity in entities:
        if _mask_kernels is None and (entity.get("render") or {}).get("material_layers"):
            _mask_kernels = _player_supports_mask_kernels(None)
        records.extend(_entity_records(entity, assets, warnings, shader_table, mask_kernels=bool(_mask_kernels)))
        if "mesh_deformers" in entity:
            from .player_deformer_records import deformer_record
            records.append(deformer_record(entity))
    for entity in entities:
        if "vehicle_rig" in entity:
            from .player_vehicle_records import vehicle_records
            records.extend(vehicle_records(entity["name"], entity["vehicle_rig"]))
    if runtime.get("fracture_collections"):
        from .player_fracture_records import fracture_records
        records.extend(fracture_records(runtime["fracture_collections"], entities))
    records.extend(effect_records)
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
    records.extend(_blend_shape_records(rig_graph, warnings))
    records.extend(_facs_control_records(rig_graph, warnings))
    records.extend(_physical_animation_records(entities, rig_graph, warnings))
    records.append("HUD\t" + _encode(str(runtime.get("hud_text") or document.name)))
    input_bindings = dict(runtime.get("input_bindings") or {})
    from .player_input_contract import keyboard_bindings
    for action, code in keyboard_bindings(input_bindings):
        records.append(f"INPUTBIND\t{action}\t{code}")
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
    records.append(_render_settings_record(runtime["rendering"]))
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
            raise ValueError(
                f"{source.name}: graph node {instruction.get('node_id') or '?'} "
                f"uses unsupported runtime operation '{operation}'."
            )
        arguments = _graph_arguments(operation, instruction)
        if operation == "presentation.event_fx" and arguments[1]:
            arguments = list(arguments)
            arguments[1] = stable_runtime_asset_id("audio", str(arguments[1]))
        guards = _graph_guard_fields(instruction)
        if guards:
            records[0] = "TCRUNTIME\t2"
        source_location = dict(instruction.get("source") or {})
        records.append("\t".join((
            "GRAPH_GUARDED" if guards else "GRAPH", phase,
            _encode(str(instruction.get("node_id") or f"node_{operation_count + 1}")),
            operation,
            _encode(str(source_location.get("file") or source.name)),
            str(max(0, int(source_location.get("line") or 0))),
            *guards,
            *(_encode(_graph_argument_text(item)) for item in arguments),
        )))
        operation_count += 1
    if not material_sources_match(source, material_sources):
        raise ValueError("A linked material changed during compilation. Refresh the project and retry.")
    if _pie_material_sources is not None:
        _pie_material_sources.update(material_sources)
    if not effect_sources_match(source, effect_sources):
        raise RuntimeError("An effect changed during compilation. Compile again to pick up its latest revision.")
    destination.write_text("\n".join(records) + "\n", encoding="utf-8")
    if _pie_effect_sources is not None:
        _pie_effect_sources.update(effect_sources)
    if effect_records:
        hlod_validation = dict(hlod_validation, effects={
            "simulation": "native_cpu", "rendering": "d3d11_particle_batch",
            "definitions": [line.split("\t")[2] for line in effect_records if line.startswith("FX_SYSTEM\t")],
            "fallbacks": effect_notes,
        })
    return PlayerBuildReceipt(
        scene=source,
        runtime_manifest=destination,
        assets=tuple(asset["id"] for asset in assets),
        entities=len(entities),
        graph_operations=operation_count,
        warnings=tuple(warnings),
        validation=hlod_validation,
    )


def _graph_guard_fields(instruction: Mapping[str, Any]) -> tuple[str, ...]:
    guards = instruction.get("guards", ())
    if not isinstance(guards, (list, tuple)) or len(guards) > 8:
        raise ValueError("Graph guards must be a list of at most eight comparisons.")
    fields: list[str] = []
    for guard in guards:
        if not isinstance(guard, Mapping):
            raise ValueError("Graph guards must be comparison objects.")
        variable = guard.get("variable")
        comparison = guard.get("comparison")
        value = guard.get("value")
        if (not isinstance(variable, str) or not variable.strip() or
                comparison not in ("eq", "ne", "lt", "le", "gt", "ge") or
                type(value) not in (int, float) or not math.isfinite(value)):
            raise ValueError(f"Invalid runtime graph guard on {instruction.get('node_id', '?')!r}.")
        fields.extend((_encode(variable), comparison, _real(value)))
    return (str(len(guards)), *fields) if guards else ()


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
    actor_names = {item.get("name") for item in entities if item.get("rigid_body")}
    for entity in entities:
        settings = dict(entity.get("physical_animation") or {})
        if not settings:
            continue
        joint_id = str(settings.get("joint_id") or "")
        if joint_id not in joint_ids:
            warnings.append(f"Physical-animation body {entity.get('name') or '?'} references unknown joint '{joint_id}'.")
            continue
        actor = str(settings.get("actor") or "").strip()
        if actor and (actor not in actor_names or actor == entity.get("name")):
            warnings.append(f"Physical-animation body {entity.get('name') or '?'} needs a distinct actor '{actor}' with a rigid body.")
            continue
        records.append("\t".join((
            "PHYSANIM", _encode(skeleton_id), _encode(joint_id), _encode(str(entity.get("name") or "")),
            _real(settings.get("pose_drive_strength", 0.8)), _real(settings.get("damping", 0.5)),
            _real(settings.get("maximum_force", 10000.0)), _real(settings.get("physics_blend", 1.0)),
            _real(settings.get("muscle_strength", 1.0)), _real(settings.get("ragdoll_weight", 1.0)),
            *((_encode(actor),) if actor else ()),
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
        if "foot_lock_slots" in (rig_graph.get("metadata") or {}):
            raise ValueError("The mapped skeleton is missing. Reopen Map Feet in Rigging & Retargeting.")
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
    metadata = rig_graph.get("metadata") or {}
    if "foot_lock_slots" in metadata:
        from tech_connector.game_engine.authoring.rigging_workspace_service import foot_lock_joint_ids

        mapped = foot_lock_joint_ids(rig_graph, metadata["foot_lock_slots"])
        records.append("\t".join(("FOOTMAP", _encode(skeleton_id), *map(_encode, mapped))))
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
            if (not source or frames <= 0 or not joint_ids or len(joint_ids) != len(set(joint_ids))
                    or not set(joint_ids).issubset(joints)):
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
    asset_directory = destination.parent / "RuntimeAssets" / "rig" / destination.stem
    active_targets: set[Path] = set()
    # The editable graph exports its original skin dictionaries. Rewrite
    # only the compiler's detached rows, never paths in the source document.
    rig_graph["skins"] = _rig_rows(rig_graph, "skins")
    for source_skin in rig_graph["skins"]:
        for field_name in _RIG_BLOB_FIELDS:
            key = str(source_skin.get(field_name) or "").removeprefix("blobs/")
            payload = blobs.get(key)
            if payload is None:
                continue
            asset_directory.mkdir(parents=True, exist_ok=True)
            content_digest = hashlib.sha256(payload).hexdigest()[:20]
            target = asset_directory / f"{content_digest}_{Path(key).name}"
            active_targets.add(target.resolve())
            if not target.is_file():
                temporary = target.with_suffix(target.suffix + ".tmp")
                temporary.write_bytes(payload)
                os.replace(temporary, target)
            logical_source = target.relative_to(destination.parent).as_posix()
            blobs[logical_source] = payload
            source_skin[field_name] = logical_source
    if asset_directory.is_dir():
        resolved_directory = asset_directory.resolve()
        for stale in asset_directory.iterdir():
            resolved = stale.resolve()
            if stale.is_file() and resolved.parent == resolved_directory and resolved not in active_targets:
                stale.unlink(missing_ok=True)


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


def _blend_shape_records(rig_graph: dict[str, Any], warnings: list[str]) -> list[str]:
    """Serialize sparse morph targets for native pre-skin deformation.

    The record preserves every authored in-between instead of baking the
    current face into the base mesh.  This keeps packaged players compatible
    with FACS controls and animation curves that change weights at runtime.
    """
    records: list[str] = []
    for deformer in _rig_rows(rig_graph, "deformers"):
        if str(deformer.get("type") or "") != "blend_shape":
            continue
        settings = dict(deformer.get("settings") or {})
        mesh_id = str(deformer.get("mesh_id") or "")
        vertex_count = max(0, int(settings.get("vertex_count", 0) or 0))
        weights = dict(settings.get("weights") or {})
        for raw_target in settings.get("targets") or ():
            if not isinstance(raw_target, dict):
                continue
            target = dict(raw_target)
            target_id = str(target.get("target_id") or target.get("name") or "")
            frames = [dict(frame) for frame in target.get("frames") or () if isinstance(frame, dict)]
            if not mesh_id or not target_id or not frames or vertex_count <= 0:
                warnings.append(f"Blend shape {target_id or '?'} is incomplete and was omitted from the runtime.")
                continue
            parts = [
                "MORPHTARGET", _encode(str(deformer.get("id") or "blend_shape")),
                _encode(target_id), _encode(mesh_id), str(vertex_count),
                repr(float(weights.get(target_id, weights.get(str(target.get("name") or ""), target.get("weight", 0.0))) or 0.0)),
                repr(float(target.get("minimum", -1.0))), repr(float(target.get("maximum", 1.0))),
                str(len(frames)),
            ]
            valid = True
            for frame in frames:
                deltas = dict(frame.get("deltas") or {})
                ordered: list[tuple[int, tuple[float, float, float]]] = []
                try:
                    for raw_index, raw_delta in deltas.items():
                        index = int(raw_index)
                        delta = tuple(float(axis) for axis in raw_delta)
                        if index < 0 or index >= vertex_count or len(delta) != 3 or not all(math.isfinite(axis) for axis in delta):
                            raise ValueError
                        ordered.append((index, delta))
                    frame_weight = float(frame.get("weight", 1.0))
                    if not math.isfinite(frame_weight) or abs(frame_weight) <= 1.0e-12:
                        raise ValueError
                except (TypeError, ValueError, OverflowError):
                    valid = False
                    break
                ordered.sort(key=lambda item: item[0])
                parts.extend((repr(frame_weight), str(len(ordered))))
                for index, delta in ordered:
                    parts.extend((str(index), repr(delta[0]), repr(delta[1]), repr(delta[2])))
            animation_keys: list[tuple[float, float]] = []
            if valid:
                try:
                    animation_keys = sorted(
                        (float(item[0]), float(item[1]))
                        for item in target.get("animation_keys") or ()
                    )
                    if (
                        any(not math.isfinite(value) for key in animation_keys for value in key)
                        or len({frame for frame, _value in animation_keys}) != len(animation_keys)
                        or len(animation_keys) > 4096
                    ):
                        raise ValueError
                except (TypeError, ValueError, OverflowError, IndexError):
                    valid = False
            if valid:
                parts.append(str(len(animation_keys)))
                for frame, value in animation_keys:
                    parts.extend((repr(frame), repr(value)))
                records.append("\t".join(parts))
            else:
                warnings.append(
                    f"Blend shape {target_id} contains invalid sparse deltas or animation keys "
                    "and was omitted from the runtime."
                )
    return records


def _facs_control_records(rig_graph: dict[str, Any], warnings: list[str]) -> list[str]:
    records: list[str] = []
    metadata = dict(rig_graph.get("metadata") or {})
    facial_rigs = dict(metadata.get("facial_rigs") or {})
    corrective_joint_map = {
        str(key): str(value) for key, value in dict(metadata.get("facial_corrective_joint_map") or {}).items()
        if str(key) and str(value)
    }
    for rig_key, raw_rig in facial_rigs.items():
        if not isinstance(raw_rig, dict):
            continue
        rig = dict(raw_rig)
        rig_id = str(rig.get("rig_id") or rig_key)
        deformer_id = str(rig.get("blend_shape_deformer_id") or "")
        for raw_control in rig.get("controls") or ():
            if not isinstance(raw_control, dict):
                continue
            control = dict(raw_control)
            control_id = str(control.get("control_id") or control.get("id") or "")
            outputs = [dict(item) for item in control.get("outputs") or () if isinstance(item, dict)]
            minimum = float(control.get("minimum", 0.0)); maximum = float(control.get("maximum", 1.0))
            if not rig_id or not deformer_id or not control_id or minimum >= maximum or not outputs:
                warnings.append(f"FACS control {control_id or '?'} is incomplete and was omitted from the runtime.")
                continue
            parts = ["FACSCONTROL", _encode(rig_id), _encode(deformer_id), _encode(control_id),
                     repr(minimum), repr(maximum), str(len(outputs))]
            valid = True
            for output in outputs:
                target = str(output.get("target") or "")
                scale = float(output.get("scale", 1.0)); combine = str(output.get("combine") or "add")
                if not target or not math.isfinite(scale) or combine not in {"add", "max", "replace"}:
                    valid = False; break
                parts.extend((_encode(target), repr(scale), combine))
            if valid:
                records.append("\t".join(parts))
            else:
                warnings.append(f"FACS control {control_id} has an invalid output and was omitted from the runtime.")
        joint_rig = dict(rig.get("corrective_joint_rig") or {})
        joint_ids = {
            str(row.get("joint_id") or row.get("id") or "")
            for row in joint_rig.get("joints") or () if isinstance(row, dict)
        }
        joint_lod_tiers = {
            str(key): max(0, min(2, int(value)))
            for key, value in dict(joint_rig.get("joint_lod_tiers") or {}).items()
        }
        for raw_driver in joint_rig.get("drivers") or ():
            if not isinstance(raw_driver, dict):
                continue
            driver = dict(raw_driver)
            control_id = str(driver.get("control_id") or driver.get("control") or "")
            joint_id = str(driver.get("joint_id") or driver.get("joint") or "")
            curve = str(driver.get("curve") or "smoothstep")
            try:
                translation = tuple(float(value) for value in driver.get("translation") or (0.0, 0.0, 0.0))
                rotation = tuple(float(value) for value in driver.get("rotation") or (0.0, 0.0, 0.0))
                scale = tuple(float(value) for value in driver.get("scale") or (0.0, 0.0, 0.0))
                weight = float(driver.get("weight", 1.0))
                valid = (
                    bool(rig_id and control_id and joint_id and joint_id in joint_ids)
                    and curve in {"linear", "smoothstep", "ease_in", "ease_out"}
                    and all(len(vector) == 3 and all(math.isfinite(value) for value in vector)
                            for vector in (translation, rotation, scale))
                    and math.isfinite(weight)
                )
            except (TypeError, ValueError, OverflowError):
                valid = False
            if not valid:
                warnings.append(f"Facial joint driver {driver.get('driver_id') or '?'} is invalid and was omitted from the runtime.")
                continue
            records.append("\t".join((
                "FACSJOINTDRIVER", _encode(rig_id), _encode(control_id),
                _encode(corrective_joint_map.get(joint_id, joint_id)),
                *(repr(value) for value in (*translation, *rotation, *scale)), repr(weight), curve,
                str(joint_lod_tiers.get(joint_id, 2)),
            )))
        oral_profile = dict(rig.get("oral_cavity_profile") or {})
        tongue_joint_ids = [
            corrective_joint_map.get(str(row.get("joint_id") or row.get("id") or ""),
                                     str(row.get("joint_id") or row.get("id") or ""))
            for row in joint_rig.get("joints") or () if isinstance(row, dict)
            and str(row.get("region") or "").casefold() == "tongue"
            and str(row.get("joint_id") or row.get("id") or "")
        ]
        if tongue_joint_ids:
            try:
                from tech_connector.game_engine.authoring.facial_performance_service import (
                    resolve_oral_cavity_profile,
                )
                oral = resolve_oral_cavity_profile(oral_profile)
                records.append("\t".join((
                    "ORALCAVITY", _encode(rig_id), repr(oral["cavity_width_m"]),
                    repr(oral["cavity_height_m"]), repr(oral["cavity_depth_m"]),
                    repr(oral["minimum_clearance_m"]), str(len(tongue_joint_ids)),
                    *(_encode(value) for value in tongue_joint_ids),
                )))
            except (TypeError, ValueError):
                warnings.append(f"Facial rig {rig_id} has an invalid oral cavity profile and it was omitted.")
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
    compiled = compiled_receipt or compile_tcscene_for_runtime(
        scene_path, output / "Content" / "main.tcruntime", _mask_kernels=_player_supports_mask_kernels(executable),
    )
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
        scene_path, output / "Content" / "main.tcruntime", _mask_kernels=False,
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
        scene_path, output / "Content" / "main.tcruntime", _mask_kernels=False,
    )
    expected_manifest = (output / "Content" / "main.tcruntime").resolve()
    expected_scene = Path(scene_path).expanduser().resolve()
    if compiled.scene.resolve() != expected_scene:
        raise ValueError("A resumed package checkpoint belongs to a different source scene.")
    if compiled.runtime_manifest.resolve() != expected_manifest or not compiled.runtime_manifest.is_file():
        raise ValueError("A resumed package requires the compiled runtime manifest in the selected build output.")
    _collect_player_assets(compiled.runtime_manifest, output)
    asset_validation = validate_packaged_assets(compiled.runtime_manifest, output)

    # Some managed Windows workstations deny compiler child processes access to
    # the shared user temp directory.  Keep Android's native intermediate tree
    # beside the selected package output so the NDK, CMake, and Ninja all work
    # within the same explicitly writable project boundary.  TemporaryDirectory
    # still guarantees cleanup after artifacts have been copied into the bundle.
    with tempfile.TemporaryDirectory(prefix=".tc_android_build_", dir=output) as temporary:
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
        scene_path, output / "Content" / "main.tcruntime", _mask_kernels=False,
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
    """Return a defensive copy of the cached host toolchain capability probe."""

    return copy.deepcopy(_runtime_platform_capabilities_cached(str(platform_name or "")))


@lru_cache(maxsize=8)
def _runtime_platform_capabilities_cached(platform_name: str = "") -> dict[str, Any]:
    """Report shipped runtime support without implying unimplemented renderer backends."""
    current = _host_runtime_target(platform_name or None)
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
                "renderer": "Direct3D 11 / Direct3D 12" if windows_native else "none",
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
            "Packaged graphical builds currently target Windows through Direct3D 11 and Direct3D 12 via D3D11On12.",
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
    scripted_input: bool = False, scripted_ragdoll: bool = False, renderer: str = DEFAULT_RENDERER,
) -> dict[str, Any]:
    """Require hardware frames from the requested Windows player backend."""
    renderer = player_renderer(renderer)
    output = Path(output_directory).expanduser().resolve()
    executable = output / "TCPlayer.exe"
    manifest = output / "Content" / "main.tcruntime"
    profile = output / "Content" / "windowed-validation-profile.jsonl"
    screenshot = output / "Content" / "windowed-validation.bmp"
    debug_snapshot = output / "Content" / "windowed-debug-snapshot.json"
    if not executable.is_file() or not manifest.is_file():
        raise FileNotFoundError("Windowed validation requires TCPlayer.exe and Content/main.tcruntime.")
    if os.name != "nt":
        raise RuntimeError("Windowed GPU validation requires a Windows host.")
    frame_count = max(3, int(frames))
    warmup_frames = 15
    total_frames = frame_count + warmup_frames
    profile.unlink(missing_ok=True)
    screenshot.unlink(missing_ok=True)
    debug_snapshot.unlink(missing_ok=True)
    arguments = [
        str(executable), "--scene", str(manifest), "--renderer", renderer, "--require-renderer",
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
        raise RuntimeError(f"Windowed {renderer} validation failed (exit {completed.returncode}).\n{diagnostic[-2000:]}")
    summary = summarize_player_profile(profile, warmup_frames=warmup_frames)
    rows = summary["frame_profiles"]
    if len(rows) < frame_count or summary["diagnostics"]:
        raise RuntimeError("Windowed player did not produce clean profiles for every requested frame.")
    if not all("gpu_ms" in row and int(row.get("render_width", 0)) > 0 and int(row.get("render_height", 0)) > 0 for row in rows):
        raise RuntimeError("Windowed player did not report an active GPU renderer on every frame.")
    adapters = {checked_adapter(row, renderer) for row in rows}
    if len(adapters) != 1:
        raise RuntimeError("Graphics adapter changed during windowed validation.")
    if not screenshot.is_file() or screenshot.stat().st_size <= 54:
        raise RuntimeError("Windowed player did not capture a valid rendered BMP frame.")
    with screenshot.open("rb") as stream:
        if stream.read(2) != b"BM":
            raise RuntimeError("Windowed player did not capture a valid rendered BMP frame.")
    return {
        "status": "passed", "renderer": renderer, "adapter": adapters.pop(), "frames": len(rows),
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


def _profile_lines(path: Path, tail_bytes: int = 0):
    """Stream complete rows, optionally starting in a bounded live display window."""
    if not path.is_file():
        return
    with path.open("rb") as stream:
        if tail_bytes > 0 and os.fstat(stream.fileno()).st_size > tail_bytes:
            # Probe the preceding byte so an aligned complete row is retained.
            stream.seek(-tail_bytes - 1, os.SEEK_END)
            if stream.read(1) != b"\n":
                stream.readline()
        for raw in stream:
            yield raw.decode("utf-8", errors="replace").rstrip("\r\n")


_PROFILE_METRICS = {
    "frame": "frame_ms", "graph": "graph_ms", "groom_simulation": "groom_simulation_ms",
    "event_compaction": "event_compaction_ms", "physics": "physics_ms", "gpu": "gpu_ms",
    "gpu_work": "gpu_work_estimate_ms", "frame_interval": "frame_interval_ms",
    "render_wall": "render_wall_ms", "present_wall": "present_wall_ms",
}
_POSITIVE_TIMINGS = frozenset(("frame_ms", "frame_interval_ms", "gpu_ms", "gpu_work_estimate_ms"))


def _timing_summary(samples: array) -> dict[str, float]:
    if not samples:
        return {"average_ms": 0.0, "p95_ms": 0.0, "maximum_ms": 0.0}
    values = sorted(samples)
    return {
        "average_ms": sum(values) / len(values),
        "p95_ms": values[(95 * len(values) - 1) // 100],
        "maximum_ms": values[-1],
    }


def summarize_player_profile(
    profile_path: str | Path, *, warmup_frames: int = 0, tail_bytes: int = 0, compact: bool = False,
) -> dict[str, Any]:
    """Read exact percentiles. Only live views use a tail. History can discard raw frame objects."""
    warmup = max(0, int(warmup_frames))
    malformed = discontinuities = invalid_frames = discarded = frames = 0
    last_frame = None
    frame_profiles: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    graph_trace: list[str] = []
    renderer = {"gpu_adapter_name": "", "gpu_dedicated_video_memory_bytes": 0,
                "renderer": "", "renderer_backend": "", "feature_level": ""}
    # Each stored number takes eight bytes. Keep the raw GPU duration and
    # Present-adjusted work estimate separate even when only one was measured.
    samples = {name: array("d") for name in _PROFILE_METRICS.values()}
    fx = array("d")
    for line in _profile_lines(Path(profile_path), tail_bytes):
        if not line.startswith("{"):
            stripped = line.strip()
            if stripped:
                bucket = graph_trace if stripped.startswith("OK ") else diagnostics
                if not compact or len(bucket) < 10:
                    bucket.append(stripped[:240] if compact else stripped)
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            malformed += 1
            if not compact or len(diagnostics) < 10:
                diagnostics.append(f"Malformed profile row: {line[:240]}")
            continue
        if not isinstance(row, dict) or row.get("type") != "frame":
            continue
        frame = row.get("frame")
        if type(frame) is int:
            if last_frame is not None and frame != last_frame + 1:
                discontinuities += 1
            last_frame = frame
        if discarded < warmup:
            discarded += 1
            continue
        frames += 1
        if type(frame) is not int or frame < 0:
            invalid_frames += 1
        if not compact:
            frame_profiles.append(row)
        else:
            for field in renderer:
                if row.get(field) not in (None, ""):
                    renderer[field] = row[field]
        for name, series in samples.items():
            value = row.get(name)
            if (type(value) in (int, float) and 0 <= value < math.inf
                    and (value > 0 or name not in _POSITIVE_TIMINGS)):
                series.append(value)
        effect = row.get("effects")
        duration = effect.get("simulation_ms") if isinstance(effect, dict) else None
        if type(duration) in (int, float) and 0 <= duration < math.inf:
            fx.append(duration)
    counts = {name: len(values) for name, values in samples.items()}
    if fx:
        counts["simulation_ms"] = len(fx)
    return {
        "frames": frames,
        "warmup_frames": discarded,
        "sample_counts": counts,
        "malformed_rows": malformed,
        "frame_discontinuities": discontinuities,
        "invalid_frame_numbers": invalid_frames,
        **{label: _timing_summary(samples[name]) for label, name in _PROFILE_METRICS.items()},
        **({"fx_simulation": _timing_summary(fx)} if fx else {}),
        "diagnostics": diagnostics,
        "graph_trace": graph_trace,
        **({"renderer": renderer} if compact else {"frame_profiles": frame_profiles}),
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
    document: Any | None = None,
    blobs: Mapping[str, bytes | bytearray | memoryview] | None = None,
    snapshot_key: str = "",
    renderer: str | None = None,
) -> PlayInEditorSession:
    """Launch PIE through the standalone player executable, never an editor-only loop."""

    launch_started = time.perf_counter()
    flags = ["--renderer", player_renderer(renderer), "--require-renderer"] if renderer is not None else []
    executable = _resolve_player_executable(player_executable)
    resolved_at = time.perf_counter()
    workspace = Path(working_directory).expanduser().resolve() if working_directory else Path(scene_path).resolve().parent / ".tech_connector" / "pie"
    workspace.mkdir(parents=True, exist_ok=True)
    if document is None:
        receipt = _compile_pie_runtime_if_changed(
            scene_path, workspace / "current.tcruntime", player_executable=executable,
        )
    else:
        receipt = _compile_pie_document_if_changed(
            scene_path, workspace / "current-snapshot.tcruntime", document=document, blobs=blobs,
            snapshot_key=snapshot_key, player_executable=executable,
        )
    compiled_at = time.perf_counter()
    profile_log = workspace / "runtime-profile.jsonl"
    profile_log.unlink(missing_ok=True)
    process = subprocess.Popen(
        [str(executable), "--scene", str(receipt.runtime_manifest), "--pie", "--log", str(profile_log), *flags],
        cwd=executable.parent,
        text=True,
    )
    started_at = time.perf_counter()
    return PlayInEditorSession(
        process=process, receipt=receipt, profile_log=profile_log,
        startup_timings={
            "player_discovery_ms": (resolved_at - launch_started) * 1000.0,
            "scene_compile_ms": (compiled_at - resolved_at) * 1000.0,
            "process_start_ms": (started_at - compiled_at) * 1000.0,
            "total_ms": (started_at - launch_started) * 1000.0,
        },
    )


# Invalidate both persisted cache paths when compiled runtime behavior changes.
_PIE_COMPILE_CACHE = "tech_connector.pie_compile_cache.v7"
_PIE_SNAPSHOT_CACHE = "tech_connector.pie_snapshot_cache.v7"


def _compile_pie_runtime_if_changed(
    scene_path: str | Path,
    runtime_manifest: str | Path,
    *, player_executable: str | Path | None = None,
) -> PlayerBuildReceipt:
    """Reuse a verified PIE snapshot while the scene and its source assets are unchanged.

    Starting the standalone player should be nearly immediate after the first
    compile.  Previously every click on Play repeated archive loading, mesh
    extraction, graph compilation, and asset hashing even when the editor had
    not changed a byte.
    """

    scene = Path(scene_path).expanduser().resolve()
    manifest = Path(runtime_manifest).expanduser().resolve()
    cache_path = manifest.with_suffix(manifest.suffix + ".cache.json")
    cached = _read_pie_compile_cache(cache_path)
    kernels = _player_supports_mask_kernels(player_executable)
    if manifest.is_file() and cached.get("mask_kernels") is kernels and _pie_compile_cache_matches(cached, scene):
        receipt_data = dict(cached.get("receipt") or {})
        return PlayerBuildReceipt(
            scene=scene,
            runtime_manifest=manifest,
            assets=tuple(str(value) for value in receipt_data.get("assets") or ()),
            entities=int(receipt_data.get("entities") or 0),
            graph_operations=int(receipt_data.get("graph_operations") or 0),
            warnings=tuple(str(value) for value in receipt_data.get("warnings") or ()),
            validation=dict(receipt_data.get("validation") or {}),
        )

    effects: dict[str, dict[str, str]] = {}
    materials: dict[str, dict[str, str]] = {}
    receipt = compile_tcscene_for_runtime(
        scene, manifest, _pie_fast=True, _pie_effect_sources=effects, _pie_material_sources=materials,
        _mask_kernels=kernels,
    )
    payload = {
        "schema": _PIE_COMPILE_CACHE,
        "mask_kernels": kernels,
        "materials": materials,
        "effects": effects,
        "scene": _file_cache_signature(scene),
        "dependencies": _runtime_manifest_dependency_signatures(manifest),
        "receipt": receipt.to_dict(),
    }
    temporary = cache_path.with_suffix(cache_path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(cache_path)
    return receipt


def _pie_effect_bindings(document: Any, blobs: Mapping[str, bytes | bytearray | memoryview] | None = None) -> str:
    """Editor revision counters can repeat after reopening a level."""
    metadata = getattr(document, "metadata", {})
    runtime = metadata.get("runtime_world") or {}
    bindings = [
        (actor.get("name"), actor.get("transform"), actor.get("participation"), component)
        for actor in runtime.get("entities") or () if isinstance(actor, dict)
        for component in actor.get("components") or ()
        if isinstance(component, dict) and component.get("type") == "effect"
    ]
    events = [(phase, node) for phase, node in _runtime_graphs(metadata, runtime)
              if node.get("operation") == "presentation.event_fx"]
    bindings.extend((actor.get("name"), actor.get("surface_source"), actor.get("render"))
                    for actor in runtime.get("entities") or ()
                    if isinstance(actor, dict) and ("surface_source" in actor or
                        any(k in (actor.get("render") or {}) for k in
                            ("surface_detail", "material_animation", "material_layers"))))
    # A dirty document can keep the same revision and path while embedded
    # fields change. Hash just the geometry and volume bytes that reach PIE.
    embedded = blobs or {}
    digests = {}

    def source_hash(key):
        if key not in digests:
            payload = embedded.get(key)
            digests[key] = hashlib.sha256(payload).hexdigest() if payload is not None else None
        return digests[key]

    if "scientific_volume" in runtime:
        from .volume_playback import BLOB
        bindings.append(("scientific_volume", runtime["scientific_volume"], source_hash(BLOB)))
    for actor in runtime.get("entities") or ():
        if not isinstance(actor, dict):
            continue
        collider = actor.get("collider") or {}
        if "terrain_wave" not in collider and "mesh_deformers" not in actor:
            continue
        source = str(collider.get("collision_asset", ""))
        digest = source_hash(source[6:]) if source.startswith("blobs/") else None
        bindings.append(("deformable", actor.get("name"), actor.get("transform"), actor.get("participation"),
                         actor.get("render"), collider, actor.get("mesh_deformers"), digest))
    if not bindings and not events:
        return ""
    data = [bindings, events, runtime.get("presentation_event_bindings"), runtime.get("assets")]
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _compile_pie_document_if_changed(
    scene_path: str | Path,
    runtime_manifest: str | Path,
    *,
    document: Any,
    blobs: Mapping[str, bytes | bytearray | memoryview] | None = None,
    snapshot_key: str = "",
    player_executable: str | Path | None = None,
) -> PlayerBuildReceipt:
    """Reuse a compiled unsaved PIE revision without serializing the editor archive."""

    scene = Path(scene_path).expanduser().resolve()
    manifest = Path(runtime_manifest).expanduser().resolve()
    cache_path = manifest.with_suffix(manifest.suffix + ".snapshot-cache.json")
    key = str(snapshot_key or "")
    kernels = _player_supports_mask_kernels(player_executable)
    bindings = _pie_effect_bindings(document, blobs) if key else ""
    cached = _read_pie_compile_cache(cache_path)
    if (
        key and manifest.is_file()
        and cached.get("schema") == _PIE_SNAPSHOT_CACHE
        and cached.get("mask_kernels") is kernels
        and str(cached.get("snapshot_key") or "") == key
        and cached.get("effect_bindings") == bindings
        and dict(cached.get("scene") or {}) == _file_cache_signature(scene)
        and _pie_dependencies_match(cached, scene)
    ):
        return _cached_player_build_receipt(scene, manifest, cached)

    effects: dict[str, dict[str, str]] = {}
    materials: dict[str, dict[str, str]] = {}
    receipt = compile_tcscene_for_runtime(
        scene, manifest, _document=document, _blobs=blobs, _pie_fast=True, _pie_effect_sources=effects,
        _pie_material_sources=materials, _mask_kernels=kernels,
    )
    if key:
        payload = {
            "schema": _PIE_SNAPSHOT_CACHE,
            "mask_kernels": kernels,
            "materials": materials,
            "effects": effects,
            "effect_bindings": bindings,
            "snapshot_key": key,
            "scene": _file_cache_signature(scene),
            "dependencies": _runtime_manifest_dependency_signatures(manifest),
            "receipt": receipt.to_dict(),
        }
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache_path.with_suffix(cache_path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(cache_path)
    return receipt


def _read_pie_compile_cache(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _file_cache_signature(path: Path) -> dict[str, Any]:
    try:
        stat = path.stat()
    except OSError:
        return {"path": str(path), "missing": True}
    return {
        "path": str(path.resolve()),
        "size": int(stat.st_size),
        "mtime_ns": int(stat.st_mtime_ns),
    }


def _runtime_manifest_dependency_signatures(manifest: Path) -> list[dict[str, Any]]:
    signatures: list[dict[str, Any]] = []
    try:
        lines = manifest.read_text(encoding="utf-8").splitlines()
    except OSError:
        return signatures
    compiler_seen = False
    for line in lines:
        if line.startswith(("LAYER_SHADER_V1\t", "LAYER_KERNEL_V1\t")) and not compiler_seen:
            from ..rendering.material_shader import compiler_path
            signatures.append(_file_cache_signature(compiler_path()))
            compiler_seen = True
        if not line.startswith("ASSET\t"):
            continue
        row = line.split("\t")
        if len(row) != 5:
            continue
        source = _decode(row[3])
        if not source or source.startswith("builtin:"):
            continue
        candidate = Path(source)
        if not candidate.is_absolute():
            candidate = manifest.parent / candidate
        if candidate.exists():
            signatures.append(_file_cache_signature(candidate.resolve()))
            if row[2] == "vehicle_rig":
                signatures.append(_file_cache_signature(Path(str(candidate) + ".tcmeta")))
    return signatures


def _pie_compile_cache_matches(payload: dict[str, Any], scene: Path) -> bool:
    if payload.get("schema") != _PIE_COMPILE_CACHE:
        return False
    if dict(payload.get("scene") or {}) != _file_cache_signature(scene):
        return False
    return _pie_dependencies_match(payload, scene)


def _pie_dependencies_match(payload: Mapping[str, Any], scene: Path) -> bool:
    dependencies = payload.get("dependencies")
    if not isinstance(dependencies, list):
        return False
    from .player_effect_records import effect_sources_match

    from ..authoring.material_assignment import material_sources_match

    if not material_sources_match(scene, payload.get("materials")):
        return False
    if not effect_sources_match(scene, payload.get("effects")):
        return False
    return all(
        isinstance(signature, dict)
        and signature == _file_cache_signature(Path(str(signature.get("path") or "")))
        for signature in dependencies
    )


def _cached_player_build_receipt(
    scene: Path, manifest: Path, payload: Mapping[str, Any],
) -> PlayerBuildReceipt:
    receipt_data = dict(payload.get("receipt") or {})
    return PlayerBuildReceipt(
        scene=scene, runtime_manifest=manifest,
        assets=tuple(str(value) for value in receipt_data.get("assets") or ()),
        entities=int(receipt_data.get("entities") or 0),
        graph_operations=int(receipt_data.get("graph_operations") or 0),
        warnings=tuple(str(value) for value in receipt_data.get("warnings") or ()),
        validation=dict(receipt_data.get("validation") or {}),
    )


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


def _runtime_groom_entities(
    runtime: Mapping[str, Any], scene_source: Path, destination: Path,
    blobs: dict[str, bytes], rig_graph: dict[str, Any], *, existing_names: set[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Materialize qualified Groom streams as native-player OBJ geometry.

    Native rendering already has a hardened OBJ ingestion path. Converting the
    cooked, integrity-checked streams here keeps package loading bounded and
    avoids teaching the player to parse authoring JSON. Generated files are
    content-addressed, so repeated PIE launches do not rewrite unchanged hair.
    """

    from tech_connector.game_engine.assets.groom_asset_service import decode_groom_runtime_payload

    entities: list[dict[str, Any]] = []
    warnings: list[str] = []
    generated_directory = destination.parent / ".tc_grooms" / destination.stem
    active_obj_paths: set[Path] = set()
    active_skin_sidecars: set[Path] = set()
    for index, raw in enumerate(runtime.get("grooms") or ()):
        descriptor = dict(raw or {})
        name = str(descriptor.get("name") or descriptor.get("id") or f"Groom{index + 1}")
        if name in existing_names:
            raise ValueError(f"Runtime Groom name conflicts with an existing entity: {name!r}.")
        source_text = str(descriptor.get("source") or "").strip()
        if not source_text:
            raise ValueError(f"Runtime Groom {name!r} needs a cooked Groom source.")
        blob_key = source_text.removeprefix("blobs/")
        payload = blobs.get(blob_key)
        source_path = Path(source_text)
        if payload is None:
            if not source_path.is_absolute():
                source_path = (scene_source.parent / source_path).resolve()
            if not source_path.is_file():
                raise FileNotFoundError(f"Runtime Groom source does not exist: {source_path}")
            payload = source_path.read_bytes()
        decoded = decode_groom_runtime_payload(payload)
        binding_payload = b""
        binding_properties: dict[str, Any] = {}
        binding_source_text = str(descriptor.get("binding_source") or "").strip()
        if binding_source_text:
            binding_blob_key = binding_source_text.removeprefix("blobs/")
            binding_payload = bytes(blobs.get(binding_blob_key) or b"")
            if not binding_payload:
                binding_path = Path(binding_source_text)
                if not binding_path.is_absolute():
                    binding_path = (scene_source.parent / binding_path).resolve()
                if not binding_path.is_file():
                    raise FileNotFoundError(f"Runtime Groom binding source does not exist: {binding_path}")
                binding_payload = binding_path.read_bytes()
            binding_properties = _apply_groom_root_binding(decoded, binding_payload, name)
        summary = dict(decoded["metadata"].get("geometry") or {})
        if not bool(summary.get("geometry_complete")):
            raise ValueError(
                f"Runtime Groom {name!r} contains counts or metadata but no complete playable geometry."
            )
        geometry = dict(decoded["geometry"])
        requested = str(descriptor.get("representation") or "auto").strip().casefold()
        if requested not in {"auto", "strands", "cards", "mesh"}:
            raise ValueError(f"Runtime Groom {name!r} representation must be auto, strands, cards, or mesh.")
        available = {
            "strands": bool(geometry.get("strands")),
            "cards": bool(geometry.get("cards")),
            "mesh": bool(geometry.get("meshes")),
        }
        metadata = dict(decoded.get("metadata") or {})
        groom_groups = [dict(group or {}) for group in dict(metadata.get("properties") or {}).get("groups") or ()]
        simulated_groups = [
            group for group in groom_groups
            if bool(dict(group.get("simulation") or {}).get("enabled", False))
        ]
        platform = str(metadata.get("platform") or "desktop").casefold()
        quality = str(metadata.get("quality") or "high").casefold()
        constrained = platform in {"android", "ios", "mobile", "web", "webgl"}
        representations: list[tuple[str, float, float]] = []
        if requested != "auto":
            if not available[requested]:
                raise ValueError(f"Runtime Groom {name!r} has no {requested} geometry.")
            representations.append((requested, 0.0, float(descriptor.get("maximum_draw_distance", 0.0))))
        elif constrained or quality in {"medium", "balanced"}:
            if available["cards"]:
                representations.append(("cards", 0.0, 18.0 if available["mesh"] else 0.0))
            if available["mesh"]:
                representations.append(("mesh", 18.0 if available["cards"] else 0.0, 0.0))
        elif quality in {"low", "minimum"}:
            fallback = "mesh" if available["mesh"] else "cards" if available["cards"] else "strands"
            representations.append((fallback, 0.0, 0.0))
        else:
            if available["strands"]:
                representations.append(("strands", 0.0, 6.0 if available["cards"] or available["mesh"] else 0.0))
            if available["cards"]:
                representations.append(("cards", 6.0 if available["strands"] else 0.0, 20.0 if available["mesh"] else 0.0))
            if available["mesh"]:
                representations.append(("mesh", 20.0 if available["cards"] else 6.0 if available["strands"] else 0.0, 0.0))
        if not representations:
            raise ValueError(f"Runtime Groom {name!r} has no representation supported by its platform and quality.")
        material = dict(descriptor.get("material") or {})
        generated_directory.mkdir(parents=True, exist_ok=True)
        collision_sdfs, collision_sdf_paths = _materialize_groom_collision_sdfs(
            descriptor, destination, blobs, name,
        )
        active_skin_sidecars.update(collision_sdf_paths)
        curve_indices_by_group: dict[str, list[int]] = {}
        curve_cursor = 0
        for row in geometry.get("strands") or ():
            group_name = str(row.get("group") or "")
            curve_count = len(row.get("curves") or ())
            curve_indices_by_group[group_name] = list(range(curve_cursor, curve_cursor + curve_count))
            curve_cursor += curve_count
        emitted_entity_count = 0
        for lod_index, (representation, minimum_distance, maximum_distance) in enumerate(representations):
            batches: list[tuple[str, dict[str, Any], dict[str, Any] | None, list[int]]] = [
                ("", decoded, simulated_groups[0] if len(groom_groups) == 1 and simulated_groups else None,
                 list(range(curve_cursor))),
            ]
            if representation == "strands" and simulated_groups:
                simulated_names = {str(group.get("name") or "") for group in simulated_groups}
                batches = []
                strand_rows = {
                    str(row.get("group") or ""): dict(row)
                    for row in geometry.get("strands") or ()
                }
                for group in simulated_groups:
                    group_name = str(group.get("name") or "")
                    row = strand_rows.get(group_name)
                    global_indices = curve_indices_by_group.get(group_name, [])
                    if row is None or not global_indices:
                        continue
                    simulation = dict(group.get("simulation") or {})
                    clusters = _groom_curve_clusters(
                        list(row.get("curves") or ()), int(simulation.get("cluster_count", 1) or 1),
                    )
                    for cluster_index, local_indices in enumerate(clusters):
                        batch_name = (
                            "" if len(simulated_groups) == 1 and len(groom_groups) == 1 and len(clusters) == 1
                            else group_name if len(clusters) == 1
                            else f"{group_name}_C{cluster_index + 1}"
                        )
                        batches.append((
                            batch_name,
                            _groom_curve_subset(decoded, group_name, local_indices),
                            group,
                            [global_indices[index] for index in local_indices],
                        ))
                static_names = [
                    group_name for group_name in curve_indices_by_group
                    if group_name not in simulated_names
                ]
                if static_names:
                    batches.append(("Static", _groom_group_subset(decoded, set(static_names)), None, [
                        index for group_name in static_names for index in curve_indices_by_group[group_name]
                    ]))
            if len(batches) > 16:
                raise ValueError(f"Runtime Groom {name!r} exceeds the 16 bounded strand simulation batches.")
            for batch_name, batch_decoded, simulation_group, curve_indices in batches:
                obj_text = _groom_obj_text(batch_decoded, representation)
                digest = hashlib.sha256(
                    bytes(payload) + b"\0" + binding_payload + b"\0" + representation.encode("ascii")
                    + b"\0" + batch_name.encode("utf-8")
                ).hexdigest()[:24]
                obj_path = generated_directory / f"{digest}.obj"
                active_obj_paths.add(obj_path.resolve())
                if not obj_path.is_file():
                    temporary = obj_path.with_suffix(".tmp")
                    temporary.write_text(obj_text, encoding="utf-8")
                    os.replace(temporary, obj_path)
                if emitted_entity_count == 0:
                    entity_name = name
                elif representation == "strands" and batch_name:
                    safe_group = "".join(character if character.isalnum() else "_" for character in batch_name).strip("_") or "Group"
                    entity_name = f"{name}__Group_{safe_group}"
                else:
                    entity_name = f"{name}__LOD{lod_index}_{representation}"
                emitted_entity_count += 1
                if entity_name in existing_names:
                    raise ValueError(f"Runtime Groom LOD name conflicts with an existing entity: {entity_name!r}.")
                entities.append({
                    "name": entity_name, "role": "groom",
                    "transform": dict(descriptor.get("transform") or {}),
                    "render": {
                        "mesh": str(obj_path),
                        "material": str(material.get("material") or "builtin:hair_fiber"),
                        "base_color": material.get("base_color", [0.08, 0.03, 0.012]),
                        "roughness": float(material.get("roughness", 0.34)),
                        "sheen": float(material.get("sheen", 0.65)),
                        "anisotropy": float(material.get("anisotropy", 0.8)),
                        "transmission": float(material.get("transmission", 0.12)),
                        "shading_model": "hair", "surface_role": "hair",
                        "casts_shadow": bool(material.get("casts_shadow", True)),
                        "minimum_draw_distance": minimum_distance,
                        "maximum_draw_distance": maximum_distance,
                    },
                })
                if representation == "strands" and simulation_group is not None:
                    simulation = dict(simulation_group.get("simulation") or {})
                    strand_tips = [
                        tuple(float(value) for value in curve[-1])
                        for row in dict(batch_decoded.get("geometry") or {}).get("strands") or ()
                        for curve in row.get("curves") or () if curve
                    ]
                    representative_tip = [
                        sum(point[axis] for point in strand_tips) / len(strand_tips)
                        for axis in range(3)
                    ] if strand_tips else [0.0, 0.0, 0.0]
                    entities[-1]["groom_simulation"] = {
                        "enabled": True,
                        "solver": str(simulation.get("solver") or "angular_spring"),
                        "bend_stiffness": float(simulation.get("bend_stiffness", 0.12)),
                        "damping": float(simulation.get("damping", 0.12)),
                        "gravity_scale": float(simulation.get("gravity_scale", descriptor.get("gravity_scale", 0.12))),
                        "maximum_displacement": float(simulation.get("maximum_displacement", descriptor.get("maximum_displacement", 0.18))),
                        "collision_radius": float(simulation.get("collision_radius", descriptor.get("collision_radius", 0.08))),
                        "representative_tip": representative_tip,
                        "collision_spheres": [dict(row or {}) for row in descriptor.get("collision_spheres") or ()],
                        "collision_sdfs": [dict(row) for row in collision_sdfs],
                    }
                if representation == "strands" and binding_properties.get("root_influences"):
                    source_roots = [dict(row or {}) for row in binding_properties.get("root_influences") or ()]
                    batch_binding = dict(binding_properties)
                    batch_binding["root_influences"] = [
                        {**source_roots[source_index], "root": local_index}
                        for local_index, source_index in enumerate(curve_indices)
                    ]
                    skin_binding, skin_sidecars = _materialize_groom_skin_binding(
                        batch_decoded, obj_text, batch_binding, entity_name, destination, blobs, rig_graph,
                    )
                    entities[-1]["render"]["skin_binding"] = skin_binding
                    active_skin_sidecars.update(skin_sidecars)
                attachment = descriptor.get("attachment")
                if attachment:
                    entities[-1]["attachment"] = dict(attachment)
                existing_names.add(entity_name)
                warnings.append(
                    f"Runtime Groom {name!r}"
                    + (f" group {batch_name!r}" if batch_name else "")
                    + f" uses {representation} from {minimum_distance:g}m"
                    + (f" to {maximum_distance:g}m." if maximum_distance > 0.0 else " onward.")
                )
    if generated_directory.is_dir():
        generated_root = generated_directory.resolve()
        for cached in generated_directory.glob("*.obj"):
            resolved = cached.resolve()
            if resolved.parent == generated_root and resolved not in active_obj_paths:
                resolved.unlink(missing_ok=True)
        # One-time cleanup for the pre-namespaced cache layout. Only direct
        # generated OBJ children are eligible; other manifests' subfolders are
        # never touched.
        legacy_root = generated_directory.parent.resolve()
        for legacy in generated_directory.parent.glob("*.obj"):
            resolved = legacy.resolve()
            if resolved.parent == legacy_root:
                resolved.unlink(missing_ok=True)
    skin_directory = destination.parent / "RuntimeAssets" / "grooms" / destination.stem
    if skin_directory.is_dir():
        resolved_skin_directory = skin_directory.resolve()
        for stale in skin_directory.iterdir():
            resolved = stale.resolve()
            if stale.is_file() and resolved.parent == resolved_skin_directory and resolved not in active_skin_sidecars:
                stale.unlink(missing_ok=True)
        legacy_skin_root = (destination.parent / "RuntimeAssets").resolve()
        for legacy in legacy_skin_root.glob("groom_*"):
            resolved = legacy.resolve()
            if legacy.is_file() and resolved.parent == legacy_skin_root and legacy.suffix in {".f32", ".u32"}:
                legacy.unlink(missing_ok=True)
    return entities, warnings


def _apply_groom_root_binding(
    decoded: dict[str, Any], payload: bytes, groom_name: str,
) -> dict[str, Any]:
    try:
        binding = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Runtime Groom {groom_name!r} binding is not valid cooked JSON.") from exc
    if binding.get("schema") != "tech_connector.groom_binding_runtime.v1":
        raise ValueError(f"Runtime Groom {groom_name!r} binding schema is unsupported.")
    properties = dict(binding.get("properties") or {})
    projections = sorted(
        (dict(row or {}) for row in properties.get("root_projections") or ()),
        key=lambda row: int(row.get("root", 0)),
    )
    curves = [
        curve
        for group in dict(decoded.get("geometry") or {}).get("strands") or ()
        for curve in group.get("curves") or ()
    ]
    if len(projections) != len(curves):
        raise ValueError(
            f"Runtime Groom {groom_name!r} binding has {len(projections)} roots for {len(curves)} curves."
        )
    for index, (projection, curve) in enumerate(zip(projections, curves)):
        if int(projection.get("root", -1)) != index or not curve:
            raise ValueError(f"Runtime Groom {groom_name!r} binding roots are not contiguous.")
        surface = projection.get("surface_position")
        if not isinstance(surface, (list, tuple)) or len(surface) != 3:
            raise ValueError(f"Runtime Groom {groom_name!r} binding root {index} has no surface position.")
        target = [float(value) for value in surface]
        if not all(math.isfinite(value) for value in target):
            raise ValueError(f"Runtime Groom {groom_name!r} binding root {index} is non-finite.")
        delta = [target[axis] - float(curve[0][axis]) for axis in range(3)]
        for point in curve:
            for axis in range(3):
                point[axis] = float(point[axis]) + delta[axis]
    return properties


def _materialize_groom_collision_sdfs(
    descriptor: Mapping[str, Any], destination: Path, blobs: dict[str, bytes], groom_name: str,
) -> tuple[list[dict[str, Any]], set[Path]]:
    rows = [dict(row or {}) for row in descriptor.get("collision_sdfs") or ()]
    if len(rows) > 4:
        raise ValueError(f"Runtime Groom {groom_name!r} supports at most four sampled collision SDFs.")
    output: list[dict[str, Any]] = []
    paths: set[Path] = set()
    asset_directory = destination.parent / "RuntimeAssets" / "grooms" / destination.stem
    asset_directory.mkdir(parents=True, exist_ok=True)
    for index, row in enumerate(rows):
        center = [float(value) for value in row.get("center", (0.0, 0.0, 0.0))]
        half_extents = [float(value) for value in row.get("half_extents", ())]
        dimensions = [int(value) for value in row.get("dimensions", ())]
        distances = [float(value) for value in row.get("distances", ())]
        if len(center) != 3 or not all(math.isfinite(value) for value in center):
            raise ValueError(f"Runtime Groom {groom_name!r} collision SDF {index} has an invalid center.")
        if len(half_extents) != 3 or not all(math.isfinite(value) and 0.001 <= value <= 10.0 for value in half_extents):
            raise ValueError(f"Runtime Groom {groom_name!r} collision SDF {index} has invalid half extents.")
        if len(dimensions) != 3 or any(value < 2 or value > 32 for value in dimensions):
            raise ValueError(f"Runtime Groom {groom_name!r} collision SDF {index} has invalid dimensions.")
        sample_count = math.prod(dimensions)
        if sample_count > 32_768 or len(distances) != sample_count or not all(
            math.isfinite(value) and abs(value) <= 10.0 for value in distances
        ):
            raise ValueError(f"Runtime Groom {groom_name!r} collision SDF {index} has invalid samples.")
        payload = struct.pack("<" + "f" * sample_count, *distances)
        metadata = json.dumps({
            "joint_id": str(row.get("joint_id") or ""), "center": center,
            "half_extents": half_extents, "dimensions": dimensions,
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(metadata + b"\0" + payload).hexdigest()[:20]
        target = asset_directory / f"groom_sdf_{digest}.f32"
        if not target.is_file():
            temporary = target.with_suffix(".f32.tmp")
            temporary.write_bytes(payload)
            os.replace(temporary, target)
        logical = target.relative_to(destination.parent).as_posix()
        blobs[logical] = payload
        paths.add(target.resolve())
        output.append({
            "joint_id": str(row.get("joint_id") or ""), "center": center,
            "half_extents": half_extents, "dimensions": dimensions, "source": logical,
        })
    return output, paths


def _groom_group_subset(decoded: Mapping[str, Any], group_names: set[str]) -> dict[str, Any]:
    """Return a lightweight strand-group view without duplicating curve buffers."""

    subset = dict(decoded)
    geometry = dict(decoded.get("geometry") or {})
    geometry["strands"] = [
        dict(row) for row in geometry.get("strands") or ()
        if str(row.get("group") or "") in group_names
    ]
    if not geometry["strands"]:
        raise ValueError("A runtime Groom strand batch cannot be empty.")
    subset["geometry"] = geometry
    return subset


def _groom_curve_clusters(curves: list[Any], cluster_count: int) -> list[list[int]]:
    """Partition guide curves spatially at cook time with stable, bounded output."""

    count = max(1, min(8, int(cluster_count), len(curves)))
    if count == 1:
        return [list(range(len(curves)))]
    roots = [tuple(float(axis) for axis in curve[0]) for curve in curves]
    extents = [max(root[axis] for root in roots) - min(root[axis] for root in roots) for axis in range(3)]
    primary_axis = max(range(3), key=lambda axis: (extents[axis], -axis))
    ordered = sorted(
        range(len(curves)),
        key=lambda index: (
            roots[index][primary_axis], roots[index][(primary_axis + 1) % 3],
            roots[index][(primary_axis + 2) % 3], index,
        ),
    )
    # Balanced contiguous slices keep nearby roots together and guarantee that
    # every requested cluster has at least one guide without iterative working sets.
    return [
        ordered[(len(ordered) * cluster) // count:(len(ordered) * (cluster + 1)) // count]
        for cluster in range(count)
    ]


def _groom_curve_subset(
    decoded: Mapping[str, Any], group_name: str, curve_indices: list[int],
) -> dict[str, Any]:
    subset = _groom_group_subset(decoded, {group_name})
    rows = list(dict(subset.get("geometry") or {}).get("strands") or ())
    if len(rows) != 1:
        raise ValueError(f"Runtime Groom group {group_name!r} is not uniquely defined.")
    row = dict(rows[0])
    source_curves = list(row.get("curves") or ())
    row["curves"] = [source_curves[index] for index in curve_indices]
    geometry = dict(subset["geometry"])
    geometry["strands"] = [row]
    subset["geometry"] = geometry
    return subset


def _materialize_groom_skin_binding(
    decoded: Mapping[str, Any], obj_text: str, binding: Mapping[str, Any], groom_name: str,
    destination: Path, blobs: dict[str, bytes], rig_graph: dict[str, Any],
) -> tuple[str, set[Path]]:
    """Expand per-root joint weights to strand ribbon vertices using native skin sidecars."""

    roots = [dict(row or {}) for row in binding.get("root_influences") or ()]
    curves = [
        curve
        for group in dict(decoded.get("geometry") or {}).get("strands") or ()
        for curve in group.get("curves") or ()
    ]
    if len(roots) != len(curves):
        raise ValueError(
            f"Runtime Groom {groom_name!r} has {len(roots)} root influence rows for {len(curves)} curves."
        )
    required_joints = {
        str(joint)
        for row in roots for joint in dict(row.get("weights") or {})
    }
    source_skin = next((
        skin for skin in _rig_rows(rig_graph, "skins")
        if required_joints.issubset({str(joint) for joint in skin.get("joint_ids") or ()})
        and all(str(skin.get(field) or "") for field in _RIG_BLOB_FIELDS)
    ), None)
    if source_skin is None:
        raise ValueError(
            f"Runtime Groom {groom_name!r} has animated root influences but no compatible skeleton skin."
        )
    joint_ids = [str(joint) for joint in source_skin.get("joint_ids") or ()]
    joint_indices_by_id = {joint: index for index, joint in enumerate(joint_ids)}
    vertices = [
        tuple(float(value) for value in line.split()[1:4])
        for line in obj_text.splitlines() if line.startswith("v ")
    ]
    expected_vertices = sum(len(curve) * 2 for curve in curves)
    if len(vertices) != expected_vertices:
        raise ValueError(f"Runtime Groom {groom_name!r} strand ribbon topology changed during skin binding.")
    offsets = [0]
    joint_indices: list[int] = []
    weights: list[float] = []
    for root_index, curve in enumerate(curves):
        row = roots[root_index]
        if int(row.get("root", -1)) != root_index:
            raise ValueError(f"Runtime Groom {groom_name!r} root influences are not contiguous.")
        normalized = [(str(joint), float(value)) for joint, value in dict(row.get("weights") or {}).items()]
        if not normalized or len(normalized) > 8 or any(
            joint not in joint_indices_by_id or not math.isfinite(value) or value <= 0.0
            for joint, value in normalized
        ):
            raise ValueError(f"Runtime Groom {groom_name!r} root {root_index} has invalid joint influences.")
        total = sum(value for _joint, value in normalized)
        if abs(total - 1.0) > 1.0e-4:
            raise ValueError(f"Runtime Groom {groom_name!r} root {root_index} influences are not normalized.")
        for _vertex in range(len(curve) * 2):
            joint_indices.extend(joint_indices_by_id[joint] for joint, _value in normalized)
            weights.extend(value for _joint, value in normalized)
            offsets.append(len(joint_indices))

    asset_directory = destination.parent / "RuntimeAssets" / "grooms" / destination.stem
    asset_directory.mkdir(parents=True, exist_ok=True)
    payloads = {
        "rest_positions_blob": struct.pack("<" + "f" * (len(vertices) * 3), *(axis for vertex in vertices for axis in vertex)),
        "influence_offsets_blob": struct.pack("<" + "I" * len(offsets), *offsets),
        "joint_indices_blob": struct.pack("<" + "I" * len(joint_indices), *joint_indices),
        "weights_blob": struct.pack("<" + "f" * len(weights), *weights),
    }
    digest = hashlib.sha256(
        json.dumps(dict(binding), sort_keys=True, separators=(",", ":")).encode("utf-8")
        + obj_text.encode("utf-8")
    ).hexdigest()[:20]
    suffixes = {
        "rest_positions_blob": "rest.f32", "influence_offsets_blob": "offsets.u32",
        "joint_indices_blob": "joints.u32", "weights_blob": "weights.f32",
    }
    sidecars: dict[str, str] = {}
    sidecar_paths: set[Path] = set()
    for field, payload in payloads.items():
        target = asset_directory / f"groom_{digest}_{suffixes[field]}"
        logical = target.relative_to(destination.parent).as_posix()
        # The filename is content-addressed by the binding and ribbon source;
        # an existing sidecar is therefore reusable without rereading it on
        # every PIE launch.
        if not target.is_file():
            temporary = target.with_suffix(target.suffix + ".tmp")
            temporary.write_bytes(payload)
            os.replace(temporary, target)
        blobs[logical] = payload
        sidecars[field] = logical
        sidecar_paths.add(target.resolve())
    skin_id = f"tc.groom.skin.{digest}"
    skin = {
        "id": skin_id, "mesh_id": f"tc.groom.mesh.{digest}",
        "joint_ids": joint_ids, "deformation_mode": "linear_blend_skinning",
        "vertex_count": len(vertices), "max_influences_per_vertex": max(
            len(dict(row.get("weights") or {})) for row in roots
        ),
        "inverse_bind_blob": str(source_skin["inverse_bind_blob"]), **sidecars,
    }
    skins = rig_graph.setdefault("skins", {})
    if isinstance(skins, dict):
        skins[skin_id] = skin
    else:
        skins.append(skin)
    return skin_id, sidecar_paths


def _groom_obj_text(decoded: Mapping[str, Any], representation: str) -> str:
    geometry = dict(decoded.get("geometry") or {})
    vertices: list[list[float]] = []
    uvs: list[list[float]] = []
    indices: list[int] = []
    if representation in {"cards", "mesh"}:
        rows = geometry["cards" if representation == "cards" else "meshes"]
        for row in rows:
            offset = len(vertices)
            row_vertices = [list(map(float, point)) for point in row.get("vertices") or ()]
            row_uvs = [list(map(float, uv)) for uv in row.get("uvs") or ()]
            vertices.extend(row_vertices)
            uvs.extend(row_uvs if len(row_uvs) == len(row_vertices) else [[0.0, 0.0] for _ in row_vertices])
            indices.extend(offset + int(value) for value in row.get("indices") or ())
    else:
        group_settings = {
            str(group.get("name") or ""): dict(group)
            for group in dict(decoded.get("metadata") or {}).get("properties", {}).get("groups", [])
        }
        for row in geometry.get("strands") or ():
            half_width = max(1.0e-6, float(group_settings.get(str(row.get("group") or ""), {}).get("width_mm", 0.07)) * 0.0005)
            for curve in row.get("curves") or ():
                curve = [list(map(float, point)) for point in curve]
                offset = len(vertices)
                for point_index, point in enumerate(curve):
                    previous = curve[max(0, point_index - 1)]
                    following = curve[min(len(curve) - 1, point_index + 1)]
                    tangent = [following[axis] - previous[axis] for axis in range(3)]
                    tangent_length = math.sqrt(sum(value * value for value in tangent))
                    tangent = [value / max(1.0e-12, tangent_length) for value in tangent]
                    reference = [1.0, 0.0, 0.0] if abs(tangent[1]) > 0.9 else [0.0, 1.0, 0.0]
                    side = [
                        tangent[1] * reference[2] - tangent[2] * reference[1],
                        tangent[2] * reference[0] - tangent[0] * reference[2],
                        tangent[0] * reference[1] - tangent[1] * reference[0],
                    ]
                    side_length = math.sqrt(sum(value * value for value in side))
                    side = [value / max(1.0e-12, side_length) * half_width for value in side]
                    vertices.extend([
                        [point[axis] - side[axis] for axis in range(3)],
                        [point[axis] + side[axis] for axis in range(3)],
                    ])
                    v = point_index / max(1, len(curve) - 1)
                    uvs.extend([[0.0, v], [1.0, v]])
                for point_index in range(len(curve) - 1):
                    first = offset + point_index * 2
                    indices.extend((first, first + 1, first + 3, first, first + 3, first + 2))
    if not vertices or not indices or len(indices) % 3:
        raise ValueError(f"Groom {representation} representation contains no triangle geometry.")
    lines = ["# Tech Connector runtime Groom geometry"]
    lines.extend("v " + " ".join(_real(component) for component in point) for point in vertices)
    lines.extend("vt " + " ".join(_real(component) for component in uv) for uv in uvs)
    for index in range(0, len(indices), 3):
        face = [indices[index + corner] + 1 for corner in range(3)]
        lines.append("f " + " ".join(f"{value}/{value}" for value in face))
    return "\n".join(lines) + "\n"


def _runtime_assets(
    entities: list[dict[str, Any]],
    runtime: dict[str, Any],
    blobs: dict[str, bytes],
    graphs: list[tuple[str, dict[str, Any]]],
    rig_graph: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    # Sharing a mesh or material across many actors must not re-read it per
    # binding. Keep the memo local so the next edit revalidates every source.
    digests: dict[str, str] = {}

    def source_hash(source: str) -> str:
        if source not in digests:
            digests[source] = _source_hash(source, blobs)
        return digests[source]

    rows: dict[str, dict[str, str]] = {}
    declared = [dict(item) for item in runtime.get("assets") or () if isinstance(item, dict)]
    for item in declared:
        asset_type = str(item.get("type") or "data")
        source = str(item.get("source") or "")
        asset_id = str(item.get("id") or stable_runtime_asset_id(asset_type, source))
        rows[asset_id] = {
            "id": asset_id, "type": asset_type, "source": source,
            "content_hash": str(item.get("content_hash") or source_hash(source)),
        }
    for entity in entities:
        render = dict(entity.get("render") or {})
        for key, asset_type, default in (("mesh", "mesh", "builtin:cube"), ("material", "material", "builtin:default_pbr")):
            source = str(render.get(key) or default)
            asset_id = stable_runtime_asset_id(asset_type, source)
            rows.setdefault(asset_id, {"id": asset_id, "type": asset_type, "source": source, "content_hash": source_hash(source)})
        for key in (
            "base_color_texture", "normal_texture", "roughness_texture", "metallic_texture",
            "emission_texture", "wrinkle_forehead_texture", "wrinkle_eye_texture",
            "wrinkle_mouth_texture",
        ):
            source = str(render.get(key) or "")
            if source:
                asset_id = stable_runtime_asset_id("texture", source)
                rows.setdefault(asset_id, {"id": asset_id, "type": "texture", "source": source, "content_hash": source_hash(source)})
        collider_source = str(dict(entity.get("collider") or {}).get("collision_asset") or "")
        if collider_source:
            asset_id = stable_runtime_asset_id("collision", collider_source)
            rows.setdefault(asset_id, {
                "id": asset_id, "type": "collision", "source": collider_source,
                "content_hash": source_hash(collider_source),
            })
        probe_source = str(dict(entity.get("reflection_probe") or {}).get("environment_texture") or "")
        if probe_source:
            asset_id = stable_runtime_asset_id("texture", probe_source)
            rows.setdefault(asset_id, {"id": asset_id, "type": "texture", "source": probe_source, "content_hash": source_hash(probe_source)})
    environment_source = str(dict(runtime.get("rendering") or {}).get("environment_texture") or "")
    if environment_source:
        asset_id = stable_runtime_asset_id("texture", environment_source)
        rows.setdefault(asset_id, {"id": asset_id, "type": "texture", "source": environment_source, "content_hash": source_hash(environment_source)})
    for _, instruction in graphs:
        operation = str(instruction.get("operation") or "")
        if operation not in {"audio.play", "presentation.event_fx"}:
            continue
        raw = instruction.get("arguments")
        if operation == "audio.play":
            sources = [("audio", str(raw[0]))] if isinstance(raw, list) and raw else [(
                "audio", str(dict(dict(instruction.get("inputs") or {}).get("asset") or {}).get("literal") or ""),
            )]
        else:
            sources = [
                ("audio", str(raw[1])),
            ] if isinstance(raw, list) and len(raw) >= 3 else []
        for asset_type, source in sources:
            if source:
                asset_id = stable_runtime_asset_id(asset_type, source)
                rows.setdefault(asset_id, {"id": asset_id, "type": asset_type, "source": source, "content_hash": source_hash(source)})
    for skin in _rig_rows(dict(rig_graph or {}), "skins"):
        for field_name in _RIG_BLOB_FIELDS:
            source = str(skin.get(field_name) or "")
            if not source:
                continue
            asset_id = stable_runtime_asset_id("rig_blob", source)
            rows.setdefault(asset_id, {"id": asset_id, "type": "rig_blob", "source": source, "content_hash": source_hash(source)})
    raw_animation = dict(rig_graph or {}).get("animation") or ()
    animation_rows = raw_animation.values() if isinstance(raw_animation, dict) else raw_animation
    for take in animation_rows:
        if not isinstance(take, dict):
            continue
        source = str(dict(take.get("pose_cache") or {}).get("source") or "")
        if source:
            asset_id = stable_runtime_asset_id("pose_cache", source)
            rows.setdefault(asset_id, {"id": asset_id, "type": "pose_cache", "source": source,
                                       "content_hash": source_hash(source)})
    return [rows[key] for key in sorted(rows)]


def _implicit_item_graphs(
    entities: list[dict[str, Any]],
    existing_graphs: list[tuple[str, dict[str, Any]]],
) -> list[tuple[str, dict[str, Any]]]:
    """Compile placed item components into behavior only when they exist.

    Item actors remain ordinary optional level content. Authors do not need to
    add graph nodes for pickup/equip/use, while explicit graph nodes continue
    to win for projects that need custom behavior.
    """

    existing_nodes = {
        str(node.get("node_id") or "")
        for _phase, node in existing_graphs if isinstance(node, dict)
    }
    explicit_pickups = {
        str(list(node.get("arguments") or ("", ""))[1])
        for _phase, node in existing_graphs
        if isinstance(node, dict) and node.get("operation") in {
            "gameplay.item_pickup", "combat.weapon_pickup",
        }
        and len(list(node.get("arguments") or ())) >= 2
    }
    explicit_equipped_system = any(
        isinstance(node, dict) and node.get("operation") == "combat.equipped_item"
        for _phase, node in existing_graphs
    )
    player = next((
        str(entity.get("name") or entity.get("id") or "")
        for entity in entities if str(entity.get("role") or "") == "player"
    ), "Player")
    result: list[tuple[str, dict[str, Any]]] = []
    actionable: list[dict[str, Any]] = []
    for index, entity in enumerate(entities, start=1):
        item = entity.get("item")
        if not isinstance(item, dict):
            continue
        name = str(entity.get("name") or entity.get("id") or f"Item{index}")
        item_id = str(item.get("item_id") or name).strip()
        kind = str(item.get("kind") or item.get("category") or "misc").strip().casefold()
        if not item_id or not kind:
            continue
        node_id = f"implicit_item_pickup_{name}"
        if node_id not in existing_nodes and name not in explicit_pickups:
            result.append(("tick", {
                "node_id": node_id,
                "operation": "gameplay.item_pickup",
                "arguments": [
                    player, name, item_id, kind,
                    max(1, int(item.get("amount", 1) or 1)),
                    max(0.1, float(item.get("pickup_radius", 1.65) or 1.65)),
                    1 if bool(item.get("auto_equip", kind in {"sword", "gun", "throwable"})) else 0,
                    max(0, int(item.get("magazine_capacity", 12) or 12)),
                ],
            }))
        if kind in {"sword", "shield", "throwable", "gun"} and name not in explicit_pickups:
            actionable.append(item)
    action_node = "implicit_equipped_item_system"
    if actionable and action_node not in existing_nodes and not explicit_equipped_system:
        def maximum(field: str, default: float) -> float:
            values = [float(item.get(field, default) or default) for item in actionable]
            return max(values, default=default)

        result.append(("tick", {
            "node_id": action_node,
            "operation": "combat.equipped_item",
            "arguments": [
                player,
                maximum("damage", 42.0), maximum("range", 2.6),
                maximum("throwable_damage", 68.0), maximum("projectile_speed", 16.0),
                maximum("projectile_lifetime", 4.0), maximum("damage_reduction", 0.72),
                maximum("gun_damage", 34.0), maximum("gun_projectile_speed", 42.0),
                maximum("magazine_capacity", 12.0), maximum("cooldown", 0.18),
            ],
        }))
    return result


def _runtime_graphs(metadata: dict[str, Any], runtime: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    result: list[tuple[str, dict[str, Any]]] = []
    for phase_key, phase in (("begin_play", "begin"), ("tick", "tick")):
        for instruction in runtime.get(phase_key) or ():
            if isinstance(instruction, dict) and instruction.get("enabled", True):
                result.append((phase, dict(instruction)))
    stored_programs = metadata.get("engine_graph_programs") or ()
    if not stored_programs:
        return result
    from ..authoring.engine_graph_program_service import EngineGraphProgram, compile_engine_graph_manifest
    from .graph_instance_service import _event_key

    phases = {"onbeginplay": "begin", "whileplaying": "tick", "tick": "tick",
              "update": "tick", "oninteract": "interact"}
    program_values = stored_programs.values() if isinstance(stored_programs, dict) else stored_programs
    for stored_program in program_values:
        if not isinstance(stored_program, dict):
            continue
        program = stored_program.get("program", stored_program)
        if not isinstance(program, dict):
            continue
        # Recompile the current edited graph. A previously stored native_manifest
        # can predate a node disable, a new dependency, or a changed entry event.
        spec = EngineGraphProgram.from_dict(program)
        phase = phases.get(_event_key(spec.entry_event))
        if not phase:
            raise ValueError(f"Graph {spec.program_id}: unsupported runtime entry event {spec.entry_event!r}.")
        compiled = compile_engine_graph_manifest(spec)
        if not compiled["valid"]:
            raise ValueError(f"Graph {spec.program_id} failed validation: {compiled['diagnostics']}")
        # Retain player-specific guards and source locations from the original rows.
        nodes = {str(item["node_id"]): item for item in program.get("nodes") or ()}
        for node_id in compiled["execution_order"]:
            item = nodes[node_id]
            if not item.get("enabled", True):
                continue
            for binding in (item.get("inputs") or {}).values():
                if isinstance(binding, dict) and binding.get("mode") == "link":
                    source = str(binding.get("source_node") or "")
                    if source not in nodes or not nodes[source].get("enabled", True):
                        raise ValueError(
                            f"Graph {spec.program_id}, node {node_id}: missing or disabled input {source!r}."
                        )
            result.append((phase, dict(item)))
    return result


from tech_connector.game_engine.runtime.player_world_records import (
    _physics_joint_records as _physics_joint_records,
    _world_streaming_records as _world_streaming_records,
    _behavior_tree_records as _behavior_tree_records,
    _environment_query_records as _environment_query_records,
    _navigation_records as _navigation_records,
)


from tech_connector.game_engine.runtime.player_actor_records import (
    _attachment_records as _attachment_records,
    _entity_records as _entity_records,
)


from tech_connector.game_engine.runtime.player_graph_arguments import (
    _graph_arguments as _graph_arguments,
    _graph_argument_text as _graph_argument_text,
)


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
        if source.resolve() != target.resolve():
            shutil.copy2(source, target)
        row[3] = _encode(f"Assets/{target.name}")
        lines[index] = "\t".join(row)
        changed = True
    if changed:
        manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")


_PLAYER_EXECUTABLE_CACHE: dict[str, Path] = {}


def _bounded_player_executable_candidates(native: Path, executable_name: str) -> list[Path]:
    """Return standard player outputs without recursively walking build artifacts."""

    candidates: list[Path] = []
    packaged = native / "bin" / executable_name
    if packaged.is_file():
        candidates.append(packaged)
    cmake_root = native / ".tech_connector" / "cmake"
    try:
        build_roots = [path for path in cmake_root.iterdir() if path.is_dir()]
    except OSError:
        build_roots = []
    for root in build_roots:
        for configuration in ("Release", "RelWithDebInfo", "Debug"):
            candidate = root / configuration / executable_name
            if candidate.is_file():
                candidates.append(candidate)
        direct = root / executable_name
        if direct.is_file():
            candidates.append(direct)
    return candidates


def _resolve_player_executable(
    value: str | Path | None, *, target: str = "windows",
) -> Path:
    if value:
        candidate = Path(value).expanduser().resolve()
        if candidate.is_file():
            return candidate
        raise FileNotFoundError(f"TC player executable does not exist: {candidate}")
    cached = _PLAYER_EXECUTABLE_CACHE.get(target)
    if cached is not None and cached.is_file():
        return cached
    native = Path(__file__).resolve().parents[1] / "native"
    executable_name = "tc_player.exe" if target == "windows" else "tc_player"
    # Play is a latency-sensitive action. A recursive glob over all hidden
    # build/qualification trees took tens of seconds in real projects. Player
    # builds have a bounded CMake layout, so inspect only those known depths.
    candidates = _bounded_player_executable_candidates(native, executable_name)
    candidates.sort(key=lambda path: path.stat().st_mtime_ns, reverse=True)
    if candidates:
        _PLAYER_EXECUTABLE_CACHE[target] = candidates[0]
        return candidates[0]
    raise FileNotFoundError(f"Build tc_player first; no {target} native player executable was found.")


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


__all__ = [
    "PlayInEditorSession", "PlayerBuildReceipt", "RUNTIME_MANIFEST_SCHEMA",
    "SUPPORTED_RUNTIME_GRAPH_OPERATIONS", "build_android_headless_player", "build_player_for_target",
    "build_web_player",
    "build_portable_headless_player", "build_windows_player", "compile_tcscene_for_runtime",
    "launch_play_in_editor", "runtime_platform_capabilities", "stable_runtime_asset_id",
    "summarize_player_profile", "validate_packaged_assets", "validate_player_package", "validate_windowed_player",
]
