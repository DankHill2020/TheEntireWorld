# Production Joint Placement Pipeline

## Goal

Create a repeatable animation skeleton whose joints are anatomically plausible,
inside the character volume, compatible with the existing HumanIK map, and
explicitly marked for artist review when the input cannot support a reliable
automatic decision.

Automatic placement is not considered successful merely because joints were
created. Success means that topology, volume containment, hierarchy, pose, and
confidence checks all pass.

## Rigging implementation log

### Separate footwear and reverse-foot pivots, 2026-12-30

Set T-Pose and the subsequent leg builds use the same footwear selection.
Find the nearest mesh for each side and derive the outward axis from foot
direction and anatomical side. An individual shoe's center can lie outside
its ankle, which previously exchanged the inner and outer bank pivots.
For explicit footwear, place the heel and banks on the sampled sole plane.
The body fallback retains toe-tip height. The distal helpers still follow
the deformation ankle, ball and toe tip.

Maya 2023 tests cover translated, rotated, off-center shoes on both feet
and the explicit ground plane. A two-shoe biped build leveled the arms and
placed both bank pairs on their respective sides of the ankle. On a built
rig, verify that the pivot stays fixed and the ankle rises for each bank
direction. A fixed pivot does not guarantee floor clearance through a full
roll or swivel.

### Maya shoulder and pelvic pivot height, 2026-12-30

A locally matched donor can fit the mesh yet leave a low shoulder or a short
upper leg. On indexed and reindexed studio transfers, compare each A-pose
clavicle slope with the clearance to the actual deltoid cap. Only raise a
low outlier with an interior target. For the pelvis require two near-upright
legs, separate sections below the sockets, compatible left and right lifts,
space below spine1 and interior targets. Use 0.92 of lower-leg height as
the conservative minimum upper-leg height. Translate both sockets and
pelvis together, retaining X, Z and the small height offset. Hipswing
follows the pelvis. Exact surface captures retain their authored heights.
These checks do not infer a universal height for arbitrary meshes.

The volume report records proposed changes under
`reference_height_adjustments`. The final guide report and joint diagnostics
show which targets were used. Selected shoulder and pelvic roles now use
the same available studio reference. Other roles and unrecognized meshes
keep their mapped fallback. On a repeat fit to the same mesh, preserve
unassigned leaf joints under the spine. They previously inherited 3.83 cm
of extra depth per run on one existing hierarchy. A full studio fit now
checks for bound influences before guide creation. The previous bound
scene test failed after orientation when the changing skin deformed the
input mesh. Selected placement checks the affected joints and paired lids,
so a different weighted branch does not prevent an unbound leaf edit.

Maya 2023.3.1, centimeters, disposable scenes unless identified below.

- On Goldie the two upper-arm pivots rose 2.95 cm. Pelvis and hipswing rose
  from 84.084 to 87.557 cm, both thighs from 84.065 to 87.538 cm. Selected
  and full placement agreed within 0.00001 cm. Two successive HIK fits
  took 8.47 and 8.23 seconds. All 268 positions repeated within 5e-13 cm.
  A third pass kept two deliberately moved artist guides within 1e-5 cm.
  A new template on the reconstructed mesh and a shuffled 28,874-vertex
  copy agreed across 280 positions including the reverse-foot helpers.
- Separate mesh solves left Coolaid and Juice unchanged. A different-pose
  Shaka mesh raised only the hip group by 3.47 cm. These are proposals
  from shape comparisons. No other character or approved capture was edited.
- The scoped unbound Goldie edit changed six pivots and 16 twist positions.
  The other 246 positions stayed within 1e-6 cm. Local and world transform
  readback matched through undo, redo and binary reload. Five rotations per
  limb preserved segment lengths and 20%, 40%, 60%, 80% twist locations.
  Two previously edited toe tips retained their approximately 0.086 cm
  off-axis offsets. The strict whole-skeleton validator still reports those
  two offsets on this copy. A diagnostic copy with those offsets zeroed
  passed, as did fresh full fits. The original foot edits were preserved.
- The bound negative control exited before guide creation, leaving 506
  joint matrices unchanged. The Maya suites for placement, geometry, face
  adjustment, HIK face, isolated placement and hand preview passed 126
  tests. Nine offline suites passed 60 and skipped 113 host-dependent tests.

### Goldie skin and control verification, 2026-12-30

The original bound rig and the edited unbound hierarchy were different
snapshots. In separate Maya 2023 copies, match all 24 mesh topologies,
vertex positions and geometry matrices before transferring by influence
name and vertex ID. Bind to the new joint matrices. After the weights-only
cleanup, 84,245 rows on 11 meshes differed by more than 1e-8 from the first
snapshot. Preserve all other skin tables. The Maya weights are normalized
and nonnegative. The highest active count at a 1e-5 threshold was 19 on a
shirt. These are authoring weights with no game-export influence pruning.

Full Build created 20 modules. In the rebuilt file, both knee pole controls
use the existing Foot And Hip space. Over 40 equal increments of a 49 cm
upward and 42 cm forward ankle lift, the largest knee step fell from
60.84 cm with Pelvis space to 6.76 cm on each side. No global rig defaults
changed. The 506 joint matrices were within 1e-5 on reload. Pose checks
covered 56 control settings and two return samples. All 24 skin tables,
bind matrices and skin settings matched after reload. No corrective shapes
were added. Maya standalone logged unavailable USD and editor nodes.

The original rig has a T rest pose and the new rig an A rest pose. Peak
length ratios over all tested edges longer than 0.03 cm fell from 8.207
to 1.796 for the body, 42.287 to 1.864 for the jacket and 24.193 to 1.952
for the pants. These are combined results of the rig and skin changes.
A separate eight-view body-versus-pants test still found exposed samples,
including some worse crossovers. The jacket hem still intersects the pants
on deep squats, high steps and crossovers. Edge tests do not certify
collision-free movement or material fidelity.

### Maya brow evidence and placement, 2026-12-30

The 17 reviewed training records all contained ten named brow stations.
Eight contained both additional tails. Fit separate brow geometry using
the mapped station count and verify its depth on the face. Check local
surface agreement across the arc before using a matching reference patch.
On the 17 source bodies, Maya containment checks passed for 186 of 186
native stations and 204 of 204 stations on twelve-joint targets. The
separate Juice evaluation could not use a displaced hidden skin proxy.
The visible body passed all twelve stations. These checks did not retrain
or promote a model. Maya 2023 needed temporary copies of two newer scenes
without an unsupported display setting. No original assets were saved.

### Maya skull, neck, eye pivots and Fit progress, 2026-12-30

For an indexed or reindexed transfer without a supported surface pose, a
mouth-area vertex patch can displace the skull behind the neck. Compare its
depth with the two ear attachments. If the pivot is more than 32.5% of the
ear span behind them, scale the approved ear-to-skull offset to the local
ear span. Require a centered, level pair, an interior neck section and
interior head and midpoint targets. The final jaw fit stays on the skull
side of the mouth cavity. The report records `bilateral_ear_bases` when the
correction is used. This rule requires ear correspondence.

When a renamed transform has no namespace, match the nearest named ancestor
within its DAG root. This lets a body and separate globes share their
character scope while excluding another character in a sibling namespace.
Confirmed surface matches can supply lid landmarks without shared vertex
indices. Unverified eye pivots on a new studio fit trigger review, including
the eye names in the HIK message.

Maya 2023.3.1 returned `None` after opening a progress window. The HIK action
checks its own initial status on that return path before updating or closing
the window. A live probe confirmed creation and update. Standalone action
tests covered owner refusal, cancellation, rollback, progress and cleanup.
Brow search uses vertical distance to bound candidate scores with exhaustive
fallback. Repeat orientation passes reuse only unchanged, editable frames
within the current fit.

- On Goldie, a combined namespaced eye mesh with a renamed body reproduced
  both incorrect pivots. The corrected fit put both eyes and all 44 lid
  roots within 0.001 cm of the sphere centers. A body-only fit requested
  review for both eyes. The head moved 3.153 cm forward and 1.239 cm up,
  with the existing centered neck base preserved. The 268-joint replay
  passed orientation, bounds and drift checks. The same desktop scene took
  11.54 seconds before and 9.04 then 8.50 seconds after in standalone Maya.
- With all 28,874 body indices shuffled and face winding retained, maximum
  displacement across 95 head, jaw, neck, eye and eyelid landmarks was
  0.000078 cm. On the approved John rig, the reference solve was within
  0.047 cm of the three authored neck and head positions and within 0.010 cm
  of both eye pivots. These are landmark checks, not a skin deformation test.
- A scoped repair on a disposable Goldie scene restored all 268 transforms
  exactly on undo and passed validation after redo. The live repair changed
  only neck, head, throat, eyes and lids in world space. The file remained
  unsaved. Earlier fit reports describe their original run.
- Six Maya 2023 suites passed 117 tests covering placement, geometry,
  isolated runs, HIK face modules, manual facial adjustment and hand preview.
  The overlapping offline selection passed 60 and skipped 104 host checks.
  The HIK parity report was regenerated and checked.

### Maya XML skin transfer and leg twists, 2026-12-30

The Maya exporter writes twelve decimal places with zero weight tolerance.
The importer checks twist layers over shared vertex indices before binding.
A missing or empty layer that would replace a painted twist requires an
explicit choice in Maya. Batch imports skip the mesh. After reading the
file, the importer compares each twist column against its XML values,
including implicit defaults. It uses physical skin columns, restores
selection, and limits automatic rollback to the current import chunk.
Import no longer runs Weight Hammer on vertex zero.

Maya 2023 tests used a four-vertex plane and disposable character scenes.
The initial tests exposed a Windows XML file handle left open on early
return and a selection change when adding an influence. Both are fixed.
The full mesh exposed Maya's near-zero cutoff around 1e-10. Nine decimal
places lost 138 positive values on a second round trip. Twelve preserved
all 107,885 positive weights and produced zero differences across the
entire reimported matrix. The first read of double-precision XML differed
from the in-memory transfer by at most 2.98e-8. Nine import, nine auto-skin,
seven HIK module and 61 offline tests passed. The HIK UI test substitutes
the file chooser and confirmation dialog.

The Coolaid source and its XML contained 16 weighted arm twists and 14
empty leg twists. The Omari and Shaka bodies matched across 28,874 ordered
vertices and polygon connectivity. A separate leg transfer used Omari's
painted distribution and Shaka's saved left shin as the three-twist guide
on both sides. Only four leg roots and 14 twist columns changed across
4,793 vertices. Each vertex kept its existing total within 2.3e-16.
The production Maya file was left unsaved.

On a disposable copy, 18-degree rotations deformed the mesh for all 14
twists. Separate 40-degree ankle turns reduced the number of edges changing
length by more than 40% from 18 left and 13 right to zero on either side.
Maximum rest displacement was 0.014 cm. Undo, redo and binary reopen passed.
Deep squat and raised-leg tests still showed stretching near the hips.
The test scene loaded without scene scripts and reported unknown editor
nodes. No cross-application round trip was performed.

### Maya arm IK pose targets, 2026-12-29

The standard limb builder creates its arm pose targets directly under
`Do_Not_Touch` before snapping and constraining them. Each arm registers
only its own targets for removal. Isolated additional limbs use their own
hidden measurements group so they cannot claim the shared container.

The saved Shaka rig was already skinned, so the earlier unskinned
adjustment test stopped at its skin check. A separate Maya 2023 session
opened the rig with scene scripts disabled and tested grouping, undo,
redo and both hand controls at FK, 50% blend and IK. All sampled matrices
matched exactly before and after grouping. The open scene then received
only the six parenting changes in a single undo step. All six helper and
506 joint local and world matrices were unchanged. The file was left unsaved.

Teal and Plum each built 20 modules and 292 controls in centimeter scenes.
Both passed undo, redo, binary reopen and left arm removal and rebuild.
The right targets kept their UUIDs. Both skins kept all 61 influences and
every weight. Maximum sampled arm matrix error across reopen was below
9e-9 with a 1e-5 tolerance. Seven Maya tests and 49 offline checks passed.
The existing twist volume warnings were unchanged.

### Maya HIK Apply and Full Build, 2026-12-29

In Maya 2023, unchecking Enable Adjustment Rig on Shaka after a mirrored
brow surface edit reproduced the final studio validation failure. Two
unmapped children under the spine already had a half-turn in jointOrient
when the session started. Apply now composes the existing local rotation
in the joint's rotation order for editable, unskinned helper children in
the session snapshot. This runs before strict studio validation. It keeps
locks and degrees of freedom intact. A failed check restores the offsets
and leaves the adjustment active. No joint names or asset IDs select this
behavior.

The original open session accepted its one brow edit. The largest local or
world matrix element change over 268 joints was 2.45e-16. A separate
standalone copy passed the same checkbox action, Undo, Redo and all 20
Full Build modules. Both middle brow controls moved their respective joints.
Maya reported unrecognized editor nodes and invalid or unused mesh components
on the eyes and belt at load time. The production file was left unsaved.

The Maya builder now uses full DAG paths for joint identity and leaf names
for new nodes. Brow controls follow the mapped order, including short
chains. Occupied names block the build before renaming. The UI skips
one-point brows. Mouth weights follow constraint target order. IK and pole
control names resolve from the limb chain. Shallow knee bends retain the
authored plane. A replayable local transform places each finger IK root
under its metacarpal control.

In Maya 2023 with the HIK window offscreen, Full Build took 13.30 s on
Teal and 11.86 s on Plum after Auto Detect. Both built 20 modules and
292 controls. Each retained the 61 original skin influences and every
weight. Both passed one-step undo, redo and binary scene reopen, including
brow, upper lip and jaw motion checks. Maximum matrix error against the
built rig was below 5e-9 on reopen. Against the source pose the finger IK
solve shifted some pivots up to 0.461 mm and some twist frames changed
slightly. Face transforms matched within 1e-5 in centimeter scenes.
On Teal, Remove Full Rig cleared all controls and retained all source
joints. Some finger transforms still differed from the original rest pose
after removal. Auto Detect and Full Build then restored 20 modules and
292 controls with unchanged skin weights. Brow, lip and jaw checks passed
again after rebuilding.

The five mayapy suites for HIK face modules, manual adjustment, facial
adjustment, placement and geometry passed 132 tests. The targeted Python
workflow, mapping, detection, HIK host and parity suites passed 49 tests.
The generated HIK matrix passed its consistency check. No production
skin, approved capture or training profile was saved.

### Shared finger placement and Maya skin checks, 2026-12-29

On fresh custom Builds, the old branch pass displaced previously corrected
knuckles. Geometry and optional calibrated hand observations now both feed
the studio pass. Only complete measured sides receive it. Recheck the live
forearm constriction, thumb pad, digit order, dorsal sections, retained
metacarpal spread, 02-to-tip planes, signed template frames and centered
caps. The 62.5% depth target is a constrained fit across the long finger,
tapered toward its cap. Preserve pronounced mesh curvature. Restore the
4 degree thumb rest bend after centering where possible. Report an unsafe
bend, excessive thumb base offset, backwards segment or lost cap for review.
The rig retains XYZ channel access and local Z as its preferred curl axis.

The optional hand input uses world metres and reviewed HIK slots. Only
longitudinal hinge suggestions can survive the live geometry and motion
checks. Preview and Build screen alternating curls, isolated curl and
opposition before accepting external suggestions. The Auto Skin bend check
now includes the independent thumb probes. No installer, model weights,
approval record, production scene or trained profile changed.

| Custom input | Thumb labels | Earlier mean mm | Final mean mm | Final all-digit mean mm |
| --- | ---: | ---: | ---: | ---: |
| Quaternius female | 8 | 6.94 | 2.36 | 4.68 |
| Quaternius male | 8 | 9.37 | 2.91 | 4.77 |
| Female quad remesh | 8 | 8.67 | 3.30 | 4.46 |
| Manny quad remesh | 8 | 18.91 | 7.32 | 6.46 |
| Lester Phoenix quad remesh | 6 | 27.66 | 3.71 | 4.29 |

These are development comparisons on disposable meshes in Maya 2023
standalone, Y up, +Z forward, cm. Earlier A-pose snapshots already include
curled-finger recovery. The female remesh reuses the original reference.
Lester lacks terminal targets. Across the three Quaternius cases, adding
MediaPipe increased mean digit error from 4.63 to 4.79 mm. Leave it opt-in.
On a remesh with the right side withheld, all 62 sampled transforms matched
their respective geometry or assisted builds to within 0.001 mm. Supplying
unrelated observations on shuffled Juice and Mayan Woman never invoked the
fallback. Their finger means remained 4.80 and 1.48 mm. Replacing the
remeshed female rig moved its 42 hand and wrist samples by less than
0.001 mm. Undo and redo each reproduced the expected snapshot.

Two new front image fits, Teal and Plum, use stripped CC0 base geometry for
depth and fingers, then Maya polyRetopo. Both are closed quad meshes. They
have no independent joint targets. These cases exercise changed silhouettes,
edge flow and vertex order. They do not establish accuracy on independently
reconstructed fingers. Both passed nine additional limb and spine tests and
a 97-frame saved Maya hand playback. All seven geometry builds passed 56
individual hand poses. Five optional MediaPipe builds passed another 40.
All twelve skin operations recognized both hands, used 61 drivers and at
most four influences per point, and passed undo and exact weight redo.
No grip contact, object collision or corrective quality claim is implied.

Remaining review includes Manny's jaw tip, eight facial joints on Lester,
Manny's 13.61 mm right thumb terminal discrepancy and the Quaternius
female wrist differences up to 40.31 mm. RenderMan plug-ins requested by
the studio template were absent. The clean examples contain only the
measured Maya hierarchy, bend metadata, mesh, material and bind, plus keys
in motion copies. Rig and motion scenes reopened and retained the tested
pivots and weights. The Maya suites passed 43 placement, 9 skin, 5 hand
preview and 6 multiview tests. The offline run passed 220 tests and five
subtests, with one warning and one Maya-only skip covered in Maya.

### Studio hand fallback and MediaPipe evaluation, 2026-12-29

Fresh studio Builds now measure the connected finger surfaces around the
live Maya wrist and elbow when topology correspondence is absent. Complete
hands seed the final centering and orientation passes. A tip that drifts
halfway to a different cap, or an unresolved hand, requires review.
Saved custom thumbs skip generic atlas rest-bend and depth re-fitting.
The optional [hand comparison](../../tech_connector/docs/HAND_LANDMARK_EVALUATION.md)
is read-only. It runs the local detector outside Maya. No model is shipped
or invoked from Build. Existing HIK mappings and approved positions have
precedence.

In Maya 2023 standalone, a previously accepted 82.62 mm index-tip error
on the Quaternius quad remesh fell to 5.70 mm. The 40-point mean went from
20.97 to 5.16 mm. Repeated Build drift stayed under 0.001 mm across 42 hand
and wrist points. Undo and redo matched both snapshots. Original female and
male means were 5.06 and 5.63 mm. All three custom studio Builds bound with
both hands recognized, 61 drivers and four influences per vertex. Actual
deformations and tips passed 12 alternating curls, including idle neighbors.
Shuffled Juice and Mayan Woman took the original studio route and measured
4.80 and 1.48 mm respectively. No production scene was saved.

Five additional disposable detector-guided fits passed 30 Maya pose samples
within 1e-6 m world pivot error. Only 13 of 36 suggested bends improved on
the three unfamiliar surfaces, representing two bodies. Leave the detector
advisory. True image reconstructions, fused or gloved hands, grasp, thumb
opposition, animation controls and live artist review remain open.

Regression runs covered 215 selected project tests with five subtests,
one skipped Maya-only test and one warning. Maya ran 42 placement,
nine skinning, three hand preview and six multiview tests, including the
skipped case. Maya reported FBX EyesShape set membership errors and
missing RenderMan plug-ins on template import. Rendering was not tested.

### Unfamiliar mesh placement, hands and binding, 2026-12-29

The Garden imported character preview now reports cleanup and placement
separately. It works on copies, measures the shoulder and neck sections,
stabilizes broad wrist constrictions and fits the thumb into the palm.
For open hands it finds where each pair of adjacent fingertips first
connects on the descending surface, uses those three web heights and local
digit widths to seat the knuckles, then checks palm depth. The inner bends
still use estimated proportions. Shared knuckle weights fade into isolated
digit chains. A wrist-only fallback is reported and still allows body
checks. See the [ML comparison and next experiment](../../tech_connector/docs/CUSTOM_MESH_RIGGING_PLAN.md#visible-landmarks-and-learned-rigging).

**Geometry path.** Stripped Juice and Mayan Woman bodies, two Quaternius
bodies and a disposable Maya polyRetopo copy of the female body passed the
13 configured tests and five extra poses, with the latter checked with and
without correctives. The inputs were reordered. No reference transfer,
source skeleton, skin or learned model supplied the fit. The remesh has
5,526 quads and 5,528 weighted points. Its editable rig saved and reopened
with a rest error below 1e-12 m. Read back 11,052 triangles and 292 joints
from the GLB. No source textures. The placement figures below are Euclidean
world errors in cm after the same axis and unit alignment as the baseline.
Juice uses the previously measured −5.49146 cm Z conversion.

| Comparison | Previous | Current |
| --- | ---: | ---: |
| Juice neck base | 5.59 | 0.82 |
| Juice thumb bases, left / right | 10.85 / 11.08 | 0.39 / 0.45 |
| Mayan Woman neck base | 2.59 | 0.72 |
| Mayan Woman thumb bases, left / right | 7.10 / 6.40 | 0.55 / 0.52 |
| Remeshed female mean knuckle error, eight long fingers | 3.145 | 0.391 |
| Remeshed female mean over 32 long-finger landmarks | 1.740 | 0.421 |
| Remeshed female worst of those 32 landmarks | 4.249 | 0.755 |

The last three rows compare the shared-cut and web-based fits against the
same original Quaternius reference. Compare MCP, PIP, DIP and tip by role
(reference 01/02/03/05 to studio 02/03/04/05). These are development
characters, including two versions of the same shape. Keep this evidence
separate from a blind evaluation or an image reconstruction.

**Maya 2023 standalone.** Created the native fits as world joints in new
centimeter scenes. Bound with the actual Maya auto-skin command, 61 implicit
studio drivers, four influences maximum. The new solve propagates over the
surface, honors masks and locked weights and checks the preview identity.
An adapter failure no longer falls through to an unrelated Maya bind.
New full four-influence studio binds can condition bends and share digit
weights when measured fingers agree with the live joints. Explicit palettes
stay separate. The independent Maya studio Joint Placer still has its own
placement path. This test does not qualify a complete interactive HIK build.

- Both Quaternius bodies and the remesh passed 18 measured poses each in
  original and shuffled order, including a 76° lift, ~105° knee bend and
  combined elbow and finger curl. No remote-weight flags. Maximum readback
  delta across corresponding posed points was zero. Undo removed the skin
  and redo reproduced the weights. The wider 90° hip sweep still reports
  one distortion on each side of the male body.
- In the Juice scene the lower-leg probes overlapped on 26 vertices.
  Assigning overlap by nearest segment keeps deliberate opposite-leg motion
  detectable. Seven actual Maya pose checks passed with both the default
  palette and an explicit 91-driver palette. The authored hand pivots did
  not qualify for automatic digit refinement. The separate 120° knee sweep
  still reports 260 distortions per side and arm stress poses retain
  3–12. Inspect those regions before production approval.
- 206 selected project tests and five subtests passed with one warning.
  The Maya-only skip passed in the six-test Maya landmark suite, which
  logged an EyesShape set diagnostic. All nine Maya auto-skin tests passed.
  Regenerated and checked the HIK matrix. Tests include negative controls
  for cross-limb motion, disconnected fingers, locked weights, changed
  previews and failed writes.

Local evidence is under `.tech_connector/custom_fit_1798529594351/`.
See `results.json`, `verified_hands.png`, `maya_confirm/`, `juice_confirm/`
and `verified4_nulngj8i/Sculpt.glb`. No production scene or training
target was edited. Artist review of grips and contact, unseen characters,
real image reconstructions and interactive host round trips remain open.

### Custom mesh rigging baseline and plan, 2026-12-29

See the [custom mesh rigging plan](../../tech_connector/docs/CUSTOM_MESH_RIGGING_PLAN.md)
for the proposed image and modeling workflow, acceptance tests and delivery order.
These are diagnostics on disposable geometry, separate from the reference-assisted
Maya builds below. No runtime or production asset changes.

On unlabelled bodies the native preview accepted Juice despite 10.85 and
11.08 cm thumb base errors. Mayan Woman required head review at 8.05 cm.
The two Quaternius bodies passed 13 standard poses after repair, then showed
collapse on a higher arm lift and deeper knee bend with and without correctives.
Keep anatomy, skin and motion checks independent. Local measurements and logs
are in `.tech_connector/custom_mesh_plan_1798528690740/` under the tools root.
The project environment passed 146 selected tests with one Maya skip.
Maya 2023 standalone passed all six overlapping landmark tests.

### Shaka and Omari training, Juice neck and thumbs, 2026-12-29

**Capture and approval**. Added three training examples and their registry
entries. The evaluated T pose of Omari and his A bind pose are separate
observations in the same family. The T pose differs from skin bind by up to
41.89 cm. Use the evaluated body with that frame. Excluded nine rig helpers
and two asymmetric auxiliary arm twists on the A pose. The unskinned
Desktop Shaka file is the artist-reviewed Joint Placer snapshot. Retained
its generated source history, including its Coolaid ancestry. The new
approval check in `joint_placement_ml.py` requires the reviewed source and
saved pivot digests to match. The unrigged production Shaka scene supplied
no labels. No production scenes, weights or artist sessions were changed.

| Capture | Retained pivots | Surface samples | Family holdout error / height |
| --- | ---: | ---: | ---: |
| Omari T | 262 | 5,217 | 1.95% |
| Omari A | 276 | 5,372 | 1.32% |
| Shaka | 264 | 5,266 | 1.14% |

**Learning**. The registry now has 17 examples in 12 families. Four examples
from three families have the Coolaid graph. Juice remains outside training.
A lowered arm shifts the widest part of the silhouette across several height
bins. The regional learner now predicts offsets from the height and half-width
of that peak and the rise toward the shoulder. Training, held-out fitting
and `placement_profile_validation.py` share one regional fit. The new model
format is v2. Existing v1 predictors and the capture format remain supported.
On identical family splits, two retrains produced identical files. Means are
percent of height. The comparison below uses the same 17 cases on both runs.

| Error | Direct profile | Outline offsets |
| --- | ---: | ---: |
| Core mean | 2.55% | 1.94% |
| Worst case | 5.60% | 3.70% |
| Forearms | 2.41% | 1.67% |
| Hands | 4.97% | 1.22% |
| Digits | 5.63% | 1.34% |

The neighbor mean was 3.01%. All other regional metrics, indexed models and
neighbor errors were unchanged in this comparison. **Keep the candidate
staged.** Compared with the installed 11-example model, the promotion gate
flags profile shoulders and spine plus indexed face core, forearms, hands and
shoulders. Leaving the entire second topology out supported only Omari T
for the three new regions. Three of four cases abstained and the reverse
fold lacks enough families. Shaka shares prior placement history with
Coolaid. Family splits alone cannot establish independent artist ground truth.
The candidate's 56 profile-only predictions matched after a separate seeded
shuffle on Juice and Mayan Woman. Unknown scans and remeshed characters
still need independent examples.

**Placement**. Traced studio Preview, Build and selected fits in
`joint_placer.py`, `placement/body_fit.py` and `placement/reference_meshes.py`.
The verified raised-arm transfer uses the shoulder plane and an interior
thoracic chain shared by Preview and Build. The wrist section and knuckle row
locate a displaced thumb base, tapering the offset to zero at the distal
hinge. An exact approved surface can provide a complete, contained thumb
even with no index correspondence. Incomplete and folded chains cannot
override an indexed fallback. The approved Shaka and both Omari builds
recovered thumb joints 01–03 within 0.001 cm. Omari's section fit moved
the tips by up to 0.364 cm.

Juice's evaluated body is 191.31 cm tall. Compared world pivots with the
authored rig in the previously measured proxy frame (Z −5.49146 cm).
These are full Maya studio builds with the installed weights.

| Pivot error in cm | Previous | Current |
| --- | ---: | ---: |
| Spine5_Tip | 3.037 | 0.565 |
| Neck 1 | 4.351 | 0.586 |
| Neck 2 | 2.192 | 0.708 |
| Thumb 01 left / right | 3.549 / 3.554 | 0.889 / 0.889 |
| Thumb 02 left / right | 1.504 / 1.524 | 0.475 / 0.620 |
| 29 core anchors | 1.795 | 1.529 |

The original unaligned benchmark rose from 2.722% to 2.882% against its
3% limit. Mayan Woman stayed at 0.140 cm mean. No benchmark was changed.

**Repeatability in Maya 2023**. Signed patch transfer had abstained on 14
under-eye pivots. These followed the head again on every fit. Missing labels
now use supported offsets from eye corners and a local face intersection.
Their second-build shift fell from 4.77 cm to below 1e-9 cm. Largest
remaining positional difference was 0.00198 cm or less at an index tip.
Maya's world-matrix edit replayed local values as world values on Redo.
Reproduced on a translated, rotated two-joint chain and consolidated those
writes in `placement/joint_axes.py`. The face, limb, spine, skeleton and
selected-fit callers now record the local matrix once. Selected Juice neck
and thumb refits recovered all six pivots within 1e-6 cm. Protected world
matrices, undo, redo and binary scene round-trip passed at 1e-6. A 20-degree
Z rotation moved each distal thumb by about 3.45 cm. A 15-degree neck X
rotation moved the skull tip by 0.53 cm. Unrelated matrices stayed fixed.
This tests joint frames in an unskinned copy. Skin deformation and explicit
artist review of the result remain open.

The isolated runner rebuilt ten scene/pose inputs 18 times across both
topologies. Each produced 280 studio joints and 12 reverse-foot helpers.
Order checks covered Juice reversal, random shuffle, a same-digest bilateral
permutation and shuffled Omari, Shaka and Mayan Woman. All 280 positions
agreed within 1e-5 cm on each input. No outside pivots or anatomy errors.
Pelvis and template foot checks passed. **All 18 still failed the separate
legacy foot checks** for ankle roll and, on some rigs, toe axes or mirror
symmetry. No deformation, performance or cross-host parity claim.

Added regression cases to `tests/test_maya_joint_placement.py` and
`tests/test_placement_profile_validation.py`. Nine Maya suites passed 136
tests. The overlapping offline selection passed 69 and skipped 130. The HIK
matrix was regenerated and checked. See the local report in
`.tech_connector/neck_hand_1798525162516/validation.json` for the input
reports, repeat checks, training comparison and test counts.

### Approved training and vertex order, 2026-12-29

Ran Maya 2023 standalone on disposable copies with the production template.
Preview and Build in `mocap/hik_ui.py` already enable studio references for
unmapped characters. Mapped rigs keep their existing selection path. No source
scene was saved, no artist session was modified and no model was activated.

**Training**. `train_existing_references.py` now verifies all stored surface
samples on the evaluated shape and accounts for legacy transform bounds.
The live registry grew from 11 examples in eight families to 14 in ten.
Added John Healthy, Tay Infant and Coolaid with the preferred October 27
thumb corrections. Refreshed Lost Soul Kid. The four records matched 21,613
samples and preserved 1,127 approved pivots within 7.12e-15 cm in world space.
Twelve examples have the Danni/Mayan graph and one has the Coolaid graph.
John's earlier record has no connectivity proof and contributes profile data
only. Juice's evaluation answers remain outside training and reference lookup.

Two staged runs and a retrain from the installed examples produced identical
candidate files. Family holdout mean was 2.47% of height versus 3.27% for
shape neighbors. The incumbent scored 1.92% on a smaller, different cohort.
Coolaid was the sole lowered-arm example and reached 7.29%, exceeding the
5% case limit. The existing regional gates also flagged regressions.
Only the first-to-second graph holdout had sufficient families. A second
independent family on the Coolaid graph would improve coverage, but the
reverse holdout still requires the full training minimum. Keep the existing
weights. No model accuracy claim follows from the studio fit scores below.

**Correspondence and fitting**. `joint_placement_topology.py` now exposes the
same fingerprint function for polygon streams. `vertex_correspondence.py`
builds a unique directed edge from neighborhood labels and walks a closed,
consistently wound surface. Two index-only records under `vertex_orders`
were captured from Danni Young and Coolaid after checking their approved
signatures. Recreate a record by calling `capture_vertex_order` with
`MFnMesh.getVertices()` counts and indices, object-space XYZ triples and
the approved vertex count, face count and connectivity digest. A traversal
must reproduce the entire indexed polygon digest. Check even an identical
digest because swapping bilateral vertex pairs can preserve polygon cycles.
Ambiguous recovery does not supply indexed data. Raw mesh and skin identity
remain separate. Reordering is distinct from remeshing.

- `placement/reference_meshes.py`, `placement/reference_landmarks.py` and
  `joint_placement_ml.py` use the verified indices, including facial triangles
  and thumb axes. Profile-only inference skips index recovery. All installed
  predictions agreed across original, reversed, two random permutations
  and a same-digest symmetry (12 roles on Juice, 34 on Mayan Woman).
- Same-surface recognition can reuse approved training poses with matched
  proportions and every sampled surface distance within 1e-6 of height.
  Keep those examples out of general cross-character reference ranking.
  `joint_placer.py` preserves supported spine depth on the final midline,
  correcting a 0.0403 cm drift found on Tay Toddler during testing.
- On strongly raised arms, use the local deltoid normal and a contained
  cross-section instead of extrapolating the combined clavicle patch.
  Coherent local shifts refine thoracic heights and skull depth. Restore
  the distal thumb reach together with its knuckles before section fitting.
  `placement/placement_checks.py` rejects a terminal segment folding back
  into the hand even if its center and local axes passed.

**Joint readback**. Mean error across 29 core points in cm. The last column
measures the largest change in any of 280 studio positions after reversal,
seeded shuffle or a bilateral permutation preserving the original digest.

| Body | Before | Before reversed | Current | Current / height | Max change (cm) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Juice | 2.427 | 4.912 | 1.795 | 0.938% | 2.92e-9 |
| Mayan Woman | 0.838 | 2.422 | 0.140 | 0.093% | 2.12e-13 |

Juice's comparison uses the hidden skinning body's recorded bind transform
(Z -5.49146 cm from authored rig to proxy). This reconciled 24,293 of 24,564
visible samples within 0.0001 cm. The unchanged historical regression in
its original frame measures 2.722% against a 3% limit. Shoulder errors fell
from 6.09/6.12 to 1.10/1.15 cm and thumb tip errors from 5.49/5.87 to
0.60/0.64 cm. Review the neck (4.35 cm) and thumb bases (about 3.55 cm).
Mayan Woman matched all 5,488 samples of an approved training pose. This
is known-surface recovery. Only the crown and two grounded toe terminals
differed by over 0.0001 cm from the authored pivots.

The 14 builds also included John Healthy, Danni Young, Tay Toddler, Coolaid,
Omari and Shaka. Each returned 280 joints plus 12 reverse-foot helpers.
Pelvis and template foot checks passed. No outside joints, reversed digit
tips or core anatomy issues were reported. **All 14 still failed the separate
legacy foot checks** described below. Do not report a fully passing regression
suite. Skinned motion, unknown remeshed bodies and artist review remain open.

Use `joint_placement_regression_runner.py --isolated` with one declared
case and a fresh report path. Repeat with `--reverse-vertex-order` and
`--shuffle-vertex-order 23` separately. Compare `final_studio_positions`
by joint name. The focused suites cover correspondence, training, isolated
placement, profile evaluation, joint placement, geometry, facial adjustment
and multiview landmarks. Maya Python passed 115 tests. Offline Python passed
66 and skipped 123 host checks, overlapping the Maya selection. The HIK
matrix was regenerated and checked. No HIK feature parity change is claimed.

### Production bodies and profile transfer, 2026-12-28

Maya 2023 standalone, centimetres, evaluated world-space meshes. The isolated
runner imports one declared body with scene scripts and nested references off,
then rebuilds its geometry in an empty scene without its skeleton, skin, guides
or rig hints. Shaka uses an explicit compatibility import for a Maya 2024
file. These runs test fitting. They do not certify deformations under motion.

| Evaluated production bodies | Result with studio references enabled |
| --- | --- |
| John Healthy | The 28,982-vertex revision matched 5,386 surface samples. The 29 core anchors averaged 0.25% of height from the approved positions. |
| Danni Young, Mayan Woman, Tay Toddler | All three 29,094-vertex meshes produced complete hierarchies. The preview now shortens overextended toe tips along a supported forefoot section. |
| Juice | The 28,874-vertex mesh used a Coolaid reference. Mean error was 2.79% against a 3% case limit. Inspect shoulder and foot depth before sign-off. |
| Coolaid, Shaka, Omari | Each 28,874-vertex mesh completed the same checks. The source for Shaka is the local shakaDefA file. |

All eight produced 280 studio joints plus 12 reverse-foot helpers. No core
anatomy, containment, pelvis or template-hinge failures were reported with the
production settings. Only John and Juice have independent core baselines in
the regression manifest. The remaining six are smoke tests. Strict legacy
foot validation still fails on roll, channel or symmetry requirements. It
assumes a horizontal Z hinge and vertical Y. The supplied template uses a
horizontal Y hinge with upright Z. The separate template check measures
axis transport, signed X, toe rotation, ground contact at mesh minimum Y,
pivot stability and segment length. It never overrides the legacy result.

**Testing topology dependence**

- The solver excludes regression baselines from the atlas. Evidence records
  the match type, profile regions used, abstentions and final Maya transforms.
  Foot and crown endpoints use the measured surface. Reordering the vertices
  of John and Coolaid changed their 29 core positions by at most 0.000068 cm.
  The four reordering tests preserved profile features and predictions,
  including abstentions. The reordered Juice mesh still needs both thumbs
  and pelvis placement reviewed. Mayan Woman lost the reference match and
  some pivots moved over 5 cm. Those bodies need more geometry-only work.
- With studio reference transfer disabled the mean anchor errors rose to
  2.35% on John and 3.75% on Juice. The installed learner alone proposed
  12 of 29 roles for each. ML may still use its own verified indexed features
  when only studio transfer is disabled. Use `allow_indexed=False` to measure
  the silhouette branch separately.
- The staged model used 11 approved examples, eight character families and
  one connectivity hash. Leaving families out gave 1.92% mean error against
  3.03% for shape neighbors. This result cannot establish topology transfer.
  `placement_profile_validation.evaluate_approved_profile` checked all 5,294
  Coolaid samples against the preferred approved snapshot before evaluating
  the external fold. No Coolaid samples entered training. Installed profile-only
  inference abstained on all regions. The body distance of 6.706 was above
  the 1.956 training limit. Offline face estimates still require runtime
  correspondence. No model or registry was promoted.
- On unfamiliar inputs, verify model support before admitting landmarks.
  The Quaternius female and male builds had mean mapped-joint errors of
  1.89% and 2.01% after aligning profile depth. A shorter, wider generated
  starter had 8,808 vertices and zero boundary or nonmanifold edges after
  fixing triangle winding. The adapter triangulated seven simulated landmarks
  from two calibrated views on this mesh. Reported positions matched the
  resulting Maya joints. Generator and camera simulations cannot validate
  a real image reconstruction or detector.
- A detached finger fan now follows the fitted forearm before volume fitting.
  Manny builds but requires review for open geometry and the jaw tip.
  The physically Z-up Lester fixture is rejected before template import.
  The legacy foot disagreement remains open on the other completed builds.

From the project root, use a fresh report path on every run. Add
`--reverse-vertex-order` for the same geometry with permuted vertex indices.

```powershell
& 'C:\Program Files\Autodesk\Maya2023\bin\mayapy.exe' maya_tools/Rigging/joint_placement_regression_runner.py --isolated --manifest maya_tools/Rigging/joint_placement_regression_cases/manifest.json --case studio_john_healthy_approved --report .tech_connector/john-fit-new.json
```

The six targeted Maya suites passed 94 tests. The offline selection passed
313 tests and skipped 115, including host-specific tests. These counts
overlap. The HIK audit checked the generated matrix. Further acceptance needs
independent approved poses from the second topology, actual reconstructed
bodies with known camera calibration and visual checks of skin deformation.

### Earlier implementation notes

This milestone covers mapping, fit, bind-pose safety and selected HIK workflows.
The [HIK feature matrix](../../tech_connector/docs/HIK_FEATURE_PARITY.md) links
703 controls and event rows, 154 signal connections, 198 UI functions and
38 workspace operations to their implementations. Use the behavioral table
for tested scope. The source tables also list controls inferred from loops,
host gates, service calls and unresolved paths. Dynamic menus, runtime signal
delivery and evaluated outputs still need host checks.

### Implementation sequence and acceptance

| Phase | Current evidence | Next acceptance check |
| --- | --- | --- |
| 1. Discovery | Traced Maya and TC launchers, mapping, fit, build, evaluation and typed operations. Established a baseline and generated the matrix. | Exercise remaining indirect callbacks, hidden states and command payloads in the actual host. |
| 2. Placement | Corrected scoped lookups, geometry, body and detail placement, orientation and readback. | Fit a disposable full studio skeleton to approved bodies. Inspect pelvis, shoulder, head, foot contact, face depth and guide overrides from several angles. |
| 3. References | Audited approval, priority, features, support and staged updates. | Recapture missing profiles from approved geometry and compare every region by held-out family before any promotion. |
| 4. Shared infrastructure | Reused mapping and symmetry roles, character definitions, surface math and graph evaluation. | Compare axes, units, handedness, joint orientation and rotation order on the same rig in all four hosts. |
| 5. Automation | Tested native biped and quadruped controls, limb targeting and repeated builds. | Add quadruped torso, tail, muzzle and ear coverage. Test nonstandard chains, module edits, pinning and reverse feet. |
| 6. Host workflows | TC ran offscreen, Maya ran standalone and Blender ran in background. | Run the complete interactive workflow on clean disposable scenes in TC, Maya, Blender and Max. Include undo, cancel and file reopen. |
| 7. HIK parity | Traced UI and service coverage, implemented missing native callbacks and fixed dispatch. | Resolve retarget definition payloads, compare preview with bake and measure contact drift, IK/FK continuity and source preservation. |
| 8. Skin and deformation | Corrected TC sparse skin import, validation and batch rollback. Tested Blender FK deformation. | Compare automatic weights, manual edits, transfer, FACS and corrective deformation under extreme poses on fitted bodies. |
| 9. Interchange | Exercised local serialization and conversion contracts. | Qualify all 12 directed transfers between the four hosts. For every pair check local and world matrices, names, skin, controls, takes and unsupported data on return. |
| 10. UI and AI | Added progress, failure messages, profile I/O and command coverage checks. | Run the same scene action through UI, script and AI dispatch, then compare scene deltas and undo. |
| 11. Maintenance | Consolidated repeated mapping and graph checks, scoped caches and updated depot guidance. | Profile a dense multi-character scene, separate reference I/O from geometric queries and replace obsolete paths only after checking consumers. |
| 12. Qualification | Ran the focused regressions below. | Repeat on production-like fixtures including stairs, locomotion, hand contacts, prop space switching and full save/reload. Record time, memory and artist review. |

### Paths and findings

Maya enters `mocap/hik_ui.py` through `fit_template_to_selected_mesh`.
The HIK Reference bounds lookup. Explicit body and face assignments take priority
over inference. Unresolved, ambiguous or foreign assignments must be reviewed.
A partial selection enters `fit_selected_mapped_joints`. A full fit enters
`build_basic_biped_skeleton`, captures authored guides, solves proposals,
and chooses the mapped or studio path. The specialized studio path remains active
for its template signature. The experimental `STUDIO_HIERARCHICAL_FIT` switch
remains off. Fit defers reverse-foot snapping to the explicit T-pose action.

- Mapped fitting scales the hierarchy, applies core targets parent first, places
  twist and corrective details, builds limb frames, verifies digits and then
  fits the face. Forearm length sets hand scaling. A wrist is distinct from
  a silhouette extremum. Three- and four-segment digit chains are supported.
  A leaf suffix previously let the wrong toe win. Clearing transverse offsets
  during bend setup could collapse the leg after a valid preview.
- Signed local depth follows the matched surface. Eye fitting uses robust
  sphere samples. Lid tips use the chosen shell. Brow spacing may come from
  scene landmarks while skin sets depth. Incomplete arcs are guarded.
  Orientation changes preserve children in place. Detaching and reparenting
  previously renamed siblings. Duplicate snapshot labels now retain paths.
  Selected lids preserve neighboring locks, degrees of freedom and transforms.
  Detached helper chains stay out of deformation channel edits. When reusing
  a studio skeleton, only sibling reverse-foot chains contribute to the count.
- Mapping and mesh queries are scoped to the operation. Mesh identity includes
  connectivity and world points across visible shapes with legacy compatibility.
  Finger centering measures before iterating again. Stage progress, timing,
  cancellation and undo ownership run on the host thread. Inspect the root
  detail report or `PlacementResult.detail_placement_report`. For mapped core
  roles, `anchor_stages` records initial world and local matrices, accepted
  position and subsequent changed matrices. `final_readback` records the
  proposal, confidence when present, actual world pose, displacement, outside
  flags and anatomical checks. Full per-vertex and per-solver provenance remains open.
- In TC, the literal HIK window dispatches to `tc_hik_ui_host.py`, the shared
  rigging workspace contract, the native adapter and `EditableRigGraph`.
  Selection and hierarchy preflight precede writes. JSON profiles keep body
  indices and ordered face chains, including partial legacy loads. Character
  definition stores a reference pose locally. FBX export remains separate.
  Native skin import validates a batch before editing, respects editable mesh
  and influence identity and preserves bind metadata. Older v1 files without
  topology permit only count and index checks. Maya XML is a separate format.
- A structurally valid TC graph had 89 displaced joints out of 107. Parent
  transforms were applied twice, HIK enumeration chained unrelated digits,
  and IK used a local axis as the rest bend plane. Controls now use the
  row-vector convention `local = world @ inverse(parent_world)`. The solver
  respects the authored bend plane, straight extensions and twist offsets.
  The quadruped pole follows the in-plane knee displacement and the lower
  solver uses a separate foot-space hock target.
- TC HIK stages the skeleton separately from the mesh, retains constraint
  order, and compares the fully connected candidate against the live pose
  before committing. It refuses nonfinite or changed joint matrices above
  an absolute 1e-6 matrix norm. Generated records carry ownership IDs.
  Identical builds reuse matching records. A conflicting mapping or existing
  name requires review. Removing a tracked build guards child nodes, external
  constraints, connections and layered control animation. Biped shape edits
  survive removal and rebuild with the same assignments. Legacy module tags,
  individual module rebuilds, arbitrary custom drivers, multiple simultaneous
  biped builds and conversion through other entry points need separate checks.
- Blender scopes edits to the target armature, applies world-space corrections
  and transforms normals by the inverse transpose. Qualified behavior below
  covers synthetic fixtures. No production character file was modified.

### Measurements and regressions

Initial focused Python baseline across ten suites was 93 passed and 71 host
skips. The initial standalone Maya placement run passed 13 tests. The expanded
runs below cover a larger test set. Counts include shared tests across runners.

| Check | Observed result |
| --- | --- |
| Native packaged biped | Worst pivot displacement fell from 11,481.06 scene units to below 4e-14. All 107 joints followed a root edit. A separately rotated root, forearm and roll joint stayed below 7e-13 matrix error. |
| Native lifecycle | 11 modules, 240 total nodes and 107 constraints in the clean biped probe. Removal previously left 51 constraints. It now restores 107 joints and zero constraints. Graph JSON reload, repeat, name collision, deliberately disturbed bind, interrupted build, keyed-control rejection and independent finger motion were checked. |
| Native quadruped | 97 joints, four legs and 24 controls. Maximum rest matrix difference fell from 9.5733 to below 3.1e-14. Each paw tracked a 0.5-unit lift within 1.6e-14. Repeated build, bad fourth leg, segment lengths and removal were checked. |
| Maya mapped bodies | Two bundled Quaternius full-body FBXs, 65 joints each. Fit editable duplicates twice. All ten tip sections measured per body, previously six. Repeat drift below 1e-6, previously up to 0.1058. Original skeleton world matrices unchanged. Neither final result requested review. |
| Maya geometry | Synthetic eye error 0.18 to below 1e-5. Under-eye transfer 0.350878 to below 1e-5. Lid lateral drift 0.397612 to below 1e-6. Duplicate-name snapshot error 10.00149 to below 1e-6. Six orientation passes checked, including non-default rotation order. |
| Blender 5.1.2 | Background factory scene, 17 required slots, nine modules, 29 tagged controls, 25 constraints and 28 drivers. Normal dot 0.52322 to 0.99999991. Wrist error 0.063149 to 9.02e-6. Ankle error below 6.6e-5, FK skinned-triangle error 2.38e-7, maximum matrix drift 4.30e-6 over three rebuilds. |
| Python | 27 focused suites, 297 passed, 93 Maya-only skips, zero failures. Includes actual Blender subprocess, offscreen PySide6 callbacks, 32 native skin I/O cases, command dispatch, graph evaluation, conversion and parity checks. |
| Maya 2023 standalone | Four fresh processes. Placement 20, geometry 19, face adjustment 19, session 43. All 101 passed, including the 93 host-only cases. Eight shared checks also run under regular Python. |

Maya's FBX importer reported an `EyesShape` set exclusivity error during both
imports and invalid or unused original mesh components with a possible data
loss warning on the male fixture. Tests used disposable scenes without saving.
The unreachable toe case is an intentional negative control. Full studio
template import is outside this local fixture set. Interactive visual quality,
artist scenes, 3ds Max runtime, sustained motion, retarget playback, corrective
deformation parity and live two-way transfers remain unverified.

### Atlas and model review

The local Atlas contains 15 approved entries without profile vectors. The
training registry contains 11 samples from eight families. They are different
populations. The Coolaid pre-placement record was excluded. The preferred
thumb revision changed eight points with 5,294 identical indexed samples.
Approval and negative provenance are checked independently. Matching topology
alone cannot establish unchanged geometry. Three proposed migrations had
geometry deviations of 0.28540, 0.07467 and 0.01852 and need fresh captures.

Training checks separate profile and landmark support. Each of 11 regions
had 11 held-out landmark distances. Corrected support limit in the staged
run was 1.95557664. Mean error normalized by height was 0.01930293 for the
deployed record versus 0.03034338 for the neighbor baseline. A scratch run
gave 0.01916631 both before and after the support correction. No accuracy gain
is attributed to that correction. An independent transformed sphere reproduced
all 160 profile features. No production reference, approval or model was promoted.

### Change inventory and reproduction

Additional inspection included the existing pipeline and regression tools,
`joint_placement_topology.py`, `mapping_utils.py`, `skeleton_detection.py`,
`rig_template.py`, `create_rig_core.py`, undo and temporary-node helpers, the
HIK mixins, native viewer launcher, scene graph, script API, DCC bridge,
host adapters and packaged templates. The feature matrix links source locations.
New source artifacts are the parity generator, generated matrix and parity
test, plus the dedicated geometry, native skin and Blender regressions.
Previously pending source and tests were extended in place.

- **maya_tools/Rigging**
  `JOINT_PLACEMENT_PIPELINE.md`, `joint_adjustment_mapping.py`, `joint_placement_ml.py`, `joint_placement_reference_builder.py`, `joint_placer.py`, `train_existing_references.py`
- **maya_tools/Rigging/mocap**
  `hik_ui.py`, `hik_ui_skinning.py`, `setup_hik.py`
- **maya_tools/Rigging/placement**
  `bend_axes.py`, `body_fit.py`, `face_fit.py`, `finger_axes.py`, `finger_bend.py`, `joint_axes.py`, `joint_mapping.py`, `joint_roll.py`, `limb_orientation.py`, `mapped_skeleton_fit.py`, `reference_landmarks.py`, `reference_meshes.py`, `scene_face_landmarks.py`, `skeleton_creation.py`, `spine_and_face_orientation.py`
- **tech_connector/game_engine/integration**
  `tc_hik_ui_host.py`
- **tech_connector/game_engine/authoring**
  `joint_placement.py`, `quadruped_leg_rig_service.py`, `rig_evaluation_service.py`, `rigging_workspace_service.py`, `tc_rigging_host_adapter.py`
- **tests**
  `test_blender_rigging_placement.py`, `test_maya_adjustment_provenance.py`, `test_maya_joint_placement.py`, `test_maya_placement_geometry.py`, `test_native_hik_skin_io.py`
- **tech_connector/examples/tests**
  `test_tc_hik_ui_host.py`
- **blender_tools/Rigging**
  `rigging_host_adapter.py`
- **tech_connector/scripts**
  `audit_hik_parity.py`
- **tech_connector/docs**
  `HIK_FEATURE_PARITY.md`
- **tech_connector/tests**
  `test_hik_parity.py`
- **Depot root**
  `AGENTS.md`

Run the following from the local tools root using PowerShell with the installed
Python, Blender and Maya interpreters. The temporary pytest directory must be
unique. Use fresh Maya processes and disposable scenes for host checks.

```powershell
python -m tech_connector.scripts.audit_hik_parity --check
$rigSuites = @(
    'tests/test_workflow_maya_create_rig.py'
    'tests/test_maya_skeleton_detection.py'
    'tests/test_maya_joint_placement.py'
    'tests/test_maya_adjustment_mapping.py'
    'tests/test_maya_adjustment_face.py'
    'tests/test_maya_adjustment_provenance.py'
    'tests/test_maya_adjustment_session.py'
    'tests/test_maya_placement_geometry.py'
    'tests/test_blender_rigging_placement.py'
    'tests/test_cross_dcc_fk_finger_visibility.py'
    'tests/test_native_hik_skin_io.py'
    'tech_connector/tests/test_native_joint_placement.py'
    'tech_connector/tests/test_quadruped_rig_template.py'
    'tech_connector/tests/test_maya_rig_template_dispatch.py'
    'tech_connector/examples/tests/test_tc_hik_ui_host.py'
    'tech_connector/examples/tests/test_rigging_workspace_service.py'
    'tech_connector/tests/test_native_skin_poses.py'
    'tech_connector/tests/test_dcc_capability_audit_service.py'
    'tech_connector/tests/test_hik_parity.py'
    'tech_connector/tests/test_cross_dcc_quadruped_hik.py'
    'tech_connector/tests/test_garden_maya_demo_performance.py'
    'tech_connector/examples/tests/test_tc_scene_conversion_service.py'
    'tech_connector/tests/test_tc_scene_conversion_provider_parity.py'
    'tech_connector/examples/tests/test_federated_scene_service.py'
    'tech_connector/tests/test_viewer_adaptive_rigging_commands.py'
    'tech_connector/tests/test_tc_scene_conversion_worker.py'
    'tech_connector/tests/test_quadruped_leg_rig_service.py'
)
$rigTemp = '.test_rig_' + [guid]::NewGuid().ToString('N')
python -m pytest -q @rigSuites --basetemp=$rigTemp
$env:MAYA_SKIP_USERSETUP_PY = '1'
$env:TC_MAYA_OFFLINE_BATCH = '1'
$mayapy = 'C:\Program Files\Autodesk\Maya2023\bin\mayapy.exe'
& $mayapy -m unittest discover -s tests -p test_maya_joint_placement.py
& $mayapy -m unittest discover -s tests -p test_maya_adjustment_session.py
& $mayapy -m unittest discover -s tests -p test_maya_placement_geometry.py
& $mayapy -m unittest discover -s tests -p test_maya_adjustment_face.py
```

Perforce changes are pending locally. No submission, publication or production
scene update is part of this milestone. The Maya and MotionBuilder retarget
aliases remain unchanged. They read the opposite definition payload keys
from those sent by the typed controller. The matrix and its contract tests
record the mismatch.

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
captured from approved studio scenes. Studio transfer is opt-in via
`use_topology_reference=True`. The unmapped Maya HIK action enables it.
An exact connectivity fingerprint supports indexed transfer. A small append-only
revision must also prove agreement on the sampled indices. Equal counts alone
are insufficient. Indexed facial triangles require exact connectivity.
A separate surface comparison uses closest points on triangles, with at least
128 distributed samples and median, 95th percentile and worst errors capped at
0.1%, 0.2% and 0.5% of height. It can recognize a near-identical body after
renumbering without assuming vertex correspondence. Other bodies use volume,
approved proportions and supported learned proposals. All paths retain
containment, plane, hierarchy and anatomical checks.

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

## Development and regression log, 2026-12-26

### Local inspection and baseline

- Inspected the current Perforce workspace under C:/depot/tools/maya_tools/Rigging.
  Existing edits in the placer, trainer, builder, HIK UI and other tools were retained.
  Read the existing pipeline, regression runner and evaluator, mapping_utils,
  skeleton_detection, rig_template, create_rig_core, undo_utils and temp_cleanup.
  Checked the Tech Connector editor context and project_edit_codex_preview_service
  for staged changes and behavioral proof. Extended the existing root AGENTS.md guidance.
- The HIK action enters fit_template_to_selected_mesh, collects the UI fields,
  resolves paths and chooses fit_selected_mapped_joints or build_basic_biped_skeleton.
  Preview calls solve_production_biped_points. A complete approved topology can
  supply core points directly. Otherwise solve_reference_corpus_points combines
  template, topology, supported ML proposals and shape neighbors. Generic mappings
  use fit_mapped_skeleton and mapped detail fitting. Studio signatures continue
  into fit_studio_template_skeleton. The alternate hierarchical path stays off.
- In the studio fit, core refinement precedes parent-first application. Hands,
  volume, face, pelvis and spine passes can move the resulting pivots. The
  approved rerun or topology branch restores positions around orientation.
  Later eye, head, finger, guide, shoulder, pelvic, twist and grounding passes
  precede validate_studio_final_joint_placement. The UI consumes the result maps.
  Review the root's autoJointPlacerStudioVolumeReport for regional checkpoints,
  accepted and final positions, drift, reference cases and brow frame drift.
- Read-only bridge inspection found shakaDefA.mb on port 7002. Port 7001 was empty.
  The BlackThought body_geo shape had 28,874 vertices, 28,872 faces, no skinCluster
  and connectivity SHA-256 29366ced28ded114b73a6dff1e6449795349d9b7f4617a04736f5eafd86b8020.
  The original Coolaid approved and preplacer records share that graph. Only
  206 of 280 joint-neighborhood lists match. The manifest's higher-priority
  thumb revision has the same stored vertices and 280 associations as the
  approved record, with eight thumb points changed. Juice's legacy baseline
  has 28,874 vertices but no connectivity proof. No approved Omari or
  BlackThought target or demonstrative brow FBX was identified in the depot.
- Before filtering, 22 records loaded and all three Coolaid records appeared in
  the target solve. The initial existing-hierarchy standalone timing was 17.36 s
  after the first mapping/channel edits, before reference caching and anatomical
  changes. It requested review for head_tip. Baseline skeleton detection had
  14 passing tests. Synthetic nested namespaces yielded four empty thumb slots
  and an unqualified brow. A 5.9 degree brow jointOrientZ survived cleanup.

### Changes and evidence

- mocap/setup_hik.py indexes unique leaves and full paths, maps face fields,
  separates metacarpals from thumb numbering and confines detection to a root.
  joint_placer.py resolves HIK rows once per operation and binds studio roles.
  mocap/hik_ui.py uses visible fields, reuses result maps, checks the source
  signature before reload, takes ownership only of a successfully opened progress
  window and checks its unique undo chunk name before rollback. Selected fitting
  checks full paths, reuses a single generic preview and preserves other matrices.
- rig_template.py now derives new roots from imported DAG paths. The old biped
  report referenced an undefined child_joints. Reused the quadruped root result.
- joint_placement_reference_atlas/manifest.json records the former approved
  studio manifest and the five dated approved records explicitly. The shared
  approval check rejects contradictory provenance. Unlisted snapshots do not
  inherit approval from geometric similarity or a filename. The four documented
  legacy baselines retain their approval evidence. Identical indexed samples
  use the highest priority approved revision once. The final corpus has 18 entries.
  No reference coordinates or trained model files were edited.
- Topology, fingerprint and corpus work is scoped to an operation. Geometry
  filter histories bypass prediction reuse. Equal counts with mismatched hashes
  no longer enter the append/split exception. Brow ratios require all components
  before entering statistics. Three median implementations use statistics.median.
- In joint_placer.py, rig origin is excluded from anatomical restores and
  validated at zero. The mesh remains artist-positioned. An unchanged generated
  guide has a seed and no longer masquerades as an artist edit. Preserve the
  shared HipSwing pivot and individual transferred thigh heights. Removed the
  disabled inset and the fallback that lowered pelvis to mean thigh height.
  Shoulder acceptance moves the arm root independently of the clavicle.
  Head1 uses an interior skull-base correspondence when cervical bounds allow.
  Neck2 aims at Head1 without translating its subtree or rebaselining every
  descendant. The crown proposal exceeded the local skull by 1.10 units.
  The bounded correction uses the skull interval above Head1 and verifies
  containment. On this mesh crown Y changed from 167.9084 to 166.6381.
- Scene brow arcs supply lateral/vertical seeds with skin-derived depth.
  Complete selected brow targets use the same approved transfer as full fitting.
  The forehead tangent uses head-up and averaged normals. Channel conversion
  covers brows, checks the world matrix and avoids detaching children for
  decomposition. World translation uses Maya commands so undo includes it.
  Grounding uses the authored horizontal ankle hinge and checks pivot and length.
- joint_placement_ml.py validates labels and grouped families, stages live
  training inputs and saves the previous model before qualified replacement.
  joint_placement_reference_builder.py protects existing labels and stages new
  unreviewed records as pending. train_existing_references.py checks approved
  targets and distinguishes recaptured inputs, failed captures and held models.
  The UI reads review.json before reporting success.

### Validation and remaining work

- Python 3.9 compilation and AST checks succeeded for the eight edited Python
  files. Changed public entry points retain existing call forms. The face
  pivot and selected fit functions accept additional optional keyword inputs.
  Tests in tests/test_maya_joint_placement.py cover approval conflicts, bad
  samples, connectivity, scoped duplicate names, selection inputs, nested
  namespaces, channel conversion, origin, grounding and undo ownership.
  Run from the tools root with MAYA_SKIP_USERSETUP_PY=1 for standalone.

      python -m pytest -q tests/test_workflow_maya_create_rig.py tests/test_maya_skeleton_detection.py tests/test_maya_joint_placement.py
      mayapy -m unittest discover -s tests -p test_maya_joint_placement.py

  Offline pytest had 19 passes and 9 Maya-only skips. The second command
  ran 13 tests successfully under Maya 2023 including the four offline cases.
  UI cancellation used mocked progress and widgets with Maya's actual undo queue.
- All scene mutations were in disposable standalone processes. No edits were
  sent to the live Maya session. The artist requested that it remain untouched.
  The saved mesh's Z position changed by about 0.9251 between earlier and
  later reads. Timings are single machine observations, not a fixed-input
  benchmark. The final run used the same loaded geometry for both fits.
- On shakaDefA.mb, solve_topology_reference_points chose the approved
  thumb-adjusted revision only. Its preferred labels supersede the duplicate
  Coolaid sample. No preplacer labels entered selection. The final full fit
  with explicit maps took 10.55 s and the automatic repeat 10.68 s. Both
  returned requires_review=False with no outside points or anatomical issues.
  The separate fresh import using a new namespace returned 280 template joints
  and no review flags. Maya warned about scene loading, missing RenderMan
  dependencies, and preference writes. Files were never saved from standalone.
- All 276 paths persisted. Maximum absolute world-matrix entry change was
  2.24e-7, local translation 7.71e-13, local Rotate 1.07e-5 degrees.
  Both orientation offset channels were zero. One earlier comparison found
  a 360-degree jump with equivalent matrices. The specific joint could not
  be isolated on demand. Canonicalized roundoff within 1e-9 degrees of a
  half turn and added a negative control. Jaw, tongue1, tongue3 and r_heel_RFL
  were at this boundary on the final run.
- Pelvis contract passed. Origin remained (0, 0, 0). Pelvis Y was 84.0835,
  left thigh Y 84.0644, Head1 Y 152.1982 versus 153.5171 before, and left
  eye Y remained 157.1644. Selected left brow1 used the same Y 158.3838 as
  full fitting instead of the procedural 155.1455. Other joint matrices
  changed by at most 3.1e-13 per entry in that scoped test. No new artist
  approval of these results is implied. The UI handler cancelled after the
  50 percent checkpoint with a maximum world matrix norm difference of
  3.56e-15, no missing joint paths, no remaining guides and no callback.
- The independent evaluate_studio_foot_contract still fails toe_rotate_z_only
  and stable_ankle_roll on both sides before and after T-pose. It requires
  vertical local Y and a Z hinge. Live and approved placement frames have
  near-vertical ankle Z and a local Y hinge. Kept the existing verifier.
  Both tips reached world ground within 3.2e-15 with segment lengths about
  7.39523 and unchanged pivots. set_t_pose with RFL snapping off preserved
  jointOrient, rotateAxis and non-pelvis translations for 103 tested joints.
  Review stage-specific foot standards with rigging before changing validation.
- Candidate-only training used all 11 registered examples in 8 family groups
  in a disposable workspace directory. All 11 regions had complete labels.
  The exact connectivity models cleared their gates on the training topology.
  Profile legs, digits and hands remained disabled. Profile digits averaged
  0.02818 of height versus the 0.025 ceiling. Landmark digits averaged 0.01376
  versus a 0.03472 neighbor baseline. No existing active model was replaced.
  A dry run found missing exact profiles for the three planned label updates.
  Existing December 24 staging reports include a missing source rig and Maya
  plug-in failures. No external production-scene migration was attempted.
- Outstanding work includes a full rig build, interactive HIK and footwear
  testing, independent artist review of shoulder height, facial depth, finger
  curl and hip width, and tests on additional approved families. Existing studio
  passes still use native names for some detail, twist and validation lookups.
  Partial arbitrary face lists cannot establish every contour role. Dense
  learned targets and orientation learning need separate scene qualification.
  Diagnostics cover accepted position drift and brow frames, not every stage's
  orientation drift. Keep the staged solver disabled until broader tests pass.

## Manual Anatomical Adjustment in HIK

Use the Maya rigging tab after fitting the biped and before binding skin,
setting T-pose or building the rig. The section follows Atlas & ML Statistics.
Enabling creates pickable curve handles that draw through shaded meshes.
Each handle's rings and object axes follow its joint's world orientation.
Enabling the rig activates Move in Object space. After Apply or Discard,
the next enable reselects the last handles in order for that skeleton.
It skips missing and hidden controls. Selecting different mapped joints
while the rig is off takes priority. The selection stays in memory for the
life of the skeleton in the open scene. With no available selection the
rig prefers the pelvis, then another visible handle. If every mapped
region is hidden, it reveals the preferred region. Finishing restores
the previous tool and Move orientation, including custom axes. If only
rig handles are selected, it also restores the prior scene selection.
Undo and redo follow the rig's enabled state. A blocked apply keeps the
rig active.

Cyan marks left, orange marks right and yellow marks center. Hand and face
controls start visible. Use the Hands and Face checkboxes to hide them.
When the mapping provides a reliable anatomical plane, Symmetrical
Adjustments starts in Mirror Delta. Drag any paired handle on either side
to drive its counterpart, including limb arrows, boxes and face controls.
Turn symmetry off for unilateral work. Mirror
Absolute places the opposite pivot across the mapped anatomical plane.
The three one-shot commands always use absolute reflection, even with live
symmetry off. For a region or the whole skeleton, select a source on one side
when using Mirror Selected to Opposite Side.

- On the face, small rings edit individual pivots. Drag an offset diamond
  to shape a brow, lid or lip. A corner diamond pulls both adjoining arcs
  with decreasing influence. The wide bars above the brows move each brow
  with less motion at the tail. The bar below the mouth moves both lips.
- The controls use the ordered HIK arcs and the mapped joints' actual paths.
  The session samples cubic ribbons in memory at the initial joint positions.
  Mouth and eyelid ribbons use the full rig's CV weight templates and pad
  ratios. Brow diamonds use one station per mapped brow pivot on an open
  ribbon. The main brow bars use the production falloff. With symmetry on,
  paired followers share the mean of the two weights so either side can
  reverse the previous drag. Local adjustments remain part of the curve.
- The fit and adjustment rig project head-up onto the same forehead patch
  for each mapped brow. A live move keeps the artist's existing rotation
  offset. Both eyelids aim positive X from their dedicated pivot to each
  tip with upright Y and zero tip rotation. Fitting a selected tip also
  updates its pivot's orientation, while the pivot stays in place.
- Mirror Delta preserves differences between the two sides. Mirror Absolute
  places each affected counterpart across the anatomical plane, including
  the followers of a brow bar or lid diamond. To match the entire opposite
  brow once, select the bar on the side to keep and use
  `Mirror Selected to Opposite Side`. Live symmetry keeps its current mode.
- Joint Placer and the adjustment rig share the mapped lip curves. Local X
  follows a smoothed tangent from the center toward each corner. Local Y
  stays upright. Each corner averages the upper and lower tangents. The
  center joints keep their existing axes. Live edits preserve any rotation
  offset the artist set relative to the curve, so translating the whole
  mouth leaves its axes unchanged. To align an older fit to the current
  curve, call `joint_adjustment.active_session().align_lip_frames()` with
  the rig enabled. This makes one undoable edit without moving the pivots.
- The session resolves the body and face mappings under the chosen root.
  Pair keys are anatomical roles. No scene leaf-name substitution, reciprocal
  constraints, joint reparenting, origin movement or mesh realignment is used.
  The studio spine keeps its shared frame. Neck, head, limb, digit and facial
  rules are applied to the affected branches. An exactly straight limb needs
  a bend before rotating its plane manually.
- The live solver writes parent frames first and compensates children that
  should stay put. This preserved the DAG in the limb tests, so no temporary
  unparenting path was needed. Use Maya Undo for the whole gesture. Reset
  Selected restores the chosen controls and updates their dependencies.
  Discard restores session-owned channels. Uncheck Enable Adjustment Rig to
  validate and apply. A failed check leaves the controls available. Resolve
  the temporary rig before saving, building or exporting. Locked or driven
  targets block the edit. Skinned skeletons are refused before setup.
- A direct, editable joint rotation updates descendant handles. These edits
  record Rotate separately from a translated handle. Unrelated transform
  changes and production validation failures still prevent applying.
- Moving the pelvis translates HipSwing by the full delta. The thighs follow
  the component in the anatomical up/forward plane. Horizontal side motion
  stays independent. Preserve Distal Joint Positions keeps knees and ankles
  in place. Moving Neck1 or Head1 centers Neck2 and aligns it to Neck1.
- Moving the pelvis or Spine5_Tip distributes the motion through Spine1,
  Spine3 and Spine5. Each pivot takes a share of the upper motion equal to
  its fractional height along the torso, with the remaining share from the
  pelvis. This keeps the existing curve relative to the endpoint line and
  preserves the level studio frames. Moving a middle handle directly changes
  the curve for subsequent gestures. Neck and shoulder pivots stay in place.
- Spine Straightness blends the accepted curve at 0% to the line from
  Pelvis to Spine5_Tip at 100%. The intermediate heights and level joint
  frames stay fixed. Moving either endpoint adjusts the line without losing
  the saved curve. Editing a middle spine handle defines a new 0% shape.
  A slider drag is one undoable adjustment. Approval records the percentage
  and marks the resulting joint movements as dependent.
- At each wrist or ankle, the three controls share a pivot and track the
  joint axes. Rings move only the pivot. The arrow adds a proportional
  elbow or knee shift while leaving fingers and toes in place. The Move All
  box adds the same shift and carries the hand tip and fingers or the foot
  bones one-to-one. The shoulder or hip stays fixed.
- At each toe tip, the rings move only the tip. The smaller arrow also
  moves the toe while holding the ankle fixed. In all three chains, the
  middle joint follows by the first segment's share of the combined
  starting lengths, calculated separately on each side.
- Dragging a hand tip keeps the wrist controls visually stationary and the
  fingers in place. The wrist still aims at the tip and the Move tool
  follows the joint's axes.
- Reset Selected and one-shot mirrors use the moving group for the selected
  shape. Re-enabling the rig recalls the selected handle type. Names retain
  the mapped role, for example `adjust_l_hand`, `adjustLimb_l_hand`,
  `adjustMoveAll_l_hand` and `adjustFoot_l_toeTip`.
- Twists follow the solved segment frame with zero local rotation and
  exactly zero Translate Y and Z. Along the bone, the first twist takes
  the full proximal movement. The remaining proximal weights are 75%, 50%
  and 25% for four twists or 2/3 and 1/3 for three. The distal weights are
  complementary. If severe compression would reverse the order, the rig
  uses proportional spacing. Turning off Update Twist Joints keeps each
  twist's distance from its parent while the bone turns, where it fits.
- With Preserve Distal Joint Positions enabled, move the second finger
  knuckle or first thumb knuckle to adjust the base while holding the tip.
  Pull the tip to adjust from the other end. The two intervening pivots
  share those movements according to cumulative bone length when the
  session started. This preserves existing curl and manual offsets. The
  finger metacarpal stays put. Moving the base with distal preservation
  off carries the downstream chain together. Explicit mirror and reset
  targets take precedence over following the endpoints.
- Drag either inner knuckle independently within the digit's current curl
  plane. Its neighbors can re-aim while their pivots stay fixed, even with
  distal preservation off. The thumb uses its three distal joints for its
  curl plane. A straight digit uses its original bend axis. With Mirror
  Delta, each hand stays in its own plane. Live Mirror Absolute rejects
  a reflection that would leave the opposite plane.
- Apply never approves training. Select the same body mesh and use Capture
  Approved Baseline in Joint Placement. Matching live skeleton and mesh
  identities and the accepted matrices allow reuse of the adjustment data.
  The capture stores original and accepted matrices, per-event direct sources,
  mirrored targets, regenerated frames, dependents and the reference cases.
  The training example retains geometry and topology associations. A reviewed
  pose is one example even when many controls or frames were affected.

### December 26, 2026 verification

Maya 2023 standalone loaded the saved 276-joint working file with startup
scripts and scene script nodes disabled. The HIK dialog ran offscreen. Both
the saved pose and a fresh topology fit were exercised. The mapping resolved
254 roles with 179 independent controls. The production placement validator
checked 264 deformation joints with zero drift violations, bounds violations
or limb orientation issues. The open artist scene was queried read-only.

- Exercised both source sides for thigh, knee, shoulder, elbow, finger, brow
  and eye edits in both symmetry modes, plus independent motion. Tested all
  nine combinations of command and scope, including repeated operations.
  Repeating a whole-skeleton mirror changed matrix entries by at most
  7.2e-15 in that run. Undo, redo and discard restored the tested matrices
  within 1e-7. Separate tests covered spine, neck, head, facial following,
  downstream limb translation and manual plane rotation.
- A fingertip with its own half-turn roll exposed an incorrect inherited
  terminal frame. Transporting its authored roll passed the same validator.
  Maya can deliver one translate per axis and replay nested commands inside
  chunks. The handler groups drag samples, suppresses nested undo recording
  without flushing history, and matches rejected revisions on replay.
- Tested cancellation and dialog reopen, including recovery after Undo.
  Checked approval using a temporary atlas copy. Four edits produced one
  example with 29 core anchors and distinct per-gesture provenance when
  switching knee sides. No studio example or active model was changed.
- A later Maya 2023 run resolved 263 roles and 235 handles including 34
  face diamonds and three bars. Each of the 208 paired handles drove its
  opposite and undid successfully. In a separate check, pulling a lip corner
  and two lid corners matched the sampled production surface translations
  for 30 followers within 1e-6 scene units with symmetry off.
- Run the mapping and provenance tests with pytest. Run
  `test_maya_adjustment_session.py`, `test_maya_adjustment_face.py` and
  `test_maya_joint_placement.py` in
  separate fresh mayapy processes using unittest discovery. The session suite
  uses an asymmetric, translated, rotated rig with arbitrary mapped names.
  It also tests missing controls, blocked channels, interrupted writes and
  saving before and after teardown.
- Reproduced the reported apply failure after 25 handle events and a direct
  neck rotation edit. The same sequence kept zero neck rotation and passed
  the studio validator. Verified uncheck, undo, redo and separate baseline
  capture in isolation. Checked 30 parent-aligned twists with zero local
  rotations. Both neck endpoint tests gave midpoint error below 3e-14.
  Independent rotated-rig tests checked lateral exclusion and inherited
  motions. Twenty standalone adjustment session tests passed, including
  slider scrubbing, undo, redo, locked targets and a moving endpoint line.
- Verified the HIK slider on the saved file in Maya 2023. At 50%, all three
  offsets halved. At 100%, the largest measured offset was below 1e-12.
  The other mapped joints retained their world matrices. Validation and
  apply passed. The live panel refresh preserved the applied pose and
  pending approval data without enabling the rig or saving the scene.
- Tested both spine endpoints with nonuniform heights and a hand-edited
  curve, including undo, redo, discard, locked pivots and a collapsed span.
  On the saved file, pelvis weights were 87.0%, 61.6% and 27.3% from bottom
  to top. Spine5_Tip weights were complementary. Both moves preserved the
  measured curve within 1e-12 and left the joint frames level. The production
  validator reported no drift, bounds or limb orientation issues.
- With permission, refreshed the running panel and handles without changing
  any of the 276 joint matrices, selection or the current undo entry. Verified
  colored handles through the shaded mesh in the active Maya viewport.
  Keep the working file unsaved by tools. Registration and placement were
  tested in Maya 2023. Performance on other families still needs artist
  review. Moving a head with all facial
  controls enabled took approximately 0.30 s for one measured update. The
  independent foot-contract discrepancy noted above remains open.

## 2026-12-30 • Vehicle mount placement and motion

- Use `read_vehicle_rig("maya", template_root)` in
  `tech_connector.game_engine.authoring.vehicle_rig_hosts` to export current
  joint placement. The mount positions are chassis-local metres, positive
  Y is up and positive Z is forward. The rig builder reads these same
  values before creating controls. It rejects incomplete mounts, mismatched IDs
  and already controlled joints. With multiple vehicle templates, select one
  root or one of its descendants.
- A disposable, namespaced Maya 2023 template rotated 55 degrees and translated
  along Z retained the adjusted left mount at (-0.93, 0.05, 1.20) m and
  brake torque of 777 N·m. Four tires reached the plane. Lowering the plane
  by 60 cm put all four beyond suspension travel. Rebuilding on driven joints
  and selecting two templates were rejected without a second rig.
- Existing clean, direct wheel transforms can be bound with
  `bind_vehicle_rig` and keyed with `bake_vehicle_motion`. The chassis retains
  its own animation. Save and reopen probes in Maya 2023 and Blender 5.1.2
  verified four and six wheels against independently calculated world-space
  basis vectors and centers. Simulated late verification failures restored
  the initial bind and pre-bake scene. These were headless, disposable wheel
  assemblies. The Max adapter still needs a real 3ds Max session.
- [Vehicle probes and records](../../.tech_connector/qualification/garden_vehicle_20261230)
  include the synthetic frames and the Maya placement checks.

## 2026-12-30 • Steering and suspension linkage placement

- Use a chassis-local rig from `with_vehicle_linkage`. Keep the artist's
  placement and the chassis pivot consistent across applications. Supply
  `bind_vehicle_rig(..., bindings=wheel_nodes, link_bindings=link_nodes)`
  with a mapping from wheel ID to role and node name. Upper and lower arms
  are present on each wheel. Tie rods belong on steerable wheels, and
  halfshafts belong on driven wheels. Omitting the link mapping still animates
  the corrected hub path. No link is assigned by selection or fuzzy matching.
- Place clean, unkeyed, direct chassis children with local X along each
  link. Use the midpoint as pivot and model the rest length into geometry.
  At unit scale, arms and rods have `arm_length`. CV shafts have
  `shaft_length`. Keep decorative offsets on children. Host rotation channels
  preserve signed shaft turns and the X scale represents plunge.
- With a chassis rotated 90 degrees and offset from the origin, Maya 2023
  (centimetres) and Blender 5.1.2 (decimetres) each saved, reopened and verified
  4,726 linkage poses and 1,390 wheel poses across native four- and six-wheel
  drives. Worst endpoint error was below 0.00000037 m against a 0.00002 m
  tolerance. Separate near-stop checks, duplicate bindings, omitted roles,
  interrupted writes, rebind, protected keys and unrelated objects were tested
  on both hosts. Max had offline controller checks only.
- [Linkage records and scenes](../../.tech_connector/qualification/garden_mechanical_20261230/DCC.md).

## 2026-12-30 • Unequal wishbones and steering-axis alignment

- Specify `upper_arm_length` in metres for the upper mesh. The lower arm
  and tie rod still use `arm_length`. Omit the upper dimension for the
  equal-length setup. `upright_height` is the front-view spacing between
  ball joints. Positive `caster` moves the upper joint toward the rear,
  and positive `static_camber` tilts the tire top outward. Both are degrees.
- Bind the hubs as clean XYZ transforms with centered pivots and unit
  scale. Let the bake write the complete orientation, including spindle
  tilt and unwrapped axle spin. On inclined rigs `read_vehicle_pose`
  returns the evaluated basis and signed camber in radians alongside
  physical steering and spin. Correct visual offsets on separate children.
- Each disposable Maya 2023 and Blender 5.1.2 run reopened both four-
  and six-wheel scenes, compared hub and link transforms with Garden
  and checked joint endpoints separately. Duplicate assignments, missing
  targets and rollback are covered by the linked checks. Max was verified
  with offline controller tracks only. The fixtures use estimated suspension
  geometry with rigid arms and no bushing deflection.
- [Measured errors, checks and limitations](../../.tech_connector/qualification/garden_vehicle_real_20261230/hosts/DCC.md).
