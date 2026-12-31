"""Prepare file generation requests and parse generated sources."""
from __future__ import annotations

import ast
import json
import re
import textwrap
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.models import ProjectEditPlan, ProjectEditPromptStage
from tech_connector.services.project_edit.planning.manifest import _is_test_path
from tech_connector.services.project_edit.planning.work_units import (
    _ast_references_name,
    _unwrap_single_test_method,
    _validate_project_edit_leaf_objective_contract,
)
from tech_connector.services.project_edit.source.imports import (
    _generated_module_import_side_effects,
    _remove_generated_top_level_await,
    _remove_generated_top_level_calls,
    _remove_redundant_generated_initializers,
)
from tech_connector.services.project_edit.validation.requirements import _callable_definition_map


def build_project_edit_artifact_file_stages(
    plan: ProjectEditPlan,
    manifest: list[dict[str, Any]],
) -> list[tuple[str, str, ProjectEditPromptStage]]:
    """Build dependency-ordered full-file workers from a validated manifest."""

    stages: list[tuple[str, str, ProjectEditPromptStage]] = []
    for index, item in enumerate(manifest, start=1):
        target_path = str(item["absolute_path"])
        original_source_read_error = ""
        try:
            original_source = Path(target_path).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            original_source = ""
            if Path(target_path).exists():
                original_source_read_error = str(exc)
        requirements = "\n".join(f"- {value}" for value in item["requirements"])
        dependencies = "\n".join(f"- {value}" for value in item["depends_on"]) or "- none"
        public_symbols = "\n".join(f"- {value}" for value in item["public_symbols"]) or "- derive from requirements"
        contracts = "\n".join(f"- {value}" for value in item.get("contracts") or []) or "- none"
        algorithm_steps = "\n".join(
            f"{step_index}. {value}"
            for step_index, value in enumerate(item.get("algorithm_steps") or [], start=1)
        ) or "- none"
        validation_steps = "\n".join(
            f"- {value}" for value in item.get("validation_steps") or []
        ) or "- none"
        integration_contracts = "\n".join(
            f"- {value}" for value in item.get("integration_contracts") or []
        ) or "- none"
        is_test = bool(item["is_test"])
        stage = ProjectEditPromptStage(
            key=f"artifact_file_generation_{index}",
            label=f"Generating {Path(target_path).name}",
            system_prompt=(
                "You are a bounded senior Python implementation worker. Return one complete importable Python "
                "file as raw source. Do not return JSON, Markdown, commentary, a diff, or a partial symbol."
            ),
            user_prompt=f"""Original objective:
{plan.prompt}

File owned by this stage:
{item["path"]}

Purpose:
{item["purpose"]}

Requirements owned by this file:
{requirements}

Expected public symbols:
{public_symbols}

Callable and state contracts:
{contracts}

Required implementation algorithm:
{algorithm_steps}

Required validation proof:
{validation_steps}

Manifest dependencies:
{dependencies}

Package-wide integration contracts:
{integration_contracts}

Implement this file completely using only the Python standard library and visible completed dependency files.
Do not use placeholders, ellipses, pass-only bodies, invented external packages, or live user data.
Before defining any class, event, record, enum, protocol constant, or serialization layout, inspect the completed
dependency files. Import and reuse a dependency-owned concept instead of defining a second version. A consumer must
honor the dependency's exact signatures, defaults, state transitions, byte/data layout, and error semantics.
Every manifest dependency is an implementation dependency: import the exact API you consume from that file.
Do not leave a requested public record disconnected from storage and execution. Store the canonical record itself
or expose the exact public lookup needed by consumers. Never hard-code undeclared domain values that belong in public
arguments. Tests must call accepted signatures with accepted types and exercise the named behavior directly; a
reporting test calls the report/query API rather than expecting an unrelated registration method to raise.
Production implementations must preserve the concrete container shapes established by initialization. Membership
and duplicate checks must compare the actual stored element shape, not a tuple or wrapper that the container never
stores. Tests must never inspect, infer, or assert a production container's private representation. Query, report,
find, list, format, and ordering operations must work from local snapshots or local counters rather than mutating
persistent state unless mutation is explicitly part of the accepted contract.
Preserve canonical record metadata across method boundaries. A writer or validator must receive the record or exact
declared identity, offset, length, and digest fields; it must not reconstruct them from payload length, iteration
order, or temporary filenames. Atomic output must use one stable staging path, validate completeness before publish,
replace the final path atomically, and clean up failures without exposing partial output. Implement immutable records
with a frozen dataclass or named tuple.
{"Write substantive unittest coverage with deterministic temporary fixtures, including success, failure, and recovery behavior. Import production APIs from the completed dependency files. Never copy or redeclare a production class, function, protocol, or constant in a test file. Test methods must use unittest.TestCase or unittest.IsolatedAsyncioTestCase as appropriate. Treat the original request and accepted contracts as the specification: construct representative requested states and assert the requested observable result. Use only the exact approved production methods and attributes listed above. Trigger UI operations through the approved widgets and their public Qt signals. Never call implementation slots directly, invent convenience methods, inspect production storage, or assume a storage element shape. Never change a requested report, find, return, create, save, load, callback, or UI behavior into an exception expectation unless the request or accepted contract explicitly requires rejection for that case. Call non-mutating query/report/find/list/order operations repeatedly with unchanged state and assert equivalent results." if is_test else "Use precise typed interfaces; when the request, dependency signature, or produced value proves a concrete type, `Any` is not acceptable on the public surface. Keep one canonical implementation per behavior and emit no unreferenced private helper. Ordered results require a stable semantic tie-breaker, named exclusions require exact canonical matching, iterative progress requires totals derived from real work, and threaded UI owners must guard repeated starts and connect finished cleanup. Document every public callable with a domain-specific behavioral summary, one `:param name:` field per public parameter, and `:return:` whenever it returns a value."}
Do not execute demonstrations, print, start workers, access files, or invoke public APIs at module import time.
The first response character must belong to valid Python source. Return raw Python only.
""",
            model_tier="local_code",
            num_ctx=6144,
            # A complete file is bounded by validation and timeout, not a guessed token count.
            num_predict=-1,
            timeout=120,
            no_progress_seconds=25,
            prefer_coder=True,
            coder_preference="standard",
            response_format="",
            metadata={
                "expected_public_symbols": list(item["public_symbols"]),
                "requirement_ids": list(item.get("requirement_ids") or []),
                "depends_on": list(item.get("depends_on") or []),
                "contracts": list(item.get("contracts") or []),
                "algorithm_steps": list(item.get("algorithm_steps") or []),
                "validation_steps": list(item.get("validation_steps") or []),
                "is_test": is_test,
                "existing_source_read_error": original_source_read_error,
            },
        )
        stages.append((target_path, original_source, stage))
    return stages


def build_project_edit_missing_symbol_stage(
    *,
    path: str,
    symbol: str,
    source: str,
    objective: str,
    contracts: list[str] | None = None,
    algorithm_steps: list[str] | None = None,
    container: str = "",
) -> ProjectEditPromptStage:
    """Build one bounded declaration insertion without regenerating its file."""

    return ProjectEditPromptStage(
        key="artifact_missing_symbol",
        label=f"Implementing missing {symbol}",
        system_prompt=(
            "You are a bounded senior Python implementation worker. Return exactly one complete "
            + (
                f"class `{container}` containing only the missing `{symbol}` method as raw Python. "
                if container
                else "top-level class or function declaration as raw Python. "
            )
            + "Do not return imports, JSON, "
            "Markdown, commentary, or the surrounding file."
        ),
        user_prompt=f"""Original objective:
{objective}

File:
{path}

Missing manifest-owned public symbol:
{container + '.' if container else ''}{symbol}

Contracts:
{chr(10).join(f"- {value}" for value in contracts or []) or "- none"}

Required algorithm:
{chr(10).join(f"- {value}" for value in algorithm_steps or []) or "- none"}

Existing validated file:
```python
{source}
```

Use complete parameter and return type hints. Include a meaningful docstring with a concise summary,
a :param name: field for each parameter and a :return: field describing the result.
Implement the missing public symbol completely. {f'Return class {container} with only method {symbol}; the method will be spliced into the existing class.' if container else ''}
Use only builtins, names already imported or defined
in the existing file, and exact visible interfaces. Preserve every existing declaration. Do not add
placeholder bodies, demonstrations, or module-level execution. Return raw Python only.
""",
        model_tier="local_code",
        num_ctx=6144,
        num_predict=2400,
        timeout=60,
        no_progress_seconds=20,
        prefer_coder=True,
        coder_preference="standard",
        response_format="",
        metadata={
            "symbol": f"{container}.{symbol}" if container else symbol,
            "scope": "class_member" if container else "module",
            "container": container,
            "objective": objective,
            "owner_source": source,
        },
    )


def build_project_edit_file_generation_stages(
    plan: ProjectEditPlan,
) -> list[tuple[str, str, ProjectEditPromptStage]]:
    """Build bounded full-file stages for an explicitly named multi-file edit."""

    discovery = dict(plan.discovery or {})
    if discovery.get("evidence_mode") != "explicit_index_snapshot":
        return []
    candidates = [
        item
        for item in discovery.get("candidates") or []
        if isinstance(item, dict) and Path(str(item.get("path") or "")).suffix.lower() == ".py"
    ]
    unique: dict[str, dict[str, Any]] = {}
    for item in candidates:
        unique.setdefault(str(Path(str(item.get("path"))).resolve()), item)
    if len(unique) < 3:
        return []

    active = str(Path(str(discovery.get("active_path") or plan.active_path or "")).resolve())
    ordered_paths = sorted(
        unique,
        key=lambda value: (
            2 if _is_test_path(Path(value)) else 1 if value == active else 0,
            value.lower(),
        ),
    )
    stages: list[tuple[str, str, ProjectEditPromptStage]] = []
    for index, path_text in enumerate(ordered_paths, start=1):
        path = Path(path_text)
        try:
            source = path.read_text(encoding="utf-8")
        except OSError:
            return []
        is_test = _is_test_path(path)
        stage = ProjectEditPromptStage(
            key=f"file_generation_{index}",
            label=f"Generating {path.name}",
            system_prompt=(
                "You are a bounded senior Python implementation worker. Return one complete importable Python "
                "file as raw source. Do not return JSON, Markdown, commentary, a diff, or a partial symbol."
            ),
            user_prompt=f"""User objective:
{plan.prompt}

File owned by this stage:
{path}

Exact current file:
```python
{source}
```

Task:
Return the complete final source for this file after fulfilling every part of the objective owned by it.
Preserve behavior not changed by the request. Resolve project-local imports at function scope when needed to avoid cycles.
Use clear parameter and local names. Document every public callable with a behavioral summary, one `:param name:` field per public parameter, and `:return:` whenever it returns a value.
{"Implement substantive unittest methods for every requested behavior; a pass-only test class is forbidden. Every test_* method must directly assert an explicit expected value, state transition, ordered result, callback argument sequence, or requested exception. Merely calling production code, relying on assertions inside an indirectly invoked callback, or checking only broad types is not behavioral proof." if is_test else "Implement production behavior fully; do not add placeholders, pass bodies, or speculative APIs."}
{"Call only public functions, classes, and methods visibly defined in the completed dependency context. Never invent convenience APIs for a test." if is_test else ""}
The first response character must belong to valid Python source. Return raw Python only.
""",
            model_tier="local_code",
            num_ctx=6144,
            num_predict=1300 if is_test else 1100,
            timeout=90,
            no_progress_seconds=22,
            prefer_coder=True,
            coder_preference="standard" if is_test else "small",
            response_format="",
        )
        stages.append((path_text, source, stage))
    return stages


def parse_project_edit_generated_file(
    source_response: str,
    *,
    path: str,
    expected_public_symbols: list[str] | None = None,
) -> tuple[str, list[str]]:
    """Normalize and validate one raw full-file generation result."""

    source = str(source_response or "").strip()
    fenced_blocks = re.findall(
        r"```(?:python|py)?\s*(.*?)```",
        source,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if fenced_blocks:
        source = "\n\n".join(
            block.strip("\r\n") for block in fenced_blocks if block.strip()
        )
    else:
        source = re.sub(
            r"^```(?:python|py)?\s*",
            "",
            source,
            flags=re.IGNORECASE,
        )
        source = re.sub(r"\s*```$", "", source)
    if not source:
        return "", [f"Generated file returned no source: {path}"]
    try:
        tree = ast.parse(source, filename=path)
        source = _remove_redundant_generated_initializers(source, tree)
        tree = ast.parse(source, filename=path)
        compile(tree, path, "exec")
    except (SyntaxError, ValueError) as exc:
        syntax_detail = ""
        if isinstance(exc, SyntaxError):
            offending_text = str(exc.text or "").rstrip()
            syntax_detail = (
                f"; offending source line {exc.lineno}: {offending_text}"
                if offending_text
                else ""
            )
        sanitized = _remove_generated_top_level_await(source, path=path)
        if sanitized != source:
            try:
                tree = ast.parse(sanitized, filename=path)
                compile(tree, path, "exec")
                source = sanitized
            except (SyntaxError, ValueError):
                return source.rstrip() + "\n", [
                    f"Generated file did not parse and compile ({Path(path).name}): "
                    f"{exc}{syntax_detail}"
                ]
        else:
            return source.rstrip() + "\n", [
                f"Generated file did not parse and compile ({Path(path).name}): "
                f"{exc}{syntax_detail}"
            ]
    expected = {
        match.group(0)
        for value in expected_public_symbols or []
        if (
            match := re.match(
                r"[A-Za-z_]\w*",
                str(value).split("(", 1)[0].rsplit(".", 1)[-1].strip(),
            )
        )
    }
    declared_symbols = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    }
    declared_symbols.update(
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Param))
    )
    missing_symbols = sorted(expected - declared_symbols)
    if missing_symbols:
        return source.rstrip() + "\n", [
            f"Generated file omitted manifest-declared public symbols ({Path(path).name}): "
            + ", ".join(missing_symbols)
        ]
    if _is_test_path(Path(path)):
        tests = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        ]
        if not tests:
            return source.rstrip() + "\n", [
                f"Generated test file defines no test_* methods: {path}"
            ]
        if all(any(isinstance(item, ast.Pass) for item in ast.walk(test)) for test in tests):
            return source.rstrip() + "\n", [
                f"Generated test file contains only placeholder tests: {path}"
            ]
    else:
        placeholders = [
            name
            for name, node in _callable_definition_map(tree).items()
            if any(
                isinstance(statement, ast.Pass)
                or (
                    isinstance(statement, ast.Expr)
                    and isinstance(statement.value, ast.Constant)
                    and statement.value.value is Ellipsis
                )
                for statement in node.body
            )
        ]
        if placeholders:
            return source.rstrip() + "\n", [
                f"Generated production file contains placeholder callable bodies ({Path(path).name}): "
                + ", ".join(sorted(placeholders))
            ]
        source = _remove_generated_top_level_calls(source, tree=tree)
        tree = ast.parse(source, filename=path)
        side_effects = _generated_module_import_side_effects(tree)
        if side_effects:
            return source.rstrip() + "\n", [
                f"Generated production file executes behavior at import time ({Path(path).name}): "
                + ", ".join(side_effects)
            ]
    return source.rstrip() + "\n", []


def parse_project_edit_leaf_source(
    response: str,
    *,
    kind: str,
    expected_symbol: str,
    required_reference: str = "",
    objective: str = "",
) -> tuple[str, list[str]]:
    """Validate a source-only worker result before deterministic composition."""

    text = str(response or "").strip()
    source: str | None = None
    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except (TypeError, json.JSONDecodeError) as exc:
            return "", [f"Leaf {kind} response was not valid JSON: {exc}"]
        source = payload.get("source") if isinstance(payload, dict) else None
    else:
        source = re.sub(r"^```(?:python|py)?\s*", "", text, flags=re.IGNORECASE)
        source = re.sub(r"\s*```$", "", source)
    if not isinstance(source, str) or not source.strip():
        return "", [f"Leaf {kind} response did not contain source."]
    source = textwrap.dedent(source).strip("\r\n")
    try:
        tree = ast.parse(source, filename=f"<project-edit-{kind}>")
        compile(tree, f"<project-edit-{kind}>", "exec")
    except (SyntaxError, ValueError) as exc:
        return "", [f"Leaf {kind} source did not parse and compile: {exc}"]

    if kind == "test":
        unwrapped = _unwrap_single_test_method(
            source,
            tree,
            required_reference=required_reference,
        )
        if unwrapped:
            source = unwrapped
            tree = ast.parse(source, filename="<project-edit-test>")

    definitions = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    non_definitions = [node for node in tree.body if node not in definitions]
    if len(definitions) != 1 or non_definitions:
        return "", [f"Leaf {kind} source must contain exactly one function and no imports or extra statements."]
    function = definitions[0]
    expected_name = str(expected_symbol or "").rsplit(".", 1)[-1]
    if kind == "test":
        if not function.name.startswith("test_"):
            return "", ["Leaf test source must define one test_* method."]
    elif function.name != expected_name:
        return "", [f"Leaf {kind} source defined {function.name}, expected {expected_name}."]
    if kind == "define" and not ast.get_docstring(function):
        return "", [f"Leaf definition {expected_name} needs a useful docstring."]
    if any(isinstance(node, ast.Pass) for node in ast.walk(function)) or any(
        isinstance(node, ast.Constant) and node.value is Ellipsis for node in ast.walk(function)
    ):
        return "", [f"Leaf {kind} source contained a placeholder body."]
    if required_reference and not _ast_references_name(function, required_reference):
        return "", [f"Leaf {kind} source did not reference required symbol {required_reference}."]
    contract_errors = _validate_project_edit_leaf_objective_contract(
        function,
        kind=kind,
        objective=objective,
        required_reference=required_reference,
    )
    if contract_errors:
        return "", contract_errors
    return source, []
