# Project editing

Use `tech_connector.services.project_edit_workflow_service.run_multi_file_project_edit_workflow` for an edit request. Use `tech_connector.services.project_edit_agent_service.preview_project_edit_agent_response` to review an existing proposal without writing it.

## Where to make changes

| Responsibility | Owner |
| --- | --- |
| Shared data types and structured response formats | `models.py`, `schemas.py` |
| File selection, context, requirements, ownership and task boundaries | `planning/` |
| Model requests for files and individual declarations, response parsing and assembly | `generation/` |
| Path and symbol resolution, patches, formatting, imports and normalization | `source/` |
| Source checks, dependency checks, host contracts and side effects | `validation/` |
| Behavioral tests, fixtures, disposable workspaces and failure analysis | `proof/` |
| Selecting a repair target, proposing changes and rejecting regressions | `repair/` |
| Stage coordination, model calls, review, checkpoints and retries | `workflow/` |
| Preparing a diff and presenting the verification result | `preview.py` |
| Applying reviewed changes and validating the saved paths | `apply.py` |
| Assembling the final result and checking whether the edit is ready | `readiness.py` |

`workflow/entry.py` loads `workflow/runner.py` on the first workflow call. The runner uses the existing `project_edit_workflow_runner_*` phase classes in the parent directory. Keep imports of the public entry points lightweight so opening an editor does not load every repair strategy.

`../project_edit_truth_service.py` independently checks file revisions, exact declarations and test receipts. A preview stays unsaved. Applied changes must match the files on disk. Path resolution is shared only within a single verification.

## Compatibility and tests

- Use the owning module for new internal imports. The old numbered modules only re-export names for existing integrations. Keep new logic out of them.
- The public service modules expose frequently used types and entry points directly. Their wider historical APIs live in `_agent_exports.py` and `_workflow_exports.py`. Add an export there only when a public caller needs it.
- In a test, replace a dependency where the code looks it up. Check the resulting behavior as well as the call.
- Run `python -m pytest tech_connector/benchmarks/tests/test_project_edit_responsibilities.py tech_connector/benchmarks/tests/test_project_edit_truth.py` from the tools directory for the compatibility, loading and evidence checks. Also run the affected workflow and benchmark suites when changing behavior.
