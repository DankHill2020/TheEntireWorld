# P-drive filtered joint-placement target review

Date: 2026-11-07

## Included mesh scope

Only body, eyes, tongue, and teeth/gum meshes are placement targets. The 163-file discovery inventory yields 1,055 target meshes across 149 scenes. Fourteen scenes are excluded from matching: 13 had no target mesh detected, and one could not be verified because Maya failed to read the scene.

| Target category | Meshes |
| --- | ---: |
| Explicitly named body | 174 |
| Inferred body from known body topology/name evidence | 11 |
| Eyes | 267 |
| Tongue | 115 |
| Teeth/gums | 488 |

The filtered inventory contains only the target meshes. The separate complete inventory remains in the candidate workspace for provenance.

## Accuracy status

The strict family-held-out body-mesh score is unchanged: 30 scenes across nine families, 8,427 joint predictions, 0.7722% mean error, 22.5837% worst error, 1,434 joints at or above 1%, and zero scenes with every scored joint below 1%.

There are verified joint labels for 36 target scenes; 113 target scenes remain unscored. Existing review proposals cover 23 meshes and 6,436 joint coordinates, but have no ground-truth labels and are not accuracy results.

The expanded exact-topology sweep was stopped after three of 60 candidate scenes when the open-ended goal was cleared. It is incomplete and is not evidence of full-folder topology coverage.

## Scene safety

All Maya scenes were read-only. No source scene was saved, and no official joint-placement tool was changed.
