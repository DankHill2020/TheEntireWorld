# From a user request to evidence of an outcome

## Scope and current status

This document describes local source changes. Offline regression testing has resumed. Live host qualification and model benchmarks remain paused. The design goal is a controller that can preserve intent, find available tools, supervise a model proposal, inspect the resulting state and recover safely. Reliability relative to any other system remains unmeasured.

## Findings from the original audit

The existing stack already had retrieval, host registries, MCP discovery, structured model generation, graph validation, approval, recovery hooks, project context monitoring, undo journals and reporting. Different entry points applied different subsets of these facilities. Increasing model size could leave a correct proposal exposed to the same downstream failure.

| Boundary | Failure mechanism found in the audit | Change in the shared code |
| --- | --- | --- |
| Request to context | Shortened stage descriptions dropped named targets and trailing constraints. A previous request could leave stale bindings. | Preserve the source request alongside stage focus. Keep advisory memory, explicit bindings and inspected evidence separate. Scope planning reuse to the request. |
| Inventory to planner | An unfinished refresh could mix two revisions and look fresh. | Stage pages separately, publish a completed inventory and distinguish omissions. Use the latest complete view as a discovery hint. |
| Planner to decoder | Answer review and execution planning used incompatible response shapes. Interrupted output could look complete. | Give answer review and repair their own contracts. Check terminal events where available, parse one structured response and validate it before expansion. |
| Producer to consumer | Different MCP envelope spellings were offered, accepted and resolved. A fallback lookup could choose an ambiguous field. | Share result path rules. Resolve references against successful receipts. Preserve missing versus false values and reject conflicting implicit paths. |
| Plan to execution | A newly ready earlier edit could run after a later save. Handlers could declare schemas that never ran. | Use stable dependency order. Validate resolved arguments and handler outputs. Bind authorization to registered mutability. |
| Execution to reporting | Pending, contradictory or empty receipts could look successful. A listener failure could obscure a completed write. | Keep transport, terminal action status and independent checks separate. Isolate observer errors and preserve receipts when evidence evaluation fails. |
| Edit to recovery | An unrelated selection could replace a newly created asset. An exception during validation could bypass rollback. | Bind an implicit target to its producer, checkpoint existing contents, preserve unresolved changes and inspect restoration. |

The pre-change inventory included 1,179 registered entries across 13 host keys. Of 940 mutations, 60 declared an inspection, 29 declared a creation identity, and seven declared idempotence. These counts overlap. Other routes provide native checks or separate readbacks. These are historical metadata counts. They measure neither execution success nor current coverage.

## Who makes each decision

1. The user defines the goal and authority. The original request, explicit corrections and current project scope take precedence over advisory conversation memory. Retrieved scene descriptions, project text, task tickets and prior model replies are evidence. They cannot authorize a write.
2. The controller resolves scope and collects relevant capabilities. Host registration describes the adapter. Live state supplies the session, project, object identities and available APIs. A missing dedicated tool leaves room for another supported mechanism. A script or native transaction still needs its own binding, validation and approval.
3. The model proposes objectives, calls, dependencies and candidate checks. The controller owns stable action identity, reference paths, available operations, argument validation, ordering and acceptance. A longer workflow may use multiple generation windows. A partial reply cannot authorize its own execution.
4. The executor checks scope, resolves values and invokes handlers. The graph preserves source order among ready steps. A true ordering constraint still needs an edge. Equivalent side effects hidden inside scripts cannot always be inferred.
5. The controller compares declared expectations against observed values. A model verdict, an approved plan, a host acknowledgement and a passing property comparison are different kinds of evidence. The report links the checks to the operations and reviewed clauses they cover.
6. Recovery uses the current state, the failed step and its dependencies. A failed action pauses further writes in the graph. Independent reads can gather evidence. A changed target, action scope or approval requires review. An uncertain write requires reconciliation before retry.

## Implementation map

| Responsibility | Main source under tech_connector |
| --- | --- |
| Original request, stage focus and operation memory | app/main_window_chat_runtime.py, services/prompt/prompt_task_splitter_service.py, services/operation_memory_service.py |
| Context inventory and retrieval | services/continuous_project_context_service.py, services/tool_retrieval_service.py |
| Proposal, review and staged continuation | services/prompt/prompt_execution_context_service.py, services/prompt/planning_budget.py, services/prompt/planning_window_service.py, services/dcc_compact_planning_service.py |
| Provider boundary | services/local_decoder_service.py, services/llm_router_service.py |
| Operation and data contracts | game_engine/integration/dcc_operation_service.py, services/result_contracts.py, services/execution_contracts.py |
| Graph and dispatch | services/task_graph.py, services/prompt/prompt_dispatch_service.py, services/action_execution_engine.py |
| Evidence and user-facing results | services/observation_report.py, services/execution_progress.py, services/chat_report_service.py |
| Recovery | services/execution_journal.py, services/project_edit/apply.py, game_engine/integration/native_editor_operation_service.py, game_engine/integration/native_editor_undo_service.py |
| Diagnostics | services/diagnostic_service.py, services/execution_diagnostics.py, api.py |

## Working with the API

Use `tech_connector.api.describe_operation_contract(host, operation)` for an offline lookup. The result includes the callable, required names, defaults, declared schemas, result paths, invocation details and available object or row inspections. Missing schema fields remain unknown. Inspect live capabilities separately before relying on a session or plug-in.

For graph execution, supply one stable `submission_id` to `execute_action_graph` for the original submission and any transport retry. Generate a fresh ID for a deliberate new run. The controller records a claim before dispatch and checkpoints writes in the local chat history directory under `execution_receipts.sqlite3`. The journal stores hashes, execution IDs, positions, times and states. Completed step details can expire after 30 days. A compact archived submission record continues to block reuse of the same ID while the journal exists. Expired entries removed by older versions cannot be restored. Interrupted and uncertain entries require review. Direct integrations that omit a stable ID cannot deduplicate across new requests. A local receipt cannot guarantee exactly-once delivery inside a remote host.

The headless API exposes the same contract and diagnostic methods. For an executed `build_development` request, `ok` requires a completed graph and passing recorded checks. A finished graph without that evidence returns `executed_unverified` and `requires_inspection`. Do not resubmit the write to obtain evidence. The separate project-planning path can still return `project_planned` before execution.

Read both `status` and `outcome`. Use `task_progress`, `action_trace`, `observations`, `discrepancies` and `continuation` to decide what remains.

| Outcome | Meaning |
| --- | --- |
| executed | The executor finished without independent outcome checks. |
| checks_passed | The recorded comparisons passed for the covered properties. A broader behavior can still need a playtest. |
| unverified | One or more required checks are absent, unbound or unavailable. Preserve completed work and obtain evidence. |
| reconciliation_required | A change may have taken effect. Inspect the same target and session before attempting another write. |
| Other statuses | Consult validation, approval, cancellation, preflight and individual action failures. |

Garden asset validation checks persistence and structural errors. A valid asset can still have incorrect gameplay behavior. Undo records are retained when restoration is uncertain. Restoring an asset does not undo an arbitrary external side effect.

## Shared completion and retry policy

Read `report.acceptance` for the controller decision. A transport status of `completed` means that dispatch finished. A requested dry run can produce `preview_ok=true` with `verified=false`. Only recorded checks with no unresolved writes, missing requirements or contradictory evidence can produce `verified=true`. A development stage also needs its own approved checks. A valid preview or a saved project plan does not prove execution.

For `execute_prompt_chain`, pass the same `policy["submission_id"]` for a transport retry. The controller derives a separate stable identity per position. The chain reports attempted, successful and verified counts separately. A step requiring inspection stops the chain even when ordinary error handling permits continuation. Retain the original ID before dispatch if the response might be lost. Duplicate protection is local and does not supply missing state from another machine.

Reviewed plans retain the clause manifest separately from the action citations. Missing clauses, changed text and stale references block dispatch. A matching downstream observation can attest its source write even when a clause cites only that write. The comparator must cover the registered fields, values and normalization. A tighter absolute tolerance on the same predicate is sufficient. This supports explicit requirements and cannot detect a semantic omission that occurred before the initial manifest was built.

## Request evidence and protected state

`services/request_postconditions.py` runs inside the shared action engine. It uses the original prompt from execution policy, then the goal or prompt on the graph, with reviewed clauses as a fallback only when the original text is unavailable. Callers that submit generated graphs should keep the original request separately in `policy["original_prompt"]` and reuse it during reconciliation. A saved development stage uses the requirements assigned to that stage. Planner instructions and serialized project context stay outside that goal.

The compiler extracts explicit literal assignments and preservation constraints before matching them to declared inspection fields. It rejects conflicting values, missing bindings and ambiguous targets. A named property reader can inspect a protected sibling field. Multiple edits to one readable property map can share a preservation scope. “Everything else” covers only the returned property map. It cannot cover unrelated assets or unexposed host state. For reviewed API readbacks, `preserve_paths` is an optional list of result paths such as `["result.unexpected_count"]` on the trusted readback contract. The same independent query must work before and after the write.

Before dispatch the engine captures protected state through read-only operations. For journaled submissions it stores digests, binds the request and checks to the submission, and compares fresh readbacks after execution and on reconciliation. Missing or changed evidence requires inspection. Reconciliation never replays the mutation or silently adopts a new baseline.

Interpret `outcome.request_evidence` separately from action acceptance.

- `operation_checks_only` means no independent user constraint has been confirmed.
- `constraints_observed` covers the compiled constraints only. It does not certify every natural-language clause.
- `discrepancy` means the final comparison failed and further writes require reconciliation.

This mechanism cannot infer arbitrary behavior, opaque script effects, or an application's full state from prose. Runtime behavior needs independent domain-specific tests. Hosts without a suitable reader cannot prove preservation. The offline regressions use a temporary Garden project and host doubles. They do not measure live application or model performance.

## Offline operation coverage

Call `tech_connector.api.operation_coverage()` for the indexed hosts, or pass host keys for a focused inventory. The new snapshot is in `.tech_connector/qualification/operation_postcondition_coverage_v3.json`. The 13 registries expose 1,193 entries. The existing static Python keyword check covers 1,113 handlers. The transport audit checks the parameter names consumed by 38 generated script branches, 22 application commands, 12 bridge methods and four reflected C++ methods. Four Unreal entries explicitly require a user handoff. They cannot be dispatched automatically. These are source checks only. They do not establish live availability, method behavior, correct host versions or a matching runtime type for every parameter.

Of 938 entries marked as mutations, 193 have declared readers and one requires a separately approved temporary sampler. The remaining 744 need additional evidence and include four manual handoffs. The count includes Houdini render submission and USD export, which both have side effects. Reader counts measure declarations only. Individual plans still need concrete targets and independent checks. Arbitrary scripts, deleted objects, external side effects and live simulation changes may require a dedicated observer, a trusted artifact comparison or manual inspection. A completed dispatch is insufficient.

The Maya rig route now requires a unique existing `root_joint` and uses the mapped scene hierarchy. The former character and file arguments did not identify the joint used by the implementation. Use an explicit root path. The facial scan respects `include_selection=False`.

## Preparing a recoverable submission

Use `api.prepare_recoverable_submission(graph, project_root=root)` before approval. This offline check returns `ready`, `readers`, `submission_id`, `policy` and any errors. Only successful preparation returns an executable graph. On a bare ordered list of registered writes, preparation inserts independent reads while preserving write arguments and order. For graphs with existing dependencies or checks, supply all required inspections directly. A missing reader blocks strict preparation. Never fall back to unguarded execution on failure.

Persist the returned graph, policy and submission ID together before dispatch. Protect that record as project data. The local journal omits raw arguments. After normal approval, send the returned graph and policy to `execute_action_graph`. The policy includes the stable ID. Recover using the same graph, ID and trusted readback contracts. Review each step's `unconfirmed_readers` when a comparison fails. A recovered postcondition does not establish authorship, authorize replay, restore deleted objects or prove a rollback.

Garden cook inspections resolve a key from the source asset, family, platform and quality. They compare the current source, dependency closure and product bytes to the local database and check the variant metadata. They cannot attest visual quality, runtime compatibility, or historical dependency versions absent from the cache. Saved membership checks require a readable parent. The motion, sequence, physics, FX and reference-array checks inspect specific identifiers and relevant relationships. If a layer or other member can be referenced by display name, prefer the stable ID so a rename cannot break later recovery.

Unreal array inspection resolves both endpoints. The asset presence reader supports exact project paths under `/Game` and refuses results during registry discovery. It establishes absence from the current editor registry only. Maya connection inspection requires two existing plugs. Houdini connection inspection binds both ports and absolute node paths. Host doubles exercise their contracts offline. Live host qualification remains separate.

## Interruption handling

For the headless API, persist the original graph and a caller-generated submission ID before dispatch. Include the reviewed host session snapshot, host port and process or session ID. Garden instead requires the matching project directory. Pass `policy={"require_recoverable_writes": True}` to `execute_action_graph` to reject writes lacking a restart-safe read before execution. This stricter preflight is opt-in. It requires a read whose arguments are known without the lost reply. It does not automatically qualify every declared reader.

When no registered inspector exists, a trusted caller can provide `policy["readback_contracts"]` keyed by write action ID. Each entry needs `reader` (a downstream query ID), exact `write_args`, exact `read_args`, a `target_fields` mapping from writer parameter names to matching reader parameter names, and literal `expected_outcomes` matching the query. Use a registered context-safe read-only operation. Choose the expected properties independently of the model. A contract cannot override a registered reader. For writes affecting several targets, supply a list of contracts with distinct query IDs. All must pass. Parameter paths such as `args.0` or `kwargs.mesh` bind string identities in nested API and indexed tool calls. Bind every affected target. A status flag, presence check or measurement without a comparison cannot serve as the approved result. The controller checks identity and agreement with the approved contract. The caller remains responsible for whether those properties adequately express the requested behavior.

For Garden asset factories with an explicit reviewed destination, strict mode checks that the file is absent before dispatch. Supported reflection-based factories can recover a lost creation receipt by reopening the reviewed asset type, folder and name and evaluating the original comparisons. Ambiguous destinations remain unresolved. The absence check cannot exclude a concurrent external creator. For Maya, Blender, Houdini and 3ds Max selection, replacement checks require an exact set. Additive checks establish membership of requested targets only.

After an interruption call `api.reconcile_submission(graph, submission_id=original_id, readback_contracts=original_contracts)` with the same API instance configuration. The journal stores fingerprints, step states and opaque Garden asset IDs from acknowledged writes. It omits the original graph and raw replies. Reconciliation validates the original scope and session and constructs isolated queries without retry hooks or dependent writes. It returns per-step findings and never authorizes replay. Even `postconditions_observed` describes the inspected state only. It cannot establish who produced that state or whether a remote job is still running. Preserve unresolved submissions for inspection. Do not issue a new ID to bypass a duplicate block.

## Developer diagnostics

Use `tech_connector.api.capture_execution()` as a context manager around the normal request in the calling context. The yielded trace includes elapsed times, captured stages, routing details, action IDs, retry counts and available inference counters. The optional `include_payloads=True` mode keeps private prompts, generation outputs, graph arguments and raw receipts in memory. Restrict access and release the trace after analysis. Do not send it to a provider or persist it without review. Worker threads need the calling context propagated to capture their own events.

Use `tech_connector.api.replay_execution(trace, execution_id=identifier, responses=replacements)` with an opted-in trace. Each optional replacement is a full raw receipt envelope keyed by action ID. Replay reconstructs the recorded dependencies and compares predicates offline. It never invokes a model, resolves live sessions, dispatches a handler or grants approval. A result always carries `live_verified=False`. Missing receipts, changed identities, blocked dependencies and mismatches are visible. Replay cannot reconstruct an unrecorded host state, reproduce inference or qualify a runtime.

## Offline regression evidence

The latest expanded offline run passed 1,114 tests in 97.91 seconds with one warning. The result contract generator's consistency check passed separately. An isolated SQLite test exercised pending dispatch and duplicate refusal for each of the 940 mutation entries without invoking its handler. Fresh Garden project inspection used an actual temporary asset database. Unreal transport interruption, mismatched session, changed predicates and changed target checks used simulated receipts. This does not establish live recovery for all operations.

The previous expanded run passed 1,098 offline tests in 78.95 seconds with one warning. This includes the original 824. The headless preview test mocks entitlement instead of relying on a retired shared-secret login. Two project tests now use the production receipt constructor with simulated data. A separate test requires a matching value without host and operation identity to remain blocked. No model, live host or login qualification is implied.

The previous combined run passed 824 tests in 27 files in 72.88 seconds and passed again in 71.71 seconds. Both runs reported one pytest deprecation warning from the installed AnyIO plugin, which imports the CallSpec2 alias scheduled for removal in pytest 10. The isolated checks and intermediate reruns are excluded from this count. These tests cover shared planning, dispatch, execution contracts, evidence and recovery. They do not measure model comprehension, live host state changes or the entire repository.

- Explicit operation lists retain the requested count. A host-specific limit still applies when supplied. The regression now checks both a permitted list above 64 and rejection under an explicit 64-operation limit.
- Planning reuse tests exercise the request-local cache under the planning budget, including isolation across providers and requests. They no longer clear a removed process-global cache.
- Diagnostic reads can return historical errors without failing the read. Conflicting transaction statuses still block completion. Read-only previews avoid a redundant model review while provider permission checks remain in effect.
- A length stop is accepted only for a completely parsed and validated closed record of required primitive fields. Open, optional and workflow responses remain ineligible for this exception.
- Negative controls cover stale downstream receipts, duplicate dispatch, conflicting host sessions and incomplete workflows.

To repeat the expanded offline run from the tools directory in PowerShell, use the following command.

```powershell
$files = @(
    'tech_connector/tests/test_action_execution_diagnosis_randomized.py'
    'tech_connector/tests/test_dependency_choices.py'
    'tech_connector/tests/test_explicit_planning_windows.py'
    'tech_connector/tests/test_unreal_prompt_surface.py'
    'tech_connector/tests/test_row_inspection_bindings.py'
    'tech_connector/tests/test_planning_windows.py'
    'tech_connector/tests/test_operation_links.py'
    'tech_connector/tests/test_native_editor_operation_surface.py'
    'tech_connector/tests/test_local_decoder_service.py'
    'tech_connector/tests/test_execution_contract_reliability.py'
    'tech_connector/tests/test_dcc_execution_repair.py'
    'tech_connector/tests/test_shared_agent_reliability_control.py'
    'tech_connector/tests/test_supervisor_evidence_boundaries.py'
    'tech_connector/tests/test_context_prompt_reliability.py'
    'tech_connector/tests/test_context_precedence_service.py'
    'tech_connector/tests/test_dcc_compact_planning.py'
    'tech_connector/tests/test_dcc_literal_planning.py'
    'tech_connector/tests/test_dcc_provider_parity.py'
    'tech_connector/tests/test_dcc_shared_planning.py'
    'tech_connector/tests/test_local_planning_capacity.py'
    'tech_connector/tests/test_native_planning_inspection.py'
    'tech_connector/tests/test_planning_deadline_improvements.py'
    'tech_connector/tests/test_planning_reuse.py'
    'tech_connector/tests/test_shared_planning_references.py'
    'tech_connector/tests/test_reused_planning_context.py'
    'tech_connector/tests/test_prompt_code_reliability_regressions.py'
    'tech_connector/tests/test_request_engine_planning_model.py'
    'tech_connector/tests/test_development_project.py'
    'tech_connector/tests/test_dcc_composed_development.py'
    'tech_connector/tests/test_shared_plan_comprehension.py'
    'tech_connector/tests/test_shared_plan_comprehension_recovery.py'
    'tech_connector/tests/test_shared_review_policy.py'
    'tech_connector/tests/test_recovery_reference_history.py'
    'tech_connector/tests/test_review_defects.py'
    'tech_connector/tests/test_execution_acceptance.py'
    'tech_connector/examples/tests/test_headless_api.py::HeadlessAPITests::test_module_prompt_chain_helpers_do_not_require_ui'
    'tech_connector/tests/test_dcc_schema_parity.py'
    'tech_connector/tests/test_dcc_capability_manifest.py'
    'tech_connector/tests/test_submission_recovery.py'
    'tech_connector/tests/test_dcc_offline_api_qualification.py'
)
& ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -qx --tb=short @files
```

### What independent asset inspection establishes

Garden creation readers compare the authored name, asset type and supplied property values. Property updates compare the target ID and supplied entries. These comparisons do not establish that a destination folder was correct, that omitted entries were removed or that the asset behaves correctly at runtime. The restart path only substitutes a recorded Garden ID into the registered asset reflection reader for the same producing step. It checks the observed ID and original predicates again. A crash before the ID was committed still needs inspection. Strict preflight continues to reject plans dependent on a future reply.

Unreal reflected property inspection compares the requested asset path, property name and scalar value. The reader preserves Unreal export text and adds a typed observation for supported values. Unsupported exports supply no typed proof. This checks the loaded object only. Reload the package independently to establish persistence.

## Federated capability inventory

Use `tech_connector.api.capability_inventory(project_root=..., limit=0)` for an explicit offline audit. This enumerates the selected sources, including stale records, and is unsuitable for the interactive request path. Use `layers="vendor"`, `host="unreal"`, `query="unreal.Actor.get_actor_location"` and `exact=True` for a specific lookup. Page with `offset` and the returned `next_offset` against unchanged inputs. The headless API defaults to its own project. Keep the model on focused discovery through the normal resolver. It preserves explicitly named references alongside typed candidates and flags the need for installed schemas.

The inventory distinguishes action handlers, typed operations, native editor methods, bundled wrappers, project declarations, versioned registry entries, cached reflection, supplied MCP listings and vendor documentation. Counts overlap. Same-method and same-callable links help locate counterpart records. They do not imply identical schemas, permissions or outcomes. Host filters use source ownership. General project declarations and registry snapshots without a reliable owner remain separate. Project freshness compares recorded size and modification time only. Reinspect source before use. Index membership does not authorize importing a file or dispatching a symbol.

Inspect `registered_candidates` on native, wrapper and current indexed records for potential typed operations and readers. These links require explicit contract validation. External references and MCP listings never inherit verification authority from a name match. A row marked `requires_explicit_evidence` needs a reviewed observer before relying on it for recovery.

Pass `mcp_listings={server_name: client.list_tools(server_name)}` after authorized discovery. The census itself never starts servers. Missing inventory, ambiguous names and partial pages are reported separately. An empty reflection cache or absent MCP listing does not establish that a host lacks tools. Repeat live discovery for the target session before dispatch. Use `operation_coverage()` for typed write verification and recovery coverage.

The supplemental public member shards can be rebuilt with `python -m tech_connector.scripts.build_api_members CACHE_DIRECTORY --download`. They retain identifiers, versions, reference families and links. Source URLs are in `docs/api_members_manifest.json`. The original reference index and Unreal cache remain intact. These are partial snapshots. Some records are anchors, overloads, C++ methods, classes, signals or attributes. A name alone never proves an executable operation. Installed extensions, project-defined APIs, argument schemas, active objects and safe state checks need independent evidence.

## Remaining work and acceptance gates

The following are future acceptance criteria. Passing the offline group alone does not establish these broader guarantees.

1. **Contract coverage.** For each supported package, identify the target identity, effect, inspectable properties, safe reader and retry policy of each mutation. Keep unsupported checks explicit. Require matching producer and consumer schemas across direct, UI, API and headless paths. Include dynamically discovered MCP tools and scripts.
2. **Planning integrity.** Preserve every request clause across long prompts, corrections and replans. A clause needs an action and observable result or an explicit unresolved reason. Verify identity, value type, session and dependency order across every rewrite. Register resource effects where implicit ordering still depends on source order.
3. **Execution and recovery.** Require zero duplicate writes after interrupted delivery, no writes to changed targets, no dropped original data after failed validation and no success claims without corresponding evidence. Reconcile host state after a restart. Expand recovery to host-specific transactions where independent rollback remains unavailable.
4. **Integration evidence.** The mocked compound Unreal dispatch regression passed in isolation. Compare equivalent workflows across entry points with negative controls. Resume the last blocked blind request alone. Stop on missing evidence or a failure. Keep expected answers outside model input.
5. **Performance.** Compare the same inputs, schemas, model settings and host load only after the correctness gates hold. Separate model load, retrieval, prefill, generation, execution, verification and recovery. Report verified completion and resource use alongside latency. Avoid discarding requirements to meet a speed target.
