# Production Joint Placement Pipeline

## Goal

Create a repeatable animation skeleton whose joints are anatomically plausible,
inside the character volume, compatible with the existing HumanIK map, and
explicitly marked for artist review when the input cannot support a reliable
automatic decision.

Automatic placement is not considered successful merely because joints were
created. Success means that topology, volume containment, hierarchy, pose, and
confidence checks all pass.

## Pipeline

1. **Mesh preflight**
   - Resolve the visible, non-intermediate mesh shape.
   - Record vertex/face/shell counts.
   - Detect boundary edges, non-manifold edges, and lamina faces.
   - Treat open, non-manifold, or multi-shell input as review-required.

2. **Multi-view anatomical proposal**
   - Capture calibrated front, left/right three-quarter, and side images. The
     three-quarter views disambiguate shoulder, thumb, knee, heel, and facial
     depth on stylized characters.
   - Detect normalized 2D anatomical landmarks with confidence per view.
   - Triangulate only landmarks supported by at least two calibrated rays and
     reject detections whose ray disagreement exceeds the project tolerance.
   - Read core joint world positions from the existing studio Maya template at
     `rig_template.DEFAULT_BIPED_RIG_TEMPLATE`.
   - Use the authored `.bps` bind-pose matrices directly from the Maya ASCII
     asset, without importing or referencing it into the working scene.
   - Scale that HIK-compatible template into the target mesh bounds.
   - Prefer accepted image landmarks over template/reference proposals.
   - Ignore unknown provider outputs and never let inference create arbitrary
     Maya nodes directly.

3. **Geometry refinement**
   - Intersect accelerated rays with the real world-space mesh.
   - Pair ordered surface crossings into solid intervals.
   - Recenter each proposal in cross-sections perpendicular to its expected
     bone direction: X/Z for vertical torso and leg chains, Y/Z for horizontal
     arm chains, and X/Y for forward-facing toe chains.
   - Alternate both section axes to converge toward the local medial region.
   - Project arms onto exact XY planes and legs/spine onto exact YZ planes.
   - Preserve or introduce a small elbow/knee prebend so two-bone IK never
     starts from a singular, perfectly straight chain.

4. **Independent containment**
   - Test each point using odd/even ray parity on X, Y, and Z.
   - Require a two-of-three majority to avoid vertex/edge grazing ambiguity.
   - If a proposal is outside, find the closest surface and test inward offsets
     along both normal directions and toward the character center.

5. **Skeleton construction**
   - Run `preview_biped_joint_placement` or
     `preview_selected_mesh_joint_placement` first for a non-destructive review.
   - Load or reuse the high-resolution Maya studio template, with 280 joints
     beneath `origin`.
   - Fit the solved anchors onto the authored hierarchy.
   - Uniformly scale secondary finger, face, and twist offsets before fitting
     the primary anchors, preserving authored orientations and hierarchy.
   - Treat the 12 separately rooted reverse-foot joints as high-resolution rig
     helpers and report them separately from the 280-joint skeleton count.
   - Record the applied template scale so repeated fitting is idempotent.
   - Store one preferred local bend axis on elbows, knees, spine joints, and
     every finger knuckle. Keep rotate channels unlocked for constraints,
     retargeting, and FK; preferred axes guide IK without damaging the bind rig.
   - Project each thumb and finger chain onto its strongest authored plane
     before assigning knuckle bend axes.
   - Generate HIK maps from the fitted studio root.

6. **QA result**
   - Return per-joint confidence, pose classification, planar deviation,
     topology facts, local clearance, anatomical-order issues, unverified joint
     names, and a `requires_review` flag.
   - `require_interior=True` converts unverified containment into a hard failure.
   - Approval locators are green for verified/high confidence, yellow for low
     confidence, and red when containment cannot be verified.

## ML contract

ML is a proposal provider, not the final authority. The shared
`multiview_landmark_service` accepts calibrated front, three-quarter, and side
captures, detects normalized 2D pivots, and triangulates mutually consistent
world-space XYZ positions. Each DCC supplies its capture and camera matrix; the
deterministic mesh solver performs final embedding and validation. Unknown,
single-view, low-confidence, and geometrically inconsistent detections are not
promoted to rig joints.

## Acceptance criteria

- Closed production meshes have no unverified joints.
- Open/non-manifold input is visibly marked for review.
- Repeated runs on unchanged geometry produce the same points.
- The output fills the required HumanIK slots.
- Production commits retain all 280 joints below `origin`; the 12 RFL helpers
  remain separately counted.
- Spine/neck/head order, hip/knee/ankle order, side assignment, lateral limb
  order, and minimum bone lengths pass anatomical validation.
- Arm, leg, and spine plane deviation is effectively zero; elbows and knees
  retain a nonzero prebend and explicit preferred bend-axis metadata.
- Existing public entry points and the proportional legacy solver remain usable.
- The hard-coded proportional table is an emergency fallback only; the studio
  skeleton asset is the normal source of anatomical proportions.

## Maya UI

The Full Rig Actions section exposes two separate operations:

- **Preview Joint Placement** creates guides and diagnostics only.
- **Fit Mapped Skeleton / Default Template** fits the hierarchy already defined
  by the active HumanIK Rig Mapping. Joint names, mapped spine count, parent
  relationships, fingers, and authored detail branches are preserved. When no
  usable mapping exists, it commits the default 280-joint hierarchy instead.
- **Capture Approved Baseline** stores the selected approved character in
  translation- and uniform-scale-invariant normalized coordinates.
- **Validate Selected Placement** compares a non-destructive proposal with one
  approved baseline.
- **Run Placement Regression Suite** launches mayapy asynchronously so every
  manifest scene is tested without modifying the artist's open scene.

## Regression acceptance

Golden cases live under `joint_placement_regression_cases/` and reference their mesh
scenes from `manifest.json`. Reports include mean/maximum normalized anchor
error, mean/maximum bone-length ratio error, chain-plane deviation, containment,
anatomical validation, and the 280+12 hierarchy counts. New solvers—including
ML landmark providers—must pass the same corpus before becoming the default.
The corpus includes generic, adult, child, elder, and stylized proportions;
production-drive cases are optional when that drive is not mounted. Physically
Z-up or lying meshes are rejected before any skeleton mutation unless an
explicit mapped coordinate frame is supplied.

## Approved studio reference atlas

`joint_placement_reference_atlas/` contains normalized full-hierarchy samples
captured from approved studio `_rig.ma` files. Topology transfer is opt-in via
`use_topology_reference=True`. It requires matching vertex and face counts plus
an exact polygon-connectivity fingerprint; matching counts alone never authorize
vertex-index transfer. When the fingerprint matches, the solver can transfer
approved positions and detail through corresponding vertices. For any other
mesh, placement uses mesh-volume fitting, normalized rig-proportion references,
and supported geometry-profile predictions instead. Both paths run containment,
plane, hierarchy, and anatomical validation.

Geometry-profile feature extraction can combine visible mesh shapes under the
selected body transform. Exact vertex-index transfer abstains when the
transform has multiple visible mesh shapes because their vertex indices are
not one shared surface; the placement solver then uses its non-topology mesh
fitters.

The profile learner in `joint_placement_ml.py` is trained from the same
approved rig corpus and from later artist-approved captures. It fits separate
models for spine, shoulders, upper arms, forearms, hands, and face anchors,
evaluates them
with rig-family holdouts against the shape-neighbor baseline, and enables each
region only when its mean and worst-case errors pass the acceptance gates.
Predictions outside the approved profile range abstain and leave placement to
the atlas/mesh-fit solver. **Capture Approved Baseline** writes the new sample,
re-trains a candidate, and records before/after metrics in
`training_history.json`; it activates the candidate only when it improves the
overall holdout and does not regress an already-active region. The topology
atlas remains a separate high-confidence path for matching production rigs.

For production meshes that share the studio's vertex-index topology, the
learner also samples a deterministic set of mesh vertices as geometric
landmarks and trains separate region models directly from those normalized
surface positions. Those predictions require the exact connectivity fingerprint
and the learned shape-support range. On different topologies the landmark model
abstains; the topology-independent profile learner and mesh-fit placement remain
available. New approved captures store both a connectivity fingerprint and the
same label-independent vertex samples, so new topology families can gain their
own correspondence models as the approved corpus grows.

Run `joint_placement_reference_builder.py` with Maya's `mayapy` to regenerate
the atlas from approved source rigs. Source scenes are opened read-only; the
runtime solver uses only the checked-in normalized JSON data and does not need
the production drive mounted.

## Corrective and MetaHuman-style hierarchies

Mapped placement derives the character side/up/depth axes from the Hips, Head,
Left Hand, and Right Hand mappings. This supports characters whose physical
up-axis differs from Maya's scene preference, including the local MetaHuman
sample whose body is physically Z-up in a Y-up scene.

For a detected MetaHuman-style bind hierarchy:

- twist joints retain their authored fraction along the newly fitted core bone;
- `*_correctiveRoot_*` joints are colocated with their driver joint;
- `*_twistCor_*` joints are colocated with their authored twist parent;
- named body and finger surface correctives are projected to the selected body
  mesh surface;
- joint names, hierarchy, and joint orientation values are not changed;
- `FACIAL_*` DNA joints and `_drv` duplicates are protected;
- locked or driven corrective translations are reported and skipped. Disable or
  remove RigLogic/RBF systems in neutral-pose editing mode before rerunning when
  those joints must be repositioned.

Mapped fitting performs this editability check before changing any joint. If a
body corrective or twist is still driven, the fit is rejected with the affected
joint names so an assembled MetaHuman cannot be left partially updated.

Every detected corrective is audited after dependency-graph evaluation. The
placement report stored on the skeleton root records detected and verified
totals, custom/unclassified corrective nodes, driven nodes that could not be
verified, and exact relationship errors. Editable surface correctives are
projected exactly; driven RBF correctives are accepted only when their evaluated
neutral positions remain inside a small character-scale surface envelope.
Authored twist fractions are audited separately so a driven twist that failed to
follow a resized limb cannot be mistaken for a corrective-placement failure.

This follows Epic's separation between automatically placed surface joints,
volume joints that require inspection, and protected DNA/body connection joints.
Facial neutral-joint updates must continue through the DNA/MetaHuman for Maya
workflow rather than body-mesh projection.

## References

- Baran and Popovic, *Automatic Rigging and Animation of 3D Characters*, ACM
  Transactions on Graphics 26(3), 2007.
- Xu et al., *RigNet: Neural Rigging for Articulated Characters*, ACM
  Transactions on Graphics 39(4), 2020.
- Autodesk Maya Python API 2.0, `MFnMesh.allIntersections` and cached mesh
  intersection accelerators.
- Epic Games, *MetaHuman DNA, Rig Definition, and Rig Operation*.
- Epic Games, *MetaHuman Stylized Character - Body Rig Editing*.
