"""Run one authenticated Codex edit turn in a disposable approved workspace."""

from __future__ import annotations
from contextlib import ExitStack
from tech_connector.services.native_proof_command_service import native_proof_command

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
    _provider_environment,
    resolve_provider_executable,
)
from tech_connector.services.project_edit_agent_service import (
    build_project_edit_multi_file_candidate,
    preview_project_edit_agent_response,
)
from tech_connector.services.project_edit_workflow_part_01 import (
    ProjectEditWorkflowResult,
)


def _approved_python_paths(workflow: Any) -> list[tuple[Path, Path, str]]:
    """Select only concrete manifest paths inside the approved project root."""

    root = Path(workflow.root).resolve()
    manifest = [item for item in workflow.manifest if isinstance(item, dict)]
    if not 1 <= len(manifest) <= 6:
        return []
    paths: list[tuple[Path, Path, str]] = []
    source_chars = 0
    for item in manifest:
        raw = str(item.get("absolute_path") or item.get("path") or "").strip()
        if not raw:
            return []
        candidate = Path(raw)
        target = (candidate if candidate.is_absolute() else root / candidate).resolve()
        try:
            relative = target.relative_to(root)
        except ValueError:
            return []
        if target.suffix != ".py" or target.is_symlink() or relative in [row[1] for row in paths]:
            return []
        if target.exists() and not target.is_file():
            return []
        try:
            original = target.read_text(encoding="utf-8") if target.is_file() else ""
        except (OSError, UnicodeError):
            return []
        source_chars += len(original)
        if source_chars > 120_000:
            return []
        paths.append((target, relative, original))
    return paths


def _turn_completed(stdout: str) -> bool:
    """Require an explicit successful terminal event from the Codex JSONL stream."""

    terminal_event = ""
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            continue
        if not isinstance(event, dict):
            continue
        event_type = event.get("type")
        if event_type in {"turn.completed", "turn.failed"}:
            terminal_event = event_type
    return terminal_event == "turn.completed"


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


def try_codex_cloud_preview(workflow: Any) -> ProjectEditWorkflowResult | None:
    """Use Codex's own read/edit/test loop, then validate its staged diff."""

    preflight_started = time.perf_counter()
    route = getattr(workflow, "resolved_route", None)
    if not (
        getattr(workflow, "dry_run", False)
        and getattr(workflow, "approved_plan_id", None) == getattr(workflow, "approval_id", None)
        and bool(getattr(route, "cloud_active", False))
        and getattr(route, "provider", "") == "openai"
        and getattr(route, "transport", "") == "account"
    ):
        return None
    approved = _approved_python_paths(workflow)
    executable = resolve_provider_executable("openai")
    if not approved or not executable or not Path(executable).is_file():
        return None
    # Use the same existing contract compiler as the local workflow before
    # paying for an agent turn. The standard workflow still validates the result.
    from tech_connector.services import project_edit_workflow_part_03 as contracts
    from tech_connector.services.project_edit_workflow_part_11 import _repair_explicit_command_registry_contract
    records = [(str(target), original, original) for target, _relative, original in approved]
    for name in ('_repair_command_result_envelope_contract', '_repair_image_cache_contract',
                 '_repair_priority_job_queue_contract', '_repair_explicit_command_registry_contract'):
        repair = _repair_explicit_command_registry_contract if name == '_repair_explicit_command_registry_contract' else getattr(contracts, name)
        _candidate, notes = repair(records, request_prompt=workflow.user_prompt)
        if notes:
            callback = getattr(workflow, 'status_callback', None)
            if callback:
                callback('Using the existing deterministic contract path before cloud generation; normal validation remains required.')
            return None
    root = Path(workflow.root).resolve()
    started = preflight_started
    timing: dict[str, Any] = {
        "preflight_ms": round((time.perf_counter() - preflight_started) * 1000, 3),
        "stage": "codex_single_turn_preview",
        "model": str(route.model),
        "approved_file_count": len(approved),
    }
    if getattr(workflow, "status_callback", None):
        workflow.status_callback(
            "Codex is editing the approved files in a disposable preview."
        )
    try:
        with tempfile.TemporaryDirectory(prefix="tc_codex_edit_") as folder, ExitStack() as recovery_stack:
            staged_root = Path(folder).resolve()
            allowed = {relative for _target, relative, _original in approved}
            for _target, relative, original in approved:
                staged = staged_root / relative
                staged.parent.mkdir(parents=True, exist_ok=True)
                if original or _target.is_file():
                    staged.write_text(original, encoding="utf-8")
            requirements = [
                f"- {str(item.get('text') or item.get('requirement') or '').strip()}"
                for item in getattr(workflow, "requirement_ledger", [])
                if isinstance(item, dict)
                and str(item.get("text") or item.get("requirement") or "").strip()
            ]
            from tech_connector.services.project_edit_agent_part_05 import _requires_behavior_test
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
                + "\n" + proof_instruction +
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
            execution_options = _preview_reasoning_options(getattr(workflow, "settings", {}))
            timing.update(execution_options)
            command_arguments = [
                "exec", "--json", "--ephemeral", "--ignore-user-config",
                "--ignore-rules", "--skip-git-repo-check", "--approve-for-me",
                "-c", 'model_reasoning_effort="' + execution_options["reasoning_effort"] + '"',
                "--model", str(route.model), "-C", str(staged_root), "-",
            ]
            command = _build_cmd(executable, command_arguments)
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
            staged_files = {
                item.relative_to(staged_root)
                for item in staged_root.rglob("*")
                if item.is_file()
                and not {
                    "__pycache__", ".pytest_cache", ".ruff_cache"
                }.intersection(item.relative_to(staged_root).parts)
            }
            proof_files = {path for path in staged_files if len(path.parts) == 2
                           and path.parts[0] == '_tc_validation'
                           and path.name.startswith('test_') and path.suffix == '.py'}
            if staged_files - allowed - proof_files:
                timing["failure_reason"] = "unexpected_staged_file"
                return None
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
                staged_files = {item.relative_to(staged_root) for item in staged_root.rglob('*')
                    if item.is_file() and not {'__pycache__', '.pytest_cache', '.ruff_cache'}.intersection(item.relative_to(staged_root).parts)}
                proof_files = {path for path in staged_files if len(path.parts) == 2
                    and path.parts[0] == '_tc_validation' and path.name.startswith('test_') and path.suffix == '.py'}
                if staged_files - allowed - proof_files or not proof_files:
                    timing['failure_reason'] = 'missing_or_unapproved_proof_artifacts'
                    return None
            proof_passed = False
            if proof_files:
                proof = subprocess.run(
                    native_proof_command(sys.executable),
                    cwd=staged_root, capture_output=True, text=True, timeout=20,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
                proof_output = proof.stdout + proof.stderr
                proof_passed = proof.returncode == 0 and bool(re.search(r'Ran [1-9][0-9]* tests?', proof_output))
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
                if staged.is_symlink() or not staged.is_file():
                    timing["failure_reason"] = "approved_file_missing_or_linked"
                    return None
                after = staged.read_text(encoding="utf-8")
                if after != original:
                    generated_files.append((str(target), original, after))
            if not generated_files:
                timing["failure_reason"] = "no_approved_file_changed"
                return None
            agent_generated_sources={path:source for path,_original,source in generated_files}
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
                from tech_connector.services.project_edit_workflow_part_02 import _repair_requested_python_contract_surface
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
                from tech_connector.services.project_edit_workflow_part_08 import _query_stage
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
            final_source_changed=any(source!=agent_generated_sources[path] for path,_original,source in generated_files)
            if final_source_changed and proof_files:
                for path,_original,source in generated_files:
                    relative=Path(path).relative_to(root)
                    (staged_root/relative).write_text(source,encoding='utf-8')
                proof = subprocess.run(
                    native_proof_command(sys.executable),
                    cwd=staged_root,capture_output=True,text=True,timeout=20,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
                )
                output=proof.stdout+proof.stderr
                proof_passed=proof.returncode==0 and bool(re.search(r'Ran [1-9][0-9]* tests?',output))
                timing['formatted_disposable_proof_passed']=proof_passed
                if not proof_passed:
                    timing['preview_ok']=False
                    timing['failure_reason']='formatted_disposable_proof_failed'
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
            )
    except (OSError, UnicodeError, subprocess.SubprocessError, ValueError) as exc:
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
