"""Normalize method contracts and check coverage before generation."""
from __future__ import annotations

import ast
import builtins
import re
from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.file_scope_requirement_service import canonical_requirement_role
from tech_connector.services.implementation_plan_quality_part_01 import _requirement_texts


_MODULE_CALLABLES = {
    name.casefold()
    for name in dir(builtins)
    if callable(getattr(builtins, name, None))
}


def _contains_placeholder_mechanic(step: str) -> bool:
    """Recognize unfinished plan language without rejecting Unreal path examples."""

    return bool(re.search(
        r"\b(?:as needed|todo|tbd|placeholder|implement later|"
        r"fill in|your code here|not implemented)\b|(?<!/)\.\.\.",
        step,
        flags=re.IGNORECASE,
    ))


def validate_implementation_plan_completeness(
    implementation_plan: Mapping[str, Any],
    *,
    original_prompt: str = "",
) -> list[str]:
    """Reject plans that cannot serve as bounded generation contracts."""

    errors: list[str] = []
    from tech_connector.services.structural_reasoning_lane_service import (
        classify_structural_reasoning_lane,
    )
    structural_lane = classify_structural_reasoning_lane([original_prompt])
    canonical_codec_task = bool(
        structural_lane and structural_lane.name == "canonical_codec_boundary"
    )
    len_protocol_requested = bool(
        re.search(
            r"\blen\([^()]+\)\s+(?:reports?|returns?|gives?|yields?)\b",
            original_prompt,
            flags=re.IGNORECASE,
        )
    )
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, dict) or str(chunk.get("kind") or "") != "class":
            continue
        contract = chunk.get("declaration_contract") or {}
        if not isinstance(contract, dict):
            continue

        def grounded_name(name: str) -> str:
            if name == "len" and len_protocol_requested:
                return "__len__"
            return "" if name.casefold() in _MODULE_CALLABLES else name

        normalized_tasks: list[dict[str, Any]] = []
        for task in chunk.get("method_tasks") or []:
            if not isinstance(task, Mapping):
                continue
            old_name = str(task.get("name") or "")
            name = grounded_name(old_name)
            if not name:
                continue
            item = dict(task)
            item["name"] = name
            item["signature"] = re.sub(
                rf"^((?:async\s+)?def\s+){re.escape(old_name)}(\s*\()",
                rf"\1{name}\2",
                str(item.get("signature") or ""),
                count=1,
            )
            normalized_tasks.append(item)
        chunk["method_tasks"] = list({
            str(item.get("name") or ""): item for item in normalized_tasks
        }.values())
        required: list[str] = []
        for value in contract.get("required_methods") or []:
            name = grounded_name(str(value))
            if name and name not in required:
                required.append(name)
        contract["required_methods"] = required
        signatures: list[str] = []
        for value in contract.get("callable_signatures") or []:
            signature = str(value)
            match = re.match(
                r"^((?:async\s+)?def\s+)([A-Za-z_][A-Za-z0-9_]*)(\s*\()",
                signature.strip(),
            )
            if match:
                name = grounded_name(match.group(2))
                if not name:
                    continue
                signature = re.sub(
                    rf"^((?:async\s+)?def\s+){re.escape(match.group(2))}(\s*\()",
                    rf"\1{name}\2",
                    signature,
                    count=1,
                )
            if signature not in signatures:
                signatures.append(signature)
        contract["callable_signatures"] = signatures
    coverage = {
        str(item.get("requirement_id") or ""): list(item.get("owners") or [])
        for item in implementation_plan.get("requirement_coverage") or []
        if isinstance(item, Mapping)
    }
    def canonical_declaration(path: Any, owner: Any) -> tuple[str, str]:
        return (
            str(Path(str(path or "")).resolve())
            .replace("\\", "/")
            .casefold(),
            str(owner or "").strip(),
        )

    expected_declarations = {
        canonical_declaration(item.get("file"), item.get("owner"))
        for item in implementation_plan.get("expected_declarations") or []
        if isinstance(item, Mapping) and str(item.get("owner") or "")
    }
    planned_declarations = {
        canonical_declaration(
            chunk.get("path") or chunk.get("file"),
            chunk.get("owner"),
        )
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        and str(chunk.get("owner") or "") != "<module>"
        and not bool(chunk.get("is_test"))
    }
    planned_declarations.update({
        canonical_declaration(
            chunk.get("path") or chunk.get("file"),
            helper.get("owner"),
        )
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        and not bool(chunk.get("is_test"))
        for declaration_contract in [chunk.get("declaration_contract") or {}]
        if isinstance(declaration_contract, Mapping)
        for helper in declaration_contract.get("helper_declarations") or []
        if isinstance(helper, Mapping) and str(helper.get("owner") or "")
    })
    chunk_by_id = {
        str(chunk.get("chunk_id") or ""): chunk
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping) and str(chunk.get("chunk_id") or "")
    }
    for file_path, owner in sorted(expected_declarations):
        if (file_path, owner) not in planned_declarations:
            errors.append(
                f"Requested declaration `{owner}` in `{file_path}` has no plan chunk."
            )
    for file_path, owner in sorted(planned_declarations):
        if expected_declarations and (file_path, owner) not in expected_declarations:
            errors.append(
                f"Plan owner `{owner}` in `{file_path}` is not a requested declaration."
            )
    for requirement_id, owners in coverage.items():
        if not requirement_id or not owners:
            errors.append(
                f"Requirement `{requirement_id or '<missing>'}` has no owner."
            )
            continue
        for owner_id in owners:
            owner_chunk = chunk_by_id.get(str(owner_id))
            if owner_chunk is None:
                errors.append(
                    f"Requirement `{requirement_id}` references unknown declaration "
                    f"owner `{owner_id}`."
                )
                continue
            if str(owner_chunk.get("kind") or "") != "module":
                continue
            requirement_row = next(
                (
                    item
                    for item in owner_chunk.get("requirements") or []
                    if isinstance(item, Mapping)
                    and str(
                        item.get("id") or item.get("requirement_id") or ""
                    )
                    == requirement_id
                ),
                {},
            )
            requirement_text = str(requirement_row.get("text") or "")
            semantic_role = canonical_requirement_role(requirement_row)
            declaration_contract = (
                owner_chunk.get("declaration_contract")
                if isinstance(
                    owner_chunk.get("declaration_contract"), Mapping
                )
                else {}
            )
            deliberately_module_owned = bool(
                semantic_role in {
                    "structure",
                    "file_contract",
                    "package_contract",
                    "constant",
                    "module",
                    "quality",
                    "documentation",
                    "constraint",
                }
                or
                declaration_contract.get("module_entry_point_required")
                or re.search(
                    r"\b(?:__main__|entry\s+point|module\s+docstring|imports?|"
                    r"constants?|exports?|package\s+wiring|module[- ]level\s+"
                    r"(?:registration|initialization|configuration))\b",
                    requirement_text,
                    flags=re.IGNORECASE,
                )
            )
            if not deliberately_module_owned:
                errors.append(
                    f"Behavioral requirement `{requirement_id}` is owned only by "
                    f"module declaration `{owner_id}` without an explicit "
                    "module-operation contract."
                )
    generic_mechanic = (
        "Implement the requirement inside its approved owner without adding "
        "undeclared public behavior."
    )
    requirement_text_by_id = {
        str(requirement.get("id") or requirement.get("requirement_id") or ""): str(
            requirement.get("text") or requirement.get("requirement") or ""
        )
        for requirement in (
            implementation_plan.get("requirements")
            or implementation_plan.get("requirement_ledger")
            or []
        )
        if isinstance(requirement, Mapping)
    }
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping):
            continue
        mechanics_by_requirement = {
            str(item.get("requirement_id") or ""): [
                str(step).strip()
                for step in item.get("steps") or []
                if str(step).strip()
            ]
            for item in chunk.get("implementation_mechanics") or []
            if isinstance(item, Mapping)
        }
        observables_by_requirement = {
            str(item.get("requirement_id") or ""): [
                action
                for action in item.get("actions") or []
                if isinstance(action, Mapping)
                and str(action.get("kind") or "")
                and str(action.get("observable") or "").strip()
            ]
            for item in chunk.get("observable_contracts") or []
            if isinstance(item, Mapping)
        }
        requirement_evidence = {
            str(item.get("requirement_id") or ""): item
            for item in chunk.get("requirement_evidence") or []
            if isinstance(item, Mapping)
        }
        for requirement in chunk.get("requirements") or []:
            if not isinstance(requirement, Mapping):
                continue
            requirement_id = str(
                requirement.get("id")
                or requirement.get("requirement_id")
                or ""
            )
            semantic_role = canonical_requirement_role(requirement)
            if semantic_role in {
                "constant",
                "entry_point",
                "export",
                "file_contract",
                "import",
                "imports",
                "module",
                "module_wiring",
                "package_contract",
                "package_wiring",
                "quality",
                "documentation",
                "constraint",
                "structure",
            }:
                continue
            steps = mechanics_by_requirement.get(requirement_id, [])
            if not steps or steps == [generic_mechanic]:
                errors.append(
                    f"Implementation plan has no concrete mechanics for "
                    f"`{requirement_id}` in `{chunk.get('chunk_id') or '<missing>'}`."
                )
            placeholder_steps = [
                step
                for step in steps
                if _contains_placeholder_mechanic(step)
            ]
            if placeholder_steps:
                errors.append(
                    "Implementation plan contains placeholder mechanics for "
                    f"`{requirement_id}` in "
                    f"`{chunk.get('chunk_id') or '<missing>'}`."
                )
            if not observables_by_requirement.get(requirement_id):
                errors.append(
                    f"Implementation plan has no machine-inspectable observable "
                    f"contract for `{requirement_id}` in "
                    f"`{chunk.get('chunk_id') or '<missing>'}`."
                )
            evidence_contract = requirement_evidence.get(requirement_id, {})
            declaration_contract = (
                chunk.get("declaration_contract")
                if isinstance(chunk.get("declaration_contract"), Mapping)
                else {}
            )
            has_callable_contract = False
            for raw_signature in declaration_contract.get(
                "callable_signatures"
            ) or []:
                signature = re.sub(
                    r"\)\s*:\s*->\s*",
                    ") -> ",
                    str(raw_signature).strip(),
                ).rstrip(":").strip()
                try:
                    parsed_signature = ast.parse(
                        signature + ":\n    pass"
                    )
                except SyntaxError:
                    continue
                if (
                    len(parsed_signature.body) == 1
                    and isinstance(
                        parsed_signature.body[0],
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                ):
                    has_callable_contract = True
                    break
            if (
                bool(evidence_contract.get("requires_callable_evidence"))
                and not has_callable_contract
                and not any(
                    bool(item.get("selected_for_generation"))
                    and str(item.get("signature") or "")
                    and str(item.get("kind") or "").casefold()
                    not in {"class", "module", "property", "attribute"}
                    and not str(item.get("signature") or "")
                    .lstrip()
                    .casefold()
                    .startswith("class ")
                    and (
                        str(item.get("kind") or "").casefold()
                        in {
                            "function",
                            "method",
                            "async_function",
                            "async_method",
                        }
                        or "(" in str(item.get("signature") or "")
                    )
                    for item in evidence_contract.get("evidence") or []
                    if isinstance(item, Mapping)
                )
            ):
                errors.append(
                    f"API-relevant requirement `{requirement_id}` has no selected "
                    "callable definition with an exact signature."
                )
    global_dependency_policy = (
        implementation_plan.get("dependency_policy")
        if isinstance(implementation_plan.get("dependency_policy"), Mapping)
        else {}
    )
    package_selected_evidence_names = {
        str(item.get("name") or "").casefold()
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        for item in chunk.get("evidence") or []
        if isinstance(item, Mapping)
        and bool(item.get("selected_for_generation"))
    }
    generated_owner_names = {
        value
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        for path in [str(chunk.get("path") or "").replace("\\", "/")]
        if path
        for value in {
            path.casefold(),
            Path(path).name.casefold(),
            Path(path).stem.casefold(),
            path.removesuffix(".py").replace("/", ".").casefold(),
        }
    }
    for required_owner in global_dependency_policy.get("required_owners") or []:
        required_owner_text = str(required_owner).casefold()
        required_owner_leaf = required_owner_text.rsplit(".", 1)[-1]
        if (
            required_owner_text in generated_owner_names
            or required_owner_leaf in generated_owner_names
            or required_owner_text.removesuffix(".py") in generated_owner_names
        ):
            continue
        if (
            global_dependency_policy.get("exclusive_owner_required")
            and not any(
                required_owner_text in evidence_name
                or required_owner_leaf
                in evidence_name.rsplit(".", 1)[0].split(".")
                for evidence_name in package_selected_evidence_names
            )
        ):
            errors.append(
                f"Exclusive dependency owner `{required_owner}` has no selected "
                "callable evidence anywhere in the approved package plan."
            )
    prompt = str(original_prompt or "")
    prompt_lower = prompt.casefold()
    explicit_qualified_methods = list(dict.fromkeys(re.findall(
        r"\b([A-Z][A-Za-z0-9_]*)\.([a-z_][A-Za-z0-9_]*)\s*\(",
        prompt,
    )))
    external_qualified_methods = {
        (owner, method)
        for _host, owner, method in re.findall(
            r"\b(unreal|maya(?:\.cmds)?|cmds|bpy|pyfbsdk|"
            r"PySide6|PySide2|PyQt6|PyQt5)\."
            r"([A-Z][A-Za-z0-9_]*)\.([a-z_][A-Za-z0-9_]*)\s*\(",
            prompt,
        )
    }
    explicit_signal_handlers = set(re.findall(
        r"\b[A-Za-z_][A-Za-z0-9_]*\."
        r"(?:clicked|triggered|toggled|accepted|rejected|activated)"
        r"\b[^\n.;]{0,80}?\bto\s+(?:self\.)?"
        r"([a-z_][A-Za-z0-9_]*)\b",
        prompt,
        flags=re.IGNORECASE,
    ))
    chunk_by_owner = {
        str(chunk.get("owner") or ""): chunk
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        and str(chunk.get("owner") or "") != "<module>"
    }
    all_requirement_rows = {
        str(item.get("id") or item.get("requirement_id") or ""): str(
            item.get("text")
            or item.get("requirement")
            or item.get("description")
            or ""
        )
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        for item in chunk.get("requirements") or []
        if isinstance(item, Mapping)
    }
    for owner, method_name in explicit_qualified_methods:
        if (owner, method_name) in external_qualified_methods:
            continue
        chunk = chunk_by_owner.get(owner)
        if chunk is None:
            errors.append(
                f"Prompt-faithfulness failure: explicit owner `{owner}` from "
                f"`{owner}.{method_name}(...)` has no declaration chunk."
            )
            continue
        contract = chunk.get("declaration_contract") or {}
        required_methods = {
            str(value) for value in contract.get("required_methods") or []
        }
        if method_name not in required_methods:
            errors.append(
                f"Prompt-faithfulness failure: `{owner}.{method_name}` is "
                "explicitly requested but absent from its declaration contract."
            )
        owning_requirement_ids = {
            str(item.get("id") or item.get("requirement_id") or "")
            for item in chunk.get("requirements") or []
            if isinstance(item, Mapping)
        }
        source_requirement_ids = {
            requirement_id
            for requirement_id, requirement_text in all_requirement_rows.items()
            if f"{owner}.{method_name}" in requirement_text
        }
        if source_requirement_ids and not (
            owning_requirement_ids & source_requirement_ids
        ):
            errors.append(
                f"Prompt-faithfulness failure: `{owner}.{method_name}` is "
                "assigned to a different declaration owner."
            )

    planned_method_owners: dict[str, set[str]] = {}
    for owner, chunk in chunk_by_owner.items():
        contract = chunk.get("declaration_contract") or {}
        required_task_methods = {
            str(value)
            for value in contract.get("required_methods") or []
            if str(value)
        }
        explicit_method_tasks = {
            str(item.get("name") or "")
            for item in chunk.get("method_tasks") or []
            if isinstance(item, Mapping) and str(item.get("name") or "")
        }
        missing_method_tasks = sorted(
            required_task_methods - explicit_method_tasks
        )
        if missing_method_tasks:
            errors.append(
                f"Plan owner `{owner}` has required callable declarations without "
                "independent method tasks: "
                + ", ".join(missing_method_tasks)
                + "."
            )
        planned_methods = {
            str(value)
            for value in contract.get("required_methods") or []
            if str(value)
        }
        planned_methods.update(
            str(item.get("name") or "")
            for item in chunk.get("method_tasks") or []
            if isinstance(item, Mapping) and str(item.get("name") or "")
        )
        planned_method_owners[owner] = planned_methods
        requested_owner_methods = {
            method_name
            for explicit_owner, method_name in explicit_qualified_methods
            if explicit_owner == owner
        }
        owned_requirement_text = "\n".join(
            str(item.get("text") or item.get("requirement") or "")
            for item in chunk.get("requirements") or []
            if isinstance(item, Mapping)
        )
        requested_owner_methods.update(
            method_name
            for method_name in planned_methods
            if re.search(
                rf"(?<![.\w]){re.escape(method_name)}\s*\(",
                owned_requirement_text,
            )
        )
        if (
            "__post_init__" in planned_methods
            and re.search(
                r"\bvalidate\b[^.!?\n;]{0,100}\bconstructor\b"
                r"|\bconstructor\b[^.!?\n;]{0,100}\bvalidat",
                owned_requirement_text,
                flags=re.IGNORECASE,
            )
        ):
            requested_owner_methods.add("__post_init__")
        if (
            "__post_init__" in planned_methods
            and any(
                isinstance(item, Mapping)
                and str(item.get("name") or "") == "__post_init__"
                and bool(item.get("requirement_ids"))
                and bool(item.get("implementation_mechanics"))
                and bool(item.get("validation_cases"))
                for item in chunk.get("method_tasks") or []
            )
        ):
            requested_owner_methods.add("__post_init__")
        decorators = {
            str(value).rsplit(".", 1)[-1]
            for value in contract.get("decorators") or []
        }
        owner_is_error = owner.endswith(("Error", "Exception"))
        owner_is_data = "dataclass" in decorators
        if owner_is_data:
            explicit_field_rows = [
                (match.group(1), match.group(2).strip().rstrip(","))
                for clause in re.findall(
                    rf"\b(?:immutable\s+)?{re.escape(owner)}\s+dataclass\s+with\s+"
                    r"(.+?)(?=;\s*|\.\s+[A-Z]|\Z)",
                    prompt,
                    flags=re.IGNORECASE,
                )
                for normalized_clause in [
                    re.sub(
                        r",\s*(?:and|or)\s+"
                        r"(?=[a-z_][A-Za-z0-9_]*\s*:)",
                        ", ",
                        clause,
                        flags=re.IGNORECASE,
                    )
                ]
                for match in re.finditer(
                    r"\b([a-z_][A-Za-z0-9_]*)\s*:\s*(.+?)"
                    r"(?=,\s*[a-z_][A-Za-z0-9_]*\s*:|\Z)",
                    normalized_clause,
                )
            ]
            planned_fields = {
                str(field.get("name") or ""): str(field.get("type") or "")
                for field in contract.get("fields") or []
                if isinstance(field, Mapping)
            }
            for field_name, field_type in explicit_field_rows:
                if planned_fields.get(field_name) != field_type:
                    errors.append(
                        f"Prompt-faithfulness failure: `{owner}.{field_name}` "
                        f"must preserve explicit type `{field_type}`."
                    )
            if (
                re.search(
                    rf"\bimmutable\s+{re.escape(owner)}\s+dataclass\b",
                    prompt,
                    flags=re.IGNORECASE,
                )
                and not bool(contract.get("immutable"))
            ):
                errors.append(
                    f"Prompt-faithfulness failure: `{owner}` lost its explicit "
                    "immutable dataclass contract."
                )
        if owner_is_error or owner_is_data:
            invented = sorted(
                method
                for method in planned_methods
                if method != "__init__" and method not in requested_owner_methods
            )
            if invented:
                errors.append(
                    f"Prompt-faithfulness failure: `{owner}` is an "
                    f"{'exception' if owner_is_error else 'data'} declaration "
                    "but owns unrequested behavior: " + ", ".join(invented)
                )
        for requirement in chunk.get("requirements") or []:
            if not isinstance(requirement, Mapping):
                continue
            requirement_text = str(requirement.get("text") or "")
            if (
                (owner_is_error or owner_is_data)
                and owner not in requirement_text
                # Wire validation clauses may be conservatively duplicated onto
                # a preserved data model by planning. The provider-neutral
                # codec module pass owns their executable implementation.
                and not (canonical_codec_task and owner_is_data)
                and not (
                    owner_is_data
                    and re.search(
                        r"\bconstructor\b",
                        requirement_text,
                        flags=re.IGNORECASE,
                    )
                )
                and re.search(
                    r"\b(?:execute|run|schedule|create|build|update|connect|"
                    r"load|save|import|export|validate)\w*\b",
                    requirement_text,
                    flags=re.IGNORECASE,
                )
            ):
                errors.append(
                    f"Prompt-faithfulness failure: `{owner}` owns unrelated "
                    f"requirement `{requirement.get('id') or ''}`."
                )
        callable_signatures = list(
            contract.get("callable_signatures") or []
        )
        retained_callable_signatures: list[str] = []
        for signature_index, signature in enumerate(callable_signatures):
            signature_text = str(signature).strip()
            signature_text = re.sub(
                r"\)\s*:\s*->\s*",
                ") -> ",
                signature_text,
            ).rstrip(":").strip()
            callable_signatures[signature_index] = signature_text
            try:
                parsed = ast.parse(signature_text + ":\n    pass")
            except SyntaxError as exc:
                signature_name_match = re.match(
                    r"^(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(",
                    signature_text,
                )
                signature_name = (
                    signature_name_match.group(1)
                    if signature_name_match
                    else ""
                )
                if signature_name and re.search(
                    rf"\.[ \t]*{re.escape(signature_name)}\s*\(",
                    original_prompt,
                ):
                    # A qualified dependency/API call such as
                    # ``os.path.expanduser('...')`` is executable evidence, not
                    # a declaration request.  Local-model plan review can
                    # otherwise turn its literal arguments into an impossible
                    # class method signature.
                    continue
                errors.append(
                    f"Plan-feasibility failure: `{owner}` has an invalid or "
                    f"truncated callable signature `{signature_text}`: {exc}."
                )
                continue
            if (
                len(parsed.body) != 1
                or not isinstance(
                    parsed.body[0],
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                )
            ):
                errors.append(
                    f"Plan-feasibility failure: `{owner}` has a non-callable "
                    f"signature contract `{signature_text}`."
                )
                continue
            signature_name = parsed.body[0].name
            if (
                str(contract.get("kind") or "") == "class"
                and
                signature_name != "__init__"
                and signature_name not in planned_methods
            ):
                errors.append(
                    f"Prompt-faithfulness failure: `{owner}.{signature_name}` "
                    "has a callable contract without explicit method ownership."
                )
            if (
                str(contract.get("kind") or "") == "function"
                and signature_name != owner.rsplit(".", 1)[-1]
            ):
                errors.append(
                    f"Prompt-faithfulness failure: function owner `{owner}` "
                    f"declares unrelated callable `{signature_name}`."
                )
            retained_callable_signatures.append(signature_text)
        if isinstance(contract, dict):
            contract["callable_signatures"] = retained_callable_signatures

    for handler in sorted(explicit_signal_handlers):
        if not any(
            handler in methods for methods in planned_method_owners.values()
        ):
            errors.append(
                f"Prompt-faithfulness failure: connected handler `{handler}` "
                "is absent from every class contract."
            )

    package_prefix_match = re.search(
        r"\b(?:under|inside|within|in)\s+"
        r"([A-Za-z_][A-Za-z0-9_]*(?:[\\/][A-Za-z_][A-Za-z0-9_]*)*)"
        r"\s*:\s*(?=[^.!?\n]*\.py\b)",
        prompt,
        flags=re.IGNORECASE,
    )
    if package_prefix_match:
        expected_prefix = (
            package_prefix_match.group(1).replace("\\", "/").casefold() + "/"
        )
        for file_item in implementation_plan.get("files") or []:
            if not isinstance(file_item, Mapping):
                continue
            path = str(file_item.get("path") or "").replace("\\", "/")
            if path and expected_prefix not in path.casefold():
                errors.append(
                    "Prompt-faithfulness failure: planned file is outside "
                    f"requested package `{expected_prefix.rstrip('/')}`: {path}"
                )

    capability_contracts = [
        item
        for item in implementation_plan.get(
            "validated_capability_contracts"
        ) or []
        if isinstance(item, Mapping)
    ]
    capability_names = {
        str(item.get("name") or "").casefold()
        for item in capability_contracts
        if str(item.get("signature") or "").strip()
        and str(item.get("strength") or "") in {
            "authoritative_signature",
            "verified_definition",
        }
    }
    explicit_external_calls = list(dict.fromkeys(re.findall(
        r"\b((?:unreal|maya(?:\.cmds)?|cmds|bpy|pyfbsdk|"
        r"PySide6|PySide2|PyQt6|PyQt5)"
        r"(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\s*\(",
        prompt,
    )))
    for call_path in explicit_external_calls:
        expected = call_path.casefold()
        expected_suffix = ".".join(expected.split(".")[-2:])
        if not any(
            candidate == expected
            or candidate.endswith("." + expected_suffix)
            for candidate in capability_names
        ):
            errors.append(
                "Plan-feasibility failure: explicitly requested external call "
                f"`{call_path}` has no authoritative signature contract."
            )

    for proposal in implementation_plan.get("proposed_interfaces") or []:
        if not isinstance(proposal, Mapping):
            continue
        signature = str(proposal.get("signature") or "")
        proposed_names = re.findall(
            r"\b(?:def\s+)?([a-z_][A-Za-z0-9_]*)\s*\(",
            signature,
        )
        if bool(proposal.get("approval_required")) and not any(
            name.casefold() in prompt_lower for name in proposed_names
        ):
            errors.append(
                "Prompt-faithfulness failure: unrequested cross-file interface "
                f"was proposed: `{signature}`."
            )
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping):
            errors.append("Implementation plan contains a non-object chunk.")
            continue
        chunk_id = str(chunk.get("chunk_id") or "<missing>")
        contract = chunk.get("declaration_contract")
        if not isinstance(contract, Mapping):
            errors.append(f"Chunk `{chunk_id}` has no declaration contract.")
        mechanics = {
            str(item.get("requirement_id") or ""): item.get("steps") or []
            for item in chunk.get("implementation_mechanics") or []
            if isinstance(item, Mapping)
        }
        validations = {
            str(item.get("requirement_id") or ""): item.get("checks") or []
            for item in chunk.get("validation_cases") or []
            if isinstance(item, Mapping)
        }
        for requirement in _requirement_texts(chunk):
            requirement_id = requirement["id"]
            requirement_text = str(requirement.get("text") or "")
            requirement_mechanics = [
                str(step).strip()
                for step in mechanics.get(requirement_id) or []
                if str(step).strip()
            ]
            if not requirement_mechanics:
                errors.append(
                    f"Chunk `{chunk_id}` has no implementation mechanics for "
                    f"`{requirement_id}`."
                )
            ambiguous_mechanics: list[str] = []
            for step in requirement_mechanics:
                if re.search(
                    r"\b(?:as appropriate|if needed|as needed|and/or|"
                    r"may occur|or log|or a button|or otherwise)\b",
                    step,
                    flags=re.IGNORECASE,
                ):
                    ambiguous_mechanics.append(step)
                    continue
                for _label, mutation_pattern in (
                    ("update", r"\bupdat(?:e|ed|es|ing)\b"),
                    ("populate", r"\bpopulat(?:e|ed|es|ing)\b"),
                    ("display", r"\bdisplay(?:ed|s|ing)?\b"),
                    ("log", r"\blog(?:ged|s|ging)?\b"),
                    ("save", r"\bsav(?:e|ed|es|ing)\b"),
                    ("delete", r"\bdelet(?:e|ed|es|ing)\b"),
                    ("emit", r"\bemit(?:ted|s|ting)?\b"),
                ):
                    if re.search(
                        rf"\b(?:do\s+not|don't|never|without)\b"
                        rf"[^.;]{{0,40}}{mutation_pattern}",
                        step,
                        flags=re.IGNORECASE,
                    ):
                        continue
                    requirement_operation_pattern = mutation_pattern
                    if _label == "emit":
                        requirement_operation_pattern = (
                            r"\bemit(?:ted|s|ting)?\b"
                            r"|\bsignals?\b|\bcallbacks?\b"
                            r"|\bdeliver(?:ed|s|ing)?\b"
                            r"|\breport(?:ed|s|ing)?\b"
                        )
                    if (
                        re.search(mutation_pattern, step, flags=re.IGNORECASE)
                        and not re.search(
                            requirement_operation_pattern,
                            requirement_text,
                            flags=re.IGNORECASE,
                        )
                    ):
                        ambiguous_mechanics.append(step)
                        break
            if ambiguous_mechanics:
                errors.append(
                    f"Chunk `{chunk_id}` has ambiguous implementation mechanics "
                    f"for `{requirement_id}`. Each step must select one exact "
                    "operation and may not invent an unrequested side effect: "
                    + " | ".join(dict.fromkeys(ambiguous_mechanics))
                )
            if not validations.get(requirement_id):
                errors.append(
                    f"Chunk `{chunk_id}` has no validation cases for "
                    f"`{requirement_id}`."
                )
        unresolved = list(chunk.get("unresolved_host_api_queries") or [])
        if unresolved:
            errors.append(
                f"Chunk `{chunk_id}` still has unresolved host APIs: "
                + ", ".join(str(item) for item in unresolved)
            )
    generation_contract = implementation_plan.get("generation_contract")
    if not isinstance(generation_contract, Mapping):
        errors.append("Plan has no generation contract.")
    return errors
