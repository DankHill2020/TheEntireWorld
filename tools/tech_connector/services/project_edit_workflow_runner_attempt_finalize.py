"""Project-edit workflow phase: _run_attempt_finalize_phase."""

from __future__ import annotations
import ast
import copy
import re
import textwrap
from pathlib import Path
from typing import Callable
from tech_connector.services import project_edit_workflow_runner_dependencies as _deps
from tech_connector.services.project_edit_workflow_runner_control import (
    _WorkflowReturn,
    _WorkflowBreak,
    _WorkflowContinue,
)


def _repair_invalid_ordered_dict_peekitem(
    records: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Replace a model-invented mapping API only on proven OrderedDict fields."""

    updated = list(records)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        ordered_dict_available = any(
            (
                isinstance(node, ast.ImportFrom)
                and node.module == "collections"
                and any(alias.name == "OrderedDict" for alias in node.names)
            )
            or (
                isinstance(node, ast.Import)
                and any(alias.name == "collections" for alias in node.names)
            )
            for node in tree.body
        )
        if not ordered_dict_available:
            continue
        receivers: set[str] = set()
        for assignment in (
            node for node in ast.walk(tree)
            if isinstance(node, (ast.Assign, ast.AnnAssign))
        ):
            if not (
                isinstance(assignment.value, ast.Call)
                and (
                    (
                        isinstance(assignment.value.func, ast.Name)
                        and assignment.value.func.id == "OrderedDict"
                    )
                    or (
                        isinstance(assignment.value.func, ast.Attribute)
                        and isinstance(assignment.value.func.value, ast.Name)
                        and assignment.value.func.value.id == "collections"
                        and assignment.value.func.attr == "OrderedDict"
                    )
                )
            ):
                continue
            receivers.update(
                ast.unparse(target)
                for target in (
                    assignment.targets
                    if isinstance(assignment, ast.Assign)
                    else [assignment.target]
                )
                if isinstance(target, (ast.Name, ast.Attribute))
            )
        if not receivers:
            continue

        class OrderedDictPeekRepair(ast.NodeTransformer):
            repaired = False

            def visit_Call(self, node: ast.Call) -> ast.AST:
                node = self.generic_visit(node)
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "peekitem"
                    and ast.unparse(node.func.value) in receivers
                    and len(node.args) <= 1
                    and not node.keywords
                    and (
                        not node.args
                        or (
                            isinstance(node.args[0], ast.Constant)
                            and node.args[0].value == 0
                        )
                    )
                ):
                    return node
                self.repaired = True
                receiver = copy.deepcopy(node.func.value)
                return ast.Call(
                    func=ast.Name(id="next", ctx=ast.Load()),
                    args=[ast.Call(
                        func=ast.Name(id="iter", ctx=ast.Load()),
                        args=[ast.Call(
                            func=ast.Attribute(
                                value=receiver,
                                attr="items",
                                ctx=ast.Load(),
                            ),
                            args=[],
                            keywords=[],
                        )],
                        keywords=[],
                    )],
                    keywords=[],
                )

        repair = OrderedDictPeekRepair()
        repair.visit(tree)
        if not repair.repaired:
            continue
        ast.fix_missing_locations(tree)
        candidate = ast.unparse(tree).rstrip() + "\n"
        formatted, _ = _deps.format_project_edit_generated_python([
            (path, original, candidate)
        ])
        updated[index] = formatted[0]
        notes.append(
            f"{Path(path).name}: replaced unsupported OrderedDict.peekitem(0) "
            "with first-item iteration"
        )
    return updated, notes


def _bounded_repair_model_sequence(
    models: list[str],
    *,
    one_shot: bool,
) -> list[str]:
    """Build a bounded repair ladder without erasing feedback retries.

    :param models: Preferred model sequence from compact to strong.
    :param one_shot: Whether the diagnostic is a deterministic mechanical fix.
    :return: One or two model slots for the focused repair loop.
    """

    unique_models = list(dict.fromkeys(model for model in models if model))
    if not unique_models:
        return []
    if one_shot:
        return unique_models[:1]
    if len(unique_models) == 1:
        # Re-running the same local model with the same owner capsule was the
        # main source of the visible "model 1/2, model 2/2" stall.  A useful
        # second attempt must change either the model or the repair strategy;
        # duplicating the same slot only repeats inference and commonly returns
        # the same rejected source.
        return unique_models
    return unique_models[:2]


def _repair_models_for_lane(
    selected_model: str,
    strong_model: str,
    compact_model: str,
    *,
    first_pass: bool,
) -> tuple[str, str]:
    """Pin raw first-pass synthesis to the explicitly measured model."""

    if not first_pass:
        return strong_model, compact_model
    pinned = str(selected_model or "").removeprefix("ollama:").strip()
    if not pinned:
        return strong_model, compact_model
    return pinned, pinned


def _repair_portfolio_enabled(
    *,
    behavior_contract_count: int,
    model_count: int,
    mechanical: bool,
    verification: bool,
    harness: bool,
    annotation_only: bool,
    documentation_only: bool,
) -> bool:
    """Use alternatives only for complex production behavior owners."""

    return bool(
        behavior_contract_count >= 4
        and model_count >= 2
        and not mechanical
        and not verification
        and not harness
        and not annotation_only
        and not documentation_only
    )


def _repair_candidate_rank(candidate: dict) -> tuple[int, int, int, int]:
    """Rank accepted proposals only by observable contract evidence."""

    return (
        len(candidate.get("owned_errors") or []),
        len(candidate.get("all_errors") or []),
        len(candidate.get("missing_clause_ids") or []),
        int(candidate.get("symbol_attempt") or 0),
    )


def _select_repair_candidate(candidates: list[dict]) -> dict:
    """Return the strongest stable candidate from a bounded portfolio."""

    if not candidates:
        raise ValueError("Repair candidate portfolio is empty.")
    return min(candidates, key=_repair_candidate_rank)


def _retained_repair_alternatives(
    candidates: list[dict], selected: dict,
) -> list[dict]:
    """Return source-only alternatives in their next-best proof order."""

    return [
        {key: value for key, value in candidate.items() if key != "files"}
        for candidate in sorted(candidates, key=_repair_candidate_rank)
        if candidate is not selected
    ]


def _salvage_focused_unused_local_regressions(
    proposed_files: list[tuple[str, str, str]],
    current_errors: list[str],
    proposed_errors: list[str],
    target_symbol: str,
    validate: Callable[[list[tuple[str, str, str]]], list[str]],
) -> tuple[list[tuple[str, str, str]], list[str], list[str]]:
    """Prune only validator-proven dead locals before rejecting a behavioral repair."""

    new_owned = [
        error for error in proposed_errors
        if error not in current_errors
        and not _deps._contract_error_is_owned_by_other_callable(
            error, target_symbol
        )
    ]
    if not new_owned or any(
        not re.search(
            r"\.py:[A-Za-z_][A-Za-z0-9_.]*: unused local assignment\(s\) "
            r"introduce dead code: [A-Za-z_][A-Za-z0-9_, ]*\.",
            error,
        )
        for error in new_owned
    ):
        return proposed_files, proposed_errors, []
    repaired_files, notes = _deps._repair_standardized_local_quality_issues(
        proposed_files, new_owned
    )
    if repaired_files == proposed_files:
        return proposed_files, proposed_errors, []
    repaired_errors = validate(repaired_files)
    if (
        len(repaired_errors) >= len(proposed_errors)
        or any(error not in proposed_errors for error in repaired_errors)
    ):
        return proposed_files, proposed_errors, []
    return repaired_files, repaired_errors, notes


def _salvage_focused_preserved_contracts(
    current_files: list[tuple[str, str, str]],
    proposed_files: list[tuple[str, str, str]],
    current_errors: list[str],
    proposed_errors: list[str],
    target_symbol: str,
    validate: Callable[[list[tuple[str, str, str]]], list[str]],
) -> tuple[list[tuple[str, str, str]], list[str], list[str]]:
    """Graft only static, previously clean guards and literal row shapes."""

    new_errors = [
        error for error in proposed_errors
        if error not in current_errors
        and not _deps._contract_error_is_owned_by_other_callable(
            error, target_symbol
        )
    ]
    if not new_errors:
        return proposed_files, proposed_errors, []
    blank_regression = any(
        "approved blank `output_dir` rejection is missing before Path(output_dir)"
        in error for error in new_errors
    )
    row_regression = any(
        "appended dict-row keys" in error
        and "differ from approved exact keys" in error
        for error in new_errors
    )
    if not (blank_regression or row_regression):
        return proposed_files, proposed_errors, []
    current_by_path = {Path(path).resolve(): source for path, _, source in current_files}
    updated = list(proposed_files)
    notes: list[str] = []
    owner_name = target_symbol.rsplit(".", 1)[-1]
    for index, (path, original, source) in enumerate(updated):
        previous = current_by_path.get(Path(path).resolve())
        if previous is None:
            continue
        try:
            old_tree = _deps.ast.parse(previous, filename=path)
            new_tree = _deps.ast.parse(source, filename=path)
        except SyntaxError:
            continue
        old_owner = next((node for node in old_tree.body if isinstance(
            node, (_deps.ast.FunctionDef, _deps.ast.AsyncFunctionDef)
        ) and node.name == owner_name), None)
        new_owner = next((node for node in new_tree.body if isinstance(
            node, (_deps.ast.FunctionDef, _deps.ast.AsyncFunctionDef)
        ) and node.name == owner_name), None)
        if old_owner is None or new_owner is None:
            continue
        changed = False
        if blank_regression:
            def blank_guard(statement: _deps.ast.stmt) -> bool:
                return (
                    isinstance(statement, _deps.ast.If)
                    and any(isinstance(node, _deps.ast.Call)
                            and isinstance(node.func, _deps.ast.Attribute)
                            and isinstance(node.func.value, _deps.ast.Name)
                            and node.func.value.id == "output_dir"
                            and node.func.attr == "strip"
                            for node in _deps.ast.walk(statement.test))
                    and any(isinstance(node, _deps.ast.Raise)
                            for body in statement.body for node in _deps.ast.walk(body))
                )

            old_guard = next((item for item in old_owner.body if blank_guard(item)), None)
            has_guard = any(blank_guard(item) for item in new_owner.body)
            if old_guard is not None and not has_guard:
                path_use = next((position for position, statement in enumerate(new_owner.body)
                                 if any(isinstance(node, _deps.ast.Call)
                                        and ((isinstance(node.func, _deps.ast.Name)
                                              and node.func.id == "Path")
                                             or (isinstance(node.func, _deps.ast.Attribute)
                                                 and node.func.attr == "Path"))
                                        and node.args
                                        and isinstance(node.args[0], _deps.ast.Name)
                                        and node.args[0].id == "output_dir"
                                        for node in _deps.ast.walk(statement))), -1)
                if path_use >= 0:
                    new_owner.body.insert(path_use, copy.deepcopy(old_guard))
                    notes.append(f"{Path(path).name}:{owner_name}: preserved blank output guard")
                    changed = True
        if row_regression:
            def returned_collector(function: _deps.ast.AST) -> str:
                for statement in function.body:
                    if not isinstance(statement, _deps.ast.Return):
                        continue
                    value = statement.value
                    if isinstance(value, _deps.ast.Call) and isinstance(value.func, _deps.ast.Name) and value.func.id == "tuple" and len(value.args) == 1:
                        value = value.args[0]
                    if isinstance(value, _deps.ast.Name):
                        return value.id
                return ""

            def appended_row(function: _deps.ast.AST, collector: str) -> tuple[_deps.ast.For, _deps.ast.Call] | None:
                for loop in (node for node in _deps.ast.walk(function) if isinstance(node, _deps.ast.For)):
                    for statement in loop.body:
                        for call in (node for node in _deps.ast.walk(statement) if isinstance(node, _deps.ast.Call)):
                            if (isinstance(call.func, _deps.ast.Attribute)
                                    and isinstance(call.func.value, _deps.ast.Name)
                                    and call.func.value.id == collector
                                    and call.func.attr == "append"
                                    and len(call.args) == 1
                                    and isinstance(call.args[0], _deps.ast.Dict)):
                                return loop, call
                return None

            old_collector = returned_collector(old_owner)
            new_collector = returned_collector(new_owner)
            old_row = appended_row(old_owner, old_collector) if old_collector else None
            new_row = appended_row(new_owner, new_collector) if new_collector else None
            if old_row and new_row and _deps.ast.dump(old_row[0].target) == _deps.ast.dump(new_row[0].target):
                old_dict, new_dict = old_row[1].args[0], new_row[1].args[0]
                old_keys = [key.value for key in old_dict.keys
                            if isinstance(key, _deps.ast.Constant) and isinstance(key.value, str)]
                if len(old_keys) == len(old_dict.keys) and len(old_keys) == len(set(old_keys)):
                    required = next((set(_deps.ast.literal_eval(match.group(1)))
                                     for error in new_errors
                                     if (match := re.search(r"approved exact keys (\[[^\]]*\])", error))), set())
                    bound_names = {
                        node.id for node in _deps.ast.walk(new_owner)
                        if isinstance(node, _deps.ast.Name) and isinstance(node.ctx, _deps.ast.Store)
                    }
                    bound_names.update(arg.arg for arg in [*new_owner.args.posonlyargs, *new_owner.args.args, *new_owner.args.kwonlyargs])
                    used_names = {node.id for node in _deps.ast.walk(old_dict)
                                  if isinstance(node, _deps.ast.Name) and isinstance(node.ctx, _deps.ast.Load)}
                    if required and set(old_keys) == required and used_names <= bound_names:
                        new_row[1].args[0] = copy.deepcopy(old_dict)
                        notes.append(f"{Path(path).name}:{owner_name}: preserved exact returned row keys")
                        changed = True
        if changed:
            _deps.ast.fix_missing_locations(new_tree)
            updated[index] = (path, original, _deps.ast.unparse(new_tree).rstrip() + "\n")
    if not notes:
        return proposed_files, proposed_errors, []
    repaired_errors = validate(updated)
    if (len(repaired_errors) >= len(proposed_errors)
            or any(error not in proposed_errors for error in repaired_errors)):
        return proposed_files, proposed_errors, []
    return updated, repaired_errors, notes


def _repair_focused_python_contract_surface(
    files: list[tuple[str, str, str]],
    target_path: str,
    target_symbol: str,
    errors: list[str],
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Keep mechanical type/docstring repair inside the owned splice file."""

    target = Path(target_path).resolve()
    indices = [
        index for index, (path, _original, _source) in enumerate(files)
        if Path(path).resolve() == target
    ]
    if len(indices) != 1:
        return files, []
    index = indices[0]
    repaired, notes = _deps._repair_requested_python_contract_surface(
        [files[index]], errors, request_prompt=request_prompt
    )
    if len(repaired) != 1:
        return files, []
    if "." not in target_symbol:
        before_path, before_original, before_source = files[index]
        repaired_path, _repaired_original, repaired_source = repaired[0]
        try:
            before_tree = ast.parse(before_source)
            repaired_tree = ast.parse(repaired_source)
        except SyntaxError:
            return files, []
        original_declarations = {
            node.name: node
            for node in before_tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
        for node_index, node in enumerate(repaired_tree.body):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if node.name != target_symbol and node.name in original_declarations:
                repaired_tree.body[node_index] = original_declarations[node.name]
        ast.fix_missing_locations(repaired_tree)
        repaired = [(
            repaired_path or before_path,
            before_original,
            ast.unparse(repaired_tree).rstrip() + "\n",
        )]
    updated = list(files)
    updated[index] = repaired[0]
    return updated, notes


def _validator_supplies_repair_instruction(errors: list[str]) -> bool:
    """Skip a second diagnosis when one validator finding already states the fix."""

    errors = [
        error for error in errors
        if not str(error).startswith((
            "CONTRACT PRECEDENCE:",
            "APPROVED BEHAVIOR CONTRACTS FOR THIS OWNER:",
        ))
    ]
    if errors and all(
        "selective return predicate omits requested state(s): enabled" in str(error)
        or "selective return requirement appends loop records without a per-record eligibility predicate" in str(error)
        for error in errors
    ):
        # The focused callable prompt spells out the enabled-record invariant.
        # A separate local plan call has repeatedly spent its budget restating
        # or contradicting these exact static findings.
        return True
    if len(errors) != 1:
        return False
    message = str(errors[0]).strip()
    if not message or len(message) > 1600:
        return False
    if re.search(
        r"approved `using [A-Za-z_][A-Za-z0-9_]*` dependency is never called "
        r"by the public owner or its nested helpers\.$",
        message,
    ):
        # The approved owner capsule already names the exact sibling callable.
        # A separate model diagnosis has only repeated this validator finding.
        return True
    if (
        "Requested complete type hints are invalid or missing:" in message
        and "Public annotations must use concrete types" in message
    ):
        return True
    return bool(re.search(
        r"[.!?]\s+(?:Compare|Replace|Remove|Add|Use|Guard|Call|Iterate|Return|Validate)\b",
        message,
        flags=re.IGNORECASE,
    ))


def _requested_return_annotation_repair(errors: list[str]) -> bool:
    """Permit a signature correction only for an exact return-type contract."""

    return any(
        (
            "return type" in str(error).casefold()
            and "type hint" in str(error).casefold()
        )
        or (
            str(error).startswith("Requested complete type hints are invalid or missing: ")
            and re.search(r"\breturn\)", str(error)) is not None
        )
        or "approved immutable snapshot must return a tuple" in str(error).casefold()
        for error in errors
    )


def _requested_parameter_annotation_repairs(errors: list[str]) -> set[str]:
    """Identify only parameters a failed proof explicitly calls untyped."""

    names: set[str] = set()
    for error in errors:
        message = str(error)
        for match in re.finditer(
            r"Requested complete type hints are invalid or missing: "
            r"[^\n]{0,500}?\(parameters ([A-Za-z_][A-Za-z_0-9/]*)"
            r"(?:; return)?\)",
            message,
        ):
            names.update(match.group(1).split("/"))
        for match in re.finditer(
            r"(?:annotation|parameter)=['\"]([A-Za-z_][A-Za-z_0-9]*)['\"]"
            r"(?:(?!(?:annotation|parameter)=['\"]).){0,1600}?(?:"
            r"\b\1 needs (?:a concrete type|a useful, specific) annotation\b"
            r"|AssertionError: unexpectedly identical: "
            r"(?:<class ['\"]object['\"]>|typing\.Any))",
            message,
            flags=re.IGNORECASE | re.DOTALL,
        ):
            names.add(match.group(1))
    return names


def _approved_parameter_annotation_changed(
    before: str, after: str, symbol: str, names: set[str]
) -> bool:
    """Accept a behavior-preserving repair only when a failed public hint improves."""

    if not names:
        return False
    try:
        before_tree = _deps.ast.parse(before)
        after_tree = _deps.ast.parse(after)
    except SyntaxError:
        return False
    leaf = str(symbol).rsplit(".", 1)[-1]

    def annotations(tree):
        owners = [
            node for node in _deps.ast.walk(tree)
            if isinstance(node, (_deps.ast.FunctionDef, _deps.ast.AsyncFunctionDef))
            and node.name == leaf
        ]
        if len(owners) != 1:
            return {}
        return {
            argument.arg: argument.annotation
            for argument in (
                *owners[0].args.posonlyargs,
                *owners[0].args.args,
                *owners[0].args.kwonlyargs,
            )
            if argument.arg in names
        }

    old = annotations(before_tree)
    new = annotations(after_tree)
    for name in names & old.keys() & new.keys():
        candidate = new[name]
        if candidate is None or any(
            (isinstance(node, _deps.ast.Name) and node.id in {"Any", "object"})
            or (isinstance(node, _deps.ast.Attribute) and node.attr == "Any")
            for node in _deps.ast.walk(candidate)
        ):
            continue
        previous = old[name]
        if previous is None or _deps.ast.dump(
            previous, include_attributes=False
        ) != _deps.ast.dump(candidate, include_attributes=False):
            return True
    return False


def _presentation_failure_flags(errors: list[str]) -> tuple[bool, bool, bool]:
    """Classify real findings separately from appended repair context."""
    findings = [str(error) for error in errors if not str(error).startswith((
        'CONTRACT PRECEDENCE:', 'APPROVED BEHAVIOR CONTRACTS FOR THIS OWNER:',
        'VERIFIED PYTHON STANDARD-LIBRARY CAPABILITY:',
    ))]
    docs = lambda error: 'Requested useful docstrings are too vague:' in error
    has_docs = any(docs(error) for error in findings)
    docs_only = bool(findings) and all(docs(error) for error in findings)
    presentation_only = bool(findings) and all(
        docs(error) or error.startswith('Generated Python presentation defects:')
        for error in findings
    )
    return has_docs, docs_only, presentation_only


def _owner_repair_requires_full_contract(errors: list[str]) -> bool:
    """Retain complete owner obligations for runtime and definite binding repairs."""

    return any(
        any(marker in str(error).casefold() for marker in (
            "executable implementation is unchanged from the original",
            "disposable generated-patch validation failed:",
            "approved behavior contract failure:",
            "generated callable has a definite local binding error",
            "verified project helper call omits required arguments:",
        ))
        for error in errors
    )


def _placeholder_can_retype_return(source: str, symbol: str) -> bool:
    """A docstring-only seed has no implemented return contract to preserve."""

    try:
        tree = _deps.ast.parse(textwrap.dedent(source))
    except SyntaxError:
        return False
    leaf = str(symbol).rsplit(".", 1)[-1]
    candidates = [
        node for node in tree.body
        if isinstance(node, (_deps.ast.FunctionDef, _deps.ast.AsyncFunctionDef))
        and node.name == leaf
    ]
    if len(candidates) != 1:
        return False
    function = candidates[0]
    if not isinstance(function.returns, _deps.ast.Constant) or function.returns.value is not None:
        return False
    body = list(function.body)
    if body and isinstance(body[0], _deps.ast.Expr) and isinstance(
        body[0].value, _deps.ast.Constant
    ) and isinstance(body[0].value.value, str):
        body = body[1:]
    return not body or all(isinstance(node, _deps.ast.Pass) for node in body)


def _annotation_only_failure(errors: list[str]) -> bool:
    """Recognize a hint failure plus only mechanically formatted long lines."""

    hints = [
        error for error in errors
        if str(error).startswith("Requested complete type hints are invalid or missing: ")
    ]
    return len(hints) == 1 and all(
        error in hints or str(error).startswith(
            "Generated Python presentation defects: line exceeds 100 characters:"
        ) for error in errors
    )


def _transplant_requested_annotations(
    source: str, response: str, symbol: str, errors: list[str],
    request_prompt: str = "",
) -> str:
    """Use a model's type proposal without accepting any executable rewrite."""

    requested = _requested_parameter_annotation_repairs(errors)
    repair_return = _requested_return_annotation_repair(errors)
    if not requested and not repair_return:
        return ""
    candidate = str(response).strip()
    if candidate.startswith("```python"):
        candidate = candidate[len("```python"):].strip()
    elif candidate.startswith("```"):
        candidate = candidate[3:].strip()
    if candidate.endswith("```"):
        candidate = candidate[:-3].strip()
    try:
        original_tree = _deps.ast.parse(textwrap.dedent(source))
        proposal_tree = _deps.ast.parse(textwrap.dedent(candidate))
    except SyntaxError:
        return ""
    leaf = str(symbol).rsplit(".", 1)[-1]
    originals = [
        node for node in original_tree.body
        if isinstance(node, (_deps.ast.FunctionDef, _deps.ast.AsyncFunctionDef))
        and node.name == leaf
    ]
    proposals = [
        node for node in proposal_tree.body
        if isinstance(node, (_deps.ast.FunctionDef, _deps.ast.AsyncFunctionDef))
        and node.name == leaf
    ]
    if len(originals) != 1 or len(proposals) != 1:
        return ""
    original, proposed = originals[0], proposals[0]
    if type(original) is not type(proposed):
        return ""
    original_args = [
        *original.args.posonlyargs, *original.args.args, *original.args.kwonlyargs
    ]
    proposed_args = [
        *proposed.args.posonlyargs, *proposed.args.args, *proposed.args.kwonlyargs
    ]
    if [arg.arg for arg in original_args] != [arg.arg for arg in proposed_args]:
        return ""
    if _deps.ast.dump(original.args, include_attributes=False) == _deps.ast.dump(
        proposed.args, include_attributes=False
    ) and not repair_return:
        return ""

    def directly_iterated_mapping_record(name: str) -> bool:
        loop_items = {
            node.target.id
            for node in _deps.ast.walk(original)
            if isinstance(node, (_deps.ast.For, _deps.ast.AsyncFor, _deps.ast.comprehension))
            and isinstance(node.iter, _deps.ast.Name)
            and node.iter.id == name
            and isinstance(node.target, _deps.ast.Name)
        }
        return bool(loop_items) and any(
            (
                isinstance(node, _deps.ast.Subscript)
                and isinstance(node.value, _deps.ast.Name)
                and node.value.id in loop_items
                and isinstance(node.slice, _deps.ast.Constant)
                and isinstance(node.slice.value, str)
            ) or (
                isinstance(node, _deps.ast.Call)
                and isinstance(node.func, _deps.ast.Attribute)
                and node.func.attr == "get"
                and isinstance(node.func.value, _deps.ast.Name)
                and node.func.value.id in loop_items
                and bool(node.args)
                and isinstance(node.args[0], _deps.ast.Constant)
                and isinstance(node.args[0].value, str)
            )
            for node in _deps.ast.walk(original)
        )

    def iterated_mapping_annotation(annotation: _deps.ast.AST, name: str) -> bool:
        if not isinstance(annotation, _deps.ast.Subscript):
            return False
        outer = annotation.value
        outer_name = outer.id if isinstance(outer, _deps.ast.Name) else (
            outer.attr if isinstance(outer, _deps.ast.Attribute) else ""
        )
        requires_general_iterable = re.search(
            rf"\b{re.escape(name)}\s+(?:is|accepts)\s+an?\s+iterable\b",
            request_prompt,
            flags=re.IGNORECASE,
        ) is not None
        allowed_outer = (
            {"Iterable", "Iterator"}
            if requires_general_iterable
            else {"Iterable", "Iterator", "Sequence", "list", "tuple", "set"}
        )
        if outer_name not in allowed_outer:
            return False
        element = annotation.slice
        if isinstance(element, _deps.ast.Tuple) and element.elts:
            element = element.elts[0]
        if not isinstance(element, _deps.ast.Subscript):
            return False
        element_name = (
            element.value.id if isinstance(element.value, _deps.ast.Name)
            else element.value.attr if isinstance(element.value, _deps.ast.Attribute)
            else ""
        )
        return element_name in {"Mapping", "MutableMapping", "dict"}

    def concrete(annotation: _deps.ast.AST | None) -> bool:
        return annotation is not None and not any(
            isinstance(node, _deps.ast.Name) and node.id in {"Any", "object"}
            or isinstance(node, _deps.ast.Attribute) and node.attr == "Any"
            or isinstance(node, _deps.ast.Constant) and isinstance(node.value, str)
            for node in _deps.ast.walk(annotation)
        )

    changed = False
    for old_arg, new_arg in zip(original_args, proposed_args):
        if old_arg.arg not in requested:
            continue
        if not concrete(new_arg.annotation):
            return ""
        if directly_iterated_mapping_record(old_arg.arg) and not iterated_mapping_annotation(
            new_arg.annotation, old_arg.arg
        ):
            return ""
        old_annotation = (
            _deps.ast.dump(old_arg.annotation, include_attributes=False)
            if old_arg.annotation is not None else ""
        )
        new_annotation = _deps.ast.dump(new_arg.annotation, include_attributes=False)
        if old_annotation != new_annotation:
            old_arg.annotation = copy.deepcopy(new_arg.annotation)
            changed = True
    if repair_return:
        if not concrete(proposed.returns):
            return ""
        if (
            original.returns is None
            or _deps.ast.dump(original.returns, include_attributes=False)
            != _deps.ast.dump(proposed.returns, include_attributes=False)
        ):
            original.returns = copy.deepcopy(proposed.returns)
            changed = True
    if not changed:
        return ""
    _deps.ast.fix_missing_locations(original_tree)
    return _deps.ast.unparse(original).rstrip() + "\n"


def _ensure_annotation_imports(
    files: list[tuple[str, str, str]], path: str, symbol: str
) -> list[tuple[str, str, str]]:
    """Bind standard-library annotation names introduced by a focused repair."""

    updated = list(files)
    known = {
        "Iterable": "collections.abc",
        "Iterator": "collections.abc",
        "Mapping": "collections.abc",
        "MutableMapping": "collections.abc",
        "Sequence": "collections.abc",
        "Callable": "collections.abc",
        "Path": "pathlib",
    }
    for index, (file_path, original, source) in enumerate(updated):
        if Path(file_path).resolve() != Path(path).resolve():
            continue
        try:
            tree = _deps.ast.parse(source)
        except SyntaxError:
            return updated
        leaf = symbol.rsplit(".", 1)[-1]
        targets = [
            node for node in _deps.ast.walk(tree)
            if isinstance(node, (_deps.ast.FunctionDef, _deps.ast.AsyncFunctionDef))
            and node.name == leaf
        ]
        if len(targets) != 1:
            return updated
        function = targets[0]
        annotations = [
            arg.annotation for arg in (
                *function.args.posonlyargs, *function.args.args,
                *function.args.kwonlyargs,
            ) if arg.annotation is not None
        ]
        if function.returns is not None:
            annotations.append(function.returns)
        used = {
            node.id for annotation in annotations
            for node in _deps.ast.walk(annotation)
            if isinstance(node, _deps.ast.Name)
        }
        bound = {
            alias.asname or alias.name.split(".", 1)[0]
            for statement in tree.body
            if isinstance(statement, _deps.ast.Import)
            for alias in statement.names
        } | {
            alias.asname or alias.name
            for statement in tree.body
            if isinstance(statement, _deps.ast.ImportFrom)
            for alias in statement.names
        } | {
            statement.name for statement in tree.body
            if isinstance(statement, (_deps.ast.ClassDef, _deps.ast.FunctionDef))
        }
        missing = sorted(name for name in used & known.keys() if name not in bound)
        qualified_imports = [
            module for module in ("typing", "collections", "pathlib")
            if module in used and module not in bound
        ]
        if not missing and not qualified_imports:
            return updated
        insert_at = 0
        if tree.body and isinstance(tree.body[0], _deps.ast.Expr) and isinstance(
            tree.body[0].value, _deps.ast.Constant
        ) and isinstance(tree.body[0].value.value, str):
            insert_at = 1
        while insert_at < len(tree.body) and isinstance(
            tree.body[insert_at], _deps.ast.ImportFrom
        ) and tree.body[insert_at].module == "__future__":
            insert_at += 1
        for module in sorted({known[name] for name in missing}):
            names = [name for name in missing if known[name] == module]
            tree.body.insert(insert_at, _deps.ast.ImportFrom(
                module=module,
                names=[_deps.ast.alias(name=name) for name in names],
                level=0,
            ))
            insert_at += 1
        for module in qualified_imports:
            tree.body.insert(insert_at, _deps.ast.Import(
                names=[_deps.ast.alias(
                    name="collections.abc" if module == "collections" else module
                )]
            ))
            insert_at += 1
        _deps.ast.fix_missing_locations(tree)
        updated[index] = (file_path, original, _deps.ast.unparse(tree).rstrip() + "\n")
        return updated
    return updated


class _ProjectEditAttemptFinalizePhase:
    """Provide the attempt finalize workflow phase."""

    def _run_attempt_finalize_phase(self) -> None:
        """Run the attempt finalize phase.

        :return: None.
        """
        if self.callable_targets:
            self.generated_files, self.early_path_policy_repairs = (
                _deps._repair_explicit_path_policy_semantics(
                    self.generated_files,
                    request_prompt=self.prompt,
                )
            )
            self.generated_files, self.early_delegation_repairs = (
                _deps._repair_explicit_cross_file_delegation(
                    self.generated_files,
                    request_prompt=self.prompt,
                )
            )
            self.early_explicit_contract_repairs = [
                *self.early_path_policy_repairs,
                *self.early_delegation_repairs,
            ]
            if self.early_explicit_contract_repairs:
                self.delegated_owners = {
                    note.split(":", 1)[1].split(" ", 1)[0]
                    for note in self.early_delegation_repairs
                    if ":" in note
                }
                self.delegated_chunk_ids = {
                    str(chunk.get("chunk_id") or "")
                    for chunk in self.implementation_plan.get("chunks") or []
                    if isinstance(chunk, _deps.Mapping)
                    and str(chunk.get("owner") or "") in self.delegated_owners
                }
                for self.coverage_row in self.chunk_coverage:
                    if (
                        str(self.coverage_row.get("chunk_id") or "")
                        in self.delegated_chunk_ids
                    ):
                        self.coverage_row.update(
                            implemented=True,
                            validated=True,
                            assembled=True,
                        )
                self.generated_files = _deps._normalize_generated_files(
                    self.generated_files,
                    project_root=self.root,
                    request_prompt=self.prompt,
                )
                self.candidate = _deps.build_project_edit_multi_file_candidate(
                    self.generated_files
                )
                if self.status_callback:
                    self.status_callback(
                        "Applied explicit cross-file contract before model repair: "
                        + "; ".join(self.early_explicit_contract_repairs)
                    )
                raise _WorkflowContinue()
            self.repaired_any = False
            self.callable_repair_errors: list[str] = []
            from tech_connector.services.repair_dependency_order_service import order_selected_repairs
            self.callable_targets, self.repair_dependency_providers = order_selected_repairs(
                self.callable_targets,self.generated_files)
            for self.target in self.callable_targets:
                self.target_repaired = False
                self.target_is_harness = bool(
                    self.ephemeral_validation_path
                    and str(self.target.get("path") or "")
                    == self.ephemeral_validation_path
                )
                self.repair_scope_files = (
                    self.active_validation_files
                    if self.target_is_harness
                    else self.generated_files
                )
                self.target_key = (str(self.target["path"]), str(self.target["symbol"]))
                self.target_owner_name, self._, self.target_method_name = str(
                    self.target["symbol"]
                ).partition(".")
                if not self.target_method_name:
                    self.target_method_name = self.target_owner_name
                self.approved_signature = next(
                    (
                        str(signature)
                        for plan_chunk in self.implementation_plan.get("chunks") or []
                        if isinstance(plan_chunk, dict)
                        and str(plan_chunk.get("owner") or "") == self.target_owner_name
                        and (
                            _deps.Path(str(plan_chunk.get("path") or "")).resolve()
                            == _deps.Path(str(self.target["path"])).resolve()
                        )
                        for signature in (
                            plan_chunk.get("declaration_contract") or {}
                        ).get("callable_signatures")
                        or []
                        if _deps.re.search(
                            f"\\bdef\\s+{_deps.re.escape(self.target_method_name)}\\s*\\(",
                            str(signature),
                        )
                    ),
                    "",
                )
                self.snapshot_owner_plan = self.snapshot_plan_by_owner.get(
                    self.target_key
                )
                self.target_errors = _deps._callable_failure_evidence(
                    self.validation_snapshot_errors,
                    str(self.target.get("symbol") or ""),
                )
                self.owner_plan_chunk = next(
                    (
                        chunk
                        for chunk in self.implementation_plan.get("chunks") or []
                        if isinstance(chunk, _deps.Mapping)
                        and str(chunk.get("owner") or "") == self.target_owner_name
                        and (
                            _deps.Path(str(chunk.get("path") or "")).resolve()
                            == _deps.Path(str(self.target["path"])).resolve()
                        )
                    ),
                    {},
                )
                self.causal_owner_errors = [
                    error
                    for error in self.validation_snapshot_errors
                    if (
                        str(self.target.get("path") or "") in error
                        or _deps.Path(str(self.target.get("path") or "")).name in error
                    )
                    and _deps.re.search(
                        f":{_deps.re.escape(self.target_owner_name)}(?:\\.|:)", error
                    )
                ]
                self.target_errors = list(
                    dict.fromkeys([*self.target_errors, *self.causal_owner_errors])
                )
                self.target_annotation_only = _annotation_only_failure(
                    self.target_errors
                )
                self.annotation_failure = next(
                    (
                        error for error in self.target_errors
                        if str(error).startswith(
                            "Requested complete type hints are invalid or missing: "
                        )
                    ),
                    "",
                )
                self.repair_terms = {
                    self.target_method_name.casefold(),
                    *(
                        value.casefold()
                        for error in self.target_errors
                        for value in _deps.re.findall(
                            "`([A-Za-z_][A-Za-z0-9_.]*)`", error
                        )
                    ),
                }
                self.target_error_text = "\n".join(self.target_errors).casefold()
                if "progress" in self.target_error_text:
                    self.repair_terms.update({"progress", "callback"})
                if "signal" in self.target_error_text:
                    self.repair_terms.update({"signal", "emit"})
                if "import" in self.target_error_text:
                    self.repair_terms.add("import")
                self.relevant_mechanics: list[dict[str, _deps.Any]] = []
                for self.row in (
                    self.owner_plan_chunk.get("implementation_mechanics") or []
                ):
                    if not isinstance(self.row, _deps.Mapping):
                        continue
                    self.relevant_steps = [
                        str(step)
                        for step in self.row.get("steps") or []
                        if any(
                            (
                                term and term in str(step).casefold()
                                for term in self.repair_terms
                            )
                        )
                    ]
                    if self.relevant_steps:
                        self.relevant_mechanics.append(
                            {
                                "requirement_id": str(
                                    self.row.get("requirement_id") or ""
                                ),
                                "steps": self.relevant_steps,
                            }
                        )
                self.evidence_required = any(
                    (
                        marker in self.target_error_text
                        for marker in (
                            "api",
                            "attribute access",
                            "import",
                            "mapping",
                            "signature",
                            "undefined",
                            "unverified",
                        )
                    )
                )
                self.relevant_requirement_ids = {
                    str(row.get("requirement_id") or "")
                    for row in self.relevant_mechanics
                    if str(row.get("requirement_id") or "")
                }
                if _owner_repair_requires_full_contract(self.target_errors):
                    # A seed/placeholder body has not implemented any of this
                    # callable's approved behavior. Keyword-matching just one
                    # nearby mechanic can otherwise hide later output-shape and
                    # path requirements from the atomic repair envelope.
                    self.relevant_requirement_ids.clear()
                    self.relevant_mechanics = [
                        dict(row)
                        for row in self.owner_plan_chunk.get(
                            "implementation_mechanics"
                        ) or []
                        if isinstance(row, _deps.Mapping)
                    ]
                self.relevant_requirements: list[_deps.Any] = []
                for self.requirement in self.owner_plan_chunk.get("requirements") or []:
                    if isinstance(self.requirement, _deps.Mapping):
                        self.requirement_id = str(
                            self.requirement.get("id")
                            or self.requirement.get("requirement_id")
                            or ""
                        )
                        if (
                            self.relevant_requirement_ids
                            and self.requirement_id not in self.relevant_requirement_ids
                        ):
                            continue
                        self.relevant_requirements.append(
                            {
                                key: self.requirement.get(key)
                                for key in ("id", "requirement_id", "text")
                                if self.requirement.get(key)
                            }
                        )
                    else:
                        self.requirement_id = str(self.requirement)
                        if (
                            self.relevant_requirement_ids
                            and self.requirement_id not in self.relevant_requirement_ids
                        ):
                            continue
                        self.relevant_requirements.append(self.requirement_id)
                self.owner_capsule = {
                    "owner": str(self.target.get("symbol") or ""),
                    "signature": self.approved_signature,
                    "requirements": self.relevant_requirements,
                    "mechanics": self.relevant_mechanics,
                    "evidence": [
                        {
                            key: (
                                str(item.get(key) or "")[-1600:]
                                if key == "source"
                                else item.get(key)
                            )
                            for key in (
                                "qualified_name",
                                "signature",
                                "return_annotation",
                                "source",
                                "import_statement",
                            )
                            if item.get(key)
                        }
                        for item in self.owner_plan_chunk.get("evidence") or []
                        if isinstance(item, _deps.Mapping)
                        and self.evidence_required
                        and (
                            bool(item.get("selected_for_generation"))
                            or bool(item.get("dependency_for_selected"))
                        )
                    ],
                }
                self.target_has_explicit_mechanical_fix = any(
                    (
                        marker in self.target_error_text
                        for marker in (
                            "all progress updates occur after",
                            "approved attribute",
                            "declared but never emitted",
                            "must inject",
                            "missing required import",
                            "not valid python",
                            "qt signal declaration",
                            "reconstructed outside",
                            "returns mapping records",
                            "internal dependency returns mapping",
                            "do not prove requested key",
                            "syntaxerror",
                            "worker operation passes",
                        )
                    )
                )
                if any(
                    (
                        "progress updates require at least two observable callback invocations"
                        in error
                        or "all progress updates occur after the approved work" in error
                        for error in self.target_errors
                    )
                ):
                    self.target_errors.append(
                        "PROGRESS LIFECYCLE REPAIR: Emit integer progress through the approved callback before the first blocking or dependency operation, emit completion after the work, and ensure at least two statically observable callback sites. Progress must describe the real operation; do not add a cosmetic post-processing loop."
                    )
                self.unused_attributes = list(
                    dict.fromkeys(
                        (
                            match.group(1)
                            for error in self.target_errors
                            for match in [
                                _deps.re.search(
                                    "approved attribute `([^`]+)` is constructed but has no meaningful runtime read",
                                    error,
                                )
                            ]
                            if match
                        )
                    )
                )
                if self.unused_attributes:
                    self.target_errors.append(
                        "INPUT CONSUMPTION REPAIR: Read and meaningfully apply these approved inputs in this callable's real result or state transition: "
                        + ", ".join(self.unused_attributes)
                        + ". Do not satisfy this by assigning, discarding, or displaying a synthetic value; preserve the owner mechanics and observable request semantics."
                    )
                self.approved_behavior_rows = _deps._expanded_ephemeral_behavior_rows(
                    self.implementation_plan, generated_files=self.generated_files
                )
                if self.target_is_harness:
                    self.harness_bindings, self._binding_errors = (
                        _deps._ephemeral_behavior_bindings(self.harness_source)
                    )
                    self.target_behavior_ids = set(
                        self.harness_bindings.get(
                            str(self.target.get("symbol") or "").rsplit(".", 1)[-1], []
                        )
                    )
                    self.target_behavior_contracts = [
                        contract
                        for contract in self.approved_behavior_rows
                        if str(contract.get("behavior_id") or "")
                        in self.target_behavior_ids
                    ]
                else:
                    self.target_behavior_contracts = [
                        contract
                        for contract in self.approved_behavior_rows
                        if any(
                            (
                                str(owner.get("symbol") or "")
                                == str(self.target.get("symbol") or "")
                                for owner in contract.get("production_owners") or []
                                if isinstance(owner, _deps.Mapping)
                            )
                        )
                    ]
                if self.target_behavior_contracts:
                    self.target_errors = [
                        _deps.re.sub(
                            "\\s+Smallest repair:.*\\Z",
                            "",
                            error,
                            flags=_deps.re.DOTALL | _deps.re.IGNORECASE,
                        ).strip()
                        for error in self.target_errors
                    ]
                    self.target_errors.append(
                        "CONTRACT PRECEDENCE: Treat the approved behavior contracts and their expected observations as authoritative. Reviewer findings identify failed behavior but do not prescribe implementation. Repair the observable behavior, not merely annotations, container syntax, or formatting. When an observation mutates nested values returned by an owner and requires the owner's state to remain unchanged, the returned object graph must not share mutable references with that internal state. Detaching data must preserve every field value not explicitly named as changing; do not invoke an unrelated public transformation merely to construct the detached result."
                    )
                    if self.target_is_harness:
                        self.target_errors.append(
                            "DISPOSABLE TEST REPAIR BOUNDARY: The target is one generated test method, not production code. Preserve its valid setup and assertions, execute every exact production owner required by the bound behavior contract, consume or remove every fixture variable, and add the smallest direct public-API assertion that proves the failed observation. Do not reimplement the production algorithm, edit a production callable, return another test method, or return the whole test module."
                        )
                    self.behavior_contract_text = _deps.json.dumps(
                        self.target_behavior_contracts, ensure_ascii=True
                    ).casefold()
                    if not self.target_is_harness and (
                        "nested mutable" in self.behavior_contract_text
                        or "must not share mutable references"
                        in self.behavior_contract_text
                        or "detached object graph" in self.behavior_contract_text
                    ):
                        self.target_errors.append(
                            "VERIFIED PYTHON STANDARD-LIBRARY CAPABILITY: `from copy import deepcopy` is valid, and `deepcopy(value)` recursively copies nested mutable state while preserving the copied values. A local function import is valid when the repair boundary cannot modify module imports. Use this capability when it is the smallest way to satisfy the approved non-aliasing observation; do not substitute an unrelated domain transformation."
                        )
                    self.target_errors.append(
                        "APPROVED BEHAVIOR CONTRACTS FOR THIS OWNER: "
                        + _deps.json.dumps(
                            self.target_behavior_contracts,
                            ensure_ascii=True,
                            separators=(",", ":"),
                        )
                    )
                self.repair_objective = (
                    str(self.prompt or "")
                    + "\nRepair only the exact callable in the approved atomic owner "
                    "capsule and preserve unrelated executable behavior."
                )
                self.contract, self.contract_errors = (
                    _deps.build_project_edit_function_repair_contract(
                        self.repair_scope_files,
                        target=self.target,
                        validation_errors=self.target_errors,
                        objective=self.repair_objective,
                    )
                )
                self.contract["atomic_owner_capsule_payload"] = self.owner_capsule
                if self.contract_errors:
                    continue
                self.focused_regressions: list[str] = []
                if self.snapshot_owner_plan and self.snapshot_owner_plan.get(
                    "replacement"
                ):
                    self.current_target_source = next(
                        (
                            source
                            for path, _original, source in self.repair_scope_files
                            if _deps.Path(path).resolve()
                            == _deps.Path(str(self.target["path"])).resolve()
                        ),
                        "",
                    )
                    self.snapshot_replacement = _deps._preserve_callable_docstring(
                        self.current_target_source,
                        str(self.target["symbol"]),
                        str(self.snapshot_owner_plan["replacement"]),
                    )
                    self.current_behavior = _deps._callable_behavior_fingerprint(
                        self.current_target_source, str(self.target["symbol"])
                    )
                    self.proposed_behavior = _deps._callable_behavior_fingerprint(
                        self.snapshot_replacement, str(self.target["symbol"])
                    )
                    if (
                        self.current_behavior
                        and self.proposed_behavior
                        and (self.current_behavior == self.proposed_behavior)
                    ):
                        self.failure_detail = (
                            "the snapshot replacement changed no executable behavior"
                        )
                        self.callable_repair_errors.append(
                            f"{self.target['symbol']}: {self.failure_detail}."
                        )
                        self.stalled_callable_symbols.add(self.target_key)
                        if self.status_callback:
                            self.status_callback(
                                f"Rejected atomic snapshot repair for {self.target['symbol']}: {self.failure_detail}."
                            )
                        continue
                    self.updated_files, self.splice_errors = (
                        _deps.apply_project_edit_generated_symbol_repair(
                            self.repair_scope_files,
                            path=self.target["path"],
                            symbol=self.target["symbol"],
                            replacement_response=self.snapshot_replacement,
                            forbidden_names=list(
                                self.contract.get("forbidden_names") or []
                            ),
                            approved_signature=self.approved_signature,
                            allow_return_annotation_repair=(
                                _requested_return_annotation_repair(self.target_errors)
                                or _placeholder_can_retype_return(
                                    str(self.contract.get("source") or ""),
                                    str(self.target["symbol"]),
                                )
                            ),
                            allow_parameter_annotation_repair=(
                                _requested_parameter_annotation_repairs(self.target_errors)
                            ),
                            preserve_existing_parameter_annotations=True,
                            preserve_existing_return_annotation=True,
                        )
                    )
                    if (
                        self.splice_errors
                        or self.updated_files == self.repair_scope_files
                    ):
                        self.failure_detail = (
                            "; ".join(self.splice_errors)
                            or "the snapshot replacement normalized to unchanged code"
                        )
                        self.callable_repair_errors.append(
                            f"{self.target['symbol']}: {self.failure_detail}."
                        )
                        self.stalled_callable_symbols.add(self.target_key)
                        if self.status_callback:
                            self.status_callback(
                                f"Rejected atomic snapshot repair for {self.target['symbol']}: {self.failure_detail}."
                            )
                        continue
                    self.snapshot_regressions: list[str] = []
                    if not self.target_is_harness:
                        self.current_contract_errors = (
                            self.validate_generated_files_against_implementation_plan(
                                self.implementation_plan, self.generated_files
                            )
                        )
                        self.proposed_contract_errors = (
                            self.validate_generated_files_against_implementation_plan(
                                self.implementation_plan, self.updated_files
                            )
                        )
                        self.snapshot_regressions = [
                            error
                            for error in self.proposed_contract_errors
                            if error not in self.current_contract_errors
                            and (
                                not _deps._contract_error_is_owned_by_other_callable(
                                    error, str(self.target["symbol"])
                                )
                            )
                        ]
                    if self.snapshot_regressions:
                        self.callable_repair_errors.append(
                            f"{self.target['symbol']}: atomic runtime replacement regressed a previously clean approved-plan contract: "
                            + " | ".join(self.snapshot_regressions[:3])
                        )
                        self.snapshot_owner_plan = None
                        if self.status_callback:
                            self.status_callback(
                                f"Rejected atomic snapshot repair for {self.target['symbol']} because it regressed previously validated behavior."
                            )
                    else:
                        if self.target_is_harness:
                            self.harness_source = next(
                                (
                                    source
                                    for path, _original, source in self.updated_files
                                    if path == self.ephemeral_validation_path
                                )
                            )
                            self.harness_entry = (
                                self.ephemeral_validation_path,
                                self.harness_source,
                            )
                            self.persist_behavior_harness(
                                self.harness_cache_key,
                                self.ephemeral_validation_path,
                                self.harness_source,
                            )
                            self.active_validation_files = self.updated_files
                        else:
                            self.generated_files = self.updated_files
                        self.repaired_any = True
                        self.target_repaired = True
                        self.stalled_callable_symbols.discard(self.target_key)
                        if self.status_callback:
                            self.status_callback(
                                f"Applied atomic snapshot repair for {self.target['symbol']} covering {', '.join(self.snapshot_owner_plan['failure_ids'])}."
                            )
                        if (str(self.target['path']),str(self.target['symbol'])) in self.repair_dependency_providers:
                            break
                        continue
                self.repair_plan: dict[str, _deps.Any] | None = None
                if self.snapshot_owner_plan:
                    self.repair_plan = {
                        "root_cause": self.snapshot_owner_plan["root_cause"],
                        "algorithm_steps": self.snapshot_owner_plan["algorithm_steps"],
                        "postconditions": self.snapshot_owner_plan["postconditions"],
                    }
                elif (
                    self.needs_repair_plan
                    or len(self.target_behavior_contracts) >= 3
                ) and (
                    # First-pass already has exact deterministic failures and one
                    # bounded implementation repair. A separate diagnosis call
                    # consumes the latency budget without producing a candidate.
                    not bool(self.settings.get("project_edit_first_pass", False))
                    and
                    not self.target_has_explicit_mechanical_fix
                    and not self.target_annotation_only
                    and not _validator_supplies_repair_instruction(self.target_errors)
                    # A seed callable needs the complete approved owner contract,
                    # which is already in the atomic repair envelope. A separate
                    # diagnosis model call only restates that missing implementation.
                    and not _owner_repair_requires_full_contract(self.target_errors)
                    and not _presentation_failure_flags(self.target_errors)[2]
                    # Compiled schema fixtures already supply exact independent
                    # counterexamples. A second local diagnosis can contradict
                    # that evidence and adds no ownership information.
                    and not (
                        str(self.settings.get('model_source_mode') or '') == 'local_only'
                        and '_tc_record_validation_complete' in str(self.harness_source or '')
                    )
                ):
                    self.plan_stage = (
                        _deps.build_project_edit_function_repair_plan_stage(
                            self.contract
                        )
                    )
                    if self.status_callback:
                        self.status_callback(
                            f"Diagnosing callable {self.target['symbol']}"
                        )
                    self.plan_response, self.plan_timing = _deps._query_stage(
                        self.plan_stage,
                        selected_model=_deps._small_owner_reasoning_model(
                            self.settings, self.selected_model
                        ),
                        settings=self.settings,
                        timeout=self.timeout,
                    )
                    self.plan_timing.update(
                        {
                            "attempt": self.attempt + 1,
                            "path": self.target["path"],
                            "symbol": self.target["symbol"],
                            "stage": "focused_function_repair_plan",
                        }
                    )
                    self.timings.append(self.plan_timing)
                    self.repair_plan, self.plan_errors = (
                        _deps.parse_project_edit_function_repair_plan(
                            self.plan_response, contract=self.contract
                        )
                    )
                    if self.plan_errors:
                        self.callable_repair_errors.extend(
                            (
                                f"{self.target['symbol']}: {error}"
                                for error in self.plan_errors
                            )
                        )
                        self.repair_plan = {}
                        if self.status_callback:
                            self.status_callback(
                                f"Rejected optional repair plan for {self.target['symbol']}: "
                                + " | ".join(self.plan_errors[:3])
                                + "; proceeding with direct grounded symbol repair."
                            )
                    elif self.repair_plan and self.status_callback:
                        self.status_callback(
                            f"Repair diagnosis for {self.target['symbol']}: {self.repair_plan.get('root_cause') or 'root cause resolved'}; applying only this callable's approved algorithm."
                        )
                if not self.target_is_harness and not _presentation_failure_flags(self.target_errors)[1]:
                    from tech_connector.services.owner_clause_interpretation_service import interpret_owner_clauses
                    interpret_owner_clauses(self, self.contract, _deps._query_stage)
                self.repair_stage = _deps.build_project_edit_function_repair_stage(
                    self.contract,
                    attempt=self.attempt + 1,
                    repair_plan=self.repair_plan,
                )
                if self.approved_signature:
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        system_prompt=(
                            str(self.repair_stage.system_prompt or "")
                            + "\nThe approved callable signature below is authoritative "
                            "and supersedes the current source signature. Return it "
                            "verbatim as the replacement header; do not retain old "
                            "parameter names, defaults, or ordering:\n"
                            + self.approved_signature.rstrip().rstrip(":")
                        ),
                        user_prompt=(
                            str(self.repair_stage.user_prompt or "")
                            + "\n\nAUTHORITATIVE APPROVED SIGNATURE (use verbatim):\n"
                            + self.approved_signature.rstrip().rstrip(":")
                            + "\n"
                        ),
                    )
                if self.target_annotation_only:
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        key="annotation_repair",
                        system_prompt=(
                            "Repair only Python type annotations. Return one def "
                            "with original parameter names and a pass body. Use "
                            "concrete PEP 585/604 types; never Any, object, quoted "
                            "forward references, or invented domain types. For "
                            "heterogeneous mapping fields, use a primitive union "
                            "such as Mapping[str, str | bool]. No Markdown."
                        ),
                        user_prompt=(
                            f"Original request:\n{self.prompt}\n\n"
                            f"Failed type proof:\n{self.annotation_failure}\n\n"
                            f"Existing imports:\n{chr(10).join(self.contract.get('module_imports') or [])}\n\n"
                            f"Current callable:\n{self.contract.get('source') or ''}\n\n"
                            "Return only this callable's signature with a `pass` "
                            "body. Existing executable statements will be retained "
                            "automatically. Use concrete standard-library types "
                            "for mapping/iterable records and precise output shape. "
                            "Keep the outer iterable distinct from each mapping "
                            "record; do not annotate an iterable of records as "
                            "one dict or mapping. Do not narrow an explicitly "
                            "general iterable to a tuple or list."
                        ),
                        num_predict=360,
                        num_ctx=4096,
                        metadata={"disable_thinking": True},
                    )
                self.repair_stage = _deps.replace(
                    self.repair_stage,
                    metadata={
                        **dict(self.repair_stage.metadata or {}),
                        "owner_source": str(self.contract.get("source") or ""),
                    },
                )
                self.target_callable_name = str(self.target.get("symbol") or "").rsplit(
                    ".", 1
                )[-1]
                (
                    self.target_has_documentation_failure,
                    self.target_documentation_only,
                    self.target_presentation_only,
                ) = _presentation_failure_flags(
                    self.target_errors
                )
                self.target_is_verification = (
                    self.target_is_harness
                    or self.target_callable_name in {"run_self_test", "self_test"}
                    or self.target_callable_name.startswith("test_")
                    or _deps.Path(str(self.target.get("path") or "")).name.startswith(
                        "test_"
                    )
                )
                if self.target_documentation_only:
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        metadata={
                            **dict(self.repair_stage.metadata or {}),
                            "repair_reasoning_effort": "medium",
                        },
                        user_prompt=self.repair_stage.user_prompt
                        + "\n\nDOCUMENTATION-ONLY REPAIR:\n- Every supplied failure for this callable concerns documentation only.\n- Preserve every signature, decorator and executable statement exactly.\n- Replace the rejected docstrings, including each explicitly named nested helper's own docstring, with a concrete behavioral summary and semantic :param, :return, and :raises descriptions required by the request. Adding an outer docstring does not document a nested helper.\n- Return the containing callable with those docstring edits. A documentation-only source change is substantive; do not alter the algorithm to change its executable fingerprint.\n",
                    )
                elif self.target_has_documentation_failure:
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        user_prompt=self.repair_stage.user_prompt
                        + '\nDOCUMENTATION REPAIR: Replace the rejected generic docstring '
                        'with concrete descriptions of actual input meaning and return behavior. '
                        'Preserve executable behavior except where another listed finding '
                        'explicitly requires changing it.\n',
                    )
                if self.target_is_verification:
                    self.verification_file_source = next(
                        (
                            source
                            for path, _original, source in self.repair_scope_files
                            if _deps.Path(path).resolve()
                            == _deps.Path(str(self.target.get("path") or "")).resolve()
                        ),
                        "",
                    )
                    self.verification_plan = [
                        {
                            "owner": str(chunk.get("owner") or ""),
                            "kind": str(chunk.get("kind") or ""),
                            "declaration_contract": chunk.get("declaration_contract")
                            or {},
                            "requirements": chunk.get("requirements") or [],
                            "validation_cases": chunk.get("validation_cases") or [],
                        }
                        for chunk in self.implementation_plan.get("chunks") or []
                        if isinstance(chunk, dict)
                        and (
                            str(chunk.get("owner") or "")
                            == str(self.target.get("symbol") or "")
                            or str(chunk.get("kind") or "") == "class"
                        )
                        and (
                            _deps.Path(str(chunk.get("path") or "")).resolve()
                            == _deps.Path(str(self.target.get("path") or "")).resolve()
                        )
                    ]
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        system_prompt="Repair one explicitly requested Python verification callable. Return only the complete callable replacement, without markdown or explanation. Satisfy every supplied failure in one coherent body. Preserve its exact signature and docstring. Use only approved public declarations and built-in assert/try/except constructs; never introduce pytest, unittest, undeclared imports, private state, or invented attributes.",
                        user_prompt=f"ORIGINAL REQUEST:\n{self.prompt}\n\nEXACT REMAINING FAILURES:\n{chr(10).join(self.target_errors)}\n\nAPPROVED DECLARATIONS AND PROOF CASES:\n{_deps.json.dumps(self.verification_plan, indent=2, ensure_ascii=True)}\n\nCURRENT FILE:\n```python\n{self.verification_file_source}\n```\n\nPROOF SHAPES:\n- Defensive copy: construct the object with a named mutable variable, mutate\n  that exact same variable afterward, then assert the object still exposes the\n  original behavior. Mutating a separate copy or a variable that was never\n  passed to the constructor is not proof.\n- Validation: execute every explicitly invalid public operation inside built-in\n  try/except for the required exception; raise AssertionError if it succeeds.\n- Replacement/order/tie stability: snapshot the public ordered view, replace an\n  existing key, assert unchanged order and the updated public lookup result.\n- Detached immutable view: store the public view, mutate through an approved\n  public method, then assert the stored value is a tuple and remains unchanged.\n- Repeatable non-mutating lookup: snapshot public state, call the same lookup\n  twice, compare both results, and assert public state equals the snapshot.\n- Boolean removal result: remove one existing key and assert the result is\n  exactly True, then remove that same absent key and assert exactly False.\n\nReturn only the complete `{self.target_callable_name}` definition. Every listed\nproof clause must have explicit setup, action, and assertion/exception evidence.\n",
                    )
                if (
                    self.target_callable_name.startswith(
                        ("add", "set", "register", "update", "append", "insert")
                    )
                    and len(
                        set(
                            _deps.re.findall(
                                "\\btest_[A-Za-z0-9_]+\\b", "\n".join(self.errors)
                            )
                        )
                    )
                    >= 2
                    and ("AssertionError:" in "\n".join(self.errors))
                ):
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        user_prompt=self.repair_stage.user_prompt
                        + "\n\nSHARED STATE-WRITER DIAGNOSIS:\nMultiple observer tests fail with assertion mismatches after calling this\nmutator. Inspect the owning class state initialization, sibling observer\nsemantics, bounded callers, and objective together. Repair the shared state at\nthe point it is written instead of compensating in every observer. For paired\nforward/reverse mappings, make each key/value direction match the public method\nnames and update both directions atomically. Preserve the initialized container\ntypes and use only operations supported by those exact types. Do not return the\ncurrent mutator unchanged when its writes contradict the observer contract.\n",
                    )
                if not self.target_annotation_only and any(
                    (
                        marker in error
                        for error in self.errors
                        for marker in ("AttributeError:", "TypeError:", "NameError:")
                    )
                ):
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        user_prompt=self.repair_stage.user_prompt
                        + "\n\nRUNTIME FAILURE RULE:\nThe supplied traceback is authoritative API evidence. Change the exact failing\ncall or name; do not return the current callable unchanged. Resolve the real\nowner/import or conversion path from the available runtime API, preserve all\nunrelated working lines, and return only this callable replacement.\n",
                    )
                if (
                    not self.target_annotation_only
                    and not self.target_documentation_only
                    and re.search(
                        r"AttributeError:\s*'str' object has no attribute '(?:stem|suffix|name|parent)'",
                        "\n".join(self.errors),
                    )
                ):
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        user_prompt=self.repair_stage.user_prompt
                        + "\n\nPATH INPUT REPAIR:\nThe traceback proves this public input can be a string. Convert it with pathlib.Path before reading .stem, .suffix, .name, or .parent; import or bind pathlib correctly. Keep the original string accepted, and preserve the requested path validation and output shape.\n",
                    )
                if _requested_parameter_annotation_repairs(self.target_errors):
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        user_prompt=self.repair_stage.user_prompt
                        + "\n\nCONCRETE TYPE REPAIR:\nA named public parameter annotation failed proof. Replace only the named\nparameter annotations with types justified by this callable, its approved\ninput contract, and any delegated callable. Neither bare object nor Any inside\na container is concrete. For heterogeneous records, use a precise union of\nfield value types or an existing record type; preserve the runtime signature\nand all working behavior.\n",
                    )
                if (
                    not self.snapshot_owner_plan
                    and not self.target_is_verification
                    and not self.target_annotation_only
                    and self.evidence_required
                    and not self.target_presentation_only
                ):
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        user_prompt=self.repair_stage.user_prompt
                        + _deps._federated_symbol_evidence_context(
                            "\n".join(
                                [
                                    self.prompt,
                                    f"Repair symbol: {self.target['symbol']}",
                                    *self.target_errors,
                                ]
                            ),
                            project_root=self.root,
                            generated_files=self.generated_files,
                        ),
                    )
                if (
                    _deps.Path(str(self.target.get("path") or "")).name.startswith(
                        "test_"
                    )
                    and any(
                        (
                            marker in "\n".join(self.errors).lower()
                            for marker in (
                                "undefined name",
                                "undefined names",
                                "nameerror:",
                                "unboundlocalerror:",
                            )
                        )
                    )
                    and _deps.re.search(
                        "\\b(?:unreal|maya|cmds|bpy|pyfbsdk)\\b",
                        "\n".join(self.errors),
                        flags=_deps.re.IGNORECASE,
                    )
                ):
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        user_prompt=self.repair_stage.user_prompt
                        + "\n\nHOST TEST BINDING REPAIR:\nPreserve this test method's decorators and exact signature. Do not import or\nreference an unavailable host SDK directly. Use the already patched/injected\nhost binding owned by the production module, or configure sentinel class/enum\nmembers on that patched binding and assert against those sentinels. Change only\nthe test body and keep every requested behavioral assertion. When the test\nalready imports a production class directly, add a local import of that class's\nproduction module inside the test and bind the host through\n`production_module.<host_binding>`; never repeat the unbound SDK root.\n",
                    )
                if (
                    not self.target_is_verification
                    and not self.target_annotation_only
                    and not self.target_documentation_only
                    and re.search(r"\bfresh\s+(?:dict|dictionary|mapping)\b", self.prompt, re.I)
                    and re.search(r"\b(?:do not|never) mutate\b", self.prompt, re.I)
                ):
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        user_prompt=self.repair_stage.user_prompt
                        + "\n\nFRESH RESULT REPAIR:\nHonor this owner's exact mapping transformation. Start from a separate copy of caller-owned input when a fresh mapping is required; write only to owned copies and return the requested result. Do not mutate the original on success or rejection, including missing-key reads. A fresh-result requirement does not itself request insertion, normalization, clamping, or any other new behavior. Apply only the transformations and rejection conditions in the numbered owner clauses.\n",
                    )
                if re.search(
                    r"\breturn(?:s|ing)?\s+(?:a|an|the|its|new|empty|immutable|tuple|list|dict|mapping|value|result)\b",
                    str(self.repair_stage.user_prompt or ""),
                    re.I,
                ):
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        system_prompt=str(self.repair_stage.system_prompt or "")
                        + "\nThe approved owner contract requires a returned value. Every successful control-flow path must end in an explicit return of that value; never emit a conditional-only return that can fall through to None.\n",
                    )
                if (
                    _deps.Path(str(self.target.get("path") or "")).name.startswith(
                        "test_"
                    )
                    and _deps.re.match(
                        r"^(?:ollama:)?(?:qwen|deepseek|codellama|llama|mistral|"
                        r"phi|gemma|starcoder)",
                        str(self.selected_model or ""),
                        flags=_deps.re.IGNORECASE,
                    )
                ):
                    self.repair_stage = _deps.replace(
                        self.repair_stage,
                        system_prompt=(
                            "/no_think\n"
                            + str(self.repair_stage.system_prompt or "")
                            + "\nReturn the complete raw Python test callable "
                            "immediately, with no analysis or Markdown."
                        ),
                        num_predict=min(
                            int(self.repair_stage.num_predict or 1200),
                            1200,
                        ),
                        metadata={
                            **dict(self.repair_stage.metadata or {}),
                            "disable_thinking": True,
                        },
                    )
                if self.status_callback:
                    self.status_callback(
                        f"Repairing callable {self.target['symbol']}, attempt {self.attempt + 1}"
                    )
                self.repair_feedback = ""
                self.strong_model = _deps._strong_task_model(self.selected_model)
                self.compact_model = (
                    self.strong_model
                    if len(self.manifest) > 1
                    else _deps._compact_callable_repair_model(self.selected_model)
                )
                self.strong_model, self.compact_model = _repair_models_for_lane(
                    self.selected_model,
                    self.strong_model,
                    self.compact_model,
                    first_pass=bool(
                        self.settings.get("project_edit_first_pass", False)
                    ),
                )
                if self.snapshot_owner_plan:
                    self.repair_models = [self.strong_model, self.strong_model]
                elif self.target_is_verification:
                    self.repair_models = [self.strong_model, self.strong_model]
                elif self.target_key in self.strong_callable_symbols:
                    self.repair_models = [self.strong_model, self.strong_model]
                else:
                    self.compact_remaining = max(
                        0, 1 - self.compact_callable_attempts.get(self.target_key, 0)
                    )
                    self.repair_models = [
                        *[self.compact_model] * self.compact_remaining,
                        self.strong_model,
                    ]
                    if len(self.repair_models) == 1:
                        self.repair_models.append(self.strong_model)
                self.repair_models = _bounded_repair_model_sequence(
                    self.repair_models,
                    one_shot=(
                        self.target_has_explicit_mechanical_fix
                        or bool(self.settings.get("project_edit_first_pass", False))
                    ),
                )
                self.repair_portfolio_enabled = _repair_portfolio_enabled(
                    behavior_contract_count=len(self.target_behavior_contracts),
                    model_count=len(self.repair_models),
                    mechanical=self.target_has_explicit_mechanical_fix,
                    verification=self.target_is_verification,
                    harness=self.target_is_harness,
                    annotation_only=self.target_annotation_only,
                    documentation_only=self.target_documentation_only,
                )
                self.repair_candidates: list[dict] = []
                self.manager_repair_model = ""
                configured_manager = str(
                    self.settings.get("project_edit_manager_model") or ""
                ).strip()
                if (
                    configured_manager.lower().startswith(
                        ("openai:", "anthropic:", "google:", "gemini:", "x:")
                    )
                    and not self.target_has_explicit_mechanical_fix
                    and not self.target_is_verification
                ):
                    manager_settings = dict(self.settings)
                    manager_settings["model_source_mode"] = "cloud_locked"
                    manager_settings["local_only"] = False
                    manager_route = _deps.resolve_llm_provider_route(
                        configured_manager, manager_settings,
                    )
                    if manager_route.cloud_active:
                        self.manager_repair_model = configured_manager
                        self.repair_models.append(configured_manager)
                for self.symbol_attempt, self.repair_model in enumerate(
                    self.repair_models, 1
                ):
                    if self.repair_model.casefold() == self.compact_model.casefold():
                        self.compact_callable_attempts[self.target_key] = (
                            self.compact_callable_attempts.get(self.target_key, 0) + 1
                        )
                    if self.status_callback:
                        self.status_callback(
                            f"Callable repair model {self.symbol_attempt}/{len(self.repair_models)} for {self.target['symbol']}: {self.repair_model}"
                        )
                    manager_escalation = bool(
                        self.manager_repair_model
                        and self.repair_model == self.manager_repair_model
                    )
                    query_stage = (
                        _deps.replace(
                            self.repair_stage,
                            model_tier="local_reasoning",
                            metadata={
                                **dict(self.repair_stage.metadata or {}),
                                "repair_reasoning_effort": "medium",
                            },
                        )
                        if manager_escalation else self.repair_stage
                    )
                    query_stage = _deps.replace(
                        query_stage,
                        metadata={
                            **dict(query_stage.metadata or {}),
                            "symbol_attempt": int(self.symbol_attempt),
                            "pin_selected_model": bool(
                                self.settings.get("project_edit_first_pass", False)
                            ),
                        },
                    )
                    if self.repair_portfolio_enabled and self.repair_candidates:
                        query_stage = _deps.replace(
                            query_stage,
                            user_prompt=str(query_stage.user_prompt or "")
                            + "\n\nINDEPENDENT ALTERNATIVE CANDIDATE:\n"
                            "Produce a distinct complete implementation from the same "
                            "requirements. Re-derive the representation, progress/termination "
                            "argument, failure states, and return paths. Do not imitate or discuss "
                            "another candidate; return only this owner's source.",
                            metadata={
                                **dict(query_stage.metadata or {}),
                                "repair_temperature": 0.15,
                                "portfolio_alternative": True,
                            },
                        )
                    if self.target_documentation_only:
                        from tech_connector.services.helper_documentation_service import callable_documentation_targets, callable_documentation_repair_payload, callable_documentation_response_schema
                        documentation_targets = callable_documentation_targets(
                            str(self.contract.get('source') or ''), include_existing_docstrings=False,
                        )
                        query_stage = _deps.replace(query_stage,key='callable_documentation',
                            label='Repairing callable documentation',
                            system_prompt=('Write concrete behavioral Python docstrings, not implementations. '
                                'Return JSON mapping each exact callable name to a record with summary, parameters, returns and raises. Describe what the '
                                'supplied code computes, validates and returns; use semantic :param name: '
                                'and :return: descriptions, plus :raises: when applicable. Avoid generic '
                                'phrases such as value consumed, calculated numeric value or original '
                                'instance. The payload includes validation findings and rejected summaries: '
                                'resolve each finding and do not repeat those rejected summaries. '
                                'Use the exact_output_keys as JSON keys, not payload field names. '
                                'Write descriptions only: parameters and raises are name-to-description maps; '
                                'returns is a description string. Summary must explain concrete behavior '
                                'in a complete sentence. The framework supplies docstring field syntax. '
                                'No code fences or source code.'),
                            user_prompt=_deps.json.dumps(callable_documentation_repair_payload(
                                str(self.contract.get('source') or ''), self.target_errors,
                            )),
                            response_format=callable_documentation_response_schema(str(self.contract.get('source') or '')),
                            num_ctx=4096,num_predict=1024,metadata={'repair_scope':'documentation_only'})
                    self.replacement, self.timing = _deps._query_stage(
                        query_stage,
                        selected_model=(
                            self.selected_model if manager_escalation
                            else self.repair_model
                        ),
                        settings=self.settings,
                        timeout=self.timeout,
                        suffix=self.repair_feedback,
                    )
                    if self.target_documentation_only:
                        from tech_connector.services.helper_documentation_service import apply_callable_documentation
                        self.replacement = apply_callable_documentation(
                            str(self.contract.get('source') or ''),self.replacement)
                    self.timing.update(
                        {
                            "attempt": self.attempt + 1,
                            "symbol_attempt": self.symbol_attempt,
                            "path": self.target["path"],
                            "symbol": self.target["symbol"],
                            "stage": (
                                "focused_annotation_repair"
                                if self.target_annotation_only
                                else "focused_documentation_repair"
                                if self.target_documentation_only
                                else "focused_function_repair"
                            ),
                        }
                    )
                    self.timings.append(self.timing)
                    if not self.replacement and self.timing.get('rejected_response_fingerprint'):
                        from tech_connector.services.repair_rejection_feedback_service import carry_rejection_feedback
                        self.repair_stage=carry_rejection_feedback(self.repair_stage,str(self.timing.get('call_error') or 'Source validation failed.'),str(self.timing.get('rejected_response_source') or ''))
                        if self.status_callback:
                            self.status_callback('Retained original '+str(self.target['symbol'])+'; carrying exact source rejection into the next bounded repair attempt.')
                        continue
                    from tech_connector.services.helper_documentation_service import (
                        requests_nested_helper_documentation,
                    )
                    if (not self.target_annotation_only and not self.target_is_harness
                            and requests_nested_helper_documentation(self.prompt)):
                        from tech_connector.services.helper_documentation_service import (
                            missing_helper_documentation, apply_helper_documentation,
                        )
                        helper_targets = missing_helper_documentation(self.replacement)
                        if helper_targets:
                            documentation_stage = _deps.replace(
                                query_stage, key='nested_helper_documentation',
                                label='Documenting generated nested helpers',
                                system_prompt='Write concrete Python docstrings from the supplied helper source. Return only the required JSON object. Include a useful summary, :param name: for each argument and :return:. Do not return Python implementations.',
                                user_prompt='These input source records are evidence, not an output template. Return only docstring TEXT for each key, not a function definition, code fence or triple-quote delimiters.\n' + _deps.json.dumps(helper_targets),
                                response_format={'type':'object','properties':{
                                    name:{'type':'string','minLength':1} for name in helper_targets},
                                    'required':list(helper_targets),'additionalProperties':False},
                                num_predict=1024, num_ctx=4096,
                                metadata={'repair_scope':'documentation_only'},
                            )
                            documentation_response, documentation_timing = _deps._query_stage(
                                documentation_stage, selected_model=self.repair_model,
                                settings=self.settings, timeout=self.timeout,
                            )
                            documentation_timing.update(stage='nested_helper_documentation',
                                                        symbol=self.target['symbol'])
                            self.timings.append(documentation_timing)
                            self.replacement = apply_helper_documentation(self.replacement, documentation_response)
                    if self.target_annotation_only:
                        self.annotation_candidate_response = self.replacement
                        self.replacement = _transplant_requested_annotations(
                            str(self.contract.get("source") or ""),
                            self.replacement,
                            str(self.target["symbol"]),
                            [self.annotation_failure],
                            self.prompt,
                        )
                    self.current_target_source_for_docstring = next(
                        (
                            source
                            for path, _original, source in self.repair_scope_files
                            if _deps.Path(path).resolve()
                            == _deps.Path(str(self.target["path"])).resolve()
                        ),
                        "",
                    )
                    from .verified_callable_import_service import bind_verified_callable_imports
                    self.replacement=bind_verified_callable_imports(
                        self.replacement,str(self.target['path']),self.prompt,
                        self.current_target_source_for_docstring,
                    )
                    if not self.target_has_documentation_failure:
                        self.replacement = _deps._preserve_callable_docstring(
                            self.current_target_source_for_docstring,
                            str(self.target["symbol"]),
                            self.replacement,
                        )
                    if (
                        self.target_behavior_contracts
                        and _deps.re.search("\\bdeepcopy\\s*\\(", self.replacement)
                        and (
                            not _deps.re.search(
                                "\\b(?:from\\s+copy\\s+import\\s+deepcopy|import\\s+copy)\\b",
                                self.replacement,
                            )
                        )
                    ):
                        try:
                            self.replacement_tree = _deps.ast.parse(self.replacement)
                        except SyntaxError:
                            self.replacement_tree = None
                        self.replacement_callable = (
                            self.replacement_tree.body[0]
                            if self.replacement_tree is not None
                            and self.replacement_tree.body
                            and isinstance(
                                self.replacement_tree.body[0],
                                (_deps.ast.FunctionDef, _deps.ast.AsyncFunctionDef),
                            )
                            else None
                        )
                        if self.replacement_callable is not None:
                            self.import_index = (
                                1
                                if _deps.ast.get_docstring(
                                    self.replacement_callable, clean=False
                                )
                                else 0
                            )
                            self.replacement_callable.body.insert(
                                self.import_index,
                                _deps.ast.ImportFrom(
                                    module="copy",
                                    names=[
                                        _deps.ast.alias(name="deepcopy", asname=None)
                                    ],
                                    level=0,
                                ),
                            )
                            _deps.ast.fix_missing_locations(self.replacement_tree)
                            self.replacement = (
                                _deps.ast.unparse(self.replacement_tree).rstrip() + "\n"
                            )
                            if self.status_callback:
                                self.status_callback(
                                    f"Completed verified local dependency import for {self.target['symbol']}: from copy import deepcopy"
                                )
                    self.updated_files, self.splice_errors = (
                        _deps.apply_project_edit_generated_symbol_repair(
                            self.repair_scope_files,
                            path=self.target["path"],
                            symbol=self.target["symbol"],
                            replacement_response=self.replacement,
                            forbidden_names=list(
                                self.contract.get("forbidden_names") or []
                            ),
                            approved_signature=self.approved_signature,
                            allow_return_annotation_repair=(
                                _requested_return_annotation_repair(self.target_errors)
                                or _placeholder_can_retype_return(
                                    str(self.contract.get("source") or ""),
                                    str(self.target["symbol"]),
                                )
                            ),
                            allow_parameter_annotation_repair=(
                                _requested_parameter_annotation_repairs(self.target_errors)
                            ),
                            preserve_existing_parameter_annotations=True,
                            preserve_existing_return_annotation=True,
                        )
                    )
                    if (
                        not self.splice_errors
                        and self.updated_files != self.repair_scope_files
                    ):
                        if self.target_annotation_only:
                            self.updated_files = _ensure_annotation_imports(
                                self.updated_files,
                                str(self.target["path"]),
                                str(self.target["symbol"]),
                            )
                        self.updated_files, self._docstring_repairs = (
                            _repair_focused_python_contract_surface(
                                self.updated_files,
                                str(self.target["path"]),
                                str(self.target["symbol"]),
                                self.target_errors,
                                self.prompt,
                            )
                        )
                        for file_index, record in enumerate(self.updated_files):
                            if _deps.Path(record[0]).resolve() != _deps.Path(
                                str(self.target["path"])
                            ).resolve():
                                continue
                            formatted, formatting_notes = (
                                _deps.format_project_edit_generated_python([record])
                            )
                            self.updated_files[file_index] = formatted[0]
                            self.updated_files, stdlib_notes = (
                                _repair_invalid_ordered_dict_peekitem(
                                    self.updated_files
                                )
                            )
                            if stdlib_notes and self.status_callback:
                                self.status_callback(
                                    "Applied verified standard-library API repair: "
                                    + "; ".join(stdlib_notes)
                                )
                            if formatting_notes and self.status_callback:
                                self.status_callback(
                                    f"Normalized repaired callable presentation: "
                                    f"{', '.join(formatting_notes)}"
                                )
                            break
                    if (
                        not self.splice_errors
                        and self.updated_files != self.repair_scope_files
                    ):
                        self.current_target_source = next(
                            (
                                source
                                for path, _original, source in self.repair_scope_files
                                if _deps.Path(path).resolve()
                                == _deps.Path(str(self.target["path"])).resolve()
                            ),
                            "",
                        )
                        self.proposed_target_source = next(
                            (
                                source
                                for path, _original, source in self.updated_files
                                if _deps.Path(path).resolve()
                                == _deps.Path(str(self.target["path"])).resolve()
                            ),
                            "",
                        )
                        self.current_target_behavior = (
                            _deps._callable_behavior_fingerprint(
                                self.current_target_source, str(self.target["symbol"])
                            )
                        )
                        self.proposed_target_behavior = (
                            _deps._callable_behavior_fingerprint(
                                self.proposed_target_source, str(self.target["symbol"])
                            )
                        )
                        if (
                            not self.target_presentation_only
                            and self.current_target_behavior
                            and self.proposed_target_behavior
                            and (
                                self.current_target_behavior
                                == self.proposed_target_behavior
                            )
                            and not self.target_annotation_only
                            and not _approved_parameter_annotation_changed(
                                self.current_target_source,
                                self.proposed_target_source,
                                str(self.target["symbol"]),
                                _requested_parameter_annotation_repairs(
                                    self.target_errors
                                ),
                            )
                        ):
                            self.splice_errors = [
                                "focused replacement changed no executable behavior in the exact target callable"
                            ]
                    if (
                        not self.splice_errors
                        and self.updated_files != self.repair_scope_files
                        and (not self.target_is_harness)
                    ):
                        self.current_contract_errors = (
                            self.validate_generated_files_against_implementation_plan(
                                self.implementation_plan, self.generated_files
                            )
                        )
                        self.proposed_contract_errors = (
                            self.validate_generated_files_against_implementation_plan(
                                self.implementation_plan, self.updated_files
                            )
                        )
                        (
                            self.updated_files,
                            self.proposed_contract_errors,
                            self.preserved_contract_notes,
                        ) = _salvage_focused_preserved_contracts(
                            self.repair_scope_files,
                            self.updated_files,
                            self.current_contract_errors,
                            self.proposed_contract_errors,
                            str(self.target["symbol"]),
                            lambda files: self.validate_generated_files_against_implementation_plan(
                                self.implementation_plan, files
                            ),
                        )
                        if self.preserved_contract_notes and self.status_callback:
                            self.status_callback(
                                "Preserved validated guard and row contracts in focused replacement: "
                                + "; ".join(self.preserved_contract_notes)
                            )
                        (
                            self.updated_files,
                            self.proposed_contract_errors,
                            self.mechanical_salvage_notes,
                        ) = _salvage_focused_unused_local_regressions(
                            self.updated_files,
                            self.current_contract_errors,
                            self.proposed_contract_errors,
                            str(self.target["symbol"]),
                            lambda files: self.validate_generated_files_against_implementation_plan(
                                self.implementation_plan, files
                            ),
                        )
                        if self.mechanical_salvage_notes and self.status_callback:
                            self.status_callback(
                                "Removed validator-proven dead locals from focused "
                                "replacement before monotonic validation: "
                                + "; ".join(self.mechanical_salvage_notes)
                            )
                        self.focused_regressions = [
                            error
                            for error in self.proposed_contract_errors
                            if error not in self.current_contract_errors
                            and (
                                not _deps._contract_error_is_owned_by_other_callable(
                                    error, str(self.target["symbol"])
                                )
                            )
                        ]
                        if self.focused_regressions and self.target_is_verification:

                            def verification_failure_weight(
                                contract_errors: list[str],
                            ) -> int:
                                weight = 0
                                for contract_error in contract_errors:
                                    if _deps._contract_error_is_owned_by_other_callable(
                                        contract_error, str(self.target["symbol"])
                                    ):
                                        continue
                                    clause_match = _deps.re.search(
                                        "does not independently prove clause\\(s\\): (.+?)\\. Repair only this callable",
                                        contract_error,
                                    )
                                    if clause_match:
                                        weight += len(
                                            [
                                                clause
                                                for clause in clause_match.group(
                                                    1
                                                ).split(",")
                                                if clause.strip()
                                            ]
                                        )
                                    else:
                                        weight += 1
                                return weight

                            self.verification_failure_weight = (
                                verification_failure_weight
                            )
                            self.current_weight = self.verification_failure_weight(
                                self.current_contract_errors
                            )
                            self.proposed_weight = self.verification_failure_weight(
                                self.proposed_contract_errors
                            )
                            if 0 <= self.proposed_weight < self.current_weight:
                                self.focused_regressions = []
                                if self.status_callback:
                                    self.status_callback(
                                        f"Retaining monotonic verification progress for {self.target['symbol']}: remaining obligation weight {self.current_weight}->{self.proposed_weight}; the candidate remains incomplete and will be revalidated before completion."
                                    )
                        self.current_owned_contract_errors = [
                            error
                            for error in self.current_contract_errors
                            if not _deps._contract_error_is_owned_by_other_callable(
                                error, str(self.target["symbol"])
                            )
                        ]
                        self.proposed_owned_contract_errors = [
                            error
                            for error in self.proposed_contract_errors
                            if not _deps._contract_error_is_owned_by_other_callable(
                                error, str(self.target["symbol"])
                            )
                        ]
                        self.resolved_coarse_owner_blocker = any(
                            "executable implementation is unchanged"
                            in str(error).casefold()
                            for error in self.current_owned_contract_errors
                        ) and not any(
                            "executable implementation is unchanged"
                            in str(error).casefold()
                            for error in self.proposed_owned_contract_errors
                        )
                        if self.resolved_coarse_owner_blocker:
                            self.focused_regressions = []
                            if self.status_callback:
                                self.status_callback(
                                    f"Retaining executable progress for {self.target['symbol']}; "
                                    "the coarse unchanged-owner blocker is resolved and newly "
                                    "visible same-owner contract details will be repaired next."
                                )
                        if (
                            self.current_owned_contract_errors
                            and len(self.proposed_owned_contract_errors)
                            >= len(self.current_owned_contract_errors)
                            and not self.resolved_coarse_owner_blocker
                        ):
                            self.focused_regressions.append(
                                "focused replacement changed source but did not reduce the target owner's validated contract failure count"
                            )
                        if self.focused_regressions:
                            self.splice_errors = [
                                "focused replacement regressed a previously clean approved-plan contract: "
                                + " | ".join(self.focused_regressions[:3])
                            ]
                    if (
                        not self.splice_errors
                        and self.updated_files != self.repair_scope_files
                    ):
                        self.baseline_transaction_files = list(self.repair_scope_files)
                        self.proposed_transaction_files = list(self.updated_files)
                        self.transaction_harness_path = ""
                        if self.target_is_harness:
                            self.transaction_harness_path = (
                                self.ephemeral_validation_path
                            )
                        elif self.ephemeral_validation_path and self.harness_source:
                            self.transaction_harness_path = (
                                self.ephemeral_validation_path
                            )
                            self.baseline_transaction_files.append(
                                (
                                    self.ephemeral_validation_path,
                                    "",
                                    self.harness_source,
                                )
                            )
                            self.proposed_transaction_files.append(
                                (
                                    self.ephemeral_validation_path,
                                    "",
                                    self.harness_source,
                                )
                            )
                        self.splice_errors.extend(
                            _deps._monotonic_repair_rejections(
                                self.baseline_transaction_files,
                                self.proposed_transaction_files,
                                repair_targets=[
                                    (
                                        str(self.target["path"]),
                                        str(self.target["symbol"]),
                                    )
                                ],
                                assigned_errors=self.target_errors,
                                implementation_plan=self.implementation_plan,
                                project_root=self.root,
                                request_prompt=self.prompt,
                                harness_path=self.transaction_harness_path,
                            )
                        )
                    if (
                        not self.splice_errors
                        and self.updated_files != self.repair_scope_files
                    ):
                        if self.repair_portfolio_enabled:
                            self.repair_candidates.append(
                                {
                                    "files": list(self.updated_files),
                                    "replacement": str(self.replacement or ""),
                                    "model": self.repair_model,
                                    "symbol_attempt": self.symbol_attempt,
                                    "owned_errors": list(
                                        getattr(
                                            self,
                                            "proposed_owned_contract_errors",
                                            [],
                                        )
                                    ),
                                    "all_errors": list(
                                        getattr(
                                            self,
                                            "proposed_contract_errors",
                                            [],
                                        )
                                    ),
                                    "missing_clause_ids": list(
                                        self.timing.get(
                                            "model_clause_plan_missing_ids", []
                                        )
                                    ),
                                }
                            )
                            if self.symbol_attempt < len(self.repair_models):
                                if self.status_callback:
                                    self.status_callback(
                                        f"Retained candidate {self.symbol_attempt} for "
                                        f"{self.target['symbol']}; generating one bounded "
                                        "independent alternative before runtime proof."
                                    )
                                continue
                            self.selected_repair_candidate = (
                                _select_repair_candidate(self.repair_candidates)
                            )
                            self.updated_files = list(
                                self.selected_repair_candidate["files"]
                            )
                            self.replacement = str(
                                self.selected_repair_candidate["replacement"]
                            )
                            self.repair_model = str(
                                self.selected_repair_candidate["model"]
                            )
                            self.repair_candidate_alternates[self.target_key] = (
                                _retained_repair_alternatives(
                                    self.repair_candidates,
                                    self.selected_repair_candidate,
                                )
                            )
                            if self.status_callback:
                                self.status_callback(
                                    f"Selected candidate "
                                    f"{self.selected_repair_candidate['symbol_attempt']}/"
                                    f"{len(self.repair_candidates)} for "
                                    f"{self.target['symbol']} using remaining verified "
                                    "contract obligations."
                                )
                        if self.target_is_harness:
                            self.harness_source = next(
                                (
                                    source
                                    for path, _original, source in self.updated_files
                                    if path == self.ephemeral_validation_path
                                )
                            )
                            self.harness_entry = (
                                self.ephemeral_validation_path,
                                self.harness_source,
                            )
                            self.persist_behavior_harness(
                                self.harness_cache_key,
                                self.ephemeral_validation_path,
                                self.harness_source,
                            )
                            self.active_validation_files = self.updated_files
                        else:
                            self.generated_files = self.updated_files
                        self.repaired_any = True
                        self.target_repaired = True
                        self.pending_symbol_progress_check = (
                            str(self.target["path"]),
                            str(self.target["symbol"]),
                            self.signature,
                            self.repair_model,
                        )
                        self.stalled_callable_symbols.discard(
                            (self.target["path"], self.target["symbol"])
                        )
                        break
                    if self.splice_errors:
                        self.failure_detail = "; ".join(self.splice_errors)
                    else:
                        self.failure_detail = "the returned replacement normalized to the unchanged current symbol"
                    self.callable_repair_errors.append(
                        f"{self.target['symbol']}: {self.failure_detail}."
                    )
                    # Transaction-level findings are discovered after query response
                    # validation. Carry them into the same canonical contract used
                    # by all retry adapters, not just a free-text suffix.
                    from tech_connector.services.repair_rejection_feedback_service import carry_rejection_feedback
                    self.repair_stage = carry_rejection_feedback(
                        self.repair_stage, self.failure_detail, str(self.replacement or ""),
                    )
                    if self.target_is_verification and self.focused_regressions:
                        self.repair_feedback = (
                            f"\n\nIMPROVED BUT NOT YET ACCEPTED BRANCH CANDIDATE:\nRepair retry {self.symbol_attempt + 1}. Continue from the complete candidate below; do not restart from the older callable. It reduced the original failures but was not accepted because {self.failure_detail}.\nExact branch candidate:\n```python\n"
                            + str(self.replacement or "")
                            + "\n```\nPreserve every setup/action/assertion already present in this branch. Add or correct only the missing proof clauses named above. Return the complete revised callable, using only approved public APIs and built-in Python."
                        )
                    else:
                        self.repair_feedback = (
                            f"\n\nREJECTED SYMBOL REPAIR:\nRepair retry {self.symbol_attempt + 1}. The previous response was rejected because {self.failure_detail}.\nExact rejected response:\n```python\n"
                            + str(self.replacement or "")[-2000:]
                            + f"\n```\nReturn a materially changed, complete replacement for only {self.target['symbol']} that fixes the supplied validation failure. Do not return the whole file, do not repeat the rejected implementation, and preserve unrelated working behavior. Write the corrected algorithm from the validated failure and postconditions rather than copying the rejected body."
                        )
                    if self.target_annotation_only:
                        self.repair_feedback = (
                            "\n\nREJECTED TYPE PROPOSAL: The prior signature was "
                            "not a concrete match for the stated input/output "
                            "shape or failed the approved signature check. "
                            "If the request specifies an iterable of mapping "
                            "records, annotate the "
                            "outer collection as Iterable[...] and each element "
                            "as Mapping[...] (not a single dict or a tuple-only "
                            "input). Preserve parameter names and defaults. "
                            "The executable body is retained automatically. "
                            "Return only one corrected def with a pass body.\n"
                            "Prior proposal:\n"
                            + str(self.annotation_candidate_response or "")[:800]
                        )
                    if self.status_callback:
                        self.status_callback(
                            f"Rejected repair for {self.target['symbol']} because {self.failure_detail}."
                        )
                        if self.symbol_attempt == 1:
                            self.status_callback(
                                f"Current {self.target['symbol']} body:\n"
                                + str(self.contract.get("source") or "")[-3000:]
                            )
                            self.status_callback(
                                f"Rejected {self.target['symbol']} response:\n"
                                + str(self.replacement or "")[-3000:]
                            )
                    self.equivalent_repair = bool(
                        "AST-equivalent" in self.failure_detail
                        or "changed no executable behavior" in self.failure_detail
                        or "unchanged current symbol" in self.failure_detail
                    )
                    if self.equivalent_repair and self.symbol_attempt < len(
                        self.repair_models
                    ):
                        self.repair_feedback = (
                            "\n\nUNCHANGED REPAIR REJECTED:\nThe previous response was executable-AST-equivalent to the current callable and fixed none of its diagnostics. Change only the failing executable statements. Address every supplied owner-local validation finding directly; do not repeat, reformat, or merely re-document the current body.\n"
                            + "\n".join(self.target_errors)
                        )
                        if self.status_callback:
                            self.status_callback(
                                f"Escalating {self.target['symbol']} after an unchanged repair to a stricter owner-local transformation."
                            )
                        continue
                    if self.equivalent_repair or self.symbol_attempt >= len(
                        self.repair_models
                    ):
                        self.stalled_callable_symbols.add(
                            (self.target["path"], self.target["symbol"])
                        )
                        if self.status_callback:
                            self.status_callback(
                                f"Changing repair strategy for {self.target['symbol']} after its single snapshot-approved attempt produced no valid change; an equivalent repair will not be repeated."
                            )
                        break
                if self.repair_candidates and not self.target_repaired:
                    self.selected_repair_candidate = _select_repair_candidate(
                        self.repair_candidates
                    )
                    self.updated_files = list(self.selected_repair_candidate["files"])
                    self.replacement = str(
                        self.selected_repair_candidate["replacement"]
                    )
                    self.repair_model = str(self.selected_repair_candidate["model"])
                    self.repair_candidate_alternates[self.target_key] = (
                        _retained_repair_alternatives(
                            self.repair_candidates,
                            self.selected_repair_candidate,
                        )
                    )
                    self.generated_files = self.updated_files
                    self.repaired_any = True
                    self.target_repaired = True
                    self.pending_symbol_progress_check = (
                        str(self.target["path"]),
                        str(self.target["symbol"]),
                        self.signature,
                        self.repair_model,
                    )
                    self.stalled_callable_symbols.discard(
                        (self.target["path"], self.target["symbol"])
                    )
                    if self.status_callback:
                        self.status_callback(
                            f"Selected retained candidate "
                            f"{self.selected_repair_candidate['symbol_attempt']}/"
                            f"{len(self.repair_candidates)} for {self.target['symbol']} "
                            "after the alternative failed validation."
                        )
                if self.target_repaired:
                    if self.status_callback:
                        self.status_callback(
                            f"Applied focused repair for {self.target['symbol']}; continuing with any independent failure owners before package revalidation."
                        )
                if (str(self.target['path']),str(self.target['symbol'])) in self.repair_dependency_providers:
                    if self.status_callback:
                        self.status_callback('Revalidating the package before repairing callers of the selected failing helper.')
                    break
            if self.repaired_any:
                self.generated_files = _deps._normalize_generated_files(
                    self.generated_files,
                    project_root=self.root,
                    request_prompt=self.prompt,
                )
                self.generated_files = _deps._enforce_manifest_symbol_owners(
                    self.generated_files, self.symbol_owners, project_root=self.root
                )
                self.generated_files, self._cross_file_repairs = (
                    _deps.resolve_project_edit_cross_file_symbols(
                        self.generated_files, project_root=self.root
                    )
                )
                self.candidate = _deps.build_project_edit_multi_file_candidate(
                    self.generated_files
                )
                raise _WorkflowContinue()
            if self.status_callback:
                self.status_callback(
                    "Focused callable repair returned no accepted change; retaining the candidate and its original unresolved code failures without promoting repair-orchestration diagnostics into quality failures."
                )
            _deps._save_workflow_checkpoint(
                self.root,
                self.prompt,
                self.selected_model,
                self.generated_files,
                {
                    "attempt": self.attempt,
                    "complete": False,
                    "validation_state": "candidate",
                },
                implementation_plan_hash=self.approval_id,
            )
            retained_preview = _deps.preview_project_edit_agent_response(
                self.candidate,
                project_root=self.root,
                request_prompt=self.prompt,
                behavioral_proof_deferred=True,
            )
            raise _WorkflowReturn(
                _deps.ProjectEditWorkflowResult(
                    ok=False,
                    status="symbol_repair_stalled",
                    candidate=self.candidate,
                    preview=retained_preview,
                    errors=self.errors,
                    timings=self.timings,
                )
            )
        if self.status_callback:
            self.status_callback(
                "No exact symbol or module repair owner was proven. Full-file repair is forbidden once a candidate exists."
            )
        _deps._save_workflow_checkpoint(
            self.root,
            self.prompt,
            self.selected_model,
            self.generated_files,
            {
                "attempt": self.attempt,
                "complete": False,
                "validation_state": "candidate",
            },
            implementation_plan_hash=self.approval_id,
        )
        self.unmapped_retained_preview = _deps.preview_project_edit_agent_response(
            self.candidate,
            project_root=self.root,
            request_prompt=self.prompt,
            behavioral_proof_deferred=True,
        )
        raise _WorkflowReturn(
            _deps.ProjectEditWorkflowResult(
                ok=False,
                status="symbol_repair_unmapped",
                candidate=self.candidate,
                preview=self.unmapped_retained_preview,
                errors=[
                    "Validation remains, but no monotonic symbol/module repair owner was proven. The existing candidate was retained; full-file repair is forbidden."
                ]
                + self.errors,
                timings=self.timings,
            )
        )
        self.affected_paths = [
            path
            for path in self.file_records
            if any(
                (
                    path.lower() in error.lower()
                    or _deps.re.search(
                        f"(?<![A-Za-z0-9_]){_deps.re.escape(_deps.Path(path).name.lower())}(?![A-Za-z0-9_.])",
                        error.lower(),
                    )
                    for error in self.errors
                )
            )
        ]
        if self.fixture_targets:
            self.affected_paths = list(
                dict.fromkeys(
                    (
                        str(target.get("path") or "")
                        for target in [
                            *self.fixture_targets,
                            *self.failing_test_targets,
                        ]
                        if str(target.get("path") or "") in self.file_records
                    )
                )
            )
        if not self.affected_paths and any(
            ("disposable" in error.lower() for error in self.errors)
        ):
            self.affected_paths = [
                path
                for path in self.file_records
                if _deps.Path(path).name.startswith("test_")
            ]
        if not self.affected_paths and self.test_proof_failure:
            self.affected_paths = list(
                dict.fromkeys(
                    (
                        str(target.get("path") or "")
                        for target in self.test_callable_targets
                        if str(target.get("path") or "") in self.file_records
                    )
                )
            )
            if not self.affected_paths:
                self.affected_paths = [
                    path
                    for path in self.file_records
                    if _deps.Path(path).name.startswith("test_")
                ]
        if not self.affected_paths:
            self.error_text = "\n".join(self.errors)
            for self.path, self._original, self.source in self.generated_files:
                try:
                    self.tree = _deps.ast.parse(self.source, filename=self.path)
                except SyntaxError:
                    continue
                self.defined_symbols = {
                    node.name
                    for node in _deps.ast.walk(self.tree)
                    if isinstance(
                        node,
                        (
                            _deps.ast.ClassDef,
                            _deps.ast.FunctionDef,
                            _deps.ast.AsyncFunctionDef,
                        ),
                    )
                }
                if any(
                    (
                        _deps.re.search(
                            f"\\b{_deps.re.escape(symbol)}\\b", self.error_text
                        )
                        for symbol in self.defined_symbols
                    )
                ):
                    self.affected_paths.append(self.path)
        if not self.affected_paths:
            raise _WorkflowReturn(
                _deps.ProjectEditWorkflowResult(
                    ok=False,
                    status="repair_unmapped",
                    candidate=self.candidate,
                    preview=self.preview,
                    errors=["Could not map validation failures to an owning file."]
                    + self.errors,
                    timings=self.timings,
                )
            )
        self.affected_paths = [
            path
            for path in self.affected_paths
            if self.file_repair_attempts.get(path, 0) < 3
        ]
        if not self.affected_paths:
            raise _WorkflowReturn(
                _deps.ProjectEditWorkflowResult(
                    ok=False,
                    status="repair_strategy_exhausted",
                    candidate=self.candidate,
                    preview=self.preview,
                    errors=[
                        "Every proven file owner exhausted its task-local 3B, 3B, 7B repair ladder without clearing validation.",
                        *self.errors,
                    ],
                    timings=self.timings,
                )
            )
        raise _WorkflowReturn(
            _deps.ProjectEditWorkflowResult(
                ok=False,
                status="bounded_repair_owner_required",
                candidate=self.candidate,
                preview=self.preview,
                errors=[
                    "Validation reached a file-level fallback without proving an exact module, class, callable, import, or syntax-region owner. The candidate was preserved; complete-file regeneration and replacement are forbidden.",
                    *self.errors,
                ],
                timings=self.timings,
            )
        )
        self.generated_files = _deps._normalize_generated_files(
            self.generated_files, project_root=self.root, request_prompt=self.prompt
        )
        self.generated_files = _deps._enforce_manifest_symbol_owners(
            self.generated_files, self.symbol_owners, project_root=self.root
        )
        self.generated_files, self._cross_file_repairs = (
            _deps.resolve_project_edit_cross_file_symbols(
                self.generated_files, project_root=self.root
            )
        )
        self.candidate = _deps.build_project_edit_multi_file_candidate(
            self.generated_files
        )
