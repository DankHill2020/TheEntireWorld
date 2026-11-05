# Illustrated UI documentation expansion — 2026-11-02

Four new linked chapters: DCC_WORKFLOWS, ENGINE_EDITORS, ENGINE_ANIMATION and CONVERSION. Covers the major connected DCCs and engines, pipeline/host validation, every one of the 65 registered TC asset types with declared maturity and editor tabs, animation/rig/IK boundaries, 1D/2D blending, pose updates and loss-aware engine/character conversion. Explicitly distinguishes UI controls from API-only workflows and partial/runtime-unverified support.

Updated UI library index, desktop walkthrough, Assets, workspaces, keyboard shortcuts and API reference. Registered all four chapters in DocumentationBrowser and export_web_ui_guide. The website search index includes each new page. The local export contains 2,152 API and guide references.

Five new genuine Qt screenshots: Skeleton Hierarchy, reference/retarget pose dialog, 2D Blend Space, symbolic controller debugger and populated Assets. Captured offscreen from current widget classes with example assets and production styles, with only sample path labels sanitized. Images were visually inspected. They are not AI mockups or evidence of live host transfers. Controller stick figure is explicitly described as symbolic. Reproducible capture utility added at scripts/capture_engine_ui_guide.py and rerun successfully into a workspace artifact folder. capture_manifest.json records image digests.

Fixed in-app screenshot overflow: images now fit the reading pane proportionally and resize without rewriting source files. Measured animation guide horizontal scrolling reduced from 666px to 0px at an 822px pane. Two new behavioral checks cover resizing and new-chapter navigation.

Verification: 549/549 benchmark tests passed in 45.270s. New guide tests 2/2 passed. Seven exported pages: 361 internal file/anchor/image targets checked, zero errors; no registry types missing from editor inventory; all new pages present in website search. Parent-site navigation links are recorded as outside the standalone guide and were not live-validated. Focused git whitespace check passed. Existing temporary-database UI timer and expected model failure-path logs remain in the broader suite.

Website bundle built locally at C:/Users/Aaron/Documents/ChatGPT/TechConnect/ui_docs_20261102/website-guide/. It was not uploaded to the public site. Evidence, capture/recapture logs, link_verification.json and full.log are retained in the parent folder. New tests remain in benchmarks/tests/. No desktop focus was taken.

Final polish: guide links use readable cyan on the dark pane; the Help-library screenshot was refreshed. Three focused guide checks now pass, including a registry-completeness guard, after the earlier 549-test full run. Website export rebuilt after final image updates; all 361 internal guide targets rechecked successfully. Running desktop sessions need a restart to load updated browser code/navigation.
