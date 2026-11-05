# UI responsiveness and Chat library pass — 2026-10-30

## Changes

- Moved Chat History, Save/New, Code Snippets, and Open in Editor from the Project sidebar into a scrollable right panel on the Chat tab. The Library button collapses it.
- Removed the full settings write from each System Status details click. The existing window-state save now persists the preference after the UI redraws. Startup no longer writes the same value twice.
- Changed window-state persistence to a trailing 750 ms debounce, so long splitter drags save once after movement stops.
- Prepared Node Graph function-search metadata on its existing background discovery thread; avoided expensive fuzzy matching against implausible names; invalidated the index cache when the catalog list changes.

## Measurements

Measurements are single local runs on this machine; they are directional, not end-to-end latency claims.

- 25,000-symbol synthetic catalog, before: first `export` 380.0 ms; warm `export fbx` 60.9 ms; absent query 365.7 ms; typo query 318.9 ms.
- Installed code after background preparation: first `export` 50.2 ms; warm `export fbx` 29.4 ms; absent query 47.8 ms; typo query 57.5 ms. Ordered results and counts matched the baseline fixtures. Preparation took 254.2 ms in the worker thread.
- Isolated local settings save: 1.54 ms median with empty synthetic credentials; 3.44 ms median and 11.48 ms maximum with two disposable credential values. Status panel redraw alone: 0.44 ms median, 1.16 ms maximum.
- Real MainWindow, Qt offscreen at 1200×800: details toggle 4.4 ms median, 24.66 ms maximum over 20 switches; tab switches 6.05–17.66 ms; synthetic ~60 KB chat render 93.71 ms. The bottom composer stayed in the window with details shown and hidden.

## Verification and limits

- Real MainWindow headless construction and Library placement/toggle passed. A rendered preview is in `tests/chat_library_preview.png`.
- Trailing debounce test passed; large-catalog exact, absent, typo, and catalog-replacement assertions passed; release gate and `git diff --check` passed.
- The existing `test_pipeline_prompt_catalog_route.py` pytest run displayed 12/12 progress but did not exit during teardown; it was interrupted. Do not count it as a completed green run.
- Qt offscreen timing does not reproduce monitor rendering, GPU, or concurrent DCC activity. The reported on-screen details pause remains unmeasured in the live app. Restart Tech Connector to load the changes and use UI diagnostics if a visible pause persists.
