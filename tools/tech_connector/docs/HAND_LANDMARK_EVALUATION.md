# Hand landmarks on unfamiliar character meshes

## Decision

Verified production transfer and existing artist mappings retain priority.
For a new custom studio hand, measure the fingers on the connected surface.
Optional external observations can move internal hinges within the observed
branch. All proposals use the same downstream studio knuckle, thumb, plane,
orientation, centering and validation rules. An incomplete hand can retain
the template estimate and needs manual review.

## Optional hand observations in Maya Build

The detector is local, opt-in and read-only during preview. The standard
Build never launches it. To evaluate reviewed observations on a new,
unskinned test body, use the preview below, then run this in Maya.

```python
from maya_tools.Rigging.joint_placer import build_basic_biped_skeleton

result = build_basic_biped_skeleton(
    mesh, use_topology_reference=True, replace_existing=False,
    hand_observations=report["observations"],
)
volume = result.detail_placement_report.get("studio_volume_fit", {})
print(volume.get("custom_digits"), volume.get("custom_digit_rules"))
print(result.requires_review, result.anatomical_issues, result.outside_joints)
```

Keep the observations in world metres. Each supported side in `hands` needs
21 ordered points, ray errors and the number of independent projection
axes in `axis_count`. The optional `reviewed_slots` list restricts eligibility
by HIK slot. An empty list rejects all provider shifts. Keep the preview
record intact. Build rechecks observations in the live wrist frame and
cannot reintroduce rejected slots. A different calibrated provider can
supply the same observation format. No arbitrary joint transforms, roll or
hierarchy are imported. Only the thumb IP and the two internal long-finger
hinges can shift. The final placement may differ from the provisional
preview after studio rules. The placement report records proposed shifts
accepted for fitting under `custom_digits.observations.applied`.

In the latest comparison, all 40 assisted Maya hand poses passed. Mean
digit error across three labeled Quaternius inputs rose from 4.63 mm with
geometry to 4.79 mm with MediaPipe. Keep geometry as the default. See the
[latest placement log](../../maya_tools/Rigging/JOINT_PLACEMENT_PIPELINE.md)
for results and remaining review items. The earlier benchmark follows.

## Evaluation in Maya 2023

Disposable copies used cm in Maya and metres in the fitter, Y up, +Z forward. The project reference solver ran on original polygons before triangulation. Only indexed or reindexed correspondence can short-circuit the hand comparison. Sparse matching body samples alone cannot prove that fingers match. Juice and Mayan Woman both routed to studio transfer with original and randomized vertex order. All three unfamiliar surfaces reached geometry review without a worker. A missing worker produced a visible diagnostic and left geometry available.

The table gives mean Euclidean distance in millimetres against 40 independently read artist points per surface. Each hand has four landmarks per finger. The wrist is excluded. The first column of results measures the **actual studio Build** in world space. The last three columns are a separate experiment on neutral stripped copies with no reference transfer. Geometry is the native initial fit. Raw means triangulation before safety checks. Guided means the complete refit with constrained suggestions, including any change to the dependent thumb hinge, measured on a disposable Maya skeleton.

| Surface | Updated Build | Geometry | Raw MediaPipe | Guided | Views L / R out of six | Suggested bends |
|---|---:|---:|---:|---:|---:|---:|
| Quaternius Female, Maya polyRetopo | 5.16 | 4.87 | 6.66 | 4.98 | 6 / 5 | 18 |
| Quaternius Female, original | 5.06 | 5.73 | 8.20 | 5.70 | 6 / 5 | 9 |
| Quaternius Male, original | 5.63 | 5.04 | 6.67 | 5.10 | 4 / 2 | 9 |
| Juice, reordered | 4.80 | 7.24 | 10.07 | 6.38 | 6 / 6 | 18 |
| Mayan Woman, reordered | 1.48 | 4.99 | 5.93 | 4.60 | 6 / 6 | 18 |

The first three rows represent **two** distinct bodies. The remesh uses the original female skeleton as its reference. For the Quaternius FBX, compare 01, 02, 03 and the authored leaf to studio 02–05 on the long fingers and 01–04 on the thumb. The source rotation into the comparison frame negates X and Z. Juice uses a −5.49146347 cm Z translation for scene alignment. Artist labels never enter the candidate solve. No new training samples or approvals were created.

| 120 custom finger points | Mean mm | Median mm | P95 mm | Worst mm |
|---|---:|---:|---:|---:|
| Native geometry | 5.21 | 4.87 | 11.43 | 15.38 |
| Triangulated detector | 7.17 | 6.58 | 14.60 | 18.06 |
| Constrained refit | 5.26 | 5.00 | 10.19 | 15.38 |

**What failed.** The old studio Build reported a clean remesh but placed both index tips by the middle knuckles. The left tip was 82.62 mm from its reference. Across both hands, the mean was 20.97 mm. The original female mesh failed the terminal-direction check on both index and pinky chains. After fitting connected branches, the remesh left tip error was 5.70 mm, and all three Builds passed the original checks. Rebuilding the remesh initially moved a thumb by 19.81 mm. Preserving saved custom thumb positions through the generic rest-bend pass reduced maximum repeat drift over 42 hand and wrist positions to 0.000062 mm. Maya undo and redo restored both sampled states exactly.

**Detector limits.** The model returned 52 of 60 views overall, 28 of 36 on the unfamiliar surfaces. The male right hand produced just two detections. Its raw triangulation is included for scoring only. Opposite views count as one projection axis. On the three custom surfaces, the guided fit helped mean thumb error (7.64 to 7.15 mm) but worsened middle, ring and pinky means. The largest remaining custom Build error was 21.74 mm at the male right thumb base. A raw Juice thumb point missed by 43.63 mm. Do not trust a predicted wrist, depth or thumb base as an anatomical rotation pivot.

**Production bind.** An early branch fit gave 4.87 mm mean placement error on the remesh but recomputed the wrist independently from the skin solver. On the original female the skinner declined one hand and the pinky pulled its neighbors. Using the live Maya wrist and elbow for both solves now passes all 12 alternating curl checks across all three custom studio Builds, with both hands recognized. Verified the actual skin and world joints with scripted target matrices, undo and redo on the bind and return to rest. Four influences maximum per vertex, 61 drivers, normalization error below 1e-6. No deformation limit was relaxed.

**Guided test.** Five isolated guided tests used 61 deforming influences, at most four per vertex. All passed alternating curls and combined elbow/curl samples, six per body. Maya world positions matched FK targets within 1e-6 m. Checked actual skin output, neighboring tip motion on alternating curls, distortion, bind restoration, undo removing skin and redo restoring the weight fingerprint. The FK conversion helper is for a new zero-orient hierarchy only. Reopening the keyed remesh recovered rest and posed deformation. These are limited tests, without contact, grasp or full opposition. A motion pass does not establish anatomical accuracy.

## Run a local comparison

Use the Maya Python tab with the tools depot on the existing module path. Select one neutral, unskinned **body transform** in a cm scene. The default uses no learned model. For optional inference, point to a separate trusted Python and a local [Google Hand Landmarker float16 v1 task](https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task). The test environment used Python 3.11 and MediaPipe 1.5.0 on Windows. Only saving diagnostic crops needs Pillow. Nothing is installed by the command.

```python
from maya import cmds
from maya_tools.Rigging.hand_landmark_preview import preview_hand_landmarks

mesh, = cmds.ls(selection=True, long=True, type="transform")
report = preview_hand_landmarks(mesh)
print(report["route"], report["unresolved"])

# Optional. Replace these local paths with your own isolated runtime and model.
report = preview_hand_landmarks(
    mesh,
    python=r"C:\hand-review\Scripts\python.exe",
    model=r"C:\hand-review\hand_landmarker.task",
)
print(report["route"], report["skipped"], report["motion_review"])
```

- `studio_reference` defers to the existing placement workflow. Finger inspection was skipped, indicated by `unresolved=None`.
- `geometry_review` keeps the mesh measurements when no worker is configured or no reliable suggestions survive. Inspect `unresolved` and `skipped`. A failed body fit can still require cleanup or body guides.
- `mediapipe_review` returns proposed guides in `landmarks` and the resulting finger pivots in `reviewed_positions`. Compare these with `geometry`. Coordinates are world metres. These are **not** the body solver's centimetre landmarks. The standard Build never launches the detector.
- Exact duplicate positions weld only on the analysis copy. An all-seams split of the 5,528-vertex remesh produced 22,104 positions and the same 18 proposals within 1e-7 m. Randomizing indices and face order also preserved those proposals within tolerance. The worker hashes the bundle before opening it, runs with isolated imports and receives only cropped triangle data. Its SHA-256 is `fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1`.

Each crop uses the wrist, elbow and a connected shell. Orthographic renders face the hand and its back at 0 and ±30 degrees. The service uses only 2D landmarks, retaining handedness as a diagnostic. It requires three distinct projection axes, ordered fingers, consistent tips, ray agreement, longitudinal limits and interior support. Supplied guides protect the whole digit. Candidate shifts are half the measured longitudinal offset, capped at 20% of the adjacent segment. A temporary wrist bind tests alternating curls, independent thumb curl and opposition and rejects a hand on invalid motion or deformation. A disconnected thumb, fused hand or mitten needs modeling or manual guidance.

## Public use and distribution review

- Google lists Apache 2.0 on the [hand tracking model card, page 2](https://storage.googleapis.com/mediapipe-assets/Model%20Card%20Hand%20Tracking%20%28Lite_Full%29%20with%20Fairness%20Oct%202021.pdf#page=2), [full model bundle](https://huggingface.co/litert-community/MediaPipe-HandLandmarker-Full) and [MediaPipe source](https://github.com/google-ai-edge/mediapipe/blob/master/LICENSE). Public and commercial use are compatible with those terms. For redistribution include the license, retain applicable attribution and NOTICE information, and identify modified files. Audit the particular runtime dependencies and notices before bundling. [Apache 2.0, section 4](https://www.apache.org/licenses/LICENSE-2.0#redistribution)
- Make-It-Animatable has [MIT source](https://github.com/jasongzy/Make-It-Animatable/blob/main/LICENSE). The [checkpoint listing](https://huggingface.co/jasongzy/Make-It-Animatable) declares Apache 2.0 at revision `ca0daf6cb164f939e77bf32667513fc7558d5f98`. The [training instructions](https://github.com/jasongzy/Make-It-Animatable#training) identify [Mixamo data](https://huggingface.co/datasets/jasongzy/Mixamo). [Adobe's additional terms, section 1](https://wwwimages2.adobe.com/content/dam/cc/en/legal/servicetou/Mixamo-Addl-Terms-en_US-20210623.pdf) restrict ML development with that material. No separate permission was established. That leaves checkpoint provenance unresolved, without deciding the legality of downstream inference. The [v2 branch](https://github.com/jasongzy/Make-It-Animatable/tree/v2) also uses Hunyuan3D 2.1, whose [license](https://huggingface.co/tencent/Hunyuan3D-2.1/blob/main/LICENSE) excludes the EU, UK and South Korea. No Make-It-Animatable weights or training data were downloaded, executed or used as a teacher. Obtain documented permission or evaluate an independently trained implementation with rights-cleared data and backbone.
- No runtime, model or artist mesh is bundled with the change. No character was sent to a hosted service.

## Before promoting any ML fallback

Test independent families, actual cleaned image reconstructions, loose or touching fingers, asymmetric hands and gloves. Include negative controls for false acceptance, compare each digit and pose against artist targets, and measure grip contact, thumb opposition and corrective deformation. Expose per-digit comparisons and explicit acceptance in the Maya UI only after those checks show reliable gains. Keep the reviewed production mappings separate.
