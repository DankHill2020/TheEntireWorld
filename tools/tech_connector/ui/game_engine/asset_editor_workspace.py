"""Consistent dedicated editor shell for first-class engine assets."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSizePolicy, QSplitter, QStyle, QTabWidget, QToolBar,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from tech_connector.game_engine.assets import (
    GRAPH_ASSET_TYPES, AnimationAssetService, AssetDatabase, AssetGraphCompileService, AssetOperationsService,
    AssetProductionService, AssetTypeRegistry, GameplayClassService, MaterialService, PrefabService,
    WORLD_ASSET_TYPES, WorldAssetService, WorldBuildService,
    ProceduralGraphAssetService,
    asset_property_schema, builtin_asset_type_registry, read_asset_metadata, write_asset_metadata,
    validate_animation_clip, validate_animation_controller, validate_skeleton_properties, validate_skin_binding_properties,
)
from tech_connector.ui.game_engine.asset_specialized_editors import (
    AssetCurveEditorWidget, AssetNodeGraphWidget, AudioWaveformEditorWidget, AudioMixerEditorWidget,
    AudioAttenuationEditorWidget, DopesheetEditorWidget,
    DataSchemaEditorWidget, ComponentArchetypeEditorWidget, InventoryLoadoutEditorWidget,
    CombatDamageProfileEditorWidget, CombatHitVolumeEditorWidget,
    GameplayClassDefinitionEditorWidget, GameplayClassDebuggerWidget,
    ProjectSettingsEditorWidget,
    CollisionGenerationEditorWidget, EmitterStackEditorWidget, MaterialPreviewEditorWidget,
    MaterialInstanceEditorWidget, MaterialInstancePreviewEditorWidget, MaterialInstanceCostEditorWidget,
    MaterialCompileInspectorWidget, ShaderGeneratedCodeWidget,
    MaterialParameterEditorWidget, MeshGeometryEditorWidget, MeshInspectionEditorWidget, MeshMaterialSlotsEditorWidget,
    AnimationControllerDebuggerWidget, AnimationControllerParametersEditorWidget,
    AnimationControllerTransitionsEditorWidget, AnimationStateMachineEditorWidget,
    EffectTimelineEditorWidget, EffectScalabilityEditorWidget,
    TextureInspectorEditorWidget, TextureChannelEditorWidget, TextureMipEditorWidget, TexturePlatformEditorWidget,
    MeshLodEditorWidget, ProceduralIKEditorWidget, VehicleRigEditorWidget,
    InputMapEditorWidget, InputActionsEditorWidget, InputContextsEditorWidget, InputLiveDebugWidget,
    AIFxCreationEditorWidget, FxBudgetProfilerWidget, BuildProfileEditorWidget,
    ClothSetupEditorWidget, FabricMaterialEditorWidget, SkinWeightsEditorWidget,
    PhysicsAssetEditorWidget, PhysicsConstraintAssetEditorWidget,
    PhysicsPhysicalAnimationEditorWidget, PhysicsSolverProfilesEditorWidget,
    AnimationClipTimelineEditorWidget, AnimationClipCurvesEditorWidget, AnimationClipEventsEditorWidget,
    AnimationRootMotionEditorWidget, AnimationCompressionEditorWidget,
    SkeletonHierarchyEditorWidget, SkeletonSocketsEditorWidget, SkeletonRetargetPoseEditorWidget,
    SkinDeformerStackEditorWidget, SkinTransferEditorWidget, SkinExportEditorWidget,
    CharacterLodEditorWidget,
    IKRigEditorWidget, IKRetargeterEditorWidget,
    GeometryOptimizationEditorWidget,
    GroomEditorWidget, GroomBindingEditorWidget, HairMaterialEditorWidget,
    PrefabHierarchyEditorWidget,
    BlendSpaceEditorWidget,
    ProceduralGeometryPreviewWidget, ProceduralDiagnosticsWidget,
    CharacterSurfaceMaterialSetEditorWidget, FacialCalibrationEditorWidget,
    FacialCorrectivesEditorWidget, FacialPerformanceEditorWidget,
    RigAssetRelationshipViewportWidget, RigAssetStructuredEditorWidget,
)
from tech_connector.ui.game_engine.asset_editor_session import AssetEditorSession
from tech_connector.ui.game_engine.asset_structure_view import AssetStructureViewerWidget, has_structure
from tech_connector.ui.game_engine.sequence_editor import (
    SequenceBindingsEditorWidget, SequenceCurveEditorWidget, SequenceEditorWidget,
    SequenceRenderExportWidget,
)
from tech_connector.ui.game_engine.world_asset_editors import NavigationToolsEditorWidget, WorldAssetAuthoringWidget
from tech_connector.ui.game_engine.ui_document_editor import UIDocumentEditorWidget
from tech_connector.game_engine.assets.ui_document_asset_service import UIDocumentAssetService, validate_ui_document
from tech_connector.game_engine.assets.effect_asset_service import EffectAssetService
from tech_connector.game_engine.authoring.ai_fx_media_service import generate_and_wire_fx_media
from tech_connector.game_engine.assets.source_asset_service import SOURCE_ASSET_TYPES, SourceAssetService
from tech_connector.game_engine.assets.canonical_geometry_service import CANONICAL_GEOMETRY_TYPES, CanonicalGeometryService, validate_canonical_geometry
from tech_connector.game_engine.assets.rig_asset_service import RIG_ASSET_TYPES, RigAssetService, validate_rig_asset
from tech_connector.game_engine.assets.simulation_asset_service import SIMULATION_ASSET_TYPES, SimulationAssetService
from tech_connector.game_engine.assets.physics_product_service import PHYSICS_PRODUCT_TYPES, PhysicsProductService
from tech_connector.game_engine.assets.gameplay_system_asset_service import GAMEPLAY_SYSTEM_TYPES, GameplaySystemAssetService
from tech_connector.game_engine.assets.ui_2d_asset_service import UI_2D_ASSET_TYPES, UI2DAssetService
from tech_connector.game_engine.assets.audio_production_asset_service import AUDIO_PRODUCTION_TYPES, AudioProductionAssetService
from tech_connector.game_engine.assets.media_production_asset_service import MEDIA_PRODUCTION_TYPES, MediaProductionAssetService


EDITOR_PAGES: dict[str, tuple[str, ...]] = {
    "tc.level": ("Level Viewport", "World Outliner", "Details", "Lighting", "Navigation", "Play & Validate"),
    "tc.dcc_scene": ("Source & Provenance", "Scene Contents", "References", "Conversion", "Derived Assets", "Validation"),
    "tc.dcc_reference": ("Reference", "Namespace & Variants", "Overrides", "Validation"),
    "tc.usd_stage": ("Stage", "Layers & Payloads", "Variants", "Conversion", "Derived Assets", "Validation"),
    "tc.geometry_cache": ("Cache Preview", "Timing", "Topology & Materials", "Streaming", "Derived Assets", "Validation"),
    "tc.volume_cache": ("Volume Preview", "Grids", "Timing", "Streaming", "Derived Assets", "Validation"),
    "tc.dependency_manifest": ("Roots", "Dependency Closure", "Pinned Versions", "Validation"),
    "tc.usd_layer": ("Layer Overview", "Composition", "References & Payloads", "Variants", "Validation & Flatten"),
    "tc.asset_variant_set": ("Variant Preview", "Variants", "Overrides", "Fallback", "Validation"),
    "tc.point_cache": ("Cache Preview", "Timeline", "Point Mapping", "Streaming", "Validate & Bake"),
    "tc.material_exchange_package": ("Material Preview", "Documents", "Textures", "Target Mapping", "Validate & Convert"),
    "tc.animation_take_package": ("Take Preview", "Takes", "Skeleton Mapping", "Curves & Events", "Validate & Convert"),
    "tc.dcc_publish_package": ("Publish Summary", "Contents", "Dependency Closure", "Validation", "Release"),
    "tc.ui_document": ("Layout & Hierarchy", "Validation"),
    "tc.ui_component": ("Component Canvas", "Hierarchy", "Parameters", "Styles", "Responsive Preview", "Validation"),
    "tc.ui_style": ("Style Preview", "Selector & States", "Visual Properties", "Typography & Spacing", "Validation"),
    "tc.ui_theme": ("Theme Preview", "Design Tokens", "Styles", "Inheritance", "Accessibility", "Validation"),
    "tc.ui_animation": ("Animation Preview", "Timeline", "Tracks & Keys", "Events", "Motion Accessibility", "Validation"),
    "tc.font_family": ("Font Preview", "Faces & Weights", "Locale Fallbacks", "Coverage", "Validation"),
    "tc.font_atlas": ("Atlas Preview", "Glyph Ranges", "Packing", "Distance Field", "Build & Validation"),
    "tc.localization_table": ("String Table", "Locales", "Translation Coverage", "Import & Export", "Preview", "Validation"),
    "tc.localization_target": ("Target Summary", "Cultures", "Tables & Gather Paths", "Coverage", "Compile & Validation"),
    "tc.sprite": ("Sprite Preview", "Source Region", "Pivot & Scale", "Collision", "Validation"),
    "tc.sprite_atlas": ("Atlas Preview", "Sprites", "Packing", "Platform Settings", "Build & Validation"),
    "tc.tile_set": ("Tile Set Preview", "Tiles", "Terrain Rules", "Collision", "Metadata", "Validation"),
    "tc.tile_map": ("Tile Map Canvas", "Layers", "Paint & Objects", "Collision & Navigation", "Runtime Preview", "Validation"),
    "tc.sprite_animation": ("Animation Preview", "Frames", "Timing", "Events", "Validation"),
    "tc.vector_image": ("Vector Preview", "Paths & View Box", "Paint", "Tessellation", "Validation"),
    "tc.cursor": ("Cursor Preview", "Sprite", "Hotspot", "Scaling", "Validation"),
    "tc.accessibility_profile": ("Accessibility Preview", "Touch & Focus", "Contrast & Text", "Motion & Screen Reader", "Audit", "Validation"),
    "tc.input_glyph_set": ("Glyph Preview", "Device Mapping", "Glyphs", "Fallbacks", "Validation"),
    "tc.audio_graph": ("Graph", "Sources & Generators", "Processing", "Routing", "Parameters", "Profiler & Validation"),
    "tc.audio_submix": ("Mixer", "Routing", "Sends", "DSP Chain", "Meters", "Validation"),
    "tc.dsp_effect_chain": ("Chain Preview", "Effects", "Parameters", "Bypass & A/B", "Profiler", "Validation"),
    "tc.audio_modulation_patch": ("Modulation Graph", "Inputs", "Operators", "Destinations", "Preview", "Validation"),
    "tc.audio_parameter_collection": ("Parameters", "Defaults & Ranges", "References", "Live Monitor", "Validation"),
    "tc.audio_concurrency_profile": ("Voice Preview", "Limits", "Resolution", "Virtualization", "Profiler", "Validation"),
    "tc.dialogue_wave": ("Waveform", "Speaker & Context", "Localized Takes", "Subtitles", "Preview", "Validation"),
    "tc.voice_profile": ("Speaker", "Language & Identity", "Processing", "Dialogue Uses", "Preview", "Validation"),
    "tc.music_sequence": ("Music Timeline", "Tempo & Meter", "Stems & Sections", "Transitions", "Preview", "Validation"),
    "tc.impulse_response": ("Impulse Preview", "Source", "Channels & Length", "Convolution", "Build & Validation"),
    "tc.audio_bus": ("Bus Monitor", "Format & Channels", "Routing", "Gain", "Profiler", "Validation"),
    "tc.audio_capture_profile": ("Capture Monitor", "Device", "Format & Buffer", "Gate & Monitoring", "Latency", "Validation"),
    "tc.procedural_graph": ("Graph", "Parameters", "Geometry Preview", "Cook & Cache", "Runtime Generation", "Interchange", "Diagnostics"),
    "tc.terrain": ("Sculpt", "Paint", "Layers", "Erosion", "LODs & Collision", "Build & Validate"),
    "tc.foliage_type": ("Placement", "Terrain Rules", "Instance LODs", "Collision & Navigation", "Wind", "Validation"),
    "tc.biome": ("Biome Preview", "Species", "Climate Rules", "Masks & Exclusions", "Generation", "Validation"),
    "tc.navigation_mesh": ("Navigation Preview", "Agents", "Areas & Costs", "Links", "Build", "Runtime Debug"),
    "tc.lighting_scenario": ("Lighting Preview", "Environment", "Lightmaps", "Reflections", "Build", "Diagnostics"),
    "tc.data_layer": ("Layer Contents", "Hierarchy", "Runtime State", "Outliner", "Validation"),
    "tc.hlod_layer": ("Clustering", "Proxy Generation", "Material Baking", "Transitions", "Build Report"),
    "tc.world_partition": ("World Grid", "Data Layers", "HLOD", "Streaming Sources", "Budgets", "Diagnostics"),
    "tc.level_instance": ("Instance Preview", "Source Level", "Transform", "Data Layers", "Packing", "Validation"),
    "tc.world_template": ("Template Preview", "Root Level", "Default Systems", "Creation Rules", "Validation"),
    "tc.spline_asset": ("Spline Viewport", "Points & Tangents", "Metadata", "Uses", "Validation"),
    "tc.landscape_layer": ("Layer Preview", "Data", "Blend", "Masks", "Validation"),
    "tc.landscape_material_layer": ("Layer Preview", "Material", "Mapping", "Physical Surface", "Validation"),
    "tc.water_body": ("Water Preview", "Shape & Spline", "Flow", "Material", "Physics", "Validation"),
    "tc.sky_atmosphere_profile": ("Sky Preview", "Planet", "Scattering", "Sun & Clouds", "Validation"),
    "tc.navigation_query_filter": ("Query Preview", "Area Costs", "Exclusions", "Agents", "Validation"),
    "tc.navigation_link_set": ("Link Preview", "Links", "Agents", "Smart Links", "Validation"),
    "tc.spawn_set": ("Spawn Preview", "Entries", "Rules & Weights", "Pooling", "Validation"),
    "tc.streaming_source_profile": ("Streaming Preview", "Shape", "Range & Priority", "Budgets", "Validation"),
    "tc.world_data_registry": ("Registry", "Entries", "Lookup Policy", "References", "Validation"),
    "tc.procedural_content_rule_set": ("Rule Graph", "Parameters", "Preview", "Outputs & Bake", "Profiler", "Validation"),
    "tc.level_sequence": ("Sequence", "Curve Editor", "Bindings", "Shots & Levels", "Render & Export", "Validation"),
    "tc.shot_sequence": ("Shots", "Nested Sequences", "Cameras", "Level Transitions", "Render Queue", "Validation"),
    "tc.cinematic_camera": ("Camera", "Filmback & Lens", "Focus", "Post Process", "Validation"),
    "tc.lens_calibration": ("Calibration", "Distortion", "Nodal Offset", "Validation"),
    "tc.render_queue_preset": ("Output", "Quality", "Audio", "Overrides", "Validation"),
    "tc.animation_take": ("Timeline", "Channels", "Skeleton", "Events", "Validation"),
    "tc.animation_layer_stack": ("Layers", "Weights", "Skeleton", "Preview", "Validation"),
    "tc.pose_asset": ("Poses", "Skeleton", "Curves", "Preview", "Validation"),
    "tc.animation_montage": ("Montage", "Slots", "Sections", "Events", "Validation"),
    "tc.additive_animation": ("Source & Base", "Channels", "Preview", "Validation"),
    "tc.motion_matching_database": ("Animations", "Feature Schema", "Search Debug", "Validation"),
    "tc.motion_matching_schema": ("Features", "Trajectory", "Pose Channels", "Validation"),
    "tc.motion_trajectory": ("Trajectory", "Curves", "Preview", "Validation"),
    "tc.sync_marker_set": ("Markers", "Preview", "Validation"),
    "tc.animation_event_track": ("Events", "Payloads", "Preview", "Validation"),
    "tc.root_motion_profile": ("Extraction", "Axes", "Preview", "Validation"),
    "tc.curve_set": ("Curves", "Curve Editor", "Preview", "Validation"),
    "tc.camera_animation": ("Timeline", "Transform", "Lens & Focus", "Preview", "Validation"),
    "tc.project_settings": ("Project", "Startup", "Gameplay", "Rendering", "Physics", "Audio", "Build", "Platforms", "Validation"),
    "tc.static_mesh": ("Viewport", "Geometry", "LODs", "Materials", "Collision", "Import"),
    "tc.skeletal_mesh": ("Viewport", "Skeleton", "Skin", "Morphs", "LODs & Bone LODs", "Materials", "Import"),
    "tc.geometry_optimization_profile": ("Pipeline", "Material Baking", "Skinning", "Visibility & Culling", "Selection Sets", "Reports", "Batch & Distributed"),
    "tc.editable_mesh": ("Modeling Viewport", "Topology", "Selection", "Normals", "Materials", "Attributes", "History", "Validate & Bake"),
    "tc.curve": ("Curve Viewport", "Control Points", "Knots & Degree", "Shape", "Uses", "Validate & Bake"),
    "tc.nurbs_surface": ("Surface Viewport", "Control Hull", "Knots & Degree", "Trims", "Tessellation", "Validate & Bake"),
    "tc.morph_target_set": ("Morph Preview", "Targets", "Correctives", "Masks", "LOD Availability", "Validate & Bake"),
    "tc.vertex_attribute_set": ("Attribute Spreadsheet", "Domains", "Visualization", "Transfer", "Validate & Bake"),
    "tc.uv_layout": ("UV Viewport", "UV Sets", "Seams & Islands", "Packing", "Distortion", "Validate & Bake"),
    "tc.mesh_lod_set": ("LOD Preview", "Levels", "Reduction", "Transitions", "Platform Overrides", "Validate & Bake"),
    "tc.instancer_set": ("Instance Preview", "Prototypes", "Transforms", "Attributes", "Culling", "Validate & Bake"),
    "tc.mesh_deformer_stack": ("Deformation Preview", "Stack", "Weights & Masks", "Source Compatibility", "Bake Policy", "Validate & Bake"),
    "tc.mesh_collection": ("Collection Preview", "Meshes", "Transforms", "Merge & Instance Policy", "LOD & Materials", "Validate & Cook"),
    "tc.subdivision_surface": ("Subdivision Preview", "Control Cage", "Scheme & Levels", "Creases", "UV & Attributes", "Validate & Bake"),
    "tc.point_cloud": ("Point Preview", "Streaming", "Attributes", "Filtering & Classification", "Reconstruction", "Validate & Cook"),
    "tc.volume_geometry": ("Volume Preview", "Grids", "Voxel & Bounds", "Filtering", "Meshing", "Validate & Cook"),
    "tc.heightfield": ("Heightfield Preview", "Dimensions & Scale", "Sculpt & Filters", "Layers", "Terrain & Collision", "Validate & Cook"),
    "tc.cad_model": ("CAD Preview", "Assembly & Bodies", "B-Rep Metadata", "Tessellation", "Materials", "Validate & Cook"),
    "tc.photogrammetry_source": ("Reconstruction Preview", "Images", "Cameras & Control Points", "Solve", "Mesh & Texture Products", "Validate & Cook"),
    "tc.sculpt_layer_stack": ("Sculpt Preview", "Layers", "Masks & Blending", "Multiresolution", "Displacement", "Validate & Bake"),
    "tc.procedural_modeling_graph": ("Modeling Graph", "Parameters", "Geometry Preview", "Attributes & Materials", "Cache & Bake", "Diagnostics"),
    "tc.rig_definition": ("Rig Overview", "Hierarchy", "Controls", "Modules", "Custom Channels", "Evaluation", "Source Compatibility", "Validate & Bake"),
    "tc.rig_mapping": ("Mapping Overview", "Body Roles", "Face & Custom Roles", "Unmapped Nodes", "Validation"),
    "tc.rig_module": ("Module Preview", "Nodes", "Inputs & Outputs", "Settings", "Validation"),
    "tc.control_shape_library": ("Shape Preview", "Shapes", "CV Editor", "Colors & Display", "Validation"),
    "tc.constraint_graph": ("Constraint Graph", "Constraints", "Spaces & Offsets", "Evaluation", "Validate & Bake"),
    "tc.deformer_graph": ("Deformation Preview", "Deformer Graph", "Order", "Weights & Drivers", "Source Compatibility", "Validate & Bake"),
    "tc.corrective_shape_set": ("Corrective Preview", "Shapes", "Pose Drivers", "In-Betweens & Masks", "Validate & Bake"),
    "tc.pose_library": ("Pose Preview", "Poses", "Blend & Mirror", "Tags & Thumbnails", "Validation"),
    "tc.rig_test_pose_set": ("Test Runner", "Test Poses", "Expected Results", "Report"),
    "tc.rig_calibration_profile": ("Calibration Preview", "Neutral Pose", "Measurements", "Axes & Mirroring", "Validation"),
    "tc.blend_shape_rig": ("Blend Shape Preview", "Channels", "In-Betweens", "Masks & Drivers", "Evaluation", "Validate & Bake"),
    "tc.pose_space_deformer": ("Pose-Space Preview", "Drivers", "Correctives", "RBF & Falloff", "Masks", "Validate & Bake"),
    "tc.muscle_rig": ("Muscle Preview", "Muscles", "Attachments & Fibers", "Activation", "Tissue Layers", "Collision", "Validate & Bake"),
    "tc.facial_rig": ("Face Preview", "Controls", "Skin, Eyes & Hair", "Solver", "Expressions & Visemes", "Correctives", "Source Compatibility", "Validate & Bake"),
    "tc.body_rig": ("Body Preview", "Controls", "Modules", "Spaces", "IK & FK", "Source Compatibility", "Validate & Bake"),
    "tc.retarget_profile": ("Retarget Preview", "Chain Mapping", "Source Pose", "Target Pose", "Root Motion", "Validation"),
    "tc.skeleton": ("Hierarchy", "Sockets", "Retarget Pose", "Validation"),
    "tc.skin_binding": ("Weights", "Deformers", "Transfer", "Export"),
    "tc.cloth": ("Setup & Paint", "Fabric Regions", "Seams", "Collision", "Simulation LODs", "Validate & Bake"),
    "tc.fabric_material": ("Fabric Properties", "Drape Preview", "Usage"),
    "tc.groom": ("Groups, Guides & LODs", "Viewport", "Cards & Meshes", "Materials", "Physics", "Interpolation", "Diagnostics", "Platform Overrides", "Import & Rebuild"),
    "tc.groom_binding": ("Binding Setup", "Root Projection", "Preview", "Validation"),
    "tc.hair_material": ("Fiber Properties", "Strand Preview", "Card Preview", "Usage"),
    "tc.physics_asset": ("Bodies & Constraints", "Collision", "Physical Animation", "Profiles", "Validate & Cook"),
    "tc.physics_constraint": ("Constraint Setup", "Limits & Drives", "Breakability", "Validate & Cook"),
    "tc.animation_clip": ("Timeline", "Curves", "Events", "Root Motion", "Compression"),
    "tc.blend_space": ("Blend Space", "Samples", "Axes", "Preview", "Diagnostics"),
    "tc.animation_mask": ("Skeleton", "Bone Weights", "Feathering", "Preview"),
    "tc.animation_controller": ("State Machine", "Parameters", "Transitions", "Pose Graph", "Debugger"),
    "tc.procedural_animation_profile": ("Rig Preview", "Ground IK", "Limb Setup", "Pelvis", "Runtime Debug"),
    "tc.control_rig": ("Structure", "Rig Graph", "Controls", "Hierarchy", "Variables", "Rig LOD", "Debugger", "Validate & Bake"),
    "tc.ik_rig": ("Chains & Goals", "Solver Preview", "Excluded Bones", "Debug", "Validate & Cook"),
    "tc.ik_retargeter": ("Chain Mapping", "Retarget Poses", "Root Motion", "Preview", "Validate & Bake"),
    "tc.material": ("Preview", "Material Graph", "Parameters", "Compile", "Usage"),
    "tc.material_instance": ("Preview", "Parent & Overrides", "Permutation Cost"),
    "tc.shader_graph": ("Preview", "Shader Graph", "Generated Code", "Compile Targets", "Errors"),
    "tc.texture": ("Preview & Import", "Channels", "Mips", "Compression", "Usage"),
    "tc.material_function": ("Function Graph", "Inputs & Outputs", "Preview", "Usage", "Validate & Compile"),
    "tc.shader_function": ("Function Graph", "Signature", "Stage Compatibility", "Generated Code", "Validate & Compile"),
    "tc.material_parameter_collection": ("Parameters", "Live Values", "Packing", "Usage", "Validation"),
    "tc.texture_2d": ("Preview", "Source & Channels", "Mips & Streaming", "Compression", "Platform Overrides", "Validate & Cook"),
    "tc.texture_cube": ("Cube Preview", "Source & Faces", "Irradiance", "Reflections", "Compression", "Validate & Cook"),
    "tc.texture_array": ("Array Preview", "Layers", "Compatibility", "Mips & Streaming", "Validate & Cook"),
    "tc.volume_texture": ("Volume Preview", "Source & Slices", "Format", "Streaming", "Validate & Cook"),
    "tc.virtual_texture": ("Virtual Texture Preview", "Source & Layers", "Pages & Borders", "Cache Budget", "Validate & Build"),
    "tc.render_target": ("Preview", "Dimensions & Format", "Usage", "Clear & Sampling", "Platform Validation"),
    "tc.texture_atlas": ("Atlas Preview", "Entries", "Packing", "UV Regions", "Validate & Build"),
    "tc.channel_pack": ("Packed Preview", "R / G / B / A", "Output", "Usage", "Validate & Build"),
    "tc.color_lut": ("LUT Preview", "Source", "Color Spaces", "Values", "Validate & Cook"),
    "tc.environment_hdri": ("Environment Preview", "Source & Projection", "Lighting", "Reflection", "Validate & Build"),
    "tc.light_profile": ("Photometric Preview", "IES Source", "Intensity", "Sampling", "Validate & Cook"),
    "tc.decal_material": ("Decal Preview", "Material Graph", "Blend & Fade", "Parameters", "Validate & Compile"),
    "tc.post_process_material": ("Viewport Preview", "Post Process Graph", "Stage & Priority", "Parameters", "Validate & Compile"),
    "tc.light_function": ("Light Preview", "Function Graph", "Projection", "Compatibility", "Validate & Compile"),
    "tc.render_pipeline_profile": ("Pipeline Overview", "Pass Graph", "Features", "Platform Overrides", "Validate & Compile"),
    "tc.color_management_profile": ("Color Pipeline", "Working Space", "Display & View", "Looks", "Validation"),
    "tc.shader_library": ("Library Summary", "Shader Roots", "Permutations", "Platforms", "Validate & Build"),
    "tc.bake_set": ("Bake Preview", "Inputs", "Outputs", "Sampling & Padding", "Queue & Validate"),
    "tc.effect_system": ("AI Create", "Viewport", "System Timeline", "Emitter Stack", "Modules", "Scalability", "Profiler"),
    "tc.simulation_profile": ("Viewport", "Solver Graph", "Domains", "Fields", "Cache", "Profiler"),
    "tc.particle_system": ("System Preview", "Emitters", "Parameters", "Events", "Scalability", "Validate & Bake"),
    "tc.emitter": ("Emitter Preview", "Spawn", "Update", "Events", "Renderers", "Performance", "Validation"),
    "tc.fx_module": ("Module Graph", "Inputs & Outputs", "Parameters", "Compatibility", "Validation"),
    "tc.fx_parameter_collection": ("Parameters", "References", "Live Preview", "Validation"),
    "tc.simulation_cache": ("Cache Preview", "Timing", "Channels", "Streaming", "Source & Fallback", "Validation"),
    "tc.cloth_cache": ("Cloth Preview", "Timing", "Channels", "Streaming", "Source & Fallback", "Validation"),
    "tc.groom_cache": ("Groom Preview", "Timing", "Channels", "Streaming", "Source & Fallback", "Validation"),
    "tc.rigid_body_simulation": ("Simulation Preview", "Bodies", "Constraints", "Solver", "Cache", "Validation"),
    "tc.soft_body_simulation": ("Simulation Preview", "Mesh & Constraints", "Solver", "Collision", "Cache", "Validation"),
    "tc.rope_cable": ("Simulation Preview", "Points & Attachments", "Solver", "Collision", "Cache", "Validation"),
    "tc.fluid_simulation": ("Volume Preview", "Domain", "Sources & Colliders", "Solver", "Meshing & Cache", "Validation"),
    "tc.pyro_simulation": ("Volume Preview", "Domain", "Sources", "Solver", "Shading", "Cache & Flipbook", "Validation"),
    "tc.ocean_simulation": ("Ocean Preview", "Spectrum", "Interactions", "Foam & Shore", "Cache & Maps", "Validation"),
    "tc.destruction_fracture": ("Fracture Preview", "Pieces", "Clusters", "Damage & Fields", "Cache", "Validation"),
    "tc.crowd_simulation": ("Crowd Preview", "Agents", "Behaviors", "Zones & Navigation", "Cache & Clips", "Validation"),
    "tc.force_field": ("Field Preview", "Shape & Falloff", "Parameters", "Affectors", "Validation"),
    "tc.vector_field": ("Field Preview", "Grid", "Vectors", "Import & Bake", "Validation"),
    "tc.flipbook": ("Flipbook Preview", "Frames", "Channels", "Material Mapping", "Validation"),
    "tc.vertex_animation_texture": ("VAT Preview", "Mesh", "Textures", "Encoding", "Material Decode", "Validation"),
    "tc.procedural_simulation_graph": ("Simulation Graph", "Parameters", "Preview", "Outputs & Cache", "Profiler", "Validation"),
    "tc.physical_material": ("Surface Response", "Collision Preview", "Usage"),
    "tc.collision": ("Collision Preview", "Shapes", "Materials", "Queries", "Validate & Cook"),
    "tc.physics_scene": ("World Physics", "Gravity & Fields", "Collision Layers", "Solver", "Profiler"),
    "tc.vehicle_rig": ("Vehicle Preview", "Wheel Setup", "Suspension", "Steering & Drive", "Tire Response", "Runtime Debug"),
    "tc.behavior_tree": ("Behavior Tree", "Tasks & Decorators", "Blackboard", "Runtime Debug", "Validation"),
    "tc.blackboard": ("Keys", "Types & Defaults", "References", "Runtime Debug", "Validation"),
    "tc.state_tree": ("State Tree", "Tasks & Evaluators", "Transitions", "Runtime Debug", "Validation"),
    "tc.environment_query": ("Query Graph", "Generators", "Tests & Scoring", "Preview", "Validation"),
    "tc.ai_perception_profile": ("Perception Preview", "Senses", "Affiliation", "Runtime Debug", "Validation"),
    "tc.gameplay_ability": ("Ability Graph", "Activation & Tags", "Costs & Cooldowns", "Effects", "Runtime Debug", "Validation"),
    "tc.gameplay_effect": ("Effect", "Duration & Stacking", "Modifiers", "Granted Tags", "Validation"),
    "tc.attribute_set": ("Attributes", "Defaults & Bounds", "Replication", "Runtime Debug", "Validation"),
    "tc.gameplay_tag_dictionary": ("Tag Hierarchy", "Definitions", "References", "Redirects", "Validation"),
    "tc.dialogue": ("Dialogue Graph", "Speakers & Lines", "Choices & Conditions", "Localization", "Preview", "Validation"),
    "tc.quest": ("Quest Graph", "Stages & Objectives", "Conditions", "Rewards", "Runtime Debug", "Validation"),
    "tc.inventory_definition": ("Inventory Preview", "Capacity & Slots", "Item Rules", "Runtime Debug", "Validation"),
    "tc.item_definition": ("Item", "Presentation", "Tags & Stacking", "Actions", "Validation"),
    "tc.loot_table": ("Loot Table", "Entries & Weights", "Nested Tables", "Simulation", "Validation"),
    "tc.save_game_schema": ("Save Schema", "Fields & Defaults", "Versions & Migrations", "Recovery Test", "Validation"),
    "tc.difficulty_profile": ("Difficulty", "Global Scaling", "Subsystem Overrides", "Preview", "Validation"),
    "tc.camera_mode": ("Camera Preview", "Projection & Lens", "Offsets", "Blending", "Validation"),
    "tc.interaction_definition": ("Interaction Preview", "Prompt & Requirements", "Actions", "Timing", "Validation"),
    "tc.damage_type": ("Damage Preview", "Inheritance", "Tags & Resistances", "Impulse", "Validation"),
    "tc.combat_damage_profile": ("Character Preview", "Hit Volumes", "Body Zones", "Armor & Damage", "Reactions", "Dismemberment", "FX & Audio", "Scalability", "Validation"),
    "tc.localization_data_table": ("String Table", "Locales", "Translation Coverage", "Import & Export", "Preview", "Validation"),
    "tc.collision_profile": ("Collision Preview", "Channels", "Responses", "Query & Simulation", "Usage", "Validation"),
    "tc.collision_channel_set": ("Channel Matrix", "Channels", "Presets", "Migration", "Validation"),
    "tc.physical_material_mask": ("Mask Preview", "Texture", "Material Mapping", "UV & Sampling", "Validation"),
    "tc.joint_profile": ("Joint Preview", "Limits", "Drive", "Breakability", "Validation"),
    "tc.destructible_asset": ("Destruction Preview", "Fracture Collection", "Damage", "Collision", "Fallback & Cache", "Validation"),
    "tc.fracture_collection": ("Fracture Preview", "Pieces", "Clusters", "Connectivity", "Bake", "Validation"),
    "tc.physics_field": ("Field Preview", "Shape", "Magnitude & Falloff", "Targets", "Validation"),
    "tc.vehicle_tire": ("Tire Preview", "Dimensions", "Friction Curve", "Load Response", "Validation"),
    "tc.vehicle_drive_profile": ("Vehicle Preview", "Engine", "Transmission", "Differential", "Steering & Tires", "Validation"),
    "tc.buoyancy_profile": ("Buoyancy Preview", "Pontoons", "Density & Drag", "Water Binding", "Validation"),
    "tc.audio_clip": ("Waveform", "Playback", "Loop & Trim", "Compression", "Spatial Preview"),
    "tc.sound_cue": ("Sound Graph", "Parameters", "Attenuation", "Concurrency", "Source Effects", "Profiler"),
    "tc.audio_mixer": ("Mixer", "DSP Chains", "Sends", "Snapshots", "Meters", "Profiler"),
    "tc.audio_attenuation": ("Distance", "Spatialization", "Occlusion", "Reverb Send", "Preview"),
    "tc.audio_reverb": ("Reverb", "Impulse Response", "Frequency Response", "Preview"),
    "tc.input_map": ("Actions", "Contexts", "Bindings", "Live Input Debug"),
    "tc.gameplay_graph": ("Components", "Event Graph", "Variables", "Debug"),
    "tc.behavior": ("Behavior Graph", "Variables", "Events", "Debugger", "Validation"),
    "tc.gameplay_class": ("Class Definition", "Components", "Event Graph", "Debugger", "Validation"),
    "tc.data_schema": ("Fields", "Inheritance", "Defaults & Constraints", "Usage", "Validation"),
    "tc.struct": ("Fields", "Inheritance", "Defaults & Constraints", "Usage", "Validation"),
    "tc.enum": ("Entries", "Usage", "Validation"),
    "tc.data": ("Values", "Schema", "Bundles & Tags", "Usage", "Validation"),
    "tc.data_table": ("Table", "Row Schema", "Import & Export", "Usage", "Validation"),
    "tc.component_archetype": ("Component Hierarchy", "Exposed Properties", "Inheritance", "Replication", "Preview", "Validation"),
    "tc.character_definition": ("Character", "Component Setup", "Movement", "Animation", "Input & Camera", "Abilities & Attributes", "Networking", "Validation"),
    "tc.game_ruleset": ("Game Setup", "Player & Spawn", "Input", "Physics", "Validation"),
    "tc.build_profile": ("Target", "Included Levels", "Quality", "Validation", "Package Output"),
    "tc.platform_profile": ("Platform", "Architectures", "Capabilities", "Overrides", "Validation"),
    "tc.device_profile": ("Device Match", "Inheritance", "Runtime Overrides", "Preview", "Validation"),
    "tc.quality_profile": ("Quality Tier", "Rendering", "Simulation", "Streaming & Memory", "Validation"),
    "tc.asset_bundle": ("Bundle Contents", "Dependency Closure", "Delivery", "Size Estimate", "Validation"),
    "tc.asset_label": ("Label", "Explicit Assets", "Dynamic Query", "Resolved Assets", "Validation"),
    "tc.cook_manifest": ("Cook Roots", "Target Profiles", "Dependency Plan", "Incremental Cache", "Validate & Cook"),
    "tc.packaging_manifest": ("Package Summary", "Cook Input", "Bundles & Chunks", "Signing", "Validate & Package"),
    "tc.patch_definition": ("Versions", "Changed Content", "Diff Preview", "Compatibility", "Validate & Build Patch"),
    "tc.localization_build_target": ("Cultures", "Sources", "Fallbacks", "Coverage", "Validate & Build"),
    "tc.automated_test": ("Test Overview", "Steps", "Assertions", "Run History", "Run Test"),
    "tc.performance_budget": ("Budget Dashboard", "Metrics", "Scope", "Trend", "Validate"),
    "tc.import_preset": ("Source Match", "Destination Type", "Settings", "Preview", "Validation"),
    "tc.export_preset": ("Target", "Supported Assets", "Settings", "Preview", "Validation"),
    "tc.validation_rule_set": ("Rule Summary", "Rules", "Scope", "Safe Fixes", "Run Validation"),
    "tc.plugin_manifest": ("Plugin Overview", "Modules", "Dependencies", "Entry Points", "Compatibility & Validation"),
    "tc.prefab": ("Prefab Viewport", "Hierarchy", "Components", "Exposed Properties", "Overrides"),
    "tc.font": ("Glyph Preview", "Font Faces", "Character Sets", "Atlas", "Fallbacks", "Validate & Cook"),
    "tc.image_project": ("Canvas", "Layers", "Adjustments", "Color Management", "Export"),
    "tc.video": ("Preview", "Timeline", "Tracks", "Encoding", "Streaming", "Usage", "Validation"),
    "tc.media_source": ("Source Preview", "URI & Type", "Timing", "Color & Audio", "Streaming", "Validation"),
    "tc.media_playlist": ("Playlist Preview", "Items", "Transitions", "Loop & Shuffle", "Validation"),
    "tc.media_proxy_set": ("Proxy Preview", "Master Source", "Proxy Tiers", "Selection Rules", "Build & Validation"),
    "tc.subtitle_track": ("Caption Timeline", "Cues", "Speaker & Accessibility", "Import & Export", "Preview", "Validation"),
    "tc.image_sequence": ("Sequence Preview", "Frame Pattern", "Range & Timing", "Missing Frames", "Streaming", "Validation"),
    "tc.capture_profile": ("Capture Preview", "Source", "Resolution & Rate", "Codec & Container", "Audio", "Latency & Validation"),
    "tc.compositing_graph": ("Composite Graph", "Sources", "Transforms & Mattes", "Color & Effects", "Output Preview", "Validation"),
    "tc.camera_profile": ("Camera Preview", "Sensor & Lens", "Focus & Exposure", "Distortion", "Color", "Validation"),
    "tc.lens_distortion_profile": ("Distortion Preview", "Model", "Coefficients", "Calibration", "Map Bake", "Validation"),
    "tc.color_transform": ("Color Preview", "Input & Output Spaces", "Matrix & Offset", "LUT", "Scopes", "Validation"),
}


ASSET_EDITOR_TABLE_STYLE = (
    "QTreeWidget, QTableWidget, QTreeView, QTableView {"
    "background:#0b1118; alternate-background-color:#12202d; color:#e7f6ff;"
    "gridline-color:#294052; border:1px solid #294052;"
    "selection-background-color:#1d587a; selection-color:#ffffff; }"
    "QTreeWidget::item:alternate, QTableWidget::item:alternate,"
    "QTreeView::item:alternate, QTableView::item:alternate {"
    "background:#12202d; color:#e7f6ff; }"
    "QTreeWidget::item:selected, QTableWidget::item:selected,"
    "QTreeView::item:selected, QTableView::item:selected {"
    "background:#1d587a; color:#ffffff; }"
    "QHeaderView::section { background:#162839; color:#d7eafa;"
    "border:0; border-right:1px solid #294052; border-bottom:1px solid #294052; padding:5px; }"
    "QTableCornerButton::section { background:#162839; border:1px solid #294052; }"
    "QTreeWidget QLineEdit, QTableWidget QLineEdit,"
    "QTreeView QLineEdit, QTableView QLineEdit {"
    "background:#10212e; color:#e7f6ff; border:1px solid #4b7794;"
    "selection-background-color:#1d587a; selection-color:#ffffff; }"
)


_FAMILY_WORKFLOWS: dict[str, tuple[str, str, str]] = {
    "Source": (
        "Inspect a live or imported source scene without treating it as a finished game asset.",
        "Inspect source and provenance  →  choose what to convert  →  validate dependencies  →  create TC assets",
        "Converted TC assets can be edited, cooked, and used during Play; the source reference remains traceable.",
    ),
    "World": (
        "Author world content that is shared by the editor viewport and the playable level.",
        "Place or shape content  →  tune rules and settings  →  validate  →  build and preview",
        "Saving updates the shared level data; building creates the runtime-ready representation.",
    ),
    "Geometry": (
        "Create, inspect, and prepare geometry for rendering, collision, deformation, and runtime use.",
        "Inspect the shape  →  edit geometry and attributes  →  validate  →  bake the required output",
        "The authored asset stays editable; baked outputs are optimized for the selected runtime use.",
    ),
    "Animation": (
        "Author motion, rigs, deformation, cloth, and character relationships.",
        "Confirm hierarchy and bindings  →  edit  →  preview motion  →  validate and bake",
        "Validation protects hierarchy and binding integrity before runtime animation data is produced.",
    ),
    "Rendering": (
        "Control how surfaces and images appear across preview and runtime targets.",
        "Author inputs  →  preview the result  →  inspect cost and errors  →  compile",
        "Compilation produces target-specific runtime data while preserving the editable source graph or settings.",
    ),
    "FX": (
        "Build and tune real-time effects or simulations with explicit performance budgets.",
        "Assemble the effect  →  preview or simulate  →  profile  →  validate and bake",
        "Scalability and budget settings determine what is retained on each runtime quality tier.",
    ),
    "Physics": (
        "Define collision, constraints, materials, solvers, and physical behavior.",
        "Set up bodies and rules  →  simulate  →  fix validation issues  →  cook",
        "Cooked physics data is used at runtime; authoring previews should match those same rules.",
    ),
    "Audio": (
        "Prepare sound, spatial behavior, routing, and mixes for the game.",
        "Choose or edit sources  →  listen in context  →  tune routing and limits  →  validate",
        "Runtime playback uses the saved trim, compression, spatialization, concurrency, and mix settings.",
    ),
    "Gameplay": (
        "Define reusable game behavior, data, input, and component composition.",
        "Define data and components  →  connect behavior  →  debug  →  validate and compile",
        "Compiled gameplay assets can be instanced in levels and inspected during Play.",
    ),
    "Cinematics": (
        "Arrange cameras, animation, audio, effects, and events on a shared timeline.",
        "Bind scene objects  →  edit tracks and curves  →  preview timing  →  render or export",
        "Bindings stay editable; render and export settings determine the final cinematic output.",
    ),
    "UI": (
        "Build interfaces and media that can be previewed with the same data used at runtime.",
        "Create structure  →  edit layout and behavior  →  validate accessibility and data  →  preview",
        "Saved UI assets are loaded directly by the runtime UI system.",
    ),
    "Build": (
        "Choose what ships, for which target, and at what quality.",
        "Choose target and levels  →  set quality  →  validate dependencies  →  package",
        "Packaging uses a dependency-closed manifest so missing or source-only content is reported before release.",
    ),
    "Project": (
        "Set project-wide defaults used by authoring tools, Play, and packaged builds.",
        "Review each settings group  →  validate paths and defaults  →  save  →  restart only when requested",
        "Changes apply project-wide; the status area explains whether hot reload or restart is required.",
    ),
    "Media": (
        "Prepare time-based media for reliable preview and runtime playback.",
        "Inspect the source  →  set playback and encoding  →  preview  →  validate",
        "Runtime playback uses the saved stream, timing, and platform encoding settings.",
    ),
}


class AssetWorkflowGuide(QFrame):
    """Compact, consistent orientation shown by every dedicated asset editor."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("assetWorkflowGuide")
        self.guides_only = False
        self.setStyleSheet(
            "QFrame#assetWorkflowGuide { background:#0d1923; border:1px solid #29465e; border-radius:5px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setSpacing(3)
        top = QHBoxLayout()
        self.purpose_label = QLabel("Open an asset to see its workflow.")
        self.purpose_label.setObjectName("assetWorkflowPurpose")
        self.purpose_label.setWordWrap(True)
        self.purpose_label.setStyleSheet("color:#dcecf6; font-weight:600;")
        top.addWidget(self.purpose_label, 1)
        self.state_label = QLabel("WAITING")
        self.state_label.setObjectName("assetWorkflowState")
        self.state_label.setStyleSheet(
            "background:#172635; color:#91cff5; border:1px solid #35536a; border-radius:7px; padding:2px 7px; font-size:9px; font-weight:700;"
        )
        top.addWidget(self.state_label, 0, Qt.AlignTop)
        layout.addLayout(top)
        self.steps_label = QLabel("")
        self.steps_label.setObjectName("assetWorkflowSteps")
        self.steps_label.setWordWrap(True)
        self.steps_label.setStyleSheet("color:#8fd6ff;")
        layout.addWidget(self.steps_label)
        self.outcome_label = QLabel("")
        self.outcome_label.setObjectName("assetWorkflowOutcome")
        self.outcome_label.setWordWrap(True)
        self.outcome_label.setStyleSheet("color:#8fa7b8; font-size:10px;")
        layout.addWidget(self.outcome_label)

    def load_asset(self, descriptor, mode: str) -> None:
        purpose, steps, outcome = _FAMILY_WORKFLOWS.get(
            descriptor.family,
            (
                f"Edit and prepare this {descriptor.display_name} for use by the project.",
                "Edit  →  validate  →  save  →  preview or build",
                "The status area reports blockers and explains when runtime data is ready.",
            ),
        )
        if self.guides_only:
            purpose = f"{descriptor.display_name}  ·  These tabs are guides. Use Properties for any editable values."
            steps = "Review asset details  →  check dependencies  →  validate"
            outcome = "Check the status below for errors in this asset or its required links."
        mode_note = {
            "import": " Imported source: change import settings, then use Reimport Source.",
            "readonly": " This source is read-only; create or convert a TC asset to make editable changes.",
        }.get(mode, "")
        self.purpose_label.setText(f"{purpose}{mode_note}")
        self.steps_label.setText(f"WORKFLOW  {steps}")
        maturity = str(descriptor.maturity).replace("_", " ").title()
        self.outcome_label.setText(
            f"RESULT  {outcome}  •  Readiness: {maturity}  •  Runtime update: "
            f"{str(descriptor.hot_reload_class).replace('_', ' ')}"
        )
        self.set_state("READY", "#79d7a5")

    def set_state(self, text: str, color: str = "#91cff5") -> None:
        self.state_label.setText(str(text).upper())
        self.state_label.setStyleSheet(
            f"background:#172635; color:{color}; border:1px solid {color}; border-radius:7px; "
            "padding:2px 7px; font-size:9px; font-weight:700;"
        )

    def clear(self) -> None:
        self.guides_only = False
        self.purpose_label.setText("Open an asset to see what it does and the safest way to work with it.")
        self.steps_label.setText("WORKFLOW  Open from Assets  →  follow the editor steps  →  validate  →  preview")
        self.outcome_label.setText("Each asset type opens with task-specific pages and actionable validation.")
        self.set_state("WAITING")


class DedicatedAssetEditor(QWidget):
    previewRequested = Signal(str, str, str)
    effectPlaybackRequested = Signal(str, dict)
    assetSaved = Signal(str, str, str)
    locateRequested = Signal(str)
    statusMessage = Signal(str)
    worldVisualizationRequested = Signal(dict)
    vehicleRigBound = Signal(str)

    def __init__(
        self,
        project_root: str | Path,
        database: AssetDatabase,
        registry: AssetTypeRegistry | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setStyleSheet(ASSET_EDITOR_TABLE_STYLE)
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.registry = registry or builtin_asset_type_registry()
        self.vehicle_level_guard = None
        self.material_actor_action = None
        self.material_view_action = None
        self.operations = AssetOperationsService(self.project_root, database, self.registry)
        self.production = AssetProductionService(self.project_root, database, self.registry)
        self.compiler = AssetGraphCompileService(database, self.registry)
        self.session = AssetEditorSession(self.project_root)
        self._opened_record = None
        self._opened_sidecar = None
        self.compile_failed = False
        self.asset_id = ""
        self._asset_display_name = ""
        self._mode = ""
        self._specialized_dirty = False
        self._applying_snapshot = False
        self._edit_capture_timer = QTimer(self)
        self._edit_capture_timer.setSingleShot(True)
        self._edit_capture_timer.setInterval(350)
        self._edit_capture_timer.timeout.connect(self._capture_edit_snapshot)
        self._specialized_widgets: list[tuple[str, QWidget]] = []
        self._build_ui()
        self._show_empty_state()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(7)
        header = QHBoxLayout()
        self.title_label = QLabel("Asset Editor")
        self.title_label.setStyleSheet("font-size:16px; font-weight:700; color:#eff9ff;")
        header.addWidget(self.title_label)
        self.type_badge = QLabel("NO ASSET")
        self.type_badge.setStyleSheet(
            "background:#172635; color:#91cff5; border:1px solid #29465e; border-radius:8px; padding:2px 8px; font-size:9px; font-weight:700;"
        )
        header.addWidget(self.type_badge)
        self.properties_toggle = QPushButton("Properties", self)
        self.properties_toggle.setCheckable(True)
        self.properties_toggle.setChecked(True)
        self.properties_toggle.setToolTip("Show or hide the asset property list")
        header.addWidget(self.properties_toggle)
        actions = QToolBar("Asset actions", self)
        actions.setMovable(False)
        actions.setFloatable(False)
        actions.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.save_button = QPushButton("Save")
        self.undo_button = QPushButton("Undo")
        self.redo_button = QPushButton("Redo")
        self.compile_button = QPushButton("Compile")
        self.reimport_button = QPushButton("Reimport")
        self.validate_button = QPushButton("Validate")
        self.references_button = QPushButton("References")
        self.locate_button = QPushButton("Locate in Assets")
        self.preview_button = QPushButton("Preview")
        self.preview_button.setObjectName("primaryAction")
        for button in (
            self.save_button, self.undo_button, self.redo_button, self.compile_button,
            self.reimport_button, self.validate_button,
            self.references_button, self.locate_button, self.preview_button,
        ):
            actions.addWidget(button)
        header.addWidget(actions, 1)
        root.addLayout(header)

        self.path_label = QLabel("")
        self.path_label.setStyleSheet("color:#879dad; font-size:10px;")
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.path_label)

        self.workflow_guide = AssetWorkflowGuide(self)
        root.addWidget(self.workflow_guide)

        splitter = QSplitter(Qt.Horizontal, self)
        self.properties = QTreeWidget(splitter)
        self.properties.setHeaderLabels(["Property", "Value"])
        self.properties.setRootIsDecorated(False)
        self.properties.setAlternatingRowColors(True)
        self.properties.setMinimumWidth(310)
        splitter.addWidget(self.properties)
        self.pages = QTabWidget(splitter)
        self.pages.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        splitter.addWidget(self.pages)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([330, 900])
        root.addWidget(splitter, 1)
        self.properties_toggle.toggled.connect(self.properties.setVisible)
        self.diagnostics = QLabel("")
        self.diagnostics.setWordWrap(True)
        self.diagnostics.setStyleSheet("background:#0a121a; color:#9fb7c8; border:1px solid #1b3040; padding:6px;")
        root.addWidget(self.diagnostics)

        self.save_button.clicked.connect(self.save)
        self.undo_button.clicked.connect(self.undo)
        self.redo_button.clicked.connect(self.redo)
        self.compile_button.clicked.connect(self.compile)
        self.reimport_button.clicked.connect(self.reimport)
        self.validate_button.clicked.connect(self.validate)
        self.references_button.clicked.connect(self.show_references)
        self.locate_button.clicked.connect(lambda: self.locateRequested.emit(self.asset_id))
        self.locate_button.setToolTip("Locate this asset in Content Browser (Ctrl+B)")
        self.locate_shortcut = QShortcut(QKeySequence("Ctrl+B"), self)
        self.locate_shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        self.locate_shortcut.activated.connect(lambda: self.locateRequested.emit(self.asset_id))
        self.preview_button.clicked.connect(self.preview)
        self.properties.itemChanged.connect(self._mark_specialized_dirty)
        self.pages.currentChanged.connect(self._refresh_structure_page)
        QShortcut(QKeySequence.Undo, self, activated=self.undo)
        QShortcut(QKeySequence.Redo, self, activated=self.redo)
        # When docked, the workspace owns Ctrl+S for the whole document set.
        if not callable(getattr(self.parent(), "save_all", None)):
            QShortcut(QKeySequence.Save, self, activated=self.save)

    def open_asset(self, asset_id: str) -> bool:
        record = self.database.asset(asset_id)
        if record is None:
            self._show_error(f"The asset is no longer registered: {asset_id}")
            return False
        descriptor = self.registry.descriptor(record.asset_type)
        if descriptor is None:
            self._show_error(f"No editor descriptor is registered for {record.asset_type}.")
            return False
        if self.has_unsaved_changes():
            if self.asset_id == record.asset_id:
                self.statusMessage.emit("Keeping the current working copy open.")
                return True
            # The workspace prompts before navigation. Other callers can still
            # preserve their drafts without relying on the delayed timer.
            self._edit_capture_timer.stop()
            self._capture_edit_snapshot()
        self.asset_id = record.asset_id
        self.compile_failed = False
        self._asset_display_name = record.source_path.name
        self.title_label.setText(self._asset_display_name)
        self.type_badge.setText(descriptor.display_name.upper())
        self.type_badge.setStyleSheet(
            f"background:#172635; color:{descriptor.color}; border:1px solid {descriptor.color}; border-radius:8px; padding:2px 8px; font-size:9px; font-weight:700;"
        )
        self.path_label.setText(str(record.source_path))
        self._applying_snapshot = True
        self._load_properties(record)
        self._build_type_pages(record, descriptor)
        self._applying_snapshot = False
        self._update_actions(record)
        self.workflow_guide.load_asset(descriptor, self._mode)
        self._specialized_dirty = False
        self.validate(silent=True)
        self._opened_record = record
        recovered = self.session.begin(record.asset_id, record.content_hash, self._collect_editor_values())
        if recovered is not None:
            self._apply_editor_values(recovered)
            self.diagnostics.setText("RECOVERED • Unsaved editor state was restored after the previous session.")
        self._update_session_actions()
        return True

    def _load_properties(self, record) -> None:
        self.properties.blockSignals(True)
        self._mode = ""
        self._opened_sidecar = None
        try:
            payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            payload = {}
        values = payload.get("properties") if isinstance(payload, dict) else None
        if isinstance(values, dict):
            self._mode = "authored"
        else:
            try:
                metadata = read_asset_metadata(record.source_path)
            except ValueError:
                metadata = {}
            values = metadata.get("importer_settings") if isinstance(metadata, dict) else None
            self._mode = "import" if isinstance(values, dict) else "readonly"
            if self._mode == "import":
                self._opened_sidecar = deepcopy(metadata)
        self._populate_property_rows(record, values)
        self.properties.blockSignals(False)
        self._specialized_dirty = False

    def _populate_property_rows(self, record, values) -> None:
        self.properties.clear()
        schema = {item.key: item for item in asset_property_schema(record.asset_type)}
        for key, value in dict(values or {}).items():
            definition = schema.get(str(key))
            display = definition.display_name if definition else str(key).replace("_", " ").title()
            rendered = json.dumps(value, separators=(",", ":")) if isinstance(value, (dict, list, bool)) or value is None else str(value)
            item = QTreeWidgetItem([display, rendered])
            item.setData(0, Qt.UserRole, str(key))
            item.setFlags(item.flags() | Qt.ItemIsEditable)
            if definition:
                item.setToolTip(0, definition.tooltip)
                item.setToolTip(1, definition.tooltip)
            if record.asset_type == "tc.vehicle_rig":
                if isinstance(value, str):
                    item.setData(0, Qt.UserRole + 1, "string")
                if key in VehicleRigEditorWidget.MANAGED_FIELDS:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                    item.setToolTip(1, "Edit these settings on the Wheel Setup tab.")
            self.properties.addTopLevelItem(item)
        if self.properties.topLevelItemCount() == 0:
            item = QTreeWidgetItem(["No editable properties", "Use the specialized pages or Reimport settings."])
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.properties.addTopLevelItem(item)
        self.properties.resizeColumnToContents(0)

    def _build_type_pages(self, record, descriptor) -> None:
        # QTabWidget.clear() removes tabs but keeps their controls alive.
        previous_pages = [self.pages.widget(i) for i in range(self.pages.count())]
        self.pages.clear()
        for previous in previous_pages:
            previous.deleteLater()
        self._specialized_widgets = []
        values = self._current_asset_values(record)
        page_names = editor_pages_for_asset(record.asset_type)
        if record.asset_type != "tc.control_rig" and has_structure(values) and "Structure" not in page_names:
            page_names = ("Structure", *page_names)
        first_tool = None
        metrics = None
        guide_icon = self.style().standardIcon(QStyle.SP_MessageBoxInformation)
        for index, name in enumerate(page_names):
            page = QFrame(self.pages)
            layout = QVBoxLayout(page)
            specialized = self._specialized_page(record, name, values)
            if specialized is None:
                if metrics is None:
                    metrics = self._asset_metrics(record)
                title = f"{name} guide"
                guidance = self._page_guidance(record.asset_type, name, metrics)
            else:
                if first_tool is None:
                    first_tool = index
                title = name
                guidance = self._page_task_guidance(record.asset_type, descriptor.family, name, index, len(page_names))

            page.setAccessibleName(title)
            heading = QLabel(title)
            heading.setStyleSheet("font-size:15px; font-weight:700; color:#e7f6ff;")
            layout.addWidget(heading)
            page_help = QLabel(guidance)
            page_help.setObjectName("assetPageGuidance")
            page_help.setWordWrap(True)
            page_help.setStyleSheet(
                "background:#0c1720; color:#9fc6dd; border-left:3px solid #3b83ad; padding:5px 8px;"
            )
            layout.addWidget(page_help)
            if specialized is not None:
                layout.addWidget(specialized, 1)
            else:
                self._add_guide_actions(layout, name)
                layout.addStretch(1)
            # Navigation requests match the original tab text exactly.
            self.pages.addTab(page, name)
            self.pages.setTabToolTip(index, f"{title} — {guidance}")
            if specialized is None:
                self.pages.setTabIcon(index, guide_icon)
                self.pages.tabBar().setAccessibleTabName(index, title)
        self.workflow_guide.guides_only = first_tool is None
        self.pages.setCurrentIndex(first_tool if first_tool is not None else 0)

    def _add_guide_actions(self, layout: QVBoxLayout, name: str) -> None:
        """Use the existing editor controls. A guide never builds or writes an asset."""
        row = QHBoxLayout()
        first = self.properties.topLevelItem(0)
        if first is not None and first.data(0, Qt.UserRole) is not None:
            show = QPushButton("Show properties")
            show.setAccessibleDescription("Move focus to the asset's property values.")
            show.clicked.connect(self._focus_asset_properties)
            row.addWidget(show)
        references = any(term in name.casefold() for term in ("uses", "usage", "dependenc", "reference"))
        action = QPushButton("View dependencies" if references else "Validate asset")
        action.clicked.connect(self.references_button.click if references else self.validate_button.click)
        row.addWidget(action)
        row.addStretch(1)
        layout.addLayout(row)

    def _focus_asset_properties(self) -> None:
        self.properties_toggle.setChecked(True)
        splitter = self.properties.parentWidget()
        if isinstance(splitter, QSplitter) and not splitter.sizes()[0]:
            splitter.setSizes([self.properties.minimumWidth(), max(1, splitter.width() - self.properties.minimumWidth())])
        item = self.properties.currentItem() or self.properties.topLevelItem(0)
        if item is not None:
            self.properties.setCurrentItem(item, 1)
            self.properties.scrollToItem(item)
        self.properties.setFocus(Qt.ShortcutFocusReason)

    def _current_asset_values(self, record) -> dict[str, Any]:
        if self._mode == "authored":
            try:
                payload = json.loads(record.source_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                return {}
            return dict(payload.get("properties") or {})
        try:
            return dict(read_asset_metadata(record.source_path).get("importer_settings") or {})
        except ValueError:
            return {}

    def _specialized_page(self, record, page_name: str, values: dict[str, Any]) -> QWidget | None:
        # Asset-specific pages take precedence over shared graph and curve editors.
        for build_page in (
            self._build_character_page,
            self._build_structure_and_world_page,
            self._build_sequence_and_surface_page,
            self._build_prefab_physics_and_ik_page,
            self._build_geometry_and_rig_page,
            self._build_input_effects_and_validation_page,
            self._build_animation_and_timeline_page,
            self._build_graph_and_media_page,
            self._build_project_and_gameplay_page,
        ):
            page = build_page(record, page_name, values)
            if page is not None:
                return page
        return None

    def _register_editable_page(self, key: str, widget: QWidget) -> QWidget:
        if isinstance(widget, (MaterialPreviewEditorWidget, MaterialInstancePreviewEditorWidget)):
            from .asset_editors.material_actions import add_material_actions

            add_material_actions(self, widget, self.asset_id)
            if isinstance(widget, MaterialPreviewEditorWidget):
                widget.beforeCommand.connect(self._finish_pending_edit)
        self._specialized_widgets.append((key, widget))
        widget.changed.connect(self._mark_specialized_dirty)
        return widget

    def _build_character_page(self, record, page_name: str, values: dict[str, Any]) -> QWidget | None:
        if record.asset_type == "tc.combat_damage_profile" and page_name == "Body Zones":
            widget = CombatDamageProfileEditorWidget(self)
            widget.load_settings(values)
            widget.changed.connect(self._mark_specialized_dirty)
            self._specialized_widgets.append(("__combat_damage_profile__", widget))
            return widget
        if record.asset_type == "tc.combat_damage_profile" and page_name == "Hit Volumes":
            widget = CombatHitVolumeEditorWidget(self.database, self)
            widget.load_settings(values)
            widget.changed.connect(self._mark_specialized_dirty)
            self._specialized_widgets.append(("__combat_hit_volumes__", widget))
            return widget
        if record.asset_type == "tc.inventory_definition" and page_name == "Capacity & Slots":
            widget = InventoryLoadoutEditorWidget(self.database, self)
            widget.load_settings(values)
            widget.changed.connect(self._mark_specialized_dirty)
            self._specialized_widgets.append(("__inventory_loadout__", widget))
            return widget
        if record.asset_type == "tc.facial_rig" and page_name == "Face Preview":
            widget = FacialPerformanceEditorWidget(self)
            widget.load_settings(values)
            widget.changed.connect(self._mark_specialized_dirty)
            self._specialized_widgets.append(("__facial_performance__", widget))
            return widget
        if record.asset_type == "tc.facial_rig" and page_name == "Skin, Eyes & Hair":
            widget = CharacterSurfaceMaterialSetEditorWidget(self)
            widget.load_settings(values)
            widget.changed.connect(self._mark_specialized_dirty)
            self._specialized_widgets.append(("__character_surfaces__", widget))
            return widget
        if record.asset_type == "tc.facial_rig" and page_name == "Solver":
            widget = FacialCalibrationEditorWidget(self)
            widget.load_settings(values)
            widget.changed.connect(self._mark_specialized_dirty)
            self._specialized_widgets.append(("__facial_calibration__", widget))
            return widget
        if record.asset_type == "tc.facial_rig" and page_name == "Correctives":
            widget = FacialCorrectivesEditorWidget(self)
            widget.load_settings(values)
            widget.changed.connect(self._mark_specialized_dirty)
            self._specialized_widgets.append(("__facial_correctives__", widget))
            return widget
        rig_pages = {
            "tc.rig_definition": "Hierarchy", "tc.rig_mapping": "Body Roles", "tc.rig_module": "Nodes",
            "tc.control_shape_library": "Shapes", "tc.constraint_graph": "Constraints",
            "tc.deformer_graph": "Deformer Graph", "tc.corrective_shape_set": "Shapes",
            "tc.pose_library": "Poses", "tc.rig_test_pose_set": "Test Poses",
            "tc.rig_calibration_profile": "Measurements", "tc.blend_shape_rig": "Channels",
            "tc.pose_space_deformer": "Drivers", "tc.muscle_rig": "Muscles",
            "tc.facial_rig": "Controls", "tc.body_rig": "Controls",
            "tc.retarget_profile": "Chain Mapping",
        }
        if record.asset_type in RIG_ASSET_TYPES and page_name == rig_pages.get(record.asset_type):
            widget = RigAssetStructuredEditorWidget(record.asset_type, self)
            widget.load_settings(values)
            widget.changed.connect(self._mark_specialized_dirty)
            widget.correctiveTransferRequested.connect(self.export_corrective_transfer_package)
            self._specialized_widgets.append(("__rig_asset__", widget))
            return widget
        rig_editor_pages = EDITOR_PAGES.get(record.asset_type, ())
        if record.asset_type in RIG_ASSET_TYPES and rig_editor_pages and page_name == rig_editor_pages[0]:
            widget = RigAssetRelationshipViewportWidget(record.asset_type, self)
            widget.load_settings(values)
            self._specialized_widgets.append(("__rig_relationship_view__", widget))
            return widget
        return None

    def _build_structure_and_world_page(self, record, page_name: str, values: dict[str, Any]) -> QWidget | None:
        if page_name == "Structure":
            widget = AssetStructureViewerWidget(self)
            widget.load_structure(values, self._linked_skeleton_bones(values))
            self._specialized_widgets.append(("__structure__", widget))
            return widget
        if page_name == "Layout & Hierarchy" and record.asset_type == "tc.ui_document":
            widget = UIDocumentEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__ui_document__", widget)
        if page_name == "Graph" and record.asset_type == "tc.procedural_graph":
            widget = AssetNodeGraphWidget("procedural_geometry", self)
            widget.load_graph(dict(values.get("graph") or {}))
            return self._register_editable_page("graph", widget)
        if page_name == "Geometry Preview" and record.asset_type == "tc.procedural_graph":
            return ProceduralGeometryPreviewWidget(self.project_root, self.database, record.asset_id, self)
        if page_name == "Diagnostics" and record.asset_type == "tc.procedural_graph":
            return ProceduralDiagnosticsWidget(self.project_root, self.database, record.asset_id, self)
        world_primary_pages = {
            "tc.terrain": "Sculpt", "tc.foliage_type": "Placement", "tc.biome": "Biome Preview",
            "tc.navigation_mesh": "Navigation Preview", "tc.lighting_scenario": "Lighting Preview",
            "tc.data_layer": "Layer Contents", "tc.hlod_layer": "Clustering", "tc.world_partition": "World Grid",
        }
        if record.asset_type in world_primary_pages and page_name == world_primary_pages[record.asset_type]:
            widget = WorldAssetAuthoringWidget(
                WorldAssetService(self.project_root, self.database), record.asset_id, record.asset_type, self,
            )
            self._specialized_widgets.append(("__world_asset__", widget))
            widget.changed.connect(self._mark_specialized_dirty)
            widget.visualizationChanged.connect(self.worldVisualizationRequested)
            widget.load_settings(values)
            return widget
        if record.asset_type == "tc.navigation_mesh" and page_name in {"Agents", "Areas & Costs", "Links", "Build", "Runtime Debug"}:
            widget = NavigationToolsEditorWidget(
                WorldAssetService(self.project_root, self.database), record.asset_id, page_name, self,
            )
            self._specialized_widgets.append(("__navigation__", widget))
            widget.changed.connect(self._mark_specialized_dirty)
            widget.visualizationChanged.connect(self.worldVisualizationRequested)
            widget.load_settings(values)
            return widget
        return None

    def _build_sequence_and_surface_page(self, record, page_name: str, values: dict[str, Any]) -> QWidget | None:
        if page_name == "Sequence" and record.asset_type == "tc.level_sequence":
            widget = SequenceEditorWidget(database=self.database, parent=self)
            widget.load_settings(values)
            return self._register_editable_page("__sequence__", widget)
        if page_name == "Curve Editor" and record.asset_type == "tc.level_sequence":
            widget = SequenceCurveEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__sequence_curves__", widget)
        if page_name == "Bindings" and record.asset_type == "tc.level_sequence":
            widget = SequenceBindingsEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__sequence_bindings__", widget)
        if page_name == "Render & Export" and record.asset_type == "tc.level_sequence":
            widget = SequenceRenderExportWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__sequence_render__", widget)
        if page_name == "Parent & Overrides" and record.asset_type == "tc.material_instance":
            widget = MaterialInstanceEditorWidget(self.project_root, self.database, record.asset_id, self)
            widget.load_settings(values)
            return self._register_editable_page("__material_instance__", widget)
        if page_name == "Preview" and record.asset_type == "tc.material_instance":
            widget = MaterialInstancePreviewEditorWidget(self.project_root, self.database, record.asset_id, self)
            widget.load_settings(values)
            return self._register_editable_page("__material_instance_preview__", widget)
        if page_name == "Permutation Cost" and record.asset_type == "tc.material_instance":
            widget = MaterialInstanceCostEditorWidget(self.project_root, self.database, record.asset_id, self)
            widget.load_settings(values)
            self._specialized_widgets.append(("__material_instance_cost__", widget))
            return widget
        if page_name == "Compile" and record.asset_type == "tc.material":
            widget = MaterialCompileInspectorWidget(self)
            widget.load_settings(values)
            self._specialized_widgets.append(("__material_compile__", widget))
            return widget
        if page_name == "Parameters" and record.asset_type == "tc.material":
            widget = MaterialParameterEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__material_parameters__", widget)
        if page_name == "Generated Code" and record.asset_type == "tc.shader_graph":
            widget = ShaderGeneratedCodeWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__shader_code__", widget)
        if page_name == "Preview & Import" and record.asset_type == "tc.texture":
            widget = TextureInspectorEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__texture_import__", widget)
        if page_name == "Channels" and record.asset_type == "tc.texture":
            widget = TextureChannelEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__texture_channels__", widget)
        if page_name == "Mips" and record.asset_type == "tc.texture":
            widget = TextureMipEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__texture_mips__", widget)
        if page_name == "Compression" and record.asset_type == "tc.texture":
            widget = TexturePlatformEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__texture_platforms__", widget)
        return None

    def _build_prefab_physics_and_ik_page(self, record, page_name: str, values: dict[str, Any]) -> QWidget | None:
        if page_name == "Hierarchy" and record.asset_type == "tc.prefab":
            widget = PrefabHierarchyEditorWidget(self.project_root, self.database, record.asset_id, self)
            widget.load_settings(values)
            return self._register_editable_page("__prefab__", widget)
        if page_name == "Setup & Paint" and record.asset_type == "tc.cloth":
            widget = ClothSetupEditorWidget(self)
            widget.load_settings(values)
            self._specialized_widgets.append(("__cloth__", widget))
            widget.changed.connect(self._mark_specialized_dirty)
            widget.paint_requested.connect(
                lambda map_name: self.statusMessage.emit(
                    f"Preview this Cloth asset in Garden and choose {str(map_name).replace('_', ' ').title()} from Paint Target."
                )
            )
            return widget
        if page_name == "Fabric Properties" and record.asset_type == "tc.fabric_material":
            widget = FabricMaterialEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__fabric__", widget)
        if page_name == "Bodies & Constraints" and record.asset_type == "tc.physics_asset":
            widget = PhysicsAssetEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__physics_asset__", widget)
        if page_name == "Physical Animation" and record.asset_type == "tc.physics_asset":
            widget = PhysicsPhysicalAnimationEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__physics_animation__", widget)
        if page_name == "Profiles" and record.asset_type == "tc.physics_asset":
            widget = PhysicsSolverProfilesEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__physics_profiles__", widget)
        if page_name == "Constraint Setup" and record.asset_type == "tc.physics_constraint":
            widget = PhysicsConstraintAssetEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__physics_constraint__", widget)
        if page_name == "Chains & Goals" and record.asset_type == "tc.ik_rig":
            widget = IKRigEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__ik_rig__", widget)
        if page_name == "Chain Mapping" and record.asset_type == "tc.ik_retargeter":
            widget = IKRetargeterEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__ik_retargeter__", widget)
        return None

    def _build_geometry_and_rig_page(self, record, page_name: str, values: dict[str, Any]) -> QWidget | None:
        if page_name == "Pipeline" and record.asset_type == "tc.geometry_optimization_profile":
            widget = GeometryOptimizationEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__geometry_optimization__", widget)
        if page_name == "Groups, Guides & LODs" and record.asset_type == "tc.groom":
            widget = GroomEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__groom__", widget)
        if page_name == "Binding Setup" and record.asset_type == "tc.groom_binding":
            widget = GroomBindingEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__groom_binding__", widget)
        if page_name == "Fiber Properties" and record.asset_type == "tc.hair_material":
            widget = HairMaterialEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__hair_material__", widget)
        if page_name == "Preview" and record.asset_type == "tc.material":
            widget = MaterialPreviewEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__material_preview__", widget)
        if page_name == "Viewport" and record.asset_type in {"tc.static_mesh", "tc.skeletal_mesh"}:
            widget = MeshInspectionEditorWidget(record.source_path, record.asset_type, self, database=self.database)
            widget.load_settings(values)
            return self._register_editable_page("__mesh_inspection__", widget)
        if page_name == "LODs" and record.asset_type in {"tc.static_mesh", "tc.skeletal_mesh"}:
            widget = MeshLodEditorWidget(self)
            widget.load_lods(list(values.get("lods") or ()))
            return self._register_editable_page("lods", widget)
        if page_name == "Geometry" and record.asset_type in {"tc.static_mesh", "tc.skeletal_mesh"}:
            widget = MeshGeometryEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__mesh_geometry__", widget)
        if page_name == "Materials" and record.asset_type in {"tc.static_mesh", "tc.skeletal_mesh"}:
            widget = MeshMaterialSlotsEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__mesh_materials__", widget)
        if page_name == "LODs & Bone LODs" and record.asset_type == "tc.skeletal_mesh":
            widget = CharacterLodEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__character_lods__", widget)
        if page_name == "Ground IK" and record.asset_type == "tc.procedural_animation_profile":
            widget = ProceduralIKEditorWidget(self)
            widget.load_limbs(list(values.get("limbs") or ()))
            return self._register_editable_page("limbs", widget)
        if page_name == "Wheel Setup" and record.asset_type == "tc.vehicle_rig":
            widget = VehicleRigEditorWidget(self)
            widget.bindRequested.connect(self._bind_vehicle_to_level)
            widget.referenceRequested.connect(self._apply_vehicle_reference)
            widget.load_linkage(values)
            widget.load_wheels(list(values.get("wheels") or ()))
            return self._register_editable_page("wheels", widget)
        return None

    def _apply_vehicle_reference(self, reference: str) -> None:
        """Stage the complete setup as one undoable edit without writing a level."""
        if not self.asset_id:
            return
        before = self._collect_editor_values()
        try:
            after = VehicleRigEditorWidget.reference_settings(before, reference)
        except ValueError as exc:
            self.diagnostics.setText(f"Reference unchanged • {exc}")
            return
        self._edit_capture_timer.stop()
        self.session.record(before, "Before vehicle reference")
        self._apply_editor_values(after)
        self.session.record(after, "Apply vehicle reference")
        self.session.write_recovery(after)
        self._specialized_dirty = self.session.dirty
        self._update_session_actions()
        self.diagnostics.setText(
            "Reference applied • Low-speed steering fitted to the published turning circle. "
            "Review the mounts and bindings, then Save or Undo."
        )

    def _bind_vehicle_to_level(self) -> bool:
        from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
        from tech_connector.game_engine.authoring.level_actor_authoring_service import reserve_actor_ids
        from .asset_editors.rigs import VehicleRigBindingDialog

        def saved_rig():
            if self.has_unsaved_changes() or self.compile_failed:
                raise ValueError("Save and validate the vehicle rig before binding.")
            return self._require_current_asset()

        written = False
        try:
            rig = saved_rig()
            api = TCEditorAPI(self.project_root, database=self.database, registry=self.registry)
            levels = [
                item for item in self.database.list_assets(status="ready")
                if item.asset_type == "tc.level" and item.source_path.is_file()
                and item.source_path.is_relative_to(self.project_root)
            ]
            if not levels:
                raise ValueError("Save a level with a dynamic chassis first, or create a Vehicle template.")
            dialog = VehicleRigBindingDialog(api, rig, levels, self)
            try:
                if not dialog.exec():
                    return False
                level = dialog.selected_level
                actor = dialog.chassis.currentText()
                if not dialog.apply_button.isEnabled():
                    raise ValueError("Choose a chassis and confirm any rig replacement.")
                if saved_rig() != rig or self.database.asset(level.asset_id) != level:
                    raise ValueError("The level or rig changed. Reopen the binding dialog and review the new version.")
                if self.vehicle_level_guard:
                    self.vehicle_level_guard(level.source_path)
                with reserve_actor_ids(level.asset_id, level.content_hash, ()):
                    result = api.bind_level_vehicle_rig(
                        level.asset_id, actor, rig.asset_id,
                        create_wheel_meshes=dialog.create_meshes.isChecked(),
                        fit_cargo_body=dialog.cargo_body.isChecked(),
                    )
                written = True
                self.vehicleRigBound.emit(str(level.source_path))
                matches = [row for row in api.level_actors(level.asset_id) if row.get("name") == actor]
                if len(matches) != 1 or (matches[0].get("vehicle_rig_source") or {}).get("asset_id") != rig.asset_id:
                    raise RuntimeError("Could not verify the saved link. Inspect the level before retrying.")
                message = f"Bound {len(result['wheel_ids'])} wheels to {actor} in {level.source_path.name}."
            finally:
                dialog.deleteLater()
        except (KeyError, ValueError, OSError, RuntimeError) as exc:
            message = ("Level written. " if written else "Binding blocked. ") + str(exc)
            self.diagnostics.setText(message)
            self.statusMessage.emit(message)
            return False
        self.diagnostics.setText(message)
        self.statusMessage.emit(message)
        return True

    def _build_input_effects_and_validation_page(self, record, page_name: str, values: dict[str, Any]) -> QWidget | None:
        if page_name == "Actions" and record.asset_type == "tc.input_map":
            widget = InputActionsEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__input_actions__", widget)
        if page_name == "Contexts" and record.asset_type == "tc.input_map":
            widget = InputContextsEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__input_contexts__", widget)
        if page_name == "Bindings" and record.asset_type == "tc.input_map":
            widget = InputMapEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__input_map__", widget)
        if page_name == "Live Input Debug" and record.asset_type == "tc.input_map":
            widget = InputLiveDebugWidget(self)
            widget.load_settings(values)
            self._specialized_widgets.append(("__input_debug__", widget))
            return widget
        if page_name == "Profiler" and record.asset_type == "tc.effect_system":
            widget = FxBudgetProfilerWidget(self)
            widget.load_effect(values)
            return self._register_editable_page("__fx_profiler__", widget)
        if page_name == "AI Create" and record.asset_type == "tc.effect_system":
            widget = AIFxCreationEditorWidget(self)
            widget.load_settings(values)
            widget.proposalApplied.connect(self._apply_ai_fx_preview)
            widget.mediaGenerationRequested.connect(self._generate_ai_fx_media)
            self._specialized_widgets.append(("__ai_fx_create__", widget))
            return widget
        if page_name == "Validation" and record.asset_type == "tc.build_profile":
            widget = BuildProfileEditorWidget(self.database, self)
            widget.load_settings(values)
            return self._register_editable_page("__build_profile__", widget)
        return None

    def _build_animation_and_timeline_page(self, record, page_name: str, values: dict[str, Any]) -> QWidget | None:
        if page_name == "Weights" and record.asset_type == "tc.skin_binding":
            widget = SkinWeightsEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__skin_weights__", widget)
        if page_name == "Deformers" and record.asset_type == "tc.skin_binding":
            widget = SkinDeformerStackEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__skin_deformers__", widget)
        if page_name == "Transfer" and record.asset_type == "tc.skin_binding":
            widget = SkinTransferEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__skin_transfer__", widget)
        if page_name == "Export" and record.asset_type == "tc.skin_binding":
            widget = SkinExportEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__skin_export__", widget)
        if page_name == "Hierarchy" and record.asset_type == "tc.skeleton":
            widget = SkeletonHierarchyEditorWidget(self)
            widget.load_settings(values)
            from .reference_pose_dialog import stage_reference_pose_update
            widget.poseUpdateRequested.connect(lambda: stage_reference_pose_update(self))
            return self._register_editable_page("__skeleton_hierarchy__", widget)
        if page_name == "Sockets" and record.asset_type == "tc.skeleton":
            widget = SkeletonSocketsEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__skeleton_sockets__", widget)
        if page_name == "Retarget Pose" and record.asset_type == "tc.skeleton":
            widget = SkeletonRetargetPoseEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__skeleton_retarget__", widget)
        if page_name == "Blend Space" and record.asset_type == "tc.blend_space":
            widget = BlendSpaceEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__blend_space__", widget)
        if page_name == "Parameters" and record.asset_type == "tc.animation_controller":
            widget = AnimationControllerParametersEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__animation_parameters__", widget)
        if page_name == "State Machine" and record.asset_type == "tc.animation_controller":
            widget = AnimationStateMachineEditorWidget(self.project_root, self.database, self)
            widget.load_settings(values)
            return self._register_editable_page("__animation_state_machine__", widget)
        if page_name == "Transitions" and record.asset_type == "tc.animation_controller":
            widget = AnimationControllerTransitionsEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__animation_transitions__", widget)
        if page_name == "Debugger" and record.asset_type == "tc.animation_controller":
            widget = AnimationControllerDebuggerWidget(self)
            widget.load_settings(values)
            self._specialized_widgets.append(("__animation_debugger__", widget))
            return widget
        if page_name == "System Timeline" and record.asset_type == "tc.effect_system":
            widget = EffectTimelineEditorWidget(self)
            widget.load_settings(values)
            self._specialized_widgets.append(("__effect_timeline__", widget))
            widget.changed.connect(self._mark_specialized_dirty)
            widget.playbackRequested.connect(self.effectPlaybackRequested)
            return widget
        if page_name == "Scalability" and record.asset_type == "tc.effect_system":
            widget = EffectScalabilityEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__effect_scalability__", widget)
        return None

    def _build_graph_and_media_page(self, record, page_name: str, values: dict[str, Any]) -> QWidget | None:
        graph_pages = {
            "Material Graph": "material", "Shader Graph": "shader", "Pose Graph": "animation_state",
            "Event Graph": "gameplay", "Solver Graph": "simulation", "Components": "gameplay_components",
            "Rig Graph": "control_rig", "Sound Graph": "audio",
        }
        if page_name in graph_pages and not (record.asset_type == "tc.gameplay_class" and page_name == "Components"):
            widget = AssetNodeGraphWidget(
                graph_pages[page_name], self, project_root=self.project_root,
                database=self.database, asset_id=record.asset_id,
            )
            widget.load_graph(dict(values.get("event_graph") or values.get("pose_graph") or values.get("graph") or values.get("solver_graph") or {}))
            key = "event_graph" if record.asset_type == "tc.gameplay_class" and page_name == "Event Graph" else ("solver_graph" if page_name == "Solver Graph" else ("pose_graph" if page_name == "State Graph" else "graph"))
            self._specialized_widgets.append((key, widget))
            widget.changed.connect(self._mark_specialized_dirty)
            return widget
        if record.asset_type == "tc.animation_clip" and page_name == "Timeline":
            widget = AnimationClipTimelineEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__animation_timeline__", widget)
        if record.asset_type == "tc.animation_clip" and page_name == "Curves":
            widget = AnimationClipCurvesEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__animation_curves__", widget)
        if record.asset_type == "tc.animation_clip" and page_name == "Events":
            widget = AnimationClipEventsEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__animation_events__", widget)
        if record.asset_type == "tc.animation_clip" and page_name == "Root Motion":
            widget = AnimationRootMotionEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__animation_root_motion__", widget)
        if record.asset_type == "tc.animation_clip" and page_name == "Compression":
            widget = AnimationCompressionEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__animation_compression__", widget)
        if page_name == "Curves":
            widget = AssetCurveEditorWidget(self)
            widget.load_keys(list(values.get("curves") or ()))
            return self._register_editable_page("curves", widget)
        if page_name == "Waveform":
            widget = AudioWaveformEditorWidget(self)
            widget.load_audio(record.source_path, values)
            return self._register_editable_page("audio_edit", widget)
        if page_name == "Mixer" and record.asset_type == "tc.audio_mixer":
            widget = AudioMixerEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__audio_mixer__", widget)
        if page_name == "Distance" and record.asset_type == "tc.audio_attenuation":
            widget = AudioAttenuationEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__audio_attenuation__", widget)
        return None

    def _build_project_and_gameplay_page(self, record, page_name: str, values: dict[str, Any]) -> QWidget | None:
        if page_name == "Fields" and record.asset_type in {"tc.data_schema", "tc.struct"}:
            widget = DataSchemaEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__data_schema__", widget)
        if page_name == "Project" and record.asset_type == "tc.project_settings":
            widget = ProjectSettingsEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__project_settings__", widget)
        if page_name == "Component Hierarchy" and record.asset_type == "tc.component_archetype":
            widget = ComponentArchetypeEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__component_archetype__", widget)
        if page_name == "Class Definition" and record.asset_type == "tc.gameplay_class":
            widget = GameplayClassDefinitionEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__gameplay_class__", widget)
        if page_name == "Components" and record.asset_type == "tc.gameplay_class":
            widget = ComponentArchetypeEditorWidget(self)
            widget.load_settings(values)
            return self._register_editable_page("__gameplay_components__", widget)
        if page_name == "Debugger" and record.asset_type == "tc.gameplay_class":
            return GameplayClassDebuggerWidget(self.project_root, self.database, record.asset_id, self)
        if page_name == "Emitter Stack":
            widget = EmitterStackEditorWidget(self)
            widget.load_emitters(list(values.get("emitters") or ()))
            return self._register_editable_page("emitters", widget)
        if page_name in {"Collision", "Collision Preview"}:
            widget = CollisionGenerationEditorWidget(self)
            widget.load_settings(dict(values.get("collision") or {}))
            return self._register_editable_page("collision", widget)
        return None

    def _linked_skeleton_bones(self, values: dict[str, Any]) -> list[dict[str, Any]] | None:
        skeleton_id = str(values.get("skeleton_id") or "")
        if not skeleton_id:
            return None
        record = self.database.asset(skeleton_id)
        if record is None:
            return None
        try:
            payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        properties = payload.get("properties") if isinstance(payload, dict) else None
        bones = properties.get("bones") if isinstance(properties, dict) else None
        return [dict(bone) for bone in bones if isinstance(bone, dict)] if isinstance(bones, list) else None

    def _refresh_structure_page(self, *args) -> None:
        if self._applying_snapshot or self.pages.currentWidget() is None:
            return
        for key, widget in self._specialized_widgets:
            if key == "__structure__" and self.pages.currentWidget().isAncestorOf(widget):
                values = self._collect_editor_values()
                widget.load_structure(values, self._linked_skeleton_bones(values))
                break

    def _mark_specialized_dirty(self, *args) -> None:
        if self._applying_snapshot:
            return
        if args and isinstance(args[0], QTreeWidgetItem):
            properties = self._property_tree_values()
            for _key, widget in self._specialized_widgets:
                if isinstance(widget, VehicleRigEditorWidget):
                    widget.steer_stop = properties.get("maximum_steer_angle", 32.)
                    widget.mass = properties.get("mass", widget.mass)
                elif isinstance(widget, MaterialPreviewEditorWidget):
                    # Read just the edited property. Stale rows must never reset another control.
                    key = str(args[0].data(0, Qt.UserRole) or "")
                    preview_values = widget.settings()
                    if key in preview_values or key in widget.OPTIONAL_FIELDS:
                        preview_values[key] = properties[key]
                        widget.load_settings({**properties, **preview_values})
                elif isinstance(widget, InputMapEditorWidget):
                    widget.load_settings(properties)
                elif isinstance(widget, FxBudgetProfilerWidget):
                    widget.load_effect(properties)
                elif isinstance(widget, BuildProfileEditorWidget):
                    widget.load_settings(properties)
                elif isinstance(widget, SkinWeightsEditorWidget):
                    widget.load_settings(properties)
        sender = self.sender()
        if isinstance(sender, MaterialPreviewEditorWidget):
            managed = sender.settings()
            rows = {self.properties.topLevelItem(i).data(0, Qt.UserRole): self.properties.topLevelItem(i)
                    for i in range(self.properties.topLevelItemCount())}
            with QSignalBlocker(self.properties):
                removed = (rows.keys() - managed.keys()) & sender.OPTIONAL_FIELDS
                if managed.keys() - rows.keys() or removed:
                    record = self.database.asset(self.asset_id)
                    if record is not None:
                        self._populate_property_rows(record, self._collect_editor_values())
                else:
                    for key, value in managed.items():
                        text = value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
                        if rows[key].text(1) != text:
                            rows[key].setText(1, text)
        elif isinstance(sender, VehicleRigEditorWidget):
            # Rebuild the property tree only when an optional section changes membership.
            # A wheel edit should not query the asset database or reset the property view.
            managed = {"wheels": sender.wheels()}
            sender.apply_linkage(managed)
            rows = [self.properties.topLevelItem(i) for i in range(self.properties.topLevelItemCount())]
            current = {row.data(0, Qt.UserRole): row for row in rows
                       if row.data(0, Qt.UserRole) in sender.MANAGED_FIELDS}
            with QSignalBlocker(self.properties):
                if current.keys() == managed.keys():
                    for key, row in current.items():
                        row.setText(1, json.dumps(managed[key], separators=(",", ":")))
                else:
                    record = self.database.asset(self.asset_id)
                    if record is not None:
                        self._populate_property_rows(record, self._collect_editor_values())
        elif isinstance(sender, SequenceEditorWidget):
            sequence_values = sender.settings()
            for _key, widget in self._specialized_widgets:
                if isinstance(widget, (SequenceCurveEditorWidget, SequenceBindingsEditorWidget, SequenceRenderExportWidget)):
                    widget.load_settings(sequence_values)
        elif isinstance(sender, SequenceBindingsEditorWidget):
            for _key, widget in self._specialized_widgets:
                if isinstance(widget, SequenceEditorWidget):
                    widget._values["bindings"] = sender.bindings()
                    widget._rebuild()
        elif isinstance(sender, SequenceRenderExportWidget):
            for _key, widget in self._specialized_widgets:
                if isinstance(widget, SequenceEditorWidget):
                    widget._values["render_settings"] = sender.render_settings()
        if isinstance(sender, MaterialInstanceEditorWidget):
            instance_values = sender.settings()
            for _key, widget in self._specialized_widgets:
                if isinstance(widget, MaterialInstancePreviewEditorWidget):
                    instance_values.update(widget.settings())
            for _key, widget in self._specialized_widgets:
                if isinstance(widget, (MaterialInstancePreviewEditorWidget, MaterialInstanceCostEditorWidget)):
                    widget.load_instance_settings(instance_values)
        if isinstance(sender, (AssetNodeGraphWidget, MaterialPreviewEditorWidget, MaterialParameterEditorWidget)):
            values = self._collect_editor_values()
            for _key, widget in self._specialized_widgets:
                if isinstance(widget, MaterialPreviewEditorWidget) and sender is not widget:
                    widget.update_inputs(values)
                elif isinstance(widget, MaterialCompileInspectorWidget):
                    widget.load_settings(values)
                elif isinstance(widget, ShaderGeneratedCodeWidget):
                    widget.load_settings(values)
        if isinstance(sender, EmitterStackEditorWidget):
            effect_values = self._property_tree_values()
            effect_values["emitters"] = sender.emitters()
            for _key, widget in self._specialized_widgets:
                if isinstance(widget, FxBudgetProfilerWidget):
                    effect_values["scalability"] = widget.scalability()
                    widget.load_effect(effect_values)
        if isinstance(sender, (MeshLodEditorWidget, CharacterLodEditorWidget, MeshMaterialSlotsEditorWidget)):
            mesh_values: dict[str, Any] = {}
            if isinstance(sender, MeshLodEditorWidget):
                mesh_values["lods"] = sender.lods()
            else:
                mesh_values.update(sender.settings())
            for _key, widget in self._specialized_widgets:
                if isinstance(widget, MeshInspectionEditorWidget): widget.update_related_settings(mesh_values)
        if isinstance(sender, (AnimationStateMachineEditorWidget, AnimationControllerParametersEditorWidget, AnimationControllerTransitionsEditorWidget)):
            controller_values = self._collect_editor_values()
            for _key, widget in self._specialized_widgets:
                if isinstance(widget, AnimationControllerDebuggerWidget): widget.load_settings(controller_values)
        if isinstance(sender, NavigationToolsEditorWidget):
            navigation_values = self._collect_editor_values()
            for _key, widget in self._specialized_widgets:
                if widget is not sender and isinstance(widget, (NavigationToolsEditorWidget, WorldAssetAuthoringWidget)):
                    widget.load_settings(navigation_values)
        self._specialized_dirty = True
        self.workflow_guide.set_state("UNSAVED", "#f3cf62")
        self.diagnostics.setText("UNSAVED • Specialized editor values changed. Save to update the asset and invalidate its cook.")
        self._edit_capture_timer.start()

    def _apply_ai_fx_preview(self, properties: dict[str, Any]) -> None:
        """Stage an AI proposal in the normal editor session so Save/Undo stay canonical."""
        if not self.asset_id:
            return
        self._edit_capture_timer.stop()
        self.session.record(self._collect_editor_values(), "Before AI FX Apply")
        self._apply_editor_values(deepcopy(dict(properties)))
        self._specialized_dirty = True
        self.session.record(self._collect_editor_values(), "Apply AI FX Preview")
        self.session.write_recovery(self._collect_editor_values())
        self.workflow_guide.set_state("AI PREVIEW", "#6ee7b7")
        self.diagnostics.setText("AI PREVIEW APPLIED • Review the real emitter stack and viewport. Save to write the asset, or Undo to restore it.")
        self._update_session_actions()

    def _generate_ai_fx_media(self, proposal: dict[str, Any]) -> None:
        """Save the reviewed effect, generate native media, and reload canonical properties."""
        if not self.asset_id:
            return
        try:
            if not self.save(compile_after=False):
                raise RuntimeError("Save the Effect System before generating its media assets.")
            receipt = generate_and_wire_fx_media(
                self.project_root, self.database, EffectAssetService(self.project_root, self.database),
                self.asset_id, proposal,
            )
            self._apply_editor_values(dict(receipt["properties"]))
            updated = self.database.asset(self.asset_id)
            if updated is not None:
                self._opened_record = updated
                self.session.source_hash = updated.content_hash
                self.session.mark_saved(dict(receipt["properties"]))
            self._specialized_dirty = False
            self.workflow_guide.set_state("MEDIA READY", "#6ee7b7")
            self.diagnostics.setText(
                f"MEDIA READY • Generated and wired {len(receipt['created_assets'])} native asset(s). "
                "Their source files remain editable and recoverable."
            )
            self._update_session_actions()
        except Exception as exc:
            QMessageBox.warning(self, "Generate FX Media Failed", str(exc))

    def apply_world_viewport_stroke(self, u: float, v: float, erase: bool = False) -> bool:
        for _key, widget in self._specialized_widgets:
            if isinstance(widget, WorldAssetAuthoringWidget) and widget.type_id in {"tc.terrain", "tc.foliage_type"}:
                widget._stroke(float(u), float(v), bool(erase))
                return True
        return False

    def _collect_editor_values(self) -> dict[str, Any]:
        values = self._property_tree_values()
        for key, widget in self._specialized_widgets:
            if isinstance(widget, AssetNodeGraphWidget):
                values[key] = widget.graph()
            elif isinstance(widget, AssetCurveEditorWidget):
                values[key] = widget.keys()
            elif isinstance(widget, DopesheetEditorWidget):
                values[key] = widget.events()
            elif isinstance(widget, AudioWaveformEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, SequenceEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, SequenceCurveEditorWidget):
                widget.apply_to(values)
            elif isinstance(widget, SequenceBindingsEditorWidget):
                values["bindings"] = widget.bindings()
            elif isinstance(widget, SequenceRenderExportWidget):
                values["render_settings"] = widget.render_settings()
            elif isinstance(widget, (AudioMixerEditorWidget, AudioAttenuationEditorWidget)):
                values.update(widget.settings())
            elif isinstance(widget, (DataSchemaEditorWidget, ComponentArchetypeEditorWidget, GameplayClassDefinitionEditorWidget, ProjectSettingsEditorWidget)):
                values.update(widget.settings())
            elif isinstance(widget, InventoryLoadoutEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, CombatDamageProfileEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, CombatHitVolumeEditorWidget):
                values["hit_volumes"] = widget.settings()["hit_volumes"]
            elif isinstance(widget, EmitterStackEditorWidget):
                values[key] = widget.emitters()
            elif isinstance(widget, CollisionGenerationEditorWidget):
                values[key] = widget.settings()
            elif isinstance(widget, BlendSpaceEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, MaterialPreviewEditorWidget):
                widget.merge_settings(values)
            elif isinstance(widget, MaterialInstancePreviewEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, MeshLodEditorWidget):
                values[key] = widget.lods()
            elif isinstance(widget, ProceduralIKEditorWidget):
                values[key] = widget.limbs()
            elif isinstance(widget, VehicleRigEditorWidget):
                values[key] = widget.wheels()
                widget.apply_linkage(values)
            elif isinstance(widget, InputMapEditorWidget):
                binding_values = widget.settings()
                actions = deepcopy(dict(values.get("actions") or {}))
                action_editor = next(
                    (editor for _editor_key, editor in self._specialized_widgets
                     if isinstance(editor, InputActionsEditorWidget)), None,
                )
                original_names = set(action_editor._actions) if action_editor is not None else set()
                renamed_actions: dict[str, str] = {}
                if action_editor is not None:
                    for row in range(action_editor.table.rowCount()):
                        name_item = action_editor.table.item(row, 0)
                        if name_item is not None:
                            renamed_actions[str(name_item.data(Qt.UserRole) or name_item.text())] = name_item.text()
                for name, descriptor in dict(binding_values.get("actions") or {}).items():
                    target_name = renamed_actions.get(name, name)
                    if name in original_names and target_name not in actions:
                        continue  # An action removed in the Actions editor must stay removed.
                    merged = dict(actions.get(target_name) or {})
                    merged.setdefault("value_type", descriptor.get("value_type", "button"))
                    merged["bindings"] = list(descriptor.get("bindings") or ())
                    actions[target_name] = merged
                values["actions"] = actions
            elif isinstance(widget, FxBudgetProfilerWidget):
                values["scalability"] = widget.scalability()
            elif isinstance(widget, BuildProfileEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, SkinWeightsEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, ClothSetupEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, FabricMaterialEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, PhysicsAssetEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, PhysicsConstraintAssetEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, CharacterLodEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, IKRigEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, IKRetargeterEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, GeometryOptimizationEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, (GroomEditorWidget, GroomBindingEditorWidget, HairMaterialEditorWidget)):
                values.update(widget.settings())
            elif isinstance(widget, PrefabHierarchyEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, MaterialInstanceEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, TextureInspectorEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, ShaderGeneratedCodeWidget):
                values.update(widget.settings())
            elif isinstance(widget, WorldAssetAuthoringWidget):
                values.update(widget.settings())
            elif isinstance(widget, UIDocumentEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, NavigationToolsEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, (TextureChannelEditorWidget, TextureMipEditorWidget, TexturePlatformEditorWidget,
                                     InputActionsEditorWidget, InputContextsEditorWidget,
                                     PhysicsPhysicalAnimationEditorWidget, PhysicsSolverProfilesEditorWidget)):
                values.update(widget.settings())
            elif isinstance(widget, (
                AnimationClipTimelineEditorWidget, AnimationClipCurvesEditorWidget, AnimationClipEventsEditorWidget,
                AnimationRootMotionEditorWidget, AnimationCompressionEditorWidget,
                SkeletonHierarchyEditorWidget, SkeletonSocketsEditorWidget, SkeletonRetargetPoseEditorWidget,
                SkinDeformerStackEditorWidget, SkinTransferEditorWidget, SkinExportEditorWidget,
            )):
                values.update(widget.settings())
            elif isinstance(widget, AnimationStateMachineEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, AnimationControllerTransitionsEditorWidget):
                widget.apply_to(values)
            elif isinstance(widget, (
                MaterialParameterEditorWidget, MeshGeometryEditorWidget, MeshInspectionEditorWidget, MeshMaterialSlotsEditorWidget,
                AnimationControllerParametersEditorWidget,
                EffectTimelineEditorWidget, EffectScalabilityEditorWidget,
            )):
                values.update(widget.settings())
            elif isinstance(widget, RigAssetStructuredEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, FacialPerformanceEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, CharacterSurfaceMaterialSetEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, FacialCalibrationEditorWidget):
                values.update(widget.settings())
            elif isinstance(widget, FacialCorrectivesEditorWidget):
                values.update(widget.settings())
        return values

    def _property_tree_values(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for index in range(self.properties.topLevelItemCount()):
            item = self.properties.topLevelItem(index)
            key = str(item.data(0, Qt.UserRole) or "")
            if not key:
                continue
            if item.data(0, Qt.UserRole + 1) == "string":
                values[key] = item.text(1)
                continue
            raw = item.text(1).strip()
            try:
                values[key] = json.loads(raw)
            except json.JSONDecodeError:
                values[key] = raw
        return values

    def _finish_pending_edit(self) -> None:
        """Prevent a discrete command from merging into an earlier, debounced edit."""
        if self._edit_capture_timer.isActive():
            self._edit_capture_timer.stop()
            self._capture_edit_snapshot()

    def _capture_edit_snapshot(self) -> None:
        if not self.asset_id or self._applying_snapshot:
            return
        values = self._collect_editor_values()
        self.session.record(values, "Edit Asset")
        self.session.write_recovery(values)
        self._update_session_actions()

    def _apply_editor_values(self, values: dict[str, Any]) -> None:
        self._applying_snapshot = True
        record = self.database.asset(self.asset_id)
        if record is not None and record.asset_type in {"tc.vehicle_rig", "tc.material"}:
            # Presets may add fields. Undo must also remove them.
            with QSignalBlocker(self.properties):
                self._populate_property_rows(record, values)
        else:
            self.properties.blockSignals(True)
            for index in range(self.properties.topLevelItemCount()):
                item = self.properties.topLevelItem(index)
                key = str(item.data(0, Qt.UserRole) or "")
                if key not in values:
                    continue
                value = values[key]
                rendered = json.dumps(value, separators=(",", ":")) if isinstance(value, (dict, list, bool)) or value is None else str(value)
                item.setText(1, rendered)
            self.properties.blockSignals(False)
        for key, widget in self._specialized_widgets:
            value = values.get(key)
            if isinstance(widget, AssetStructureViewerWidget):
                widget.load_structure(values, self._linked_skeleton_bones(values))
            elif isinstance(widget, AssetNodeGraphWidget):
                widget.load_graph(dict(value or {}))
            elif isinstance(widget, AssetCurveEditorWidget):
                widget.load_keys(list(value or ()))
            elif isinstance(widget, DopesheetEditorWidget):
                widget.load_events(list(value or ()))
            elif isinstance(widget, AudioWaveformEditorWidget) and record is not None:
                widget.load_audio(record.source_path, values)
            elif isinstance(widget, SequenceEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, InventoryLoadoutEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, (SequenceCurveEditorWidget, SequenceBindingsEditorWidget, SequenceRenderExportWidget)):
                widget.load_settings(values)
            elif isinstance(widget, WorldAssetAuthoringWidget):
                widget.load_settings(values)
            elif isinstance(widget, UIDocumentEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, NavigationToolsEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, (AudioMixerEditorWidget, AudioAttenuationEditorWidget)):
                widget.load_settings(values)
            elif isinstance(widget, (DataSchemaEditorWidget, ComponentArchetypeEditorWidget, GameplayClassDefinitionEditorWidget, ProjectSettingsEditorWidget)):
                widget.load_settings(values)
            elif isinstance(widget, EmitterStackEditorWidget):
                widget.load_emitters(list(value or ()))
            elif isinstance(widget, CollisionGenerationEditorWidget):
                widget.load_settings(dict(value or {}))
            elif isinstance(widget, MaterialPreviewEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, MeshLodEditorWidget):
                widget.load_lods(list(value or ()))
            elif isinstance(widget, ProceduralIKEditorWidget):
                widget.load_limbs(list(value or ()))
            elif isinstance(widget, VehicleRigEditorWidget):
                widget.load_linkage(values)
                widget.load_wheels(list(value or ()))
            elif isinstance(widget, InputMapEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, (InputActionsEditorWidget, InputContextsEditorWidget)):
                widget.load_settings(values)
            elif isinstance(widget, InputLiveDebugWidget):
                widget.load_settings(values)
            elif isinstance(widget, FxBudgetProfilerWidget):
                widget.load_effect(values)
            elif isinstance(widget, AIFxCreationEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, BuildProfileEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, SkinWeightsEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, ClothSetupEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, FabricMaterialEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, PhysicsAssetEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, PhysicsConstraintAssetEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, CharacterLodEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, IKRigEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, IKRetargeterEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, PrefabHierarchyEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, MaterialInstanceEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, (MaterialInstancePreviewEditorWidget, MaterialInstanceCostEditorWidget)):
                widget.load_instance_settings(values)
            elif isinstance(widget, MaterialCompileInspectorWidget):
                widget.load_settings(values)
            elif isinstance(widget, TextureInspectorEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, (TextureChannelEditorWidget, TextureMipEditorWidget, TexturePlatformEditorWidget)):
                widget.load_settings(values)
            elif isinstance(widget, ShaderGeneratedCodeWidget):
                widget.load_settings(values)
            elif isinstance(widget, (PhysicsPhysicalAnimationEditorWidget, PhysicsSolverProfilesEditorWidget)):
                widget.load_settings(values)
            elif isinstance(widget, (
                AnimationClipTimelineEditorWidget, AnimationClipCurvesEditorWidget, AnimationClipEventsEditorWidget,
                AnimationRootMotionEditorWidget, AnimationCompressionEditorWidget,
                SkeletonHierarchyEditorWidget, SkeletonSocketsEditorWidget, SkeletonRetargetPoseEditorWidget,
                SkinDeformerStackEditorWidget, SkinTransferEditorWidget, SkinExportEditorWidget,
            )):
                widget.load_settings(values)
            elif isinstance(widget, RigAssetStructuredEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, FacialPerformanceEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, CharacterSurfaceMaterialSetEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, FacialCalibrationEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, FacialCorrectivesEditorWidget):
                widget.load_settings(values)
            elif isinstance(widget, (AnimationStateMachineEditorWidget, AnimationControllerDebuggerWidget)):
                widget.load_settings(values)
            elif isinstance(widget, (
                MaterialParameterEditorWidget, MeshGeometryEditorWidget, MeshInspectionEditorWidget, MeshMaterialSlotsEditorWidget,
                AnimationControllerParametersEditorWidget, AnimationControllerTransitionsEditorWidget,
                EffectTimelineEditorWidget, EffectScalabilityEditorWidget,
            )):
                widget.load_settings(values)
        self._applying_snapshot = False
        self._specialized_dirty = self.session.dirty
        self._update_session_actions()

    def undo(self) -> bool:
        self._edit_capture_timer.stop()
        self._capture_edit_snapshot()
        values = self.session.undo()
        if values is None:
            return False
        self._apply_editor_values(values)
        self.session.write_recovery(values)
        self.diagnostics.setText("UNDO • Restored the previous editor state.")
        return True

    def redo(self) -> bool:
        self._edit_capture_timer.stop()
        values = self.session.redo()
        if values is None:
            return False
        self._apply_editor_values(values)
        self.session.write_recovery(values)
        self.diagnostics.setText("REDO • Reapplied the editor state.")
        return True

    def _update_session_actions(self) -> None:
        self.undo_button.setEnabled(self.session.can_undo)
        self.redo_button.setEnabled(self.session.can_redo)
        self.undo_button.setText(f"Undo {self.session.undo_label}" if self.session.can_undo else "Undo")
        self.redo_button.setText(f"Redo {self.session.redo_label}" if self.session.can_redo else "Redo")
        self.title_label.setText(f"{self._asset_display_name}{' *' if self.session.dirty else ''}")

    def _asset_metrics(self, record) -> dict[str, Any]:
        return {
            "size": int(record.size), "revision": int(record.revision),
            "dependencies": len(self.database.dependencies(record.asset_id)),
            "referencers": len(self.database.referencers(record.asset_id)),
        }

    @staticmethod
    def _page_guidance(type_id: str, page: str, metrics: dict[str, Any]) -> str:
        """Describe a page without a dedicated widget using only available actions."""
        label = page.casefold()
        if any(term in label for term in ("profiler", "meter", "monitor")):
            task = "This tab has no live readings. Use Tools → Profiler in Garden to inspect a game frame log."
        elif "debug" in label:
            task = "This tab has no live debugger. Validate the asset to check its saved data and required links."
        elif any(term in label for term in ("viewport", "preview", "timeline", "waveform")):
            task = "This tab has no interactive preview. Check the asset here before opening it in Garden."
        elif any(term in label for term in ("uses", "usage", "dependenc", "reference")):
            task = "View dependencies to see what this asset uses and which assets use it."
        elif any(term in label for term in ("build", "compile", "cook", "bake", "export", "package")):
            task = "Check the asset here before building. This page does not produce an output."
        else:
            task = "Validate the asset to check its data and required links. Review the results below the tabs."
        return (
            f"{task}\n\nOn opening  ·  Revision {metrics['revision']}  ·  {metrics['size'] / 1024:.1f} KiB"
            f"  ·  Uses {metrics['dependencies']}  ·  Used by {metrics['referencers']}"
        )

    @staticmethod
    def _page_task_guidance(type_id: str, family: str, page: str, index: int, count: int) -> str:
        """Explain the immediate task and completion signal for every editor page."""
        normalized = page.casefold()
        if normalized == "debugger" and type_id == "tc.animation_controller":
            task = "Choose a layer and change its preview values. Step through simulated transitions to check the active state."
        elif normalized == "debugger" and type_id == "tc.gameplay_class":
            task = "Start in Editor Simulation to step through nodes. Runtime Session requires a registered instance."
        elif any(word in normalized for word in ("viewport", "preview", "waveform", "drape")):
            task = "Inspect the result here. Select an item to expose its controls; use Preview for full contextual playback."
        elif any(word in normalized for word in ("validation", "validate", "diagnostic", "error", "report")):
            task = "Run Validate, follow each actionable message, and continue only when no blocking errors remain."
        elif any(word in normalized for word in ("compile", "build", "bake", "cook", "package", "export", "render")):
            task = "Choose the intended output and target, validate dependencies, then build. The status area names the produced artifact or blocker."
        elif any(word in normalized for word in ("usage", "uses", "reference", "dependency", "binding")):
            task = "Review what this asset uses and what uses it. Missing links block save or runtime output instead of failing silently."
        elif any(word in normalized for word in ("debug", "profiler", "meter", "cost", "scalability")):
            task = "Preview a representative case, inspect live cost or state, then tune the highlighted limits before shipping."
        elif any(word in normalized for word in ("import", "source", "provenance", "conversion", "derived")):
            task = "Confirm the source and ownership first. Reimport updates source-backed data; conversion creates editable TC assets."
        elif any(word in normalized for word in ("hierarchy", "structure", "components", "contents", "outliner")):
            task = "Select an item to edit it. Parent/child order controls inheritance, evaluation, or scene ownership."
        elif any(word in normalized for word in ("graph", "state machine", "solver", "modules", "stack", "dsp")):
            task = "Add and connect only the operations you need, then use the adjacent preview/debug page to verify evaluation."
        elif any(word in normalized for word in ("timeline", "curve", "events", "tracks", "sequence")):
            task = "Select a track or channel, edit timing and values, then play through the affected range to verify the result."
        elif any(word in normalized for word in ("platform", "lod", "compression", "streaming", "quality")):
            task = "Start from the shared default, add overrides only where needed, then preview the target tier and validate budgets."
        else:
            task = "Edit the controls on this page. Hover a field for meaning; validation reports incomplete or incompatible values."
        return f"STEP {index + 1} OF {count}  •  {task}"

    def _update_actions(self, record) -> None:
        self.save_button.setEnabled(self._mode in {"authored", "import"})
        compilable = record.asset_type in GRAPH_ASSET_TYPES | {"tc.effect_system", "tc.animation_clip", "tc.prefab", "tc.gameplay_class", "tc.procedural_graph"} | WORLD_ASSET_TYPES | RIG_ASSET_TYPES | SIMULATION_ASSET_TYPES | PHYSICS_PRODUCT_TYPES | GAMEPLAY_SYSTEM_TYPES | UI_2D_ASSET_TYPES | AUDIO_PRODUCTION_TYPES | MEDIA_PRODUCTION_TYPES
        self.compile_button.setEnabled(self._mode == "authored" and compilable)
        source = str(record.metadata.get("import_source") or "")
        self.reimport_button.setEnabled(bool(source and Path(source).is_file()))
        for button in (self.validate_button, self.references_button, self.locate_button, self.preview_button):
            button.setEnabled(True)
        self.save_button.setText("Save Asset")
        self.save_button.setToolTip("Save authored changes (Ctrl+S). Validation errors block unsafe saves.")
        self.compile_button.setText("Build Runtime")
        self.compile_button.setToolTip("Compile, bake, or cook this asset into runtime-ready data.")
        self.reimport_button.setText("Reimport Source")
        self.reimport_button.setToolTip("Read the linked source file again while preserving this asset's import settings.")
        self.validate_button.setText("Validate")
        self.validate_button.setToolTip("Check this asset and its required links. Messages explain how to fix blockers.")
        self.references_button.setText("Dependencies")
        self.references_button.setToolTip("Show assets this uses and assets that use it.")
        self.preview_button.setText("Open Preview")
        self.preview_button.setToolTip("Open the contextual preview using the saved asset data.")

    def has_unsaved_changes(self) -> bool:
        return bool(self._specialized_dirty or self.session.dirty or self._edit_capture_timer.isActive())

    def discard_changes(self) -> None:
        """Forget only the open draft after an explicit discard during navigation."""
        self._edit_capture_timer.stop()
        self.session.clear_recovery()
        self.session = AssetEditorSession(self.project_root)
        self._specialized_dirty = False

    def _require_current_asset(self):
        from tech_connector.game_engine.assets.asset_database_service import _file_hash

        record = self.database.asset(self.asset_id)
        if record is None or self._mode not in {"authored", "import"}:
            raise ValueError("This asset is missing or read-only. Check its registration and permissions.")
        if (self.session.asset_id != self.asset_id or self._opened_record != record
                or self.session.source_hash != record.content_hash):
            raise ValueError("The asset changed since opening. Compare your draft with the current version before saving.")
        if self._mode == "authored" and _file_hash(record.source_path) != record.content_hash:
            raise ValueError("The file changed on disk. Compare the saved file with your draft before saving.")
        if self._mode == "import":
            current = read_asset_metadata(record.source_path)
            if current != self._opened_sidecar or current.get("asset_id") != record.asset_id:
                raise ValueError("Import settings changed on disk. Review the current settings before saving.")
        return record

    def save(self, _checked: bool = False, *, compile_after: bool = True) -> bool:
        try:
            if self._edit_capture_timer.isActive():
                self._edit_capture_timer.stop()
                self._capture_edit_snapshot()
            return self._save_current_asset(self._require_current_asset(), compile_after)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            self.diagnostics.setText(f"Save blocked • {exc}")
            self.workflow_guide.set_state("BLOCKED", "#ff8d8d")
            self.statusMessage.emit(self.diagnostics.text())
            return False

    def _save_current_asset(self, record, compile_after: bool) -> bool:
        specialized_issues = []
        for _key, widget in self._specialized_widgets:
            validator = getattr(widget, "validation_issues", None)
            if callable(validator):
                specialized_issues.extend(str(value) for value in validator())
        if record is not None and record.asset_type == "tc.ui_document":
            specialized_issues.extend(
                item.message for item in validate_ui_document(self._collect_editor_values())
                if item.severity == "error" and item.message not in specialized_issues
            )
        if record is not None and record.asset_type in {"tc.animation_clip", "tc.animation_controller", "tc.skeleton", "tc.skin_binding"}:
            candidate = self._collect_editor_values()
            cross_validator = {
                "tc.animation_clip": validate_animation_clip,
                "tc.animation_controller": validate_animation_controller,
                "tc.skeleton": validate_skeleton_properties,
                "tc.skin_binding": validate_skin_binding_properties,
            }[record.asset_type]
            specialized_issues.extend(
                item.message for item in cross_validator(candidate)
                if item.severity == "error" and item.message not in specialized_issues
            )
        if record is not None and record.asset_type in SOURCE_ASSET_TYPES:
            specialized_issues.extend(
                item.message for item in SourceAssetService(self.project_root, self.database).validate(record.asset_id)
                if item.severity == "error" and item.message not in specialized_issues
            )
        if record is not None and record.asset_type in CANONICAL_GEOMETRY_TYPES:
            candidate = self._collect_editor_values()
            specialized_issues.extend(
                item.message for item in validate_canonical_geometry(record.asset_type, candidate, self.database)
                if item.severity == "error" and item.message not in specialized_issues
            )
        if record is not None and record.asset_type in RIG_ASSET_TYPES:
            candidate = self._collect_editor_values()
            specialized_issues.extend(
                item.message for item in validate_rig_asset(record.asset_type, candidate, self.database)
                if item.severity == "error" and item.message not in specialized_issues
            )
        if specialized_issues:
            self.diagnostics.setText("\n".join(f"[ERROR] {message}" for message in specialized_issues))
            self.statusMessage.emit("Save blocked • Fix the asset editor validation errors first.")
            return False
        values = self._collect_editor_values()
        cross_issues = []
        if record.asset_type == "tc.vehicle_rig":
            from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import normalize_vehicle_rig

            values = normalize_vehicle_rig(values)
        elif record.asset_type == "tc.animation_clip":
            cross_issues = [item.message for item in validate_animation_clip(values) if item.severity == "error"]
        elif record.asset_type == "tc.animation_controller":
            cross_issues = [item.message for item in validate_animation_controller(values) if item.severity == "error"]
        elif record.asset_type == "tc.skeleton":
            cross_issues = [item.message for item in validate_skeleton_properties(values) if item.severity == "error"]
        elif record.asset_type == "tc.skin_binding":
            cross_issues = [item.message for item in validate_skin_binding_properties(values) if item.severity == "error"]
        elif record.asset_type in SOURCE_ASSET_TYPES:
            cross_issues = [
                item.message for item in SourceAssetService(self.project_root, self.database).validate(record.asset_id)
                if item.severity == "error"
            ]
        elif record.asset_type in CANONICAL_GEOMETRY_TYPES:
            cross_issues = [item.message for item in validate_canonical_geometry(record.asset_type, values, self.database) if item.severity == "error"]
        elif record.asset_type in RIG_ASSET_TYPES:
            cross_issues = [item.message for item in validate_rig_asset(record.asset_type, values, self.database) if item.severity == "error"]
        if cross_issues:
            self.diagnostics.setText("\n".join(f"[ERROR] {message}" for message in cross_issues))
            self.statusMessage.emit("Save blocked • Fix the cross-page asset validation errors first.")
            return False
        updated = None
        dependencies = None
        if self._mode == "authored" and record.asset_type == "tc.ui_document":
            try:
                UIDocumentAssetService(self.project_root, self.database).update(record.asset_id, values, replace=True)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            updated = self.database.asset(record.asset_id)
        elif self._mode == "authored" and record.asset_type == "tc.gameplay_class":
            try:
                GameplayClassService(self.project_root, self.database).update(record.asset_id, values, replace=True)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            updated = self.database.asset(record.asset_id)
        elif self._mode == "authored" and record.asset_type in {"tc.animation_clip", "tc.blend_space", "tc.animation_mask", "tc.animation_controller"}:
            AnimationAssetService(self.project_root, self.database).update(record.asset_id, values, replace=True)
            updated = self.database.asset(record.asset_id)
        elif self._mode == "authored" and record.asset_type in SOURCE_ASSET_TYPES:
            SourceAssetService(self.project_root, self.database).update(record.asset_id, values, replace=True)
            updated = self.database.asset(record.asset_id)
        elif self._mode == "authored" and record.asset_type in CANONICAL_GEOMETRY_TYPES:
            CanonicalGeometryService(self.project_root, self.database).update(record.asset_id, values, replace=True)
            updated = self.database.asset(record.asset_id)
        elif self._mode == "authored" and record.asset_type in RIG_ASSET_TYPES:
            RigAssetService(self.project_root, self.database).update(record.asset_id, values, replace=True)
            updated = self.database.asset(record.asset_id)
        elif self._mode == "authored":
            if record.asset_type == "tc.project_settings":
                from tech_connector.game_engine.assets.gameplay_foundation_service import GameplayFoundationService

                settings = GameplayFoundationService(self.project_root, self.database)
                dependencies = settings._settings_dependencies(values, record.asset_id)
            self.database.write_properties(record, values)
            metadata = record.metadata
        else:
            sidecar = read_asset_metadata(record.source_path)
            write_asset_metadata(
                record.source_path, asset_id=record.asset_id, type_id=record.asset_type,
                importer=str(sidecar.get("importer") or ""), importer_settings=values,
                previous_paths=list(sidecar.get("previous_paths") or ()),
            )
            self._opened_sidecar = read_asset_metadata(record.source_path)
            metadata = {**record.metadata, "importer_settings": values}
        if updated is None:
            updated = self.database.register_asset(
                record.source_path, record.asset_type, asset_id=record.asset_id,
                metadata=metadata, dependencies=(
                    self.database.dependency_edges(record.asset_id) if dependencies is None else dependencies
                ),
            )
        if updated.asset_type == "tc.prefab":
            PrefabService(self.project_root, self.database).rebuild_dependencies(updated.asset_id)
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type in {"tc.material", "tc.material_instance"}:
            MaterialService(self.project_root, self.database).rebuild_dependencies(updated.asset_id)
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type == "tc.shader_graph":
            include_ids = [
                str(value) for value in values.get("include_asset_ids") or ()
                if self.database.asset(str(value)) is not None
            ]
            function_ids = [
                str(dict(node.get("parameters") or {}).get("function_asset_id") or "")
                for node in dict(values.get("graph") or {}).get("nodes") or () if isinstance(node, dict)
                and str(node.get("opcode") or "") == "material_function"
            ]
            dependencies = [(value, "shader_include") for value in include_ids]
            dependencies.extend(
                (value, "shader_function") for value in function_ids
                if value and value != updated.asset_id and self.database.asset(value) is not None
            )
            self.database.set_dependencies(updated.asset_id, sorted(set(dependencies)))
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type == "tc.skin_binding":
            dependency_rows = []
            for key, kind in (("mesh_id", "skeletal_mesh"), ("skeleton_id", "skeleton")):
                value = str(values.get(key) or "")
                if value and self.database.asset(value) is not None:
                    dependency_rows.append((value, kind))
            transfer_source = str(dict(values.get("transfer") or {}).get("source_skin_binding_id") or "")
            if transfer_source and self.database.asset(transfer_source) is not None and transfer_source != updated.asset_id:
                dependency_rows.append((transfer_source, "skin_transfer_source"))
            self.database.set_dependencies(updated.asset_id, dependency_rows)
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type in WORLD_ASSET_TYPES:
            WorldAssetService(self.project_root, self.database).update(updated.asset_id, values, replace=True)
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type in PHYSICS_PRODUCT_TYPES:
            PhysicsProductService(self.project_root, self.database).update(updated.asset_id, values)
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type in GAMEPLAY_SYSTEM_TYPES:
            GameplaySystemAssetService(self.project_root, self.database).update(updated.asset_id, values)
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type in UI_2D_ASSET_TYPES:
            UI2DAssetService(self.project_root, self.database).update(updated.asset_id, values)
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type in AUDIO_PRODUCTION_TYPES:
            AudioProductionAssetService(self.project_root, self.database).update(updated.asset_id, values)
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type in MEDIA_PRODUCTION_TYPES:
            MediaProductionAssetService(self.project_root, self.database).update(updated.asset_id, values)
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type == "tc.procedural_graph":
            ProceduralGraphAssetService(self.project_root, self.database).update(updated.asset_id, values, replace=True)
            updated = self.database.asset(updated.asset_id) or updated
        if updated.asset_type in {"tc.material", "tc.material_instance"}:
            self.statusMessage.emit(f"Saved {updated.source_path.name}.")
        else:
            self.statusMessage.emit(f"Saved {updated.source_path.name}; {self.registry.require(updated.asset_type).hot_reload_class.replace('_', ' ')} update ready.")
        self._opened_record = updated
        self.session.source_hash = updated.content_hash
        self.session.mark_saved(values)
        self._specialized_dirty = False
        self._update_session_actions()
        self.validate(silent=True)
        if compile_after and updated.asset_type in GRAPH_ASSET_TYPES | {"tc.effect_system", "tc.animation_clip", "tc.prefab", "tc.gameplay_class", "tc.procedural_graph"} | WORLD_ASSET_TYPES | RIG_ASSET_TYPES | SIMULATION_ASSET_TYPES | PHYSICS_PRODUCT_TYPES | GAMEPLAY_SYSTEM_TYPES | UI_2D_ASSET_TYPES | AUDIO_PRODUCTION_TYPES | MEDIA_PRODUCTION_TYPES:
            self.compile_failed = not self.compile(auto_save=False, silent=True)
        self.assetSaved.emit(str(updated.source_path), updated.asset_type, updated.asset_id)
        if compile_after and self.compile_failed:
            self.statusMessage.emit(f"Saved {updated.source_path.name}. Compilation failed. Check Asset Editor diagnostics.")
            return False
        return True

    def compile(
        self, _checked: bool = False, *, auto_save: bool = True, silent: bool = False,
    ) -> bool:
        result = self._compile_current_asset(_checked, auto_save=auto_save, silent=silent)
        self.compile_failed = not result
        return result

    def _compile_current_asset(
        self, _checked: bool = False, *, auto_save: bool = True, silent: bool = False,
    ) -> bool:
        if not self.asset_id:
            return False
        if auto_save and self.has_unsaved_changes() and not self.save(compile_after=False):
            return False
        record = self.database.asset(self.asset_id)
        if record is not None and record.asset_type in RIG_ASSET_TYPES:
            try:
                artifact = RigAssetService(self.project_root, self.database).cook(record.asset_id)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            self.diagnostics.setText(f"BUILT • Rig runtime • {artifact.path.name}")
            self.workflow_guide.set_state("RUNTIME READY", "#79d7a5")
            self.statusMessage.emit(f"Built {record.source_path.name}: rig runtime data is ready.")
            return True
        if record is not None and record.asset_type in {"tc.material", "tc.material_instance"}:
            try:
                if record.asset_type == "tc.material":
                    graph_receipt = self.compiler.compile_asset(self.asset_id)
                    if not graph_receipt.succeeded:
                        raise ValueError("; ".join(item.message for item in graph_receipt.diagnostics if item.severity == "error"))
                artifact = MaterialService(self.project_root, self.database).compile(self.asset_id)
                payload = json.loads(artifact.path.read_bytes())
            except Exception as exc:
                self._show_error(str(exc))
                return False
            if payload.get("source_scope") == "portable_ir_only":
                detail = payload.get("shader_diagnostic") or "Garden cannot render this graph."
                self.workflow_guide.set_state("GRAPH ONLY", "#f3cf62")
                self.diagnostics.setText(f"GRAPH ONLY • {detail}")
                self.statusMessage.emit(f"Saved {record.source_path.name} as an editable graph only. {detail}")
                return True
            self.diagnostics.setText(f"COMPILED • Material parameters • {artifact.path.name}")
            self.statusMessage.emit(f"Compiled {record.source_path.name}. Inspect linked actors in Lit view or Play in Editor.")
            return True
        if record is not None and record.asset_type == "tc.prefab":
            try:
                artifact = PrefabService(self.project_root, self.database).cook(self.asset_id)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            self.diagnostics.setText(f"COMPILED • Resolved Prefab runtime • {artifact.path.name}")
            self.statusMessage.emit(f"Compiled {record.source_path.name}: Prefab runtime is ready.")
            return True
        if record is not None and record.asset_type == "tc.gameplay_class":
            try:
                artifact = GameplayClassService(self.project_root, self.database).compile(self.asset_id)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            self.diagnostics.setText(f"COMPILED • Gameplay Class runtime • {artifact.path.name}")
            self.statusMessage.emit(f"Compiled {record.source_path.name}: inherited class and event graph are runtime ready.")
            return True
        if record is not None and record.asset_type in WORLD_ASSET_TYPES:
            try:
                artifact = WorldAssetService(self.project_root, self.database).compile(self.asset_id)
                built = None
                if record.asset_type in {"tc.terrain", "tc.navigation_mesh", "tc.lighting_scenario", "tc.hlod_layer", "tc.world_partition"}:
                    built = WorldBuildService(self.project_root, self.database).build(self.asset_id)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            backend = f" • {built.build_kind}: {built.statistics}" if built is not None else ""
            self.diagnostics.setText(f"BUILT • {self.registry.require(record.asset_type).display_name} runtime • {artifact.path.name}{backend}")
            self.statusMessage.emit(f"Built {record.source_path.name}: validated world-production data is runtime ready.")
            return True
        if record is not None and record.asset_type in PHYSICS_PRODUCT_TYPES:
            try:
                artifact = PhysicsProductService(self.project_root, self.database).cook(self.asset_id)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            self.diagnostics.setText(f"BUILT • Physics product runtime • {artifact.path.name}")
            self.statusMessage.emit(f"Built {record.source_path.name}: reusable physics data is runtime ready.")
            return True
        if record is not None and record.asset_type in GAMEPLAY_SYSTEM_TYPES:
            try:
                artifact = GameplaySystemAssetService(self.project_root, self.database).cook(self.asset_id)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            self.diagnostics.setText(f"BUILT • Gameplay runtime • {artifact.path.name}")
            self.statusMessage.emit(f"Built {record.source_path.name}: validated gameplay data is runtime ready.")
            return True
        if record is not None and record.asset_type in UI_2D_ASSET_TYPES:
            try:
                artifact = UI2DAssetService(self.project_root, self.database).cook(self.asset_id)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            self.diagnostics.setText(f"BUILT • UI/2D runtime • {artifact.path.name}")
            self.statusMessage.emit(f"Built {record.source_path.name}: validated UI/2D data is runtime ready.")
            return True
        if record is not None and record.asset_type in AUDIO_PRODUCTION_TYPES:
            try:
                artifact = AudioProductionAssetService(self.project_root, self.database).cook(self.asset_id)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            self.diagnostics.setText(f"BUILT • Audio production runtime • {artifact.path.name}")
            self.statusMessage.emit(f"Built {record.source_path.name}: audio production data is packaged for runtime qualification.")
            return True
        if record is not None and record.asset_type in MEDIA_PRODUCTION_TYPES:
            try:
                artifact = MediaProductionAssetService(self.project_root, self.database).cook(self.asset_id)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            self.diagnostics.setText(f"BUILT • Media production runtime • {artifact.path.name}")
            self.statusMessage.emit(f"Built {record.source_path.name}: media data is packaged for backend qualification.")
            return True
        if record is not None and record.asset_type == "tc.procedural_graph":
            try:
                artifact = ProceduralGraphAssetService(self.project_root, self.database).cook(self.asset_id)
            except Exception as exc:
                self._show_error(str(exc))
                return False
            self.diagnostics.setText(f"COOKED • Procedural geometry runtime • {artifact.path.name}")
            self.statusMessage.emit(f"Cooked {record.source_path.name}: procedural geometry is runtime ready.")
            return True
        try:
            receipt = self.compiler.compile_asset(self.asset_id)
        except Exception as exc:
            self._show_error(str(exc))
            return False
        diagnostics = [
            f"[{item.severity.upper()}] {item.message}{f' • {item.subject}' if item.subject else ''}"
            for item in receipt.diagnostics
        ]
        if receipt.succeeded:
            diagnostics.append(
                f"COMPILED • {receipt.operation_count} operation(s) • {receipt.artifact.path.name}"
            )
            self.statusMessage.emit(
                f"Compiled {Path(self.path_label.text()).name}: {receipt.operation_count} runtime operation(s)."
            )
        self.diagnostics.setText("\n".join(diagnostics) or "Compiled without diagnostics.")
        if not silent and not receipt.succeeded:
            QMessageBox.warning(self, "Asset Compile Failed", self.diagnostics.text())
        return receipt.succeeded

    def export_corrective_transfer_package(self) -> bool:
        """Save one audited corrective package containing every supported host mapping."""
        record = self.database.asset(self.asset_id) if self.asset_id else None
        if record is None or record.asset_type != "tc.blend_shape_rig":
            return False
        if self._specialized_dirty and not self.save(compile_after=False):
            return False
        output_dir = self.project_root / "Build" / "RigTransfers"
        output_dir.mkdir(parents=True, exist_ok=True)
        default_path = output_dir / f"{record.source_path.name.split('.', 1)[0]}_correctives.tccorrectives.json"
        output_path, _selected_filter = QFileDialog.getSaveFileName(
            self, "Export Corrective Blend Shapes", str(default_path),
            "TC Corrective Transfer (*.tccorrectives.json);;JSON (*.json)",
        )
        if not output_path:
            return False
        try:
            package = RigAssetService(self.project_root, self.database).build_corrective_transfer_package(
                record.asset_id,
                destinations=("maya", "blender", "houdini", "unreal", "unity", "usd", "fbx", "gltf"),
            )
            destination = Path(output_path).expanduser().resolve()
            temporary = destination.with_name(f".{destination.name}.tmp")
            temporary.write_text(json.dumps(package, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            temporary.replace(destination)
        except Exception as exc:
            self._show_error(str(exc))
            return False
        self.diagnostics.setText(
            f"EXPORTED • {package['target_count']} corrective target(s) • "
            f"{len(package['destinations'])} destination mappings • {destination.name}"
        )
        self.statusMessage.emit(f"Corrective transfer package ready: {destination.name}")
        return True

    def reimport(self) -> bool:
        if self.has_unsaved_changes():
            self.statusMessage.emit("Save or undo your edits before reimporting this asset.")
            return False
        try:
            receipt = self.operations.reimport_asset(self.asset_id)
        except Exception as exc:
            self._show_error(str(exc))
            return False
        self.statusMessage.emit(receipt.message)
        return self.open_asset(receipt.asset_id)

    def validate(self, *, silent: bool = False) -> bool:
        if not self.asset_id:
            return False
        report = self.operations.validate_asset(self.asset_id)
        specialized_issues = []
        record = self.database.asset(self.asset_id)
        if record is not None and record.asset_type == "tc.gameplay_class":
            specialized_issues.extend(
                item.message for item in GameplayClassService(self.project_root, self.database).validate(self.asset_id)
                if item.severity == "error"
            )
        if record is not None and record.asset_type in SIMULATION_ASSET_TYPES:
            specialized_issues.extend(
                item.message for item in SimulationAssetService(self.project_root, self.database).validate(self.asset_id)
                if item.severity == "error"
            )
        if record is not None and record.asset_type in PHYSICS_PRODUCT_TYPES:
            specialized_issues.extend(
                item.message for item in PhysicsProductService(self.project_root, self.database).validate(self.asset_id)
                if item.severity == "error"
            )
        if record is not None and record.asset_type in GAMEPLAY_SYSTEM_TYPES:
            specialized_issues.extend(
                item.message for item in GameplaySystemAssetService(self.project_root, self.database).validate(self.asset_id)
                if item.severity == "error"
            )
        if record is not None and record.asset_type in UI_2D_ASSET_TYPES:
            specialized_issues.extend(
                item.message for item in UI2DAssetService(self.project_root, self.database).validate(self.asset_id)
                if item.severity == "error"
            )
        if record is not None and record.asset_type in AUDIO_PRODUCTION_TYPES:
            specialized_issues.extend(
                item.message for item in AudioProductionAssetService(self.project_root, self.database).validate(self.asset_id)
                if item.severity == "error"
            )
        if record is not None and record.asset_type in MEDIA_PRODUCTION_TYPES:
            specialized_issues.extend(
                item.message for item in MediaProductionAssetService(self.project_root, self.database).validate(self.asset_id)
                if item.severity == "error"
            )
        if record is not None and record.asset_type in RIG_ASSET_TYPES:
            specialized_issues.extend(
                item.message for item in RigAssetService(self.project_root, self.database).validate(self.asset_id)
                if item.severity == "error"
            )
        for _key, widget in self._specialized_widgets:
            validator = getattr(widget, "validation_issues", None)
            if callable(validator):
                specialized_issues.extend(str(value) for value in validator())
        if report.issues or specialized_issues:
            lines = [f"[{item.severity.upper()}] {item.message}" for item in report.issues]
            lines.extend(f"[ERROR] {message}" for message in specialized_issues)
            text = "\n".join(lines)
        else:
            text = "Ready • identity, source, dependencies, and import provenance are valid."
        self.diagnostics.setText(text)
        if report.valid and not specialized_issues:
            self.workflow_guide.set_state("VALID", "#79d7a5")
        else:
            self.workflow_guide.set_state("NEEDS ATTENTION", "#ff8d8d")
        if not silent:
            QMessageBox.information(self, "Asset Validation", text)
        return report.valid and not specialized_issues

    def show_references(self) -> None:
        report = self.operations.reference_report(self.asset_id)
        lines = [f"Uses ({len(report['dependencies'])})"]
        lines.extend(f"  • {Path(item['path']).name}" for item in report["dependencies"])
        lines.append(f"\nUsed by ({len(report['referencers'])})")
        lines.extend(f"  • {Path(item['path']).name}" for item in report["referencers"])
        QMessageBox.information(self, "Asset References", "\n".join(lines))

    def preview(self) -> None:
        record = self.database.asset(self.asset_id)
        if record is not None and record.asset_type == "tc.ui_document":
            self.pages.setCurrentIndex(0)
            return
        if record is not None:
            self.previewRequested.emit(str(record.source_path), record.asset_type, record.asset_id)

    def update_live_fx_profile(self, profile: dict[str, Any]) -> None:
        """Forward throttled Garden measurements to the open Effect profiler."""
        record = self.database.asset(self.asset_id) if self.asset_id else None
        if record is None or record.asset_type != "tc.effect_system":
            return
        for _key, widget in self._specialized_widgets:
            if isinstance(widget, FxBudgetProfilerWidget):
                widget.load_runtime_profile(profile)

    def _show_empty_state(self) -> None:
        self.title_label.setText("Asset Editor")
        self.path_label.setText("Open an asset from Assets to begin.")
        self.properties.clear()
        self.pages.clear()
        page = QLabel("No asset selected\n\nDouble-click an asset in Assets. The correct specialized editor will open here.")
        page.setAlignment(Qt.AlignCenter)
        page.setWordWrap(True)
        page.setStyleSheet("color:#8197a8;")
        self.pages.addTab(page, "Welcome")
        self.workflow_guide.clear()
        self.diagnostics.setText("Waiting for an asset.")
        for button in (
            self.save_button, self.undo_button, self.redo_button, self.compile_button,
            self.reimport_button, self.validate_button, self.references_button,
            self.locate_button, self.preview_button,
        ):
            button.setEnabled(False)

    def _show_error(self, message: str) -> None:
        self.diagnostics.setText(f"ERROR • {message}")
        self.workflow_guide.set_state("BLOCKED", "#ff8d8d")
        QMessageBox.warning(self, "Asset Editor", str(message))


def editor_pages_for_asset(type_id: str) -> tuple[str, ...]:
    return EDITOR_PAGES.get(str(type_id).casefold(), ("Overview", "Properties", "Dependencies"))
