"""Persistent asset services with a lazy, compatibility-preserving facade.

The former package initializer imported every asset, authoring, deformation,
and runtime service. Merely opening Garden therefore paid for simulation and
game-runtime code that the editor had not requested. Public re-exports remain
available, but their defining module is loaded on first use.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any


_EXPORT_GROUPS: dict[str, tuple[str, ...]] = {
    "asset_database_service": ("AssetChange", "AssetDatabase", "AssetRecord", "AssetWatchService", "DerivedArtifact"),
    "asset_type_registry": ("AssetTypeDescriptor", "AssetTypeRegistry", "BUILTIN_ASSET_TYPES", "BUILTIN_ASSET_TYPE_REGISTRY", "builtin_asset_type_registry"),
    "asset_metadata_service": ("ASSET_METADATA_SCHEMA", "asset_metadata_path", "ensure_asset_metadata", "new_asset_id", "read_asset_metadata", "write_asset_metadata"),
    "asset_schema_service": ("AssetPropertyDescriptor", "asset_property_schema", "default_import_settings", "default_asset_properties", "merge_asset_properties", "merge_import_settings"),
    "asset_operations_service": ("AssetDeleteReceipt", "AssetImportCancelled", "AssetInUseError", "AssetOperationReceipt", "AssetOperationsService", "AssetReferenceFixupReceipt", "AssetReferenceReplacementPlan", "AssetReferenceReplacementReceipt", "AssetValidationIssue", "AssetValidationReport"),
    "asset_dependency_graph_service": ("AssetDependencyEdge", "AssetDependencyGraph", "AssetDependencyGraphService", "AssetDependencyNode"),
    "asset_bulk_operation_service": ("BULK_ASSET_OPERATIONS", "BulkAssetOperationService", "BulkAssetPlan", "BulkAssetPlanItem", "BulkAssetReceipt"),
    "asset_export_service": ("AssetExportReceipt", "AssetExportService", "EXPORT_TARGETS"),
    "asset_graph_compile_service": ("COMPILED_ASSET_IR_SCHEMA", "GRAPH_ASSET_TYPES", "AssetCompileDiagnostic", "AssetCompileReceipt", "AssetGraphCompileService"),
    "asset_production_service": ("AssetAuditReport", "AssetCookReceipt", "AssetProductionService"),
    "prefab_service": ("PREFAB_RUNTIME_SCHEMA", "PREFAB_SCHEMA", "PrefabInstance", "PrefabIssue", "PrefabResolution", "PrefabService", "compile_prefab_payload"),
    "material_asset_service": ("COLOR_TEXTURE_SLOTS", "DATA_TEXTURE_SLOTS", "TEXTURE_BINDING_TYPES", "MATERIAL_BLEND_MODES", "MATERIAL_DOMAINS", "MATERIAL_RUNTIME_SCHEMA", "MATERIAL_SCHEMA", "MATERIAL_SHADING_MODELS", "MaterialIssue", "MaterialResolution", "MaterialService", "analyze_material_graph", "compile_material_payload", "material_preset", "shader_backend_capabilities"),
    "animation_asset_service": ("AnimationAssetService", "validate_animation_clip", "validate_animation_controller"),
    "world_asset_service": ("WORLD_ASSET_TYPES", "WorldAssetService"),
    "world_build_service": ("WorldBuildService",),
    "gameplay_class_service": ("GAMEPLAY_CLASS_KINDS", "REPLICATION_MODES", "GameplayClassService"),
    "procedural_graph_asset_service": ("ProceduralGraphAssetService",),
    "input_map_service": ("audit_input_map",),
    "build_profile_service": ("BUILD_PLATFORM_TARGETS", "SUPPORTED_BUILD_CONFIGURATIONS", "SUPPORTED_BUILD_PLATFORMS", "plan_build_profile", "supported_build_platforms"),
    "cloth_asset_service": ("FABRIC_PRESETS", "automatic_cloth_maps"),
    "physics_asset_service": ("RAGDOLL_PRESETS", "constraint_from_preset", "validate_constraint_properties", "validate_physics_asset_properties"),
    "character_asset_service": ("CHARACTER_PERFORMANCE_PROFILES", "generate_bone_lods", "recommended_mesh_lods", "validate_character_lods", "validate_skeleton_properties", "validate_skin_binding_properties"),
    "geometry_optimization_service": ("GEOMETRY_OPTIMIZATION_PRESETS", "GEOMETRY_PROCESSORS", "geometry_optimization_preset", "plan_geometry_optimization"),
    "groom_asset_service": (
        "GROOM_GROUP_PRESETS", "HAIR_MATERIAL_PRESETS", "automatic_groom_lods",
        "compile_groom_payload", "decode_groom_runtime_payload", "groom_runtime_geometry_summary",
        "hair_material_preset", "validate_groom_binding_properties", "validate_groom_properties",
        "validate_runtime_groom_geometry",
    ),
    "effect_asset_service": (
        "EFFECT_PHASES", "MODULE_LIBRARY", "RENDERER_TYPES", "SIMULATION_TARGETS",
        "EffectAssetService", "effect_system_defaults", "normalize_effect_properties",
        "effect_world_from_properties", "estimate_effect_cost", "validate_effect_properties",
        "compile_effect_payload",
    ),
    "gameplay_foundation_service": ("COMPONENT_TYPES", "FIELD_TYPES"),
    "editor_python_api": ("TCEditorAPI", "open_editor_api"),
}

_EXPORTS = {
    symbol: module
    for module, symbols in _EXPORT_GROUPS.items()
    for symbol in symbols
}

_SERVICE_MODULES = tuple(dict.fromkeys((*_EXPORT_GROUPS,
    "asset_conversion_service", "content_browser_lifecycle_service",
    "source_asset_service", "pipeline_asset_service", "rendering_asset_service",
    "animation_production_service", "simulation_asset_service", "physics_product_service",
    "gameplay_system_asset_service", "ui_2d_asset_service", "audio_production_asset_service",
    "media_production_asset_service", "canonical_geometry_service", "rig_asset_service",
    "audio_asset_service", "sequence_asset_service", "behavior_graph_asset_service",
    "image_project_asset_service", "ui_document_asset_service", "locomotion_service",
    "mesh_lod_generation_service", "starter_character_service", "motion_matching_service",
    "character_conversion_service", "engine_asset_conversion_service", "reference_pose_service",
    "tc_collision_cook_service", "engine_capability_report_service",
)))


def _module(name: str):
    return import_module(f"{__name__}.{name}")


def __getattr__(name: str) -> Any:
    module_name = _EXPORTS.get(name)
    if module_name is not None:
        value = getattr(_module(module_name), name)
        globals()[name] = value
        return value
    # Compatibility fallback for less common historical re-exports. Cache the
    # discovered owner so later lookups are direct.
    for candidate in _SERVICE_MODULES:
        module = _module(candidate)
        if hasattr(module, name):
            value = getattr(module, name)
            _EXPORTS[name] = candidate
            globals()[name] = value
            return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))


__all__ = sorted(_EXPORTS)
