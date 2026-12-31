# Making a new game in Garden

[Engine review](engine-review.md) · [Asset editor coverage](authoring-coverage.md) · [Graph operation map](native-graph-map.csv) · [Debugging](debugging-depth.md)

## The question a game team needs answered

Can a designer replace the starter rules, a programmer add a new system, and an artist attach presentation without three separate implementations? To answer that, follow the state of an object rather than the count of templates. Garden has working examples of each stage. The open problem is agreement between the authoring language, the native player and the evidence returned to the editor.

The following is a source analysis and a proposed acceptance program. The examples describe reusable classes of game work. No new gameplay trial took place.

## 1. Frameworks, ownership and scripting

**What exists.** [Gameplay classes](../assets/gameplay_class_service.py#L32) cover actors, pawns, characters, controllers, components, objects and game instances. Resolution tracks inheritance, overridden collections and provenance. The [Python graph instance](../runtime/graph_instance_service.py#L84) has begin-play, named events, pause, fixed tick accumulation and execution receipts. The [execution layer](../runtime/graph_execution_service.py#L92) stages state, supports operation registration and associates errors with graph nodes. There is already a basis for reusable tools.

**Where a general-purpose workflow breaks down.** Class definitions can include named functions. The [inspected graph conversion](../assets/gameplay_class_service.py#L248) reads the event graph. An inherited list of functions alone does not prove call frames, argument and return handling or parent dispatch in a deployed game. Compare Python registration with the [player argument list](../runtime/player_graph_arguments.py#L36) and the hand-maintained native operation branches. New behavior outside the existing vocabulary needs a proven extension path to both. Arbitrary C++ or Python execution in the editor cannot be assumed to ship.

**What to build.** Define explicit world, level, player, controller, pawn, component and session lifetimes. Separate persistent state from transient caches. Expose creation, enable, disable, possession, travel, replication, destruction and unload order. Give each reusable function typed inputs, output pins, errors, default values, version and caller navigation. Provide a code-to-graph registration example with the same callable available in a packaged build. Let teams choose composition or inheritance. Keep simple games free to use defaults. Unreal separates player state from the controlled avatar, while Godot exposes composable scene trees. Both are useful references. [Gameplay framework](https://dev.epicgames.com/documentation/en-us/unreal-engine/gameplay-framework-quick-reference-in-unreal-engine) · [Nodes and scenes](https://docs.godotengine.org/en/stable/getting_started/step_by_step/nodes_and_scenes.html)

**Prove it.** Add a reusable component to a player and a vehicle. Transfer possession, reload a sublevel, disconnect an observer and respawn. The original player retains intended state. Each component begins and ends once. No callback fires against the destroyed pawn. A project-specific component installs and uninstalls without engine edits.

## 2. Input, movement and camera

The [keyboard contract](../runtime/player_input_contract.py#L3) has a fixed vocabulary including combat, vehicle, platform and second-player actions. It encodes alphanumerics and a short named-key set. Left and right modifier names collapse to the same code. Native logic includes controller switching and inventory cycling, [camera collision](../native/src/tc_runtime_core.cpp#L8083) and a locomotion path. This supports real starters. It does not establish an input framework for arbitrary remappable actions and devices.

Designers need independent input contexts for gameplay, menus, dialogue, building, driving and spectator mode. Require precedence, consumption, dead zones, tap versus hold, chords, buffering, conflict messages, device changes, focus recovery and persistent profiles. Let an author visualize the raw device sample, resolved action, consuming system, requested movement, collision result and final animation. Distinguish movement relative to camera, world, side-view axis or lock-on target. A camera needs a visible target, collision sweep, fallback distance, damping and transition owner. [Enhanced Input](https://dev.epicgames.com/documentation/en-us/unreal-engine/enhanced-input-in-unreal-engine)

Use controller, keyboard and remapped controls on stairs, moving platforms and a narrow camera corridor. Open a menu while holding an action, change device and return. No queued attack or movement may leak. Preserve the selected direction at landing and show the first tick where movement, pose and camera disagree. Compare 30, 60 and 144 FPS and one injected stall.

## 3. Abilities, inventories, progression and persistence

The [portable gameplay evaluator](../runtime/gameplay_system_runtime_service.py#L705) resolves activation tags, cooldown checks, costs and linked effects. The [inventory evaluator](../runtime/gameplay_system_runtime_service.py#L324) and [native item branches](../native/src/tc_runtime_core.cpp#L5349) support real changes. The 85-name player map contains several specific mechanics and no general named ability activation entry. Other consumers would need separate evidence. Verify whether each part is executed, translated, baked, substituted or unavailable.

A reusable ability needs eligibility, targeting, preview, commit, interruption, cancel, refund and end states. Its owner should change attributes, inventory and cooldown once. Damage, HUD, audio and FX consume the same outcome. Support authoritative denial and reconciliation for networked games. An inventory needs item definitions separate from instances, quantities, durability, equip sockets, quick slots, drop and transfer rules, save references and input prompts. A quest needs versioned objectives, branching history and recoverable references across level changes. Compare Unreal’s execution and replication model for abilities and hierarchy for tags. [Gameplay abilities](https://dev.epicgames.com/documentation/en-us/unreal-engine/using-gameplay-abilities-in-unreal-engine) · [Gameplay tags](https://dev.epicgames.com/documentation/en-us/unreal-engine/using-gameplay-tags-in-unreal-engine)

**New persistence risk.** [Native pickups](../native/src/tc_runtime_core.cpp#L5378) modify item counts, mirror some values into world variables and record equipment in separate maps. [Quick slots and item use](../native/src/tc_runtime_core.cpp#L5467) consult those maps. [Save version 3](../native/src/tc_runtime_core.cpp#L9897) writes scene, variable, transform, rigid-body and joint records. I found no explicit serialization of those equipment maps in that writer. A saved HUD count could therefore disagree with the state used to equip or consume an item. This is a source-derived risk. A reconstruction path or intentional transient policy should be demonstrated before calling it data loss.

Test a save in one process and reload in a fresh one. Acquire, equip, exchange, drop and consume a stack. Resume a partially completed quest during a cooldown. Check action results, consumed pickups, stack IDs, active slot, charges, timers, quest history and displayed values independently. Repeat through a save migration and an interrupted write. A same-process load can conceal retained transient state.

## 4. AI and navigation

There is actual [native tree evaluation](../native/src/tc_runtime_core.cpp#L774), patrol, perception, environment queries and combat response. Python also has [behavior trees](../runtime/gameplay_system_runtime_service.py#L504), state trees and a separate [character decision layer](../runtime/character_brain_service.py#L35). The risk is divergent interpretation.

The Python utility selector sorts direct children by descending authored utility and then identifier. It stops at the first non-failure. The [native selector](../native/src/tc_runtime_core.cpp#L825) compares successful evaluations including accumulated scores and uses a numeric action value to break ties. A nested child with a larger total or two equally weighted actions can resolve differently if both paths receive equivalent data. Verify what the compiler actually preserves before claiming a reproduced mismatch.

AI authors need typed blackboard keys, per-agent overrides, aborts, running tasks, services, perception memory, squad coordination, query scoring, movement requests, replanning reasons and navigation failures. The diagnostic view should show inputs, rejected candidates, winning path and cost at a selected tick. A missing path must explain whether the target is unreachable, a layer is unloaded, the agent lacks clearance or the query timed out.

Test a branching patrol with equal utility, a stimulus behind cover, a blocked path, an interrupted task and a target removed during pursuit. Run it from preview and the packaged player. Compare action IDs, order, cancellation and path outcomes. Permit explicitly documented differences such as reduced tick frequency for distant agents.

## 5. Combat, reactions and multiplayer consequences

[Damage profiles](../runtime/tc_combat_damage_service.py#L146) describe zones and hit volumes. The native player contains [body-zone separation](../native/src/tc_runtime_core.cpp#L5026), [penetrating shots](../native/src/tc_runtime_core.cpp#L7323) and [projectile logic](../native/src/tc_runtime_core.cpp#L7494). The detachment branch hides a source renderable and requires separately supplied mesh, skin and cap inputs. That is useful for pre-authored pieces. It does not establish arbitrary runtime cutting or automatically fitted collision for a new rig.

The [melee sweep branch](../native/src/tc_runtime_core.cpp#L5105) reads a press edge, tests range and a horizontal cone, and checks visibility. It can support a deliberately forgiving area attack. An authored blade tracing a socket arc across animation samples has different semantics. Give creators an explicit choice. Show previous and current sockets, traces, hit filters, victim IDs, damage application, blocked hits, stun cancellation and invulnerability windows. Separate presentation choices and platform content settings from authoritative damage.

Test one fast strike through two targets, a wall, a near miss above the weapon, a hit on an already disabled zone, one multi-hit attack and a repeated network event. Verify damage once per intended hit window, reaction direction, cooldown and persistent cleanup. Confirm an unaffected observer sees the same gameplay state with reduced effects. [Combat replication](../runtime/tc_combat_network_service.py#L70) warrants a cross-machine check before treating the local receipt as a match result.

## 6. Templates and scripting freedom

Starter games should express their default conventions as editable project data. Preserve hard checks for missing references and invalid values. Convert deliberate changes to [default camera and movement rules](../authoring/game_template_service.py#L733) into a visible fork or an adopted design with replacement acceptance criteria. Keep optional weapons, AI, health, dialogue, crafting, construction and save systems independently removable. Removing a subsystem should identify dangling references and hidden input consumers before changing files.

Do the following in two contrasting templates. Add a new interaction from an empty action rather than a built-in inventory entry. Use the same item as a world pickup, NPC reward and tool in a puzzle. Add a custom win condition, change the camera and remove combat. A project programmer should supply one new operation. A designer should wire it. A player should be able to finish, lose, reload and restart in the packaged game. The API should report the exact affected assets and which checks ran. This tests whether Garden can support someone else’s game design.
