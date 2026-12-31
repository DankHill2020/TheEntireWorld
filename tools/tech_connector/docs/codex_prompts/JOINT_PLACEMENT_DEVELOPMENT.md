# Tech Connector: Continue Joint Placement Development and Python Code Cleanup

[Go to Section 11, Manual Anatomical Adjustment Rig](#11-manual-anatomical-adjustment-rig) · [Bidirectional symmetry](#bidirectional-symmetrical-adjustment) · [HIK UI placement](#ui-integration)

## 1. Local Development Environment

Work exclusively with the actual local project located at:

C:\depot\tools

The primary rigging directory is:

C:\depot\tools\maya_tools\Rigging\

Before making changes:

- Verify that the local tools directory is accessible.
- Confirm the absolute paths of the files being inspected and modified.
- Read existing AGENTS.md files and project-specific development instructions.
- Inspect the current implementation, dependencies, reference data, and development history available locally.
- Identify existing uncommitted changes and preserve them.
- Respect existing Perforce checkout and file-permission workflows.

DO NOT:

- Use GitHub as a substitute for the local repository.
- Use previously uploaded files, ChatGPT Library files, archived ZIP files, or cached versions from previous conversations.
- Assume previous implementations accurately represent the current source.
- Create a separate implementation outside the existing project.
- Replace current files with older versions.
- Require Maya to be open to begin development.

If the local directory is unavailable, report the actual execution environment and filesystem diagnostics before proceeding. Do not silently substitute another source.

Use standalone or disposable copies for all scene edits. Leave the artist's open Maya scene untouched. If read-only live verification is needed, use Tech Connector's registered Maya bridge and verify the session and scene first. Proceed with source-level development, numerical testing, and offline regression testing independently.

You have authorization to inspect, modify, refactor, and test the local project within the scope of this task. Do not repeatedly request confirmation for routine development operations.

---

# PART I: PRIMARY TASK — JOINT PLACEMENT DEVELOPMENT

## 2. Project Objective

Continue development of our existing Maya Joint Placer and anatomical skeleton-fitting pipeline.

The objective is to create a reliable, deterministic, generalized, topology-aware joint placement system that progressively learns from approved production skeletons and meshes while preserving our established production orientation standards.

This is an existing production system.

Previous attempts to replace the fitting pipeline with simplified hierarchical implementations introduced significant regressions. Inspect and understand the working implementation before restructuring it.

Preserve successful functionality and improve the underlying architecture incrementally.

The Python cleanup requirements in Part II apply throughout this work. Joint placement remains the primary development task.

## 3. Inspect the Existing Pipeline

Locate and inspect the current versions of:

- joint_placer.py
- mocap/hik_ui.py
- mocap/setup_hik.py
- joint_placement_ml.py
- joint_placement_topology.py
- joint_placement_reference_builder.py
- joint_placement_regression.py
- joint_placement_regression_runner.py
- train_existing_references.py
- skeleton_detection.py
- mapping_utils.py
- rig_template.py
- create_rig_core.py
- undo_utils.py
- temp_cleanup.py
- JOINT_PLACEMENT_PIPELINE.md
- Existing joint placement reference atlas directories
- Existing approved reference JSON files
- Training registries, training history, and trained models
- Relevant rig-building modules and shared utilities

Locate additional dependencies as necessary.

Trace the complete execution path beginning with the HIK UI's Fit Mapped Skeleton action and ending with final placement validation.

Establish an accurate execution and dependency map identifying:

- Where mappings are resolved.
- Where geometry is analyzed.
- Where reference data is selected.
- Where ML inference occurs.
- Where initial joint positions are established.
- Which functions subsequently overwrite those positions.
- Which functions restore previous or reference positions.
- Which functions unintentionally move descendants.
- Which functions establish final orientation.
- Which operations repeat unnecessarily.
- Which operations are responsible for the majority of execution time.

Pay particular attention to fit_studio_template_skeleton(), which has accumulated numerous overlapping fitting, restoration, orientation, and correction passes.

Establish baseline regression measurements before making behavioral changes.

Do not enable any previously disabled experimental hierarchical solver without sufficient regression coverage.

## 4. Complete Centralized Joint Mapping

The latest development work began integrating centralized joint mapping. Verify its actual current state.

Mapping priority must be:

1. Explicit body and face mappings supplied by the existing HIK UI.
2. If no mapping is supplied, use the existing mapping creation functionality in setup_hik.py.

The previous implementation exposed setup_hik.create_rig_mapping(), returning body and face mapping dictionaries. Verify the current API before using it.

Do not duplicate existing mapping definitions inside joint_placer.py.

Requirements:

- Resolve joint mappings once per fitting operation.
- Preserve manual user assignments.
- Support arbitrary joint naming conventions.
- Support namespaces and nested namespaces.
- Support full Maya DAG paths.
- Resolve duplicate short names safely.
- Restrict joint resolution to the intended skeleton hierarchy.
- Separate anatomical identifiers from actual scene node names.
- Centralize additional anatomical roles within the existing mapping system.
- Report missing required mappings explicitly.
- Handle missing optional joints gracefully.
- Avoid repeated Maya scene queries for previously resolved mappings.
- Never rename scene joints to satisfy solver assumptions.

Apply the resolved mapping consistently throughout:

- Body placement
- Facial placement
- Finger placement
- Joint orientation
- Twist-joint placement
- Topology transfer
- Reference selection
- ML inference
- Diagnostics
- Validation
- Regression testing
- Selected-joint placement

An explicit mapping must not automatically select the generic fitting pipeline.

Mapping resolution and fitting strategy are separate responsibilities.

The specialized studio fitting pipeline must remain available when using explicit UI mappings.

Investigate potential mapping issues involving:

- Finger detection using namespaced joint names.
- Thumb and metacarpal indexing.
- Facial mappings returning unqualified node names.
- UI mappings being overwritten by automatic detection.
- Selected-joint operations comparing full DAG paths against dictionaries keyed by short names.
- Repeated automatic mapping before and after fitting.

Confirm each issue against the current local source before modifying it.

## 5. Establish Deterministic Joint Placement Ownership

One recurring issue is that anatomically corrected joint positions are subsequently overwritten by topology restoration, procedural corrections, or orientation operations.

Establish a clear distinction between:

- Initial reference predictions.
- Topology-transferred positions.
- ML-predicted positions.
- Procedural anatomical proposals.
- Artist-authored guide positions.
- Accepted anatomical positions.
- Final authoritative positions.
- Final orientation frames.

Once an anatomical position has been accepted, subsequent operations must respect that position unless a documented anatomical or rigging constraint explicitly requires a change.

Orientation operations must preserve accepted world-space joint positions.

When modifying parent joints, preserve the intended world-space positions and orientations of descendants.

Avoid repeatedly detaching, reparenting, restoring, and reorienting entire hierarchies where a more reliable existing method is available.

Add meaningful diagnostics identifying:

- Anatomical role.
- Actual Maya node.
- Initial prediction.
- Selected reference.
- Accepted position.
- Final position.
- Positional drift.
- Orientation drift.
- Stage responsible for any unexpected modification.

Do not conceal regressions by repeatedly refreshing validation baselines after unintended positional changes.

Do not simply restore all positions at the end of the fitting operation.

Correct ownership and execution order at the source.

## 6. Approved Reference and Topology Transfer

Several production characters share similar or identical topology, including Juice, Coolaid, Omari, and BlackThought.

BlackThought previously required substantially more procedural corrections than other characters. Investigate why using the actual local reference data.

Verify:

- Vertex counts.
- Face counts.
- Vertex indexing.
- Connectivity fingerprints.
- Reference mesh selection.
- Joint-to-vertex associations.
- Local deformation between reference and target geometry.
- Bind-pose differences.
- Reference availability.
- Reference approval status.
- Whether topology predictions are overwritten later.

Previous logs indicated that certain finger chains were selecting:

studio_coolaid_rig_default_bind_preplacer_20261023

Instead of:

studio_coolaid_rig_default_bind_approved_20261023

Investigate this immediately.

Approved production skeletons must provide the authoritative anatomical training targets.

Preplacer, experimental, generated, rejected, and unapproved skeletons must never override approved targets merely because they receive a better geometric similarity score.

Preplacer data can be useful as model input or comparison data when correctly paired with approved output.

Centralize reference approval validation so the topology solver, ML trainer, atlas builder, and reference-ranking functions follow the same policy.

Support existing legitimate legacy approved references without incorrectly promoting unapproved records.

Evaluate local anatomical similarity independently of global body proportions.

For example, a reference with the closest overall body proportions may not provide the best hand, pelvic, shoulder, or facial correspondence.

Maintain coherent regional reference selection where appropriate.

Avoid character-specific hardcoded offsets.

## 7. Anatomical Placement Improvements

### Pelvis, HipSwing, and Thighs

The pelvis has repeatedly been positioned too low, while the thigh joints have sometimes been placed too far inward.

Investigate:

- Pelvic volume.
- Femoral head articulation.
- Approved pelvic topology.
- Hip socket correspondence.
- Pelvis-to-spine relationships.
- Pelvis-to-HipSwing relationships.
- Repeated medial thigh adjustments.
- Operations that overwrite accepted pelvic positions.

Establish the pelvis independently of the average thigh height.

Establish each femoral head independently using anatomical evidence.

Do not force the pelvis, HipSwing, and both thighs onto the same height unless supported by the actual approved anatomy and production rig requirements.

A previously observed spine1 height was approximately where I expected the pelvis to be on BlackThought. Treat this as a diagnostic observation, never a universal placement rule.

Inspect existing production validation requirements before changing any established relationship.

### Shoulders and Clavicles

The upper-arm articulation has frequently been positioned too low.

Determine the humeral head location using:

- Local shoulder topology.
- Approved reference correspondence.
- Shoulder volume.
- Clavicle relationships.
- The relationship between the upper arm and torso.

Do not automatically move the clavicle root when correcting the upper-arm articulation.

Preserve valid elbow and wrist positions.

Recompute dependent twist and orientation frames only when necessary.

### Neck and Head

Head1 should be placed at the anatomical skull-base articulation.

Use:

- Approved skull-base correspondence.
- Local head and neck geometry.
- Cervical anatomy.
- Existing production reference positions.

Avoid deriving Head1 solely from overall body height, fixed facial proportions, or evenly distributed neck segments.

Neck2 should accommodate the accepted Head1 position.

Do not move Head1 and its entire descendant hierarchy merely to satisfy an orientation constraint.

Preserve accepted eye centers, eyelid roots, jaw pivots, and facial landmarks during neck and head orientation.

### Fingers and Metacarpals

Finger placement has repeatedly regressed between fitting runs.

Requirements:

- Resolve all digit chains through centralized mapping.
- Use approved topology correspondence.
- Analyze local finger cross-sections.
- Derive articulation from actual anatomy.
- Preserve appropriate dorsal positioning where supported by approved references.
- Avoid exaggerated knuckle peaks.
- Preserve appropriate bind-pose planarity.
- Maintain coherent segment lengths.
- Preserve valid fingertip positions.
- Handle thumbs independently.
- Correct metacarpal placement, particularly ring and pinky metacarpals.
- Prevent subsequent restoration passes from undoing accepted finger corrections.
- Preserve the existing production finger hinge conventions.

Do not assume differences between previously exported FBX files represent manual corrections.

The previously discussed manual adjustments were made to the left brow orientations. Arm and finger differences between those exports were generated by different fitting runs.

### Facial Joint Placement

Investigate the previously observed floating facial joints and inconsistent depth placement.

Inspect the actual projection and reference-transfer implementations before determining the cause.

Ensure appropriate anatomical methods are used for:

- Brows
- Forehead
- Eyelids
- Eye pivots
- Under-eye joints
- Cheeks
- Nose and nostrils
- Upper and lower lips
- Mouth corners
- Jaw
- Chin
- Tongue
- Teeth

Requirements:

- Use the actual facial mesh as the appropriate surface authority.
- Distinguish external feature geometry from underlying skin geometry.
- Avoid projecting facial joints onto hair, eyelashes, unrelated geometry, or disconnected shells.
- Use local facial geometry and anatomical coordinate frames where appropriate.
- Calculate depth independently for each landmark.
- Preserve intended surface offsets.
- Avoid unstable extrapolation from nearly planar reference vertex neighborhoods.
- Preserve lip and eyelid contour ordering.
- Prevent upper and lower lip landmarks from collapsing together.
- Keep internal anatomical pivots inside their intended structures.
- Validate facial placement numerically.
- Support facial-only repositioning without modifying the body skeleton.

Investigate whether scene eyebrow meshes are incorrectly being treated as final joint positions without corresponding facial-surface projection.

Examine whether reference restoration subsequently replaces accepted facial placements.

Ensure incomplete or invalid reference samples cannot contaminate otherwise valid statistical calculations.

### Brow Orientation

I manually adjusted the left brow orientations in a previous FBX to demonstrate the desired result.

If the updated FBX exists locally, use those left brow matrices as an orientation reference.

The local Y axis should travel upward along the forehead surface.

Implement a stable surface-aligned frame using:

1. Appropriate nearby forehead geometry.
2. Averaged local surface normals.
3. The anatomical head-up direction projected onto the forehead tangent plane.
4. The resulting tangent direction as local Y.
5. The remaining axes established according to the existing mirrored production convention.

Requirements:

- Preserve accepted brow positions.
- Avoid excessive lateral tilt.
- Maintain stable neighboring orientations.
- Preserve left/right production conventions.
- Maintain zero jointOrient and rotateAxis channels.
- Store orientation in Rotate channels.

A previous regression introduced approximately 5.9 degrees of jointOrient Z across all 12 brow joints after late head and neck orientation operations.

Investigate the actual cause and ensure it cannot recur.

Do not exempt brow joints from required orientation-channel cleanup simply because an earlier operation already oriented them.

### Eyes and Eyelids

The current geometry-based eye-center solver has previously produced excellent results.

Preserve that functionality.

Eye centers should be derived from actual eyeball geometry whenever suitable geometry is available.

Verify that:

- Subsequent operations preserve accepted eye centers.
- Eyelid roots maintain their intended relationship to the eye pivot.
- Eyelid tips follow the intended eyelid surface.
- Repeated fitting does not progressively displace the eyes.
- Competing eye-center solvers do not unnecessarily overwrite one another.

### Feet and Toes

Preserve the existing placement-stage orientation convention.

The toe-tip grounding operation must:

- Preserve the toe pivot.
- Preserve segment length.
- Rotate around the correct authored hinge axis.
- Bring the toe tip to the ground plane.
- Maintain valid production channels.

Reverse-foot helpers do not need to be anatomically finalized until the T-pose operation.

Do not distort deformation-joint placement to accommodate reverse-foot helpers prematurely.

## 8. Production Orientation Standards

These requirements are critical.

Never disable, weaken, or bypass validation to make an incorrect fit appear successful.

Preserve:

- Zero jointOrient.
- Zero rotateAxis.
- Orientation stored in Rotate channels.
- Correct signed local-X bone offsets.
- Existing mirrored orientation conventions.
- Elbow hinge orientation.
- Knee hinge orientation and posterior bend preference.
- Finger hinge orientation and planarity.
- Correct terminal joint orientations.
- Correct twist-joint relationships.
- Current rig-building compatibility.
- Current HumanIK and T-pose compatibility.
- Existing animator-facing channel conventions.

Inspect the actual validation and rig-building functions to determine the correct conventions for each region.

Preserve the intended world transforms of descendants during parent orientation changes.

Verify the resulting transforms numerically.

## 9. Machine Learning and Approved Reference Training

Inspect the existing ML implementation and actual trained model metadata.

Do not assume that every anatomical region is currently supported.

Determine:

- Which joints are trained.
- Which anatomical regions have active models.
- Which regions rely on procedural fitting.
- Which training examples are available.
- Which examples have been approved.
- Which models are enabled or disabled.
- Why individual models were accepted or rejected.
- Whether all required geometric features are available.
- Whether reference family separation is preventing training leakage.

Improve the system so that:

- Approved production rigs are the authoritative training dataset.
- Training uses canonical anatomical identifiers.
- Reference inputs and approved target positions remain distinct.
- Both topology-specific and generalized anatomical models are supported.
- Local geometric features contribute to prediction.
- Model coverage is tracked by anatomical region.
- Procedural fallbacks are reported.
- Automatically generated results are never silently promoted to approved training data.
- Candidate models are validated before activation.
- Existing active models can be restored.
- Missing or failed examples are reported accurately.

Investigate opportunities to extend learning to:

- Pelvis and thighs
- Legs and feet
- Fingers and metacarpals
- Head and neck
- Eyelids
- Brows
- Facial depth
- Joint orientation frames

Inspect the existing Update Reference Atlas workflow.

It should be able to process approved production scenes and existing reference data, collect missing features, stage candidate training data, evaluate candidate models, and report skipped or failed operations accurately.

Preserve active models during candidate evaluation.

Do not claim that training has improved unless training and subsequent validation actually completed.

## 10. Performance and Progress Reporting

Joint placement has previously blocked Maya's UI for extended periods.

Progress reporting and stage timing have already been introduced. Inspect their current implementation and preserve working functionality.

A previous fitting operation completed in approximately 25 seconds.

Previously recorded expensive stages included:

- Final hinge constraints: 3.848 seconds.
- Skeleton and limb orientation: 3.601 seconds.
- Spine and facial finalization: 3.505 seconds.
- Limb and twist finalization: 3.434 seconds.
- Regional corrections: 2.749 seconds.
- Hands and facial fitting: 2.594 seconds.

Treat these as historical diagnostic measurements.

Reference matching also appeared to run multiple times during a single fitting operation.

Investigate and improve:

- Repeated reference matching.
- Repeated topology fingerprint calculations.
- Repeated mesh point queries.
- Repeated hierarchy traversal.
- Repeated joint mapping resolution.
- Repeated world-transform queries.
- Redundant orientation passes.
- Excessive Maya dependency graph evaluation.
- Excessive sorting and repeated nearest-point searches.
- Unnecessary file reads and JSON parsing.

Use operation-scoped caching where appropriate.

Ensure cached data cannot survive invalidating geometry, hierarchy, mapping, reference, or scene changes.

Keep unsafe Maya API calls and scene modifications on Maya's main thread.

Move pure mathematical calculations outside the main thread only where beneficial and demonstrably safe.

Progress reporting should provide:

- Current stage.
- Meaningful progress percentage.
- Elapsed time.
- Per-stage execution times.
- Safe cancellation checkpoints.
- Correct undo behavior.
- Guaranteed cleanup on success, failure, and cancellation.

Do not close progress windows owned by unrelated operations.

Do not undo an artist's previous operation when cancellation occurs before the current operation has made changes.

Do not introduce fake progress reporting.

## 11. Manual Anatomical Adjustment Rig

Implement a toggleable temporary adjustment rig within the HIK UI that allows users to manually refine anatomical joint placement without having to manually correct joint orientations, limb planes, hierarchy offsets, or dependent joints.

The adjustment rig should operate after Fit Mapped Skeleton and before Set T-Pose or production rig generation.

### Core Objective

The user should be able to translate anatomical joint controls while the adjustment system automatically maintains the production skeleton's orientation and hierarchy requirements.

Moving a joint should automatically update the orientation of its parent so that the parent's signed local X axis continues to aim toward the adjusted child.

The system should also maintain the adjusted joint's aim toward its designated child, where appropriate.

Do not allow inherited parent rotations to unintentionally displace other anatomical articulation points.

### Temporary Hierarchy and Transform Independence

Investigate temporarily unparenting joints or creating independent world-space adjustment proxies to separate positional control from orientation solving.

The preferred architecture should:

- Create independent positional controls for anatomical articulation points.
- Allow joint positions to be adjusted without unintentionally moving descendants.
- Automatically update parent and child orientation frames.
- Preserve the original skeleton hierarchy information.
- Maintain world-space positions for joints that are not intended to move.
- Avoid cyclic dependencies between position and orientation constraints.
- Preserve existing skinning and joint identities.
- Avoid modifying bind matrices or skin weights unintentionally.

Compare both approaches against the same limb tests. Prefer independent world-space proxies when they meet the production constraints. Document any case that requires temporary unparenting.

If temporary unparenting is used, record the original hierarchy, transforms, and relevant attributes before making changes.

When adjustments are applied, restore the original hierarchy in dependency order while preserving the accepted world-space positions and orientation frames.

Do not permanently replace, rename, or recreate deformation joints.

### Automatic Parent Aim

When an articulation point is moved:

1. Update the designated parent's local X aim toward the adjusted joint.
2. Update the adjusted joint's local X aim toward its designated child.
3. Reconstruct the remaining orientation axes according to the production convention.
4. Preserve the intended hinge plane and roll orientation.
5. Update dependent twist joints and helper relationships.
6. Maintain the positions of unaffected joints.

Respect signed local-X offsets and mirrored orientation conventions. Do not assume that positive X must point toward the child on both sides.

For branching joints, use the designated anatomical aim child rather than arbitrarily selecting the first child in the Maya hierarchy.

Create pickable colored curve handles that draw through a shaded mesh without changing the global viewport X-Ray setting. Keep the controls synchronized with intentional, editable joint rotations, including when a user zeroes a neck rotation. Preserve those rotations on apply and record their provenance. Reject unrelated external changes or invalid production frames.

### Leg Adjustment

Provide independent controls for:

- Pelvis.
- HipSwing.
- Thigh.
- Knee.
- Ankle.
- Toe.
- Toe tip.

Moving the pelvis carries HipSwing one-for-one in all directions. Both thighs follow the pelvis along anatomical up and forward, excluding lateral motion. Preserve the distal-position policy.

When moving the thigh:

- Preserve knee and ankle positions by default.
- Recalculate the thigh's aim toward the knee.
- Maintain a coherent leg plane.
- Preserve the knee's authored hinge axis.
- Maintain the preferred posterior knee bend.
- Update thigh and lower-leg twist joints.
- Preserve clean rotation channels and signed local-X offsets.

When moving the knee:

- Update the thigh's aim toward the knee.
- Update the knee's aim toward the ankle.
- Recalculate the limb plane without introducing arbitrary axial twist.
- Preserve the ankle position unless explicitly requested otherwise.

Give each wrist and ankle three controls with a shared pivot and joint-aligned object axes. The local rings move only the pivot. The limb adjustment arrow also moves the elbow or knee proportionally, holding the fingers or toes fixed. The Move All box adds the same elbow or knee adjustment and carries the full hand or foot subtree one-to-one. Keep the shoulder or hip fixed. Moving the hand tip alone must keep wrist controls visually stationary and fingers fixed while maintaining the wrist's signed aim.

Give each toe tip local rings and a foot adjustment arrow. The rings move only the tip. The arrow also moves the toe proportionally with the ankle fixed. Compute each middle joint's share from the first segment's fraction of the combined starting lengths on that side. Preserve existing offsets, make the gesture one undo and use the selected shape's group for reset and one-shot mirrors. Remember the control type on re-enable. Use anatomical role names without appending a sequence number to control transforms.

### Arm Adjustment

Provide independent controls for:

- Clavicle.
- Shoulder or upper-arm articulation.
- Elbow.
- Wrist.

When moving the shoulder:

- Update the clavicle's aim toward the shoulder.
- Update the upper arm's aim toward the elbow.
- Preserve elbow and wrist positions by default.
- Maintain the arm plane.
- Preserve the elbow's authored hinge axis.
- Update dependent twist joints.

When moving the elbow:

- Update the upper arm's aim toward the elbow.
- Update the elbow's aim toward the wrist.
- Preserve wrist position.
- Maintain clean elbow hinge rotations.

Twists inherit their parent bone orientation with zero local rotation and zero local Translate Y and Z. Distribute length changes along the newly solved signed X axis, retaining authored spacing. The proximal weights along the bone are 100%, 75%, 50% and 25% on four-twist segments and 100%, 2/3 and 1/3 on three-twist segments. The distal weights are complementary. Keep twists ordered inside the segment even under extreme shortening. When rescaling is disabled, keep the same distance from the parent where it fits on the segment.

### Limb Plane Controls

Provide optional visual representations and adjustment controls for the arm and leg planes.

The plane should be derived from the three primary articulation points of each limb.

Allow the user to choose between:

- Automatically recalculating the limb plane from the adjusted positions.
- Preserving the existing limb plane and constraining adjustments to it.
- Manually adjusting the limb plane.
- Preserving the authored roll orientation where geometrically possible.

Handle nearly straight limbs robustly by using the existing approved orientation frame or preferred bend direction when the plane becomes mathematically ambiguous.

Avoid sudden orientation flips when joints approach collinearity.

### Spine, Neck, and Head Adjustment

Provide independent articulation controls for the spine, neck, and head.

Add a live Spine Straightness slider from 0% (the current curve) to 100% (a straight line from the pelvis to Spine5_Tip). Preserve each intermediate pivot's height and orientation. Keep the original curve available even after reaching 100% or moving the endpoints. A direct middle-handle edit establishes a new 0% curve. Group a whole slider drag into one undoable change.

When the pelvis or Spine5_Tip moves, update Spine1, Spine3 and Spine5 proportionally by their current height between those endpoints. Blend the two endpoint displacements from the start of the gesture. Preserve the existing spine curvature, level transverse axes and manually adjusted intermediate offsets. Keep the neck and shoulder pivots fixed. Track these intermediate movements as dependent adjustments and include them in the same undo step.

Moving an articulation point should update the relevant parent and child aim relationships without unintentionally displacing unrelated joints.

In particular:

- Moving Neck1 or Head1 places Neck2 halfway between them, aligned to Neck1 with zero local rotation.
- Moving Neck2 should update Neck1's aim.
- Head adjustments should support preserving facial joint positions or moving facial anatomy with the head as an explicit option.
- Eye centers and eyelid relationships must remain intact unless intentionally adjusted.

### Hand and Finger Adjustment

Provide independent controls for metacarpals, knuckles, phalangeal joints, and fingertips. Show the smaller through-mesh hand rings by default and let the artist hide them with Hands.

Orient every control's rings and local axes to its joint's world rotation. Keep them aligned through aim changes, direct rotations, undo and redo. Keep translation independent. On enable, remember the active tool, Move axis orientation, custom angles and current selection. Activate Move in Object space. Remember the ordered selection of adjustment handles or mapped joints on successful apply or discard. On re-enable, select the corresponding visible controls for that same live skeleton. Use anatomical roles so recreated controls can have different names. A new mapped joint selection while the rig was disabled takes priority over remembered controls. Skip missing or hidden handles and fall back to the pelvis or another visible control. Honor the panel's region settings. Restore the previous tool and Move settings when the rig deactivates, including on apply, discard, undo and scene changes. When finishing with a rig handle selected, restore the prior scene selection without overriding a new non-rig selection. A blocked apply keeps the rig active. Keep the tool changes out of the scene undo queue.

Constrain a direct drag of either intervening knuckle to the digit's curl plane at gesture start. Keep all neighboring pivots stationary while updating the relevant aims. Use the existing bend axis for a straight digit. For Mirror Delta project the counterpart's displacement into its own plane. Report a conflicting absolute reflection without moving either hand.

Blend the movements of the second finger knuckle and fingertip, or the first thumb knuckle and thumb tip, into the two intervening knuckles. Use cumulative bone lengths from the start of the session for the weights. Apply the weighted displacement to each knuckle's gesture-start position to preserve existing curl and manual offsets. Leave the finger metacarpal and the opposite endpoint in place by default. Respect the downstream movement option and explicit mirror or reset targets, including targets already in place. Record automatic knuckle positions as dependent changes in the same undo step.

Support:

- Automatic parent and child X-axis aiming.
- Maintaining digit planarity.
- Maintaining clean finger hinge orientations.
- Preserving fingertip positions.
- Straight-chain adjustment where required by the bind-pose convention.
- Independent thumb orientation behavior.
- Optional adjustment along the local finger surface or cross-section.

Moving one finger joint should not unintentionally displace other digits.

### Facial Adjustment

Show facial controls by default. Keep the Face visibility switch. Use the centralized HIK assignments for complete facial arcs, extra landmarks and unique eyelid pivot parents. A custom joint assignment takes precedence over any matching template leaf under the root. Test renamed joints and misleading duplicate names.

Keep small local rings and provide separate diamonds at the full rig's brow, eyelid and mouth surface drivers. Pulling a corner must move the adjoining upper and lower arcs proportionally. Use the full rig’s mouth and eyelid surface weight profiles, secondary pad relationships and mapped joint order. Sample the ribbons in memory so no production nodes or reciprocal constraints are needed. Add a wide control for each brow with the full rig's outer falloff and a whole-mouth control. Preserve prior local tweaks. Distinguish the direct driver, mirrored driver, weighted followers and rebuilt frames in each undoable gesture.

Use one forehead patch and head-up projection for both brow placement and live edits. Carry existing artist rotation offsets through small movements. For eyelids, keep the dedicated pivots at the eye centers and aim positive local X toward each mapped tip on both sides. Use the same upright Y projection during placement and live adjustment. Each tip inherits its pivot's orientation with zero local rotation. A selected lid fit updates the orientation of the dedicated pair while changing only selected positions. Never aim a shared head or eye joint at a tip.

Test the first drag on an older pose and a fresh fit. After a one-sided edit, check both mirror modes in each direction on an offset, turned character. Measure evaluated world positions and axes of the drivers, followers and unrelated landmarks. Include object-space motion, one-shot mirrors, undo and redo.

Use the same mapped lip curves for initial placement and live adjustments. Aim each side joint's local X along the smoothed curve from the center toward the corner and keep local Y upright. Average the upper and lower tangents at each corner and retain the center joint conventions. Preserve artist rotation offsets as the curve changes. A tiny first drag must produce a small rotation even on an older fit. Translating the whole mouth must leave the axes unchanged. Avoid sampling the nearest polygon normal at the lip seam.

### Bidirectional Symmetrical Adjustment

Implement live, bidirectional symmetry in the Manual Anatomical Adjustment Rig. The control the artist is manipulating drives its counterpart. Dragging the right shoulder updates the left shoulder immediately. The artist can then drag the left shoulder to drive the right without changing a setting. Do not expose a primary editing side.

Resolve each pair through the centralized body and face mappings. Preserve manual assignments, use full DAG paths within the intended skeleton, and match anatomical roles and segment indices. Never infer the opposite scene node by substituting `l_` and `r_` prefixes. Keep centerline controls out of the pair list. Report missing, ambiguous, locked, or connected targets with their roles and paths. Never guess a counterpart or apply half a mirrored edit.

Use the character's anatomical symmetry plane in world space. Reuse the placement frame and mapped midline landmarks to establish a point on the plane and a unit normal. Support offset and rotated characters. Keep the rig origin at world (0, 0, 0) and leave mesh and pelvis Z alignment under artist control. If the plane cannot be resolved reliably, report the problem and leave independent editing available.

### Symmetry Modes

- **Off** allows independent left and right edits. A change on one side must leave the opposite articulation points untouched.
- **Mirror Delta** starts enabled for all paired controls when the character has a reliable anatomical plane. Keep the explicit Off switch. Reflect the source displacement and add it to the counterpart's existing position. Raising either shoulder by one unit raises the other by one unit and preserves their original height difference.
- **Mirror Absolute** reflects the source's actual position across the anatomical plane. This intentionally replaces the counterpart's previous asymmetry.

Changing modes alone must not move any control. At the start of a gesture, capture source position `s0`, counterpart position `t0`, plane point `p`, and unit normal `n`. Hold those values fixed through the drag. Given the current world-space source position `s`, compute the target as follows.

```text
reflect_vector(v) = v - 2 * dot(v, n) * n
Mirror Delta       = t0 + reflect_vector(s - s0)
Mirror Absolute    = p  + reflect_vector(s - p)
```

Use the total displacement from drag start for every sample. Never add that total to an already mirrored result. Start each new gesture from the current accepted positions, including after a side switch, reset, undo, or redo.

### Explicit Mirror Commands

Provide **Mirror Left to Right**, **Mirror Right to Left**, and **Mirror Selected to Opposite Side**. Support **Selected Controls**, **Anatomical Region**, and **Entire Mapped Skeleton** as scopes. Never silently expand an empty selection to the entire skeleton.

Make these one-shot commands use absolute reflection, clearly label that behavior in the UI, and leave the live mode unchanged. They must work with live symmetry off. The directional commands take their source from the stated side. For Mirror Selected to Opposite Side, use each selected source for its own pair. For a region or whole-skeleton selection, infer direction from the active selected control. If both members are selected without a clear source, or no direction can be inferred, report the ambiguity before changing anything.

Resolve the scope, validate targets, and snapshot all source positions before writing. Process each pair once. Repeating a command with unchanged sources must leave the result unchanged.

### Orientation and Production Standards

Mirror anatomical positions, then use the shared production orientation solver to rebuild both sides. Never copy or negate Euler rotation values. For each affected chain, update the parent's aim toward its designated child and the edited joint's aim toward its own designated child. Recompute the affected limb planes, hinge orientations, and dependent twist joints on both sides.

Maintain signed local-X aims and offsets, mirrored hinge conventions, clean knee and elbow rotations, posterior knee preference, stable roll, digit planarity, and independent thumb behavior. Keep jointOrient and rotateAxis at zero and store the accepted orientation in Rotate channels. Respect the facial rules above, including forehead-tangent local Y for brows. Preserve unaffected articulations and honor the current distal-position policy on both sides. If symmetry conflicts with a protected position or plane, report the conflict and restore the last valid state.

### Live Update Architecture

1. Begin a single undoable gesture when the artist starts manipulating a control. Identify the source from user input. Programmatic writes, callback order, and selection changes during the drag must never transfer ownership to the mirror.
2. In a guarded transaction on Maya's main thread, compute the paired position, update the independent proxies, and solve the affected anatomical dependencies on both sides from the same position snapshot. Provide live feedback during the drag.
3. Suppress recursive callbacks for mirrored, solver, undo, redo, and restoration writes. Avoid mutual constraints and dependency graph cycles. Release guards in `finally` blocks and remove callbacks on teardown.
4. Commit the whole gesture as one Maya undo step, including source, mirror, frames, twists, and helpers. Give each explicit command the same transaction boundary. On failure or cancellation, restore only the affected transaction and preserve the artist's prior undo history.

### UI Integration

In `maya_tools/Rigging/mocap/hik_ui.py`, give **Manual Anatomical Adjustment** its own `QGroupBox` in `self.rig_layout`. Place it immediately after `self.rig_layout.addWidget(placement_group)`, directly below **Atlas & ML Statistics**, and before **Full Rig Actions**. Keep the existing atlas buttons, progress display, and log together above it. The intended workflow is **Fit Mapped Skeleton / Default Template → Manual Anatomical Adjustment → Set T-Pose or build the production rig**.

Keep the enable toggle, region controls, and symmetry mode visible together. Group the one-shot commands with their scope selector. Show which anatomical pair is active and explain any blocked adjustment. Unchecking Enable Adjustment Rig validates and applies the edits. Keep the rig enabled if validation fails. Keep only Reset Selected Adjustment and Discard All Adjustments in the finishing row. Baseline capture remains a separate explicit action in Joint Placement. Follow the existing Maya host availability checks. Opening the UI must not create controls in the scene.

Include the following controls.

- Enable Adjustment Rig.
- Region visibility controls.
- Maintain Parent X Aim.
- Maintain Child X Aim.
- Maintain Limb Planes.
- Maintain Hinge Axes.
- Preserve Distal Joint Positions.
- Update Twist Joints.
- Symmetrical Adjustments with Off, Mirror Delta, and Mirror Absolute. Default to Mirror Delta on enable.
- Mirror scope with Selected Controls, Anatomical Region, and Entire Mapped Skeleton.
- Mirror Left to Right, Mirror Right to Left, and Mirror Selected to Opposite Side.
- Display Anatomical Planes.
- Display Local Joint Axes.
- Reset Selected Adjustment.
- Discard All Adjustments.

The adjustment rig must use the same centralized body and face mapping as the joint placement pipeline.

If no explicit mapping is supplied, use `setup_hik.create_rig_mapping()`.

Do not create another independent joint naming or detection system.

### Applying Adjustments

Use this sequence when the user unchecks Enable Adjustment Rig. Validate the accepted pose before removing the handles.

1. Capture the accepted world-space articulation positions.
2. Resolve the final orientation frames in dependency order.
3. Restore the original hierarchy if it was temporarily modified.
4. Bake the accepted positions and orientations into the existing deformation skeleton.
5. Restore the required signed local-X offsets.
6. Ensure jointOrient and rotateAxis remain zero according to the production standard.
7. Update dependent twist joints.
8. Remove temporary controls, constraints, and adjustment nodes.
9. Run the existing production validation.
10. Report any unresolved anatomical or orientation issues.

Do not rerun the complete automatic fitting pipeline after applying manual adjustments, since that could overwrite the user's corrections.

If the adjusted positions cannot satisfy all production constraints simultaneously, identify the conflicting constraints rather than silently moving an approved articulation point.

### Undo, Cancellation, and Scene Safety

The adjustment system must support Maya undo and redo.

Capture the original skeleton state before enabling adjustment mode.

Discarding adjustments must restore the original state.

Handle:

- Repeatedly enabling and disabling adjustment mode.
- Closing the HIK UI.
- Scene changes.
- Missing or deleted controls.
- Locked or connected joint attributes.
- Exceptions during baking.
- Existing skinClusters.
- Existing production rig connections.

Prevent temporary adjustment nodes from being included in production rig generation or skeleton export.

### Approved Reference and ML Integration

Manual adjustment mode should also serve as a supervised anatomical correction workflow.

Record the following data.

- Original automatic joint predictions.
- Manually corrected articulation positions.
- Original and corrected orientation matrices.
- Local mesh geometry and topology associations.
- Anatomical roles.
- Reference selection metadata.
- Explicitly adjusted joints.
- Automatically updated dependent joints.

For each approved adjustment, record the gesture or command, symmetry mode, source and target roles, resolved nodes, and the before and after transforms. Track four distinct kinds of change.

- **Direct manual adjustments** identify the positions the artist explicitly edited.
- **Mirrored adjustments** link each reflected position to its source edit.
- **Automatically recalculated orientation frames** identify the frames reconstructed by the solver.
- **Automatically updated dependent joints** identify derived twist, helper, and other dependent changes.

Keep these distinctions per edit and per transform component. A control can receive a mirrored position in one gesture and become a direct source in the next. Retain that history through undo and redo. Count only direct user edits as independent manual anatomical decisions. Preserve the other changes as linked context for the approved result.

Only use the resulting skeleton as an approved training example after explicit user approval.

Do not automatically classify every adjustment or fitting run as approved training data.

The long-term objective is for repeated manual corrections to improve subsequent automatic fitting results.

### Validation

Test the reflection math offline and the actual manipulation, callback, and undo behavior in Maya. Use a disposable scene or isolated copy. Leave the artist's open scene untouched.

- Test thighs, knees, shoulders, elbows, fingers, brows, and other mapped pairs in both directions. Use an asymmetric character with a translated, rotated symmetry plane, arbitrary names, nested namespaces, and duplicate short names.
- In Off, verify independent motion. In Mirror Delta, compare the reflected displacement and the preserved initial asymmetry. In Mirror Absolute, compare the target to the reflected point. Verify that enabling symmetry and switching modes do not cause an initial jump.
- Alternate source sides repeatedly, return to the starting positions, repeat identical drag samples, and repeat all three commands at every scope. Check for cumulative drift, orientation flips, recursive updates, double-applied deltas, and changes to unrelated joints.
- Exercise near-straight limbs, missing counterparts, conflicting selections, blocked channels, cancellation, undo, redo, discard, and callback cleanup. Verify that a single undo restores both sides and all derived changes, and that redo reproduces the accepted result.
- Measure world-space positions and orientation matrices, signed local translations, hinge and twist relationships, planarity, finger tips, facial relationships, and channel values against the existing production tolerances. Record failures without weakening the validators.
- Inspect an approved capture after switching source sides. Confirm that each direct edit is counted once and that reflected or derived changes are never counted as additional independent manual examples.

### Implementation Strategy

Start with an isolated proof of concept for the leg and arm adjustment systems. Verify bidirectional live symmetry, both mirror modes, independent editing, and undo on these limbs before expanding coverage.

Verify that moving a thigh, knee, shoulder, or elbow maintains the required parent and child X-axis aims, hinge orientations, and distal joint positions.

Test temporary hierarchy restoration, signed local-X offsets, zero jointOrient channels, and existing production validation.

Once the limb adjustment system is reliable, expand the same architecture to the spine, hands, neck, head, and face.

Reuse the existing orientation solvers and production validation functions wherever possible.

Do not introduce a second competing set of orientation conventions specifically for manual adjustment mode.

Let adjustment controls own the accepted anatomical positions. Derive valid orientation frames continuously from those positions through the same solver used by automatic fitting.

---

## 12. Deterministic Fitting and Regression Testing

Running Fit Mapped Skeleton repeatedly against unchanged geometry and equivalent inputs should produce equivalent results.

Investigate whether existing transforms, previous fitting results, cached data, stored metadata, or approved-reference restoration cause different outcomes between runs.

Establish regression coverage for:

- Fresh template fitting.
- Existing hierarchy fitting.
- Repeated fitting.
- Explicit UI mapping.
- Automatic mapping.
- Namespaced skeletons.
- Nested namespaces.
- Duplicate short names.
- Alternative joint naming conventions.
- Missing optional joints.
- Missing required mappings.
- Exact topology correspondence.
- Similar but incompatible topology.
- Characters without matching topology.
- Approved versus preplacer references.
- Selected-joint fitting.
- Manual rig enable, apply, discard, and cleanup.
- Bidirectional symmetry, one-shot commands, scope, undo and redo, and approval attribution as specified in Section 11.
- Facial-only fitting.
- Parent-transform preservation.
- Cancellation.
- Exceptions and cleanup.
- Production orientation validation.
- T-pose compatibility.
- Rig-building compatibility.

Where possible, compare every joint's:

- World-space position.
- World-space orientation matrix.
- Local translation.
- Local rotation.
- jointOrient.
- rotateAxis.
- Parent relationship.
- Bone length.
- Anatomical role.
- Mesh-surface distance.

Use scale-aware numerical tolerances.

Maya does not need to be open for this development phase.

Use the existing local reference JSON files, numerical fixtures, isolated mathematical functions, dependency injection, and appropriate Maya API mocks for offline regression tests.

Use mayapy or Maya standalone if available and appropriate.

Clearly distinguish between:

- Static analysis.
- Python compilation.
- Offline numerical tests.
- Mocked Maya tests.
- Maya standalone tests.
- Live Maya scene tests.

Successful compilation alone is insufficient evidence of correct anatomical placement.

## 13. Long-Term Hierarchical Architecture

The intended direction is a clean, dependency-driven fitting pipeline.

Conceptually:

1. Resolve skeleton mapping and fitting strategy.
2. Analyze target geometry.
3. Select approved references.
4. Generate topology and ML predictions.
5. Fit pelvis and primary torso anatomy.
6. Fit legs and feet.
7. Fit shoulders and arms.
8. Fit hands and digits.
9. Fit neck and head.
10. Fit facial anatomy.
11. Establish final orientation frames.
12. Fit dependent twist and helper joints.
13. Validate and report results.

Transition toward this architecture incrementally.

Avoid creating another competing solver.

Reuse existing verified anatomical functions.

Each stage should have:

- Clearly defined inputs.
- Clearly defined outputs.
- Explicit dependencies.
- Responsibility for specific anatomical roles.
- Appropriate validation.
- Meaningful diagnostics.

Avoid introducing another large final correction pass.

---

# PART II: CONTINUOUS PYTHON CODE CLEANUP AND QUALITY ASSURANCE

Apply the following rules while implementing the joint placement improvements.

Every file modified should be cleaner, more readable, more maintainable, and more consistent than it was before.

Review the broader local project for shared functionality, architectural inconsistencies, technical debt, and opportunities to consolidate existing systems.

Prioritize the joint placement files and their dependencies during this development session.

## 14. General Python Cleanup

Identify and appropriately address:

- Unused imports.
- Unused variables.
- Unused functions and classes.
- Unused parameters.
- Dead and unreachable code.
- Obsolete implementations.
- Deprecated functionality.
- Duplicate functions.
- Duplicate classes.
- Duplicate calculations.
- Redundant conditional statements.
- Unnecessary nested loops.
- Excessive indentation.
- Unnecessary temporary variables.
- Redundant type conversions.
- Overcomplicated expressions.
- Inconsistent naming conventions.
- Unnecessary global variables.
- Mutable default arguments.
- Improper use of class and instance attributes.
- Wildcard imports.
- Circular imports.
- Unnecessary dependencies.
- Commented-out legacy implementations.
- Debugging print statements.
- Outdated comments and docstrings.
- Unresolved TODO and FIXME comments.

Before removing anything that appears unused, verify references throughout the local project.

Account for:

- Dynamic imports.
- Maya callbacks.
- Qt signals and slots.
- String-based commands.
- Plugin registration.
- Reflection and getattr usage.
- Public APIs.
- External application integrations.
- Serialized configuration.
- Module reloading.
- User-authored scripts.

Do not remove functionality simply because static analysis cannot find a direct caller.

## 15. Code Consolidation and Reusability

Identify functionality implemented multiple times throughout the project.

- Reuse existing functionality before creating new functions.
- Consolidate duplicate implementations.
- Establish a single source of truth for shared definitions.
- Consolidate redundant configuration systems.
- Centralize common validation and normalization logic.
- Consolidate repeated mathematical operations.
- Consolidate repeated Maya scene-query logic.
- Eliminate competing implementations of the same feature.
- Reduce unnecessary wrappers.
- Avoid unnecessary abstraction layers.
- Avoid creating new files when existing modules are appropriate.

When replacing an implementation, migrate its consumers and remove obsolete code after verifying compatibility.

Do not leave multiple generations of the same system running unnecessarily.

Specifically investigate repeated implementations of:

- Joint name normalization.
- Namespace handling.
- DAG path resolution.
- Skeleton hierarchy traversal.
- Joint mapping.
- Reference loading.
- Reference approval validation.
- Topology comparison.
- Mesh point extraction.
- Surface projection.
- Vector and matrix operations.
- Median and statistical calculations.
- Joint transform preservation.
- Progress reporting.
- Error handling.
- Logging.

Prefer standard-library implementations when they provide equivalent behavior and compatibility.

## 16. Python Best Practices

Follow appropriate Python conventions and the project's established standards.

- Follow PEP 8 where practical.
- Use meaningful, consistent names.
- Add useful type annotations.
- Maintain consistent return types.
- Use appropriate data structures.
- Use context managers for resource management.
- Use dataclasses or structured models where appropriate.
- Prefer pathlib for filesystem operations where compatible.
- Use appropriate exception types.
- Avoid unnecessarily broad exceptions.
- Avoid silently swallowing exceptions.
- Avoid excessive use of Any.
- Prefer clear implementations over unnecessarily clever code.
- Keep functions focused on specific responsibilities.
- Use early returns where they improve readability.
- Avoid unnecessary mutation of shared state.
- Document complex mathematical and anatomical decisions.
- Remove comments that merely restate obvious code.

Maintain compatibility with the Python versions required by supported DCC applications, particularly Maya 2023.

Do not introduce unsupported Python syntax or unnecessary third-party dependencies.

Use existing project linting, formatting, and test configurations where available.

Do not introduce massive unrelated formatting changes that obscure meaningful behavioral changes.

## 17. Architecture and Separation of Responsibilities

Review the entire project for:

- Excessively large modules.
- Excessively large functions.
- Classes with too many responsibilities.
- Tight coupling between unrelated systems.
- Circular dependencies.
- Business logic embedded directly in UI code.
- Application-specific logic embedded in shared infrastructure.
- Duplicate application bridge functionality.
- Inconsistent interfaces.
- Unnecessary singleton patterns.
- Excessive inheritance.
- Unnecessary abstraction layers.
- Poorly defined module boundaries.
- Direct manipulation of state that should be owned by another service.
- Hidden dependencies.
- Excessive global state.
- Competing configuration sources.
- Functions that combine calculation, scene mutation, validation, and reporting unnecessarily.

Separate responsibilities where practical:

- UI collects user input and displays results.
- Mapping services resolve anatomical roles.
- Geometry services analyze mesh data.
- Anatomical solvers calculate proposed positions.
- Reference services manage approved data.
- ML services train, evaluate, and produce predictions.
- Maya integration applies scene changes.
- Validation services verify results.
- Regression tools compare behavior across changes.

Keep reusable mathematical functions independent of Maya wherever practical so they can be tested offline.

Refactor excessively large functions into cohesive, independently testable operations without changing verified behavior.

Avoid turning every small operation into a new class or module.

## 18. Error Handling and Reliability

Review and correct:

- Bare except statements.
- Exceptions that are silently ignored.
- Functions that return successful results after failures.
- Missing input validation.
- Missing output validation.
- Unhandled missing nodes.
- Invalid DAG paths.
- Invalid geometry.
- Missing reference data.
- Corrupted JSON.
- Non-finite numerical values.
- Division-by-zero risks.
- Singular matrices.
- Invalid vector normalization.
- Invalid cache entries.
- Partial scene modifications after exceptions.

Use try/finally and appropriate context managers to guarantee cleanup.

Preserve existing user data when operations fail.

Every operation should accurately report whether it:

- Succeeded.
- Partially succeeded.
- Failed.
- Was skipped.
- Was cancelled.
- Required a fallback.
- Requires artist review.

Do not report success based solely on the absence of an exception.

## 19. Performance and Resource Management

Identify:

- Repeated file reads.
- Repeated JSON deserialization.
- Repeated expensive calculations.
- Avoidable scene traversals.
- Nested searches with unnecessarily high complexity.
- Excessive memory allocation.
- Unnecessary copying of large data structures.
- Unbounded caches.
- Stale caches.
- Unreleased resources.
- Duplicate event connections.
- Duplicate callbacks.
- Repeated module reloads.
- Blocking UI operations.
- Unnecessary dependency initialization.

Measure performance before and after meaningful optimizations where possible.

Do not compromise placement accuracy, orientation correctness, or validation reliability for speed.

## 20. Logging and Diagnostics

Use the project's existing logging infrastructure where appropriate.

Replace unnecessary debugging print statements with meaningful structured logging.

Support appropriate levels:

- Debug
- Information
- Warning
- Error

Retain useful production diagnostics while reducing repetitive console output.

Provide enough context to identify:

- Operation.
- Module.
- Function.
- Relevant anatomical role.
- Relevant Maya node.
- Reference case.
- Failure reason.
- Fallback behavior.
- Execution duration.

Preserve any console output required by subprocesses, progress parsers, external bridges, or other integrations.

## 21. Tech Connector-Wide Development Standards

Where applicable, extend these cleanup and reliability principles to Tech Connector itself.

Inspect existing local project instructions, coding-agent behavior, developer documentation, code-analysis functionality, and automated code-editing systems.

Integrate these standards into the appropriate existing mechanisms so future updates consistently include code-quality review.

Tech Connector's own AI-assisted code modification workflow should, where supported:

- Inspect actual source files before editing.
- Understand existing project structure.
- Search for existing implementations before generating replacements.
- Analyze dependencies and consumers.
- Preserve unrelated user changes.
- Respect local source-control workflows.
- Identify duplicate implementations.
- Identify unused or obsolete code safely.
- Maintain DCC-specific Python compatibility.
- Validate generated changes.
- Run applicable regression tests.
- Verify file modifications actually occurred.
- Report failed operations accurately.
- Avoid claiming execution or validation that did not occur.

Use existing architecture and configuration mechanisms.

If appropriate, update existing local AGENTS.md files or equivalent development guidelines to make these continuous code-quality requirements persistent for future development sessions.

Preserve existing project-specific instructions.

Do not introduce a competing configuration system or automatically perform destructive project-wide cleanup during ordinary application usage.

---

# PART III: DEVELOPMENT EXECUTION AND DELIVERABLES

## 22. Implementation Order

Proceed in the following order:

1. Verify actual local repository access.
2. Inspect the existing implementation and dependencies.
3. Establish baseline regression measurements.
4. Complete centralized mapping integration.
5. Correct approved-reference selection.
6. Identify overlapping placement and orientation operations.
7. Establish deterministic placement ownership.
8. Correct facial projection and brow orientation issues.
9. Address pelvic, thigh, shoulder, Head1, and finger placement using approved anatomical evidence.
10. Improve performance and eliminate redundant operations.
11. Improve ML coverage and reference-training reliability.
12. Implement Section 11 in its own HIK group below the ML placement controls. Prove the limb workflow and live bidirectional symmetry first, then extend to the remaining regions.
13. Expand regression coverage.
14. Consolidate and clean existing implementations throughout the affected modules.
15. Review the broader Tech Connector project for applicable improvements.
16. Persist appropriate continuous development standards.
17. Run final available validation and review the complete changes.

Perform code cleanup continuously throughout these phases.

Do not postpone all cleanup until the end.

## 23. Development and Regression Log

Maintain an incremental development and regression log within the existing local project documentation.

Record:

- Files inspected.
- Files modified.
- Functions modified.
- Root causes identified.
- Implemented solutions.
- Duplicate code consolidated.
- Obsolete code removed.
- Architectural improvements.
- Tests performed.
- Numerical before-and-after measurements.
- Performance measurements.
- Reference cases evaluated.
- Remaining limitations.
- Outstanding Maya runtime validation.
- Recommended subsequent work.

Keep documentation accurate enough that another Codex session can continue development without repeating the investigation.

## 24. Final Development Rules

- Work exclusively with C:\\depot\\tools.
- Use the current local source as the authoritative implementation.
- Preserve unrelated local changes.
- Respect Perforce workflows.
- Do not revert existing user modifications.
- Do not introduce character-specific anatomical hacks.
- Do not duplicate centralized mapping definitions.
- Do not enable unverified experimental solvers.
- Do not weaken existing production validation.
- Do not silently swallow errors.
- Do not fabricate test results.
- Do not claim performance improvements without measurements.
- Do not claim Maya runtime validation without executing it.
- Do not replace working production systems with simplified approximations.
- Do not introduce another large final correction pass.
- Do not submit, push, or publish changes unless explicitly requested.
- Keep the codebase cleaner after every modification.

Proceed directly with investigation, implementation, cleanup, and testing.

Do not stop after producing a proposed plan.

Do not stop simply because Maya is closed.

Complete every development phase that can reasonably be performed using the local source code, existing approved reference data, and offline testing facilities.

If one operation is blocked, continue with independent work that can still be completed.

The objective is a significantly cleaner, more reliable, more maintainable, and more anatomically accurate production joint placement system integrated into our existing Tech Connector architecture.
