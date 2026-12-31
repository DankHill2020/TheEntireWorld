# Rigging custom and image-generated characters

Planning baseline · 29 December 2026 · Tech Connector and Maya first

**First milestone** — An artist can import an unfamiliar humanoid, review any ambiguous joints, bind the body, test it in motion and reopen an editable rig. The same asset can start from an image reconstruction or an artist mesh. Preserve its original surface, textures, proportions and intentional asymmetry. A good existing mesh can skip retopology.

The strongest initial test is a previously unseen character with an independently placed skeleton, a second version with different edge flow, and motion the system never saw during fitting. A successful demo also needs a real reconstruction with its original image and cleanup history. Keep the existing studio transfer available as an optimization. Every essential body step must also work without an atlas match.

## Visible landmarks and learned rigging

**Recommendation** — Test a local hand detector on calibrated renders first. Compare its predictions to the mesh-only fit, then benchmark a mesh model on the same characters. Retain the existing studio joint roles and edit history. An image detector estimates a projected position. A bend pivot needs depth inside the correct digit and an axis that works in motion.

### Which systems to compare

| System | Evidence and access | Use in Tech Connector |
| --- | --- | --- |
| MediaPipe Hand Landmarker | Google documents 21 landmarks per hand, including the wrist, and training on real and synthetic views. A developer demonstrates fitting a static character hand from a palm render and ray intersections. [Google model overview](https://developers.google.com/edge/mediapipe/solutions/vision/hand_landmarker) · [Implementation report](https://alisahanyalcin.com/blog/auto-rigging-fingers-with-mediapipe-unreal-engine) | First detector to test. Its outputs fit the wrist and four points per digit. The implementation report demonstrates feasibility on a character, with no independent accuracy benchmark. |
| Make-It-Animatable | The authors predict bone locations, blend weights and pose. Half the fine-stage point samples target hands. Surface normals help at narrow gaps. The main training set has 95 Mixamo characters standardized to 52 bones. The authors publish local inference instructions and pretrained models. [CVPR paper and supplement](https://arxiv.org/html/2411.18197v3) · [Code](https://github.com/jasongzy/Make-It-Animatable) | On hold pending [training rights and backbone review](HAND_LANDMARK_EVALUATION.md#public-use-and-distribution-review). If cleared, compare the released model to our body and digit proposals by anatomical role. Its skeleton differs from our studio hierarchy. Report version and weights, especially if testing the separate [v2 branch](https://github.com/jasongzy/Make-It-Animatable/tree/v2). |
| HumanRig | A pose estimator reads the front render, camera rays initialize the joints, then a network uses mesh and skeleton features to refine the fit and weights. The 11,434 T-posed characters have 22 joints each. Finger articulation is explicitly omitted. [Paper, sections 3–5 and limitations](https://arxiv.org/html/2412.02317v1) | Closest published design for the body on generated meshes. Use the projection and refinement approach. Score hands independently. |
| HaMeR | Estimates a 3D hand from one image. The authors supply inference code and require a separate MANO download. [Paper](https://arxiv.org/abs/2312.05251) · [Setup](https://github.com/geopavlakos/hamer) | Candidate for difficult views. Fit predictions to the actual mesh and verify on stylized renders before relying on them. |
| UniRig | Generates the hierarchy and predicts skin weights across asset types. Its repository distinguishes the released Articulation-XL2.0 checkpoint from the Rig-XL/VRoid training behind the paper results. [Official implementation and release status](https://github.com/VAST-AI-Research/UniRig) | Later benchmark for unconventional skeletons. Check mapped roles and missing digits before comparing positional accuracy. |
| RigNet | Learns skeletons and skinning from meshes. The reference implementation asks for remeshing into the 1,000–5,000 vertex range. [Paper](https://arxiv.org/abs/2005.00559) · [Setup and pretrained models](https://github.com/zhan-xu/RigNet) | Useful general baseline. Check which hand details survive simplification. |

### First experiment

1. **Freeze the mesh and predictions.** Use a disposable copy of the cleaned mesh. Capture the geometry-only result first, with reference transfer and indexed models unavailable. Lock any supplied guides. Save the rig frame, units, mesh digest and any remesh transform.
2. **Render each hand separately.** Use the wrist, palm and thumb to align a lit palm view, back view and oblique views with distinct ray angles. Retain the camera matrices and depth. Use the original image only as supporting evidence when camera and pose match the reconstruction. Keep character data local.
3. **Match by anatomical role.** For MediaPipe, map the wrist to `Hand`, thumb points to `HandThumb1…4`, and each remaining chain to `Hand{digit}1…4`. The extra studio metacarpals remain separate. Check side, digit order and visibility against connected tips and webs. Opposing views alone provide insufficient depth for parallel rays.
4. **Fit inside the right finger.** Reuse [multi-view triangulation](../services/multiview_landmark_service.py) for independent rays. Resolve intersections on that digit instead of averaging across all surfaces. Compare the predicted bends to local cross sections, palm thickness and measured webs. Reject crossed digits, short collapsed chains, disagreements between views, and high-confidence points on a neighboring finger. Expose disputed pivots for editing. Fused geometry needs modeling or an explicitly simplified bind even when a detector predicts five fingers.
5. **Score reliability.** Compare geometry alone, detector alone, detector with surface constraints, and Make-It-Animatable. Use open, relaxed, touching, asymmetric, gloved, stylized and reconstructed hands. Keep remeshes, mirrors and reorders with their original character. Collect independent artist labels for all four landmarks per finger and wrist. Report coverage and false acceptance alongside median, 95th percentile and worst errors per joint. Exercise isolated, alternating and combined curls, opposed thumb, grasp, wrist turn and elbow bend. Measure idle fingertip motion, collapse, penetration and contact. Hold out an entire character family before training or promoting anything.

**Current scope** — The local [digit fitter](../game_engine/authoring/character_digits.py) now uses the three web valleys, local finger widths, branch directions and measured palm depth on open hands. It still estimates unseen hinge spacing. The [Maya hand comparison](HAND_LANDMARK_EVALUATION.md) measured MediaPipe in a separate local runtime. Keep its suggestions under review. Make-It-Animatable remains on hold pending rights verification. See the [placement log](../../maya_tools/Rigging/JOINT_PLACEMENT_PIPELINE.md) for measured results on the current geometry path. The baseline below predates those changes.

## Starting implementation

| Area | Working foundation | Missing for a reliable custom character |
| --- | --- | --- |
| Image and modeling | [Generation options](../services/local_model_optimizer_service.py) checks local resources. [Topology inspection](../game_engine/authoring/tc_mesh_modeling_service.py) reports shells, boundaries, nonmanifold edges, winding, duplicate and degenerate faces. | The inspected image route reports no verified reconstruction executor. Relief geometry lacks hidden surfaces. We need real output validation, part separation, repairs, deformation-oriented retopology and texture transfer. |
| Intake and fit | [Garden’s imported character workflow](HEADLESS_API.md#fit-an-imported-body-and-test-the-skin) loads OBJ, GLB or editable meshes. [Contour fitting](../game_engine/authoring/character_fitting.py) and [hand fitting](../game_engine/authoring/character_digits.py) handle unlabelled surfaces and guides. Native `rig.place_joints` separately refits an existing definition. | Shared part and axis interpretation, anatomical region ownership, local joint frames and meaningful uncertainty for every requested chain. A wrist-only fallback can currently be a warning. |
| Maya and learning | [Studio placement](../../maya_tools/Rigging/JOINT_PLACEMENT_PIPELINE.md) has precise known-surface fitting, adjustment handles and readback. [The adapter](../../maya_tools/Rigging/rigging_host_adapter.py) accepts calibrated landmark views. | A common policy for UI, Python and typed operations. The [shared operation](../game_engine/authoring/rigging_workspace_service.py) lists landmark points but lacks the full camera path. The staged learner supported just one of four held-out second-topology examples for hands, digits and forearms. |
| Skin | [Native binding](../game_engine/deformation/character_binding.py) uses connected surfaces, locality checks, pose repair, locks, finger refinement and [ordered clothing](../game_engine/deformation/character_layers.py). [Maya auto-skin](../../maya_tools/Rigging/auto_skinner.py) has preview, masks and readback. | Bring the same surface and anatomy restrictions into Maya. A distance-based solve can cross nearby limbs. Dense buffers limit size. Existing entry points differ on overwrite and fallback behavior. |
| Correctives | [Native corrective fitting](../game_engine/deformation/character_correctives.py) tests sparse bind-space offsets with relative pose drivers. [Maya’s library](../../maya_tools/Rigging/corrective_library.py) uses posed sculpts, inversion and driven keys. | Generate and review candidates on the actual final mesh. Verify combined poses, interpolation, collisions, volume and driver equivalence. Placing existing corrective joints does not create a working correction system for a new character. |

## Measurements that set the priorities

**Placement can look valid while the pivot is wrong.** We stripped the rigs from two production body captures and ran the native studio template and digit fit without hints, indexed landmarks or reference lookup. We split each quad along a diagonal, then repeated with a center vertex per quad and four triangles. These are two tessellations of known shapes. They exercise connectivity and sampling changes only.

| Body | Neck base error | Head error | Left / right thumb base error | Fit warning |
| --- | ---: | ---: | ---: | --- |
| Juice | 5.59 cm | 4.78 cm | 10.85 / 11.08 cm | None |
| Mayan Woman | 2.59 cm | 8.05 cm | 7.10 / 6.40 cm | Head |

These are diagonal-split results in the same world frame as the authored pivots, including Juice’s recorded −5.49146 cm Z conversion. Center subdivision changed each listed error by less than 0.02 cm. Thumb tips were within 0.54 cm. The earlier reference-assisted Maya build placed Juice’s neck base within 0.59 cm and thumb bases within 0.89 cm. The native thumb solver samples a detached branch, while the first studio thumb joint lies in the palm. Test wrist and palm attachment before tuning tip detection.

The complete Garden preview accepted Juice after repair despite the thumb errors. It held Mayan Woman for head review even though the skin pose checks passed. Joint accuracy and deformation need separate acceptance decisions.

**The current pose suite can miss collapse.** We imported both repository Quaternius bodies as unskinned, metre-scale OBJ files in disposable Garden projects, using their −Z facing. Both passed all 13 default poses after repair. Each produced 13 corrective targets. We then froze the generated rig and evaluated five extra poses. Both passed lift plus elbow bend, lift plus spine bend and elbow plus finger curl. Both failed these two distortion checks.

| Additional rotation from rest | Female mesh | Male mesh | Active pose correctives on each |
| --- | ---: | ---: | ---: |
| Left upper arm +76° | 1 collapsed edge, 4 collapsed triangles | 1 collapsed edge, 6 collapsed triangles | 0 |
| Left knee approximately 105° | 1 collapsed edge, 3 collapsed triangles | 2 collapsed triangles | 1 |

The smallest affected triangles retained 2.1–9.4% of rest area. Existing checks flag ratios below 15%. Counts were unchanged with the corrective layer disabled. Inspect the shoulder, clavicle and knee weighting and joint frames before adding more targets. Use each character’s intended motion to define its supported range. These two probes give us reproducible failures to start with.

## Delivery order

### 1. Establish an independent benchmark and safe entry points

Start in [the imported character preview](../game_engine/authoring/imported_character.py), [Maya’s isolated runner](../../maya_tools/Rigging/joint_placement_regression_runner.py) and the shared rigging workspace. Use the same fixture manifest and evaluator in both hosts. Retain the original source and artist approvals separately from every generated result.

- Add an explicit **unfamiliar mesh** test mode. Disable indexed and reindexed transfer, same-surface lookup, exact weight import and indexed ML all the way through the detail solvers. Log every proposal source. Evaluate geometry alone, then geometry with supported profile or image evidence, then artist-guided recovery. Keep normal studio transfer as a separate control.
- Split the corpus by original character, scan, generator lineage and topology family. Put all derivatives, poses, mirrors, remeshes and near-duplicates on the same side of a split. Use one fresh set for tuning and a blind set for acceptance. A reviewed auto-generated target carries its ancestry.
- Prevent a failed skin preview from falling through to raw `skinCluster` in [adaptive commands](../game_engine/integration/adaptive_scene_command_service.py). Remove implicit overwrite on the legacy `auto_skin_mesh` path. A changed mesh, skeleton, mask, lock, setting or proposed weight buffer invalidates approval. Verify undo, redo and cancellation.

**Exit** — A clean test scene has no hidden rig, skin, names or guides available to the fit. A same-count mesh with reordered or unrelated vertices cannot acquire indexed weights. The benchmark exposes the thumb and extreme-pose failures above. Unapproved edits leave existing characters unchanged.

### 2. Give imported and reconstructed meshes the same intake

Build on [character mesh loading](../game_engine/authoring/character_mesh.py) and topology inspection. Work on copies. Keep three explicit roles even when two roles share geometry.

| Geometry | Purpose | Required relationship |
| --- | --- | --- |
| Source | Immutable sculpt, reconstruction, texture and original images | Record revision, transforms, units, material slots, UV corners and available cameras. |
| Solve proxy | Optional simplified body for interior and anatomical tests | Mark inferred or capped areas. Never include clothing, hair or props in body volume tests by accident. |
| Deformation mesh | Final mesh receiving weights, shapes and export data | Freeze topology before authoring final shapes. Revalidate the actual exported triangulation. |

1. Normalize scale and handedness once. Retain the inverse conversion between native Y-up, +Z-forward metres and Maya scene units. Display left, front and ground. If the head, foot direction and source axes disagree, let the artist choose. Separate skin, clothes, eyes, teeth, tongue, hair and rigid parts. Never weld unrelated shells solely because XYZ matches.
2. Classify issues as safe repair, guided edit or blocked region. Remove isolated points and verified duplicates, fix winding and obvious degenerates, preserve seam expansion. Detect self-intersections, internal shells, bridges between fingers or thighs, arms fused to the trunk and missing volume. Distinguish intended eyelid, mouth and garment openings from accidental holes.
3. Offer **keep**, **local repair** or **rebuild** per region. Use an initial coarse fit to locate the bends. Preserve good edge flow. For new topology, fit editable loop guides around shoulders, armpits, elbows, hips, knees, wrists, thumb webbing, knuckles, lips and lids. Bridge and relax patches against the detailed source with silhouette, crease and landmark constraints. Keep poles away from hinges. Use template wrapping only when anatomy and correspondence pass. Preserve intentional asymmetry. Refit after edits.
4. Store source triangle, barycentric coordinates, signed offset, side, part, normal agreement and confidence for surface attachments. Check reprojection in both directions. Rebuild UVs or transfer seams, bake details and textures, and flag ambiguous texels. Invalidate weights, masks and shapes when their correspondence changes. Reuse them only after verified transfer.
5. In parallel, qualify a local image reconstruction provider against the same intake. Record input views, provider/version, scale assumptions and uncertain regions. A single image leaves the back and occluded fingers ambiguous. Request a second view or local guide when needed. Render calibrated views of the mesh for inspection and landmark proposals. Those views cannot establish the truth of hidden reconstruction details.

**Exit** — Preserve source hashes and per-corner render mapping. Show before/after silhouettes, material and seam comparisons, topology defects and the exact region needing an artist. A touching hand can remain separate. A fused mitten cannot pass as five independently articulated fingers. Run one real image through reconstruction, cleanup and reload before claiming image support.

### 3. Fit anatomy on the actual shape

Use the existing [native fit](../game_engine/authoring/character_fitting.py), [Maya sections](../../maya_tools/Rigging/placement/mesh_sections.py) and [calibrated views](../services/multiview_landmark_service.py). Share anatomical roles, confidence, transform conventions and validation across hosts. Keep host scene edits in their adapters.

- Find head, torso, pelvis, limbs, hands and feet with connected contours, local thickness, geodesic paths and relative proportions. Track the same limb through adjacent slices. Measure sections perpendicular to its local axis. Test relaxed arms, A and T poses, bent elbows, asymmetry and close limbs. Classify biped, quadruped or unresolved before choosing a template.
- Fit the pelvis, shoulder girdle, spine and skull base first. Infer neck depth from the shoulder plane and head volume. Use the cranial mass rather than nose, hair or mouth bounds. Measure hip sockets, knee and elbow hinge directions, heel, ball and toe contact. Fit local frames, twist distribution, pole directions, IK/FK matching and foot roll.
- Derive the palm frame from the wrist, knuckle row and thumb side. Fit the thumb base inside the palm before fitting the exposed branch. Check opposition, fist closure, neighboring finger independence and tip reach. Respect custom digit counts or offer an explicitly simplified hand.
- Preserve artist locks and mappings. Show the proposed joint, region, evidence, clearance and reason for uncertainty. An interior point in the wrong limb fails. Offer the smallest useful correction, such as a wrist, elbow or head guide, then refit only dependents. Distinguish **ready**, **needs guides**, **simplified by choice** and **blocked** for each requested module.

**Exit** — Compare held-out approved pivots in cm and as a fraction of height or region size. Track median, 95th percentile, worst joint, axis error, automated coverage, false passes and edits per character. Require matching Preview and Build positions, stable nonselected joints and valid bends on the final mesh. Preserve existing limits and derive new regional tolerances from repeated artist labels before locking the blind test.

### 4. Bind by region and verify under motion

- Reuse connected-surface distance and anatomical masks from native binding in the Maya solve. Seed permitted deform joints per region. Exclude controls and reverse-foot helpers. Reserve twists and facial influences for the relevant patches. Use volume solves only on verified solids. Keep chest and arm, adjacent fingers, lips and thighs from sharing weights through proximity.
- Support normalized sparse rows, frozen influences, scoped repaint, mirror, prune and rollback. Use four nonzero weights for the current native runtime. Check the actual target budget before export. Handle rigid accessories separately. Transfer clothing in layer order with clearance checks. Reject cross-side or cross-part projections in [skin transfer](../../maya_tools/Rigging/skin_transfer.py).
- Address Maya’s dense allocation before a production rollout. At 28,874 vertices and 200 influences the plan requests 5,774,800 values, exceeding [the current 2,000,000 limit](../../maya_tools/Rigging/skin_quality.py) even with four nonzero weights per row. Extend block reads to solving, writes, verification and undo. Benchmark peak memory, cancellation latency and duration on both studio densities and a dense reconstruction.
- Show a heatmap of leakage, excessive stretch, collapse, penetration and locked conflicts. Repair the smallest offending patch and rerun every prior passing pose. Compare linear, dual-quaternion and blended skinning only where the host and destination support them.

**Exit** — Every required vertex has finite nonnegative normalized weights, valid influences and unchanged locked values. No unintended movement on neighboring parts. After readback, the neutral body matches the bind mesh. Test both sides and a separately held-out motion set before promoting the bind.


### 5. Build controls and correct the remaining deformation

1. Test actual control motion through an editable rig. Validate the rest matrices, pole vectors, IK/FK matching, stretch limits, mirrored axes, twist and foot roll. All 18 prior Maya builds failed a separate legacy foot check despite passing template checks. Reconcile the expected local axes with evaluated ankle roll, heel lift and planted toe contact on each side. Keep both checks visible until resolved.
2. Compare the posed mesh with skin only, with helper joints, and with shape corrections. For a bad pivot, return to placement. For influence leakage, repair weights. For forearm or thigh twist, distribute rotation across a deform chain. Reserve corrective shapes for residual loss of form, such as a pinched armpit or flattened glute. Show the artist all three versions.
3. Extend [mapped helper placement](../../maya_tools/Rigging/placement/mapped_skeleton_fit.py) with explicit creation, weighting and driving of new helpers. Protect existing DNA, driven nodes and artist sculpts. For a shape, establish the affected patch, pose and driver, let the artist adjust the posed target, invert into bind space and validate the evaluated result. Cache against final topology and bind revision. Share anatomical intent and driver ranges across bodies. Refit offsets on each surface.
4. Extend [transition inspection](../game_engine/deformation/character_motion.py) to full sequences. Sweep into and out of a bend, vary neighboring joints and sample blended transitions. Measure surface inversion in a local deformation frame, area, stretch, volume, penetration, planted foot drift and frame-to-frame jumps. Compare native pose-space and Maya driven-key results at rest, between samples and at peaks. Require zero unintended rest offsets and no double correction.
5. Qualify the face as an optional module. Fit globe centers, lid arcs, brow depth, jaw hinge, lip rims and tongue independently of body success. Use [facial calibration](../game_engine/authoring/facial_corrective_joint_service.py) where the required parts exist. Test blink during gaze, lip seal during jaw motion, asymmetric smiles and cheek combinations. Flag missing geometry for modeling or explicit simplification.

**Exit** — Replay held-out motion without refitting. Resolve both reproduced collapses within the declared range. A correction must improve its target without introducing new failures elsewhere. Verify mute, edit, rebuild, undo, save and reopen, including an artist-edited target. Require a visual review of the side-by-side results.

### 6. Train on anatomy and measure when the model should abstain

Start collecting independent labels during step 1. The staged v2 model reached 1.94% mean core error relative to height across 17 examples in 12 families. Six comparisons regressed against the installed model. With the second topology withheld, three of four cases lacked support in the new regions. The reverse fold had too few families. Keep v2 staged.

- Add independently approved custom sculpts, scans, remeshes, varied proportions and image reconstructions. Capture corrections to pivots, local axes, part boundaries, weights and target shapes separately. Approval of a skeleton does not approve its skin. Preserve provenance and permission to train.
- Compare the current profile predictor with proposals using surface-area sampling, local distances, normals, part labels and landmark visibility. Train for regional joint positions, axes and uncertainty first. Add weight priors after collecting approved weight maps. Keep geometric constraints and a deterministic guided recovery route.
- Report each family, body region and input condition separately. Test random vertex order, different density and triangulation, new edge flow, then entirely unseen bodies and reconstruction sources. Include partial hands, a mirrored axis, fused limbs and an unrelated mesh of identical vertex count. Check stability under remeshing and distinguish a justified abstention from a false pass.

**Exit** — Report automatic coverage alongside accuracy, false acceptance, artist minutes and edits. Freeze validation splits and tolerances before testing. Require independent review, no regressions against the installed model on protected checks, repeatable training and a rollback package before promotion.

### 7. Deliver an artist workflow and verify handoff

Provide one guided sequence for import, cleanup, fit, bind, pose review, corrections and export. Keep overlays for anatomy, uncertain regions, weight leakage, contacts and failed poses. Selecting an issue should focus the camera and open the smallest relevant edit. Preserve locked work and show which later stages must be rebuilt. Offer separate editable project and baked delivery outputs.

- Compare Tech Connector and Maya first using the same character definition, role mapping, reference pose, transforms and calibrated guides. Validate identical decisions through UI and typed commands. Exercise repeat build, cancel, rollback, serialization and two characters in one scene.
- Inspect [GLB exchange](../game_engine/authoring/character_exchange.py) on reimport. Validate skin, UVs, morph targets and baked weights at the current 24 fps sampling rate. Test textures, materials and garment layers separately. Preserve editable controls and driver graphs in the source project. Report any destination limitations before export.
- Retarget a walk, directional strafe, sprint, crouch walk, prone crawl, jump and melee sequence. Check contact and hand placement in Maya and the runtime. Extend the same readback tests to Blender and 3ds Max before reporting parity. Qualify quadrupeds, tails, ears and additional limbs with their own module definitions and motion tests.

**Exit** — An independent artist can reopen the project, change a guide or corrective, rebuild the affected region and play the same motion in the target application. Record the host version, measured differences, approved exceptions and any remaining manual steps.

## First implementation queue

| Priority | Deliverable | Proof to collect |
| --- | --- | --- |
| P0 | Turn the local probes into repeatable tests with labels hidden from inference. Add an independent artist body and a true remesh. | Reproduce the false pass, head warning and two motion failures. Record guided and automatic results separately. |
| P0 | Protect existing work and introduce shared part, frame and revision checks. | A stale preview, changed rig or rejected bind makes no scene edits. |
| P1 | Fix palm attachment, neck and head confidence, then verify foot axes. | New and familiar bodies agree across Preview and Build. An ambiguous case asks for a local guide. |
| P1 | Run the same region-aware bind in both hosts. Add continuous pose sweeps and localized corrections. | Reopened rig retains locks and passes the additional motion set. Compare with skin only. |
| Parallel from P0 | Qualify one real image reconstruction and one artist-cleaned variant through the same tests. | Source, revised mesh, texture comparisons, guide count, repair time and the final playable character. |
| After these pass | Expand training, face, clothing, modular rigs and host coverage. | Separate acceptance reports per module and host, including unsupported cases. |

## Verification scope for this plan

The 14 selected placement, landmark, modeling, generation, binding, exchange and corrective test modules ran in the project environment on Python 3.14.7. **146 passed, one required Maya and was skipped, five subtests passed, one warning.** Maya 2023 standalone ran all six landmark tests successfully, including the skipped case. Maya also logged an EyesShape set-membership diagnostic. The earlier system Python 3.9 run had three import failures because a separate waypoint service requires `itertools.pairwise`. The counts overlap.

The measurements above are disposable local previews and additional posed samples. They establish the current gaps. The original baseline predates the separate hand detector test. No production scene was edited or reconstruction generated. Live artist review, full Maya skin and corrective evaluation, independent new-body accuracy and cross-host round trips remain open.
