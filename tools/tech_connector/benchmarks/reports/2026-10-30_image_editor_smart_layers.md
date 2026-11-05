# Image editor smart layers and text alignment — 2026-10-30

## Implemented

- `+ Text` creates a separate editable text layer. Text, font family, pixel size, and color are saved as editable metadata alongside a rendered image cache in `.tcimg` projects. The canvas text operation now creates the same kind of layer instead of painting letters into the active raster layer.
- `Link image` keeps the source path, scale, and a cached rendered image. `Refresh link` reads changed source pixels; `Edit link` can relink to another source and change scale. A project still displays its saved cache when the source path is unavailable.
- Editable text and linked images can align left/center/right and top/middle/bottom to the canvas, current selection, or bounds of visible image content. The content bounds exclude text layers and respect raster visibility, opacity, and masks. Painting on either smart layer is rejected to preserve editability.

## Evidence

- Existing image editor suite: 13/13 passed offscreen.
- New smart layer suite: 4/4 passed offscreen. It checks text edit/align/save/load/undo, selection and visible-content alignment, linked source refresh and cached project reopen after source deletion, and protection from raster painting.
- Python compilation and `git diff --check` passed for changed source. An offscreen 2637×900 render showed the new layer controls visible. The editor already had a wide minimum size caused by its top toolbars; this pass did not alter that layout.

## Limits

- Linked images use a cached image and explicit refresh, not automatic file watching or full Photoshop Smart Object transforms.
- Visible content alignment uses alpha bounds. It does not identify a semantic subject inside an opaque photograph; selection can target that area manually.
