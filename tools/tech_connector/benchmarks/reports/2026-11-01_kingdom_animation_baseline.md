# Kingdom default animation improvement — 2026-11-01

New third-person projects now bind separate original takeoff, seamless airborne-loop, descending fall, and landing clips. The legacy full jump remains available. Twenty-three starter clips are saved in the new project, and every controller slot resolves to an authored take.

The native locomotion operation accepts an optional fall clip after its existing optional takeoff clip. Older 20/21-argument graphs retain their previous airborne fallback. Named graph inputs preserve legacy arity unless phase inputs are authored. The controller now includes ledge-fall and fall-to-land transitions. Cooking rejects unbound state clips, missing blend spaces, and unbound blend samples.

## Verification

- Six focused Python tests passed, including public TCEditorAPI new-project creation, saved-scene reload, clip binding checks, and runtime compilation.
- The 464 existing benchmark regression tests passed separately.
- A freshly compiled C++ runtime passed seven behavioral checks: rising, descending, legacy fallback, landing, idle recovery, jump takeoff, and takeoff-to-air.
- The normal player resolver selects the rebuilt native player in AnimationBaseline. The official Windows packager and package integrity validator passed a 600-frame headless run without an executable override.
- Focused git diff --check passed.

The machine-readable receipt records source/player hashes, package validation, and retained evidence paths. All fixtures and build outputs are under the animation work subfolder. Existing saved projects are not rewritten.

## Remaining qualification

This is functional starter coverage, not a claim of visual parity with Unreal or Unity. The motions remain procedurally authored. Artist-reviewed playback, foot-slide/contact measurements, pose appeal, terrain foot IK, root motion, turning and transition quality still need qualification. No graphical window or DCC session was opened during these checks. The headless frame profile does not measure graphics performance.

Reference baselines: https://dev.epicgames.com/documentation/unreal-engine/third-person-template-in-unreal-engine and https://github.com/Unity-Technologies/Standard-Assets-Characters . No Unreal or Unity animation assets were copied into Kingdom.
