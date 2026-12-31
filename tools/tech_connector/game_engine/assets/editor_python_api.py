"""Project-scoped Python API mirroring asset-editor operations."""

from __future__ import annotations

import json
import math
import re
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal, Iterable, Mapping, MutableMapping, Sequence

from ._editor_animation_import import (
    inspect_imported_animation_pipeline as _inspect_imported_animation_pipeline,
    report_animation_pipeline_assets as _report_animation_pipeline_assets,
    resolve_animation_target as _resolve_animation_target,
    retarget_imported_animations_if_needed as _retarget_imported_animations_if_needed,
)
from ._editor_combat import (
    configure_combat_body_zone as _configure_combat_body_zone,
    configure_combat_hit_reaction as _configure_combat_hit_reaction,
    damage_profile_values as _damage_profile_values,
    generate_combat_hit_volumes as _generate_combat_hit_volumes,
    preview_combat_hit as _preview_combat_hit,
    preview_combat_hit_volumes as _preview_combat_hit_volumes,
    set_combat_gore_mode as _set_combat_gore_mode,
)
from ._editor_gameplay_gates import (
    evaluate_gameplay_boolean_gate as _evaluate_gameplay_boolean_gate,
    set_gameplay_boolean_expression as _set_gameplay_boolean_expression,
)
from ._editor_play_validation import (
    inspect_native_authority_flow as _inspect_native_authority_flow,
    validate_native_character_montages as _validate_native_character_montages,
    validate_native_multiplayer_play as _validate_native_multiplayer_play,
    validate_native_play_session as _validate_native_play_session,
)
from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_references import (
    find_asset_references,
    find_reference_paths as _json_exact_reference_paths,
    rename_asset_references,
    replace_references as _replace_exact_json_symbol,
    set_property_by_name_or_path as _set_unambiguous_property,
)
from .asset_bulk_operation_service import BulkAssetOperationService
from .content_browser_lifecycle_service import ContentBrowserLifecycleService
from .asset_production_service import AssetCookReceipt, AssetProductionService
from .asset_type_registry import AssetTypeRegistry, builtin_asset_type_registry
from .source_asset_service import SourceAssetService
from .pipeline_asset_service import PipelineAssetService
from .rendering_asset_service import RenderingAssetService
from .animation_production_service import AnimationProductionService
from .simulation_asset_service import SimulationAssetService
from .physics_product_service import PhysicsProductService
from .gameplay_system_asset_service import GameplaySystemAssetService
from .ui_2d_asset_service import UI2DAssetService
from .audio_production_asset_service import AudioProductionAssetService
from .media_production_asset_service import MediaProductionAssetService
from .canonical_geometry_service import CanonicalGeometryService
from .static_mesh_runtime_service import StaticMeshRuntimeService
from .video_runtime_service import VideoRuntimeService
from .font_runtime_service import FontRuntimeService
from .asset_metadata_service import _write_asset_json, read_asset_metadata, write_asset_metadata
from .asset_schema_service import asset_property_schema
from .asset_graph_compile_service import AssetGraphCompileService
from .asset_export_service import AssetExportService
from .cloth_asset_service import (
    CLOTH_MAPS,
    automatic_cloth_maps,
    compile_cloth_payload,
    fabric_preset,
    validate_cloth_properties,
)
from .physics_asset_service import (
    automatic_physics_asset,
    compile_constraint_payload,
    compile_physics_asset_payload,
    constraint_from_preset,
    validate_constraint_properties,
    validate_physics_asset_properties,
)
from .character_asset_service import (
    compile_skeletal_mesh_plan, compile_skeleton_payload,
    compile_skin_binding_payload,
    generate_bone_lods,
    recommended_mesh_lods,
    validate_character_lods, validate_skeleton_properties,
    validate_skin_binding_properties,
)
from .rig_asset_service import (
    RIG_ASSET_TYPES, RigAssetService,
    automatic_chain_mapping,
    automatic_ik_chains,
    ordered_rig_bones,
    compile_rig_asset_payload,
    validate_control_rig_properties,
    validate_ik_retargeter_properties,
    validate_ik_rig_properties,
    validate_rig_asset as validate_first_class_rig_asset,
)
from .mesh_lod_generation_service import CharacterMeshLodLevel, CharacterMeshLodRequest, generate_character_mesh_lods
from .geometry_optimization_service import (
    compile_geometry_optimization_payload, geometry_optimization_preset,
    plan_geometry_optimization, validate_geometry_optimization_profile,
)
from .groom_asset_service import (
    automatic_groom_lods, compile_groom_binding_payload, compile_groom_payload,
    compile_hair_material_payload, groom_group_preset, hair_material_preset, project_groom_roots,
    groom_runtime_geometry_summary, validate_groom_binding_properties, validate_groom_properties,
    validate_hair_material_properties, validate_runtime_groom_geometry,
)
from .locomotion_service import (
    compile_locomotion_payload, locomotion_preset, validate_locomotion_controller,
)
from .starter_character_service import StarterCharacterService
from .default_character_service import (
    build_default_character_native_cache as build_bundled_character_native_cache,
    qualify_default_character as qualify_bundled_default_character,
)
from .prefab_service import PrefabService
from .material_asset_service import (
    MATERIAL_EDITOR_PRESETS, MaterialService, analyze_material_graph,
    material_finish, material_preset, shader_backend_capabilities,
)
from .character_surface_material_service import (
    compile_character_surface_bindings,
    compile_character_surface_material_set,
    default_character_surface_material_set,
    evaluate_eye_pupil_adaptation,
    evaluate_character_surface_materials,
    infer_character_surface_bindings,
    resolve_character_surface_runtime_profile,
    validate_character_surface_bindings,
    validate_character_surface_material_set,
)
from .animation_asset_service import AnimationAssetService
from .effect_asset_service import EffectAssetService
from tech_connector.game_engine.authoring.ai_fx_creation_service import (
    apply_fx_proposal, propose_fx_from_prompt, undo_fx_proposal,
)
from tech_connector.game_engine.authoring.ai_fx_media_service import (
    generate_and_wire_fx_media, preview_fx_media_generation, undo_fx_media_wiring,
)
from tech_connector.game_engine.authoring.animation_production_ai_service import (
    audit_motion_training_library, build_animation_mesh_collider, evaluate_animation_quality,
    solve_pose_against_geometry, solve_prop_interactions, synthesize_multi_actor_motion,
)
from .input_map_service import audit_input_map
from .audio_asset_service import AudioAssetService, AUDIO_ASSET_TYPES
from .sequence_asset_service import (
    SequenceAssetService, add_channel_key, build_render_jobs, evaluate_channel, evaluate_sequence,
    native_to_unity_timeline, native_to_unreal_level_sequence,
    new_binding, new_level_blend_section, new_section, new_sequence_folder, new_track,
    duplicate_section, split_section, trim_section,
    track_preset, unity_timeline_to_native,
    unreal_level_sequence_to_native,
    validate_sequence,
)
from .gameplay_foundation_service import GameplayFoundationService, GAMEPLAY_FOUNDATION_TYPES
from .gameplay_class_service import GameplayClassService, validate_gameplay_class
from .behavior_graph_asset_service import BehaviorGraphAssetService, BEHAVIOR_GRAPH_TYPES
from .image_project_asset_service import ImageProjectAssetService
from .world_asset_service import (
    WORLD_ASSET_TYPES, WorldAssetService, apply_foliage_brush, apply_terrain_brush,
    build_hlod_preview, build_lighting_preview, build_navigation_preview,
    plan_navigation_rebuild, query_navigation_path,
    build_partition_preview, build_terrain_preview,
)
from .world_build_service import WorldBuildService
from .ui_document_asset_service import UIDocumentAssetService
from .procedural_graph_asset_service import ProceduralGraphAssetService
from tech_connector.game_engine.authoring.procedural_generation_service import ProceduralGraph
from tech_connector.game_engine.authoring.procedural_graph_tooling_service import (
    ProceduralSimulationSession, build_procedural_execution_plan,
)
from tech_connector.game_engine.authoring.procedural_task_graph_service import ProceduralTaskCooker, ProceduralTaskGraph
from tech_connector.game_engine.integration.procedural_native_serializer_service import (
    deserialize_native_procedural_graph, serialize_native_procedural_graph,
)
from tech_connector.game_engine.runtime.world_streaming_runtime_service import WorldStreamingRuntime
from tech_connector.game_engine.runtime.world_intelligence_runtime_service import (
    CrowdAgentIntent, solve_crowd_steering,
)
from tech_connector.game_engine.runtime.graph_debugger_service import default_graph_debug_session_manager
from tech_connector.game_engine.runtime.graph_execution_service import create_default_graph_operation_registry
from tech_connector.game_engine.authoring.tc_physics_joint_service import create_physics_joint, remove_physics_joint
from tech_connector.game_engine.authoring.tc_physics_joint_editor_service import PhysicsJointEditorModel
from tech_connector.game_engine.authoring.tc_ragdoll_service import generate_ragdoll
from tech_connector.game_engine.authoring.level_actor_authoring_service import LevelActorAuthoringService
from tech_connector.game_engine.authoring.facs_facial_rig_service import (
    build_facial_dcc_application_plan, build_facial_dcc_transfer_package, build_facs_facial_rig,
    compile_facs_evaluation_plan,
    default_facs_controls, evaluate_facs_controls, facs_dcc_contract,
    validate_facial_dcc_transfer_package, verify_facial_dcc_readback,
)
from tech_connector.game_engine.authoring.pose_space_deformer_service import (
    build_pose_space_deformer, evaluate_pose_space_correctives,
)
from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
    build_facial_corrective_joint_rig,
    calibrate_facial_corrective_joint_rig,
    default_facial_corrective_joints,
    default_facial_joint_drivers,
    evaluate_facial_corrective_joints,
    resolve_facial_control_interactions,
)
from tech_connector.game_engine.authoring.animation_assistant_service import (
    apply_assisted_pose, preview_assisted_pose, undo_assisted_pose,
)
from tech_connector.game_engine.authoring.animation_learning_service import (
    apply_learned_inbetweens, generate_learned_inbetweens, preview_learned_assisted_pose,
    train_animation_learning_model, train_temporal_animation_model, predict_temporal_animation,
    generate_temporal_animation, apply_temporal_animation, solve_environment_pose_collisions, solve_multi_actor_interactions,
    bundled_temporal_model,
)
from tech_connector.game_engine.authoring.facial_performance_service import (
    build_viseme_curves, evaluate_facial_performance, evaluate_viseme_curves,
    evaluate_wrinkle_drivers, eye_gaze_facs_controls, facial_expression_controls, solve_eye_gaze,
    solve_tongue_chain, solve_tongue_oral_contact,
)
from tech_connector.game_engine.runtime.tc_physics_stress_service import audit_physics_stress_scene, build_physics_stress_scene
from tech_connector.game_engine.runtime.tc_simulation_service import create_soft_body_from_geometry
from tech_connector.game_engine.runtime.tc_ocean_surface_service import OceanSurface, create_ocean_surface


def _add_stamina(values, component_asset_id, sprint_action):
    components = [deepcopy(dict(row)) for row in values.get("components") or ()]
    if not any(str(row.get("id") or "") == "stamina" for row in components):
        components.append({
            "id": "stamina", "name": "Stamina", "type": "stamina", "parent_id": "root", "enabled": True,
            "properties": {"archetype_asset_id": str(component_asset_id)},
        })
    variables = [deepcopy(dict(row)) for row in values.get("variables") or ()]
    known_variables = {str(row.get("name") or "") for row in variables}
    if "MaxStamina" not in known_variables:
        variables.append({"name": "MaxStamina", "type": "float", "default": 100.0, "replication": "replicated"})
    if "Stamina" not in known_variables:
        variables.append({"name": "Stamina", "type": "float", "default": 100.0, "replication": "replicated"})
    graph = deepcopy(dict(values.get("event_graph") or {})); nodes = [deepcopy(dict(row)) for row in graph.get("nodes") or ()]
    node_ids = {str(row.get("id") or "") for row in nodes}
    if "ReadSprint" not in node_ids:
        nodes.append({"id": "ReadSprint", "operation": "input.read_axis", "parameters": {"axis": str(sprint_action)}})
    if "SpendStamina" not in node_ids:
        nodes.append({"id": "SpendStamina", "operation": "variable.add", "parameters": {"name": "Stamina", "amount": -1.0}})
    connections = [deepcopy(dict(row)) for row in graph.get("connections") or ()]
    edge = {"source": "ReadSprint", "source_pin": "value", "target": "SpendStamina", "target_pin": "amount"}
    if edge not in connections: connections.append(edge)
    graph.update({"nodes": nodes, "connections": connections})
    values.update({"components": components, "variables": variables, "event_graph": graph})


def _output_pose_node():
    return {"id": "OutputPose", "title": "Output Pose", "opcode": "output_pose",
            "position": [560, 160], "inputs": ["pose:pose"], "outputs": []}


def _control_node(stable_id, label):
    return {"id": stable_id, "title": label, "opcode": "control", "position": [0, 0],
            "inputs": [], "outputs": ["value:any"], "control_id": stable_id}


def _sha256_file(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _qualification_directory(editor, *parts: str, output_directory: str | Path | None = None) -> Path:
    """Use an explicit output directory or a project-relative qualification folder."""
    if output_directory is not None:
        return Path(output_directory).expanduser().resolve()
    root = editor.project_root / ".tech_connector" / "qualification"
    return root.joinpath(*parts)


class _EditorCatalog:
    """Queries that can run without opening a project or asset database."""

    @staticmethod
    def describe_material_surfaces() -> dict[str, Any]:
        """Discover editable presets, valid parameter ranges, draw modes and transfer limits."""
        from ..rendering.material_animation import animation_channels
        from ..rendering.material_layer_examples import layer_examples
        from ..rendering.material_layers import mask_language
        from ..rendering.surface_authoring import (
            ANIMATED_FAMILIES, ELEMENT_CONTROLS, ELEMENT_FAMILIES, SURFACE_CONTROLS, SURFACE_FAMILIES, SURFACE_SCHEMA,
        )

        return {
            "schema": SURFACE_SCHEMA, "families": list(SURFACE_FAMILIES),
            "presets": {key: material_preset(key) for key in _EditorCatalog.material_presets()},
            "controls": {key: dict(label=name, minimum=low, maximum=high, default=value, help=info)
                         for key, (name, low, high, value, info) in SURFACE_CONTROLS.items()},
            "element_controls": {key: dict(label=name, minimum=low, maximum=high, default=value, help=info)
                                 for key, (name, low, high, value, info) in ELEMENT_CONTROLS.items()},
            "element_families": list(ELEMENT_FAMILIES), "procedural_motion": sorted(ANIMATED_FAMILIES),
            "layers": {"examples": layer_examples(), **mask_language()},
            "keyframes": {"time_unit": "seconds", "playback_rate": [-16, 16], "offset": [0, 86400],
                          "ping_pong": True, "layer_channels": ["weight", "parameters.<name>"], "interpolation": ["step", "linear", "smooth"],
                          "example_format": {"roughness": [[0, .2], [1, .7]]},
                          "channels": {name: animation_channels({"surface_detail": {"family": name}})
                                       for name in SURFACE_FAMILIES}},
            "colors": ["secondary_color", "shadow_color"], "color_format": "#RRGGBB",
            "player": "D3D11 per-surface shading", "binding": "linked, refreshed on viewport or player compilation",
            "transfer": "UV maps and a glTF preview card approximate the surface. Full detail stays in material.json.",
        }

    @staticmethod
    def material_presets() -> tuple[str, ...]:
        return MATERIAL_EDITOR_PRESETS

    @staticmethod
    def shader_backend_capabilities() -> dict[str, Any]:
        return shader_backend_capabilities()

    @staticmethod
    def available_game_templates() -> tuple[dict[str, Any], ...]:
        """List versioned project templates and variants shown by the editor."""

        from tech_connector.game_engine.authoring.game_template_service import available_game_templates

        return available_game_templates()

    @staticmethod
    def preview_game_template(
        template_id: str, variant_id: str = "", visual_style: str = "", quality_profile: str = "",
    ) -> dict[str, Any]:
        """Inspect a starter layout without creating any project files."""
        from tech_connector.game_engine.authoring.game_template_service import preview_template_world
        return preview_template_world(template_id, variant_id, visual_style, quality_profile)

    @staticmethod
    def available_game_quality_profiles() -> tuple[dict[str, Any], ...]:
        """List the same resolution and scalability presets shown by the New Game UI."""

        from tech_connector.game_engine.authoring.game_template_service import available_game_quality_profiles

        return available_game_quality_profiles()

    @staticmethod
    def audit_game_template_parity() -> dict[str, Any]:
        """Report template-catalog and executable-runtime parity without overstating support."""

        from tech_connector.game_engine.authoring.game_template_service import audit_game_template_parity

        return audit_game_template_parity()

    @staticmethod
    def gameplay_graph_operation_catalog(query: str = "") -> tuple[dict[str, Any], ...]:
        """Search the native executable graph-operation catalog without mutating a graph."""
        needle = str(query).strip().casefold()
        rows = [
            {"operation": name, "available": True, "source": "native_graph_registry"}
            for name in create_default_graph_operation_registry().operation_names()
            if not needle or needle in name.casefold()
        ]
        return tuple(rows)

    @staticmethod
    def describe_gameplay_graph_operation(operation: str) -> dict[str, Any]:
        """Describe whether a native graph action resolves to an executable handler."""
        handler = create_default_graph_operation_registry().resolve(operation)
        return {
            "operation": str(operation), "available": callable(handler),
            "handler": getattr(handler, "__name__", "") if callable(handler) else "",
            "source": "native_graph_registry",
        }

    @staticmethod
    def probe_gameplay_graph_operation(operation: str) -> dict[str, Any]:
        """Probe a native graph action without executing it or changing an asset."""
        return _EditorCatalog.describe_gameplay_graph_operation(operation)

    @staticmethod
    def get_device_template_target_contract() -> dict[str, Any]:
        """Describe the physical OpenXR and handheld-AR qualification contract."""
        from tech_connector.game_engine.integration.device_template_matrix_qualification_service import (
            device_template_target_contract,
        )
        return device_template_target_contract()


class TCEditorAPI:
    """Stable Python surface used by the UI, scripts, tests, and assisted workflows."""

    def __init__(
        self,
        project_root: str | Path,
        *,
        database: AssetDatabase | None = None,
        registry: AssetTypeRegistry | None = None,
    ) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.registry = registry or builtin_asset_type_registry()
        self.database = database or AssetDatabase(self.project_root / ".tech_connector" / "assets.sqlite3")
        self.assets = AssetOperationsService(self.project_root, self.database, self.registry)
        self.content_browser = ContentBrowserLifecycleService(
            self.project_root, self.database, self.registry, self.assets,
        )
        self.exports = AssetExportService(self.project_root, self.database, self.registry)
        self.production = AssetProductionService(self.project_root, self.database, self.registry)
        self.bulk_assets = BulkAssetOperationService(
            self.project_root, self.database, operations=self.assets,
            production=self.production, exports=self.exports,
        )
        self.prefabs = PrefabService(self.project_root, self.database)
        self.materials = MaterialService(self.project_root, self.database)
        self.animation = AnimationAssetService(self.project_root, self.database)
        self.effects = EffectAssetService(self.project_root, self.database)
        self.audio = AudioAssetService(self.project_root, self.database)
        self.sequence = SequenceAssetService(self.project_root, self.database)
        self.gameplay = GameplayFoundationService(self.project_root, self.database)
        self.gameplay_classes = GameplayClassService(self.project_root, self.database)
        self.behavior_graphs = BehaviorGraphAssetService(self.project_root, self.database)
        self.image_projects = ImageProjectAssetService(self.project_root, self.database)
        self.world = WorldAssetService(self.project_root, self.database)
        self.world_builds = WorldBuildService(self.project_root, self.database)
        self.ui_documents = UIDocumentAssetService(self.project_root, self.database)
        self.procedural = ProceduralGraphAssetService(self.project_root, self.database)
        self.rig_assets = RigAssetService(self.project_root, self.database)
        self.source_assets = SourceAssetService(self.project_root, self.database)
        self.pipeline_assets = PipelineAssetService(self.project_root, self.database)
        self.rendering_assets = RenderingAssetService(self.project_root, self.database)
        self.animation_production = AnimationProductionService(self.project_root, self.database)
        self.simulation_assets = SimulationAssetService(self.project_root, self.database)
        self.physics_products = PhysicsProductService(self.project_root, self.database)
        self.gameplay_systems = GameplaySystemAssetService(self.project_root, self.database)
        self.ui_2d_assets = UI2DAssetService(self.project_root, self.database)
        self.audio_production = AudioProductionAssetService(self.project_root, self.database)
        self.media_production = MediaProductionAssetService(self.project_root, self.database)
        self.canonical_geometry = CanonicalGeometryService(self.project_root, self.database)
        self.static_mesh_runtime = StaticMeshRuntimeService(self.project_root, self.database)
        self.video_runtime = VideoRuntimeService(self.project_root, self.database)
        self.font_runtime = FontRuntimeService(self.project_root, self.database)
        self.level_authoring = LevelActorAuthoringService(self.project_root, self.database)
        self._procedural_simulations: dict[str, ProceduralSimulationSession] = {}
        self.gameplay_debug_sessions = default_graph_debug_session_manager()

    @staticmethod
    def preview_animation_assist(
        pose: Mapping[str, Sequence[float]], *,
        pins: Sequence[Mapping[str, Any]] = (), chains: Sequence[Mapping[str, Any]] = (),
        masses: Mapping[str, float] | None = None, pelvis_control: str = "",
        balance: float = 1.0, ground_tolerance: float = 0.02,
    ) -> dict[str, Any]:
        """Preview pinned-control, contact, and balance-aware pose assistance."""
        return preview_assisted_pose(
            pose, pins=pins, chains=chains, masses=masses,
            pelvis_control=pelvis_control, balance=balance,
            ground_tolerance=ground_tolerance,
        )

    @staticmethod
    def apply_animation_assist(
        rig_graph: Any, take_id: str, preview: Mapping[str, Any], *,
        frame: int, current_pose: Mapping[str, Sequence[float]],
        layer_name: str = "Animation Assistant",
    ) -> dict[str, Any]:
        """Apply an approved preview to an undoable additive animation layer."""
        return apply_assisted_pose(
            rig_graph, take_id, preview, frame=frame,
            current_pose=current_pose, layer_name=layer_name,
        )

    @staticmethod
    def undo_animation_assist(rig_graph: Any, receipt: Mapping[str, Any]) -> dict[str, Any]:
        """Restore the exact animation state captured by an assistant apply."""
        return undo_assisted_pose(rig_graph, receipt)

    @staticmethod
    def train_animation_assistant_model(
        pose_examples: Sequence[Mapping[str, Sequence[float]]], *,
        motion_examples: Sequence[Sequence[Mapping[str, Sequence[float]]]] = (),
        anchor_control: str = "hips", style: str = "general",
    ) -> dict[str, Any]:
        """Train a portable local pose-completion and timing model."""
        return train_animation_learning_model(
            pose_examples, motion_examples=motion_examples,
            anchor_control=anchor_control, style=style,
        )

    @staticmethod
    def preview_learned_animation_pose(
        model: Mapping[str, Any], base_pose: Mapping[str, Sequence[float]],
        sparse_targets: Mapping[str, Sequence[float]], **options: Any,
    ) -> dict[str, Any]:
        """Predict the remaining body and pass it through deterministic validation."""
        return preview_learned_assisted_pose(model, base_pose, sparse_targets, **options)

    @staticmethod
    def generate_animation_inbetweens(
        model: Mapping[str, Any], start_pose: Mapping[str, Sequence[float]],
        end_pose: Mapping[str, Sequence[float]], *, frame_count: int,
        contact_holds: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Generate locally learned timing with explicit planted-contact holds."""
        return generate_learned_inbetweens(
            model, start_pose, end_pose, frame_count=frame_count,
            contact_holds=contact_holds,
        )

    @staticmethod
    def apply_animation_inbetweens(
        rig_graph: Any, take_id: str, generation: Mapping[str, Any], *,
        start_frame: int, current_start_pose: Mapping[str, Sequence[float]],
        current_end_pose: Mapping[str, Sequence[float]],
        layer_name: str = "AI Inbetweening",
    ) -> dict[str, Any]:
        """Apply reviewed inbetweens to a separate undoable override layer."""
        return apply_learned_inbetweens(
            rig_graph, take_id, generation, start_frame=start_frame,
            current_start_pose=current_start_pose, current_end_pose=current_end_pose,
            layer_name=layer_name,
        )

    @staticmethod
    def train_temporal_animation_assistant(examples: Sequence[Mapping[str, Any]], **options: Any) -> dict[str, Any]:
        """Train a portable transform, style, trajectory, and contact-aware local model."""
        return train_temporal_animation_model(examples, **options)

    @staticmethod
    def predict_temporal_animation_pose(
        model: Mapping[str, Any], base_pose: Mapping[str, Sequence[float]],
        sparse_targets: Mapping[str, Sequence[float]], **options: Any,
    ) -> dict[str, Any]:
        """Predict translations and quaternion rotations with collision-safe fallback."""
        return predict_temporal_animation(model, base_pose, sparse_targets, **options)

    @staticmethod
    def bundled_temporal_animation_model() -> dict[str, Any]:
        """Inspect and hash-verify the qualified bundled pose-completion model."""
        return bundled_temporal_model()

    def create_animation_fx_human_review(
        self, *, participant_id: str, build_id: str, scenario: str, reviewer_id: str = "",
    ) -> dict[str, Any]:
        """Create an empty, explicitly human animation/FX review session."""
        from tech_connector.game_engine.integration.animation_fx_human_evaluation_service import (
            create_animation_fx_review_session,
        )
        root = self.project_root / ".tech_connector" / "quality" / "animation_fx"
        return create_animation_fx_review_session(
            root, participant_id=participant_id, build_id=build_id,
            scenario=scenario, reviewer_id=reviewer_id,
        )

    def complete_animation_fx_human_review(
        self, session_path: str | Path, **results: Any,
    ) -> dict[str, Any]:
        """Record ratings and attestation supplied by the session participant."""
        from tech_connector.game_engine.integration.animation_fx_human_evaluation_service import (
            complete_animation_fx_review_session,
        )
        return complete_animation_fx_review_session(session_path, **results)

    def evaluate_animation_fx_human_reviews(
        self, *, minimum_sessions: int = 25, minimum_mean_rating: float = 4.0,
    ) -> dict[str, Any]:
        """Emit a fail-closed human-quality receipt without synthesizing evidence."""
        from tech_connector.game_engine.integration.animation_fx_human_evaluation_service import (
            evaluate_animation_fx_human_reviews,
        )
        root = self.project_root / ".tech_connector" / "quality" / "animation_fx"
        return evaluate_animation_fx_human_reviews(
            root, minimum_sessions=minimum_sessions,
            minimum_mean_rating=minimum_mean_rating,
        )

    @staticmethod
    def generate_temporal_animation_frames(
        model: Mapping[str, Any], start_pose: Mapping[str, Sequence[float]],
        end_pose: Mapping[str, Sequence[float]], **options: Any,
    ) -> dict[str, Any]:
        """Generate quaternion, trajectory, style, and contact-aware inbetweens."""
        return generate_temporal_animation(model, start_pose, end_pose, **options)

    @staticmethod
    def apply_temporal_animation_frames(
        rig_graph: Any, take_id: str, generation: Mapping[str, Any], **options: Any,
    ) -> dict[str, Any]:
        """Apply reviewed temporal transforms to a separate undoable override layer."""
        return apply_temporal_animation(rig_graph, take_id, generation, **options)

    @staticmethod
    def solve_animation_environment_collisions(
        pose: Mapping[str, Sequence[float]], colliders: Sequence[Mapping[str, Any]], **options: Any,
    ) -> dict[str, Any]:
        return solve_environment_pose_collisions(pose, colliders, **options)

    @staticmethod
    def solve_animation_interactions(
        actor_poses: Mapping[str, Mapping[str, Sequence[float]]],
        constraints: Sequence[Mapping[str, Any]], **options: Any,
    ) -> dict[str, Any]:
        return solve_multi_actor_interactions(actor_poses, constraints, **options)

    @staticmethod
    def build_animation_environment_mesh(
        vertices: Sequence[Sequence[float]], faces: Sequence[Sequence[int]], **options: Any,
    ) -> dict[str, Any]:
        return build_animation_mesh_collider(vertices, faces, **options)

    @staticmethod
    def solve_animation_geometry_contacts(
        pose: Mapping[str, Sequence[float]], colliders: Sequence[Mapping[str, Any]], **options: Any,
    ) -> dict[str, Any]:
        return solve_pose_against_geometry(pose, colliders, **options)

    @staticmethod
    def solve_animation_prop_constraints(
        actors: Mapping[str, Mapping[str, Any]], constraints: Sequence[Mapping[str, Any]], **options: Any,
    ) -> dict[str, Any]:
        return solve_prop_interactions(actors, constraints, **options)

    @staticmethod
    def synthesize_multi_actor_animation(
        models: Mapping[str, Mapping[str, Any]], actors: Mapping[str, Mapping[str, Any]], **options: Any,
    ) -> dict[str, Any]:
        return synthesize_multi_actor_motion(models, actors, **options)

    @staticmethod
    def evaluate_generated_animation(frames: Sequence[Mapping[str, Any]], **options: Any) -> dict[str, Any]:
        return evaluate_animation_quality(frames, **options)

    @staticmethod
    def audit_animation_training_library(manifest: Mapping[str, Any], **options: Any) -> dict[str, Any]:
        return audit_motion_training_library(manifest, **options)

    def create_asset(self, type_id: str, name: str, *, folder: str | Path = "Assets", properties: Mapping[str, Any] | None = None):
        """Create a named asset of the given type with the supplied initial properties in the project folder."""
        return self.assets.create_asset(type_id, name, folder=folder, properties=dict(properties or {}))

    def facs_control_catalog(self) -> list[dict[str, Any]]:
        """Return the editable FACS/ARKit-compatible facial control catalog."""
        return [asdict(control) for control in default_facs_controls()]

    @staticmethod
    def facial_corrective_joint_catalog() -> dict[str, Any]:
        """Return the default layered facial corrective skeleton and drivers."""
        return build_facial_corrective_joint_rig()

    @staticmethod
    def evaluate_facial_corrective_joint_rig(
        rig: Mapping[str, Any], controls: Mapping[str, float], *,
        corrective_weights: Mapping[str, float] | None = None,
        lod_level: int = 0,
    ) -> dict[str, Any]:
        return evaluate_facial_corrective_joints(
            rig, controls, corrective_weights=corrective_weights, lod_level=lod_level,
        )

    @staticmethod
    def calibrate_facial_corrective_joint_rig(
        rig: Mapping[str, Any], landmarks: Mapping[str, Sequence[float]], **options: Any,
    ) -> dict[str, Any]:
        """Fit the corrective skeleton and motion scale to character landmarks."""
        return calibrate_facial_corrective_joint_rig(rig, landmarks, **options)

    def create_facs_facial_rig(
        self, name: str, *, rig_definition_asset_id: str = "",
        blend_shape_deformer_id: str = "", controls: Sequence[Mapping[str, Any]] | None = None,
        correctives: Sequence[Mapping[str, Any]] = (),
        oral_cavity_profile: Mapping[str, float] | None = None,
        folder: str | Path = "Assets/Characters/Rigging",
    ):
        payload = build_facs_facial_rig(
            controls=controls, blend_shape_deformer_id=blend_shape_deformer_id,
            correctives=correctives, oral_cavity_profile=oral_cavity_profile, rig_id=str(name),
        )
        return self.rig_assets.create("tc.facial_rig", name, folder=folder, properties={
            "rig_definition_asset_id": str(rig_definition_asset_id),
            "controls": payload["controls"], "solver": payload["solver"],
            "poses": [], "correctives": payload["correctives"],
            "corrective_joint_rig": payload["corrective_joint_rig"],
            "oral_cavity_profile": payload["oral_cavity_profile"],
            "surface_material_profile": default_character_surface_material_set(),
            "blend_shape_deformer_id": payload["blend_shape_deformer_id"],
            "fallback_policy": payload["fallback_policy"], "facs_schema": payload["schema"],
        })

    @staticmethod
    def evaluate_facs_facial_rig(rig: Mapping[str, Any], values: Mapping[str, float]) -> dict[str, Any]:
        return evaluate_facs_controls(rig, values)

    @staticmethod
    def facs_transfer_contract(rig: Mapping[str, Any], destination: str) -> dict[str, Any]:
        return facs_dcc_contract(rig, destination)

    @staticmethod
    def build_facial_dcc_transfer_package(
        rig: Mapping[str, Any], destination: str,
    ) -> dict[str, Any]:
        """Package every facial layer with explicit native, adapter, or bake routes."""
        return build_facial_dcc_transfer_package(rig, destination)

    @staticmethod
    def validate_facial_dcc_transfer_package(
        package: Mapping[str, Any],
    ) -> list[dict[str, str]]:
        return validate_facial_dcc_transfer_package(package)

    @staticmethod
    def build_facial_dcc_application_plan(package: Mapping[str, Any]) -> dict[str, Any]:
        """Return transactional host operations and strict readback requirements."""
        return build_facial_dcc_application_plan(package)

    @staticmethod
    def verify_facial_dcc_readback(
        package: Mapping[str, Any], readback: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Verify that a host or exporter actually created every facial layer."""
        return verify_facial_dcc_readback(package, readback)

    def create_pose_space_deformer(
        self, name: str, correctives: Sequence[Mapping[str, Any]], *,
        rig_definition_asset_id: str = "", base_mesh_asset_id: str = "",
        corrective_shape_set_asset_id: str = "", blend_shape_deformer_id: str = "",
        folder: str | Path = "Assets/Characters/Rigging",
    ):
        payload = build_pose_space_deformer(
            correctives, deformer_id=str(name), blend_shape_deformer_id=blend_shape_deformer_id,
        )
        return self.rig_assets.create("tc.pose_space_deformer", name, folder=folder, properties={
            "rig_definition_asset_id": str(rig_definition_asset_id),
            "base_mesh_asset_id": str(base_mesh_asset_id),
            "corrective_shape_set_asset_id": str(corrective_shape_set_asset_id),
            "deformers": [payload],
        })

    @staticmethod
    def evaluate_pose_space_deformer(
        correctives: Sequence[Mapping[str, Any]], pose_values: Mapping[str, float],
    ) -> dict[str, float]:
        return evaluate_pose_space_correctives(correctives, pose_values)

    @staticmethod
    def create_viseme_curves(
        phonemes: Sequence[Mapping[str, Any]], *, anticipation: float = 0.045, release: float = 0.07,
    ) -> dict[str, Any]:
        return build_viseme_curves(phonemes, anticipation=anticipation, release=release)

    @staticmethod
    def evaluate_viseme_curves(curves: Mapping[str, Any], time_seconds: float) -> dict[str, float]:
        return evaluate_viseme_curves(curves, time_seconds)

    @staticmethod
    def evaluate_facial_wrinkles(controls: Mapping[str, float]) -> dict[str, dict[str, float]]:
        return evaluate_wrinkle_drivers(controls)

    @staticmethod
    def facial_expression_controls(
        rig: Mapping[str, Any], expression: str | Mapping[str, Any], *, weight: float = 1.0,
    ) -> dict[str, float]:
        """Resolve a saved expression or viseme into semantic FACS controls."""
        return facial_expression_controls(rig, expression, weight=weight)

    @staticmethod
    def evaluate_facial_performance(
        rig: Mapping[str, Any], controls: Mapping[str, float] | None = None, **options: Any,
    ) -> dict[str, Any]:
        """Evaluate shapes, corrective joints, wrinkles, and character materials together."""
        return evaluate_facial_performance(rig, controls, **options)

    @staticmethod
    def compile_facial_evaluation_plan(rig: Mapping[str, Any]) -> dict[str, Any]:
        """Compile immutable facial data once for fast repeated in-process evaluation."""
        return compile_facs_evaluation_plan(rig)

    @staticmethod
    def resolve_facial_control_interactions(controls: Mapping[str, float]) -> dict[str, Any]:
        """Reconcile contradictory directional, eyelid, jaw, and lip controls."""
        return resolve_facial_control_interactions(controls)

    @staticmethod
    def character_surface_material_profile(*, quality: str = "cinematic") -> dict[str, Any]:
        return default_character_surface_material_set(quality=quality)

    @staticmethod
    def qualify_default_character() -> dict[str, Any]:
        """Verify the complete bundled character and its accelerated native cache."""
        return qualify_bundled_default_character()

    @staticmethod
    def build_default_character_native_cache(
        output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Rebuild the release cache without changing the source FBX contract."""
        return build_bundled_character_native_cache(output_path)

    @staticmethod
    def validate_character_surface_material_profile(value: Mapping[str, Any]) -> list[dict[str, str]]:
        return validate_character_surface_material_set(value)

    @staticmethod
    def evaluate_character_surface_material_profile(
        value: Mapping[str, Any], controls: Mapping[str, float], **options: Any,
    ) -> dict[str, Any]:
        return evaluate_character_surface_materials(value, controls, **options)

    @staticmethod
    def evaluate_eye_pupil_adaptation(
        iris_profile: Mapping[str, Any], *, scene_luminance_lux: float, **options: Any,
    ) -> dict[str, Any]:
        return evaluate_eye_pupil_adaptation(
            iris_profile, scene_luminance_lux=scene_luminance_lux, **options,
        )

    @staticmethod
    def resolve_character_surface_material_lod(
        value: Mapping[str, Any], *, distance_m: float = 0.0,
        requested_quality: str | None = None, platform: str = "desktop",
    ) -> dict[str, Any]:
        """Resolve the runtime skin/eye/mouth/hair quality tier for a camera distance."""
        return resolve_character_surface_runtime_profile(
            value, distance_m=distance_m, requested_quality=requested_quality,
            platform=platform,
        )

    @staticmethod
    def plan_character_surface_bindings(
        mesh_slots: Sequence[str | Mapping[str, Any]], *,
        material_set: Mapping[str, Any] | None = None,
        overrides: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Infer imported character surface roles and preserve ambiguous rows for review."""
        return infer_character_surface_bindings(
            mesh_slots, material_set=material_set, overrides=overrides,
        )

    @staticmethod
    def validate_character_surface_bindings(plan: Mapping[str, Any]) -> list[dict[str, str]]:
        return validate_character_surface_bindings(plan)

    @staticmethod
    def compile_character_surface_bindings(plan: Mapping[str, Any]) -> bytes:
        """Compile only a reviewed, unambiguous surface assignment plan."""
        return compile_character_surface_bindings(plan)

    def create_character_surface_materials(
        self, name: str, *, quality: str = "cinematic",
        folder: str | Path = "Assets/Characters/Materials",
    ) -> dict[str, Any]:
        """Create editable skin, eye, tearline, teeth, tongue, and hair materials."""
        from .asset_operations_service import _safe_asset_name
        from .character_surface_material_service import SURFACE_PRESETS
        from .material_asset_service import MATERIAL_SCHEMA, material_preset

        profile = default_character_surface_material_set(quality=quality)
        compiled = compile_character_surface_material_set(profile, platform="desktop", quality=quality)
        documents = []
        for surface, preset in SURFACE_PRESETS.items():
            properties = material_preset(preset)
            properties.update(profile[surface])
            payload = {
                "schema": MATERIAL_SCHEMA, "type_id": "tc.material",
                "name": _safe_asset_name(f"{name}_{surface.title().replace('_', '')}"),
                "properties": properties,
            }
            documents.append((payload, {"character_surface": surface, "quality": profile["quality"]}, ()))
        receipts = self.materials.operations._create_documents(folder, documents)
        assets = {role: receipt.asset_id for role, receipt in zip(SURFACE_PRESETS, receipts)}
        return {
            "schema": profile["schema"], "name": str(name), "quality": str(quality),
            "materials": assets, "profile": profile, "compiled_bytes": len(compiled),
        }

    @staticmethod
    def solve_eye_gaze(left_eye: Sequence[float], right_eye: Sequence[float], target: Sequence[float]) -> dict[str, Any]:
        return solve_eye_gaze(left_eye, right_eye, target)

    @staticmethod
    def evaluate_eye_gaze_controls(
        gaze_solution: Mapping[str, Any], **options: Any,
    ) -> dict[str, Any]:
        return eye_gaze_facs_controls(gaze_solution, **options)

    @staticmethod
    def solve_tongue(joint_count: int, *, curl: float = 0.0, side: float = 0.0, extension: float = 0.0) -> dict[str, Any]:
        return solve_tongue_chain(joint_count, curl=curl, side=side, extension=extension)

    @staticmethod
    def solve_tongue_oral_contact(
        tongue_solution: Mapping[str, Any], **options: Any,
    ) -> dict[str, Any]:
        """Constrain a solved tongue against teeth, palate, floor, and mouth corners."""
        return solve_tongue_oral_contact(tongue_solution, **options)

    def ingest_source_asset(
        self, source_path: str | Path, *, type_id: str = "", provider: str = "", name: str = "",
        properties: Mapping[str, Any] | None = None, progress_callback=None, cancellation_event=None,
    ):
        """Ingest a source asynchronously-friendly: callers can report byte progress and cancel hashing/copying."""
        return self.source_assets.ingest(
            source_path, type_id=type_id, provider=provider, name=name, properties=properties,
            progress_callback=progress_callback, cancellation_event=cancellation_event,
        )

    def create_source_variant_set(
        self, name: str, source_asset_id: str, variants: Sequence[Mapping[str, Any]], *,
        selection: str = "", fallback: str = "",
    ):
        return self.source_assets.create_variant_set(
            name, source_asset_id, variants, selection=selection, fallback=fallback,
        )

    def create_source_reference(
        self, name: str, target_source_asset_id: str, *, namespace: str = "",
        variant: str = "", load_mode: str = "loaded", overrides: Mapping[str, Any] | None = None,
    ):
        """Create a dependency-tracked DCC/USD source reference."""
        return self.source_assets.create_reference(
            name, target_source_asset_id, namespace=namespace, variant=variant,
            load_mode=load_mode, overrides=overrides,
        )

    def create_source_dependency_manifest(
        self, name: str, root_asset_ids: Sequence[str], *, strict: bool = True, notes: str = "",
    ):
        """Create and populate a deterministic dependency-closure manifest."""
        return self.source_assets.create_dependency_manifest(
            name, root_asset_ids, strict=strict, notes=notes,
        )

    def create_dcc_publish_package(
        self, name: str, root_asset_ids: Sequence[str], *, version: str = "1.0.0", status: str = "draft",
        validation_rule_set_asset_id: str = "",
    ):
        return self.source_assets.create_publish_package(
            name, root_asset_ids, version=version, status=status,
            validation_rule_set_asset_id=validation_rule_set_asset_id,
        )

    def validate_source_asset(self, asset_id: str, *, deep_hash: bool = False) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.source_assets.validate(asset_id, deep_hash=deep_hash)]

    def cook_source_asset(self, asset_id: str, *, platform: str = "editor", quality: str = "source") -> DerivedArtifact:
        return self.source_assets.cook_manifest(asset_id, platform=platform, quality=quality)

    def create_pipeline_asset(
        self, type_id: str, name: str, *, folder: str | Path = "Assets/Pipeline",
        properties: Mapping[str, Any] | None = None,
    ):
        return self.pipeline_assets.create(type_id, name, folder=folder, properties=properties)

    def get_pipeline_asset(self, asset_id: str) -> dict[str, Any]:
        return self.pipeline_assets.properties(asset_id)

    def update_pipeline_asset(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.pipeline_assets.update(asset_id, values)

    def validate_pipeline_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.pipeline_assets.validate(asset_id)]

    def cook_pipeline_asset(
        self, asset_id: str, *, platform: str = "editor", quality: str = "development",
    ) -> DerivedArtifact:
        return self.pipeline_assets.cook(asset_id, platform=platform, quality=quality)

    def execute_pipeline_asset(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Resolve platform/build profiles, bundles, cook/package/patch plans, tests, budgets, presets, and plugins."""
        return self.pipeline_assets.execute(asset_id, context=context)

    def create_rendering_asset(
        self, type_id: str, name: str, *, folder: str | Path = "Assets/Rendering",
        properties: Mapping[str, Any] | None = None,
    ):
        return self.rendering_assets.create(type_id, name, folder=folder, properties=properties)

    def get_rendering_asset(self, asset_id: str) -> dict[str, Any]:
        return self.rendering_assets.properties(asset_id)

    def update_rendering_asset(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.rendering_assets.update(asset_id, values)

    def validate_rendering_asset(self, asset_id: str, *, platform: str = "desktop") -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.rendering_assets.validate(asset_id, platform=platform)]

    def cook_rendering_asset(
        self, asset_id: str, *, platform: str = "desktop", quality: str = "high",
    ) -> DerivedArtifact:
        return self.rendering_assets.cook(asset_id, platform=platform, quality=quality)

    def execute_rendering_asset(
        self, asset_id: str, *, context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a rendering graph, texture product, lighting profile, pipeline, or bake plan."""
        return self.rendering_assets.execute(asset_id, context=context)

    def create_animation_production_asset(self, type_id: str, name: str, *, folder: str | Path = "Assets/Animation", properties: Mapping[str, Any] | None = None):
        return self.animation_production.create(type_id, name, folder=folder, properties=properties)

    def get_animation_production_asset(self, asset_id: str) -> dict[str, Any]:
        return self.animation_production.properties(asset_id)

    def update_animation_production_asset(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.animation_production.update(asset_id, values)

    def validate_animation_production_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.animation_production.validate(asset_id)]

    def cook_animation_production_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.animation_production.cook(asset_id, platform=platform, quality=quality)

    def execute_animation_production_asset(
        self, asset_id: str, *, context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Evaluate montage, notify, curve, trajectory, pose, root-motion, or Motion Matching assets."""
        return self.animation_production.execute(asset_id, context=context)

    def create_motion_matching_schema(
        self, name: str, *, skeleton_asset_id: str = "",
        channels: Sequence[Mapping[str, Any] | str] = ("trajectory",), sample_rate: float = 30.0,
        folder: str | Path = "Assets/Animation/MotionMatching",
    ):
        """Create a Motion Matching feature schema for pose search. sample_rate is in Hz."""
        if skeleton_asset_id and self.database.asset(skeleton_asset_id) is None:
            raise KeyError(f"Unknown Motion Matching skeleton: {skeleton_asset_id}")
        normalized = []
        for index, value in enumerate(channels):
            row = deepcopy(dict(value)) if isinstance(value, Mapping) else {"type": str(value)}
            row.setdefault("id", str(row.get("type") or f"channel_{index + 1}"))
            row.setdefault("weight", 1.0); normalized.append(row)
        return self.animation_production.create(
            "tc.motion_matching_schema", name, folder=folder,
            properties={"skeleton_asset_id": str(skeleton_asset_id), "channels": normalized, "sample_rate": float(sample_rate)},
        )

    def add_motion_matching_schema_channel(
        self, asset_id: str, channel_type: str, *, bone_name: str = "", channel_id: str = "",
        weight: float = 1.0, settings: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Add a trajectory or pose feature channel to a Motion Matching schema."""
        self._require_asset_type(asset_id, "tc.motion_matching_schema")
        values = self.animation_production.properties(asset_id)
        channels = [deepcopy(dict(row)) for row in values.get("channels") or ()]
        stable_id = str(channel_id or (f"{channel_type}_{bone_name}" if bone_name else channel_type)).strip().replace(" ", "_")
        if not stable_id or any(str(row.get("id") or row.get("type") or "") == stable_id for row in channels):
            raise ValueError(f"Motion Matching schema channel already exists or has no ID: {stable_id}")
        channel = {"id": stable_id, "type": str(channel_type), "weight": float(weight), **deepcopy(dict(settings or {}))}
        if bone_name: channel["bone_name"] = str(bone_name)
        channels.append(channel); values["channels"] = channels
        self.animation_production.update(asset_id, values)
        return {"asset_id": asset_id, **deepcopy(channel)}

    def create_motion_matching_database(
        self, name: str, *, skeleton_asset_id: str = "", animation_asset_ids: Sequence[str] = (),
        schema_asset_id: str = "", sample_rate: float = 30.0, allow_draft: bool = False,
        folder: str | Path = "Assets/Animation/MotionMatching",
    ):
        """Create a Motion Matching database. An explicit allow_draft permits a schema-only
        document without skeleton or clips. Inspect its dependency issues before runtime use.
        """
        self._require_registered_assets(animation_asset_ids, "Motion Matching animation")
        if skeleton_asset_id:
            self._require_asset_type(skeleton_asset_id, "tc.skeleton")
        elif allow_draft is not True or animation_asset_ids or not schema_asset_id:
            raise ValueError("A skeleton is required except for an explicit schema-only draft.")
        if schema_asset_id:
            self._require_asset_type(schema_asset_id, "tc.motion_matching_schema")
        features = [
            str(row.get("type") or row.get("id") or "")
            for row in (self.animation_production.properties(schema_asset_id).get("channels") or ())
        ] if schema_asset_id else ["trajectory", "feet", "hips"]
        return self.animation_production.create(
            "tc.motion_matching_database", name, folder=folder, properties={
                "skeleton_asset_id": str(skeleton_asset_id), "schema_asset_id": str(schema_asset_id),
                "clip_asset_ids": list(dict.fromkeys(str(value) for value in animation_asset_ids)),
                "features": features, "state_tags": {}, "sample_rate": float(sample_rate),
            },
        )

    def inspect_motion_matching_database(self, asset_id: str) -> dict[str, Any]:
        """Inspect database clips, feature schema, state tags, and dependency health."""
        self._require_asset_type(asset_id, "tc.motion_matching_database")
        values = self.animation_production.properties(asset_id)
        issues = [item.to_dict() for item in self.animation_production.validate(asset_id)]
        return {"asset_id": asset_id, "properties": values, "issues": issues,
                "missing_inputs": {key: not bool(values.get(key))
                                   for key in ("skeleton_asset_id", "clip_asset_ids")},
                "valid": not any(row["severity"] == "error" for row in issues)}

    def add_motion_matching_animation(self, asset_id: str, animation_asset_id: str) -> dict[str, Any]:
        """Add one registered animation to a Motion Matching search database."""
        self._require_asset_type(asset_id, "tc.motion_matching_database")
        self._require_registered_assets((animation_asset_id,), "Motion Matching animation")
        values = self.animation_production.properties(asset_id)
        clips = list(dict.fromkeys([*(str(value) for value in values.get("clip_asset_ids") or ()), str(animation_asset_id)]))
        values["clip_asset_ids"] = clips; self.animation_production.update(asset_id, values)
        return {"asset_id": asset_id, "animation_asset_id": str(animation_asset_id), "clip_asset_ids": clips}

    def remove_motion_matching_animation(self, asset_id: str, animation_asset_id: str) -> dict[str, Any]:
        """Remove one animation and its state-tag memberships from a Motion Matching database."""
        self._require_asset_type(asset_id, "tc.motion_matching_database")
        values = self.animation_production.properties(asset_id)
        clips = [str(value) for value in values.get("clip_asset_ids") or () if str(value) != str(animation_asset_id)]
        if len(clips) == len(values.get("clip_asset_ids") or ()):
            return {"asset_id": asset_id, "removed": False, "clip_asset_ids": clips}
        tags = {
            str(key): [str(value) for value in members if str(value) != str(animation_asset_id)]
            for key, members in dict(values.get("state_tags") or {}).items()
        }
        values.update({"clip_asset_ids": clips, "state_tags": tags}); self.animation_production.update(asset_id, values)
        return {"asset_id": asset_id, "removed": True, "clip_asset_ids": clips}

    def add_motion_matching_state_animations(
        self, asset_id: str, animation_asset_ids: Sequence[str], state_tag: str,
    ) -> dict[str, Any]:
        """Add animations to the database and one named state/search tag atomically."""
        self._require_asset_type(asset_id, "tc.motion_matching_database")
        self._require_registered_assets(animation_asset_ids, "Motion Matching animation")
        values = self.animation_production.properties(asset_id)
        incoming = [str(value) for value in animation_asset_ids]
        clips = list(dict.fromkeys([*(str(value) for value in values.get("clip_asset_ids") or ()), *incoming]))
        tags = deepcopy(dict(values.get("state_tags") or {}))
        tags[str(state_tag)] = list(dict.fromkeys([*(str(value) for value in tags.get(str(state_tag)) or ()), *incoming]))
        values.update({"clip_asset_ids": clips, "state_tags": tags}); self.animation_production.update(asset_id, values)
        return {"asset_id": asset_id, "state_tag": str(state_tag), "animation_asset_ids": tags[str(state_tag)]}

    def set_motion_matching_database_property(
        self, asset_id: str, property_name: str, value: Any,
    ) -> dict[str, Any]:
        """Set one Motion Matching database property and retain typed validation/readback."""
        self._require_asset_type(asset_id, "tc.motion_matching_database")
        values = self.animation_production.properties(asset_id); values[str(property_name)] = deepcopy(value)
        updated = self.animation_production.update(asset_id, values)
        return {"asset_id": asset_id, "property_name": str(property_name), "value": deepcopy(updated.get(str(property_name)))}

    def _require_asset_type(self, asset_id: str, expected_type: str) -> None:
        record = self.database.asset(str(asset_id))
        if record is None or record.asset_type != expected_type:
            raise ValueError(f"Asset is not {expected_type}: {asset_id}")

    def _require_registered_assets(self, asset_ids: Sequence[str], label: str) -> None:
        missing = [str(value) for value in asset_ids if self.database.asset(str(value)) is None]
        if missing: raise KeyError(f"Unknown {label} assets: " + ", ".join(missing))

    def available_scientific_simulations(self, preset_id: str = "") -> dict[str, Any]:
        """Discover SI experiments, physical materials, numerical modes and editable initial conditions."""
        from ..runtime import scientific_simulation as science
        from ..runtime.physical_quantities import material_presets

        return {"templates": science.templates(), "materials": material_presets(), "modes": list(science.MODES),
                "spec": science.template(preset_id) if preset_id else None,
                "units": "SI numbers or dimensional strings. Temperatures in kelvin. Positions relative to origin.",
                "required": (["volume.model", "volume.shape", "volume.size", "volume.temperature",
                              "bodies", "step", "steps"] if preset_id in science.volume_dynamics.PRESETS else
                             ["gas", "bodies", "step", "steps"] if preset_id == "shock_tube" else
                             ["bodies[].name", "bodies[].mass", "bodies[].position", "step", "steps"])}

    def place_mesh_effect(
        self, level_asset_id: str, mesh_asset_id: str, name: str, stages: Sequence[Mapping[str, Any]], *,
        position: Sequence[float] = (0., 0., 0.), scale: float = 1.,
        color: Sequence[float] = (.6, .4, .2),
    ) -> dict[str, Any]:
        """Place a tinted static mesh copy with ordered bend, taper, twist or melt stages and matching collision."""
        from ..authoring.playable_level_service import place_mesh_effect

        return place_mesh_effect(self, level_asset_id, mesh_asset_id, name, stages,
                                 position=position, scale=scale, color=color)

    def scientific_volume_from_mesh(
        self, mesh_asset_id: str, spec: Mapping[str, Any], *, mode: str = "solid", padding: float = .2,
    ) -> dict[str, Any]:
        """Seed a 3D physical field from an indexed mesh. Returns an editable definition without changing the mesh."""
        from copy import deepcopy
        from ..runtime import mesh_volume, scientific_simulation as science

        definition = deepcopy(dict(spec))
        if definition.get("domain") != "volume_3d":
            raise ValueError("Select a 3D preset before adding a source.")
        volume = definition["volume"]
        source = mesh_volume.from_asset(self, mesh_asset_id, volume["shape"], mode=mode, padding=padding)
        lower, upper = source["bounds"]
        volume.update(profile="mesh", source=source, size=[b-a for a, b in zip(lower, upper)])
        science.inspect_spec(definition)
        return dict(spec=definition, mode=mode, shape=volume["shape"], size=volume["size"],
                    occupied_cells=source["occupied_cells"])

    def bake_scientific_volume(
        self, level_asset_id: str, simulation_asset_id: str, *, sample: int = -1,
        channel: str = "temperature", value_range: Sequence[float] | None = None,
        temperature_range: Sequence[float] | None = None, center: Sequence[float] = (0., 1.5, 2.),
        size: Sequence[float] | None = None, extinction: float = 3., replace_existing: bool = False,
        playback_seconds: float = 0., target_mesh_asset_id: str = "", target_clip: str = "",
        target_time_s: float = 0., form_seconds: float = 0.,
        transfer_layers: list[dict[str, Any]] | None = None, visible: bool = True,
    ) -> dict[str, Any]:
        """Bake a verified 3D sample or timed sequence to a level. Confirm replacement, or supply an empty source to remove."""
        from ..authoring.playable_level_service import bake_scientific_volume

        return bake_scientific_volume(self, level_asset_id, simulation_asset_id, sample=sample,
                                      channel=channel, value_range=value_range, temperature_range=temperature_range,
                                      center=center, size=size, extinction=extinction, replace_existing=replace_existing,
                                      playback_seconds=playback_seconds, target_mesh_asset_id=target_mesh_asset_id,
                                      target_clip=target_clip, target_time_s=target_time_s, form_seconds=form_seconds,
                                      transfer_layers=transfer_layers, visible=visible)

    def set_volume_appearance(self, level_asset_id: str, *,
                              transfer_layers: list[dict[str, Any]] | None = None,
                              visible: bool | None = None) -> dict[str, Any]:
        """Edit density and heat layers without recomputing the simulation. An empty list resets shading."""
        from ..authoring.playable_level_service import set_volume_appearance
        return set_volume_appearance(self, level_asset_id, transfer_layers=transfer_layers, visible=visible)

    def set_wave_surface(self, level_asset_id: str, actor_id: str, *, amplitude: float = .12,
                         wavelength: float = 3., period: float = 2., direction: Sequence[float] = (0., 1.),
                         phase: float = 0., size: Sequence[float] | None = None, divisions: int = 48,
                         enabled: bool = True, water: Mapping[str, Any] | bool | None = None) -> dict[str, Any]:
        """Animate an upright static cube or restore it with enabled=False.

        Solid by default. Set water=True for buoyancy, or supply a mapping of density (kg/m³),
        depth (m), drag, angular_damping (1/s), flow ([world X,Z] m/s) and wake_strength (0–1).
        Omit water to keep existing settings. Set water=False to return to solid waves.
        """
        from ..authoring.wave_surfaces import set_wave_surface
        return set_wave_surface(self, level_asset_id, actor_id, amplitude=amplitude, wavelength=wavelength,
                                period=period, direction=direction, phase=phase, size=size, divisions=divisions,
                                enabled=enabled, water=water)

    def sample_wave_surface(self, level_asset_id: str, actor_id: str, *, u: float = .5, v: float = .5,
                            time_seconds: float = 0.) -> dict[str, Any]:
        """Read a position and support normal on the displaced collision triangles at a given time."""
        from ..authoring.wave_surfaces import sample_wave_surface
        return sample_wave_surface(self, level_asset_id, actor_id, u=u, v=v, time_seconds=time_seconds)

    def create_scientific_simulation(self, name: str, spec: Mapping[str, Any]) -> dict[str, Any]:
        """Save a validated physical experiment as a Garden procedural simulation graph."""
        from ..runtime.scientific_simulation import to_graph

        receipt = self.create_simulation_asset("tc.procedural_simulation_graph", name,
                                               properties={"graph": to_graph(spec), "fallback_policy": "error"})
        return self.inspect_scientific_simulation(receipt.asset_id)

    def inspect_scientific_simulation(self, asset_id: str) -> dict[str, Any]:
        """Read the authored initial conditions, units, solver limitations and memory estimate."""
        from ..runtime.scientific_simulation import from_graph, inspect_spec

        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.procedural_simulation_graph":
            raise ValueError("Choose a project simulation graph.")
        spec = from_graph(self.get_simulation_asset(asset_id).get("graph"))
        report = inspect_spec(spec)
        return {**report, "asset_id": asset_id, "spec": spec, "experiment": report["experiment"]}

    def update_scientific_simulation(
        self, asset_id: str, spec: Mapping[str, Any], *, expected_experiment: str = "",
    ) -> dict[str, Any]:
        """Replace a physical graph after validating all body names, initial states and links."""
        from ..runtime.scientific_simulation import to_graph

        previous = self.inspect_scientific_simulation(asset_id)
        if expected_experiment and previous["experiment"] != expected_experiment:
            raise ValueError("The experiment changed. Reload before editing.")
        self.update_simulation_asset(asset_id, {"graph": to_graph(spec)})
        return self.inspect_scientific_simulation(asset_id)

    def evaluate_scientific_simulation(
        self, *, asset_id: str = "", spec: Mapping[str, Any] | None = None,
        until_step: int | None = None, checkpoint: Mapping[str, Any] | None = None,
        include_frames: bool = False,
    ) -> dict[str, Any]:
        """Run a physical experiment and report measured gravity, energy and temperature with solver limits."""
        from ..runtime.scientific_simulation import simulate

        if bool(asset_id) == (spec is not None):
            raise ValueError("Provide one saved asset or one explicit experiment definition.")
        if asset_id:
            spec = self.inspect_scientific_simulation(asset_id)["spec"]
        result = simulate(spec, until_step=until_step, checkpoint=checkpoint)
        if not include_frames:
            result["sample_count"] = len(result.pop("frames"))
        # A paused experiment has a valid checkpoint but is not a verified final result.
        # Keep numerical status separate from the tool transport's own success receipt.
        return {"experiment": result}

    def create_simulation_asset(self, type_id: str, name: str, *, folder: str | Path = "Assets/Simulation", properties: Mapping[str, Any] | None = None):
        return self.simulation_assets.create(type_id, name, folder=folder, properties=properties)

    def ingest_simulation_products(self, provider: str, source_asset_id: str, products: Sequence[Mapping[str, Any]], *, folder: str | Path = "Assets/Simulation/Converted"):
        return self.simulation_assets.ingest_products(provider, source_asset_id, products, folder=folder)

    def get_simulation_asset(self, asset_id: str) -> dict[str, Any]:
        return self.simulation_assets.properties(asset_id)

    def update_simulation_asset(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.simulation_assets.update(asset_id, values)

    def validate_simulation_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.simulation_assets.validate(asset_id)]

    def cook_simulation_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.simulation_assets.cook(asset_id, platform=platform, quality=quality)

    def execute_simulation_asset(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Execute a particle, cache, solver, field, destruction, crowd, or baked-FX product."""
        return self.simulation_assets.execute(asset_id, context=context)

    def create_physics_product(self, type_id: str, name: str, *, folder: str | Path = "Assets/Physics", properties: Mapping[str, Any] | None = None):
        return self.physics_products.create(type_id, name, folder=folder, properties=properties)

    def get_physics_product(self, asset_id: str) -> dict[str, Any]:
        return self.physics_products.properties(asset_id)

    def update_physics_product(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.physics_products.update(asset_id, values)

    def validate_physics_product(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.physics_products.validate(asset_id)]

    def cook_physics_product(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.physics_products.cook(asset_id, platform=platform, quality=quality)

    def execute_physics_product(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Evaluate collision, material masks, joints, destruction, fields, vehicles, or buoyancy."""
        return self.physics_products.execute(asset_id, context=context)

    def create_gameplay_system_asset(self, type_id: str, name: str, *, folder: str | Path = "Assets/Gameplay", properties: Mapping[str, Any] | None = None):
        return self.gameplay_systems.create(type_id, name, folder=folder, properties=properties)

    def create_combat_damage_profile(
        self, name: str, *, profile_id: str = "", maximum_health: float = 100.0,
        body_zones: Sequence[Mapping[str, Any]] | None = None,
        gore_mode: str = "none", properties: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Gameplay/Combat",
    ):
        """Create a safe, editable character damage profile with useful humanoid zones."""
        values = _damage_profile_values(
            name, profile_id=profile_id, maximum_health=maximum_health, body_zones=body_zones,
            gore_mode=gore_mode, properties=properties,
        )
        return self.gameplay_systems.create(
            "tc.combat_damage_profile", name, folder=folder, properties=values,
        )

    def preview_combat_hit(
        self, profile_asset_id: str, *, hit: Mapping[str, Any], base_damage: float,
        health: float | None = None, resistance: float = 1.0,
        gore_mode: str = "",
    ) -> dict[str, Any]:
        """Preview one authoritative hit through the same resolver used by validation."""
        return _preview_combat_hit(
            self, profile_asset_id, hit=hit, base_damage=base_damage, health=health,
            resistance=resistance, gore_mode=gore_mode,
        )

    def configure_combat_body_zone(
        self, profile_asset_id: str, zone_id: str, *,
        bone_patterns: Sequence[str] | None = None,
        damage_multiplier: float | None = None, armor: float | None = None,
        stagger_multiplier: float | None = None, critical: bool | None = None,
        severable: bool | None = None, sever_threshold: float | None = None,
        detached_mesh_asset_id: str | None = None,
        wound_cap_asset_id: str | None = None,
        blood_effect_asset_id: str | None = None,
        impact_effect_asset_id: str | None = None,
        impact_audio_asset_id: str | None = None,
        impact_decal_asset_id: str | None = None,
        blood_decal_asset_id: str | None = None,
    ) -> dict[str, Any]:
        """Add or safely edit one hit zone without replacing the rest of the profile."""
        return _configure_combat_body_zone(
            self, profile_asset_id, zone_id, bone_patterns=bone_patterns,
            damage_multiplier=damage_multiplier, armor=armor, stagger_multiplier=stagger_multiplier,
            critical=critical, severable=severable, sever_threshold=sever_threshold,
            detached_mesh_asset_id=detached_mesh_asset_id, wound_cap_asset_id=wound_cap_asset_id,
            blood_effect_asset_id=blood_effect_asset_id, impact_effect_asset_id=impact_effect_asset_id,
            impact_audio_asset_id=impact_audio_asset_id, impact_decal_asset_id=impact_decal_asset_id,
            blood_decal_asset_id=blood_decal_asset_id,
        )

    def set_combat_gore_mode(self, profile_asset_id: str, gore_mode: str) -> dict[str, Any]:
        """Set none, reduced, or full presentation without changing gameplay damage."""
        return _set_combat_gore_mode(self, profile_asset_id, gore_mode)

    def generate_combat_hit_volumes(
        self, profile_asset_id: str, skeleton_asset_id: str, *, replace: bool = True,
    ) -> dict[str, Any]:
        """Generate editable per-bone combat volumes from a skeleton asset."""
        return _generate_combat_hit_volumes(
            self, profile_asset_id, skeleton_asset_id, replace=replace,
        )

    def preview_combat_hit_volumes(self, profile_asset_id: str) -> dict[str, Any]:
        """Return selectable viewport primitives for the profile's skeletal hit volumes."""
        return _preview_combat_hit_volumes(self, profile_asset_id)

    def configure_combat_hit_reaction(
        self, profile_asset_id: str, reaction_key: str, clip_asset_id: str, *,
        blend_seconds: float | None = None, cooldown_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Assign a directional zone/severity animation with deterministic fallback."""
        return _configure_combat_hit_reaction(
            self, profile_asset_id, reaction_key, clip_asset_id, blend_seconds=blend_seconds,
            cooldown_seconds=cooldown_seconds,
        )

    def create_item_definition(
        self, name: str, *, item_id: str = "", category: str = "misc",
        max_stack: int = 1, properties: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Gameplay/Items",
    ):
        """Create an editable pickup/equipment definition for native runtime items.

        An omitted item_id uses the asset name as its stable logical item ID.
        This logical ID is distinct from the returned persistent asset_id.
        """

        values = dict(properties or {})
        values.update({
            "item_id": str(item_id or name).strip(), "category": str(category),
            "max_stack": max_stack,
        })
        return self.gameplay_systems.create(
            "tc.item_definition", name, folder=folder, properties=values,
        )

    def create_inventory_definition(
        self, name: str, *, capacity: int = 20,
        slots: Sequence[Mapping[str, Any]] | None = None,
        quick_slots: Sequence[Mapping[str, Any]] | None = None,
        ability_slots: Sequence[Mapping[str, Any]] | None = None,
        assignments: Sequence[Mapping[str, Any]] = (),
        initial_storage: Sequence[Mapping[str, Any] | None] | None = None,
        properties: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Gameplay/Inventory",
    ):
        """Create storage capacity plus optional equipment/quick/ability slots.

        Storage pickups fill existing compatible stacks before empty slots,
        using each registered Item Definition's max_stack. Execute through
        execute_gameplay_system_asset with inventory_slots/pickup_requests.
        """

        values = dict(properties or {})
        values["capacity"] = capacity
        if slots is not None:
            values["slots"] = [dict(row) for row in slots]
        if quick_slots is not None:
            values["quick_slots"] = [dict(row) for row in quick_slots]
        if ability_slots is not None:
            values["ability_slots"] = [dict(row) for row in ability_slots]
        values["assignments"] = [dict(row) for row in assignments]
        if initial_storage is not None:
            values["initial_storage"] = list(initial_storage)
        return self.gameplay_systems.create(
            "tc.inventory_definition", name, folder=folder, properties=values,
        )

    def assign_inventory_slot(
        self, inventory_asset_id: str, slot_id: str, content_asset_id: str, *, quantity: int = 1,
    ) -> dict[str, Any]:
        """Put an item or ability into a held, quick-access, or ability slot."""

        return self.gameplay_systems.assign_loadout_slot(
            inventory_asset_id, slot_id, content_asset_id, quantity=quantity,
        )

    def clear_inventory_slot(self, inventory_asset_id: str, slot_id: str) -> dict[str, Any]:
        return self.gameplay_systems.clear_loadout_slot(inventory_asset_id, slot_id)

    def swap_inventory_slots(
        self, inventory_asset_id: str, first_slot_id: str, second_slot_id: str,
    ) -> dict[str, Any]:
        """Swap two held-item/ability slots in one safe edit."""

        return self.gameplay_systems.swap_loadout_slots(
            inventory_asset_id, first_slot_id, second_slot_id,
        )

    def get_gameplay_system_asset(self, asset_id: str) -> dict[str, Any]:
        """Reopen the saved asset by ID from disk and return its properties, including ordered entries and empty positions."""
        return self.gameplay_systems.properties(asset_id, refresh=True)

    def update_gameplay_system_asset(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.gameplay_systems.update(asset_id, values)

    def validate_gameplay_system_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.gameplay_systems.validate(asset_id)]

    def author_behavior_wait_graph(
        self, asset_id: str, composite_type: str, wait_seconds: float | Sequence[float], *,
        blackboard_asset_id: str = "",
    ) -> dict[str, Any]:
        """Author an ordered Selector/Sequence of validated Wait tasks."""

        tree = self.database.asset(str(asset_id))
        if tree is None or tree.asset_type != "tc.behavior_tree":
            raise ValueError(f"Behavior Tree is unavailable: {asset_id}")
        composite = str(composite_type).casefold().replace(" ", "_")
        if composite not in {"selector", "sequence"}:
            raise ValueError("Behavior Tree composite must be selector or sequence.")
        waits = [float(wait_seconds)] if isinstance(wait_seconds, (int, float)) else [float(value) for value in wait_seconds]
        if not waits or any(value < 0.0 for value in waits):
            raise ValueError("Behavior Tree waits must be non-negative and non-empty.")
        children = [f"wait_{index + 1}" for index in range(len(waits))]
        nodes = [{"id": "root", "kind": composite, "children": children}]
        nodes.extend({"id": child, "kind": "wait", "seconds": waits[index], "children": []}
                     for index, child in enumerate(children))
        values: dict[str, Any] = {"root_node_id": "root", "nodes": nodes}
        if blackboard_asset_id:
            blackboard = self.database.asset(str(blackboard_asset_id))
            if blackboard is None or blackboard.asset_type != "tc.blackboard":
                raise ValueError(f"Behavior Tree Blackboard is unavailable: {blackboard_asset_id}")
            values["blackboard_asset_id"] = str(blackboard_asset_id)
        authored = self.gameplay_systems.update(asset_id, values)
        issues = [item.to_dict() for item in self.gameplay_systems.validate(asset_id)]
        errors = [item["message"] for item in issues if item["severity"] == "error"]
        if errors: raise ValueError("Invalid Behavior Tree: " + "; ".join(errors))
        return {"asset_id": str(asset_id), "root_node_id": "root", "nodes": deepcopy(authored["nodes"]), "validation": issues}

    def author_behavior_task_graph(
        self, asset_id: str, blackboard_asset_id: str, tasks: Sequence[Mapping[str, Any]], *,
        composite_type: str = "sequence",
    ) -> dict[str, Any]:
        """Author ordered Move To and Wait tasks against validated Blackboard keys."""

        tree = self.database.asset(str(asset_id))
        if tree is None or tree.asset_type != "tc.behavior_tree":
            raise ValueError(f"Behavior Tree is unavailable: {asset_id}")
        blackboard = self.database.asset(str(blackboard_asset_id))
        if blackboard is None or blackboard.asset_type != "tc.blackboard":
            raise ValueError(f"Behavior Tree Blackboard is unavailable: {blackboard_asset_id}")
        composite = str(composite_type).casefold().replace(" ", "_")
        if composite not in {"selector", "sequence"}:
            raise ValueError("Behavior Tree composite must be selector or sequence.")
        blackboard_values = self.gameplay_systems.properties(blackboard.asset_id)
        key_names = {
            str(row.get("name") or row.get("key") or "")
            for row in blackboard_values.get("keys") or () if isinstance(row, Mapping)
        }
        normalized = []
        for index, raw in enumerate(tasks):
            task = dict(raw)
            kind = str(task.get("kind") or task.get("type") or task.get("task") or "").casefold().replace(" ", "_")
            if kind in {"moveto", "move", "move_to_location"}: kind = "move_to"
            if kind not in {"move_to", "wait"}:
                raise ValueError(f"Unsupported Behavior Tree task kind: {kind}")
            node = {"id": str(task.get("id") or f"task_{index + 1}"), "kind": kind, "children": []}
            if kind == "wait":
                node["seconds"] = float(task.get("seconds", task.get("wait_seconds", 1.0)))
                if node["seconds"] < 0.0: raise ValueError("Behavior Tree wait duration cannot be negative.")
            else:
                key = str(task.get("blackboard_key") or task.get("key") or "")
                if key not in key_names:
                    raise ValueError(f"Move To references unknown Blackboard key: {key}")
                node.update({"blackboard_key": key, "acceptance_radius": float(task.get("acceptance_radius", 50.0))})
            normalized.append(node)
        if not normalized: raise ValueError("Behavior Tree task graph requires at least one task.")
        identifiers = [row["id"] for row in normalized]
        if len(identifiers) != len(set(identifiers)): raise ValueError("Behavior Tree task IDs must be unique.")
        nodes = [{"id": "root", "kind": composite, "children": identifiers}, *normalized]
        authored = self.gameplay_systems.update(asset_id, {
            "root_node_id": "root", "nodes": nodes, "blackboard_asset_id": blackboard.asset_id,
        })
        issues = [item.to_dict() for item in self.gameplay_systems.validate(asset_id)]
        errors = [item["message"] for item in issues if item["severity"] == "error"]
        if errors: raise ValueError("Invalid Behavior Tree: " + "; ".join(errors))
        return {"asset_id": str(asset_id), "root_node_id": "root", "nodes": deepcopy(authored["nodes"]),
                "blackboard_asset_id": blackboard.asset_id, "validation": issues}

    def preview_gameplay_system_asset(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return self.gameplay_systems.preview(asset_id, context=context)

    def execute_gameplay_system_asset(
        self, asset_id: str, *, context: Mapping[str, Any] | None = None, max_steps: int = 512,
    ) -> dict[str, Any]:
        """Execute authored gameplay/AI through the portable runtime.

        Inventory context accepts inventory_slots (item stacks or null) and
        pickup_requests (asset_id, positive integer quantity, optional
        instance_state/pickup_id). Compatible stacks fill before empty slots.
        Returned runtime_state contains inventory_slots and pickup_results
        with accepted/remaining quantities, and consumes the pending request
        list once. This does not delete world entities or persist a save game.
        Item stack limits come from registered Item Definitions.
        """
        return self.gameplay_systems.execute(asset_id, context=context, max_steps=max_steps)

    def cook_gameplay_system_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.gameplay_systems.cook(asset_id, platform=platform, quality=quality)

    def create_ui_2d_asset(self, type_id: str, name: str, *, folder: str | Path = "Assets/UI", properties: Mapping[str, Any] | None = None):
        return self.ui_2d_assets.create(type_id, name, folder=folder, properties=properties)

    def get_ui_2d_asset(self, asset_id: str) -> dict[str, Any]:
        return self.ui_2d_assets.properties(asset_id)

    def update_ui_2d_asset(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.ui_2d_assets.update(asset_id, values)

    def validate_ui_2d_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.ui_2d_assets.validate(asset_id)]

    def preview_ui_2d_asset(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return self.ui_2d_assets.preview(asset_id, context=context)

    def cook_ui_2d_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.ui_2d_assets.cook(asset_id, platform=platform, quality=quality)

    def execute_ui_2d_asset(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Resolve UI, font, localization, sprite, tile, cursor, or accessibility runtime data."""
        return self.ui_2d_assets.execute(asset_id, context=context)

    def create_audio_production_asset(self, type_id: str, name: str, *, folder: str | Path = "Assets/Audio", properties: Mapping[str, Any] | None = None):
        return self.audio_production.create(type_id, name, folder=folder, properties=properties)

    def get_audio_production_asset(self, asset_id: str) -> dict[str, Any]:
        return self.audio_production.properties(asset_id)

    def update_audio_production_asset(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.audio_production.update(asset_id, values)

    def validate_audio_production_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.audio_production.validate(asset_id)]

    def preview_audio_production_asset(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return self.audio_production.preview(asset_id, context=context)

    def cook_audio_production_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.audio_production.cook(asset_id, platform=platform, quality=quality)

    def execute_audio_production_asset(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Evaluate audio graphs, routing, DSP, modulation, dialogue, music, convolution, buses, or capture plans."""
        return self.audio_production.execute(asset_id, context=context)

    def create_media_production_asset(self, type_id: str, name: str, *, folder: str | Path = "Assets/Media", properties: Mapping[str, Any] | None = None):
        return self.media_production.create(type_id, name, folder=folder, properties=properties)

    def get_media_production_asset(self, asset_id: str) -> dict[str, Any]:
        return self.media_production.properties(asset_id)

    def update_media_production_asset(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.media_production.update(asset_id, values)

    def validate_media_production_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.media_production.validate(asset_id)]

    def preview_media_production_asset(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return self.media_production.preview(asset_id, context=context)

    def cook_media_production_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.media_production.cook(asset_id, platform=platform, quality=quality)

    def execute_media_production_asset(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Evaluate media timing, selection, optics, color, compositing, or capture plans."""
        return self.media_production.execute(asset_id, context=context)

    def create_canonical_geometry(self, type_id: str, name: str, *, folder: str | Path = "Assets/Geometry", properties: Mapping[str, Any] | None = None):
        return self.canonical_geometry.create(type_id, name, folder=folder, properties=properties)

    def get_canonical_geometry(self, asset_id: str) -> dict[str, Any]:
        return self.canonical_geometry.properties(asset_id)

    def update_canonical_geometry(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        return self.canonical_geometry.update(asset_id, values, replace=replace)

    def validate_canonical_geometry(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.canonical_geometry.validate(asset_id)]

    def cook_canonical_geometry(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.canonical_geometry.cook(asset_id, platform=platform, quality=quality)

    def execute_canonical_geometry(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Evaluate canonical meshes, curves, surfaces, deformation, LOD, instances, volumes, or modeling graphs."""
        return self.canonical_geometry.execute(asset_id, context=context)

    def inspect_static_mesh_runtime(self, asset_id: str) -> dict[str, Any]:
        """Decode an imported static mesh into canonical renderable geometry."""
        return self.static_mesh_runtime.inspect(asset_id)

    def cook_static_mesh_runtime(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        """Cook an imported static mesh into a deterministic portable runtime artifact."""
        return self.static_mesh_runtime.cook(asset_id, platform=platform, quality=quality)

    def execute_static_mesh_runtime(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Execute portable static-mesh queries such as triangle ray intersections."""
        return self.static_mesh_runtime.execute(asset_id, context=context)

    def inspect_video_runtime(self, asset_id: str) -> dict[str, Any]:
        """Inspect portable animated GIF/APNG timing and decoded frame metadata."""
        return self.video_runtime.inspect(asset_id)

    def cook_video_runtime(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        """Cook portable animated-image frames into a deterministic runtime artifact."""
        return self.video_runtime.cook(asset_id, platform=platform, quality=quality)

    def execute_video_runtime(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Sample a portable animated-image video frame at a requested playback time."""
        return self.video_runtime.execute(asset_id, context=context)

    def inspect_font_runtime(self, asset_id: str, *, size: int = 32) -> dict[str, Any]:
        """Inspect a TrueType/OpenType font face and its runtime metrics."""
        return self.font_runtime.inspect(asset_id, size=size)

    def cook_font_runtime(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        """Package a TrueType/OpenType font into a deterministic portable runtime artifact."""
        return self.font_runtime.cook(asset_id, platform=platform, quality=quality)

    def execute_font_runtime(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Rasterize text with a font and return deterministic runtime metrics."""
        return self.font_runtime.execute(asset_id, context=context)

    def content_browser_assets(self, *, query: str = "", collection: str = "") -> tuple[dict[str, Any], ...]:
        """Return authored assets and recognized source files using the same rules as the UI."""

        records_by_path = {
            str(record.source_path).casefold(): record for record in self.database.list_assets()
        }
        cooked_asset_ids = set(self.database.assets_with_valid_derived_data())
        documents_by_path = {
            key: self.content_browser.asset_document(
                record.source_path, record.asset_type, record.asset_id,
                cooked=record.asset_id in cooked_asset_ids,
            )
            for key, record in records_by_path.items()
        }
        if self.project_root.is_dir():
            for path in self.project_root.rglob("*"):
                if not path.is_file() or path.name.endswith(".tcmeta") or ".tech_connector" in path.parts:
                    continue
                descriptor = self.registry.infer(path)
                if descriptor is None:
                    continue
                key = str(path.resolve()).casefold()
                documents_by_path.setdefault(
                    key, self.content_browser.asset_document(path, descriptor.type_id, cooked=False),
                )
        documents = tuple(documents_by_path.values())
        query_terms = self.content_browser.compile_query(query)
        selected_collection = self.content_browser.collection(collection) if collection else None
        static_collection_ids = set(selected_collection.asset_ids) if selected_collection and selected_collection.kind == "static" else set()
        dynamic_collection_terms = self.content_browser.compile_query(selected_collection.query) if selected_collection and selected_collection.kind == "dynamic" else ()
        return tuple(
            document for document in documents
            if self.content_browser.matches_compiled(document, query_terms)
            and (not collection or bool(selected_collection and (
                self.content_browser.matches_compiled(document, dynamic_collection_terms)
                if selected_collection.kind == "dynamic"
                else document["asset_id"] in static_collection_ids
            )))
        )

    def list_native_maps(self, *, query: str = "") -> tuple[dict[str, Any], ...]:
        """List native Level assets that can be opened as maps or sequence targets."""
        terms = tuple(part.casefold() for part in str(query).split() if part)
        rows = []
        for record in self.database.list_assets():
            if record.asset_type != "tc.level":
                continue
            haystack = f"{record.source_path.stem} {record.source_path}".casefold()
            if terms and not all(term in haystack for term in terms):
                continue
            rows.append({
                "asset_id": record.asset_id, "name": record.source_path.stem,
                "source_path": str(record.source_path), "revision": int(record.revision),
                "status": record.status,
            })
        return tuple(rows)

    def list_skeletal_import_targets(self, *, query: str = "") -> tuple[dict[str, Any], ...]:
        """List Skeleton and Skeletal Mesh assets valid for animation or skin import."""
        terms = tuple(part.casefold() for part in str(query).split() if part)
        rows = []
        for record in self.database.list_assets():
            if record.asset_type not in {"tc.skeleton", "tc.skeletal_mesh"}:
                continue
            haystack = f"{record.source_path.stem} {record.source_path} {record.asset_type}".casefold()
            if terms and not all(term in haystack for term in terms):
                continue
            values = self.properties(record.asset_id)
            rows.append({
                "asset_id": record.asset_id, "type_id": record.asset_type,
                "name": record.source_path.stem, "source_path": str(record.source_path),
                "skeleton_asset_id": (
                    record.asset_id if record.asset_type == "tc.skeleton"
                    else str(values.get("skeleton_id") or "")
                ),
            })
        return tuple(rows)

    def content_browser_search_help(self) -> dict[str, Any]:
        return self.content_browser.search_help()

    def content_browser_collections(self) -> tuple[dict[str, Any], ...]:
        return tuple(collection.to_dict() for collection in self.content_browser.collections())

    def save_content_browser_collection(
        self, name: str, *, asset_ids: Iterable[str] = (), query: str = "", kind: str = "static",
    ) -> dict[str, Any]:
        return self.content_browser.save_collection(
            name, asset_ids=asset_ids, query=query, kind=kind,
        ).to_dict()

    def delete_content_browser_collection(self, name: str) -> bool:
        return self.content_browser.delete_collection(name)

    def queue_asset_imports(
        self, source_paths: Iterable[str | Path], *, folder: str = "Assets", type_id: str = "",
    ) -> tuple[dict[str, Any], ...]:
        return tuple(
            item.to_dict() for item in self.content_browser.import_queue.enqueue(
                source_paths, folder=folder, type_id=type_id,
            )
        )

    def process_asset_import_queue(self) -> tuple[dict[str, Any], ...]:
        return tuple(item.to_dict() for item in self.content_browser.import_queue.process_all())

    def cancel_asset_import(self, queue_id: str) -> bool:
        return self.content_browser.import_queue.cancel(queue_id)

    def asset_revision_history(self, asset_id: str, *, limit: int = 50) -> tuple[dict[str, Any], ...]:
        return self.content_browser.revision_history(asset_id, limit=limit)

    def asset_source_control_status(self, asset_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        paths = [record.source_path for value in asset_ids if (record := self.database.asset(str(value))) is not None]
        return self.content_browser.source_control_snapshot(paths)

    def asset_source_control_history(self, asset_id: str, *, limit: int = 25) -> tuple[dict[str, Any], ...]:
        record = self.database.asset(asset_id)
        if record is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        return self.content_browser.perforce_history(record.source_path, limit=limit)

    def perforce_changelists(self, *, status: str = "pending", limit: int = 50) -> tuple[dict[str, Any], ...]:
        return self.content_browser.perforce_changelists(status=status, limit=limit)

    def perforce_asset_action(
        self, asset_ids: Iterable[str], action: str, *, changelist: str = "", confirmed: bool = False,
    ) -> dict[str, Any]:
        paths = [record.source_path for value in asset_ids if (record := self.database.asset(str(value))) is not None]
        return self.content_browser.perforce_action(
            paths, action, changelist=changelist, confirmed=confirmed,
        )

    def content_browser_reference_health(self) -> dict[str, Any]:
        return self.content_browser.reference_health()

    def repair_content_browser_references(self, *, prune_stale_redirectors: bool = True) -> dict[str, Any]:
        return self.assets.repair_project_references(prune_stale_redirectors=prune_stale_redirectors)

    def qualify_content_browser(
        self, *, sample_count: int = 50_000, query_budget_ms: float = 750.0,
        inventory_budget_ms: float = 2_000.0,
    ) -> dict[str, Any]:
        from tech_connector.game_engine.integration.content_browser_qualification_service import qualify_content_browser_scale

        return qualify_content_browser_scale(
            self.content_browser, sample_count=sample_count, query_budget_ms=query_budget_ms,
            inventory_budget_ms=inventory_budget_ms,
        ).to_dict()

    def create_world_asset(
        self, type_id: str, name: str, *, folder: str | Path = "Assets/World",
        properties: Mapping[str, Any] | None = None,
    ):
        """Create first-class world terrain, composition, navigation, streaming, water, sky, spawn, or data products."""
        return self.world.create(type_id, name, folder=folder, properties=properties)

    def get_world_asset(self, asset_id: str) -> dict[str, Any]:
        return self.world.properties(asset_id)

    def update_world_asset(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        return self.world.update(asset_id, values, replace=replace)

    def validate_world_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.world.validate(asset_id)]

    def preview_world_asset(self, asset_id: str, *, maximum_resolution: int = 257) -> dict[str, Any]:
        return self.world.build_preview(asset_id, maximum_resolution=maximum_resolution)

    def compile_world_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.world.compile(asset_id, platform=platform, quality=quality)

    def execute_world_asset(
        self, asset_id: str, *, context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute portable world-product behavior without opening a play session."""
        return self.world.execute(asset_id, context=context)

    def sculpt_terrain(
        self, asset_id: str, *, center: tuple[float, float], radius: float,
        strength: float, mode: str = "raise", target_height: float | None = None,
    ) -> dict[str, Any]:
        original = self.world.properties(asset_id)
        values = apply_terrain_brush(original, center=center, radius=radius,
                                     strength=strength, mode=mode, target_height=target_height)
        if values == original:
            return original
        return self.world.update(asset_id, values, replace=True)

    def paint_terrain_layer(
        self, asset_id: str, layer: str, *, center: tuple[float, float], radius: float,
        strength: float,
    ) -> dict[str, Any]:
        original = self.world.properties(asset_id)
        values = apply_terrain_brush(original, center=center, radius=radius,
                                     strength=strength, mode="paint", layer=layer)
        if values == original:
            return original
        return self.world.update(asset_id, values, replace=True)

    def paint_foliage(
        self, asset_id: str, *, center: tuple[float, float], radius: float,
        density: float = 1.0, erase: bool = False, seed: int = 0,
    ) -> dict[str, Any]:
        values = apply_foliage_brush(self.world.properties(asset_id), center=center, radius=radius,
                                     density=density, erase=erase, seed=seed)
        return self.world.update(asset_id, values, replace=True)

    def world_asset_visualization(self, asset_id: str) -> dict[str, Any]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type not in WORLD_ASSET_TYPES:
            raise ValueError(f"Asset is not a world-production asset: {asset_id}")
        values = self.world.properties(asset_id)
        builders = {
            "tc.terrain": build_terrain_preview, "tc.navigation_mesh": build_navigation_preview,
            "tc.lighting_scenario": build_lighting_preview, "tc.world_partition": build_partition_preview,
            "tc.hlod_layer": build_hlod_preview,
        }
        if record.asset_type in builders:
            return builders[record.asset_type](values)
        return self.world.build_preview(asset_id)

    def build_world_backend(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> dict[str, Any]:
        return self.world_builds.build(asset_id, platform=platform, quality=quality).to_dict()

    def preview_sideview_water(self, heights: list[float], rainfall: list[float]) -> dict[str, Any]:
        """Preview water depth and spill on unit-width height columns with open map ends."""
        from .sideview_water import preview_sideview_water
        return preview_sideview_water(heights, rainfall)

    def preview_room_layout(self, spec: dict[str, Any], seed: int) -> dict[str, Any]:
        """Preview a seeded dungeon from predefined rectangular rooms and authored door sockets."""
        from .procedural_room_layout import preview_room_layout
        return preview_room_layout(spec, seed)

    def preview_continuous_reach(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Compute shortest point-unit paths and an obstacle-safe inner contour, without writing assets."""
        from .continuous_reach_preview import preview_continuous_reach
        return preview_continuous_reach(spec)

    def preview_streamed_rivers(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Preview seeded terrain and continuous river masks across independently sampled fine chunks."""
        from .streamed_river_preview import preview_streamed_rivers
        return preview_streamed_rivers(spec)

    def preview_rpg_pacing(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Preview a seeded RPG encounter timeline with exact XP, tiers, and per-turn reinforcement budgets."""
        from .rpg_pacing_preview import preview_rpg_pacing
        return preview_rpg_pacing(spec)

    def preview_chunk_persistence(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Rehearse sparse tile-world persistence, offscreen movement and track expiry without saving a level."""
        from .chunk_persistence_preview import preview_chunk_persistence
        return preview_chunk_persistence(spec)

    def preview_cooperative_navigation(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Rehearse grid routes for a player, allies and wanderers on one clock, including mid-edge speed changes."""
        from .cooperative_navigation_preview import preview_cooperative_navigation
        return preview_cooperative_navigation(spec)

    def preview_portal_navigation(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Rehearse NPC and escort routes through changing non-spatial room portals with a protected squad exit."""
        from .portal_navigation_preview import preview_portal_navigation
        return preview_portal_navigation(spec)

    def preview_grid_meeting_point(self, grid: list[str], goals: list[list[int]]) -> dict[str, Any]:
        """Find every base cell minimizing the sum of separate shortest trips to all goal cells, avoiding blocked tiles."""
        from .grid_navigation_analytics import preview_meeting_point
        return preview_meeting_point(grid, goals)

    def preview_grid_pursuit(self, turns: list[dict[str, Any]]) -> dict[str, Any]:
        """Preview both teams' nearest opposing unit and next step by shortest walkable path in each moving-unit and door snapshot."""
        from .grid_navigation_analytics import preview_pursuit_turns
        return preview_pursuit_turns(turns)

    def preview_dynamic_grid_obstacles(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Preview routes around off-grid breakable solids, including overlap and paths after destruction."""
        from .dynamic_grid_obstacle_preview import preview_dynamic_grid_obstacles
        return preview_dynamic_grid_obstacles(spec, self.preview_grid_path)

    def preview_dungeon_corridors(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Prune redundant dungeon corridors while preserving reachability and entrance distances."""
        from .dungeon_corridor_preview import preview_dungeon_corridors
        return preview_dungeon_corridors(spec)

    def preview_waypoint_progress(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Convert agent distance along an ordered waypoint route to positions and in-range target order."""
        from ..runtime.waypoint_progress_service import preview_waypoint_progress
        return preview_waypoint_progress(spec)

    def preview_projected_grid_route(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Route by logical tile and return waypoints and travel samples in an authored 2D basis."""
        from .projected_grid_route_preview import preview_projected_grid_route
        return preview_projected_grid_route(spec, self.preview_grid_path)

    def preview_grid_path(self, grid: list[str], footprint: list[int], start: list[int], goal: list[int],
                          heading: str = "", action_tiles: list = None) -> dict[str, Any]:
        """Find a cardinal route for a rectangular footprint. Grid # is blocked, . is open. Coordinates are minimum corner cells, points are normalized centers."""
        if not grid or len(grid)>128 or not 1<=len(grid[0])<=128:
            raise ValueError("Use a grid up to 128 by 128")
        w,h=len(grid[0]),len(grid)
        if any(not isinstance(row,str) or len(row)!=w or set(row)-set(".#") for row in grid):
            raise ValueError("Expected rectangular rows of . and #")
        for cell in (start,goal):
            if len(cell)!=2 or any(type(i)!=int or not 0<=i<n for i,n in zip(cell,(w,h))):
                raise ValueError("Choose start and goal cells inside the grid")
        if heading or action_tiles is not None:
            if footprint != [1, 1]:
                raise ValueError("Directional routes require a single-cell footprint")
            from .world_asset_service import directional_grid_route
            return directional_grid_route(grid, start, goal, heading, action_tiles)
        values=dict(tile_size=1, agents=[dict(name="preview",footprint_cells=footprint)],
                    blocked_cells=[(x,z) for z,row in enumerate(grid) for x,c in enumerate(row) if c=="#"])
        def center(cell):
            return ((cell[0]+.5)/w,(cell[1]+.5)/h)
        return query_navigation_path(values,start=center(start),goal=center(goal),extent=(w,h),agent_name="preview")

    def query_navigation_path(
        self, asset_id: str, *, start: tuple[float, float], goal: tuple[float, float], agent_name: str = "",
    ) -> dict[str, Any]:
        return query_navigation_path(self.world.properties(asset_id), start=start, goal=goal, agent_name=agent_name)

    def add_navigating_characters(
        self, runtime_world: dict[str, Any], intents: Sequence[Mapping[str, Any]], *,
        source_actor: str, walk_clip: str, idle_clip: str = "",
        follow_terrain: bool = False, step_height: float = 0.25,
        maximum_slope: float = 45.0, ground_offset: float = 0.0,
        agent_height: float = 1.8, goal_platform: str = "",
    ) -> list[str]:
        """Create walkers and editable world-space goals. Enable follow_terrain
        for layered box and triangle floors. Set agent_height for clearance
        and goal_platform to anchor the goal on a moving deck.
        """
        from tech_connector.game_engine.authoring.world_intelligence_service import add_navigating_characters

        return add_navigating_characters(
            runtime_world, intents, source_actor=source_actor, walk_clip=walk_clip, idle_clip=idle_clip,
            follow_terrain=follow_terrain, step_height=step_height,
            maximum_slope=maximum_slope, ground_offset=ground_offset,
            agent_height=agent_height, goal_platform=goal_platform,
        )

    def preview_crowd_steering(
        self, intents: Sequence[Mapping[str, Any]], *, neighbor_distance: float = 2.0,
    ) -> list[dict[str, Any]]:
        """Evaluate deterministic crowd movement and local collision avoidance."""
        authored = [
            CrowdAgentIntent(
                str(row.get("character_id") or row.get("id") or ""),
                tuple(float(value) for value in row.get("position") or (0, 0, 0)),
                tuple(float(value) for value in row.get("goal") or (0, 0, 0)),
                float(row.get("preferred_speed", 1.0)), float(row.get("radius", 0.5)),
            ) for row in intents
        ]
        if any(not row.character_id for row in authored):
            raise ValueError("Every crowd intent requires a character_id.")
        return [
            {"character_id": row.character_id, "velocity": list(row.velocity), "avoided": list(row.avoided)}
            for row in solve_crowd_steering(authored, neighbor_distance=float(neighbor_distance))
        ]

    def plan_navigation_rebuild(self, asset_id: str, previous_values: Mapping[str, Any]) -> dict[str, Any]:
        return plan_navigation_rebuild(previous_values, self.world.properties(asset_id))

    def open_world_streaming_runtime(self, world_partition_asset_id: str) -> WorldStreamingRuntime:
        receipt = self.world_builds.build(world_partition_asset_id)
        manifest = json.loads(receipt.artifact.path.read_text(encoding="utf-8"))
        return WorldStreamingRuntime.from_manifest(manifest)

    def create_procedural_graph(
        self, name: str, *, graph: ProceduralGraph | None = None,
        folder: str | Path = "Assets/Procedural",
    ):
        """Create an editable procedural geometry asset with deterministic runtime cooking."""
        return self.procedural.create(name, graph=graph, folder=folder)

    def get_procedural_graph(self, asset_id: str) -> dict[str, Any]:
        return self.procedural.properties(asset_id)

    def set_procedural_graph(
        self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False,
    ) -> dict[str, Any]:
        return self.procedural.update(asset_id, values, replace=replace)

    def validate_procedural_graph(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.procedural.validate(asset_id)]

    def cook_procedural_graph(
        self, asset_id: str, *, platform: str = "desktop", quality: str = "high",
    ) -> DerivedArtifact:
        return self.procedural.cook(asset_id, platform=platform, quality=quality)

    def procedural_operation_catalog(self) -> tuple[str, ...]:
        return self.procedural.operation_catalog()

    def procedural_execution_plan(self, asset_id: str, *, backend: str = "auto") -> dict[str, Any]:
        return build_procedural_execution_plan(self.procedural.graph(asset_id), backend=backend).to_dict()

    def procedural_native_document(self, asset_id: str, target: str) -> dict[str, Any]:
        """Serialize an editable Unreal, Blender, Houdini, Unity, or Godot adapter document."""
        return serialize_native_procedural_graph(self.procedural.graph(asset_id), target).to_dict()

    def import_procedural_native_document(
        self, document: Mapping[str, Any], *, name: str = "ImportedProceduralGraph",
        folder: str | Path = "Assets/Procedural",
    ):
        """Convert an adapter document from Unreal, Blender, Houdini, Unity, or Godot into a TC graph asset."""
        graph = deserialize_native_procedural_graph(document)
        graph.name = str(name or graph.name)
        from .asset_batch_readback import Review, active_review
        from .procedural_graph_asset_service import import_graph

        method = "import_procedural_native_document"
        review = active_review(method, self.project_root) or Review(
            self.project_root, method, {"document": document, "name": name, "folder": folder},
            database=self.database.database_path,
        )
        with review.guard():
            return import_graph(self.procedural, graph, folder)

    def procedural_diagnostics(self, asset_id: str) -> dict[str, Any]:
        return self.procedural.diagnostics(asset_id)

    def cook_procedural_tasks(
        self, asset_id: str, *, initial_attributes: Mapping[str, Any] | None = None, workers: int = 1,
    ) -> dict[str, Any]:
        values = self.procedural.properties(asset_id)
        result = ProceduralTaskCooker(max_workers=workers).cook(
            ProceduralTaskGraph.from_dict(dict(values.get("task_graph") or {})),
            initial_attributes=dict(initial_attributes or {}),
        )
        return {"graph_id": result.graph_id, "output_node": result.output_node,
                "work_items": [item.__dict__.copy() for item in result.work_items],
                "diagnostics": [item.__dict__.copy() for item in result.diagnostics]}

    def step_procedural_simulation(
        self, asset_id: str, *, session_id: str = "preview", delta_time: float | None = None,
    ) -> dict[str, Any]:
        values = self.procedural.properties(asset_id); settings = dict(values.get("simulation") or {})
        key = f"{asset_id}:{session_id}"; session = self._procedural_simulations.setdefault(key, ProceduralSimulationSession(key))
        result = self.procedural.cooker.cook(self.procedural.graph(asset_id))
        payload = session.step(result, delta_time=float(delta_time if delta_time is not None else settings.get("fixed_timestep", 1 / 60)),
                               gravity=tuple(settings.get("gravity") or (0, -9.81, 0)),
                               damping=float(settings.get("damping", 0.02)))
        return payload.to_dict()

    def reset_procedural_simulation(self, asset_id: str, *, session_id: str = "preview") -> bool:
        session = self._procedural_simulations.pop(f"{asset_id}:{session_id}", None)
        if session is not None: session.reset()
        return session is not None

    def export_assets(
        self, asset_ids: Iterable[str], destination: str | Path, *, target: str = "generic",
        include_dependencies: bool = True, require_ready: bool = False,
    ) -> dict[str, Any]:
        """Export a dependency-closed package for Unreal, Unity, Blender, Maya, Houdini, or generic interchange."""
        return self.exports.export_assets(
            asset_ids, destination, target=target, include_dependencies=include_dependencies,
            require_ready=require_ready,
        ).to_dict()

    def asset_conversion_coverage(self) -> dict[str, Any]:
        """Report conversion classification/readiness for every registered asset type and target."""
        return self.exports.conversion_coverage()

    def asset_dependency_graph(
        self, asset_id: str, *, include_referencers: bool = True, max_depth: int = 32,
    ) -> dict[str, Any]:
        """Return dependencies, referencers, cycle diagnostics, and package contribution."""
        from .asset_dependency_graph_service import AssetDependencyGraphService

        return AssetDependencyGraphService(self.project_root, self.database).analyze(
            asset_id, include_referencers=include_referencers, max_depth=max_depth,
        ).to_dict()

    def plan_asset_reference_replacement(
        self, asset_id: str, replacement_asset_id: str, *, owner_asset_ids: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Preview every database and authored-file reference affected by replacement."""
        return self.assets.plan_reference_replacement(
            asset_id, replacement_asset_id, owner_asset_ids=tuple(owner_asset_ids),
        ).to_dict()

    def replace_asset_references(
        self, asset_id: str, replacement_asset_id: str, *, owner_asset_ids: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Replace selected references as one undoable editor operation."""
        return self.assets.replace_asset_references(
            asset_id, replacement_asset_id, owner_asset_ids=tuple(owner_asset_ids),
        ).to_dict()

    def plan_bulk_asset_operation(
        self, operation: str, asset_ids: Iterable[str], *, options: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.bulk_assets.plan(operation, asset_ids, options=options).to_dict()

    def execute_bulk_asset_operation(
        self, operation: str, asset_ids: Iterable[str], *, options: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        plan = self.bulk_assets.plan(operation, asset_ids, options=options)
        return self.bulk_assets.execute(plan).to_dict()

    def create_level_sequence(
        self, name: str, *, folder: str | Path = "Assets/Cinematics",
        duration_frames: int = 300, fps: int = 30, frame_handles: int = 0,
    ):
        """Create a cinematic shot timeline at fps. Playback duration_frames excludes render padding.
        frame_handles adds this many frames before AND after playback, default zero per end.
        """
        return self.sequence.create(name, folder=folder, duration_frames=duration_frames, fps=fps,
                                    frame_handles=frame_handles)

    @staticmethod
    def sequence_binding(
        name: str, *, object_id: str = "", binding_type: str = "possessable",
        parent_binding_id: str = "", component_path: str = "", bone_name: str = "",
        socket_name: str = "", skeleton_asset_id: str = "",
    ) -> dict[str, Any]:
        return new_binding(name, object_id=object_id, binding_type=binding_type,
                           parent_binding_id=parent_binding_id, component_path=component_path,
                           bone_name=bone_name, socket_name=socket_name,
                           skeleton_asset_id=skeleton_asset_id)

    @staticmethod
    def sequence_folder(name: str, *, parent_id: str = "") -> dict[str, Any]:
        return new_sequence_folder(name, parent_id=parent_id)

    @staticmethod
    def sequence_track(track_type: str, name: str = "", *, binding_id: str = "", parent_id: str = "") -> dict[str, Any]:
        return track_preset(track_type, name, binding_id=binding_id) if not parent_id else new_track(track_type, name, binding_id=binding_id, parent_id=parent_id)

    @staticmethod
    def sequence_section(name: str, start_frame: int, end_frame: int, *, asset_id: str = "", row: int = 0) -> dict[str, Any]:
        return new_section(name, start_frame, end_frame, asset_id=asset_id, row=row)

    @staticmethod
    def sequence_level_blend(name: str, level_asset_id: str, start_frame: int, end_frame: int, *, ease_in: int = 30, ease_out: int = 30, blend_mode: str = "crossfade") -> dict[str, Any]:
        return new_level_blend_section(name, level_asset_id, start_frame, end_frame, ease_in=ease_in, ease_out=ease_out, blend_mode=blend_mode)

    @staticmethod
    def sequence_key(section: dict[str, Any], channel_name: str, frame: float, value: Any, *, interpolation: str = "linear") -> dict[str, Any]:
        return add_channel_key(section, channel_name, frame, value, interpolation=interpolation)

    def get_level_sequence(self, asset_id: str) -> dict[str, Any]:
        return self.sequence.properties(asset_id)

    def update_level_sequence(self, asset_id: str, values: Mapping[str, Any]):
        return self.sequence.update(asset_id, values)

    def validate_level_sequence(self, asset_id: str):
        return self.sequence.validate(asset_id)

    def evaluate_level_sequence(self, asset_id: str, frame: int) -> dict[str, Any]:
        return evaluate_sequence(self.sequence.properties(asset_id), frame)

    def level_sequence_render_jobs(self, asset_id: str) -> tuple[dict[str, Any], ...]:
        return build_render_jobs(self.sequence.properties(asset_id))

    def render_level_sequence(
        self, asset_id: str, output_directory: str | Path, *, scene_path: str | Path = "",
        player_executable: str | Path | None = None,
        resolution: tuple[int, int] | list[int] | None = None, frame_step: int = 1,
        overwrite_existing: bool | None = None, timeout_seconds: float = 600.0,
    ) -> dict[str, Any]:
        """Render real BMP frames through the native D3D11 player and validate every output."""
        from tech_connector.game_engine.runtime.level_sequence_render_service import LevelSequenceRenderService

        return LevelSequenceRenderService(self.project_root, self.database).render(
            asset_id, output_directory, scene_path=scene_path, player_executable=player_executable,
            resolution=resolution, frame_step=frame_step, overwrite_existing=overwrite_existing,
            timeout_seconds=timeout_seconds,
        )

    def cook_level_sequence(self, asset_id: str, *, platform: str = "windows", quality: str = "high"):
        return self.sequence.cook(asset_id, platform=platform, quality=quality)

    def add_sequence_binding(self, asset_id: str, name: str, **target: Any) -> dict[str, Any]:
        return self.sequence.add_binding(asset_id, name, **target)

    def add_sequence_folder(self, asset_id: str, name: str, *, parent_id: str = "") -> dict[str, Any]:
        return self.sequence.add_folder(asset_id, name, parent_id=parent_id)

    def add_sequence_track(self, asset_id: str, track_type: str, name: str = "", *, binding_id: str = "", parent_id: str = "") -> dict[str, Any]:
        return self.sequence.add_track(asset_id, track_type, name, binding_id=binding_id, parent_id=parent_id)

    def add_sequence_section(self, asset_id: str, track_id: str, name: str, start_frame: int, end_frame: int, *, referenced_asset_id: str = "", row: int = 0) -> dict[str, Any]:
        return self.sequence.add_section(asset_id, track_id, name, start_frame, end_frame, referenced_asset_id=referenced_asset_id, row=row)

    def author_sequence_camera_cuts(
        self, asset_id: str, cameras: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Author validated camera bindings and non-overlapping cuts in one transaction."""

        values = self.sequence.properties(asset_id)
        authored_bindings: list[dict[str, Any]] = []
        authored_sections: list[dict[str, Any]] = []
        tracks = values.setdefault("tracks", [])
        cut_track = track_preset("camera_cut", "Camera Cuts")
        previous_end: int | None = None
        maximum_end = int(dict(values.get("playback_range") or {}).get("end") or 1)
        binding_keys = {
            "object_id", "binding_type", "parent_binding_id", "component_path",
            "bone_name", "socket_name", "skeleton_asset_id",
        }
        for index, raw_camera in enumerate(cameras):
            camera = dict(raw_camera)
            start = int(camera.get("start_frame", 0 if previous_end is None else previous_end))
            end = int(camera.get("end_frame", start + int(camera.get("duration_frames") or 1)))
            if end <= start:
                raise ValueError(f"Camera cut {index + 1} must end after it starts.")
            if previous_end is not None and start < previous_end:
                raise ValueError("Camera cuts must be ordered and non-overlapping.")
            name = str(camera.get("name") or f"Camera {index + 1}")
            target = {key: camera[key] for key in binding_keys if key in camera}
            target.setdefault("object_id", str(camera.get("camera_asset_id") or camera.get("object_id") or ""))
            camera_asset_id = str(camera.get("camera_asset_id") or "")
            if camera_asset_id:
                record = self.database.asset(camera_asset_id)
                if record is None or record.asset_type not in {"tc.cinematic_camera", "tc.camera_animation"}:
                    raise ValueError(f"Camera '{name}' references an unavailable or incompatible camera asset: {camera_asset_id}")
            binding = new_binding(name, **target)
            values.setdefault("bindings", []).append(binding)
            authored_bindings.append(deepcopy(binding))
            section = new_section(name, start, end, asset_id=binding["id"])
            cut_track.setdefault("sections", []).append(section)
            authored_sections.append(deepcopy(section))

            if camera_asset_id:
                camera_track = track_preset("camera", f"{name} Camera", binding_id=binding["id"])
                camera_track["sections"] = [new_section(name, start, end, asset_id=camera_asset_id)]
                tracks.append(camera_track)
            keys = [dict(item) for item in camera.get("transform_keys") or () if isinstance(item, Mapping)]
            if keys:
                transform_track = track_preset("transform", f"{name} Transform", binding_id=binding["id"])
                transform_section = new_section(f"{name} Transform", start, end)
                transform_section["channels"] = deepcopy(list(transform_track.get("default_channels") or ()))
                for key in keys:
                    add_channel_key(
                        transform_section, str(key.get("channel_name") or key.get("channel") or "value"),
                        float(key.get("frame", start)), deepcopy(key.get("value")),
                        interpolation=str(key.get("interpolation") or "linear"),
                    )
                transform_track["sections"] = [transform_section]
                tracks.append(transform_track)
            previous_end = end
            maximum_end = max(maximum_end, end)
        if not authored_sections:
            raise ValueError("At least one camera cut is required.")
        tracks.append(cut_track)
        values.setdefault("playback_range", {})["end"] = maximum_end
        structural_errors = [issue for issue in validate_sequence(values) if issue.severity == "error"]
        if structural_errors:
            raise ValueError("Invalid camera-cut sequence: " + "; ".join(issue.message for issue in structural_errors))
        self.sequence.update(asset_id, values)
        validation = [vars(issue) for issue in self.sequence.validate(asset_id)]
        errors = [issue["message"] for issue in validation if issue["severity"] == "error"]
        if errors:
            raise ValueError("Invalid camera-cut sequence: " + "; ".join(errors))
        return {
            "asset_id": str(asset_id), "track_id": cut_track["id"],
            "bindings": authored_bindings, "sections": authored_sections,
            "validation": validation, "playback_range": deepcopy(values["playback_range"]),
        }

    def add_sequence_key(self, asset_id: str, track_id: str, section_id: str, channel_name: str, frame: float, value: Any, *, interpolation: str = "linear", in_tangent: float = 0.0, out_tangent: float = 0.0) -> dict[str, Any]:
        return self.sequence.add_key(asset_id, track_id, section_id, channel_name, frame, value, interpolation=interpolation, in_tangent=in_tangent, out_tangent=out_tangent)

    def add_sequence_keys(self, asset_id: str, track_id: str, section_id: str, keys: Sequence[Mapping[str, Any]]):
        return self.sequence.add_keys(asset_id, track_id, section_id, keys)

    def transform_sequence_keys(self, asset_id: str, track_id: str, section_id: str, channel_name: str, **transform: float) -> dict[str, Any]:
        return self.sequence.transform_keys(asset_id, track_id, section_id, channel_name, **transform)

    def remove_sequence_track(self, asset_id: str, track_id: str) -> bool:
        return self.sequence.remove_track(asset_id, track_id)

    def remove_sequence_section(self, asset_id: str, track_id: str, section_id: str) -> bool:
        return self.sequence.remove_section(asset_id, track_id, section_id)

    def duplicate_sequence_section(self, asset_id: str, track_id: str, section_id: str, *, frame_offset: int = 0, row_offset: int = 0) -> dict[str, Any]:
        return self.sequence.duplicate_section(asset_id, track_id, section_id, frame_offset=frame_offset, row_offset=row_offset)

    def split_sequence_section(self, asset_id: str, track_id: str, section_id: str, frame: int):
        return self.sequence.split_section(asset_id, track_id, section_id, frame)

    def trim_sequence_section(self, asset_id: str, track_id: str, section_id: str, *, start_frame: int | None = None, end_frame: int | None = None, slip_source: bool = True) -> dict[str, Any]:
        return self.sequence.trim_section(asset_id, track_id, section_id, start_frame=start_frame, end_frame=end_frame, slip_source=slip_source)

    def ripple_sequence_sections(self, asset_id: str, from_frame: int, delta_frames: int, *, track_ids: Sequence[str] = ()) -> int:
        return self.sequence.ripple_sections(asset_id, from_frame, delta_frames, track_ids=track_ids)

    def apply_sequence_render_preset(self, asset_id: str, preset_asset_id: str) -> dict[str, Any]:
        return self.sequence.apply_render_queue_preset(asset_id, preset_asset_id)

    @staticmethod
    def preflight_level_sequence_interchange(document: Mapping[str, Any]) -> dict[str, Any]:
        """Translate and validate an Unreal sequence document without writing assets."""
        from .sequence_import_service import preflight
        return preflight(document)

    def import_level_sequence_interchange(
        self, document: Mapping[str, Any], *, folder: str | Path = "Assets/Cinematics",
    ) -> dict[str, Any]:
        """Create validated native Level Sequence assets from Unreal interchange data."""
        from .sequence_import_service import import_sequences
        return import_sequences(self, document, folder)

    def retry_failed_level_sequence_interchange(
        self, document: Mapping[str, Any], previous_result: Mapping[str, Any], *,
        folder: str | Path = "Assets/Cinematics",
    ) -> dict[str, Any]:
        """Retry only sequence rows named by a previous structured failure result."""
        from .sequence_import_service import failed_ids, import_sequences
        if not failed_ids(previous_result):
            return {"schema": "tech_connector.level_sequence_interchange_retry.v1", "status": "skipped",
                    "reason": "no_failed_entries", "asset_ids": []}
        return import_sequences(self, document, folder, previous_result)

    @staticmethod
    def sequence_from_unreal(payload: Mapping[str, Any]) -> dict[str, Any]:
        return unreal_level_sequence_to_native(payload)

    @staticmethod
    def sequence_from_unity(payload: Mapping[str, Any]) -> dict[str, Any]:
        return unity_timeline_to_native(payload)

    @staticmethod
    def sequence_to_unreal(payload: Mapping[str, Any]) -> dict[str, Any]:
        return native_to_unreal_level_sequence(payload)

    @staticmethod
    def sequence_to_unity(payload: Mapping[str, Any]) -> dict[str, Any]:
        return native_to_unity_timeline(payload)

    def create_prefab(
        self, name: str, entities: Sequence[Mapping[str, Any]], *,
        folder: str | Path = "Assets/World", exposed_properties: Mapping[str, Any] | None = None,
    ):
        """Create a reusable Prefab with stable entity IDs."""
        return self.prefabs.create_from_entities(
            name, entities, folder=folder, exposed_properties=exposed_properties,
        )

    def material_presets(self) -> tuple[str, ...]:
        return _EditorCatalog.material_presets()

    def create_material(
        self, name: str, *, preset: str = "default_lit", domain: str = "",
        shading_model: str = "", blend_mode: str = "",
        folder: str | Path = "Assets/Materials",
    ):
        return self.materials.create_material(
            name, preset=preset, domain=domain, shading_model=shading_model,
            blend_mode=blend_mode, folder=folder,
        )

    def create_material_from_spec(
        self, name: str, nodes: Sequence[Mapping[str, Any]], *,
        connections: Sequence[Mapping[str, Any]] = (),
        outputs: Sequence[Mapping[str, Any]] = (),
        material_domain: str = "surface",
        material_properties: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Materials",
    ) -> dict[str, Any]:
        """Create and validate an editable native material graph specification."""
        authored_nodes: list[dict[str, Any]] = []
        node_ids: set[str] = set()
        for index, raw in enumerate(nodes or ()):
            node = dict(raw)
            node_id = str(node.get("id") or f"node_{index + 1}").strip()
            if not node_id or node_id in node_ids:
                raise ValueError(f"Material node ids must be non-empty and unique: {node_id}")
            node_ids.add(node_id)
            class_name = str(node.get("expression_class") or node.get("class") or "").casefold()
            opcode = str(node.get("opcode") or "").strip().casefold()
            if not opcode:
                opcode = next((value for token, value in (
                    ("texture", "sample_texture"), ("multiply", "multiply"), ("add", "add"),
                    ("subtract", "subtract"), ("divide", "divide"), ("lerp", "lerp"),
                    ("parameter", "parameter"), ("constant", "constant"),
                ) if token in class_name), "")
                if not opcode:
                    raise ValueError(f"Material node {node_id} requires a supported opcode or expression class.")
            authored_nodes.append({
                "id": node_id, "opcode": opcode,
                "title": str(node.get("title") or node.get("expression_class") or node.get("class") or opcode),
                "position": list(node.get("position") or (index * 240 - 480, 0)),
                "parameters": dict(node.get("parameters") or node.get("properties") or {}),
            })
        if not authored_nodes:
            raise ValueError("At least one material expression node is required")
        authored_connections: list[dict[str, Any]] = []
        for raw in connections or ():
            edge = dict(raw)
            source, target = str(edge.get("source") or ""), str(edge.get("target") or "")
            if source not in node_ids or target not in node_ids:
                raise ValueError(f"Material connection references unknown nodes: {source} -> {target}")
            authored_connections.append({
                "source": source, "target": target,
                "source_output": str(edge.get("source_output") or edge.get("source_pin") or ""),
                "target_input": str(edge.get("target_input") or edge.get("target_pin") or ""),
            })
        output_id = "material_output"
        while output_id in node_ids:
            output_id += "_"
        if not outputs:
            raise ValueError("At least one material-property output connection is required")
        authored_nodes.append({"id": output_id, "opcode": "surface_output", "title": "Surface Output", "parameters": {}})
        for raw in outputs:
            output = dict(raw)
            source = str(output.get("source") or "")
            if source not in node_ids:
                raise ValueError(f"Material output references unknown node: {source}")
            property_name = str(output.get("material_property") or output.get("property") or "").strip()
            if not property_name:
                raise ValueError("Material outputs require a material_property")
            authored_connections.append({
                "source": source, "target": output_id,
                "source_output": str(output.get("source_output") or ""),
                "target_input": property_name.removeprefix("MP_").casefold(),
            })
        domain = str(material_domain or "surface").strip().casefold().removeprefix("md_")
        graph = {"nodes": authored_nodes, "connections": authored_connections}
        issues, statistics = analyze_material_graph(graph)
        errors = [item.message for item in issues if item.severity == "error"]
        if errors:
            raise ValueError("Material graph is invalid: " + "; ".join(errors))
        receipt = self.create_material(name, domain=domain, folder=folder)
        saved = self.materials.update_properties(
            receipt.asset_id, {**dict(material_properties or {}), "domain": domain, "graph": graph},
        )
        try:
            material_finish(saved)
            diagnostic = ""
        except ValueError as exc:
            diagnostic = str(exc)
        return {
            "asset_id": receipt.asset_id, "path": str(receipt.destination_path), "created": True,
            "properties": saved, "statistics": statistics,
            "validation": [item.to_dict() for item in issues],
            "verified": saved.get("graph") == graph, "verification": "saved_graph",
            "uniform_surface_supported": not diagnostic, "surface_diagnostic": diagnostic,
        }

    def create_parameterized_pbr_material(
        self, name: str, *, base_color: Sequence[float] = (0.18, 0.35, 0.8, 1.0),
        roughness: float = 0.5, metallic: float = 0.0,
        folder: str | Path = "Assets/Materials",
    ) -> dict[str, Any]:
        """Create a wired PBR material with editable color, roughness, and metal parameters."""
        color = [float(value) for value in base_color]
        if len(color) not in {3, 4}:
            raise ValueError("base_color must contain RGB or RGBA values")
        if any(not 0.0 <= v <= 1.0 for v in color):
            raise ValueError("Linear base_color components must be between 0 and 1.")
        if len(color) == 3:
            color.append(1.0)
        if not 0.0 <= float(roughness) <= 1.0:
            raise ValueError("roughness must be between 0 and 1")
        if not 0.0 <= float(metallic) <= 1.0:
            raise ValueError("metallic must be between 0 and 1")
        return self.create_material_from_spec(
            name,
            [
                {"id": "base_color", "opcode": "parameter", "title": "Base Color", "parameters": {"name": "BaseColor", "value": color}},
                {"id": "roughness", "opcode": "parameter", "title": "Roughness", "parameters": {"name": "Roughness", "value": float(roughness)}},
                {"id": "metallic", "opcode": "parameter", "title": "Metallic", "parameters": {"name": "Metallic", "value": float(metallic)}},
            ],
            outputs=[
                {"source": "base_color", "material_property": "base_color"},
                {"source": "roughness", "material_property": "roughness"},
                {"source": "metallic", "material_property": "metalness"},
            ],
            material_properties={"base_color": color, "roughness": float(roughness), "metalness": float(metallic)},
            folder=folder,
        )

    def apply_material_preset(self, asset_id: str, preset: str) -> dict[str, Any]:
        return self.materials.apply_preset(asset_id, preset).to_dict()

    def create_material_instance(
        self, name: str, parent_material_id: str, *, overrides: Mapping[str, Any] | None = None,
        static_switch_overrides: Mapping[str, bool] | None = None,
        folder: str | Path = "Assets/Materials/Instances",
    ):
        return self.materials.create_instance(
            name, parent_material_id, overrides=overrides,
            static_switch_overrides=static_switch_overrides, folder=folder,
        )

    def resolve_material(self, asset_id: str) -> dict[str, Any]:
        return self.materials.resolve(asset_id).to_dict()

    def material_finish(self, asset_id: str, *, preserve_maps: bool = False) -> dict[str, Any]:
        """Snapshot resolved surface and lighting controls into fields for an actor's render component."""
        return material_finish(self.materials.resolve(asset_id).properties, preserve_maps=preserve_maps)

    def describe_material_surfaces(self) -> dict[str, Any]:
        """Discover editable presets, valid parameter ranges, draw modes and transfer limits."""
        return _EditorCatalog.describe_material_surfaces()

    def check_material_shader(self, source: str) -> dict[str, Any]:
        """Compile a layer HLSL body against the Garden pixel inputs without editing a project."""
        from ..rendering.material_shader import check_material_shader
        return check_material_shader(source)

    def verify_material_mask_gpu(self, layer: dict[str, Any], *, width: int = 64, height: int = 64,
                                 seconds: float = 0., backend: str = "vulkan",
                                 inputs: dict[str, float] | None = None) -> dict[str, Any]:
        """Compare a device-computed mask against CPU samples on the application thread."""
        from ..rendering.material_mask_gpu import verify_material_mask_gpu
        return verify_material_mask_gpu(layer, width=width, height=height, seconds=seconds,
                                        backend=backend, **(inputs or {}))

    def set_material_layers(
        self, asset_id: str, layers: list[dict[str, Any]], *, parameters: Mapping[str, float] | None = None,
        functions: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Replace ordered surface layers. Omitted shared parameters and functions are preserved."""
        from ..rendering.material_layers import compiled_layers

        material = self.materials.resolve(asset_id)
        changes = {"material_layers": layers}
        if parameters is not None:
            changes["material_layer_parameters"] = dict(parameters)
        if functions is not None:
            changes["material_layer_functions"] = dict(functions)
        passes = compiled_layers({**material.properties, **changes})
        if material.source_type == "tc.material_instance":
            self.materials.set_instance_overrides(asset_id, changes)
        else:
            self.materials.update_properties(asset_id, changes)
        saved = self.materials.resolve(asset_id)
        if any(saved.properties.get(key) != value for key, value in changes.items()):
            raise RuntimeError("The saved layer graph differs from the requested changes.")
        return {"verified": True, "verification": "saved_layer_graph", "asset_id": asset_id,
                "fingerprint": saved.fingerprint, "passes": [
                    {"name": layer["name"], "instructions": len(layer["mask"]),
                     "field_side": (layer["state"] or {}).get("resolution", 0)} for layer in passes]}

    def set_material_animation(
        self, asset_id: str, tracks: Mapping[str, Any], *, duration: float = 2.,
        loop: bool = True, interpolation: str = "linear", playback_rate: float = 1.,
        offset: float = 0., ping_pong: bool = False,
    ) -> dict[str, Any]:
        """Replace the clip on a material or instance. Use channel names mapped to [seconds, value] keys or {} to stop."""
        from ..rendering.material_animation import normalize_animation

        resolved = self.materials.resolve(asset_id)
        if not isinstance(tracks, Mapping):
            raise ValueError("Use a mapping from material channels to time/value pairs.")
        clip = normalize_animation(
            dict(duration=duration, loop=loop, interpolation=interpolation, tracks=tracks,
                 playback_rate=playback_rate, offset=offset, ping_pong=ping_pong) if tracks else {},
            resolved.properties,
        )
        changes = {"material_animation": clip}
        if resolved.source_type == "tc.material_instance":
            self.materials.set_instance_overrides(asset_id, changes)
        else:
            self.materials.update_properties(asset_id, changes)
        observed = self.materials.resolve(asset_id)
        if observed.properties.get("material_animation") != clip:
            raise RuntimeError("The saved animation differs from the requested clip. Check inherited overrides.")
        return {"asset_id": asset_id, "material_animation": clip, "verified": True,
                "verification": "saved_material_keys", "fingerprint": observed.fingerprint}

    def sample_material_animation(self, asset_id: str, seconds: float) -> dict[str, Any]:
        """Inspect interpolated material fields without advancing gameplay or changing any files."""
        from ..rendering.material_layers import sample_uniforms

        resolved = self.materials.resolve(asset_id)
        sampled = sample_uniforms(resolved.properties, seconds)
        return {"asset_id": asset_id, "seconds": seconds, "finish": material_finish(sampled),
                "fingerprint": resolved.fingerprint, "scope": "keyframed_uniforms"}

    def apply_material_to_level_actors(
        self, level_asset_id: str, actor_ids: list[str], material_asset_id: str, *, preserve_maps: bool = True,
        tint_existing_color: bool = False,
    ) -> dict[str, Any]:
        """Compile and apply a material or instance to unlocked actors. Preserve maps not replaced by the material."""
        from ..authoring.material_assignment import apply_to_actors

        return apply_to_actors(self, level_asset_id, actor_ids, material_asset_id, preserve_maps=preserve_maps,
                               tint_existing_color=tint_existing_color)

    def render_material_preview(
        self, asset_ids: list[str], *, lighting: str = "studio", mesh: str = "sphere",
        renderer: Literal["d3d11", "d3d12", "vulkan"] | None = None,
    ) -> dict[str, Any]:
        """Render up to three saved materials on sphere, fabric, plane or pool in studio, daylight, grazing or backlight."""
        from ..authoring.material_preview import render_material_preview

        return render_material_preview(self, asset_ids, lighting, mesh, renderer=renderer)

    def import_material_bundle(
        self, source: str, name: str, *, folder: str = "Assets/Materials",
    ) -> dict[str, Any]:
        """Validate a project-local material.json and restore its editable surface as a separate material."""
        from ..authoring.material_bundle_import import import_bundle

        return import_bundle(self, source, name, folder=folder)

    def bake_material_textures(
        self, asset_id: str, *, width: int = 512, height: int = 512, normal_convention: str = "opengl",
    ) -> dict[str, Any]:
        """Bake the procedural layer to reusable maps, including normal, ORM and a source snapshot."""
        from ..authoring.material_assignment import bake_maps

        return bake_maps(self, asset_id, width, height, normal_convention)

    def set_material_instance_overrides(
        self, asset_id: str, overrides: Mapping[str, Any], *, replace: bool = False,
        static_switches: Mapping[str, bool] | None = None,
    ) -> dict[str, Any]:
        return self.materials.set_instance_overrides(
            asset_id, overrides, replace=replace, static_switches=static_switches,
        ).to_dict()

    def revert_material_instance_overrides(
        self, asset_id: str, names: Sequence[str] = (),
    ) -> dict[str, Any]:
        return self.materials.revert_instance_overrides(asset_id, names).to_dict()

    def assign_material_texture(
        self, asset_id: str, slot: str, texture_asset_id: str, *, channel: str = "rgba",
        color_space: str = "auto", sampler: str = "linear_wrap", uv_set: int = 0,
    ) -> dict[str, Any]:
        return self.materials.assign_texture(
            asset_id, slot, texture_asset_id, channel=channel, color_space=color_space,
            sampler=sampler, uv_set=uv_set,
        ).to_dict()

    def material_graph_statistics(
        self, asset_id: str, *, platform: str = "desktop",
    ) -> dict[str, Any]:
        resolution = self.materials.resolve(asset_id)
        issues, statistics = analyze_material_graph(
            dict(resolution.properties.get("graph") or {}), platform=platform,
        )
        if resolution.properties.get("material_layers"):
            from ..rendering.material_layers import layer_statistics
            statistics.update(layer_statistics(resolution.properties))
        return {"statistics": statistics, "issues": [item.to_dict() for item in issues]}

    def validate_material(self, asset_id: str, *, platform: str = "desktop") -> list[dict[str, Any]]:
        """Read resolved material settings and report validation issues. Does not edit or compare with requested values."""
        return [item.to_dict() for item in self.materials.validate(asset_id, platform=platform)]

    def cook_material(
        self, asset_id: str, *, platform: str = "desktop", quality: str = "high",
    ) -> DerivedArtifact:
        return self.materials.compile(asset_id, platform=platform, quality=quality)

    def create_shader_graph(
        self, name: str, *, stage: str = "surface", language: str = "portable",
        graph: Mapping[str, Any] | None = None, include_asset_ids: Sequence[str] = (),
        folder: str | Path = "Assets/Shaders",
    ):
        graph_values = dict(graph or {"nodes": [], "connections": []})
        receipt = self.assets.create_asset(
            "tc.shader_graph", name, folder=folder,
            properties={"shader_version": 2, "stage": stage, "language": language,
                        "graph": graph_values,
                        "include_asset_ids": list(include_asset_ids)},
        )
        dependencies = [(str(value), "shader_include") for value in include_asset_ids]
        dependencies.extend(
            (function_id, "shader_function")
            for node in graph_values.get("nodes") or () if isinstance(node, Mapping)
            and str(node.get("opcode") or "") == "material_function"
            if (function_id := str(dict(node.get("parameters") or {}).get("function_asset_id") or ""))
            and function_id != receipt.asset_id and self.database.asset(function_id) is not None
        )
        self.database.set_dependencies(receipt.asset_id, sorted(set(dependencies)))
        return receipt

    def shader_backend_capabilities(self) -> dict[str, Any]:
        return _EditorCatalog.shader_backend_capabilities()

    def validate_shader_graph(self, asset_id: str, *, platform: str = "desktop") -> list[dict[str, Any]]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.shader_graph":
            raise ValueError(f"Asset is not a Shader Graph: {asset_id}")
        issues, _statistics = analyze_material_graph(dict(self.properties(asset_id).get("graph") or {}), platform=platform)
        return [item.to_dict() for item in issues]

    def compile_shader_graph(self, asset_id: str, *, target: str = "desktop") -> dict[str, Any]:
        receipt = AssetGraphCompileService(self.database, self.registry).compile_asset(asset_id, target=target)
        return {
            "succeeded": receipt.succeeded, "operation_count": receipt.operation_count,
            "diagnostics": [item.__dict__.copy() for item in receipt.diagnostics],
            "artifact": str(receipt.artifact.path) if receipt.artifact else "", "ir": receipt.ir,
        }

    def texture_import_settings(self, asset_id: str) -> dict[str, Any]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.texture":
            raise ValueError(f"Asset is not a Texture: {asset_id}")
        return dict(read_asset_metadata(record.source_path).get("importer_settings") or {})

    def set_texture_import_settings(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.texture":
            raise ValueError(f"Asset is not a Texture: {asset_id}")
        metadata = read_asset_metadata(record.source_path)
        settings = dict(metadata.get("importer_settings") or {})
        settings.update(dict(values or {}))
        write_asset_metadata(
            record.source_path, asset_id=record.asset_id, type_id=record.asset_type,
            importer=str(metadata.get("importer") or "texture"), importer_settings=settings,
            previous_paths=list(metadata.get("previous_paths") or ()),
        )
        self.database.register_asset(
            record.source_path, record.asset_type, asset_id=record.asset_id,
            metadata={**record.metadata, "importer_settings": settings},
            dependencies=self.database.dependency_edges(record.asset_id),
        )
        return settings

    def input_map_audit(self, asset_id: str) -> dict[str, Any]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.input_map":
            raise ValueError(f"Asset is not an Input Map: {asset_id}")
        return audit_input_map(self.properties(asset_id)).to_dict()

    def update_input_map(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.input_map":
            raise ValueError(f"Asset is not an Input Map: {asset_id}")
        candidate = {} if replace else self.properties(asset_id)
        candidate.update(dict(values or {}))
        audit = audit_input_map(candidate)
        if not audit.valid:
            raise ValueError("Input Map has conflicts: " + "; ".join(item.message for item in audit.diagnostics if item.severity == "error"))
        return self.set_properties(asset_id, candidate, replace=True)

    def create_input_action(
        self, asset_id: str, action_name: str, *, value_type: str = "boolean",
        context: str = "Gameplay",
    ) -> dict[str, Any]:
        """Create or update one action in a native Input Map without disturbing bindings."""
        name = str(action_name or "").strip()
        if not name:
            raise ValueError("action_name is required")
        aliases = {
            "bool": "button", "boolean": "button", "button": "button",
            "float": "axis1d", "axis1d": "axis1d", "vector2d": "axis2d",
            "axis2d": "axis2d", "vector": "axis3d", "axis3d": "axis3d",
        }
        normalized_type = aliases.get(str(value_type or "boolean").casefold().replace("_", ""))
        if normalized_type is None:
            raise ValueError(f"Unsupported input action value type: {value_type}")
        properties = self.properties(asset_id)
        actions = dict(properties.get("actions") or {})
        created = name not in actions
        previous = dict(actions.get(name) or {})
        actions[name] = {"value_type": normalized_type, "bindings": list(previous.get("bindings") or ())}
        contexts = list(properties.get("contexts") or ())
        context_name = str(context or "Gameplay")
        context_ids = {str(row.get("id") or row.get("name") or "") if isinstance(row, Mapping) else str(row) for row in contexts}
        if context_name not in context_ids:
            contexts.append({"id": context_name, "priority": 0, "enabled": True})
        saved = self.update_input_map(asset_id, {"contexts": contexts, "actions": actions})
        return {"asset_id": asset_id, "action_name": name, "action": saved["actions"][name], "created": created, "verified": True}

    def add_input_mapping(
        self, asset_id: str, action_name: str, key_name: str, *,
        context: str = "Gameplay", device: str = "keyboard_mouse",
        modifiers: Sequence[str] = (), scale: float = 1.0, consume: bool = True,
    ) -> dict[str, Any]:
        """Idempotently bind a physical key to an action in a native Input Map."""
        name, key = str(action_name or "").strip(), str(key_name or "").strip()
        if not name or not key:
            raise ValueError("action_name and key_name are required")
        properties = self.properties(asset_id)
        actions = dict(properties.get("actions") or {})
        if name not in actions:
            raise ValueError(f"Input action does not exist: {name}")
        action = dict(actions[name])
        bindings = [dict(row) for row in action.get("bindings") or () if isinstance(row, Mapping)]
        candidate = {
            "context": str(context or "Gameplay"), "device": str(device or "keyboard_mouse"),
            "key": key, "modifiers": [str(value) for value in modifiers],
            "scale": float(scale), "consume": bool(consume),
        }
        identity = lambda row: (
            str(row.get("context") or "Gameplay").casefold(), str(row.get("device") or "keyboard_mouse").casefold(),
            str(row.get("key") or "").casefold(), tuple(sorted(str(value).casefold() for value in row.get("modifiers") or ())),
        )
        created = identity(candidate) not in {identity(row) for row in bindings}
        if created:
            bindings.append(candidate)
        action["bindings"] = bindings
        actions[name] = action
        contexts = list(properties.get("contexts") or ())
        context_ids = {str(row.get("id") or row.get("name") or "") if isinstance(row, Mapping) else str(row) for row in contexts}
        if candidate["context"] not in context_ids:
            contexts.append({"id": candidate["context"], "priority": 0, "enabled": True})
        saved = self.update_input_map(asset_id, {"contexts": contexts, "actions": actions})
        return {"asset_id": asset_id, "action_name": name, "binding": candidate, "created": created, "mapping_count": len(saved["actions"][name]["bindings"]), "verified": True}

    def create_prefab_variant(
        self, name: str, base_prefab_id: str, *, overrides: Mapping[str, Any] | None = None,
        added_entities: Sequence[Mapping[str, Any]] = (), removed_entity_ids: Sequence[str] = (),
        folder: str | Path = "Assets/World/Variants",
    ):
        """Create a non-destructive Prefab Variant inherited from a parent."""
        return self.prefabs.create_variant(
            name, base_prefab_id, overrides=overrides, added_entities=added_entities,
            removed_entity_ids=removed_entity_ids, folder=folder,
        )

    def resolve_prefab(self, asset_id: str, *, expand_nested: bool = True) -> dict[str, Any]:
        return self.prefabs.resolve(asset_id, expand_nested=expand_nested).to_dict()

    def instantiate_prefab(
        self, asset_id: str, *, overrides: Mapping[str, Any] | None = None,
        expand_nested: bool = False,
    ) -> dict[str, Any]:
        return self.prefabs.instantiate(
            asset_id, overrides=overrides, expand_nested=expand_nested,
        ).to_dict()

    def apply_prefab_overrides(
        self, asset_id: str, overrides: Mapping[str, Any], *, paths: Sequence[str] = (),
    ) -> dict[str, Any]:
        instance = self.prefabs.instantiate(asset_id, overrides=overrides)
        return self.prefabs.apply_overrides(instance, paths=paths or None).to_dict()

    def revert_prefab_overrides(
        self, asset_id: str, overrides: Mapping[str, Any], *, paths: Sequence[str] = (),
    ) -> dict[str, Any]:
        instance = self.prefabs.instantiate(asset_id, overrides=overrides)
        return self.prefabs.revert_overrides(instance, paths=paths or None).to_dict()

    def validate_prefab(self, asset_id: str) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.prefabs.validate(asset_id)]

    def cook_prefab(
        self, asset_id: str, *, platform: str = "desktop", quality: str = "high",
    ) -> DerivedArtifact:
        return self.prefabs.cook(asset_id, platform=platform, quality=quality)

    def available_game_templates(self) -> tuple[dict[str, Any], ...]:
        """List versioned project templates and variants shown by the editor."""
        return _EditorCatalog.available_game_templates()

    def preview_game_template(
        self, template_id: str, variant_id: str = "", visual_style: str = "", quality_profile: str = "",
    ) -> dict[str, Any]:
        """Inspect a starter's layout, controls and objectives before creation. IDs are provisional."""
        return _EditorCatalog.preview_game_template(template_id, variant_id, visual_style, quality_profile)

    def available_game_quality_profiles(self) -> tuple[dict[str, Any], ...]:
        """List the same resolution and scalability presets shown by the New Game UI."""
        return _EditorCatalog.available_game_quality_profiles()

    def audit_game_template_parity(self) -> dict[str, Any]:
        """Report template-catalog and executable-runtime parity without overstating support."""
        return _EditorCatalog.audit_game_template_parity()

    def create_game_project_from_template(
        self,
        *,
        template_id: str = "playable_sandbox",
        variant_id: str = "",
        visual_style: str = "",
        quality_profile: str = "",
        project_name: str = "StarterGame",
        platform: str = "windows",
        root_folder: str | Path = "Assets",
    ) -> dict[str, Any]:
        """Create the same playable starter assets as the New Project UI."""

        from tech_connector.game_engine.authoring.game_template_service import GameTemplateService

        return GameTemplateService(self.project_root, self.database, self.registry).create_project(
            template_id=template_id,
            variant_id=variant_id,
            visual_style=visual_style,
            quality_profile=quality_profile,
            project_name=project_name,
            platform=platform,
            root_folder=root_folder,
        ).to_dict()

    def game_project_name_availability(
        self, project_name: str, *, root_folder: str | Path = "Assets",
    ) -> dict[str, Any]:
        """Check the asset database and project files before template creation."""
        from tech_connector.game_engine.authoring.game_template_service import GameTemplateService

        return GameTemplateService(self.project_root, self.database, self.registry).project_name_availability(
            project_name, root_folder=root_folder,
        )

    def available_game_project_name(
        self, requested: str = "StarterGame", *, root_folder: str | Path = "Assets",
    ) -> str:
        """Return a collision-free name using the same preflight as creation."""
        from tech_connector.game_engine.authoring.game_template_service import GameTemplateService

        return GameTemplateService(self.project_root, self.database, self.registry).available_project_name(
            requested, root_folder=root_folder,
        )

    def validate_playable_project(self, ruleset_asset_id: str, build_profile_asset_id: str = "") -> dict[str, Any]:
        """Run actionable pre-Play and package-readiness checks."""

        from tech_connector.game_engine.authoring.game_template_service import GameTemplateService

        return GameTemplateService(self.project_root, self.database, self.registry).validate_project(
            ruleset_asset_id, build_profile_asset_id,
        )

    def inspect_level_change(
        self, level_asset_id: str, field: str, *, actor_ids: Sequence[str] = (),
        actor_name: str = "", actor_id: str = "", component_name: str = "", component_id: str = "", slot: int = 0,
    ) -> dict[str, Any]:
        """Reopen the saved scene and inspect one stable set of actors and its related references."""
        from .level_readback import inspect_level_change
        return inspect_level_change(self, level_asset_id=level_asset_id, field=field, actor_ids=actor_ids,
                                    actor_name=actor_name, actor_id=actor_id, component_name=component_name,
                                    component_id=component_id, slot=slot)

    def level_actors(self, level_asset_id: str) -> tuple[dict[str, Any], ...]:
        """Return editable actor data from a saved Level."""

        return self.level_authoring.actors(level_asset_id)

    def resolve_level_actor(
        self, level_asset_id: str, query: str = "selected", *, allow_asset_lookup: bool = True,
    ) -> dict[str, Any]:
        """Resolve one native Level actor by selection, identity, name, type, tag, or asset reference."""
        needle = str(query or "selected").strip().casefold()
        if needle in {"selected", "selection", "this", "current", "active"}:
            selected = list(self.selected_level_actors(level_asset_id))
            if len(selected) != 1:
                raise ValueError(f"Actor selection must contain exactly one actor; found {len(selected)}.")
            return selected[0]
        matches = []
        for actor in self.level_actors(level_asset_id):
            values = {
                str(actor.get("entity_id") or ""), str(actor.get("name") or ""),
                str(actor.get("type") or actor.get("actor_type") or ""),
                *(str(value) for value in actor.get("tags") or ()),
            }
            if allow_asset_lookup:
                values.update(str(value) for key, value in actor.items() if key.endswith("asset_id"))
            if any(needle == value.casefold() or needle in value.casefold() for value in values if value):
                matches.append(actor)
        if len(matches) != 1:
            raise ValueError(f"Actor query '{query}' resolved {len(matches)} actors; provide a unique identity or name.")
        return matches[0]

    def build_figure(self, name: str, materials: list, parts: list) -> dict:
        """Create a new editable character or creature level with linked native meshes and materials."""
        from ..authoring.figure_asset_service import build_figure
        return build_figure(name, materials, parts, project_root=self.project_root, database=self.database)

    def inspect_figure(self, name: str) -> dict:
        """Inspect a stored figure and verify the native level, mesh data and material bindings."""
        from ..authoring.figure_asset_service import inspect_figure
        return inspect_figure(name, project_root=self.project_root, database=self.database)

    @staticmethod
    def inspect_character_template(family: str) -> dict:
        """Get the existing biped or quadruped skeleton in metres for create_skeleton or fitting.
        Returns the selected template ID, original bone names and parents, reference transforms,
        roots and named slots. Inspect the target mesh before binding. No host or project needed.
        """
        from ..authoring.tc_rig_template_service import character_template_joints, default_character_template
        from .starter_character_service import _skeleton_bones

        if family not in ("biped", "quadruped"):
            raise ValueError("Choose biped or quadruped for the character template.")
        template_id, rows = character_template_joints(default_character_template(family == "quadruped"))
        bones = _skeleton_bones(rows)
        slots = {r[k]: r["id"] for r in rows for k in ("slot", "face_slot") if r.get(k)}
        return {"template_id": template_id, "family": family, "bones": bones, "slots": slots,
                "roots": [b["name"] for b in bones if not b["parent"]],
                "units": "m", "up": "Y", "forward": "+Z"}

    @staticmethod
    def inspect_3d_generation_options() -> dict:
        """Check native alternatives, Hunyuan3D hardware fit, installation and usage limits before generation."""
        from tech_connector.services.local_model_optimizer_service import inspect_3d_generation_options
        return inspect_3d_generation_options()

    def preview_character_rig(
        self, source_asset_id: str, family: str, *, scale: float = 1., up_axis: str = "Y",
        forward_axis: str = "Z", landmarks: dict | None = None, weights: list | None = None,
        locked_joints: list | None = None, pose: dict | None = None, repair: bool = True,
        correctives: bool = True, template_id: str | None = None, layer_asset_ids: list | None = None,
        limb_modules: list | None = None,
    ) -> dict:
        """Fit the existing biped or quadruped template to one imported OBJ, GLB or editable body.
        Extra limb_modules copy a template limb onto measured pivots and a distinct surface region.
        Supply separate aligned clothing meshes from inner to outer in layer_asset_ids.
        Scale to metres and choose signed up and forward axes. Override fitted joint positions
        in Y-up, Z-forward metres. Test continuous skin, IK/FK and corrective deformation before
        saving. Review ok, warnings and repairs, then pass source_asset_id and document unchanged
        to ingest_dcc_rig. Supplied weights address the welded vertices in preview order.
        """
        from ..authoring.imported_character import preview_character_rig

        return preview_character_rig(
            source_asset_id, family, project_root=self.project_root, database=self.database,
            scale=scale, up_axis=up_axis, forward_axis=forward_axis, landmarks=landmarks, weights=weights,
            locked_joints=locked_joints, pose=pose, repair=repair, correctives=correctives,
            template_id=template_id, layer_asset_ids=layer_asset_ids, limb_modules=limb_modules)

    def evaluate_character_pose(self, rig_definition_asset_id: str, pose: dict) -> dict:
        """Evaluate a saved character's FK angles and IK targets, skin and correctives without writes.
        Returns posed vertices, joint positions and matrices, reach errors and deformation measurements.
        """
        from ..authoring.imported_character import evaluate_character_pose

        return evaluate_character_pose(self, rig_definition_asset_id, pose)

    def match_character_limb(self, rig_definition_asset_id: str, pose: dict, limb: str, mode: str) -> dict:
        """Switch one saved character limb to ik or fk and return a matched pose without moving the limb."""
        from ..authoring.character_limbs import match_character_limb
        from ..authoring.imported_character import character_fit_from_document, load_saved_character

        document, _ = load_saved_character(self, rig_definition_asset_id)
        return match_character_limb(character_fit_from_document(document), pose, limb, mode)

    def character_glb_bytes(self, rig_definition_asset_id: str) -> bytes:
        """Export an imported character with continuous skin, corrective targets and a pose-test clip."""
        from ..authoring.imported_character import export_character_glb

        return export_character_glb(self, rig_definition_asset_id)

    def figure_glb_bytes(self, rig_definition_asset_id: str) -> bytes:
        """Export a saved native figure rig to glTF binary with packed UVs and a rest-pose-rest clip."""
        from ..authoring.figure_exchange import figure_glb_bytes
        return figure_glb_bytes(self, rig_definition_asset_id)

    def preview_figure_rig(self, name: str, *, links: list | None = None, pose: list | None = None) -> dict:
        """Fit, rigidly bind and pose-check a saved multi-part figure natively without writes.
        Preview once to discover part names and fitted biped or quadruped joints. A links row
        selects a joint for a character part, or a parent for a generic assembly. It can also set
        a world pivot in metres (Y up) and detachability. Pose rows use a part or joint name and
        XYZ degrees. Pivots and rotations affect every piece sharing that joint. Review before
        passing the returned document and source_asset_id to ingest_dcc_rig.
        """
        from ..authoring.figure_rig import preview_figure_rig
        return preview_figure_rig(name, links, pose, project_root=self.project_root, database=self.database)

    def create_validation_world(
        self, name: str = "Disposable_TestMap", *, folder: str | Path = "Assets/Developers/AI_Validation",
        spawn_actors: Sequence[Mapping[str, Any]] = (), test_steps: Sequence[Mapping[str, Any] | str] = (),
    ) -> dict[str, Any]:
        """Create an isolated native validation Level, populate it, and return readback evidence."""
        from .validation_world_service import create_world
        return create_world(self, name, folder, spawn_actors, test_steps)

    def create_spatial_game(self, design: Mapping[str, Any]) -> dict[str, Any]:
        """Build a new saved top-down level with the reviewed actors, controls, HUD and game rules."""
        from tech_connector.game_engine.authoring.spatial_game import create_game
        return create_game(self.project_root, design, api=self)

    def inspect_spatial_game(self, level_asset_id: str) -> dict[str, Any]:
        """Reconstruct positions, rules and presentation from the saved playable level."""
        from tech_connector.game_engine.authoring.spatial_game import inspect_game
        return inspect_game(self.project_root, level_asset_id, api=self)

    def apply_playable_world_part(self, level_asset_id: str, patch: Mapping[str, Any]) -> dict[str, Any]:
        """Edit a saved Level. Use transforms to move or resize existing actors by name. Use entities only for new actors with transform, render, collider, rigid_body, mesh_deformers, camera or light components. Use fracture_collections to connect named solid pieces to supports. Graph rows append with unique node_id, operation, positional arguments and optional all-of guards over runtime variables. Omit unchanged simulation, hud_text and input_bindings. No raw scripts or file paths."""
        from tech_connector.game_engine.authoring.playable_level_service import apply_playable_world_part
        return apply_playable_world_part(self, level_asset_id, patch)

    def inspect_playable_world(self, level_asset_id: str) -> dict[str, Any]:
        """Read actor components, simulation settings, input bindings, HUD and graph nodes from the saved level."""
        record, _, _, world = self.level_authoring._load(level_asset_id)
        entities = [row for row in world.get("entities", ()) if isinstance(row, dict)]
        return {"level_asset_id": record.asset_id, "path": str(record.source_path),
                "entity_names": [row.get("name") for row in entities],
                "actors": {row["name"]: {key: row[key] for key in ("role", "transform", "collider", "camera", "render", "light", "rigid_body",
                                                                    "components", "mesh_deformers", "wave_surface", "attachment", "navigation_obstacle")
                                         if key in row} for row in entities if row.get("name")},
                **{key: world[key] for key in ("input_bindings", "hud_text", "simulation", "begin_play", "tick",
                                                   "fracture_collections", "presentation_event_bindings") if key in world}}

    def inspect_level_runtime_replay(
        self, level_asset_id: str, segments: Sequence[Mapping[str, Any]], *, trace_events: bool = False,
        review_render: bool = False, mesh_contacts: bool | Literal["all"] = False, capture_every: int | None = None,
        renderer: Literal["d3d11", "d3d12", "vulkan"] | None = None,
    ) -> dict[str, Any]:
        """Replay 60 Hz controls on a fresh level. Use trace_events for ordered gameplay events
        or review_render for Windows gameplay frames, trajectory warnings and GPU timings.
        mesh_contacts also enables rendering and checks skinned vertices against supports
        on captured frames. Use mesh_contacts="all" to measure every frame while keeping
        only screenshots at the positive capture_every interval. Selecting a renderer
        also enables render review and requires the same hardware backend on every frame.
        """
        from tech_connector.game_engine.authoring.playable_level_service import inspect_level_runtime
        return inspect_level_runtime(
            self, level_asset_id, segments, trace_events=trace_events, review_render=review_render,
            mesh_contacts=mesh_contacts, capture_every=capture_every, renderer=renderer,
        )

    @staticmethod
    def vehicle_reference_rig(reference: str, *, fit_published_turn: bool = False) -> dict[str, Any]:
        """Return editable reference settings for mx5_2020_at or mtvr_mk23, without creating an asset."""
        from ..runtime.vehicle_reference import vehicle_reference_rig
        return vehicle_reference_rig(reference, fit_published_turn=fit_published_turn)

    @staticmethod
    def vehicle_tire_footprint(wheel: Mapping[str, Any], normal_load: float) -> dict[str, float]:
        """Estimate an individual rig wheel's level-road footprint given normal load in newtons."""
        from ..runtime.tc_vehicle_dynamics_service import tire_footprint
        return tire_footprint(wheel, normal_load)

    def get_vehicle_rig(self, asset_id: str) -> dict[str, Any]:
        """Return the saved portable rig including any custom host data."""
        from ..authoring.vehicle_level_service import get_vehicle_rig
        return get_vehicle_rig(self, asset_id)

    def bind_level_vehicle_rig(
        self, level_asset_id: str, actor_name: str, rig_asset_id: str, *,
        wheel_bindings: Mapping[str, str] | None = None, create_wheel_meshes: bool = True,
        fit_cargo_body: bool = False,
    ) -> dict[str, Any]:
        """Drive a chassis and independent wheel actors from a saved Vehicle Rig."""
        from ..authoring.vehicle_level_service import bind_level_vehicle_rig
        return bind_level_vehicle_rig(self, level_asset_id, actor_name, rig_asset_id,
                                      wheel_bindings=wheel_bindings, create_wheel_meshes=create_wheel_meshes,
                                      fit_cargo_body=fit_cargo_body)

    def capture_vehicle_motion(
        self, level_asset_id: str, actor_name: str, segments: Sequence[Mapping[str, Any]], *,
        ground_height: float | None = None, require_motion: bool = False,
        require_steering: bool = False, require_meshes: bool = False,
    ) -> dict[str, Any]:
        """Record wheel transforms at 60 Hz and check the requested contacts and movement."""
        from ..authoring.vehicle_level_service import capture_vehicle_motion
        return capture_vehicle_motion(self, level_asset_id, actor_name, segments, ground_height=ground_height,
                                      require_motion=require_motion, require_steering=require_steering,
                                      require_meshes=require_meshes)

    def set_level_actor_render_mesh(self, level_asset_id: str, actor_name: str, mesh_asset_id: str) -> dict[str, Any]:
        """Bind an imported runtime OBJ mesh to a uniquely named Level actor."""
        return self.level_authoring.set_render_mesh(level_asset_id, actor_name, mesh_asset_id)

    def transform_level_actors(
        self, level_asset_id: str, actor_ids: Iterable[str], *,
        translation: Iterable[float] = (0.0, 0.0, 0.0),
        rotation: Iterable[float] = (0.0, 0.0, 0.0),
        scale_multiplier: Iterable[float] = (1.0, 1.0, 1.0),
        translation_snap: float = 0.0,
        rotation_snap: float = 0.0,
        scale_snap: float = 0.0,
        snap_mode: str = "increment",
    ) -> dict[str, Any]:
        """Transform one or many actors with optional Unreal-style increment/grid snapping."""
        return self.level_authoring.transform(
            level_asset_id, actor_ids, translation=translation, rotation=rotation,
            scale_multiplier=scale_multiplier, translation_snap=translation_snap,
            rotation_snap=rotation_snap, scale_snap=scale_snap, snap_mode=snap_mode,
        )

    def create_level_actor(
        self, level_asset_id: str, actor_type: str = "empty", *, name: str = "",
        location: Iterable[float] = (0.0, 0.0, 0.0),
        rotation: Iterable[float] = (0.0, 0.0, 0.0),
        scale: Iterable[float] = (1.0, 1.0, 1.0),
        placement_snap: float = 0.0,
        select_created: bool = True,
    ) -> dict[str, Any]:
        """Place and optionally select a built-in actor in a saved Level."""

        return self.level_authoring.create_actor(
            level_asset_id, actor_type, name=name, location=location, rotation=rotation,
            scale=scale, placement_snap=placement_snap, select_created=select_created,
        )

    def set_level_actor_visibility(
        self, level_asset_id: str, actor_ids: Iterable[str], visible: bool,
    ) -> dict[str, Any]:
        return self.level_authoring.set_visibility(level_asset_id, actor_ids, visible)

    def isolate_level_actors(self, level_asset_id: str, actor_ids: Iterable[str]) -> dict[str, Any]:
        return self.level_authoring.isolate(level_asset_id, actor_ids)

    def show_all_level_actors(self, level_asset_id: str) -> dict[str, Any]:
        return self.level_authoring.show_all(level_asset_id)

    def set_level_actor_lock(
        self, level_asset_id: str, actor_ids: Iterable[str], locked: bool,
    ) -> dict[str, Any]:
        return self.level_authoring.set_locked(level_asset_id, actor_ids, locked)

    def duplicate_level_actors(self, level_asset_id: str, actor_ids: Iterable[str]) -> dict[str, Any]:
        return self.level_authoring.duplicate(level_asset_id, actor_ids)

    def delete_level_actors(self, level_asset_id: str, actor_ids: Iterable[str]) -> dict[str, Any]:
        return self.level_authoring.delete(level_asset_id, actor_ids)

    def move_level_actors_to_folder(
        self, level_asset_id: str, actor_ids: Iterable[str], folder: str,
    ) -> dict[str, Any]:
        return self.level_authoring.move_to_folder(level_asset_id, actor_ids, folder)

    def parent_level_actors(
        self, level_asset_id: str, actor_ids: Iterable[str], parent_actor_id: str = "",
    ) -> dict[str, Any]:
        return self.level_authoring.parent(level_asset_id, actor_ids, parent_actor_id)

    def reorder_level_actor_component(
        self, level_asset_id: str, actor_id: str, component_id: str, new_index: int,
    ) -> dict[str, Any]:
        return self.level_authoring.reorder_component(level_asset_id, actor_id, component_id, new_index)

    def selected_level_actors(self, level_asset_id: str) -> tuple[dict[str, Any], ...]:
        """Return the active native-editor actor selection for a saved Level."""

        return self.level_authoring.selected_actors(level_asset_id)

    def set_selected_level_actors(self, level_asset_id: str, actor_ids: Iterable[str]) -> dict[str, Any]:
        """Select an exact, identity-validated set of actors in a saved Level."""

        return self.level_authoring.set_selected_actors(level_asset_id, actor_ids)

    @staticmethod
    def get_ground_response_presets() -> dict[str, dict[str, Any]]:
        """Return editable ground profiles for footprints, tire tracks, grip and residue transfer."""
        from ..runtime.ground_response import ground_response_presets
        return ground_response_presets()

    def set_level_ground_response(
        self, level_asset_id: str, actor_ids: Iterable[str], response: dict[str, Any] | str,
    ) -> dict[str, Any]:
        """Assign a surface by actor ID or unique name. Supply a preset name or an object with kind and optional overrides from get_ground_response_presets. Dry clears tracks."""
        return self.level_authoring.set_ground_response(level_asset_id, actor_ids, response)

    def set_level_actor_collision_profile(
        self, level_asset_id: str, actor_ids: Iterable[str], profile_name: str, *,
        component_name: str = "",
    ) -> dict[str, Any]:
        """Assign a collision profile to components on selected Level actors."""

        return self.level_authoring.set_collision_profile(
            level_asset_id, actor_ids, profile_name, component_name=component_name,
        )

    def add_effect_to_level(
        self, level_asset_id: str, effect_asset_id: str, *,
        location: Iterable[float] = (0.0, 0.0, 0.0), name: str = "Effect",
    ) -> dict[str, Any]:
        """Instantiate a native Effect System as a new Level actor."""

        return self.level_authoring.add_effect_actor(
            level_asset_id, effect_asset_id, location=location, name=name,
        )

    def attach_effect_to_level_actors(
        self, level_asset_id: str, actor_ids: Iterable[str], effect_asset_id: str, *,
        component_name: str = "Effect", socket_name: str = "",
        parameters: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Attach an effect. Optional parameters.formation uses target (static/skinned OBJ actor name),
        start and finish (fractions of particle lifetime). Screen overlays stay in screen space.
        """

        return self.level_authoring.attach_effect(
            level_asset_id, actor_ids, effect_asset_id, component_name=component_name,
            socket_name=socket_name, parameters=dict(parameters or {}),
        )

    def add_level_navigation_bounds(
        self, level_asset_id: str, *, location: Iterable[float] = (0.0, 0.0, 0.0),
        extent: Iterable[float] = (1000.0, 1000.0, 500.0), name: str = "Navigation Bounds",
    ) -> dict[str, Any]:
        """Place an editable navigation-bounds volume in a saved native Level."""
        return self.level_authoring.add_navigation_bounds(
            level_asset_id, location=location, extent=extent, name=name,
        )

    def save_level_camera_bookmark(
        self, level_asset_id: str, slot: int, camera: Mapping[str, Any],
    ) -> dict[str, Any]:
        return self.level_authoring.save_camera_bookmark(level_asset_id, slot, dict(camera))

    def create_locomotion_controller(
        self,
        name: str,
        *,
        preset: str = "third_person",
        movement_mode: str = "",
        folder: str | Path = "Assets/Animation/Locomotion",
    ):
        """Create the editable controller used by template player prefabs."""

        return self.assets.create_asset(
            "tc.animation_controller", name, folder=folder,
            properties=locomotion_preset(preset, movement_mode=movement_mode),
        )

    def create_animation_clip(
        self, name: str, *, skeleton_id: str = "", duration_seconds: float = 1.0,
        sample_rate: float = 30.0, loop: bool = True,
        folder: str | Path = "Assets/Animation/Clips",
    ):
        """Create an editable clip with curves, events, root motion, additive, and compression settings."""
        return self.animation.create_clip(
            name, skeleton_id=skeleton_id, duration_seconds=duration_seconds,
            sample_rate=sample_rate, loop=loop, folder=folder,
        )

    def effect_presets(self) -> tuple[str, ...]:
        return self.effects.presets()

    def audio_clip_settings(self, asset_id: str) -> dict[str, Any]:
        return self.audio.clip_settings(asset_id)

    def set_audio_clip_settings(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return self.audio.set_clip_settings(asset_id, values)

    def create_sound_cue(self, name: str, *, properties: Mapping[str, Any] | None = None, folder: str | Path = "Assets/Audio/Cues"):
        return self.audio.create_sound_cue(name, properties=properties, folder=folder)

    def create_sine_tone_source(
        self, name: str, *, frequency_hz: float = 440.0, amplitude: float = 0.2,
        duration_seconds: float = 1.0, folder: str | Path = "Assets/Audio/Cues",
    ):
        """Create a native procedural sine oscillator routed to a Sound Cue output."""
        graph = {
            "nodes": [
                {"id": "oscillator", "type": "oscillator", "parameters": {
                    "waveform": "sine", "frequency_hz": float(frequency_hz),
                    "amplitude": float(amplitude), "duration_seconds": float(duration_seconds),
                }},
                {"id": "output", "type": "output", "parameters": {}},
            ],
            "connections": [{"source": "oscillator", "target": "output"}],
        }
        return self.audio.create_sound_cue(name, properties={"graph": graph, "duration_limit_seconds": float(duration_seconds)}, folder=folder)

    def create_sound_source_from_spec(
        self, name: str, spec: Mapping[str, Any], *, folder: str | Path = "Assets/Audio/Cues",
    ):
        """Create a validated native procedural sound graph from a structured specification."""
        authored = deepcopy(dict(spec)); graph = deepcopy(dict(authored.get("graph") or authored))
        graph.setdefault("nodes", [{"id": "output", "type": "output", "parameters": {}}])
        graph.setdefault("connections", [])
        properties = {key: deepcopy(value) for key, value in authored.items() if key != "graph"}
        properties["graph"] = graph
        return self.audio.create_sound_cue(name, properties=properties, folder=folder)

    def create_audio_mixer(self, name: str, *, properties: Mapping[str, Any] | None = None, folder: str | Path = "Assets/Audio/Mixers"):
        return self.audio.create_mixer(name, properties=properties, folder=folder)

    def create_audio_attenuation(self, name: str, *, properties: Mapping[str, Any] | None = None, folder: str | Path = "Assets/Audio/Attenuation"):
        return self.audio.create_attenuation(name, properties=properties, folder=folder)

    def create_audio_reverb(self, name: str, *, preset: str = "room", properties: Mapping[str, Any] | None = None, folder: str | Path = "Assets/Audio/Reverb"):
        return self.audio.create_reverb(name, preset=preset, properties=properties, folder=folder)

    def validate_audio_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.audio.validate(asset_id)]

    def preview_audio_mix(self, asset_id: str, input_levels: Mapping[str, float], *, snapshot_id: str = "default") -> dict[str, Any]:
        """Evaluate mixer routing, snapshots, mute/solo, gain, and limiting."""
        return self.audio.preview_mix(asset_id, input_levels, snapshot_id=snapshot_id)

    def preview_spatial_audio(
        self, asset_id: str, *, source_position: Sequence[float],
        listener_position: Sequence[float] = (0.0, 0.0, 0.0),
        listener_forward: Sequence[float] = (0.0, 1.0, 0.0),
        occluded: bool = False,
    ) -> dict[str, Any]:
        """Evaluate attenuation, listener-relative pan, occlusion, and reverb send."""
        return self.audio.preview_spatial(
            asset_id, source_position=source_position, listener_position=listener_position,
            listener_forward=listener_forward, occluded=occluded,
        )

    def cook_audio_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.audio.cook(asset_id, platform=platform, quality=quality)

    def convert_unreal_audio(self, exported_data: Mapping[str, Any], *, folder: str | Path = "Assets/Audio/Converted/Unreal") -> dict[str, Any]:
        return self.audio.convert_unreal(exported_data, folder=folder).to_dict()

    def convert_unity_audio(self, exported_data: Mapping[str, Any], *, folder: str | Path = "Assets/Audio/Converted/Unity") -> dict[str, Any]:
        return self.audio.convert_unity(exported_data, folder=folder).to_dict()

    def create_project_settings(self, name: str = "ProjectSettings", *, properties: Mapping[str, Any] | None = None, folder: str | Path = "Settings"):
        return self.gameplay.create_project_settings(name, properties=properties, folder=folder)

    def create_data_schema(self, name: str, *, fields: Sequence[Mapping[str, Any]] = (), parent_schema_id: str = "", folder: str | Path = "Assets/Data/Schemas"):
        return self.gameplay.create_schema(name, fields=fields, parent_schema_id=parent_schema_id, folder=folder)

    def create_struct(self, name: str, *, fields: Sequence[Mapping[str, Any]] = (), parent_schema_id: str = "", folder: str | Path = "Assets/Data/Structs"):
        return self.gameplay.create_struct(name, fields=fields, parent_schema_id=parent_schema_id, folder=folder)

    def create_enum(self, name: str, *, entries: Sequence[Mapping[str, Any] | str] = (), flags: bool = False, folder: str | Path = "Assets/Data/Enums"):
        return self.gameplay.create_enum(name, entries=entries, flags=flags, folder=folder)

    def create_typed_data_asset(self, name: str, *, schema_asset_id: str = "", values: Mapping[str, Any] | None = None, folder: str | Path = "Assets/Data"):
        return self.gameplay.create_data_asset(name, schema_asset_id=schema_asset_id, values=values, folder=folder)

    def create_data_table(self, name: str, *, row_schema_id: str = "", rows: Sequence[Mapping[str, Any]] = (), key_field: str = "id", folder: str | Path = "Assets/Data/Tables"):
        return self.gameplay.create_data_table(name, row_schema_id=row_schema_id, rows=rows, key_field=key_field, folder=folder)

    def create_component_archetype(self, name: str, *, components: Sequence[Mapping[str, Any]] = (), parent_archetype_id: str = "", folder: str | Path = "Assets/Gameplay/Components"):
        return self.gameplay.create_component_archetype(name, components=components, parent_archetype_id=parent_archetype_id, folder=folder)

    def create_character_definition(self, name: str, *, properties: Mapping[str, Any] | None = None, folder: str | Path = "Assets/Gameplay/Characters"):
        return self.gameplay.create_character_definition(name, properties=properties, folder=folder)

    def create_gameplay_class(
        self, name: str, *, class_kind: str = "actor", parent_class_id: str = "",
        components: Sequence[Mapping[str, Any]] = (), variables: Sequence[Mapping[str, Any]] = (),
        folder: str | Path = "Assets/Gameplay/Classes",
    ):
        """Create an inherited, component-based executable Gameplay Class."""
        return self.gameplay_classes.create(
            name, class_kind=class_kind, parent_class_id=parent_class_id,
            components=components, variables=variables, folder=folder,
        )

    def resolve_gameplay_class(self, asset_id: str) -> dict[str, Any]:
        return self.gameplay_classes.resolve(asset_id)

    def inspect_gameplay_development_context(self, asset_id: str, *, max_assets: int = 12, max_chars: int = 14000) -> dict[str, Any]:
        """Read class implementations, inherited owners and referenced classes without writing."""
        import hashlib
        self.gameplay_classes.resolve(asset_id)  # Validate the selected class and ancestry.
        queue, seen, assets, fingerprints, omitted = [asset_id], set(), [], {}, []
        budget = max(2000, min(int(max_chars), 48000))
        while queue and len(seen) < max(1, min(int(max_assets), 24)):
            current = queue.pop(0)
            if current in seen:
                continue
            seen.add(current)
            record = self.database.asset(current)
            if record is None or record.asset_type != "tc.gameplay_class":
                continue
            values = self.gameplay_classes.properties(current)
            fingerprints[current] = hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()
            parent = str(values.get("parent_class_id") or "")
            references = [parent, *self.database.dependencies(current)]
            queue.extend(value for value in references if value and value not in seen and value not in queue
                         and (linked := self.database.asset(value)) is not None and linked.asset_type == "tc.gameplay_class")
            row = {"asset_id": current, "name": record.source_path.stem, "implementation": values}
            if len(json.dumps([*assets, row], default=str)) <= budget:
                assets.append(row)
            else:
                omitted.append(current)
        return {"ok": True, "read_only": True, "target_asset_id": asset_id, "assets": assets,
                "fingerprints": fingerprints, "truncated": bool(queue or omitted), "omitted_assets": omitted}

    def add_gameplay_component(
        self, asset_id: str, name: str, component_type: str, *, component_id: str = "",
        parent_id: str = "root", properties: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Add a named component to a native Gameplay Class."""
        values = self.gameplay_classes.properties(asset_id)
        components = [deepcopy(dict(row)) for row in values.get("components") or ()]
        stable_id = str(component_id or name).strip().replace(" ", "_")
        if not stable_id:
            raise ValueError(f"Gameplay component has no ID: {name}")
        existing=next((row for row in self.gameplay_classes.resolve(asset_id).get('components',())
                       if str(row.get('id') or '')==stable_id),None)
        if existing is not None:
            requested={'name':str(name),'type':str(component_type),'parent_id':str(parent_id)}
            if any(existing.get(k)!=v for k,v in requested.items()) or (
                    properties is not None and any(existing.get('properties',{}).get(k)!=v for k,v in properties.items())):
                raise ValueError(f'Gameplay component {stable_id} exists with different settings; use an explicit component edit')
            return deepcopy(existing)
        component = {
            "id": stable_id, "name": str(name), "type": str(component_type),
            "parent_id": str(parent_id), "enabled": True, "properties": deepcopy(dict(properties or {})),
        }
        components.append(component); values["components"] = components
        self._save_valid_gameplay_class(asset_id, values)
        return deepcopy(component)

    def apply_gameplay_graph_spec(self, asset_id: str, graph: Mapping[str, Any]) -> dict[str, Any]:
        """Transactionally replace a Gameplay Class event graph with a structured graph spec."""
        values = self.gameplay_classes.properties(asset_id)
        authored = deepcopy(dict(graph)); authored.setdefault("entry_event", "On Begin Play")
        authored.setdefault("nodes", []); authored.setdefault("connections", [])
        values["event_graph"] = authored; self._save_valid_gameplay_class(asset_id, values)
        return deepcopy(authored)

    def add_gameplay_custom_events(
        self, asset_id: str, event_names: Sequence[str],
    ) -> dict[str, Any]:
        """Idempotently add named custom events to a native Gameplay Class."""
        values = self.gameplay_classes.properties(asset_id)
        events = [str(value) for value in values.get("events") or () if str(value)]
        added: list[str] = []
        for raw_name in event_names or ():
            name = str(raw_name or "").strip()
            if not name:
                raise ValueError("Custom event names must not be blank")
            if name not in events:
                events.append(name); added.append(name)
        values["events"] = events
        self._save_valid_gameplay_class(asset_id, values)
        return {"asset_id": asset_id, "events": events, "added": added, "verified": True}

    def add_gameplay_import_variables(
        self, asset_id: str, variable_names: Sequence[str], *, value_type: str = "float",
    ) -> dict[str, Any]:
        """Add imported animation-curve variables and expose them to native sequencing."""
        values = self.gameplay_classes.properties(asset_id)
        variables = [deepcopy(dict(row)) for row in values.get("variables") or ()]
        known = {str(row.get("name") or "") for row in variables}
        added: list[str] = []
        for raw_name in variable_names or ():
            name = str(raw_name or "").strip()
            if not name:
                raise ValueError("Imported variable names must not be blank")
            if name in known:
                continue
            variables.append({
                "name": name, "type": str(value_type or "float"), "default": 0.0,
                "replication": "local", "source": "imported_animation_curve",
                "expose_to_cinematics": True,
            })
            known.add(name); added.append(name)
        values["variables"] = variables
        self._save_valid_gameplay_class(asset_id, values)
        return {"asset_id": asset_id, "variables": variables, "added": added, "verified": True}

    def configure_gameplay_replication(self, asset_id: str, values_to_set: Mapping[str, Any]) -> dict[str, Any]:
        """Configure class authority, relevancy, ownership, and replicated-state policy."""
        values = self.gameplay_classes.properties(asset_id)
        replication = deepcopy(dict(values.get("replication") or {})); replication.update(deepcopy(dict(values_to_set)))
        values["replication"] = replication; self._save_valid_gameplay_class(asset_id, values)
        return deepcopy(replication)

    def gameplay_compile_errors(self, asset_id: str) -> tuple[dict[str, Any], ...]:
        """Return only blocking Gameplay Class and graph diagnostics."""
        return tuple(item.to_dict() for item in self.gameplay_classes.validate(asset_id) if item.severity == "error")

    def gameplay_graph_operation_catalog(self, query: str = "") -> tuple[dict[str, Any], ...]:
        """Search the native executable graph-operation catalog without mutating a graph."""
        return _EditorCatalog.gameplay_graph_operation_catalog(query)

    def describe_gameplay_graph_operation(self, operation: str) -> dict[str, Any]:
        """Describe whether a native graph action resolves to an executable handler."""
        return _EditorCatalog.describe_gameplay_graph_operation(operation)

    def probe_gameplay_graph_operation(self, operation: str) -> dict[str, Any]:
        """Probe a native graph action without executing it or changing an asset."""
        return self.describe_gameplay_graph_operation(operation)

    def _save_valid_gameplay_class(self, asset_id: str, values: Mapping[str, Any]) -> None:
        errors = [item.message for item in validate_gameplay_class(values) if item.severity == "error"]
        if errors: raise ValueError("Invalid Gameplay Class edit: " + "; ".join(errors))
        self.gameplay_classes.update(asset_id, values, replace=True)

    def create_gameplay_ability(
        self, ability_name: str, *, activation_tags: Sequence[str] = (), blocked_tags: Sequence[str] = (),
        effects: Sequence[Mapping[str, Any]] = (), events: Sequence[Mapping[str, Any]] = (),
        folder: str | Path = "Assets/Gameplay/Abilities",
    ):
        """Create an editable native Gameplay Ability asset."""
        return self.create_gameplay_system_asset(
            "tc.gameplay_ability", ability_name, folder=folder, properties={
                "description": f"Gameplay ability {ability_name}",
                "activation_tags": [str(value) for value in activation_tags],
                "blocked_tags": [str(value) for value in blocked_tags],
                "effects": [deepcopy(dict(row)) for row in effects],
                "events": [deepcopy(dict(row)) for row in events],
            },
        )

    def create_stamina_component(
        self, name: str = "StaminaComponent", *, maximum: float = 100.0,
        recovery_per_second: float = 15.0, sprint_cost_per_second: float = 20.0,
        folder: str | Path = "Assets/Gameplay/Components",
    ):
        """Create the reusable native stamina component archetype."""
        return self.gameplay.create_component_archetype(
            name, folder=folder, components=[
                {"id": "root", "name": "Root", "type": "transform", "parent_id": "", "enabled": True, "properties": {}},
                {"id": "stamina", "name": "Stamina", "type": "stamina", "parent_id": "root", "enabled": True,
                 "properties": {"maximum": float(maximum), "recovery_per_second": float(recovery_per_second),
                                "sprint_cost_per_second": float(sprint_cost_per_second)}},
            ],
        )

    def integrate_stamina_character(
        self, asset_id: str, *, component_asset_id: str = "", sprint_action: str = "Sprint",
    ) -> dict[str, Any]:
        """Add stamina state, component binding, and sprint graph glue to a native character class."""
        values = self.gameplay_classes.properties(asset_id)
        if str(values.get("class_kind") or "") != "character":
            raise ValueError("Stamina integration requires a character Gameplay Class.")
        if component_asset_id:
            self._require_asset_type(component_asset_id, "tc.component_archetype")
        _add_stamina(values, component_asset_id, sprint_action)
        self._save_valid_gameplay_class(asset_id, values)
        return {"asset_id": asset_id, "component_id": "stamina", "sprint_action": str(sprint_action),
                "variables": ["Stamina", "MaxStamina"], "graph_nodes": ["ReadSprint", "SpendStamina"]}

    def prototype_gameplay_from_template(
        self, template: str, name: str, *, parameters: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Gameplay/Classes",
    ):
        """Create a native gameplay prototype from a bounded, validated template."""
        from .gameplay_class_service import _asset_references, gameplay_class_defaults

        key = str(template).casefold().replace(" ", "_")
        authored = deepcopy(dict(parameters or {}))
        if key in {"stamina", "stamina_character", "sprint"}:
            values = gameplay_class_defaults(class_kind="character")
            _add_stamina(values, "", str(authored.get("sprint_action") or "Sprint"))
        elif key in {"actor", "character", "component", "pawn", "controller"}:
            values = gameplay_class_defaults(class_kind=key)
            for field in ("components", "variables"):
                if authored.get(field):
                    values[field] = [dict(item) for item in authored[field]]
        else:
            raise KeyError(f"Unknown native gameplay template: {template}")
        errors = [issue.message for issue in validate_gameplay_class(values) if issue.severity == "error"]
        if errors:
            raise ValueError("Invalid Gameplay Class: " + "; ".join(errors))
        references = sorted((ref, "class_reference") for ref in _asset_references(values)
                            if self.database.asset(ref) is not None)
        return self.assets._create_document("tc.gameplay_class", name, folder, values, references)

    def validate_stamina_feature(
        self, asset_id: str, *, component_asset_id: str = "", input_map_asset_id: str = "",
    ) -> dict[str, Any]:
        """Read back the complete native stamina contract instead of trusting asset existence."""
        values = self.gameplay_classes.resolve(asset_id)
        variables = {str(row.get("name") or "") for row in values.get("variables") or ()}
        components = [dict(row) for row in values.get("components") or ()]
        operations = {str(row.get("operation") or "") for row in dict(values.get("event_graph") or {}).get("nodes") or ()}
        assertions = {
            "stamina_variables": {"Stamina", "MaxStamina"}.issubset(variables),
            "stamina_component": any(str(row.get("id") or "") == "stamina" or "stamina" in str(row.get("type") or "").casefold() for row in components),
            "sprint_input_graph": "input.read_axis" in operations,
            "stamina_update_graph": "variable.add" in operations,
            "component_asset": not component_asset_id or self.database.asset(component_asset_id) is not None,
            "input_map": not input_map_asset_id or self.database.asset(input_map_asset_id) is not None,
        }
        issues = [item.to_dict() for item in self.gameplay_classes.validate(asset_id)]
        return {"asset_id": asset_id, "valid": all(assertions.values()) and not any(row["severity"] == "error" for row in issues),
                "assertions": assertions, "issues": issues, "read_only": True}

    def create_behavior(self, name: str, *, program: Mapping[str, Any] | None = None,
                        folder: str | Path = "Assets/Gameplay/Behaviors"):
        return self.behavior_graphs.create("tc.behavior", name, program=program, folder=folder)

    def create_gameplay_graph(self, name: str, *, program: Mapping[str, Any] | None = None,
                              folder: str | Path = "Assets/Gameplay/Graphs"):
        return self.behavior_graphs.create("tc.gameplay_graph", name, program=program, folder=folder)

    def validate_behavior_graph(self, asset_id: str) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.behavior_graphs.validate(asset_id)]

    def cook_behavior_graph(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.behavior_graphs.cook(asset_id, platform=platform, quality=quality)

    def execute_behavior_graph(self, asset_id: str, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return self.behavior_graphs.execute(asset_id, context)

    def create_image_project(self, name: str, *, width: int = 1024, height: int = 1024,
                             layers: Sequence[Mapping[str, Any]] = (), folder: str | Path = "Assets/Images"):
        """Create a layered image project with an editable canvas. Width and height are in pixels."""
        return self.image_projects.create(name, width=width, height=height, layers=layers, folder=folder)

    def validate_image_project(self, asset_id: str) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.image_projects.validate(asset_id)]

    def flatten_image_project(self, asset_id: str) -> bytes:
        return self.image_projects.flatten(asset_id)

    def cook_image_project(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.image_projects.cook(asset_id, platform=platform, quality=quality)

    def validate_gameplay_class(self, asset_id: str) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.gameplay_classes.validate(asset_id)]

    def compile_gameplay_class(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.gameplay_classes.compile(asset_id, platform=platform, quality=quality)

    def debug_gameplay_class(self, asset_id: str, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return self.gameplay_classes.debug_event(asset_id, context)

    def evaluate_gameplay_boolean_gate(self, asset_id: str, cases: Sequence[Mapping[str, Any]], *, output_path: str) -> dict[str, Any]:
        """Run a native gameplay graph against isolated Boolean input cases.

        output_path identifies an actual field under the graph receipt's outputs.
        The native graph layout differs from Unreal function graphs; neither a
        simulated truth table nor an asset inspection substitutes for execution.
        """
        return _evaluate_gameplay_boolean_gate(
            self, asset_id, cases, output_path=output_path,
        )

    def set_gameplay_boolean_expression(self, asset_id: str, expression: str, *, node_id: str = "boolean_gate",
                                        variables: Sequence[Mapping[str, Any]] = (), preserve_existing: bool = False) -> dict[str, Any]:
        """Author/update one native event-graph Boolean output; preserve other nodes.

        Native event graphs expose a result pin, rather than Unreal's named
        function interface. The same bounded semantics and exhaustive cases
        serve both compilers. Editor undo is supplied by the existing API journal.
        """
        return _set_gameplay_boolean_expression(
            self, asset_id, expression, node_id=node_id, variables=variables,
            preserve_existing=preserve_existing,
        )

    def begin_gameplay_class_debug_session(
        self, asset_id: str, *, instance_id: str = "EditorPreview",
        session_id: str = "", context: Mapping[str, Any] | None = None,
        breakpoints: Sequence[str] = (), watches: Sequence[str] = (),
        execution_mode: str = "editor_simulation", selected_entity_id: str = "",
    ) -> dict[str, Any]:
        identifier = str(session_id or f"{asset_id}:{instance_id}")
        seeded_context = self.gameplay_classes.debug_context(asset_id, context)
        attach_context: Any = seeded_context
        if isinstance(context, MutableMapping):
            context["authority"] = seeded_context.authority
            context["input_actions"] = dict(seeded_context.input_actions)
            context["actors"] = dict(seeded_context.actors)
            context["events"] = list(seeded_context.events)
            context["metadata"] = dict(seeded_context.metadata)
            attach_context = context
        session = self.gameplay_debug_sessions.attach(
            identifier, instance_id, self.gameplay_classes.debug_manifest(asset_id),
            attach_context, execution_mode=execution_mode, selected_entity_id=selected_entity_id,
        )
        if selected_entity_id:
            session.select_entity(selected_entity_id)
        session.set_breakpoints(breakpoints); session.set_watches(watches)
        return session.start().to_dict()

    def gameplay_class_debug_command(self, session_id: str, command: str, **options: Any) -> dict[str, Any]:
        session = self.gameplay_debug_sessions.session(session_id); action = str(command).casefold().replace(" ", "_")
        if action in {"continue", "resume"}: snapshot = session.continue_execution()
        elif action == "step": snapshot = session.step()
        elif action == "pause": snapshot = session.pause()
        elif action == "restart": snapshot = session.restart()
        elif action == "stop": snapshot = session.stop(keep_changes=bool(options.get("keep_changes", False)))
        elif action == "breakpoints": snapshot = session.set_breakpoints(options.get("node_ids") or ())
        elif action == "watches": snapshot = session.set_watches(options.get("paths") or ())
        elif action in {"select_entity", "entity"}: snapshot = session.select_entity(str(options.get("entity_id") or ""))
        elif action in {"input", "inject_input"}: snapshot = session.inject_input(
            str(options.get("action_name") or options.get("key_name") or ""), options.get("value", 1.0),
        )
        elif action == "hot_swap":
            asset_id = str(options.get("asset_id") or session.program_id.removeprefix("gameplay_class_"))
            try: snapshot = session.hot_swap(self.gameplay_classes.debug_manifest(asset_id))
            except Exception as exc: snapshot = session.reject_hot_swap(str(exc))
        elif action in {"snapshot", "status"}: snapshot = session.snapshot()
        else: raise ValueError(f"Unknown gameplay debug command: {command}")
        return snapshot.to_dict()

    def list_gameplay_class_debug_sessions(self) -> tuple[dict[str, Any], ...]:
        return self.gameplay_debug_sessions.list_sessions()

    def end_gameplay_class_debug_session(self, session_id: str, *, keep_changes: bool = False) -> dict[str, Any]:
        return self.gameplay_debug_sessions.detach(session_id, keep_changes=keep_changes).to_dict()

    def temporal_debug_capture(self) -> dict[str, Any]:
        """Capture the shared bounded runtime timeline across participating subsystems."""
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
            default_temporal_debug_recorder,
        )

        return default_temporal_debug_recorder().capture()

    def temporal_debug_query(
        self, *, start_frame: int = 0, end_frame: int | None = None,
        subsystems: Sequence[str] = (), entity_id: str = "",
        correlation_id: str = "", limit: int = 1000, timeline_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Query a frame range without pausing the editor or runtime producers."""
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
            default_temporal_debug_recorder,
        )

        return default_temporal_debug_recorder().query(
            start_frame=start_frame, end_frame=end_frame, subsystems=subsystems,
            entity_id=entity_id, correlation_id=correlation_id, limit=limit, timeline_id=timeline_id,
        )

    def temporal_debug_rewind(self, frame: int, *, timeline_id: str | None = None) -> dict[str, Any]:
        """Inspect one run. Select a timeline from temporal_debug_capture when multiple runs exist."""
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
            default_temporal_debug_recorder,
        )

        return default_temporal_debug_recorder().rewind(frame, timeline_id=timeline_id)

    def temporal_debug_why(self, field_path: str, *, frame: int | None = None, timeline_id: str | None = None) -> dict[str, Any]:
        """Explain the most recent recorded change to an exact runtime field."""
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
            default_temporal_debug_recorder,
        )

        return default_temporal_debug_recorder().why(field_path, frame=frame, timeline_id=timeline_id)

    def temporal_debug_frame(self, frame: int, *, timeline_id: str | None = None) -> dict[str, Any]:
        """Summarize correlated subsystem and thread work for one runtime frame."""
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
            default_temporal_debug_recorder,
        )

        return default_temporal_debug_recorder().frame_summary(frame, timeline_id=timeline_id)

    def inspect_network_replication(
        self, *, entity_id: str = "", correlation_id: str = "", limit: int = 1000, timeline_id: str | None = None,
    ) -> dict[str, Any]:
        """Inspect recorded replication, ownership, travel, reconnect, and rollback events."""
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
            default_temporal_debug_recorder,
        )

        return default_temporal_debug_recorder().network_replication_inspector(
            entity_id=entity_id, correlation_id=correlation_id, limit=limit, timeline_id=timeline_id,
        )

    def temporal_debug_memory(self, *, correlation_id: str = "", timeline_id: str | None = None) -> dict[str, Any]:
        """Summarize recorded allocation and free events for one runtime correlation."""
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
            default_temporal_debug_recorder,
        )

        return default_temporal_debug_recorder().memory_summary(correlation_id=correlation_id, timeline_id=timeline_id)

    def export_temporal_debug_capture(self, path: str | Path | None = None) -> dict[str, Any]:
        """Export the shared temporal timeline as a portable JSON capture."""
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
            default_temporal_debug_recorder,
        )

        target = Path(path).expanduser() if path else (
            self.project_root / ".tech_connector" / "debug" / "temporal_capture.json"
        )
        return default_temporal_debug_recorder().export(target)

    def clear_temporal_debug_capture(self) -> dict[str, Any]:
        """Clear the bounded temporal timeline without changing project assets."""
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
            default_temporal_debug_recorder,
        )

        recorder = default_temporal_debug_recorder()
        before = recorder.capture()
        recorder.clear()
        return {"cleared": True, "removed_event_count": before["event_count"], "removed_checkpoint_count": before["checkpoint_count"]}

    def begin_native_play_session(
        self, asset_id: str, *, instance_id: str = "NativePreview", session_id: str = "",
        context: Mapping[str, Any] | None = None, selected_entity_id: str = "",
    ) -> dict[str, Any]:
        """Start an isolated native play/debug session for a gameplay class."""
        return self.begin_gameplay_class_debug_session(
            asset_id, instance_id=instance_id, session_id=session_id, context=context,
            execution_mode="native_play", selected_entity_id=selected_entity_id,
        )

    def native_play_status(self, session_id: str = "") -> dict[str, Any] | tuple[dict[str, Any], ...]:
        """Inspect one native play session, or list every active session."""
        if not session_id:
            return self.list_gameplay_class_debug_sessions()
        return self.gameplay_class_debug_command(session_id, "status")

    def inject_native_play_input(self, session_id: str, action_name: str, value: Any = 1.0) -> dict[str, Any]:
        """Inject a public input action into a native play session."""
        return self.gameplay_class_debug_command(
            session_id, "inject_input", action_name=action_name, value=value,
        )

    def inspect_native_play_character(self, session_id: str, *, entity_id: str = "") -> dict[str, Any]:
        """Read live character state from a native play session without changing assets."""
        if entity_id:
            self.gameplay_class_debug_command(session_id, "select_entity", entity_id=entity_id)
        return self.gameplay_class_debug_command(session_id, "status")

    def validate_native_play_session(
        self, session_id: str, *, required_status: str = "", required_outputs: Sequence[str] = (),
        required_events: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Validate observed play evidence; authored asset existence is not accepted as proof."""
        return _validate_native_play_session(
            self, session_id, required_status=required_status, required_outputs=required_outputs,
            required_events=required_events,
        )

    def inspect_native_authority_flow(
        self, asset_id: str, *, required_variables: Sequence[str] = (),
        required_server_functions: Sequence[str] = (), required_onrep_functions: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Inspect replicated properties, server functions, authority graph nodes, and compile state."""
        return _inspect_native_authority_flow(
            self, asset_id, required_variables=required_variables,
            required_server_functions=required_server_functions,
            required_onrep_functions=required_onrep_functions,
        )

    def validate_native_multiplayer_play(
        self, asset_id: str, *, client_count: int = 2,
        expected: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run isolated server/client native-play instances and validate observed peer evidence."""
        return _validate_native_multiplayer_play(
            self, asset_id, client_count=client_count, expected=expected,
        )

    def validate_native_character_montages(
        self, asset_id: str, montage_asset_ids: Sequence[str], *,
        expected_animation_controller_id: str = "",
    ) -> dict[str, Any]:
        """Evaluate montage segments as live timeline observations; existence alone is insufficient."""
        return _validate_native_character_montages(
            self, asset_id, montage_asset_ids,
            expected_animation_controller_id=expected_animation_controller_id,
        )

    def end_native_play_session(self, session_id: str) -> dict[str, Any]:
        """Stop and detach an isolated native play session without keeping preview changes."""
        return self.end_gameplay_class_debug_session(session_id, keep_changes=False)

    def validate_gameplay_foundation_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.gameplay.validate(asset_id)]

    def resolve_data_schema(self, asset_id: str) -> dict[str, Any]:
        return self.gameplay.resolve_schema(asset_id)

    def cook_gameplay_foundation_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.gameplay.cook(asset_id, platform=platform, quality=quality)

    def convert_unreal_data_assets(self, exported_data: Mapping[str, Any], *, folder: str | Path = "Assets/Data/Converted/Unreal") -> dict[str, Any]:
        return self.gameplay.convert_unreal(exported_data, folder=folder)

    def convert_unity_scriptable_objects(self, exported_data: Mapping[str, Any], *, folder: str | Path = "Assets/Data/Converted/Unity") -> dict[str, Any]:
        return self.gameplay.convert_unity(exported_data, folder=folder)

    def effect_module_library(self) -> dict[str, dict[str, Any]]:
        return self.effects.module_library()

    def create_effect_system(
        self, name: str, *, preset: str = "sparks", quality: str = "high", seed: int = 1,
        folder: str | Path = "Assets/Effects",
    ):
        """Create a saved, editable particle effect from a preset and return its asset_id.

        Edit the resulting effect's properties and user parameters separately.
        A preset creates the system only. It does not place or trigger it in a level.
        """
        return self.effects.create(name, preset=preset, quality=quality, seed=seed, folder=folder)

    def apply_effect_preset(self, asset_id: str, preset: str, *, preserve_parameters: bool = True) -> dict[str, Any]:
        return self.effects.apply_preset(asset_id, preset, preserve_parameters=preserve_parameters)

    def effect_properties(self, asset_id: str) -> dict[str, Any]:
        return self.effects.properties(asset_id)

    def preview_ai_effect(
        self, asset_id: str, prompt: str, *, platform: str = "desktop",
        quality: str = "high", seed: int = 1,
    ) -> dict[str, Any]:
        """Preview a prompt-authored native emitter graph without changing the asset."""
        from .effect_edit_service import preview

        return preview(self.effects, asset_id, prompt, platform, quality, seed)

    def apply_ai_effect(self, asset_id: str, proposal: Mapping[str, Any]) -> dict[str, Any]:
        """Apply an approved AI FX preview with stale-edit protection and rollback."""
        return apply_fx_proposal(self.effects, asset_id, proposal)

    def undo_ai_effect(self, asset_id: str, receipt: Mapping[str, Any]) -> dict[str, Any]:
        """Undo one AI FX apply unless the asset has newer edits."""
        return undo_fx_proposal(self.effects, asset_id, receipt)

    def create_ai_effect(
        self, name: str, prompt: str, *, platform: str = "desktop", quality: str = "high",
        seed: int = 1, folder: str | Path = "Assets/Effects",
    ) -> dict[str, Any]:
        """Create, preview, validate, and apply a prompt-authored Effect System."""
        from .effect_creation_service import create_effect

        return create_effect(self, name, prompt, platform, quality, seed, folder)

    def preview_ai_effect_media(
        self, asset_id: str, prompt: str, *, seed: int = 1, resolution: int = 256,
        frame_count: int = 16,
    ) -> dict[str, Any]:
        """Preview production media generation without writing source files or assets."""
        from .effect_media_publication import preview

        return preview(self.effects, asset_id, prompt, seed, resolution, frame_count)

    def generate_ai_effect_media(
        self, asset_id: str, proposal: Mapping[str, Any], *,
        folder: str | Path = "Assets/Effects/Generated",
    ) -> dict[str, Any]:
        """Generate, import, validate, and wire native FX media assets."""
        return generate_and_wire_fx_media(
            self.project_root, self.database, self.effects, asset_id, proposal, folder=folder,
        )

    def undo_ai_effect_media(self, asset_id: str, receipt: Mapping[str, Any]) -> dict[str, Any]:
        return undo_fx_media_wiring(self.effects, asset_id, receipt)

    def set_effect_properties(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        return self.effects.update(asset_id, values, replace=replace)

    def effect_emitters(self, asset_id: str) -> tuple[dict[str, Any], ...]:
        """List editable emitters, module stacks, and renderers in a native Effect System."""
        return tuple(deepcopy(dict(row)) for row in self.effects.properties(asset_id).get("emitters") or ())

    def add_effect_emitter(
        self, asset_id: str, name: str, *, emitter_id: str = "", simulation_target: str = "auto",
        capacity: int = 1024, spawn_rate: float = 10.0,
    ) -> dict[str, Any]:
        """Add a usable emitter with an Initialize module and Sprite renderer."""
        values = self.effects.properties(asset_id); emitters = [deepcopy(dict(row)) for row in values.get("emitters") or ()]
        stable_id = str(emitter_id or name).strip().replace(" ", "_")
        if not stable_id or any(str(row.get("id") or "") == stable_id for row in emitters):
            raise ValueError(f"Effect emitter already exists or has no ID: {name}")
        emitter = {
            "id": stable_id, "name": str(name), "enabled": True,
            "simulation_target": str(simulation_target), "capacity": int(capacity),
            "spawn_rate": float(spawn_rate), "lifetime": 1.0,
            "modules": [{"id": f"{stable_id}_initialize", "type": "initialize", "phase": "particle_spawn", "enabled": True, "parameters": {}}],
            "renderers": [{"id": f"{stable_id}_sprite", "type": "sprite", "blend_mode": "additive"}],
        }
        emitters.append(emitter); values["emitters"] = emitters; self.effects.update(asset_id, values, replace=True)
        return deepcopy(emitter)

    def delete_effect_emitter(self, asset_id: str, emitter_id: str) -> bool:
        """Delete one Effect System emitter and bindings that reference it."""
        values = self.effects.properties(asset_id); emitters = [deepcopy(dict(row)) for row in values.get("emitters") or ()]
        remaining = [row for row in emitters if str(row.get("id") or "") != str(emitter_id)]
        if len(remaining) == len(emitters): return False
        values["emitters"] = remaining
        values["event_bindings"] = [
            deepcopy(dict(row)) for row in values.get("event_bindings") or ()
            if str(emitter_id) not in {str(dict(row).get("source_emitter") or ""), str(dict(row).get("target_emitter") or "")}
        ]
        self.effects.update(asset_id, values, replace=True); return True

    def set_effect_emitter_property(
        self, asset_id: str, emitter_id: str, property_name: str, value: Any,
    ) -> dict[str, Any]:
        """Set one emitter property with dotted-path disambiguation when needed."""
        values, emitters, emitter = self._editable_effect_emitter(asset_id, emitter_id)
        name = str(property_name)
        if "." in name or name in emitter: _set_unambiguous_property(emitter, name, value)
        else: emitter[name] = deepcopy(value)
        values["emitters"] = emitters; self.effects.update(asset_id, values, replace=True)
        return deepcopy(emitter)

    def effect_module_inputs(self, asset_id: str, emitter_id: str, module_id: str) -> dict[str, Any]:
        """Inspect parameters on one Effect System module instance."""
        _values, _emitters, emitter = self._editable_effect_emitter(asset_id, emitter_id)
        module = next((row for row in emitter.get("modules") or () if str(row.get("id") or row.get("type") or "") == str(module_id)), None)
        if module is None: raise KeyError(f"Unknown effect module: {module_id}")
        return deepcopy(dict(module.get("parameters") or {}))

    def set_effect_module_input(
        self, asset_id: str, emitter_id: str, module_id: str, input_name: str, value: Any,
    ) -> dict[str, Any]:
        """Set one module parameter and read back the full input set."""
        values, emitters, emitter = self._editable_effect_emitter(asset_id, emitter_id)
        module = next((row for row in emitter.get("modules") or () if str(row.get("id") or row.get("type") or "") == str(module_id)), None)
        if module is None: raise KeyError(f"Unknown effect module: {module_id}")
        parameters = deepcopy(dict(module.get("parameters") or {})); parameters[str(input_name)] = deepcopy(value)
        module["parameters"] = parameters; values["emitters"] = emitters; self.effects.update(asset_id, values, replace=True)
        return deepcopy(parameters)

    def set_effect_renderer_property(
        self, asset_id: str, emitter_id: str, renderer_id: str, property_name: str, value: Any,
    ) -> dict[str, Any]:
        """Set one Effect System renderer property."""
        values, emitters, emitter = self._editable_effect_emitter(asset_id, emitter_id)
        renderer = next((row for row in emitter.get("renderers") or () if str(row.get("id") or "") == str(renderer_id)), None)
        if renderer is None: raise KeyError(f"Unknown effect renderer: {renderer_id}")
        renderer[str(property_name)] = deepcopy(value); values["emitters"] = emitters
        self.effects.update(asset_id, values, replace=True); return deepcopy(renderer)

    def set_effect_user_parameter(self, asset_id: str, parameter_name: str, value: Any) -> dict[str, Any]:
        """Set one exposed Effect System user parameter."""
        values = self.effects.properties(asset_id); parameters = deepcopy(dict(values.get("parameters") or {}))
        parameters[str(parameter_name)] = deepcopy(value); values["parameters"] = parameters
        self.effects.update(asset_id, values, replace=True)
        return {"parameter_name": str(parameter_name), "value": deepcopy(value), "parameters": parameters}

    def _editable_effect_emitter(
        self, asset_id: str, emitter_id: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
        values = self.effects.properties(asset_id); emitters = [deepcopy(dict(row)) for row in values.get("emitters") or ()]
        emitter = next((row for row in emitters if str(row.get("id") or "") == str(emitter_id)), None)
        if emitter is None: raise KeyError(f"Unknown effect emitter: {emitter_id}")
        return values, emitters, emitter

    def validate_effect_system(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.effects.validate(asset_id, platform=platform, quality=quality)]

    def estimate_effect_cost(self, asset_id: str, *, quality: str = "high") -> dict[str, Any]:
        return self.effects.estimate(asset_id, quality=quality).to_dict()

    def inspect_effect_execution(
        self, asset_id: str, *, backend_order: tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """Show the intended solver, available providers and fallback reasons without playing the effect."""
        from tech_connector.game_engine.assets.effect_asset_service import effect_world_from_properties
        from tech_connector.game_engine.runtime.tc_fx_workflow_service import audit_fx_world
        from tech_connector.game_engine.runtime.tc_simulation_ir_service import simulation_backend_statuses

        world = effect_world_from_properties(self.effects.properties(asset_id))
        report = audit_fx_world(world, backend_order=backend_order).to_dict()
        report["providers"] = simulation_backend_statuses()
        return report

    def effect_debugger_capabilities(self) -> dict[str, Any]:
        """Describe native FX tracing, inspection, profiling, and breakpoints."""
        from tech_connector.game_engine.runtime.tc_fx_debugger_service import (
            fx_debugger_capabilities,
        )

        return fx_debugger_capabilities()

    def debug_effect_system(
        self,
        asset_id: str,
        *,
        frame_count: int = 60,
        frame_rate: float = 60.0,
        breakpoints: Iterable[Mapping[str, Any]] = (),
        particle_limit: int = 256,
        capture_every: int = 1,
        backend_order: tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """Trace an authored effect through the same runtime used by Garden."""
        from tech_connector.game_engine.runtime.tc_fx_debugger_service import (
            run_fx_debug_session,
        )

        return run_fx_debug_session(
            self.effects.properties(asset_id),
            frame_count=frame_count,
            frame_rate=frame_rate,
            breakpoints=breakpoints,
            particle_limit=particle_limit,
            capture_every=capture_every,
            backend_order=backend_order,
        )

    def inspect_effect_particles(
        self,
        debug_session: Mapping[str, Any],
        *,
        frame: int = -1,
        emitter_id: str = "",
        attributes: Sequence[str] = (),
        limit: int = 256,
    ) -> dict[str, Any]:
        """Filter the bounded particle table captured by the FX debugger."""
        from tech_connector.game_engine.runtime.tc_fx_debugger_service import (
            inspect_fx_particles,
        )

        return inspect_fx_particles(
            debug_session,
            frame=frame,
            emitter_id=emitter_id,
            attributes=attributes,
            limit=limit,
        )

    def cook_effect_system(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.effects.cook(asset_id, platform=platform, quality=quality)

    def convert_unreal_effects(
        self, exported_data: Mapping[str, Any], *, folder: str | Path = "Assets/Effects/Converted/Unreal",
    ) -> dict[str, Any]:
        return self.effects.convert_unreal(exported_data, folder=folder).to_dict()

    def convert_unity_effects(
        self, exported_data: Mapping[str, Any], *, folder: str | Path = "Assets/Effects/Converted/Unity",
    ) -> dict[str, Any]:
        return self.effects.convert_unity(exported_data, folder=folder).to_dict()

    def create_blend_space(
        self, name: str, *, skeleton_id: str = "", dimensions: int = 2,
        axes: Sequence[Mapping[str, Any]] = (), samples: Sequence[Mapping[str, Any]] = (),
        folder: str | Path = "Assets/Animation/BlendSpaces",
    ):
        """Create a one- or two-dimensional editable Blend Space."""
        return self.animation.create_blend_space(
            name, skeleton_id=skeleton_id, dimensions=dimensions,
            axes=axes, samples=samples, folder=folder,
        )

    def create_animation_mask(
        self, name: str, *, skeleton_id: str = "", weights: Mapping[str, float] | None = None,
        folder: str | Path = "Assets/Animation/Masks",
    ):
        return self.animation.create_mask(name, skeleton_id=skeleton_id, weights=weights, folder=folder)

    def create_animation_controller(
        self, name: str, *, skeleton_id: str = "", properties: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Animation/Controllers",
    ):
        """Create a layered controller with state machines and a final pose graph."""
        return self.animation.create_controller(name, skeleton_id=skeleton_id, properties=properties, folder=folder)

    def animation_properties(self, asset_id: str) -> dict[str, Any]:
        return self.animation.properties(asset_id)

    def set_animation_properties(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        return self.animation.update(asset_id, values, replace=replace)

    def get_animation_state_machine(self, asset_id: str, *, layer_id: str = "base") -> dict[str, Any]:
        """Inspect one native Animation Controller state machine."""
        return self.animation.state_machine(asset_id, layer_id=layer_id)

    def add_animation_state_machine(self, asset_id: str, name: str, *, layer_id: str = "") -> dict[str, Any]:
        """Add a layered state machine to a native Animation Controller."""
        return self.animation.add_state_machine(asset_id, name, layer_id=layer_id)

    def add_animation_state(
        self, asset_id: str, state_name: str, *, layer_id: str = "base", state_id: str = "",
        motion_asset_id: str = "", speed: float = 1.0, loop: bool = True,
    ) -> dict[str, Any]:
        """Add a state, optionally assigning its clip or Blend Space."""
        return self.animation.add_state(
            asset_id, state_name, layer_id=layer_id, state_id=state_id,
            motion_asset_id=motion_asset_id, speed=speed, loop=loop,
        )

    def rename_animation_state(self, asset_id: str, state_id: str, new_name: str, *, layer_id: str = "base") -> dict[str, Any]:
        """Rename a controller state without breaking transition references."""
        return self.animation.rename_state(asset_id, state_id, new_name, layer_id=layer_id)

    def delete_animation_state(self, asset_id: str, state_id: str, *, layer_id: str = "base") -> dict[str, Any]:
        """Delete a non-entry state and its attached transitions."""
        return self.animation.delete_state(asset_id, state_id, layer_id=layer_id)

    def add_animation_transition(
        self, asset_id: str, from_state: str, to_state: str, *, layer_id: str = "base",
        transition_id: str = "", conditions: Sequence[Mapping[str, Any]] = (), duration: float = 0.2,
        exit_time: float | None = None,
    ) -> dict[str, Any]:
        """Connect two controller states with validated conditions and timing."""
        return self.animation.add_transition(
            asset_id, from_state, to_state, layer_id=layer_id, transition_id=transition_id,
            conditions=conditions, duration=duration, exit_time=exit_time,
        )

    def set_animation_transition(
        self, asset_id: str, transition_id: str, values: Mapping[str, Any], *, layer_id: str = "base",
    ) -> dict[str, Any]:
        """Update a controller transition's rule and timing."""
        return self.animation.set_transition(asset_id, transition_id, values, layer_id=layer_id)

    def delete_animation_transition(self, asset_id: str, transition_id: str, *, layer_id: str = "base") -> dict[str, Any]:
        """Delete one controller transition by stable ID."""
        return self.animation.delete_transition(asset_id, transition_id, layer_id=layer_id)

    def set_animation_state_motion(
        self, asset_id: str, state_id: str, motion_asset_id: str, *, layer_id: str = "base",
    ) -> dict[str, Any]:
        """Assign an animation clip or Blend Space to a controller state."""
        return self.animation.set_state_motion(asset_id, state_id, motion_asset_id, layer_id=layer_id)

    def add_animation_event(
        self, asset_id: str, event_name: str, *, time_seconds: float | None = None,
        timeline_ratio: float | None = None, payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Add an animation event/notify at an absolute time or normalized timeline ratio."""
        return self.animation.add_event(
            asset_id, event_name, time_seconds=time_seconds, timeline_ratio=timeline_ratio, payload=payload,
        )

    def set_animation_slot(
        self, asset_id: str, slot_name: str, animation_asset_id: str,
    ) -> dict[str, Any]:
        """Assign a clip or Blend Space to a named Animation Controller slot."""
        return self.animation.set_slot_animation(asset_id, slot_name, animation_asset_id)

    def find_compatible_animation_assets(self, skeleton_id: str) -> tuple[dict[str, Any], ...]:
        """Find native clips, Blend Spaces, masks, and controllers owned by a Skeleton."""
        return self.animation.compatible_assets(skeleton_id)

    def resolve_animation_target(self, target_hint: str = "") -> dict[str, Any]:
        """Resolve one native mesh, Skeleton, and Animation Controller target from project assets."""
        return _resolve_animation_target(self, target_hint)

    def inspect_imported_animation_pipeline(
        self, imported_asset_ids: Sequence[str], *, target_skeleton_id: str = "",
        target_skeletal_mesh_id: str = "",
    ) -> dict[str, Any]:
        """Inspect imported animation timing, root motion, ownership, and target compatibility."""
        return _inspect_imported_animation_pipeline(
            self, imported_asset_ids, target_skeleton_id=target_skeleton_id,
            target_skeletal_mesh_id=target_skeletal_mesh_id,
        )

    def retarget_imported_animations_if_needed(
        self, compatibility_report: Mapping[str, Any], *, target_skeleton_id: str = "",
        output_folder: str | Path = "Assets/Animation/Retargeted", retargeter_asset_id: str = "",
    ) -> dict[str, Any]:
        """Preserve compatible clips and create target-owned copies only for mismatches."""
        return _retarget_imported_animations_if_needed(
            self, compatibility_report, target_skeleton_id=target_skeleton_id,
            output_folder=output_folder, retargeter_asset_id=retargeter_asset_id,
        )

    def report_animation_pipeline_assets(
        self, imported_asset_ids: Sequence[str], animation_asset_ids: Sequence[str], *,
        target_skeleton_id: str = "", target_animation_controller_id: str = "",
    ) -> dict[str, Any]:
        """Report final animation-pipeline existence, revisions, ownership, and controller evidence."""
        return _report_animation_pipeline_assets(
            self, imported_asset_ids, animation_asset_ids, target_skeleton_id=target_skeleton_id,
            target_animation_controller_id=target_animation_controller_id,
        )

    def validate_animation_asset(self, asset_id: str) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.animation.validate(asset_id)]

    def evaluate_blend_space(self, asset_id: str, x: float, y: float = 0.0) -> dict[str, float]:
        return self.animation.evaluate_blend_space(asset_id, x, y)

    def evaluate_animation_controller(
        self, asset_id: str, *, parameter_values: Mapping[str, Any] | None = None,
        layer_id: str = "", current_state: str = "", normalized_time: float = 0.0,
    ) -> dict[str, Any]:
        """Preview one deterministic controller step using unspecialized runtime inputs."""
        return self.animation.evaluate_controller(
            asset_id, parameter_values=parameter_values, layer_id=layer_id,
            current_state=current_state, normalized_time=normalized_time,
        )

    def cook_animation_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        return self.animation.cook(asset_id, platform=platform, quality=quality)

    def engine_conversion_coverage(self, provider: str) -> dict[str, Any]:
        """List every TC asset type and its current exported-JSON adapter status."""
        from .engine_asset_conversion_service import EngineAssetConversionService
        return EngineAssetConversionService(self.project_root, self.database, self.registry).coverage(provider)

    def convert_engine_asset_batch(self, exported_data: Mapping[str, Any], *, folder: str | Path = "Assets/Converted") -> dict[str, Any]:
        """Convert supported sections with official services; archive every source section."""
        from .engine_asset_conversion_service import EngineAssetConversionService
        return EngineAssetConversionService(self.project_root, self.database, self.registry).convert(exported_data, folder=folder)

    def convert_unreal_animation(
        self, exported_data: Mapping[str, Any], *, folder: str | Path = "Assets/Animation/Converted/Unreal",
    ) -> dict[str, Any]:
        """Convert Unreal Editor-exported animation reflection data; raw .uasset parsing is intentionally unsupported."""
        return self.animation.convert_unreal(exported_data, folder=folder).to_dict()

    def convert_unity_animation(
        self, exported_data: Mapping[str, Any], *, folder: str | Path = "Assets/Animation/Converted/Unity",
    ) -> dict[str, Any]:
        """Convert Unity Editor-exported AnimatorController/BlendTree data."""
        return self.animation.convert_unity(exported_data, folder=folder).to_dict()

    def convert_animation_export_file(
        self, source_path: str | Path, *, provider: str,
        folder: str | Path = "Assets/Animation/Converted",
    ) -> dict[str, Any]:
        """Import a Tech Connector Unreal or Unity editor export as native animation assets."""
        return self.animation.convert_file(source_path, provider=provider, folder=folder).to_dict()

    def convert_live_unity_animation(
        self, controller_asset_path: str, *, port: int | None = None,
        folder: str | Path = "Assets/Animation/Converted/Unity",
    ) -> dict[str, Any]:
        """Export from a running Unity Editor and immediately create native Tech Connector assets."""
        from tech_connector.bridges.unity.unity_bridge import UnityBridge

        ok, payload = UnityBridge().export_animation_controller(controller_asset_path, port=port)
        if not ok or not isinstance(payload, Mapping):
            raise RuntimeError(str(payload))
        return self.animation.convert_unity(payload, folder=folder).to_dict()

    def convert_live_unreal_animation(
        self, asset_paths: Sequence[str], *,
        folder: str | Path = "Assets/Animation/Converted/Unreal",
    ) -> dict[str, Any]:
        """Reflect from a running Unreal Editor and immediately create native Tech Connector assets."""
        from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge

        response = UnrealBridge().export_animation_assets(tuple(str(value) for value in asset_paths))
        payload = response.get("data")
        if not response.get("ok") or not isinstance(payload, Mapping):
            raise RuntimeError(str(response.get("error") or "Unreal animation export failed."))
        return self.animation.convert_unreal(payload, folder=folder).to_dict()

    def export_animation_interchange(self, asset_ids: Iterable[str]) -> dict[str, Any]:
        return self.animation.export_interchange(asset_ids)

    def import_animation_interchange(
        self, payload: Mapping[str, Any], *, folder: str | Path = "Assets/Animation/Converted",
    ) -> dict[str, Any]:
        return self.animation.import_interchange(payload, folder=folder).to_dict()

    def validate_locomotion_controller(self, asset_id: str) -> list[dict[str, Any]]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.animation_controller":
            raise ValueError(f"Asset is not an Animation/Locomotion Controller: {asset_id}")
        return [item.to_dict() for item in validate_locomotion_controller(self.properties(asset_id))]

    def cook_locomotion_controller(
        self, asset_id: str, *, platform: str = "desktop", quality: str = "high",
    ) -> DerivedArtifact:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.animation_controller":
            raise ValueError(f"Asset is not an Animation/Locomotion Controller: {asset_id}")
        return self.database.store_derived(
            asset_id, f"locomotion_runtime:{platform}:{quality}",
            compile_locomotion_payload(self.properties(asset_id), platform=platform, quality=quality),
            metadata={"platform": platform, "quality": quality}, extension=".tclocomotion",
        )

    def create_starter_character(
        self,
        name: str = "TC_Starter_Mannequin",
        *,
        visual_style: str = "stylized_pbr",
        dimensionality: str = "3d",
        folder: str | Path = "Assets/Characters/Starter",
    ) -> dict[str, Any]:
        """Generate the editable TC biped skeleton, mesh, and skin-binding package."""

        return StarterCharacterService(self.project_root, self.database, self.registry).create(
            name, visual_style=visual_style, dimensionality=dimensionality, folder=folder,
        ).to_dict()

    def import_asset(self, source_path: str | Path, *, folder: str | Path = "Assets", type_id: str = "", importer_settings: Mapping[str, Any] | None = None):
        return self.assets.import_asset(source_path, folder=folder, type_id=type_id, importer_settings=dict(importer_settings or {}))

    def reimport_asset(self, asset_id: str):
        """Refresh an imported asset from its recorded source without changing its identity."""
        return self.assets.reimport_asset(asset_id)

    def create_ui_document(
        self, name: str, *, folder: str | Path = "Assets/UI", values: Mapping[str, Any] | None = None,
    ):
        """Create a validated UI document with a responsive widget hierarchy."""
        return self.ui_documents.create(name, folder=folder, values=values)

    def update_ui_document(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        """Update a UI document transactionally; reject invalid hierarchy or references."""
        return self.ui_documents.update(asset_id, values, replace=replace)

    def validate_ui_document(self, asset_id: str) -> dict[str, Any]:
        """Return authored UI errors and desktop/mobile accessibility warnings."""
        issues = self.ui_documents.validate(asset_id)
        return {"valid": not any(item.severity == "error" for item in issues),
                "issues": [vars(item) for item in issues]}

    def preview_ui_document(self, asset_id: str, *, viewport: tuple[int, int] | None = None) -> dict[str, Any]:
        """Evaluate stable widget rectangles at a target viewport size."""
        return self.ui_documents.preview(asset_id, viewport=viewport)

    def ui_focus_order(self, asset_id: str, *, viewport: tuple[int, int] | None = None) -> list[dict[str, Any]]:
        """Return visible named buttons in deterministic keyboard/gamepad focus order."""
        return self.ui_documents.focus_order(asset_id, viewport=viewport)

    def execute_ui_document(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Evaluate a UI runtime frame with bindings and pointer/gamepad activation."""
        return self.ui_documents.execute(asset_id, context=context)

    def cook_ui_document(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        """Store a layout preview artifact; this does not qualify runtime UI rendering."""
        return self.ui_documents.cook(asset_id, platform=platform, quality=quality)

    def properties(self, asset_id: str) -> dict[str, Any]:
        """Read back the specified asset's property values by asset ID. Returns a dictionary keyed by property name, without a field filter."""
        record = self.database.asset(asset_id)
        if record is not None and record.asset_type == "tc.ui_document":
            return self.ui_documents.properties(asset_id)
        if record is not None and record.asset_type in AUDIO_ASSET_TYPES:
            return self.audio.properties(asset_id)
        if record is not None and record.asset_type in GAMEPLAY_FOUNDATION_TYPES:
            return self.gameplay.properties(asset_id)
        if record is not None and record.asset_type == "tc.gameplay_class":
            return self.gameplay_classes.properties(asset_id)
        if record is not None and record.asset_type in BEHAVIOR_GRAPH_TYPES:
            return self.behavior_graphs.properties(asset_id)
        if record is not None and record.asset_type == "tc.image_project":
            return self.image_projects.properties(asset_id)
        if record is not None and record.asset_type in WORLD_ASSET_TYPES:
            return self.world.properties(asset_id)
        if record is not None and record.asset_type == "tc.procedural_graph":
            return self.procedural.properties(asset_id)
        _record, payload = self._authored_payload(asset_id)
        return dict(payload.get("properties") or {})

    def inspect_cooked_product(self, asset_id: str, family: str, platform: str, quality: str) -> dict[str, Any]:
        """Check stored variant identity and independently hash the source and cooked file."""
        from .cooked_readback import inspect_product
        return inspect_product(self, asset_id, family, platform, quality)

    def _check_saved_source(self, record) -> None:
        from .asset_database_service import _file_hash
        source = record.source_path
        if (record.status != "ready" or not source.is_file() or source.is_symlink()
                or not source.resolve().is_relative_to(self.project_root)
                or _file_hash(source) != record.content_hash):
            raise ValueError("Saved asset differs from its registered source")

    def _check_saved_links(self, asset_id, required):
        edges = set(self.database.dependency_edges(asset_id))
        for target, kind in required:
            record = self.database.asset(target)
            if ((target, kind) not in edges or not record or record.status != "ready"
                    or not record.source_path.is_file()):
                raise ValueError(f"Missing registered dependency for {kind}")

    def inspect_persisted_properties(self, asset_id: str) -> dict[str, Any]:
        """Read persisted fields and corroborate links or importer settings in the registry."""
        from .asset_metadata_service import asset_metadata_path
        record = self.database.asset(asset_id)
        if record is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        self._check_saved_source(record)
        metadata_key = {"tc.texture": "importer_settings", "tc.audio_clip": "audio_settings"}.get(record.asset_type)
        if metadata_key:
            if asset_metadata_path(record.source_path).is_symlink():
                raise ValueError("Cannot verify redirected importer settings")
            data = read_asset_metadata(record.source_path)
            values = data.get("importer_settings")
            if (data.get("asset_id") != record.asset_id or data.get("type_id") != record.asset_type
                    or Path(data.get("source") or "") != Path(record.source_path.name) or not isinstance(values, dict)
                    or record.metadata.get(metadata_key) != values):
                raise ValueError("Importer settings disagree with the registered asset")
        else:
            _, document = self._authored_payload(asset_id)
            if document.get("type_id") != record.asset_type:
                raise ValueError("Saved document type differs from the registry")
            values = document["properties"]
            if record.asset_type == "tc.skeletal_mesh":
                self._check_saved_links(asset_id, [(values[field], kind) for field, kind in (
                    ("skin_binding_id", "skin_binding"), ("optimization_profile_id", "optimization_profile"))
                    if values.get(field)])
        return {"type_id": record.asset_type, "asset_id": record.asset_id, "properties": values}

    def inspect_authored_asset(self, type_id: str, name: str, folder: str) -> dict[str, Any]:
        """Reopen one authored asset by its reviewed destination, even without a creation receipt."""
        from .asset_operations_service import _safe_asset_name
        descriptor = self.registry.require(type_id)
        safe_name = _safe_asset_name(name)
        extension = descriptor.extensions[0] if descriptor.extensions else ".tcasset"
        path = self.assets._project_destination(folder, safe_name + extension)
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(self.project_root):
            raise ValueError("Missing or redirected authored asset")
        record = self.database.asset_for_path(path)
        if record is None or record.asset_type != type_id:
            raise ValueError("No matching registered asset at the reviewed destination")
        self._check_saved_source(record)
        current, document = self._authored_payload(record.asset_id)
        if (current.source_path.resolve() != path.resolve() or current.asset_type != type_id
                or document.get("type_id") != type_id or document.get("name") != safe_name):
            raise ValueError("Authored identity differs from the reviewed destination")
        links = {"tc.control_rig": {"skeleton_id": "skeleton"},
                 "tc.ik_rig": {"skeleton_id": "skeleton"},
                 "tc.skin_binding": {"skeleton_id": "skeleton"},
                 "tc.skeletal_mesh": {"skeleton_id": "skeleton", "skin_binding_id": "skin_binding"},
                 "tc.cloth": {"source_mesh_id": "source_mesh", "skin_binding_id": "skin_binding",
                              "fabric_material_id": "fabric_material"},
                 "tc.groom": {"physics_asset_id": "physics_asset"},
                 "tc.ik_retargeter": {"source_ik_rig_id": "source_ik_rig", "target_ik_rig_id": "target_ik_rig"},
                 "tc.dcc_reference": {"target_source_asset_id": "source_reference"},
                 "tc.asset_variant_set": {"source_asset_id": "variant_source"},
                 "tc.dcc_publish_package": {"validation_rule_set_asset_id": "validation_rules"},
                 "tc.physics_asset": {"skeleton_id": "skeleton", "skeletal_mesh_id": "skeletal_mesh"},
                 "tc.groom_binding": {"groom_id": "groom", "target_skeletal_mesh_id": "target_skeletal_mesh",
                                      "source_skeletal_mesh_id": "source_skeletal_mesh"}}.get(type_id, {})
        props = document["properties"]
        if type_id == "tc.data" and "pose_schema" in props:
            links = {"skeleton_id": "skeleton"}
        if type_id == "tc.physics_asset":
            joints = self._skeleton_joints(props["skeleton_id"])
            bound = {body.get("bone") for body in props.get("bodies", ())}
            if bound != set(joints) or any(issue.severity == "error"
                                          for issue in validate_physics_asset_properties(props)):
                raise ValueError("Physics bodies do not match the authored skeleton")
        required = [(props[key], kind) for key, kind in links.items() if props.get(key)
                    and not (key == "source_skeletal_mesh_id" and props[key] == props.get("target_skeletal_mesh_id"))]
        if type_id == "tc.asset_variant_set":
            # The registry stores one edge per dependency. An option pointing to
            # the source itself is covered by the source edge above.
            required.extend((row["asset_id"], "variant_option") for row in props["variants"]
                            if row.get("asset_id") and row["asset_id"] != props["source_asset_id"])
            if props["selection"] not in {row["name"] for row in props["variants"]}:
                raise ValueError("Active asset variant is missing")
        if type_id in {"tc.dependency_manifest", "tc.dcc_publish_package"}:
            link = "manifest_root" if type_id == "tc.dependency_manifest" else "publish_root"
            required.extend((root, link) for root in props["root_asset_ids"])
        if required:
            self._check_saved_links(current.asset_id, required)
        from .saved_edit_readback import factory_evidence
        projection = factory_evidence(self, current, props)
        if type_id == "tc.component_archetype":
            # Resolve by stable identity, independently of component order.
            stamina = [row for row in props.get("components", ()) if row.get("id") == "stamina"]
            if len(stamina) == 1 and stamina[0].get("type") == "stamina" and stamina[0].get("enabled"):
                projection["stamina"] = stamina[0]["properties"]
        return {"asset_id": current.asset_id, "type_id": document["type_id"],
                "name": document["name"], "properties": props, **projection}

    def inspect_asset_reflection(self, asset_id: str) -> dict[str, Any]:
        """Inspect typed property metadata and current values for one native asset."""
        record = self.database.asset(asset_id)
        if record is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        # The registry normalizes path case and compound extensions. The
        # authored document retains the original display name.
        asset_name = record.source_path.stem
        if record.source_path.suffix.lower() == ".tcasset":
            _, document = self._authored_payload(asset_id)
            asset_name = document.get("name")
        values = deepcopy(self.properties(asset_id))
        descriptors = [
            {
                "key": item.key,
                "display_name": item.display_name,
                "tooltip": item.tooltip,
                "advanced": bool(item.advanced),
                "default": deepcopy(item.default),
                "value": deepcopy(values.get(item.key, item.default)),
                "authored": item.key in values,
            }
            for item in asset_property_schema(record.asset_type)
        ]
        declared = {item["key"] for item in descriptors}
        for key in sorted(set(values) - declared):
            descriptors.append({
                "key": str(key), "display_name": str(key).replace("_", " ").title(),
                "tooltip": "Authored extension property.", "advanced": True, "default": None,
                "value": deepcopy(values[key]), "authored": True,
            })
        return {
            "asset_id": record.asset_id,
            "type_id": record.asset_type,
            "name": asset_name,
            "source_path": str(record.source_path),
            "revision": int(record.revision),
            "status": record.status,
            "properties": values,
            "property_descriptors": descriptors,
            "property_count": len(descriptors),
        }

    def inspect_data_table(self, asset_id: str) -> dict[str, Any]:
        """Inspect a typed Data Table as deterministic columns and rows."""
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.data_table":
            raise ValueError(f"Asset is not a Data Table: {asset_id}")
        values = self.properties(asset_id)
        rows = [deepcopy(dict(row)) for row in values.get("rows") or ()]
        key_field = str(values.get("key_field") or "id")
        columns = [key_field]
        for row in rows:
            columns.extend(str(key) for key in row if str(key) not in columns)
        return {
            "asset_id": record.asset_id,
            "type_id": record.asset_type,
            "row_schema_id": str(values.get("row_schema_id") or ""),
            "key_field": key_field,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "source_csv": str(values.get("source_csv") or ""),
        }

    def inspect_bone_hierarchy(self, asset_id: str, *, role: str = "target") -> dict[str, Any]:
        """Resolve a rig, retargeter, mesh, or Physics Asset to its typed bone hierarchy."""
        source = self.database.asset(asset_id)
        if source is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        skeleton_id = self._resolve_skeleton_asset_id(asset_id, role=role)
        skeleton = self.database.asset(skeleton_id)
        if skeleton is None or skeleton.asset_type != "tc.skeleton":
            raise ValueError(f"Resolved Skeleton is unavailable: {skeleton_id}")
        values = self.properties(skeleton_id)
        authored = [deepcopy(dict(row)) for row in values.get("bones") or ()]
        names = [str(row.get("name") or row.get("id") or "") for row in authored]
        parent_by_name = {
            name: str(row.get("parent") or row.get("parent_id") or "")
            for name, row in zip(names, authored) if name
        }

        def depth_for(name: str) -> int:
            depth = 0; current = name; visited: set[str] = set()
            while parent_by_name.get(current):
                if current in visited:
                    return -1
                visited.add(current); current = parent_by_name[current]; depth += 1
            return depth

        bones = []
        for name, row in zip(names, authored):
            if not name:
                continue
            bones.append({
                **row, "name": name, "parent": parent_by_name.get(name, ""),
                "depth": depth_for(name),
            })
        return {
            "asset_id": source.asset_id,
            "asset_type": source.asset_type,
            "skeleton_asset_id": skeleton_id,
            "role": str(role).casefold(),
            "roots": [row["name"] for row in bones if not row["parent"]],
            "bones": bones,
            "bone_count": len(bones),
        }

    def list_physics_profiles(self, asset_id: str) -> dict[str, Any]:
        """List named Physics Asset profiles with their profile type and settings."""
        self._require_physics_asset(asset_id)
        grouped = deepcopy(dict(self.properties(asset_id).get("profiles") or {}))
        profiles = [
            {"profile_type": str(profile_type), "profile_name": str(profile_name), **deepcopy(dict(settings or {}))}
            for profile_type, entries in sorted(grouped.items())
            for profile_name, settings in sorted(dict(entries or {}).items())
        ]
        return {
            "asset_id": str(asset_id), "profiles_by_type": grouped,
            "profiles": profiles, "profile_count": len(profiles),
        }

    def inspect_sound_cue(self, asset_id: str) -> dict[str, Any]:
        """Inspect a native Sound Cue graph, routing, parameters, and playback settings."""
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.sound_cue":
            raise ValueError(f"Asset is not a Sound Cue: {asset_id}")
        values = deepcopy(self.properties(asset_id))
        graph = deepcopy(dict(values.get("graph") or {}))
        nodes = [deepcopy(dict(row)) for row in graph.get("nodes") or ()]
        connections = [deepcopy(dict(row)) for row in graph.get("connections") or ()]
        return {
            "asset_id": record.asset_id,
            "graph": {**graph, "nodes": nodes, "connections": connections},
            "nodes": nodes,
            "connections": connections,
            "node_count": len(nodes),
            "connection_count": len(connections),
            "parameters": deepcopy(dict(values.get("parameters") or {})),
            "routing": {
                "mixer_group_id": str(values.get("mixer_group_id") or "master"),
                "submix_sends": deepcopy(list(values.get("submix_sends") or ())),
                "attenuation_asset_id": str(values.get("attenuation_asset_id") or ""),
            },
            "playback": {
                key: deepcopy(values.get(key)) for key in ("volume", "pitch", "priority", "concurrency", "spatialization")
            },
        }

    def inspect_skeletal_bones(self, asset_id: str) -> dict[str, Any]:
        """Inspect the Skeleton bones used by a Skeletal Mesh or Skeleton asset."""
        record = self.database.asset(asset_id)
        if record is None or record.asset_type not in {"tc.skeletal_mesh", "tc.skeleton"}:
            raise ValueError(f"Asset is not a Skeletal Mesh or Skeleton: {asset_id}")
        return self.inspect_bone_hierarchy(asset_id)

    def inspect_skeletal_sockets(self, asset_id: str) -> dict[str, Any]:
        """Inspect named attachment sockets used by a Skeletal Mesh or Skeleton asset."""
        record = self.database.asset(asset_id)
        if record is None or record.asset_type not in {"tc.skeletal_mesh", "tc.skeleton"}:
            raise ValueError(f"Asset is not a Skeletal Mesh or Skeleton: {asset_id}")
        skeleton_id = self._resolve_skeleton_asset_id(asset_id)
        sockets = [deepcopy(dict(row)) for row in self.properties(skeleton_id).get("sockets") or ()]
        return {
            "asset_id": record.asset_id,
            "skeleton_asset_id": skeleton_id,
            "sockets": sockets,
            "socket_count": len(sockets),
        }

    def _resolve_skeleton_asset_id(self, asset_id: str, *, role: str = "target") -> str:
        record = self.database.asset(asset_id)
        if record is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        if record.asset_type == "tc.skeleton":
            return record.asset_id
        values = self.properties(asset_id)
        direct = str(values.get("skeleton_id") or "")
        if direct:
            return direct
        if record.asset_type == "tc.ik_retargeter":
            requested_role = "source" if str(role).casefold() == "source" else "target"
            rig_id = str(values.get(f"{requested_role}_ik_rig_id") or "")
            if rig_id:
                return self._resolve_skeleton_asset_id(rig_id, role=requested_role)
        raise ValueError(f"Asset does not resolve to a Skeleton: {asset_id}")

    def set_properties(self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False) -> dict[str, Any]:
        existing = self.database.asset(asset_id)
        if existing is not None and existing.asset_type == "tc.ui_document":
            return self.ui_documents.update(asset_id, values, replace=replace)
        if existing is not None and existing.asset_type in AUDIO_ASSET_TYPES:
            return self.audio.update(asset_id, values, replace=replace)
        if existing is not None and existing.asset_type in GAMEPLAY_FOUNDATION_TYPES:
            return self.gameplay.update(asset_id, values, replace=replace)
        if existing is not None and existing.asset_type == "tc.gameplay_class":
            return self.gameplay_classes.update(asset_id, values, replace=replace)
        if existing is not None and existing.asset_type in BEHAVIOR_GRAPH_TYPES:
            return self.behavior_graphs.update(asset_id, dict(values.get("program") or values))
        if existing is not None and existing.asset_type == "tc.image_project":
            return self.image_projects.update(asset_id, values)
        if existing is not None and existing.asset_type in WORLD_ASSET_TYPES:
            return self.world.update(asset_id, values, replace=replace)
        if existing is not None and existing.asset_type == "tc.procedural_graph":
            return self.procedural.update(asset_id, values, replace=replace)
        if existing is not None and existing.asset_type in RIG_ASSET_TYPES:
            return self.rig_assets.update(asset_id, values, replace=replace)
        record, payload = self._authored_payload(asset_id)
        if record.asset_type in {"tc.material", "tc.material_instance"}:
            return self.materials.update_properties(asset_id, values, replace=replace)
        properties = {} if replace else dict(payload.get("properties") or {})
        properties.update(dict(values or {}))
        payload["properties"] = properties
        self._write_payload(record.source_path, payload)
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id, metadata=record.metadata)
        return properties

    def inspect_saved_edit(self, asset_id: str, operation: str) -> dict[str, Any]:
        """Measure persisted properties and fingerprint the rest of the document."""
        from .saved_edit_readback import inspect_saved_edit
        return inspect_saved_edit(self, asset_id, operation)

    def inspect_saved_assignment(self, asset_id: str, field: str, key: str = "") -> dict[str, Any]:
        """Read the actual assignment and corroborate the linked resource."""
        from .collection_readback import inspect_assignment
        return inspect_assignment(self, asset_id, field, key)

    def inspect_collection_entry(self, asset_id: str, collection: str, key: str, parent: str = "",
                                 secondary: str = "") -> dict[str, Any]:
        """Look up a stable collection key in a saved document and check related references."""
        from .collection_readback import inspect_entry
        return inspect_entry(self, asset_id, collection, key, parent, secondary)

    def inspect_saved_member(self, asset_id: str, member: str, field: str,
                             primary: str = "", secondary: str = "") -> dict[str, Any]:
        """Resolve exact named members in a freshly read document without reapplying edits."""
        from .member_readback import read_member
        return read_member(self, asset_id, member, field, primary, secondary)

    def inspect_array_reference(self, asset_id: str, property_name: str, referenced_asset_id: str) -> dict[str, Any]:
        """Compare the saved reference array to its independently indexed dependency edges."""
        owner, payload = self._authored_payload(asset_id)
        current = payload["properties"].get(property_name)
        if not isinstance(current, list) or any(not isinstance(x,str) or not x for x in current):
            raise ValueError("A saved array of asset IDs is required")
        if not referenced_asset_id or len(current) != len(set(current)):
            raise ValueError("Empty target or duplicate reference")
        edges = {dep for dep, relation in self.database.dependency_edges(owner.asset_id)
                 if relation == "property:" + property_name}
        if edges != set(current):
            raise ValueError("Saved array and registered dependency edges disagree")
        for dep in edges:
            record = self.database.asset(dep)
            if not record or record.status != "ready" or not record.source_path.is_file():
                raise ValueError("Referenced asset is unavailable")
        return {"asset_id":owner.asset_id, "property_name":property_name,
                "present":referenced_asset_id in edges,"values":current}

    def add_asset_array_reference(
        self, asset_id: str, property_name: str, referenced_asset_id: str,
    ) -> dict[str, Any]:
        """Add one validated asset identity to an array property without duplicating it."""

        if self.database.asset(str(referenced_asset_id)) is None:
            raise KeyError(f"Unknown referenced asset: {referenced_asset_id}")
        values = self.properties(asset_id)
        current = values.get(str(property_name), [])
        if not isinstance(current, list):
            raise TypeError(f"Asset property '{property_name}' is not an array.")
        updated = list(current)
        if str(referenced_asset_id) not in {str(value) for value in updated}:
            updated.append(str(referenced_asset_id))
        result = self.set_properties(asset_id, {str(property_name): updated})
        edges = [edge for edge in self.database.dependency_edges(asset_id) if edge[1] != f"property:{property_name}"]
        edges.extend((str(value), f"property:{property_name}") for value in updated if self.database.asset(str(value)) is not None)
        self.database.set_dependencies(asset_id, edges)
        return {"asset_id": str(asset_id), "property_name": str(property_name), "values": deepcopy(result[str(property_name)])}

    def remove_asset_array_reference(
        self, asset_id: str, property_name: str, referenced_asset_id: str,
    ) -> dict[str, Any]:
        """Remove one exact asset identity from an array property and its dependency edges."""

        values = self.properties(asset_id)
        current = values.get(str(property_name), [])
        if not isinstance(current, list):
            raise TypeError(f"Asset property '{property_name}' is not an array.")
        updated = [value for value in current if str(value) != str(referenced_asset_id)]
        result = self.set_properties(asset_id, {str(property_name): updated})
        edges = [edge for edge in self.database.dependency_edges(asset_id) if edge[1] != f"property:{property_name}"]
        edges.extend((str(value), f"property:{property_name}") for value in updated if self.database.asset(str(value)) is not None)
        self.database.set_dependencies(asset_id, edges)
        return {"asset_id": str(asset_id), "property_name": str(property_name), "values": deepcopy(result[str(property_name)])}

    def create_fabric_material(self, name: str, *, preset: str = "cotton", folder: str | Path = "Assets/Cloth"):
        return self.assets.create_asset("tc.fabric_material", name, folder=folder, properties=fabric_preset(preset))

    def create_first_class_rig_asset(
        self, type_id: str, name: str, *, properties: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Rigging",
    ):
        """Create an editable canonical rig/deformation asset with typed validation."""
        return self.rig_assets.create(type_id, name, properties=properties, folder=folder)

    def ingest_dcc_rig(
        self, source_asset_id: str, document: Mapping[str, Any], *,
        folder: str | Path = "Assets/Rigging/Converted",
    ) -> dict[str, Any]:
        """Convert a captured DCC rig graph without inventing controls or hierarchy."""
        receipt = self.rig_assets.ingest_dcc_rig(source_asset_id, document, folder=folder)
        return {
            "source_asset_id": receipt.source_asset_id,
            "rig_definition_asset_id": receipt.rig_definition_asset_id,
            "asset_ids": list(receipt.asset_ids),
            "match_mode": receipt.match_mode,
            "warnings": list(receipt.warnings),
        }

    def capture_live_maya_rig(
        self, source_asset_id: str, *, port: int = 7001,
        target_native_ids: Iterable[str] = (), folder: str | Path = "Assets/Rigging/Converted",
    ) -> dict[str, Any]:
        """Capture the selected Maya rig and immediately create durable TC rig assets."""
        receipt = self.rig_assets.capture_live_maya_rig(
            source_asset_id, port=port, target_native_ids=target_native_ids, folder=folder,
        )
        return {
            "source_asset_id": receipt.source_asset_id,
            "rig_definition_asset_id": receipt.rig_definition_asset_id,
            "asset_ids": list(receipt.asset_ids), "match_mode": receipt.match_mode,
            "warnings": list(receipt.warnings),
        }

    def first_class_rig_properties(self, asset_id: str) -> dict[str, Any]:
        return self.rig_assets.properties(asset_id)

    def export_rig_document(self, rig_definition_asset_id: str) -> dict[str, Any]:
        """Rehydrate the portable rig packet for round-trip tools and audits."""
        return self.rig_assets.export_rig_document(rig_definition_asset_id)

    def build_corrective_transfer_package(
        self, blend_shape_rig_asset_id: str, *,
        destinations: Iterable[str] = ("maya", "blender", "unreal"),
        vertex_count: int | None = None,
    ) -> dict[str, Any]:
        """Compile corrective blend shapes for native host mappings and safe fallbacks."""
        return self.rig_assets.build_corrective_transfer_package(
            blend_shape_rig_asset_id, destinations=destinations, vertex_count=vertex_count,
        )

    def build_facial_asset_transfer_package(
        self, facial_rig_asset_id: str, destination: str,
    ) -> dict[str, Any]:
        """Validate and package a saved facial asset without dropping dependent layers."""
        return self.rig_assets.build_facial_transfer_package(facial_rig_asset_id, destination)

    def update_first_class_rig_asset(
        self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False,
    ) -> dict[str, Any]:
        return self.rig_assets.update(asset_id, values, replace=replace)

    def create_control_rig(
        self, name: str, *, skeleton_id: str, graph: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Animation/Rigs",
    ):
        authored_graph = dict(graph or {"nodes": [_output_pose_node()], "connections": []})
        return self.assets._create_document(
            "tc.control_rig", name, folder, {"skeleton_id": str(skeleton_id), "graph": authored_graph},
            [(str(skeleton_id), "skeleton")],
        )

    def create_control_rig_from_asset(
        self, source_asset_id: str, *, name: str = "",
        folder: str | Path = "Assets/Animation/Rigs",
    ):
        """Create a Control Rig from a Skeleton or Skeletal Mesh and preserve its identity link."""
        source = self.database.asset(source_asset_id)
        if source is None or source.asset_type not in {"tc.skeleton", "tc.skeletal_mesh"}:
            raise ValueError(f"Control Rig source must be a Skeleton or Skeletal Mesh: {source_asset_id}")
        skeleton_id = self._resolve_skeleton_asset_id(source_asset_id)
        rig_name = str(name or f"{source.source_path.stem}_ControlRig")
        return self.create_control_rig(rig_name, skeleton_id=skeleton_id, folder=folder)

    def build_modular_fk_control_rig(
        self, source_asset_id: str, *, name: str = "", include_root: bool = True,
        folder: str | Path = "Assets/Animation/Rigs",
    ) -> dict[str, Any]:
        """Create a Control Rig with one hierarchical FK control for each source bone."""
        source = self.database.asset(source_asset_id)
        if source is None or source.asset_type not in {"tc.skeleton", "tc.skeletal_mesh"}:
            raise ValueError("Choose a Skeleton or Skeletal Mesh for the Control Rig.")
        skeleton_id = self._resolve_skeleton_asset_id(source_asset_id)
        self._require_asset_type(skeleton_id, "tc.skeleton")
        bones = ordered_rig_bones(self.properties(skeleton_id).get("bones") or ())
        controls = []
        nodes = [_output_pose_node()]
        identifiers = {}
        for bone_name, parent, bone in bones:
            if not include_root and not parent:
                continue
            label = f"FK_{bone_name}"
            stable_id = label.strip().replace(" ", "_")
            identifiers[bone_name] = stable_id
            controls.append({
                "id": stable_id, "name": label, "type": "control", "parent_id": identifiers.get(parent, ""),
                "default_value": {
                    "translation": deepcopy(bone.get("reference_translation") or [0.0, 0.0, 0.0]),
                    "rotation": deepcopy(bone.get("reference_rotation") or [0.0, 0.0, 0.0, 1.0]),
                    "scale": deepcopy(bone.get("reference_scale") or [1.0, 1.0, 1.0]),
                },
                "shape": "circle", "color": [0.8, 0.3, 0.1],
            })
            nodes.append(_control_node(stable_id, label))
        if not controls:
            raise ValueError("The selected skeleton has no eligible FK bones.")
        values = {"skeleton_id": skeleton_id, "graph": {"nodes": nodes, "connections": []},
                  "controls": controls, "hierarchy": []}
        errors = [issue.message for issue in validate_control_rig_properties(values) if issue.severity == "error"]
        if errors:
            raise ValueError("Invalid FK controls: " + "; ".join(errors))
        receipt = self.assets._create_document(
            "tc.control_rig", name or f"{source.source_path.stem}_ControlRig", folder, values,
            [(skeleton_id, "skeleton")],
        )
        saved = self.properties(receipt.asset_id)
        return {
            "asset_id": receipt.asset_id, "source_asset_id": str(source_asset_id),
            "skeleton_asset_id": skeleton_id, "controls": controls, "control_count": len(controls),
            "verified": all(saved.get(key) == value for key, value in values.items()),
        }

    def control_rig_controls(self, asset_id: str) -> tuple[dict[str, Any], ...]:
        """List authored viewport controls in a native Control Rig."""
        self._require_control_rig(asset_id)
        return tuple(deepcopy(dict(row)) for row in self.properties(asset_id).get("controls") or ())

    def add_control_rig_element(
        self, asset_id: str, name: str, *, element_type: str = "control", parent_id: str = "",
        default_value: Any = 0.0, shape: str = "circle", color: Sequence[float] = (0.8, 0.3, 0.1),
    ) -> dict[str, Any]:
        """Add a control element and matching executable Control Rig graph node."""
        self._require_control_rig(asset_id)
        resolved_type = str(element_type).casefold().replace(" ", "_")
        if resolved_type not in {"control", "bone", "space", "null"}:
            raise ValueError(f"Unsupported Control Rig hierarchy element: {element_type}")
        values = self.properties(asset_id)
        controls = [deepcopy(dict(row)) for row in values.get("controls") or ()]
        hierarchy = [deepcopy(dict(row)) for row in values.get("hierarchy") or ()]
        stable_id = str(name).strip().replace(" ", "_")
        if not stable_id or any(
            stable_id == str(row.get("id") or row.get("name") or "") for row in [*controls, *hierarchy]
        ):
            raise ValueError(f"Control Rig element already exists or has no name: {name}")
        element = {
            "id": stable_id, "name": str(name), "type": resolved_type, "parent_id": str(parent_id),
            "default_value": deepcopy(default_value), "shape": str(shape),
            "color": [float(value) for value in color],
        }
        if resolved_type == "control": controls.append(element)
        else: hierarchy.append(element)
        graph = deepcopy(dict(values.get("graph") or {}))
        nodes = [deepcopy(dict(row)) for row in graph.get("nodes") or ()]
        if resolved_type == "control":
            nodes.append(_control_node(stable_id, str(name)))
        graph["nodes"] = nodes; graph.setdefault("connections", [])
        values.update({"controls": controls, "hierarchy": hierarchy, "graph": graph})
        self._save_valid_control_rig(asset_id, values)
        return deepcopy(element)

    def connect_control_rig_nodes(
        self, asset_id: str, source_node: str, target_node: str, *, source_pin: str = "",
        target_pin: str = "",
    ) -> dict[str, Any]:
        """Connect two existing Control Rig nodes with optional stable pin IDs."""
        self._require_control_rig(asset_id)
        values = self.properties(asset_id); graph = deepcopy(dict(values.get("graph") or {}))
        node_ids = {str(dict(row).get("id") or "") for row in graph.get("nodes") or ()}
        missing = [node for node in (source_node, target_node) if str(node) not in node_ids]
        if missing:
            raise KeyError("Unknown Control Rig node: " + ", ".join(missing))
        edge = {"source": str(source_node), "target": str(target_node)}
        if source_pin: edge["source_pin"] = str(source_pin)
        if target_pin: edge["target_pin"] = str(target_pin)
        connections = [deepcopy(dict(row)) for row in graph.get("connections") or ()]
        if edge in connections:
            raise ValueError("Control Rig nodes are already connected with these pins.")
        connections.append(edge); graph["connections"] = connections; values["graph"] = graph
        self._save_valid_control_rig(asset_id, values)
        return deepcopy(edge)

    def rename_control_rig_control(self, asset_id: str, control_id: str, new_name: str) -> dict[str, Any]:
        """Rename a Control Rig control while preserving graph identity and connections."""
        self._require_control_rig(asset_id)
        values = self.properties(asset_id); controls = [deepcopy(dict(row)) for row in values.get("controls") or ()]
        control = next((row for row in controls if str(row.get("id") or "") == str(control_id)), None)
        if control is None: raise KeyError(f"Unknown Control Rig control: {control_id}")
        control["name"] = str(new_name); values["controls"] = controls
        graph = deepcopy(dict(values.get("graph") or {}))
        for node in graph.get("nodes") or ():
            if str(node.get("control_id") or "") == str(control_id): node["title"] = str(new_name)
        values["graph"] = graph; self._save_valid_control_rig(asset_id, values)
        return deepcopy(control)

    def set_control_rig_default(self, asset_id: str, control_id: str, value: Any) -> dict[str, Any]:
        """Set and read back a Control Rig control's default value."""
        self._require_control_rig(asset_id)
        values = self.properties(asset_id); controls = [deepcopy(dict(row)) for row in values.get("controls") or ()]
        control = next((row for row in controls if str(row.get("id") or "") == str(control_id)), None)
        if control is None: raise KeyError(f"Unknown Control Rig control: {control_id}")
        control["default_value"] = deepcopy(value); values["controls"] = controls
        self._save_valid_control_rig(asset_id, values)
        return deepcopy(control)

    def set_control_rig_property(
        self, asset_id: str, control_id: str, property_name: str, value: Any,
    ) -> dict[str, Any]:
        """Set one unambiguous Control Rig control property such as limits, shape, or position."""
        self._require_control_rig(asset_id)
        values = self.properties(asset_id); controls = [deepcopy(dict(row)) for row in values.get("controls") or ()]
        control = next((row for row in controls if str(row.get("id") or "") == str(control_id)), None)
        if control is None: raise KeyError(f"Unknown Control Rig control: {control_id}")
        name = str(property_name)
        if "." in name or name in control:
            _set_unambiguous_property(control, name, value)
        else:
            control[name] = deepcopy(value)
        values["controls"] = controls; self._save_valid_control_rig(asset_id, values)
        return deepcopy(control)

    def _require_control_rig(self, asset_id: str) -> None:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.control_rig":
            raise ValueError(f"Asset is not a Control Rig: {asset_id}")

    def _save_valid_control_rig(self, asset_id: str, values: Mapping[str, Any]) -> None:
        errors = [item.message for item in validate_control_rig_properties(values) if item.severity == "error"]
        if errors: raise ValueError("Invalid Control Rig edit: " + "; ".join(errors))
        self.set_properties(asset_id, values, replace=True)

    def create_ik_rig(
        self, name: str, *, skeleton_id: str, bones: Iterable[Mapping[str, Any] | str] = (),
        retarget_root: str = "", folder: str | Path = "Assets/Animation/Rigs",
    ):
        chains = automatic_ik_chains(bones)
        receipt = self.assets.create_asset("tc.ik_rig", name, folder=folder, properties={
            "skeleton_id": str(skeleton_id), "retarget_root": str(retarget_root), "chains": chains,
            "skeleton_bones": [dict(value) if isinstance(value, Mapping) else {"name": str(value)} for value in bones],
        })
        self.database.set_dependencies(receipt.asset_id, [(str(skeleton_id), "skeleton")])
        return receipt

    def create_verified_ik_rig(
        self, name: str, *, skeleton_id: str,
        bones: Iterable[Mapping[str, Any] | str] = (), retarget_root: str = "",
        chains: Iterable[Mapping[str, Any]] = (),
        folder: str | Path = "Assets/Animation/Rigs",
    ) -> dict[str, Any]:
        """Create an IK Rig from explicit or automatic chains and verify its typed readback."""
        materialized_bones = [
            dict(value) if isinstance(value, Mapping) else {"name": str(value)} for value in bones
        ]
        if not materialized_bones:
            materialized_bones = [
                deepcopy(dict(row)) for row in self.properties(skeleton_id).get("bones") or ()
            ]
        self._require_asset_type(skeleton_id, "tc.skeleton")
        explicit_chains = [deepcopy(dict(row)) for row in chains]
        values = {"skeleton_id": str(skeleton_id), "skeleton_bones": materialized_bones,
                  "retarget_root": str(retarget_root), "chains": explicit_chains or automatic_ik_chains(materialized_bones)}
        errors = [issue.message for issue in validate_ik_rig_properties(values) if issue.severity == "error"]
        if errors:
            raise ValueError("Invalid rig edit: " + "; ".join(errors))
        receipt = self.assets._create_document("tc.ik_rig", name, folder, values, [(str(skeleton_id), "skeleton")])
        report = self.inspect_ik_rig(receipt.asset_id)
        report["created"] = True
        return report

    def create_ik_retargeter(
        self, name: str, *, source_ik_rig_id: str, target_ik_rig_id: str,
        folder: str | Path = "Assets/Animation/Retargeting",
    ):
        source = self.properties(source_ik_rig_id)
        target = self.properties(target_ik_rig_id)
        mapping = automatic_chain_mapping(source.get("chains") or (), target.get("chains") or ())
        receipt = self.assets.create_asset("tc.ik_retargeter", name, folder=folder, properties={
            "source_ik_rig_id": str(source_ik_rig_id), "target_ik_rig_id": str(target_ik_rig_id),
            "chain_mapping": mapping,
        })
        self.database.set_dependencies(receipt.asset_id, [
            (str(source_ik_rig_id), "source_ik_rig"), (str(target_ik_rig_id), "target_ik_rig"),
        ])
        return receipt

    def create_ik_retargeter_from_template(
        self, name: str, *, template_asset_id: str,
        source_ik_rig_id: str, target_ik_rig_id: str,
        mapping_mode: str = "exact",
        folder: str | Path = "Assets/Animation/Retargeting",
    ) -> dict[str, Any]:
        """Clone editable retarget settings, assign rigs, rebuild mappings, and verify readback."""
        template = self.database.asset(template_asset_id)
        if template is None or template.asset_type != "tc.ik_retargeter":
            raise ValueError(f"Template is not an IK Retargeter: {template_asset_id}")
        if str(mapping_mode).casefold() not in {"exact", "fuzzy", "clear"}:
            raise ValueError(f"Unsupported mapping mode: {mapping_mode}")
        edges = sorted([(str(source_ik_rig_id), "source_ik_rig"), (str(target_ik_rig_id), "target_ik_rig")])
        for rig, _ in edges:
            self._require_asset_type(rig, "tc.ik_rig")
        template_values = self.properties(template_asset_id)
        values = {"source_ik_rig_id": str(source_ik_rig_id), "target_ik_rig_id": str(target_ik_rig_id)}
        for key in ("source_retarget_pose", "target_retarget_pose", "root_settings", "profiles"):
            if key in template_values:
                values[key] = deepcopy(template_values[key])
        values["chain_mapping"] = [] if str(mapping_mode).casefold() == "clear" else automatic_chain_mapping(
            self.properties(source_ik_rig_id).get("chains") or (),
            self.properties(target_ik_rig_id).get("chains") or (),
        )
        errors = [issue.message for issue in validate_ik_retargeter_properties(values) if issue.severity == "error"]
        if errors:
            raise ValueError("Invalid rig edit: " + "; ".join(errors))
        receipt = self.assets._create_document("tc.ik_retargeter", name, folder, values, edges)
        report = self.inspect_ik_retargeter(receipt.asset_id)
        report.update({"created": True, "template_asset_id": str(template_asset_id), "mapping_mode": str(mapping_mode).casefold()})
        return report

    def inspect_ik_rig(self, asset_id: str) -> dict[str, Any]:
        """Inspect an IK Rig's Skeleton, root, chains, goals, exclusions, and validation state."""
        self._require_rig_type(asset_id, "tc.ik_rig")
        values = deepcopy(self.properties(asset_id))
        issues = [item.__dict__.copy() for item in validate_ik_rig_properties(values)]
        chains = [deepcopy(dict(row)) for row in values.get("chains") or ()]
        return {
            "asset_id": str(asset_id), "skeleton_asset_id": str(values.get("skeleton_id") or ""),
            "retarget_root": str(values.get("retarget_root") or ""),
            "chains": chains, "chain_count": len(chains),
            "goals": deepcopy(list(values.get("goals") or ())),
            "excluded_bones": deepcopy(list(values.get("excluded_bones") or ())),
            "issues": issues, "valid": not any(row.get("severity") == "error" for row in issues),
        }

    def inspect_ik_retargeter(self, asset_id: str) -> dict[str, Any]:
        """Inspect assigned IK Rigs, effective chain mappings, poses, profiles, and root settings."""
        self._require_rig_type(asset_id, "tc.ik_retargeter")
        values = deepcopy(self.properties(asset_id))
        issues = [item.__dict__.copy() for item in validate_ik_retargeter_properties(values)]
        mappings = [deepcopy(dict(row)) for row in values.get("chain_mapping") or ()]
        return {
            "asset_id": str(asset_id),
            "source_ik_rig_id": str(values.get("source_ik_rig_id") or ""),
            "target_ik_rig_id": str(values.get("target_ik_rig_id") or ""),
            "chain_mappings": mappings, "mapping_count": len(mappings),
            "source_retarget_pose": deepcopy(dict(values.get("source_retarget_pose") or {})),
            "target_retarget_pose": deepcopy(dict(values.get("target_retarget_pose") or {})),
            "root_settings": deepcopy(dict(values.get("root_settings") or {})),
            "profiles": deepcopy(dict(values.get("profiles") or {})),
            "issues": issues, "valid": not any(row.get("severity") == "error" for row in issues),
        }

    def inspect_retarget_asset(self, asset_id: str) -> dict[str, Any]:
        """Inspect an IK Rig or IK Retargeter using its exact typed contract."""
        record = self.database.asset(asset_id)
        if record is None:
            raise KeyError(f"Unknown rig asset: {asset_id}")
        if record.asset_type == "tc.ik_rig":
            return self.inspect_ik_rig(asset_id)
        if record.asset_type == "tc.ik_retargeter":
            return self.inspect_ik_retargeter(asset_id)
        raise ValueError(f"Asset is not an IK Rig or IK Retargeter: {asset_id}")

    def auto_setup_ik_rig(self, asset_id: str, bones: Iterable[Mapping[str, Any] | str]) -> list[dict[str, Any]]:
        materialized = [dict(value) if isinstance(value, Mapping) else {"name": str(value)} for value in bones]
        chains = automatic_ik_chains(materialized)
        self.set_properties(asset_id, {"chains": chains, "skeleton_bones": materialized})
        return chains

    def auto_map_ik_retargeter(self, asset_id: str) -> list[dict[str, Any]]:
        values = self.properties(asset_id)
        source = self.properties(str(values.get("source_ik_rig_id") or ""))
        target = self.properties(str(values.get("target_ik_rig_id") or ""))
        mapping = automatic_chain_mapping(source.get("chains") or (), target.get("chains") or ())
        self.set_properties(asset_id, {"chain_mapping": mapping})
        return mapping

    def add_ik_chain(
        self, asset_id: str, chain_name: str, start_bone: str, end_bone: str, *,
        solver: str = "two_bone", goal: str = "", pole: str = "",
    ) -> dict[str, Any]:
        """Add a validated solver chain to a native IK Rig."""
        self._require_rig_type(asset_id, "tc.ik_rig")
        values = self.properties(asset_id); chains = [deepcopy(dict(row)) for row in values.get("chains") or ()]
        if any(str(row.get("name") or "") == str(chain_name) for row in chains):
            raise ValueError(f"IK chain already exists: {chain_name}")
        chain = {
            "name": str(chain_name), "start_bone": str(start_bone), "end_bone": str(end_bone),
            "solver": str(solver), "goal": str(goal or f"{chain_name}_Goal"),
            "pole": str(pole or f"{chain_name}_Pole"),
            "settings": {"iterations": 12, "precision": 0.001, "stretch": 0.0},
        }
        chains.append(chain); values["chains"] = chains
        self._save_valid_specialized_rig(asset_id, values, validate_ik_rig_properties)
        return deepcopy(chain)

    def set_ik_chain_mapping(
        self, asset_id: str, source_chain: str, target_chain: str, *,
        translation_mode: str = "scaled", rotation_mode: str = "interpolated", weight: float = 1.0,
    ) -> dict[str, Any]:
        """Map one source chain to one target chain in a native IK Retargeter."""
        self._require_rig_type(asset_id, "tc.ik_retargeter")
        values = self.properties(asset_id); mappings = [deepcopy(dict(row)) for row in values.get("chain_mapping") or ()]
        mappings = [row for row in mappings if str(row.get("source") or "") != str(source_chain)]
        mapping = {
            "source": str(source_chain), "target": str(target_chain),
            "translation_mode": str(translation_mode), "rotation_mode": str(rotation_mode),
            "weight": float(weight),
        }
        mappings.append(mapping); values["chain_mapping"] = mappings
        self._save_valid_specialized_rig(asset_id, values, validate_ik_retargeter_properties)
        return deepcopy(mapping)

    def set_retarget_profile_property(
        self, asset_id: str, profile_name: str, property_name: str, value: Any,
    ) -> dict[str, Any]:
        """Set one named IK Retargeter profile property."""
        self._require_rig_type(asset_id, "tc.ik_retargeter")
        values = self.properties(asset_id); profiles = deepcopy(dict(values.get("profiles") or {}))
        profile = deepcopy(dict(profiles.get(str(profile_name)) or {})); profile[str(property_name)] = deepcopy(value)
        profiles[str(profile_name)] = profile; values["profiles"] = profiles
        self._save_valid_specialized_rig(asset_id, values, validate_ik_retargeter_properties)
        return {"profile_name": str(profile_name), **profile}

    def set_retarget_root_settings(self, asset_id: str, values_to_set: Mapping[str, Any]) -> dict[str, Any]:
        """Configure native retarget root translation, rotation, scaling, and motion policies."""
        self._require_rig_type(asset_id, "tc.ik_retargeter")
        values = self.properties(asset_id); root = deepcopy(dict(values.get("root_settings") or {}))
        root.update(deepcopy(dict(values_to_set))); values["root_settings"] = root
        self._save_valid_specialized_rig(asset_id, values, validate_ik_retargeter_properties)
        return deepcopy(root)

    def _require_rig_type(self, asset_id: str, expected_type: str) -> None:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != expected_type:
            raise ValueError(f"Asset is not a {expected_type.removeprefix('tc.').replace('_', ' ')}: {asset_id}")

    def _save_valid_specialized_rig(self, asset_id: str, values: Mapping[str, Any], validator: Any) -> None:
        errors = [item.message for item in validator(values) if item.severity == "error"]
        if errors: raise ValueError("Invalid rig edit: " + "; ".join(errors))
        self.set_properties(asset_id, values, replace=True)

    def validate_rig_asset(self, asset_id: str) -> list[dict[str, Any]]:
        record = self.database.asset(asset_id)
        if record is not None and record.asset_type in RIG_ASSET_TYPES:
            return [issue.to_dict() for issue in validate_first_class_rig_asset(
                record.asset_type, self.rig_assets.properties(asset_id), self.database,
            )]
        validators = {"tc.control_rig": validate_control_rig_properties, "tc.ik_rig": validate_ik_rig_properties,
                      "tc.ik_retargeter": validate_ik_retargeter_properties}
        if record is None or record.asset_type not in validators:
            raise ValueError(f"Asset is not a Control Rig, IK Rig, or IK Retargeter: {asset_id}")
        return [issue.__dict__.copy() for issue in validators[record.asset_type](self.properties(asset_id))]

    def cook_rig_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self.database.asset(asset_id)
        if record is not None and record.asset_type in RIG_ASSET_TYPES:
            return self.rig_assets.cook(asset_id, platform=platform, quality=quality)
        if record is None or record.asset_type not in {"tc.control_rig", "tc.ik_rig", "tc.ik_retargeter"}:
            raise ValueError(f"Asset is not a Control Rig, IK Rig, or IK Retargeter: {asset_id}")
        kind = record.asset_type.removeprefix("tc.") + "_runtime"
        return self.database.store_derived(
            asset_id, f"{kind}:{platform}:{quality}",
            compile_rig_asset_payload(record.asset_type, self.properties(asset_id), platform=platform, quality=quality),
            metadata={"platform": platform, "quality": quality}, extension=".tcrigbin",
        )

    def preview_pose_reader(
        self, rig_graph: Mapping[str, Any], driver: str, *, axis: str = "x",
        rotation_mode: str = "local_twist", angle_range: tuple[float, float] = (-90.0, 90.0),
        name: str = "",
    ) -> dict[str, Any]:
        """Build and evaluate a pose reader on a detached editable rig graph, returning the graph without saving."""
        from tech_connector.game_engine.authoring.tc_rigging_host_adapter import preview_pose_reader
        return preview_pose_reader(rig_graph, driver, axis=axis, rotation_mode=rotation_mode,
                                   angle_range=angle_range, name=name)

    def execute_rig_asset(
        self, asset_id: str, *, context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Evaluate a portable first-class rig asset without its source DCC."""

        record = self.database.asset(asset_id)
        if record is None or record.asset_type not in RIG_ASSET_TYPES:
            raise ValueError(f"Asset is not an executable first-class rig asset: {asset_id}")
        return self.rig_assets.execute(asset_id, context=context)

    def create_skeleton(
        self, name: str, *, bones: Iterable[Mapping[str, Any]], sockets: Iterable[Mapping[str, Any]] = (),
        retarget_pose: Mapping[str, Any] | None = None, preserve_bones: Iterable[str] = (),
        folder: str | Path = "Assets/Characters/Rig",
    ):
        properties = {
            "bones": [dict(item) for item in bones], "sockets": [dict(item) for item in sockets],
            "retarget_pose": dict(retarget_pose or {}),
            "preserve_bones": list(dict.fromkeys(str(item) for item in preserve_bones)),
        }
        errors = [item.message for item in validate_skeleton_properties(properties) if item.severity == "error"]
        if errors:
            raise ValueError("Skeleton has validation errors: " + "; ".join(errors))
        return self.assets.create_asset("tc.skeleton", name, folder=folder, properties=properties)

    def create_pose_asset(self, name: str, *, skeleton_id: str, bones: Mapping[str, Any], folder: str | Path = "Assets/Animation/Poses") -> Any:
        """Create a reusable local-pose preset as a typed data asset."""
        from .reference_pose_service import POSE_SCHEMA, sample_local_pose
        record = self.database.asset(skeleton_id)
        if record is None or record.asset_type != "tc.skeleton":
            raise ValueError("Pose assets require an existing Skeleton")
        properties = {"pose_schema": POSE_SCHEMA, "space": "local", "skeleton_id": skeleton_id, "bones": dict(bones)}
        sample_local_pose(properties, animation=False)
        known = {str(b.get("name") or b.get("id") or "") for b in self.properties(skeleton_id).get("bones") or []}
        if set(bones) - known:
            raise ValueError("Pose references bones absent from the assigned Skeleton")
        receipt = self.assets.create_asset("tc.data", name, folder=folder, properties=properties)
        self.database.set_dependencies(receipt.asset_id, [(skeleton_id, "skeleton")])
        return receipt

    def preview_skeleton_pose_update(self, skeleton_id: str, source_asset_id: str, *, frame: float = 0,
                                     target: str = "reference", channels: Iterable[str] = ("translation", "rotation"),
                                     bones: Iterable[str] | None = None, allow_partial: bool = True,
                                     skeleton_properties: Mapping[str, Any] | None = None) -> dict[str, Any]:
        from .reference_pose_service import sample_local_pose, update_skeleton_pose
        skeleton = self.database.asset(skeleton_id)
        source = self.database.asset(source_asset_id)
        if skeleton is None or skeleton.asset_type != "tc.skeleton" or source is None:
            raise ValueError("Select an existing target Skeleton and source asset")
        if source.asset_type not in {"tc.animation_clip", "tc.data"}:
            raise ValueError("Source must be an Animation Clip or local-pose data asset")
        source_values = self.properties(source_asset_id)
        if source_values.get("skeleton_id") != skeleton_id:
            raise ValueError("Source is not assigned to this Skeleton; retarget it first")
        pose = sample_local_pose(source_values, animation=source.asset_type == "tc.animation_clip", frame=frame)
        return update_skeleton_pose(self.properties(skeleton_id) if skeleton_properties is None else skeleton_properties,
                                    pose, target=target, channels=channels, bones=bones, allow_partial=allow_partial)

    def update_skeleton_pose_from_asset(self, skeleton_id: str, source_asset_id: str, **options: Any) -> dict[str, Any]:
        result = self.preview_skeleton_pose_update(skeleton_id, source_asset_id, **options)
        self.set_properties(skeleton_id, result["properties"], replace=True)
        return result

    def create_skin_binding(
        self,
        name: str,
        *,
        mesh_id: str,
        skeleton_id: str,
        dcc_payload: Mapping[str, Any],
        folder: str | Path = "Assets/Characters",
    ):
        payload = dict(dcc_payload or {})
        cluster = dict(payload.get("cluster") or payload)
        properties = {
            "mesh_id": str(mesh_id), "skeleton_id": str(skeleton_id),
            "influences": list(cluster.get("influences") or ()),
            "vertex_weights": list(cluster.get("vertex_weights") or ()),
            "max_influences": int(cluster.get("max_influences", 4) or 4),
            "normalize": bool(cluster.get("normalize", True)),
            "topology": dict(payload.get("topology") or cluster.get("topology") or {}),
            "performance_profile": "balanced",
        }
        receipt = self.assets.create_asset("tc.skin_binding", name, folder=folder, properties=properties)
        # The Skeletal Mesh owns its Skin Binding. Keeping the compatibility
        # mesh ID in the payload avoids a Mesh <-> Binding dependency cycle.
        self.database.set_dependencies(receipt.asset_id, [(str(skeleton_id), "skeleton")])
        return receipt

    def create_skeletal_mesh_asset(
        self,
        name: str,
        *,
        skeleton_id: str,
        skin_binding_id: str = "",
        bones: Iterable[Mapping[str, Any] | str] = (),
        preserve_bones: Iterable[str] = (),
        lod_count: int = 4,
        folder: str | Path = "Assets/Characters",
    ):
        lods = recommended_mesh_lods(lod_count)
        bone_lods = generate_bone_lods(bones, count=len(lods), preserve_bones=preserve_bones)
        receipt = self.assets.create_asset("tc.skeletal_mesh", name, folder=folder, properties={
            "skeleton_id": str(skeleton_id), "skin_binding_id": str(skin_binding_id),
            "lods": lods, "bone_lods": bone_lods, "performance_profile": "balanced",
        })
        dependencies = [(str(skeleton_id), "skeleton")]
        if skin_binding_id:
            dependencies.append((str(skin_binding_id), "skin_binding"))
        self.database.set_dependencies(receipt.asset_id, dependencies)
        return receipt

    def create_geometry_optimization_profile(
        self, name: str, *, preset: str = "character_balanced",
        source_asset_ids: Iterable[str] = (), folder: str | Path = "Assets/Geometry",
    ):
        properties = geometry_optimization_preset(preset)
        properties["source_asset_ids"] = list(dict.fromkeys(str(value) for value in source_asset_ids if str(value)))
        properties.setdefault("selection_sets", [])
        properties.setdefault("execution", {"mode": "isolated_process", "workers": 1, "cache": True,
                                             "retry_limit": 2, "progress_events": True})
        properties.setdefault("reports", {})
        receipt = self.assets.create_asset("tc.geometry_optimization_profile", name, folder=folder, properties=properties)
        # Source IDs are batch targets, not cook dependencies. Keeping the
        # profile reusable avoids Mesh -> Profile -> Mesh dependency cycles.
        return receipt

    def create_hair_material(
        self, name: str, *, preset: str = "brown_hair", overrides: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Grooms/Materials",
    ):
        properties = hair_material_preset(preset); properties.update(dict(overrides or {}))
        return self.assets.create_asset("tc.hair_material", name, folder=folder, properties=properties)

    def create_groom(
        self, name: str, *, groups: Iterable[Mapping[str, Any]], material_ids: Iterable[str] = (),
        source_path: str = "", physics_asset_id: str = "", lod_count: int = 5,
        folder: str | Path = "Assets/Grooms",
    ):
        authored_groups: list[dict[str, Any]] = []
        for index, value in enumerate(groups):
            source = dict(value or {}); preset_name = str(source.pop("preset", "scalp"))
            preset = groom_group_preset(preset_name)
            simulation = {key: preset.pop(key) for key in ("simulation", "solver", "bend_stiffness", "stretch_stiffness", "damping")}
            simulation["enabled"] = bool(simulation.pop("simulation"))
            simulation.update(dict(source.pop("simulation", {}) or {}))
            group = {"name": str(source.pop("name", f"Group {index}")), **preset, **source, "simulation": simulation}
            authored_groups.append(group)
        materials = list(dict.fromkeys(str(value) for value in material_ids if str(value)))
        properties = {
            "source": {"mode": "alembic" if source_path else "procedural", "path": str(source_path),
                       "coordinate_system": "auto", "scale": 1.0},
            "groups": authored_groups, "lod_mode": "auto", "lods": automatic_groom_lods(count=lod_count),
            "cards": {"entries": [], "texture_layout": "compact",
                      "bake_maps": ["depth", "coverage", "tangent", "attributes", "color_roughness"]},
            "meshes": {"entries": []}, "material_ids": materials, "physics_asset_id": str(physics_asset_id),
            "interpolation": {"quality": "high", "randomize_guides": True, "rbf": True},
            "platform_overrides": {}, "diagnostics": {},
        }
        receipt = self.assets.create_asset("tc.groom", name, folder=folder, properties=properties)
        dependencies = [(value, "hair_material") for value in materials]
        if physics_asset_id: dependencies.append((str(physics_asset_id), "physics_asset"))
        self.database.set_dependencies(receipt.asset_id, dependencies)
        return receipt

    def create_groom_binding(
        self, name: str, *, groom_id: str, target_skeletal_mesh_id: str,
        source_skeletal_mesh_id: str = "", binding_mode: str = "skinning",
        folder: str | Path = "Assets/Grooms/Bindings",
    ):
        properties = {"groom_id": str(groom_id), "target_skeletal_mesh_id": str(target_skeletal_mesh_id),
                      "source_skeletal_mesh_id": str(source_skeletal_mesh_id), "root_count": 0,
                      "root_projections": [], "root_influences": [], "maximum_projection_distance": 0.05,
                      "binding_mode": str(binding_mode)}
        receipt = self.assets.create_asset("tc.groom_binding", name, folder=folder, properties=properties)
        dependencies = [(str(groom_id), "groom"), (str(target_skeletal_mesh_id), "target_skeletal_mesh")]
        if source_skeletal_mesh_id and source_skeletal_mesh_id != target_skeletal_mesh_id:
            dependencies.append((str(source_skeletal_mesh_id), "source_skeletal_mesh"))
        self.database.set_dependencies(receipt.asset_id, dependencies)
        return receipt

    def generate_groom_lods(
        self, asset_id: str, *, count: int = 5, include_cards: bool = True, include_mesh: bool = True,
    ) -> list[dict[str, Any]]:
        lods = automatic_groom_lods(count=count, include_cards=include_cards, include_mesh=include_mesh)
        self.set_properties(asset_id, {"lod_mode": "auto", "lods": lods})
        return lods

    def configure_groom_simulation(
        self, asset_id: str, group_name: str, *, enabled: bool = True,
        solver: str = "", cluster_count: int = 1,
        bend_stiffness: float | None = None, damping: float | None = None,
        gravity_scale: float | None = None, maximum_displacement: float | None = None,
        collision_radius: float | None = None,
    ) -> dict[str, Any]:
        """Configure bounded per-group or spatially clustered native Groom motion."""

        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.groom":
            raise ValueError(f"Asset is not a Groom: {asset_id}")
        properties = self.properties(asset_id)
        groups = [deepcopy(dict(row or {})) for row in properties.get("groups") or ()]
        target = next((row for row in groups if str(row.get("name") or "") == str(group_name)), None)
        if target is None:
            raise KeyError(f"Groom group does not exist: {group_name}")
        simulation = deepcopy(dict(target.get("simulation") or {}))
        simulation.update({"enabled": bool(enabled), "cluster_count": int(cluster_count)})
        if str(solver).strip():
            simulation["solver"] = str(solver).strip()
        for key, value in (
            ("bend_stiffness", bend_stiffness), ("damping", damping),
            ("gravity_scale", gravity_scale), ("maximum_displacement", maximum_displacement),
            ("collision_radius", collision_radius),
        ):
            if value is not None:
                simulation[key] = float(value)
        target["simulation"] = simulation
        candidate = {**properties, "groups": groups}
        errors = [issue for issue in validate_groom_properties(candidate) if issue.severity == "error"]
        if errors:
            raise ValueError("Groom simulation is invalid: " + "; ".join(issue.message for issue in errors))
        self.set_properties(asset_id, {"groups": groups})
        return {
            "asset_id": asset_id, "group": str(group_name),
            "simulation": deepcopy(simulation),
            "runtime_summary": groom_runtime_geometry_summary(candidate),
        }

    def project_groom_binding(
        self, asset_id: str, roots: Sequence[Sequence[float]], vertices: Sequence[Sequence[float]],
        triangles: Sequence[Sequence[int]], *,
        root_joint_weights: Sequence[Mapping[str, float]] | None = None,
    ) -> list[dict[str, Any]]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.groom_binding":
            raise ValueError(f"Asset is not a Groom Binding: {asset_id}")
        projections = project_groom_roots(roots, vertices, triangles)
        updates: dict[str, Any] = {"root_count": len(roots), "root_projections": projections}
        if root_joint_weights is not None:
            if len(root_joint_weights) != len(roots):
                raise ValueError("Every Groom root needs one joint-weight mapping.")
            influences: list[dict[str, Any]] = []
            for index, raw in enumerate(root_joint_weights):
                authored = {str(joint): float(value) for joint, value in dict(raw).items()}
                if any(not joint or not math.isfinite(value) or value < 0.0 for joint, value in authored.items()):
                    raise ValueError(f"Groom root {index} has invalid joint weights.")
                weights = {joint: value for joint, value in authored.items() if value > 0.0}
                total = sum(weights.values())
                if not weights or len(weights) > 8 or not math.isfinite(total) or total <= 0.0:
                    raise ValueError(f"Groom root {index} has invalid joint weights.")
                influences.append({
                    "root": index,
                    "weights": {joint: value / total for joint, value in weights.items()},
                })
            updates["root_influences"] = influences
        self.set_properties(asset_id, updates)
        return projections

    def validate_groom(self, asset_id: str) -> list[dict[str, Any]]:
        record = self.database.asset(asset_id)
        validators = {"tc.groom": validate_groom_properties, "tc.groom_binding": validate_groom_binding_properties,
                      "tc.hair_material": validate_hair_material_properties}
        if record is None or record.asset_type not in validators:
            raise ValueError(f"Asset is not a Groom, Groom Binding, or Hair Material: {asset_id}")
        return [issue.__dict__.copy() for issue in validators[record.asset_type](self.properties(asset_id))]

    def qualify_groom_runtime_geometry(self, asset_id: str) -> dict[str, Any]:
        """Report whether a Groom contains real strands and every configured fallback."""

        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.groom":
            raise ValueError(f"Asset is not a Groom: {asset_id}")
        properties = self.properties(asset_id)
        summary = groom_runtime_geometry_summary(properties)
        summary["issues"] = [
            issue.__dict__.copy() for issue in validate_runtime_groom_geometry(properties)
        ]
        return summary

    def create_runtime_groom_descriptor(
        self, asset_id: str, *, name: str = "", representation: str = "auto",
        transform: Mapping[str, Any] | None = None, material: Mapping[str, Any] | None = None,
        binding_asset_id: str = "", parent: str = "",
        position_offset: Sequence[float] = (0.0, 0.0, 0.0),
        rotation_offset: Sequence[float] = (0.0, 0.0, 0.0),
        platform: str = "desktop", quality: str = "high",
        gravity_scale: float = 0.12, maximum_displacement: float = 0.18,
        collision_radius: float = 0.08,
        collision_spheres: Sequence[Mapping[str, Any]] = (),
        collision_sdfs: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        """Cook a qualified Groom and return its runtime-world attachment row."""

        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.groom":
            raise ValueError(f"Asset is not a Groom: {asset_id}")
        qualification = self.qualify_groom_runtime_geometry(asset_id)
        if not qualification["geometry_complete"]:
            codes = ", ".join(str(issue.get("code") or "invalid_geometry") for issue in qualification["issues"])
            raise ValueError(f"Groom is not runtime-ready: {codes}")
        selected = str(representation or "auto").strip().casefold()
        if selected not in {"auto", "strands", "cards", "mesh"}:
            raise ValueError("Groom representation must be auto, strands, cards, or mesh.")
        motion_values = (
            float(gravity_scale), float(maximum_displacement), float(collision_radius),
        )
        if not all(math.isfinite(value) for value in motion_values):
            raise ValueError("Groom motion settings must be finite numbers.")
        if (
            not 0.0 <= motion_values[0] <= 2.0
            or not 0.001 <= motion_values[1] <= 2.0
            or not 0.0 <= motion_values[2] <= 1.0
        ):
            raise ValueError("Groom motion settings exceed their safe runtime ranges.")
        artifact = self.cook_groom(asset_id, platform=platform, quality=quality)
        descriptor = {
            "name": str(name).strip() or record.source_path.stem.split(".")[0],
            "source": str(artifact.path), "representation": selected,
            "transform": dict(transform or {}), "material": dict(material or {}),
        }
        descriptor.update({
            "gravity_scale": motion_values[0],
            "maximum_displacement": motion_values[1],
            "collision_radius": motion_values[2],
        })
        if len(collision_spheres) > 16:
            raise ValueError("A runtime Groom supports at most 16 collision spheres.")
        normalized_spheres: list[dict[str, Any]] = []
        for index, raw in enumerate(collision_spheres):
            sphere = dict(raw or {})
            center = [float(value) for value in sphere.get("center", (0.0, 0.0, 0.0))]
            radius = float(sphere.get("radius", 0.08))
            if len(center) != 3 or not all(math.isfinite(value) for value in center):
                raise ValueError(f"Groom collision sphere {index} needs a finite 3D center.")
            if not math.isfinite(radius) or not 0.001 <= radius <= 2.0:
                raise ValueError(f"Groom collision sphere {index} has an invalid radius.")
            normalized_spheres.append({
                "joint_id": str(sphere.get("joint_id") or ""),
                "center": center, "radius": radius,
            })
        descriptor["collision_spheres"] = normalized_spheres
        if len(collision_sdfs) > 4:
            raise ValueError("A runtime Groom supports at most four sampled collision SDFs.")
        normalized_sdfs: list[dict[str, Any]] = []
        for index, raw in enumerate(collision_sdfs):
            sdf = dict(raw or {})
            center = [float(value) for value in sdf.get("center", (0.0, 0.0, 0.0))]
            half_extents = [float(value) for value in sdf.get("half_extents", (0.25, 0.25, 0.25))]
            dimensions = [int(value) for value in sdf.get("dimensions", ())]
            distances = [float(value) for value in sdf.get("distances", ())]
            if len(center) != 3 or not all(math.isfinite(value) for value in center):
                raise ValueError(f"Groom collision SDF {index} needs a finite 3D center.")
            if len(half_extents) != 3 or not all(math.isfinite(value) and 0.001 <= value <= 10.0 for value in half_extents):
                raise ValueError(f"Groom collision SDF {index} needs positive bounded half extents.")
            if len(dimensions) != 3 or any(value < 2 or value > 32 for value in dimensions):
                raise ValueError(f"Groom collision SDF {index} dimensions must each be between 2 and 32.")
            sample_count = math.prod(dimensions)
            if sample_count > 32_768 or len(distances) != sample_count:
                raise ValueError(f"Groom collision SDF {index} needs exactly one bounded sample per voxel.")
            if not all(math.isfinite(value) and abs(value) <= 10.0 for value in distances):
                raise ValueError(f"Groom collision SDF {index} contains invalid signed distances.")
            normalized_sdfs.append({
                "joint_id": str(sdf.get("joint_id") or ""), "center": center,
                "half_extents": half_extents, "dimensions": dimensions, "distances": distances,
            })
        descriptor["collision_sdfs"] = normalized_sdfs
        if binding_asset_id:
            binding = self.database.asset(str(binding_asset_id))
            if binding is None or binding.asset_type != "tc.groom_binding":
                raise ValueError(f"Asset is not a Groom Binding: {binding_asset_id}")
            binding_properties = self.properties(binding.asset_id)
            if str(binding_properties.get("groom_id") or "") != str(asset_id):
                raise ValueError("Groom Binding references a different Groom asset.")
            descriptor["binding_source"] = str(
                self.cook_groom(binding.asset_id, platform=platform, quality=quality).path
            )
        if str(parent).strip():
            if len(position_offset) != 3 or len(rotation_offset) != 3:
                raise ValueError("Groom attachment offsets must contain three values.")
            descriptor["attachment"] = {
                "parent": str(parent).strip(),
                "position_offset": [float(value) for value in position_offset],
                "rotation_offset": [float(value) for value in rotation_offset],
                "inherit_rotation": True,
            }
        return descriptor

    def cook_groom(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self.database.asset(asset_id)
        compilers = {"tc.groom": (compile_groom_payload, "groom_runtime"),
                     "tc.groom_binding": (compile_groom_binding_payload, "groom_binding_runtime"),
                     "tc.hair_material": (compile_hair_material_payload, "hair_material_runtime")}
        if record is None or record.asset_type not in compilers:
            raise ValueError(f"Asset is not a Groom, Groom Binding, or Hair Material: {asset_id}")
        compiler, kind = compilers[record.asset_type]
        return self.database.store_derived(
            asset_id, f"{kind}:{platform}:{quality}", compiler(self.properties(asset_id), platform=platform, quality=quality),
            metadata={"platform": platform, "quality": quality}, extension=".tcgroombin",
        )

    def assign_geometry_optimization_profile(self, skeletal_mesh_id: str, profile_id: str) -> dict[str, Any]:
        record = self.database.asset(skeletal_mesh_id)
        profile = self.database.asset(profile_id)
        if record is None or record.asset_type != "tc.skeletal_mesh":
            raise ValueError(f"Asset is not a Skeletal Mesh: {skeletal_mesh_id}")
        if profile is None or profile.asset_type != "tc.geometry_optimization_profile":
            raise ValueError(f"Asset is not a Geometry Optimization Profile: {profile_id}")
        result = self.set_properties(skeletal_mesh_id, {"optimization_profile_id": str(profile_id)})
        edges = [(value, kind) for value, kind in self.database.dependency_edges(skeletal_mesh_id) if kind != "optimization_profile"]
        edges.append((str(profile_id), "optimization_profile"))
        self.database.set_dependencies(skeletal_mesh_id, edges)
        return result

    def plan_geometry_optimization(self, asset_id: str) -> dict[str, Any]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.geometry_optimization_profile":
            raise ValueError(f"Asset is not a Geometry Optimization Profile: {asset_id}")
        return plan_geometry_optimization(self.properties(asset_id))

    def validate_geometry_optimization(self, asset_id: str) -> list[dict[str, Any]]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.geometry_optimization_profile":
            raise ValueError(f"Asset is not a Geometry Optimization Profile: {asset_id}")
        return [issue.__dict__.copy() for issue in validate_geometry_optimization_profile(self.properties(asset_id))]

    def cook_geometry_optimization(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.geometry_optimization_profile":
            raise ValueError(f"Asset is not a Geometry Optimization Profile: {asset_id}")
        return self.database.store_derived(
            asset_id, f"geometry_optimization_plan:{platform}:{quality}",
            compile_geometry_optimization_payload(self.properties(asset_id), platform=platform, quality=quality),
            metadata={"platform": platform, "quality": quality}, extension=".tcgeooptbin",
        )

    def assign_skin_binding(self, skeletal_mesh_id: str, skin_binding_id: str) -> dict[str, Any]:
        record = self.database.asset(skeletal_mesh_id)
        if record is None or record.asset_type != "tc.skeletal_mesh":
            raise ValueError(f"Asset is not a Skeletal Mesh: {skeletal_mesh_id}")
        properties = self.set_properties(skeletal_mesh_id, {"skin_binding_id": str(skin_binding_id)})
        dependencies = [(value, kind) for value, kind in self.database.dependency_edges(skeletal_mesh_id) if kind != "skin_binding"]
        dependencies.append((str(skin_binding_id), "skin_binding"))
        self.database.set_dependencies(skeletal_mesh_id, dependencies)
        return properties

    def generate_character_lods(
        self,
        asset_id: str,
        bones: Iterable[Mapping[str, Any] | str],
        *,
        count: int = 4,
        preserve_bones: Iterable[str] = (),
    ) -> dict[str, Any]:
        lods = recommended_mesh_lods(count)
        bone_lods = generate_bone_lods(bones, count=len(lods), preserve_bones=preserve_bones)
        self.set_properties(asset_id, {"lods": lods, "bone_lods": bone_lods})
        return {"lods": lods, "bone_lods": bone_lods}

    def inspect_character_distance_lods(self, asset_id: str) -> dict[str, Any]:
        """Read distance thresholds and verify generated mesh files separately from profile metadata."""
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.skeletal_mesh":
            raise ValueError("Asset is not a Skeletal Mesh: " + asset_id)
        values = self.properties(asset_id)
        from .mesh_lod_readback import inspect_files
        rows, geometry_verified = inspect_files(self.project_root, values)
        issues = self.validate_character_asset(asset_id)
        profile_valid = bool(rows) and not any(row.get("severity") == "error" for row in issues)
        independent = False
        if geometry_verified and all(row["observed_joints"] for row in rows):
            skeleton = self.database.asset(str(values.get("skeleton_id") or ""))
            if skeleton and skeleton.asset_type == "tc.skeleton":
                bones = self.properties(skeleton.asset_id).get("bones") or []
                names = sorted(str(bone.get("name") or "") for bone in bones if isinstance(bone, dict))
                independent = len(names) == len(bones) and all(row["observed_joints"] == names for row in rows)
        return {"ok": profile_valid, "asset_id": asset_id, "lod_count": len(rows), "lods": rows,
                "geometry_verified": geometry_verified, "independent_geometry_verified": independent, "status": "generated_geometry" if geometry_verified else "profile_only",
                "issues": issues}

    def configure_character_distance_lods(self, asset_id: str, source_path: str | Path, *, lod_count: int = 4,
            triangle_ratios: Sequence[float] | None = None, screen_sizes: Sequence[float] | None = None,
            timeout: float = 300.0) -> dict[str, Any]:
        from .mesh_lod_publication import save

        params = dict(asset_id=asset_id, source_path=source_path, timeout=timeout,
                      lod_count=lod_count, triangle_ratios=triangle_ratios, screen_sizes=screen_sizes)
        save(self, "configure_character_distance_lods", params, generate_character_mesh_lods)
        return self.inspect_character_distance_lods(asset_id)

    def generate_mesh_lod_geometry(
        self,
        asset_id: str,
        source_path: str | Path,
        *,
        custom_lod_sources: Mapping[int, str | Path] | None = None,
        output_folder: str | Path = "Derived/CharacterLODs",
        include_animation: bool = False,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        from .mesh_lod_publication import save

        params = dict(asset_id=asset_id, source_path=source_path, timeout=timeout,
                      custom_lod_sources=custom_lod_sources, output_folder=output_folder, include_animation=include_animation)
        receipt = save(self, "generate_mesh_lod_geometry", params, generate_character_mesh_lods)
        return receipt

    def validate_character_asset(self, asset_id: str) -> list[dict[str, Any]]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type not in {"tc.skeleton", "tc.skeletal_mesh", "tc.skin_binding"}:
            raise ValueError(f"Asset is not a Skeleton, Skeletal Mesh, or Skin Binding: {asset_id}")
        validator = {"tc.skeleton": validate_skeleton_properties, "tc.skeletal_mesh": validate_character_lods, "tc.skin_binding": validate_skin_binding_properties}[record.asset_type]
        return [issue.__dict__.copy() for issue in validator(self.properties(asset_id))]

    def update_character_asset(
        self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False,
    ) -> dict[str, Any]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type not in {"tc.skeleton", "tc.skeletal_mesh", "tc.skin_binding"}:
            raise ValueError(f"Asset is not a Skeleton, Skeletal Mesh, or Skin Binding: {asset_id}")
        candidate = {} if replace else self.properties(asset_id)
        candidate.update(dict(values or {}))
        validator = {"tc.skeleton": validate_skeleton_properties, "tc.skeletal_mesh": validate_character_lods, "tc.skin_binding": validate_skin_binding_properties}[record.asset_type]
        errors = [item.message for item in validator(candidate) if item.severity == "error"]
        if errors:
            raise ValueError("Character asset has validation errors: " + "; ".join(errors))
        updated = self.set_properties(asset_id, candidate, replace=True)
        if record.asset_type == "tc.skin_binding":
            dependencies = []
            for key, kind in (("mesh_id", "skeletal_mesh"), ("skeleton_id", "skeleton")):
                reference = str(updated.get(key) or "")
                if reference and self.database.asset(reference) is not None:
                    dependencies.append((reference, kind))
            transfer_source = str(dict(updated.get("transfer") or {}).get("source_skin_binding_id") or "")
            if transfer_source and transfer_source != asset_id and self.database.asset(transfer_source) is not None:
                dependencies.append((transfer_source, "skin_transfer_source"))
            self.database.set_dependencies(asset_id, dependencies)
        return updated

    def cook_character_asset(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type not in {"tc.skeleton", "tc.skeletal_mesh", "tc.skin_binding"}:
            raise ValueError(f"Asset is not a Skeleton, Skeletal Mesh, or Skin Binding: {asset_id}")
        if record.asset_type == "tc.skin_binding":
            kind, extension, payload = "skin_binding_runtime", ".tcskinbin", compile_skin_binding_payload(
                self.properties(asset_id), platform=platform, quality=quality,
            )
        elif record.asset_type == "tc.skeletal_mesh":
            kind, extension, payload = "skeletal_mesh_plan", ".tcskmeshbin", compile_skeletal_mesh_plan(
                self.properties(asset_id), platform=platform, quality=quality,
            )
        else:
            kind, extension, payload = "skeleton_runtime", ".tcskeletonbin", compile_skeleton_payload(
                self.properties(asset_id), platform=platform, quality=quality,
            )
        return self.database.store_derived(
            asset_id, f"{kind}:{platform}:{quality}", payload,
            metadata={"platform": platform, "quality": quality}, extension=extension,
        )

    def create_cloth(
        self,
        name: str,
        *,
        source_mesh_id: str,
        skin_binding_id: str,
        fabric_material_id: str = "",
        vertex_count: int | None = None,
        fixed_vertices: Iterable[int] = (),
        transition_vertices: Mapping[int, float] | None = None,
        folder: str | Path = "Assets/Cloth",
    ):
        properties: dict[str, Any] = {
            "source_mesh_id": str(source_mesh_id),
            "skin_binding_id": str(skin_binding_id),
            "fabric_material_id": str(fabric_material_id),
            "preserve_imported_skinning": True,
        }
        if vertex_count is not None:
            properties["property_maps"] = automatic_cloth_maps(
                vertex_count,
                fixed_vertices=fixed_vertices,
                transition_vertices=transition_vertices,
            ).property_maps
        receipt = self.assets.create_asset("tc.cloth", name, folder=folder, properties=properties)
        dependencies = [(str(source_mesh_id), "source_mesh"), (str(skin_binding_id), "skin_binding")]
        if fabric_material_id:
            dependencies.append((str(fabric_material_id), "fabric_material"))
        self.database.set_dependencies(receipt.asset_id, dependencies)
        return receipt

    def auto_setup_cloth(
        self,
        asset_id: str,
        vertex_count: int,
        *,
        fixed_vertices: Iterable[int] = (),
        transition_vertices: Mapping[int, float] | None = None,
        max_distance: float = 1.0,
    ) -> dict[str, Any]:
        receipt = automatic_cloth_maps(
            vertex_count,
            fixed_vertices=fixed_vertices,
            transition_vertices=transition_vertices,
            max_distance=max_distance,
        )
        self.set_properties(asset_id, {"property_maps": receipt.property_maps, "preserve_imported_skinning": True})
        return receipt.to_dict()

    def set_cloth_map(self, asset_id: str, map_name: str, values: Sequence[float]) -> dict[str, Any]:
        name = str(map_name).strip().casefold()
        if name not in CLOTH_MAPS:
            raise KeyError(f"Unknown cloth map: {map_name}")
        properties = self.properties(asset_id)
        maps = dict(properties.get("property_maps") or {})
        maps[name] = [float(value) for value in values]
        return self.set_properties(asset_id, {"property_maps": maps, "preserve_imported_skinning": True})

    def validate_cloth(self, asset_id: str, *, vertex_count: int | None = None) -> list[dict[str, Any]]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.cloth":
            raise ValueError(f"Asset is not a cloth asset: {asset_id}")
        return [issue.__dict__.copy() for issue in validate_cloth_properties(self.properties(asset_id), vertex_count=vertex_count)]

    def cook_cloth(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.cloth":
            raise ValueError(f"Asset is not a cloth asset: {asset_id}")
        payload = compile_cloth_payload(self.properties(asset_id), platform=platform, quality=quality)
        return self.database.store_derived(
            asset_id,
            f"cloth_runtime:{platform}:{quality}",
            payload,
            metadata={"platform": platform, "quality": quality, "preserved_imported_skinning": True},
            extension=".tcclothbin",
        )

    def _skeleton_joints(self, skeleton_id: str) -> dict[str, dict[str, Any]]:
        skeleton = self.database.asset(skeleton_id)
        if not skeleton or skeleton.asset_type != "tc.skeleton":
            raise ValueError("A registered skeleton is required")
        joints = {}
        for bone in self.properties(skeleton_id).get("bones", []):
            name = str(bone.get("name") or bone.get("id") or "")
            if not name or name in joints:
                raise ValueError("A physics skeleton needs distinct named bones")
            joint = dict(bone, parent_id=bone.get("parent_id") or bone.get("parent") or "")
            translation = bone.get("translation")
            if translation is not None and not joint.get("local_matrix"):
                if len(translation) != 3:
                    raise ValueError("Expected three local bone translation coordinates")
                joint["local_matrix"] = [1,0,0,0, 0,1,0,0, 0,0,1,0, *translation,1]
            joints[name] = joint
        if not joints or any(j["parent_id"] and j["parent_id"] not in joints for j in joints.values()):
            raise ValueError("Missing physics skeleton or parent bone")
        return joints

    def create_physics_asset(
        self,
        name: str,
        *,
        skeleton_id: str,
        skeletal_mesh_id: str = "",
        preset: str = "balanced",
        folder: str | Path = "Assets/Physics",
    ):
        receipt = self.assets.create_asset("tc.physics_asset", name, folder=folder, properties={
            "skeleton_id": str(skeleton_id), "skeletal_mesh_id": str(skeletal_mesh_id), "preset": str(preset),
        })
        dependencies = [(str(skeleton_id), "skeleton")]
        if skeletal_mesh_id:
            dependencies.append((str(skeletal_mesh_id), "skeletal_mesh"))
        self.database.set_dependencies(receipt.asset_id, dependencies)
        return receipt

    def auto_setup_physics_asset(
        self,
        asset_id: str,
        joints: Mapping[str, Mapping[str, Any]],
        *,
        root_joint: str = "",
        preset: str | None = None,
        include_leaf_joints: bool = False,
        joint_selection: str = "auto",
        include_joints: Iterable[str] = (),
        exclude_joints: Iterable[str] = (),
    ) -> dict[str, Any]:
        properties = self.properties(asset_id)
        receipt = automatic_physics_asset(
            joints, root_joint=root_joint,
            preset=str(preset or properties.get("preset") or "balanced"),
            include_leaf_joints=include_leaf_joints,
            joint_selection=joint_selection, include_joints=include_joints, exclude_joints=exclude_joints,
        )
        self.set_properties(asset_id, {
            "bodies": receipt.bodies,
            "constraints": receipt.constraints,
            "animation_binding": receipt.animation_binding,
            "preset": str(preset or properties.get("preset") or "balanced"),
        })
        return receipt.to_dict()

    def physics_bodies(self, asset_id: str) -> tuple[dict[str, Any], ...]:
        """List editable bodies in a native character Physics Asset."""
        self._require_physics_asset(asset_id)
        return tuple(deepcopy(dict(row)) for row in self.properties(asset_id).get("bodies") or ())

    def physics_constraints(self, asset_id: str) -> tuple[dict[str, Any], ...]:
        """List editable constraints in a native character Physics Asset."""
        self._require_physics_asset(asset_id)
        return tuple(deepcopy(dict(row)) for row in self.properties(asset_id).get("constraints") or ())

    def add_physics_body(
        self, asset_id: str, bone_name: str, *, body_id: str = "", shape: str = "capsule",
        mass: float = 1.0, collider: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Add a validated rigid body and collider for one skeleton bone."""
        self._require_physics_asset(asset_id)
        values = self.properties(asset_id)
        bodies = [deepcopy(dict(row)) for row in values.get("bodies") or ()]
        stable_id = str(body_id or f"Body::{bone_name}")
        if any(stable_id == str(row.get("id") or "") for row in bodies):
            raise ValueError(f"Physics body already exists: {stable_id}")
        if any(str(bone_name) == str(row.get("bone") or "") for row in bodies):
            raise ValueError(f"Bone already has a Physics Asset body: {bone_name}")
        collider_values = {"shape": str(shape).casefold(), **deepcopy(dict(collider or {}))}
        body = {
            "id": stable_id, "bone": str(bone_name),
            "transform": {"translation": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0]},
            "rigid_body": {"mass": float(mass), "linear_damping": 0.08, "angular_damping": 0.18},
            "collider": collider_values,
            "physical_animation": {"joint_id": str(bone_name), "pose_drive_strength": 0.8},
        }
        bodies.append(body)
        values["bodies"] = bodies
        self._save_valid_physics_asset(asset_id, values)
        return deepcopy(body)

    def add_physics_asset_constraint(
        self, asset_id: str, first_body: str, second_body: str, *, constraint_id: str = "",
        preset: str = "ragdoll", settings: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Connect two existing Physics Asset bodies with validated limits and drives."""
        self._require_physics_asset(asset_id)
        values = self.properties(asset_id)
        body_ids = {str(dict(row).get("id") or "") for row in values.get("bodies") or ()}
        missing = [body for body in (first_body, second_body) if str(body) not in body_ids]
        if missing:
            raise ValueError("Unknown Physics Asset body: " + ", ".join(missing))
        constraints = [deepcopy(dict(row)) for row in values.get("constraints") or ()]
        stable_id = str(constraint_id or f"{first_body}::{second_body}")
        if any(stable_id == str(row.get("id") or "") for row in constraints):
            raise ValueError(f"Physics constraint already exists: {stable_id}")
        constraint = constraint_from_preset(
            preset, constraint_id=stable_id, first_body=str(first_body), second_body=str(second_body),
            settings=settings,
        )
        constraints.append(constraint)
        values["constraints"] = constraints
        self._save_valid_physics_asset(asset_id, values)
        return deepcopy(constraint)

    def set_physics_body_property(
        self, asset_id: str, body_id: str, property_name: str, value: Any,
    ) -> dict[str, Any]:
        """Set one unambiguous body, collider, or physical-animation property."""
        values = self.properties(asset_id)
        bodies = [deepcopy(dict(row)) for row in values.get("bodies") or ()]
        body = next((row for row in bodies if str(row.get("id") or "") == str(body_id)), None)
        if body is None:
            raise KeyError(f"Unknown Physics Asset body: {body_id}")
        _set_unambiguous_property(body, property_name, value)
        values["bodies"] = bodies
        self._save_valid_physics_asset(asset_id, values)
        return deepcopy(body)

    def set_physics_constraint_property(
        self, asset_id: str, constraint_id: str, property_name: str, value: Any,
    ) -> dict[str, Any]:
        """Set one unambiguous constraint limit, drive, damping, or collision property."""
        values = self.properties(asset_id)
        constraints = [deepcopy(dict(row)) for row in values.get("constraints") or ()]
        constraint = next((row for row in constraints if str(row.get("id") or "") == str(constraint_id)), None)
        if constraint is None:
            raise KeyError(f"Unknown Physics Asset constraint: {constraint_id}")
        _set_unambiguous_property(constraint, property_name, value)
        values["constraints"] = constraints
        self._save_valid_physics_asset(asset_id, values)
        return deepcopy(constraint)

    def add_physics_profile(
        self, asset_id: str, profile_name: str, profile_type: str, *, values: Mapping[str, Any] | None = None,
        assign_all: bool = False,
    ) -> dict[str, Any]:
        """Add a named physical-animation or constraint profile."""
        authored = self.properties(asset_id)
        profiles = deepcopy(dict(authored.get("profiles") or {}))
        group = deepcopy(dict(profiles.get(str(profile_type)) or {}))
        if str(profile_name) in group:
            raise ValueError(f"Physics profile already exists: {profile_name}")
        group[str(profile_name)] = {**deepcopy(dict(values or {})), "assign_all": bool(assign_all)}
        profiles[str(profile_type)] = group
        authored["profiles"] = profiles
        self._save_valid_physics_asset(asset_id, authored)
        return {"profile_name": str(profile_name), "profile_type": str(profile_type), **group[str(profile_name)]}

    def set_physics_profile_property(
        self, asset_id: str, profile_name: str, profile_type: str, property_name: str, value: Any,
    ) -> dict[str, Any]:
        """Set one property on an existing named Physics Asset profile."""
        authored = self.properties(asset_id)
        profiles = deepcopy(dict(authored.get("profiles") or {}))
        group = deepcopy(dict(profiles.get(str(profile_type)) or {}))
        if str(profile_name) not in group:
            raise KeyError(f"Unknown Physics Asset profile: {profile_name}")
        profile = deepcopy(dict(group[str(profile_name)]))
        profile[str(property_name)] = deepcopy(value)
        group[str(profile_name)] = profile; profiles[str(profile_type)] = group; authored["profiles"] = profiles
        self._save_valid_physics_asset(asset_id, authored)
        return {"profile_name": str(profile_name), "profile_type": str(profile_type), **profile}

    def remove_physics_profile(self, asset_id: str, profile_name: str, profile_type: str) -> bool:
        """Remove an existing named Physics Asset profile."""
        authored = self.properties(asset_id)
        profiles = deepcopy(dict(authored.get("profiles") or {}))
        group = deepcopy(dict(profiles.get(str(profile_type)) or {}))
        removed = group.pop(str(profile_name), None) is not None
        if not removed:
            return False
        profiles[str(profile_type)] = group; authored["profiles"] = profiles
        self._save_valid_physics_asset(asset_id, authored)
        return True

    def _require_physics_asset(self, asset_id: str) -> None:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type != "tc.physics_asset":
            raise ValueError(f"Asset is not a character Physics Asset: {asset_id}")

    def _save_valid_physics_asset(self, asset_id: str, values: Mapping[str, Any]) -> None:
        self._require_physics_asset(asset_id)
        issues = validate_physics_asset_properties(values)
        errors = [issue.message for issue in issues if issue.severity == "error"]
        if errors:
            raise ValueError("Invalid Physics Asset edit: " + "; ".join(errors))
        self.set_properties(asset_id, values, replace=True)

    def create_physics_constraint(
        self,
        name: str,
        *,
        first_body: str,
        second_body: str,
        preset: str = "weld",
        settings: Mapping[str, Any] | None = None,
        folder: str | Path = "Assets/Physics",
    ):
        joint = constraint_from_preset(
            preset, constraint_id=name, first_body=first_body, second_body=second_body, settings=settings,
        )
        return self.assets.create_asset("tc.physics_constraint", name, folder=folder, properties={
            "constraint_id": name, "first_body": first_body, "second_body": second_body,
            "preset": preset, "joint": joint,
        })

    def validate_physics(self, asset_id: str) -> list[dict[str, Any]]:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type not in {"tc.physics_asset", "tc.physics_constraint"}:
            raise ValueError(f"Asset is not a character physics asset or constraint: {asset_id}")
        validator = validate_physics_asset_properties if record.asset_type == "tc.physics_asset" else validate_constraint_properties
        return [issue.__dict__.copy() for issue in validator(self.properties(asset_id))]

    def cook_physics(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self.database.asset(asset_id)
        if record is None or record.asset_type not in {"tc.physics_asset", "tc.physics_constraint"}:
            raise ValueError(f"Asset is not a character physics asset or constraint: {asset_id}")
        compiler = compile_physics_asset_payload if record.asset_type == "tc.physics_asset" else compile_constraint_payload
        kind = "physics_asset_runtime" if record.asset_type == "tc.physics_asset" else "physics_constraint_runtime"
        return self.database.store_derived(
            asset_id, f"{kind}:{platform}:{quality}",
            compiler(self.properties(asset_id), platform=platform, quality=quality),
            metadata={"platform": platform, "quality": quality}, extension=".tcphysicsbin",
        )

    def create_runtime_physics_joint(
        self, runtime_world: MutableMapping[str, Any], joint_id: str, first: str, second: str,
        *, joint_type: str = "fixed", preset: str = "", settings: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return create_physics_joint(runtime_world, joint_id, first, second, joint_type=joint_type,
                                    preset=preset, settings=settings)

    def edit_runtime_physics_joints(
        self, runtime_world: MutableMapping[str, Any], joint_ids: Iterable[str], changes: Mapping[str, Any],
    ) -> int:
        editor = PhysicsJointEditorModel(runtime_world); editor.selected_ids = [str(value) for value in joint_ids]
        return editor.edit_selected(dict(changes))

    def remove_runtime_physics_joint(self, runtime_world: MutableMapping[str, Any], joint_id: str) -> bool:
        return remove_physics_joint(runtime_world, joint_id)

    def generate_runtime_ragdoll(
        self, rig_graph: Any, runtime_world: dict[str, Any], *, root_joint: str = "",
        density: float = 985.0, include_leaf_joints: bool = False, actor: str = "",
        joint_selection: str = "auto", include_joints: Iterable[str] = (), exclude_joints: Iterable[str] = (),
    ) -> dict[str, Any]:
        return generate_ragdoll(
            rig_graph, runtime_world, root_joint=root_joint, density=density,
            include_leaf_joints=include_leaf_joints, actor=actor, joint_selection=joint_selection,
            include_joints=include_joints, exclude_joints=exclude_joints,
        )

    def build_physics_stress_scene(self, scenario: str, *, count: int = 1000) -> dict[str, Any]:
        world = build_physics_stress_scene(scenario, count)
        return {"world": world, "audit": audit_physics_stress_scene(world)}

    def create_runtime_soft_body(
        self, vertices: Iterable[Sequence[float]], faces: Iterable[Sequence[int]], *,
        material: str = "jello", pinned_vertices: Iterable[int] = (), volume_compliance: float = 2.0e-7,
    ) -> Any:
        return create_soft_body_from_geometry(
            (tuple(map(float, point[:3])) for point in vertices),
            (tuple(map(int, face)) for face in faces), material=material,
            pinned_vertices=pinned_vertices, volume_compliance=volume_compliance,
        )

    def create_ocean_surface(
        self, preset: str = "open_ocean", *, seed: int = 1, wave_count: int = 12,
        controls: Mapping[str, float] | None = None,
    ) -> OceanSurface:
        return create_ocean_surface(preset, seed=seed, wave_count=wave_count, **dict(controls or {}))

    def sample_ocean_surface(self, ocean: OceanSurface, x: float, z: float, *, time_seconds: float | None = None) -> dict[str, Any]:
        return ocean.sample(x, z, time_seconds).to_dict()

    def generate_ocean_patch(
        self, ocean: OceanSurface, *, center: Sequence[float] = (0.0, 0.0),
        size: float = 20.0, rows: int = 32, columns: int = 32,
    ) -> dict[str, Any]:
        return ocean.mesh_patch(center=(float(center[0]), float(center[1])), size=size, rows=rows, columns=columns)

    def add_ocean_wake(
        self, ocean: OceanSurface, position: Sequence[float], velocity: Sequence[float], *,
        radius: float = 1.0, strength: float = 0.25, lifetime: float = 6.0,
    ) -> dict[str, Any]:
        return ocean.add_wake(
            (float(position[0]), float(position[1])), (float(velocity[0]), float(velocity[1])),
            radius=radius, strength=strength, lifetime=lifetime,
        ).__dict__.copy()

    def cook(self, asset_ids: Iterable[str], *, platform: str = "desktop", quality: str = "high") -> AssetCookReceipt:
        roots = tuple(dict.fromkeys(str(value) for value in asset_ids))
        for asset_id in self.database.dependency_closure(roots):
            record = self.database.asset(asset_id)
            if record is not None and record.asset_type == "tc.cloth":
                self.cook_cloth(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type in {"tc.physics_asset", "tc.physics_constraint"}:
                self.cook_physics(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type in {"tc.skeletal_mesh", "tc.skin_binding"}:
                self.cook_character_asset(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type in {"tc.control_rig", "tc.ik_rig", "tc.ik_retargeter"} | RIG_ASSET_TYPES:
                self.cook_rig_asset(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type == "tc.geometry_optimization_profile":
                self.cook_geometry_optimization(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type in {"tc.groom", "tc.groom_binding", "tc.hair_material"}:
                self.cook_groom(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type in {"tc.animation_clip", "tc.blend_space", "tc.animation_mask", "tc.animation_controller"}:
                # Legacy template locomotion controllers are migrated in-memory by the animation service.
                self.cook_animation_asset(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type == "tc.effect_system":
                self.cook_effect_system(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type in AUDIO_ASSET_TYPES:
                self.cook_audio_asset(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type in GAMEPLAY_FOUNDATION_TYPES:
                self.cook_gameplay_foundation_asset(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type == "tc.gameplay_class":
                self.compile_gameplay_class(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type in BEHAVIOR_GRAPH_TYPES:
                self.cook_behavior_graph(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type == "tc.image_project":
                self.cook_image_project(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type in WORLD_ASSET_TYPES:
                self.compile_world_asset(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type == "tc.procedural_graph":
                self.cook_procedural_graph(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type == "tc.prefab":
                self.cook_prefab(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type == "tc.ui_document":
                self.cook_ui_document(asset_id, platform=platform, quality=quality)
            elif record is not None and record.asset_type in {"tc.material", "tc.material_instance"}:
                self.cook_material(asset_id, platform=platform, quality=quality)
        return self.production.cook_manifest(roots, platform=platform, quality=quality)

    def undo_last_editor_operation(self, undo_token: str = "latest") -> dict[str, Any]:
        """Undo a validated native editor operation from its persistent checkpoint."""
        from tech_connector.game_engine.integration.native_editor_undo_service import (
            NativeEditorUndoJournal,
        )

        return NativeEditorUndoJournal(self.project_root, self.database).undo(
            str(undo_token or "latest")
        )

    def redo_last_editor_operation(self, undo_token: str = "latest") -> dict[str, Any]:
        """Redo a native editor operation that was restored from its checkpoint."""
        from tech_connector.game_engine.integration.native_editor_undo_service import (
            NativeEditorUndoJournal,
        )

        return NativeEditorUndoJournal(self.project_root, self.database).redo(
            str(undo_token or "latest")
        )

    def project_snapshot(self) -> dict[str, Any]:
        """Capture a bounded native project/asset inventory for prompt context."""
        assets = self.database.list_assets(status="ready")
        by_type: dict[str, int] = {}
        rows = []
        for record in assets:
            by_type[record.asset_type] = by_type.get(record.asset_type, 0) + 1
            rows.append({
                "asset_id": record.asset_id, "asset_type": record.asset_type,
                "source_path": str(record.source_path), "revision": record.revision,
                "dependencies": [
                    {"asset_id": dependency, "kind": kind}
                    for dependency, kind in self.database.dependency_edges(record.asset_id)
                ],
            })
        return {
            "schema": "tech_connector.project_snapshot.v1", "project_root": str(self.project_root),
            "asset_count": len(rows), "asset_types": dict(sorted(by_type.items())), "assets": rows,
            "read_only": True,
        }

    def debug_project(self, *, asset_ids: Sequence[str] = (), maximum_issues: int = 500) -> dict[str, Any]:
        """Validate project assets and return bounded, source-linked diagnostics."""
        selected = set(str(value) for value in asset_ids)
        records = [row for row in self.database.list_assets(status="ready") if not selected or row.asset_id in selected]
        issues = []
        for record in records:
            try:
                validation = self.assets.validate_asset(record.asset_id)
                for item in validation.issues:
                    issues.append({
                        "asset_id": record.asset_id, "source_path": str(record.source_path),
                        "severity": item.severity, "code": item.code, "message": item.message,
                    })
                    if len(issues) >= int(maximum_issues): break
            except Exception as exc:
                issues.append({"asset_id": record.asset_id, "source_path": str(record.source_path),
                               "severity": "error", "code": "validation_failed", "message": str(exc)})
            if len(issues) >= int(maximum_issues): break
        return {
            "schema": "tech_connector.project_debug.v1", "asset_count": len(records),
            "issue_count": len(issues), "errors": sum(row["severity"] == "error" for row in issues),
            "issues": issues, "truncated": len(issues) >= int(maximum_issues), "read_only": True,
        }

    def find_project_references(self, target_name: str) -> tuple[dict[str, Any], ...]:
        """Find exact symbol/property values and asset IDs across native authored JSON."""
        return find_asset_references(self.database, target_name)

    def rename_project_symbol(
        self, old_name: str, new_name: str, *, asset_ids: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Rename an exact authored symbol across JSON assets with all-file rollback."""
        return rename_asset_references(
            self.database, old_name, new_name, asset_ids=asset_ids,
            write_payload=self._write_payload, validate_asset=self.assets.validate_asset,
        )

    def read_project_log_errors(
        self, *, maximum_files: int = 10, maximum_lines: int = 500,
    ) -> dict[str, Any]:
        """Read bounded error/fatal/exception lines from native project log folders."""
        candidates: list[Path] = []
        for folder in (self.project_root / ".tech_connector" / "logs", self.project_root / "Saved" / "Logs", self.project_root / "Logs"):
            if folder.is_dir(): candidates.extend(path for path in folder.rglob("*") if path.is_file() and path.suffix.casefold() in {".log", ".txt"})
        files = sorted(candidates, key=lambda path: path.stat().st_mtime_ns, reverse=True)[:max(0, int(maximum_files))]
        rows = []
        pattern = re.compile(r"\b(error|fatal|exception|traceback|assert(?:ion)?)\b", re.IGNORECASE)
        for path in files:
            try: lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, int(maximum_lines)):]
            except OSError: continue
            for index, line in enumerate(lines, start=max(1, len(lines) - int(maximum_lines) + 1)):
                if pattern.search(line): rows.append({"path": str(path), "line": index, "text": line[:2000]})
        return {"files_scanned": [str(path) for path in files], "error_count": len(rows), "errors": rows, "read_only": True}

    def open_native_asset(self, asset_id: str) -> dict[str, Any]:
        """Queue a verified asset-editor handoff to the live native workspace."""
        if self.database.asset(str(asset_id)) is None: raise KeyError(f"Unknown asset: {asset_id}")
        from tech_connector.game_engine.integration.editor_navigation_request_service import EditorNavigationRequestService
        return EditorNavigationRequestService(self.project_root).enqueue("open_asset", {"asset_id": str(asset_id)})

    def load_native_level(self, asset_id: str) -> dict[str, Any]:
        """Queue a verified Level load in the live native workspace."""
        record = self.database.asset(str(asset_id))
        if record is None or record.asset_type != "tc.level": raise ValueError(f"Level is unavailable: {asset_id}")
        from tech_connector.game_engine.integration.editor_navigation_request_service import EditorNavigationRequestService
        return EditorNavigationRequestService(self.project_root).enqueue("load_level", {"asset_id": record.asset_id})

    def open_native_content_browser(self, folder_path: str = "Assets") -> dict[str, Any]:
        """Queue Content Browser focus at a project-relative folder."""
        from tech_connector.game_engine.integration.editor_navigation_request_service import EditorNavigationRequestService
        return EditorNavigationRequestService(self.project_root).enqueue("open_content_browser", {"folder_path": str(folder_path)})

    def open_native_window(self, window_name: str) -> dict[str, Any]:
        """Queue a known native editor dock/window to be shown and focused."""
        from tech_connector.game_engine.integration.editor_navigation_request_service import EditorNavigationRequestService
        return EditorNavigationRequestService(self.project_root).enqueue("open_window", {"window_name": str(window_name)})

    def open_native_graph(self, asset_id: str, graph_name: str = "Event Graph") -> dict[str, Any]:
        """Queue an asset editor handoff directly to a named graph page."""
        if self.database.asset(str(asset_id)) is None: raise KeyError(f"Unknown asset: {asset_id}")
        from tech_connector.game_engine.integration.editor_navigation_request_service import EditorNavigationRequestService
        return EditorNavigationRequestService(self.project_root).enqueue("open_graph", {"asset_id": str(asset_id), "graph_name": str(graph_name)})

    def open_native_function(self, asset_id: str, function_name: str) -> dict[str, Any]:
        """Queue a gameplay-class editor handoff selecting an exact function row."""
        values = self.gameplay_classes.properties(asset_id)
        if str(function_name) not in {str(row.get("name") or "") for row in values.get("functions") or () if isinstance(row, Mapping)}:
            raise KeyError(f"Unknown gameplay function: {function_name}")
        from tech_connector.game_engine.integration.editor_navigation_request_service import EditorNavigationRequestService
        return EditorNavigationRequestService(self.project_root).enqueue("open_function", {"asset_id": str(asset_id), "function_name": str(function_name)})

    def create_world_collaboration_session(self, name: str, owner_name: str) -> dict[str, Any]:
        """Create a persistent multi-user world-authoring session for this project."""
        from tech_connector.game_engine.authoring.world_collaboration_service import WorldCollaborationService
        return WorldCollaborationService(self.project_root).create_session(name, owner_name)

    def join_world_collaboration_session(
        self, session_id: str, display_name: str, *, participant_id: str = "",
    ) -> dict[str, Any]:
        """Join or reconnect to the project's active world-authoring session."""
        from tech_connector.game_engine.authoring.world_collaboration_service import WorldCollaborationService
        return WorldCollaborationService(self.project_root).join_session(
            session_id, display_name, participant_id=participant_id,
        )

    def world_collaboration_snapshot(self, session_id: str) -> dict[str, Any]:
        """Inspect shared objects, participants, locks, revisions, and transaction history."""
        from tech_connector.game_engine.authoring.world_collaboration_service import WorldCollaborationService
        return WorldCollaborationService(self.project_root).snapshot(session_id)

    def acquire_world_collaboration_lock(
        self, session_id: str, participant_id: str, target_id: str,
    ) -> dict[str, Any]:
        """Acquire an actor, asset, cell, or data-layer lock before a shared edit."""
        from tech_connector.game_engine.authoring.world_collaboration_service import WorldCollaborationService
        return WorldCollaborationService(self.project_root).acquire_lock(
            session_id, participant_id, target_id,
        )

    def release_world_collaboration_lock(
        self, session_id: str, participant_id: str, target_id: str,
    ) -> dict[str, Any]:
        """Release a shared world-authoring target lock owned by the participant."""
        from tech_connector.game_engine.authoring.world_collaboration_service import WorldCollaborationService
        return WorldCollaborationService(self.project_root).release_lock(
            session_id, participant_id, target_id,
        )

    def submit_world_collaboration_transaction(
        self, session_id: str, participant_id: str, operations: Iterable[Mapping[str, Any]], *,
        base_revision: int, summary: str = "Shared world edit", require_locks: bool = False,
    ) -> dict[str, Any]:
        """Atomically merge a conflict-checked multi-user world edit."""
        from tech_connector.game_engine.authoring.world_collaboration_service import WorldCollaborationService
        return WorldCollaborationService(self.project_root).submit_transaction(
            session_id, participant_id, operations, base_revision=base_revision,
            summary=summary, require_locks=require_locks,
        )

    def undo_world_collaboration_transaction(
        self, session_id: str, participant_id: str, transaction_id: str,
    ) -> dict[str, Any]:
        """Safely undo a shared transaction only when its fields remain unchanged."""
        from tech_connector.game_engine.authoring.world_collaboration_service import WorldCollaborationService
        return WorldCollaborationService(self.project_root).undo_transaction(
            session_id, participant_id, transaction_id,
        )

    def checkpoint_world_collaboration(
        self, session_id: str, participant_id: str, name: str,
    ) -> dict[str, Any]:
        """Write an inspectable immutable checkpoint of the shared world state."""
        from tech_connector.game_engine.authoring.world_collaboration_service import WorldCollaborationService
        return WorldCollaborationService(self.project_root).write_checkpoint(
            session_id, participant_id, name,
        )

    @staticmethod
    def capability_contract() -> dict[str, Any]:
        return {
            "schema": "tech_connector.editor_python_api.v1",
            # Raw byte buffers have no JSON transport. Publish their names
            # separately so callers never send them to a remote editor.
            "in_process_methods": ["character_glb_bytes", "figure_glb_bytes"],
            "platform_operations": ["build_runtime_player", "build_android_debug_apk", "build_android_debug_app_bundle", "qualify_android_runtime", "qualify_android_apk", "qualify_android_app_bundle", "qualify_web_runtime", "qualify_web_browser_matrix", "assess_runtime_platform_matrix"],
            "asset_operations": ["create_asset", "import_asset", "reimport_asset", "properties", "set_properties", "add_asset_array_reference", "remove_asset_array_reference", "cook", "export_assets", "asset_conversion_coverage", "asset_dependency_graph", "plan_asset_reference_replacement", "replace_asset_references", "plan_bulk_asset_operation", "execute_bulk_asset_operation"],
            "source_operations": ["ingest_source_asset", "create_source_reference", "create_source_dependency_manifest", "create_source_variant_set", "create_dcc_publish_package", "validate_source_asset", "cook_source_asset"],
            "pipeline_operations": ["create_pipeline_asset", "get_pipeline_asset", "update_pipeline_asset", "validate_pipeline_asset", "cook_pipeline_asset", "execute_pipeline_asset"],
            "rendering_operations": ["create_rendering_asset", "get_rendering_asset", "update_rendering_asset", "validate_rendering_asset", "cook_rendering_asset", "execute_rendering_asset"],
            "animation_production_operations": ["create_animation_production_asset", "get_animation_production_asset", "update_animation_production_asset", "validate_animation_production_asset", "execute_animation_production_asset", "cook_animation_production_asset", "create_motion_matching_schema", "add_motion_matching_schema_channel", "create_motion_matching_database", "inspect_motion_matching_database", "add_motion_matching_animation", "remove_motion_matching_animation", "add_motion_matching_state_animations", "set_motion_matching_database_property"],
            "scientific_simulation_operations": [
                "available_scientific_simulations", "create_scientific_simulation", "inspect_scientific_simulation",
                "update_scientific_simulation", "evaluate_scientific_simulation",
                "scientific_volume_from_mesh", "bake_scientific_volume", "set_volume_appearance",
                "set_wave_surface", "sample_wave_surface", "place_mesh_effect",
            ],
            "simulation_asset_operations": ["create_simulation_asset", "ingest_simulation_products", "get_simulation_asset", "update_simulation_asset", "validate_simulation_asset", "cook_simulation_asset", "execute_simulation_asset", "gpu_compute_capabilities"],
            "physics_product_operations": ["create_physics_product", "get_physics_product", "update_physics_product", "validate_physics_product", "cook_physics_product", "execute_physics_product"],
            "gameplay_system_operations": ["create_gameplay_system_asset", "create_combat_damage_profile", "configure_combat_body_zone", "generate_combat_hit_volumes", "preview_combat_hit_volumes", "configure_combat_hit_reaction", "set_combat_gore_mode", "preview_combat_hit", "create_item_definition", "create_inventory_definition", "assign_inventory_slot", "clear_inventory_slot", "swap_inventory_slots", "get_gameplay_system_asset", "update_gameplay_system_asset", "validate_gameplay_system_asset", "author_behavior_wait_graph", "author_behavior_task_graph", "preview_gameplay_system_asset", "execute_gameplay_system_asset", "cook_gameplay_system_asset"],
            "inventory_operations": ["create_item_definition", "create_inventory_definition", "assign_inventory_slot", "clear_inventory_slot", "swap_inventory_slots", "get_gameplay_system_asset", "update_gameplay_system_asset", "validate_gameplay_system_asset", "preview_gameplay_system_asset", "execute_gameplay_system_asset", "cook_gameplay_system_asset"],
            "ui_2d_asset_operations": ["create_ui_2d_asset", "get_ui_2d_asset", "update_ui_2d_asset", "validate_ui_2d_asset", "preview_ui_2d_asset", "cook_ui_2d_asset", "execute_ui_2d_asset"],
            "audio_production_operations": ["create_audio_production_asset", "get_audio_production_asset", "update_audio_production_asset", "validate_audio_production_asset", "preview_audio_production_asset", "cook_audio_production_asset", "execute_audio_production_asset"],
            "media_production_operations": ["create_media_production_asset", "get_media_production_asset", "update_media_production_asset", "validate_media_production_asset", "preview_media_production_asset", "cook_media_production_asset", "execute_media_production_asset"],
            "canonical_geometry_operations": ["create_canonical_geometry", "get_canonical_geometry", "update_canonical_geometry", "validate_canonical_geometry", "cook_canonical_geometry", "execute_canonical_geometry"],
            "static_mesh_runtime_operations": ["inspect_static_mesh_runtime", "cook_static_mesh_runtime", "execute_static_mesh_runtime"],
            "figure_operations": ["preview_character_rig", "evaluate_character_pose", "match_character_limb",
                                  "build_figure", "inspect_figure", "preview_figure_rig", "inspect_character_template", "inspect_3d_generation_options"],
            "video_runtime_operations": ["inspect_video_runtime", "cook_video_runtime", "execute_video_runtime"],
            "font_runtime_operations": ["inspect_font_runtime", "cook_font_runtime", "execute_font_runtime"],
            "game_project_discovery_operations": ["available_game_project_name", "game_project_name_availability", "get_device_template_target_contract", "qualify_device_template_matrix", "list_native_maps"],
            "input_authoring_operations": ["create_input_action", "add_input_mapping"],
            "gameplay_reflection_operations": ["add_gameplay_custom_events", "add_gameplay_import_variables", "inspect_asset_reflection", "inspect_saved_assignment", "inspect_saved_edit", "inspect_persisted_properties", "inspect_authored_asset", "inspect_cooked_product", "inspect_array_reference", "inspect_saved_member", "inspect_collection_entry", "inspect_data_table"],
            "rigging_facial_operations": ["preview_pose_reader", "build_facial_dcc_application_plan", "build_facial_dcc_transfer_package", "build_modular_fk_control_rig", "calibrate_facial_corrective_joint_rig", "character_surface_material_profile", "compile_character_surface_bindings", "compile_facial_evaluation_plan", "create_character_surface_materials", "create_control_rig_from_asset", "create_facs_facial_rig", "create_ik_retargeter_from_template", "create_pose_space_deformer", "create_verified_ik_rig", "create_viseme_curves", "evaluate_character_surface_material_profile", "evaluate_eye_gaze_controls", "evaluate_eye_pupil_adaptation", "evaluate_facial_corrective_joint_rig", "evaluate_facial_performance", "evaluate_facial_wrinkles", "evaluate_facs_facial_rig", "evaluate_pose_space_deformer", "evaluate_viseme_curves", "facial_corrective_joint_catalog", "facial_expression_controls", "facs_control_catalog", "facs_transfer_contract", "inspect_bone_hierarchy", "inspect_ik_retargeter", "inspect_ik_rig", "inspect_retarget_asset", "inspect_skeletal_bones", "inspect_skeletal_sockets", "list_skeletal_import_targets", "plan_character_surface_bindings", "qualify_action_motion_facial", "resolve_character_surface_material_lod", "resolve_facial_control_interactions", "solve_eye_gaze", "solve_tongue", "solve_tongue_oral_contact", "validate_character_surface_bindings", "validate_character_surface_material_profile", "validate_facial_dcc_transfer_package", "verify_facial_dcc_readback"],
            "advanced_material_operations": ["create_material_from_spec", "create_parameterized_pbr_material"],
            "sound_inspection_operations": ["inspect_sound_cue"],
            "physics_profile_operations": ["list_physics_profiles"],
            "distributed_network_operations": ["create_distributed_network_host_receipt", "create_distributed_network_plan", "execute_distributed_network_host_plan", "qualify_distributed_network_receipts"],
            "production_shipping_operations": ["qualify_production_shipping_parity", "sign_windows_shipping_package", "preflight_game_distribution"],
            "animation_review_operations": ["create_animation_fx_human_review", "complete_animation_fx_human_review", "evaluate_animation_fx_human_reviews"],
            "ui_operations": ["create_ui_document", "update_ui_document", "validate_ui_document", "preview_ui_document", "ui_focus_order", "cook_ui_document", "execute_ui_document"],
            "content_browser_operations": ["content_browser_assets", "content_browser_search_help", "content_browser_collections", "save_content_browser_collection", "delete_content_browser_collection", "queue_asset_imports", "process_asset_import_queue", "cancel_asset_import", "asset_revision_history", "asset_source_control_status", "asset_source_control_history", "perforce_changelists", "perforce_asset_action", "content_browser_reference_health", "repair_content_browser_references", "qualify_content_browser"],
            "launch_operations": ["capability_report", "competitive_readiness_report", "industry_readiness_report", "audit_launch_readiness", "assess_unreal_parity", "qualify_animation_gameplay_ai", "preview_cloud_model_parity", "qualify_cloud_model_parity", "assess_runtime_platform_matrix", "qualify_playable_project", "qualify_template_runtime_contracts", "qualify_combat_templates", "create_template_playtest_campaign", "create_combat_playtest_campaign", "create_template_playtest_session", "evaluate_template_playtests", "evaluate_combat_playtests", "qualify_template_task_parity", "qualify_template_visual_performance", "qualify_production_soak_golden", "qualify_realtime_fx", "qualify_fx_authoring", "qualify_character_production", "qualify_world_production", "qualify_production_large_world_parity", "qualify_world_physics_runtime", "qualify_networked_runtime", "qualify_fighting_rollback_runtime", "qualify_multiplayer_session_continuity", "qualify_combat_replication_runtime", "qualify_temporal_debug_runtime", "capture_local_crash_report", "create_symbol_manifest", "qualify_crash_reporting_runtime", "create_release_channel_manifest", "release_update_decision", "qualify_release_channel_runtime", "qualify_packaged_multi_client_transport", "qualify_packaged_network_scale", "qualify_packaged_client_reconnect", "qualify_packaged_impaired_transport", "qualify_packaged_session_travel", "create_shipping_package_manifest", "verify_shipping_package", "stage_shipping_package_update", "apply_staged_shipping_update", "rollback_shipping_update", "qualify_renderer_visibility_runtime", "qualify_cpu_skinning_runtime", "qualify_gpu_morph_runtime", "qualify_native_asset_runtime", "qualify_maya_unreal_runtime", "qualify_content_production", "qualify_capability_evidence", "qualify_release_regression", "qualify_maya_versions", "qualify_dcc_release"],
            "prefab_operations": ["create_prefab", "create_prefab_variant", "resolve_prefab", "instantiate_prefab", "apply_prefab_overrides", "revert_prefab_overrides", "validate_prefab", "cook_prefab"],
            "material_operations": ["check_material_shader", "verify_material_mask_gpu", "set_material_layers", "set_material_animation", "sample_material_animation", "import_material_bundle", "render_material_preview", "describe_material_surfaces", "apply_material_to_level_actors", "bake_material_textures", "material_presets", "material_finish", "create_material", "apply_material_preset", "create_material_instance", "resolve_material", "set_material_instance_overrides", "revert_material_instance_overrides", "assign_material_texture", "material_graph_statistics", "validate_material", "cook_material"],
            "shader_operations": ["create_shader_graph", "validate_shader_graph", "compile_shader_graph", "shader_backend_capabilities"],
            "texture_operations": ["texture_import_settings", "set_texture_import_settings", "assign_material_texture"],
            "input_operations": ["properties", "update_input_map", "input_map_audit"],
            "project_template_operations": ["available_game_templates", "preview_game_template", "available_game_quality_profiles", "audit_game_template_parity", "create_game_project_from_template", "validate_playable_project", "apply_playable_world_part", "inspect_playable_world", "inspect_level_runtime_replay", "create_spatial_game", "inspect_spatial_game"],
            "project_context_operations": ["project_snapshot", "debug_project", "find_project_references", "rename_project_symbol", "read_project_log_errors"],
            "editor_navigation_operations": ["open_native_asset", "load_native_level", "open_native_content_browser", "open_native_window", "open_native_graph", "open_native_function"],
            "editor_undo_operations": ["undo_last_editor_operation", "redo_last_editor_operation"],
            "world_collaboration_operations": ["create_world_collaboration_session", "join_world_collaboration_session", "world_collaboration_snapshot", "acquire_world_collaboration_lock", "release_world_collaboration_lock", "submit_world_collaboration_transaction", "undo_world_collaboration_transaction", "checkpoint_world_collaboration"],
            "level_actor_operations": ["inspect_level_change", "level_actors", "resolve_level_actor", "selected_level_actors", "set_selected_level_actors", "create_level_actor", "create_validation_world", "set_level_actor_render_mesh", "transform_level_actors", "set_level_actor_visibility", "isolate_level_actors", "show_all_level_actors", "set_level_actor_lock", "duplicate_level_actors", "delete_level_actors", "move_level_actors_to_folder", "parent_level_actors", "reorder_level_actor_component", "set_level_actor_collision_profile", "get_ground_response_presets", "set_level_ground_response", "add_effect_to_level", "attach_effect_to_level_actors", "add_level_navigation_bounds", "save_level_camera_bookmark"],
            "locomotion_operations": ["create_locomotion_controller", "validate_locomotion_controller", "cook_locomotion_controller"],
            "pose_operations": ["create_pose_asset", "preview_skeleton_pose_update", "update_skeleton_pose_from_asset"],
            "engine_conversion_operations": ["engine_conversion_coverage", "convert_engine_asset_batch"],
            "animation_operations": ["preview_animation_assist", "apply_animation_assist", "undo_animation_assist", "train_animation_assistant_model", "preview_learned_animation_pose", "generate_animation_inbetweens", "apply_animation_inbetweens", "train_temporal_animation_assistant", "bundled_temporal_animation_model", "predict_temporal_animation_pose", "generate_temporal_animation_frames", "apply_temporal_animation_frames", "solve_animation_environment_collisions", "solve_animation_interactions", "build_animation_environment_mesh", "solve_animation_geometry_contacts", "solve_animation_prop_constraints", "synthesize_multi_actor_animation", "evaluate_generated_animation", "audit_animation_training_library", "create_animation_clip", "create_blend_space", "create_animation_mask", "create_animation_controller", "animation_properties", "set_animation_properties", "get_animation_state_machine", "add_animation_state_machine", "add_animation_state", "rename_animation_state", "delete_animation_state", "add_animation_transition", "set_animation_transition", "delete_animation_transition", "set_animation_state_motion", "add_animation_event", "set_animation_slot", "find_compatible_animation_assets", "resolve_animation_target", "inspect_imported_animation_pipeline", "retarget_imported_animations_if_needed", "report_animation_pipeline_assets", "validate_animation_asset", "evaluate_blend_space", "evaluate_animation_controller", "cook_animation_asset", "convert_unreal_animation", "convert_unity_animation", "convert_animation_export_file", "convert_live_unity_animation", "convert_live_unreal_animation", "export_animation_interchange", "import_animation_interchange"],
            "sequence_operations": ["create_level_sequence", "get_level_sequence", "update_level_sequence", "validate_level_sequence", "evaluate_level_sequence", "level_sequence_render_jobs", "render_level_sequence", "cook_level_sequence", "sequence_binding", "sequence_folder", "sequence_track", "sequence_section", "sequence_level_blend", "sequence_key", "add_sequence_binding", "add_sequence_folder", "add_sequence_track", "add_sequence_section", "author_sequence_camera_cuts", "add_sequence_key", "add_sequence_keys", "transform_sequence_keys", "duplicate_sequence_section", "split_sequence_section", "trim_sequence_section", "ripple_sequence_sections", "apply_sequence_render_preset", "preflight_level_sequence_interchange", "import_level_sequence_interchange", "retry_failed_level_sequence_interchange", "remove_sequence_track", "remove_sequence_section", "sequence_from_unreal", "sequence_from_unity", "sequence_to_unreal", "sequence_to_unity"],
            "effect_operations": ["effect_presets", "effect_module_library", "create_effect_system", "create_ai_effect", "preview_ai_effect", "apply_ai_effect", "undo_ai_effect", "preview_ai_effect_media", "generate_ai_effect_media", "undo_ai_effect_media", "apply_effect_preset", "effect_properties", "set_effect_properties", "effect_emitters", "add_effect_emitter", "delete_effect_emitter", "set_effect_emitter_property", "effect_module_inputs", "set_effect_module_input", "set_effect_renderer_property", "set_effect_user_parameter", "validate_effect_system", "estimate_effect_cost", "effect_debugger_capabilities", "inspect_effect_execution", "debug_effect_system", "inspect_effect_particles", "cook_effect_system", "convert_unreal_effects", "convert_unity_effects"],
            "audio_operations": ["audio_clip_settings", "set_audio_clip_settings", "create_sound_cue", "create_sine_tone_source", "create_sound_source_from_spec", "create_audio_mixer", "create_audio_attenuation", "create_audio_reverb", "validate_audio_asset", "preview_audio_mix", "preview_spatial_audio", "cook_audio_asset", "convert_unreal_audio", "convert_unity_audio"],
            "gameplay_foundation_operations": ["create_project_settings", "create_data_schema", "create_struct", "create_enum", "create_typed_data_asset", "create_data_table", "create_component_archetype", "create_character_definition", "resolve_data_schema", "validate_gameplay_foundation_asset", "cook_gameplay_foundation_asset", "convert_unreal_data_assets", "convert_unity_scriptable_objects"],
            "gameplay_class_operations": ["create_gameplay_class", "resolve_gameplay_class", "inspect_gameplay_development_context", "add_gameplay_component", "apply_gameplay_graph_spec", "set_gameplay_boolean_expression", "evaluate_gameplay_boolean_gate", "configure_gameplay_replication", "gameplay_compile_errors", "gameplay_graph_operation_catalog", "describe_gameplay_graph_operation", "probe_gameplay_graph_operation", "create_gameplay_ability", "create_stamina_component", "integrate_stamina_character", "prototype_gameplay_from_template", "validate_stamina_feature", "validate_gameplay_class", "compile_gameplay_class", "debug_gameplay_class", "begin_gameplay_class_debug_session", "gameplay_class_debug_command", "list_gameplay_class_debug_sessions", "end_gameplay_class_debug_session", "temporal_debug_capture", "temporal_debug_query", "temporal_debug_rewind", "temporal_debug_why", "temporal_debug_frame", "inspect_network_replication", "temporal_debug_memory", "export_temporal_debug_capture", "clear_temporal_debug_capture", "begin_native_play_session", "native_play_status", "inject_native_play_input", "inspect_native_play_character", "validate_native_play_session", "inspect_native_authority_flow", "validate_native_multiplayer_play", "validate_native_character_montages", "end_native_play_session"],
            "behavior_graph_operations": ["create_behavior", "create_gameplay_graph", "validate_behavior_graph", "cook_behavior_graph", "execute_behavior_graph"],
            "image_project_operations": ["create_image_project", "validate_image_project", "flatten_image_project", "cook_image_project"],
            "vehicle_operations": ["vehicle_reference_rig", "vehicle_tire_footprint", "get_vehicle_rig", "bind_level_vehicle_rig", "capture_vehicle_motion"],
            "world_operations": ["preview_chunk_persistence", "preview_sideview_water", "preview_room_layout", "preview_dungeon_corridors", "preview_waypoint_progress", "preview_projected_grid_route", "preview_grid_path", "preview_dynamic_grid_obstacles", "preview_grid_meeting_point", "preview_grid_pursuit", "preview_portal_navigation", "preview_cooperative_navigation", "preview_rpg_pacing", "preview_streamed_rivers", "preview_continuous_reach", "create_world_asset", "get_world_asset", "update_world_asset", "validate_world_asset", "preview_world_asset", "compile_world_asset", "execute_world_asset", "sculpt_terrain", "paint_terrain_layer", "paint_foliage", "world_asset_visualization", "query_navigation_path", "preview_crowd_steering", "add_navigating_characters", "plan_navigation_rebuild", "build_world_backend", "open_world_streaming_runtime"],
            "procedural_geometry_operations": ["create_procedural_graph", "get_procedural_graph", "set_procedural_graph", "validate_procedural_graph", "cook_procedural_graph", "procedural_operation_catalog", "procedural_execution_plan", "procedural_native_document", "import_procedural_native_document", "procedural_diagnostics", "cook_procedural_tasks", "step_procedural_simulation", "reset_procedural_simulation"],
            "starter_character_operations": ["create_starter_character"],
            "cloth_operations": ["create_cloth", "create_fabric_material", "auto_setup_cloth", "set_cloth_map", "validate_cloth", "cook_cloth"],
            "physics_operations": ["create_physics_asset", "auto_setup_physics_asset", "physics_bodies", "physics_constraints", "add_physics_body", "add_physics_asset_constraint", "set_physics_body_property", "set_physics_constraint_property", "add_physics_profile", "set_physics_profile_property", "remove_physics_profile", "create_physics_constraint", "validate_physics", "cook_physics", "create_runtime_physics_joint", "edit_runtime_physics_joints", "remove_runtime_physics_joint", "generate_runtime_ragdoll", "build_physics_stress_scene"],
            "simulation_authoring_operations": ["create_runtime_soft_body", "create_ocean_surface", "sample_ocean_surface", "generate_ocean_patch", "add_ocean_wake"],
            "character_operations": ["create_skeleton", "create_skin_binding", "create_skeletal_mesh_asset", "assign_skin_binding", "generate_character_lods", "generate_mesh_lod_geometry", "inspect_character_distance_lods", "configure_character_distance_lods", "update_character_asset", "validate_character_asset", "cook_character_asset", "qualify_default_character", "build_default_character_native_cache"],
            "rig_operations": ["create_first_class_rig_asset", "ingest_dcc_rig", "capture_live_maya_rig", "first_class_rig_properties", "update_first_class_rig_asset", "export_rig_document", "build_corrective_transfer_package", "build_facial_asset_transfer_package", "create_control_rig", "control_rig_controls", "add_control_rig_element", "connect_control_rig_nodes", "rename_control_rig_control", "set_control_rig_default", "set_control_rig_property", "create_ik_rig", "create_ik_retargeter", "auto_setup_ik_rig", "auto_map_ik_retargeter", "add_ik_chain", "set_ik_chain_mapping", "set_retarget_profile_property", "set_retarget_root_settings", "validate_rig_asset", "cook_rig_asset", "execute_rig_asset"],
            "geometry_optimization_operations": ["create_geometry_optimization_profile", "assign_geometry_optimization_profile", "plan_geometry_optimization", "validate_geometry_optimization", "cook_geometry_optimization", "generate_mesh_lod_geometry"],
            "groom_operations": ["create_groom", "create_groom_binding", "create_hair_material", "generate_groom_lods", "configure_groom_simulation", "project_groom_binding", "validate_groom", "qualify_groom_runtime_geometry", "create_runtime_groom_descriptor", "cook_groom"],
            "cloth_maps": list(CLOTH_MAPS),
            "ui_api_parity": True,
        }

    def capability_report(self) -> dict[str, Any]:
        """Show asset maturity and declared editor coverage without implying shipping parity."""
        from .engine_capability_report_service import build_engine_capability_report

        return build_engine_capability_report(self.registry, self.capability_contract(), self)

    def competitive_readiness_report(self) -> dict[str, Any]:
        """Describe what adopters can do now and what still blocks competitive work."""
        from .competitive_readiness_service import build_competitive_readiness_report

        return build_competitive_readiness_report(self.capability_report())

    def industry_readiness_report(self, *, refresh: bool = False) -> dict[str, Any]:
        """Return the shared evidence-backed Engine, DCC, FX, and UX assessment."""
        from tech_connector.game_engine.integration.industry_readiness_report_service import (
            build_industry_readiness_report,
        )

        return build_industry_readiness_report(refresh=refresh)

    def audit_launch_readiness(
        self, *, production: bool = False, cancel_requested=None,
    ) -> dict[str, Any]:
        from tech_connector.game_engine.integration.launch_readiness_service import audit_launch_readiness

        # Release/package controls describe the installed Tech Connector product,
        # not the user's game project.  Project qualification receipts are still
        # resolved from ``self.project_root`` by the audit service through this
        # editor API instance.
        source_root = Path(__file__).resolve().parents[3]
        return audit_launch_readiness(
            source_root, editor_api=self, production=production,
            cancel_requested=cancel_requested,
        )

    def assess_unreal_parity(self, *, unreal_reference: str = "5.8") -> dict[str, Any]:
        """Show evidence-backed Unreal parity and prompt-accessible next actions."""
        from tech_connector.game_engine.integration.unreal_parity_readiness_service import (
            assess_unreal_parity_readiness,
        )

        source_root = Path(__file__).resolve().parents[3]
        return assess_unreal_parity_readiness(
            source_root, unreal_reference=unreal_reference,
        )

    def qualify_animation_gameplay_ai(
        self, *, iterations: int = 500, maximum_p95_ms: float = 5.0,
    ) -> dict[str, Any]:
        """Qualify integrated animation, gameplay abilities, EQS, perception, Behavior Trees, and State Trees."""
        from tech_connector.game_engine.integration.animation_gameplay_ai_qualification_service import (
            qualify_animation_gameplay_ai,
        )
        source_root = Path(__file__).resolve().parents[3]
        output = source_root / ".tech_connector" / "qualification" / "unreal_parity" / "animation_gameplay_ai_current"
        return qualify_animation_gameplay_ai(
            source_root, output, iterations=iterations, maximum_p95_ms=maximum_p95_ms,
        )

    def qualify_action_motion_facial(self, *, unreal_reference: str = "5.8") -> dict[str, Any]:
        """Qualify starter action breadth and native facial-animation execution without optimistic inference."""
        from tech_connector.game_engine.integration.action_motion_facial_qualification_service import (
            qualify_action_motion_facial,
        )
        source_root = Path(__file__).resolve().parents[3]
        output = source_root / ".tech_connector" / "qualification" / "unreal_parity" / "action_motion_facial_current"
        return qualify_action_motion_facial(source_root, output, unreal_reference=unreal_reference)

    def qualify_dcc_release(
        self,
        host: str,
        *,
        workspace: str | Path | None = None,
        session_port: int | None = None,
        confirm_mutating: bool = False,
        install_recovery_verified: bool = False,
        progress_callback: Any | None = None,
        cancellation_event: Any | None = None,
    ) -> dict[str, Any]:
        """Collect all release receipts for one exact live DCC session."""

        from tech_connector.game_engine.integration.dcc_release_qualification_runner import (
            qualify_dcc_release_host,
        )

        output = Path(workspace).expanduser() if workspace else (
            _qualification_directory(self, "dcc", str(host))
        )
        return qualify_dcc_release_host(
            host,
            workspace=output,
            session_port=session_port,
            confirm_mutating=confirm_mutating,
            install_recovery_verified=install_recovery_verified,
            progress_callback=progress_callback,
            cancellation_event=cancellation_event,
        )

    def qualify_playable_project(
        self, player_executable: str | Path, *, frames: int = 120,
        budgets_ms: Mapping[str, float] | None = None,
    ) -> dict[str, Any]:
        from tech_connector.game_engine.integration.playable_project_qualification_service import qualify_playable_project

        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "playable_project")
        return qualify_playable_project(
            source_root, output, player_executable, frames=frames, budgets_ms=budgets_ms,
        )

    def qualify_realtime_fx(
        self, *, presets: Sequence[str] | None = None, frames: int = 120,
        frame_budget_ms: float = 16.667, maximum_particles: int = 2_048,
        maximum_preset_seconds: float = 8.0,
    ) -> dict[str, Any]:
        from tech_connector.game_engine.integration.fx_qualification_service import DEFAULT_PRESETS, qualify_realtime_fx

        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "realtime_fx")
        return qualify_realtime_fx(
            source_root, output, presets=tuple(presets or DEFAULT_PRESETS),
            frames=frames, frame_budget_ms=frame_budget_ms, maximum_particles=maximum_particles,
            maximum_preset_seconds=maximum_preset_seconds,
        )

    def gpu_compute_capabilities(self, *, probe_device: bool = True) -> dict[str, Any]:
        """Return the qualified GPU stages without overstating unsupported solver domains."""
        from tech_connector.game_engine.runtime.tc_gpu_compute_service import gpu_compute_capabilities

        return gpu_compute_capabilities(probe_device=probe_device)

    def qualify_world_production(self, *, maximum_total_seconds: float = 30.0) -> dict[str, Any]:
        from tech_connector.game_engine.integration.world_production_qualification_service import qualify_world_production

        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "world_production")
        return qualify_world_production(source_root, output, maximum_total_seconds=maximum_total_seconds)

    def qualify_production_large_world_parity(
        self, *, cell_count: int = 10_000, participant_count: int = 8,
        collaboration_operations: int = 1_000, source_control_assets: int = 2_000,
    ) -> dict[str, Any]:
        """Qualify large-world partitioning, HLODs, collaboration, and source-control scale."""
        from tech_connector.game_engine.integration.production_large_world_qualification_service import (
            qualify_production_large_world_parity,
        )
        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "production_large_world")
        return qualify_production_large_world_parity(
            source_root, output, cell_count=cell_count, participant_count=participant_count,
            collaboration_operations=collaboration_operations,
            source_control_assets=source_control_assets,
        )

    def qualify_template_task_parity(
        self, playable_project_qualification: str | Path, *, frames: int = 100,
        timeout_per_run: float = 90.0,
    ) -> dict[str, Any]:
        """Drive and verify the user-facing tasks in every packaged starter template."""
        from tech_connector.game_engine.integration.template_task_parity_qualification_service import (
            qualify_template_task_parity,
        )
        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "template_task_parity")
        return qualify_template_task_parity(
            source_root, output, playable_project_qualification,
            frames=frames, timeout_per_run=timeout_per_run,
        )

    def qualify_template_runtime_contracts(self, *, unreal_reference: str = "5.8") -> dict[str, Any]:
        """Qualify inputs, roles, operations, targets, and defaults for every template."""
        from tech_connector.game_engine.integration.template_runtime_contract_qualification_service import (
            qualify_template_runtime_contracts,
        )

        output = _qualification_directory(self, "template_runtime_contracts")
        return qualify_template_runtime_contracts(output, unreal_reference=unreal_reference)

    def qualify_combat_templates(self, *, unreal_reference: str = "5.8") -> dict[str, Any]:
        """Qualify combat wiring, bounded presentation, target safety, and speed."""
        from tech_connector.game_engine.integration.combat_template_qualification_service import (
            qualify_combat_templates,
        )
        output = _qualification_directory(self, "combat_templates")
        return qualify_combat_templates(output, unreal_reference=unreal_reference)

    def create_template_playtest_campaign(self, *, sessions_per_template: int = 5) -> dict[str, Any]:
        """Create a full 20-template human playtest collection campaign."""
        from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
            create_playtest_campaign,
        )
        output = self.project_root / ".tech_connector" / "playtests" / "starter_templates"
        return create_playtest_campaign(output, sessions_per_template=sessions_per_template)

    def create_combat_playtest_campaign(self, *, sessions_per_template: int = 5) -> dict[str, Any]:
        """Create the real-participant combat observation campaign."""
        from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
            create_combat_playtest_campaign,
        )
        output = self.project_root / ".tech_connector" / "playtests" / "combat_templates"
        return create_combat_playtest_campaign(output, sessions_per_template=sessions_per_template)

    def create_template_playtest_session(self, template_id: str, *, player_id: str) -> dict[str, Any]:
        """Start a real participant session without pre-filling its result."""
        from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
            create_playtest_session,
        )
        output = self.project_root / ".tech_connector" / "playtests" / "starter_templates"
        return create_playtest_session(output, template_id, player_id=player_id)

    def evaluate_template_playtests(self) -> dict[str, Any]:
        """Return fail-closed fun-parity progress for the current project."""
        from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
            evaluate_template_playtests,
        )
        output = self.project_root / ".tech_connector" / "playtests" / "starter_templates"
        return evaluate_template_playtests(output)

    def evaluate_combat_playtests(self) -> dict[str, Any]:
        """Report missing real combat observations without synthesizing sessions."""
        from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
            evaluate_combat_playtests,
        )
        output = self.project_root / ".tech_connector" / "playtests" / "combat_templates"
        return evaluate_combat_playtests(output)

    def get_device_template_target_contract(self) -> dict[str, Any]:
        """Describe the physical OpenXR and handheld-AR qualification contract."""
        return _EditorCatalog.get_device_template_target_contract()

    def qualify_device_template_matrix(
        self, openxr_qualification: str | Path,
        handheld_ar_qualification: str | Path, *,
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Qualify real headset and phone runs for the starter-device matrix."""
        from tech_connector.game_engine.integration.device_template_matrix_qualification_service import (
            qualify_device_template_matrix,
        )
        output = _qualification_directory(self, "device_template_matrix", output_directory=output_directory)
        return qualify_device_template_matrix(
            openxr_qualification, handheld_ar_qualification, output,
        )

    def qualify_template_visual_performance(
        self, playable_project_qualification: str | Path,
        template_task_parity_receipt: str | Path, *,
        unreal_editor: str | Path = r"C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe",
        timeout_seconds: float = 300.0,
    ) -> dict[str, Any]:
        """Compare every template's real rendered frame and timing with Unreal 5.8."""
        from tech_connector.game_engine.integration.template_visual_performance_qualification_service import (
            qualify_template_visual_performance,
        )
        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "template_visual_performance")
        return qualify_template_visual_performance(
            source_root, output, playable_project_qualification, template_task_parity_receipt,
            unreal_editor=unreal_editor, timeout_seconds=timeout_seconds,
        )

    def qualify_production_soak_golden(
        self, playable_project_qualification: str | Path,
        template_task_parity_receipt: str | Path,
        template_visual_performance_receipt: str | Path, *,
        seconds_per_template: float = 60.0, minimum_total_seconds: float = 300.0,
    ) -> dict[str, Any]:
        """Soak representative packaged projects with continuous controls and golden validation."""
        from tech_connector.game_engine.integration.production_soak_golden_qualification_service import (
            qualify_production_soak_golden,
        )
        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "production_soak_golden")
        return qualify_production_soak_golden(
            source_root, output, playable_project_qualification, template_task_parity_receipt,
            template_visual_performance_receipt, seconds_per_template=seconds_per_template,
            minimum_total_seconds=minimum_total_seconds,
        )

    def qualify_world_physics_runtime(self, *, maximum_total_seconds: float = 15.0, include_native_player: bool = True) -> dict[str, Any]:
        from tech_connector.game_engine.integration.world_physics_runtime_qualification_service import qualify_world_physics_runtime

        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "world_physics_runtime")
        return qualify_world_physics_runtime(
            source_root, output, maximum_total_seconds=maximum_total_seconds,
            include_native_player=include_native_player,
        )

    def preview_cloud_model_parity(
        self, *, provider_id: str = "openai", model: str = "gpt-6.1-sol",
        cases_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Write exact cloud payloads locally without contacting the provider."""
        from tech_connector.game_engine.integration.cloud_model_parity_qualification_service import (
            preview_cloud_model_prompt_parity,
        )

        output = _qualification_directory(self, "cloud_model_preview")
        return preview_cloud_model_prompt_parity(
            output, project_root=self.project_root, provider_id=provider_id,
            model=model, cases_path=cases_path,
        )

    def qualify_cloud_model_parity(
        self, *, provider_id: str = "openai", model: str = "gpt-6.1-sol",
        cases_path: str | Path | None = None,
        approved_external_data_transfer: bool = False,
    ) -> dict[str, Any]:
        """Qualify cloud prompts only after explicit external-transfer approval."""
        from tech_connector.game_engine.integration.cloud_model_parity_qualification_service import (
            qualify_cloud_model_prompt_parity,
        )

        output = _qualification_directory(self, "cloud_model")
        return qualify_cloud_model_prompt_parity(
            output, project_root=self.project_root, provider_id=provider_id,
            model=model, cases_path=cases_path,
            approved_external_data_transfer=approved_external_data_transfer,
        )

    def build_runtime_player(
        self, scene_path: str | Path, *, target: str,
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Build a content-bound player for an explicitly supported target."""
        from tech_connector.game_engine.runtime.tc_player_build_service import build_player_for_target

        output = Path(output_directory).expanduser().resolve() if output_directory else (
            _qualification_directory(self, "runtime_platforms")
            / f"{str(target).strip().casefold().replace('-', '_')}_package"
        )
        receipt = build_player_for_target(scene_path, output, target=target)
        return {
            "scene": str(receipt.scene), "runtime_manifest": str(receipt.runtime_manifest),
            "player_executable": str(receipt.player_executable),
            "output_directory": str(receipt.output_directory), "assets": list(receipt.assets),
            "entities": receipt.entities, "graph_operations": receipt.graph_operations,
            "warnings": list(receipt.warnings), "validation": dict(receipt.validation),
        }

    def build_android_debug_apk(
        self, bundle_directory: str | Path, *,
        package_name: str = "com.techconnector.runtime.qualification", target_sdk: int = 36,
    ) -> dict[str, Any]:
        """Build a debug-only installable APK from a native Android bundle."""
        from tech_connector.game_engine.integration.android_apk_build_service import (
            build_android_debug_apk_from_bundle,
        )
        output = _qualification_directory(self, "runtime_platforms", "android_apk")
        return build_android_debug_apk_from_bundle(
            bundle_directory, output, package_name=package_name, target_sdk=target_sdk,
        )

    def build_android_debug_app_bundle(
        self, apk_build_report: str | Path, *, bundletool_jar: str | Path,
    ) -> dict[str, Any]:
        """Build a debug AAB and universal APK set without implying store readiness."""
        from tech_connector.game_engine.integration.android_apk_build_service import (
            build_android_debug_app_bundle,
        )
        output = _qualification_directory(self, "runtime_platforms", "android_aab")
        return build_android_debug_app_bundle(apk_build_report, output, bundletool_jar=bundletool_jar)

    def qualify_android_runtime(
        self, package_directory: str | Path, *, adb_executable: str | Path = "adb",
        serial: str = "", frames: int = 120, timeout_seconds: float = 180.0,
    ) -> dict[str, Any]:
        """Execute a native Android bundle on one explicitly selected device."""
        from tech_connector.game_engine.integration.android_runtime_qualification_service import (
            qualify_android_headless_runtime,
        )
        output = _qualification_directory(self, "runtime_platforms", "android_runtime")
        return qualify_android_headless_runtime(
            package_directory, output, adb_executable=adb_executable, serial=serial,
            frames=frames, timeout_seconds=timeout_seconds,
        )

    def qualify_android_apk(
        self, apk_build_report: str | Path, *, adb_executable: str | Path = "adb",
        serial: str = "", timeout_seconds: float = 120.0,
    ) -> dict[str, Any]:
        """Qualify rendering, input, audio, storage, and lifecycle for a debug APK."""
        from tech_connector.game_engine.integration.android_runtime_qualification_service import (
            qualify_android_apk_lifecycle,
        )
        output = _qualification_directory(self, "runtime_platforms", "android_apk_runtime")
        return qualify_android_apk_lifecycle(
            apk_build_report, output, adb_executable=adb_executable,
            serial=serial, timeout_seconds=timeout_seconds,
        )

    def qualify_android_app_bundle(
        self, aab_build_report: str | Path, *, bundletool_jar: str | Path,
        adb_executable: str | Path = "adb", serial: str = "",
        timeout_seconds: float = 120.0,
    ) -> dict[str, Any]:
        """Qualify an AAB-derived installation on one selected Android device."""
        from tech_connector.game_engine.integration.android_runtime_qualification_service import (
            qualify_android_app_bundle,
        )
        output = _qualification_directory(self, "runtime_platforms", "android_aab_runtime")
        return qualify_android_app_bundle(
            aab_build_report, output, bundletool_jar=bundletool_jar,
            adb_executable=adb_executable, serial=serial, timeout_seconds=timeout_seconds,
        )

    def qualify_web_runtime(
        self, package_directory: str | Path, *, browser_executable: str | Path | None = None,
        renderer_mode: str = "hardware", timeout_seconds: float = 30.0,
    ) -> dict[str, Any]:
        """Execute and qualify a WebAssembly/WebGL player in a real browser."""
        from tech_connector.game_engine.integration.web_runtime_qualification_service import qualify_web_runtime
        browser_name = Path(browser_executable).stem.casefold() if browser_executable else "browser"
        output = _qualification_directory(self, "runtime_platforms", f"web_{browser_name}")
        return qualify_web_runtime(
            package_directory, output, browser_executable=browser_executable,
            renderer_mode=renderer_mode, timeout_seconds=timeout_seconds,
        )

    def qualify_web_browser_matrix(
        self, qualification_reports: Sequence[str | Path],
    ) -> dict[str, Any]:
        """Combine browser receipts without overstating cross-engine coverage."""
        from tech_connector.game_engine.integration.web_runtime_qualification_service import qualify_web_browser_matrix
        output = _qualification_directory(self, "runtime_platforms", "web_matrix")
        return qualify_web_browser_matrix(tuple(qualification_reports), output)

    def assess_runtime_platform_matrix(
        self, *, package_directory: str | Path | None = None, frames: int = 60,
        android_runtime_qualification: str | Path | None = None,
        android_aab_qualification: str | Path | None = None,
        web_runtime_qualification: str | Path | None = None,
        web_browser_matrix_qualification: str | Path | None = None,
        windows_renderer_qualification: str | Path | None = None,
    ) -> dict[str, Any]:
        """Report truthful readiness for every Unreal reference platform target."""
        from tech_connector.game_engine.integration.runtime_platform_matrix_service import (
            assess_runtime_platform_matrix,
        )

        output = _qualification_directory(self, "runtime_platforms")
        return assess_runtime_platform_matrix(
            output, package_directory=package_directory,
            android_runtime_qualification=android_runtime_qualification,
            android_aab_qualification=android_aab_qualification,
            web_runtime_qualification=web_runtime_qualification, frames=frames,
            web_browser_matrix_qualification=web_browser_matrix_qualification,
            windows_renderer_qualification=windows_renderer_qualification,
        )

    def qualify_networked_runtime(
        self, *, seed: int = 24051984, frames: int = 240, snapshot_interval: int = 3,
    ) -> dict[str, Any]:
        """Qualify prediction under latency, jitter, packet loss, duplication, and reordering."""
        from tech_connector.game_engine.integration.network_runtime_qualification_service import (
            qualify_networked_runtime,
        )

        output = _qualification_directory(self, "network_runtime")
        return qualify_networked_runtime(
            seed=seed, frames=frames, snapshot_interval=snapshot_interval,
            output_dir=output,
        )

    def qualify_fighting_rollback_runtime(self, *, frames: int = 240) -> dict[str, Any]:
        """Qualify two-player late-input rollback and deterministic replay."""
        from tech_connector.game_engine.integration.network_runtime_qualification_service import (
            qualify_fighting_rollback_runtime,
        )

        output = _qualification_directory(self, "fighting_rollback")
        return qualify_fighting_rollback_runtime(frames=frames, output_dir=output)

    def qualify_multiplayer_session_continuity(self) -> dict[str, Any]:
        """Qualify lobby identity, host migration, travel, and reconnect safety."""
        from tech_connector.game_engine.integration.network_runtime_qualification_service import (
            qualify_multiplayer_session_continuity,
        )

        output = _qualification_directory(self, "session_continuity")
        return qualify_multiplayer_session_continuity(output_dir=output)

    def qualify_combat_replication_runtime(self, *, seed: int = 24051984) -> dict[str, Any]:
        """Qualify authoritative combat state and presentation over adverse networking."""
        from tech_connector.game_engine.integration.network_runtime_qualification_service import (
            qualify_combat_replication_runtime,
        )

        output = _qualification_directory(self, "combat_replication")
        return qualify_combat_replication_runtime(seed=seed, output_dir=output)

    def qualify_temporal_debug_runtime(self, *, maximum_record_p95_ms: float = 1.0) -> dict[str, Any]:
        """Qualify bounded cross-subsystem capture, rewind, causality, and export."""
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
            qualify_temporal_debug_runtime,
        )

        output = _qualification_directory(self, "temporal_debug")
        return qualify_temporal_debug_runtime(
            output_dir=output, maximum_record_p95_ms=maximum_record_p95_ms,
        )

    def capture_local_crash_report(
        self, *, exception_type: str, message: str, traceback_text: str = "",
        app_version: str = "", build_id: str = "", context: Mapping[str, Any] | None = None,
        output_directory: str | Path | None = None, breadcrumb_limit: int = 200,
    ) -> dict[str, Any]:
        """Capture a redacted local crash report without uploading it."""
        from tech_connector.game_engine.integration.crash_reporting_service import write_local_crash_report
        from tech_connector.game_engine.runtime.tc_temporal_debug_service import default_temporal_debug_recorder

        output = Path(output_directory).expanduser() if output_directory else (
            self.project_root / ".tech_connector" / "crashes"
        )
        return write_local_crash_report(
            output, exception_type=exception_type, message=message,
            traceback_text=traceback_text, app_version=app_version, build_id=build_id,
            context=context, temporal_recorder=default_temporal_debug_recorder(),
            breadcrumb_limit=breadcrumb_limit,
        )

    def create_symbol_manifest(
        self, build_directory: str | Path, *, product_id: str, version: str,
        build_id: str, output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Create a deterministic local symbol inventory without uploading it."""
        from tech_connector.game_engine.integration.crash_reporting_service import create_symbol_manifest

        output = Path(output_path).expanduser() if output_path else (
            self.project_root / ".tech_connector" / "symbols" / f"{build_id}.symbols.json"
        )
        return create_symbol_manifest(
            build_directory, output, product_id=product_id, version=version, build_id=build_id,
        )

    def qualify_crash_reporting_runtime(self) -> dict[str, Any]:
        """Qualify redaction, temporal breadcrumbs, and content-bound symbol inventory."""
        from tech_connector.game_engine.integration.crash_reporting_service import qualify_crash_reporting_runtime

        output = _qualification_directory(self, "crash_reporting")
        return qualify_crash_reporting_runtime(output)

    def create_release_channel_manifest(
        self, package_manifest: str | Path, *, channel: str,
        rollout_salt: str, rollout_percent: float = 100.0,
        minimum_supported_version: str = "0.0.0",
        output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Bind a staged release policy to one content-hashed shipping package."""
        from tech_connector.game_engine.integration.release_channel_service import create_release_channel_manifest

        output = Path(output_path).expanduser() if output_path else (
            self.project_root / ".tech_connector" / "release_channels" / f"{channel}.json"
        )
        return create_release_channel_manifest(
            package_manifest, output, channel=channel,
            rollout_percent=rollout_percent,
            minimum_supported_version=minimum_supported_version,
            rollout_salt=rollout_salt,
        )

    def release_update_decision(
        self, channel_manifest: str | Path, *, installation_id: str,
        current_version: str, requested_channel: str,
    ) -> dict[str, Any]:
        """Check staged-rollout eligibility without downloading or activating an update."""
        from tech_connector.game_engine.integration.release_channel_service import release_update_decision

        return release_update_decision(
            channel_manifest, installation_id=installation_id,
            current_version=current_version, requested_channel=requested_channel,
        )

    def qualify_release_channel_runtime(self) -> dict[str, Any]:
        """Qualify deterministic release-channel and rollout selection."""
        from tech_connector.game_engine.integration.release_channel_service import qualify_release_channel_runtime

        output = _qualification_directory(self, "release_channels")
        return qualify_release_channel_runtime(output)

    def qualify_packaged_multi_client_transport(
        self, package_directory: str | Path, *, frames: int = 240, soak_seconds: float = 0.0,
        pacing_ms: int = 5,
        client_owned_entities: tuple[str, ...] = ("Player", "PhysicsCube"),
        replicated_variables: tuple[str, ...] = ("Network.probe_value",),
        endpoint_addresses: tuple[str, ...] = (),
        client_bind_addresses: tuple[str, ...] = (),
        network_session_token_file: str | Path | None = None,
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Qualify simultaneous packaged clients and connection-scoped ownership."""
        from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
            qualify_packaged_multi_client_transport,
        )

        output = _qualification_directory(self, "packaged_multi_client", output_directory=output_directory)
        return qualify_packaged_multi_client_transport(
            package_directory, frames=frames, soak_seconds=soak_seconds, pacing_ms=pacing_ms,
            client_owned_entities=client_owned_entities,
            replicated_variables=replicated_variables,
            endpoint_addresses=endpoint_addresses,
            client_bind_addresses=client_bind_addresses,
            network_session_token_file=network_session_token_file,
            output_directory=output,
        )

    def create_distributed_network_plan(
        self, package_directory: str | Path, *, network_session_token_file: str | Path,
        server_host_id: str, server_address: str, clients: Sequence[Mapping[str, Any]],
        server_platform: str = "windows", server_host_kind: str = "physical",
        server_player_command: str = "",
        soak_seconds: float = 60.0, pacing_ms: int = 5,
        replicated_variables: Sequence[str] = ("Network.probe_value",),
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Prepare signed cross-machine server/client commands without contacting unknown hosts."""
        from tech_connector.game_engine.integration.distributed_network_qualification_service import (
            create_distributed_network_plan,
        )
        output = _qualification_directory(self, "distributed_network", output_directory=output_directory)
        return create_distributed_network_plan(
            package_directory, output, network_session_token_file=network_session_token_file,
            server_host_id=server_host_id, server_address=server_address, clients=clients,
            server_platform=server_platform, server_host_kind=server_host_kind,
            server_player_command=server_player_command,
            soak_seconds=soak_seconds, pacing_ms=pacing_ms,
            replicated_variables=replicated_variables,
        )

    def create_distributed_network_host_receipt(
        self, plan_path: str | Path, package_directory: str | Path, log_path: str | Path,
        output_path: str | Path, *, network_session_token_file: str | Path,
        host_id: str, role: str, exit_code: int, client_id: str = "",
        player_executable: str | Path | None = None,
        scene_path: str | Path | None = None,
        platform_name: str = "", host_kind: str = "",
    ) -> dict[str, Any]:
        """Sign one server or client log on the machine that actually ran it."""
        from tech_connector.game_engine.integration.distributed_network_qualification_service import (
            create_distributed_network_host_receipt,
        )
        return create_distributed_network_host_receipt(
            plan_path, package_directory, log_path, output_path,
            network_session_token_file=network_session_token_file, host_id=host_id,
            role=role, exit_code=exit_code, client_id=client_id,
            player_executable=player_executable, scene_path=scene_path,
            platform_name=platform_name, host_kind=host_kind,
        )

    def execute_distributed_network_host_plan(
        self, plan_path: str | Path, package_directory: str | Path, *,
        network_session_token_file: str | Path, host_id: str, role: str,
        client_id: str = "", player_executable: str | Path | None = None,
        scene_path: str | Path | None = None, platform_name: str = "",
        host_kind: str = "", timeout_seconds: float | None = None,
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Run this machine's signed multiplayer plan entry and capture its receipt."""
        from tech_connector.game_engine.integration.distributed_network_qualification_service import (
            execute_distributed_network_host_plan,
        )
        output = _qualification_directory(self, "distributed_network", "host", output_directory=output_directory)
        return execute_distributed_network_host_plan(
            plan_path, package_directory, output,
            network_session_token_file=network_session_token_file,
            host_id=host_id, role=role, client_id=client_id,
            player_executable=player_executable, scene_path=scene_path,
            platform_name=platform_name, host_kind=host_kind,
            timeout_seconds=timeout_seconds,
        )

    def qualify_distributed_network_receipts(
        self, plan_path: str | Path, host_receipt_paths: Sequence[str | Path], *,
        network_session_token_file: str | Path,
        impaired_transport_qualification: str | Path,
        reconnect_qualification: str | Path,
        session_travel_qualification: str | Path,
        session_continuity_qualification: str | Path,
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Verify signed multi-host evidence and emit strict networking parity receipts."""
        from tech_connector.game_engine.integration.distributed_network_qualification_service import (
            qualify_distributed_network_receipts,
        )
        output = _qualification_directory(self, "distributed_network", output_directory=output_directory)
        return qualify_distributed_network_receipts(
            plan_path, host_receipt_paths, output,
            network_session_token_file=network_session_token_file,
            impaired_transport_qualification=impaired_transport_qualification,
            reconnect_qualification=reconnect_qualification,
            session_travel_qualification=session_travel_qualification,
            session_continuity_qualification=session_continuity_qualification,
        )

    def qualify_packaged_network_scale(
        self, package_directory: str | Path, *, network_session_token_file: str | Path,
        soak_seconds: float = 60.0, pacing_ms: int = 5,
        client_owned_entities: tuple[str, ...] = (
            "Player", "PhysicsCube", "Ground", "Ramp", "KillVolume", "RuntimeCamera", "Sun", "Stalker",
        ),
        replicated_variables: tuple[str, ...] = ("Network.probe_value",),
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Qualify an authenticated eight-client local packaged-runtime soak."""
        from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
            qualify_packaged_network_scale,
        )
        output = _qualification_directory(self, "packaged_network_scale", output_directory=output_directory)
        return qualify_packaged_network_scale(
            package_directory,
            network_session_token_file=network_session_token_file,
            soak_seconds=soak_seconds,
            pacing_ms=pacing_ms,
            client_owned_entities=client_owned_entities,
            replicated_variables=replicated_variables,
            output_directory=output,
        )

    def qualify_packaged_client_reconnect(
        self, package_directory: str | Path, *, network_session_token_file: str | Path,
        client_owned_entity: str = "Player",
        replicated_variable: str = "Network.reconnect_probe",
        initial_client_seconds: float = 10.0,
        disconnect_seconds: float = 2.0,
        restarted_client_seconds: float = 10.0,
        pacing_ms: int = 5,
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Qualify authenticated client restart while a packaged server remains live."""
        from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
            qualify_packaged_client_reconnect,
        )
        output = _qualification_directory(self, "packaged_client_reconnect", output_directory=output_directory)
        return qualify_packaged_client_reconnect(
            package_directory,
            network_session_token_file=network_session_token_file,
            client_owned_entity=client_owned_entity,
            replicated_variable=replicated_variable,
            initial_client_seconds=initial_client_seconds,
            disconnect_seconds=disconnect_seconds,
            restarted_client_seconds=restarted_client_seconds,
            pacing_ms=pacing_ms,
            output_directory=output,
        )

    def qualify_packaged_impaired_transport(
        self, package_directory: str | Path, *, network_session_token_file: str | Path,
        soak_seconds: float = 15.0, pacing_ms: int = 5, seed: int = 90210,
        minimum_delivery_ratio: float = 0.5,
        client_owned_entity: str = "Player",
        replicated_variable: str = "Network.impairment_probe",
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Qualify the packaged UDP transport under real path impairment."""
        from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
            qualify_packaged_impaired_transport,
        )
        output = _qualification_directory(self, "packaged_impaired_transport", output_directory=output_directory)
        return qualify_packaged_impaired_transport(
            package_directory,
            network_session_token_file=network_session_token_file,
            soak_seconds=soak_seconds,
            pacing_ms=pacing_ms,
            seed=seed,
            minimum_delivery_ratio=minimum_delivery_ratio,
            client_owned_entity=client_owned_entity,
            replicated_variable=replicated_variable,
            output_directory=output,
        )

    def qualify_packaged_session_travel(
        self, package_directory: str | Path, *, travel_scene: str | Path,
        network_session_token_file: str | Path, frames: int = 420,
        travel_frame: int = 150, pacing_ms: int = 5,
        client_owned_entity: str = "Player",
        replicated_variable: str = "Network.travel_probe",
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Qualify authoritative packaged scene travel with session state preserved."""
        from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
            qualify_packaged_session_travel,
        )
        output = _qualification_directory(self, "packaged_session_travel", output_directory=output_directory)
        return qualify_packaged_session_travel(
            package_directory,
            travel_scene=travel_scene,
            network_session_token_file=network_session_token_file,
            frames=frames,
            travel_frame=travel_frame,
            pacing_ms=pacing_ms,
            client_owned_entity=client_owned_entity,
            replicated_variable=replicated_variable,
            output_directory=output,
        )

    def preflight_game_distribution(
        self, package_directory: str | Path, *, target: str, policy: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Check packaged files, rights evidence and notices locally before distributing a game."""
        from tech_connector.game_engine.integration.game_distribution_preflight import preflight_game_distribution
        return preflight_game_distribution(self.project_root, package_directory, target=target, policy=policy)

    def create_shipping_package_manifest(
        self, package_directory: str | Path, *, product_id: str, version: str,
    ) -> dict[str, Any]:
        """Bind every file in a shipping package to a deterministic integrity manifest."""
        from tech_connector.game_engine.integration.shipping_package_service import (
            create_shipping_package_manifest,
        )
        return create_shipping_package_manifest(
            package_directory, product_id=product_id, version=version,
        )

    def sign_windows_shipping_package(
        self, package_directory: str | Path, *, certificate_thumbprint: str,
        timestamp_url: str = "https://timestamp.digicert.com",
        description: str = "Tech Connector", signtool_path: str | Path | None = None,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Preview or apply certificate-store Authenticode signing before manifest creation."""
        from tech_connector.game_engine.integration.shipping_package_service import (
            sign_windows_shipping_package,
        )
        return sign_windows_shipping_package(
            package_directory, certificate_thumbprint=certificate_thumbprint,
            timestamp_url=timestamp_url, description=description,
            signtool_path=signtool_path, dry_run=dry_run,
        )

    def verify_shipping_package(
        self, package_directory: str | Path, *, require_authenticode: bool = False,
        trusted_signer_thumbprints: Sequence[str] = (), require_timestamp: bool = False,
    ) -> dict[str, Any]:
        """Verify package contents and optionally require valid Windows code signatures."""
        from tech_connector.game_engine.integration.shipping_package_service import (
            verify_shipping_package,
        )
        return verify_shipping_package(
            package_directory, require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        )

    def stage_shipping_package_update(
        self, installed_package: str | Path, candidate_package: str | Path,
        staging_directory: str | Path, *, require_authenticode: bool = False,
        trusted_signer_thumbprints: Sequence[str] = (), require_timestamp: bool = False,
    ) -> dict[str, Any]:
        """Verify and stage a newer package without changing the installed build."""
        from tech_connector.game_engine.integration.shipping_package_service import (
            stage_shipping_package_update,
        )
        return stage_shipping_package_update(
            installed_package, candidate_package, staging_directory,
            require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        )

    def apply_staged_shipping_update(
        self, installed_package: str | Path, staging_directory: str | Path,
        rollback_directory: str | Path, *, require_authenticode: bool = False,
        trusted_signer_thumbprints: Sequence[str] = (), require_timestamp: bool = False,
    ) -> dict[str, Any]:
        """Activate a verified staged package while retaining a rollback checkpoint."""
        from tech_connector.game_engine.integration.shipping_package_service import (
            apply_staged_shipping_update,
        )
        return apply_staged_shipping_update(
            installed_package, staging_directory, rollback_directory,
            require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        )

    def rollback_shipping_update(
        self, installed_package: str | Path, rollback_directory: str | Path,
        replaced_directory: str | Path, *, require_authenticode: bool = False,
        trusted_signer_thumbprints: Sequence[str] = (), require_timestamp: bool = False,
    ) -> dict[str, Any]:
        """Restore a retained shipping checkpoint without deleting either build."""
        from tech_connector.game_engine.integration.shipping_package_service import (
            rollback_shipping_update,
        )
        return rollback_shipping_update(
            installed_package, rollback_directory, replaced_directory,
            require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        )

    def qualify_production_shipping_parity(
        self, installed_package: str | Path, candidate_package: str | Path, *,
        product_id: str, installed_version: str, candidate_version: str,
        require_authenticode: bool = True,
        trusted_signer_thumbprints: Sequence[str] = (), require_timestamp: bool = True,
        output_directory: str | Path | None = None,
    ) -> dict[str, Any]:
        """Qualify signed Windows shipping, staged update, and rollback on copies."""
        from tech_connector.game_engine.integration.production_shipping_qualification_service import (
            qualify_production_shipping_parity,
        )

        output = _qualification_directory(self, "production_shipping", output_directory=output_directory)
        return qualify_production_shipping_parity(
            self.project_root, output, installed_package, candidate_package,
            product_id=product_id, installed_version=installed_version,
            candidate_version=candidate_version,
            require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        )

    def qualify_renderer_visibility_runtime(
        self, package_directory: str | Path, *, frames: int = 60,
        visible_count: int = 256, culled_count: int = 256,
        maximum_p95_preparation_ms: float = 5.0,
        renderer_backend: str = "d3d11",
    ) -> dict[str, Any]:
        """Qualify parallel D3D11 or D3D12 visibility preparation and persist evidence."""
        from tech_connector.game_engine.runtime.tc_renderer_visibility_qualification_service import (
            qualify_renderer_visibility_runtime,
        )

        output = _qualification_directory(self, "renderer_visibility")
        return qualify_renderer_visibility_runtime(
            package_directory, output_directory=output, frames=frames,
            visible_count=visible_count, culled_count=culled_count,
            maximum_p95_preparation_ms=maximum_p95_preparation_ms,
            renderer_backend=renderer_backend,
        )

    def qualify_fx_authoring(self) -> dict[str, Any]:
        """Qualify native FX traces, inspection, profiling, and breakpoints."""
        from tech_connector.game_engine.integration.fx_authoring_qualification_service import (
            qualify_fx_authoring,
        )

        output = _qualification_directory(self, "fx_authoring")
        return qualify_fx_authoring(self.project_root, output)

    def qualify_character_production(self) -> dict[str, Any]:
        """Qualify FACS, facial performance, groom, and scalable character LODs."""
        from tech_connector.game_engine.integration.character_production_qualification_service import (
            qualify_character_production,
        )

        output = _qualification_directory(self, "character_production")
        return qualify_character_production(self.project_root, output)

    def qualify_cpu_skinning_runtime(
        self, package_directory: str | Path, *, scene: str | Path | None = None,
        frames: int = 60, warmup_frames: int = 5,
        maximum_p95_skinning_ms: float = 5.0,
    ) -> dict[str, Any]:
        """Qualify parallel CPU fallback skinning on a packaged imported character."""
        from tech_connector.game_engine.runtime.tc_renderer_visibility_qualification_service import (
            qualify_cpu_skinning_runtime,
        )

        output = _qualification_directory(self, "cpu_skinning")
        return qualify_cpu_skinning_runtime(
            package_directory, scene=scene, output_directory=output, frames=frames,
            warmup_frames=warmup_frames,
            maximum_p95_skinning_ms=maximum_p95_skinning_ms,
        )

    def qualify_gpu_morph_runtime(
        self, package_directory: str | Path, *, scene: str | Path | None = None,
        frames: int = 120, warmup_frames: int = 15,
        minimum_active_fraction: float = 0.25,
        maximum_p95_render_ms: float = 5.0, maximum_p95_gpu_ms: float = 10.0,
        maximum_private_growth_bytes: int = 8 * 1024 * 1024,
    ) -> dict[str, Any]:
        """Qualify sparse GPU facial deformation and memory stability."""
        from tech_connector.game_engine.runtime.tc_renderer_visibility_qualification_service import (
            qualify_gpu_morph_runtime,
        )

        output = _qualification_directory(self, "gpu_morph")
        return qualify_gpu_morph_runtime(
            package_directory, scene=scene, output_directory=output,
            frames=frames, warmup_frames=warmup_frames,
            minimum_active_fraction=minimum_active_fraction,
            maximum_p95_render_ms=maximum_p95_render_ms,
            maximum_p95_gpu_ms=maximum_p95_gpu_ms,
            maximum_private_growth_bytes=maximum_private_growth_bytes,
        )

    def qualify_native_asset_runtime(
        self, *, output_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Execute native media, audio and specialist-geometry foundation checks.

        External codecs, devices, DCCs, engines and specialist kernels are
        inventoried separately and remain ``not_run`` until their own adapter
        qualification executes.
        """

        from tech_connector.game_engine.integration.native_asset_runtime_qualification_service import (
            qualify_native_asset_runtime,
        )

        output = Path(output_dir).expanduser() if output_dir else (
            _qualification_directory(self, "native_assets")
        )
        return qualify_native_asset_runtime(output)

    def qualify_maya_unreal_runtime(
        self,
        *,
        output_dir: str | Path | None = None,
        maximum_stage_seconds: float = 300.0,
        include_cook: bool = True,
        include_runtime: bool = True,
    ) -> dict[str, Any]:
        """Qualify an isolated Maya round trip and Unreal import/cook/runtime chain."""

        from tech_connector.game_engine.integration.maya_unreal_runtime_qualification_service import (
            qualify_maya_unreal_runtime,
        )

        output = Path(output_dir).expanduser() if output_dir else (
            _qualification_directory(self, "maya_unreal")
        )
        return qualify_maya_unreal_runtime(
            output,
            maximum_stage_seconds=maximum_stage_seconds,
            include_cook=include_cook,
            include_runtime=include_runtime,
        )

    def qualify_content_production(self, *, maximum_total_seconds: float = 30.0) -> dict[str, Any]:
        from tech_connector.game_engine.integration.content_production_qualification_service import qualify_content_production
        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "content_production")
        return qualify_content_production(source_root, output, maximum_total_seconds=maximum_total_seconds)

    def qualify_capability_evidence(self, *, timeout_seconds: float = 300.0) -> dict[str, Any]:
        from tech_connector.game_engine.integration.capability_qualification_service import qualify_capability_evidence
        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "capabilities")
        return qualify_capability_evidence(source_root, output, timeout_seconds=timeout_seconds)

    def qualify_release_regression(self, *, timeout_seconds: float = 900.0) -> dict[str, Any]:
        """Run the complete source-bound release suite with a supported project interpreter."""
        from tech_connector.game_engine.integration.release_regression_qualification_service import qualify_release_regression
        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "release_regression")
        return qualify_release_regression(source_root, output, timeout_seconds=timeout_seconds)

    def qualify_maya_versions(self, *, autodesk_root: str | Path | None = None, timeout_seconds: float = 120.0) -> dict[str, Any]:
        """Run source-contract and installed-mayapy qualification for the supported Maya matrix."""
        from tech_connector.game_engine.integration.maya_version_qualification_service import qualify_maya_versions
        source_root = Path(__file__).resolve().parents[3]
        output = _qualification_directory(self, "maya_versions")
        return qualify_maya_versions(source_root, output, autodesk_root=autodesk_root, timeout_seconds=timeout_seconds)

    def _authored_payload(self, asset_id: str) -> tuple[Any, dict[str, Any]]:
        record = self.database.asset(asset_id)
        if record is None:
            raise KeyError(f"Unknown asset: {asset_id}")
        try:
            payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Asset is not an authored JSON asset: {record.source_path}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("properties"), dict):
            raise ValueError(f"Asset has no editable property payload: {record.source_path}")
        return record, payload

    @staticmethod
    def _write_payload(path: Path, payload: Mapping[str, Any]) -> None:
        _write_asset_json(path, payload)


def open_editor_api(project_root: str | Path, **options: Any) -> TCEditorAPI:
    return TCEditorAPI(project_root, **options)


__all__ = ["TCEditorAPI", "open_editor_api"]
