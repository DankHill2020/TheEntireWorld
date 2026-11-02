# Desktop windows and workspaces

[UI library](README.md) · [Desktop walkthrough](../UI_USER_GUIDE.md) · [Menus](TOOLING_REFERENCE.md)

Tech Connector has a project sidebar, workspace tabs, menus for specialist
tools, and a status area. A window can be open without its host application
being connected. Use **Apps > Capability Status...** before a live DCC action.

## Find a workspace

| Area | Open it from | What to do there | Check before leaving |
| --- | --- | --- | --- |
| Project sidebar | Left side of the main window; **Project** menu | Set the primary project, add search folders, browse files, and refresh the project tree. | Confirm the primary root and indexed extras. The installed `tools/` root stays included. |
| Chat | **Chat** tab | Ask about a file or task, review clarifications and plan receipts, and choose a model source. | A proposed action or draft graph is not a completed DCC edit. |
| Editor | **Editor** tab or **Open File** from a result | Inspect source, navigate, analyze, review changes, and save an edited file. | Verify the path and proposed diff before applying or saving. |
| Search / Symbols | **Search / Symbols** tab | Search indexed files, then use Symbols, Callers, or Implementation to inspect code. | A name in the index may be a helper rather than a runnable operation. |
| Pipelines | **Pipelines** tab | Build a graph, edit node attributes, save, test, and run a workflow. | Check required inputs, saved state, test output, and destination asset. |
| Assets | **Assets** tab | Search, preview, import, validate, and inspect asset provenance. | Inspect import state and save any asset edits. See the [Assets guide](ASSETS.md). |
| System Status | Bottom area; **Window** menu | Inspect context, model, index, and connection messages. | Read the specific warning or failure instead of assuming a green summary proves a host run. |

![The current Chat workspace with project sidebar, tabs, prompt, and status area](../assets/ui/01-chat-workspace.png)

### Chat, Editor, and Search together

Use **Chat** to describe an outcome and attach the file or asset that supplies
context. The selected context and model appear in the lower controls and System
Status. If a response proposes code, open its target in **Editor** and review
the actual path and diff before applying it. An editor buffer is not on disk
until **Save File** completes.

Use **Search / Symbols** when you know a name but not its file. Text search,
Symbols, Callers, and Implementation are separate lookups. Open a result to
confirm its definition and parameters. The Pipeline picker searches indexed
functions to make nodes; the Help library searches documented names and vendor
references. These search surfaces have different purposes and may show
different results for the same term.

### Pipelines and Assets together

In **Pipelines**, select a graph node to see its attributes, required inputs,
links, and source. An edit in Node Attributes changes the open graph; save the
pipeline again to persist the change. Click the graph and press **F** to frame
selected nodes or the full graph. Read the generated Python view, test output,
and host result separately. The [pipeline walkthrough](../UI_USER_GUIDE.md#build-and-verify-a-pipeline)
shows the full sequence.

In **Assets**, choose an item before using the inspector. Its type and import
state determine which preview or editor is available. Validate source,
dependencies, and destination before reimporting or exporting. A skeleton or
mesh viewport helps inspect content; it does not prove a runtime render or
animation playback. The [Assets browser guide](ASSETS.md) covers its controls.

## Specialist windows

**Kingdom** is the engine tool context of the shared World Editor. It includes
asset workspaces, runtime configuration, and an asset editor. Opening Kingdom
reuses Garden's authoritative viewport, Outliner, selection, camera, level document,
and undo history rather than constructing a second scene view. The asset editor
shows type-specific properties; skeleton and mesh related assets can use
viewport-oriented inspection. Preview or validation in the editor is not a
shipping runtime or platform acceptance result. See [engine assets](../TC_ENGINE_ASSET_SYSTEM_PLAN.md)
and [engine parity](../ENGINE_PARITY_PROGRAM.md).

**Ophanim** is the image and texture review suite. Open, inspect, and adjust
images with its desktop actions. Some actions need an open editor, layer, or
selection and may display a dialog. The [Ophanim reference](OPHANIM_TOOLS.md)
lists the current actions and their API boundary.

**The Garden** is the DCC tool context of that same World Editor. Its
command registry is larger than the small Python namespace used to route it.
Use the [Garden command catalog](../DCC_SMART_OPERATIONS.md) and the searchable
website command page to find a route. Registration does not establish that a
particular host is connected.

Use **DCC + Engine / Engine Tools / DCC Tools** to change the visible tool context
without replacing the viewport. Live DCC objects are authoring references and do
not enter Play or packaged builds. The selected reference's Details panel can
create a standalone runtime-ready TC asset; TC assets play immediately, while
authoring-only controls and helpers are omitted from the runtime snapshot.

In the DCC scene viewer, use **Find scene elements** above the Outliner to
filter by object name, type, state, or source path. Matching groups keep their
children visible. The **Instance Details** pane scrolls independently, so
visibility and texture actions remain reachable in a narrow sidebar. **Import
Scene** checks live bridge sessions before selection; a failed scene probe is
unavailable for import. A successful probe only confirms that the bridge
returned scene metadata, not that geometry, materials, or animation can be
imported correctly. Confirm the imported Outliner and viewport before saving.
Maya scene elements follow the source DAG parent chain in the Outliner. When a
full geometry snapshot contains NURBS control curves, the viewer draws their
sampled paths and lets you select them by clicking a path. Wire-only bounds
placeholders stay hidden unless a control has no curve data and is selected;
mesh fallback bounds remain visible when no mesh geometry was transferred.
If Maya returns a control or joint without sampled curve points, the viewer
shows a small selectable marker at its source position instead of a large
bounds box. Sampled controls remain visible over a live DCC viewport image;
the context toggle controls whether other connected sources appear there.
Maya's capped scene snapshot prioritizes visible meshes and NURBS controls
before other DAG nodes, so large hierarchies do not omit the geometry needed
for the viewport. A disconnected bridge can still leave a cached source name
in the Outliner; use **Import scene** to request fresh source content.
Explicit scene import now frames visible meshes and sampled controls, excluding
hidden rig bounds placeholders that can otherwise make the actual model too
small to see. Refresh requests a full scene snapshot when an outliner source
has no compiled render proxy yet.
When another source is imported, the viewer recalculates the shared scene scale
from visible mesh bounds; an earlier helper-only rig can no longer make later
geometry appear as a subpixel speck.
The animation strip uses a full-width frame ruler: click or drag on the ticks
to scrub, use the transport buttons or arrow keys to step, and enter an exact
source frame number beside the transport controls. Its labels follow the
connected scene's frame range. If a selected DCC live viewport has no current
image, the viewer displays the locally compiled scene instead; this fallback
does not imply the host's live stream or material transfer is working.

**DCC Driver / Second Screen** exposes connected host controls and viewport
workflows. Mobile Second Screen has separate LAN and remote relay transports;
pairing or a preview frame does not certify a live DCC operation. See
[mobile relay setup](../MOBILE_REMOTE_RELAY.md) and [federated viewport](../FEDERATED_DCC_VIEWPORT.md).

**Terminal Tools** can stage commands and show their output. Review the command
and resulting exit status; a staged command is not a successful run.

![The current Tools menu with the specialist suites](../assets/ui/07-tools-menu.png)

## Arrange the desktop

The **Window** menu shows or hides workspace tabs and System Status, anchors
or detaches tabs, and toggles full screen. If a panel seems missing, check the
Window menu before resetting project state. The active tab receives many
keyboard shortcuts; click a graph or editor before using its local shortcut.
For example, **F** frames selection only while the Pipeline graph has focus.

Use [keyboard shortcuts](HOTKEYS.md) for the current focus-specific list and
[menus and tooling](TOOLING_REFERENCE.md) for where each suite opens. Menu
entries can vary with installed modules and connected applications.

## A reliable route through the UI

1. Set the project root and add any extra source folders in the Project sidebar.
2. Find an existing function or asset in Search / Symbols or Assets.
3. Build or open a Pipeline, then inspect node inputs and output paths.
4. Save the graph, run its test, and read the actual terminal result.
5. Connect the required host, run the operation, and inspect the destination.

For exact buttons and a worked export example, continue with the
[desktop walkthrough](../UI_USER_GUIDE.md#build-and-verify-a-pipeline).

## Detailed DCC and engine workflows

Continue with [DCC and connected-engine workflows](DCC_WORKFLOWS.md), [engine editor library](ENGINE_EDITORS.md), [animation/rigging and reference poses](ENGINE_ANIMATION.md), or [conversion and unsupported assets](CONVERSION.md). Each distinguishes editor controls from API-only operations and verified runtime behavior.
