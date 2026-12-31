"""Assign requirements to implementation chunks and validate the resulting plan."""
from __future__ import annotations

import builtins
import json
import re
from typing import Any, Mapping

from tech_connector.services.project_edit.models import ProjectEditPlan, ProjectEditPromptStage
from tech_connector.services.project_edit_requirement_semantics import is_project_edit_quality_requirement


def _chunk_manifest_declarations(
    manifest: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return stable declaration candidates for semantic ownership planning."""

    declarations: list[dict[str, Any]] = []
    for file_index, item in enumerate(manifest, start=1):
        path = str(item.get("absolute_path") or item.get("path") or "").strip()
        seen_owners: dict[str, dict[str, Any]] = {}
        declarations.append({
            "declaration_id": f"D{file_index}_MODULE",
            "path": path,
            "owner": "<module>",
            "kind": "module",
            "requirement_ids": list(item.get("requirement_ids") or []),
            "is_test": bool(item.get("is_test")),
        })
        for raw_symbol in item.get("public_symbols") or []:
            if isinstance(raw_symbol, dict):
                owner = str(
                    raw_symbol.get("qualified_name")
                    or raw_symbol.get("name")
                    or raw_symbol.get("owner")
                    or ""
                ).strip()
                kind = str(raw_symbol.get("kind") or "symbol").strip()
            else:
                owner = str(raw_symbol).split("(", 1)[0].strip()
                kind = "class" if owner.rsplit(".", 1)[-1][:1].isupper() else "function"
            if not owner:
                continue
            owner_name = owner.rsplit(".", 1)[-1]
            if hasattr(builtins, owner_name):
                continue
            existing = bool(
                isinstance(raw_symbol, Mapping)
                and raw_symbol.get("existing_declaration")
            )
            inferred = bool(
                isinstance(raw_symbol, Mapping)
                and raw_symbol.get("inferred_from_request")
            )
            # The manifest can carry the same owner from source discovery and
            # request inference. Planning it twice creates false ambiguity and
            # sends one model call per requirement to resolve identical owners.
            if owner in seen_owners:
                row = seen_owners[owner]
                if existing and not row["existing_declaration"]:
                    row["kind"] = kind
                row["existing_declaration"] |= existing
                row["inferred_from_request"] &= inferred
                continue
            row = {
                "declaration_id": f"D{file_index}_{len(seen_owners) + 1}",
                "path": path,
                "owner": owner,
                "kind": kind,
                "existing_declaration": existing,
                "inferred_from_request": inferred,
                "requirement_ids": list(item.get("requirement_ids") or []),
                "is_test": bool(item.get("is_test")),
            }
            seen_owners[owner] = row
            declarations.append(row)
    return declarations


def build_user_visible_implementation_plan(
    manifest: list[dict[str, Any]],
    requirement_ledger: list[dict[str, Any]],
    assignments: list[dict[str, Any]],
    plan: ProjectEditPlan | None = None,
    grounding_packet: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the approval artifact shown before any implementation call."""

    from tech_connector.services.explicit_edit_scope_service import retire_requested_private_declarations
    retire_requested_private_declarations(str(getattr(plan,'prompt','') or ''),manifest)
    declarations = _chunk_manifest_declarations(manifest)
    declaration_by_id = {
        item["declaration_id"]: item for item in declarations
    }
    requirement_text = {
        str(item.get("id") or item.get("requirement_id") or ""): str(
            item.get("text")
            or item.get("requirement")
            or item.get("description")
            or ""
        )
        for item in requirement_ledger
    }
    chunks_by_id: dict[str, dict[str, Any]] = {}
    for assignment in assignments:
        requirement_id = str(assignment.get("requirement_id") or "")
        for declaration_id in assignment.get("declaration_ids") or []:
            declaration = declaration_by_id[str(declaration_id)]
            chunk = chunks_by_id.setdefault(
                str(declaration_id),
                {
                    "chunk_id": str(declaration_id),
                    "path": declaration["path"],
                    "owner": declaration["owner"],
                    "kind": declaration["kind"],
                    "existing_declaration": bool(
                        declaration.get("existing_declaration")
                    ),
                    "is_test": bool(declaration.get("is_test")),
                    "requirements": [],
                    "depends_on": [],
                    "resolution": [],
                },
            )
            semantic_role = str(
                assignment.get("semantic_role") or "behavior"
            )
            if is_project_edit_quality_requirement(
                requirement_text.get(requirement_id, "")
            ):
                semantic_role = "quality"
            chunk["requirements"].append({
                "id": requirement_id,
                "text": requirement_text.get(requirement_id, ""),
                "semantic_role": semantic_role,
            })
            for dependency in assignment.get("depends_on") or []:
                if dependency != declaration_id and dependency not in chunk["depends_on"]:
                    chunk["depends_on"].append(str(dependency))
            reason = str(assignment.get("reason") or "semantic reasoning")
            if reason not in chunk["resolution"]:
                chunk["resolution"].append(reason)

    for chunk_id, chunk in chunks_by_id.items():
        same_file_chunks = [
            (other_id, other)
            for other_id, other in chunks_by_id.items()
            if other_id != chunk_id and other["path"] == chunk["path"]
        ]
        if chunk["owner"] == "<module>":
            for dependency_id, dependency in same_file_chunks:
                if dependency["owner"] != "<module>" and dependency_id not in chunk["depends_on"]:
                    chunk["depends_on"].append(dependency_id)
        if any(
            requirement.get("semantic_role") == "verification"
            for requirement in chunk["requirements"]
        ):
            for dependency_id, dependency in same_file_chunks:
                if dependency["kind"] == "class" and dependency_id not in chunk["depends_on"]:
                    chunk["depends_on"].append(dependency_id)

    unique_symbol_chunks: dict[str, str] = {}
    duplicate_symbol_names: set[str] = set()
    for chunk_id, chunk in chunks_by_id.items():
        if chunk["owner"] == "<module>":
            continue
        symbol = str(chunk["owner"]).split("(", 1)[0].rsplit(".", 1)[-1]
        if symbol in unique_symbol_chunks:
            duplicate_symbol_names.add(symbol)
        else:
            unique_symbol_chunks[symbol] = chunk_id
    for symbol in duplicate_symbol_names:
        unique_symbol_chunks.pop(symbol, None)
    for chunk_id, chunk in chunks_by_id.items():
        owned_text = "\n".join(
            str(item.get("text") or "") for item in chunk["requirements"]
        )
        owned_requirement_ids = {
            str(item.get("id") or "") for item in chunk["requirements"]
        }
        for symbol, dependency_id in unique_symbol_chunks.items():
            if dependency_id == chunk_id:
                continue
            dependency_requirement_ids = {
                str(item.get("id") or "")
                for item in chunks_by_id[dependency_id]["requirements"]
            }
            shared_requirement_ids = (
                owned_requirement_ids & dependency_requirement_ids
            )
            if shared_requirement_ids:
                current_symbol = str(chunk["owner"]).split("(", 1)[0].rsplit(".", 1)[-1]
                dependency_precedes = False
                shared_mentions_both = False
                for requirement in chunk["requirements"]:
                    if str(requirement.get("id") or "") not in shared_requirement_ids:
                        continue
                    requirement_text = str(requirement.get("text") or "")
                    current_match = re.search(
                        rf"\b{re.escape(current_symbol)}\b",
                        requirement_text,
                    )
                    dependency_match = re.search(
                        rf"\b{re.escape(symbol)}\b",
                        requirement_text,
                    )
                    if (
                        current_match
                        and dependency_match
                    ):
                        shared_mentions_both = True
                        if dependency_match.start() < current_match.start():
                            dependency_precedes = True
                            break
                if dependency_precedes and dependency_id not in chunk["depends_on"]:
                    chunk["depends_on"].append(dependency_id)
                if shared_mentions_both:
                    continue
            positive_symbol_reference = any(
                re.search(
                    rf"\b{re.escape(symbol)}\b",
                    str(requirement.get("text") or ""),
                )
                and not re.search(
                    r"\b(?:do\s+not|must\s+not|never)\s+"
                    r"(?:define|duplicate|implement|redeclare|reimplement)\b",
                    str(requirement.get("text") or ""),
                    flags=re.IGNORECASE,
                )
                for requirement in chunk["requirements"]
            )
            if positive_symbol_reference:
                if dependency_id not in chunk["depends_on"]:
                    chunk["depends_on"].append(dependency_id)

    absolute_path_by_manifest_path = {
        str(item.get("path") or ""): str(
            item.get("absolute_path") or item.get("path") or ""
        )
        for item in manifest
    }
    manifest_dependencies = {
        str(item.get("absolute_path") or item.get("path") or ""): {
            absolute_path_by_manifest_path.get(str(value), str(value))
            for value in item.get("depends_on") or []
        }
        for item in manifest
    }
    chunks_by_path: dict[str, list[str]] = {}
    for chunk_id, chunk in chunks_by_id.items():
        chunks_by_path.setdefault(str(chunk["path"]), []).append(chunk_id)
    for chunk_id, chunk in chunks_by_id.items():
        for dependency_path in manifest_dependencies.get(
            str(chunk["path"]), set()
        ):
            for dependency_id in chunks_by_path.get(dependency_path, []):
                dependency = chunks_by_id[dependency_id]
                if (
                    dependency_id != chunk_id
                    and dependency["owner"] != "<module>"
                    and dependency_id not in chunk["depends_on"]
                ):
                    chunk["depends_on"].append(dependency_id)

    for chunk in chunks_by_id.values():
        chunk["depends_on"] = [
            dependency_id
            for dependency_id in dict.fromkeys(chunk["depends_on"])
            if dependency_id in chunks_by_id
        ]

    packet = dict((plan.intelligence_packet if plan else {}) or {})
    raw_evidence: list[dict[str, Any]] = [
        item
        for item in packet.get("symbols") or []
        if isinstance(item, dict)
    ]
    usages = packet.get("usages") or {}
    if isinstance(usages, dict):
        for key in (
            "exact_symbols",
            "exact_calls",
            "exact_chunks",
            "related_symbols",
        ):
            raw_evidence.extend(
                item
                for item in usages.get(key) or []
                if isinstance(item, dict)
            )
    grounding_packet = dict(grounding_packet or {})
    raw_evidence.extend(
        dict(item)
        for item in grounding_packet.get("evidence") or []
        if isinstance(item, Mapping)
    )
    for chunk in chunks_by_id.values():
        evidence_query = " ".join([
            str(chunk["owner"]),
            *[
                str(item.get("text") or "")
                for item in chunk["requirements"]
            ],
        ]).casefold()
        query_identifiers = [
            token.casefold()
            for token in re.findall(
                r"[A-Za-z_][A-Za-z0-9_]{3,}",
                evidence_query,
            )
            if token.casefold() not in {
                "behavior",
                "class",
                "create",
                "implementation",
                "method",
                "module",
                "requirement",
                "verified",
            }
        ]
        ranked: list[tuple[int, dict[str, Any]]] = []
        seen_evidence: set[tuple[str, str]] = set()
        for row in raw_evidence:
            name = str(
                row.get("qualified_name")
                or row.get("qualname")
                or row.get("name")
                or row.get("call")
                or ""
            ).strip()
            path = str(row.get("path") or row.get("file") or "").strip()
            if not name:
                continue
            tokens = [
                token.casefold()
                for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", name)
                if len(token) > 2
            ]
            name_score = sum(
                1 for token in tokens if token in evidence_query
            )
            source_text = str(
                row.get("source_excerpt")
                or row.get("source")
                or ""
            ).casefold()
            source_score = min(
                3,
                sum(
                    1
                    for token in query_identifiers
                    if token in source_text
                ),
            )
            score = name_score * 3 + source_score
            if score <= 0:
                continue
            key = (path.casefold(), name.casefold())
            if key in seen_evidence:
                continue
            seen_evidence.add(key)
            source_scope = str(
                row.get("source_scope")
                or row.get("provider")
                or "project"
            )
            signature = str(row.get("signature") or "").strip()
            if bool(row.get("authoritative_signature")) and signature:
                strength = "authoritative_api_signature"
            elif source_scope in {
                "unreal_engine",
                "maya",
                "blender",
                "motionbuilder",
                "installed_package",
            }:
                strength = (
                    "authoritative_api_signature"
                    if signature
                    else "api_index_entry"
                )
            elif name_score and signature and str(row.get("kind") or ""):
                strength = "internal_definition"
            else:
                strength = "indexed_usage_example"
            ranked.append((
                score,
                {
                    "name": name,
                    "kind": str(row.get("kind") or ""),
                    "signature": signature,
                    "path": path,
                    "source_scope": source_scope,
                    "strength": strength,
                },
            ))
        chunk["evidence"] = [
            evidence
            for _score, evidence in sorted(
                ranked,
                key=lambda item: (
                    -item[0],
                    item[1]["name"],
                    item[1]["path"],
                ),
            )[:6]
        ]

    pending = set(chunks_by_id)
    ordered_ids: list[str] = []
    while pending:
        ready = sorted(
            chunk_id
            for chunk_id in pending
            if not (set(chunks_by_id[chunk_id]["depends_on"]) & pending)
        )
        if not ready:
            ready = [sorted(pending)[0]]
        ordered_ids.extend(ready)
        pending.difference_update(ready)

    files: list[dict[str, Any]] = []
    for item in manifest:
        path = str(item.get("absolute_path") or item.get("path") or "")
        files.append({
            "path": path,
            "purpose": str(item.get("purpose") or ""),
            "depends_on": list(item.get("depends_on") or []),
            "validation_steps": list(item.get("validation_steps") or []),
            "chunks": [
                chunk_id
                for chunk_id in ordered_ids
                if chunks_by_id[chunk_id]["path"] == path
            ],
        })
    return {
        "plan_version": "semantic-owner-plan-v1",
        "grounding_snapshot_id": str(
            grounding_packet.get("snapshot_id") or ""
        ),
        "capability_intents": list(
            grounding_packet.get("capability_intents") or []
        ),
        "files": files,
        "chunks": [chunks_by_id[chunk_id] for chunk_id in ordered_ids],
        "requirement_coverage": [
            {
                "requirement_id": str(
                    item.get("id") or item.get("requirement_id") or ""
                ),
                "owners": [
                    declaration_id
                    for assignment in assignments
                    if str(assignment.get("requirement_id") or "")
                    == str(item.get("id") or item.get("requirement_id") or "")
                    for declaration_id in assignment.get("declaration_ids") or []
                ],
            }
            for item in requirement_ledger
        ],
        "approval_instructions": (
            "Approve this exact plan or correct its files, owners, requirements, "
            "dependencies, or validation expectations before generation."
        ),
        "quality_gate": (
            "After approval and assembly, run the established ordered quality passes "
            "and final whole-request review. No implementation is complete while any "
            "pass has a remaining failure."
        ),
    }


def build_project_edit_chunk_plan_stage(
    plan: ProjectEditPlan,
    manifest: list[dict[str, Any]],
    requirement_ledger: list[dict[str, Any]],
    grounding_packet: Mapping[str, Any] | None = None,
) -> ProjectEditPromptStage:
    """Build one bounded semantic mapping from requirements to real owners."""

    from tech_connector.services.explicit_edit_scope_service import retire_requested_private_declarations
    retire_requested_private_declarations(str(getattr(plan,'prompt','') or ''),manifest)
    declarations = _chunk_manifest_declarations(manifest)
    requirements = [
        {
            "requirement_id": str(item.get("id") or item.get("requirement_id") or ""),
            "text": str(
                item.get("text")
                or item.get("requirement")
                or item.get("description")
                or ""
            ),
        }
        for item in requirement_ledger
    ]
    requested_requirement_ids = {
        item["requirement_id"] for item in requirements if item["requirement_id"]
    }
    scoped_declarations = [
        declaration
        for declaration in declarations
        if not list(declaration.get("requirement_ids") or [])
        or requested_requirement_ids.intersection(
            str(value) for value in declaration.get("requirement_ids") or []
        )
    ]
    if scoped_declarations:
        declarations = scoped_declarations
    grounding_packet = dict(grounding_packet or {})
    grounded_capabilities = [
        {
            "name": str(item.get("qualified_name") or ""),
            "signature": str(item.get("signature") or ""),
            "provider": str(item.get("provider") or ""),
            "authoritative": bool(item.get("authoritative_signature")),
            "supports": list(item.get("supports") or []),
        }
        for item in grounding_packet.get("evidence") or []
        if isinstance(item, Mapping)
        and str(item.get("qualified_name") or "")
    ][:48]
    chunk_plan_schema = {
        "type": "object",
        "properties": {
            "assignments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "requirement_id": {"type": "string"},
                        "semantic_role": {"type": "string"},
                        "declaration_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "depends_on": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                    "required": [
                        "requirement_id",
                        "semantic_role",
                        "declaration_ids",
                        "depends_on",
                    ],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["assignments"],
        "additionalProperties": False,
    }
    payload = {
        "objective": plan.prompt,
        "requirements": requirements,
        "candidate_declarations": declarations,
        "capability_intents": list(
            grounding_packet.get("capability_intents") or []
        ),
        "grounded_capabilities": grounded_capabilities,
        "instructions": {
            "task": (
                "Classify each requirement semantically, then assign it to every supplied "
                "declaration that must implement or assemble that behavior."
            ),
            "symbol_mentions": (
                "A mentioned symbol may be a target, dependency, base class, API reference, "
                "return type, example, or part of a broader request. Do not treat mention as ownership."
            ),
            "ownership": (
                "Use only supplied declaration_id values. Assign module behavior such as imports, "
                "constants, and entry points to that file's MODULE declaration."
            ),
            "coverage": "Every requirement_id must appear exactly once as an assignment row.",
            "dependencies": (
                "depends_on contains declaration_id values that must be generated first."
            ),
            "grounding": (
                "Use grounded capabilities to distinguish implementation dependencies "
                "from declaration ownership. An API mention is not an owner. Never "
                "invent an owner or callable absent from candidate declarations and "
                "grounded capabilities."
            ),
        },
        "output_schema": {
            "assignments": [
                {
                    "requirement_id": (
                        requirements[0]["requirement_id"]
                        if requirements
                        else ""
                    ),
                    "semantic_role": "behavior",
                    "declaration_ids": [
                        declarations[0]["declaration_id"]
                    ] if declarations else [],
                    "depends_on": [],
                }
            ]
        },
    }
    return ProjectEditPromptStage(
        key="artifact_chunk_plan",
        label="Assigning requirements to implementation chunks",
        system_prompt=(
            "You are a bounded semantic code planner. Return JSON only. Resolve ownership "
            "from meaning and supplied evidence; never invent a file, symbol, or API."
        ),
        user_prompt=json.dumps(payload, ensure_ascii=True, separators=(",", ":")),
        model_tier="local_reasoning",
        num_ctx=4096,
        num_predict=max(400, min(1200, (len(requirements) * 180) + 240)),
        timeout=60,
        no_progress_seconds=20,
        prefer_coder=False,
        coder_preference="fast",
        response_format=chunk_plan_schema,
        metadata={
            "requirements": requirements,
            "declarations": declarations,
            "grounding_snapshot_id": str(
                grounding_packet.get("snapshot_id") or ""
            ),
        },
    )


def parse_project_edit_chunk_plan(
    response: str,
    *,
    stage: ProjectEditPromptStage,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate complete requirement coverage and evidence-bounded ownership."""

    try:
        payload = json.loads(str(response or "").strip())
    except (TypeError, ValueError) as exc:
        return [], [f"Chunk plan is not valid JSON: {exc}"]
    assignments = payload.get("assignments") if isinstance(payload, dict) else None
    if not isinstance(assignments, list):
        return [], ["Chunk plan must contain an assignments list."]

    requirement_rows = list((stage.metadata or {}).get("requirements") or [])
    declaration_rows = list((stage.metadata or {}).get("declarations") or [])
    required_ids = {
        str(item.get("requirement_id") or "")
        for item in requirement_rows
        if str(item.get("requirement_id") or "")
    }
    declaration_ids = {
        str(item.get("declaration_id") or "")
        for item in declaration_rows
        if str(item.get("declaration_id") or "")
    }
    declaration_by_id = {
        str(item.get("declaration_id") or ""): item
        for item in declaration_rows
        if str(item.get("declaration_id") or "")
    }
    requirement_text_by_id = {
        str(item.get("requirement_id") or ""): str(item.get("text") or "")
        for item in requirement_rows
        if str(item.get("requirement_id") or "")
    }
    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    errors: list[str] = []
    for row in assignments:
        if not isinstance(row, dict):
            errors.append("Every chunk assignment must be an object.")
            continue
        requirement_id = str(row.get("requirement_id") or "").strip()
        if requirement_id not in required_ids:
            errors.append(f"Unknown requirement_id in chunk plan: {requirement_id!r}.")
            continue
        if requirement_id in seen:
            errors.append(f"Requirement {requirement_id} was assigned more than once.")
            continue
        raw_owners = row.get("declaration_ids") or []
        if isinstance(raw_owners, str):
            raw_owners = [raw_owners]
        owners = [str(item) for item in raw_owners if str(item)]
        unknown_owners = [item for item in owners if item not in declaration_ids]
        if unknown_owners:
            errors.append(
                f"Requirement {requirement_id} invented declaration IDs: "
                + ", ".join(unknown_owners)
            )
            continue
        explicit_scope = re.search(r"\b(?:in|inside|under|within)\s+([A-Za-z_][A-Za-z0-9_./\\-]*\.py)\b", requirement_text_by_id.get(requirement_id,''), re.I)
        if explicit_scope:
            target=explicit_scope.group(1).replace(chr(92),'/').casefold()
            scoped={key:value for key,value in declaration_by_id.items() if str(value.get('path') or '').replace(chr(92),'/').casefold()==target or str(value.get('path') or '').replace(chr(92),'/').casefold().endswith('/'+target)}
            scoped_paths={str(value.get('path') or '') for value in scoped.values()}
            if len(scoped_paths)==1:
                executable=[key for key,value in scoped.items() if value.get('kind')!='module']
                role=str(row.get('semantic_role') or 'behavior')
                if len(executable)==1 and role in {'behavior','integration','interaction'} and not re.search(r'\b(?:imports?|constants?|entry\s+point)\b', requirement_text_by_id.get(requirement_id,''),re.I):
                    owners=executable
                elif any(owner not in scoped for owner in owners):
                    errors.append(f"Requirement {requirement_id} explicitly belongs to {target}; its implementation owner must remain in that file. Other files may be dependencies.")
                    continue
        module_behavior_requested = bool(re.search(
            r"\b(?:__main__|entry\s*point|module[- ]level|registration|"
            r"register|constant|global|initiali[sz]ation|configure\s+the\s+module)\b",
            requirement_text_by_id.get(requirement_id, ""),
            flags=re.IGNORECASE,
        ))
        # A cross-file callable constraint can arrive with mixed module/function
        # owners. Resolve a selected module only when its executable owner is
        # unique; retain ambiguous modules for the ordinary validation error.
        if not module_behavior_requested and str(row.get('semantic_role') or 'behavior') in {'behavior', 'integration', 'interaction'}:
            resolved_owners = []
            for owner in owners:
                declaration = declaration_by_id[owner]
                matches = [key for key, value in declaration_by_id.items()
                           if value.get('kind') != 'module'
                           and value.get('path') == declaration.get('path')]
                resolved_owners.extend(matches if declaration.get('kind') == 'module' and len(matches) == 1 else [owner])
            owners = list(dict.fromkeys(resolved_owners))
        non_module_owner_paths = {
            str(declaration_by_id[owner].get("path") or "")
            for owner in owners
            if str(declaration_by_id[owner].get("kind") or "") != "module"
        }
        if non_module_owner_paths and not module_behavior_requested:
            owners = [
                owner
                for owner in owners
                if not (
                    str(declaration_by_id[owner].get("kind") or "") == "module"
                    and str(declaration_by_id[owner].get("path") or "")
                    in non_module_owner_paths
                )
            ]
        if (
            not module_behavior_requested
            and owners
            and all(
                str(declaration_by_id[owner].get("kind") or "") == "module"
                for owner in owners
            )
        ):
            module_paths = {
                str(declaration_by_id[owner].get("path") or "")
                for owner in owners
            }
            same_file_symbol_owners = [
                declaration_id
                for declaration_id, declaration in declaration_by_id.items()
                if (
                    str(declaration.get("kind") or "") != "module"
                    and str(declaration.get("path") or "") in module_paths
                )
            ]
            if len(same_file_symbol_owners) == 1:
                owners = same_file_symbol_owners
        if not owners:
            errors.append(f"Requirement {requirement_id} has no implementation owner.")
            continue
        raw_dependencies = row.get("depends_on") or []
        if isinstance(raw_dependencies, str):
            raw_dependencies = [raw_dependencies]
        dependencies = [str(item) for item in raw_dependencies if str(item)]
        unknown_dependencies = [
            item for item in dependencies if item not in declaration_ids
        ]
        if unknown_dependencies:
            errors.append(
                f"Requirement {requirement_id} invented dependency IDs: "
                + ", ".join(unknown_dependencies)
            )
            continue
        seen.add(requirement_id)
        normalized.append({
            "requirement_id": requirement_id,
            "semantic_role": str(row.get("semantic_role") or "behavior"),
            "declaration_ids": owners,
            "depends_on": dependencies,
            "reason": str(row.get("reason") or ""),
        })
    missing = sorted(required_ids - seen)
    if missing:
        errors.append("Chunk plan omitted requirement IDs: " + ", ".join(missing))
    return normalized, errors
