# Kingdom editor and asset navigation — 2026-11-01

## Changes
- Ctrl+Space toggles Content Browser through the View/Window menus while preserving the viewport-first default.
- Explicitly requested Content Browser remains usable at 620px window height; below 480px it collapses responsively. Viewport focus restores prior dock visibility.
- Ctrl+B in the dedicated asset editor reveals the open asset in Content Browser.
- Reveal clears obstructing search, type, collection, favorites and folder filters, selects the UUID in both views, and refreshes missing/stale inventory in a background worker with bounded retries.
- Moved assets with stale inventory refresh before selection; invalid/deleted IDs preserve filters and do not open an empty drawer.
- Thumbnail filtering follows asset identity rather than sorted details-row position.

## Verification
- Focused real-Qt behavioral checks: 14/14 passed in 3.808s.
- Full benchmark unittest discovery: 497/497 passed in 43.998s, exit 0.
- Deliberately delayed inventory collection verifies reveal returns in under 100ms while the scan takes at least 150ms; this is a responsiveness guard, not a large-project performance benchmark.
- Existing focus/layout checks now explicitly open the browser before asserting restoration, matching the viewport-first product default. Compact collapse is checked at 460px. Restoration/viewport size assertions retained.
- Focused tracked-file git diff whitespace check passed.

## Limits and retained evidence
Qt ran offscreen without taking desktop focus. Viewport geometry tests use an injected QWidget; this pass does not validate GPU rendering or live DCC transfers. The full suite emitted temporary SQLite database errors from lingering UI timers and expected failure-path model diagnostics despite all assertions passing. These are retained in editor_full_tests.log and remain a cleanup concern; no claim of a warning-free suite.

Raw logs: C:/Users/Aaron/Documents/ChatGPT/TechConnect/editor_features_20261101/editor_focused_tests.log and editor_full_tests.log.
Tests are under benchmarks/tests; existing repository changes were preserved.
