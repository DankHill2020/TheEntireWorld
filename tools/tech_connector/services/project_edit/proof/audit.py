"""Audit and repair behavioral tests and their source bindings."""
from __future__ import annotations

import ast
import json
import re
from collections.abc import Mapping
from pathlib import Path

from tech_connector.services.project_edit.models import ProjectEditPromptStage
from tech_connector.services.project_edit.proof.fixture_repairs import _EPHEMERAL_HOST_RUNTIME_MODULES
from tech_connector.services.project_edit.proof.requirements import _ephemeral_behavior_bindings


def _build_ephemeral_harness_audit_stage(
    *,
    behavior_rows: list[dict[str, str]],
    generated_files: list[tuple[str, str, str]],
    harness_source: str,
    known_issues: list[str] | None = None,
    request_prompt: str = '',
) -> ProjectEditPromptStage:
    """Build a causal audit for disposable fixture expectations."""

    selected_test_names = {
        str(row.get("test_name") or "")
        for row in behavior_rows
        if str(row.get("test_name") or "")
    }
    failing_test_names = {
        match
        for issue in known_issues or []
        for match in re.findall(r"\btest_[A-Za-z0-9_]+\b", str(issue))
    }
    expected_result_guidance = (
        "\nA validator found an assigned but unused expected_result. In the "
        "replacement, keep the contract-derived expected_result, capture the "
        "real public owner's returned value, and assert equality between that "
        "actual value and expected_result. Do not merely rename or delete the "
        "fixture, and do not assert a value that the fixture does not derive.\n"
        if any("fixture variables never consumed: expected_result" in str(issue)
               for issue in known_issues or [])
        else ""
    )
    harness_test_names = failing_test_names or selected_test_names
    if harness_test_names:
        behavior_rows = [
            row
            for row in behavior_rows
            if str(row.get("test_name") or "") in harness_test_names
        ]
        try:
            harness_tree = ast.parse(
                harness_source,
                filename="<ephemeral_behavior_harness>",
            )
            for node in ast.walk(harness_tree):
                if isinstance(node, ast.ClassDef):
                    node.body = [
                        member
                        for member in node.body
                        if not (
                            isinstance(
                                member,
                                (ast.FunctionDef, ast.AsyncFunctionDef),
                            )
                            and member.name.startswith("test_")
                            and member.name not in harness_test_names
                        )
                    ]
            ast.fix_missing_locations(harness_tree)
            harness_source = ast.unparse(harness_tree).rstrip() + "\n"
        except SyntaxError:
            pass

    relevant_paths = {
        str(owner.get("path") or "").replace("\\", "/").casefold()
        for row in behavior_rows
        for owner in row.get("production_owners") or []
        if isinstance(owner, Mapping)
    }
    production = [
        {
            "path": Path(path).name,
            "source": source,
        }
        for path, _original, source in generated_files
        if not Path(path).name.startswith("test_")
        and (
            not relevant_paths
            or any(
                normalized_path.endswith(relevant_path)
                or relevant_path.endswith(normalized_path)
                for relevant_path in relevant_paths
                for normalized_path in [
                    str(path).replace("\\", "/").casefold()
                ]
            )
        )
    ]
    from tech_connector.services.project_edit.proof.authoring import _is_simple_module_function_proof
    if _is_simple_module_function_proof(generated_files):
        from tech_connector.services.proof_collaborator_service import module_function_proof_interface
        compact_rows = [{key:row.get(key) for key in (
            'behavior_id','test_name','requirement_text','owner_execution',
        )} for row in behavior_rows]
        return ProjectEditPromptStage(
            key='ephemeral_behavior_harness_audit', label='Auditing focused function-test expectations',
            system_prompt=(
                'Audit only the supplied disposable tests against the original request. Return JSON only '
                'with valid and issues; each issue has the exact keys test, reason, replacement. '
                'replacement must start with def and contain precisely one test method with the exact '
                'test name and self argument. Restrict fixtures to input types required by the original '
                'request and exact public signatures. Never assume extra kinds of inputs. '
                'When validator_issues says Disposable fixture precondition, repair the INPUT fixture, '
                'not the expected output: the actual target call must have a root or reachable '
                'dependency whose key is absent from the supplied graph. A graph defining all '
                'reachable keys cannot test the missing-entry contract. Keep that key absent; '
                'do not insert an empty adjacency entry for it. Preserve the real target call '
                'and assertion. Framework _tc_require_leaf_fixture calls and witness variables '
                'are read-only instrumentation; do not redefine, modify or suppress them. '
                'A mocked collaborator returns its configured stub, not the real algorithm result. '
                'Use that same stub variable in expected caller output. Do not compute domain arithmetic '
                'while a collaborator is mocked. Allow separate validation calls; assert_any_call can '
                'verify item forwarding. For a supplied formula use the formula expression directly, '
                'not a mentally computed constant. For dependency order assert dependency index is '
                'less than dependent index; do not invent root-first expected traversal. Generator '
                'equivalence compares fresh generator and list results. Preserve each method name, '
                'existing imported aliases and every bound observation. Do not invent self function '
                'fixtures. For imported-helper use, retain a named collaborator mock and assert '
                'its real argument calls; matching a result alone does not establish delegation. '
                'Fix only proven test errors; never change a correct test to match incorrect '
                'production or traceback output. Never propose production changes. Return '
                '{"valid":true,"issues":[]} when no test correction is proven.'
            ),
            user_prompt=json.dumps({
                'original_request':request_prompt,
                'bound_requirements':compact_rows,
                'public_interfaces':[{'path':Path(path).name,
                    'interface':module_function_proof_interface(source)}
                    for path,_,source in generated_files],
                'harness':harness_source,
                'validator_issues':known_issues or [],
            }), response_format={'type':'object','properties':{
                'valid':{'type':'boolean'},'issues':{'type':'array','items':{
                    'type':'object','properties':{
                        'test':{'type':'string','enum':sorted(harness_test_names)},
                        'reason':{'type':'string'},'replacement':{'type':'string'},
                    },'required':['test','reason','replacement'],'additionalProperties':False,
                }}},'required':['valid','issues'],'additionalProperties':False},
            num_predict=2048, num_ctx=8192,
            metadata={'compact_function_audit':True},
        )
    return ProjectEditPromptStage(
        key="ephemeral_behavior_harness_audit",
        label="Auditing disposable requirement-test fixtures",
        system_prompt=(
            "/no_think\n"
            "You audit disposable Python tests, not production code. Return JSON "
            "only. Reject a test when its own setup does not mathematically imply "
            "its expected value or exception. Compare every patch, configured "
            "return value, asserted receiver, and returned object identity against "
            "the supplied production call graph. Never propose weakening production. "
            "When validator-proven issues are supplied, repair every named failing "
            "test exactly once. Return only complete replacement methods for those "
            "tests; never return a complete module, omit a failing test, or return "
            "an unchanged method. A replacement name must exactly equal a test_name "
            "from Approved behavior checks. Never return `_run_as_script`, a main "
            "guard, imports, binding metadata, assignments, or helper functions as "
            "test-method repairs, even when those names appear in a traceback. "
            "Every replacement must parse as one complete Python method. Keep "
            "JSON strings and other quoted test data on one source line, or "
            "escape embedded newlines as a Python string escape."
        ),
        user_prompt=(
            "Approved behavior checks:\n"
            + json.dumps(behavior_rows, ensure_ascii=True)
            + "\n\nProduction public implementation:\n"
            + json.dumps(production, ensure_ascii=True)
            + "\n\nDisposable harness:\n```python\n"
            + harness_source
            + "\n```"
            + (
                "\n\nValidator-proven fixture contradictions that each require "
                "one exact named test-method replacement:\n"
                + json.dumps(known_issues, ensure_ascii=True)
                if known_issues
                else ""
            )
            + expected_result_guidance
            + """
Trace each test's fixture state in execution order. For clocks, TTLs, retries,
ordering, and state transitions, calculate the exact values at every assertion.
An expiration assertion is valid only when the configured clock is at or beyond
the stored insertion time plus duration. Distinguish a bad fixture expectation
from a production defect.

When production constructs an unavailable host object, a test that configures a
separate mock must patch that exact constructor to return the configured mock.
When production loads or creates an object and returns it, patch that exact call,
configure one explicit result object, and assert identity with that object. Never
assert a method on a mock owner that production does not call. If success requires
an existing input file, create a disposable real file; use a proven missing path
for rejection coverage. Preserve or add all patch decorators/context managers
needed by the complete replacement method.

Derive every expected collection from the production selection predicate. A
fixture record that does not satisfy an OR/AND/filter predicate must not appear in
the expected result. Never assume an arbitrary literal filesystem path exists:
create a disposable path with the required state or patch the exact filesystem
predicate used by production. Before asserting UI consumer output, explicitly set
every checkbox, combo, or other input state that controls filtering.

Respect asynchronous boundaries. Starting a QThread, QRunnable, task, or worker
does not prove that its work function has already run. A launcher test must assert
worker construction, signal wiring, and the asynchronous start call without
expecting the service result synchronously. Test the worker's run method separately
when the behavior contract requires the service invocation or emitted terminal
signals. Never make production synchronous merely to satisfy a disposable test.

Report only a direct contradiction where the fixture values compute to a
different expected public result than the assertion contains. Missing extra
coverage, missing mock call-count checks, missing private-state inspection, and
an assertion that could be made stronger are not fixture contradictions and must
not be reported. Never ask a test to access private state.

For each direct contradiction, return one complete raw replacement test method
whose function name exactly matches `test`. Preserve every unrelated assertion
and every existing patch decorator. A replacement may patch only an exact
qualified host API path present in the supplied production source; never
substitute a shorter, alternate, or guessed host API path.

Every replacement must remain callable under its decorators. Preserve all mock
parameters injected by retained `patch` decorators in the correct decorator
order. If a mock parameter is no longer needed, remove the corresponding patch
decorator or use a scoped context manager instead; never retain a decorator while
omitting its injected function parameter.
"""
            + (
                """
VALIDATOR-REPAIR OVERRIDE:
The supplied validator issues are already proven and are not optional semantic
suggestions. Repair every named test even when the issue is missing owner
execution, missing observable coverage, or an insufficient assertion rather
than a fixture contradiction. Each replacement must call every production
owner named by its bound behavior contract and directly assert every stated
observation. Preserve all already-valid behavior in the method. Do not return
`valid: true` while any supplied validator issue remains.

When a validator issue names an exact class method or function owner, invoke that
exact callable directly in the replacement test. Triggering a signal, clicking a
widget, or calling a downstream helper is not a substitute for executing the
named owner. Patch the owner's downstream dependency when isolation is needed,
then assert that dependency's exact call.
"""
                if known_issues
                else ""
            )
            + """
Return exactly:
{"valid": true_or_false, "issues": [{"test": "test_name", "reason": "exact issue", "replacement": "def test_name(self):\\n    ..."}]}
"""
        ),
        model_tier="local_code",
        num_ctx=6144,
        num_predict=-1,
        timeout=90,
        no_progress_seconds=30,
        prefer_coder=True,
        coder_preference="standard",
        response_format="json",
        metadata={
            "failing_test_names": sorted(failing_test_names),
            "behavior_rows": behavior_rows,
        },
    )


def _parse_ephemeral_harness_audit(
    response: str,
    *,
    accept_validator_repairs: bool = False,
) -> tuple[list[str], list[dict[str, str]]]:
    """Return concrete fixture issues and exact test-method repairs."""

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
        return ["Disposable harness semantic audit did not return valid JSON."], []
    if not isinstance(payload, dict) or not isinstance(payload.get("issues"), list):
        return ["Disposable harness semantic audit omitted its issues list."], []
    issues = []
    repairs: list[dict[str, str]] = []
    for issue in payload["issues"]:
        if not isinstance(issue, dict):
            continue
        reason = str(issue.get("reason") or "").strip()
        if not reason:
            continue
        raw_test_name = str(issue.get("test") or "").strip()
        test_name = raw_test_name.rsplit(".", 1)[-1]
        replacement = str(issue.get("replacement") or "").strip()
        lower_reason = reason.casefold()
        if (
            re.search(
                r"(?:progress|callback)",
                replacement,
                flags=re.IGNORECASE,
            )
            and re.search(
                r"\bassert_(?:has_calls|called(?:_once)?_with)\b",
                replacement,
            )
        ):
            # Candidate-derived exact callback sequences are examples, not
            # authoritative requirement oracles. Contract-level progress checks
            # are normalized deterministically after the harness runs.
            continue
        if not accept_validator_repairs:
            if any(
                marker in lower_reason
                for marker in (
                    "could be stronger",
                    "mock is called",
                    "private state",
                    "._",
                )
            ):
                continue
            if not re.search(
                r"\b(?:incorrect|contradiction|should (?:be|return|raise)|"
                r"actual|computed|expires? at|wrong|unpatched|not patched|"
                r"different object|mock|constructor|return value|call graph)\b",
                reason,
                flags=re.IGNORECASE,
            ):
                continue
        issues.append(
            f"{test_name or '<unknown test>'}: {reason}"
        )
        if test_name and replacement:
            repairs.append({
                "test": test_name,
                "replacement": replacement,
            })
    return issues, repairs


def _ensure_ephemeral_behavior_bindings(
    response: str,
    behavior_ids: list[str],
    test_names: list[str] | None = None,
) -> str:
    """Inject deterministic behavior ownership metadata when code omitted it."""

    text = str(response or "")
    expected_names = [
        str(value) for value in (test_names or []) if str(value).strip()
    ]
    if text.lstrip().startswith('{'):
        from tech_connector.services.structured_proof_service import decode_structured_proof
        try:
            text = decode_structured_proof(text, expected_names)
        except (ValueError, TypeError, SyntaxError):
            return text
    renamed_methods = False
    if len(behavior_ids) == len(expected_names) == 1:
        # A singleton capsule can unambiguously map its sole unittest method
        # to the approved opaque name. This only renames a method; it neither
        # changes its oracle nor fabricates missing executable proof.
        discovered = list(dict.fromkeys(re.findall(
            r"(?m)^[ \t]*def[ \t]+(test_[A-Za-z0-9_]+)[ \t]*\(",
            text,
        )))
        if len(discovered) == 1 and discovered[0] != expected_names[0]:
            text = re.sub(
                r"(?m)^([ \t]*def[ \t]+)"
                + re.escape(discovered[0])
                + r"([ \t]*\()",
                lambda match: match.group(1) + expected_names[0] + match.group(2),
                text,
                count=1,
            )
            renamed_methods = True
    elif len(behavior_ids) == len(expected_names) and len(expected_names) > 1:
        # Complete-harness fallback may use readable owner names while keeping
        # the approved unique ordinal suffix. Rebind only a one-to-one match;
        # missing or duplicate methods must still fail validation.
        discovered = list(dict.fromkeys(re.findall(
            r"(?m)^[ \t]*def[ \t]+(test_[A-Za-z0-9_]+)[ \t]*\(",
            text,
        )))
        if len(discovered) == len(expected_names):
            expected_by_ordinal = {
                match.group(1): name
                for name in expected_names
                if (match := re.search(r"_(\d{3})$", name))
            }
            discovered_by_ordinal = {
                match.group(1): name
                for name in discovered
                if (match := re.search(r"_(\d{3})$", name))
            }
            if (
                len(expected_by_ordinal) == len(expected_names)
                and len(discovered_by_ordinal) == len(discovered)
                and set(expected_by_ordinal) == set(discovered_by_ordinal)
            ):
                for ordinal, old_name in discovered_by_ordinal.items():
                    new_name = expected_by_ordinal[ordinal]
                    if old_name == new_name:
                        continue
                    text = re.sub(
                        r"(?m)^([ \t]*def[ \t]+)"
                        + re.escape(old_name)
                        + r"([ \t]*\()",
                        lambda match: match.group(1) + new_name + match.group(2),
                        text,
                        count=1,
                    )
                    renamed_methods = True
    unfenced = re.sub(
        r"^\s*```(?:python)?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    unfenced = re.sub(r"\s*```\s*$", "", unfenced).strip()
    existing_bindings, binding_errors = _ephemeral_behavior_bindings(
        unfenced
    )
    existing_behavior_ids = {
        behavior_id
        for owned_ids in existing_bindings.values()
        for behavior_id in owned_ids
    }
    if (
        not binding_errors
        and set(behavior_ids).issubset(existing_behavior_ids)
        and not renamed_methods
        and not (
            len(expected_names) == 1
            and expected_names[0] not in existing_bindings
        )
    ):
        return text
    text = re.sub(
        r"(?m)^[ \t]*__TECH_CONNECTOR_BEHAVIOR_BINDINGS__"
        r"[ \t]*(?::[^=\r\n]+)?=[^\r\n]*(?:\r?\n|$)",
        "",
        text,
    )
    names = [
        str(value) for value in (test_names or []) if str(value).strip()
    ]
    if len(names) != len(behavior_ids):
        discovered_names = list(dict.fromkeys(re.findall(
            r"\bdef\s+(test_[A-Za-z0-9_]+)\s*\(",
            text,
        )))
        if len(discovered_names) == 1 and behavior_ids:
            names = [
                discovered_names[0] for _behavior_id in behavior_ids
            ]
        else:
            names = discovered_names
    if len(names) != len(behavior_ids):
        return text
    bindings: dict[str, list[str]] = {}
    for test_name, behavior_id in zip(names, behavior_ids):
        bindings.setdefault(test_name, []).append(behavior_id)
    binding_line = (
        "__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = "
        + repr(bindings)
        + "\n"
    )
    fence = re.search(r"```(?:python)?[ \t]*\r?\n", text)
    if fence:
        return text[:fence.end()] + binding_line + text[fence.end():]
    return binding_line + text


def _apply_ephemeral_harness_repairs(
    source: str,
    repairs: list[dict[str, str]],
    *,
    generated_files: list[tuple[str, str, str]],
) -> tuple[str, list[str]]:
    """Apply independently audited test-method replacements."""

    try:
        tree = ast.parse(source, filename="<ephemeral_behavior_harness>")
    except SyntaxError as exc:
        return source, [f"Disposable harness did not parse for repair: {exc}."]
    errors: list[str] = []
    changed = False
    host_module_pattern = "|".join(
        re.escape(module)
        for module in sorted(_EPHEMERAL_HOST_RUNTIME_MODULES)
    )
    host_path_pattern = re.compile(
        rf"\b(?:{host_module_pattern})"
        r"(?:\.[A-Za-z_][A-Za-z0-9_]*)+"
    )

    def canonicalize_host_paths(value: str) -> tuple[str, set[str]]:
        """Replace guessed host prefixes with unique indexed canonical paths."""

        try:
            from tech_connector.services.symbol_evidence_service import (
                resolve_runtime_api_record,
            )
        except Exception:
            return value, set()
        canonical_paths: set[str] = set()
        normalized = value
        for proposed_path in {
            match.group(0) for match in host_path_pattern.finditer(value)
        }:
            record = resolve_runtime_api_record(
                proposed_path,
                project_root=Path(__file__).resolve().parents[4],
                allow_unique_owner_suffix=True,
            )
            canonical = str(
                (record or {}).get("qualified_name") or ""
            ).strip()
            if not canonical:
                continue
            normalized = normalized.replace(proposed_path, canonical)
            canonical_paths.add(canonical)
        return normalized, canonical_paths

    def escape_literal_newlines(value: str) -> str:
        """Repair only physical newlines inside a single-line quoted literal."""

        result: list[str] = []
        quote = ""
        triple = False
        escaped = False
        comment = False
        index = 0
        replacements = 0
        while index < len(value):
            character = value[index]
            if comment:
                result.append(character)
                if character in "\r\n":
                    comment = False
                index += 1
                continue
            if not quote:
                if character == "#":
                    comment = True
                elif character in {"'", '"'}:
                    quote = character
                    triple = value[index:index + 3] == character * 3
                    if triple:
                        result.append(character * 3)
                        index += 3
                        continue
                result.append(character)
                index += 1
                continue
            if escaped:
                result.append(character)
                escaped = False
                index += 1
                continue
            if character == "\\":
                result.append(character)
                escaped = True
                index += 1
                continue
            if triple and value[index:index + 3] == quote * 3:
                result.append(quote * 3)
                quote = ""
                triple = False
                index += 3
                continue
            if not triple and character == quote:
                result.append(character)
                quote = ""
                index += 1
                continue
            if not triple and character in "\r\n":
                if replacements >= 3:
                    return value
                result.append("\\n")
                replacements += 1
                if character == "\r" and value[index:index + 2] == "\r\n":
                    index += 2
                else:
                    index += 1
                continue
            result.append(character)
            index += 1
        return "".join(result) if replacements else value

    for repair in repairs:
        test_name = str(repair.get("test") or "")
        replacement = str(repair.get("replacement") or "")
        replacement, verified_canonical_paths = canonicalize_host_paths(
            replacement
        )
        try:
            replacement_tree = ast.parse(replacement)
        except SyntaxError as exc:
            if "string literal" not in str(exc):
                errors.append(f"{test_name}: replacement did not parse: {exc}.")
                continue
            normalized = escape_literal_newlines(replacement)
            try:
                replacement_tree = ast.parse(normalized)
            except SyntaxError:
                errors.append(f"{test_name}: replacement did not parse: {exc}.")
                continue
            replacement = normalized
        replacement_nodes = [
            node
            for node in replacement_tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        if len(replacement_tree.body) == len(replacement_nodes) == 1:
            replacement_name = replacement_nodes[0].name
            expected_ordinal = re.search(r"_(\d{3})$", test_name)
            actual_ordinal = re.search(r"_(\d{3})$", replacement_name)
            if (
                replacement_name.startswith("test_")
                and expected_ordinal is not None
                and actual_ordinal is not None
                and expected_ordinal.group(1) == actual_ordinal.group(1)
            ):
                replacement_nodes[0].name = test_name
        if (
            len(replacement_tree.body) != 1
            or len(replacement_nodes) != 1
            or replacement_nodes[0].name != test_name
        ):
            errors.append(
                f"{test_name}: audit must return exactly one matching test method."
            )
            continue
        matches = [
            (class_node, index)
            for class_node in tree.body
            if isinstance(class_node, ast.ClassDef)
            for index, member in enumerate(class_node.body)
            if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
            and member.name == test_name
        ]
        if len(matches) != 1:
            errors.append(
                f"{test_name}: expected one existing disposable test owner, found "
                f"{len(matches)}."
            )
            continue
        class_node, member_index = matches[0]
        existing_method = class_node.body[member_index]
        replacement_method = replacement_nodes[0]
        def is_mock_patch_decorator(decorator: ast.AST) -> bool:
            expression = (
                decorator.func
                if isinstance(decorator, ast.Call)
                else decorator
            )
            parts: list[str] = []
            while isinstance(expression, ast.Attribute):
                parts.append(expression.attr)
                expression = expression.value
            if isinstance(expression, ast.Name):
                parts.append(expression.id)
            dotted = ".".join(reversed(parts)).casefold()
            return dotted == "patch" or dotted.startswith("patch.")

        existing_decorators = {
            ast.dump(decorator, include_attributes=False): decorator
            for decorator in existing_method.decorator_list
            if not is_mock_patch_decorator(decorator)
        }
        replacement_decorator_keys = {
            ast.dump(decorator, include_attributes=False)
            for decorator in replacement_method.decorator_list
        }
        replacement_method.decorator_list = [
            *[
                decorator
                for key, decorator in existing_decorators.items()
                if key not in replacement_decorator_keys
            ],
            *replacement_method.decorator_list,
        ]
        allowed_host_paths = {
            match.group(0)
            for _path, _original, production_source in generated_files
            for match in host_path_pattern.finditer(production_source)
        }
        replacement_host_paths = {
            match.group(0)
            for match in host_path_pattern.finditer(replacement)
        }
        verified_host_paths = {
            match.group(0)
            for canonical_path in verified_canonical_paths
            for match in host_path_pattern.finditer(canonical_path)
        }
        invented_host_paths = sorted(
            replacement_host_paths
            - allowed_host_paths
            - verified_host_paths
        )
        if invented_host_paths:
            errors.append(
                f"{test_name}: replacement introduced host API paths absent "
                "from production: " + ", ".join(invented_host_paths) + "."
            )
            continue
        class_node.body[member_index] = replacement_method
        changed = True
    if errors and not changed:
        return source, errors
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n", errors


def _repair_ephemeral_indirect_owner_invocations(
    source: str,
    errors: list[str],
    *,
    generated_files: list[tuple[str, str, str]] | None = None,
) -> tuple[str, list[str]]:
    """Replace indirect disposable triggers with validator-required owner calls."""

    required_calls = re.findall(
        r"(test_[A-Za-z0-9_]+): `[^`]+` does not execute approved "
        r"production owner `([A-Za-z_][A-Za-z0-9_]*)"
        r"\.([A-Za-z_][A-Za-z0-9_]*)`",
        "\n".join(str(error) for error in errors),
    )
    if not required_calls:
        return source, []
    try:
        tree = ast.parse(source, filename="<ephemeral_behavior_harness>")
    except SyntaxError:
        return source, []
    repairs: list[str] = []
    indirect_triggers = {"click", "emit", "trigger", "activate"}
    production_methods: dict[tuple[str, str], ast.FunctionDef | ast.AsyncFunctionDef] = {}
    for path, _original, production_source in generated_files or []:
        try:
            production_tree = ast.parse(production_source, filename=path)
        except SyntaxError:
            continue
        for class_node in production_tree.body:
            if not isinstance(class_node, ast.ClassDef):
                continue
            for member in class_node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    production_methods[(class_node.name, member.name)] = member
    for test_name, class_name, owner_method in required_calls:
        test_node = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == test_name
            ),
            None,
        )
        if test_node is None:
            continue
        instance_names = {
            target.id
            for node in ast.walk(test_node)
            if isinstance(node, (ast.Assign, ast.AnnAssign))
            for target in (
                node.targets
                if isinstance(node, ast.Assign)
                else [node.target]
            )
            if isinstance(target, ast.Name)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == class_name
        }
        if not instance_names:
            continue

        class IndirectTriggerRewriter(ast.NodeTransformer):
            def __init__(self) -> None:
                self.changed = False

            def visit_Expr(self, node: ast.Expr) -> ast.AST:
                self.generic_visit(node)
                call = node.value
                if (
                    not self.changed
                    and isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in indirect_triggers
                ):
                    cursor = call.func.value
                    while isinstance(cursor, ast.Attribute):
                        cursor = cursor.value
                    if (
                        isinstance(cursor, ast.Name)
                        and cursor.id in instance_names
                    ):
                        self.changed = True
                        return ast.copy_location(
                            ast.Expr(
                                value=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Name(
                                            id=cursor.id,
                                            ctx=ast.Load(),
                                        ),
                                        attr=owner_method,
                                        ctx=ast.Load(),
                                    ),
                                    args=[],
                                    keywords=[],
                                )
                            ),
                            node,
                        )
                return node

        rewriter = IndirectTriggerRewriter()
        rewriter.visit(test_node)
        if rewriter.changed:
            repairs.append(
                f"{test_name}: replaced an indirect trigger with exact "
                f"approved owner {class_name}.{owner_method}."
            )
            continue
        production_method = production_methods.get((class_name, owner_method))
        if production_method is None:
            continue
        positional = production_method.args.posonlyargs + production_method.args.args
        if positional and positional[0].arg in {"self", "cls"}:
            positional = positional[1:]
        required_positional = max(
            0,
            len(positional) - len(production_method.args.defaults),
        )

        def fixture_value(argument: ast.arg) -> ast.expr:
            annotation = (
                ast.unparse(argument.annotation).casefold()
                if argument.annotation is not None
                else ""
            )
            name = argument.arg.casefold()
            if annotation in {"int", "builtins.int"}:
                return ast.Constant(value=1)
            if annotation in {"float", "builtins.float"}:
                return ast.Constant(value=1.0)
            if annotation in {"str", "builtins.str"}:
                return ast.Constant(value="status")
            if annotation in {"bool", "builtins.bool"}:
                return ast.Constant(value=True)
            if annotation in {"bytes", "builtins.bytes"}:
                return ast.Constant(value=b"")
            if any(
                token in annotation
                for token in ("list", "sequence", "iterable", "collection")
            ):
                return ast.List(elts=[], ctx=ast.Load())
            if "tuple" in annotation:
                return ast.Tuple(elts=[], ctx=ast.Load())
            if any(token in annotation for token in ("dict", "mapping")):
                return ast.Dict(keys=[], values=[])
            if "set" in annotation:
                return ast.Set(elts=[])
            if "path" in annotation or "path" in name:
                return ast.Constant(value="input")
            if any(
                token in name
                for token in ("current", "total", "count", "index", "step")
            ):
                return ast.Constant(value=1)
            if any(
                token in name
                for token in ("status", "message", "error", "text", "name")
            ):
                return ast.Constant(value="status")
            return ast.Call(
                func=ast.Name(id="MagicMock", ctx=ast.Load()),
                args=[],
                keywords=[],
            )

        required_args = [
            fixture_value(argument)
            for argument in positional[:required_positional]
        ]
        required_keywords = [
            ast.keyword(
                arg=argument.arg,
                value=fixture_value(argument),
            )
            for argument, default in zip(
                production_method.args.kwonlyargs,
                production_method.args.kw_defaults,
            )
            if default is None
        ]
        instance_name = sorted(instance_names)[0]
        owner_call = ast.Expr(
            value=ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id=instance_name, ctx=ast.Load()),
                    attr=owner_method,
                    ctx=ast.Load(),
                ),
                args=required_args,
                keywords=required_keywords,
            )
        )
        downstream_methods = [
            call.func.attr
            for call in ast.walk(production_method)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)
            and call.func.value.id in {"self", "cls"}
            and call.func.attr != owner_method
        ]
        insertion_index = next(
            (
                index + 1
                for index, statement in enumerate(test_node.body)
                if isinstance(statement, (ast.Assign, ast.AnnAssign))
                and any(
                    isinstance(target, ast.Name)
                    and target.id == instance_name
                    for target in (
                        statement.targets
                        if isinstance(statement, ast.Assign)
                        else [statement.target]
                    )
                )
            ),
            0,
        )
        if insertion_index == 0:
            constructor = production_methods.get((class_name, "__init__"))
            constructor_args: list[ast.expr] = []
            constructor_keywords: list[ast.keyword] = []
            if constructor is not None:
                constructor_positional = (
                    constructor.args.posonlyargs + constructor.args.args
                )
                if (
                    constructor_positional
                    and constructor_positional[0].arg in {"self", "cls"}
                ):
                    constructor_positional = constructor_positional[1:]
                constructor_required = max(
                    0,
                    len(constructor_positional) - len(constructor.args.defaults),
                )
                constructor_args = [
                    fixture_value(argument)
                    for argument in constructor_positional[:constructor_required]
                ]
                constructor_keywords = [
                    ast.keyword(
                        arg=argument.arg,
                        value=fixture_value(argument),
                    )
                    for argument, default in zip(
                        constructor.args.kwonlyargs,
                        constructor.args.kw_defaults,
                    )
                    if default is None
                ]
            test_node.body.insert(
                0,
                ast.Assign(
                    targets=[ast.Name(id=instance_name, ctx=ast.Store())],
                    value=ast.Call(
                        func=ast.Name(id=class_name, ctx=ast.Load()),
                        args=constructor_args,
                        keywords=constructor_keywords,
                    ),
                ),
            )
            insertion_index = 1
        if downstream_methods:
            dependency_name = downstream_methods[0]
            mock_name = f"mock_{dependency_name.lstrip('_')}"
            owner_proof: ast.stmt = ast.With(
                items=[
                    ast.withitem(
                        context_expr=ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(id="patch", ctx=ast.Load()),
                                attr="object",
                                ctx=ast.Load(),
                            ),
                            args=[
                                ast.Name(id=instance_name, ctx=ast.Load()),
                                ast.Constant(value=dependency_name),
                            ],
                            keywords=[],
                        ),
                        optional_vars=ast.Name(
                            id=mock_name,
                            ctx=ast.Store(),
                        ),
                    )
                ],
                body=[
                    owner_call,
                    ast.Expr(
                        value=ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(
                                    id=mock_name,
                                    ctx=ast.Load(),
                                ),
                                attr="assert_called_once_with",
                                ctx=ast.Load(),
                            ),
                            args=[],
                            keywords=[],
                        )
                    ),
                ],
            )
            if not any(
                isinstance(statement, ast.ImportFrom)
                and statement.module == "unittest.mock"
                and any(alias.name == "patch" for alias in statement.names)
                for statement in tree.body
            ):
                tree.body.insert(
                    0,
                    ast.ImportFrom(
                        module="unittest.mock",
                        names=[ast.alias(name="patch")],
                        level=0,
                    ),
                )
        else:
            owner_proof = owner_call
        if any(
            isinstance(node, ast.Name)
            and node.id == "MagicMock"
            for node in ast.walk(owner_proof)
        ) and not any(
            isinstance(statement, ast.ImportFrom)
            and statement.module == "unittest.mock"
            and any(alias.name == "MagicMock" for alias in statement.names)
            for statement in tree.body
        ):
            tree.body.insert(
                0,
                ast.ImportFrom(
                    module="unittest.mock",
                    names=[ast.alias(name="MagicMock")],
                    level=0,
                ),
            )
        test_node.body.insert(insertion_index, owner_proof)
        repairs.append(
            f"{test_name}: inserted exact approved owner call "
            f"{class_name}.{owner_method} with its derived dependency isolated."
        )
    if not repairs:
        return source, []
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n", repairs
