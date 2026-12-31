"""Derive executable test requirements and check literal expectations."""
from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def _approved_behavior_contract_rows(
    implementation_plan: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Return behavior contracts whose owners were approved during planning."""

    rows: list[dict[str, Any]] = []
    for raw_contract in implementation_plan.get("behavior_contracts") or []:
        if not isinstance(raw_contract, Mapping):
            continue
        behavior_id = str(raw_contract.get("behavior_id") or "")
        requirement_id = str(raw_contract.get("requirement_id") or "")
        owners = [
            {
                "path": str(owner.get("path") or ""),
                "symbol": str(owner.get("symbol") or ""),
                "callable_name": str(owner.get("callable_name") or ""),
            }
            for owner in raw_contract.get("production_owners") or []
            if isinstance(owner, Mapping)
            and str(owner.get("path") or "")
            and str(owner.get("symbol") or "")
        ]
        expected = [
            str(value).strip()
            for value in raw_contract.get("expected_observations") or []
            if str(value).strip()
        ]
        operation = str(raw_contract.get("operation") or "").strip()
        if not behavior_id or not requirement_id or not owners or not operation or not expected:
            continue
        rows.append({
            "behavior_id": behavior_id,
            "requirement_id": requirement_id,
            "production_owners": owners,
            "polarity": str(raw_contract.get("polarity") or ""),
            "preconditions": [
                str(value).strip()
                for value in raw_contract.get("preconditions") or []
                if str(value).strip()
            ],
            "operation": operation,
            "expected_observations": expected,
            "execution_steps": [
                {
                    "step_id": str(step.get("step_id") or ""),
                    "phase": str(step.get("phase") or ""),
                    "chunk_id": str(step.get("chunk_id") or ""),
                    "callable_name": str(step.get("callable_name") or ""),
                    "instruction": str(step.get("instruction") or ""),
                    "requires": [
                        str(value)
                        for value in step.get("requires") or []
                        if str(value)
                    ],
                    "produces": [
                        str(value)
                        for value in step.get("produces") or []
                        if str(value)
                    ],
                    "invalidates": [
                        str(value)
                        for value in step.get("invalidates") or []
                        if str(value)
                    ],
                    "assertions": [
                        str(value)
                        for value in step.get("assertions") or []
                        if str(value)
                    ],
                }
                for step in raw_contract.get("execution_steps") or []
                if isinstance(step, Mapping)
            ],
        })
    return rows


def _ephemeral_behavior_bindings(
    harness_source: str,
) -> tuple[dict[str, list[str]], list[str]]:
    """Read explicit test-to-contract ownership from a disposable harness."""

    try:
        tree = ast.parse(harness_source, filename="<ephemeral_behavior_harness>")
    except SyntaxError as exc:
        return {}, [f"Disposable behavior harness did not parse: {exc}."]
    for statement in tree.body:
        if (
            isinstance(statement, (ast.Assign, ast.AnnAssign))
            and any(
                isinstance(target, ast.Name)
                and target.id == "__TECH_CONNECTOR_BEHAVIOR_BINDINGS__"
                for target in (
                    statement.targets
                    if isinstance(statement, ast.Assign)
                    else [statement.target]
                )
            )
        ):
            try:
                raw_bindings = ast.literal_eval(statement.value)
            except (TypeError, ValueError):
                return {}, [
                    "__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ must be a literal dict."
                ]
            if not isinstance(raw_bindings, dict):
                return {}, [
                    "__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ must be a literal dict."
                ]
            bindings = {
                str(test_name): [
                    str(value)
                    for value in (
                        behavior_ids
                        if isinstance(behavior_ids, (list, tuple))
                        else [behavior_ids]
                    )
                    if str(value)
                ]
                for test_name, behavior_ids in raw_bindings.items()
                if str(test_name)
            }
            return bindings, []
    return {}, [
        "Disposable behavior harness is missing the explicit "
        "__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ sidecar."
    ]


def _runtime_behavior_contract_targets(
    harness_source: str,
    errors: list[str],
    implementation_plan: Mapping[str, Any],
) -> tuple[set[str], list[dict[str, str]], list[dict[str, Any]]]:
    """Resolve failed disposable tests through approved sidecar ownership."""

    diagnostics = "\n".join(str(error) for error in errors)
    failing_tests = set(re.findall(r"\b(test_[A-Za-z0-9_]+)\b", diagnostics))
    bindings, binding_errors = _ephemeral_behavior_bindings(harness_source)
    if binding_errors or not failing_tests:
        return set(), [], []
    behavior_ids = {
        behavior_id
        for test_name in failing_tests
        for behavior_id in bindings.get(test_name, [])
    }
    source_behavior_ids = {
        re.sub(r"__owner_\d+$", "", behavior_id)
        for behavior_id in behavior_ids
    }
    contracts = [
        contract
        for contract in _approved_behavior_contract_rows(implementation_plan)
        if contract["behavior_id"] in source_behavior_ids
    ]
    targets = list({
        (owner["path"], owner["symbol"]): {
            "path": owner["path"],
            "symbol": owner["symbol"],
        }
        for contract in contracts
        for owner in contract["production_owners"]
    }.values())
    return behavior_ids, targets, contracts


def _is_historical_failure_context(requirement_text: str) -> bool:
    """Exclude a reported old crash from the desired behavior proof."""
    text = str(requirement_text or "").strip()
    return bool(
        re.search(
            r"\b(?:crash(?:es|ed)?|currently\s+(?:throws|raises|fails)|fails\s+with)\b",
            text,
            flags=re.IGNORECASE,
        )
        and not re.search(
            r"\b(?:must|should|shall|ensure|expected|expect|require|reject|prevent)\b",
            text,
            flags=re.IGNORECASE,
        )
    )


def _duplicate_status_field(requirement_text: str, owner_name: str = "") -> str:
    """Use the request's eligibility field when validating deduplication proof."""
    if re.search(
        r"\bfirst\s+active\s+spelling\b", requirement_text or "", re.IGNORECASE
    ):
        return "active"
    if re.search(r"\bselected\b", requirement_text or "", re.IGNORECASE) or (
        str(owner_name or "").startswith("collect_selected_")
    ):
        return "selected"
    return "enabled"


def _is_pure_harness_quality_clause(text: str) -> bool:
    """Leave pure documentation/annotation properties to their source validator."""
    source = str(text or '').strip()
    # Lists of Sphinx field names are often split into separate ledger clauses.
    # Strip only field markers, never their descriptions or behavioral prose.
    without_fields = re.sub(
        r":(?:params?\s+(?:[^:\s]+\s+)?[A-Za-z_]\w*|returns?|raises?(?:\s+[A-Za-z_]\w*)?)\s*:",
        '', source, flags=re.IGNORECASE,
    )
    field_tail = re.sub(r"\b(?:and|with)\b|[\s,.;]", '', without_fields, flags=re.IGNORECASE)
    if source != without_fields and not field_tail:
        return True
    if not re.search(r"\b(?:docstrings?|documentation|type\s+hints?|annotations?)\b", without_fields, re.I):
        return False
    if re.search(r"\b(?:reject|raises?|mutat\w*|invoke|calls?|execute|returns?|copies|copy|validat\w*|delete|remove|save|load|write\s+(?:files?|state)|preserve\s+(?:inputs?|state))\b", without_fields, re.I):
        return False
    return bool(re.match(
        r"^\s*(?:(?:also|please|pls)\s+)?(?:(?:add|include|provide|write|use)\s+)?"
        r"(?:(?:useful|proper|helpful|complete|public|project-style|a|an|and)\s+)*"
        r"(?:type\s+hints?|docstrings?|documentation|annotations?)\b", without_fields, re.I,
    ))


def _is_nonbehavioral_scope_clause(text: str) -> bool:
    """Leave file placement checks to the static artifact validator."""

    if re.fullmatch(
        r"\s*(?:(?:hey|please)\s+)*(?:fix|debug|edit|modify|change|touch)\s+"
        r"(?:`[^`]+\.py`|[A-Za-z0-9_./\\:-]+\.py)"
        r"(?:\s+only)?(?:\s+(?:pls|please))?[.!]?\s*",
        text, flags=re.IGNORECASE,
    ):
        return True
    return bool(re.fullmatch(
        r"\s*Implement\s+[A-Za-z_]\w*\([^)]*\)\s+in\s+\S+\.py\.?\s*",
        text,
        flags=re.IGNORECASE,
    ) or re.fullmatch(
        r"\s*(?:Only\s+(?:edit|modify|change|touch)|(?:edit|modify|change|touch)\s+only)\s+"
        r"(?:those|these|the\s+(?:named|listed|specified|requested))\s+"
        r"(?:(?:two|three|four|\d+)\s+)?(?:files|modules|paths)\.?\s*",
        text, flags=re.IGNORECASE,
    ))


def _propagated_cycle_exception_types(clause: str, request_contracts: str) -> list[str]:
    """Resolve an explicit cycle rejection that a caller must not mask."""
    if not re.search(r'\bnot\b[^.!?]*\b(?:hide|mask)\b[^.!?]*\bcycles?\b',clause,re.I):
        return []
    return list(dict.fromkeys(re.findall(
        r'\b(?:reject|raises?)\b[^.!?]*\bcycles?\b[^.!?]*\b([A-Z]\w*(?:Error|Exception))\b',
        request_contracts,flags=re.I)))


def _checks_path_containment(body: list[ast.stmt], base: str, requested: str) -> bool:
    """Recognize the complete ordered resolution policy, including rejection."""

    if len(body) != 7 or not isinstance(body[5], ast.Try):
        return False
    root, path, relative, extension, resolve, guard, result = body
    if not all(
        isinstance(stmt, ast.Assign)
        and len(stmt.targets) == 1
        and isinstance(stmt.targets[0], ast.Name)
        for stmt in (root, path)
    ):
        return False
    parent = root.targets[0].id
    candidate = path.targets[0].id
    if parent in (candidate, requested) or base == requested:
        return False
    if {"Path", "ValueError"}.intersection((base, requested, parent, candidate)):
        return False
    # Path.resolve already makes relative roots absolute. Match only a
    # no-argument absolute() on the same Path input, never a different receiver.
    if not re.fullmatch(
        rf"Path\({re.escape(base)}\)(?:\.absolute\(\))?\.resolve\(\)",
        ast.unparse(root.value),
    ):
        return False
    if (
        ast.unparse(path.value) != f"Path({requested})"
        or ast.unparse(relative) != f"if not {candidate}.is_absolute():\n    {candidate} = {parent} / {candidate}"
        or ast.unparse(extension) != f"if not {candidate}.suffix:\n    {candidate} = {candidate}.with_suffix('.fbx')"
        or ast.unparse(resolve) != f"{candidate} = {candidate}.resolve()"
        or ast.unparse(result) != f"return {candidate}"
        or len(guard.body) != 1
        or ast.unparse(guard.body[0]) != f"{candidate}.relative_to({parent})"
        or guard.orelse or guard.finalbody or len(guard.handlers) != 1
    ):
        return False
    handler = guard.handlers[0]
    if not isinstance(handler.type, ast.Name) or handler.type.id != "ValueError":
        return False
    if len(handler.body) != 1 or not isinstance(handler.body[0], ast.Raise):
        return False
    raised = handler.body[0].exc
    return raised is None or (
        isinstance(raised, ast.Call) and isinstance(raised.func, ast.Name)
        and raised.func.id == "ValueError"
    )


def _verified_path_delegates(files: list[tuple[str, str, str]]) -> set[tuple[Path, str]]:
    """Match a shared resolver and its direct callers in the same package."""

    if not any(".relative_to(" in source for _, _, source in files):
        return set()
    policies: set[tuple[Path, str]] = set()
    delegates: dict[tuple[Path, str], set[tuple[Path, str]]] = {}
    for filename, _, source in files:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        statements = tree.body[1:] if ast.get_docstring(tree) is not None else tree.body
        if not statements or not isinstance(statements[-1], ast.FunctionDef):
            continue
        function = statements[-1]
        args = function.args
        if (
            function.decorator_list or len(args.args) != 2 or args.posonlyargs
            or args.kwonlyargs or args.defaults or args.vararg or args.kwarg
        ):
            continue
        base, requested = (item.arg for item in args.args)
        body = function.body[1:] if ast.get_docstring(function) is not None else function.body
        path = Path(filename).resolve()
        imports = [ast.unparse(stmt) for stmt in statements[:-1]]
        if function.name in {"Path", "ValueError"}:
            continue
        if imports == ["from pathlib import Path"]:
            if _checks_path_containment(body, base, requested):
                policies.add((path, function.name))
            continue
        link = statements[-2] if len(statements) > 1 else None
        if (
            imports[:-1] not in ([], ["from pathlib import Path"])
            or not isinstance(link, ast.ImportFrom) or link.level != 1 or not link.module
            or "." in link.module or len(link.names) != 1 or len(body) != 1
        ):
            continue
        imported = link.names[0]
        target = imported.asname or imported.name
        if target in (function.name, base, requested):
            continue
        if ast.unparse(body[0]) == f"return {target}({base}, {requested})":
            key = (path.with_name(link.module + ".py"), imported.name)
            delegates.setdefault(key, set()).add((path, function.name))
    verified = set()
    for policy in policies:
        callers = delegates.get(policy, set())
        if len(callers) >= 2:
            for path, name in callers | {policy}:
                verified.update(((path, name), (path, path.stem)))
    return verified


def _expanded_ephemeral_behavior_rows(
    implementation_plan: Mapping[str, Any],
    *,
    generated_files: list[tuple[str, str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Return stable single-owner behaviors that still require runtime proof."""

    behavior_rows: list[dict[str, Any]] = []
    canonical_requirements: dict[str, str] = {}
    for source in [
        *(implementation_plan.get("requirements") or []),
        *(implementation_plan.get("requirement_ledger") or []),
        *(
            requirement
            for chunk in implementation_plan.get("chunks") or []
            if isinstance(chunk, Mapping)
            for requirement in chunk.get("requirements") or []
        ),
    ]:
        if isinstance(source, Mapping):
            requirement_id = str(source.get("id") or source.get("requirement_id") or "")
            requirement_text = str(source.get("text") or source.get("requirement") or "")
            if requirement_id and requirement_text:
                canonical_requirements.setdefault(requirement_id, requirement_text)
    deterministic_ui_classes: set[tuple[str, str]] = set()
    verified_path_delegates = _verified_path_delegates(generated_files or [])
    for path, _original, source in generated_files or []:
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            base_names = {
                (
                    base.id
                    if isinstance(base, ast.Name)
                    else base.attr
                    if isinstance(base, ast.Attribute)
                    else ""
                ).casefold()
                for base in class_node.bases
            }
            if any(
                base_name.endswith(("dialog", "widget", "window"))
                for base_name in base_names
                if base_name
            ):
                deterministic_ui_classes.add((
                    str(Path(path).resolve()),
                    class_node.name,
                ))
    for row in _approved_behavior_contract_rows(implementation_plan):
        # Documentation and annotation requirements are source properties, not
        # executable state transitions. The plan validator checks public
        # docstrings and requested type hints before the disposable harness.
        # Match the complete requirement so a mixed behavior/quality contract
        # cannot accidentally bypass runtime proof.
        requirement_text = canonical_requirements.get(
            str(row.get("requirement_id") or ""), ""
        ).strip()
        propagated_exceptions = _propagated_cycle_exception_types(
            requirement_text,'. '.join(canonical_requirements.values()))
        from tech_connector.services.condition_consequence_service import adjacent_exception_consequence
        for chunk in implementation_plan.get('chunks') or []:
            requirements = chunk.get('requirements') or []
            if not any(str(item.get('id') or item.get('requirement_id') or '') == str(row.get('requirement_id') or '') for item in requirements):
                continue
            context = adjacent_exception_consequence(requirement_text,
                [str(item.get('text') or '') for item in requirements])
            if context:
                propagated_exceptions = context['exception_types']
                row = {**row, 'condition_consequence_context':context['clause']}
                break
        if propagated_exceptions:
            row = {**row,'propagated_exception_types':propagated_exceptions}
        if _is_historical_failure_context(requirement_text):
            continue
        if generated_files is not None:
            from tech_connector.services.constant_invariant_service import constant_invariant_status
            if constant_invariant_status(requirement_text, generated_files) == 'proven':
                continue
        if generated_files is not None and re.fullmatch(
            r"(?:In [A-Za-z_][A-Za-z0-9_./\\-]*\.py )?add (?:useful|meaningful|complete|concrete|appropriate) type hints and (?:project-style )?public docstrings "
            r"with :param and :return: fields\.?",
            requirement_text,
            flags=re.IGNORECASE,
        ):
            continue
        if generated_files is not None and _is_pure_harness_quality_clause(requirement_text):
            continue
        if generated_files is not None and _is_nonbehavioral_scope_clause(requirement_text):
            continue
        if generated_files is not None:
            from tech_connector.services.source_api_contract_service import source_proves_public_api_clause
            if source_proves_public_api_clause(requirement_text, generated_files):
                continue
        owners = [
            dict(owner)
            for owner in row.get("production_owners") or []
            if isinstance(owner, Mapping)
        ]
        owner_capsules = owners or [{}]
        for owner_index, owner in enumerate(owner_capsules, start=1):
            callable_name = str(owner.get("callable_name") or "")
            if not callable_name:
                step_callables = list(dict.fromkeys(
                    str(step.get("callable_name") or "").strip()
                    for step in row.get("execution_steps") or []
                    if isinstance(step, Mapping)
                    and str(step.get("callable_name") or "").strip()
                ))
                if len(step_callables) == 1:
                    callable_name = step_callables[0]
            symbol = str(owner.get("symbol") or "")
            class_name = (
                symbol.rsplit(".", 1)[0]
                if "." in symbol
                else symbol
            )
            owner_path = str(owner.get("path") or "")
            if '.' not in symbol and generated_files is not None:
                class_name = ''
                for candidate_path, _original, candidate_source in generated_files:
                    if Path(candidate_path).resolve() != Path(owner_path).resolve():
                        continue
                    try:
                        candidate_tree = ast.parse(candidate_source)
                    except SyntaxError:
                        break
                    if any(isinstance(node, ast.ClassDef) and node.name == symbol
                           for node in candidate_tree.body):
                        class_name = symbol
                    break
            if (
                verified_path_delegates
                and not requirement_text
                and row["polarity"] == "success"
                and not row["execution_steps"]
                # This proof covers only path normalization. Broader behavior,
                # explicit steps and user-authored requirements stay in the harness.
                and re.fullmatch(
                    r"(?:resolve|normalize)\s+(?:(?:an?|the|contained|relative|absolute|"
                    r"project|export|file|shared)\s+)*paths?\.?",
                    row["operation"],
                    re.IGNORECASE,
                )
                and len(row["expected_observations"]) == 1
                and not row["preconditions"]
                and (Path(owner_path).resolve(), symbol) in verified_path_delegates
                and (Path(owner_path).resolve(), callable_name) in verified_path_delegates
            ):
                continue
            if (
                generated_files is not None
                and (
                    str(Path(owner_path).resolve()),
                    class_name,
                ) in deterministic_ui_classes
            ):
                continue
            owner_steps = [
                dict(step)
                for step in row.get("execution_steps") or []
                if isinstance(step, Mapping)
                and (
                    not callable_name
                    or str(step.get("callable_name") or "")
                    in {"", callable_name}
                )
            ]
            source_behavior_id = str(row.get("behavior_id") or "")
            capsule_behavior_id = (
                source_behavior_id
                if len(owner_capsules) == 1
                else f"{source_behavior_id}__owner_{owner_index}"
            )
            behavior_rows.append({
                **row,
                "behavior_id": capsule_behavior_id,
                "source_behavior_id": source_behavior_id,
                "requirement_text": canonical_requirements.get(
                    str(row.get("requirement_id") or ""), ""
                ),
                "production_owners": [owner] if owner else [],
                "execution_steps": owner_steps,
                "owner_execution": {
                    "symbol": symbol,
                    "class_name": class_name,
                    "callable_name": callable_name,
                    "must_construct_real_owner": bool(class_name),
                    "must_invoke_exact_callable": bool(callable_name),
                    "forbidden_patch_symbols": [
                        value
                        for value in {
                            symbol,
                            class_name,
                        }
                        if value
                    ],
                },
            })
            if generated_files is not None and not class_name:
                from tech_connector.services.proof_collaborator_service import local_collaborator_bindings
                collaborators = local_collaborator_bindings(owner_path, symbol, generated_files)
                if collaborators:
                    behavior_rows[-1]['owner_execution']['collaborator_bindings'] = collaborators
            canonical_clause = str(behavior_rows[-1].get('requirement_text') or '')
            if canonical_clause and behavior_rows[-1].get('polarity') == 'rejection' and not re.search(
                r'\b(?:reject|raises?|invalid|exception|forbid|refuse|validate|require|must)\b'
                r'|\b[A-Z]\w*(?:Error|Exception)\b', canonical_clause, re.I,
            ):
                # Boilerplate such as "return, preserve, or reject" in derived
                # mechanics cannot turn an explicitly positive clause negative.
                behavior_rows[-1]['polarity'] = 'transition'
    owner_test_names: dict[tuple[tuple[str, str, str], int], str] = {}
    owner_contract_counts: dict[tuple[str, str, str], int] = {}
    for row in behavior_rows:
        owner_execution = row.get("owner_execution") or {}
        owner_key = (
            str(owner_execution.get("symbol") or ""),
            str(owner_execution.get("class_name") or ""),
            str(owner_execution.get("callable_name") or ""),
        )
        contract_index = owner_contract_counts.get(owner_key, 0)
        owner_contract_counts[owner_key] = contract_index + 1
        # One contract per method gives a local model an exact, independently
        # observable target. Bundling unrelated clauses let one happy-path
        # assertion stand in for edge and rejection requirements.
        test_key = (owner_key, contract_index)
        if test_key not in owner_test_names:
            owner_slug = re.sub(
                r"[^A-Za-z0-9_]+",
                "_",
                "_".join(value for value in owner_key[1:] if value),
            ).strip("_").casefold() or "module_behavior"
            owner_test_names[test_key] = (
                f"test_{owner_slug}_{len(owner_test_names) + 1:03d}"
            )
        row["test_name"] = owner_test_names[test_key]
    from tech_connector.services.behavior_counterexample_service import (
        attach_counterexample_obligations,
    )

    # A protected declaration is checked against original source. It isn't
    # a mutable argument of the callable under test. Keep the original text
    # in the approved plan and the full request shown to the model.
    from tech_connector.services.explicit_edit_scope_service import protected_declarations
    names = set()
    for _, original, _ in generated_files or []:
        try:
            names.update(node.name for node in ast.parse(original or "").body
                         if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))
        except SyntaxError:
            continue
    for row in behavior_rows:
        clause = str(row.get("requirement_text") or "")
        protected = protected_declarations(clause, names)
        if protected:
            row["protected_source_names"] = sorted(protected)
    return attach_counterexample_obligations(behavior_rows)


def _bounded_append_oracle_errors(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    request_prompt: str,
    *,
    repair: bool = False,
) -> list[str]:
    """Spot literal disposable expectations that contradict bounded append semantics.

    Only straight-line calls and simple ``range(capacity)`` append loops are
    counted. Dynamic fixtures remain for the normal source-grounded audit.
    """

    if not (
        re.search(r"append\([^)]*\)\s+stores", request_prompt, re.IGNORECASE)
        and re.search(r"retain only the newest capacity events", request_prompt, re.IGNORECASE)
        and re.search(r"sequence starting at 1", request_prompt, re.IGNORECASE)
    ):
        return []

    capacities: dict[str, int] = {}
    owners: dict[str, int] = {}
    append_counts: dict[str, int] = {}
    expected_bindings: dict[str, ast.AST] = {}
    cleared_owners: set[str] = set()
    errors: list[str] = []

    def owner_call(node: ast.AST, method: str) -> str:
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == method
            and isinstance(node.func.value, ast.Name)
        ):
            return node.func.value.id
        return ""

    def integer_bound(node: ast.AST) -> int | None:
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return node.value
        if isinstance(node, ast.Name):
            return capacities.get(node.id)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = integer_bound(node.left), integer_bound(node.right)
            return left + right if left is not None and right is not None else None
        return None

    for statement in test.body:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
            if isinstance(target, ast.Name):
                expected_bindings[target.id] = statement.value
                if isinstance(statement.value, ast.Constant) and type(statement.value.value) is int:
                    capacities[target.id] = statement.value.value
                elif (
                    isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Name)
                    and statement.value.func.id == "EventJournal"
                    and statement.value.args
                ):
                    capacity_arg = statement.value.args[0]
                    capacity = (
                        capacity_arg.value
                        if isinstance(capacity_arg, ast.Constant)
                        and type(capacity_arg.value) is int
                        else capacities.get(capacity_arg.id)
                        if isinstance(capacity_arg, ast.Name)
                        else None
                    )
                    if isinstance(capacity, int) and capacity > 0:
                        owners[target.id] = capacity
                        append_counts[target.id] = 0

        direct_call = (
            statement.value
            if isinstance(statement, (ast.Assign, ast.Expr, ast.AnnAssign))
            else None
        )
        appended = owner_call(direct_call, "append")
        cleared = owner_call(direct_call, "clear")
        if appended in owners:
            append_counts[appended] += 1
        if cleared in owners:
            append_counts[cleared] = 0
            cleared_owners.add(cleared)

        if (
            isinstance(statement, ast.For)
            and isinstance(statement.iter, ast.Call)
            and isinstance(statement.iter.func, ast.Name)
            and statement.iter.func.id == "range"
            and len(statement.iter.args) in {1, 2}
        ):
            bounds = [integer_bound(arg) for arg in statement.iter.args]
            loop_count = (
                max(0, bounds[1] - bounds[0])
                if len(bounds) == 2 and all(bound is not None for bound in bounds)
                else max(0, bounds[0])
                if len(bounds) == 1 and bounds[0] is not None
                else None
            )
            if isinstance(loop_count, int) and loop_count >= 0:
                loop_appends = [
                    owner_call(body.value, "append")
                    for body in statement.body
                    if isinstance(body, (ast.Assign, ast.Expr, ast.AnnAssign))
                ]
                if len(statement.body) == 1 and len(loop_appends) == 1 and loop_appends[0] in owners:
                    append_counts[loop_appends[0]] += loop_count

        assertion = direct_call
        if not (
            isinstance(assertion, ast.Call)
            and isinstance(assertion.func, ast.Attribute)
            and assertion.func.attr == "assertEqual"
            and len(assertion.args) >= 2
        ):
            continue
        actual, expected = assertion.args[:2]
        if (
            isinstance(actual, ast.Call)
            and isinstance(actual.func, ast.Name)
            and actual.func.id == "len"
            and len(actual.args) == 1
            and isinstance(actual.args[0], ast.Name)
            and isinstance(expected, ast.Constant)
            and type(expected.value) is int
            and expected.value == 0
            and append_counts.get(actual.args[0].id, 0) > 0
        ):
            owner = actual.args[0].id
            if owner in owners:
                if repair:
                    expected.value = min(append_counts[owner], owners[owner])
                    errors.append(f"{test.name}: corrected empty retained-count oracle")
                else:
                    errors.append(
                        f"{test.name}: disposable oracle expects zero retained events "
                        "after a successful append without clear(), contradicting "
                        "the approved append-retention contract."
                    )
        owner = owner_call(actual, "since")
        if (
            not owner
            and isinstance(actual, ast.Attribute)
            and actual.attr == "events"
            and isinstance(actual.value, ast.Name)
        ):
            owner = actual.value.id
            if (
                owner in owners
                and owner not in cleared_owners
                and append_counts.get(owner, 0) > owners[owner]
                and isinstance(expected, ast.ListComp)
                and len(expected.generators) == 1
                and not expected.generators[0].ifs
                and isinstance(expected.generators[0].target, ast.Name)
                and isinstance(expected.elt, ast.Tuple)
                and expected.elt.elts
                and isinstance(expected.elt.elts[0], ast.Name)
                and expected.elt.elts[0].id == expected.generators[0].target.id
                and isinstance(expected.generators[0].iter, ast.Call)
                and isinstance(expected.generators[0].iter.func, ast.Name)
                and expected.generators[0].iter.func.id == "range"
                and len(expected.generators[0].iter.args) == 2
                and isinstance(expected.generators[0].iter.args[0], ast.Constant)
                and type(expected.generators[0].iter.args[0].value) is int
                and isinstance(expected.generators[0].iter.args[1], ast.BinOp)
                and isinstance(expected.generators[0].iter.args[1].op, ast.Add)
                and isinstance(expected.generators[0].iter.args[1].right, ast.Constant)
                and type(expected.generators[0].iter.args[1].right.value) is int
                and integer_bound(expected.generators[0].iter.args[1]) is not None
            ):
                start = expected.generators[0].iter.args[0]
                stop = expected.generators[0].iter.args[1]
                assert isinstance(stop, ast.BinOp) and isinstance(stop.right, ast.Constant)
                retained_first = append_counts[owner] - owners[owner] + 1
                if (
                    integer_bound(stop) - start.value == owners[owner]
                    and start.value != retained_first
                ):
                    if repair:
                        shift = retained_first - start.value
                        start.value = retained_first
                        stop.right.value += shift
                        errors.append(f"{test.name}: corrected retained-event list oracle")
                    else:
                        errors.append(
                            f"{test.name}: disposable list oracle expects first retained "
                            f"sequence {start.value}, but {append_counts[owner]} "
                            f"straight-line appends with capacity {owners[owner]} require "
                            f"first retained sequence {retained_first}."
                        )
            continue
        if (
            owner not in owners
            or owner in cleared_owners
            or append_counts.get(owner, 0) <= owners[owner]
            or len(actual.args) != 1
            or not isinstance(actual.args[0], ast.Constant)
            or actual.args[0].value != 0
            or actual.keywords
        ):
            continue
        if isinstance(expected, ast.Name):
            expected = expected_bindings.get(expected.id, expected)
        if not (
            isinstance(expected, ast.Call)
            and isinstance(expected.func, ast.Name)
            and expected.func.id == "tuple"
            and len(expected.args) == 1
            and isinstance(expected.args[0], ast.GeneratorExp)
        ):
            continue
        generator = expected.args[0]
        if not (
            isinstance(generator.elt, ast.Tuple)
            and generator.elt.elts
            and isinstance(generator.elt.elts[0], ast.BinOp)
            and isinstance(generator.elt.elts[0].op, ast.Add)
            and isinstance(generator.elt.elts[0].right, ast.Constant)
            and type(generator.elt.elts[0].right.value) is int
            and len(generator.generators) == 1
            and isinstance(generator.generators[0].target, ast.Name)
            and isinstance(generator.elt.elts[0].left, ast.Name)
            and generator.elt.elts[0].left.id == generator.generators[0].target.id
            and not generator.generators[0].ifs
            and isinstance(generator.generators[0].iter, ast.Call)
            and isinstance(generator.generators[0].iter.func, ast.Name)
            and generator.generators[0].iter.func.id == "range"
            and len(generator.generators[0].iter.args) == 1
        ):
            continue
        range_arg = generator.generators[0].iter.args[0]
        range_length = (
            range_arg.value
            if isinstance(range_arg, ast.Constant) and type(range_arg.value) is int
            else capacities.get(range_arg.id)
            if isinstance(range_arg, ast.Name)
            else None
        )
        if range_length != owners[owner]:
            continue
        expected_first = generator.elt.elts[0].right.value
        retained_first = append_counts[owner] - owners[owner] + 1
        if expected_first != retained_first:
            if repair:
                generator.elt.elts[0].right.value = retained_first
                errors.append(f"{test.name}: corrected first retained-sequence oracle")
            else:
                errors.append(
                    f"{test.name}: disposable oracle expects first retained "
                    f"sequence {expected_first}, but {append_counts[owner]} "
                    f"straight-line appends with capacity {owners[owner]} require "
                    f"first retained sequence {retained_first}."
                )
    return errors


def _literal_handoff_proof_errors(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    owner_name: str,
    request_prompt: str,
) -> list[str]:
    """Reject literal positive proof fixtures that contradict an FBX handoff API.

    This examines only values visible in the test source. Dynamic expressions
    remain for the normal runtime and source-grounded audit.
    """

    if not all(
        marker in request_prompt
        for marker in (
            "source_dcc must be",
            "asset_type must be",
            "fbx_path must be",
            "unreal_folder must be /Game",
            "unreal_folder/stem joined by one slash",
        )
    ):
        return []

    def allowed(field: str) -> set[str]:
        match = re.search(rf"\b{field} must be ([^.;]+)", request_prompt)
        return set(re.findall(r"'([^']+)'", match.group(1))) if match else set()

    assignments = {
        target.id: statement.value
        for statement in test.body
        if isinstance(statement, ast.Assign)
        for target in statement.targets
        if isinstance(target, ast.Name)
    }

    def literal(node: ast.AST, seen: frozenset[str] = frozenset()) -> Any:
        if isinstance(node, ast.Name) and node.id in assignments and node.id not in seen:
            return literal(assignments[node.id], seen | {node.id})
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.List, ast.Tuple)):
            values = [literal(value, seen) for value in node.elts]
            return values if isinstance(node, ast.List) else tuple(values)
        if isinstance(node, ast.Dict):
            if any(key is None for key in node.keys):
                return None
            return {
                literal(key, seen): literal(value, seen)
                for key, value in zip(node.keys, node.values)
            }
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"Path", "str"}
            and len(node.args) == 1
            and not node.keywords
        ):
            value = literal(node.args[0], seen)
            if isinstance(value, (str, Path)):
                return Path(value) if node.func.id == "Path" else str(value)
        return None

    permitted_dcc = allowed("source_dcc")
    permitted_types = allowed("asset_type")
    errors: list[str] = []
    for call in ast.walk(test):
        if not (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == owner_name
            and len(call.args) >= 2
        ):
            continue
        rows, folder = literal(call.args[0]), literal(call.args[1])
        if not isinstance(rows, (list, tuple)) or not isinstance(folder, str):
            continue
        if not (folder == "/Game" or re.fullmatch(
            r"/Game(?:/[A-Za-z_][A-Za-z0-9_]*)+/?", folder
        )):
            errors.append(f"{test.name}: disposable FBX proof uses an invalid positive Unreal folder")
        stems: list[str] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            dcc, asset_type = row.get("source_dcc"), row.get("asset_type")
            fbx_path, frame_range = row.get("fbx_path"), row.get("frame_range")
            if isinstance(dcc, str) and permitted_dcc and dcc.casefold() not in permitted_dcc:
                errors.append(f"{test.name}: disposable FBX proof uses an invalid positive source_dcc")
            if isinstance(asset_type, str) and permitted_types and asset_type not in permitted_types:
                errors.append(f"{test.name}: disposable FBX proof uses an invalid positive asset_type")
            if isinstance(fbx_path, (str, Path)):
                path = Path(fbx_path)
                if path.suffix.casefold() != ".fbx" or not re.fullmatch(
                    r"[A-Za-z_][A-Za-z0-9_]*", path.stem
                ):
                    errors.append(f"{test.name}: disposable FBX proof uses an invalid positive fbx_path")
                stems.append(path.stem)
            if asset_type == "static_mesh" and frame_range is not None:
                errors.append(f"{test.name}: disposable FBX proof gives a static mesh a frame range")
            if asset_type == "skeletal_mesh" and not (
                isinstance(frame_range, tuple)
                and len(frame_range) == 2
                and all(type(value) is int for value in frame_range)
                and frame_range[1] >= frame_range[0]
            ):
                errors.append(f"{test.name}: disposable FBX proof gives a skeletal mesh an invalid frame range")
        for assertion in ast.walk(test):
            if not (
                isinstance(assertion, ast.Call)
                and isinstance(assertion.func, ast.Attribute)
                and assertion.func.attr == "assertEqual"
                and len(assertion.args) >= 2
            ):
                continue
            expected = literal(assertion.args[1])
            if not isinstance(expected, (tuple, list)) or len(expected) != len(stems):
                continue
            for index, item in enumerate(expected):
                if not isinstance(item, dict) or "unreal_path" not in item:
                    continue
                approved = folder.rstrip("/") + "/" + stems[index]
                if item["unreal_path"] != approved:
                    errors.append(
                        f"{test.name}: disposable FBX proof expects unreal_path "
                        f"{item['unreal_path']!r}, but the request requires {approved!r}"
                    )
    return list(dict.fromkeys(errors))
