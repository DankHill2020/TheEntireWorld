"""Shared DCC prototype/debug intent helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any
from tech_connector.models.constants import TOOLS_ROOT


@dataclass(frozen=True)
class DccOperation:
    key: str
    label: str
    function: str
    required: tuple[str, ...] = ()
    optional: dict[str, Any] = field(default_factory=dict)
    mutates_project: bool = False
    description: str = ""
    execution_mode: str = "host_native"


MAYA_OPERATIONS: dict[str, DccOperation] = {
    "pipeline.create_rigged_proxy": DccOperation(
        key="pipeline.create_rigged_proxy",
        label="Maya Create Rigged Transfer Proxy",
        function="maya_tools.Rigging.validation_proxy.create_rigged_proxy",
        optional={
            "name_prefix": "AIStudio_Proxy",
            "start_frame": 1,
            "end_frame": 24,
            "travel_distance": 100.0,
        },
        mutates_project=True,
        description="Create a disposable skinned and animated proxy for validating skeletal FBX transfer pipelines.",
    ),
    "pipeline.inspect_rigged_proxy": DccOperation(
        key="pipeline.inspect_rigged_proxy",
        label="Maya Inspect Rigged Transfer Proxy",
        function="maya_tools.Rigging.validation_proxy.inspect_rigged_proxy",
        optional={"name_prefix": "AIStudio_Proxy", "start_frame": 1, "end_frame": 24},
        description="Read back joint hierarchy, skin normalization, animation range, and material assignment.",
    ),
    "navigation.frame_selection": DccOperation(
        key="navigation.frame_selection",
        label="Maya Frame Selection",
        function="ai_studio.maya.generated.navigation_frame_selection",
        optional={"objects": []},
        description="Frame the current selection or named objects in the Maya viewport.",
    ),
    "navigation.open_panel": DccOperation(
        key="navigation.open_panel",
        label="Maya Open Panel",
        function="ai_studio.maya.generated.navigation_open_panel",
        required=("panel",),
        description="Open a common Maya editor panel such as Outliner, Node Editor, Graph Editor, Hypershade, or Script Editor.",
    ),
    "scene.select": DccOperation(
        key="scene.select",
        label="Maya Select Objects",
        function="ai_studio.maya.generated.scene_select",
        required=("objects",),
        optional={"replace": True},
        mutates_project=True,
        description="Select one or more Maya nodes by name.",
    ),
    "scene.move": DccOperation(
        key="scene.move",
        label="Maya Move Object",
        function="ai_studio.maya.generated.scene_move",
        required=("objects", "translation"),
        optional={"relative": True},
        mutates_project=True,
        description="Move one or more Maya nodes by a small translation vector.",
    ),
    "scene.ls": DccOperation(
        key="scene.ls",
        label="Maya List Nodes",
        function="ai_studio.maya.generated.scene_ls",
        optional={"selection": False, "type": "", "long": False, "flatten": False, "limit": 50, "first_only": False},
        mutates_project=False,
        description="List Maya nodes using cmds.ls flags such as selection=True or type='joint'.",
    ),
    "scene.list_joints": DccOperation(
        key="scene.list_joints",
        label="Maya List Joints",
        function="ai_studio.maya.generated.scene_list_joints",
        optional={"limit": 20, "first_only": False},
        mutates_project=False,
        description="List Maya joint/bone names from the current scene.",
    ),
    "scene.create_locator": DccOperation(
        key="scene.create_locator",
        label="Maya Create Locator",
        function="ai_studio.maya.generated.scene_create_locator",
        optional={"name": "locator", "select": True},
        mutates_project=True,
        description="Create a Maya locator and optionally select it.",
    ),
    "scene.create_control": DccOperation(
        key="scene.create_control",
        label="Maya Create Control",
        function="ai_studio.maya.generated.scene_create_control",
        optional={"name": "control_ctrl", "shape": "circle", "position": None, "select": True, "if_missing": False},
        mutates_project=True,
        description="Create a simple Maya NURBS control curve and optionally position/select it.",
    ),
    "maya.adjust_facial_control_rig": DccOperation(
        key="maya.adjust_facial_control_rig",
        label="Maya Adjust Facial Control Rig",
        function="ai_studio.maya.generated.maya_adjust_facial_control_rig",
        optional={"controls": {}, "expression": "", "frame_range": [], "export_path": ""},
        mutates_project=True,
        description="Set/key facial control values for a MetaHuman-style Maya facial rig and optionally export animation.",
    ),
    "maya.scan_facial_rig": DccOperation(
        key="maya.scan_facial_rig",
        label="Maya Scan Facial Rig",
        function="ai_studio.maya.generated.maya_scan_facial_rig",
        optional={"control_patterns": ["*_ctrl", "*CTRL*", "*face*", "*jaw*", "*brow*", "*eye*", "*mouth*"], "include_selection": True},
        mutates_project=False,
        description="Read back Maya facial-control candidates, current selection, and playback range before facial animation edits.",
    ),
    "node.connect_attr": DccOperation(
        key="node.connect_attr",
        label="Maya Connect Attributes",
        function="ai_studio.maya.generated.node_connect_attr",
        required=("source_attr", "destination_attr"),
        optional={"force": True},
        mutates_project=True,
        description="Connect one Maya attribute plug to another, such as ctrl.tx to joint.rx.",
    ),
    "node.disconnect_attr": DccOperation(
        key="node.disconnect_attr",
        label="Maya Disconnect Attributes",
        function="ai_studio.maya.generated.node_disconnect_attr",
        required=("source_attr", "destination_attr"),
        mutates_project=True,
        description="Disconnect one Maya attribute plug from another.",
    ),
    "constraints.create": DccOperation(
        key="constraints.create",
        label="Maya Create Constraint",
        function="ai_studio.maya.generated.constraints_create",
        required=("constraint_type", "targets", "driven"),
        optional={"maintain_offset": True},
        mutates_project=True,
        description="Create a parent/orient/point/scale/aim constraint between named Maya objects.",
    ),
    "material.create": DccOperation(
        key="material.create",
        label="Maya Create Material",
        function="ai_studio.maya.generated.material_create",
        required=("material_name",),
        optional={"shader_type": "lambert", "color": None},
        mutates_project=True,
        description="Create a Maya material/shader and shading group.",
    ),
    "material.assign": DccOperation(
        key="material.assign",
        label="Maya Assign Material",
        function="ai_studio.maya.generated.material_assign",
        required=("material_name",),
        optional={"objects": []},
        mutates_project=True,
        description="Assign a material to the current selection or named objects.",
    ),
    "material.set_color": DccOperation(
        key="material.set_color",
        label="Maya Set Material Color",
        function="ai_studio.maya.generated.material_set_color",
        required=("material_name", "color"),
        mutates_project=True,
        description="Set a material color from a color name, RGB triplet, or hex value.",
    ),
    "skin.bind": DccOperation(
        key="skin.bind",
        label="Maya Bind Skin",
        function="ai_studio.maya.generated.skin_bind",
        required=("mesh", "influences"),
        optional={"to_selected": False, "maximum_influences": 4, "dropoff_rate": 4.0},
        mutates_project=True,
        description="Bind a mesh to one or more joint influences with skinCluster.",
    ),
    "skin.add_influence": DccOperation(
        key="skin.add_influence",
        label="Maya Add Skin Influence",
        function="ai_studio.maya.generated.skin_add_influence",
        required=("mesh", "influence"),
        optional={"weight": 0.0},
        mutates_project=True,
        description="Add an influence joint to an existing skinCluster.",
    ),
    "skin.remove_influence": DccOperation(
        key="skin.remove_influence",
        label="Maya Remove Skin Influence",
        function="ai_studio.maya.generated.skin_remove_influence",
        required=("mesh", "influence"),
        mutates_project=True,
        description="Remove an influence joint from an existing skinCluster.",
    ),
    "skin.set_weights": DccOperation(
        key="skin.set_weights",
        label="Maya Set Skin Weights",
        function="ai_studio.maya.generated.skin_set_weights",
        required=("mesh", "influence", "weight"),
        optional={"components": []},
        mutates_project=True,
        description="Set skin weights for selected or named components with skinPercent.",
    ),
    "api.call": DccOperation(
        key="api.call",
        label="Maya API Call",
        function="ai_studio.maya.generated.api_call",
        required=("function",),
        optional={"args": [], "kwargs": {}},
        mutates_project=True,
        description="Call a Maya Python API function, including OpenMaya class methods, with explicit JSON-friendly args/kwargs through the Maya bridge. Use script.run when host objects must be shared across steps.",
    ),
    "script.run": DccOperation(
        key="script.run",
        label="Maya Run Script",
        function="ai_studio.maya.generated.script_run",
        required=("code",),
        mutates_project=True,
        description="Run one complete Maya Python script through the authenticated bridge; OpenMaya objects stay inside Maya for that call.",
    ),
    "tool.call": DccOperation(
        key="tool.call",
        label="Maya Tool Call",
        function="ai_studio.maya.generated.tool_call",
        required=("function",),
        optional={"args": [], "kwargs": {}},
        mutates_project=True,
        description="Call a maya_tools package function with explicit args/kwargs.",
    ),
    "rigging.create_rig": DccOperation(
        key="rigging.create_rig",
        label="Maya Create Rig",
        function="maya_tools.Rigging.create_rig.create_rig",
        required=("character_name",),
        optional={"mesh_path": "", "skeleton_path": "", "skeleton_type": "Humanoid"},
        mutates_project=True,
        description="Build a control rig for a character model in Maya.",
    ),
    "rigging.load_biped_template": DccOperation(
        key="rigging.load_biped_template",
        label="Maya Load Biped Rig Template",
        function="maya_tools.Rigging.rig_template.load_biped_rig_template",
        optional={
            "template_path": str((TOOLS_ROOT / "ArtSource" / "Rigs" / "rig_template.ma").resolve()),
            "namespace": "",
            "reference": False,
            "merge_namespaces_on_clash": False,
        },
        mutates_project=True,
        description="Import or reference the studio biped rig template containing RFL joints, then report root and RFL joints.",
    ),
    "rigging.auto_skinner": DccOperation(
        key="rigging.auto_skinner",
        label="Maya Auto Skinner",
        function="maya_tools.Rigging.auto_skinner.auto_skin",
        required=("mesh_name",),
        optional={"influence_joints": [], "falloff": 4.0},
        mutates_project=True,
        description="Calculate skin weights for a mesh in Maya.",
    ),
    "animation.inspect_range": DccOperation(
        key="animation.inspect_range",
        label="Maya Inspect Animation Range",
        function="maya_tools.Animation.bridge_timeline.inspect_animation_range",
        description="Report the first and last actual animation keys in the Maya scene.",
    ),
    "io.import_fbx": DccOperation(
        key="io.import_fbx",
        label="Maya Import FBX",
        function="maya_tools.Animation.bridge_import.import_fbx",
        required=("filepath",),
        optional={"namespace": ""},
        mutates_project=True,
        description="Import an FBX asset into the current Maya scene and report created nodes.",
    ),
    "pipeline.translate_imported_meshes": DccOperation(
        key="pipeline.translate_imported_meshes",
        label="Maya Translate Imported Meshes",
        function="maya_tools.Animation.bridge_import.translate_imported_meshes",
        required=("objects", "translation"),
        optional={"relative": True},
        mutates_project=True,
        description="Move visible meshes from an upstream Maya import and verify world positions.",
    ),
    "animation.set_key": DccOperation(
        key="animation.set_key",
        label="Maya Set Transform Key",
        function="maya_tools.Animation.bridge_keyframe.set_keyframe",
        required=("object_name", "attribute", "value", "frame"),
        mutates_project=True,
        description="Set and verify one Maya transform key at a requested frame.",
    ),
    "animation.export": DccOperation(
        key="animation.export",
        label="Maya Export FBX",
        function="maya_tools.Animation.anim_export.bridge_export.export_fbx",
        required=("export_path",),
        optional={"start_frame": 1, "end_frame": 120, "selected_only": True, "nodes": [], "bake_animation": True, "use_animation_range": False},
        mutates_project=False,
        description="Export selected Maya meshes or baked rig animation to FBX.",
    ),
    "rigging.validate_publish_source": DccOperation(
        key="rigging.validate_publish_source",
        label="Maya Validate Rig Publish Source",
        function="maya_tools.Rigging.rig_publish_validation.validate_rig_publish_source",
        optional={"selection": []},
        mutates_project=False,
        description=(
            "Validate selected skinned-character naming, duplicate short names, "
            "joint hierarchy, mesh, and skin binding before FBX publishing."
        ),
    ),
    "io.validate_export_artifact": DccOperation(
        key="io.validate_export_artifact",
        label="Validate Maya FBX Publish Artifact",
        function="maya_tools.Rigging.rig_publish_validation.validate_fbx_artifact",
        required=("filepath",),
        mutates_project=False,
        description="Verify that the published FBX exists, is non-empty, and has an FBX header.",
    ),
    "animation.hik_retarget": DccOperation(
        key="animation.hik_retarget",
        label="Maya HumanIK Retarget FBX",
        function="maya_tools.Rigging.mocap.hik_retarget.retarget_fbx_hik",
        required=("target_rig", "source_fbx", "output_fbx"),
        optional={
            "source_mapping": None,
            "source_hik_fbx": None,
            "source_tpose_frame": None,
            "target_character": None,
            "source_character": "AIStudioSourceCharacter",
            "source_namespace": "AIStudioSource",
            "target_namespace": "MannyRig_v01_retarget",
            "reset_scene": True,
        },
        mutates_project=True,
        description="Retarget a characterized or companion-matched animated FBX through HumanIK and export the baked target skeleton.",
    ),
    "animation.fbx_to_control_rig": DccOperation(
        key="animation.fbx_to_control_rig",
        label="Maya FBX to Control Rig",
        function="maya_tools.Rigging.mocap.fbx_to_control_rig.transfer_fbx_animation_to_control_rig",
        required=("animation_fbx", "rig_scene", "target_hik_fbx", "output_scene"),
        optional={
            "source_hik_fbx": None,
            "source_tpose_frame": None,
            "source_mapping": None,
            "mapping_profile": None,
            "solved_fbx": None,
            "target_character": None,
            "rig_namespace": "CharacterRig",
            "solved_namespace": "RetargetSolved",
            "overwrite": False,
            "force_discard_scene": False,
        },
        mutates_project=True,
        description="Transfer a selected animation FBX via HumanIK to a selected Maya control rig; optionally use a characterized sister FBX, then bake animator controls into a saved Maya scene.",
    ),
    "animation.fbx_to_engine": DccOperation(
        key="animation.fbx_to_engine",
        label="Maya Retarget Controls and Export Engine FBX",
        function="maya_tools.Rigging.mocap.fbx_to_engine.transfer_fbx_to_engine",
        required=("animation_fbx", "rig_scene", "target_hik_fbx", "output_scene", "output_fbx"),
        optional={
            "source_hik_fbx": None,
            "source_mapping": None,
            "source_tpose_frame": None,
            "mapping_profile": None,
            "target_character": None,
            "overwrite": False,
            "force_discard_scene": False,
        },
        mutates_project=True,
        description="Retarget a selected FBX through HumanIK, bake Maya animator controls, then export only the clean target deform skeleton for an engine import.",
    ),
    "modeling.create_primitive": DccOperation(
        key="modeling.create_primitive",
        label="Maya Create Primitive",
        function="ai_studio.maya.generated.modeling_create_primitive",
        required=("primitive_type",),
        optional={"name": "Primitive", "size": 1.0},
        mutates_project=True,
        description="Create a geometric mesh primitive (cube, sphere, cylinder) in Maya.",
    ),
    "scene.cleanup": DccOperation(
        key="scene.cleanup",
        label="Maya Scene Cleanup",
        function="maya_tools.Utilities.cleanup",
        required=(),
        optional={"delete_history": True, "freeze_transforms": True, "remove_unused_nodes": True},
        mutates_project=True,
        description="Clean up scene hierarchy, delete history, and optimize nodes.",
    ),
}

BLENDER_OPERATIONS: dict[str, DccOperation] = {
    "cinematics.sequence_ui": DccOperation(
        key="cinematics.sequence_ui",
        label="Blender Open Sequence Workspace",
        function="blender_tools.Cinematics.SequenceUI.sequence_utils.show_sequence_manager",
        description="Register and expose the native Blender Sequence Workspace for shot and animation export authoring.",
    ),
    "script.run": DccOperation(
        key="script.run",
        label="Blender Run Script",
        function="ai_studio.blender.generated.script_run",
        required=("code",),
        mutates_project=True,
        description="Run explicit Blender Python code through the direct bridge.",
    ),
    "api.call": DccOperation(
        key="api.call",
        label="Blender API Call",
        function="ai_studio.blender.generated.api_call",
        required=("function",),
        optional={"args": [], "kwargs": {}},
        mutates_project=True,
        description="Call a Blender bpy function/operator with explicit args/kwargs.",
    ),
    "navigation.frame_selection": DccOperation(
        key="navigation.frame_selection",
        label="Blender Frame Selection",
        function="ai_studio.blender.generated.navigation_frame_selection",
        optional={"objects": []},
        description="Frame the current selection or named objects in the active 3D view.",
    ),
    "scene.select": DccOperation(
        key="scene.select",
        label="Blender Select Objects",
        function="ai_studio.blender.generated.scene_select",
        required=("objects",),
        optional={"replace": True},
        mutates_project=True,
        description="Select one or more Blender objects by name.",
    ),
    "material.create": DccOperation(
        key="material.create",
        label="Blender Create Material",
        function="ai_studio.blender.generated.material_create",
        required=("material_name",),
        optional={"color": None, "use_nodes": True},
        mutates_project=True,
        description="Create a Blender material and optionally set its color.",
    ),
    "material.assign": DccOperation(
        key="material.assign",
        label="Blender Assign Material",
        function="ai_studio.blender.generated.material_assign",
        required=("material_name",),
        optional={"objects": []},
        mutates_project=True,
        description="Assign a material to named objects or the current Blender selection.",
    ),
    "material.set_color": DccOperation(
        key="material.set_color",
        label="Blender Set Material Color",
        function="ai_studio.blender.generated.material_set_color",
        required=("material_name", "color"),
        mutates_project=True,
        description="Set a Blender material base color/diffuse color.",
    ),
    "modeling.create_primitive": DccOperation(
        key="modeling.create_primitive",
        label="Blender Create Primitive",
        function="ai_studio.blender.generated.modeling_create_primitive",
        required=("primitive_type",),
        optional={"name": "Primitive", "location": (0.0, 0.0, 0.0), "scale": (1.0, 1.0, 1.0)},
        mutates_project=True,
        description="Create a basic geometric mesh primitive in Blender.",
    ),
    "render.render_scene": DccOperation(
        key="render.render_scene",
        label="Blender Render Scene",
        function="blender_tools.render.render_scene",
        required=("output_path",),
        optional={"camera_name": "Camera", "resolution": (1920, 1080), "engine": "CYCLES"},
        mutates_project=False,
        description="Render the active viewport or camera view in Blender.",
    ),
    "io.export_fbx": DccOperation(
        key="io.export_fbx",
        label="Blender Export FBX",
        function="blender_tools.io.export_fbx",
        required=("filepath",),
        optional={
            "selected_only": True,
            "apply_unit_scale": True,
            "axis_forward": "-Z",
            "axis_up": "Y",
            "object_names": [],
            "bake_animation": True,
        },
        mutates_project=False,
        description="Export current scene or selection as FBX.",
    ),
    "blender.clean_animation": DccOperation(
        key="blender.clean_animation",
        label="Blender Clean Animation",
        function="ai_studio.blender.generated.blender_clean_animation",
        optional={"armature": "", "action": "", "frame_range": [], "cleanup": []},
        mutates_project=True,
        description="Clean a Blender mocap/action clip by trimming range, simplifying curves, and preserving root-motion/export metadata.",
    ),
    "blender.scan_animation": DccOperation(
        key="blender.scan_animation",
        label="Blender Scan Animation",
        function="ai_studio.blender.generated.blender_scan_animation",
        optional={"include_actions": True, "include_selected": True},
        mutates_project=False,
        description="Read back Blender armatures, actions, selection, frame range, and scene scale before cleanup/export.",
    ),
    "blender.export_fbx": DccOperation(
        key="blender.export_fbx",
        label="Blender Export Unreal FBX",
        function="ai_studio.blender.generated.blender_export_fbx",
        required=("output_path",),
        optional={"selection": "", "settings": {"axis_forward": "-Y", "axis_up": "Z", "apply_unit_scale": True, "bake_animation": True}},
        mutates_project=False,
        description="Export a cleaned Blender animation/armature as Unreal-compatible FBX with recorded export settings.",
    ),
    "pipeline.process_meshes_for_transfer": DccOperation(
        key="pipeline.process_meshes_for_transfer",
        label="Blender Prepare Meshes for Transfer",
        function="blender_tools.pipeline_transfer.process_meshes_for_transfer",
        optional={
            "objects": [],
            "clean_names": True,
            "apply_transforms": True,
            "lod_count": 0,
            "ensure_material_slots": False,
            "create_collision": False,
            "bevel_width": 0.0,
            "bevel_segments": 2,
        },
        mutates_project=True,
        description="Clean mesh names, apply transforms, add an optional angle-limited bevel, generate LOD copies, ensure material slots, and create UCX collision meshes before export.",
    ),
    "io.import_fbx": DccOperation(
        key="io.import_fbx",
        label="Blender Import FBX",
        function="blender_tools.io.import_fbx",
        required=("filepath",),
        optional={"use_image_search": True},
        mutates_project=True,
        description="Import an FBX file into the Blender scene.",
    ),
    "io.clean_imported_skeletal_fbx": DccOperation(
        key="io.clean_imported_skeletal_fbx",
        label="Blender Clean Imported Skeleton and Mesh FBX",
        function="blender_tools.io.clean_imported_skeletal_fbx",
        required=("objects", "filepath"),
        mutates_project=True,
        description="Re-export imported character bones and weighted meshes without Maya rig controls or hierarchy nodes, then reimport and verify.",
    ),
    "rigging.build_control_rig_from_import": DccOperation(
        key="rigging.build_control_rig_from_import",
        label="Blender Build Controls for Imported Rig",
        function="blender_tools.Rigging.rigging_host_adapter.build_control_rig_from_import",
        optional={"armatures": [], "set_t_pose": False, "ik_fk_blend": 0.0},
        mutates_project=True,
        description="Auto-map an imported armature, validate the mapping, and build editable Blender controls.",
    ),
    "animation.bake": DccOperation(
        key="animation.bake",
        label="Blender Bake Animation",
        function="blender_tools.animation.bake_keyframes",
        required=("start_frame", "end_frame"),
        optional={"only_selected": True},
        mutates_project=True,
        description="Bake animation keyframes for selected objects/rigs in Blender.",
    ),
    "animation.set_key": DccOperation(
        key="animation.set_key",
        label="Blender Set Keyframe",
        function="blender_tools.animation.set_keyframe",
        required=("object_name", "data_path", "frame", "value"),
        optional={"index": -1},
        mutates_project=True,
        description="Set a Blender property value and insert a keyframe.",
    ),
    "workflow.inspect_generalist_asset": DccOperation(
        key="workflow.inspect_generalist_asset",
        label="Blender Inspect Generalist Asset",
        function="blender_tools.validation.inspect_generalist_asset",
        required=("object_name", "material_name"),
        optional={"start_frame": 1, "end_frame": 24},
        description="Read back topology, UV/material assignment, and authored animation range.",
    ),
}


SUBSTANCE_PAINTER_OPERATIONS: dict[str, DccOperation] = {
    "project.create": DccOperation(
        key="project.create",
        label="Substance Painter Create Project",
        function="substance_painter_tools.project.create_project",
        required=("mesh_path",),
        optional={"template_name": "PBR - Metallic Roughness", "directory": ""},
        mutates_project=True,
        description="Create a new Substance Painter project from a mesh.",
    ),
    "textures.export": DccOperation(
        key="textures.export",
        label="Substance Painter Export Textures",
        function="substance_painter_tools.textures.export_textures",
        required=("output_path",),
        optional={"preset_name": "PBR Metallic Roughness", "resolution": 2048},
        mutates_project=False,
        description="Export textured maps to a directory.",
    ),
    "material.apply": DccOperation(
        key="material.apply",
        label="Substance Painter Apply Material",
        function="substance_painter_tools.material.apply_material",
        required=("material_name",),
        optional={"texture_set": ""},
        mutates_project=True,
        description="Apply a smart material or preset to a texture set.",
        execution_mode="user_delegated",
    ),
}

HOUDINI_OPERATIONS: dict[str, DccOperation] = {
    "scene.select": DccOperation(
        key="scene.select",
        label="Houdini Select Nodes",
        function="houdini_tools.operations.scene_select",
        required=("nodes",),
        optional={"replace": True},
        mutates_project=True,
        description="Select one or more nodes in the Houdini scene by name or path.",
    ),
    "scene.list": DccOperation(
        key="scene.list",
        label="Houdini List Scene",
        function="houdini_tools.operations.scene_list",
        optional={"network": "/obj"},
        description="List nodes in the Houdini scene under a given network path.",
    ),
    "node.create": DccOperation(
        key="node.create",
        label="Houdini Create Node",
        function="houdini_tools.operations.node_create",
        required=("node_type",),
        optional={"parent": "/obj", "name": ""},
        mutates_project=True,
        description="Create a Houdini node of a given type inside a network.",
    ),
    "node.set_parm": DccOperation(
        key="node.set_parm",
        label="Houdini Set Parameter",
        function="houdini_tools.operations.node_set_parm",
        required=("node_path", "parm_name", "value"),
        mutates_project=True,
        description="Set a parameter value on a Houdini node.",
    ),
    "node.connect": DccOperation(
        key="node.connect",
        label="Houdini Connect Nodes",
        function="houdini_tools.operations.node_connect",
        required=("source_path", "destination_path"),
        optional={"output_index": 0, "input_index": 0},
        mutates_project=True,
        description="Connect the output of one Houdini node to the input of another.",
    ),
    "geometry.import": DccOperation(
        key="geometry.import",
        label="Houdini Import Geometry",
        function="houdini_tools.geometry.import_file",
        required=("filepath",),
        optional={"parent": "/obj", "name": "ai_import"},
        mutates_project=True,
        description="Import a geometry file (OBJ, FBX, USD) into the Houdini scene.",
    ),
    "geometry.export": DccOperation(
        key="geometry.export",
        label="Houdini Export Geometry",
        function="houdini_tools.geometry.export_file",
        required=("node_path", "filepath"),
        optional={"frame": 1},
        mutates_project=False,
        description="Export geometry from a Houdini SOP node to a file.",
    ),
    "render.submit": DccOperation(
        key="render.submit",
        label="Houdini Render Submit",
        function="houdini_tools.render.submit",
        required=("rop_path",),
        optional={"start_frame": 1, "end_frame": 100, "step": 1},
        mutates_project=False,
        description="Submit a render through a Houdini ROP node.",
    ),
    "simulation.run": DccOperation(
        key="simulation.run",
        label="Houdini Run Simulation",
        function="houdini_tools.simulation.run",
        required=("dop_network_path",),
        optional={"start_frame": 1, "end_frame": 100, "substeps": 1},
        mutates_project=True,
        description="Run a DOP simulation in Houdini for the specified frame range.",
    ),
    "material.create": DccOperation(
        key="material.create",
        label="Houdini Create Material",
        function="houdini_tools.operations.material_create",
        required=("material_name",),
        optional={"shader_type": "principledshader", "network": "/mat"},
        mutates_project=True,
        description="Create a material in the Houdini /mat network.",
    ),
    "material.assign": DccOperation(
        key="material.assign",
        label="Houdini Assign Material",
        function="houdini_tools.operations.material_assign",
        required=("node_path", "material_path"),
        mutates_project=True,
        description="Assign a material to a Houdini geometry node.",
    ),
    "usd.export": DccOperation(
        key="usd.export",
        label="Houdini USD Export",
        function="houdini_tools.usd.export",
        required=("filepath",),
        optional={"node_path": "/obj", "frame_range": None},
        mutates_project=False,
        description="Export the Houdini scene or selected network as a USD file.",
    ),
    "workflow.inspect_procedural_fx": DccOperation(
        key="workflow.inspect_procedural_fx",
        label="Houdini Inspect Procedural FX Workflow",
        function="houdini_tools.validation.inspect_procedural_fx",
        required=("source_node", "transform_node", "dop_network_path", "usd_path"),
        optional={"start_frame": 1, "end_frame": 24},
        description="Read back SOP topology, simulation range, bounds, and exported USD composition.",
    ),
    "api.call": DccOperation(
        key="api.call",
        label="Houdini API Call",
        function="houdini_tools.operations.api_call",
        required=("function",),
        optional={"args": [], "kwargs": {}},
        mutates_project=True,
        description="Call a Houdini Python hou API function with explicit args/kwargs.",
    ),
    "script.run": DccOperation(
        key="script.run",
        label="Houdini Run Script",
        function="houdini_tools.operations.script_run",
        required=("code",),
        mutates_project=True,
        description="Run explicit Houdini Python code (hou module) through the direct bridge.",
    ),
}

MOTIONBUILDER_OPERATIONS: dict[str, DccOperation] = {
    "character.create_character": DccOperation(
        key="character.create_character",
        label="MotionBuilder Create Character",
        function="motionbuilder_tools.character.create_character",
        required=("character_name",),
        optional={"definition_file": ""},
        mutates_project=True,
        description="Define and characterize a skeletal rig in MotionBuilder.",
    ),
    "character.plot_animation": DccOperation(
        key="character.plot_animation",
        label="MotionBuilder Plot Animation",
        function="motionbuilder_tools.character.plot_animation",
        required=("character_name",),
        optional={"plot_to_rig": True, "fps": 30},
        mutates_project=True,
        description="Plot animation to Control Rig or Skeleton.",
    ),
    "character.inspect": DccOperation(
        key="character.inspect",
        label="MotionBuilder Inspect Character",
        function="motionbuilder_tools.io.inspect_character",
        required=("character_name",),
        mutates_project=False,
        description="Read back characterization, take range, skeleton count, and plotted transform curves.",
    ),
    "io.import_fbx": DccOperation(
        key="io.import_fbx",
        label="MotionBuilder Import FBX",
        function="motionbuilder_tools.io.import_fbx",
        required=("filepath",),
        optional={"merge": True},
        mutates_project=True,
        description="Import/merge FBX file into the active MotionBuilder scene.",
    ),
    "io.export_fbx": DccOperation(
        key="io.export_fbx",
        label="MotionBuilder Export FBX",
        function="motionbuilder_tools.io.export_fbx",
        required=("filepath",),
        optional={"selected_only": False},
        mutates_project=False,
        description="Export the active MotionBuilder scene/selection to FBX.",
    ),
}

UNITY_OPERATIONS: dict[str, DccOperation] = {
    "assets.import_fbx": DccOperation(
        key="assets.import_fbx",
        label="Unity Import FBX",
        function="unity.command.assets.import_fbx",
        required=("filepath",),
        optional={
            "destination_path": "Assets/Models/TC_WorkflowAsset.fbx",
            "instantiate": True,
            "gameobject_name": "TC_WorkflowAsset",
        },
        mutates_project=True,
        description="Import an FBX mesh or animation asset into the Unity project.",
    ),
    "prefab.create": DccOperation(
        key="prefab.create",
        label="Unity Create Prefab",
        function="unity.command.prefab.create",
        required=("gameobject_name",),
        optional={"destination_path": "Assets/Prefabs/TC_WorkflowAsset.prefab"},
        mutates_project=True,
        description="Create a prefab asset from a GameObject in the Unity scene.",
    ),
    "material.create": DccOperation(
        key="material.create",
        label="Unity Create Material",
        function="unity.command.material.create",
        required=("material_name",),
        optional={"shader_name": "Standard", "destination_path": "Assets/Materials/TC_WorkflowMaterial.mat"},
        mutates_project=True,
        description="Create a material asset in the Unity project.",
    ),
    "material.assign": DccOperation(
        key="material.assign",
        label="Unity Assign Material",
        function="unity.command.material.assign",
        required=("gameobject_name", "material_path"),
        mutates_project=True,
        description="Assign a material asset to every Renderer below a scene GameObject.",
    ),
    "scene.add_prefab": DccOperation(
        key="scene.add_prefab",
        label="Unity Add Prefab to Scene",
        function="unity.command.scene.add_prefab",
        required=("prefab_path",),
        optional={"position": (0.0, 0.0, 0.0), "instance_name": "TC_WorkflowInstance"},
        mutates_project=True,
        description="Instantiate a prefab asset in the active Unity scene.",
    ),
    "workflow.inspect_prefab_asset": DccOperation(
        key="workflow.inspect_prefab_asset",
        label="Unity Inspect Prefab Workflow",
        function="unity.command.workflow.inspect_prefab_asset",
        required=("model_path", "material_path", "prefab_path", "instance_name"),
        optional={"position": (0.0, 0.0, 0.0)},
        description="Read back imported assets, material bindings, prefab hierarchy, and scene transform.",
    ),
}


MAX_OPERATIONS: dict[str, DccOperation] = {
    "cinematics.sequence_ui": DccOperation(
        "cinematics.sequence_ui", "3ds Max Open Sequence Workspace",
        "max_tools.Cinematics.SequenceUI.sequence_utils.show_sequence_manager",
        description="Open the 3ds Max Sequence Workspace for camera, rig, range, and FBX export authoring.",
    ),
    "scene.list": DccOperation(
        "scene.list", "3ds Max List Scene", "max_tools.operations.scene_list",
        optional={"selected": False, "limit": 500},
        description="List scene nodes or the current selection through pymxs.",
    ),
    "scene.select": DccOperation(
        "scene.select", "3ds Max Select Nodes", "max_tools.operations.scene_select",
        required=("nodes",), optional={"replace": True}, mutates_project=True,
        description="Select named 3ds Max scene nodes through pymxs.",
    ),
    "scene.move": DccOperation(
        "scene.move", "3ds Max Move Nodes", "max_tools.operations.scene_move",
        required=("nodes", "translation"), optional={"relative": True}, mutates_project=True,
        description="Move named 3ds Max nodes by an absolute or relative translation.",
    ),
    "mesh.create_box": DccOperation(
        "mesh.create_box", "3ds Max Create Box", "max_tools.operations.mesh_create_box",
        optional={"name": "Box", "size": (1.0, 1.0, 1.0)}, mutates_project=True,
        description="Create a named box primitive with explicit dimensions in 3ds Max.",
    ),
    "mesh.apply_modifier": DccOperation(
        "mesh.apply_modifier", "3ds Max Apply Modifier", "max_tools.operations.mesh_apply_modifier",
        required=("node", "modifier"), optional={"parameters": {}}, mutates_project=True,
        description="Apply and configure a modifier on a named 3ds Max node.",
    ),
    "material.create": DccOperation(
        "material.create", "3ds Max Create Material", "max_tools.operations.material_create",
        required=("material_name",), optional={"color": None}, mutates_project=True,
        description="Create a named 3ds Max material with an optional base color.",
    ),
    "material.assign": DccOperation(
        "material.assign", "3ds Max Assign Material", "max_tools.operations.material_assign",
        required=("material_name", "nodes"), mutates_project=True,
        description="Assign a named material to one or more 3ds Max nodes.",
    ),
    "io.import": DccOperation(
        "io.import", "3ds Max Import Scene", "max_tools.operations.io_import",
        required=("filepath",), mutates_project=True,
        description="Import a supported scene or asset file into 3ds Max.",
    ),
    "io.export": DccOperation(
        "io.export", "3ds Max Export Scene", "max_tools.operations.io_export",
        required=("filepath",), optional={"selected_only": False},
        description="Export the 3ds Max scene or selection to an explicit path.",
    ),
    "animation.set_key": DccOperation(
        "animation.set_key", "3ds Max Set Key", "max_tools.operations.animation_set_key",
        required=("node", "attribute", "frame", "value"), mutates_project=True,
        description="Set one animated attribute value on a 3ds Max node at a frame.",
    ),
    "workflow.inspect_modifier_asset": DccOperation(
        "workflow.inspect_modifier_asset", "3ds Max Inspect Modifier Asset",
        "max_tools.operations.workflow_inspect_modifier_asset",
        required=(
            "node", "modifier", "material_name", "animation_attribute",
            "animation_frame", "animation_value", "export_path",
        ),
        optional={"modifier_parameters": {}},
        description="Read back modifier parameters, material assignment, animation, and exported artifact.",
    ),
    "api.call": DccOperation(
        "api.call", "3ds Max API Call", "max_tools.operations.api_call",
        required=("function",), optional={"args": [], "kwargs": {}}, mutates_project=True,
        description="Call an explicit verified pymxs or 3ds Max Python API function.",
    ),
    "script.run": DccOperation(
        "script.run", "3ds Max Run Python", "max_tools.operations.script_run",
        required=("code",), mutates_project=True,
        description="Run an explicit Python script inside the connected 3ds Max process.",
    ),
}


PHOTOSHOP_OPERATIONS: dict[str, DccOperation] = {
    "document.info": DccOperation("document.info", "Photoshop Document Info", "photoshop.command.document.info", description="Read active Photoshop document dimensions, mode, resolution, and state."),
    "document.path": DccOperation("document.path", "Photoshop Document Path", "photoshop.command.document.path", description="Read the saved path of the active Photoshop document."),
    "document.name": DccOperation("document.name", "Photoshop Document Name", "photoshop.command.document.name", description="Read the active Photoshop document name."),
    "layer.list": DccOperation("layer.list", "Photoshop List Layers", "photoshop.command.layer.list", description="List layers and groups in the active Photoshop document."),
    "selection.info": DccOperation("selection.info", "Photoshop Selection Info", "photoshop.command.selection.info", description="Read the active Photoshop pixel selection bounds and availability."),
    "document.batch_play": DccOperation(
        "document.batch_play", "Photoshop BatchPlay", "photoshop.command.batch_play",
        required=("descriptor",), mutates_project=True,
        description="Execute one explicit UXP batchPlay descriptor through the installed Photoshop bridge.",
    ),
}


GIMP_OPERATIONS: dict[str, DccOperation] = {
    "image.convert_batch": DccOperation(
        "image.convert_batch", "GIMP Convert Images", "gimp.command.convert_image_format_batch",
        required=("files",), optional={"target_format": "tga"}, mutates_project=True,
        description="Batch-convert explicit image files to a selected output format in GIMP.",
    ),
    "texture.pack_pbr": DccOperation(
        "texture.pack_pbr", "GIMP Pack PBR Channels", "gimp.command.pack_pbr_channels",
        required=("roughness_path", "metallic_path", "ao_path", "output_path"), mutates_project=True,
        description="Pack roughness, metallic, and ambient-occlusion images into a PBR channel texture.",
    ),
    "script.run": DccOperation(
        "script.run", "GIMP Run Python-Fu", "gimp.command.script_run",
        required=("code",), mutates_project=True,
        description="Run an explicit Python-Fu script inside the connected GIMP process.",
    ),
}


GODOT_OPERATIONS: dict[str, DccOperation] = {
    "scene.snapshot": DccOperation(
        "scene.snapshot", "Godot Scene Snapshot", "godot.command.scene.snapshot",
        optional={"selected_only": False, "limit": 500},
        description="Read the active Godot scene tree and Node3D transforms.",
    ),
    "scene.list_nodes": DccOperation(
        "scene.list_nodes", "Godot List Nodes", "godot.command.scene.list_nodes",
        optional={"selected_only": False, "limit": 500},
        description="List nodes in the active Godot scene.",
    ),
    "scene.select_node": DccOperation(
        "scene.select_node", "Godot Select Node", "godot.command.scene.select_node",
        required=("node_path",), mutates_project=True,
        description="Select a node in the Godot editor by scene path.",
    ),
    "scene.create_node": DccOperation(
        "scene.create_node", "Godot Create Node", "godot.command.scene.create_node",
        optional={"type": "Node3D", "name": "TechConnectorNode", "parent_path": ""},
        mutates_project=True,
        description="Create an instantiable Godot Node type under the active scene.",
    ),
    "scene.set_transform": DccOperation(
        "scene.set_transform", "Godot Set Node Transform", "godot.command.scene.set_transform",
        required=("node_path",), optional={"position": None, "rotation_degrees": None, "scale": None},
        mutates_project=True,
        description="Set position, rotation, or scale on a Godot Node3D.",
    ),
    "scene.save": DccOperation(
        "scene.save", "Godot Save Scene", "godot.command.scene.save",
        mutates_project=True,
        description="Save the active Godot scene through the editor.",
    ),
    "workflow.inspect_scene_assembly": DccOperation(
        "workflow.inspect_scene_assembly",
        "Godot Inspect Scene Assembly",
        "godot.command.workflow.inspect_scene_assembly",
        optional={
            "node_path": "TC_WorkflowNode",
            "expected_type": "Node3D",
            "expected_position": [1.0, 2.0, 3.0],
        },
        description="Read back the saved scene, authored node type, and transform for workflow qualification.",
    ),
}


DESKTOP_OPERATIONS: dict[str, DccOperation] = {
    "window.inspect": DccOperation(
        key="window.inspect",
        label="Inspect Desktop Windows",
        function="tech_connector.services.desktop_window_service.inspect_desktop_windows",
        optional={
            "process_name": "",
            "title_query": "",
            "include_untitled": False,
            "limit": 100,
        },
        mutates_project=False,
        description="List visible OS windows, bounds, ownership, enabled state, and modal candidates without focusing or changing them.",
    ),
}


def dcc_operation_registry(host: str) -> dict[str, Any]:
    """
        Return the authoritative operation registry for a supported host.
    :param host: host
    :return: result
    """
    normalized = str(host or "").strip().lower()
    if normalized == "unreal":
        try:
            from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS

            return dict(UNREAL_OPERATIONS)
        except Exception:
            return {}
    return dict(
        {
            "maya": MAYA_OPERATIONS,
            "blender": BLENDER_OPERATIONS,
            "substance_painter": SUBSTANCE_PAINTER_OPERATIONS,
            "houdini": HOUDINI_OPERATIONS,
            "motionbuilder": MOTIONBUILDER_OPERATIONS,
            "unity": UNITY_OPERATIONS,
            "3dsmax": MAX_OPERATIONS,
            "max": MAX_OPERATIONS,
            "photoshop": PHOTOSHOP_OPERATIONS,
            "gimp": GIMP_OPERATIONS,
            "godot": GODOT_OPERATIONS,
            "desktop": DESKTOP_OPERATIONS,
        }.get(normalized, {})
    )


def registered_dcc_operation(host: str, operation: str) -> Any | None:
    """
        Resolve an operation only when it exists in an authoritative registry.
    :param host: host
    :param operation: operation
    :return: result
    """
    return dcc_operation_registry(host).get(str(operation or "").strip())


def resolve_registered_dcc_operation_key(host: str, operation: str) -> str:
    """Return an exact registry key for an exact or unique leaf-name match.

    Planner models sometimes shorten a known key such as ``scene.move`` to
    ``move``. A unique registry leaf is safe to canonicalize; ambiguous or
    unknown names remain unresolved so capability acquisition still blocks
    guessed operations.
    :param host: host
    :param operation: operation
    :return: result
    """
    requested = str(operation or "").strip()
    registry = dcc_operation_registry(host)
    if requested in registry:
        return requested
    if not requested or "." in requested:
        return ""
    matches = [key for key in registry if key.rsplit(".", 1)[-1] == requested]
    return matches[0] if len(matches) == 1 else ""


def build_dcc_capability_gap_plan(
    host: str,
    requested_operation: str,
    *,
    original_request: str = "",
) -> dict[str, Any]:
    """
        Describe the required acquisition path for an unregistered DCC call.
    :param host: host
    :param requested_operation: requested operation
    :param original_request: original request
    :return: result
    """
    host_name = str(host or "DCC").strip().lower()
    operation = str(requested_operation or "requested_operation").strip()
    return {
        "framework": "dcc_capability_acquisition_v1",
        "status": "missing_unregistered_callable",
        "host": host_name,
        "requested_operation": operation,
        "original_request": str(original_request or ""),
        "execution_blocked": True,
        "block_reason": (
            f"No verified {host_name} operation or project callable is registered for "
            f"{operation!r}."
        ),
        "prohibited_shortcut": "Do not fabricate a callable or execute a guessed host API.",
        "implementation_requirements": [
            "Search the project and operation registries for an equivalent callable.",
            "Use authoritative host API documentation or a verified local implementation pattern.",
            "Create a concrete importable adapter with explicit inputs, outputs, and mutability.",
            "Register the operation in the authoritative host operation registry.",
            "Compile and test the adapter, then verify it through the host preflight/query path.",
            "Re-resolve the registered operation and replan the original request before execution.",
        ],
        "steps": [
            {
                "step_id": "confirm_capability_gap",
                "action": "resolve",
                "objective": f"Confirm that no registered {host_name} operation already satisfies {operation!r}.",
                "capability": "capability_resolution",
                "depends_on": [],
                "produces": ["verified_capability_gap"],
                "read_only": True,
                "success_condition": "An existing callable is resolved, or its absence is supported by registry and project evidence.",
            },
            {
                "step_id": "research_host_api",
                "action": "search",
                "objective": "Gather verified local patterns and authoritative host API evidence for the missing operation.",
                "capability": "project_index",
                "depends_on": ["confirm_capability_gap"],
                "produces": ["verified_implementation_evidence"],
                "read_only": True,
                "success_condition": "The implementation uses verified APIs and matches existing bridge conventions.",
            },
            {
                "step_id": "design_dcc_adapter",
                "action": "plan",
                "objective": "Design the concrete DCC adapter, operation contract, registry entry, and validation path.",
                "capability": "implementation_planning",
                "depends_on": ["research_host_api"],
                "produces": ["dcc_adapter_design"],
                "read_only": True,
                "success_condition": "The callable, arguments, return contract, mutability, registration, and tests are explicit.",
            },
            {
                "step_id": "implement_dcc_adapter",
                "action": "modify",
                "objective": "Create the concrete adapter and register its real operation key.",
                "capability": "project_edit",
                "depends_on": ["design_dcc_adapter"],
                "produces": ["registered_dcc_adapter"],
                "read_only": False,
                "requires_confirmation": True,
                "success_condition": "An importable implementation and matching registry entry exist in the project.",
            },
            {
                "step_id": "validate_dcc_adapter",
                "action": "validate",
                "objective": "Compile, test, and preflight the registered adapter without applying the original mutation.",
                "capability": "validation",
                "depends_on": ["implement_dcc_adapter"],
                "produces": ["validated_dcc_capability"],
                "read_only": True,
                "success_condition": "Static checks pass and the host reports a valid registered capability contract.",
            },
            {
                "step_id": "replan_original_request",
                "action": "replan",
                "objective": "Resolve the newly registered callable and replan the original DCC request against it.",
                "capability": "semantic_reasoning",
                "depends_on": ["validate_dcc_adapter"],
                "produces": ["verified_original_execution_plan"],
                "read_only": True,
                "success_condition": "The new plan references the verified registry key and no guessed callable names.",
            },
        ],
    }


DCC_HOST_ALIASES = {
    "maya": ("maya",),
    "blender": ("blender",),
    "3dsmax": ("3ds max", "3dsmax", "3d studio max"),
    "substance_painter": ("substance painter", "substance", "painter"),
    "motionbuilder": ("motionbuilder", "motion builder", "mobu"),
    "unity": ("unity",),
    "godot": ("godot", "gdscript", "tscn"),
    "houdini": ("houdini", "hou", "hip", "hdri"),
    "photoshop": ("photoshop", "adobe photoshop"),
    "gimp": ("gimp", "gnu image manipulation program"),
}

DCC_TOOL_DOMAINS = {
    "maya": "maya_tools",
    "blender": "blender_tools",
    "substance_painter": "substance_painter_tools",
    "motionbuilder": "motionbuilder_tools",
    "unity": "unity_tools",
    "godot": "godot.command",
    "houdini": "houdini_tools",
}

PROTOTYPE_VERBS = (
    "prototype",
    "create",
    "implement",
    "build",
    "make",
    "add",
    "set up",
    "setup",
)

DEBUG_TERMS = (
    "debug",
    "diagnose",
    "what is broken",
    "what's broken",
    "broken",
    "fix",
    "validate",
    "errors",
    "warnings",
    "not working",
    "failing",
    "full project",
    "whole project",
)

PROTOTYPE_CONTEXT_TERMS = (
    "feature",
    "prototype",
    "tool",
    "rig",
    "animation",
    "graph",
    "slot",
    "system",
    "mechanic",
    "ability",
    "setup",
    "set up",
    "shader",
    "material",
    "asset",
    "scene",
    "prefab",
    "workflow",
    "pipeline",
)

FEATURE_ALIASES = {
    "rock_climbing": ("rock climbing", "climbing", "climb", "ledge grab", "mantle", "mantling"),
    "motion_matching_locomotion": ("motion matching", "pose search", "motion matched"),
    "combat_combo": ("combat combo", "combo attack", "melee combo", "attack chain"),
    "retargeting_setup": ("retarget", "retargeting", "hik", "human ik"),
    "material_variants": ("material variant", "shader variant", "texture set"),
    "scene_cleanup": ("scene cleanup", "cleanup", "clean up"),
}


def detect_dcc_host(text: str) -> str:
    """
        Detects dcc host.
    :param text: text
    :return: result
    """
    q = (text or "").lower()
    for host, aliases in DCC_HOST_ALIASES.items():
        if any(alias in q for alias in aliases):
            return host
    return ""


def is_dcc_prototype_request(text: str, host: str = "") -> bool:
    """
        Is dcc prototype request.
    :param text: text
    :param host: host
    :return: result
    """
    q = (text or "").lower()
    if not host:
        host = detect_dcc_host(text)
    if not host:
        return False
    try:
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
        if classify_prompt_route(text).route != "dcc_prototype":
            return False
    except Exception:
        pass
    if not any(verb in q for verb in PROTOTYPE_VERBS):
        return False
    return any(term in q for term in PROTOTYPE_CONTEXT_TERMS)


def is_dcc_debug_request(text: str, host: str = "") -> bool:
    """
        Is dcc debug request.
    :param text: text
    :param host: host
    :return: result
    """
    q = (text or "").lower()
    if not host:
        host = detect_dcc_host(text)
    if not host:
        return False
    return any(term in q for term in DEBUG_TERMS)


def infer_dcc_template(text: str) -> str:
    """
        Infer dcc template.
    :param text: text
    :return: result
    """
    q = (text or "").lower()
    for template, aliases in FEATURE_ALIASES.items():
        if any(alias in q for alias in aliases):
            return template
    match = re.search(
        r"\b(?:prototype|create|implement|build|make|add|set up|setup)\s+(?:a|an|the|new)?\s*([A-Za-z0-9 _-]{3,60}?)(?:\s+(?:feature|tool|system|mechanic|ability|prototype|in|for|inside|with)\b|$)",
        text or "",
        re.IGNORECASE,
    )
    raw = match.group(1) if match else "dcc_feature"
    slug = re.sub(r"[^A-Za-z0-9]+", "_", raw.strip().lower()).strip("_")
    return slug or "dcc_feature"


def build_dcc_prototype_params(host: str, text: str, context: str = "") -> dict[str, Any]:
    """
        Builds dcc prototype params.
    :param host: host
    :param text: text
    :param context: context
    :return: result
    """
    template = infer_dcc_template(text)
    return {
        "host": host,
        "template": template,
        "target_path": f"/AIStudio/Prototypes/{template}",
        "parameters": {
            "feature_goal": text,
            "mode": "prototype_or_create_or_implement",
            "context_excerpt": (context or "")[:16000],
            "previous_ai_work_context": "",
            "research_mode": {},
            "awareness": {
                "scan_scene_first": True,
                "inspect_selection": True,
                "inspect_assets_or_dependencies": True,
                "inspect_variables": True,
                "inspect_functions": True,
                "scan_connectable_properties": True,
                "prefer_existing_assets": True,
            },
            "requested_outputs": [
                "operation_plan",
                "created_or_modified_assets",
                "changed_nodes_or_graphs",
                "new_slots_or_parameters",
                "validation_report",
                "rollback_token",
            ],
        },
    }


def attach_operation_context(
    params: dict[str, Any],
    *,
    previous_work_context: str = "",
    research_mode: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
        Attach optional shared planning context to a DCC operation payload.
    :param params: list of params
    :param previous_work_context: previous work context
    :param research_mode: research mode
    :return: result
    """
    updated = dict(params or {})
    parameters = dict(updated.get("parameters") or {})
    parameters["previous_ai_work_context"] = (previous_work_context or "")[:8000]
    parameters["research_mode"] = dict(research_mode or {})
    updated["parameters"] = parameters
    return updated


def build_dcc_debug_params(host: str, text: str, context: str = "") -> dict[str, Any]:
    """
        Builds dcc debug params.
    :param host: host
    :param text: text
    :param context: context
    :return: result
    """
    q = (text or "").lower()
    return {
        "host": host,
        "paths": [],
        "save": False,
        "parameters": {
            "debug_goal": text,
            "scope": "full_project" if any(term in q for term in ("full project", "whole project", "everything", "all")) else "scene_or_selection",
            "context_excerpt": (context or "")[:16000],
            "requested_report": [
                "missing_references",
                "invalid_connections",
                "broken_nodes",
                "compile_or_script_errors",
                "missing_assets",
                "dependency_issues",
                "recommended_fix_order",
                "safe_fix_operations",
            ],
        },
    }


def dcc_operation_function(host: str, mode: str) -> str:
    """
        Dcc operation function.
    :param host: host
    :param mode: mode
    :return: result
    """
    domain = DCC_TOOL_DOMAINS.get(host, f"{host}_tools")
    function_name = "prototype_from_template" if mode == "prototype" else "debug_project"
    return f"{domain}.ai_studio.{function_name}"


def is_painter_multi_operation_prompt(prompt: str) -> bool:
    """
        Recognize an ordered Painter authoring request before single-op routing.
    :param prompt: prompt
    :return: result
    """
    lower = str(prompt or "").lower()
    if not re.search(r"\b(?:substance\s+painter|substance_painter)\b", lower):
        return False
    material = bool(re.search(r"\b(?:apply|add|assign|use)\b.{0,32}\b(?:smart\s+)?material\b", lower))
    project = bool(re.search(r"\b(?:create|new|start)\b.{0,20}\bproject\b", lower))
    export = bool(re.search(r"\bexport\b.{0,24}\b(?:textures?|maps?)\b", lower))
    return material and (project or export)


def is_blender_process_export_prompt(prompt: str) -> bool:
    """
        Recognize a scene-preparation plus FBX-export request in Blender.
    :param prompt: prompt
    :return: result
    """
    lower = str(prompt or "").lower()
    return bool(
        re.search(r"\bblender\b", lower)
        and re.search(r"\b(?:clean|rename|apply\s+transforms?|freeze\s+transforms?|lods?|collision|material\s+slots?)\b", lower)
        and re.search(r"\bexport\b.{0,80}(?:\bfbx\b|\.fbx\b)", lower)
        and not re.search(r"\b(?:implement|write|code|script|function)\b", lower)
    )


def dcc_prompt_to_operation(
    host: str,
    text: str,
    *,
    decision: dict[str, Any] | None = None,
    problem_formulation: dict[str, Any] | None = None,
) -> str | None:
    """Resolve an explicit DCC operation only after problem formulation.

    Source-code questions such as "what file creates rig" must never become a
    live rig-creation operation merely because they contain the words
    "create rig".
    :param host: host
    :param text: text
    :param decision: decision
    :param problem_formulation: problem formulation
    :return: result
    """
    q = (text or "").lower()
    decision = dict(decision or {})
    formulation = dict(
        problem_formulation
        or decision.get("problem_formulation")
        or {}
    )
    action_mode = str(formulation.get("action_mode") or "")
    deliverables = set(str(item) for item in formulation.get("deliverables") or [])

    if not formulation:
        try:
            from tech_connector.services.reasoning.problem_formulation_service import build_problem_formulation
            formulation = build_problem_formulation(
                text,
                decision,
                context={
                    "host": host,
                    "active_file": decision.get("active_file") or "",
                    "conversation_entities": decision.get("conversation_entities") or {},
                    "context_momentum": decision.get("context_momentum") or {},
                },
            ).to_dict()
            action_mode = str(formulation.get("action_mode") or "")
            deliverables = set(str(item) for item in formulation.get("deliverables") or [])
        except Exception:
            formulation = {}

    source_question = bool(
        re.match(r"^\s*(what|which|where|find|show|list|identify|explain)\b", q)
        and re.search(r"\b(file|files|function|functions|method|methods|class|classes|code|source|implementation)\b", q)
    )
    guidance_question = bool(
        re.match(r"^\s*(?:explain|describe|teach|tell\s+me|how\s+(?:do|can|would|should))\b", q)
    )
    # Read-only host queries still resolve to registered DCC operations. Only
    # source-code questions and non-executable design/understanding requests
    # are excluded here.
    if action_mode == "design" or source_question or guidance_question:
        return None
    if deliverables.intersection({"files", "functions", "methods", "classes", "explanation", "function_design"}):
        return None
    if re.match(r"^\s*(?:do\s+not|don't|dont|never)\b", q):
        return None

    # Every registered operation has a scene-independent, deterministic prompt
    # surface.  This is intentionally checked only after source/design questions
    # are excluded: an exact label or key is an explicit execution request, not
    # permission to turn a question about implementation into a host mutation.
    # Host-specific conversational rules below remain the preferred path for
    # casual wording and parameter extraction.
    registry = dcc_operation_registry(host)
    compact_query = re.sub(r"[^a-z0-9]+", " ", q).strip()
    full_description_matches: list[tuple[int, str]] = []
    for operation_key, operation in registry.items():
        description = re.sub(
            r"[^a-z0-9]+", " ", str(operation.description or "").lower()
        ).strip()
        if description and re.search(rf"\b{re.escape(description)}\b", compact_query):
            full_description_matches.append((len(description), operation_key))
    if full_description_matches:
        longest = max(length for length, _key in full_description_matches)
        winners = {key for length, key in full_description_matches if length == longest}
        if len(winners) == 1:
            return next(iter(winners))
    exact_key_matches = [
        operation_key for operation_key in registry
        if re.search(
            rf"(?<![a-z0-9_]){re.escape(str(operation_key).lower())}(?![a-z0-9_])",
            q,
        )
    ]
    if len(exact_key_matches) == 1:
        return exact_key_matches[0]
    explicit_matches: list[str] = []
    for operation_key, operation in registry.items():
        key_text = re.sub(r"[^a-z0-9]+", " ", str(operation_key).lower()).strip()
        label_text = re.sub(r"[^a-z0-9]+", " ", str(operation.label or "").lower()).strip()
        if (
            (label_text and re.search(rf"\b{re.escape(label_text)}\b", compact_query))
            or (key_text and re.search(rf"\b{re.escape(key_text)}\b", compact_query))
        ):
            explicit_matches.append(operation_key)
    if len(set(explicit_matches)) == 1:
        return explicit_matches[0]
    description_matches: list[tuple[int, str]] = []
    for operation_key, operation in registry.items():
        description = re.sub(
            r"[^a-z0-9]+", " ", str(operation.description or "").lower()
        ).strip()
        if description and re.search(rf"\b{re.escape(description)}\b", compact_query):
            description_matches.append((len(description), operation_key))
    if description_matches:
        longest = max(length for length, _key in description_matches)
        winners = {key for length, key in description_matches if length == longest}
        if len(winners) == 1:
            return next(iter(winners))
    if host == "maya":
        if re.search(r"\b(?:run|execute|call)\b", q) and re.search(r"```(?:python|py)\s*\n", text or "", re.IGNORECASE):
            return "script.run"
        if (re.search(r"\b(report|show|list|inspect|find|what|which|get|check|determine)\b", q)
                and re.search(r"\b(animation|keyframe|clip)\b", q)
                and (re.search(r"\b(frame|range|timing)\b", q)
                     or re.search(r"\bfirst\b.*\blast\b", q))):
            return "animation.inspect_range"
        if (re.search(r"\b(scan|inspect|audit)\b", q)
                and re.search(r"\b(facial|face)\b", q)
                and re.search(r"\b(rig|controls?|ctrls?)\b", q)):
            return "maya.scan_facial_rig"
        if re.search(
            r"\b(?:keyframe|set\s+(?:a\s+)?key(?:frame)?)\s+(?:for\s+)?"
            r"[A-Za-z_][A-Za-z0-9_:|.-]*\s+"
            r"(?:translate|location|rotation|rotate|scale)\s+[xyz]\s+(?:to|=)\s*"
            r"-?\d+(?:\.\d+)?\s+(?:at|on)\s+(?:(?:the\s+)?(?:first|last)\s+frame|frame\s+\d+)\b", q
        ):
            return "animation.set_key"
        if (re.search(r"\b(frame selected|frame selection|zoom selected|focus selected|frame\s+[A-Za-z0-9_:|.-]+)\b", q)
                and not re.search(r"\bexport\s+anim(?:ation)?\b|\banim_export\b", q)):
            return "navigation.frame_selection"
        if re.search(r"\b(what|which|list|show|get|report)\b", q) and re.search(r"\b(selection|selected|currently selected)\b", q):
            return "scene.ls"
        if re.search(r"\b(what|which|list|show|find|get|report)\b", q) and re.search(
            r"\b(mesh|meshes|camera|cameras|light|lights|constraint|constraints|control|controls|ctrl|ctrls|locator|locators|curve|curves|node|nodes|transform|transforms|material|materials|shader|shaders)\b",
            q,
        ):
            return "scene.ls"
        if re.search(r"\b(what|which|list|show|find|get|first)\b", q) and re.search(r"\b(bone|bones|joint|joints|skeleton)\b", q):
            return "scene.list_joints"
        if re.search(r"\b(open|show)\s+(outliner|node editor|graph editor|hypershade|script editor|connection editor|attribute editor|channel box)\b", q):
            return "navigation.open_panel"
        if re.search(r"\b(create|make|new|add)\s+(?:a\s+|an\s+)?locator\b", q):
            return "scene.create_locator"
        if re.search(r"\b(create|make|new|add)\b", q) and re.search(r"\b(control|ctrl|nurbs\s+circle|circle\s+control)\b", q):
            return "scene.create_control"
        if re.search(r"\b(select|highlight)\s+([A-Za-z0-9_:|.,\s-]+)\b", q) and "selection" not in q:
            return "scene.select"
        if re.search(r"\b(connect|wire|link)\b", q) and re.search(r"[A-Za-z_][A-Za-z0-9_:|.-]*\.[A-Za-z_][A-Za-z0-9_]*", text or ""):
            return "node.connect_attr"
        if re.search(r"\b(disconnect|unwire|unlink)\b", q) and re.search(r"[A-Za-z_][A-Za-z0-9_:|.-]*\.[A-Za-z_][A-Za-z0-9_]*", text or ""):
            return "node.disconnect_attr"
        if re.search(r"\b(parent|orient|point|scale|aim)\s+(constraint|constrain|constrian|consrain)\b", q):
            return "constraints.create"
        if re.search(r"\b(move|translate|offset|nudge)\b", q) and re.search(r"\b[A-Za-z_][A-Za-z0-9_:|.-]*\b", text or ""):
            return "scene.move"
        if re.search(r"\b(create|make|new)\s+(?:a\s+|an\s+)?(?:[a-z]+\s+){0,2}(material|shader)\b", q):
            return "material.create"
        if re.search(r"\b(assign|apply|set)\s+(material|shader)\b", q):
            return "material.assign"
        if re.search(r"\b(set|change|edit)\s+.*\b(material|shader)\s+.*\b(color|colour)\b", q):
            return "material.set_color"
        if re.search(r"\b(bind skin|skin bind|smooth bind|bind)\b", q) and re.search(r"\b(skin|mesh|joint|joints|influence|influences)\b", q):
            return "skin.bind"
        if re.search(r"\b(add influence|add joint influence)\b", q):
            return "skin.add_influence"
        if re.search(r"\b(remove influence|remove joint influence)\b", q):
            return "skin.remove_influence"
        if re.search(r"\b(set|paint|edit|change)\s+.*\b(weight|weights|skinPercent|skin percent)\b", q):
            return "skin.set_weights"
        if re.search(r"\b(openmaya|open maya|maya\.api\.openmaya|maya\.openmaya|om\.|om2\.)\b", q):
            return "api.call"
        if re.search(r"\b(maya python|python script|run script|execute script|script editor)\b", q):
            return "script.run"
        if re.search(r"\b(maya\.cmds|cmds\.|api call|call api|python api)\b", q):
            return "api.call"
        if re.search(r"\b(maya_tools\.|tool call|call tool|run tool)\b", q):
            return "tool.call"
        if (
            (
                "create_rig" in q
                or re.search(r"\b(?:create|make|build)\s+(?:a\s+)?rig\b", q)
                or re.search(r"\b(?:create|make|build)\s+(?:a\s+)?(?:full\s+)?(?:biped\s+)?control\s+rig\b", q)
                or re.search(r"\b(?:rig|rigging)\s+(?:the\s+)?(?:current|open|selected|biped|template|skeleton)\b", q)
                or "create control rig" in q
                or "build control rig" in q
            )
            and re.search(r"\b(run|execute|call|create|build|make)\b", q)
            and not re.search(r"^\s*(what|which|where|find|show|list|identify|explain)\b", q)
        ):
            return "rigging.create_rig"
        if (
            re.search(r"\b(load|import|reference|bring in|add)\b", q)
            and re.search(r"\b(biped|rig template|template rig|rfl|reverse foot|reverse-foot)\b", q)
        ):
            return "rigging.load_biped_template"
        if "auto_skinner" in q or "auto skin" in q or "skin weights" in q or "skinning" in q or "smooth skin" in q:
            return "rigging.auto_skinner"
        if (
            re.search(r"\b(?:transfer|retarget|retargeting|bake|bring)\b", q)
            and re.search(r"\b(?:fbx|mocap|animation)\b", q)
            and re.search(r"\b(?:control\s*rig|(?:maya|animator|rig)\s+controls?)\b", q)
            and re.search(r"\bexport\b.{0,40}\b(?:engine|baked|skeleton)\s+fbx\b", q)
        ):
            return "animation.fbx_to_engine"
        if (
            re.search(r"\b(?:transfer|retarget|retargeting|bake|bring)\b", q)
            and re.search(r"\b(?:fbx|mocap|animation)\b", q)
            and re.search(r"\b(?:control\s*rig|(?:maya|animator|rig)\s+controls?)\b", q)
        ):
            return "animation.fbx_to_control_rig"
        if re.search(r"\b(retarget|retargeting)\b", q) and re.search(r"\b(hik|human\s*ik|fbx|animation)\b", q):
            return "animation.hik_retarget"
        if (re.search(r"\b(import|load|merge)\b", q)
                and re.search(r"\bfbx\b", q)
                and not re.search(r"\bexport\b", q)):
            return "io.import_fbx"
        if "export anim" in q or "anim_export" in q or "export animation" in q:
            return "animation.export"
        if any(term in q for term in ("cube", "sphere", "cylinder", "cone", "plane", "torus", "primitive")):
            return "modeling.create_primitive"
        if "cleanup" in q or "clean scene" in q or "freeze transform" in q or "delete history" in q:
            return "scene.cleanup"
    elif host == "blender":
        if re.search(r"\b(bpy\.|blender python|python script|run script|execute script)\b", q):
            if re.search(r"\bbpy\.[A-Za-z_][A-Za-z0-9_.]*\b", text or "") and not re.search(r"\b(code|script)\s*[:=]", q):
                return "api.call"
            return "script.run"
        if re.search(r"\b(?:build|create|make|remake)\b", q) and re.search(
            r"\b(?:control\s+rig|rig\s+controls?|controls?\s+for\s+(?:the\s+)?(?:imported\s+)?(?:rig|character|armature))\b", q
        ):
            return "rigging.build_control_rig_from_import"
        if re.search(r"\b(?:keyframe|set\s+(?:a\s+)?key(?:frame)?)\b", q):
            return "animation.set_key"
        if re.search(r"\b(frame selected|frame selection|zoom selected|focus selected|frame\s+[A-Za-z0-9_.-]+)\b", q):
            return "navigation.frame_selection"
        if re.search(r"\b(select|highlight)\s+([A-Za-z0-9_. ,'-]+)\b", q) and "selection" not in q:
            return "scene.select"
        if re.search(r"\b(create|make|new)\s+(?:a\s+|an\s+)?(?:[a-z]+\s+){0,2}(material|shader)\b", q):
            return "material.create"
        if re.search(r"\b(assign|apply|set)\s+(material|shader)\b", q):
            return "material.assign"
        if re.search(r"\b(set|change|edit)\s+.*\b(material|shader)\s+.*\b(color|colour)\b", q):
            return "material.set_color"
        if re.search(r"\bexport\b.{0,120}\bfbx\b|\bsave\s+as\s+fbx\b", q):
            return "io.export_fbx"
        if any(re.search(rf"\b{term}\b", q) for term in ("cube", "sphere", "cylinder", "cone", "plane", "torus", "primitive")):
            return "modeling.create_primitive"
        if "render" in q or "screenshot" in q or "capture viewport" in q:
            return "render.render_scene"
        if "import fbx" in q or "load fbx" in q or "open fbx" in q:
            return "io.import_fbx"
        if "bake" in q or "bake keyframes" in q or "bake anim" in q:
            return "animation.bake"
    elif host == "substance_painter":
        if "create_project" in q or "create project" in q or "new project" in q:
            return "project.create"
        if "export texture" in q or "export textures" in q or "export maps" in q:
            return "textures.export"
        if "apply material" in q or "apply smart material" in q or "set material" in q:
            return "material.apply"
    elif host == "motionbuilder":
        if "create_character" in q or "create character" in q or "characterize" in q:
            return "character.create_character"
        if "plot anim" in q or "plot animation" in q or "bake anim" in q or "bake animation" in q:
            return "character.plot_animation"
        if "import fbx" in q or "load fbx" in q or "open fbx" in q or "merge fbx" in q:
            return "io.import_fbx"
        if "export fbx" in q or "save fbx" in q or "save scene as fbx" in q:
            return "io.export_fbx"
    elif host == "unity":
        if "import fbx" in q or "load fbx" in q or "bring in fbx" in q:
            return "assets.import_fbx"
        if "create prefab" in q or "make prefab" in q:
            return "prefab.create"
        if "create material" in q or "make material" in q:
            return "material.create"
        if "add prefab" in q or "instantiate prefab" in q or "spawn prefab" in q:
            return "scene.add_prefab"
    elif host == "houdini":
        if re.search(r"\b(hou\.|houdini python|python script|run script|execute script)\b", q):
            return "script.run"
        if re.search(r"\b(hou\.node|node\.parm|createNode|set_parm|setparm)\b", q):
            return "api.call"
        if re.search(r"\b(select|highlight)\s+([A-Za-z0-9_./]+)\b", q) and "selection" not in q:
            return "scene.select"
        if re.search(r"\b(list|show|display|scan)\s+(nodes?|objects?|networks?|scene)\b", q):
            return "scene.list"
        if re.search(r"\b(create|make|new|add)\s+(?:a\s+|an\s+)?(?:node|geo|sop|dop|rop|cop|vop|lop|material|mat|light|camera|rig|object)\b", q):
            return "node.create"
        if re.search(r"\b(set|change|edit|modify)\s+(param|parameter|parm)\b", q) or re.search(r"\bset parm\b", q):
            return "node.set_parm"
        if re.search(r"\b(connect|wire|link)\s+(nodes?|sops?|networks?)\b", q):
            return "node.connect"
        if "import geo" in q or "import obj" in q or "import fbx" in q or "load geo" in q or "load file" in q:
            return "geometry.import"
        if "export geo" in q or "save geo" in q or "write geo" in q:
            return "geometry.export"
        if "render" in q or "submit render" in q or "cook rop" in q:
            return "render.submit"
        if "simulation" in q or "sim" in q or "dop" in q or "flip" in q or "pyro" in q or "vellum" in q:
            return "simulation.run"
        if re.search(r"\b(create|make|new)\s+(material|shader|principled)\b", q):
            return "material.create"
        if re.search(r"\b(assign|apply|set)\s+(material|shader)\b", q):
            return "material.assign"
        if "export usd" in q or "save usd" in q or "usd" in q:
            return "usd.export"
    return None


def build_dcc_operation_params(host: str, operation: str, text: str) -> dict[str, Any]:
    """
        Builds dcc operation params.
    :param host: host
    :param operation: operation
    :param text: text
    :return: result
    """
    q = (text or "").lower()
    params = {}
    if host == "blender" and operation == "animation.set_key":
        key_match = re.search(
            r"\b(?:keyframe|set\s+(?:a\s+)?key(?:frame)?)\s+(?:for\s+)?"
            r"([A-Za-z_][A-Za-z0-9_.-]*)\s+"
            r"(location|rotation(?:_euler)?|scale)\s+([xyz])\s+"
            r"(?:to|=)\s*(-?\d+(?:\.\d+)?)\s+(?:at|on)\s+frame\s+(\d+)\b",
            text or "", re.IGNORECASE,
        )
        if key_match:
            params.update(object_name=key_match.group(1),
                          data_path="rotation_euler" if key_match.group(2).lower().startswith("rotation") else key_match.group(2).lower(),
                          index="xyz".index(key_match.group(3).lower()),
                          value=float(key_match.group(4)), frame=int(key_match.group(5)))
    
    if host == "maya" and operation == "animation.set_key":
        key_match = re.search(
            r"\b(?:keyframe|set\s+(?:a\s+)?key(?:frame)?)\s+(?:for\s+)?"
            r"([A-Za-z_][A-Za-z0-9_:|.-]*)\s+"
            r"(translate|location|rotation|rotate|scale)\s+([xyz])\s+"
            r"(?:to|=)\s*(-?\d+(?:\.\d+)?)\s+(?:at|on)\s+"
            r"(?:frame\s+(\d+)|(?:the\s+)?(first|last)\s+frame)\b",
            text or "", re.IGNORECASE,
        )
        if key_match:
            base = key_match.group(2).lower()
            prefix = "translate" if base == "location" else (
                "rotate" if base == "rotation" else base
            )
            params.update(
                object_name=key_match.group(1),
                attribute=prefix + key_match.group(3).upper(),
                value=float(key_match.group(4)),
                frame=int(key_match.group(5)) if key_match.group(5) else key_match.group(6).lower(),
            )

    # Try to extract primitive types
    if "primitive" in operation:
        for p in ("cube", "sphere", "cylinder", "cone", "plane", "torus"):
            if p in q:
                params["primitive_type"] = p
                break
        params.setdefault("primitive_type", "cube")
        name_match = re.search(
            r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_:|.-]*)['\"]?",
            text or "",
            re.IGNORECASE,
        )
        if name_match:
            params["name"] = name_match.group(1).rstrip(".,;:")
        size_match = re.search(r"\b(?:size|scale|radius)\s*(?:=|of|to)?\s*(-?\d+(?:\.\d+)?)\b", q)
        if size_match:
            params["size"] = float(size_match.group(1))
    if host == "maya" and operation == "scene.list_joints":
        first_n = re.search(r"\bfirst\s+(\d+)\b", q)
        if first_n:
            params["limit"] = int(first_n.group(1))
            params["first_only"] = False
        else:
            params["first_only"] = bool(re.search(r"\b(first|top|initial)\b", q))
        match = re.search(r"\blimit\s+(\d+)\b", q)
        if match:
            params["limit"] = int(match.group(1))
        
        # Name argument extraction
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params["name"] = name_match.group(1)
    if host == "maya" and operation == "scene.ls":
        params["selection"] = bool(re.search(r"\b(selection|selected|currently selected)\b", q))
        maya_type_aliases = {
            "joint": ("joint", "joints", "bone", "bones", "skeleton"),
            "mesh": ("mesh", "meshes", "geometry", "geo"),
            "camera": ("camera", "cameras"),
            "light": ("light", "lights"),
            "locator": ("locator", "locators"),
            "nurbsCurve": ("curve", "curves", "nurbs curve", "nurbs curves"),
            "transform": ("transform", "transforms"),
            "parentConstraint": ("parent constraint", "parent constraints"),
            "orientConstraint": ("orient constraint", "orient constraints"),
            "pointConstraint": ("point constraint", "point constraints"),
            "scaleConstraint": ("scale constraint", "scale constraints"),
            "aimConstraint": ("aim constraint", "aim constraints"),
            "skinCluster": ("skincluster", "skin cluster", "skin clusters"),
            "shadingEngine": ("shading engine", "shading engines", "materials", "material", "shader", "shaders"),
        }
        for maya_type, aliases in maya_type_aliases.items():
            if any(_word_in_text(q, alias) for alias in aliases):
                params["type"] = maya_type
                break
        type_match = re.search(
            r"\btype\b\s*(?:(?:=|is|of)\s*)?['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?",
            text or "",
            re.IGNORECASE,
        )
        if type_match:
            params["type"] = type_match.group(1)
        if re.search(r"\b(control|controls|ctrl|ctrls)\b", q):
            params["name_patterns"] = ["*ctrl*", "*_ctrl*", "*CTRL*"]
        name_match = re.search(r"\b(?:named|called|matching|match|pattern)\s+['\"]?([^'\"\n]+?)['\"]?(?:$|[.,;])", text or "", re.IGNORECASE)
        if name_match:
            params["name_patterns"] = [name_match.group(1).strip()]
        contains_match = re.search(
            r"\b(?:names?\s+)?(?:contain|contains|containing|include|includes|including)\s+['\"]?([A-Za-z_][A-Za-z0-9_:|.-]*)['\"]?",
            text or "",
            re.IGNORECASE,
        )
        if contains_match:
            contains_value = contains_match.group(1).strip().rstrip(".,;:")
            params["name_patterns"] = [f"*{contains_value}*"]
        first_n = re.search(r"\bfirst\s+(\d+)\b", q)
        if first_n:
            params["limit"] = int(first_n.group(1))
        up_to_n = re.search(r"\b(?:up to|at most|max(?:imum)?(?: of)?)\s+(\d+)\b", q)
        if up_to_n:
            params["limit"] = int(up_to_n.group(1))
        limit_match = re.search(r"\blimit\s+(\d+)\b", q)
        if limit_match:
            params["limit"] = int(limit_match.group(1))
        params["first_only"] = bool(re.search(r"\b(first|top|initial)\b", q) and not first_n)
        params["long"] = bool(re.search(r"\b(long|full path|full name|dag path)\b", q))
        params["flatten"] = bool(re.search(r"\b(flatten|components?)\b", q))
            
    # Try to extract file paths or asset paths
    paths = []
    # Match Windows paths or Unix paths or Unreal-like package paths
    for match in re.finditer(r"([A-Za-z]:[\\/][^'\"\s]+|/[A-Za-z0-9_/.-]+|['\"][^'\"\s]+\.[A-Za-z0-9]+['\"])", text):
        path = match.group(1).strip("'\"").rstrip(".,;:)").replace("\\", "/")
        if path not in paths:
            paths.append(path)
            
    if host == "maya" and operation in MAYA_OPERATIONS:
        params.update(_build_maya_operation_params(operation, text))
    elif host == "blender" and operation in BLENDER_OPERATIONS:
        params.update(_build_blender_operation_params(operation, text))

    if operation == "rigging.create_rig":
        char_match = re.search(r"\b(?:character|model|rig)\s+([A-Za-z0-9_]+)\b", text, re.IGNORECASE)
        if char_match:
            val = char_match.group(1)
            ignored_names = {"for", "the", "a", "an", "in", "of", "to", "with", "at", "my", "current", "currently", "open", "template", "skeleton", "mesh", "rig"}
            if val.lower() in ignored_names or val.lower() == "character":
                char_spec = re.search(r"\b(?:character|model)\s+([A-Za-z0-9_]+)\b", text, re.IGNORECASE)
                if char_spec and char_spec.group(1).lower() not in ignored_names:
                    val = char_spec.group(1)
                else:
                    val = ""
            if val and val.lower() not in ignored_names:
                params["character_name"] = val
        # Suffix/naming heuristic
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params["character_name"] = name_match.group(1)
        if paths:
            params["mesh_path"] = paths[0]
            if len(paths) > 1:
                params["skeleton_path"] = paths[1]
                
    elif operation == "rigging.auto_skinner":
        mesh_match = re.search(r"\b(?:mesh|weights|skin)\s+([A-Za-z0-9_]+)\b", text, re.IGNORECASE)
        if mesh_match and mesh_match.group(1).lower() not in {"mesh", "skeleton", "rig"}:
            params["mesh_name"] = mesh_match.group(1)
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params["mesh_name"] = name_match.group(1)

    elif operation in ("animation.export", "io.export_fbx", "io.import_fbx", "render.render_scene", "project.create", "textures.export", "assets.import_fbx", "scene.add_prefab"):
        path_key = "export_path" if operation == "animation.export" else (
            "mesh_path" if operation == "project.create" else (
                "output_path" if operation in ("render.render_scene", "textures.export") else (
                    "prefab_path" if operation == "scene.add_prefab" else "filepath"
                )
            )
        )
        if paths:
            params[path_key] = paths[0]
            
    elif operation == "material.apply" and host == "substance_painter":
        mat_match = re.search(
            r"\b(?:smart\s+)?material\s+(?:['\"]([^'\"]+)['\"]|([A-Za-z0-9_]+))",
            text,
            re.IGNORECASE,
        )
        if mat_match:
            value = mat_match.group(1) or mat_match.group(2)
            if value.lower() not in {"a", "an", "the", "to", "on", "in"}:
                params["material_name"] = value
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params["material_name"] = name_match.group(1)
            
    elif operation in ("character.create_character", "character.plot_animation") and host == "motionbuilder":
        char_match = re.search(r"\b(?:character|model|definition)\s+([A-Za-z0-9_]+)\b", text, re.IGNORECASE)
        if char_match:
            params["character_name"] = char_match.group(1)
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params["character_name"] = name_match.group(1)
            
    elif operation in ("prefab.create", "material.create") and host == "unity":
        key_name = "gameobject_name" if operation == "prefab.create" else "material_name"
        target_match = re.search(r"\b(?:gameobject|object|go|mesh|material|mat)\s+([A-Za-z0-9_]+)\b", text, re.IGNORECASE)
        if target_match:
            params[key_name] = target_match.group(1)
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params[key_name] = name_match.group(1)
            
    # Try to extract frames
    frames = re.findall(r"\b(\d+)\b", text)
    if frames:
        if operation == "animation.bake":
            params["start_frame"] = int(frames[0])
            if len(frames) > 1:
                params["end_frame"] = int(frames[1])
            else:
                params["end_frame"] = int(frames[0]) + 100
    if operation == "animation.export" and host == "maya":
        range_match = re.search(
            r"\b(?:from\s+)?frames?\s+(-?\d+)\s*(?:to|through|[-–])\s*"
            r"(?:frames?\s+)?(-?\d+)\b", text or "", re.IGNORECASE,
        )
        if range_match:
            params["start_frame"] = int(range_match.group(1))
            params["end_frame"] = int(range_match.group(2))
        else:
            params["use_animation_range"] = True

    return params


def _strip_quotes(value: str) -> str:
    """
        Strip quotes.
    :param value: value
    :return: result
    """
    return str(value or "").strip().strip("'\"`")


def _split_maya_names(raw: str) -> list[str]:
    """
        Split maya names.
    :param raw: raw
    :return: result
    """
    raw = re.split(
        r"\b(?:so|to verify|to check|if|only if|when|while|because|and report|report|but|then)\b",
        raw or "",
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    cleaned = re.sub(r"\b(objects?|nodes?|transforms?|joints?|influences?)\b", "", raw or "", flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:with|without|no)\s+offset\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.replace(" and ", ",")
    names: list[str] = []
    for token in re.split(r"[,\s]+", cleaned):
        token = _strip_quotes(token)
        if not token:
            continue
        if token.lower() in {
            "maya", "the", "to", "from", "with", "a", "an", "selected",
            "selection", "current", "object", "objects", "mesh", "joint",
            "joints", "influence", "influences", "using", "use", "bind",
            "skin", "smooth", "control", "exists", "existing", "verify", "check", "report",
        }:
            continue
        if re.match(r"^[A-Za-z_][A-Za-z0-9_:|.-]*$", token):
            names.append(token)
    return names


def _extract_maya_plugs(text: str) -> list[str]:
    """
        Extract maya plugs.
    :param text: text
    :return: result
    """
    return re.findall(r"\b[A-Za-z_][A-Za-z0-9_:|.-]*\.[A-Za-z_][A-Za-z0-9_]*\b", text or "")


def _extract_json_tail(text: str) -> dict[str, Any]:
    """
        Extract json tail.
    :param text: text
    :return: result
    """
    raw = (text or "").strip()
    start = raw.find("{")
    if start < 0:
        return {}
    try:
        value = json.loads(raw[start:])
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def _labeled_maya_file(text: str, label: str, suffixes: str) -> str | None:
    """
        Extract only a file explicitly paired with a role; never guess by path order.
    :param text: text
    :param label: label
    :param suffixes: list of suffixes
    :return: result
    """
    matches = re.finditer(
        rf"\b(?:{label})\b\s*(?:file\s*)?(?:=|:|from\s+|at\s+|to\s+)?"
        rf"(?:\"([^\"\r\n]+\.(?:{suffixes}))\"|'([^'\r\n]+\.(?:{suffixes}))'|"
        rf"([^\s,;]+\.(?:{suffixes})))",
        text or "",
        re.IGNORECASE,
    )
    values = {next(part for part in match.groups() if part) for match in matches}
    return next(iter(values)) if len(values) == 1 else None


def _maya_file_as_role(text: str, label: str, suffixes: str) -> str | None:
    """
        Accept an explicit `path.fbx as target/source HIK` role, if unambiguous.
    :param text: text
    :param label: label
    :param suffixes: list of suffixes
    :return: result
    """
    matches = re.finditer(
        rf"(?:\"([^\"\r\n]+\.(?:{suffixes}))\"|'([^'\r\n]+\.(?:{suffixes}))'|"
        rf"([^\s,;]+\.(?:{suffixes})))\s+as\s+(?:{label})\b",
        text or "",
        re.IGNORECASE,
    )
    values = {next(part for part in match.groups() if part) for match in matches}
    return next(iter(values)) if len(values) == 1 else None


def _parse_scalar(value: str) -> Any:
    """
        Parses scalar.
    :param value: value
    :return: result
    """
    raw = _strip_quotes(value)
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    if re.fullmatch(r"-?\d+\.\d+", raw):
        return float(raw)
    if raw.lower() in {"true", "false"}:
        return raw.lower() == "true"
    return raw


def _extract_arg_list(text: str) -> list[Any]:
    """
        Extract arg list.
    :param text: text
    :return: result
    """
    match = re.search(r"\b(?:args?|with args?)\s*[:=]\s*(\[[^\]]*\])", text or "", re.IGNORECASE)
    if match:
        try:
            value = json.loads(match.group(1).replace("'", '"'))
            if isinstance(value, list):
                return value
        except Exception:
            pass
    return []


def _extract_kwargs(text: str) -> dict[str, Any]:
    """
        Extract kwargs.
    :param text: text
    :return: result
    """
    match = re.search(r"\b(?:kwargs?|with kwargs?)\s*[:=]\s*(\{[^}]*\})", text or "", re.IGNORECASE)
    if match:
        try:
            value = json.loads(match.group(1).replace("'", '"'))
            if isinstance(value, dict):
                return value
        except Exception:
            pass
    pairs = {}
    for key, value in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^,\s]+)", text or ""):
        if key not in {"args", "kwargs"}:
            pairs[key] = _parse_scalar(value)
    return pairs


def _extract_function_path(text: str) -> str:
    """
        Extract function path.
    :param text: text
    :return: result
    """
    patterns = [
        r"\b((?:maya\.cmds|cmds|maya\.api\.OpenMaya(?:Anim|UI)?|maya\.OpenMaya|om2?|maya_tools)(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\b",
        r"\b(?:call|run|execute)\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, text or "", re.IGNORECASE)
        if match:
            path = match.group(1)
            if path.startswith("cmds."):
                return "maya.cmds." + path[len("cmds."):]
            if path.startswith("om2."):
                return "maya.api.OpenMaya." + path[len("om2."):]
            if path.startswith("om."):
                return "maya.OpenMaya." + path[len("om."):]
            return path
    return ""


def _extract_color(text: str) -> Any:
    """
        Extract color.
    :param text: text
    :return: result
    """
    lower = (text or "").lower()
    named = {
        "red": (1.0, 0.0, 0.0),
        "green": (0.0, 1.0, 0.0),
        "blue": (0.0, 0.0, 1.0),
        "yellow": (1.0, 1.0, 0.0),
        "orange": (1.0, 0.5, 0.0),
        "purple": (0.5, 0.0, 1.0),
        "black": (0.0, 0.0, 0.0),
        "white": (1.0, 1.0, 1.0),
        "gray": (0.5, 0.5, 0.5),
        "grey": (0.5, 0.5, 0.5),
    }
    for name, rgb in named.items():
        if _word_in_text(lower, name):
            return rgb
    hex_match = re.search(r"#?([0-9A-Fa-f]{6})\b", text or "")
    if hex_match:
        raw = hex_match.group(1)
        return tuple(int(raw[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    nums = re.findall(r"\b(?:0(?:\.\d+)?|1(?:\.0+)?|[2-9](?:\.\d+)?)\b", text or "")
    if len(nums) >= 3:
        vals = [float(v) for v in nums[:3]]
        if any(v > 1.0 for v in vals):
            vals = [max(0.0, min(v / 255.0, 1.0)) for v in vals]
        return tuple(vals)
    return None


def _word_in_text(text: str, word: str) -> bool:
    """
        Word in text.
    :param text: text
    :param word: word
    :return: result
    """
    return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", text or ""))


def _build_maya_operation_params(operation: str, text: str) -> dict[str, Any]:
    """
        Builds maya operation params.
    :param operation: operation
    :param text: text
    :return: result
    """
    params: dict[str, Any] = {}
    json_payload = _extract_json_tail(text)
    if json_payload:
        params.update(json_payload)

    if operation in {"animation.fbx_to_control_rig", "animation.fbx_to_engine"}:
        labels = {
            "animation_fbx": (r"(?:animation|motion|mocap)\s+fbx", "fbx"),
            "rig_scene": (r"(?:(?:maya|animator)\s+)?control\s+rig|rig\s+scene", "ma|mb"),
            "target_hik_fbx": (r"target\s+(?:hik|human\s*ik)(?:\s+fbx)?", "fbx"),
            "source_hik_fbx": (r"(?:source|sister|companion)\s+(?:hik|human\s*ik)(?:\s+fbx)?|sister\s+fbx", "fbx"),
            "output_scene": (r"(?:output|saved?|baked)\s+scene|save(?:\s+(?:as|to))?", "ma|mb"),
        }
        for key, (label, suffixes) in labels.items():
            value = _labeled_maya_file(text, label, suffixes)
            if value:
                params.setdefault(key, value)
        reversed_roles = {
            "target_hik_fbx": r"target\s+(?:hik|human\s*ik)(?:\s+(?:fbx|skeleton))?",
            "source_hik_fbx": r"(?:source|sister(?:\s+source)?|companion)\s+(?:hik|human\s*ik)(?:\s+(?:fbx|skeleton))?",
        }
        for key, label in reversed_roles.items():
            value = _maya_file_as_role(text, label, "fbx")
            if value:
                params.setdefault(key, value)
        if not params.get("animation_fbx"):
            value = _labeled_maya_file(
                text,
                r"(?:import|retarget|transfer)(?:\s+(?:an?\s+)?(?:animation|motion|mocap))?(?:\s+fbx)?",
                "fbx",
            )
            if value and value not in {
                params.get("target_hik_fbx"), params.get("source_hik_fbx")
            }:
                params["animation_fbx"] = value
        if not params.get("rig_scene"):
            value = _labeled_maya_file(
                text, r"onto(?:\s+(?:maya\s+)?(?:control\s+)?rig)?", "ma|mb"
            )
            if value and value != params.get("output_scene"):
                params["rig_scene"] = value
        if operation == "animation.fbx_to_engine":
            value = _labeled_maya_file(
                text,
                r"export\s+(?:(?:baked|clean)\s+)?(?:skeleton\s+|engine\s+)?fbx|(?:output|engine)\s+fbx",
                "fbx",
            )
            if value:
                params.setdefault("output_fbx", value)
        return params

    if operation == "navigation.frame_selection":
        match = re.search(r"\b(?:frame|focus|zoom)\s+(?:on\s+)?(.+)$", text or "", re.IGNORECASE)
        if match and "selected" not in match.group(1).lower() and "selection" not in match.group(1).lower():
            params["objects"] = _split_maya_names(match.group(1))

    elif operation == "navigation.open_panel":
        panel_aliases = {
            "outliner": "outliner",
            "node editor": "node_editor",
            "graph editor": "graph_editor",
            "hypershade": "hypershade",
            "script editor": "script_editor",
            "connection editor": "connection_editor",
            "attribute editor": "attribute_editor",
            "channel box": "channel_box",
        }
        lower = (text or "").lower()
        for alias, panel in panel_aliases.items():
            if alias in lower:
                params["panel"] = panel
                break

    elif operation == "scene.select":
        match = re.search(r"\b(?:select|highlight)\s+(.+)$", text or "", re.IGNORECASE)
        if match:
            params["objects"] = _split_maya_names(match.group(1))

    elif operation == "scene.move":
        match = re.search(r"\b(?:move|translate|offset|nudge)\s+([A-Za-z_][A-Za-z0-9_:|.-]*)\b", text or "", re.IGNORECASE)
        if match:
            params["objects"] = [match.group(1)]
        amount_match = re.search(r"\b(?:up|down|left|right|forward|back|backward)?\s*(-?\d+(?:\.\d+)?)\s*(?:units?)?\s*(?:on|in|along)?\s*([XYZ])?\b", text or "", re.IGNORECASE)
        amount = float(amount_match.group(1)) if amount_match else 0.0
        lower = (text or "").lower()
        axis = (amount_match.group(2).lower() if amount_match and amount_match.group(2) else "")
        if not axis:
            axis = "y" if re.search(r"\b(up|down)\b", lower) else ("x" if re.search(r"\b(left|right)\b", lower) else "z")
        if "down" in lower or "left" in lower or "back" in lower:
            amount = -abs(amount)
        params["translation"] = {
            "x": [amount, 0.0, 0.0],
            "y": [0.0, amount, 0.0],
            "z": [0.0, 0.0, amount],
        }.get(axis, [0.0, amount, 0.0])
        params["relative"] = True
        if re.search(r"\b(?:keep|leave|make)\s+(?:it|them|the object|the objects)?\s*selected\b|\bselect\s+(?:it|them)\b", text or "", re.IGNORECASE):
            params["select_after"] = True

    elif operation == "scene.create_locator":
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_:|.-]*)['\"]?", text or "", re.IGNORECASE)
        if name_match:
            params["name"] = name_match.group(1)
        if re.search(r"\b(do not|don't|dont)\s+select\b", text or "", re.IGNORECASE):
            params["select"] = False

    elif operation == "scene.create_control":
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_:|.-]*)['\"]?", text or "", re.IGNORECASE)
        if name_match:
            params["name"] = name_match.group(1)
        if re.search(r"\b(circle|nurbs\s+circle)\b", text or "", re.IGNORECASE):
            params["shape"] = "circle"
        if re.search(r"\bif\b.{0,80}\b(?:does\s+not|doesn't|doesnt|not)\s+exist\b|\bif\b.{0,80}\bmissing\b", text or "", re.IGNORECASE):
            params["if_missing"] = True
        xyz = {}
        for axis, value in re.findall(r"\b([XYZ])\s*(-?\d+(?:\.\d+)?)\b", text or "", re.IGNORECASE):
            xyz[axis.lower()] = float(value)
        if len(xyz) == 3:
            params["position"] = [xyz["x"], xyz["y"], xyz["z"]]
        if re.search(r"\b(do not|don't|dont)\s+select\b", text or "", re.IGNORECASE):
            params["select"] = False
        elif re.search(r"\bselect\b", text or "", re.IGNORECASE):
            params["select"] = True

    elif operation in {"node.connect_attr", "node.disconnect_attr"}:
        plugs = _extract_maya_plugs(text)
        if len(plugs) >= 2:
            params["source_attr"] = plugs[0]
            params["destination_attr"] = plugs[1]
        if "without force" in (text or "").lower() or "no force" in (text or "").lower():
            params["force"] = False

    elif operation == "constraints.create":
        lower = (text or "").lower()
        for ctype in ("parent", "orient", "point", "scale", "aim"):
            if re.search(rf"\b{ctype}\s+(?:constraint|constrain|constrian|consrain)\b", lower):
                params["constraint_type"] = ctype
                break
        match = re.search(
            r"\b(?:parent|orient|point|scale|aim)\s+(?:constraint|constrain|constrian|consrain)\s+"
            r"(?:the\s+)?(?P<driven>[A-Za-z_][A-Za-z0-9_:|.-]*)\s+to\s+(?P<targets>.+)$",
            text or "",
            re.IGNORECASE,
        )
        if match:
            params["driven"] = match.group("driven")
            params["targets"] = _split_maya_names(match.group("targets"))
        else:
            names = _split_maya_names(text or "")
            if len(names) >= 2:
                params.setdefault("targets", names[:-1])
                params.setdefault("driven", names[-1])
        params["maintain_offset"] = "no offset" not in lower and "without offset" not in lower

    elif operation in {"material.create", "material.assign", "material.set_color"}:
        name_match = re.search(r"\b(?:material|shader|mat)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text or "", re.IGNORECASE)
        called_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text or "", re.IGNORECASE)
        if name_match:
            params["material_name"] = name_match.group(1).rstrip(".,;:")
        if called_match:
            params["material_name"] = called_match.group(1).rstrip(".,;:")
        shader_match = re.search(r"\b(lambert|blinn|phong|standardSurface|aiStandardSurface)\b", text or "", re.IGNORECASE)
        if shader_match:
            params["shader_type"] = shader_match.group(1)
        color = _extract_color(text)
        if color is not None:
            params["color"] = color
        if operation == "material.assign":
            object_match = re.search(r"\b(?:to|onto|on)\s+(.+)$", text or "", re.IGNORECASE)
            if object_match and "selection" not in object_match.group(1).lower():
                params["objects"] = _split_maya_names(object_match.group(1))

    elif operation in {"skin.bind", "skin.add_influence", "skin.remove_influence", "skin.set_weights"}:
        mesh_match = re.search(r"\b(?:mesh|geometry|skin)\s+([A-Za-z_][A-Za-z0-9_:|.-]*)\b", text or "", re.IGNORECASE)
        if mesh_match and mesh_match.group(1).lower() not in {"to", "with", "using", "mesh"}:
            params["mesh"] = mesh_match.group(1)
        names = _split_maya_names(text or "")
        joint_like = [name for name in names if re.search(r"(?:_jnt|jnt_|joint|bind|root|spine|clav|arm|leg|hand|foot)", name, re.IGNORECASE)]
        if operation == "skin.bind":
            if not params.get("mesh") and names:
                params["mesh"] = names[0]
            influences = [name for name in names if name != params.get("mesh")]
            params["influences"] = joint_like or influences
            params["to_selected"] = "selected" in (text or "").lower() or "selection" in (text or "").lower()
        elif operation in {"skin.add_influence", "skin.remove_influence"}:
            if joint_like:
                params["influence"] = joint_like[-1]
            elif names:
                params["influence"] = names[-1]
        elif operation == "skin.set_weights":
            if joint_like:
                params["influence"] = joint_like[-1]
            weight_match = re.search(r"\b(?:weight|value)\s+([01](?:\.\d+)?|\.\d+)\b", text or "", re.IGNORECASE)
            if weight_match:
                params["weight"] = float(weight_match.group(1))
            component_matches = re.findall(r"\b[A-Za-z_][A-Za-z0-9_:|.-]*\.vtx\[[^\]]+\]", text or "")
            if component_matches:
                params["components"] = component_matches

    elif operation == "rigging.load_biped_template":
        path_match = re.search(r"([A-Za-z]:[\\/][^\"'\n\r]+?\.(?:ma|mb))", text or "", re.IGNORECASE)
        if path_match:
            params["template_path"] = path_match.group(1).replace("\\", "/")
        namespace_match = re.search(r"\b(?:namespace|ns)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text or "", re.IGNORECASE)
        if namespace_match:
            params["namespace"] = namespace_match.group(1)
        lower = (text or "").lower()
        if "reference" in lower:
            params["reference"] = True
        if "merge namespace" in lower or "merge namespaces" in lower:
            params["merge_namespaces_on_clash"] = True

    elif operation == "script.run":
        fenced_code = re.search(r"```(?:python|py)\s*\n(.*?)\n?```", text or "", re.IGNORECASE | re.DOTALL)
        code_match = re.search(r"\b(?:code|script)\s*[:=]\s*(.+)$", text or "", re.IGNORECASE | re.DOTALL)
        if fenced_code:
            params["code"] = fenced_code.group(1).strip()
        elif code_match:
            params["code"] = code_match.group(1).strip()
        elif "cmds." in (text or ""):
            params["code"] = (text or "")[(text or "").find("cmds."):]
        elif "maya." in (text or ""):
            params["code"] = (text or "")[(text or "").find("maya."):]

    elif operation in {"api.call", "tool.call"}:
        function = _extract_function_path(text)
        if operation == "tool.call" and function and not function.startswith("maya_tools."):
            function = "maya_tools." + function
        if function:
            params["function"] = function
        args = _extract_arg_list(text)
        kwargs = _extract_kwargs(text)
        if args:
            params["args"] = args
        if kwargs:
            params["kwargs"] = kwargs

    return params


def maya_operation_code(operation: str, params: dict[str, Any]) -> str:
    """
        Generate reviewed Maya Python for built-in Tech Connector Maya operations.
    :param operation: operation
    :param params: list of params
    :return: result
    """
    params = dict(params or {})
    payload = json.dumps(params, default=str)
    return f"""
import importlib
import json
import traceback

import maya.cmds as cmds

try:
    import maya.api.OpenMaya as om2
except Exception:
    om2 = None
try:
    import maya.OpenMaya as om
except Exception:
    om = None

params = json.loads({payload!r})
operation = {operation!r}

def _as_list(value):
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]

def _require_objects(names):
    missing = [name for name in _as_list(names) if not cmds.objExists(name)]
    if missing:
        raise RuntimeError("Missing Maya object(s): " + ", ".join(missing))

def _skin_cluster_for(mesh):
    history = cmds.listHistory(mesh) or []
    clusters = cmds.ls(history, type="skinCluster") or []
    if not clusters:
        raise RuntimeError("No skinCluster found for " + mesh)
    return clusters[0]

def _material_sg(material):
    sgs = cmds.listConnections(material, type="shadingEngine") or []
    if sgs:
        return sgs[0]
    sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=material + "SG")
    cmds.connectAttr(material + ".outColor", sg + ".surfaceShader", force=True)
    return sg

def _coerce_color(value):
    if not value:
        return None
    if isinstance(value, str):
        named = {{
            "red": (1.0, 0.0, 0.0), "green": (0.0, 1.0, 0.0), "blue": (0.0, 0.0, 1.0),
            "yellow": (1.0, 1.0, 0.0), "orange": (1.0, 0.5, 0.0), "purple": (0.5, 0.0, 1.0),
            "black": (0.0, 0.0, 0.0), "white": (1.0, 1.0, 1.0), "gray": (0.5, 0.5, 0.5), "grey": (0.5, 0.5, 0.5),
        }}
        if value.lower() in named:
            return named[value.lower()]
    vals = list(value)
    if len(vals) < 3:
        raise RuntimeError("Color must contain three values")
    vals = [float(v) for v in vals[:3]]
    if any(v > 1.0 for v in vals):
        vals = [max(0.0, min(v / 255.0, 1.0)) for v in vals]
    return tuple(vals)

def _import_callable(path):
    if path.startswith("cmds."):
        path = "maya.cmds." + path[len("cmds."):]
    if path.startswith("om2."):
        path = "maya.api.OpenMaya." + path[len("om2."):]
    if path.startswith("om."):
        path = "maya.OpenMaya." + path[len("om."):]
    parts = path.split(".")
    if len(parts) < 2 or not all(part.isidentifier() for part in parts):
        raise ValueError("Invalid Python function path")
    for split in range(len(parts) - 1, 0, -1):
        module_name = ".".join(parts[:split])
        try:
            target = importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            if exc.name != module_name and not module_name.startswith(exc.name + "."):
                raise
            continue
        for attribute in parts[split:]:
            target = getattr(target, attribute)
        return target
    raise ModuleNotFoundError(path)

try:
    if operation == "navigation.frame_selection":
        objects = _as_list(params.get("objects"))
        if objects:
            _require_objects(objects)
            cmds.select(objects, replace=True)
        cmds.viewFit()
        print("Framed Maya selection: " + str(cmds.ls(selection=True)))

    elif operation == "navigation.open_panel":
        panel = str(params.get("panel") or "").lower()
        commands = {{
            "outliner": lambda: cmds.OutlinerWindow(),
            "node_editor": lambda: cmds.NodeEditorWindow(),
            "graph_editor": lambda: cmds.GraphEditor(),
            "hypershade": lambda: cmds.HypershadeWindow(),
            "script_editor": lambda: cmds.ScriptEditor(),
            "connection_editor": lambda: cmds.ConnectionEditor(),
            "attribute_editor": lambda: cmds.AttributeEditor(),
            "channel_box": lambda: cmds.ChannelBoxWindow(),
        }}
        if panel not in commands:
            raise RuntimeError("Unknown Maya panel: " + panel)
        commands[panel]()
        print("Opened Maya panel: " + panel)

    elif operation == "scene.select":
        objects = _as_list(params.get("objects"))
        if not objects:
            raise RuntimeError("No objects supplied")
        _require_objects(objects)
        cmds.select(objects, replace=bool(params.get("replace", True)))
        print("Selected Maya objects: " + str(cmds.ls(selection=True)))

    elif operation == "scene.move":
        objects = _as_list(params.get("objects"))
        translation = _as_list(params.get("translation"))
        if len(translation) != 3:
            raise RuntimeError("translation must be [x, y, z]")
        _require_objects(objects)
        channels = ("translateX", "translateY", "translateZ")
        driven = {{
            obj: [channel for channel, delta in zip(channels, translation)
                  if float(delta) and cmds.listConnections(
                      obj + "." + channel, source=True, destination=False, plugs=True
                  )]
            for obj in objects
        }}
        driven = {{obj: names for obj, names in driven.items() if names}}
        if driven:
            raise RuntimeError(
                "Maya move would be overwritten by driven animation: " + str(driven)
                + ". Use a keyframe prompt for an edit at a specific frame."
            )
        before = {{obj: cmds.xform(obj, q=True, ws=True, t=True) for obj in objects}}
        cmds.move(
            float(translation[0]),
            float(translation[1]),
            float(translation[2]),
            objects,
            relative=bool(params.get("relative", True)),
        )
        if bool(params.get("select_after", False)):
            cmds.select(objects, replace=True)
        after = {{obj: cmds.xform(obj, q=True, ws=True, t=True) for obj in objects}}
        print("Moved Maya objects: " + str({{"before": before, "after": after, "translation": translation}}))

    elif operation == "scene.list_joints":
        paths = cmds.ls(type="joint", long=True) or []
        descendant_counts = {{path: sum(other.startswith(path + "|") for other in paths)
                             for path in paths}}
        paths.sort(key=lambda path: (-descendant_counts[path], path.lower()))
        joints = paths if params.get("long") else [path.rsplit("|", 1)[-1] for path in paths]
        limit = 1 if params.get("first_only") else int(params.get("limit") or 20)
        items = joints[:limit] if limit > 0 else joints
        print(json.dumps({{"ok": True, "kind": "maya.joints", "items": items,
                          "count": len(items), "total_count": len(joints),
                          "first_joint": joints[0] if joints else ""}}))

    elif operation == "scene.ls":
        flags = {{}}
        if params.get("selection"):
            flags["selection"] = True
        if params.get("type"):
            flags["type"] = params.get("type")
        if params.get("long"):
            flags["long"] = True
        if params.get("flatten"):
            flags["flatten"] = True
        patterns = _as_list(params.get("name_patterns"))
        items = []
        if patterns:
            for pattern in patterns:
                for item in cmds.ls(pattern, **flags) or []:
                    if item not in items:
                        items.append(item)
        else:
            items = cmds.ls(**flags) or []
        limit = int(params.get("limit") or 50)
        if limit > 0:
            items = items[:limit]
        print(json.dumps({{"kind": "maya.cmds.ls", "items": items, "count": len(items), "flags": flags, "patterns": patterns}}))

    elif operation == "scene.create_locator":
        name = str(params.get("name") or "locator")
        created = cmds.spaceLocator(name=name)
        if bool(params.get("select", True)):
            cmds.select(created[0], replace=True)
        print("Created Maya locator: " + created[0])

    elif operation == "scene.create_control":
        name = str(params.get("name") or "control_ctrl")
        shape = str(params.get("shape") or "circle").lower()
        if bool(params.get("if_missing", False)) and cmds.objExists(name):
            created = name
        else:
            if shape not in {{"circle"}}:
                raise RuntimeError("Unsupported control shape: " + shape)
            created = cmds.circle(name=name, normal=(0, 1, 0), radius=1.0)[0]
        position = params.get("position")
        if position:
            if len(position) != 3:
                raise RuntimeError("position must be [x, y, z]")
            cmds.xform(created, ws=True, t=[float(position[0]), float(position[1]), float(position[2])])
        if bool(params.get("select", True)):
            cmds.select(created, replace=True)
        print(json.dumps({{"created_or_reused": created, "position": cmds.xform(created, q=True, ws=True, t=True), "selection": cmds.ls(selection=True) or []}}))

    elif operation == "maya.scan_facial_rig":
        patterns = _as_list(params.get("control_patterns")) or ["*_ctrl", "*CTRL*", "*face*", "*jaw*", "*brow*", "*eye*", "*mouth*"]
        controls = []
        seen = set()
        for pattern in patterns:
            for node in cmds.ls(pattern, type="transform") or []:
                if node in seen:
                    continue
                seen.add(node)
                attrs = cmds.listAttr(node, keyable=True) or []
                controls.append({{"name": node, "keyable_attrs": attrs[:40]}})
        result = {{
            "ok": True,
            "controls": controls[:200],
            "control_count": len(controls),
            "selection": cmds.ls(selection=True) or [],
            "playback_range": [cmds.playbackOptions(q=True, min=True), cmds.playbackOptions(q=True, max=True)],
        }}
        print(json.dumps(result))

    elif operation == "maya.adjust_facial_control_rig":
        controls = params.get("controls") or {{}}
        expression = str(params.get("expression") or "")
        frame_range = params.get("frame_range") or []
        export_path = str(params.get("export_path") or "")
        keyed = []
        missing = []
        if not controls and expression:
            controls = {{}}
        for plug, value in controls.items():
            node = str(plug).split(".", 1)[0]
            if not cmds.objExists(node):
                missing.append(str(plug))
                continue
            try:
                cmds.setAttr(str(plug), float(value))
                cmds.setKeyframe(str(plug))
                keyed.append({{"plug": str(plug), "value": value}})
            except Exception as exc:
                missing.append(str(plug) + ": " + str(exc))
        exported = False
        if export_path:
            try:
                selected = cmds.ls(selection=True) or []
                kwargs = {{"force": True, "type": "FBX export", "exportSelected": bool(selected)}}
                cmds.file(export_path, **kwargs)
                exported = True
            except Exception as exc:
                missing.append("export: " + str(exc))
        print(json.dumps({{"ok": not missing, "expression": expression, "frame_range": frame_range, "keyed": keyed, "export_path": export_path, "exported": exported, "warnings": missing}}))

    elif operation == "modeling.create_primitive":
        primitive = str(params.get("primitive_type") or "cube").lower()
        name = params.get("name") or primitive
        size = float(params.get("size", 1.0))
        commands = {{
            "cube": lambda: cmds.polyCube(name=name, width=size, height=size, depth=size),
            "sphere": lambda: cmds.polySphere(name=name, radius=size * 0.5),
            "cylinder": lambda: cmds.polyCylinder(name=name, radius=size * 0.5, height=size),
            "cone": lambda: cmds.polyCone(name=name, radius=size * 0.5, height=size),
            "plane": lambda: cmds.polyPlane(name=name, width=size, height=size),
            "torus": lambda: cmds.polyTorus(name=name, majorRadius=size * 0.5, minorRadius=size * 0.125),
        }}
        if primitive not in commands:
            raise RuntimeError("Unsupported primitive type: " + primitive)
        created = commands[primitive]()
        cmds.select(created[0], replace=True)
        print("Created Maya primitive: " + created[0])

    elif operation == "node.connect_attr":
        source = params.get("source_attr")
        dest = params.get("destination_attr")
        if not source or not dest:
            raise RuntimeError("source_attr and destination_attr are required")
        cmds.connectAttr(source, dest, force=bool(params.get("force", True)))
        print("Connected " + source + " -> " + dest)

    elif operation == "node.disconnect_attr":
        source = params.get("source_attr")
        dest = params.get("destination_attr")
        if not source or not dest:
            raise RuntimeError("source_attr and destination_attr are required")
        cmds.disconnectAttr(source, dest)
        print("Disconnected " + source + " -> " + dest)

    elif operation == "constraints.create":
        ctype = str(params.get("constraint_type") or "parent").lower()
        targets = _as_list(params.get("targets"))
        driven = params.get("driven")
        _require_objects(targets + [driven])
        commands = {{
            "parent": cmds.parentConstraint,
            "orient": cmds.orientConstraint,
            "point": cmds.pointConstraint,
            "scale": cmds.scaleConstraint,
            "aim": cmds.aimConstraint,
        }}
        if ctype not in commands:
            raise RuntimeError("Unsupported constraint type: " + ctype)
        result = commands[ctype](targets, driven, maintainOffset=bool(params.get("maintain_offset", True)))
        cmds.select(driven, replace=True)
        print("Created " + ctype + " constraint: " + str(result[0] if result else ""))

    elif operation == "material.create":
        name = params.get("material_name")
        if not name:
            raise RuntimeError("material_name is required")
        shader = params.get("shader_type") or "lambert"
        material = name if cmds.objExists(name) else cmds.shadingNode(shader, asShader=True, name=name)
        sg = _material_sg(material)
        color = _coerce_color(params.get("color"))
        if color is not None and cmds.attributeQuery("color", node=material, exists=True):
            cmds.setAttr(material + ".color", color[0], color[1], color[2], type="double3")
        print("Created Maya material: " + material + " shadingGroup=" + sg)

    elif operation == "material.assign":
        material = params.get("material_name")
        if not material or not cmds.objExists(material):
            raise RuntimeError("Material does not exist: " + str(material))
        objects = _as_list(params.get("objects")) or cmds.ls(selection=True)
        if not objects:
            raise RuntimeError("No objects selected or supplied for material assignment")
        _require_objects(objects)
        sg = _material_sg(material)
        cmds.sets(objects, edit=True, forceElement=sg)
        print("Assigned material " + material + " to " + str(objects))

    elif operation == "material.set_color":
        material = params.get("material_name")
        if not material or not cmds.objExists(material):
            raise RuntimeError("Material does not exist: " + str(material))
        color = _coerce_color(params.get("color"))
        if color is None:
            raise RuntimeError("color is required")
        cmds.setAttr(material + ".color", color[0], color[1], color[2], type="double3")
        print("Set material color " + material + " -> " + str(color))

    elif operation == "skin.bind":
        mesh = params.get("mesh")
        influences = _as_list(params.get("influences"))
        if params.get("to_selected") and (not mesh or not influences):
            selected = cmds.ls(selection=True) or []
            if len(selected) >= 2:
                mesh = selected[-1]
                influences = selected[:-1]
        _require_objects(influences + [mesh])
        cluster = cmds.skinCluster(
            influences,
            mesh,
            toSelectedBones=True,
            maximumInfluences=int(params.get("maximum_influences", 4)),
            dropoffRate=float(params.get("dropoff_rate", 4.0)),
        )
        print("Bound skinCluster: " + str(cluster[0] if cluster else ""))

    elif operation == "skin.add_influence":
        mesh = params.get("mesh")
        influence = params.get("influence")
        _require_objects([mesh, influence])
        cluster = _skin_cluster_for(mesh)
        cmds.skinCluster(cluster, edit=True, addInfluence=influence, weight=float(params.get("weight", 0.0)))
        print("Added influence " + influence + " to " + cluster)

    elif operation == "skin.remove_influence":
        mesh = params.get("mesh")
        influence = params.get("influence")
        _require_objects([mesh, influence])
        cluster = _skin_cluster_for(mesh)
        cmds.skinCluster(cluster, edit=True, removeInfluence=influence)
        print("Removed influence " + influence + " from " + cluster)

    elif operation == "skin.set_weights":
        mesh = params.get("mesh")
        influence = params.get("influence")
        weight = params.get("weight")
        _require_objects([mesh, influence])
        if weight is None:
            raise RuntimeError("weight is required")
        cluster = _skin_cluster_for(mesh)
        components = _as_list(params.get("components")) or cmds.ls(selection=True, flatten=True) or [mesh]
        cmds.skinPercent(cluster, components, transformValue=[(influence, float(weight))])
        print("Set skin weight " + str(weight) + " for " + influence + " on " + str(components))

    elif operation == "rigging.load_biped_template":
        from maya_tools.Rigging import rig_template
        result = rig_template.load_biped_rig_template(
            template_path=str(params.get("template_path") or rig_template.DEFAULT_BIPED_RIG_TEMPLATE),
            namespace=str(params.get("namespace") or ""),
            reference=bool(params.get("reference", False)),
            merge_namespaces_on_clash=bool(params.get("merge_namespaces_on_clash", False)),
        )
        print(json.dumps(result))

    elif operation == "rigging.create_rig":
        from maya_tools.Rigging.mocap import setup_hik
        from maya_tools.Rigging import create_rig
        root_joint = str(params.get("root_joint") or "")
        before_controls = set(cmds.ls("*ctrl*", type="transform") or [])
        before_nodes = set(cmds.ls() or [])
        cmds.undoInfo(openChunk=True, chunkName="Prompt Create Rig")
        try:
            body_joint_map, face_joint_map = setup_hik.create_rig_mapping(root_joint or None)
            if not body_joint_map:
                raise RuntimeError("No body joint mapping could be resolved from the current Maya scene.")
            result = create_rig.create_rig_from_mapping(body_joint_map, face_joint_map)
        finally:
            try:
                cmds.undoInfo(closeChunk=True)
            except Exception:
                pass
        after_controls = set(cmds.ls("*ctrl*", type="transform") or [])
        after_nodes = set(cmds.ls() or [])
        mapped_body = [
            {{"slot": key, "joint": value.get("joint") if isinstance(value, dict) else value}}
            for key, value in sorted((body_joint_map or {{}}).items())
        ]
        mapped_face_count = len(face_joint_map or {{}})
        created_controls = sorted(after_controls - before_controls)
        created_nodes = sorted(after_nodes - before_nodes)
        print(json.dumps({{
            "ok": True,
            "result": result,
            "root_joint": root_joint,
            "body_mapping_count": len(body_joint_map or {{}}),
            "face_mapping_count": mapped_face_count,
            "mapped_body_sample": mapped_body[:40],
            "created_control_count": len(created_controls),
            "created_controls": created_controls[:120],
            "created_node_count": len(created_nodes),
            "created_node_sample": created_nodes[:120],
        }}))

    elif operation == "script.run":
        code = str(params.get("code") or "")
        if not code.strip():
            raise RuntimeError("code is required")
        exec(code, {{"cmds": cmds, "om": om, "om2": om2, "json": json}})

    elif operation in {{"api.call", "tool.call"}}:
        function = params.get("function")
        if not function:
            raise RuntimeError("function is required")
        callable_obj = _import_callable(function)
        result = callable_obj(*_as_list(params.get("args")), **(params.get("kwargs") or {{}}))
        print(result)

    else:
        raise RuntimeError("Unsupported Maya generated operation: " + operation)
except Exception:
    traceback.print_exc()
    raise
"""


def _build_blender_operation_params(operation: str, text: str) -> dict[str, Any]:
    """
        Builds blender operation params.
    :param operation: operation
    :param text: text
    :return: result
    """
    params: dict[str, Any] = {}
    json_payload = _extract_json_tail(text)
    if json_payload:
        params.update(json_payload)

    if operation == "script.run":
        code_match = re.search(r"\b(?:code|script)\s*[:=]\s*(.+)$", text or "", re.IGNORECASE | re.DOTALL)
        if code_match:
            params["code"] = code_match.group(1).strip()
        elif "bpy." in (text or ""):
            params["code"] = (text or "")[(text or "").find("bpy."):]

    elif operation == "api.call":
        function = _extract_blender_function_path(text)
        if function:
            params["function"] = function
        args = _extract_arg_list(text)
        kwargs = _extract_kwargs(text)
        if args:
            params["args"] = args
        if kwargs:
            params["kwargs"] = kwargs

    elif operation == "navigation.frame_selection":
        match = re.search(r"\b(?:frame|focus|zoom)\s+(?:on\s+)?(.+)$", text or "", re.IGNORECASE)
        if match and "selected" not in match.group(1).lower() and "selection" not in match.group(1).lower():
            params["objects"] = _split_blender_names(match.group(1))

    elif operation == "scene.select":
        match = re.search(r"\b(?:select|highlight)\s+(.+)$", text or "", re.IGNORECASE)
        if match:
            params["objects"] = _split_blender_names(match.group(1))

    elif operation in {"material.create", "material.assign", "material.set_color"}:
        name_match = re.search(r"\b(?:material|shader|mat)\s+['\"]?([A-Za-z_][A-Za-z0-9_.-]*)['\"]?", text or "", re.IGNORECASE)
        called_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_.-]*)['\"]?", text or "", re.IGNORECASE)
        if name_match:
            params["material_name"] = name_match.group(1).rstrip(".,;:")
        if called_match:
            params["material_name"] = called_match.group(1).rstrip(".,;:")
        color = _extract_color(text)
        if color is not None:
            params["color"] = color
        if operation == "material.assign":
            object_match = re.search(r"\b(?:to|onto|on)\s+(.+)$", text or "", re.IGNORECASE)
            if object_match and "selection" not in object_match.group(1).lower():
                object_text = re.split(r"\s+in\s+Blender\b", object_match.group(1),
                                       maxsplit=1, flags=re.IGNORECASE)[0]
                params["objects"] = _split_blender_names(object_text.rstrip(".,;:"))

    return params


def _split_blender_names(raw: str) -> list[str]:
    """
        Split blender names.
    :param raw: raw
    :return: result
    """
    cleaned = re.sub(r"\b(objects?|meshes?|nodes?)\b", "", raw or "", flags=re.IGNORECASE)
    cleaned = cleaned.replace(" and ", ",")
    names: list[str] = []
    for token in re.split(r"[,\n]+|\s{2,}", cleaned):
        token = _strip_quotes(token.strip())
        if not token:
            continue
        if token.lower() in {"blender", "the", "to", "from", "with", "a", "an", "selected", "selection", "current"}:
            continue
        token = re.sub(r"^(?:to|on|onto|and)\s+", "", token, flags=re.IGNORECASE).strip()
        if token:
            names.append(token)
    if len(names) == 1 and " " in names[0]:
        maybe = [
            _strip_quotes(item)
            for item in re.split(r"\s+", names[0])
            if item.lower() not in {"to", "on", "onto", "and", "the"}
        ]
        if len(maybe) > 1:
            return maybe
    return names


def _extract_blender_function_path(text: str) -> str:
    """
        Extract blender function path.
    :param text: text
    :return: result
    """
    match = re.search(r"\b(bpy(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\b", text or "")
    return match.group(1) if match else ""


def blender_operation_code(operation: str, params: dict[str, Any]) -> str:
    """
        Generate reviewed Blender Python for built-in Tech Connector Blender operations.
    :param operation: operation
    :param params: list of params
    :return: result
    """
    params = dict(params or {})
    payload = json.dumps(params, default=str)
    return f"""
import importlib
import json
import traceback
from pathlib import Path

import bpy

params = json.loads({payload!r})
operation = {operation!r}

def _as_list(value):
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]

def _objects(names):
    result = []
    missing = []
    for name in _as_list(names):
        obj = bpy.data.objects.get(str(name))
        if obj:
            result.append(obj)
        else:
            missing.append(str(name))
    if missing:
        raise RuntimeError("Missing Blender object(s): " + ", ".join(missing))
    return result

def _selected_or_named(names):
    return _objects(names) if _as_list(names) else list(bpy.context.selected_objects)

def _coerce_color(value):
    if not value:
        return None
    if isinstance(value, str):
        named = {{
            "red": (1.0, 0.0, 0.0, 1.0), "green": (0.0, 1.0, 0.0, 1.0), "blue": (0.0, 0.0, 1.0, 1.0),
            "yellow": (1.0, 1.0, 0.0, 1.0), "orange": (1.0, 0.5, 0.0, 1.0), "purple": (0.5, 0.0, 1.0, 1.0),
            "black": (0.0, 0.0, 0.0, 1.0), "white": (1.0, 1.0, 1.0, 1.0), "gray": (0.5, 0.5, 0.5, 1.0), "grey": (0.5, 0.5, 0.5, 1.0),
        }}
        if value.lower() in named:
            return named[value.lower()]
    vals = list(value)
    if len(vals) < 3:
        raise RuntimeError("Color must contain at least three values")
    vals = [float(v) for v in vals[:4]]
    if any(v > 1.0 for v in vals[:3]):
        vals[:3] = [max(0.0, min(v / 255.0, 1.0)) for v in vals[:3]]
    if len(vals) == 3:
        vals.append(1.0)
    return tuple(vals[:4])

def _resolve_callable(path):
    if not path.startswith("bpy."):
        raise RuntimeError("Only bpy.* calls are supported by Blender api.call")
    obj = bpy
    for part in path.split(".")[1:]:
        obj = getattr(obj, part)
    if not callable(obj):
        raise RuntimeError(path + " is not callable")
    return obj

try:
    if operation == "script.run":
        code = params.get("code") or ""
        if not code.strip():
            raise RuntimeError("code is required")
        exec(code, {{"bpy": bpy}})
        print("Executed Blender script.")

    elif operation == "api.call":
        function = params.get("function") or ""
        callable_obj = _resolve_callable(function)
        result = callable_obj(*_as_list(params.get("args")), **(params.get("kwargs") or {{}}))
        print(result)

    elif operation == "navigation.frame_selection":
        objects = _objects(params.get("objects")) if _as_list(params.get("objects")) else list(bpy.context.selected_objects)
        if objects:
            bpy.ops.object.select_all(action="DESELECT")
            for obj in objects:
                obj.select_set(True)
            bpy.context.view_layer.objects.active = objects[-1]
        for area in bpy.context.screen.areas:
            if area.type == "VIEW_3D":
                with bpy.context.temp_override(area=area, region=next((r for r in area.regions if r.type == "WINDOW"), None)):
                    bpy.ops.view3d.view_selected(use_all_regions=False)
                break
        print("Framed Blender selection: " + str([obj.name for obj in bpy.context.selected_objects]))

    elif operation == "scene.select":
        objects = _objects(params.get("objects"))
        if not objects:
            raise RuntimeError("objects is required")
        if params.get("replace", True):
            bpy.ops.object.select_all(action="DESELECT")
        for obj in objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = objects[-1]
        print("Selected Blender objects: " + str([obj.name for obj in objects]))

    elif operation == "blender.scan_animation":
        actions = []
        if bool(params.get("include_actions", True)):
            for action in bpy.data.actions:
                actions.append({{"name": action.name, "frame_range": [float(action.frame_range[0]), float(action.frame_range[1])], "fcurve_count": len(action.fcurves)}})
        armatures = []
        for obj in bpy.data.objects:
            if obj.type == "ARMATURE":
                active_action = getattr(getattr(obj, "animation_data", None), "action", None)
                armatures.append({{"name": obj.name, "action": active_action.name if active_action else "", "scale": list(obj.scale)}})
        result = {{
            "ok": True,
            "armatures": armatures,
            "actions": actions,
            "selection": [obj.name for obj in bpy.context.selected_objects] if bool(params.get("include_selected", True)) else [],
            "frame_range": [int(bpy.context.scene.frame_start), int(bpy.context.scene.frame_end)],
            "unit_scale": float(bpy.context.scene.unit_settings.scale_length),
        }}
        print(json.dumps(result))

    elif operation == "blender.clean_animation":
        armature_name = str(params.get("armature") or "")
        action_name = str(params.get("action") or "")
        frame_range = params.get("frame_range") or []
        cleanup = params.get("cleanup") or []
        armature = bpy.data.objects.get(armature_name) if armature_name else bpy.context.object
        if armature is None:
            raise RuntimeError("No armature/object supplied or selected")
        action = bpy.data.actions.get(action_name) if action_name else getattr(getattr(armature, "animation_data", None), "action", None)
        if action is None:
            raise RuntimeError("No action supplied or active on armature/object")
        if frame_range and len(frame_range) >= 2:
            start, end = int(frame_range[0]), int(frame_range[1])
        else:
            start, end = int(action.frame_range[0]), int(action.frame_range[1])
        removed_keys = 0
        for fcurve in action.fcurves:
            points = list(fcurve.keyframe_points)
            for key in points:
                if key.co.x < start or key.co.x > end:
                    fcurve.keyframe_points.remove(key)
                    removed_keys += 1
            try:
                fcurve.update()
            except Exception:
                pass
        bpy.context.scene.frame_start = start
        bpy.context.scene.frame_end = end
        print(json.dumps({{"ok": True, "armature": armature.name, "action": action.name, "frame_range": [start, end], "cleanup": cleanup, "removed_keys": removed_keys}}))

    elif operation == "blender.export_fbx":
        output_path = str(params.get("output_path") or params.get("filepath") or "")
        if not output_path:
            raise RuntimeError("output_path is required")
        target = Path(output_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        selection = params.get("selection")
        settings = params.get("settings") or {{}}
        if selection:
            objects = _objects(selection)
            bpy.ops.object.select_all(action="DESELECT")
            for obj in objects:
                obj.select_set(True)
            bpy.context.view_layer.objects.active = objects[-1]
        if not bpy.context.selected_objects:
            raise RuntimeError("Blender FBX export resolved no selected objects")
        kwargs = {{
            "filepath": str(target),
            "use_selection": True,
            "axis_forward": settings.get("axis_forward", "-Y"),
            "axis_up": settings.get("axis_up", "Z"),
            "apply_unit_scale": bool(settings.get("apply_unit_scale", True)),
            "use_mesh_modifiers": True,
            "bake_anim": bool(settings.get("bake_animation", True)),
        }}
        status = bpy.ops.export_scene.fbx(**kwargs)
        if status is not None and "FINISHED" not in status:
            raise RuntimeError("Blender FBX export did not finish: " + str(status))
        if not target.is_file() or target.stat().st_size <= 0:
            raise RuntimeError("Blender FBX export produced no non-empty file: " + str(target))
        print(json.dumps({{"ok": True, "output_path": str(target), "file_bytes": target.stat().st_size, "settings": kwargs, "selected": [obj.name for obj in bpy.context.selected_objects]}}))

    elif operation == "modeling.create_primitive":
        primitive = str(params.get("primitive_type") or "cube").lower()
        name = params.get("name") or primitive
        location = params.get("location") or (0.0, 0.0, 0.0)
        scale = params.get("scale") or (1.0, 1.0, 1.0)
        ops = {{
            "cube": bpy.ops.mesh.primitive_cube_add,
            "sphere": bpy.ops.mesh.primitive_uv_sphere_add,
            "cylinder": bpy.ops.mesh.primitive_cylinder_add,
            "cone": bpy.ops.mesh.primitive_cone_add,
            "plane": bpy.ops.mesh.primitive_plane_add,
            "torus": bpy.ops.mesh.primitive_torus_add,
        }}
        if primitive not in ops:
            raise RuntimeError("Unsupported primitive type: " + primitive)
        ops[primitive](location=location)
        obj = bpy.context.object
        obj.name = name
        obj.scale = scale
        print("Created Blender primitive: " + obj.name)

    elif operation == "material.create":
        name = params.get("material_name")
        if not name:
            raise RuntimeError("material_name is required")
        mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
        mat.use_nodes = bool(params.get("use_nodes", True))
        color = _coerce_color(params.get("color"))
        if color is not None:
            mat.diffuse_color = color
            if mat.use_nodes:
                bsdf = mat.node_tree.nodes.get("Principled BSDF")
                if bsdf and "Base Color" in bsdf.inputs:
                    bsdf.inputs["Base Color"].default_value = color
        print("Created Blender material: " + mat.name)

    elif operation == "material.assign":
        name = params.get("material_name")
        mat = bpy.data.materials.get(str(name))
        if mat is None:
            raise RuntimeError("Material does not exist: " + str(name))
        objects = _selected_or_named(params.get("objects"))
        if not objects:
            raise RuntimeError("No objects selected or supplied for material assignment")
        for obj in objects:
            if hasattr(obj.data, "materials"):
                if mat.name not in [slot.name for slot in obj.data.materials]:
                    obj.data.materials.append(mat)
                obj.active_material = mat
        print("Assigned Blender material " + mat.name + " to " + str([obj.name for obj in objects]))

    elif operation == "material.set_color":
        name = params.get("material_name")
        mat = bpy.data.materials.get(str(name))
        if mat is None:
            raise RuntimeError("Material does not exist: " + str(name))
        color = _coerce_color(params.get("color"))
        if color is None:
            raise RuntimeError("color is required")
        mat.diffuse_color = color
        if mat.use_nodes:
            bsdf = mat.node_tree.nodes.get("Principled BSDF")
            if bsdf and "Base Color" in bsdf.inputs:
                bsdf.inputs["Base Color"].default_value = color
        print("Set Blender material color " + mat.name + " -> " + str(color))

    else:
        raise RuntimeError("Unsupported Blender generated operation: " + operation)
except Exception:
    traceback.print_exc()
    raise
"""
