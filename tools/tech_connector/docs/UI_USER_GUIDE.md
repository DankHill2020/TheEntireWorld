# Tech Connector desktop guide

[UI library](ui/README.md) · [All workspaces](ui/WORKSPACES.md) · [Modules and languages](ui/MODULES_AND_LANGUAGES.md) · [Add a host](ui/ADD_A_HOST.md) · [Keyboard shortcuts](ui/HOTKEYS.md) · [Full API reference](ui/API_REFERENCE.md)

This guide covers the main desktop controls and the safest way to turn a prompt into a working pipeline. It is written for artists and technical directors using the current Tech Connector UI. Button names are shown exactly as they appear in the application. The images are captures of the current Tech Connector widgets with sample project labels and a demonstration Maya export node. They show where to work; they are not evidence that a pipeline ran.

Open the complete clickable library inside the app with **Help > UI Guide & Hotkeys...**.
The [API reference](ui/API_REFERENCE.md) covers the Python interface and the
generated DCC function catalog; use it when writing integrations or looking up
an exact call signature.

## Choose the right guide

This page is a worked desktop path: set a project, find code, build a graph,
test it, and check a live result. The desktop contains more than that path:

- [Desktop windows and workspaces](ui/WORKSPACES.md) maps Chat, Editor,
  Search / Symbols, Pipelines, Assets, System Status, The Garden, Ophanim,
  DCC Driver, Terminal Tools, and the Window menu.
- [Menus and tooling](ui/TOOLING_REFERENCE.md) lists the entry points for
  each suite and connected application.
- [Modules and languages](ui/MODULES_AND_LANGUAGES.md) explains what can be
  enabled separately, how to inspect the current build, and how Python, C#,
  Unreal C++, and Photoshop UXP fit into the product.
- [Add a DCC or art application](ui/ADD_A_HOST.md) walks from indexing an
  official API to implementing and validating a live bridge.
- [Assets](ui/ASSETS.md) and [Ophanim](ui/OPHANIM_TOOLS.md) cover their
  specialist controls. The [API reference](ui/API_REFERENCE.md) is for exact
  methods and operation catalogs.

An indexed API name or visible menu item is a way to find a capability. Check
the connection, entitlement, required inputs, and destination output before
describing an operation as completed.

## Find your way around

![Tech Connector Chat tab with Project setup on the left, workspace tabs across the top, a sample prompt at the bottom, and System Status below it](assets/ui/01-chat-workspace.png)

1. **Project** is the left sidebar. Choose the primary project, add folders to search, and open files here.
2. **Chat**, **Editor**, **Search / Symbols**, **Pipelines**, and **Assets** are the main tabs.
3. **Chat** shows the request, progress, questions, result, and errors. A plan or draft receipt does not mean an app has been changed.
4. Type a request in the bottom prompt box and choose **Send**. Check **System Status** for the active context, model, knowledge index, and DCC connections.

### Set the project scope

Choose **Set Primary** for the folder used for saves, builds, and relative paths. Use **+ Add Folder** for another folder or drive that should be searchable. **Refresh** updates the project tree; **Remove Folder** removes a secondary folder from the scope without deleting its files. **Directories** shows and manages the indexed roots. The installed `tools/` folder is included automatically; added folders do not replace the primary project. Changing roots refreshes the search index and does not edit the indexed files.

If the project label says **No active project**, set a primary folder before building a pipeline that needs project relative paths. If a function is missing, confirm its folder is in scope and allow the function list to finish preparing. An indexed file is source evidence; its presence alone does not prove a DCC bridge can run it.

## Make a request in Chat

Use ordinary language and name the host, source, destination, and intended outcome. For example:

> Build a pipeline using our existing Maya FBX export function to export the selected mesh and skeleton, then import the FBX into the selected Unreal project. Show me the graph before running it.

For a code question, select or open a file and ask about that file. **Prioritize open files** asks Tech Connector to favor files already open in the editor. For an existing function, use **Search / Symbols** or the Pipelines function search to find it first.

Read the response as a status report:

- **Clarification Needed** means a required input is missing. Supply the exact file, asset, selection, or destination when possible.
- **Graph built in Pipelines … Unsaved draft** means the graph is visible for review. It has not been saved or run.
- **Saved / compiled** means a reusable pipeline was written. It does not prove a DCC action succeeded.
- **Run completed** must be checked against the app or destination asset. A terminal command being sent is not a verified export or import.

Progress updates lead with a verified finding or change, then state what is
happening next. Long-running work posts a bounded heartbeat instead of going
silent. Planner names, repair-attempt counters, model transport messages, and
serialized validation structures stay in diagnostics rather than normal Chat.
An update that says no action is needed is informational; when input or
approval is required, the update names the exact decision or missing target.
The detailed status area can still show stage and elapsed-time information
without filling the conversation with repeated logs.

You can switch model source in **Model Providers**. **Always local** uses a local model; the cloud option remains available when configured. Model choice affects generation, while the saved graph, connected host, and test results determine what actually runs.

## Build and verify a Pipeline

![Current Tech Connector Pipelines tab with a Maya export_fbx node, missing required export path, toolbar, function search, and Node Attributes panel](assets/ui/04-pipeline-builder.png)

This example graph is deliberately **unsaved** and its required `export_path` is empty. The orange outline and **MISSING REQUIRED INPUT** label show why it is not ready to run. The **Saved Pipelines** list is empty in this capture.

![Close-up of the current Pipelines toolbar with Save / Compile, Build From Prompt, Use Default Settings, Maya DCC filter, export_fbx search, and Add Node](assets/ui/06-pipeline-controls.png)

1. Open **Pipelines**. Enter a **Name** and **Pipeline Goal / Description**, or ask in Chat to build the graph. **Build From Prompt** resolves the description into indexed functions, arguments, and links.
2. Inspect the **Node Graph** before saving. Check each node's DCC, function, required inputs, outputs, connections, and destination. Select a node to edit its attributes on the right. **Python** shows the generated code view.
3. To add a known function, choose the **DCC** filter, type in **Search / Filter**, select the matching function, then choose **Add Node**. For a basic Maya FBX export, filter to **Maya** and search `export_fbx`; choose the function with the source path you expect. Search results can include multiple similarly named functions.
4. Check source files with **File Location** and **Open File**. The checkbox **Open in external editor** is off by default. Turn it on to use **Choose IDE…** for PyCharm or another editor. Leave it off to open the file in Tech Connector's editor.

   ![Current Node Attributes panel for Maya export_fbx showing the source file, Open File, unchecked external editor option, Choose IDE, and missing required export_path](assets/ui/05-node-attributes.png)

5. Set each input to a literal value or connect it to an earlier output. Confirm the selection and file path slots before an export. **Use Default Settings** is on by default; for Unreal imports this uses the current Content Browser folder when the destination is omitted. Turn it off to enter a custom Unreal import folder such as `/Game/Characters/Imports`.
6. Choose **Save / Compile** in the graph toolbar, or **Save Pipeline** in the left rail. Confirm that the pipeline appears under **Saved Pipelines**. The draft becomes a saved definition at this point.
7. Select the saved pipeline and choose **Test** or **Run Test**. The test action sends its generated pytest file to a terminal. Read the terminal's pass or failure result. **Test Log** or **View Test Log** currently records the dispatched command and test file path; it is not, by itself, proof that pytest passed.
8. Choose **Run** or **Run in DCC** when the needed host bridges are connected. Read the completion or failure status, then inspect the result in the destination app: the FBX on disk, imported Blender object, Unreal asset, baked keys, or other requested output. Record the actual output path or asset name for a demo.

**New Graph** clears the composer; **Undo Graph** reverses a graph change. Click the graph before pressing **F**: with a selection, it frames those nodes or links; with nothing selected, it frames the full graph. Editing an attribute updates the current graph node and step; choose **Save Pipeline** again to persist edits to a saved pipeline. **Export .py** and **Append to File** are available for saved pipelines. The saved list's **More** menu contains actions that do not fit in the main row.

### How to tell what happened

| You can see | What it proves |
| --- | --- |
| A prompt response or plan | Tech Connector understood or proposed work. |
| Nodes in the graph | A draft was built for inspection. |
| Entry under Saved Pipelines | The pipeline definition was saved. |
| Passing pytest in the terminal | The generated test passed in that environment. |
| Successful host status **and** inspected destination asset | The requested live operation completed and its output exists. |

For a cross package demo, keep the output of each stage: Maya export path, Blender imported object or saved file, and Unreal asset path. A graph validation or model summary is useful preparation, but the destination app is the final check.

## Find existing code and review edits

In **Search / Symbols**, search the project for file text, symbols, callers, or implementations. Use it to verify that an export, bake, or import function already exists and to open its source before using it in a Pipeline. The selected DCC filter in Pipelines narrows node candidates by host; it does not change the project folders being indexed.

![Tech Connector Search / Symbols tab showing project search results for export_fbx in the Maya animation export folder, plus the Symbols, Callers, and Implementation controls](assets/ui/02-search-symbols.png)

In this capture, **Find project** found the `export_fbx` definition and an import of that function in another file. Double-click a result to open its source. The lower **Symbols**, **Callers**, and **Implementation** controls are separate lookups; entering a name alone does not run them.

In **Editor**, open a file from the Project tree or a node's **Open File** button. **Find** and **Go** navigate the file. **Analyze**, **Ask About File**, and the edit actions help inspect and revise code. Review the proposed change and its file path before applying it; **Save File** writes the editor buffer. If the result seems unrelated, check the open file and **Prioritize open files** setting before asking again.

For project cleanup, ask Chat to find identical or similar functions and replace
verified usages with a canonical owner. Exact normalized implementations are
reported separately from near matches: argument and local-variable renames do
not hide an otherwise identical implementation, while similar functions remain
advisory until their validation, side effects, exceptions, and return contracts
are proven equivalent. See [function consolidation and descriptive docstrings](CODE_INTELLIGENCE_GUIDE.md).

Use **Studio > Add Missing Docstrings** to document the current Python file or
the selected functions. Generated documentation includes a behavioral summary,
a clear entry for every argument, signature types and defaults when available,
and an explicit return contract. Specific existing prose is preserved; vague
placeholders such as `:param path: path` and `:return: result` are improved.

![Tech Connector Editor tab with the actual Maya bridge_export.py source open, showing the file tabs, structure panel, code editor, and analysis controls](assets/ui/03-editor-source.png)

## Connect DCC applications

Open the target application and its Tech Connector bridge before a live run. Direct application entries are under **Apps > DCC** for Maya, Blender, MotionBuilder, and Substance Painter, and **Apps > Engine** for Unreal and Unity. Check **Apps > Capability Status...** for connection availability. For Unreal, select the `.uproject`, start or reconnect its bridge, and confirm the project and Content Browser destination before importing. A pipeline that spans applications requires every host used by its nodes to be reachable.

When a bridge is unavailable, the run status names the missing host. Open or reconnect it and run again. For technical setup and host specific operations, see [Direct DCC bridge](DIRECT_DCC_BRIDGE.md), [DCC smart operations](DCC_SMART_OPERATIONS.md), [Unreal smart operations](UNREAL_SMART_OPERATIONS.md), and [Model providers](MODEL_PROVIDERS.md).

### Use MCP tools

Open **File > Settings > Source & Runtime > MCP Servers** to review Tech Connector's built-in agent tools or import an existing Claude, Cursor, VS Code, Codex, or compatible MCP setup. The manager distinguishes built-in and imported servers, validates definitions without exposing credentials, and provides a recovery action for the built-in DCC servers.

After changing the configuration, restart the active routed chat. Test with a read-only prompt such as `Check Maya through MCP and report the current scene.` A server marked **Configured** has a valid definition, but the DCC must still be open with a verified bridge session. See the [MCP and agent tools guide](MCP_USER_GUIDE.md) for host coverage, example prompts, safety controls, imports, and troubleshooting.

### Bring in another DCC or art program

Start by adding the app's script folders to the project index and linking its
official API reference. That makes its code searchable without claiming a live
connection. To run commands, the host then needs an in-app adapter, a
Tech Connector bridge, registered operations, and host-side validation. The
[add a host guide](ui/ADD_A_HOST.md) gives the progressive steps and exact
source locations. For studio-specific behavior inside existing modules, see
[modules and languages](ui/MODULES_AND_LANGUAGES.md).

## Before a public demo

- Set the primary project and check the required extra folders in **Directories**.
- Confirm the function list is ready and inspect the exact source function used by each node.
- Save the graph and select the saved pipeline.
- Run its test and read the terminal result.
- Connect every required DCC and run the pipeline on a disposable or backed up asset.
- Open the resulting file or asset in the destination app and keep its path ready to show.

If you are documenting a new screen, capture the current build at a readable scale, hide account and project secrets, add concise alt text, and update the steps whenever button labels change. Regenerate these screenshots with `scripts/capture_ui_guide.py` after UI changes. The capture script renders the actual application widgets with sample labels; a public demo run should also be documented with separate live output evidence.

## DCC, engine and conversion workflows

The [DCC workflow guide](ui/DCC_WORKFLOWS.md), [complete engine editor library](ui/ENGINE_EDITORS.md), [animation/pose guide](ui/ENGINE_ANIMATION.md) and [conversion guide](ui/CONVERSION.md) extend this walkthrough. New images are real offscreen captures of current widgets using sample assets. They demonstrate controls rather than live DCC execution or native animation playback.
