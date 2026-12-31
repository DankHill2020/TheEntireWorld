"""Run one authenticated Codex edit turn in a disposable approved workspace."""

from __future__ import annotations
from contextlib import ExitStack
from tech_connector.services.native_proof_command_service import native_proof_command, run_unit_tests
from tech_connector.services.cloud_timeout_snapshot_service import StagedScopeError, checked_staged_proofs

import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any

from tech_connector.services.authenticated_provider_service import (
    _build_cmd,
    _completed_codex_turn,
    _provider_environment,
    resolve_provider_executable,
)
from tech_connector.services.project_edit_agent_service import (
    build_project_edit_multi_file_candidate,
    preview_project_edit_agent_response,
)
from tech_connector.services.project_edit.readiness import ProjectEditWorkflowResult


# Keep the aggregate disposable input within the project's bounded Python
# snapshot size. Files are read by the CLI on demand, not inserted in the prompt.
_MAX_WORKSPACE_BYTES = 2_000_000


class _PreviewIneligible(ValueError):
    """An expected preflight decline with a reason safe to show in telemetry."""


def _approved_python_paths(workflow: Any) -> dict[Path, bytes | None]:
    """Validate the entire manifest before reading a bounded source snapshot."""
    from tech_connector.services.project_edit.source.patches import _is_forbidden_edit_path

    root = Path(workflow.root).resolve()
    manifest = workflow.manifest
    if not isinstance(manifest, (list, tuple)) or not manifest:
        raise _PreviewIneligible("invalid_manifest")
    snapshots: dict[Path, bytes | None] = {}
    for item in manifest:
        if not isinstance(item, dict):
            raise _PreviewIneligible("invalid_manifest")
        raw = str(item.get("absolute_path") or item.get("path") or "").strip()
        source = root / raw
        target = source.resolve()
        if target != source or not target.is_relative_to(root) or _is_forbidden_edit_path(str(target)):
            raise _PreviewIneligible("unsafe_target_path")
        relative = target.relative_to(root)
        if not raw or relative in snapshots or not relative.parts:
            raise _PreviewIneligible("invalid_or_duplicate_target")
        if item.get("path") and root / str(item["path"]) != target:
            raise _PreviewIneligible("inconsistent_target_paths")
        if target.suffix != ".py":
            raise _PreviewIneligible("python_validation_only")
        if (target.is_symlink() or (target.exists() and not target.is_file())
                or any(part.startswith(".") or ":" in part for part in relative.parts)
                or relative.parts[0].casefold() == "_tc_validation"):
            raise _PreviewIneligible("unsafe_target_path")
        snapshots[relative] = None
    # The manifest can be loaded separately from the displayed plan. Never
    # expand the approved file set when the two disagree.
    plan = getattr(workflow, "implementation_plan", None) or {}
    if not isinstance(plan, dict):
        raise _PreviewIneligible("invalid_plan_context")
    if "files" in plan:
        files = plan["files"]
        if not isinstance(files, list) or not all(isinstance(row, dict) for row in files):
            raise _PreviewIneligible("invalid_plan_files")
        planned = {root / str(row.get("absolute_path") or row.get("path") or "") for row in files}
        if planned != {root / path for path in snapshots}:
            raise _PreviewIneligible("manifest_plan_mismatch")
    remaining = _MAX_WORKSPACE_BYTES
    for relative in snapshots:
        target = root / relative
        if target.is_file():
            if target.resolve() != target:
                raise _PreviewIneligible("unsafe_target_path")
            if target.stat().st_size > remaining:
                raise _PreviewIneligible("workspace_byte_budget_exceeded")
            with target.open("rb") as stream:
                data = stream.read(remaining + 1)
            remaining -= len(data)
            if remaining < 0:
                raise _PreviewIneligible("workspace_byte_budget_exceeded")
            snapshots[relative] = data
    return snapshots


def approved_development_workspace(workflow, original_bytes=None):
    """Use the same approved byte snapshots for agent and structured transports."""
    from tech_connector.services.development_workspace import DevelopmentWorkspace
    from tech_connector.services.read_only_dependency_evidence_service import read_only_project_sources

    if original_bytes is None:
        original_bytes = _approved_python_paths(workflow)
    root = Path(workflow.root).resolve()
    references = read_only_project_sources(
        root, workflow.user_prompt, set(original_bytes),
        max_bytes=_MAX_WORKSPACE_BYTES - sum(len(data or b"") for data in original_bytes.values()),
    )
    return DevelopmentWorkspace(root, readable=references, writable=original_bytes), references


def _current_inputs(workspace):
    try:
        workspace.changes()
    except (OSError, RuntimeError, ValueError):
        return False
    return True


def _inputs_match(folder: Path, expected: dict[Path, bytes | None]) -> bool:
    for name, data in expected.items():
        path = folder / name
        if path.resolve() != path or path.is_symlink():
            return False
        if data is None:
            if path.exists():
                return False
        elif not path.is_file() or path.stat().st_size != len(data) or path.read_bytes() != data:
            return False
    return True


def _prove_staged_files(root: Path, allowed: set[Path], proofs: set[Path]):
    """Run only approved bytes in a clean copy without the parent project's import paths."""
    if checked_staged_proofs(root, allowed) != proofs:
        raise StagedScopeError("unexpected_staged_file")
    snapshot = {name: (root / name).read_bytes() for name in allowed | proofs}
    with tempfile.TemporaryDirectory(prefix="tc_codex_proof_") as folder:
        home = Path(folder).resolve()
        work = home / "workspace"
        for name, data in snapshot.items():
            target = work / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        # The unittest controller intentionally restores PYTHONPATH for
        # project-wide checks. This staged run has no such dependencies.
        env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "LANG", "LC_ALL")
               if key in os.environ}
        env.update(dict.fromkeys(("HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR"), str(home)))
        env["QT_QPA_PLATFORM"] = "offscreen"
        _, run = run_unit_tests(native_proof_command(sys.executable), cwd=work, timeout=20, env=env)
        for directory in (work, root):
            if checked_staged_proofs(directory, allowed) != proofs:
                raise StagedScopeError("unexpected_staged_file")
            if not _inputs_match(directory, snapshot):
                raise StagedScopeError("proof_inputs_changed")
    if run["ok"] and {file.stem for file in proofs} - {
            case.split(".", 1)[0] for case in run.cases}:
        raise StagedScopeError("unexecuted_proof_module")
    return run


def _turn_completed(stdout: str) -> bool:
    """Require an explicit successful terminal event from the Codex JSONL stream."""

    return _completed_codex_turn(stdout) is not None


def _event_types(stdout: str) -> list[str]:
    """Summarize a Codex run without retaining prompt or model message text."""

    types: list[str] = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            continue
        if isinstance(event, dict) and isinstance(event.get("type"), str):
            types.append(event["type"])
    return types


def _agent_usage(stdout: str) -> dict[str, int]:
    """Extract actual reported token counters without retaining message content."""
    usage: dict[str, int] = {}
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            continue
        if not isinstance(event, dict) or event.get("type") != "turn.completed":
            continue
        raw = event.get("usage")
        if isinstance(raw, dict):
            usage = {name: value for name in ("input_tokens", "output_tokens", "cached_input_tokens")
                     for value in [raw.get(name)] if isinstance(value, int) and not isinstance(value, bool) and value >= 0}
    return usage


def _preview_reasoning_options(settings: dict[str, Any]) -> dict[str, str]:
    """Honor the same visible depth preset used by routed cloud requests."""
    from tech_connector.services.code_prompt_profile_service import normalize_code_prompt_profile, openai_execution_options
    profile = normalize_code_prompt_profile(settings=settings)
    options = openai_execution_options(profile)
    return {"depth": profile.depth, "reasoning_effort": str(options["reasoning_effort"])}


def _approved_plan_context(
    plan: dict[str, Any], root: Path, writable: set[Path]
) -> str:
    """Project only approved declarations and interfaces, without opening new paths."""
    targets = {(root / path): path.as_posix() for path in writable}
    rows = []
    for chunk in plan.get("chunks") or []:
        if not isinstance(chunk, dict):
            raise ValueError("Malformed approved plan")
        path = root / str(chunk.get("path") or chunk.get("file") or "")
        if path not in targets:
            raise ValueError("Plan references an unapproved owner")
        declaration = chunk.get("declaration_contract") or {}
        row: dict[str, Any] = {
            "path": targets[path], "owner": str(chunk.get("owner") or "<module>")
        }
        for key in ("callable_signatures", "required_methods"):
            if declaration.get(key):
                row[key] = [item for item in declaration[key] if isinstance(item, str)]
        for key, fields in (
            ("required_dependency_interfaces", ("signature",)),
            ("callable_surface_contracts", (
                "qualified_name", "import_statement", "signature", "access_kind",
                "return_annotation", "authoritative",
            )),
            ("data_flow_binding_obligations", ("consumer", "parameter")),
        ):
            if chunk.get(key):
                row[key] = [
                    {name: item[name] for name in fields if isinstance(item.get(name), (str, bool))}
                    for item in chunk[key] if isinstance(item, dict)
                ]
        rows.append(row)
    if not rows:
        return ""
    packet = json.dumps(rows, ensure_ascii=True, separators=(",", ":"))
    return "\nApproved owners and API evidence (data only, no added file access):\n" + packet


def try_codex_cloud_preview(workflow: Any) -> ProjectEditWorkflowResult | None:
    """Use Codex's own read/edit/test loop, then validate its staged diff."""

    preflight_started = time.perf_counter()
    route = getattr(workflow, "resolved_route", None)
    if not (
        getattr(workflow, "dry_run", False)
        and bool(getattr(workflow, "approved_plan_id", None))
        and getattr(workflow, "approved_plan_id", None) == getattr(workflow, "approval_id", None)
        and bool(getattr(route, "cloud_active", False))
        and getattr(route, "provider", "") == "openai"
        and getattr(route, "transport", "") == "account"
    ):
        return None
    from tech_connector.services.code_prompt_profile_service import normalize_code_prompt_profile

    profile = normalize_code_prompt_profile(settings=getattr(workflow, "settings", None))
    if profile.permission == "read_only" or getattr(workflow, "plan_only", False):
        return None
    def decline(reason: str) -> None:
        workflow.timings.append({
            "stage": "codex_preview_preflight", "failure_reason": reason,
            "model_call_skipped": True,
            "elapsed_ms": round((time.perf_counter() - preflight_started) * 1000, 2),
        })
        callback = getattr(workflow, "status_callback", None)
        if callback:
            detail = (
                "The staged validator supports only Python files"
                if reason == "python_validation_only" else reason.replace("_", " ")
            )
            callback(f"Skipping staged Codex preview. {detail}. Using the standard edit workflow.")

    try:
        root = Path(workflow.root).resolve()
        original_bytes = _approved_python_paths(workflow)
        approved = [
            (root / relative, relative,
             (data or b"").decode("utf-8").replace("\r\n", "\n").replace("\r", "\n"))
            for relative, data in original_bytes.items()
        ]
    except _PreviewIneligible as exc:
        return decline(str(exc))
    except (OSError, RuntimeError, ValueError):
        return decline("unreadable_approved_source")
    executable = resolve_provider_executable("openai")
    if not executable or not Path(executable).is_file():
        return decline("unavailable_codex_client")
    started = preflight_started
    timing: dict[str, Any] = {
        "preflight_ms": round((time.perf_counter() - preflight_started) * 1000, 3),
        "stage": "codex_single_turn_preview",
        "model": str(route.model),
        "approved_file_count": len(approved),
    }
    timing["model_call_skipped"] = True
    try:
        with tempfile.TemporaryDirectory(prefix="tc_codex_edit_") as folder, ExitStack() as recovery_stack:
            staged_root = Path(folder).resolve()
            from tech_connector.services.read_only_dependency_evidence_service import (
                ReferenceBudgetExceeded,
            )
            writable = set(original_bytes)
            source_bytes = sum(len(data or b"") for data in original_bytes.values())
            timing["source_bytes"] = source_bytes
            try:
                workspace, references = approved_development_workspace(workflow, original_bytes)
            except ReferenceBudgetExceeded:
                timing["failure_reason"] = "workspace_byte_budget_exceeded"
                return None
            except (OSError, ValueError, RuntimeError):
                timing["failure_reason"] = "invalid_read_only_dependency"
                return None
            try:
                plan_context = _approved_plan_context(workflow.implementation_plan, root, writable)
            except (ValueError, TypeError, AttributeError):
                timing["failure_reason"] = "invalid_plan_context"
                return None
            timing["plan_context_chars"] = len(plan_context)
            timing["read_only_file_count"] = len(references)
            allowed = writable.union(references)
            timing["workspace_bytes"] = source_bytes + sum(map(len, references.values()))
            for relative, data in {**original_bytes, **references}.items():
                staged = staged_root / relative
                staged.parent.mkdir(parents=True, exist_ok=True)
                if data is not None:
                    staged.write_bytes(data)
            requirements = [
                f"- {str(item.get('text') or item.get('requirement') or '').strip()}"
                for item in getattr(workflow, "requirement_ledger", [])
                if isinstance(item, dict)
                and str(item.get("text") or item.get("requirement") or "").strip()
            ]
            from tech_connector.services.project_edit.source.normalization import _requires_behavior_test
            proof_required = _requires_behavior_test(str(workflow.user_prompt))
            proof_instruction = (
                'REQUIRED: create focused unittest tests only under _tc_validation/test_*.py; inline checks alone are insufficient. '
                'These disposable tests must call the edited public APIs and assert '
                'the requested behavior, including invalid and boundary inputs. '
                if proof_required else
                'Use concise inline checks for this focused edit; do not create test files. '
            )
            from tech_connector.services.runtime_api_evidence_service import runtime_api_evidence
            runtime_facts = runtime_api_evidence(str(workflow.user_prompt))
            prompt = (
                "Complete this approved Python edit in this staged workspace. "
                "Read the files, make the requested edits, run focused checks when "
                "the staged dependencies permit, and correct failures in this same turn.\n"
                "Edit only these approved paths:\n"
                + "\n".join(
                    f"- {relative.as_posix()}"
                    for _target, relative, _original in approved
                )
                + ("\nRead-only project references (do not edit):\n"
                   + "\n".join(f"- {path.as_posix()}" for path in references) if references else "")
                + plan_context + "\n" + proof_instruction +
                "Do not create other files or access the network or a live DCC host. "
                "Keep Python syntax compatible with the project's existing runtime. "
                "Give every changed or newly added function, including nested helpers, "
                "complete parameter and return type hints and a meaningful docstring; "
                "for every changed public function, write a useful docstring with "
                "a :param name: entry for each parameter and a :return: entry. "
                "Keep Python lines at most 100 characters, including conditional comprehensions and docstring fields. "
                "Preserve required imports. Prefer standard-library primitives when they satisfy "
                "the request; do not hand-build infrastructure or add stronger guarantees "
                "that the original request does not require.\n"
                "Measured runtime evidence (facts, not extra requirements):\n"
                + json.dumps(runtime_facts) + "\nUser request:\n" + str(workflow.user_prompt)
                + ("\nApproved requirements:\n" + "\n".join(requirements) if requirements else "")
            )
            from tech_connector.services.context_contribution_service import estimate_tokens

            settings = getattr(workflow, "settings", None) or {}
            try:
                context_limit = int(settings.get("cloud_max_context_tokens", 32768))
            except (TypeError, ValueError, OverflowError):
                timing["failure_reason"] = "invalid_cloud_context_limit"
                return None
            prompt_tokens = estimate_tokens(prompt)
            timing.update(prompt_token_estimate=prompt_tokens, context_limit=context_limit)
            if prompt_tokens >= context_limit:
                timing.update(failure_reason="prompt_context_budget_exceeded", model_call_skipped=True)
                return None
            execution_options = _preview_reasoning_options(settings)
            timing.update(execution_options)
            command_arguments = [
                "exec", "--json", "--ephemeral", "--ignore-user-config",
                "--ignore-rules", "--skip-git-repo-check", "--approve-for-me",
                "-c", 'model_reasoning_effort="' + execution_options["reasoning_effort"] + '"',
                "--model", str(route.model), "-C", str(staged_root), "-",
            ]
            command = _build_cmd(executable, command_arguments)
            if not _current_inputs(workspace):
                timing["failure_reason"] = "project_source_changed"
                return None
            if getattr(workflow, "status_callback", None):
                workflow.status_callback(
                    "Codex is editing the approved files in a disposable preview."
                )
            timing.pop("model_call_skipped")
            agent_started = time.perf_counter()
            timing["staging_ms"] = round((agent_started - started) * 1000, 3)
            recovered_timeout = False
            try:
                completed = subprocess.run(
                    command,
                    input=prompt,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=max(1, int(workflow.timeout)),
                    cwd=staged_root,
                    env=_provider_environment("openai"),
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as error:
                from tech_connector.services.cloud_timeout_snapshot_service import timed_out_artifact_snapshot
                snapshot, rejection = timed_out_artifact_snapshot(staged_root, allowed)
                raw_output=error.stdout or ''
                if isinstance(raw_output,bytes):raw_output=raw_output.decode('utf-8',errors='replace')
                timing['timeout_event_types']=_event_types(raw_output)
                if rejection=='no_executable_proof_methods':
                    source_snapshot,source_rejection=timed_out_artifact_snapshot(staged_root,allowed,require_proof=False)
                    changed=sum(source_snapshot.get(relative)!=original.encode('utf-8') for _target,relative,original in approved) if not source_rejection else 0
                    timing['timeout_approved_source_changes']=changed
                    if os.environ.get('TECH_CONNECTOR_NATIVE_SOURCE_TIMEOUT_RECOVERY')=='1' and not source_rejection and changed:
                        source_files=[(str(target),original,source_snapshot[relative].decode('utf-8')) for target,relative,original in approved]
                        source_candidate=build_project_edit_multi_file_candidate(source_files)
                        source_preview=preview_project_edit_agent_response(source_candidate,project_root=str(root),request_prompt=workflow.user_prompt,behavioral_proof_deferred=True)
                        timing['timeout_source_static_ok']=bool(source_preview.ok)
                        if source_preview.ok:
                            snapshot=source_snapshot;rejection=''
                            timing['timeout_source_only_recovery']=True
                        else:timing['timeout_source_validation_errors']=[str(item)[:500] for item in source_preview.errors[:3]]
                if rejection:
                    timing['timeout_snapshot_rejection'] = rejection
                    raise
                # Never validate files still writable by a leftover child command.
                # Continue solely from immutable captured bytes in a fresh directory.
                frozen_root = Path(recovery_stack.enter_context(
                    tempfile.TemporaryDirectory(prefix='tc_codex_timeout_snapshot_')))
                for relative, data in snapshot.items():
                    target = frozen_root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                staged_root = frozen_root
                command_arguments[command_arguments.index('-C')+1]=str(staged_root)
                command=_build_cmd(executable,command_arguments)
                output = error.stdout or ''
                if isinstance(output, bytes):
                    output = output.decode('utf-8', errors='replace')
                completed = subprocess.CompletedProcess(command, 0, output, '')
                recovered_timeout = True
                proof_required = True
                timing['agent_turn_incomplete'] = True
                timing['timeout_snapshot_files'] = len(snapshot)
                timing['usage_may_be_partial'] = True
                callback = getattr(workflow, 'status_callback', None)
                if callback:
                    callback('Native agent timed out; generating missing proofs for statically valid frozen source. All verification gates remain required.' if timing.get('timeout_source_only_recovery') else 'Native agent timed out; verifying a frozen snapshot of complete scoped code and tests. No model completion is assumed.')
            timing["agent_turn_ms"] = round((time.perf_counter() - agent_started) * 1000, 3)
            timing["exit_code"] = None if recovered_timeout else completed.returncode
            if recovered_timeout:
                timing["agent_process_status"] = "timed_out"
            timing["event_types"] = _event_types(completed.stdout)
            if completed.returncode != 0 or (not recovered_timeout and not _turn_completed(completed.stdout)):
                timing["failure_reason"] = "process_or_turn_incomplete"
                return None
            timing["inference"] = {"model": str(route.model), **_agent_usage(completed.stdout)}
            if not _current_inputs(workspace):
                timing["failure_reason"] = "project_source_changed"
                return None
            if not _inputs_match(staged_root, references):
                timing["failure_reason"] = "read_only_dependency_changed"
                return None
            proof_files = checked_staged_proofs(staged_root, allowed)
            if proof_required and not proof_files:
                from tech_connector.services.codex_proof_repair_service import repair_missing_cloud_proofs
                details = repair_missing_cloud_proofs(staged_root, allowed, command,
                    _provider_environment("openai"), str(workflow.user_prompt), workflow.timeout,
                    subprocess.run, _turn_completed, _agent_usage)
                details['model'] = str(route.model)
                details['inference'] = {'model': str(route.model), **details.get('inference', {})}
                workflow.timings.append(details)
                timing['missing_proof_repair_ms'] = details['elapsed_ms']
                if not details['ok']:
                    timing['failure_reason'] = details['failure_reason']
                    return None
                proof_files = checked_staged_proofs(staged_root, allowed)
                if not proof_files:
                    timing['failure_reason'] = 'missing_or_unapproved_proof_artifacts'
                    return None
            proof_passed = False
            if proof_files:
                proof = _prove_staged_files(staged_root, allowed, proof_files)
                proof_passed = proof["ok"]
                timing['disposable_proof_passed'] = proof_passed
                if not proof_passed:
                    timing['failure_reason'] = 'disposable_proof_failed'
                    return None
            if recovered_timeout and not proof_passed:
                timing['failure_reason'] = 'timeout_snapshot_proof_failed'
                return None
            generated_files: list[tuple[str, str, str]] = []
            for target, relative, original in approved:
                staged = staged_root / relative
                if staged.resolve() != staged or staged.is_symlink() or not staged.is_file():
                    timing["failure_reason"] = "approved_file_missing_or_linked"
                    return None
                after = staged.read_text(encoding="utf-8")
                if after != original:
                    generated_files.append((str(target), original, after))
            if not generated_files:
                timing["failure_reason"] = "no_approved_file_changed"
                return None
            agent_generated_sources={Path(path):source for path,_original,source in generated_files}
            from tech_connector.services.preview_presentation_service import equivalent_preview_presentation
            generated_files,presentation_notes=equivalent_preview_presentation(generated_files)
            if presentation_notes:
                timing['presentation_repairs']=presentation_notes
            candidate = build_project_edit_multi_file_candidate(generated_files)
            preview = preview_project_edit_agent_response(
                candidate, project_root=str(root), request_prompt=workflow.user_prompt,
                behavioral_proof_deferred=proof_passed,
            )
            timing["preview_ok"] = bool(preview.ok)
            if not preview.ok and preview.errors and all(
                str(error).startswith(('Requested complete type hints are invalid or missing:',
                                       'Requested useful docstrings are too vague:',
                                       'Requested docstrings are missing:')) for error in preview.errors
            ):
                from tech_connector.services.project_edit.repair.python_contracts import _repair_requested_python_contract_surface
                repaired, notes = _repair_requested_python_contract_surface(generated_files, preview.errors, request_prompt=workflow.user_prompt)
                if notes:
                    repaired,extra_presentation=equivalent_preview_presentation(repaired)
                    generated_files=repaired
                    if extra_presentation:
                        timing.setdefault('presentation_repairs',[]).extend(extra_presentation)
                    candidate = build_project_edit_multi_file_candidate(repaired)
                    preview = preview_project_edit_agent_response(candidate, project_root=str(root), request_prompt=workflow.user_prompt, behavioral_proof_deferred=proof_passed)
                    timing['contract_surface_repairs'] = notes
                    timing['preview_ok'] = bool(preview.ok)
            if not preview.ok and preview.errors and all(str(error).startswith(('Requested useful docstrings are too vague:', 'Requested docstrings are missing:')) for error in preview.errors) and os.environ.get('TECH_CONNECTOR_NATIVE_DOC_ONLY_REPAIR')=='1':
                from tech_connector.services.native_documentation_repair_service import repair_native_documentation
                from tech_connector.services.project_edit.workflow.model_requests import _query_stage
                if getattr(workflow,'status_callback',None):
                    workflow.status_callback('Refining rejected documentation only; source logic and staged tests are preserved.')
                repaired,doc_timing=repair_native_documentation(generated_files,preview.errors,request=workflow.user_prompt,query=_query_stage,selected_model='openai:'+route.model,settings=workflow.settings,timeout=workflow.timeout)
                timing['targeted_documentation_repair']=doc_timing
                if doc_timing.get('ok'):
                    generated_files=repaired
                    candidate=build_project_edit_multi_file_candidate(generated_files)
                    preview=preview_project_edit_agent_response(candidate,project_root=str(root),request_prompt=workflow.user_prompt,behavioral_proof_deferred=proof_passed)
                    timing['preview_ok']=bool(preview.ok)
                    usage=timing.setdefault('inference',{})
                    for token_key in ('input_tokens','cached_input_tokens','output_tokens','reasoning_output_tokens'):
                        extra=doc_timing.get(token_key,(doc_timing.get('inference') or {}).get(token_key,0))
                        if isinstance(extra,(int,float)):usage[token_key]=usage.get(token_key,0)+extra
            if not preview.ok:
                timing["failure_reason"] = "preview_validation_failed"
                timing["validation_errors"] = [str(error)[:800] for error in preview.errors[:5]]
                if getattr(workflow, "status_callback", None):
                    workflow.status_callback("Codex preview validation: " + " | ".join(timing["validation_errors"]))
                return None
            if proof_files:
                final = {Path(item["path"]): item["after"] for item in preview.changes}
                if set(final) != set(agent_generated_sources):
                    raise ValueError("Final preview and tested files differ")
                if final != agent_generated_sources:
                    for path, source in final.items():
                        (staged_root / Path(path).relative_to(root)).write_text(source, encoding="utf-8")
                    proof = _prove_staged_files(staged_root, allowed, proof_files)
                    timing['formatted_disposable_proof_passed'] = proof["ok"]
                    if not proof["ok"]:
                        timing['preview_ok']=False
                        timing['failure_reason']='formatted_disposable_proof_failed'
                        return None
                preview.validation.append({
                    "ok": True, "check": "disposable_unittest", "command": "staged unittest discovery",
                    "test_run": proof.bind(preview.changes),
                    "message": f"Staged tests passed ({proof['passed']}).",
                })
            from .project_edit_truth_service import verify_result
            proof_errors = verify_result(preview, project_root=root, plan=workflow.implementation_plan).errors
            if proof_errors:
                timing.update(preview_ok=False, failure_reason="unverified_preview",
                              validation_errors=proof_errors)
                return None
            if not _inputs_match(staged_root, references):
                timing.update(preview_ok=False, failure_reason="read_only_dependency_changed")
                return None
            if not _current_inputs(workspace):
                timing.update(preview_ok=False, failure_reason="project_source_changed")
                return None
            if getattr(workflow, "status_callback", None):
                workflow.status_callback(
                    "Codex preview passed the project edit checks."
                )
            return ProjectEditWorkflowResult(
                ok=True,
                status="preview_ok",
                candidate=candidate,
                preview=preview,
                timings=[*workflow.timings, timing],
                implementation_plan=workflow.implementation_plan,
                approval_id=workflow.approval_id,
                project_root=str(root),
            )
    except StagedScopeError as exc:
        timing.update(preview_ok=False, failure_reason=str(exc))
        return None
    except (OSError, UnicodeError, subprocess.SubprocessError, ValueError) as exc:
        timing["preview_ok"] = False
        timing["failure_reason"] = type(exc).__name__
        return None
    finally:
        timing["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
        if not timing.get("preview_ok"):
            workflow.timings.append(timing)
            reason = str(timing.get("failure_reason") or "unaccepted_result")
            callback = getattr(workflow, "status_callback", None)
            if callback:
                callback(
                    f"Codex preview did not pass ({reason}, "
                    f"{timing['elapsed_ms'] / 1000:.1f}s); continuing with "
                    "the standard edit workflow."
                )
