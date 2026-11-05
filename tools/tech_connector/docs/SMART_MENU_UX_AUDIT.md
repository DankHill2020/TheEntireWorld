# Pipeline Smart menu UX audit (2026-10-31)

The graph's empty-space context menu offers indexed tool functions and the 12 registered core utility nodes. Tool functions come from the shared discovered-symbol inventory; provider and category names are derived from each symbol, so the menu is not limited to a fixed package list.

## Changes

- Search now includes every addable indexed function, including explicitly registered functions without a local source path. It still excludes private and uncallable symbols through the shared `is_addable_tool_symbol` rule.
- The first 30 ranked matches are visible in a scrolling list, with a clear prompt to refine broader searches. Search indexes the full inventory before applying the display limit.
- Single click selects a function and shows its description. Double click or Enter adds it. Visible buttons offer Add, Add Configured, and Add with Context; their tooltips explain the difference.
- The search field receives focus when the submenu opens. Utility entries show their registered descriptions in tooltips.
- Functions with the same name and source file but different classes remain separate search entries.

## Verification and remaining acceptance

The headless Smart menu index tests cover more than 30 functions across multiple packages, explicitly registered pathless functions, and same-named methods in distinct classes. The pipeline prompt route tests also pass. The menu layout, focus behavior, keyboard activation, and visual contrast still need an interactive acceptance pass when graphical testing is resumed. This audit does not establish that every discovered function is safe or useful as a pipeline node; registered metadata and execution validation remain separate gates.
