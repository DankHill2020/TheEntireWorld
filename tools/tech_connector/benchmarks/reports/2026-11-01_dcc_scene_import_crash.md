# DCC scene import crash investigation — 2026-11-01

## User symptom

Tech Connector exits with a fatal error after accepting the live Maya/Blender scene import picker. No viewer run was made during this investigation at the user's request.

## Crash evidence

Three fresh Windows `pythonw.exe` dumps were inspected read-only. Two reported heap corruption (`0xc0000374`); the latest reported an access violation (`0xc0000005`) inside `Qt6Widgets.dll` at relative address `0x35b99d`. The exception stacks converge around Qt tree widget handling (the nearest exported names are `QTreeWidgetItemIterator::d_func` and `QTreeWidgetItem::data`), with PySide/Shiboken frames. This points to the import picker or subsequent outliner rebuild, but a minidump without full Qt symbols cannot prove which widget first corrupts memory.

## Change

- The live DCC scene picker now uses checkbox rows in a scroll area instead of storing Python source dictionaries in `QTreeWidgetItem` user data and collecting selected tree items during dialog acceptance.
- Import begins on the next UI event loop turn after the modal picker returns, avoiding an outliner/viewport rebuild while the modal acceptance call is unwinding.
- Multiple live sessions remain selectable; the only available session remains preselected.

## Verification and remaining gate

The initial picker changes passed Python AST and whitespace checks. The Windows crash dumps supported the targeted Qt tree widget change, but no graphical or live Maya/Blender import was run. A user-run import of each scene separately and then together is needed to verify the native crash is resolved. If it persists, record the new dump and compare its faulting module and relative address to these dumps.

## Follow-up after the first mitigation

The user reported another fatal error. A new `pythonw.exe` dump again reports heap corruption (`0xc0000374`) with the same Qt tree-widget relative address (`Qt6Widgets.dll` `0x35b9a7`) in the stack. Since the import dialog no longer contains a tree widget, attention moved to the Scene Outliner rebuilt after import.

The Outliner previously stored full Python scene proxy objects in `QTreeWidgetItem` user data and resized columns by scanning every row after each rebuild. It now stores only an integer token in each Qt item; Python-owned records hold the proxy objects. The rebuild also uses fixed column widths and initially collapses large scene or rig branches. All Outliner consumers now resolve data through the same token lookup. This is a targeted mitigation supported by the repeated dump location, not proof of a fixed native crash. No UI or live import was run under the user's no-viewer-testing preference.

## Refresh crash follow-up

The user also reported a crash when pressing Refresh in the DCC viewer. The newest available Windows Application Error event at 13:23:10 local time reports `pythonw.exe` terminating in `ucrtbase.dll` with `0xc0000409`; the companion dump was written at 13:23:12. This event confirms a native termination but does not isolate the failing UI call.

The full refresh path fetched source snapshots in a worker thread, started a second worker to compile the scene model, and applied that model from the compiler's completion signal before its `QThread` had finished. The same path then displayed a modal success dialog, entering a nested Qt event loop while other viewer timers and callbacks could run. The compiler completion handler now only captures its result; the model is applied after `QThread.finished`. Successful refresh feedback is written to the viewer status line without a modal dialog. Error dialogs remain for failed loads.

The live refresh timer can also fire during a manual full refresh. Fast and synchronous refresh entry points now decline work while the full fetch or model compile is active, preventing a partial live snapshot from racing the full model swap.

Headless verification: the worker handoff test confirms no model apply occurs in the compiler completion handler and that apply follows thread completion. The DCC scene proxy tests also pass (13 tests total). Python AST parsing and targeted `git diff --check` pass. No viewer window or live Maya/Blender scene was opened, so the native crash fix and graphical behavior remain unverified.
