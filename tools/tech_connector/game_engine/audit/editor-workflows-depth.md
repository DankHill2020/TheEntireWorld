# Can a team build, change and ship a game in Garden?

**Editor workflow review following the first foundation changes** · [Baseline](editor-experience.md) · [Implemented changes](foundation.md) · [Roadmap](roadmap.md)

**The main risk is uncertainty about which version of the game the user is looking at.** The level, selected actor, asset editor, sequence, running game and build profile can each have their own state. A material artist can save the level, start play and still be looking at an older material. A designer can make a valid change to a camera and get a template validation error. Improving panel appearance alone leaves both problems intact.

This chapter follows source paths from visible controls to their consumers. It distinguishes observed code behavior from risks that need a live reproduction. No fresh editor, user, hardware or assistive technology trials were run for this chapter. External examples illustrate useful design choices. The proposed targets at the end are acceptance criteria.

## 1. Follow a change across the project

Consider one ordinary request. Make the hangar door warn the player before closing. A designer changes a trigger, an artist revises the warning light, an animator adjusts timing, a UI author adds a message and a tester checks the result with a controller. Five people need to agree on the same object, dependencies and revision.

| Handoff | What Garden exposes today | What the next person needs |
| --- | --- | --- |
| Designer to artist | [Object commands](../../ui/game_engine/engine_workspace.py#L2294) and [dependency explorer](../../ui/game_engine/engine_workspace.py#L2227) | Jump from the placed door to the shared asset, see other affected doors, and choose an instance override or shared edit. |
| Artist to animator | [Editable assets and recovery](../../ui/game_engine/asset_editor_workspace.py#L646) and [timeline](../../ui/game_engine/animation_timeline.py#L90) | Pin the changed material while scrubbing the door. Identify the source clip, playback rate, and exact warning frame. |
| Animator to programmer | [Graph editing](../../ui/game_engine/asset_editors/node_graph.py#L517) and [native event listeners](../native/src/tc_runtime_core.cpp#L8126) | Follow the actual trigger, event occurrence, graph connection and outputs. Distinguish two doors closing in the same tick. |
| UI author to tester | [Layout preview](../../ui/game_engine/ui_document_editor.py#L237) and [native button focus](../native/src/tc_player.cpp#L2661) | Verify final font, gamepad navigation, narration, visual warning and alternative cues in the running scene. |
| Tester to release engineer | [Build reports](../../ui/game_engine/production_tools.py#L316) and [distribution review](../integration/game_distribution_preflight.py#L156) | Identify the exact game, entry level, target, settings, dependencies and changes since approval. |

**Design decision.** Keep the existing editors. Give each a common way to show the active project, document, selection, source or instance, unsaved state and preview target. A short breadcrumb can identify the door and its material. An expandable details view can expose IDs, revisions and compilation evidence. The same identifiers should drive keyboard commands, agent actions, history and bug reports. A human must be able to repeat a reported edit with AI disabled.

## 2. Protect work before accelerating iteration

### Critical · What Save All saves

[Ctrl+S invokes Save All](../../ui/game_engine/engine_workspace.py#L1280). Its [handler](../../ui/game_engine/engine_workspace.py#L1954) writes world settings into the viewport, saves the level, optionally updates a sequence and returns the level result. It never asks the asset editor to save its working copy. A sequence may even be written when the level save returns false. The [asset editor](../../ui/game_engine/asset_editor_workspace.py#L1777) has separate validation and saving. This is an observable discrepancy in command scope. Actual loss of user data was not tested.

[Play in Editor](../../ui/game_engine/engine_workspace.py#L2480) supports an isolated document for a dirty level and a fast path for saved data. Retain both. That code alone does not establish that a dirty dependent graph or animation is included. [Asset save](../../ui/game_engine/asset_editor_workspace.py#L1948) marks the session saved and invokes selected compilers without using the returned Boolean to determine its own success. Writing an asset and compiling a usable replacement are separate outcomes.

**Proposed behavior.** List all dirty documents before Save All and preflight revision, write access and dependencies. Show a result per document, including partial completion. Offer Save Current alongside Save All. Before Play, show whether working copies, saved revisions or a previous successful compile will run. Keep the previous playable version available if an edit fails. Make a stale preview explicit and disallow counting it as verification of the edit.

### Critical · Reopening and concurrent edits

[Session recovery](../../ui/game_engine/asset_editor_session.py#L102) writes a temporary file and checks the source hash before automatic restoration. That is useful protection. A changed hash returns no automatic recovery data. A reviewer needs an explicit comparison with the newer file. In the [generic authored save branch](../../ui/game_engine/asset_editor_workspace.py#L1875) the editor reads the latest document, replaces its entire properties object with values from the UI and writes directly to the source before registration. No comparison with the revision at open is apparent in that branch. A collaborator's changed field or an interrupted write is therefore at risk. Specialized services have separate code paths and need their own proof.

The [starter creation scope](../authoring/game_template_service.py#L1233) checks ownership and handles ordinary exceptions. Its standalone checkpoint uses a different operation name from the [pending sequence scanner](../integration/native_editor_undo_service.py#L474). An outer tracked sequence can offer additional protection. Establish what survives a killed standalone process before promising automatic recovery.

**Proposed behavior.** Retain the original revision and changed fields. Show local, base and external values together. Automatically preserve disjoint changes only where the asset schema supports that operation. Save a conflict copy otherwise. Reopen the written asset and verify dependencies. Bring incomplete creates, recoverable drafts and conflicts into [Recovery Center](../../ui/game_engine/recovery_center.py#L187) with owner, time, target and safe next action.

## 3. Workspaces and everyday operation

### Orient a new creator

The [starter wizard](../../ui/game_engine/game_template_dialog.py#L303) uses a [painted diagram](../../ui/game_engine/template_layout_preview.py#L100). A route diagram is useful. Label it clearly and let the user inspect an actual player view and binding-aware controls before judging the template. Offer a first guided task that changes something visible, enters play, returns and undoes it.

A project may contain several settings assets. The [settings shortcut](../../ui/game_engine/engine_workspace.py#L1963) opens the first matching type and creates one when none exists. That can surprise a team maintaining multiple profiles. Resolve settings from the active project and target, show the selected profile explicitly and ask before creating shared project files from a navigation action. Separate personal layout and key bindings from project defaults, per-level overrides and device fallbacks. Show the effective value and why it won.

The [wizard offers six targets](../../ui/game_engine/game_template_dialog.py#L216), [profile editing uses its own target list](../../ui/game_engine/asset_editors/project_settings.py#L35), and [graphical packaging here requires Windows](../../ui/game_engine/production_tools.py#L174). Show the same target status at all three points. Separate cook, playable artifact, hardware check and distribution eligibility. An unavailable export should explain whether a missing SDK, unsupported player or untested device is responsible.

### Keep room for the work

Garden now labels timeline playback separately and [searches menus and direct toolbars](../../ui/game_engine/engine_workspace.py#L2702). Preserve that improvement. A button inside a specialized panel does not automatically appear in that enumeration. Give important panel actions stable command IDs and searchable aliases. Show their selection requirements and open the relevant panel on request. Keep Ctrl+P for assets and Ctrl+Shift+P for commands.

[Responsive layout](../../ui/game_engine/engine_workspace.py#L2804) automatically hides Details below 1180 logical pixels, Outliner below 860 and Content under height constraints. This protects the viewport but can hide the next step when chat expands. Provide labeled collapsed tabs, a quick reveal and a route back to the prior selection. Restore intentional visibility and keyboard focus across resize, monitor changes and relaunch. Test hidden, floating, tabbed and pinned states independently. Store presets by user and discipline. Godot's feature profiles show how to simplify the surface while preserving underlying project capabilities. [Godot editor feature profiles](https://docs.godotengine.org/en/stable/tutorials/editor/managing_editor_features.html)

### Make selection and history predictable

[Group transforms](../../ui/dcc_viewer/mesh_painter/level_actor_editing.py#L607) filter [locked objects](../../ui/dcc_viewer/mesh_painter/level_actor_editing.py#L511). The [shared-property edit](../../ui/dcc_viewer/mesh_painter/level_actor_editing.py#L681) limits changes to mobility, visibility and tags and groups undo. Show selected, editable and skipped counts before an edit. Give mixed values a distinct state, expose relative versus absolute coordinates, local versus world space, pivot and snapping, and let users preview numerical changes across objects. Preserve an object comparison while selecting a second actor. Unreal's table supports comparing many values, while Unity offers a focused inspector. [Unreal Property Matrix](https://dev.epicgames.com/documentation/en-us/unreal-engine/property-matrix-in-unreal-engine) · [Unity Inspector](https://docs.unity3d.com/6000.0/Documentation/Manual/InspectorOptions.html)

[Undo follows focus](../../ui/game_engine/engine_workspace.py#L2261). Browser operations have their own history and redo is unavailable there after rollback. Show the action and target before Undo. Test toolbar and palette invocation after focus changes. Scope Delete, duplicate and transform shortcuts to their intended viewport, graph or field. Keyboard editing of a property must never delete the actor behind it.

## 4. Specialist workflows and studio handoffs

### Content, reimport and version control

The [Content Browser](../../ui/game_engine/asset_browser.py#L398) has filters, [drop and reimport handling](../../ui/game_engine/asset_browser.py#L1735) and [Perforce selection actions](../../ui/game_engine/asset_browser.py#L2461) with confirmation and changelist choice. [Dependency Explorer](../../ui/game_engine/asset_insights.py#L64) traverses outgoing edges, marks cycles and supports [replacement, recoverable deletion and undo](../../ui/game_engine/asset_insights.py#L104). These are useful foundations for asset ownership.

The external update scan compares newer modification times and skips missing sources. An older timestamp after a branch switch, a moved file or replacement with the same timestamp can evade this particular signal. The automatic handler iterates reimports individually and refreshes the browser. Measure where those operations consume UI time. Provide explicit missing, moved, changed, locally edited and locked states. Offer locate or relink, compare import settings, and preview which existing overrides and dependent packages will change. Check content identity on use and before publishing.

Show affected assets and references in both directions before replace or delete, with a visible depth limit and unresolved edges. Keep the dependency view navigable as in Unreal. [Unreal Reference Viewer](https://dev.epicgames.com/documentation/en-us/unreal-engine/reference-viewer-in-unreal-engine) A real studio review should cover the source, metadata, dependent graphs and generated output together. Verify Perforce checkout and a Git branch change independently. Preserve personal settings and avoid adding derived caches to shared changes. A prompt operation must respect the same locks and show the same preview.

### Graph authoring and gameplay

**Critical.** [Connect Selected](../../ui/game_engine/asset_editors/node_graph.py#L535) chooses its source and target from the first two selected rectangles and takes the first output and input. Qt explicitly provides no ordering guarantee for that selection list. [Qt selection contract](https://doc.qt.io/qt-6/qgraphicsscene.html#selectedItems) The user cannot reliably express direction or a non-default pin through this command. [Structural validation](../../ui/game_engine/asset_editors/node_graph.py#L354) can catch missing nodes or cycles while a valid edge still carries the wrong value.

Require explicit direction and named typed pins. Offer keyboard and pointer routes, highlight compatible inputs and show a choice only when several connections make sense. [Current analysis](../../ui/game_engine/asset_editors/node_graph.py#L628) shows estimated costs and material diagnostics. Label each stage separately so authors can distinguish a valid graph, a compiled target, a bound shader and a measured result. Clicking an error should focus its node and pin. For gameplay, record the active object, execution order and values, and support pausing to inspect them. [Unreal Blueprint debugger](https://dev.epicgames.com/documentation/en-us/unreal-engine/blueprint-debugger-in-unreal-engine)

The [native effect listener](../native/src/tc_runtime_core.cpp#L8126) uses prefix matching, breaks on the first match and advances to the end of the scanned events. Multiple hits can produce one response. Designers need an explicit choice between each occurrence and one response per tick, plus a trace showing suppressed events. Similarly, [template validation](../authoring/game_template_service.py#L733) treats camera and movement changes as errors. Let a designer deliberately revise the project rules while continuing to catch missing dependencies, invalid inputs and broken references.

### Technical art, animation, physics and FX

Use one selected character and timeline to answer why a foot slips. Show the imported clip, retarget pose, controller state, root motion, ground contact and final result for the same tick. Pin a joint, compare two takes, step across the collision and export a short trace. Keep edits reversible through a solver change. [Physics controls](../../ui/game_engine/physics_joint_editor.py#L145) and [FX trace capture](../../ui/game_engine/fx_properties.py#L444) are existing entry points. Distinguish an animation frame from a simulation substep and a displayed frame. Verify the selected event on the actual player before reporting visual success.

### Runtime interface and access

The [UI editor](../../ui/game_engine/ui_document_editor.py#L219) stores accessible names, fonts, activations and anchors. Its preview labels itself as a layout approximation. The [Windows focus loop](../native/src/tc_player.cpp#L2661) cycles visible actionable buttons, and the [traced text renderer](../native/src/tc_gpu_renderer.cpp#L1036) creates a scaled Segoe UI font. These paths do not establish arbitrary font fidelity, complex shaping, meaningful focus order or spoken context. Require a logical focus tree, role, name, value, disabled reason and announcements for changing objectives. Check actual narration with players. [Microsoft screen narration guidance](https://learn.microsoft.com/en-us/xbox/accessibility/xbox-accessibility-guidelines/106)

Carry remapped controls into prompts and tutorials. Test captions with speaker and sound direction, grayscale warnings, reduced motion, high contrast, touch targets, bilingual overflow, text scaling and a controller disconnect during rebinding. Apply comparable standards to editor graphs, selection, validation errors and [task cancellation](../../ui/game_engine/task_center.py#L140). Distinguish a requested cancellation from a worker that has actually stopped.

## 5. Proposed acceptance gates

Priorities indicate dependency order. No row represents a completed trial. Record elapsed time, assistance, mistaken actions, before and after content hashes, affected objects, undo steps and player observations. Split cold and warm timings and identify hardware, project size and input device.

| Order | Trial | Required outcome |
| --- | --- | --- |
| P0 | Modify level, material and sequence, with one read-only file and one compile failure | Every dirty item accounted for. Zero false current-build indicators. No lost edits. Relaunch and recover drafts. |
| P0 | Kill a disposable starter creation after each file and registration boundary. Add a conflicting edit before restart | Exactly one complete project or explicit unresolved conflict. Preserve foreign bytes. No duplicate registrations on a second restart. |
| P0 | Connect two multi-pin nodes in both selection orders, including keyboard entry. Run two simultaneous door events | Identical intended source, destination and pins after reload. Both events individually traceable. No accidental action on a similarly named event. |
| P1 | Five beginners create, play, modify and reopen a game. Repeat with chat expanded at 100%, 150% and 200% scaling | At least four reach gameplay unaided within three minutes. All can identify the current level and distinguish game from animation playback. Zero unreachable primary actions. |
| P1 | Edit 100 actors with 12 locked, mixed values and distinct transforms | Before confirmation show 88 editable and 12 excluded. Only requested properties change. One undo restores every affected value. |
| P1 | Artist reimports a shared source while another user changes an override. Repeat on a 10,000-asset project | No silent overwrite. Review exact consumers and stale states. After indexing, target p95 search response under 150 ms on the declared reference workstation. |
| P1 | Complete a menu, remap, objective, save and reload with keyboard, controller and narration separately | Every required action reachable. No focus traps, clipped essential information, color-only prompts or missing announcements. |
| P2 | Studio hands a project to a clean workstation with a different display layout and no AI | Restore usable panels, resolve the same profile and launch the same revision. No personal settings or cache files required. |

**Release rule.** A feature needs separate evidence for the underlying operation, the creator's workflow and supported customization. Repeat the relevant journey with a changed style, a different input device and a saved project from the previous supported version. A passing backend test covers only its own operation.
