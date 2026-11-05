# Sequence Editor layout and paint check

The Garden Sequence Editor was forcing a 1400 px workspace to widen to **1530 px** when opened. Even its empty timeline had a 1248 px minimum width, while dense control rows required up to 1512 px.

## Change

- The timeline and wide control rows now scroll inside the Sequence Editor. They no longer impose their content width on Garden.
- Moving the current frame scrolls the timeline so the playhead stays visible.
- Timeline painting visits only visible ticks, tracks, and sections.

## Evidence

- At a 1400×900 offscreen Garden size, opening Sequence Editor now keeps the window at **1400×900** with an **878×481** level viewport. Before: window **1530×900**, viewport **1008×363**.
- A 24,000-frame sequence had a 96,048 px canvas inside a 900 px editor; scrolling to frame 23,000 moved the timeline to that area and rendered it.
- A 100,000-frame, 100-track sequence rendered its visible canvas with **9 frame-position calculations** in an indicative offscreen run (8.4 ms). The regression check requires fewer than 50.
- `python -m unittest tech_connector.benchmarks.tests.test_sequence_editor_layout tech_connector.benchmarks.tests.test_garden_viewport_and_asset_structure -v`: **6 passed**.
- `git diff --check` on `sequence_editor.py`: no whitespace errors.

## Limit

The checks use offscreen Qt with a stub level viewport. The running Tech Connector app must restart to load the Sequence Editor code. DCC and engine playback were not part of this layout check.
