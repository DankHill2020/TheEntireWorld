"""Generate declaration-level edits and assemble them into files."""
from __future__ import annotations

import ast
import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.project_edit.models import ProjectEditPlan, ProjectEditPromptStage
from tech_connector.services.project_edit.planning.chunks import _chunk_manifest_declarations


def _build_owner_reasoning_checklist(
    requirements: Iterable[Mapping[str, Any]],
) -> list[str]:
    """Derive a compact implementation checklist from explicit requirement text."""

    texts = [
        str(item.get("text") or item.get("requirement") or "").strip()
        for item in requirements
        if isinstance(item, Mapping)
        and str(item.get("text") or item.get("requirement") or "").strip()
    ]
    combined = " ".join(texts).casefold()
    checklist = [
        "Before emitting code, map every owned requirement ID to the exact branch, "
        "state transition, validation, or return expression that implements it; "
        "reconcile interacting clauses instead of implementing each sentence in isolation.",
    ]
    if "none" in combined and "empty" in combined:
        checklist.append(
            "Treat an omitted/None value and an explicitly empty value as distinct "
            "states whenever the requirements give them different outcomes."
        )
    if "bool" in combined and any(
        token in combined for token in ("int", "integer", "number")
    ):
        checklist.append(
            "Python bool is an int subclass: when bool is excluded, use an exact "
            "integer-type check or an explicit bool rejection at every stated boundary."
        )
    if any(
        token in combined
        for token in ("case-insensitive", "case insensitive", "casefold")
    ):
        checklist.append(
            "Normalize both requested and available identifiers with one consistent "
            "case-insensitive key while preserving the required original spelling."
        )
    if any(token in combined for token in ("project order", "input order", "in order")):
        checklist.append(
            "Preserve the explicitly requested source order; filter in that order and "
            "do not replace it with requested-set, mapping, or sorted order."
        )
    if any(token in combined for token in ("selected", "selection", "requested names")):
        checklist.append(
            "For explicit selection, normalize the requested set, prove every requested "
            "item is eligible, reject missing/ineligible items as specified, then filter "
            "eligible source records without losing source order."
        )
    if any(token in combined for token in ("deduplicate", "duplicate", "first ")):
        checklist.append(
            "Apply first-wins/deduplication only at the requirement's eligible acceptance "
            "point; an earlier rejected or disabled record must not consume the key."
        )
    if any(token in combined for token in ("raise ", "reject", "invalid")):
        checklist.append(
            "Enumerate every stated invalid boundary and validate it before dependent "
            "output or mutation, using the exact requested exception behavior."
        )
    if any(token in combined for token in ("exactly", "exact keys", "exact fields")):
        checklist.append(
            "Construct the exact requested public result shape; do not leak source-only "
            "fields or substitute a nearby container type."
        )
    if any(
        token in combined
        for token in ("never mutate", "do not mutate", "without mutating", "immutable")
    ):
        checklist.append(
            "Keep caller-owned inputs unchanged on success and rejection; build distinct "
            "result containers and copy nested mutable payloads when required."
        )
    checklist.append(
        "Perform a final silent coverage audit against the owned requirement IDs and "
        "correct omissions or contradictions before returning raw code."
    )
    return checklist


def build_project_edit_artifact_chunk_stages(
    plan: ProjectEditPlan,
    manifest: list[dict[str, Any]],
    requirement_ledger: list[dict[str, Any]],
    assignments: list[dict[str, Any]],
    implementation_plan: Mapping[str, Any] | None = None,
) -> list[tuple[str, str, ProjectEditPromptStage]]:
    """Build dependency-ordered symbol generation stages from semantic ownership."""

    from tech_connector.services.explicit_edit_scope_service import retire_requested_private_declarations
    retire_requested_private_declarations(str(getattr(plan,'prompt','') or ''),manifest)
    declarations = _chunk_manifest_declarations(manifest)
    declaration_by_id = {
        item["declaration_id"]: item for item in declarations
    }
    requirement_by_id = {
        str(item.get("id") or item.get("requirement_id") or ""): str(
            item.get("text")
            or item.get("requirement")
            or item.get("description")
            or ""
        )
        for item in requirement_ledger
    }
    owned_requirements: dict[str, list[dict[str, str]]] = {}
    dependencies: dict[str, set[str]] = {}
    for assignment in assignments:
        requirement_id = str(assignment["requirement_id"])
        for declaration_id in assignment["declaration_ids"]:
            owned_requirements.setdefault(declaration_id, []).append({
                "id": requirement_id,
                "text": requirement_by_id.get(requirement_id, ""),
                "semantic_role": str(assignment.get("semantic_role") or "behavior"),
                "reason": str(assignment.get("reason") or ""),
            })
            dependencies.setdefault(declaration_id, set()).update(
                str(item)
                for item in assignment.get("depends_on") or []
                if str(item) != declaration_id
            )

    approved_chunks = {
        str(item.get("chunk_id") or ""): item
        for item in (implementation_plan or {}).get("chunks") or []
        if isinstance(item, Mapping)
    }
    declaration_ids_by_path: dict[str, list[str]] = {}
    for declaration_id, declaration in declaration_by_id.items():
        normalized_path = str(declaration.get("path") or "").replace(
            "\\", "/"
        ).casefold()
        declaration_ids_by_path.setdefault(normalized_path, []).append(
            declaration_id
        )
    file_dependencies_by_path = {
        str(item.get("path") or "").replace("\\", "/").casefold(): [
            str(value) for value in item.get("depends_on") or [] if str(value)
        ]
        for item in (implementation_plan or {}).get("files") or []
        if isinstance(item, Mapping)
    }

    def dependency_declaration_ids(value: str) -> set[str]:
        if value in declaration_by_id:
            return {value}
        normalized = str(value or "").replace("\\", "/").casefold()
        return {
            declaration_id
            for path, declaration_ids in declaration_ids_by_path.items()
            if path == normalized
            or path.endswith("/" + normalized.lstrip("./"))
            for declaration_id in declaration_ids
        }

    for declaration_id, declaration in declaration_by_id.items():
        approved_chunk = approved_chunks.get(declaration_id, {})
        dependency_values = [
            *[
                str(item)
                for item in approved_chunk.get("depends_on") or []
                if str(item)
            ],
            *file_dependencies_by_path.get(
                str(declaration.get("path") or "")
                .replace("\\", "/")
                .casefold(),
                [],
            ),
        ]
        for dependency_value in dependency_values:
            dependencies.setdefault(declaration_id, set()).update(
                dependency_declaration_ids(dependency_value)
                - {declaration_id}
            )

    pending = {
        declaration_id
        for declaration_id in owned_requirements
        if bool(
            approved_chunks.get(declaration_id, {}).get(
                "generation_required",
                True,
            )
        )
    }
    ordered_ids: list[str] = []
    while pending:
        ready = sorted(
            item
            for item in pending
            if not (dependencies.get(item, set()) & pending)
        )
        if not ready:
            ready = [sorted(pending)[0]]
        ordered_ids.extend(ready)
        pending.difference_update(ready)

    stages: list[tuple[str, str, ProjectEditPromptStage]] = []
    for capsule_index, declaration_id in enumerate(ordered_ids, start=1):
        path = declaration_by_id[declaration_id]["path"]
        existing_source_read_error = ""
        try:
            existing_source = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            existing_source = ""
            if Path(path).exists():
                existing_source_read_error = str(exc)
        file_chunk_ids = [declaration_id]
        file_chunk_set = set(file_chunk_ids)
        file_dependencies = sorted({
            dependency_id
            for declaration_id in file_chunk_ids
            for dependency_id in dependencies.get(declaration_id, set())
            if dependency_id not in file_chunk_set
        })
        contracts = [
            approved_chunks.get(declaration_id, {})
            for declaration_id in file_chunk_ids
        ]
        declarations_for_file = [
            declaration_by_id[declaration_id]
            for declaration_id in file_chunk_ids
        ]
        expected_public_symbols = [
            declaration["owner"]
            for declaration in declarations_for_file
            if declaration["owner"] != "<module>"
        ]
        all_file_owners = [
            declaration["owner"]
            for declaration in declarations
            if declaration["path"] == path
            and declaration["owner"] != "<module>"
        ]
        all_file_owners.extend(
            str(helper.get("owner") or "")
            for declaration in declarations
            if declaration["path"] == path
            for helper in (
                (
                    approved_chunks.get(
                        declaration["declaration_id"], {}
                    ).get("declaration_contract")
                    or {}
                ).get("helper_declarations")
                or []
            )
            if isinstance(helper, Mapping)
            and str(helper.get("owner") or "")
        )
        all_file_owners = list(dict.fromkeys(all_file_owners))
        requirement_ids = list(dict.fromkeys(
            item["id"]
            for declaration_id in file_chunk_ids
            for item in owned_requirements[declaration_id]
        ))
        file_owned_requirements = list({
            str(item["id"]): dict(item)
            for declaration_id in file_chunk_ids
            for item in owned_requirements[declaration_id]
        }.values())
        canonical_contract_hash = hashlib.sha256(
            json.dumps(
                contracts,
                ensure_ascii=True,
                sort_keys=True,
                default=str,
            ).encode("utf-8")
        ).hexdigest()
        owner_declaration = declarations_for_file[0]
        owner_contract = contracts[0] if contracts else {}
        declaration_contract = (
            owner_contract.get("declaration_contract")
            if isinstance(owner_contract, Mapping)
            else {}
        ) or {}
        exact_dependency_signatures = [
            {
                "name": str(item.get("name") or ""),
                "signature": str(item.get("signature") or ""),
                "requirement_ids": list(item.get("requirement_ids") or []),
                "provider": str(item.get("provider") or ""),
                "usage_role": str(item.get("usage_role") or "invoke"),
                "access_kind": str(item.get("access_kind") or ""),
                "import_statement": str(item.get("import_statement") or ""),
                "source_excerpt": str(
                    item.get("source_excerpt") or item.get("source") or ""
                )[:1200],
                "return_schema": item.get("return_schema")
                or item.get("schema")
                or {},
            }
            for item in owner_contract.get("evidence") or []
            if isinstance(item, Mapping)
            and (
                bool(item.get("selected_for_generation"))
                or bool(item.get("dependency_for_selected"))
            )
        ]
        payload = {
            "mode": "generate_approved_owner_capsule",
            "target_path": path,
            "owner": {
                "declaration_id": declaration_id,
                "qualified_name": str(
                    owner_declaration.get("owner") or "<module>"
                ),
                "kind": str(owner_declaration.get("kind") or ""),
                "base": str(owner_declaration.get("base") or ""),
            },
            "owned_requirements": file_owned_requirements,
            "reasoning_checklist": _build_owner_reasoning_checklist(
                file_owned_requirements
            ),
            "declaration_contract": declaration_contract,
            "implementation_mechanics": list(
                owner_contract.get("implementation_mechanics") or []
            ),
            "method_tasks": list(owner_contract.get("method_tasks") or []),
            "observable_contracts": list(
                owner_contract.get("observable_contracts") or []
            ),
            "exact_dependency_signatures": exact_dependency_signatures,
            "integration_boundary": {
                "depends_on": file_dependencies,
                "required_interfaces": list(
                    owner_contract.get("required_dependency_interfaces") or []
                ),
                "proposed_interfaces": list(
                    owner_contract.get("proposed_interfaces") or []
                ),
            },
            "canonical_contract_sha256": canonical_contract_hash,
            "output": {
                "format": (
                    "one complete raw Python declaration plus only its required "
                    "imports; module owners may emit module wiring"
                ),
                "exact_owner_only": True,
                "approved_contracts_are_authoritative": True,
                "placeholders_forbidden": True,
                "unrelated_declarations_forbidden": True,
            },
        }
        assertion_lines: list[str] = [
            "Every owned_requirements entry above is mandatory executable behavior.",
            "Return syntactically valid production code with complete public type "
            "annotations and substantive public docstrings. Use concrete public "
            "types inferred from the request, verified dependencies, and return "
            "shape; `Any` does not satisfy a concretely inferable public contract.",
            "Keep the module docstring as the first statement, before imports. For "
            "requested reStructuredText docstrings, place a blank line after the "
            "summary, indent one `:param name:` field per parameter and one "
            "`:return:` field inside the docstring, and describe the domain value; "
            "generic text such as `result`, `value`, or `Gets item` is incomplete.",
            "Emit no placeholder body, invented dependency, invented public symbol, "
            "unverified API call, unreachable requested behavior, or introduced "
            "dead code.",
            "Accept no public constructor parameter unless it is request-owned, "
            "data-flow-owned, or required by a verified base signature.",
            "Keep one canonical implementation per behavior. Do not add an "
            "unreferenced private helper or duplicate working logic under another "
            "method name.",
            "For ordered output use a complete deterministic key with a semantic "
            "tie-breaker; for named exclusions compare canonical units exactly.",
            "For iterative progress derive totals from real work. Threaded UI "
            "owners must prevent overlapping starts and connect finished cleanup.",
            "For a background operation, instantiate the approved dependency owner "
            "and pass its exact bound callable to the worker. Never substitute a "
            "lambda, demonstration payload, or locally invented operation.",
            "Dependency callable signatures are invocation evidence only. Never "
            "redeclare or copy a dependency method onto the generated owner unless "
            "that method is explicitly present in the owner's declaration contract.",
            "Use one self-consistent handler per signal role. Every private self-call "
            "must resolve to a method declared in the same class, every handler must "
            "be reachable from construction or a constructor-connected signal, and "
            "the worker's result, error, progress, and finished paths must connect "
            "before start(). Keep the initiating control disabled or guard the "
            "retained worker until finished cleanup releases it.",
        ]
        dependency_assertions: list[str] = []
        for dependency_id in file_dependencies:
            dependency_declaration = declaration_by_id.get(dependency_id, {})
            dependency_owner = str(
                dependency_declaration.get("owner") or ""
            )
            if not dependency_owner or dependency_owner == "<module>":
                continue
            dependency_contract = approved_chunks.get(dependency_id, {}).get(
                "declaration_contract"
            ) or {}
            dependency_signatures = [
                str(value)
                for value in dependency_contract.get(
                    "callable_signatures"
                ) or []
                if str(value)
            ]
            dependency_assertions.append(
                f"{owner_declaration.get('owner')}: import and consume validated "
                f"dependency owner {dependency_owner}"
                + (
                    " through " + "; ".join(dependency_signatures)
                    if dependency_signatures
                    else ""
                )
                + "; do not copy its implementation or replace it with lower-level "
                "dependencies."
            )
        assertion_lines.extend(dependency_assertions)
        for contract in contracts:
            owner = str(contract.get("owner") or "<module>")
            declaration_contract = contract.get("declaration_contract") or {}
            dependency_policy = (
                declaration_contract.get("dependency_policy")
                if isinstance(
                    declaration_contract.get("dependency_policy"), Mapping
                )
                else {}
            )
            forbidden_imports = [
                str(module)
                for module in dependency_policy.get("forbidden_imports") or []
                if str(module).strip()
            ]
            if forbidden_imports:
                assertion_lines.append(
                    f"{owner}: the explicit request forbids importing "
                    + ", ".join(forbidden_imports)
                    + "; this overrides every general host-import allowance. "
                    "Use only the approved dependency owner or transport."
                )
            selected_dependency_names = {
                str(item.get("name") or "").casefold()
                for item in exact_dependency_signatures
            }
            required_owners = [
                str(owner_name)
                for owner_name in dependency_policy.get("required_owners") or []
                if str(owner_name).strip()
                and any(
                    str(owner_name).casefold() in dependency_name
                    or str(owner_name).casefold().rsplit(".", 1)[-1]
                    in dependency_name.rsplit(".", 1)[0].split(".")
                    for dependency_name in selected_dependency_names
                )
            ]
            if required_owners:
                assertion_lines.append(
                    f"{owner}: invoke external operations only through selected "
                    "callables owned by "
                    + ", ".join(required_owners)
                    + "."
                )
            assertion_lines.extend(
                f"{owner}: governing dependency constraint: {clause}"
                for clause in dependency_policy.get("constraints") or []
                if str(clause).strip()
            )
            execution_constraints = (
                declaration_contract.get("execution_constraints")
                if isinstance(
                    declaration_contract.get("execution_constraints"), Mapping
                )
                else {}
            )
            if execution_constraints.get("requires_off_ui_thread"):
                assertion_lines.append(
                    f"{owner}: dispatch blocking work outside the UI thread; the "
                    "signal handler must return immediately and must not sleep, "
                    "pump events, wait, join, poll, or run a blocking loop."
                )
            if execution_constraints.get("requires_completion_path"):
                assertion_lines.append(
                    f"{owner}: provide an event-loop-safe completion path from the "
                    "background operation back to the owner."
                )
            if execution_constraints.get("requires_error_path"):
                assertion_lines.append(
                    f"{owner}: provide an event-loop-safe error path from the "
                    "background operation back to the owner."
                )
            required_calls = [
                item
                for item in declaration_contract.get("required_calls") or []
                if isinstance(item, Mapping)
                and str(item.get("name") or "")
                and str(item.get("usage_role") or "invoke") == "invoke"
            ]
            assertion_lines.extend(
                f"{owner}: call verified capability `{item.get('name')}` "
                f"with signature `{item.get('signature')}` for requirement IDs "
                + ", ".join(str(value) for value in item.get("requirement_ids") or [])
                + "."
                for item in required_calls
            )
            assertion_lines.extend(
                f"{owner}: read verified property {item.get('name')} without "
                "calling it for requirement IDs "
                + ", ".join(
                    str(value)
                    for value in item.get("requirement_ids") or []
                )
                + "."
                for item in (
                    declaration_contract.get("required_accesses") or []
                )
                if isinstance(item, Mapping)
                and str(item.get("name") or "")
            )
            verified_imports: list[str] = []
            for dependency_item in [
                *required_calls,
                *[
                    item
                    for item in (
                        declaration_contract.get("required_accesses") or []
                    )
                    if isinstance(item, Mapping)
                ],
            ]:
                qualified_name = str(dependency_item.get("name") or "")
                explicit_import = str(
                    dependency_item.get("import_statement") or ""
                ).strip()
                if explicit_import:
                    verified_imports.append(explicit_import)
                    continue
                signature = str(dependency_item.get("signature") or "")
                if not re.search(
                    r"\(\s*(?:self|cls)\b",
                    signature,
                    flags=re.IGNORECASE,
                ):
                    module_path, separator, binding_name = (
                        qualified_name.rpartition(".")
                    )
                    if (
                        separator
                        and module_path
                        and re.fullmatch(
                            r"[A-Za-z_][A-Za-z0-9_]*",
                            binding_name,
                        )
                    ):
                        verified_imports.append(
                            f"from {module_path} import {binding_name}"
                        )
                        continue
                owner_path = qualified_name.rsplit(".", 1)[0]
                module_path, separator, binding_name = owner_path.rpartition(".")
                if (
                    separator
                    and module_path
                    and binding_name
                    and binding_name[:1].isupper()
                ):
                    verified_imports.append(
                        f"from {module_path} import {binding_name}"
                    )
            assertion_lines.extend(
                "Import the verified dependency exactly with "
                f"`{import_statement}` and invoke it through its imported binding; "
                "never emit an unimported fully-qualified root."
                for import_statement in dict.fromkeys(verified_imports)
            )
            instance_owners = list(dict.fromkeys(
                str(item.get("name") or "").rsplit(".", 1)[0]
                for item in required_calls
                if re.search(
                    r"\(\s*\$?self\b",
                    str(item.get("signature") or ""),
                    flags=re.IGNORECASE,
                )
            ))
            assertion_lines.extend(
                f"{owner}: construct an instance of {dependency_owner} before "
                "calling its verified instance methods; never invoke a `self` "
                "method on the class object."
                for dependency_owner in instance_owners
            )
            for helper in declaration_contract.get("helper_declarations") or []:
                if not isinstance(helper, Mapping):
                    continue
                assertion_lines.append(
                    f"{owner}: declare helper {helper.get('owner')} in this same "
                    "target file; do not import it from another module. Declare it as "
                    f"{helper.get('kind')} inheriting {helper.get('base')}; "
                    "implement exact callables "
                    + "; ".join(
                        str(value)
                        for value in helper.get("callable_signatures") or []
                    )
                    + f". Responsibility: {helper.get('responsibility')}."
                )
                helper_signals = [
                    signal
                    for signal in helper.get("signals") or []
                    if isinstance(signal, Mapping)
                ]
                if helper_signals:
                    assertion_lines.append(
                        f"{owner}: helper {helper.get('owner')} must declare, emit, "
                        "and expose these Qt signals for connection before dispatch: "
                        + ", ".join(
                            str(signal.get("name") or "")
                            for signal in helper_signals
                            if str(signal.get("name") or "")
                        )
                        + "."
                    )
                operation_protocol = (
                    helper.get("operation_protocol")
                    if isinstance(
                        helper.get("operation_protocol"),
                        Mapping,
                    )
                    else {}
                )
                if operation_protocol:
                    assertion_lines.append(
                        f"{owner}: helper {helper.get('owner')} must apply this "
                        "operation protocol exactly: "
                        + json.dumps(
                            operation_protocol,
                            ensure_ascii=True,
                            sort_keys=True,
                        )
                        + "."
                    )
            signal_contracts = [
                signal
                for signal in declaration_contract.get("signals") or []
                if isinstance(signal, Mapping)
            ]
            if signal_contracts:
                assertion_lines.append(
                    f"{owner}: declare these exact Qt signals at class scope and "
                    "connect them before background dispatch: "
                    + ", ".join(
                        str(signal.get("name") or "")
                        for signal in signal_contracts
                        if str(signal.get("name") or "")
                    )
                    + "."
                )
            required_call_order = [
                str(value)
                for value in declaration_contract.get("required_call_order") or []
                if str(value)
            ]
            if required_call_order:
                assertion_lines.append(
                    f"{owner}: one orchestration callable must execute this verified "
                    "capability chain in order: "
                    + " -> ".join(required_call_order)
                    + "."
                )
            for decorator in declaration_contract.get("decorators") or []:
                assertion_lines.append(
                    f"{owner}: declare and import @{decorator}."
                )
            fields = declaration_contract.get("fields") or []
            if fields:
                assertion_lines.append(
                    f"{owner}: exact typed fields: "
                    + ", ".join(
                        f"{field.get('name')}: {field.get('type')}"
                        for field in fields
                        if isinstance(field, Mapping)
                    )
                    + "."
                )
            signatures = declaration_contract.get("callable_signatures") or []
            if signatures:
                assertion_lines.append(
                    f"{owner}: exact callable signatures: "
                    + "; ".join(str(value) for value in signatures)
                    + "."
                )
            for method_task in contract.get("method_tasks") or []:
                if not isinstance(method_task, Mapping):
                    continue
                method_name = str(method_task.get("name") or "")
                if not method_name:
                    continue
                assertion_lines.append(
                    f"{owner}.{method_name}: implement exact signature "
                    f"`{method_task.get('signature')}` and satisfy every owned "
                    "mechanic: "
                    + " | ".join(
                        str(step)
                        for step in method_task.get(
                            "implementation_mechanics",
                        ) or []
                        if str(step).strip()
                    )
                    + "."
                )
            for mechanic in contract.get("implementation_mechanics") or []:
                if not isinstance(mechanic, Mapping):
                    continue
                assertion_lines.extend(
                    f"{owner}: {step}"
                    for step in mechanic.get("steps") or []
                    if not str(step).startswith(
                        "Implement the requirement inside its approved owner"
                    )
                )
        baseline_assertion_count = 7
        unique_execution_markers = (
            "import and consume validated dependency owner",
            "explicit request forbids importing",
            "governing dependency constraint",
            "dispatch blocking work outside the UI thread",
            "provide an event-loop-safe completion path",
            "provide an event-loop-safe error path",
            "call verified capability",
            "read verified property",
            "Import the verified dependency exactly",
            "construct an instance of",
            "must apply this operation protocol exactly",
            "must declare, emit, and expose these Qt signals",
            "execute this verified capability chain in order",
        )
        compact_assertion_lines = list(assertion_lines[:baseline_assertion_count])
        compact_assertion_lines.extend(
            assertion
            for assertion in assertion_lines[baseline_assertion_count:]
            if any(marker in assertion for marker in unique_execution_markers)
        )
        assertion_lines = list(dict.fromkeys(compact_assertion_lines))
        contract_hashes = {
            declaration_id: hashlib.sha256(
                json.dumps(
                    approved_chunks.get(declaration_id, {}),
                    ensure_ascii=True,
                    sort_keys=True,
                    default=str,
                ).encode("utf-8")
            ).hexdigest()
            for declaration_id in file_chunk_ids
        }
        capsule_prompt = (
            json.dumps(
                payload,
                ensure_ascii=True,
                separators=(",", ":"),
            )
            + "\n\nNON-NEGOTIABLE MACHINE ASSERTIONS:\n- "
            + "\n- ".join(assertion_lines)
            + "\nReturn code only after satisfying every assertion above."
        )
        estimated_input_tokens = max(1, len(capsule_prompt) // 3)
        owner_num_ctx = max(
            8192,
            ((estimated_input_tokens + 3071) // 1024) * 1024,
        )
        capsule_error = (
            "Owner capsule has no declaration identity."
            if not str(owner_declaration.get("owner") or "").strip()
            else ""
        )
        stages.append((
            path,
            existing_source,
            ProjectEditPromptStage(
                key=f"artifact_owner_generation_{capsule_index}",
                label=(
                    "Generating "
                    + str(owner_declaration.get("owner") or "<module>")
                    + f" in {Path(path).name}"
                ),
                system_prompt=(
                    "You are a bounded senior Python implementation worker. Produce "
                    "one complete owner capsule from the exact approved contract. "
                    "Emit the named owner plus every explicitly approved helper "
                    "declaration in declaration_contract.helper_declarations, and no "
                    "other declarations. "
                    "Every owned requirement is mandatory executable behavior, not "
                    "background context. Never invent dependencies, APIs, declarations, "
                    "or requirements. Do not restate, revise, or re-plan the approved "
                    "contract. Silently derive and execute the supplied reasoning_checklist "
                    "before writing code, then audit the completed code against every owned "
                    "requirement ID before returning it. Use precise public types, one canonical implementation "
                    "per behavior, deterministic ordering, exact semantic filtering, "
                    "real progress totals, and complete background-worker lifecycle "
                    "ownership. When a path field accepts "
                    "both str and pathlib.Path, validate its type, convert it to "
                    "Path once for suffix and stem checks, and retain str(original) "
                    "where the contract requests the original path string. For "
                    "virtual engine asset paths such as /Game, validate string "
                    "segments and join with '/', not host filesystem Path or "
                    "exists(). Detect duplicate requested names in memory, "
                    "independent of destination files. Return the exact requested "
                    "container type, including tuple versus list. Never "
                    "call string-only methods on Path or Path-only properties on str. "
                    "Return only this owner and its required imports; "
                    "deterministic assembly will construct the final file."
                ),
                user_prompt=capsule_prompt,
                model_tier="local_code",
                num_ctx=owner_num_ctx,
                num_predict=-1,
                timeout=120,
                no_progress_seconds=90,
                prefer_coder=True,
                coder_preference="standard",
                response_format="",
                metadata={
                    "mode": "approved_owner",
                    "chunk_id": declaration_id,
                    "chunk_ids": file_chunk_ids,
                    "owner": str(
                        owner_declaration.get("owner") or "<module>"
                    ),
                    "kind": str(owner_declaration.get("kind") or "symbol"),
                    "owners": [
                        declaration["owner"]
                        for declaration in declarations_for_file
                    ],
                    "all_file_owners": all_file_owners,
                    "path": path,
                    "requirement_ids": requirement_ids,
                    "depends_on": file_dependencies,
                    "expected_public_symbols": expected_public_symbols,
                    "approved_contract_hashes": contract_hashes,
                    "approved_contracts": contracts,
                    "declaration_contract": dict(declaration_contract),
                    "required_methods": list(dict.fromkeys(
                        str(task.get("name") or "").strip()
                        for task in payload.get("method_tasks") or []
                        if isinstance(task, Mapping)
                        and str(task.get("name") or "").strip()
                    )),
                    "machine_assertions": assertion_lines,
                    "existing_source_read_error": existing_source_read_error,
                    "capsule_error": capsule_error,
                    "capsule_input_characters": len(capsule_prompt),
                    "capsule_estimated_input_tokens": estimated_input_tokens,
                    "capsule_num_ctx": owner_num_ctx,
                    "context_packing": (
                        "mandatory_owner_sections_only_no_runtime_truncation"
                    ),
                },
            ),
        ))
    return stages


def parse_project_edit_generated_chunk(
    response: str,
    *,
    owner: str,
    kind: str,
    allowed_declarations: Iterable[str] = (),
    required_methods: Iterable[str] = (),
) -> tuple[str, list[str]]:
    """Validate one exact raw-Python implementation chunk."""

    source = str(response or "").strip()
    source = re.sub(r"^```(?:python|py)?\s*", "", source, flags=re.IGNORECASE)
    source = re.sub(r"\s*```$", "", source)
    try:
        tree = ast.parse(source, filename=f"<chunk:{owner}>")
    except SyntaxError as exc:
        return "", [f"[owner:{owner}] Chunk syntax error: {exc}"]

    def placeholder_callables(root: ast.AST) -> list[str]:
        names: list[str] = []
        for node in ast.walk(root):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            executable_body = list(node.body)
            if (
                executable_body
                and isinstance(executable_body[0], ast.Expr)
                and isinstance(executable_body[0].value, ast.Constant)
                and isinstance(executable_body[0].value.value, str)
            ):
                executable_body = executable_body[1:]
            if len(executable_body) != 1:
                continue
            statement = executable_body[0]
            if isinstance(statement, ast.Pass):
                names.append(node.name)
            elif (
                isinstance(statement, ast.Expr)
                and isinstance(statement.value, ast.Constant)
                and statement.value.value is Ellipsis
            ):
                names.append(node.name)
            elif (
                isinstance(statement, ast.Raise)
                and isinstance(statement.exc, ast.Call)
                and isinstance(statement.exc.func, ast.Name)
                and statement.exc.func.id == "NotImplementedError"
            ):
                names.append(node.name)
        return names

    if owner != "<module>":
        expected_name = owner.split("(", 1)[0].rsplit(".", 1)[-1]
        allowed_names = {
            str(value).strip()
            for value in allowed_declarations
            if str(value).strip()
            and str(value).strip().rsplit(".", 1)[-1].startswith("_")
        }
        top_level = [
            node
            for node in tree.body
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == expected_name
        ]
        if len(top_level) != 1:
            return "", [
                f"[owner:{owner}] Expected exactly one top-level declaration "
                f"named {expected_name!r}; found {len(top_level)}."
            ]
        missing_allowed = [
            name
            for name in sorted(allowed_names)
            if not any(
                isinstance(
                    node,
                    (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                )
                and node.name == name
                for node in tree.body
            )
        ]
        if missing_allowed:
            return source.rstrip() + "\n", [
                f"[owner:{owner}] Missing approved helper declarations: "
                + ", ".join(missing_allowed)
            ]
        # Small local models sometimes return a complete file despite an exact
        # owner contract. If the requested declaration is independently valid,
        # extract it deterministically rather than spending another inference.
        selected_nodes = [
            node
            for node in tree.body
            if (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            )
            or isinstance(node, (ast.Import, ast.ImportFrom))
            or (
                isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in ({expected_name} | allowed_names)
            )
        ]
        if len(selected_nodes) != len(tree.body):
            lines = source.splitlines()
            source = "\n\n".join(
                "\n".join(lines[node.lineno - 1:node.end_lineno]).strip()
                for node in selected_nodes
            ).rstrip() + "\n"
            tree = ast.parse(source, filename=f"<chunk:{owner}:scoped>")
            top_level = [
                node
                for node in tree.body
                if isinstance(
                    node,
                    (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                )
                and node.name == expected_name
            ]
        required_method_names = {
            str(value).split("(", 1)[0].rsplit(".", 1)[-1].strip()
            for value in required_methods
            if str(value).strip()
        }
        scoped_issues: list[str] = []
        scoped_placeholder_names = placeholder_callables(tree)
        if scoped_placeholder_names:
            scoped_issues.append(
                f"[owner:{owner}] Placeholder callable bodies: "
                + ", ".join(scoped_placeholder_names)
            )
        if (
            top_level
            and isinstance(top_level[0], ast.ClassDef)
            and required_method_names
        ):
            declared_methods = {
                node.name
                for node in top_level[0].body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            missing_methods = sorted(required_method_names - declared_methods)
            if missing_methods:
                scoped_issues.append(
                    f"[owner:{owner}] Missing approved methods: "
                    + ", ".join(missing_methods)
                )
        if scoped_issues:
            return source.rstrip() + "\n", scoped_issues
    else:
        allowed_names = {
            str(value).split("(", 1)[0].rsplit(".", 1)[-1].strip()
            for value in allowed_declarations
            if str(value).strip()
        }
        retained_nodes: list[ast.stmt] = []
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                retained_nodes.append(node)
            elif (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                retained_nodes.append(node)
            elif (
                isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in allowed_names
            ):
                retained_nodes.append(node)
            elif (
                isinstance(node, ast.If)
                and isinstance(node.test, ast.Compare)
                and isinstance(node.test.left, ast.Name)
                and node.test.left.id == "__name__"
            ):
                retained_nodes.append(node)
        if len(retained_nodes) != len(tree.body):
            lines = source.splitlines()
            source = "\n\n".join(
                "\n".join(lines[node.lineno - 1:node.end_lineno]).strip()
                for node in retained_nodes
            ).rstrip() + "\n"
            tree = ast.parse(source, filename="<chunk:<module>:scoped>")
        scoped_placeholder_names = placeholder_callables(tree)
        if scoped_placeholder_names:
            return source.rstrip() + "\n", [
                f"[owner:{owner}] Placeholder callable bodies: "
                + ", ".join(scoped_placeholder_names)
            ]
    return source.rstrip() + "\n", []


def assemble_project_edit_generated_chunks(
    chunks: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Assemble validated owner chunks into importable files deterministically."""

    by_path: dict[str, list[tuple[str, str]]] = {}
    for path, owner, source in chunks:
        by_path.setdefault(path, []).append((owner, source))

    assembled: list[tuple[str, str, str]] = []
    errors: list[str] = []
    for path, path_chunks in by_path.items():
        imports: list[str] = []
        declarations: list[str] = []
        module_prefix: list[str] = []
        module_suffix: list[str] = []
        for owner, source in path_chunks:
            tree = ast.parse(source, filename=f"<assembly:{path}:{owner}>")
            lines = source.splitlines()
            for node in tree.body:
                segment = "\n".join(lines[node.lineno - 1:node.end_lineno]).strip()
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    if segment not in imports:
                        imports.append(segment)
                elif isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    declarations.append(segment)
                elif (
                    isinstance(node, ast.If)
                    and isinstance(node.test, ast.Compare)
                    and isinstance(node.test.left, ast.Name)
                    and node.test.left.id == "__name__"
                ):
                    module_suffix.append(segment)
                elif (
                    isinstance(node, ast.Expr)
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                ):
                    if owner == "<module>" and not module_prefix:
                        module_prefix.append(segment)
                elif owner == "<module>":
                    module_prefix.append(segment)
                else:
                    errors.append(
                        f"[owner:{owner}] Unsupported non-declaration statement in chunk "
                        f"for {path}: {type(node).__name__}."
                    )
        source_parts = [
            "\n\n".join(imports),
            "\n\n".join(module_prefix),
            "\n\n".join(declarations),
            "\n\n".join(module_suffix),
        ]
        output = "\n\n".join(part for part in source_parts if part).rstrip() + "\n"
        try:
            ast.parse(output, filename=path)
        except SyntaxError as exc:
            errors.append(f"Chunk assembly syntax failure for {path}: {exc}")
            continue
        assembled.append((path, "", output))
    return assembled, errors
