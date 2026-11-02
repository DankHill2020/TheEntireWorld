# Keyboard shortcuts

[UI library](README.md) · [Desktop guide](../UI_USER_GUIDE.md) · [Tools and menus](TOOLING_REFERENCE.md)

Shortcuts depend on the focused workspace. Click the editor, graph, asset browser, or viewport first. Where the same key appears in multiple sections, the focused tool determines its action. The list below is based on current shortcut bindings in the application; it is not a list of Maya, Blender, or Unreal's own shortcuts.

## Chat and main window

| Shortcut | Action |
| --- | --- |
| Enter in the prompt | Send the request. |
| Shift+Enter in the prompt | Insert a new line. |
| F6 / Shift+F6 | Move between the application's major panes. |
| Ctrl+Shift+I | Open Ophanim, the image and texture suite. |

## Code Editor

![Current Tech Connector Editor showing the file tabs, source, structure panel, and editor actions](../assets/ui/03-editor-source.png)

| Shortcut | Action |
| --- | --- |
| Ctrl+S | Save current file. |
| Ctrl+F | Find in current file. |
| Ctrl+D | Duplicate current line. |
| Ctrl+T | Trim trailing spaces. |
| Ctrl+Alt+L | Reformat current editor file. |
| Alt+Enter | Fix current editor quality issues. |
| Ctrl+B | Find uses in the current file. |
| Ctrl+N | Find uses across the project. |
| Ctrl+Z | Undo the current editor change. |

Editor actions work on the file open in Tech Connector. Check the selected file tab before saving or applying an edit.

## Pipeline graph and code view

![Current Pipelines tab with a selected Maya export node and the graph controls](../assets/ui/04-pipeline-builder.png)

| Shortcut | Action |
| --- | --- |
| F in the graph | Frame selected nodes or, with nothing selected, the whole graph. |
| Ctrl+A in the graph | Select all graph items. |
| Ctrl+Z in the graph | Undo a graph change. |
| Delete / Backspace in the graph | Remove selected graph items. |
| Ctrl+Z in the generated Python view | Undo a code view edit. |
| Ctrl+Enter in the engine console | Execute the console input. |

Saving the graph requires **Save / Compile** or **Save Pipeline**. A keyboard undo is local to the focused graph or editor.

## Assets browser

| Shortcut | Action |
| --- | --- |
| Ctrl+I | Import an asset. |
| Ctrl+L | Focus asset search. |
| F5 | Refresh the asset list. |
| F2 | Rename the selected asset. |
| Delete | Delete the selected asset. |
| Ctrl+Shift+V | Validate the selected asset. |

See the [Assets browser guide](ASSETS.md) for the current panel and its toolbar.

## The Garden transform tools

Click the scene viewport before using these keys. The transform manipulator appears on the selected object; select an object in the viewport or Outliner first.

| Shortcut | Action |
| --- | --- |
| Q | Selection tool. |
| W | Move manipulator. |
| E | Rotate manipulator. |
| S | Scale manipulator. R remains an alias. |
| K | Set translation, rotation, and scale keys for the selected local rig control or supported connected DCC object at the current frame. |
| F | Frame the selection. |

K reports a status message when nothing keyable is selected or the connected DCC cannot set the key. It works independently of **Auto Key On Change**.

## The Garden engine and play tools

| Shortcut | Action |
| --- | --- |
| Ctrl+Shift+P | Open the command palette. |
| Ctrl+P | Quick open. |
| Ctrl+S | Save all. |
| Ctrl+Z / Ctrl+Y | Undo / redo on Windows. |
| Q / W / E / R | Select / move / rotate / scale tool. |
| F | Focus selected actor. |
| Ctrl+D | Duplicate selected actor. |
| F2 | Rename selected actor. |
| Delete | Delete selected actor. |
| H / Shift+H / Ctrl+H | Hide selected / isolate selected / show all. |
| Alt+P / Alt+S | Play / simulate. |
| F8 / Pause / F10 | Stop / pause / step. |
| Ctrl+Shift+1–9 / Alt+1–9 | Save / recall camera bookmark. |

## Animation timeline

| Shortcut | Action |
| --- | --- |
| Space | Play or pause. |
| Left / Right | Step one frame. |
| Home / End | Go to the start / end. |
| Ctrl+D | Duplicate frame. |
| Insert / Delete | Add / remove frame. |

## Garden scene viewport

Click the scene viewport before using these keys.

| Shortcut | Action |
| --- | --- |
| 1 / 2 / 3 | Show the Maya / Unreal / Blender source view when connected. |
| 4 / 5 / 6 | Show the local wire / solid / shaded material view. |
| 9 | Toggle source context wire display. |
| F / A | Focus selection / frame the scene. |

**6** switches to Tech Connector's local material preview. The timeline
continues sampling linked scene transforms. This view approximates source
materials and may not reproduce every host shader or texture network. Mixed
static materials use the per-object software preview to preserve their colors
and base textures; large scenes may render more slowly in that path.
The default editor review light is neutral studio lighting, with bloom off,
so plain materials remain readable. A lighting profile you saved earlier is
still used until you change it in the viewport lighting menu.
**Lock DCC Views** in the Garden toolbar drives a reusable Tech Connector
camera in connected hosts; it is separate from the local shading mode.

## Ophanim image editor

| Shortcut | Action |
| --- | --- |
| Ctrl+O / Ctrl+S / Ctrl+Shift+S | Open / save / save as. |
| Ctrl+Z / Ctrl+Y | Undo / redo on Windows. |
| Ctrl+0 | Fit image. |
| Ctrl++ or Ctrl+= / Ctrl+- | Zoom in / out. |
| B / E / I / G / M / L | Brush / eraser / eyedropper / fill / marquee / lasso. |
| [ / ] | Decrease / increase brush size. |
| X | Swap colors. |
| F | Flip the canvas horizontally. |
| Ctrl+I / Ctrl+D / Ctrl+Shift+I | Invert active layer colors / deselect / invert selection. |

The single letter tool keys work when the image canvas has focus. Use the menu or toolbar if a shortcut is intercepted by a text field.

## Engine asset navigation additions

- **Ctrl+Space**: toggle Content Browser in the engine workspace.
- **Ctrl+B**: reveal the current asset while focus is inside its dedicated editor.

Skeleton pose updates use **Hierarchy > Update Pose from Asset…**; there is no dedicated hotkey assigned. Preview and Stage do not replace Save. See [animation guide](ENGINE_ANIMATION.md).
