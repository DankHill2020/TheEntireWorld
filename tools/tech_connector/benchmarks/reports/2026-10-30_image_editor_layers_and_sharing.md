# Image editor: layer controls and sharing — 2026-10-30

## User-visible changes

- The Layers tab now lets the user show/hide, lock/unlock, rename, reorder, and duplicate layers, plus set opacity and Normal/Multiply/Screen/Overlay/Add/Difference blending. Selection and active controls stay synchronized. Changes participate in undo/redo.
- Layer masks are saved and restored in `.tcimg` projects. Mask erasing now conceals pixels via alpha; cropping also crops the mask. Undo/redo restores canvas dimensions and active layer order.
- Compositing preserves transparent pixels in exported PNGs. A checkerboard appears behind transparent canvas areas. JPEG/BMP export uses a white matte for pixels those formats cannot keep transparent.
- The Levels and Hue/Saturation/Vibrance controls now modify the active layer's pixels and can be undone. They preserve the alpha channel. The still-unimplemented Layer Styles button is disabled instead of reporting a successful edit.
- The new **Send to** menu copies the flattened image to the clipboard for messaging apps, attaches a PNG to an existing Jira issue, or uploads a PNG to the configured Discord webhook. Jira and Discord are user-triggered and use a background thread so the editor stays responsive. Missing account configuration gives an actionable message. No real account was contacted during verification.

## Checks

`python -B tech_connector/benchmarks/tests/test_image_editor_upgrade.py` passed eight offscreen/fake-network tests: layer controls and undo, mask serialization, transparent output, JPEG matte, real color adjustment pixels/alpha, clipboard/menu, Jira multipart attachment request, and Discord multipart image upload request. The changed source files compile in memory, and `git diff --check` reported no whitespace errors. The tests use fake HTTP responses; a live Jira or Discord transfer still depends on the user's connected account and destination permissions.

## Further image editing pass

- Rectangular, elliptical, and lasso tools now create visible selection overlays without drawing on the image. Invert and deselect update the actual selection. Brush strokes, fill, and pixel deletion respect its boundary.
- Copy selected pixels to a new editable layer, copy them to the system clipboard, and paste clipboard images as new layers. New image/project loads clear stale selections. The picker samples the composite. The arrow tool now draws an arrowhead. Magic wand remains disabled until it has a real selection implementation.
- **Add Drop Shadow Layer** creates an editable shadow beneath a transparent source layer with user-set offset, blur, and opacity. It rejects fully opaque layers where the shadow would be invisible.
- The expanded offscreen/fake-network suite passes 13 checks, including selection without pixel mutation, clipped fill and brush, inverted selection, lasso copy/delete/paste/undo, new-image selection reset, and drop shadow alpha pixels. No live Jira or Discord message was sent.
