# Kingdom terrain and actual sole contacts — 2026-11-01

Implemented in the native player and reviewed using actual hardware-rendered captures. **The scoped terrain/contact pass passes. This is not an Unreal/Unity visual-parity or whole-engine readiness claim.**

## Verified outcome

- Five complete routes: flat ground, 18° and 30° ramps, and eight-step stairs with 18 cm and 24 cm risers / 50 cm treads. Each route walks up, settles, walks down, settles, then jogs and reverses.
- **10,920 primary D3D11 frames**: five 1,440-frame terrain routes plus the 3,720-frame locomotion/jump/stance route. Another **2,880 full-frame captures** produce the two 60 fps review clips. Total hardware-rendered evidence: **13,800 frames** on NVIDIA GeForce RTX 3060 Ti, with GPU skinning and software adapter false.
- Planted contact-patch clearance was **0.003 m** on all five terrain routes. All **64 left / 75 right actual sole-band vertices** were tracked after deformation. Planted position and orientation stayed fixed to numerical precision on these static surfaces.
- Selected sole vertices had **zero measured penetration** into the actual oriented ramp/stair boxes, independently of the support-ray filter. The tests check individual vertex drift, not just a stationary ankle or foot centroid.
- Maximum between-frame swing-foot displacement: flat/ramp 10 cm, 18 cm stairs 11.32 cm, 24 cm stairs 12.01 cm at 60 Hz. Maximum visible pelvis displacement: **4 cm** per frame during the terrain routes. Earlier rendered passes recorded foot jumps over 50 cm and pelvis shifts over 11 cm; those raw logs/captures are retained. This is a diagnostic revision comparison, not a formal ablation benchmark.
- Thigh and shin lengths remain unchanged within 0.01 mm in the native checks. Knees bend forward relative to the character rather than flipping backward. High 60 cm risers remain obstacles; trigger colliders do not become steps.
- **15/15 repeated native routes passed** (three repeats of all five routes), including genuine contact coverage, <10 mm contact clearance, <5 mm/s individual sole-vertex slip, <3 mm box penetration, body/foot motion bounds and leg anatomy.
- **19 affected Python animation/terrain tests passed**, plus native legacy phase and all-30-clip checks. The 60 fps captures reproduce the primary-run poses exactly at every frame checked.

## Changes

- Correct oriented-box ray intersection and world normals for ramps; explicit, bounded step-up and ground snap for terrain-enabled character controllers.
- A focused `tc_foot_placement.cpp` module: cached original mesh/weight data, measured sole patches, two-bone leg solving, world-space contact anchors, planted orientation locking, lifted toe-off, bounded swing trajectories, pelvis height smoothing and a forward knee pole. It preserves limb lengths and avoids overriding physical-animation bindings.
- Shorter, travel-matched strides on uneven ground; movement speed accounts for ramp rise. Walk/run switches preserve stance progress rather than merely copying cycle percentage. Newly generated defaults switch to running at 2.4 m/s instead of continuing a fast walking pose.
- Starter **v4** foot geometry has a more level heel-to-forefoot base. Bottom contact vertices use stable ankle weights, preventing shin blending from pulling the sole around during knee flexion. These are original procedural assets.
- Startup applies the intended idle immediately. It no longer blends out of whichever clip happened to load first. The startup blend-status getter also reflects that there is no prior-clip blend.
- New 3D starter graphs opt in with step height 0.25 m, ground snap 0.25 m and configured maximum slope 45°. **This pass qualifies up to 30°, not the full configured range.** Six-argument legacy movement graphs retain their prior behavior. Existing saved user rigs/scenes are preserved; the review scenes use freshly generated v4 assets.

## Watch and run

- [24 cm stairs — full 60 fps](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/final_videos/stairs_24cm_60fps.mp4)
- [30 degree ramp — full 60 fps](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/final_videos/slope_30deg_60fps.mp4)
- [Actual player review sheet](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/final_videos/terrain_review_sheet.png)
- [18 cm stairs preview](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/final_videos/stairs.mp4), [18 degree ramp preview](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/final_videos/slope.mp4), [extended locomotion/jump preview](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/final_videos/baseline.mp4)
- [Playable tall-stair package](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/fixtures_v4/stairs_24cm/Play.cmd), [playable steep-ramp package](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/fixtures_v4/slope_30deg/Play.cmd)
- [Tall-stair scene](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/fixtures_v4/stairs_24cm.tcscene), [steep-ramp scene](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/fixtures_v4/slope_30deg.tcscene)

The scenes originate from the public `TCEditorAPI.create_game_project_from_template` flow; disposable terrain boxes are then added to the scene metadata. Packages use the official `build_windows_player` service and its default native-player resolver. Motion runs in Kingdom. Blender only encodes captured native backbuffers; it does not generate or simulate the review animation.

## Timing and evidence

The foot-placement stage p95 in the primary captures was approximately 0.35 ms on flat ground, 0.68–0.69 ms on ramps, and 1.42–1.43 ms on the stair fixtures. Mesh/weight source data is cached. These figures concern this stage and these small scenes; they are not overall FPS or large-scene performance claims.

The player runs fixed 60 Hz scripted simulation with actual D3D11 rendering. Primary previews sample every third frame at 20 fps; the flagship clips capture every frame at 60 fps. Native captures are encoded without invented or interpolated motion. Hidden windows avoid stealing desktop focus. `benchmark-unsynced` removes present pacing, so these runs validate rendered poses rather than live frame pacing.

Raw evidence and checks:

- [Primary profiles and captures](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/final_review), [full-frame profiles and captures](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/motion_60fps)
- [Rendered acceptance checks](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/final_rendered_verification.log), [strict repeated native checks](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/strict_native_repeats.log)
- [Affected Python tests](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/affected_animation_tests.log), [native legacy checks](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/legacy_native_qualified.log)
- [Broader Python suite](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/python_sole_v4_qualified.log), [isolated UI recheck](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/ui_isolated_recheck.log)
- [Smooth-capture pose equality](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/terrain_pass/smooth_capture_verification.json)

The companion JSON records per-case statistics, source/player/manifest evidence hashes and validation scope. Earlier failed and intermediate runs remain under `terrain_pass` for traceability; only `final_review` and `motion_60fps` are the final captures.

## Remaining scope and known failures

- The broader suite is **485/487 passing**. Two UI layout tests fail: content-browser collapse/restore and viewport-focus height restoration. The isolated four-test UI module reproduces both failures. UI source was left untouched by this animation pass; no blanket green-suite claim is made.
- The checkout lacks five optional CMake-listed native test sources, including `tests/tc_runtime_core_tests.cpp`. The focused harness links the actual production runtime, but the unavailable whole native suite is not claimed as passing.
- Qualification covers static oriented boxes and an upright TC starter v4 rig. Arbitrary imported rigs, triangle-mesh terrain, moving platforms, unusual scaling and slopes above 30° remain unqualified. Sole-band checks are not whole-shoe collision certification; a foot can overhang a stair edge.
- The baseline jump route is reported separately: larger takeoff movement is physical/animated jump motion and is not subjected to the walking-only vertical bounds. Standing/crouch/crawl and grounded transitions remain separately observable in its profile/video.
- Contact stability and the diagnosed large snaps are improved. The motion is still procedural. Tall-riser poses remain conservative and can look crouched; body weight, stair-specific posing and final style still need animator polish before competitor-quality claims.

## Reproduce

The native harness is in `benchmarks/tests/native/terrain_contacts`; configure it into a scratch build folder, build `terrain_contact_checks`, then run it with a packaged `Content/main.tcruntime` and the expected minimum summit height (0, 1.4, 2.5, 1.9 or 4.1 m for the five fixtures). It executes the complete 1,440-step route and the negative bounds/trigger checks.

For a graphical replay, run the packaged player with `--scene <manifest> --renderer d3d11 --require-renderer --benchmark-unsynced --frames 1440 --scripted-terrain-review --capture-every 1 --capture-dir <fresh folder> --log <fresh log>`. Use `--frames 3720 --scripted-animation-baseline` for the extended route. Omitting the scripted flags launches ordinary interactive playback through `Play.cmd`.

The saved-profile verifier accepts `--evidence <terrain_pass folder>` and `--engine-source <game_engine source folder>`. New tests stay inside benchmark test subfolders.
