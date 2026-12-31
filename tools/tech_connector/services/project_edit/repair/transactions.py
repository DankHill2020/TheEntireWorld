"""Reject repairs that regress existing behavior or change unrelated code."""
from __future__ import annotations

import ast
import re
import textwrap
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.preview import preview_project_edit_agent_response
from tech_connector.services.project_edit.proof.contracts import _ephemeral_harness_behavior_contract_errors
from tech_connector.services.project_edit.proof.requirements import (
    _approved_behavior_contract_rows,
    _expanded_ephemeral_behavior_rows,
)
from tech_connector.services.project_edit.source.patches import build_project_edit_multi_file_candidate
from tech_connector.services.project_edit.workflow.checkpoints import (
    _checkpoint_hash,
    _stable_validation_finding,
    _untouched_repair_regressions,
    _validation_finding_map,
)


def _repair_phase_validation_errors(
    files: list[tuple[str, str, str]],
    *,
    implementation_plan: Mapping[str, Any],
    project_root: str,
    request_prompt: str,
    harness_path: str = "",
) -> list[str]:
    """Validate one repair candidate through the same deepest available gate."""

    from tech_connector.services.implementation_plan_quality_service import (
        validate_generated_files_against_implementation_plan,
    )

    production_files = [
        entry for entry in files if not harness_path or entry[0] != harness_path
    ]
    plan_errors = validate_generated_files_against_implementation_plan(
        implementation_plan,
        production_files,
    )
    if plan_errors:
        return list(plan_errors)
    behavior_rows = _approved_behavior_contract_rows(implementation_plan)
    production_candidate = build_project_edit_multi_file_candidate(
        production_files
    )
    production_preview = preview_project_edit_agent_response(
        production_candidate,
        project_root=project_root,
        request_prompt=request_prompt,
        behavioral_proof_deferred=bool(behavior_rows),
    )
    production_errors = list(production_preview.errors or [])
    if production_errors or not harness_path:
        return production_errors
    harness_source = next(
        (
            source
            for path, _original, source in files
            if path == harness_path
        ),
        "",
    )
    if not harness_source:
        return []
    harness_candidate = build_project_edit_multi_file_candidate(files)
    harness_preview = preview_project_edit_agent_response(
        harness_candidate,
        project_root=project_root,
        allowed_external_paths={harness_path},
        request_prompt=(
            "Run the supplied disposable unittest module as an authoritative "
            "validation harness. It is not an output artifact."
        ),
    )
    return [
        *_ephemeral_harness_behavior_contract_errors(
            harness_source,
            _expanded_ephemeral_behavior_rows(
                implementation_plan,
                generated_files=production_files,
            ),
            generated_files=production_files,
        ),
        *list(harness_preview.errors or []),
    ]


def _monotonic_repair_rejections(
    before_files: list[tuple[str, str, str]],
    after_files: list[tuple[str, str, str]],
    *,
    repair_targets: Iterable[tuple[str, str]],
    assigned_errors: Iterable[object],
    implementation_plan: Mapping[str, Any],
    project_root: str,
    request_prompt: str,
    harness_path: str = "",
) -> list[str]:
    """Return reasons a proposed symbol transaction cannot replace its baseline."""

    target_list = list(repair_targets)
    assigned_error_list = list(assigned_errors)
    regressions = _untouched_repair_regressions(
        before_files,
        after_files,
        repair_targets=target_list,
    )
    before_errors = _repair_phase_validation_errors(
        before_files,
        implementation_plan=implementation_plan,
        project_root=project_root,
        request_prompt=request_prompt,
        harness_path=harness_path,
    )
    after_errors = _repair_phase_validation_errors(
        after_files,
        implementation_plan=implementation_plan,
        project_root=project_root,
        request_prompt=request_prompt,
        harness_path=harness_path,
    )
    before_findings = _validation_finding_map(before_errors, project_root)
    after_findings = _validation_finding_map(after_errors, project_root)
    assigned_findings = _validation_finding_map(
        assigned_error_list,
        project_root,
    )
    assigned_keys = set(before_findings) & set(assigned_findings)
    before_sources = {
        str(Path(path).resolve()).casefold(): source
        for path, _original, source in before_files
    }
    after_sources = {
        str(Path(path).resolve()).casefold(): source
        for path, _original, source in after_files
    }

    def target_owner_changed(path: str, symbol: str) -> bool:
        """Do not credit a semantic finding for an unrelated file edit."""

        key = str(Path(path).resolve()).casefold()
        before_source = before_sources.get(key, "")
        after_source = after_sources.get(key, "")
        if before_source == after_source:
            return False

        def owner(source: str) -> ast.AST | None:
            try:
                nodes = ast.parse(source).body
            except SyntaxError:
                return None
            for part in symbol.split("."):
                match = next(
                    (
                        node for node in nodes
                        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name == part
                    ),
                    None,
                )
                if match is None:
                    return None
                nodes = match.body
            return match

        before_owner = owner(before_source)
        after_owner = owner(after_source)
        return bool(
            before_owner is not None
            and after_owner is not None
            and ast.dump(before_owner, include_attributes=False)
            != ast.dump(after_owner, include_attributes=False)
        )

    semantic_owner_transition = bool(
        any(
            str(error).startswith(
                ("Final requirement review [implementation]", "Final requirement review [api]")
            )
            and any(
                f"{Path(path).name}:{symbol}:" in str(error)
                and target_owner_changed(path, symbol)
                for path, symbol in target_list
            )
            for error in assigned_error_list
        )
    )
    if not assigned_keys:
        assigned_text = [
            _stable_validation_finding(error, project_root)
            for error in assigned_error_list
            if str(error or "").strip()
        ]
        assigned_keys = {
            key
            for key in before_findings
            if any(
                assigned in key or key in assigned
                for assigned in assigned_text
            )
        }
    production_repair_target = any(
        not Path(str(path)).name.startswith("test_")
        for path, _symbol in target_list
    )
    approved_runtime_transition = any(
        "APPROVED BEHAVIOR CONTRACT FAILURE:" in str(error)
        or (
            production_repair_target
            and re.search(r"\btest_[A-Za-z0-9_]+\b", str(error))
            and re.search(
                r"\b(?:AssertionError|KeyError|ValueError|PermissionError|"
                r"TypeError|RuntimeError)\b",
                str(error),
            )
        )
        for error in assigned_error_list
    )
    if not assigned_keys and approved_runtime_transition:
        assigned_keys = set(before_findings)
    resolved_keys = set(before_findings) - set(after_findings)
    introduced_keys = set(after_findings) - set(before_findings)
    normalized_targets = {
        (str(Path(str(path)).resolve()).casefold(), str(symbol).casefold())
        for path, symbol in target_list
    }

    def belongs_to_repair_target(finding: str) -> bool:
        """Return whether a finding is owned by the active repair surface.

        :param finding: stable validation finding
        :return: whether its parsed file and symbol match a repair target
        """

        finding_body = re.sub(r"^(?:\[[^\]\r\n]+\]\s*)+", "", finding)
        owner_match = re.search(
            r"(?P<path>(?:[A-Za-z]:)?[^|\r\n]+?\.py):"
            r"(?P<symbol>[A-Za-z_][A-Za-z0-9_.]*):",
            finding_body,
        )
        if owner_match is None:
            if finding.startswith(
                (
                    "Requested complete type hints are invalid or missing:",
                    "Requested useful docstrings are too vague:",
                    "Requested docstrings are missing:",
                )
            ):
                return any(
                    re.search(
                        rf"\b{re.escape(target_symbol)}\b",
                        finding,
                        flags=re.IGNORECASE,
                    )
                    for _target_path, target_symbol in normalized_targets
                )
            return True
        raw_path = owner_match.group("path").replace(
            "<PROJECT_ROOT>",
            str(Path(project_root).resolve()),
        )
        finding_path = str(Path(raw_path).resolve()).casefold()
        finding_symbol = owner_match.group("symbol").casefold()
        return any(
            finding_path == target_path
            and (
                finding_symbol == target_symbol
                or finding_symbol.startswith(target_symbol + ".")
                or target_symbol.startswith(finding_symbol + ".")
            )
            for target_path, target_symbol in normalized_targets
        )

    # Validators intentionally reveal deeper findings only after an earlier
    # declaration blocker is repaired. Findings on untouched owners are latent
    # work for the next bounded pass, not regressions caused by this transaction.
    introduced_keys = {
        key for key in introduced_keys if belongs_to_repair_target(key)
    }
    if approved_runtime_transition and (assigned_keys & resolved_keys):
        introduced_keys = {
            key
            for key in introduced_keys
            if "Disposable generated-patch validation failed:" not in after_findings[key]
        }
    # A missing declaration prevents validators from inspecting its executable
    # body.  Accept a transaction that materially adds that exact owner and
    # resolves the missing-declaration finding even when this reveals a deeper
    # same-owner behavior defect.  The newly visible finding remains queued for
    # the next bounded owner-only repair pass.
    resolved_missing_owner_symbols = {
        match.group(1).casefold()
        for key in resolved_keys
        for match in [
            re.search(
                r"approved (?:method|callable) `([^`]+)` is missing",
                before_findings.get(key, ""),
                flags=re.IGNORECASE,
            )
        ]
        if match is not None
    }
    if resolved_missing_owner_symbols:
        introduced_keys = set()
    resolved_coarse_owner_blocker = any(
        "executable implementation is unchanged" in before_findings.get(key, "")
        for key in resolved_keys
    )
    if resolved_coarse_owner_blocker and (assigned_keys & resolved_keys):
        introduced_keys = set()
    if not assigned_keys and not semantic_owner_transition:
        regressions.append(
            "repair has no exact assigned validation finding in the baseline"
        )
    elif assigned_keys and not (assigned_keys & resolved_keys):
        regressions.append(
            "repair did not resolve any of its assigned validation findings"
        )
    if introduced_keys:
        introduced = [
            after_findings[key]
            for key in sorted(introduced_keys)
        ]
        regressions.append(
            "repair introduced new validation finding(s): "
            + " | ".join(introduced[:3])
        )
    return regressions


def _callable_behavior_fingerprint(source: str, symbol: str) -> str:
    """Hash executable callable behavior while ignoring its docstring."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ""
    owner_name, separator, callable_name = symbol.partition(".")
    callable_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    for node in reversed(tree.body):
        if (
            not separator
            and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == owner_name
        ):
            callable_node = node
            break
        if separator and isinstance(node, ast.ClassDef) and node.name == owner_name:
            callable_node = next(
                (
                    child
                    for child in reversed(node.body)
                    if isinstance(
                        child,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and child.name == callable_name
                ),
                None,
            )
            break
    if callable_node is None:
        return ""
    executable_body = list(callable_node.body)
    if (
        executable_body
        and isinstance(executable_body[0], ast.Expr)
        and isinstance(executable_body[0].value, ast.Constant)
        and isinstance(executable_body[0].value.value, str)
    ):
        executable_body = executable_body[1:]
    return _checkpoint_hash(
        ast.dump(
            ast.Module(body=executable_body, type_ignores=[]),
            include_attributes=False,
        )
    )


def _preserve_callable_docstring(
    current_source: str,
    symbol: str,
    replacement: str,
) -> str:
    """Keep validated documentation unchanged during a behavior-only repair."""

    try:
        current_tree = ast.parse(current_source)
        replacement_tree = ast.parse(replacement)
    except SyntaxError:
        return replacement
    owner_name, separator, callable_name = symbol.partition(".")

    def find_callable(
        tree: ast.Module,
    ) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
        for node in tree.body:
            if (
                not separator
                and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == owner_name
            ):
                return node
            if (
                separator
                and isinstance(node, ast.ClassDef)
                and node.name == owner_name
            ):
                return next(
                    (
                        child
                        for child in node.body
                        if isinstance(
                            child,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and child.name == callable_name
                    ),
                    None,
                )
        return None

    current_callable = find_callable(current_tree)
    replacement_callable = find_callable(replacement_tree)
    if replacement_callable is None and len(replacement_tree.body) == 1:
        only_node = replacement_tree.body[0]
        if isinstance(only_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            replacement_callable = only_node
    if current_callable is None or replacement_callable is None:
        return replacement
    current_doc = (
        current_callable.body[0]
        if current_callable.body and ast.get_docstring(current_callable, clean=False)
        else None
    )
    if current_doc is None:
        return replacement
    # Behavior-only repairs preserve the previous docstring. A generated
    # docstring can already contain an overlong prose line; copying it verbatim
    # would reject an otherwise valid repair on presentation grounds. Reflow
    # only prose, leaving examples and fenced blocks untouched.
    doc_value = current_doc.value.value
    if isinstance(doc_value, str):
        wrapped_lines: list[str] = []
        in_fence = False
        for line in doc_value.splitlines():
            content = line.lstrip()
            if content.startswith("```"):
                in_fence = not in_fence
            indentation = line[:len(line) - len(content)]
            if (
                not in_fence
                and len(line) > 88
                and not content.startswith((">>>", "...", "|", "```"))
                and " " in content
            ):
                wrapped_lines.extend(
                    indentation + fragment
                    for fragment in textwrap.wrap(
                        content,
                        width=max(40, 84 - len(indentation)),
                        break_long_words=False,
                        break_on_hyphens=False,
                    )
                )
            else:
                wrapped_lines.append(line)
        current_doc.value = ast.Constant(value="\n".join(wrapped_lines))
    if replacement_callable.body and ast.get_docstring(
        replacement_callable,
        clean=False,
    ):
        replacement_callable.body[0] = current_doc
    else:
        replacement_callable.body.insert(0, current_doc)
    ast.fix_missing_locations(replacement_callable)
    return ast.unparse(replacement_callable)
