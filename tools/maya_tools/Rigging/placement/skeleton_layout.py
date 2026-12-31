"""Biped proportions, HIK slots, joint labels and placement results."""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Tuple
from maya_tools.Rigging import rig_template


Vector3 = Tuple[float, float, float]
GENERATED_ATTR = "autoJointPlacerGenerated"
POSE_ATTR = "autoJointPlacerPose"
POSE_ANGLE_ATTR = "autoJointPlacerPoseAngle"
TEMPLATE_SCALE_ATTR = "autoJointPlacerTemplateScale"
RFL_SCALE_ATTR = "autoJointPlacerReverseFootScale"
RFL_SNAP_STAGE_ATTR = "autoJointPlacerReverseFootSnapStage"
PELVIS_RIDGE_STAGE_ATTR = "autoJointPlacerPelvisRidgeStage"
PELVIS_RIDGE_LIFT_ATTR = "autoJointPlacerPelvisRidgeLift"
PELVIS_RIDGE_THIGH_INSET_ATTR = "autoJointPlacerThighInset"
TEMPLATE_SOURCE_ATTR = "autoJointPlacerTemplateSource"
PLACEMENT_MESH_ATTR = "autoJointPlacerSourceMesh"
PLACEMENT_MESH_MESSAGE_ATTR = "autoJointPlacerSourceMeshMessage"
PLACEMENT_MESH_SIGNATURE_ATTR = "autoJointPlacerSourceMeshSignature"
BEND_AXIS_ATTR = "autoJointPlacerBendAxis"
BEND_PLANE_ATTR = "autoJointPlacerBendPlane"
TEMPLATE_KNEE_BEND_AXIS_ATTR = "autoJointPlacerTemplateKneeBendAxis"
STUDIO_TEMPLATE_KNEE_BEND_AXIS = "y"
BEND_POLICY_ATTR = "autoJointPlacerBendPolicy"
DETAIL_REPORT_ATTR = "autoJointPlacerDetailReport"
HAND_FIT_REPORT_ATTR = "autoJointPlacerHandFitReport"
STUDIO_VOLUME_REPORT_ATTR = "autoJointPlacerStudioVolumeReport"
REFERENCE_ATLAS_ATTR = "autoJointPlacerReferenceAtlas"
PLANAR_TOLERANCE = 0.001
STUDIO_CLAVICLE_LIFT_HEIGHT_RATIO = 0.006
STUDIO_KNEE_DROP_HEIGHT_RATIO = 0.009
STUDIO_FOOT_OUTWARD_HEIGHT_RATIO = 0.008
STUDIO_PELVIS_RIDGE_LIFT_HEIGHT_RATIO = 0.015
STUDIO_WRIST_DORSAL_FRACTION = 2.0 / 3.0
STUDIO_KNEE_PREFERRED_FLEXION_DEGREES = 8.0
# Reference/volume fitting already places the femoral heads at the hip
# sockets. A second medial inset put them inside the pelvis.
STUDIO_THIGH_INSET_HEIGHT_RATIO = 0.0
DEFAULT_PLACEMENT_TEMPLATE = rig_template.DEFAULT_BIPED_RIG_TEMPLATE
DEFAULT_SKIN_WEIGHT_DIR = "C:/temp/weights"

@dataclass(frozen=True)
class PlacementFrame:
    """Permutation/sign frame mapping a character into logical X/Y/Z space."""
    side_axis: int = 0
    up_axis: int = 1
    depth_axis: int = 2
    side_sign: float = 1.0
    up_sign: float = 1.0
    depth_sign: float = 1.0

    def world_to_logical(self, point: Vector3) -> Vector3:
        return (
            float(point[self.side_axis]) * self.side_sign,
            float(point[self.up_axis]) * self.up_sign,
            float(point[self.depth_axis]) * self.depth_sign,
        )

    def logical_to_world(self, point: Vector3) -> Vector3:
        result = [0.0, 0.0, 0.0]
        result[self.side_axis] = float(point[0]) * self.side_sign
        result[self.up_axis] = float(point[1]) * self.up_sign
        result[self.depth_axis] = float(point[2]) * self.depth_sign
        return tuple(result)

    def world_axis(self, logical_axis: str) -> str:
        index = {"x": self.side_axis, "y": self.up_axis, "z": self.depth_axis}[logical_axis]
        return "xyz"[index]

    def world_index(self, logical_axis: str) -> int:
        return {"x": self.side_axis, "y": self.up_axis, "z": self.depth_axis}[logical_axis]

    def world_normal(self, logical_axis: str) -> Vector3:
        result = [0.0, 0.0, 0.0]
        index = self.world_index(logical_axis)
        sign = {"x": self.side_sign, "y": self.up_sign, "z": self.depth_sign}[logical_axis]
        result[index] = sign
        return tuple(result)


@dataclass
class PlacementResult:
    root_joint: str
    body_joint_map: dict
    face_joint_map: dict
    points: Dict[str, Vector3]
    confidence: Dict[str, float]
    pose_type: str = "unknown"
    pose_angle_degrees: float = 0.0
    planar_deviation: Dict[str, float] = field(default_factory=dict)
    method: str = "production_hybrid"
    template_path: str = ""
    geometry_report: Dict[str, object] = field(default_factory=dict)
    outside_joints: List[str] = field(default_factory=list)
    anatomical_issues: List[str] = field(default_factory=list)
    clearance: Dict[str, float] = field(default_factory=dict)
    template_joint_count: int = 0
    reverse_foot_joint_count: int = 0
    requires_review: bool = False
    detail_placement_report: Dict[str, object] = field(default_factory=dict)


@dataclass
class PlacementPreview:
    mesh: str
    points: Dict[str, Vector3]
    confidence: Dict[str, float]
    clearance: Dict[str, float]
    geometry_report: Dict[str, object]
    outside_joints: List[str]
    anatomical_issues: List[str]
    pose_type: str
    pose_angle_degrees: float
    planar_deviation: Dict[str, float]
    method: str
    template_path: str
    requires_review: bool
    guides: List[str] = field(default_factory=list)


@dataclass
class MeshPlacementReport:
    mesh: str
    vertex_count: int
    face_count: int
    shell_count: int
    boundary_edge_count: int
    non_manifold_edge_count: int
    lamina_face_count: int

    @property
    def is_closed_manifold(self) -> bool:
        return (
            self.shell_count == 1
            and self.boundary_edge_count == 0
            and self.non_manifold_edge_count == 0
            and self.lamina_face_count == 0
        )

    def as_dict(self) -> Dict[str, object]:
        return {
            "mesh": self.mesh,
            "vertex_count": self.vertex_count,
            "face_count": self.face_count,
            "shell_count": self.shell_count,
            "boundary_edge_count": self.boundary_edge_count,
            "non_manifold_edge_count": self.non_manifold_edge_count,
            "lamina_face_count": self.lamina_face_count,
            "is_closed_manifold": self.is_closed_manifold,
        }


# Proportional fallback template.
# Values are normalized against the mesh bounding box:
#   x: -0.5 left side of bbox to +0.5 right side of bbox
#   y:  0.0 bottom to 1.0 top
#   z: -0.5 back to +0.5 front
# This is deliberately simple and predictable. Later solvers can override
# individual entries with cross-section or landmark results.
BIPED_PROPORTIONS: Dict[str, Vector3] = {
    "origin": (0.0, 0.50, 0.0),
    "pelvis": (0.0, 0.48, 0.0),

    "spine_01": (0.0, 0.56, 0.0),
    "spine_02": (0.0, 0.64, 0.0),
    "spine_03": (0.0, 0.72, 0.0),
    "spine_04": (0.0, 0.78, 0.0),

    "neck": (0.0, 0.86, 0.0),
    "head": (0.0, 0.93, 0.0),
    "head_tip": (0.0, 0.99, 0.0),

    "l_clavicle": (0.13, 0.80, 0.0),
    "l_upperarm": (0.25, 0.78, 0.0),
    "l_lowerarm": (0.42, 0.69, 0.0),
    "l_hand": (0.56, 0.61, 0.0),
    "l_hand_tip": (0.63, 0.59, 0.0),

    "r_clavicle": (-0.13, 0.80, 0.0),
    "r_upperarm": (-0.25, 0.78, 0.0),
    "r_lowerarm": (-0.42, 0.69, 0.0),
    "r_hand": (-0.56, 0.61, 0.0),
    "r_hand_tip": (-0.63, 0.59, 0.0),

    "l_thigh": (0.13, 0.46, 0.0),
    "l_knee": (0.13, 0.27, 0.02),
    "l_ankle": (0.13, 0.08, 0.0),
    "l_toe": (0.13, 0.035, 0.18),
    "l_toeTip": (0.13, 0.03, 0.28),

    "r_thigh": (-0.13, 0.46, 0.0),
    "r_knee": (-0.13, 0.27, 0.02),
    "r_ankle": (-0.13, 0.08, 0.0),
    "r_toe": (-0.13, 0.035, 0.18),
    "r_toeTip": (-0.13, 0.03, 0.28),
}


PARENT_MAP = {
    "pelvis": "origin",
    "spine_01": "pelvis",
    "spine_02": "spine_01",
    "spine_03": "spine_02",
    "spine_04": "spine_03",
    "neck": "spine_04",
    "head": "neck",
    "head_tip": "head",

    "l_clavicle": "spine_04",
    "l_upperarm": "l_clavicle",
    "l_lowerarm": "l_upperarm",
    "l_hand": "l_lowerarm",
    "l_hand_tip": "l_hand",

    "r_clavicle": "spine_04",
    "r_upperarm": "r_clavicle",
    "r_lowerarm": "r_upperarm",
    "r_hand": "r_lowerarm",
    "r_hand_tip": "r_hand",

    "l_thigh": "pelvis",
    "l_knee": "l_thigh",
    "l_ankle": "l_knee",
    "l_toe": "l_ankle",
    "l_toeTip": "l_toe",

    "r_thigh": "pelvis",
    "r_knee": "r_thigh",
    "r_ankle": "r_knee",
    "r_toe": "r_ankle",
    "r_toeTip": "r_toe",
}


BUILD_ORDER = [
    "origin",
    "pelvis",
    "spine_01", "spine_02", "spine_03", "spine_04", "neck", "head", "head_tip",
    "l_clavicle", "l_upperarm", "l_lowerarm", "l_hand", "l_hand_tip",
    "r_clavicle", "r_upperarm", "r_lowerarm", "r_hand", "r_hand_tip",
    "l_thigh", "l_knee", "l_ankle", "l_toe", "l_toeTip",
    "r_thigh", "r_knee", "r_ankle", "r_toe", "r_toeTip",
]


TEMPLATE_CORE_JOINTS = {
    "origin": "origin",
    "pelvis": "pelvis",
    "spine_01": "spine1",
    "spine_02": "spine3",
    "spine_03": "spine5",
    "spine_04": "spine5_Tip",
    "neck": "neck1",
    "head": "head1",
    "head_tip": "head1_Tip",
    "l_clavicle": "l_clavicle",
    "l_upperarm": "l_upperarm",
    "l_lowerarm": "l_lowerarm",
    "l_hand": "l_hand",
    "l_hand_tip": "l_handTip",
    "r_clavicle": "r_clavicle",
    "r_upperarm": "r_upperarm",
    "r_lowerarm": "r_lowerarm",
    "r_hand": "r_hand",
    "r_hand_tip": "r_handTip",
    "l_thigh": "l_thigh",
    "l_knee": "l_knee",
    "l_ankle": "l_ankle",
    "l_toe": "l_toe",
    "l_toeTip": "l_toeTip",
    "r_thigh": "r_thigh",
    "r_knee": "r_knee",
    "r_ankle": "r_ankle",
    "r_toe": "r_toe",
    "r_toeTip": "r_toeTip",
}

HIGH_RES_TEMPLATE_SIGNATURE = (
    "l_upperarm1_twist",
    "r_thigh_twist1",
    "l_pinky_01",
    "r_thumb_04",
    "jaw",
    "l_eye",
    "r_eye",
)

# Internal head pivots are too far from the skin for a local surface-affine
# solve.  The same production topology is used by the approved references, so
# these joints are fitted from a robust proportional consensus instead.  This
# also covers tongue and teeth geometry that is welded into the single body
# mesh rather than exposed as separately named mesh transforms.
INTERNAL_HEAD_REFERENCE_JOINTS = (
    # These pivots sit inside continuous torso volumes. A local affine fit to
    # nearby skin vertices can extrapolate dramatically in Y (the spine1
    # failure seen on recent fits); preserve the approved mesh-relative
    # landmarks instead and let the target mesh bounds provide scale.
    "pelvis",
    "spine1",
    "spine3",
    "spine5",
    "spine5_Tip",
    "neck1",
    "neck2",
    "head1",
    "head1_Tip",
    "jaw",
    "jaw_Tip",
    "upper_teeth",
    "lower_teeth",
    "tongue1",
    "tongue2",
    "tongue3",
    "tongue4",
)
REFERENCE_TOE_JOINTS = (
    "l_toe",
    "l_toeTip",
    "r_toe",
    "r_toeTip",
)

STUDIO_LEG_MIRROR_SUFFIXES = (
    "thigh",
    "thigh_twist1", "thigh_twist2", "thigh_twist3", "thigh_twist4",
    "knee",
    "knee_twist1", "knee_twist2", "knee_twist3",
    "ankle", "toe", "toeTip",
    "heel_RFL", "toeTip_RFL", "toe_RFL", "ankle_RFL",
)

# ``origin`` is a rig-space reference pivot, not a deform joint.  Industry
# biped rigs keep it on the floor beneath the pelvis, which intentionally puts
# it between the feet and therefore outside the character volume.
NON_DEFORM_PLACEMENT_ROLES = frozenset(("origin",))

HIK_CORE_PLACEMENT_SLOTS = {
    "Reference": "origin",
    "Hips": "pelvis",
    "Neck": "neck",
    "Head": "head",
    "LeftShoulder": "l_clavicle",
    "LeftArm": "l_upperarm",
    "LeftForeArm": "l_lowerarm",
    "LeftHand": "l_hand",
    "RightShoulder": "r_clavicle",
    "RightArm": "r_upperarm",
    "RightForeArm": "r_lowerarm",
    "RightHand": "r_hand",
    "LeftUpLeg": "l_thigh",
    "LeftLeg": "l_knee",
    "LeftFoot": "l_ankle",
    "LeftToeBase": "l_toe",
    "RightUpLeg": "r_thigh",
    "RightLeg": "r_knee",
    "RightFoot": "r_ankle",
    "RightToeBase": "r_toe",
}

REQUIRED_MAPPED_PLACEMENT_SLOTS = (
    "Hips", "Spine", "Neck", "Head",
    "LeftArm", "LeftForeArm", "LeftHand",
    "RightArm", "RightForeArm", "RightHand",
    "LeftUpLeg", "LeftLeg", "LeftFoot",
    "RightUpLeg", "RightLeg", "RightFoot",
)


# Cross-sections are taken perpendicular to the expected local bone direction.
# This preserves the longitudinal position of a proposal while moving its pivot
# toward the local medial region of the mesh.
PLACEMENT_SECTION_AXES = {
    "origin": ("x", "z"),
    "pelvis": ("x", "z"),
    "spine_01": ("x", "z"),
    "spine_02": ("x", "z"),
    "spine_03": ("x", "z"),
    "spine_04": ("x", "z"),
    "neck": ("x", "z"),
    "head": ("x", "z"),
    "head_tip": ("x", "z"),
    "l_clavicle": ("z",),
    # At the humeral head, a world-up ray crosses the deltoid and torso as one
    # broad interval; its midpoint is the armpit, not the shoulder pivot. Keep
    # the anatomically fitted height and solve only mesh depth here.
    "l_upperarm": ("z",),
    "l_lowerarm": ("y", "z"),
    "l_hand": ("y", "z"),
    "l_hand_tip": ("y", "z"),
    "r_clavicle": ("z",),
    "r_upperarm": ("z",),
    "r_lowerarm": ("y", "z"),
    "r_hand": ("y", "z"),
    "r_hand_tip": ("y", "z"),
    "l_thigh": ("x", "z"),
    "l_knee": ("x", "z"),
    "l_ankle": ("x", "z"),
    "r_thigh": ("x", "z"),
    "r_knee": ("x", "z"),
    "r_ankle": ("x", "z"),
    # Preserve authored foot height and forward position. A world-up ray at a
    # toe proposal can intersect the shin or torso and incorrectly choose that
    # remote volume; lateral centering is local and safe here.
    "l_toe": ("x",),
    "l_toeTip": ("x",),
    "r_toe": ("x",),
    "r_toeTip": ("x",),
}
