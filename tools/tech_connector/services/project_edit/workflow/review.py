"""Build final review requests and validate the reviewed requirements."""
from __future__ import annotations

import ast
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.source.symbols import _dotted_name
from tech_connector.services.project_edit.models import ProjectEditPromptStage
from tech_connector.services.project_edit.workflow.checkpoints import _checkpoint_hash


def _build_final_requirement_review_stage(
    *,
    prompt: str,
    requirement_ledger: list[dict[str, str]],
    generated_files: list[tuple[str, str, str]],
    project_root: str,
    grounded_evidence: str = "",
) -> ProjectEditPromptStage:
    """Build one bounded, ID-addressed completeness review batch."""

    package_source = "\n\n".join(
        f"FILE: {path}\n```python\n{source}\n```"
        for path, _original, source in generated_files
    )
    evidence = grounded_evidence.strip() or (
        "External API owner/member existence is enforced by the separate "
        "authoritative API validation pass. Do not demand runtime hasattr/getattr "
        "checks for members that passed that gate."
    )
    ledger_text = json.dumps(
        requirement_ledger,
        ensure_ascii=True,
        separators=(",", ":"),
    )
    example_requirement_id = (
        str(
            requirement_ledger[0].get("id")
            or requirement_ledger[0].get("requirement_id")
            or ""
        )
        if requirement_ledger
        else ""
    )
    from tech_connector.services.quality_presence_audit_service import quality_presence_facts
    quality_facts = quality_presence_facts(generated_files) if any(re.search(r'type hints?|annotations?|docstrings?',str(row.get('text') or ''),re.I) for row in requirement_ledger) else []
    if quality_facts:
        evidence += "\nSOURCE-VERIFIED MECHANICAL QUALITY FACTS (presence only; usefulness and correctness still need review):\n" + json.dumps(quality_facts,ensure_ascii=True)
    output_allowance = max(900, 320 + len(requirement_ledger) * 90)
    return ProjectEditPromptStage(
        key="final_requirement_review",
        label="Reviewing request-to-code completeness",
        system_prompt=(
            "You are the final production-readiness auditor for a generated Python "
            "package. Compare every supplied semantic request clause with executable "
            "code after standardized deterministic validation. Do not add preferences "
            "or requirements absent from the "
            "request. Comments, docstrings, and calls made only by tests are not "
            "implementation proof. A mocked operation is proven only by meaningful "
            "assertions about the requested observable behavior. Public API claims "
            "must agree with supplied authoritative evidence. Do not propose dynamic "
            "runtime member discovery as a substitute for verified API calls. Return "
            "Every issue must cite one supplied requirement_id. Requirement IDs are "
            "canonical: never repeat or paraphrase ledger text in the output. For an explicitly "
            "requested verification callable such as run_self_test, its setup, calls, "
            "assertions, and caught exceptions are the requested production artifact: "
            "audit every listed proof clause separately and require executable evidence "
            "inside that callable. Never infer fields, "
            "signatures, tests, or behaviors that are not written in that ledger row. "
            "Every ledger row in this batch must appear exactly once in coverage. "
            "Split coordinated imperative clauses inside a row into separate checks "
            "and cite concise executable evidence for each one; a bare ready=true "
            "verdict is invalid. Inspect the complete owning callable and its sibling "
            "worker/helper declarations before marking a wiring obligation unmet. "
            "An unmet issue must cite a concrete absent call, connection, state "
            "transition, or contradictory executable statement; positive source "
            "evidence cannot support an unmet verdict. When an owner appends while "
            "iterating an input collection, that can preserve input order; do not "
            "demand sorting unless the request explicitly asks for sorted order. "
            "Trace None and explicit empty inputs through separate branches before "
            "claiming either behavior is missing. Describe the branch that actually "
            "contradicts the requirement, not a generic missing-filter claim. "
            "Mechanical quality facts verify presence only: do not claim annotations or docstrings are absent when the supplied AST facts show them. A usefulness or correctness defect must cite actual wording or source behavior, not contradict a presence fact. "
            "When a ledger row supplies counterexample_obligations, audit each "
            "case independently. Accept it only when executable source and proof "
            "evidence establish the stated invariant; never invent additional edge cases. "
            "JSON only."
        ),
        user_prompt=f"""Generated source owned by this review batch:
{package_source}

Canonical requirement batch:
```json
{ledger_text}
```

Authoritative symbol/API evidence:
{evidence or "(no additional evidence)"}

Audit each requested file, symbol, behavior, validation rule, callback contract,
integration/wiring requirement, and requested test proof independently. For each
real omission or contradiction, identify the smallest existing owner as
`relative_file.py:Qualified.symbol`; if an entire requested test or symbol is
missing, identify its owning file or class. Do not report style preferences.

Return exactly:
{{
  "ready": true_or_false,
  "coverage": [
    {{
      "requirement_id": {json.dumps(example_requirement_id)},
      "owner": "relative_file.py:Qualified.symbol",
      "checks": [
        {{
          "verdict": "met|unmet",
          "evidence": "concise exact executable source fact or missing fact"
        }}
      ]
    }}
  ],
  "issues": [
    {{
      "requirement_id": {json.dumps(example_requirement_id)},
      "category": "implementation|api|wiring|validation|callback|test_coverage",
      "owner": "relative_file.py:Qualified.symbol",
      "missing_observable": "an exact word or phrase copied from that ledger row",
      "evidence": "the conflicting or missing source fact",
      "repair": "the smallest behavior-preserving correction"
    }}
  ]
}}

`ready` may be true only when every explicit clause has executable implementation
and every explicitly requested proof has a meaningful assertion.
""",
        model_tier="local_code",
        num_ctx=8192,
        num_predict=output_allowance,
        timeout=120,
        no_progress_seconds=30,
        prefer_coder=True,
        coder_preference="standard",
        response_format="json",
        metadata={
            "requirement_ids": [
                str(row.get("id") or row.get("requirement_id") or "")
                for row in requirement_ledger
            ],
            "output_allowance": output_allowance,
        },
    )


def _final_requirement_review_batches(
    requirement_ledger: list[dict[str, str]],
    *,
    max_rows: int = 5,
    max_characters: int = 6000,
) -> list[list[dict[str, str]]]:
    """Split semantic review into complete owner-sized ledgers.

    Small coherent batches preserve cross-method state context while keeping
    compact local coding models inside the strict JSON protocol. Character and
    row caps avoid oversized review prompts, while proof-cache reuse prevents
    already accepted rows from being reviewed again.
    """

    batches: list[list[dict[str, str]]] = []
    current: list[dict[str, str]] = []
    current_characters = 0
    for row in requirement_ledger:
        row_characters = len(json.dumps(row, ensure_ascii=True, default=str))
        if current and (
            len(current) >= max_rows
            or current_characters + row_characters > max_characters
        ):
            batches.append(current)
            current = []
            current_characters = 0
        current.append(row)
        current_characters += row_characters
    if current:
        batches.append(current)
    return batches


def _semantic_requirement_ledger(
    requirement_ledger: list[dict[str, str]],
    *,
    generated_files: list[tuple[str, str, str]] | None = None,
) -> list[dict[str, str]]:
    """Return clauses whose behavior cannot be proven structurally."""

    semantic_markers = re.compile(
        r"\b(?:calls?|calling|connect(?:s|ed|ing|_[A-Za-z0-9_]+)?|"
        r"execut(?:e|es|ed|ing)|load(?:s|ed|ing)?|normaliz\w*|"
        r"report(?:s|ed|ing)?|"
        r"require\s+an?\s+existing|require\s+exactly|"
        r"return(?:s|ed|ing)?|sav(?:e|es|ed|ing)|set(?:s|ting)?|"
        r"stream(?:s|ed|ing)?|validat(?:e|es|ed|ing))\b",
        flags=re.IGNORECASE,
    )
    semantic_rows = [
        row
        for row in requirement_ledger
        if semantic_markers.search(
            str(
                row.get("text")
                or row.get("requirement")
                or row.get("description")
                or ""
            )
        )
    ]
    if not generated_files:
        return semantic_rows

    generated_call_paths: set[str] = set()
    for path, _original, source in generated_files:
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        generated_call_paths.update(
            call_path.casefold()
            for call in ast.walk(tree)
            if isinstance(call, ast.Call)
            for call_path in [_dotted_name(call.func, direct=True)]
            if call_path
        )

    unresolved_rows: list[dict[str, str]] = []
    for row in semantic_rows:
        requirement_text = str(
            row.get("text")
            or row.get("requirement")
            or row.get("description")
            or ""
        )
        requested_paths = list(dict.fromkeys(re.findall(
            r"\b((?:unreal|maya(?:\.cmds)?|cmds|bpy|pyfbsdk|"
            r"PySide6|PySide2|PyQt6|PyQt5)"
            r"(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\s*\(",
            requirement_text,
        )))
        if not requested_paths:
            unresolved_rows.append(row)
            continue
        requested_actions = {
            path.rsplit(".", 1)[-1].casefold().split("_", 1)[0]
            for path in requested_paths
        }
        semantic_actions = {
            match.casefold()
            for match in re.findall(
                r"\b(call|connect|execute|load|normalize|report|return|"
                r"save|set|stream|validate)\w*\b",
                requirement_text,
                flags=re.IGNORECASE,
            )
        }
        allowed_actions = requested_actions | {"call", "execute"}
        all_calls_present = all(
            any(
                actual == expected.casefold()
                or actual.endswith(
                    "." + ".".join(expected.split(".")[-2:]).casefold()
                )
                for actual in generated_call_paths
            )
            for expected in requested_paths
        )
        if not all_calls_present or not semantic_actions <= allowed_actions:
            unresolved_rows.append(row)
    return unresolved_rows


def _deterministically_proven_quality_requirement_ids(
    implementation_plan: Mapping[str, Any],
    requirement_ledger: Sequence[Mapping[str, Any]],
) -> set[str]:
    """Return approved quality-only clauses covered by deterministic gates.

    This intentionally trusts only the planner's explicit ``quality`` role.
    Behavioral, structural, and unclassified clauses remain eligible for
    independent semantic review.
    """

    quality_ids = {
        str(requirement.get("id") or requirement.get("requirement_id") or "")
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        for requirement in chunk.get("requirements") or []
        if isinstance(requirement, Mapping)
        and str(requirement.get("semantic_role") or "").casefold() == "quality"
    }
    ledger_ids = {
        str(row.get("id") or row.get("requirement_id") or "")
        for row in requirement_ledger
        if isinstance(row, Mapping)
    }
    return (quality_ids & ledger_ids) - {""}


def _production_evidence_candidate_is_admissible(
    candidate: Mapping[str, Any],
    requirement_rows: Sequence[Mapping[str, Any]],
) -> bool:
    """Return whether evidence may authorize a production implementation call."""

    name = str(candidate.get("name") or "")
    path = str(candidate.get("path") or "").replace("\\", "/")
    kind = str(candidate.get("kind") or "").casefold()
    provider = str(candidate.get("provider") or "").casefold()
    requirement_text = " ".join(
        str(row.get("text") or row.get("requirement") or "")
        for row in requirement_rows
    ).casefold()
    normalized_identity = f"{name} {path} {kind} {provider}".casefold()
    direct_unreal_request = bool(re.search(
        r"\bimport\s+unreal\b|\bunreal\.[A-Za-z_]",
        requirement_text,
    ))
    if direct_unreal_request:
        unreal_native = name.casefold().startswith("unreal.") or (
            "unreal_capability_graph" in provider
            and "unreal" in normalized_identity
        )
        unreal_internal = bool(re.search(
            r"\b(?:adapter|bridge|service)\b",
            requirement_text,
        )) and (
            name.casefold().startswith("tech_connector.bridges.unreal.")
            or name.casefold().startswith("tech_connector.services.unreal.")
        )
        if not (unreal_native or unreal_internal):
            return False
    prohibited_terms = {
        token.casefold()
        for pattern in (
            r"\bwithout\s+([A-Za-z_][A-Za-z0-9_]*)",
            r"\brather\s+than\s+([A-Za-z_][A-Za-z0-9_]*)",
            r"\binstead\s+of\s+([A-Za-z_][A-Za-z0-9_]*)",
            r"\bdo\s+not\s+([A-Za-z_][A-Za-z0-9_]*)",
            r"\bmust\s+not\s+([A-Za-z_][A-Za-z0-9_]*)",
        )
        for token in re.findall(
            pattern,
            requirement_text,
            flags=re.IGNORECASE,
        )
    }
    candidate_leaf_terms = {
        token.casefold()
        for token in re.findall(
            r"[A-Za-z][A-Za-z0-9]*",
            name.rsplit(".", 1)[-1].replace("_", " "),
        )
        if len(token) >= 3
    }
    if any(
        candidate_term == prohibited_term
        or (
            min(len(candidate_term), len(prohibited_term)) >= 5
            and candidate_term[:6] == prohibited_term[:6]
        )
        for candidate_term in candidate_leaf_terms
        for prohibited_term in prohibited_terms
    ):
        return False
    non_authorizing_markers = (
        "/tests/",
        "/test/",
        "/examples/",
        "/example/",
        "/benchmarks/",
        "/benchmark/",
        "/fixtures/",
        "/fixture/",
        ".tests.",
        ".test.",
        ".examples.",
        ".example.",
        "testcase",
    )
    if (
        kind in {"test", "test_method", "fixture", "example"}
        or name.rsplit(".", 1)[-1].startswith("test_")
        or any(marker in normalized_identity for marker in non_authorizing_markers)
    ):
        return False
    internal_only = bool(re.search(
        r"\b(?:internal|adapter|bridge)\b.*\b(?:capability|callable|api)\b"
        r"|\buse\s+(?:an?\s+)?existing\s+internal\b"
        r"|\brather\s+than\s+import(?:ing)?\b",
        requirement_text,
    ))
    if internal_only and (
        "/site-packages/" in path.casefold()
        or "/.venv/" in path.casefold()
        or provider in {
            "installed_package",
            "installed_package_stub",
            "official_public_api",
        }
    ):
        return False
    return True


def _requirement_owner_paths(
    implementation_plan: dict[str, Any],
    requirement_id: str,
) -> set[str]:
    """Return normalized generated-file owners for one approved requirement."""

    paths: set[str] = set()
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, dict):
            continue
        owned_ids = {
            str(value)
            for value in chunk.get("requirement_ids") or []
            if str(value)
        }
        owned_ids.update(
            str(item.get("requirement_id") or "")
            for key in ("implementation_mechanics", "validation_cases")
            for item in chunk.get(key) or []
            if isinstance(item, dict)
        )
        if requirement_id not in owned_ids:
            continue
        path = str(chunk.get("path") or chunk.get("file") or "")
        if path:
            paths.add(path.replace("\\", "/").casefold())
    return paths


def _requirement_source_hash(
    requirement_id: str,
    *,
    implementation_plan: dict[str, Any],
    generated_files: list[tuple[str, str, str]],
) -> str:
    """Bind reviews to this requirement, its approved plan and dependent sources."""
    from tech_connector.services.project_edit_truth_service import _behavior_scope

    owner_paths = _requirement_owner_paths(
        implementation_plan,
        requirement_id,
    )
    selected = [
        [path, source]
        for path, _original, source in generated_files
        if not owner_paths
        or any(
            path.replace("\\", "/").casefold().endswith(owner_path)
            or Path(path).name.casefold() == Path(owner_path).name.casefold()
            for owner_path in owner_paths
        )
    ]
    if not selected:
        selected = [
            [path, source] for path, _original, source in generated_files
        ]
    from tech_connector.services.repair_dependency_order_service import expand_proof_dependency_paths
    dependency_paths = expand_proof_dependency_paths(generated_files,{path for path,_ in selected})
    selected = [[path,source] for path,_original,source in generated_files if path in dependency_paths]
    return _checkpoint_hash({
        "semantic_proof_contract": "source-and-plan-v9",
        "requirement": requirement_id,
        "scope": _behavior_scope(implementation_plan),
        "owned_source": selected,
    })


def _generated_files_for_requirements(
    requirement_rows: list[dict[str, str]],
    *,
    implementation_plan: dict[str, Any],
    generated_files: list[tuple[str, str, str]],
) -> list[tuple[str, str, str]]:
    """Return the smallest proven file set owning the supplied requirements."""

    owner_paths: set[str] = set()
    for row in requirement_rows:
        requirement_id = str(
            row.get("id") or row.get("requirement_id") or ""
        )
        paths = _requirement_owner_paths(
            implementation_plan,
            requirement_id,
        )
        if not paths:
            return generated_files
        owner_paths.update(paths)
    selected = [
        item
        for item in generated_files
        if any(
            item[0].replace("\\", "/").casefold().endswith(owner_path)
            or Path(item[0]).name.casefold() == Path(owner_path).name.casefold()
            for owner_path in owner_paths
        )
    ]
    return selected or generated_files


def _clean_final_review_requirement_ids(
    response: str,
    requirement_ledger: list[dict[str, str]],
) -> set[str]:
    """Return requirement IDs with one grounded, fully met review row."""

    text = str(response or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    else:
        object_match = re.search(r"\{.*\}", text, re.DOTALL)
        if object_match:
            text = object_match.group(0)
    try:
        payload = json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        return set()
    if not isinstance(payload, dict):
        return set()
    ledger = {
        str(row.get("id") or row.get("requirement_id") or ""): str(
            row.get("text")
            or row.get("requirement")
            or row.get("description")
            or ""
        )
        for row in requirement_ledger
    }
    issue_ids = {
        str(
            issue.get("requirement_id")
            or (next(iter(ledger)) if len(ledger) == 1 else "")
        )
        for issue in payload.get("issues") or []
        if isinstance(issue, dict)
    }
    rows_by_id: dict[str, list[dict[str, Any]]] = {}
    for row in payload.get("coverage") or []:
        if not isinstance(row, dict):
            continue
        requirement_id = str(row.get("requirement_id") or "")
        if requirement_id in ledger:
            rows_by_id.setdefault(requirement_id, []).append(row)
    clean: set[str] = set()
    for requirement_id, rows in rows_by_id.items():
        if len(rows) != 1 or requirement_id in issue_ids:
            continue
        checks = rows[0].get("checks") or rows[0].get("obligations")
        if not isinstance(checks, list) or not checks:
            continue
        if all(
            isinstance(check, dict)
            and str(check.get("verdict") or "").casefold() == "met"
            and len(str(check.get("evidence") or "").strip()) >= 8
            for check in checks
        ):
            clean.add(requirement_id)
    return clean


def _find_reviewed_callable(
    source: str, callable_name: str,
) -> tuple[ast.Module | None, ast.FunctionDef | ast.AsyncFunctionDef | None]:
    """Find the first matching function in traversal order and retain its module for class checks."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None, None
    function = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == callable_name
        ),
        None,
    )
    return tree, function


def _parse_final_requirement_review(
    response: str,
    *,
    requirement_ledger: list[dict[str, str]],
    generated_files: list[tuple[str, str, str]],
) -> list[str]:
    """Convert final-review JSON into focused, repairable validation evidence."""

    text = str(response or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    else:
        object_match = re.search(r"\{.*\}", text, re.DOTALL)
        if object_match:
            text = object_match.group(0)
    try:
        payload = json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        return [
            "Final requirement review was not valid JSON; rerun it before "
            "declaring the package production-ready."
        ]
    raw_issues = payload.get("issues") if isinstance(payload, dict) else None
    if not isinstance(raw_issues, list):
        return ["Final requirement review omitted its required issues list."]
    ledger = {
        str(item.get("id") or item.get("requirement_id") or ""): str(
            item.get("text")
            or item.get("requirement")
            or item.get("description")
            or ""
        )
        for item in requirement_ledger
        if str(item.get("id") or item.get("requirement_id") or "")
    }
    from tech_connector.services.quality_presence_audit_service import quality_presence_conflicts
    presence_conflicts=quality_presence_conflicts(payload,requirement_ledger,generated_files)
    if presence_conflicts:return presence_conflicts
    raw_coverage = payload.get("coverage") if isinstance(payload, dict) else None
    coverage_owner_by_id = {
        str(row.get("requirement_id") or ""): str(row.get("owner") or "").strip()
        for row in raw_coverage or []
        if isinstance(row, dict)
        and str(row.get("requirement_id") or "") in ledger
        and str(row.get("owner") or "").strip()
    }
    issues: list[Any] = []
    for raw_issue in raw_issues:
        if not isinstance(raw_issue, dict):
            issues.append(raw_issue)
            continue
        issue = dict(raw_issue)
        requirement_id = str(issue.get("requirement_id") or "").strip()
        if not requirement_id and len(ledger) == 1:
            requirement_id = next(iter(ledger))
            issue["requirement_id"] = requirement_id
        if requirement_id and not str(issue.get("owner") or "").strip():
            coverage_owner = coverage_owner_by_id.get(requirement_id, "")
            if coverage_owner:
                issue["owner"] = coverage_owner
        issues.append(issue)
    generated_source = "\n".join(
        source for _path, _original, source in generated_files
    ).casefold()

    def matching_owner_sources(owner: str) -> list[tuple[str, str]]:
        """Resolve colon-path and dotted reviewer owners to generated source.

        :param owner: reviewer owner such as ``file.py:Class.method`` or a
            dotted ``package.module.Class.method`` name
        :return: pairs containing matching source and the local owner symbol
        """

        raw_owner = str(owner or "").strip()
        if not raw_owner:
            return []
        normalized_owner = raw_owner.replace("\\", "/")
        python_separator = normalized_owner.casefold().rfind(".py:")
        declared_path = ""
        declared_symbol = ""
        if python_separator >= 0:
            declared_path = normalized_owner[:python_separator + 3]
            declared_symbol = normalized_owner[python_separator + 4:]

        matches: list[tuple[str, str]] = []
        for path, _original, source in generated_files:
            normalized_path = str(path).replace("\\", "/")
            if declared_path:
                if not (
                    Path(normalized_path).name.casefold()
                    == Path(declared_path).name.casefold()
                    or normalized_path.casefold().endswith(
                        declared_path.casefold()
                    )
                ):
                    continue
                matches.append((source, declared_symbol))
                continue

            module_parts = Path(normalized_path).with_suffix("").parts
            module_candidates = [
                ".".join(module_parts[index:]).casefold()
                for index in range(len(module_parts))
                if module_parts[index]
                and module_parts[index] not in {"/", "\\"}
            ]
            owner_lower = raw_owner.casefold()
            matching_modules = [
                module
                for module in module_candidates
                if owner_lower == module or owner_lower.startswith(module + ".")
            ]
            if not matching_modules:
                continue
            module = max(matching_modules, key=len)
            symbol = raw_owner[len(module):].lstrip(".")
            matches.append((source, symbol))
        return matches

    def code_evidence_belongs_to_owner(owner: str, evidence: str) -> bool:
        """Reject a quoted code line borrowed from a sibling declaration."""

        quoted_line = evidence.strip().strip("`")
        if not re.match(r"^(?:return|raise|if|for|while|with|await)\s+", quoted_line):
            return True
        matches = matching_owner_sources(owner)
        if not matches:
            return True  # Other owner checks handle unresolved reviewer names.
        for source, symbol in matches:
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            if symbol in {"", "<module>"}:
                owner_source = source
            else:
                nodes: list[ast.AST] = list(tree.body)
                owner_node: ast.AST | None = None
                for part in symbol.split("."):
                    owner_node = next(
                        (
                            node for node in nodes
                            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                            and node.name == part
                        ),
                        None,
                    )
                    if owner_node is None:
                        break
                    nodes = list(owner_node.body) if isinstance(owner_node, ast.ClassDef) else []
                if owner_node is None:
                    continue
                owner_source = ast.get_source_segment(source, owner_node) or ""
            if quoted_line in owner_source:
                return True
        return False

    def review_premise_is_refuted(
        owner: str,
        requirement_text: str,
        evidence_text: str,
        repair_text: str,
    ) -> bool:
        """Reject narrow reviewer claims contradicted by executable owner code."""

        requirement_lower = requirement_text.casefold()
        evidence_lower = evidence_text.casefold()
        repair_lower = repair_text.casefold()
        if (
            ("in project order" in requirement_lower or "in input order" in requirement_lower)
            and "does not sort" in evidence_lower
            and "sort" in repair_lower
            and "sorted" not in requirement_lower
        ):
            # Sorting would violate an input/project-order contract. A separate
            # concrete ordering defect remains reportable.
            return True
        claims_no_none_branch = bool(
            "none" in evidence_lower
            and ("no branch" in evidence_lower or "does not have a branch" in evidence_lower)
        )
        claims_list_return = "returns a list" in evidence_lower
        if not (claims_no_none_branch or claims_list_return):
            return False
        for source, symbol in matching_owner_sources(owner):
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            nodes = list(tree.body)
            owner_node: ast.AST | None = None
            for part in symbol.split("."):
                owner_node = next(
                    (
                        node for node in nodes
                        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name == part
                    ),
                    None,
                )
                if owner_node is None:
                    break
                nodes = list(owner_node.body) if isinstance(owner_node, ast.ClassDef) else []
            if not isinstance(owner_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            local_nodes: list[ast.AST] = []
            pending = [owner_node]
            while pending:
                node = pending.pop()
                local_nodes.append(node)
                pending.extend(
                    child for child in ast.iter_child_nodes(node)
                    if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                )
            if claims_no_none_branch and any(
                isinstance(node, ast.Compare)
                and any(isinstance(value, ast.Constant) and value.value is None
                        for value in [node.left, *node.comparators])
                and any(isinstance(op, (ast.Is, ast.IsNot)) for op in node.ops)
                for node in local_nodes
            ):
                return True
            returns = [node for node in local_nodes if isinstance(node, ast.Return)]
            if claims_list_return and returns and all(
                isinstance(node.value, ast.Tuple)
                or isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id == "tuple"
                for node in returns
            ):
                return True
        return False

    def worker_wiring_is_already_proven(
        owner: str,
        requirement_text: str,
        evidence_text: str,
        repair_text: str,
    ) -> bool:
        claim = " ".join(
            (requirement_text, evidence_text, repair_text)
        ).casefold()
        if not (
            re.search(r"\b(?:background|thread|worker)\b", claim)
            and re.search(r"\b(?:connect|signal|start|off[- ]?ui)\b", claim)
        ):
            return False
        for source, owner_symbol in matching_owner_sources(owner):
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            class_name = owner_symbol.split(".", 1)[0]
            class_node = next(
                (
                    node
                    for node in tree.body
                    if isinstance(node, ast.ClassDef)
                    and node.name == class_name
                ),
                None,
            )
            if class_node is None:
                continue
            helper_names = {
                node.name
                for node in tree.body
                if isinstance(node, ast.ClassDef)
                and any(
                    (
                        isinstance(base, ast.Name)
                        and base.id in {"QThread", "QRunnable"}
                    )
                    or (
                        isinstance(base, ast.Attribute)
                        and base.attr in {"QThread", "QRunnable"}
                    )
                    for base in node.bases
                )
            }
            worker_attributes = {
                target.attr
                for assignment in ast.walk(class_node)
                if isinstance(assignment, (ast.Assign, ast.AnnAssign))
                and isinstance(assignment.value, ast.Call)
                and (
                    (
                        isinstance(assignment.value.func, ast.Name)
                        and assignment.value.func.id in helper_names
                    )
                    or (
                        isinstance(assignment.value.func, ast.Attribute)
                        and assignment.value.func.attr in helper_names
                    )
                )
                for target in (
                    assignment.targets
                    if isinstance(assignment, ast.Assign)
                    else [assignment.target]
                )
                if isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
            }
            connected_signals = {
                call.func.value.attr.casefold()
                for call in ast.walk(class_node)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "connect"
                and isinstance(call.func.value, ast.Attribute)
                and isinstance(call.func.value.value, ast.Attribute)
                and isinstance(call.func.value.value.value, ast.Name)
                and call.func.value.value.value.id == "self"
                and call.func.value.value.attr in worker_attributes
            }
            has_start = any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "start"
                and isinstance(call.func.value, ast.Attribute)
                and isinstance(call.func.value.value, ast.Name)
                and call.func.value.value.id == "self"
                and call.func.value.attr in worker_attributes
                for call in ast.walk(class_node)
            )
            requested_signals = {
                signal
                for signal in ("result", "error", "progress", "finished")
                if re.search(rf"\b{signal}\b", claim)
            }
            if (
                helper_names
                and worker_attributes
                and has_start
                and requested_signals.issubset(connected_signals)
            ):
                return True
        return False

    def explicit_result_contract_is_already_proven(
        owner: str,
        requirement_text: str,
    ) -> bool:
        """Return whether executable source disproves a result-contract issue.

        :param owner: Reviewer-supplied file and callable owner.
        :param requirement_text: Authoritative requirement clause.
        :return: True when the exact result behavior is structurally proven.
        """

        lowered_requirement = requirement_text.casefold()
        requires_resolved_path = "return a resolved path" in lowered_requirement
        requires_none_only = "only none as a missing result" in lowered_requirement
        requires_envelope = all(
            phrase in lowered_requirement
            for phrase in (
                "explicit 'ok' field",
                "exactly ok, value, and error keys",
                "defaulting missing value to none",
                "missing error to an empty string",
            )
        )
        if not (requires_resolved_path or requires_none_only or requires_envelope):
            return False
        for source, owner_symbol in matching_owner_sources(owner):
            callable_name = owner_symbol.rsplit(".", 1)[-1]
            tree, function = _find_reviewed_callable(source, callable_name)
            if function is None:
                continue
            arguments = [*function.args.posonlyargs, *function.args.args]
            payload = next(
                (
                    argument.arg
                    for argument in arguments
                    if argument.arg not in {"self", "cls"}
                ),
                "",
            )
            if not payload:
                continue
            resolved_path_proven = not requires_resolved_path
            if requires_resolved_path:
                for returned in (
                    node for node in ast.walk(function) if isinstance(node, ast.Return)
                ):
                    if (
                        isinstance(returned.value, ast.Call)
                        and isinstance(returned.value.func, ast.Attribute)
                        and returned.value.func.attr == "resolve"
                    ):
                        resolved_path_proven = True
                        break
                    if not isinstance(returned.value, ast.Name):
                        continue
                    returned_name = returned.value.id
                    resolved_path_proven = any(
                        isinstance(assignment, (ast.Assign, ast.AnnAssign))
                        and getattr(assignment, "lineno", 0)
                        < getattr(returned, "lineno", 0)
                        and any(
                            isinstance(target, ast.Name)
                            and target.id == returned_name
                            for target in (
                                assignment.targets
                                if isinstance(assignment, ast.Assign)
                                else [assignment.target]
                            )
                        )
                        and isinstance(assignment.value, ast.Call)
                        and isinstance(assignment.value.func, ast.Attribute)
                        and assignment.value.func.attr == "resolve"
                        for assignment in ast.walk(function)
                    )
                    if resolved_path_proven:
                        break
            none_only_proven = not requires_none_only or any(
                isinstance(branch.test, ast.Compare)
                and isinstance(branch.test.left, ast.Name)
                and branch.test.left.id == payload
                and len(branch.test.ops) == 1
                and isinstance(branch.test.ops[0], ast.Is)
                and len(branch.test.comparators) == 1
                and isinstance(branch.test.comparators[0], ast.Constant)
                and branch.test.comparators[0].value is None
                for branch in ast.walk(function)
                if isinstance(branch, ast.If)
            )
            envelope_proven = not requires_envelope
            for branch in (
                node for node in ast.walk(function) if isinstance(node, ast.If)
            ):
                if not requires_envelope:
                    break
                has_ok_guard = any(
                    isinstance(comparison, ast.Compare)
                    and isinstance(comparison.left, ast.Constant)
                    and comparison.left.value == "ok"
                    and any(isinstance(operation, ast.In) for operation in comparison.ops)
                    and any(
                        isinstance(comparator, ast.Name)
                        and comparator.id == payload
                        for comparator in comparison.comparators
                    )
                    for comparison in ast.walk(branch.test)
                )
                returned = next(
                    (
                        statement.value
                        for statement in branch.body
                        if isinstance(statement, ast.Return)
                        and isinstance(statement.value, ast.Dict)
                    ),
                    None,
                )
                if not has_ok_guard or returned is None:
                    continue
                has_mapping_guard = any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "isinstance"
                    and len(call.args) >= 2
                    and isinstance(call.args[0], ast.Name)
                    and call.args[0].id == payload
                    for call in ast.walk(branch.test)
                )
                if not has_mapping_guard:
                    continue
                keyed_values = {
                    str(key.value): value
                    for key, value in zip(returned.keys, returned.values)
                    if isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                }
                if set(keyed_values) != {"ok", "value", "error"}:
                    continue

                def mapping_get_default(
                    expression: ast.AST,
                    key: str,
                    default: object,
                ) -> bool:
                    return bool(
                        isinstance(expression, ast.Call)
                        and isinstance(expression.func, ast.Attribute)
                        and isinstance(expression.func.value, ast.Name)
                        and expression.func.value.id == payload
                        and expression.func.attr == "get"
                        and expression.args
                        and isinstance(expression.args[0], ast.Constant)
                        and expression.args[0].value == key
                        and (
                            len(expression.args) == 1
                            and default is None
                            or len(expression.args) >= 2
                            and isinstance(expression.args[1], ast.Constant)
                            and expression.args[1].value == default
                        )
                    )

                if mapping_get_default(
                    keyed_values["value"], "value", None
                ) and mapping_get_default(
                    keyed_values["error"], "error", ""
                ):
                    envelope_proven = True
                    break
            if resolved_path_proven and none_only_proven and envelope_proven:
                return True
        return False

    def explicit_docstring_contract_is_already_proven(
        owner: str,
        requirement_text: str,
    ) -> bool:
        """Return whether source proves an explicit typed-docstring contract.

        :param owner: reviewer-supplied file and callable owner
        :param requirement_text: authoritative requirement clause
        :return: whether annotations and requested fields are present
        """

        lowered_requirement = requirement_text.casefold()
        if "docstring" not in lowered_requirement:
            return False
        for source, owner_symbol in matching_owner_sources(owner):
            callable_name = owner_symbol.rsplit(".", 1)[-1]
            tree, function = _find_reviewed_callable(source, callable_name)
            if function is None:
                continue
            parameters = [
                argument
                for argument in [
                    *function.args.posonlyargs,
                    *function.args.args,
                    *function.args.kwonlyargs,
                ]
                if argument.arg not in {"self", "cls"}
            ]
            if "type hint" in lowered_requirement and (
                function.returns is None
                or any(argument.annotation is None for argument in parameters)
            ):
                continue
            docstring = ast.get_docstring(function, clean=False) or ""
            if not docstring.strip():
                continue
            if "restructuredtext fields" in lowered_requirement and not all(
                field in docstring
                for field in [
                    *(f":param {argument.arg}:" for argument in parameters),
                    ":return:",
                ]
            ):
                continue
            return True
        return False

    def explicit_command_registry_contract_is_already_proven(
        owner: str,
        requirement_text: str,
    ) -> bool:
        """Reject registry findings contradicted by the exact return expression.

        :param owner: reviewer-supplied file and callable owner
        :param requirement_text: authoritative requirement clause
        :return: whether the registry return contract is structurally proven
        """

        lowered_requirement = requirement_text.casefold()
        proves_handler = "return the handler" in lowered_requirement
        proves_listing = (
            "list_commands" in lowered_requirement
            and "sorted canonical names only" in lowered_requirement
        )
        proves_normalization = (
            "normalize names with strip and casefold" in lowered_requirement
        )
        if not (proves_handler or proves_listing or proves_normalization):
            return False
        for source, owner_symbol in matching_owner_sources(owner):
            callable_name = owner_symbol.rsplit(".", 1)[-1]
            if proves_handler and callable_name != "resolve":
                continue
            if proves_listing and callable_name != "list_commands":
                continue
            if proves_normalization and callable_name != "register":
                continue
            tree, function = _find_reviewed_callable(source, callable_name)
            if function is None:
                continue
            if proves_normalization:
                class_name = owner_symbol.split(".", 1)[0]
                class_node = next(
                    (
                        node
                        for node in tree.body
                        if isinstance(node, ast.ClassDef)
                        and node.name == class_name
                    ),
                    None,
                )
                normalizer = next(
                    (
                        node
                        for node in class_node.body
                        if isinstance(
                            node,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and node.name == "_normalize"
                    ),
                    None,
                ) if class_node is not None else None
                normalized_arguments = {
                    argument.id
                    for call in ast.walk(function)
                    if isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "_normalize"
                    for argument in call.args
                    if isinstance(argument, ast.Name)
                }
                has_strip_casefold = bool(
                    normalizer is not None
                    and any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "casefold"
                        and isinstance(call.func.value, ast.Call)
                        and isinstance(call.func.value.func, ast.Attribute)
                        and call.func.value.func.attr == "strip"
                        for call in ast.walk(normalizer)
                    )
                )
                if has_strip_casefold and "name" in normalized_arguments:
                    return True
            returns = [
                node.value
                for node in ast.walk(function)
                if isinstance(node, ast.Return) and node.value is not None
            ]
            if proves_handler and any(
                isinstance(value, ast.Subscript)
                and isinstance(value.value, ast.Attribute)
                and isinstance(value.value.value, ast.Name)
                and value.value.value.id == "self"
                and value.value.attr in {"commands", "_commands"}
                for value in returns
            ):
                return True
            if proves_listing and any(
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id == "sorted"
                and value.args
                and (
                    isinstance(value.args[0], ast.Attribute)
                    and isinstance(value.args[0].value, ast.Name)
                    and value.args[0].value.id == "self"
                    and value.args[0].attr in {"commands", "_commands"}
                    or isinstance(value.args[0], ast.Call)
                    and isinstance(value.args[0].func, ast.Attribute)
                    and value.args[0].func.attr == "keys"
                    and isinstance(value.args[0].func.value, ast.Attribute)
                    and isinstance(value.args[0].func.value.value, ast.Name)
                    and value.args[0].func.value.value.id == "self"
                    and value.args[0].func.value.attr in {"commands", "_commands"}
                )
                for value in returns
            ):
                return True
        return False

    def explicit_asset_operation_contract_is_already_proven(
        owner: str,
        requirement_text: str,
    ) -> bool:
        """Prove explicit asset-pipeline clauses across their real owners.

        :param owner: reviewer-supplied operation owner
        :param requirement_text: authoritative operation requirement
        :return: whether generated source structurally proves the clause
        """

        lowered = requirement_text.casefold()
        sources = {
            Path(path).name: source
            for path, _original, source in generated_files
        }
        operation_source = sources.get("operations.py", "")
        planner_source = sources.get("planner.py", "")
        wrapper_source = sources.get("wrappers.py", "")
        executor_source = sources.get("executor.py", "")
        try:
            normalized_operation_source = ast.unparse(
                ast.parse(operation_source)
            ) if operation_source else ""
        except SyntaxError:
            normalized_operation_source = ""
        if "operations['asset.configure']" in lowered:
            return bool(normalized_operation_source) and all(
                token in normalized_operation_source
                for token in (
                    "connector.game_engine.wrappers.configure_asset",
                    "('asset_path', 'value')",
                    "{'save': True}",
                )
            )
        if "plan_asset_configuration must return a fresh request" in lowered:
            if not planner_source:
                return False
            try:
                tree = ast.parse(planner_source)
            except SyntaxError:
                return False
            function = next(
                (
                    node
                    for node in tree.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == "plan_asset_configuration"
                ),
                None,
            )
            return bool(
                function is not None
                and "json.dumps" not in ast.unparse(function)
                and all(
                    repr(key) in ast.unparse(function)
                    for key in ("operation", "params", "asset_path", "value", "save")
                )
            )
        if "report all missing or unexpected parameter names" in lowered:
            return bool(normalized_operation_source) and all(
                token in normalized_operation_source
                for token in (
                    "missing = sorted",
                    "unexpected = sorted",
                    "raise TypeError",
                )
            )
        if "registered wrapper rather than a native host method" in lowered:
            return bool(executor_source) and all(
                token in executor_source
                for token in (
                    "build_operation_call",
                    "importlib.import_module",
                )
            ) and "host_api" not in executor_source
        if "json-serialize value exactly once" in lowered:
            return bool(wrapper_source) and bool(
                "isinstance(asset_path, str)" in wrapper_source
                and ".strip()" in wrapper_source
                and wrapper_source.count("json.dumps(value)") == 1
                and "bool(save)" in wrapper_source
                and "host_api.NativeLibrary.configure_asset" in wrapper_source
            )
        if "preserve native return values including falsey ones" in lowered:
            return bool(wrapper_source) and bool(
                re.search(
                    r"return\s+host_api\.NativeLibrary\.configure_asset\s*\(",
                    wrapper_source,
                )
            )
        return False

    errors: list[str] = []
    coverage = raw_coverage
    if not isinstance(coverage, list):
        errors.append(
            "Final requirement review omitted per-requirement coverage evidence."
        )
        coverage = []
    coverage_by_id: dict[str, list[dict[str, Any]]] = {}
    for row in coverage:
        if not isinstance(row, dict):
            continue
        requirement_id = str(row.get("requirement_id") or "").strip()
        if requirement_id in ledger:
            coverage_by_id.setdefault(requirement_id, []).append(row)
    missing_coverage = sorted(set(ledger) - set(coverage_by_id))
    if missing_coverage:
        errors.append(
            "Final requirement review did not inspect requirement IDs: "
            + ", ".join(missing_coverage)
        )
    for requirement_id, rows in coverage_by_id.items():
        requirement_text = ledger[requirement_id]
        for row in rows:
            checks = row.get("checks") or row.get("obligations")
            if not isinstance(checks, list) or not checks:
                errors.append(
                    f"Final requirement review supplied no obligation evidence for "
                    f"{requirement_id}."
                )
                continue
            for check in checks:
                if not isinstance(check, dict):
                    errors.append(
                        f"Final requirement review supplied malformed obligation "
                        f"evidence for {requirement_id}."
                    )
                    continue
                verdict = str(check.get("verdict") or "").strip().lower()
                evidence_text = str(check.get("evidence") or "").strip()
                if (
                    verdict not in {"met", "unmet"}
                    or len(evidence_text) < 8
                ):
                    errors.append(
                        f"Final requirement review supplied ungrounded obligation "
                        f"evidence for {requirement_id}."
                    )
                if verdict == "unmet" and not any(
                    isinstance(issue, dict)
                    and str(issue.get("requirement_id") or "").strip()
                    == requirement_id
                    for issue in issues
                ):
                    errors.append(
                        f"Final requirement review marked {requirement_id} unmet "
                        "without a repairable issue."
                    )
                owner = str(
                    check.get("owner") or row.get("owner") or ""
                ).strip()
                result_contract_requirement = any(
                    phrase in requirement_text.casefold()
                    for phrase in (
                        "only none as a missing result",
                        "explicit 'ok' field",
                        "return a resolved path",
                    )
                )
                if (
                    verdict == "met"
                    and owner
                    and result_contract_requirement
                    and not explicit_result_contract_is_already_proven(
                        owner,
                        requirement_text,
                    )
                ):
                    errors.append(
                        f"Final requirement review [implementation] {owner}: unmet "
                        f"{requirement_id} '{requirement_text}'. Evidence: "
                        "deterministic source inspection could not prove the "
                        "declared result contract. Smallest repair: implement the "
                        "authoritative result branches exactly."
                    )
    def clear_preserves_persistent_sequence(owner: str) -> bool:
        """Refute a clear/reset claim when only retained events are cleared."""

        if not owner.endswith(".clear"):
            return False
        for source, symbol in matching_owner_sources(owner):
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            class_name = symbol.split(".", 1)[0]
            class_node = next(
                (node for node in tree.body
                 if isinstance(node, ast.ClassDef) and node.name == class_name),
                None,
            )
            if class_node is None:
                continue
            methods = {
                node.name: node for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            append = methods.get("append")
            clear = methods.get("clear")
            if append is None or clear is None:
                continue
            persistent = {
                node.attr for node in ast.walk(append)
                if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
                and isinstance(node.ctx, ast.Store)
                and any(token in node.attr.casefold()
                        for token in ("sequence", "counter", "next", "_id", "id"))
            }
            if not persistent:
                continue
            if any(
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
                and isinstance(node.ctx, ast.Store)
                and node.attr in persistent
                for node in ast.walk(clear)
            ):
                continue
            if any(
                isinstance(node, ast.Call)
                and not (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Attribute)
                    and isinstance(node.func.value.value, ast.Name)
                    and node.func.value.value.id == "self"
                    and node.func.value.attr == "events"
                    and node.func.attr == "clear"
                )
                for node in ast.walk(clear)
            ):
                continue
            return True
        return False

    for issue in issues:
        if not isinstance(issue, dict):
            continue
        requirement_id = str(issue.get("requirement_id") or "").strip()
        authoritative_requirement = ledger.get(requirement_id, "")
        if not authoritative_requirement:
            continue
        owner = str(issue.get("owner") or "").strip()
        evidence_text = str(issue.get("evidence") or "").strip()
        repair = str(issue.get("repair") or "").strip()
        category = str(issue.get("category") or "implementation").strip()
        missing_observable = str(
            issue.get("missing_observable") or ""
        ).strip()
        if (
            category == "implementation"
            and re.search(r"\b(?:add|write)\s+(?:a\s+)?(?:comment|docstring)\b", repair, re.I)
            and not re.search(r"\b(?:comment|docstring|documentation)\b", authoritative_requirement, re.I)
        ):
            # A requested behavior cannot be repaired by commentary alone.
            continue
        if (
            category == "implementation"
            and "without reusing sequence" in authoritative_requirement.casefold()
            and clear_preserves_persistent_sequence(owner)
        ):
            continue
        if (
            not owner
            or not evidence_text
            or category not in {
                "implementation",
                "api",
                "wiring",
                "validation",
                "callback",
                "test_coverage",
            }
            or not missing_observable
            or missing_observable.casefold()
            not in authoritative_requirement.casefold()
        ):
            continue
        if (
            category == "test_coverage"
            and not re.search(
                r"\b(?:assert(?:ion|s|ed|ing)?|check(?:s|ed|ing)?|"
                r"proof|prove[sd]?|self[-_ ]?test|test(?:s|ed|ing)?|"
                r"validat(?:e|es|ed|ing|ion))\b",
                authoritative_requirement,
                flags=re.IGNORECASE,
            )
        ):
            continue
        owner_leaf = owner.rsplit(":", 1)[-1].rsplit(".", 1)[-1].strip()
        owner_leaf_lower = owner_leaf.casefold()
        authoritative_lower = authoritative_requirement.casefold()
        if (
            owner_leaf_lower not in {"<module>", "__init__", "__main__"}
            and owner_leaf_lower not in authoritative_lower
            and re.search(
                rf"\b{re.escape(owner_leaf_lower)}\b",
                generated_source,
            )
            is None
        ):
            continue
        issue_blob = "\n".join((evidence_text, repair))
        code_identifiers = {
            token.casefold()
            for token in re.findall(
                r"`([A-Za-z_][A-Za-z0-9_.]*)`"
                r"|\b([A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]*)\b",
                issue_blob,
            )
            for token in token
            if token
        }
        if any(
            identifier not in authoritative_lower
            and re.search(
                rf"\b{re.escape(identifier)}\b",
                generated_source,
            )
            is None
            for identifier in code_identifiers
        ):
            continue
        if category in {"implementation", "validation"} and not code_evidence_belongs_to_owner(
            owner, evidence_text
        ):
            errors.append(
                "Final requirement review supplied ungrounded owner evidence for "
                f"{requirement_id}: quoted code is not in {owner}."
            )
            continue
        if worker_wiring_is_already_proven(
            owner,
            authoritative_requirement,
            evidence_text,
            repair,
        ):
            continue
        if review_premise_is_refuted(
            owner,
            authoritative_requirement,
            evidence_text,
            repair,
        ):
            continue
        if explicit_result_contract_is_already_proven(
            owner,
            authoritative_requirement,
        ):
            continue
        if explicit_docstring_contract_is_already_proven(
            owner,
            authoritative_requirement,
        ):
            continue
        if explicit_command_registry_contract_is_already_proven(
            owner,
            authoritative_requirement,
        ):
            continue
        if explicit_asset_operation_contract_is_already_proven(
            owner,
            authoritative_requirement,
        ):
            continue
        errors.append(
            f"Final requirement review [{category}] {owner}: unmet "
            f"{requirement_id} '{authoritative_requirement}'. "
            f"Evidence: {evidence_text}. Smallest repair: {repair}"
        )
    ready = bool(payload.get("ready")) if isinstance(payload, dict) else False
    if ready and errors:
        errors.append(
            "Final requirement review contradicted itself by marking a package "
            "with unmet requirements ready."
        )
    # Coverage and grounded issues are authoritative. A redundant false `ready`
    # flag cannot override complete met coverage with an empty issue list.
    return errors


def _requirement_ledger_needs_semantic_review(
    requirement_ledger: list[dict[str, str]],
) -> bool:
    """Return whether structured extraction explicitly left semantic ambiguity."""
    if not requirement_ledger:
        return True
    ids = [str(item.get("id") or "").strip() for item in requirement_ledger]
    if any(not value for value in ids) or len(ids) != len(set(ids)):
        return True
    for item in requirement_ledger:
        if not str(item.get("text") or "").strip():
            return True
        if item.get("ambiguous") is True or item.get("requires_review") is True:
            return True
        if item.get("unresolved_references"):
            return True
    return False


def _resolve_structurally_sectioned_module_requirements(
    manifest: list[dict[str, Any]],
    requirement_ledger: list[dict[str, Any]],
    unresolved_requirements: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Resolve requirements scoped by explicit backend and UI prompt sections.

    This deterministic shortcut is intentionally conservative. It activates only
    when exactly one requested production module is clearly UI-owned and exactly
    one is non-UI. Requirements outside an explicit section remain unresolved
    unless they are package-wide quality or artifact-boundary clauses.
    """

    production_rows = [
        (index, item)
        for index, item in enumerate(manifest, start=1)
        if not bool(item.get("is_test"))
    ]
    if len(production_rows) != 2:
        return [], unresolved_requirements

    def path_text(item: dict[str, Any]) -> str:
        return str(item.get("path") or item.get("absolute_path") or "").casefold()

    ui_rows = [
        row
        for row in production_rows
        if re.search(r"(?:^|[_.\\/])(?:ui|dialog|widget|window)(?:[_.\\/]|$)", path_text(row[1]))
    ]
    if len(ui_rows) != 1:
        return [], unresolved_requirements
    backend_rows = [row for row in production_rows if row != ui_rows[0]]
    if len(backend_rows) != 1:
        return [], unresolved_requirements

    def declaration_rows(
        file_index: int,
        item: dict[str, Any],
    ) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        for symbol_index, raw_symbol in enumerate(
            item.get("public_symbols") or [],
            start=1,
        ):
            if isinstance(raw_symbol, Mapping):
                name = str(
                    raw_symbol.get("qualified_name")
                    or raw_symbol.get("name")
                    or raw_symbol.get("owner")
                    or ""
                ).strip()
                kind = str(raw_symbol.get("kind") or "symbol").strip()
            else:
                name = str(raw_symbol).split("(", 1)[0].strip()
                kind = "class" if name.rsplit(".", 1)[-1][:1].isupper() else "function"
            if name:
                rows.append({
                    "id": f"D{file_index}_{symbol_index}",
                    "name": name,
                    "kind": kind,
                })
        return rows

    declarations_by_file = {
        index: declaration_rows(index, item)
        for index, item in production_rows
    }

    def default_owner(file_index: int) -> str:
        class_ids = [
            row["id"]
            for row in declarations_by_file[file_index]
            if row["kind"] == "class"
        ]
        return class_ids[0] if len(class_ids) == 1 else f"D{file_index}_MODULE"

    def mentioned_declaration_ids(file_index: int, text: str) -> list[str]:
        return [
            row["id"]
            for row in declarations_by_file[file_index]
            if re.search(
                rf"(?<![A-Za-z0-9_])"
                rf"{re.escape(row['name'].rsplit('.', 1)[-1])}"
                rf"(?![A-Za-z0-9_])",
                text,
            )
        ]

    def mentioned_file_indices(text: str) -> list[int]:
        matches: list[int] = []
        for index, item in production_rows:
            path = Path(str(item.get("path") or item.get("absolute_path") or ""))
            names = {path.name.casefold(), path.stem.casefold()}
            if any(
                name
                and re.search(
                    rf"(?<![a-z0-9_]){re.escape(name)}(?![a-z0-9_])",
                    text.casefold(),
                )
                for name in names
            ):
                matches.append(index)
        if not matches and re.search(
            r"\b(?:newly\s+created\s+|new\s+)?"
            r"(?:qt\s+|gui\s+)?ui\s+(?:production\s+)?file\b",
            text,
            flags=re.IGNORECASE,
        ):
            matches.extend(index for index, _item in ui_rows)
        if not matches and re.search(
            r"\b(?:headless\s+)?(?:backend|service|engine)\s+"
            r"(?:production\s+)?file\b",
            text,
            flags=re.IGNORECASE,
        ):
            matches.extend(index for index, _item in backend_rows)
        return matches

    def capability_owner_index(text: str) -> int:
        """Return a deterministic owner only when capability evidence is decisive."""

        lowered = text.casefold()
        ui_score = sum(
            1
            for pattern in (
                r"\b(?:ui|dialog|widget|window)\b",
                r"\b(?:buttons?|inputs?|spinboxes?|comboboxes?|"
                r"progress[_ ]?bars?|labels?|controls?)\b",
                r"\b(?:signal|slot|clicked|connect(?:ed|ion)?)\b",
                r"\b(?:qthread|qrunnable|threadpool|worker)\b",
                r"\b(?:ui|gui|main)\s+thread\b",
                r"\b__main__\b|\bshow\s*\(",
            )
            if re.search(pattern, lowered)
        )
        backend_score = sum(
            1
            for pattern in (
                r"\b(?:backend|service|engine|adapter)\b",
                r"\b(?:export|import|handoff|transfer|sync)\b",
                r"\b(?:selection|selected asset|destination)\b",
                r"\b(?:progress[_ ]?callback|return(?:ing|s|ed)?)\b",
                r"\b(?:temporary|temp)\b.*\b(?:file|path|directory|folder)\b",
            )
            if re.search(pattern, lowered)
        )
        if ui_score > backend_score and ui_score:
            return ui_index
        if backend_score > ui_score and backend_score:
            return backend_index
        return 0

    ui_index = ui_rows[0][0]
    backend_index = backend_rows[0][0]
    all_owner_ids = [
        owner_id
        for index, _item in production_rows
        for owner_id in [
            f"D{index}_MODULE",
            *[row["id"] for row in declarations_by_file[index]],
        ]
    ]
    unresolved_ids = {
        str(row.get("id") or row.get("requirement_id") or "")
        for row in unresolved_requirements
    }
    assignments: list[dict[str, Any]] = []
    resolved_ids: set[str] = set()
    active_file_index = 0

    for row in requirement_ledger:
        requirement_id = str(row.get("id") or row.get("requirement_id") or "")
        text = str(row.get("text") or row.get("requirement") or "")
        lowered = text.casefold()

        if re.search(
            r"\b(?:qt|ui|dialog|widget|window)\s+(?:production\s+)?file\s+must\b",
            lowered,
        ):
            active_file_index = ui_index
        elif re.search(
            r"\b(?:headless\s+)?(?:backend|service|engine)\s+must\b",
            lowered,
        ):
            active_file_index = backend_index

        package_wide = bool(re.search(
            r"^\s*(?:give\s+every\s+public|do\s+not\s+emit|"
            r"generate\s+only|use\s+disposable\s+validation|"
            r"do\s+not\s+report\s+completion|create\s+exactly\s+"
            r"(?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+"
            r"production\s+files?)\b",
            lowered,
        ))
        package_structure = bool(re.search(
            r"^\s*(?:create|add|build|generate|write)\b"
            r"[^.!?\n]{0,120}\b(?:package|production\s+files?)\b",
            lowered,
        ))
        module_operation = bool(re.search(
            r"\b__main__\b|\bmodule[- ]level\b|\bentry\s+point\b",
            text,
            flags=re.IGNORECASE,
        ))
        semantic_role = "entry_point" if module_operation else "behavior"
        if package_structure:
            declaration_ids = [
                f"D{index}_MODULE"
                for index, _item in production_rows
            ]
            semantic_role = "structure"
        elif package_wide:
            declaration_ids = list(all_owner_ids)
        else:
            directly_mentioned = [
                declaration_id
                for index, _item in production_rows
                for declaration_id in mentioned_declaration_ids(index, text)
            ]
            directly_mentioned_files = mentioned_file_indices(text)
            if module_operation and directly_mentioned_files:
                declaration_ids = [
                    f"D{index}_MODULE"
                    for index in directly_mentioned_files
                ]
            elif directly_mentioned:
                declaration_ids = directly_mentioned
            elif directly_mentioned_files:
                declaration_ids = [
                    default_owner(index)
                    for index in directly_mentioned_files
                ]
            else:
                inferred_file_index = capability_owner_index(text)
                declaration_ids = (
                    [
                        (
                            f"D{inferred_file_index}_MODULE"
                            if module_operation
                            else default_owner(inferred_file_index)
                        )
                    ]
                    if inferred_file_index
                    else []
                )
        if not declaration_ids and active_file_index:
            declaration_ids = mentioned_declaration_ids(active_file_index, text)
            if re.search(
                r"\b__main__\b|\bmodule[- ]level\b|\bentry\s+point\b",
                text,
                flags=re.IGNORECASE,
            ):
                declaration_ids.append(f"D{active_file_index}_MODULE")
            if not declaration_ids:
                declaration_ids = [default_owner(active_file_index)]
            declaration_ids = list(dict.fromkeys(declaration_ids))
        if not declaration_ids:
            for index, item in production_rows:
                stem = Path(str(item.get("path") or "")).stem.casefold()
                if stem and re.search(rf"(?<![a-z0-9_]){re.escape(stem)}(?![a-z0-9_])", lowered):
                    declaration_ids = (
                        mentioned_declaration_ids(index, text)
                        or [default_owner(index)]
                    )
                    break
        if not declaration_ids:
            continue

        assignments.append({
            "requirement_id": requirement_id,
            "semantic_role": semantic_role,
            "declaration_ids": declaration_ids,
            "depends_on": [],
        })
        resolved_ids.add(requirement_id)

    remaining = [
        row
        for row in unresolved_requirements
        if str(row.get("id") or row.get("requirement_id") or "") not in resolved_ids
    ]
    return assignments, remaining
