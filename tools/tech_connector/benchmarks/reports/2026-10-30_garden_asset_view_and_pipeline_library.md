# Garden viewport, asset structure, and pipeline library check

## Changes

- Garden's Outliner, Details, and Content Browser no longer force their full content minimum size onto the viewport. Default dock widths are 210/300 px and browser height 25% (capped at 250 px). **Focus Viewport** (`Ctrl+Shift+F`) temporarily hides editor docks and restores their exact previous visibility and layout.
- Structured assets get a read-only **Structure** page. Control Rig opens there by default, showing authored controls and the linked skeleton's reference joints, with control bindings marked on the reference viewport. Other assets with entities, components, bones, or transforms get the same inspector. No live rig evaluation is implied.
- Asset Editor actions use an overflow toolbar and its welcome text wraps. In Garden, the Asset Editor shares the Details dock area; its content can scroll within a bounded dock. Its first-open width is 520 px at 1400 px window width, preserving the level viewport. The Properties pane starts collapsed in the narrow Garden dock and has a visible toggle; the Structure tree and reference viewport both fit.
- The Pipelines list searches every indexed root plus the shipped tools library. Selected code, test, export, append, and delete actions now map `name.workflow.json` to `name.py`; selected pipelines use the root that owns their manifest.

## Evidence

- Offscreen Garden at 1400×900: viewport **105×592 before** the dock sizing fix, **878×600 after**, and **1400×831** in Focus Viewport. Toggle restored previously hidden Details while restoring Outliner and Content Browser.
- Real `CR_StarterGame_Mannequin.controlrig.tcasset` inspected from an isolated copy: **107 linked bones, 8 controls**, 115 structure rows; Structure was the first asset page.
- Opening a Control Rig in Garden previously placed the viewport offscreen (`x=-772` in a 1400 px window). The isolated Control Rig check now keeps the window at 1400 px and the viewport visible at **658×600**. The asset Structure page fits at 466 px wide with a 206 px tree and 220 px skeleton view; its Properties toggle restores the editable property list.
- Pipeline source audit: **10** `demo_20261028` and **3** `real_20261030` manifests, each with a matching parseable Python file and valid JSON.
- `python -m unittest tech_connector.benchmarks.tests.test_garden_viewport_and_asset_structure tech_connector.benchmarks.tests.test_pipeline_library_discovery -v`: **4 passed**, including an offscreen Control Rig viewport render and Garden dock check.
- `git diff --check` on modified tracked files: no whitespace errors.

## Scope of verification

Qt checks used the offscreen platform with a stub level viewport. The running Tech Connector process must restart to load these code changes. The asset Structure page is an authored data and reference pose inspector, not a playable Control Rig viewport. Pipeline discovery and code loading passed; this check did not execute DCC or Unreal pipelines.
