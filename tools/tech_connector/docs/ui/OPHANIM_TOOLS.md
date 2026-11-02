# Ophanim image editor tools

[Ophanim overview](OPHANIM.md) · [Assets](ASSETS.md) · [Shortcuts](HOTKEYS.md) · [DCC workflows](DCC_WORKFLOWS.md)

## Document commands

- **New canvas** creates a document with explicit width, height, resolution, color mode, bit depth, and background.
- **Open** loads a supported image or layered project into a document tab.
- **Save** preserves the current editable project; **Save As** creates a new editable copy.
- **Export** writes a delivery format and exposes relevant format, alpha, profile, resize, quality, and overwrite options.
- **Close** prompts for unsaved changes before removing the document tab.

Save and Export are intentionally separate. Save preserves authoring state such as layers and masks. Export produces the file another application or person will consume.

## Canvas and direct tools

- Zoom and pan without changing image pixels.
- Create, move, transform, crop, and clear selections.
- Move or transform the active layer with direct handles or exact property values.
- Paint, erase, sample color, add text, draw shapes, and place guides where supported by the active document mode.
- Reset or fit the view when the canvas is outside the visible workspace.

Ophanim has five high-level Python API operations:
`api.ophanim.capture_viewport(...)`, `api.ophanim.open_image(...)`, and
`api.ophanim.capture_and_open(...)`, plus `api.ophanim.actions()` and
`api.ophanim.invoke(action, ...)`. The latter two expose a controlled set of
32 actions on an **already open** editor tab. Invocation requires the desktop
UI thread; it never opens a new window. Sharing to Jira or Discord and applying
a fix back to a DCC are outside this general action list.

```python
available = api.ophanim.actions().unwrap()["value"]
result = api.ophanim.invoke("add_new_layer")  # from the desktop UI thread
```

Opening an editor or capturing a viewport requires a desktop session and the
relevant source application. Editor actions are not usable in headless CI.

## Documents and layers

- Open and save images and layered projects.
- Add, duplicate, delete, lock, and mask layers.
- Add and edit text layers.
- Link an image layer, refresh its source, and align smart layers.
- Copy or paste a selection into a new layer; crop to a selection.
- Undo and redo editor actions.

## Color and effects

- Adjust brightness and contrast, curves and levels, hue and vibrance,
  exposure and gamma, and color balance.
- Apply gradient maps and drop shadows.
- Apply cel shading, sketch, sepia, pixel art, and posterize effects.
- Invert a layer's colors or flip a normal map's green channel.

## Texture and review workflows

- Import a PBR texture set and export a channel-packed ORM texture.
- Inspect PBR channels and perspective guides.
- Capture a connected DCC viewport into a new document tab.
- Send an image to a configured Jira issue or Discord destination from the
  desktop editor; this is an external action and needs user approval.

For signatures of the five public Python operations, search the
[Python API reference](API_REFERENCE.md). Image-editing tools require the
Ophanim desktop widget and may show dialogs. They are not available from a
headless process merely because they appear here.
