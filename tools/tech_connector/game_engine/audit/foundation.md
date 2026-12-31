# Garden foundations · First implementation record

[Approved sequence](roadmap.md) · [Run evidence](foundation-evidence.json) · [Editor API examples](../../docs/HEADLESS_API.md) · [Audit baseline](README.md)

**28 December 2026 · Windows workspace.** The first failed FX check is resolved. The current work covers a simulation provider boundary, scene compatibility, selected authoring transactions, a package review tool and editor discoverability. Phase 1 remains open. The original audit and its measurements remain available for comparison.

## Try it in Garden

1. Use **Tools → Search Commands** or **Ctrl+Shift+P**. Search for Play. Check which command starts an animation and which runs the game. If an action is unavailable, read its explanation. Garden rechecks the current selection and mode when the command runs. **Ctrl+P** remains asset search.
2. Open an effect. In the FX properties, **Solver** selects the simulation model and **Execution** selects where to run it. Leave Execution on **Automatic** for the normal native CPU preview. **Initialize GPU compute** checks the local provider. A GPU preference allows fallback if the effect needs features the device cannot execute.
3. Play the preview, then use **Capture runtime trace**. Before the first tick Garden can only predict a solver. Check the solver that completed the frame and any reason for switching. A trace uses a separate simulation so inspection leaves the working scene alone.
4. For a transfer, start a simulation cache capture, advance the required frames, then stop. The starting frame is included. Inspect the proposed transfer manifest before handing it to another application. Session capture does not establish that another host imported it.

## Why the FX check failed

The audit ran on a machine that could dispatch D3D11. The test expected absence of a GPU provider and tried to modify an empty particle collection before emission. That made the test depend on the machine. There was also a product defect. Compilation, device availability, buffer allocation and the location of the newest simulation state could all appear to answer the same question. Some diagnostics stepped the reference world directly.

The [shared planner and runtime](../runtime/tc_simulation_ir_service.py) now keep intent, eligibility and completed work separate. The [debugger](../runtime/tc_fx_debugger_service.py) runs the compiled path. [GPU execution](../runtime/tc_gpu_compute_service.py) checks eligibility before changing the world and accounts for synchronization. The [runtime](../runtime/tc_simulation_runtime_service.py) carries policy and state through checkpoints. A new solver can take over only from a known current state. If Garden cannot establish that state, the failure must remain visible. Repeating emission would change the result.

| Question | Which evidence to use |
| --- | --- |
| What did the artist ask for? | Saved preference and any explicit override or ordered list. |
| Which provider can run this? | The plan, domain checks and availability diagnostics. A provider also needs a callable executor. |
| Which provider ran? | Read `execution_state` and `actual_backend` after the tick. Older readers still have the projected `execution_backend` before the first tick. |
| Did this tick avoid copying results back? | Read `resident_output`, `readback_free` and transfer bytes. A reusable device buffer can still exist after synchronization. |
| What appeared on screen? | Requires a frame capture and a visual reference. This run measured computation only. |

### Customizing the solver

Use the existing backend and executor registration functions with a unique lowercase ID, version 1, supported simulation domains, particle ceiling and an implementation. Use the same registration on each process that runs the effect. A project or tool can pass an ordered preference with Automatic. A single explicit override takes precedence over the saved preference. Unknown or duplicated entries in an explicit order are rejected. The reference path is last. This lets developers test an alternative implementation without rewriting assets or changing other projects.

Use `native.inspect_effect_execution` to compare plans without advancing the asset. Use `debug_effect_system` with the same order for a measured trace. [The API guide](../../docs/HEADLESS_API.md) includes both calls. Providers are trusted in-process code. The interface does not load arbitrary project plug-ins or provide an isolated sandbox.

### Observed results

| Exercise | Result | Limit |
| --- | --- | --- |
| D3D11 particle dispatch at 1/60 s | Two particles, 12 workgroups across stages, 64 bytes read back. Largest Euclidean position difference from the independently stepped reference was 8.96 × 10⁻⁸ or less. | Small correctness sample. No throughput claim. |
| Two device-resident ticks followed by removal of the executor | Zero result bytes read back during those two ticks. Second upload was zero bytes. The third tick used reference CPU with maximum position difference below 1.63 × 10⁻⁷. | Simulated executor loss. A physical driver reset still needs testing. |
| Provider absent or data unsupported | Explicit absence and populated unsupported worlds exercise fallback. Tests also check handoff, checkpoint restoration, isolated sessions and single emission. | Bounded cases in [GPU tests](../../tests/test_fx_gpu_compute.py) and [FX tests](../../tests/test_fx_workflow_service.py). |
| Pinned cloth | In the 5 × 5 fixture the longest edge relative to rest length fell from 2.680 on the first tick of the original solver to 1.007. Across the first six ticks that ratio stayed below 1.011. | [Tests](../../tests/test_native_simulation_backend.py) and observations cover 3 × 3, 5 × 5 and 6 × 6 grids. Garments on a moving character remain a separate check. |

The [constraint solver](../runtime/tc_simulation_native_constraints_service.py) previously accumulated overlapping corrections too aggressively at shared vertices. The update bounds the simultaneous position and multiplier corrections consistently and adjusts the [iteration stopping criterion](../runtime/tc_simulation_native_backend_service.py). Supported cloth now has numerical reference checks. The unsupported case uses a genuinely unsupported strain constraint. The [effect event stream](../runtime/tc_effect_system_service.py) also delivers an impact to each eligible listener in order before advancing the shared cursor.

## Data, authoring and workflow changes

| Boundary | What changed | Remaining proof |
| --- | --- | --- |
| [Scene](../scene/federated_scene_service.py) and [project data](../assets/gameplay_foundation_service.py) | Stable legacy identity on open, compatibility and link checks before saving, preservation of extension data during supported edits. | Units and identity through DCC, player and replay. Backward and forward compatibility across released versions. |
| [Retargeted clip batches](../assets/_editor_animation_import.py) | Group registration, review, undo and recovery share ownership records. Conflicting edits must survive rollback. | Full process termination at every multi-file starter project commit boundary. |
| [Play checks](../assets/_editor_play_validation.py) and autosave | Isolate temporary work by session, report cleanup problems and replace recovery documents through owned temporary files. | Interruptions during a real native play session and editor restart with simultaneous writers. |
| [Command palette](../../ui/game_engine/engine_workspace.py) | Search menu and toolbar commands together, explain unavailable actions, check again on use. Toolbar sizing follows content. | Keyboard, high-DPI and assistive technology sessions with users. |
| [Evidence labels](../integration/capability_maturity_service.py) | Specific evidence wins over group defaults. Thirteen existing operations changed from production to interactive. Start and stop cache capture advanced from contract to interactive. | Independent qualification by operation, platform and workload. A label change does not remove a command. See the exact list in the run evidence. |

## Staged game review policy

Use the local [distribution preflight](../integration/game_distribution_preflight.py) before proposing a release. The initial product baseline is an offline Windows desktop game with D3D11. Linux graphical support requires a separate portability experiment. Other targets remain subject to their own execution and release checks.

1. Prepare a local staging folder inside the project. Run `editor.preflight_game_distribution("Builds/Windows", target="windows")`. Review the file inventory, content digest, findings and suggested notices.
2. Review every source, including embedded dependencies. Package any required notices, then rerun the inventory. Keep the review record **outside** the payload. Otherwise the record changes its own digest.
3. Supply the completed mapping with `policy=review` on the same call. Use exact package-relative paths, one entry per file and one source entry per contributor. The following is a field guide. Substitute actual evidence.

```json
{
  "schema": "tech_connector.game_distribution_policy.v1",
  "target": "windows",
  "content_sha256": "<current package digest>",
  "reviewed_by": "<responsible reviewer>",
  "runtime_distribution_reference": "<reviewed runtime terms>",
  "artifacts": [
    {
      "path": "<relative path>",
      "sha256": "<file digest>",
      "sources": [
        {
          "origin": "third_party",
          "source": "<source reference>",
          "revision": "<version or revision>",
          "license": "<license identifier>",
          "rights_reference": "<review record>",
          "notice": "<relative notice file>",
          "credit": "<attribution>",
          "changes": "<applicable changes>"
        }
      ]
    }
  ]
}
```

Origins are `project`, `generated`, `runtime` and `third_party`. Use `not_required` for a notice only after review establishes that outcome. Recognized attribution requirements still need a packaged notice. Known pose content is checked by its bytes, including supported compressed representations. A changed file or unmatched record requires another review.

The result is `needs_review` or `inventory_complete`. Both leave `release_authorized` false. References supplied by a reviewer are declarations. Runtime terms, embedded third-party content, target rights, signing, certification and deployment remain separate responsibilities. No build was published.

## Verification and next decisions

**494 passed, zero failed, zero skipped, one warning** across 59 selected modules in 157.69 seconds. The [machine-readable record](foundation-evidence.json) contains each case, source hashes, numerical observations and evidence label changes. Qt ran offscreen. Model inference, external requests and launching live hosts were blocked. The original [stopped run](offline-cases.json) and [initial observation](fx-observation.json) remain intact. Tests changed to control provider availability, exercise nonempty data, check actual solver outcomes and use measured layout requirements in place of stale fixed heights.

All 44 changed Python files compiled and parsed with Python 3.9 syntax rules. All 29 changed application modules passed isolated imports on the project interpreter. This leaves embedded DCC interpreter execution untested. The refreshed index matched the scanned source, including 26 retired legacy test locations. Both SQLite checks passed. The secondary registry matched indexed definitions by qualified name in the cumulative 415-file check. No full-depot regression, live host, packaged image or performance qualification is implied.

**Next in dependency order**

1. Finish the 0.2 commercial review with real target-specific evidence. Continue 1.1 with identity, units, event order and extension compatibility through save, cook, player and replay.
2. Finish 1.2 with a real interrupted starter project creation, relaunch and exactly-once recovery. Verify every output and preserve a competing edit.
3. At 1.3, share frame data and compile a real editable material graph. Compare editor, player preview and packaged Windows pixels before replacing an existing viewport. Preserve authored lighting and color decisions across quality levels.
4. Apply the same measurable boundaries to character contacts, target selection and editor accessibility. Keep the [later release gates](roadmap.md) in force.
