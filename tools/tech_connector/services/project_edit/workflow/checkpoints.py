"""Persist and restore resumable workflow checkpoints and source fingerprints."""
from __future__ import annotations

import ast
import copy
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.planning.file_selection import _fallback_requested_file_manifest
from tech_connector.services.project_edit.planning.requirements import extract_project_edit_artifact_requirements


def _workflow_checkpoint_path(
    project_root: str,
    prompt: str,
    selected_model: str,
) -> Path:
    """Return a project-local hidden cache path for resumable generation."""

    import hashlib

    identity = "\n".join((str(Path(project_root).resolve()), prompt, selected_model))
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return (
        Path(project_root).resolve()
        / ".tech_connector"
        / "workflow_checkpoints"
        / f"{digest}.json"
    )


def _candidate_checkpoint_fingerprint(candidate: str) -> str:
    """Return a stable identity for candidate text across Python processes."""

    import hashlib

    return hashlib.sha256(candidate.encode("utf-8")).hexdigest()


def _stable_validation_finding(error: object, project_root: str) -> str:
    """Return a stable semantic identity for one validation diagnostic."""

    text = str(error or "").strip()
    resolved_root = str(Path(project_root).resolve())
    if resolved_root:
        text = text.replace(resolved_root, "<PROJECT_ROOT>")
        text = text.replace(resolved_root.replace("\\", "/"), "<PROJECT_ROOT>")
    text = re.sub(
        r"(?i)(?<![A-Za-z0-9_])line\s+\d+(?:,\s*column\s+\d+)?",
        "line <N>",
        text,
    )
    text = re.sub(r"(?<=\.py):\d+(?::\d+)?\b", ":<N>", text)
    text = re.sub(r"\b0x[0-9a-fA-F]+\b", "0x<ADDRESS>", text)
    text = re.sub(
        r"\b\d+(?:\.\d+)?\s*(?:ms|milliseconds?|s|seconds?)\b",
        "<DURATION>",
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", text).strip()


def _validation_finding_map(
    errors: Iterable[object],
    project_root: str,
) -> dict[str, str]:
    """Map stable validation identities to their original diagnostics."""

    findings: dict[str, str] = {}
    for error in errors:
        stable = _stable_validation_finding(error, project_root)
        if stable:
            findings.setdefault(stable, str(error))
    return findings


def _generated_symbol_fingerprints(source: str, *, uses: set[str] | None = None) -> dict[str, str]:
    """Return AST fingerprints for declarations that a repair must preserve."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    fingerprints: dict[str, str] = {}
    # Keep definition order, globals and import identities separate from
    # callable bodies. A method-only splice may add required imports.
    wiring = []
    loaded = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    if uses is not None:
        uses.update(loaded)
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                name = alias.asname or alias.name.split(".")[0]
                if name in loaded or name == "*" or getattr(node, "module", "") == "__future__":
                    key = (len(wiring), getattr(node, "level", None), getattr(node, "module", None),
                           alias.name, alias.asname)
                    fingerprints[f"<import>{key}"] = "*" if getattr(node, "module", "") == "__future__" else name
            continue
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            wiring.append((type(node).__name__, node.name))
        else:
            wiring.append(ast.dump(node))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fingerprints[node.name] = ast.dump(
                node,
                annotate_fields=True,
                include_attributes=False,
            )
            continue
        if not isinstance(node, ast.ClassDef):
            continue
        # Keep bases, decorators, nested classes and the position of methods
        # relative to descriptors and class initialization statements.
        frame = copy.copy(node)
        frame.body = [
            ast.Name(id=item.name, ctx=ast.Load()) if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            else item for item in node.body
        ]
        fingerprints[f"{node.name}.<class_body>"] = ast.dump(frame)
        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fingerprints[f"{node.name}.{item.name}"] = ast.dump(
                    item,
                    annotate_fields=True,
                    include_attributes=False,
                )
    fingerprints["<module>"] = repr(wiring)
    return fingerprints


def _untouched_repair_regressions(
    before_files: list[tuple[str, str, str]],
    after_files: list[tuple[str, str, str]],
    *,
    repair_targets: Iterable[tuple[str, str]],
) -> list[str]:
    """Reject a symbol repair that modifies any unassigned file or declaration."""

    allowed_by_path: dict[str, set[str]] = {}
    for path, symbol in repair_targets:
        allowed_by_path.setdefault(
            str(Path(path).resolve()),
            set(),
        ).add(str(symbol))
    before_by_path = {
        str(Path(path).resolve()): source
        for path, _original, source in before_files
    }
    after_by_path = {
        str(Path(path).resolve()): source
        for path, _original, source in after_files
    }
    regressions: list[str] = []
    for path in sorted(set(before_by_path) | set(after_by_path)):
        before_source = before_by_path.get(path)
        after_source = after_by_path.get(path)
        allowed_symbols = allowed_by_path.get(path, set())
        if before_source is None or after_source is None:
            regressions.append(
                f"repair changed the file manifest outside its exact splice: {path}"
            )
            continue
        if before_source == after_source:
            continue
        if not allowed_symbols:
            regressions.append(f"repair modified untouched file: {path}")
            continue
        before_symbols = _generated_symbol_fingerprints(before_source)
        used = {"*"}
        after_symbols = _generated_symbol_fingerprints(after_source, uses=used)
        for symbol in sorted(set(before_symbols) | set(after_symbols)):
            if symbol.startswith("<import>"):
                # Only protect dependencies still used in the new revision.
                # A repair may legitimately remove the last use of an import.
                if symbol not in before_symbols or "<module>" in allowed_symbols:
                    continue
                if before_symbols[symbol] not in used:
                    continue
            symbol_is_allowed = any(
                symbol == allowed
                or (
                    "." not in allowed
                    and symbol.startswith(f"{allowed}.")
                )
                for allowed in allowed_symbols
            )
            if symbol_is_allowed:
                continue
            if before_symbols.get(symbol) != after_symbols.get(symbol):
                regressions.append(
                    f"repair modified untouched declaration {symbol} in {path}"
                )
    return regressions


WORKFLOW_CHECKPOINT_VALIDATOR_VERSION = "project-edit-quality-v454"


def _checkpoint_hash(value: Any) -> str:
    import hashlib

    serialized = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _clear_workflow_checkpoint(
    project_root: str,
    prompt: str,
    selected_model: str,
) -> None:
    """Remove a checkpoint only after the candidate is fully valid."""

    try:
        _workflow_checkpoint_path(
            project_root,
            prompt,
            selected_model,
        ).unlink(missing_ok=True)
    except OSError:
        return


def _checkpoint_provenance(
    project_root: str,
    prompt: str,
    generated_files: list[tuple[str, str, str]],
    implementation_plan_hash: str,
) -> dict[str, str]:
    requirement_ledger = extract_project_edit_artifact_requirements(prompt)
    manifest = _fallback_requested_file_manifest(
        prompt,
        project_root=project_root,
        requirement_ledger=requirement_ledger,
    )
    return {
        "requirements_hash": _checkpoint_hash(requirement_ledger),
        "manifest_hash": _checkpoint_hash(manifest),
        "validator_version": WORKFLOW_CHECKPOINT_VALIDATOR_VERSION,
        "implementation_plan_hash": str(implementation_plan_hash or ""),
        "generated_source_hash": _checkpoint_hash(
            [list(row) for row in generated_files]
        ),
    }


def _checkpoint_payload_is_reusable(
    payload: Any,
    *,
    project_root: str,
    prompt: str,
    generated_files: list[tuple[str, str, str]],
    implementation_plan_hash: str,
) -> bool:
    if not isinstance(payload, dict):
        return False
    state = payload.get("workflow_state")
    if not isinstance(state, dict):
        return False
    validation_state = str(state.get("validation_state") or "")
    if state.get("complete") is True:
        validation_state = "validated"
    if validation_state not in {"validated", "candidate", "unvalidated"}:
        return False
    expected = _checkpoint_provenance(
        project_root,
        prompt,
        generated_files,
        implementation_plan_hash,
    )
    stored = payload.get("provenance")
    if not isinstance(stored, dict):
        return False
    # A candidate rejected by an older validator is not independently validated
    # evidence. Reuse it only when every provenance input, including the validator,
    # still matches.
    required_keys = set(expected)
    return all(
        stored.get(key) == expected[key]
        for key in required_keys
    )


def _load_workflow_checkpoint(
    project_root: str,
    prompt: str,
    selected_model: str,
    implementation_plan_hash: str,
) -> list[tuple[str, str, str]]:
    """Load a resumable candidate; validation remains authoritative."""

    checkpoint = _workflow_checkpoint_path(project_root, prompt, selected_model)
    try:
        payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return []
    rows = payload.get("generated_files") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    restored: list[tuple[str, str, str]] = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            return []
        restored.append(tuple(str(value) for value in row))
    if not _checkpoint_payload_is_reusable(
        payload,
        project_root=project_root,
        prompt=prompt,
        generated_files=restored,
        implementation_plan_hash=implementation_plan_hash,
    ):
        return []
    return restored


def _load_workflow_checkpoint_state(
    project_root: str,
    prompt: str,
    selected_model: str,
    implementation_plan_hash: str,
) -> dict[str, Any]:
    """Load resumable repair state stored beside the generated candidate."""

    checkpoint = _workflow_checkpoint_path(project_root, prompt, selected_model)
    try:
        payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return {}
    rows = payload.get("generated_files") if isinstance(payload, dict) else None
    generated_files = (
        [tuple(str(value) for value in row) for row in rows]
        if isinstance(rows, list)
        and all(isinstance(row, list) and len(row) == 3 for row in rows)
        else []
    )
    if not generated_files or not _checkpoint_payload_is_reusable(
        payload,
        project_root=project_root,
        prompt=prompt,
        generated_files=generated_files,
        implementation_plan_hash=implementation_plan_hash,
    ):
        return {}
    state = payload.get("workflow_state") if isinstance(payload, dict) else None
    if not isinstance(state, dict):
        return {}
    restored = dict(state)
    provenance = payload.get("provenance")
    stored_validator = (
        str(provenance.get("validator_version") or "")
        if isinstance(provenance, dict)
        else ""
    )
    if (
        stored_validator != WORKFLOW_CHECKPOINT_VALIDATOR_VERSION
        or not bool(restored.get("complete"))
    ):
        for transient_key in (
            "attempt",
            "class_repair_attempts",
            "compact_callable_attempts",
            "file_repair_attempts",
            "final_review_errors",
            "final_review_fingerprint",
            "stalled_callable_symbols",
            "strong_callable_symbols",
        ):
            restored.pop(transient_key, None)
        restored["validation_state"] = "unvalidated"
        restored["complete"] = False
    return restored


def _save_workflow_checkpoint(
    project_root: str,
    prompt: str,
    selected_model: str,
    generated_files: list[tuple[str, str, str]],
    workflow_state: dict[str, Any] | None = None,
    implementation_plan_hash: str = "",
) -> None:
    """Atomically persist the latest candidate for interruption recovery."""

    checkpoint = _workflow_checkpoint_path(project_root, prompt, selected_model)
    try:
        state = dict(workflow_state or {})
        if checkpoint.is_file():
            try:
                persisted_payload = json.loads(
                    checkpoint.read_text(encoding="utf-8")
                )
                persisted_provenance = persisted_payload.get("provenance") or {}
                previous_plan_hash = str(
                    persisted_provenance.get("implementation_plan_hash") or ""
                )
                if (
                    previous_plan_hash
                    and previous_plan_hash != str(implementation_plan_hash or "")
                ):
                    # Planning can vary between local-model retries. Preserve
                    # the prior candidate before a new plan replaces its
                    # identity-keyed checkpoint; it may contain useful work.
                    archived = checkpoint.with_name(
                        f"{checkpoint.stem}.{_checkpoint_hash(previous_plan_hash)[:16]}.json"
                    )
                    if not archived.exists():
                        archived.write_bytes(checkpoint.read_bytes())
                persisted_state = persisted_payload.get("workflow_state") or {}
                if (
                    isinstance(persisted_state, dict)
                    and "behavior_harness" not in state
                    and isinstance(
                        persisted_state.get("behavior_harness"),
                        dict,
                    )
                ):
                    state["behavior_harness"] = dict(
                        persisted_state["behavior_harness"]
                    )
            except (OSError, ValueError, TypeError):
                pass
        state["validation_state"] = (
            "validated"
            if state.get("complete") is True
            else str(state.get("validation_state") or "unvalidated")
        )
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        temporary = checkpoint.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(
                {
                    "generated_files": [list(row) for row in generated_files],
                    "workflow_state": state,
                    "provenance": _checkpoint_provenance(
                        project_root,
                        prompt,
                        generated_files,
                        implementation_plan_hash,
                    ),
                },
                ensure_ascii=True,
            ),
            encoding="utf-8",
        )
        temporary.replace(checkpoint)
    except OSError:
        return
