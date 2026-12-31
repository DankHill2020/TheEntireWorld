"""Build and parse constrained requests for class and function repairs."""
from __future__ import annotations

import ast
import json
import os
import re
import textwrap
from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.project_edit.models import ProjectEditPromptStage
from tech_connector.services.project_edit.schemas import PROJECT_EDIT_FUNCTION_REPAIR_PLAN_SCHEMA
from tech_connector.services.project_edit.source.symbols import summarize_project_edit_generated_interface
from tech_connector.services.project_edit.validation.hosts import _HOST_RUNTIME_MODULES
from tech_connector.services.project_edit.validation.widgets import _verified_installed_qt_symbol


def build_project_edit_cross_file_failure_notes(
    generated_files: list[tuple[str, str, str]],
    validation_errors: list[str],
) -> list[str]:
    """Describe shared undefined-name ownership failures for the architecture worker."""

    undefined_uses: dict[str, int] = {}
    for error in validation_errors:
        for match in re.finditer(
            r"Generated callables reference undefined names in ([^:]+):\s*([^;\n]+)",
            str(error),
        ):
            callable_count = max(
                1,
                sum(1 for value in match.group(1).split(",") if value.strip()),
            )
            for name in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", match.group(2)):
                undefined_uses[name] = undefined_uses.get(name, 0) + callable_count
    if not undefined_uses:
        return []

    owners: dict[str, list[str]] = {}
    for path_text, _original, source in generated_files:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in tree.body:
            names: list[str] = []
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                names = [node.name]
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names = [
                    target.id for target in targets if isinstance(target, ast.Name)
                ]
            for name in names:
                owners.setdefault(name, []).append(path_text)

    notes: list[str] = []
    for name, use_count in sorted(undefined_uses.items()):
        if use_count < 2:
            continue
        name_owners = list(dict.fromkeys(owners.get(name) or []))
        if len(name_owners) > 1:
            notes.append(
                f"Cross-file contract conflict: {name} is used unresolved by {use_count} callables "
                f"and is defined by multiple modules ({', '.join(name_owners)}). Select one "
                "canonical production owner and make every consumer depend on and import it."
            )
        elif not name_owners:
            notes.append(
                f"Cross-file contract gap: {name} is used unresolved by {use_count} callables "
                "but no generated module owns it. Add one canonical production owner and explicit "
                "dependency/import edges."
            )
    return notes


def project_edit_validation_failure_signature(
    validation_errors: list[str],
) -> tuple[str, ...]:
    """Normalize disposable failures to stable root-cause evidence."""

    facts: set[str] = set()
    for error in validation_errors:
        text = re.sub(
            r"tech_connector_patch_validation_[^\\/\s]+",
            "tech_connector_patch_validation_<temp>",
            str(error),
        )
        for line in text.splitlines():
            stripped = " ".join(line.strip().split())
            if not stripped:
                continue
            exception = re.match(
                r"^(?:[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)|AssertionError):\s*(.*)$",
                stripped,
            )
            if exception:
                normalized = re.sub(r"\bline\s+\d+\b", "line <n>", stripped)
                facts.add(normalized)
                continue
            if stripped.startswith((
                "Generated callables reference undefined names",
                "Generated production callables are placeholders",
                "New import could not be resolved",
                "Generated import is missing its manifest dependency edge",
                "Project-local import does not expose",
            )):
                facts.add(stripped)
    if facts:
        return tuple(sorted(facts))
    return tuple(sorted(
        re.sub(r"\bline\s+\d+\b", "line <n>", " ".join(str(item).split()))
        for item in validation_errors
    ))


def build_project_edit_function_repair_stage(
    contract: dict[str, Any],
    *,
    attempt: int = 1,
    repair_plan: dict[str, Any] | None = None,
) -> ProjectEditPromptStage:
    """Build a bounded callable-only repair worker from a validated contract."""

    contract = {**contract, 'advisory_repair_plan': dict(repair_plan or {})}

    requirements = "\n".join(
        f"- {value}" for value in contract.get("requirements") or []
    ) or "- preserve the objective behavior owned by this callable"
    imports = "\n".join(contract.get("module_imports") or []) or "(none)"
    module_symbols = ", ".join(contract.get("module_symbols") or []) or "(none)"
    generated_interfaces = "\n".join(
        contract.get("generated_interfaces") or []
    ) or "(none)"
    from tech_connector.services.read_only_dependency_evidence_service import dependency_interfaces
    verified_dependencies=dependency_interfaces(str(contract.get("objective") or ""),str(contract.get("path") or ""))
    if verified_dependencies:generated_interfaces += "\n"+verified_dependencies
    sibling_symbols = ", ".join(contract.get("sibling_symbols") or []) or "(none)"
    sibling_signatures = "\n".join(contract.get("sibling_signatures") or []) or "(none)"
    state_context = "\n\n".join(contract.get("state_context") or []) or "(none)"
    callsites = "\n\n".join(contract.get("callsite_excerpts") or []) or "(none)"
    forbidden_names = ", ".join(contract.get("forbidden_names") or []) or "(none)"
    symbol = str(contract.get("symbol") or "")
    owner_capsule = contract.get("atomic_owner_capsule_payload") or {}
    owner_requirement_lines = [
        str(requirement.get("text") or requirement.get("requirement") or "").strip()
        if isinstance(requirement, Mapping)
        else str(requirement).strip()
        for requirement in owner_capsule.get("requirements") or []
    ]
    owner_requirements = "\n".join(
        f"{index}. {requirement}"
        for index, requirement in enumerate(
            (line for line in owner_requirement_lines if line),
            start=1,
        )
    ) or "1. Preserve every behavior stated in the supplied owner capsule."
    from tech_connector.services.project_edit.generation.chunks import _build_owner_reasoning_checklist
    owner_reasoning_checklist = "\n".join(
        "- " + item
        for item in _build_owner_reasoning_checklist(
            [
                {"text": line}
                for line in owner_requirement_lines
                if line
            ]
        )
    )
    callable_name = symbol.rsplit(".", 1)[-1]
    verification_callable = (
        callable_name in {"run_self_test", "self_test"}
        or callable_name.startswith("test_")
    )
    plan_text = json.dumps(repair_plan or {}, indent=2)
    forbidden_set = {
        str(value) for value in contract.get("forbidden_names") or [] if str(value)
    }
    invalid_assertion_lines = {
        str(value).strip()
        for value in contract.get("invalid_assertion_lines") or []
        if str(value).strip()
    }
    source_lines = []
    for line in str(contract.get("source") or "").splitlines():
        if line.strip() in invalid_assertion_lines:
            indent = line[: len(line) - len(line.lstrip())]
            source_lines.append(
                f"{indent}# INVALID ASSERTION REMOVED BY CONTRACT"
            )
        elif any(re.search(rf"\b{re.escape(name)}\b", line) for name in forbidden_set):
            indent = line[: len(line) - len(line.lstrip())]
            source_lines.append(
                f"{indent}# INVALID FAILURE LINE REMOVED BY CONTRACT"
            )
        else:
            source_lines.append(line)
    bounded_source = "\n".join(source_lines)
    selective_lookup_hint = (
        "For each appended result, prove that specific record is enabled. "
        "A matching key in another enabled record does not prove the current "
        "source record is enabled; disabled duplicates can share keys. If "
        "selection is explicit, skip unselected enabled records and reject "
        "only requested names absent from the enabled set.\n"
        if (
            "selected_names" in bounded_source
            and any(
                "selective return predicate omits requested state(s): enabled"
                in str(error)
                for error in contract.get("all_validation_errors") or []
            )
        )
        else ""
    )
    dependency_names = list(dict.fromkeys(
        match.group(1)
        for error in contract.get("all_validation_errors") or []
        if (match := re.search(
            r"approved `using ([A-Za-z_]\w*)` dependency is never called",
            str(error),
        ))
    ))
    if not contract.get('owner_class'):
        from tech_connector.services.verified_delegation_guidance_service import required_delegate_names
        dependency_names=list(dict.fromkeys([*dependency_names,*required_delegate_names([*owner_requirement_lines,*[str(value) for value in contract.get('requirements') or []]],generated_interfaces,symbol)]))
    delegation_hint = (
        "Approved helper delegation is mandatory where the original clause requires it: call "
        + ", ".join(dependency_names)
        + " using the evidenced signature and consume its returned value as the source of truth. "
        "Do not substitute a competing calculation for the required helper call. Preserve owner-specific validation, including shared-scalar validation before empty loops when requested. Preserve the helper's exact return shape: scalar values are not mapping records. "
        "Forward original inputs and defaults unless the owner contract explicitly transforms them. Import verified external helpers inside this function when needed.\n"
        if dependency_names else ""
    )
    if contract.get("atomic_owner_capsule"):
        from tech_connector.services.owner_contract_prompt_service import compact_owner_behavior_feedback
        atomic_failures = "\n".join(
            f"- {compact_owner_behavior_feedback(str(value)) if os.environ.get('TECH_CONNECTOR_COMPACT_OWNER_CONTRACT') == '1' else value}"
            for value in contract.get("all_validation_errors") or []
        ) or f"- {contract.get('failure') or 'Repair the supplied callable contract.'}"
        return ProjectEditPromptStage(
            key="function_repair",
            label=f"Repairing {symbol}",
            system_prompt=(
                f"You own only the function named {contract.get('callable_name') or symbol.rsplit('.',1)[-1]}. Return that exact definition, not a helper definition or extra top-level declarations. "
                "You are a senior Python callable repair worker. Every supplied "
                "field is authoritative and must be satisfied. Return exactly one "
                "complete replacement function or method with the exact signature. "
                "Change the executable statements responsible for every listed "
                "failure. An unchanged, AST-equivalent, formatting-only, placeholder, "
                "module, class, diff, Markdown, JSON, or explanatory response is "
                "invalid. Preserve unrelated behavior and use only supplied evidence, "
                "visible imports, owner state, arguments, locals, and builtins. "
                "Include verified helper imports inside the function when needed. "
                "Do not restrict collection arguments to concrete list or tuple types unless the original request requires that restriction. "
                "Single-pass iterables must not be traversed in a precheck and then traversed again; snapshot once or process once." + "\n" + delegation_hint
            ),
            user_prompt=f"""EXACT REPAIR OWNER
{symbol}

ORIGINAL REQUEST (CONTEXT; REPAIR ONLY THIS OWNER)
{contract.get("objective") or ""}

EVERY APPROVED OWNER REQUIREMENT (ALL ARE MANDATORY)
{owner_requirements}

REQUIREMENT-DERIVED REASONING CHECKLIST (COMPLETE SILENTLY BEFORE CODE)
{owner_reasoning_checklist}

FAILURES THAT MUST ALL BE ABSENT AFTER THIS REPLACEMENT
{atomic_failures}

APPROVED OWNER CAPSULE
{json.dumps(
    contract.get("atomic_owner_capsule_payload") or {},
    ensure_ascii=True,
    separators=(",", ":"),
)}

Exact required signature
{contract.get("signature") or ""}

CURRENT CALLABLE TO REPLACE
```python
{bounded_source}
```

AVAILABLE MODULE IMPORTS
```python
{imports}
```

AVAILABLE GENERATED MODULE INTERFACES (READ-ONLY)
{generated_interfaces}

RELEVANT OWNER STATE
```python
{state_context}
```

RELEVANT CALLERS
```python
{callsites}
```

FINAL CHECK BEFORE RESPONDING
Trace one concrete input or state transition through the replacement for every
numbered owner requirement above. Check boundary branches before the common path,
including non-matching input types, missing keys, empty values, and mutation or
aliasing constraints when named. Compare executable AST behavior against CURRENT
CALLABLE TO REPLACE. Trace each called helper's declared return shape into this
owner's loop and field accesses: iterate scalar names or IDs as scalars, not as
mapping records, and do not substitute original input records for helper output.
{selective_lookup_hint}
{delegation_hint}
When a requirement says invalid input must raise, do not catch and suppress that
same exception (for example, `except ValueError: continue`) inside validation.
If it is equivalent or any requirement or listed failure
remains, revise it now. Keep the implementation concise: no explanatory comments,
redundant branches, or repeated copies of the requirements. Return only the
complete raw Python callable named
{contract.get("callable_name") or ""}.
""",
            num_predict=max(
                2000,
                min(2400, (len(bounded_source) // 2) + 768),
            ),
            model_tier="local_code",
            num_ctx=8192,
            timeout=120,
            no_progress_seconds=30,
            prefer_coder=True,
            coder_preference="standard",
            response_format="",
            metadata={
                "path": str(contract.get("path") or ""),
                "symbol": symbol,
                "signature_fingerprint": str(
                    contract.get("signature_fingerprint") or ""
                ),
                "owner_source": str(contract.get("source") or ""),
                "canonical_repair_contract": dict(contract),
                "atomic_prepared": True,
            },
        )
    return ProjectEditPromptStage(
        key="function_repair",
        label=f"Repairing {symbol}",
        system_prompt=(
            "You are a bounded senior Python function repair worker. Return exactly one complete "
            "replacement function or method. Preserve its exact signature and repair only the supplied "
            "failure. The replacement must be materially different from the supplied current "
            "implementation: returning the same body, an AST-equivalent body, or formatting-only "
            "changes is forbidden. Before responding, compare your replacement with the current "
            "implementation and confirm internally that an executable statement responsible for "
            "the failure changed. "
            + (
                "A verification callable may define a private local fixture class "
                "inside its own body, but must not return a class or add a module-level "
                "declaration. "
                if verification_callable
                else
                "Do not return or introduce a class, including a nested class inside "
                "the callable. When mutable closure state is needed, use a built-in "
                "mutable container captured by a nested function. "
            )
            + "Do not return a module, diff, Markdown, "
            "JSON, or explanation."
        ),
        user_prompt=f"""Original objective:
{contract.get("objective") or ""}

Callable owned by this worker:
{symbol}

Exact required signature:
{contract.get("signature") or ""}

Current implementation:
```python
{bounded_source}
```

Requirements owned by this file:
{requirements}

Imports already available in the module:
```python
{imports}
```

Available module symbols:
{module_symbols}
Symbols listed here because validation verified an installed public API owner may
be used even when their import is not present yet; deterministic import
normalization will add the verified owner import after this symbol repair.

Exact generated package interfaces already available:
```text
{generated_interfaces}
```
Call only methods shown in this interface readback; do not invent aliases or renamed variants.

Relevant sibling callables:
{sibling_symbols}

Sibling interfaces available to call:
```python
{sibling_signatures}
```

Owning class state initialization and class-level assignments:
```python
{state_context}
```
Preserve these container types and state invariants exactly.

Bounded callers and behavioral tests that define the input/output contract:
```python
{callsites}
```
Caller-local fixture names are evidence only. They do not exist inside the repaired callable and must not be copied.

Names proven invalid by the current failure and forbidden in the replacement:
{forbidden_names}

Assertion lines proven invalid by runtime validation and forbidden in the replacement:
{chr(10).join(sorted(invalid_assertion_lines)) or "(none)"}

Smallest matching disposable validation failure:
{contract.get("failure") or ""}

Complete owner validation snapshot:
{chr(10).join(contract.get("all_validation_errors") or [])}

{delegation_hint}

Approved repair micro-plan:
```json
{plan_text}
```

Return one complete replacement callable named {contract.get("callable_name") or ""}.
Keep the exact parameter list, defaults, async form, and decorators. Preserve
annotations unless a listed validation failure explicitly requires a type-hint change.
Use only arguments, local names, builtins, visible imports, and available module symbols.
If a new standard-library helper is needed only here, import it locally inside the callable.
Fix the root cause and preserve behavior outside this callable. Return raw Python only.
MANDATORY PRE-RETURN CHECK: compare the proposed callable against Current implementation.
Do not respond until the proposed body is materially different and the changed executable
logic directly addresses Smallest matching disposable validation failure. An identical,
AST-equivalent, comment-only, whitespace-only, or formatting-only response is invalid.
If this callable is a test, keep the original objective and accepted behavior as the
specification. Do not weaken assertions, delete coverage, or replace requested observable
behavior with assertRaises unless the objective or contract explicitly requires that error.
""",
        model_tier="local_code",
        num_ctx=6144 if attempt > 1 else 5120,
        num_predict=1100 if attempt > 1 else 850,
        timeout=90,
        no_progress_seconds=20,
        prefer_coder=True,
        coder_preference="standard",
        response_format="",
        metadata={
            "path": str(contract.get("path") or ""),
            "symbol": symbol,
            "signature_fingerprint": str(contract.get("signature_fingerprint") or ""),
            "owner_source": str(contract.get("source") or ""),
            "canonical_repair_contract": dict(contract),
        },
    )


def _class_source(source: str, node: ast.ClassDef) -> str:
    """Include decorators, which ast.get_source_segment on a class excludes."""
    start = min(node.lineno, *(d.lineno for d in node.decorator_list)) if node.decorator_list else node.lineno
    return "\n".join(source.splitlines()[start - 1:node.end_lineno])


def build_project_edit_class_repair_stage(
    generated_files: list[tuple[str, str, str]],
    *,
    path: str,
    class_name: str,
    objective: str,
    validation_errors: list[str],
    approved_contract: str = "",
) -> ProjectEditPromptStage:
    """Build a bounded class-chunk repair for a newly generated file."""

    contract_section = f"Approved contract:\n{approved_contract}\n\n" if approved_contract else ""
    target_context: list[str] = []
    package_interfaces: list[str] = []
    for file_path, _original, source in generated_files:
        package_interfaces.append(
            summarize_project_edit_generated_interface(file_path, source)
        )
        if Path(file_path).resolve() != Path(path).resolve():
            continue
        try:
            tree = ast.parse(source, filename=file_path)
        except SyntaxError:
            target_context.append(f"File: {file_path}\n```python\n{source}\n```")
            continue
        target_node = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == class_name
            ),
            None,
        )
        if target_node is not None:
            class_source = _class_source(source, target_node)
            target_context.append(f"File: {file_path}\n```python\n{class_source}\n```")
    return ProjectEditPromptStage(
        key="class_repair",
        label=f"Repairing class {class_name}",
        system_prompt=(
            "You are a bounded senior Python integration repair worker. Return exactly one "
            "complete replacement class declaration as raw Python. Do not return imports, a "
            "module, a diff, Markdown, JSON, or explanation."
        ),
        user_prompt=f"""Original objective:
{objective}

{contract_section}Class chunk to replace:
{class_name}

Exact current class source:
{chr(10).join(target_context) or "(class source unavailable)"}

Generated package interfaces:
{chr(10).join(package_interfaces)}

Complete deterministic validation failures:
- {chr(10).join(validation_errors)}

Repair this class as one coherent chunk. You may correct its constructor and method signatures when runtime proof
shows that the generated contract cannot represent the requested behavior. Preserve unrelated module-level records,
exceptions, functions, and classes. Use the exact visible APIs of sibling files. If a standard-library helper is
needed, import it locally inside the method that uses it. Do not invent exceptions or external APIs.
For an immutable record class, preserve actual immutability while correcting its fields so the requested producer,
storage, traversal, and execution operations can all use the same canonical record.
For a test class, repair setup and every affected test together, keep substantive coverage, call the production API
that directly owns each named behavior, and never weaken assertions merely to make the suite pass.
Return exactly one complete class named {class_name}.
""",
        model_tier="local_code",
        num_ctx=8192,
        num_predict=-1,
        timeout=120,
        no_progress_seconds=25,
        prefer_coder=True,
        coder_preference="standard",
        response_format="",
        metadata={
            "path": str(path),
            "symbol": str(class_name),
            "owner_source": "\n\n".join(target_context),
            "package_interfaces": list(package_interfaces),
            "approved_contract": str(approved_contract or ""),
            "all_validation_errors": list(validation_errors),
            "full_objective": str(objective or ""),
        },
    )


def build_project_edit_class_set_repair_stage(
    generated_files: list[tuple[str, str, str]],
    *,
    class_targets: list[tuple[str, str]],
    objective: str,
    approved_contract: str,
    validation_errors: list[str],
    repair_attempt: int = 1,
) -> ProjectEditPromptStage:
    """Build one coherent repair decision returned as independent class chunks."""

    target_names = [class_name for _path, class_name in class_targets]
    target_context: list[str] = []
    package_interfaces = [
        summarize_project_edit_generated_interface(file_path, source)
        for file_path, _original, source in generated_files
    ]
    for target_path, class_name in class_targets:
        target_source = next(
            (
                source
                for file_path, _original, source in generated_files
                if Path(file_path).resolve() == Path(target_path).resolve()
            ),
            "",
        )
        try:
            target_tree = ast.parse(target_source, filename=target_path)
        except SyntaxError:
            target_context.append(
                f"File: {target_path}\n```python\n{target_source}\n```"
            )
            continue
        target_node = next(
            (
                node
                for node in target_tree.body
                if isinstance(node, ast.ClassDef) and node.name == class_name
            ),
            None,
        )
        if target_node is not None:
            class_source = _class_source(target_source, target_node)
            target_context.append(
                f"File: {target_path}\n```python\n{class_source}\n```"
            )
    api_checklist: list[str] = []
    for target_path, class_name in class_targets:
        target_source = next(
            (
                source
                for file_path, _original, source in generated_files
                if file_path == target_path
            ),
            "",
        )
        try:
            target_tree = ast.parse(target_source)
        except SyntaxError:
            target_tree = ast.Module(body=[], type_ignores=[])
        target_class = next(
            (
                node
                for node in target_tree.body
                if isinstance(node, ast.ClassDef) and node.name == class_name
            ),
            None,
        )
        signatures = [
            f"{child.name}({ast.unparse(child.args)})"
            for child in (target_class.body if target_class is not None else [])
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            and not child.name.startswith("__")
        ]
        consumer_calls: set[str] = set()
        for file_path, _original, source in generated_files:
            if not Path(file_path).name.startswith("test_"):
                continue
            try:
                consumer_tree = ast.parse(source)
            except SyntaxError:
                continue
            instance_names = {
                target.id
                for assignment in ast.walk(consumer_tree)
                if isinstance(assignment, ast.Assign)
                and isinstance(assignment.value, ast.Call)
                and isinstance(assignment.value.func, ast.Name)
                and assignment.value.func.id == class_name
                for target in assignment.targets
                if isinstance(target, ast.Name)
            }
            consumer_calls.update(
                call.func.attr
                for call in ast.walk(consumer_tree)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id in instance_names
                and not call.func.attr.startswith("_")
            )
        api_checklist.append(
            f"- {class_name}: current public signatures: "
            + (", ".join(signatures) or "(none)")
            + "; consumer-called methods that must remain available: "
            + (", ".join(sorted(consumer_calls)) or "(none)")
        )
    bounded_journal_guidance = ""
    if (
        "sequence" in objective.casefold()
        and "capacity" in objective.casefold()
        and "since(" in objective.casefold()
    ):
        bounded_journal_guidance = (
            "Bounded journal invariant: keep the next sequence ID independent of the "
            "retained container and never reset it on clear. Store each ID with its "
            "event; capacity eviction removes only the oldest retained event. A since "
            "query compares IDs numerically, including zero or IDs already evicted, "
            "and returns tuple snapshots with copied payloads. Treat topic=None as "
            "no filter, but preserve/filter falsey non-None topics. Deep-copy on both "
            "append and read, and guard all state transitions with the same lock. "
            "When useful type hints are requested, annotate append's sequence "
            "result as int and since's sequence parameter as int with a "
            "tuple[tuple[int, object, object], ...] return. Write concrete "
            ":param: and :return: docstrings for every public method.\n"
        )
    return ProjectEditPromptStage(
        key="class_set_repair",
        label="Repairing coherent class chunks",
        system_prompt=(
            "You are a senior Python package integration repair worker. Return raw Python "
            "containing exactly the requested complete class declarations plus only the "
            "imports newly required by those declarations. Do not return unrelated "
            "declarations, module execution, diffs, Markdown, JSON, or explanation. "
            "Approved helper declarations that are not explicitly listed under Class "
            "chunks to replace together are preserved separately and must not be returned."
        ),
        user_prompt=f"""Original objective:
{objective}

Authoritative validated shared contract:
```json
{approved_contract}
```

Class chunks to replace together:
{chr(10).join(f"- {name}" for name in target_names)}

Mandatory public API preservation checklist:
{chr(10).join(api_checklist)}

Exact current target class sources:
{chr(10).join(target_context) or "(class source unavailable)"}

Generated package interfaces:
{chr(10).join(package_interfaces)}

Complete deterministic validation failures:
- {chr(10).join(validation_errors)}

Repair these declarations as one coherent package decision. All record fields, constructors, public method
signatures, stored state, consumers, and tests must agree exactly. You may correct generated signatures and immutable
record fields when runtime evidence proves the generated contract cannot represent the request. Preserve actual
immutability where requested. Use public APIs to construct every tested success, failure, cycle, missing, recovery,
and immutability state. Do not weaken tests or invent unrelated exceptions. Return each requested class exactly once.
Every loaded name must be a parameter, local binding, class/module member, builtin, or supplied import. Never read a
name from a different method's parameters. When one lock-owning method calls another, use an RLock or refactor the
private helper so it does not reacquire the lock. Every documented parameter must have an exact ``:param name:``
entry, and every value-returning callable must have ``:return:`` in its docstring.
{bounded_journal_guidance}
When TTL expiry and LRU recency are both required, keep the insertion timestamp separate from the recency ordering:
``get`` updates only recency, eviction observes recency, and lazy expiry removes the entry from every related index.
``__len__`` must count live entries after lazy expiry cleanup. Never use one timestamp field for both TTL and LRU.
The validated shared contract is authoritative over every generated signature and field shown in the broken package.
{"This is a repeated failed repair. Reconstruct the class APIs and tests from the objective and authoritative contract; do not preserve a broken generated signature, record layout, fixture, or hard-coded domain sentinel merely because it appears in current code." if repair_attempt > 1 else ""}
{"BOUNDED JOURNAL CONTRACT:" + chr(10) + bounded_journal_guidance if bounded_journal_guidance else ""}
""",
        model_tier="local_code",
        num_ctx=8192,
        num_predict=3000,
        timeout=150,
        no_progress_seconds=30,
        prefer_coder=True,
        coder_preference="standard",
        response_format="",
        metadata={
            "class_targets": list(class_targets),
            "symbols": list(target_names),
            "owner_source": "\n\n".join(target_context),
            "package_interfaces": list(package_interfaces),
            "approved_contract": str(approved_contract or ""),
            "api_checklist": list(api_checklist),
            "all_validation_errors": list(validation_errors),
            "full_objective": str(objective or ""),
            "repair_attempt": repair_attempt,
        },
    )


def build_project_edit_function_repair_plan_stage(
    contract: dict[str, Any],
) -> ProjectEditPromptStage:
    """Build a small reasoning stage that diagnoses one callable before coding."""

    callsites = "\n\n".join(contract.get("callsite_excerpts") or []) or "(none)"
    generated_interfaces = "\n".join(
        contract.get("generated_interfaces") or []
    ) or "(none)"
    state_context = "\n\n".join(contract.get("state_context") or []) or "(none)"
    forbidden = ", ".join(contract.get("forbidden_names") or []) or "(none)"
    owner_capsule = contract.get("atomic_owner_capsule_payload") or {}
    owner_requirement_lines = [
        str(requirement.get("text") or requirement.get("requirement") or "").strip()
        if isinstance(requirement, Mapping)
        else str(requirement).strip()
        for requirement in owner_capsule.get("requirements") or []
    ]
    owner_requirements = "\n".join(
        f"{index}. {requirement}"
        for index, requirement in enumerate(
            (line for line in owner_requirement_lines if line),
            start=1,
        )
    ) or "1. Preserve the complete approved callable contract."
    return ProjectEditPromptStage(
        key="function_repair_plan",
        label=f"Diagnosing {contract.get('symbol') or 'failing callable'}",
        system_prompt=(
            "You are a bounded code-repair diagnostician. Determine the root cause and a concrete "
            "algorithm for one callable from its signature, current body, callers, assertions, and "
            "failure. Return JSON only. Do not write Python."
        ),
        user_prompt=f"""Objective:
{contract.get("objective") or ""}

Callable and exact signature:
{contract.get("symbol") or ""}
{contract.get("signature") or ""}

Every approved owner requirement:
{owner_requirements}

Current body:
```python
{contract.get("source") or ""}
```

Caller and assertion evidence:
```python
{callsites}
```

Exact generated package interfaces:
```text
{generated_interfaces}
```

Owning class state initialization and class-level assignments:
```python
{state_context}
```

Validation failure:
{contract.get("failure") or ""}

Proven-invalid names that the implementation may not use:
{forbidden}

Return a minimal repair algorithm using only values actually available through the signature or visible module
interfaces. Include an algorithm step and concrete boundary case for every numbered owner requirement; a plan
that addresses only the reported symptom is incomplete. State exact output postconditions from the assertions. Do not invent paths, globals, fixtures, APIs,
or new parameters. Changing the callable signature is forbidden. If the existing inputs already contain the values
needed to compute an answer, derive it from those inputs instead of reacquiring unavailable external context.
Respect the concrete container types shown in class-state initialization. For query/report/find/list/order methods,
use local traversal state and local copies of counters; do not mutate persistent fields unless the contract explicitly
requires mutation. Identify how every requested observable state is made representable by the public input methods.
Keep every JSON string concise.
""",
        model_tier="local_semantic_verify",
        num_ctx=4096,
        num_predict=900,
        timeout=45,
        no_progress_seconds=15,
        prefer_coder=False,
        coder_preference="small",
        response_format=PROJECT_EDIT_FUNCTION_REPAIR_PLAN_SCHEMA,
    )


def parse_project_edit_function_repair_plan(
    response: str,
    *,
    contract: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Validate a function-repair diagnosis before a coder receives it."""

    try:
        payload = json.loads(str(response or ""))
    except (TypeError, ValueError) as exc:
        return {}, [f"Function repair plan JSON did not parse: {exc}"]
    if not isinstance(payload, dict):
        return {}, ["Function repair plan must be a JSON object."]
    errors: list[str] = []
    root_cause = str(payload.get("root_cause") or "").strip()
    algorithm_steps = [
        str(value).strip()
        for value in payload.get("algorithm_steps") or []
        if str(value).strip()
    ]
    preserve = [
        str(value).strip()
        for value in payload.get("preserve") or []
        if str(value).strip()
    ]
    postconditions = [
        str(value).strip()
        for value in payload.get("postconditions") or []
        if str(value).strip()
    ]
    if not root_cause:
        errors.append("Function repair plan omitted the root cause.")
    if not algorithm_steps:
        errors.append("Function repair plan omitted concrete algorithm steps.")
    if not postconditions:
        errors.append("Function repair plan omitted output postconditions.")
    combined_algorithm = " ".join([root_cause, *algorithm_steps]).lower()
    normalized_algorithm = re.sub(r"[`'\"*]", "", combined_algorithm)
    if re.search(
        r"\b(?:add|introduce|append|change|modify|extend)\b.{0,40}\b"
        r"(?:parameter|argument|signature)\b",
        combined_algorithm,
    ):
        errors.append("Function repair plan changes the callable signature.")
    for forbidden in (contract or {}).get("forbidden_names") or []:
        name = str(forbidden).lower()
        if name not in normalized_algorithm:
            continue
        safe_mentions = (
            f"remove {name}",
            f"avoid {name}",
            f"avoid using {name}",
            f"without {name}",
            f"do not use {name}",
            f"undefined variable {name}",
            f"undefined name {name}",
            f"undefined variable '{name}'",
            f"undefined name '{name}'",
        )
        if not any(value in normalized_algorithm for value in safe_mentions):
            errors.append(
                f"Function repair plan still depends on proven-invalid name {forbidden}."
            )
    contract_evidence = " ".join([
        str((contract or {}).get("objective") or ""),
        *[str(value) for value in (contract or {}).get("requirements") or []],
        *[str(value) for value in (contract or {}).get("callsite_excerpts") or []],
    ]).lower()
    if re.search(r"\brename(?:d|s)?\b", contract_evidence):
        has_identity_basis = bool(
            re.search(r"\b(?:digest|hash|content|identity|snapshot value|mapping value)\b", normalized_algorithm)
        )
        has_candidate_sets = bool(
            re.search(r"\bremoved\b", normalized_algorithm)
            and re.search(r"\badded\b", normalized_algorithm)
        )
        if not (has_identity_basis and has_candidate_sets):
            errors.append(
                "Rename repair plan must compute removed old keys and added new keys, pair only those "
                "candidates when their snapshot digest/content values match, process them deterministically, "
                "and remove paired paths from the added and removed outputs."
            )
    return {
        "root_cause": root_cause,
        "algorithm_steps": algorithm_steps,
        "preserve": preserve,
        "postconditions": postconditions,
    }, errors


def build_project_edit_function_repair_contract(
    generated_files: list[tuple[str, str, str]],
    *,
    target: dict[str, str],
    validation_errors: list[str],
    objective: str,
    requirements: list[str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Describe one failing callable without handing the worker its whole file."""

    path = str(target.get("path") or "")
    symbol = str(target.get("symbol") or "")
    module_source = next(
        (
            source
            for path_text, _original, source in generated_files
            if Path(path_text).resolve() == Path(path).resolve()
        ),
        "",
    )
    if not path or not symbol or not module_source:
        return {}, ["Function repair target is incomplete or no longer exists."]
    parts = symbol.split(".")
    target_source_override = ""
    try:
        tree = ast.parse(module_source, filename=path)
    except SyntaxError as exc:
        source_lines = module_source.splitlines(keepends=True)
        class_name = parts[0] if len(parts) == 2 else ""
        callable_name = parts[-1]
        active_class = ""
        class_indent = -1
        target_start = -1
        target_end = len(source_lines)
        target_indent = ""
        definition_line = -1
        for line_index, line in enumerate(source_lines):
            stripped = line.lstrip()
            if not stripped:
                continue
            indent_text = line[:len(line) - len(stripped)]
            indent_size = len(indent_text.expandtabs(4))
            class_match = re.match(
                r"class\s+([A-Za-z_][A-Za-z0-9_]*)\b",
                stripped,
            )
            if class_match:
                active_class = class_match.group(1)
                class_indent = indent_size
                continue
            if active_class and indent_size <= class_indent:
                active_class = ""
                class_indent = -1
            if not re.match(
                rf"(?:async\s+)?def\s+{re.escape(callable_name)}\s*\(",
                stripped,
            ):
                continue
            if class_name and active_class != class_name:
                continue
            if not class_name and active_class:
                continue
            target_indent = indent_text
            definition_line = line_index
            target_start = line_index
            while (
                target_start > 0
                and source_lines[target_start - 1].lstrip().startswith("@")
                and source_lines[target_start - 1].startswith(target_indent)
            ):
                target_start -= 1
            for following_index in range(line_index + 1, len(source_lines)):
                following = source_lines[following_index]
                if not following.strip():
                    continue
                following_indent = len(following) - len(following.lstrip())
                if following_indent <= len(target_indent):
                    target_end = following_index
                    break
            break
        if target_start < 0 or definition_line < 0:
            return {}, [
                f"Function repair owner does not parse and lexical target "
                f"{symbol} was not found: {exc}"
            ]
        target_source_override = textwrap.dedent(
            "".join(source_lines[target_start:target_end])
        ).strip()
        sanitized_lines = list(source_lines)
        prefix_lines = source_lines[target_start:definition_line + 1]
        replacement_lines = [
            *prefix_lines,
            target_indent + "    pass\n",
        ]
        replacement_lines.extend(
            "\n"
            for _ in range(
                max(0, target_end - target_start - len(replacement_lines))
            )
        )
        sanitized_lines[target_start:target_end] = replacement_lines
        try:
            tree = ast.parse("".join(sanitized_lines), filename=path)
        except SyntaxError as sanitized_exc:
            return {}, [
                f"Function repair target {symbol} could not be isolated from its "
                f"syntax failure: {sanitized_exc}"
            ]

    owner: ast.ClassDef | None = None
    candidates: list[ast.FunctionDef | ast.AsyncFunctionDef]
    if len(parts) == 2:
        owner = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == parts[0]
            ),
            None,
        )
        candidates = [
            node
            for node in (owner.body if owner is not None else [])
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == parts[1]
        ]
    else:
        candidates = [
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == parts[-1]
        ]
    if len(candidates) != 1:
        return {}, [f"Function repair target must resolve to one callable: {symbol}"]
    node = candidates[0]

    module_imports = [
        ast.get_source_segment(module_source, item) or ast.unparse(item)
        for item in tree.body
        if isinstance(item, (ast.Import, ast.ImportFrom))
    ]
    from tech_connector.services.proof_collaborator_service import evidenced_original_project_imports
    module_imports = list(dict.fromkeys([
        *evidenced_original_project_imports(path, generated_files), *module_imports,
    ]))
    sibling_nodes = [
        item
        for item in (owner.body if owner is not None else tree.body)
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
        and item is not node
    ]
    sibling_symbols = [
        f"{owner.name}.{item.name}" if owner is not None else item.name
        for item in sibling_nodes
    ]
    module_symbols = [
        item.name
        for item in tree.body
        if isinstance(item, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    sibling_signatures = [
        ast.unparse(item).splitlines()[0]
        for item in sibling_nodes
        if ast.unparse(item)
    ]
    state_context: list[str] = []
    if owner is not None:
        for item in owner.body:
            if (
                isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                and item.name == "__init__"
            ) or isinstance(item, (ast.Assign, ast.AnnAssign)):
                state_context.append(
                    ast.get_source_segment(module_source, item) or ast.unparse(item)
                )
        for sibling in sibling_nodes:
            for statement in ast.walk(sibling):
                if not isinstance(
                    statement,
                    (ast.Assign, ast.AnnAssign, ast.AugAssign),
                ):
                    continue
                targets = (
                    statement.targets
                    if isinstance(statement, ast.Assign)
                    else [statement.target]
                )
                writes_instance_state = any(
                    isinstance(child, ast.Attribute)
                    and isinstance(child.value, ast.Name)
                    and child.value.id == "self"
                    for target_node in targets
                    for child in ast.walk(target_node)
                )
                if not writes_instance_state:
                    continue
                rendered = (
                    ast.get_source_segment(module_source, statement)
                    or ast.unparse(statement)
                )
                if rendered not in state_context:
                    state_context.append(rendered)
    callsite_excerpts: list[str] = []
    all_callsite_excerpts: list[str] = []
    for path_text, _original, candidate_source in generated_files:
        try:
            candidate_tree = ast.parse(candidate_source, filename=path_text)
        except SyntaxError:
            continue
        for callable_node in [
            item
            for item in ast.walk(candidate_tree)
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]:
            if path_text == path and callable_node is node:
                continue
            calls_target = any(
                isinstance(child, ast.Call)
                and (
                    isinstance(child.func, ast.Name)
                    and child.func.id == node.name
                    or isinstance(child.func, ast.Attribute)
                    and child.func.attr == node.name
                )
                for child in ast.walk(callable_node)
            )
            if not calls_target:
                continue
            parent_by_id = {
                id(child): parent
                for parent in ast.walk(callable_node)
                for child in ast.iter_child_nodes(parent)
            }
            call_node = next(
                (
                    child
                    for child in ast.walk(callable_node)
                    if isinstance(child, ast.Call)
                    and (
                        isinstance(child.func, ast.Name)
                        and child.func.id == node.name
                        or isinstance(child.func, ast.Attribute)
                        and child.func.attr == node.name
                    )
                ),
                None,
            )
            selected_statements: list[ast.stmt] = []
            if call_node is not None:
                call_statement: ast.AST = call_node
                while not isinstance(call_statement, ast.stmt):
                    call_statement = parent_by_id.get(id(call_statement), call_statement)
                    if call_statement is call_node:
                        break
                if not isinstance(call_statement, ast.stmt):
                    continue
                argument_names = {
                    child.id
                    for argument in call_node.args
                    for child in ast.walk(argument)
                    if isinstance(child, ast.Name)
                }
                for statement in ast.walk(callable_node):
                    if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
                        continue
                    if int(getattr(statement, "lineno", 0) or 0) >= int(call_statement.lineno):
                        continue
                    targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                    assigned_names = {
                        child.id
                        for target_node in targets
                        for child in ast.walk(target_node)
                        if isinstance(child, ast.Name)
                    }
                    value = statement.value
                    if assigned_names & argument_names and isinstance(
                        value,
                        (ast.Constant, ast.Dict, ast.List, ast.Tuple, ast.Set),
                    ):
                        selected_statements.append(statement)
                selected_statements.extend(
                    statement
                    for statement in ast.walk(callable_node)
                    if isinstance(statement, ast.Expr)
                    and isinstance(statement.value, ast.Call)
                    and int(getattr(statement, "lineno", 0) or 0)
                    < int(call_statement.lineno)
                )
                selected_statements.append(call_statement)
                selected_statements.extend(
                    statement
                    for statement in ast.walk(callable_node)
                    if int(getattr(statement, "lineno", 0) or 0) > int(call_statement.lineno)
                    and (
                        isinstance(statement, ast.Assert)
                        or (
                            isinstance(statement, ast.Expr)
                            and isinstance(statement.value, ast.Call)
                            and isinstance(statement.value.func, ast.Attribute)
                            and statement.value.func.attr.startswith("assert")
                        )
                    )
                )
                selected_statements.sort(key=lambda statement: int(statement.lineno))
                preceding = [
                    statement
                    for statement in selected_statements
                    if int(statement.lineno) < int(call_statement.lineno)
                ][-4:]
                selected_statements = preceding + [
                    statement
                    for statement in selected_statements
                    if int(statement.lineno) >= int(call_statement.lineno)
                ][:3]
            excerpt = "\n".join(
                ast.get_source_segment(candidate_source, statement) or ast.unparse(statement)
                for statement in selected_statements[:6]
            )
            if excerpt:
                callsite_excerpts.append(
                    f"{Path(path_text).name}:{callable_node.name}\n{excerpt}"
                )
                complete_caller = (
                    ast.get_source_segment(candidate_source, callable_node)
                    or ast.unparse(callable_node)
                )
                all_callsite_excerpts.append(
                    f"{Path(path_text).name}:{callable_node.name}\n{complete_caller}"
                )
    failure_text = "\n".join(str(item) for item in validation_errors)
    if re.search(
        r"\bboth\s+(?:paths|directions)\s+must\s+validate\b",
        objective + "\n" + failure_text,
        flags=re.IGNORECASE,
    ) and node.name.startswith(("encode_", "decode_")):
        counterpart = (
            "decode_" + node.name.removeprefix("encode_")
            if node.name.startswith("encode_")
            else "encode_" + node.name.removeprefix("decode_")
        )
        sibling = next(
            (item for item in sibling_nodes if item.name == counterpart), None
        )
        if sibling is not None:
            sibling_source = (
                ast.get_source_segment(module_source, sibling)
                or ast.unparse(sibling)
            )
            if len(sibling_source) <= 2_400:
                state_context.append(
                    f"Current counterpart {counterpart} (read-only context; "
                    f"repair only {node.name}):\n{sibling_source}"
                )
    needles = [Path(path).name.lower(), parts[-1].lower(), symbol.lower()]
    lower_failure = failure_text.lower()
    positions = [
        lower_failure.find(needle)
        for needle in needles
        if needle and lower_failure.find(needle) >= 0
    ]
    if positions:
        position = max(positions)
        relevant_failure = failure_text[max(0, position - 1400): position + 3200]
    else:
        relevant_failure = failure_text[-4600:]
    target_failure_text = "\n".join(
        str(error)
        for error in validation_errors
        if (
            "Generated callables reference undefined names in " in str(error)
            and any(
                owner.strip() in {symbol, parts[-1]}
                for owner in str(error).split(":", 1)[0]
                .split(" in ", 1)[-1]
                .split(",")
            )
        )
    ) or relevant_failure
    forbidden_names = sorted({
        value
        for group in re.findall(
            r"Generated callables reference undefined names in [^:]+:\s*"
            r"([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)",
            target_failure_text,
        )
        for value in (item.strip() for item in group.split(","))
        if value
    })
    forbidden_names.extend(
        value
        for value in re.findall(
            r"NameError:\s+name ['\"]([A-Za-z_][A-Za-z0-9_]*)['\"] is not defined",
            target_failure_text,
        )
        if value not in forbidden_names
    )
    forbidden_names.extend(
        terminal_name
        for qualified_name in re.findall(
            r"\buses\s+`([A-Za-z_][A-Za-z0-9_.]*)`,\s*expected\b",
            failure_text,
            flags=re.IGNORECASE,
        )
        for terminal_name in [qualified_name.rsplit(".", 1)[-1]]
        if terminal_name not in forbidden_names
    )
    forbidden_names = [
        value
        for value in forbidden_names
        if not (
            value.split(".", 1)[0] in _HOST_RUNTIME_MODULES
            or _verified_installed_qt_symbol(value)
            or (
                value[:1].isupper()
                and re.search(
                    rf"\b{re.escape(value)}\b",
                    str(objective or ""),
                )
            )
        )
    ]
    verified_repair_symbols = sorted(
        {
            name
            for name in re.findall(r"\bQ[A-Za-z0-9_]+\b", failure_text)
            if _verified_installed_qt_symbol(name)
        }
    )
    module_symbols.extend(
        name for name in verified_repair_symbols if name not in module_symbols
    )

    source = (
        target_source_override
        or ast.get_source_segment(module_source, node)
        or str(target.get("source") or "")
    )
    rendered_callable = ast.unparse(node)
    signature = rendered_callable.splitlines()[0] if rendered_callable else ""
    generated_interfaces = [
        summarize_project_edit_generated_interface(path_text, generated_source)
        for path_text, _original, generated_source in generated_files
    ]
    derived_requirements = [
        str(value) for value in requirements or [] if str(value).strip()
    ]
    objective_lower = str(objective or "").lower()
    symbol_lower = symbol.lower()
    if node.name.startswith("test_"):
        stored_names = {
            child.id
            for child in ast.walk(node)
            if isinstance(child, ast.Name)
            and isinstance(child.ctx, ast.Store)
        }
        loaded_names = {
            child.id
            for child in ast.walk(node)
            if isinstance(child, ast.Name)
            and isinstance(child.ctx, ast.Load)
        }
        unused_fixtures = sorted(
            value
            for value in stored_names - loaded_names
            if value not in {"self", "cls"} and not value.startswith("_")
        )
        if unused_fixtures:
            derived_requirements.append(
                "Consume every constructed fixture through the public API before "
                "assertions; currently unused fixtures: "
                + ", ".join(unused_fixtures)
            )
        if (
            any(term in symbol_lower for term in ("report", "find", "list", "order"))
            and not re.search(
                r"\b(?:raise|raises|reject|error|exception)\b",
                objective_lower,
            )
        ):
            derived_requirements.append(
                "Assert the requested returned value; do not use assertRaises for this observable behavior."
            )
        if (
            any(term in symbol_lower for term in ("missing", "unresolved", "not_found"))
            and any(term in objective_lower for term in ("missing", "unresolved", "not found"))
        ):
            derived_requirements.append(
                "Introduce every expected missing/unresolved identifier through a preceding public input or "
                "mutation call before querying and asserting that identifier."
            )
    if (
        any(term in symbol_lower for term in ("cycle", "loop"))
        and any(term in objective_lower for term in ("cycle", "loop"))
    ):
        derived_requirements.append(
            "Start detection from every unvisited candidate, not only candidates whose initial state excludes "
            "the condition being detected; return the detected structures unless the objective requests an error."
        )
    if (
        any(term in objective_lower for term in ("missing target", "missing dependency", "unresolved"))
        and any(term in symbol_lower for term in ("add", "set", "load", "ingest", "import"))
    ):
        derived_requirements.append(
            "Preserve an input that references an unresolved target so the requested missing-state query can "
            "observe it; validate the owning/source identity separately from the unresolved referenced identity."
        )
    if "require the requested input file to exist before" in lower_failure:
        derived_requirements.append(
            "Validate a disk input with pathlib.Path(...).is_file() or "
            "os.path.isfile() before any host-runtime call. A host asset registry "
            "or editor asset-existence API does not validate a filesystem source."
        )
    if "validate optional callback inputs before" in lower_failure:
        derived_requirements.append(
            "Before any host-runtime call, accept None for each optional callback "
            "and raise TypeError when a non-None callback is not callable."
        )
    if "replace the inline ui progress callback" in lower_failure:
        derived_requirements.append(
            "Replace the inline callback with a local callback accepting "
            "(current, total, message). It must consume all three values, call "
            "progress_bar.setRange(0, total), progress_bar.setValue(current), "
            "and status_label.setText(message), then pass that callback to the "
            "backend operation."
        )
    elif "replace the ui progress callback" in lower_failure:
        derived_requirements.append(
            "Use a callback accepting exactly (current, total, message). It "
            "must call progress_bar.setRange(0, total), "
            "progress_bar.setValue(current), and "
            "status_label.setText(message)."
        )
    missing_request_fields = re.findall(
        r"validate or normalize every request field before[^;\r\n]*missing:\s*"
        r"([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)",
        failure_text,
        flags=re.IGNORECASE,
    )
    for missing_group in missing_request_fields:
        derived_requirements.append(
            "Read, validate, and normalize these request fields before the first "
            "host-runtime call: "
            + ", ".join(
                value.strip()
                for value in missing_group.split(",")
                if value.strip()
            )
            + "."
        )
    if "exactly-one returned path contract" in lower_failure:
        derived_requirements.append(
            "After the host import completes, require len(imported_paths) == 1 "
            "before indexing the sole returned path."
        )
    if "normalize host paths with .replace" in lower_failure:
        derived_requirements.append(
            "Normalize each host package path before the first host-runtime call "
            "using a single-backslash replacement equivalent to "
            r'.replace("\\", "/").'
        )
    if "normalize the value assigned to" in lower_failure:
        derived_requirements.append(
            "Trace every value assigned to a host property ending in `_path` "
            "back to a normalized string produced with a single-backslash "
            r'.replace("\\", "/"); do not normalize an unrelated filename instead.'
        )
    if "host package paths must not be validated as filesystem" in lower_failure:
        derived_requirements.append(
            "Treat host package destinations as host paths, not disk directories. "
            "Validate non-empty package-string form and forward slashes without "
            "calling pathlib.Path.is_dir(), exists(), or is_file() on that value."
        )
    if "validate or normalize boolean request field" in lower_failure:
        derived_requirements.append(
            "Before any host-runtime call, validate boolean-like request fields "
            "with isinstance(value, bool), or normalize them explicitly with bool()."
        )
    if "typeerror:" in lower_failure and "magicmock" in lower_failure:
        derived_requirements.append(
            "Replace mock values that participate in arithmetic, ordering, or "
            "comparison with a deterministic value-producing fake of the required "
            "runtime type. Keep mocks only for call recording and assertion APIs."
        )
    assertion_proven_invalid = any(
        marker in lower_failure
        for marker in (
            "invalid verification expectation",
            "validator-proven invalid assertion",
        )
    )
    if (
        re.search(r"(?:^|_)(?:self_)?test(?:_|$)", node.name)
        and "assertionerror" in lower_failure
        and assertion_proven_invalid
    ):
        failing_assertions = list(dict.fromkeys(
            line.strip()
            for line in failure_text.splitlines()
            if line.strip().startswith("assert ")
        ))
        derived_requirements.append(
            "Replace the traceback assertion that just failed; it is "
            "validator-proven invalid. Do not leave that assertion in place and "
            "append a second fixture afterward."
            + (
                " Invalid assertion: " + failing_assertions[-1]
                if failing_assertions
                else ""
            )
        )
    invalid_assertion_lines = (
        list(dict.fromkeys(
            line.strip()
            for line in failure_text.splitlines()
            if line.strip().startswith("assert ")
        ))
        if assertion_proven_invalid
        else []
    )
    if invalid_assertion_lines:
        invalid_assertion_set = set(invalid_assertion_lines)
        sanitized_source_lines: list[str] = []
        for source_line in source.splitlines():
            if source_line.strip() in invalid_assertion_set:
                indent = source_line[:len(source_line) - len(source_line.lstrip())]
                sanitized_source_lines.append(
                    f"{indent}# INVALID ASSERTION REMOVED BY CONTRACT"
                )
            else:
                sanitized_source_lines.append(source_line)
        source = "\n".join(sanitized_source_lines)
    return {
        "path": path,
        "symbol": symbol,
        "callable_name": node.name,
        "source": source,
        "signature": signature,
        "signature_fingerprint": ast.dump(node.args, include_attributes=False),
        "is_async": isinstance(node, ast.AsyncFunctionDef),
        "owner_class": owner.name if owner is not None else "",
        "module_imports": module_imports,
        "module_symbols": module_symbols,
        "generated_interfaces": generated_interfaces,
        "sibling_symbols": sibling_symbols,
        "sibling_signatures": sibling_signatures,
        "state_context": state_context,
        "callsite_excerpts": callsite_excerpts,
        "all_callsite_excerpts": all_callsite_excerpts,
        "forbidden_names": forbidden_names,
        "requirements": list(dict.fromkeys(derived_requirements)),
        "full_requirements": [
            str(value) for value in requirements or [] if str(value).strip()
        ],
        "objective": str(objective or ""),
        "full_objective": str(objective or ""),
        "failure": relevant_failure,
        "all_validation_errors": [
            str(value) for value in validation_errors if str(value).strip()
        ],
        "invalid_assertion_lines": invalid_assertion_lines,
        "atomic_owner_capsule": True,
    }, []
