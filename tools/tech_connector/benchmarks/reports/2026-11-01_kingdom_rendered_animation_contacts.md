# Kingdom rendered animation contacts — 2026-11-01

Implemented and verified in the actual Windows D3D11 player. This is a scoped flat-ground starter-animation improvement, **not an Unreal/Unity parity certification**.

## What changed

- Correct feet-origin/capsule alignment, including stance changes; old manifests retain zero-offset behavior.
- Replaced coarse leg oscillation with planted-ankle targets solved against the actual unequal-length TC legs. Breathing and landing compression no longer translate planted feet with the pelvis.
- Playback follows actual post-physics distance, including friction/damping, rather than requested velocity.
- Eight directional walk and eight directional run clips; run directions no longer fall back to forward run. Continuous heading follows actual travel, including angles between authored sectors and sideways crouch/crawl. Idle retains world facing across camera orbit.
- Lowered arms from the T-pose, corrected arm swing axes, removed stale middle elbow keys, bent running elbows and improved crawl reach.
- Phase-preserving grounded switches, shortest-angle rotation blending, missing-channel/rest-pose blending, longer reversal blends (up to 0.35 s), short takeoff/landing entry blends. Landing uses its authored length.
- Authored foot/landing events now compile and execute in native playback. Added native capture/diagnostic route for repeatable visual review.
- New high/cinematic defaults use native resolution; temporal options remain available. Camera starts closer. Existing saved user scenes were not migrated.

## Actual-player evidence

- **3,720 consecutive hardware-rendered frames**, 60 Hz simulation, 62 simulated seconds, NVIDIA GeForce RTX 3060 Ti, software adapter false, GPU skinning active.
- **30/30 clips separately rendered**, another 2,353 frames. The gameplay route covers 25 controller-selected clips; the gallery additionally exercises the composite jump and optional start/stop/pivot assets. These optional clips are not claimed to auto-trigger in the default controller.
- Tested eight walk/run headings, 22.5° walk, 67.5° run, forward/sideways crouch and crawl, idle, jumping, landing, reversal, stopping and idle camera orbit.
- 133 foot-contact events and one landing-contact event reached the native player during the full route.
- Worst per-clip steady-stance ankle drift at p95: **1.10 mm/s walk; 10.55 mm/s run**. Crouch/crawl p95: approximately 0.22/0.43 mm/s. Ankle height during measured stance: 0.0689–0.0700 m. The authored ankle target is 0.07 m, not the sole surface.
- Takeoff observed 0.1167 s versus authored 0.125 s; landing observed 0.4833 s versus authored 0.5 s (within one 60 Hz sample). Air/fall state residency follows actual trajectory, not forced completion of a one-second loop.
- Off-angle/sideways/idle-orbit heading errors below 0.0001° in the checked steady windows. Reversal blend and idle facing also checked directly against native skeletal transforms.
- **480 Python benchmark regression tests passed** (34.041 s); native phase/legacy compatibility, all-clip finite poses, non-loop terminal-pose hold, actual-distance playback, stance origin, event dispatch, continuous facing and reversal checks passed. This is not an all-engine test claim.

## Lengths

Walk cycle 0.95 s at 1.6 m/s reference; run cycle 0.8 s at 3.5 m/s reference. Playback scales with measured speed. Crouch walk 0.8333 s; crawl 1 s. Idle/crouch idle 2 s; crawl idle 1 s. Takeoff 0.125 s; jump/air/fall assets 1 s; landing 0.5 s. Optional start 0.5833 s, stop 0.6667 s and pivots 0.75 s. Every key/event is within its clip; loop endpoints match. Full 30-clip inventory is in the JSON evidence.

## Review artifacts

- [Actual player recording](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/contact_pass/visual_review/default_animation_player.mp4): 1,240 backbuffer samples at 20 fps from the 60 Hz simulation; no synthetic/interpolated frames.
- [All 30 actual-player captures](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/contact_pass/visual_review/all_30_clips.png).
- [Raw accepted player telemetry](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/contact_pass/accepted_frames.jsonl).
- [Per-clip contact metrics](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/contact_pass/qualified_contact_metrics.json).
- [Native checks](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/contact_pass/qualified_native_checks.log); [Python checks](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/contact_pass/qualified_regression.log).
- [Disposable scene](C:/Users/Aaron/Documents/ChatGPT/TechConnect/kingdom_animation_20261101/contact_pass/fixtures/directional_project/animation_acceptance.tcscene), built through the official player package service using its default native-player resolver. Ground enlarged only in this test fixture to keep the full route on visible geometry.
- Source/player/manifest/video SHA-256 hashes and all clip/frame/duration checks are included in the companion JSON.

The native logger appends on reruns. `accepted_frames.jsonl` and gallery `*_accepted.jsonl` explicitly select the last frame-1-to-end run; assertions require consecutive frame numbers. Raw append logs were retained, not counted twice.

## Reproduce

Run the focused Python tests in `benchmarks/tests/test_starter_animation_phases.py` and `test_starter_contact_motion.py`. Build `benchmarks/tests/native/animation_baseline` with CMake and execute `kingdom_animation_checks` both without an argument and with the packaged `Content/main.tcruntime`. For graphical playback, run packaged `TCPlayer.exe --scene <manifest> --renderer d3d11 --require-renderer --frames 3720 --scripted-animation-baseline --capture-every 3 --capture-dir <new folder> --log <new log>`. Full paths to the package and test scene are above. Use a fresh log or select the final run as described.

## Remaining visual scope

These original procedural motions are visibly more functional than the floating/T-pose baseline. They still need an animator's quality review before competitor-level claims. Flat-ground ankle proxies do not certify deformed sole contacts, hand locking, slopes/stairs, imported skeletons, root motion or motion-capture quality. Blended transition frames are excluded from the steady-contact statistic; reversal continuity and phase timing were separately tested. Capture-heavy hidden-window runs are not end-user FPS benchmarks. The recording and gallery are review evidence, not a blanket live-demo readiness claim.
