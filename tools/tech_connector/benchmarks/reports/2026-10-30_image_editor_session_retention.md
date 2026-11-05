# Ophanim layer-list retention — 2026-10-30

## Cause

Ctrl+S was bound to flattened image export. Export marked the layered document clean. Opening the exported PNG therefore had only one raster layer. Also, a new blank document created its Background layer without populating the layer list.

## Changes

- Ctrl+S saves the editable `.tcimg` project; Ctrl+Shift+S saves it under a new name. File menu labels distinguish layered save from flattened image export.
- Exporting a PNG/JPEG/BMP/TIFF no longer clears the unsaved layered-document state.
- The embedded Ophanim workspace and the standalone editor recover their last layered document from an app-data session snapshot when reopened. The snapshot is debounced and written atomically; it does not overwrite the user's project. A damaged snapshot falls back to a fresh canvas.
- A fresh canvas now displays its Background layer in the Layers list.

## Checks

- New reopen/retention tests: 4/4 passed offscreen, covering text-layer list recovery, dirty state after flat export, Ctrl+S writing a layered project, and malformed session fallback.
- Existing smart-layer tests: 4/4 passed. Existing image-editor tests: 13/13 passed.
- Both changed source files compile in memory; `git diff --check` passed.

Existing flattened exports cannot reconstruct layers that were never saved as a `.tcimg` project. The current app process must reload the updated code before session recovery applies.
