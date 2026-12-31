# Garden first play and visual review

**Review scope** · Third Person with no variant, a fresh project, and the first session a creator has in Garden. The goal for a short public demo is a readable game that a newcomer can change, play and reopen independently.

## Follow-up on the Garden starter and Unreal authoring

The original observations below describe the earlier build. A subsequent pass
changed the Third Person course, material grid, player framing, route markers,
health gate and objective HUD. The practice opponent waits for movement.
Character surfaces now follow the player after a saved level is recompiled.
This matters for older levels whose surface records contain an owner but no
explicit attachment.

[Watch the ten-second run](../../../.tech_connector/qualification/garden_play_proof_20261228/trail.mp4)
or compare [the opening frame](../../../.tech_connector/qualification/garden_play_proof_20261228/opening.png)
and [the editor](../../../.tech_connector/qualification/garden_play_proof_20261228/Garden-wide.png).
A scripted 600-tick run of the saved project reached all five pickups in four
jumps. It finished with 100 health. The capture used the native Windows D3D11
player and has no audio. The enemy briefly crosses the camera. The jump pose,
training props and editor shading still need polish.

### What the two prompt paths proved

The [execution record](../../../.tech_connector/qualification/garden_play_proof_20261228/gameplay-functions.json)
contains the requests, operations and outcomes. Tech Connector created two
new Garden gameplay classes and two new Unreal Actor Blueprints. The same
rules were exercised through each engine. The extraction rule passed all 16
input combinations and the dash rule passed all eight. The Unreal bridge ran
against a disposable UE 5.8.4 commandlet project and evaluated the compiled
Blueprint functions. Each write had a separate inspection. Repeating creation
at an occupied Unreal path failed without changing the saved file.

The registered planner handled explicit Boolean expressions without inference.
These checks do not cover freeform model reasoning, input binding, spawning in a
live editor map, Unreal PIE, or the same playable game running in both engines.
The starter replay is a separate Garden exercise. Next, exercise a rule from a
real player interaction, change its inputs during play, and verify the result
again after a restart in each engine.

## Original verdict

The gameplay loop is ahead of the presentation. A newcomer can move an actor, undo the move, play a separate snapshot and save the edit. The first wide view still asks the viewer to imagine which blocks represent enemies, objectives and equipment. The strongest first impression is an edit that changes the game. The weakest is a still frame of the starting environment.

### What a newcomer can try

1. Open **The Garden → Make Game Template…** and keep Third Person selected. Review the goal and controls. Choose **Open level in editor** and create the project.
2. Choose **Find tools → Choose an object**. Select **PhysicsCube** in the World Outliner and press **F** to frame it. Press **W** and drag an arrow. For a repeatable edit, change Location X from −3 to −1 in **Details** and choose **Apply Actor Changes**.
3. Try **Undo**, then **Redo**. Use **Alt+P** to play the level copy. Check the cube's position. Move with WASD and jump with Space. Collect five trail beacons. Optionally collect the sword and use the left mouse button near the training enemy.
4. Return to Garden and press **F8** to stop. Use **Ctrl+S**, close the project, reopen it and confirm Location X. Confirm that a changed asset or sequence is also saved and a conflicting external edit is reported.
5. Use **Find tools** or **Ctrl+Shift+P** for commands and the starter's controls. **Ctrl+P** searches assets. **Animation → Animation Timeline** restores the timeline separately. **All Tools** brings back the broader authoring workspace.

For a live session, prepare one previously saved project as well as a clean directory. Keep the guided route available without requiring a model, network, DCC host or an account prompt during the exercise. Rehearse the actual player on the presentation machine before promising a live handoff.

## Visual comparison

Epic documents its standard Third Person example as a movement and physics prototype with playable mannequins, ramps and platforms. Combat and Platforming are separate variations. Its editor documentation identifies floors, walls and physics props as part of the template environment. [Epic Third Person](https://dev.epicgames.com/documentation/unreal-engine/third-person-template-in-unreal-engine?application_version=5.8) · [Epic Level Viewport](https://dev.epicgames.com/documentation/en-us/unreal-engine/unreal-editor-interface?application_version=5.8)

The local Unreal reference is the Time Fighters editor's Third Person map. Its screenshots may include project changes. The local engine is 5.8.4 and the installation lacked a standalone template. The screenshots do not establish their capture build. The paired Garden images are the **software editor** from a freshly generated starter using the scene camera, followed by framing the selected ramp. All four captures measure 1526 × 870. The cameras, exposures and renderers differ. Never use these images to rank frame rate or infer that native Garden has no shadows.

| What a new user sees | Unreal reference | Garden editor | Why the difference matters |
| --- | --- | --- | --- |
| Route and scale | Ramps rise to an identifiable central deck. A perimeter and curved pieces break up the outline. | Four separate platforms and a tilted slab sit on a large field. Only the beacons suggest a path. | It's harder to judge where to go first, jump distance and where a jump will land. |
| Surface detail | Large and small grid lines continue across the floor, walls and inclines. | Large areas of single-color fill. The ramp has a distinct hue but little surface information. | Players lose scale and movement cues. |
| Contact and light | Shadow at the ramp base and curved support separates front and back planes. Sun direction is legible. | Face tint and the gradient sky dominate. No clear cast shadow at the feet or beneath the props in this capture. | Elevation and grounded contact become ambiguous. |
| Silhouettes | Round and straight shapes have different roles. Color is concentrated in accents. | Enemy, sword, beacons, obstacles and platforms share a box silhouette. | It takes instructions to distinguish threats from equipment. Color alone cannot carry interaction. |
| Avatar and camera | The reference editor images show no playable mannequin. Epic describes IK and character LODs in the stock project. | The character occupies roughly 16% of frame height in an arms-out pose. Ground takes up most of the lower frame. | A neutral idle pose, visible foot contact and a better camera target will do more for the first frame than adding facial detail. Motion requires a separate comparison. |
| Guidance | The standard example teaches movement through geometry. | A playable objective, pick-up and combat loop already exist. The route diagram and objective counter are separate from the actual spatial layout. | Garden can teach through play. Use the real level to drive directions and avoid hints that contradict it. |

**One diagnostic, with limits.** The 900 × 120 foreground rectangle at x = 312…1211, y = 630…749 in the two original wide PNGs covers unobstructed ground. Among 108,000 RGB pixels the Garden sample has one unique triplet and the Unreal sample has 930. This demonstrates the lack of surface cues in this region. It is sensitive to shading and encoding and is unsuitable as a visual quality score. Adding noise would inflate the number without improving comprehension.

### What changes in Play

I ran the same starter through Garden's native runtime and Direct3D 11 renderer on the RTX 3060 Ti. I used a hidden 1280 × 720 render target, fixed simulation steps of 1/60 second and no player input. The [opening frame sample](../../../.tech_connector/qualification/garden_first_edit_20261228/Garden-D3D.png) is at step 12. The [two-second sample](../../../.tech_connector/qualification/garden_first_edit_20261228/Garden-idle.png) is at step 120. The runtime adds a cloudy sky, directional light and cast shadows. Several first impressions still need attention.

- **The player looks frozen.** Both images show the arms extended and dark, orange-speckled surfaces. A separate [native player snapshot](../../../.tech_connector/qualification/garden_first_edit_20261228/state120.json) records `tc_idle` at frame 120. The clip has moving hands near hip height. In [animation evaluation](../native/src/tc_runtime_core.cpp#L4002) the cached animation updates world transforms only. The [facial pass](../native/src/tc_runtime_core.cpp#L4126) then rebuilds the entire hierarchy from stale local transforms when an oral cavity profile is present. The rest-pose hand positions agree with the silhouette. Preserve sampled motion through that pass and test with the character's actual scale. The surface speckling needs a separate material inspection.
- **The player takes damage before learning the controls.** The enemy is beside the player and health is already 90 at two seconds. Keep the first view safe until the player engages or leaves the starting area. Confirm that combat still works once entered.
- **The level flips horizontally.** The ramp is left of the player in the editor and right in Play. In this view, the [editor](../../ui/dcc_viewer/mesh_painter/viewport_camera.py#L21) and [software player](../native/src/tc_player.cpp#L2872) use forward cross up for the camera's right axis. The [Direct3D camera](../native/src/tc_gpu_renderer.cpp#L630) uses up cross forward. Correct the Garden projection, picking and gizmos together. Leave the DCC coordinates intact. Camera follow also changes framing.
- **The instructions lose contrast.** White labels cross the bright sky and the item hint ends at “Click”. Give the HUD a contrast backing and use the available width to wrap complete actions. Check light and dark environments at several viewport sizes and text scales.

**Controlled pose check.** I copied the generated runtime manifest and removed its one `ORALCAVITY` record in that copy only. With the same renderer, model, input and 120 steps, the [arms dropped into the sampled stance](../../../.tech_connector/qualification/garden_first_edit_20261228/Garden-diagnostic-control.png). Every changed pixel at step 120 fell inside the player region (x 527–752, y 224–523). The dark, striped surface remained. The fix should preserve the full rig and apply facial corrections on top of the animated transforms. Disabling the facial profile was a diagnostic experiment only.

The [editor overview](../../../.tech_connector/qualification/garden_first_edit_20261228/Garden-wide.png) and [ramp detail](../../../.tech_connector/qualification/garden_first_edit_20261228/Garden-ramp.png) use Garden's software viewport. The Unreal reference files were `ScreenShot00003.png` and `ScreenShot00000.png` in the project's `Saved/Screenshots/WindowsEditor` directory. There was no equivalent Unreal gameplay capture. These samples establish visual and state issues in Garden. They cannot establish interactive latency, audio quality, or comparative player performance.

## Why it looks this way

- The [starter generator](../authoring/game_template_service.py) creates a 96 × 96 ground plane from a scaled cube, a rotated slab, a physics cube and the beacon course. The training opponent and sword are also primitive props. The generator supplies a golden-hour profile, so changing the sky preset alone cannot solve the composition.
- The surface setup deliberately removes the base color texture when primitive UVs cannot reliably display the atlas. [Runtime actor serialization](../runtime/player_actor_records.py) reads the bound texture fields. Including the atlas among asset sources does not restore the missing material input. Simply putting the old mapping back risks stretched faces.
- The [level map](../authoring/game_template_service.py) includes separately authored positions. Its Third Person ramp marker is at (0, 0, 3), while the actor is at (4, 0.25, 3.5). The [HUD builder](../authoring/template_hud.py) supplies a fixed symbol strip for the map. Treat that as a route indicator until it follows live positions.
- The [native renderer](../native/src/tc_gpu_renderer.cpp) and [editor viewport](../../ui/dcc_viewer/gpu_viewport.py) have separate shading paths. Compare equivalent camera, lighting and fallback choices before diagnosing rendering defects from the software path.

## Highest-value visual work before the demo

**Resolve the opening first.** Hold the starting view for ten simulated seconds with no input. Require full health, visible idle motion matching the sampled clip, readable controls, and matching left/right positions for the ramp and cube at the same camera yaw. Move, jump, stop and recheck idle with facial controls enabled. Confirm the visible pose and the selected animation agree. Then address the environment in this order.

1. **Shared material and lighting path.** Give starter primitives repeatable, correctly oriented face UVs or world-scale projection, with a subtle grid and optional trim. Check ground, every ramp face and a nonuniformly scaled cube after save, reopen and Play. Add a visible scale reference and contact shading in the editor. Preserve a plain unlit option and report deliberate quality fallbacks.
2. **Compose the route.** Give the course a perimeter, a recognizable destination and visually connected changes of height. Keep the existing playable route intact during cosmetic work. Validate visible geometry against collision and re-run win, combat, loss and restart after any traversal change.
3. **Make interactions readable without text.** Use distinct designed shapes for a collectible, a sword and a training opponent. Start the character in a stable idle, frame the first two objectives and test feet on an incline. Verify that a viewer can identify each interaction in grayscale.
4. **Unify level guidance.** Derive map coordinates from persistent actor IDs and actual transforms. Move a beacon in Details, save and reload. The editor layout, HUD and runtime must agree about its new location.
5. **Rehearse with a new user.** Hand over a fresh project and ask the person to change a prop, play, stop, save and reopen without coaching. Record time to first edit, missed actions and the first confusing label. Target first edit within two minutes after the level opens, no lost work and no unannounced fallback. Treat this as an acceptance target until observed.

## Engineering changes in this pass

The [landing page](../../ui/game_engine/game_home.py) uses the starter's layout data. The [template picker](../../ui/game_engine/game_template_dialog.py) exposes goal, controls and setup requirements. [Workspace](../../ui/game_engine/engine_workspace.py) brings play controls forward, provides contextual tool search, allows switching back to full authoring, and checks active documents during saves and Play. [Asset editing](../../ui/game_engine/asset_editor_workspace.py) distinguishes guidance from editable surfaces. The [Content Browser](../../ui/game_engine/asset_browser.py) uses the same creation flow as Game Home when embedded.

Save All handles each document independently. If one save fails, already saved documents stay saved. Read the result for outstanding drafts. The focused tests cover cancellations, changed files, partial saves and asynchronous recovery. This work changes how users reach and trust the tools. It does not replace the renderer or the starter art.

### What was exercised

An offscreen Qt session used the Outliner, tool search and Details to move the physics cube, undo, redo, request an isolated Play snapshot, stop, save and reopen. The reopened X position was −1. The editor exercise simulated the player handoff. Separately, the native headless player on a reopened starter [completed the beacon objective, defeated the enemy with the sword and recovered from a death](../../../.tech_connector/qualification/garden_first_edit_20261228/report.json) in three scripted runs. These are separate checks. A first-time user and an interactive Play window still need a rehearsal together.

Local evidence includes [Game Home](../../../.tech_connector/qualification/garden_first_edit_20261228/first_start.png), the [template picker](../../../.tech_connector/qualification/garden_first_edit_20261228/starter.png), [tool search](../../../.tech_connector/qualification/garden_first_edit_20261228/find_tool.png), the [editor](../../../.tech_connector/qualification/garden_first_edit_20261228/garden_editor.png), the [edit](../../../.tech_connector/qualification/garden_first_edit_20261228/edit_move.png) and [verification details](../../../.tech_connector/qualification/garden_first_edit_20261228/verification.json). These files are local to the review machine.
