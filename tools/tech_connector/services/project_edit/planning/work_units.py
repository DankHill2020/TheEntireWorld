"""Build, preserve, and validate focused work units for individual edits."""
from __future__ import annotations

import ast
import hashlib
import json
import re
import textwrap
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.models import (
    ProjectEditLeafWorkUnits,
    ProjectEditPlan,
    ProjectEditPromptStage,
)
from tech_connector.services.project_edit.planning.context import (
    _indexed_symbol_source_entries,
    _lightweight_project_edit_intelligence_packet,
    _path_is_within,
    _python_symbol_source_entries,
    build_code_agent_adaptive_plan,
)
from tech_connector.services.project_edit.source.normalization import (
    _requested_public_symbol_names,
    _requires_behavior_test,
)


def _sha1_file(path: Path) -> str:
    digest = hashlib.sha1()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def _project_edit_leaf_handoff_fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def project_edit_leaf_work_units_handoff(
    work_units: ProjectEditLeafWorkUnits,
) -> dict[str, Any]:
    """Serialize bounded edit ownership without carrying source blobs in UI state."""

    payload = {
        "version": 1,
        "helper_name": work_units.helper_name,
        "target_path": work_units.target_path,
        "integration_symbol": work_units.integration_symbol,
        "test_path": work_units.test_path,
        "test_anchor_symbol": work_units.test_anchor_symbol,
        "owner_module": work_units.owner_module,
        "target_revision": work_units.target_revision,
        "test_revision": work_units.test_revision,
    }
    payload["fingerprint"] = _project_edit_leaf_handoff_fingerprint(payload)
    return payload


def restore_project_edit_leaf_work_units(
    payload: dict[str, Any] | None,
    request_prompt: str,
) -> tuple[ProjectEditLeafWorkUnits | None, list[str]]:
    """Restore approved work units after exact-file revision validation."""

    data = dict(payload or {})
    if int(data.get("version") or 0) != 1:
        return None, ["The approved work-unit handoff version is unsupported."]
    expected_fingerprint = str(data.pop("fingerprint", ""))
    if expected_fingerprint != _project_edit_leaf_handoff_fingerprint(data):
        return None, ["The approved work-unit handoff was modified."]
    helper_name = str(data.get("helper_name") or "")
    if helper_name not in _requested_public_symbol_names(request_prompt):
        return None, ["The approved helper no longer matches the request."]
    owner_module = str(data.get("owner_module") or "")
    if not owner_module or not all(part.isidentifier() for part in owner_module.split(".")):
        return None, ["The approved owner module is invalid."]

    target_path = Path(str(data.get("target_path") or ""))
    test_path = Path(str(data.get("test_path") or ""))
    if target_path.suffix.lower() != ".py" or test_path.suffix.lower() != ".py":
        return None, ["The approved bounded files are not Python source files."]
    revision_errors: list[str] = []
    for label, path, revision in (
        ("target", target_path, str(data.get("target_revision") or "")),
        ("test", test_path, str(data.get("test_revision") or "")),
    ):
        actual = _sha1_file(path)
        if not revision or actual != revision:
            revision_errors.append(
                f"The approved {label} file changed after indexing: {path}. Refresh that file in the index and regenerate the plan."
            )
    if revision_errors:
        return None, revision_errors

    target_entries = dict(_python_symbol_source_entries(target_path))
    test_entries = dict(_python_symbol_source_entries(test_path))
    integration_symbol = str(data.get("integration_symbol") or "")
    test_anchor_symbol = str(data.get("test_anchor_symbol") or "")
    integration_source = target_entries.get(integration_symbol, "")
    test_anchor_source = test_entries.get(test_anchor_symbol, "")
    if not integration_source or not test_anchor_source:
        return None, ["An approved symbol boundary is no longer present in its exact file."]
    return ProjectEditLeafWorkUnits(
        helper_name=helper_name,
        target_path=str(target_path.resolve()),
        integration_symbol=integration_symbol,
        integration_source=integration_source,
        test_path=str(test_path.resolve()),
        test_anchor_symbol=test_anchor_symbol,
        test_anchor_source=test_anchor_source,
        owner_module=owner_module,
        target_revision=str(data.get("target_revision") or ""),
        test_revision=str(data.get("test_revision") or ""),
    ), []


def _leaf_ranking_terms(text: str) -> set[str]:
    ignored = {
        "accepts", "actual", "after", "apply", "changes", "concise", "coverage", "dictionaries",
        "focused", "function", "human", "named", "only", "preview", "produce", "readable", "returns",
        "reusable", "reuse", "unittest", "where", "with",
    }
    return {
        term.lower()
        for term in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", str(text or ""))
        if term.lower() not in ignored
    }


def _select_leaf_integration_symbol(
    entries: list[tuple[str, str]],
    *,
    approved_plan: str,
    objective: str,
) -> tuple[str, str] | None:
    lowered_plan = str(approved_plan or "").lower()
    lowered_objective = str(objective or "").lower()
    terms = _leaf_ranking_terms(objective)
    ranked: list[tuple[int, int, int, str, str]] = []
    for name, source in entries:
        bare_name = name.rsplit(".", 1)[-1]
        plan_positions = [
            position for candidate in (name.lower(), bare_name.lower())
            if (position := lowered_plan.find(candidate)) >= 0
        ]
        objective_positions = [
            position for candidate in (name.lower(), bare_name.lower())
            if (position := lowered_objective.find(candidate)) >= 0
        ]
        if not plan_positions and not objective_positions:
            continue
        lowered_source = source.lower()
        relevance = sum(12 for term in terms if term in bare_name.lower())
        relevance += sum(min(lowered_source.count(term), 4) for term in terms)
        explicit_objective = 1 if objective_positions else 0
        first_position = min(objective_positions or plan_positions)
        ranked.append((explicit_objective, relevance, -first_position, name, source))
    if not ranked:
        return None
    _objective, _relevance, _position, name, source = max(ranked)
    return name, source


def _select_leaf_test_anchor(
    entries: list[tuple[str, str]],
    *,
    approved_plan: str,
    objective: str,
    helper_name: str,
    integration_symbol: str,
) -> tuple[str, str] | None:
    if not entries:
        return None
    lowered_plan = str(approved_plan or "").lower()
    terms = _leaf_ranking_terms(" ".join((objective, helper_name, integration_symbol)))
    integration_name = integration_symbol.rsplit(".", 1)[-1].lower()
    ranked: list[tuple[int, str, str]] = []
    for name, source in entries:
        bare_name = name.rsplit(".", 1)[-1]
        lowered_source = source.lower()
        score = 200 if name.lower() in lowered_plan or bare_name.lower() in lowered_plan else 0
        if integration_name and re.search(rf"\b{re.escape(integration_name)}\b", lowered_source):
            score += 300
        score += sum(12 for term in terms if term in bare_name.lower())
        score += sum(min(lowered_source.count(term), 4) for term in terms)
        ranked.append((score, name, source))
    _score, name, source = max(ranked)
    return name, source


def compile_project_edit_leaf_work_units(
    plan: ProjectEditPlan,
    approved_plan: str,
) -> ProjectEditLeafWorkUnits | None:
    """Compile bounded leaf tasks when the plan proves every edit boundary."""

    requested_symbols = sorted(_requested_public_symbol_names(plan.prompt))
    if len(requested_symbols) != 1 or not _requires_behavior_test(plan.prompt):
        return None

    discovery = dict(plan.discovery or {})
    best_target = dict(discovery.get("best_target") or {})
    target_path = Path(str(best_target.get("path") or plan.active_path or ""))
    if target_path.suffix.lower() != ".py":
        return None

    roots = [Path(str(root)).resolve() for root in discovery.get("project_roots") or [] if str(root).strip()]
    from tech_connector.services.file_index_service import file_index_service

    target_snapshot = file_index_service.get_file_snapshot(str(target_path), symbol_limit=300)
    if target_snapshot is None:
        return None

    project_root = None
    test_path = None
    test_snapshot = None
    for ancestor in target_path.resolve().parents:
        if roots and not any(ancestor == root or _path_is_within(ancestor, root) for root in roots):
            continue
        candidate = ancestor / "tests" / f"test_{target_path.stem}.py"
        candidate_snapshot = file_index_service.get_file_snapshot(str(candidate), symbol_limit=300)
        if candidate_snapshot is not None:
            project_root = ancestor
            test_path = candidate
            test_snapshot = candidate_snapshot
            break
    if project_root is None or test_path is None or test_snapshot is None:
        return None

    target_symbols = _indexed_symbol_source_entries(target_snapshot)
    integration = _select_leaf_integration_symbol(
        target_symbols,
        approved_plan=approved_plan,
        objective=plan.prompt,
    )
    if integration is None:
        return None

    helper_name = requested_symbols[0]
    test_symbols = [
        entry for entry in _indexed_symbol_source_entries(test_snapshot)
        if entry[0].rsplit(".", 1)[-1].startswith("test_")
    ]
    test_anchor = _select_leaf_test_anchor(
        test_symbols,
        approved_plan=approved_plan,
        objective=plan.prompt,
        helper_name=helper_name,
        integration_symbol=integration[0],
    )
    if test_anchor is None:
        return None

    try:
        relative_module = target_path.resolve().relative_to(project_root).with_suffix("")
    except (OSError, ValueError):
        return None
    if not relative_module.parts or not all(part.isidentifier() for part in relative_module.parts):
        return None

    return ProjectEditLeafWorkUnits(
        helper_name=helper_name,
        target_path=str(target_path.resolve()),
        integration_symbol=integration[0],
        integration_source=integration[1],
        test_path=str(test_path.resolve()),
        test_anchor_symbol=test_anchor[0],
        test_anchor_source=test_anchor[1],
        owner_module=".".join(relative_module.parts),
        target_revision=str(target_snapshot.get("sha1") or ""),
        test_revision=str(test_snapshot.get("sha1") or ""),
    )


def _ast_references_name(node: ast.AST, name: str) -> bool:
    return any(
        (isinstance(child, ast.Name) and child.id == name)
        or (isinstance(child, ast.Attribute) and child.attr == name)
        for child in ast.walk(node)
    )


def _unwrap_single_test_method(
    source: str,
    tree: ast.Module,
    *,
    required_reference: str = "",
) -> str:
    """Extract one relevant generated test from an unnecessary class wrapper."""

    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    if not classes:
        return ""
    methods = [
        node
        for class_node in classes
        for node in class_node.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    ]
    relevant = [
        method for method in methods
        if not required_reference or _ast_references_name(method, required_reference)
    ]
    if len(relevant) != 1:
        return ""
    segment = ast.get_source_segment(source, relevant[0]) or ""
    return textwrap.dedent(segment).strip("\r\n")


def _objective_requires_validation_result_collection(objective: str) -> bool:
    lowered = str(objective or "").lower()
    return (
        "validation" in lowered
        and bool(re.search(r"\b(dict|dictionaries|results?)\b", lowered))
        and bool(re.search(r"\b(lines?|messages?)\b", lowered))
    )


def _ast_has_validation_failure_filter(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    def references_ok(node: ast.AST) -> bool:
        return any(
            (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == "get"
                and child.args
                and isinstance(child.args[0], ast.Constant)
                and child.args[0].value == "ok"
            )
            or (
                isinstance(child, ast.Subscript)
                and isinstance(child.slice, ast.Constant)
                and child.slice.value == "ok"
            )
            for child in ast.walk(node)
        )

    if any(isinstance(node, ast.If) and references_ok(node.test) for node in ast.walk(function)):
        return True
    return any(
        references_ok(condition)
        for node in ast.walk(function)
        if isinstance(node, ast.comprehension)
        for condition in node.ifs
    )


def _validate_project_edit_leaf_objective_contract(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    kind: str,
    objective: str,
    required_reference: str,
) -> list[str]:
    if not _objective_requires_validation_result_collection(objective):
        return []
    if kind == "define":
        positional = list(function.args.posonlyargs) + list(function.args.args)
        if not positional:
            return ["Leaf definition must accept validation result dictionaries directly."]
        parameter = positional[0]
        annotation = ast.unparse(parameter.annotation).lower() if parameter.annotation is not None else ""
        return_annotation = ast.unparse(function.returns).lower() if function.returns is not None else ""
        if "projecteditapplyresult" in annotation or any(
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == parameter.arg
            and node.attr == "validation"
            for node in ast.walk(function)
        ):
            return ["Leaf definition must accept validation dictionaries, not a result wrapper object."]
        if annotation and "dict" not in annotation:
            return ["Leaf definition needs a precise collection-of-dictionaries input annotation."]
        if return_annotation and "str" in return_annotation and not any(
            collection in return_annotation for collection in ("list", "sequence", "iterable", "tuple")
        ):
            return ["Leaf definition must return individual failure lines as a collection, not one string."]
        if return_annotation and not (
            "str" in return_annotation
            and any(collection in return_annotation for collection in ("list", "sequence", "iterable", "tuple"))
        ):
            return ["Leaf definition needs a precise collection-of-string-lines return annotation."]
        if any(
            isinstance(node, ast.Return)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and node.value.func.attr == "join"
            for node in ast.walk(function)
        ):
            return ["Leaf definition must return individual failure lines, not a joined report string."]
        if not _ast_has_validation_failure_filter(function):
            return ["Leaf definition must exclude validation entries whose ok value is true."]
    if kind == "integrate" and required_reference:
        wrapper_parameters = {
            arg.arg
            for arg in list(function.args.posonlyargs) + list(function.args.args)
            if arg.annotation is not None
            and "projecteditapplyresult" in ast.unparse(arg.annotation).lower()
        }
        calls = [
            node for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and (
                isinstance(node.func, ast.Name) and node.func.id == required_reference
                or isinstance(node.func, ast.Attribute) and node.func.attr == required_reference
            )
        ]
        if calls and all(
            call.args
            and isinstance(call.args[0], ast.Name)
            and call.args[0].id in wrapper_parameters
            for call in calls
        ):
            return ["Leaf integration must pass the validation collection, not its wrapper parameter."]
    return []


def _stage(key: str, label: str) -> dict[str, str]:
    return {"key": key, "label": label, "status": "completed"}


def build_project_edit_plan_from_leaf_work_units(
    prompt: str,
    work_units: ProjectEditLeafWorkUnits,
) -> ProjectEditPlan:
    """Rehydrate the minimal grounded plan needed by approved execution."""

    target = Path(work_units.target_path)
    module_parts = work_units.owner_module.split(".")
    project_root = target.parents[max(0, len(module_parts) - 1)]
    best_target = {
        "path": work_units.target_path,
        "score": 100,
        "index_revision": work_units.target_revision,
        "symbols": [{
            "path": work_units.target_path,
            "name": work_units.integration_symbol.rsplit(".", 1)[-1],
            "qualname": work_units.integration_symbol,
            "kind": "function",
            "source": work_units.integration_source,
        }],
        "chunks": [],
    }
    discovery = {
        "question": prompt,
        "terms": sorted(_leaf_ranking_terms(prompt)),
        "scope": "approved_snapshot",
        "project_roots": [str(project_root)],
        "active_path": work_units.target_path,
        "best_target": best_target,
        "candidates": [best_target, {
            "path": work_units.test_path,
            "score": 90,
            "index_revision": work_units.test_revision,
            "symbols": [{
                "path": work_units.test_path,
                "name": work_units.test_anchor_symbol.rsplit(".", 1)[-1],
                "qualname": work_units.test_anchor_symbol,
                "kind": "method",
                "source": work_units.test_anchor_source,
            }],
            "chunks": [],
        }],
        "confidence": "high",
        "evidence_mode": "approved_index_handoff",
        "index_revision": work_units.target_revision,
    }
    intelligence = _lightweight_project_edit_intelligence_packet(prompt, discovery)
    adaptive = build_code_agent_adaptive_plan(
        prompt,
        discovery=discovery,
        active_path=work_units.target_path,
        intelligence_packet=intelligence,
    )
    from tech_connector.services.project_service import build_project_edit_target_prompt, format_edit_target_context

    context = format_edit_target_context(discovery)
    return ProjectEditPlan(
        prompt=prompt,
        active_path=work_units.target_path,
        discovery=discovery,
        discovery_context=context,
        intelligence_packet=intelligence,
        adaptive_plan=adaptive,
        success_contract=list(adaptive.get("success_contract") or []),
        model_prompt=build_project_edit_target_prompt(
            question=prompt,
            discovery_context=context,
            active_path=work_units.target_path,
        ),
        stages=[_stage("approved_handoff", "Restored approved indexed work units")],
    )


def _trim_text(text: str, max_chars: int) -> str:
    text = str(text or "")
    if len(text) <= max_chars:
        return text
    head = max_chars // 2
    tail = max_chars - head - 80
    return text[:head].rstrip() + "\n\n... [middle omitted for staged prompt] ...\n\n" + text[-tail:].lstrip()


def build_project_edit_leaf_stage(
    work_units: ProjectEditLeafWorkUnits,
    *,
    kind: str,
    attempt: int,
    objective: str,
    approved_plan: str,
    dependency_source: str = "",
) -> ProjectEditPromptStage:
    """Build one source-only subagent task with no file mutation authority."""

    normalized_kind = str(kind or "").strip().lower()
    if normalized_kind not in {"define", "integrate", "test"}:
        raise ValueError(f"Unsupported project edit leaf task: {kind}")
    if normalized_kind in {"define", "test"}:
        profile = "micro" if attempt <= 1 else "small"
    else:
        profile = "small" if attempt <= 1 else "standard"
    budgets = {
        "define": (4096, 700, 75),
        "integrate": (6144, 1500, 120),
        "test": (5120, 950, 90),
    }
    num_ctx, num_predict, timeout = budgets[normalized_kind]
    exact_source = (
        work_units.integration_source
        if normalized_kind in {"define", "integrate"}
        else work_units.test_anchor_source
    )
    collection_contract = ""
    if _objective_requires_validation_result_collection(objective):
        collection_contract = (
            " The helper receives validation-result dictionaries directly, not ProjectEditApplyResult or another "
            "wrapper object, and returns a list of individual human-readable failure lines, not a joined report "
            "string. Use precise built-in collection annotations equivalent to list[dict[str, object]] and "
            "list[str]. Exclude entries whose ok value is true. The integration function must pass its validation "
            "collection to the helper."
        )
    task_instructions = {
        "define": (
            f"Return only one complete top-level function named {work_units.helper_name}. "
            "Give it a useful docstring and type-aware interface. It must implement the requested behavior "
            "without imports, placeholders, ellipses, or unrelated helpers. Use built-in list and dict "
            "annotations rather than typing.List or typing.Dict. Do not use f-strings; use str(), concatenation, "
            "or format() so dictionary-key quotes cannot corrupt the generated source."
            + collection_contract
        ),
        "integrate": (
            f"Return a complete replacement for {work_units.integration_symbol}. Preserve its signature, "
            f"docstring, and unrelated behavior, and make the smallest edit that calls {work_units.helper_name}. "
            "Do not add imports or any other function."
            + collection_contract
        ),
        "test": (
            f"Return one complete unittest method whose name starts with test_. Directly exercise "
            f"{work_units.helper_name} with focused success and failure-shaped inputs. Use the existing test style, "
            "but do not include a class wrapper, imports, placeholders, or unrelated tests. Your first non-whitespace "
            "text must be def test_ and the response must contain exactly that one method."
        ),
    }[normalized_kind]
    prompt = f"""Exact existing source boundary:
```python
{exact_source}
```

User objective:
{objective}

Approved implementation plan:
{_trim_text(approved_plan, 3500)}

Dependency source produced by an earlier bounded worker:
```python
{dependency_source or '(none)'}
```

Bounded task:
{task_instructions}

Return raw Python source only, with no JSON, Markdown fences, or explanation.
The source must parse independently after dedenting. You do not own files, imports, composition, or writes.
"""
    return ProjectEditPromptStage(
        key=f"leaf_{normalized_kind}_{attempt}",
        label=f"Generating bounded {normalized_kind} work unit ({attempt}/2)",
        system_prompt=(
            "You are a bounded Python code subagent. Produce only the requested leaf source. "
            "The deterministic integrator owns files, imports, composition, and validation."
        ),
        user_prompt=prompt,
        model_tier="local_code",
        num_ctx=num_ctx if profile in {"micro", "small"} else max(num_ctx, 6144),
        num_predict=num_predict,
        timeout=timeout,
        no_progress_seconds=15,
        prefer_coder=True,
        coder_preference=profile,
        response_format="",
    )
