"""Allowed creation types shared by editor factories and offline tool schemas.

Keep these data declarations importable without starting any asset services.
"""

from types import MappingProxyType


ANIMATION_PRODUCTION_ASSET_TYPES = frozenset({
    "tc.animation_take", "tc.animation_layer_stack", "tc.pose_asset",
    "tc.animation_montage", "tc.additive_animation", "tc.motion_matching_schema", "tc.motion_matching_database",
    "tc.motion_trajectory", "tc.sync_marker_set", "tc.animation_event_track",
    "tc.root_motion_profile", "tc.curve_set", "tc.camera_animation",
    "tc.shot_sequence", "tc.cinematic_camera", "tc.lens_calibration",
    "tc.render_queue_preset",
})

AUDIO_PRODUCTION_TYPES = frozenset({
    "tc.audio_graph", "tc.audio_submix", "tc.dsp_effect_chain", "tc.audio_modulation_patch",
    "tc.audio_parameter_collection", "tc.audio_concurrency_profile", "tc.dialogue_wave",
    "tc.voice_profile", "tc.music_sequence", "tc.impulse_response", "tc.audio_bus",
    "tc.audio_capture_profile",
})

CANONICAL_GEOMETRY_TYPES = frozenset({
    "tc.editable_mesh", "tc.curve", "tc.nurbs_surface", "tc.morph_target_set",
    "tc.vertex_attribute_set", "tc.uv_layout", "tc.mesh_lod_set", "tc.instancer_set",
    "tc.mesh_deformer_stack",
    "tc.mesh_collection", "tc.subdivision_surface", "tc.point_cloud", "tc.volume_geometry",
    "tc.heightfield", "tc.cad_model", "tc.photogrammetry_source", "tc.sculpt_layer_stack",
    "tc.procedural_modeling_graph",
})

GAMEPLAY_SYSTEM_TYPES = frozenset({
    "tc.behavior_tree", "tc.blackboard", "tc.state_tree", "tc.environment_query",
    "tc.ai_perception_profile", "tc.gameplay_ability", "tc.gameplay_effect",
    "tc.attribute_set", "tc.gameplay_tag_dictionary", "tc.dialogue", "tc.quest",
    "tc.inventory_definition", "tc.item_definition", "tc.loot_table",
    "tc.save_game_schema", "tc.difficulty_profile", "tc.camera_mode",
    "tc.interaction_definition", "tc.damage_type", "tc.localization_data_table",
    "tc.combat_damage_profile",
})

MEDIA_PRODUCTION_TYPES = frozenset({
    "tc.media_source", "tc.media_playlist", "tc.media_proxy_set", "tc.subtitle_track",
    "tc.image_sequence", "tc.capture_profile", "tc.compositing_graph", "tc.camera_profile",
    "tc.lens_distortion_profile", "tc.color_transform",
})

PHYSICS_PRODUCT_TYPES = frozenset({
    "tc.collision_profile", "tc.collision_channel_set", "tc.physical_material_mask",
    "tc.joint_profile", "tc.destructible_asset", "tc.fracture_collection",
    "tc.physics_field", "tc.vehicle_tire", "tc.vehicle_drive_profile", "tc.buoyancy_profile",
})

PIPELINE_ASSET_TYPES = frozenset({
    "tc.platform_profile", "tc.device_profile", "tc.quality_profile", "tc.asset_bundle",
    "tc.asset_label", "tc.cook_manifest", "tc.packaging_manifest", "tc.patch_definition",
    "tc.localization_build_target", "tc.automated_test", "tc.performance_budget",
    "tc.import_preset", "tc.export_preset", "tc.validation_rule_set", "tc.plugin_manifest",
})

RENDERING_ASSET_TYPES = frozenset({
    "tc.material_function", "tc.shader_function", "tc.material_parameter_collection",
    "tc.texture_2d", "tc.texture_cube", "tc.texture_array", "tc.volume_texture",
    "tc.virtual_texture", "tc.render_target", "tc.texture_atlas", "tc.channel_pack",
    "tc.color_lut", "tc.environment_hdri", "tc.light_profile", "tc.decal_material",
    "tc.post_process_material", "tc.light_function", "tc.render_pipeline_profile",
    "tc.color_management_profile", "tc.shader_library", "tc.bake_set",
})

RIG_ASSET_TYPES = frozenset({
    "tc.rig_definition", "tc.rig_mapping", "tc.rig_module", "tc.control_shape_library",
    "tc.constraint_graph", "tc.deformer_graph", "tc.corrective_shape_set", "tc.pose_library",
    "tc.rig_test_pose_set", "tc.rig_calibration_profile",
    "tc.blend_shape_rig", "tc.pose_space_deformer", "tc.muscle_rig",
    "tc.facial_rig", "tc.body_rig", "tc.retarget_profile",
})

SIMULATION_ASSET_TYPES = frozenset({
    "tc.particle_system", "tc.emitter", "tc.fx_module", "tc.fx_parameter_collection",
    "tc.simulation_cache", "tc.cloth_cache", "tc.groom_cache", "tc.rigid_body_simulation",
    "tc.soft_body_simulation", "tc.rope_cable", "tc.fluid_simulation", "tc.pyro_simulation",
    "tc.ocean_simulation", "tc.destruction_fracture", "tc.crowd_simulation",
    "tc.force_field", "tc.vector_field", "tc.flipbook", "tc.vertex_animation_texture",
    "tc.procedural_simulation_graph",
})

UI_2D_ASSET_TYPES = frozenset({
    "tc.ui_component", "tc.ui_style", "tc.ui_theme", "tc.ui_animation", "tc.font_family",
    "tc.font_atlas", "tc.localization_table", "tc.localization_target", "tc.sprite",
    "tc.sprite_atlas", "tc.tile_set", "tc.tile_map", "tc.sprite_animation", "tc.vector_image",
    "tc.cursor", "tc.accessibility_profile", "tc.input_glyph_set",
})

WORLD_PRODUCT_TYPES = frozenset({
    "tc.level_instance", "tc.world_template", "tc.spline_asset", "tc.landscape_layer",
    "tc.landscape_material_layer", "tc.water_body", "tc.sky_atmosphere_profile",
    "tc.navigation_query_filter", "tc.navigation_link_set", "tc.spawn_set",
    "tc.streaming_source_profile", "tc.world_data_registry", "tc.procedural_content_rule_set",
})

WORLD_ASSET_TYPES = frozenset({
    "tc.terrain", "tc.foliage_type", "tc.biome", "tc.navigation_mesh",
    "tc.lighting_scenario", "tc.data_layer", "tc.hlod_layer", "tc.world_partition",
}) | WORLD_PRODUCT_TYPES


FACTORY_TYPES = MappingProxyType({
    "animation_production": ANIMATION_PRODUCTION_ASSET_TYPES,
    "audio_production": AUDIO_PRODUCTION_TYPES,
    "canonical_geometry": CANONICAL_GEOMETRY_TYPES,
    "gameplay_systems": GAMEPLAY_SYSTEM_TYPES,
    "media_production": MEDIA_PRODUCTION_TYPES,
    "physics_products": PHYSICS_PRODUCT_TYPES,
    "pipeline_assets": PIPELINE_ASSET_TYPES,
    "rendering_assets": RENDERING_ASSET_TYPES,
    "rig_assets": RIG_ASSET_TYPES,
    "simulation_assets": SIMULATION_ASSET_TYPES,
    "ui_2d_assets": UI_2D_ASSET_TYPES,
    "world": WORLD_ASSET_TYPES,
})
