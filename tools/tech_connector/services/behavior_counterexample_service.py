"""Request-grounded adversarial obligations for generated behavior proofs."""

from __future__ import annotations

import ast
import re
from typing import Any, Mapping


def derive_counterexample_obligations(
    requirement_text: str,
    *,
    polarity: str = "",
    expected_observations: list[str] | None = None,
) -> list[dict[str, str]]:
    """Derive bounded edge cases without inventing behavior absent from the request."""

    text = " ".join(
        value.strip()
        for value in [requirement_text, *(expected_observations or [])]
        if str(value).strip()
    )
    lower = text.casefold()
    obligations: list[dict[str, str]] = []

    def add(case: str, setup: str, invariant: str) -> None:
        if case not in {row["case"] for row in obligations}:
            obligations.append(
                {"case": case, "setup": setup, "invariant": invariant}
            )

    if re.search(r"\bempty\b|\bno\s+(?:items|values|entries|records|results)\b", lower):
        add(
            "explicit_empty",
            "Exercise the explicitly named empty input or empty state separately from missing input.",
            "Assert the exact empty-case outcome stated by the requirement.",
        )
    if re.search(r"\bnone\b|\bnull\b|\bmissing\s+(?:value|input|argument)\b", lower):
        add(
            "explicit_none",
            "Exercise None independently while keeping every unrelated input valid.",
            "Assert the requirement's explicit None result or exception; do not equate None with empty.",
        )
    if re.search(r"\b(?:falsey|falsy|zero|false)\b", lower):
        add(
            "falsey_value",
            "Use the exact falsey value named by the requirement in an otherwise valid fixture.",
            "Prove it is preserved, returned, or rejected exactly as requested rather than lost to truthiness.",
        )
    if re.search(r"\b(?:tie|ties|duplicate|duplicates|stable\s+order|preserve\w*\s+order)\b", lower):
        add(
            "tie_or_duplicate",
            "Construct the smallest tie or duplicate fixture that makes ordering observable.",
            "Assert the explicitly requested stability, replacement, uniqueness, or order relation.",
        )
    if re.search(r"\b(?:unchanged|not\s+mutate|non[- ]?mutat|defensive\s+cop|detached\s+(?:copy|view))\b", lower):
        add(
            "aliasing_and_mutation",
            "Snapshot a named mutable input, call the owner, then mutate the same supplied object when defensive ownership is requested.",
            "Assert both the caller-visible input and the owner's exposed result obey the requested ownership boundary.",
        )
    if re.search(r"\b(?:repeatable|idempotent|non[- ]?destructive|does\s+not\s+consume|non[- ]?mutating\s+(?:read|lookup))\b", lower):
        add(
            "repeat_call",
            "Call the same public operation twice from the same valid state and snapshot state around both calls.",
            "Assert equal requested observations and no forbidden state consumption or mutation.",
        )
    if (
        str(polarity).casefold() == "rejection"
        or re.search(r"\b(?:reject|invalid|raises?|exception|forbid|refuse)\b", lower)
    ):
        add(
            "single_invalid_dimension",
            "Vary one explicitly invalid field or boundary at a time while every unrelated input remains valid.",
            "Assert the exact requested exception or rejection for each named invalid dimension.",
        )
    # The taxonomy itself is the bound. Do not drop an explicit rejection or
    # ownership case merely because one clause names several independent edges.
    return obligations


def attach_counterexample_obligations(
    behavior_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Attach request-grounded adversarial obligations to behavior rows."""

    attached: list[dict[str, Any]] = []
    for row in behavior_rows:
        enriched = dict(row)
        clause = str(row.get("requirement_text") or row.get("operation") or "")
        observations = list(row.get("expected_observations") or [])
        if row.get("protected_source_names"):
            names = "|".join(re.escape(name) for name in row["protected_source_names"])
            guard = re.compile(rf"\b(?:leave|keep|retain|preserve)\s+(?:the\s+)?(?:function\s+)?"
                               rf"(?:{names})\s+(?:unchanged|untouched|intact)\b", re.I)
            clause = guard.sub("", clause)
            observations = [guard.sub("", str(value)) for value in observations]
        obligations = derive_counterexample_obligations(
            clause,
            polarity=str(row.get("polarity") or ""),
            expected_observations=[
                str(value)
                for value in observations
                if str(value).strip()
            ],
        )
        if obligations:
            enriched["counterexample_obligations"] = obligations
        attached.append(enriched)
    return attached


def requirement_counterexamples(
    behavior_rows: list[Mapping[str, Any]],
) -> dict[str, list[dict[str, str]]]:
    """Group unique adversarial obligations by canonical requirement ID."""

    grouped: dict[str, list[dict[str, str]]] = {}
    for row in behavior_rows:
        requirement_id = str(row.get("requirement_id") or "")
        if not requirement_id:
            continue
        target = grouped.setdefault(requirement_id, [])
        for obligation in row.get("counterexample_obligations") or []:
            if isinstance(obligation, Mapping):
                normalized = {
                    key: str(obligation.get(key) or "")
                    for key in ("case", "setup", "invariant")
                }
                if normalized["case"] and normalized not in target:
                    target.append(normalized)
    return {key: value for key, value in grouped.items() if value}


def missing_counterexample_proofs(
    source: str,
    behavior_rows: list[Mapping[str, Any]],
) -> list[str]:
    """Reject tests missing mechanically observable adversarial proof."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    methods = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    errors: list[str] = []
    for row in behavior_rows:
        test_name = str(row.get("test_name") or "")
        method = methods.get(test_name)
        if method is None:
            continue
        nodes = list(ast.walk(method))
        calls = [node for node in nodes if isinstance(node, ast.Call)]
        call_names = [
            node.func.attr
            if isinstance(node.func, ast.Attribute)
            else node.func.id
            if isinstance(node.func, ast.Name)
            else ""
            for node in calls
        ]
        has_assertion = any(name.startswith("assert") for name in call_names)
        constants = [node.value for node in nodes if isinstance(node, ast.Constant)]
        cases = {
            str(item.get("case") or "")
            for item in row.get("counterexample_obligations") or []
            if isinstance(item, Mapping)
        }
        missing: list[str] = []
        if "explicit_none" in cases and (None not in constants or not has_assertion):
            missing.append("a direct None fixture and assertion")
        if "explicit_empty" in cases and not (
            has_assertion
            and any(
                isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict))
                and not (
                    getattr(node, "elts", None)
                    or getattr(node, "keys", None)
                )
                for node in nodes
            )
        ):
            missing.append("an explicit empty fixture and assertion")
        if "falsey_value" in cases and not (
            has_assertion and any(value in (False, 0, "") for value in constants)
        ):
            missing.append("the named falsey fixture and assertion")
        if "aliasing_and_mutation" in cases and not (
            "deepcopy" in call_names and has_assertion
        ):
            missing.append("a deepcopy snapshot and ownership assertion")
        if "single_invalid_dimension" in cases and "assertRaises" not in call_names:
            missing.append("an assertRaises proof for the explicit rejection")
        if "repeat_call" in cases:
            callable_name = str(
                (row.get("owner_execution") or {}).get("callable_name") or ""
            )
            if callable_name and call_names.count(callable_name) < 2:
                missing.append("two direct calls to the repeatable owner")
        if missing:
            errors.append(
                f"Disposable counterexample proof {test_name} is missing "
                + ", ".join(missing)
                + "."
            )
    return list(dict.fromkeys(errors))
