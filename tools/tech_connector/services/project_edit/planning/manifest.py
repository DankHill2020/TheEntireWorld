"""Build, parse, and reconcile file manifests with existing public symbols."""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.project_edit.models import ProjectEditPlan, ProjectEditPromptStage
from tech_connector.services.project_edit.planning.integrations import (
    _project_edit_protocol_term_present,
    _required_project_edit_protocol_terms,
)
from tech_connector.services.project_edit.planning.requirements import (
    _infer_unnamed_requested_function_name,
    _select_artifact_requirement_owner,
    extract_project_edit_artifact_requirements,
)
from tech_connector.services.project_edit.planning.stages import _project_edit_requires_patch
from tech_connector.services.project_edit.schemas import (
    PROJECT_EDIT_ARTIFACT_MANIFEST_SCHEMA,
    PROJECT_EDIT_FILE_MAP_SCHEMA,
)


def build_project_edit_file_map_stage(
    plan: ProjectEditPlan,
    *,
    requirement_ledger: list[dict[str, str]],
    integration_contract_response: str,
) -> ProjectEditPromptStage:
    """Build the second compact file/dependency ownership decision."""

    requirement_lines = "\n".join(
        f"- {item['id']}: {item['text']}"
        for item in requirement_ledger
        if str(item.get("scope") or "artifact") == "artifact"
    )
    return ProjectEditPromptStage(
        key="artifact_file_map",
        label="Mapping incremental file ownership",
        system_prompt=(
            "You are a package decomposition architect. Return only the compact JSON file map "
            "required by the schema. Do not emit algorithms, contracts, source code, or prose."
        ),
        user_prompt=f"""Original objective:
{plan.prompt}

Accepted shared contract:
{integration_contract_response}

Authoritative artifact requirements:
{requirement_lines}

Map 2-5 focused Python files, including at least one production file and at least one behavioral test file. Reserve
the final map entry for a test. Use terse purposes and project-relative safe paths. Production files precede consumers; tests are last,
live under tech_connector/examples/tests/test_*.py, and depend on every production file they exercise. Assign every
requirement ID to production and behavioral-test ownership. Name only the public symbols each file owns. Shared
types/constants have exactly one production owner. Dependencies may name only another path in this map.
""",
        model_tier="local_code",
        num_ctx=6144,
        num_predict=-1,
        timeout=20,
        no_progress_seconds=5,
        prefer_coder=True,
        coder_preference="standard",
        response_format=PROJECT_EDIT_FILE_MAP_SCHEMA,
    )


def compose_project_edit_incremental_manifest_response(
    integration_contract_response: str,
    file_map_response: str,
    requirement_ledger: list[dict[str, str]],
) -> tuple[str, list[str]]:
    """Combine compact architecture decisions and derive local file work packets."""

    try:
        contracts_payload = json.loads(str(integration_contract_response or ""))
        file_map_payload = json.loads(str(file_map_response or ""))
    except (TypeError, ValueError) as exc:
        return "", [f"Incremental architecture JSON did not parse: {exc}"]
    contracts = contracts_payload.get("integration_contracts")
    files = file_map_payload.get("files")
    if not isinstance(contracts, dict) or not isinstance(files, list):
        return "", ["Incremental architecture omitted its contract object or file map."]
    repairs: list[str] = []
    production_paths = [
        str(item.get("path") or "")
        for item in files
        if isinstance(item, dict)
        and not bool(item.get("is_test"))
        and str(item.get("path") or "")
    ]
    has_test = any(
        isinstance(item, dict) and bool(item.get("is_test"))
        for item in files
    )
    if production_paths and not has_test:
        artifact_ids = [
            str(item.get("id") or "")
            for item in requirement_ledger
            if str(item.get("scope") or "artifact") == "artifact"
            and str(item.get("id") or "")
        ]
        files = [
            *files,
            {
                "path": "tech_connector/examples/tests/test_generated_artifact.py",
                "purpose": "Behavioral proof for every generated artifact requirement.",
                "requirement_ids": artifact_ids,
                "public_symbols": [],
                "depends_on": production_paths,
                "is_test": True,
            },
        ]
        repairs.append(
            "Added the required behavioral-test owner after the bounded model "
            "response ended with production files only."
        )
    requirement_text = {
        str(item.get("id") or ""): str(item.get("text") or "")
        for item in requirement_ledger
    }
    enriched_files = []
    for raw in files:
        item = dict(raw) if isinstance(raw, dict) else {}
        requirement_ids = [
            str(value) for value in item.get("requirement_ids") or []
        ]
        owned_requirements = [
            requirement_text[value]
            for value in requirement_ids
            if value in requirement_text
        ]
        is_test = bool(item.get("is_test"))
        item["contracts"] = [
            "Obey every accepted package integration contract and declared dependency interface.",
            "Own only the public symbols declared in this file map.",
        ]
        item["algorithm_steps"] = [
            (
                "Prove " if is_test else "Implement "
            ) + requirement
            for requirement in owned_requirements[:4]
        ] or ["Implement the file's declared public ownership."]
        item["validation_steps"] = [
            (
                "Run focused disposable behavioral tests for owned requirement IDs."
                if is_test
                else "Import the completed file and read back its declared public interface."
            )
        ]
        enriched_files.append(item)
    return json.dumps({
        "integration_contracts": contracts,
        "files": enriched_files,
        "deterministic_repairs": repairs,
    }), []


def _project_edit_requests_new_artifact_plan(prompt: str) -> bool:
    """Preserve a new generated deliverable even when live mutation is forbidden."""
    lower = " ".join(str(prompt or "").lower().split())
    implementation_verb = bool(
        re.search(
            r"\b(create|write|generate|implement|make|build|design)\b",
            lower,
        )
    )
    new_artifact_scope = bool(
        re.search(
            r"\b(multi[- ]file|new (?:tool|app|application|service|package|module|"
            r"library|system|artifact)|from scratch|complete (?:python |code |"
            r"software )?(?:artifact|implementation|package|tool|application|system)|"
            r"generated (?:code|artifact|implementation))\b",
            lower,
        )
    )
    return implementation_verb and new_artifact_scope


def build_project_edit_artifact_manifest_stage(
    plan: ProjectEditPlan,
    *,
    approved_plan: str = "",
) -> ProjectEditPromptStage | None:
    """Build a bounded manifest stage for a new disposable multi-file artifact."""

    from tech_connector.services.prompt.artifact_contract_service import restricts_live_mutation

    if not (
        _project_edit_requires_patch(plan.prompt)
        or _project_edit_requests_new_artifact_plan(plan.prompt)
    ) or not restricts_live_mutation(plan.prompt):
        return None
    requirement_ledger = extract_project_edit_artifact_requirements(plan.prompt)
    artifact_requirements = [
        item for item in requirement_ledger
        if str(item.get("scope") or "artifact") == "artifact"
    ]
    requirement_lines = "\n".join(
        f"- {item['id']}: {item['text']}" for item in artifact_requirements
    )
    workflow_lines = "\n".join(
        f"- {item['id']}: {item['text']}"
        for item in requirement_ledger
        if str(item.get("scope") or "artifact") == "workflow"
    )
    return ProjectEditPromptStage(
        key="artifact_manifest",
        label="Designing generated file contract",
        system_prompt=(
            "You are a senior software architect defining a bounded Python artifact. "
            "Return only the requested JSON manifest. Do not emit source code or prose."
        ),
        user_prompt=f"""Original objective:
{plan.prompt}

Approved implementation plan:
{approved_plan or "(none supplied)"}

Project root:
{(plan.discovery.get("project_roots") or [""])[0]}

Define 2-5 focused Python modules and unittest files that collectively satisfy every requested behavior. Group
closely related behavior in one owner module and keep each requirement phrase concise. Put production files before
their consumers and tests last. Use project-relative paths only. Keep files
inside existing top-level source and examples test conventions. Do not use dot-prefixed folders, SQLite files,
third-party dependencies, placeholders, or live user data. Every requirement from the objective must be owned by
at least one file. Dependencies may name only another path in this manifest. Every test file must set is_test=true,
must be under tech_connector/examples/tests/, and its filename must start with test_. Production files must set
is_test=false and must not use a test_ filename.

For each production file, public_symbols must list exact public API names or signatures, contracts must state inputs,
outputs, errors, state transitions, and invariants, algorithm_steps must describe the actual implementation algorithm,
and validation_steps must identify concrete readback or test proof. Test files must name the public behavior they call,
the fixture strategy, and success/failure/recovery assertions. Every behavior requirement must be owned by at least one
production file and at least one test file. Test files may not duplicate the same requirement set and purpose.

Populate every field of the top-level integration_contracts object with the exact package-wide source of truth that
all files must obey. canonical_owners names the one file/API that owns each shared record/type/constant. signatures
contains exact callable signatures including defaults. shared_invariants contains state, bounds, and round-trip
rules. data_layout contains exact byte/file/message field order, sizes, endianness, markers, flags, and units when
relevant. errors contains shared exception and rejection behavior. These are contract statements, not a contracts.py
file proposal, and must be concrete enough that independent file workers produce compatible code without guessing.

Authoritative requirement ledger:
{requirement_lines}

Assign every requirement ID to at least one owning file in requirement_ids. Use only IDs from this ledger. The
application validates complete ID coverage and gives each worker the original requirement text, so do not merge,
drop, invent, or repeat requirement text in the JSON.

The following workflow requirements are owned and validated by the project-edit controller. Do not create files,
tests, APIs, or requirement ownership for them:
{workflow_lines or "- none"}
""",
        model_tier="local_semantic",
        num_ctx=8192,
        num_predict=3600,
        timeout=150,
        no_progress_seconds=20,
        prefer_coder=False,
        coder_preference="small",
        response_format=PROJECT_EDIT_ARTIFACT_MANIFEST_SCHEMA,
    )


def _is_test_path(path: Path) -> bool:
    stem = path.stem.lower()
    return (
        stem.startswith("test_")
        or stem.endswith(("_test", "_tests"))
        or any(part.lower() in {"test", "tests"} for part in path.parts)
    )


def _artifact_manifest_item_is_test(item: dict[str, Any]) -> bool:
    """Infer test ownership from the complete manifest row, not one model boolean."""

    path = Path(str(item.get("path") or "").replace("\\", "/"))
    evidence = " ".join([
        path.stem,
        str(item.get("purpose") or ""),
    ]).lower()
    return bool(item.get("is_test")) or _is_test_path(path) or bool(
        re.search(r"\b(?:tests?|unittest|testcase|coverage|behavioral proof)\b", evidence)
    )


def _signature_matching_terms(value: str) -> set[str]:
    expanded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", value)
    return {
        token
        for token in re.findall(r"[a-z0-9]+", expanded.lower())
        if token not in {
            "a", "an", "and", "class", "handler", "manager",
            "module", "object", "returns", "the",
        }
    }


def parse_project_edit_artifact_manifest(
    response: str,
    *,
    project_root: str,
    requirement_ledger: list[dict[str, str]] | None = None,
    strict_architecture: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate and dependency-order a generated artifact manifest."""

    try:
        payload = json.loads(str(response or ""))
    except (TypeError, ValueError) as exc:
        return [], [f"Artifact manifest JSON did not parse: {exc}"]
    raw_files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(raw_files, list) or len(raw_files) < 2:
        return [], ["Artifact manifest must contain focused production and test files."]
    raw_contracts = (
        payload.get("integration_contracts") if isinstance(payload, dict) else []
    ) or []
    if isinstance(raw_contracts, dict):
        integration_contracts = [
            f"{field}: {str(value).strip()}"
            for field in (
                "canonical_owners",
                "signatures",
                "shared_invariants",
                "data_layout",
                "errors",
            )
            for value in raw_contracts.get(field) or []
            if str(value).strip()
        ]
    else:
        integration_contracts = [
            str(value).strip()
            for value in raw_contracts
            if str(value).strip()
        ]
    if not integration_contracts:
        integration_contracts = list(dict.fromkeys(
            str(value).strip()
            for raw in raw_files
            if isinstance(raw, dict)
            for value in raw.get("integration_contracts") or []
            if str(value).strip()
        ))

    root = Path(project_root).resolve()
    authoritative_requirements = {
        str(item.get("id") or ""): str(item.get("text") or "")
        for item in requirement_ledger or []
        if str(item.get("id") or "") and str(item.get("text") or "")
        and str(item.get("scope") or "artifact") == "artifact"
    }
    normalized_paths: dict[str, str] = {}
    for raw in raw_files:
        item = dict(raw) if isinstance(raw, dict) else {}
        original_path = str(item.get("path") or "").replace("\\", "/").strip("/")
        path = Path(original_path)
        if path.is_absolute():
            try:
                normalized_paths[original_path] = str(path.resolve().relative_to(root)).replace("\\", "/")
                path = Path(normalized_paths[original_path])
            except ValueError:
                pass
        if (
            len(path.parts) >= 2
            and path.parts[0].lower() == "src"
            and (root / path.parts[1]).is_dir()
        ):
            normalized_paths[original_path] = str(Path(*path.parts[1:])).replace("\\", "/")
            path = Path(normalized_paths[original_path])
        declared_test = _artifact_manifest_item_is_test(item)
        if (
            declared_test
            and original_path
            and not path.is_absolute()
            and path.suffix.lower() == ".py"
            and not any(part.startswith(".") for part in path.parts)
            and tuple(part.lower() for part in path.parts[:3])
            != ("examples", "tech_connector", "tests")
        ):
            filename = path.name
            if not filename.startswith("test_"):
                filename = f"test_{filename}"
            normalized_paths[original_path] = f"tech_connector/examples/tests/{filename}"
        elif (
            not declared_test
            and original_path
            and path.parent == Path(".")
            and path.suffix.lower() == ".py"
        ):
            normalized_paths[original_path] = f"tech_connector/services/generated/{path.name}"

    files: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for raw in raw_files:
        item = dict(raw) if isinstance(raw, dict) else {}
        declared_test = _artifact_manifest_item_is_test(item)
        original_path = str(item.get("path") or "").replace("\\", "/").strip("/")
        path_text = normalized_paths.get(original_path, original_path)
        path = Path(path_text)
        if (
            not declared_test
            and path.parent == Path(".")
            and path.suffix.lower() == ".py"
        ):
            path_text = f"tech_connector/services/generated/{path.name}"
            path = Path(path_text)
        parts = path.parts
        if (
            not path_text
            or path.is_absolute()
            or path.suffix.lower() != ".py"
            or any(part.startswith(".") for part in parts)
            or any(part.lower().endswith((".sqlite", ".sqlite3", ".db")) for part in parts)
        ):
            errors.append(f"Artifact manifest has an unsafe or non-Python path: {path_text or '(empty)'}")
            continue
        resolved = (root / path).resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            errors.append(f"Artifact manifest path escapes the project root: {path_text}")
            continue
        requirements = [
            str(value).strip() for value in item.get("requirements") or [] if str(value).strip()
        ]
        requirement_ids = [
            str(value).strip() for value in item.get("requirement_ids") or [] if str(value).strip()
        ]
        if authoritative_requirements:
            requirement_ids = [
                f"R{value}" if value.isdigit() and f"R{value}" in authoritative_requirements else value
                for value in requirement_ids
            ]
            unknown_ids = [value for value in requirement_ids if value not in authoritative_requirements]
            if unknown_ids:
                errors.append(
                    f"Artifact manifest uses unknown requirement IDs ({path_text}): {', '.join(unknown_ids)}"
                )
            requirements = [
                authoritative_requirements[value]
                for value in requirement_ids
                if value in authoritative_requirements
            ]
        purpose = str(item.get("purpose") or "").strip()
        if not purpose or not requirements:
            errors.append(f"Artifact manifest file lacks purpose or owned requirements: {path_text}")
        contracts = [
            str(value).strip() for value in item.get("contracts") or [] if str(value).strip()
        ]
        algorithm_steps = [
            str(value).strip() for value in item.get("algorithm_steps") or [] if str(value).strip()
        ]
        validation_steps = [
            str(value).strip() for value in item.get("validation_steps") or [] if str(value).strip()
        ]
        public_symbols: list[str] = []
        for value in item.get("public_symbols") or []:
            raw_symbol = str(value).strip()
            if not raw_symbol:
                continue
            public_symbols.extend(
                part.strip(" '\"")
                for part in re.split(r"['\"]\s*,\s*['\"]", raw_symbol)
                if part.strip(" '\"")
            )
        inferred_test = _is_test_path(path)
        if declared_test != inferred_test:
            errors.append(
                "Artifact manifest test classification does not match its path: "
                f"{path_text}. Test files must use tech_connector/examples/tests/test_*.py with is_test=true; "
                "production files must use is_test=false."
            )
        manifest_entry = {
            "path": path_text,
            "absolute_path": str(resolved),
            "purpose": purpose,
            "requirements": requirements,
            "requirement_ids": requirement_ids,
            "public_symbols": public_symbols,
            "contracts": contracts,
            "algorithm_steps": algorithm_steps,
            "validation_steps": validation_steps,
            "integration_contracts": integration_contracts,
            "ownership_attributions": [],
            "dependency_repairs": [],
            "depends_on": [
                normalized_paths.get(
                    str(value).replace("\\", "/").strip("/"),
                    str(value).replace("\\", "/").strip("/"),
                )
                for value in item.get("depends_on") or []
                if str(value).strip()
                and str(value).split(".", 1)[0] not in set(getattr(sys, "stdlib_module_names", ()))
            ],
            "is_test": inferred_test,
        }
        existing = files.get(path_text)
        if existing is None:
            files[path_text] = manifest_entry
        elif existing["is_test"] != manifest_entry["is_test"]:
            errors.append(
                f"Artifact manifest assigns conflicting roles to one path: {path_text}"
            )
        else:
            for key in (
                "requirements",
                "requirement_ids",
                "public_symbols",
                "contracts",
                "algorithm_steps",
                "validation_steps",
                "depends_on",
            ):
                existing[key] = list(dict.fromkeys([*existing[key], *manifest_entry[key]]))
            if manifest_entry["purpose"] not in existing["purpose"]:
                existing["purpose"] += "; " + manifest_entry["purpose"]

    if strict_architecture and len(files) > 5:
        while len(files) > 5:
            role_groups = [
                [item for item in files.values() if not item["is_test"]],
                [item for item in files.values() if item["is_test"]],
            ]
            merge_group = next(
                (group for group in role_groups if len(group) > 1),
                [],
            )
            if not merge_group:
                break
            source = min(
                merge_group,
                key=lambda item: (
                    len(item["requirement_ids"]),
                    len(item["public_symbols"]),
                    item["path"],
                ),
            )
            targets = {
                item["path"]: item
                for item in merge_group
                if item is not source
            }
            target = _select_artifact_requirement_owner(
                targets,
                " ".join([
                    source["purpose"],
                    *source["requirements"],
                    *source["public_symbols"],
                ]),
            )
            source_path = source["path"]
            target_path = target["path"]
            target["purpose"] += "; " + source["purpose"]
            for key in (
                "requirements",
                "requirement_ids",
                "public_symbols",
                "contracts",
                "algorithm_steps",
                "validation_steps",
            ):
                target[key] = list(dict.fromkeys([*target[key], *source[key]]))
            target["ownership_attributions"] = [
                *target["ownership_attributions"],
                *source["ownership_attributions"],
            ]
            target["depends_on"] = list(dict.fromkeys([
                target_path if dependency == source_path else dependency
                for dependency in [*target["depends_on"], *source["depends_on"]]
                if dependency not in {source_path, target_path}
            ]))
            target["dependency_repairs"].append(
                f"Combined bounded owner {source_path} into {target_path}."
            )
            del files[source_path]
            for item in files.values():
                item["depends_on"] = list(dict.fromkeys(
                    target_path if dependency == source_path else dependency
                    for dependency in item["depends_on"]
                    if (target_path if dependency == source_path else dependency)
                    != item["path"]
                ))

    if strict_architecture:
        symbol_owners: dict[str, list[str]] = {}
        for item in files.values():
            if item["is_test"]:
                continue
            for public_symbol in item["public_symbols"]:
                symbol_name = public_symbol.split("(", 1)[0].rsplit(".", 1)[-1]
                symbol_owners.setdefault(symbol_name, []).append(item["path"])
        duplicate_owners = {
            symbol: owners
            for symbol, owners in symbol_owners.items()
            if len(set(owners)) > 1
            and symbol[:1].isupper()
        }
        if duplicate_owners:
            return [], [
                "Artifact manifest assigns one production API to multiple owners: "
                + "; ".join(
                    f"{symbol} -> {', '.join(sorted(set(owners)))}"
                    for symbol, owners in sorted(duplicate_owners.items())
                )
            ]

    if strict_architecture:
        signature_contracts = [
            value.split(":", 1)[-1].strip()
            for value in integration_contracts
            if value.startswith("signatures:")
        ]
        state_contracts = [
            value
            for value in integration_contracts
            if value.startswith(("shared_invariants:", "data_layout:", "errors:"))
        ]

        for item in files.values():
            if item["is_test"]:
                continue
            for public_symbol in item["public_symbols"]:
                symbol_name = public_symbol.split("(", 1)[0].rsplit(".", 1)[-1]
                if symbol_name.endswith(("Error", "Exception")):
                    continue
                symbol_terms = _signature_matching_terms(symbol_name)
                ranked_signatures = sorted(
                    (
                        (len(symbol_terms & _signature_matching_terms(signature)), signature)
                        for signature in signature_contracts
                    ),
                    reverse=True,
                )
                best_score = ranked_signatures[0][0] if ranked_signatures else 0
                matched = [
                    signature
                    for score, signature in ranked_signatures
                    if score > 0 and score == best_score
                ][:2]
                for signature in matched:
                    item["contracts"].append(
                        f"{symbol_name} implements exact package signature {signature}."
                    )
                    item["algorithm_steps"].append(
                        f"Implement {signature} using the accepted package state, "
                        "invariants, synchronization, and error contracts."
                    )
            if state_contracts:
                item["contracts"].append(
                    "Relevant accepted state and failure contracts: "
                    + " | ".join(state_contracts)
                )
            item["contracts"] = list(dict.fromkeys(item["contracts"]))
            item["algorithm_steps"] = list(dict.fromkeys(item["algorithm_steps"]))

    if strict_architecture:
        if not integration_contracts:
            errors.append(
                "Artifact manifest lacks package-wide integration_contracts."
            )
        else:
            path_like_contracts = [
                value
                for value in integration_contracts
                if not value.startswith("canonical_owners:")
                and (
                    value.lower().endswith(".py")
                    or re.match(r"^[A-Za-z]:[\\/]", value)
                    or (
                        ("/" in value or "\\" in value)
                        and len(value.split()) <= 3
                    )
                )
            ]
            if path_like_contracts:
                errors.append(
                    "Artifact integration_contracts contain file paths instead of executable "
                    "cross-file contracts: " + ", ".join(path_like_contracts)
                )
            contract_blob = " ".join(integration_contracts)
            if not re.search(r"\b[A-Za-z_][A-Za-z0-9_.]*\s*\([^)]*\)", contract_blob):
                errors.append(
                    "Artifact integration_contracts lack an exact callable signature with defaults."
                )
            requirement_blob = " ".join(authoritative_requirements.values()).lower()
            contract_lower = contract_blob.lower()
            required_protocol_terms = _required_project_edit_protocol_terms(
                requirement_blob
            )
            missing_protocol_terms = [
                term
                for term in required_protocol_terms
                if not _project_edit_protocol_term_present(term, contract_lower)
            ]
            if missing_protocol_terms:
                errors.append(
                    "Artifact integration_contracts omit prompt-critical protocol terms: "
                    + ", ".join(missing_protocol_terms)
                )
            if (
                any(term in requirement_blob for term in ("binary", "byte", "frame"))
                and not any(
                    term in contract_lower
                    for term in ("layout", "field order", "offset", "struct", "byte order")
                )
            ):
                errors.append(
                    "Artifact integration_contracts do not define the shared binary/data layout."
                )
        for path_text, item in files.items():
            missing_contract_parts = []
            if not item["contracts"]:
                missing_contract_parts.append("contracts")
            if not item["algorithm_steps"]:
                missing_contract_parts.append("algorithm_steps")
            if not item["validation_steps"]:
                missing_contract_parts.append("validation_steps")
            if not item["is_test"] and not item["public_symbols"]:
                missing_contract_parts.append("public_symbols")
            if missing_contract_parts:
                errors.append(
                    f"Artifact manifest lacks executable architecture details ({path_text}): "
                    + ", ".join(missing_contract_parts)
                )
    if errors:
        return [], errors
    if not any(not item["is_test"] for item in files.values()) or not any(
        item["is_test"] for item in files.values()
    ):
        return [], ["Artifact manifest must include at least one production file and one test file."]
    production_symbols = {
        str(symbol).split("(", 1)[0].rsplit(".", 1)[-1].strip()
        for item in files.values()
        if not item["is_test"]
        for symbol in item["public_symbols"]
        if str(symbol).strip()
    }
    duplicated_test_symbols = sorted({
        str(symbol).split("(", 1)[0].rsplit(".", 1)[-1].strip()
        for item in files.values()
        if item["is_test"]
        for symbol in item["public_symbols"]
        if str(symbol).strip()
    } & production_symbols)
    if duplicated_test_symbols:
        return [], [
            "Artifact test files must import production APIs instead of redeclaring them: "
            + ", ".join(duplicated_test_symbols)
        ]

    if authoritative_requirements:
        assigned = {
            requirement_id
            for item in files.values()
            for requirement_id in item["requirement_ids"]
        }
        missing_ids = [value for value in authoritative_requirements if value not in assigned]
        for requirement_id in missing_ids:
            requirement_text = authoritative_requirements[requirement_id]
            for owner_kind in (False, True) if strict_architecture else (None,):
                candidates = {
                    path: item
                    for path, item in files.items()
                    if owner_kind is None or bool(item["is_test"]) == owner_kind
                }
                if not candidates:
                    continue
                owner = _select_artifact_requirement_owner(candidates, requirement_text)
                owner["requirement_ids"].append(requirement_id)
                owner["requirements"].append(requirement_text)
                owner["ownership_attributions"].append({
                    "requirement_id": requirement_id,
                    "reason": "deterministic semantic ownership fallback",
                })

        if strict_architecture:
            for requirement_id in authoritative_requirements:
                requirement_text = authoritative_requirements[requirement_id]
                owners = [
                    item for item in files.values()
                    if requirement_id in item["requirement_ids"]
                ]
                if not any(not item["is_test"] for item in owners):
                    production = {
                        path: item for path, item in files.items() if not item["is_test"]
                    }
                    if production:
                        owner = _select_artifact_requirement_owner(production, requirement_text)
                        owner["requirement_ids"].append(requirement_id)
                        owner["requirements"].append(requirement_text)
                        owner["ownership_attributions"].append({
                            "requirement_id": requirement_id,
                            "reason": "missing production owner inferred deterministically",
                        })
                if not any(item["is_test"] for item in owners):
                    tests = {
                        path: item for path, item in files.items() if item["is_test"]
                    }
                    if tests:
                        owner = _select_artifact_requirement_owner(tests, requirement_text)
                        owner["requirement_ids"].append(requirement_id)
                        owner["requirements"].append(requirement_text)
                        owner["ownership_attributions"].append({
                            "requirement_id": requirement_id,
                            "reason": "missing behavioral proof owner inferred deterministically",
                        })

    if strict_architecture:
        seen_test_contracts: dict[tuple[tuple[str, ...], str], str] = {}
        for item in files.values():
            if not item["is_test"]:
                continue
            signature = (
                tuple(sorted(item["requirement_ids"])),
                " ".join(item["purpose"].lower().split()),
            )
            prior = seen_test_contracts.get(signature)
            if prior:
                errors.append(
                    "Artifact manifest duplicates test responsibility: "
                    f"{prior} and {item['path']} own the same requirement set."
                )
            else:
                seen_test_contracts[signature] = item["path"]

    for item in files.values():
        reconciled_dependencies = []
        for dependency in item["depends_on"]:
            if dependency in files:
                reconciled_dependencies.append(dependency)
                continue
            dependency_path = Path(dependency)
            matches = [
                path
                for path in files
                if Path(path).name == dependency_path.name
                or Path(path).stem == dependency_path.stem
            ]
            if len(matches) == 1:
                reconciled_dependencies.append(matches[0])
            else:
                reconciled_dependencies.append(dependency)
        item["depends_on"] = list(dict.fromkeys(reconciled_dependencies))
        if not item["is_test"]:
            item["depends_on"] = [
                dependency
                for dependency in item["depends_on"]
                if not (
                    (dependency in files and files[dependency]["is_test"])
                    or _is_test_path(Path(dependency))
                )
            ]
        unknown = [dependency for dependency in item["depends_on"] if dependency not in files]
        if unknown:
            if strict_architecture:
                item["depends_on"] = [
                    dependency
                    for dependency in item["depends_on"]
                    if dependency not in unknown
                ]
                item["dependency_repairs"].append(
                    "Collapsed absent manifest dependency into this file's owned "
                    "implementation: " + ", ".join(unknown)
                )
            else:
                errors.append(
                    f"Artifact manifest dependency is not another manifest path ({item['path']}): {', '.join(unknown)}"
                )
        item["depends_on"] = [
            dependency for dependency in item["depends_on"] if dependency != item["path"]
        ]
    production_paths = [item["path"] for item in files.values() if not item["is_test"]]
    for item in files.values():
        if item["is_test"]:
            item["depends_on"] = list(dict.fromkeys([*item["depends_on"], *production_paths]))
    if errors:
        return [], errors

    ordered: list[dict[str, Any]] = []
    pending = dict(files)
    while pending:
        ready = [
            item for item in pending.values()
            if all(dependency not in pending for dependency in item["depends_on"])
        ]
        if not ready:
            return [], ["Artifact manifest contains a dependency cycle."]
        ready.sort(key=lambda item: (item["is_test"], item["path"].lower()))
        for item in ready:
            ordered.append(item)
            pending.pop(item["path"])
    return ordered, []


def _unqualified_symbol_name(value: Any) -> str:
    if isinstance(value, Mapping):
        return str(
            value.get("qualified_name")
            or value.get("name")
            or value.get("owner")
            or ""
        ).split("(", 1)[0].rsplit(".", 1)[-1].strip()
    return str(value).split("(", 1)[0].rsplit(".", 1)[-1].strip()


_METHOD_STOP_WORDS = frozenset({
    "a", "an", "and", "app", "change", "do", "during",
    "fix", "for", "in", "issue", "likely", "modify", "of",
    "on", "or", "patch", "the", "this", "to", "troubleshoot",
    "why", "with",
})


def _method_matching_terms(value: str) -> set[str]:
    terms = set(re.findall(r"[a-z0-9]+", value.casefold().replace("_", " ")))
    normalized = {
        term[:-2] if term.endswith("es") and len(term) > 4
        else term[:-1] if term.endswith("s") and len(term) > 4
        else term
        for term in terms
    }
    return normalized - _METHOD_STOP_WORDS


def _reconcile_existing_explicit_symbols(
    item: dict[str, Any],
    requirement_text: str,
) -> list[Any]:
    """Prefer explicitly named existing declarations over filename placeholders.

    :param item: Artifact-manifest file record.
    :param requirement_text: Combined authoritative request requirements.
    :return: Reconciled public-symbol declarations for semantic planning.
    """

    public_symbols = list(item.get("public_symbols") or [])
    path = Path(str(item.get("absolute_path") or item.get("path") or ""))
    if not path.is_file() or path.suffix.casefold() != ".py":
        return public_symbols
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return public_symbols
    existing_nodes = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    }
    existing = {
        name: (
            "class"
            if isinstance(node, ast.ClassDef)
            else "async_function"
            if isinstance(node, ast.AsyncFunctionDef)
            else "function"
        )
        for name, node in existing_nodes.items()
    }
    existing_method_owners: dict[str, list[str]] = {}
    for class_name, node in existing_nodes.items():
        if not isinstance(node, ast.ClassDef):
            continue
        for method in node.body:
            if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                existing_method_owners.setdefault(method.name, []).append(class_name)

    from tech_connector.services.explicit_edit_scope_service import protected_declarations
    protected = protected_declarations(requirement_text, existing)
    public_symbols = [s for s in public_symbols if _unqualified_symbol_name(s) not in protected]
    mentioned_existing = {
        name: kind
        for name, kind in existing.items() if name not in protected
        if re.search(rf"(?<![.\w]){re.escape(name)}\b", requirement_text)
    }
    inferred_requested_name = _infer_unnamed_requested_function_name(
        requirement_text
    )
    if inferred_requested_name in existing:
        mentioned_existing[inferred_requested_name] = existing[
            inferred_requested_name
        ]
    reconciled: list[Any] = []
    for value in public_symbols:
        name = _unqualified_symbol_name(value)
        inferred = bool(
            isinstance(value, Mapping) and value.get("inferred_from_request")
        )
        explicitly_created = bool(
            name
            and re.search(
                r"\b(?:add|create|define|implement|introduce|write)\b"
                rf"[^.!?\n]{{0,100}}(?<![.\w]){re.escape(name)}\b",
                requirement_text,
                flags=re.IGNORECASE,
            )
        )
        filename_placeholder = bool(
            name
            and name.casefold() == path.stem.casefold()
            and name not in existing
        )
        method_owners = existing_method_owners.get(name) or []
        existing_owned_method = bool(
            name not in existing
            and len(method_owners) == 1
            and re.search(
                rf"(?<![.\w]){re.escape(method_owners[0])}\b",
                requirement_text,
            )
            and not re.search(
                rf"\b(?:module[- ]level|top[- ]level|standalone)\s+"
                rf"(?:function\s+)?{re.escape(name)}\b"
                rf"|\bfunction\s+{re.escape(name)}\b",
                requirement_text,
                flags=re.IGNORECASE,
            )
        )
        if existing_owned_method:
            # The class declaration already carries exact method signatures.
            # Keeping a bare duplicate would invent a module-level function.
            continue
        if (
            (inferred or filename_placeholder)
            and name not in existing
            and not explicitly_created
        ):
            continue
        if name in existing:
            existing_symbol = (
                dict(value)
                if isinstance(value, Mapping)
                else {
                    "name": name,
                    "qualified_name": name,
                }
            )
            existing_symbol["kind"] = existing[name]
            existing_symbol["existing_declaration"] = True
            node = existing_nodes[name]
            if isinstance(node, ast.ClassDef):
                public_methods = [
                    method
                    for method in node.body
                    if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and (
                        not method.name.startswith("_")
                        or method.name in {"__init__", "__len__"}
                    )
                ]
                request_terms = _method_matching_terms(requirement_text)
                explicitly_named_methods = [
                    method
                    for method in public_methods
                    if re.search(
                        rf"(?<![.\w]){re.escape(method.name)}\s*\(",
                        requirement_text,
                    )
                ]
                if explicitly_named_methods:
                    selected_methods = explicitly_named_methods
                else:
                    ranked_methods: list[tuple[int, int, ast.AST]] = []
                    concurrency_issue = bool(
                        re.search(
                            r"\b(?:background|freeze|freezes|main[- ]thread|threads?|workers?)\b",
                            requirement_text,
                            flags=re.IGNORECASE,
                        )
                    )
                    for method_index, method in enumerate(public_methods):
                        method_source = ast.unparse(method)
                        name_overlap = request_terms & _method_matching_terms(method.name)
                        source_overlap = request_terms & _method_matching_terms(method_source)
                        score = (len(name_overlap) * 10) + len(source_overlap)
                        if concurrency_issue and re.search(
                            r"\b(?:background|QThread|ThreadPoolExecutor|threading\.Thread|workers?)\b",
                            method_source,
                            flags=re.IGNORECASE,
                        ):
                            score += 25
                        if score:
                            ranked_methods.append((score, -method_index, method))
                    ranked_methods.sort(key=lambda row: (row[0], row[1]), reverse=True)
                    selected_methods = [row[2] for row in ranked_methods[:3]]
                    if not selected_methods:
                        selected_methods = public_methods
                existing_symbol["inferred_callable_signatures"] = [
                    (
                        f"{'async def' if isinstance(method, ast.AsyncFunctionDef) else 'def'} "
                        f"{method.name}({ast.unparse(method.args)})"
                        + (
                            f" -> {ast.unparse(method.returns)}"
                            if method.returns is not None
                            else ""
                        )
                    )
                    for method in selected_methods
                ]
            if isinstance(node, ast.ClassDef):
                from tech_connector.services.class_plan_evidence_service import overlay_constructor_interface
                existing_symbol['inferred_callable_signatures'] = overlay_constructor_interface(
                    existing_symbol.get('inferred_callable_signatures') or [], name, requirement_text)
            reconciled.append(existing_symbol)
            continue
        reconciled.append(value)
    known_names = {_unqualified_symbol_name(value) for value in reconciled}
    for name, kind in mentioned_existing.items():
        if name in known_names:
            continue
        symbol: dict[str, Any] = {
            "name": name,
            "qualified_name": name,
            "kind": kind,
            "existing_declaration": True,
        }
        node = existing_nodes[name]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
            signature = f"{prefix} {name}({ast.unparse(node.args)})"
            if node.returns is not None:
                signature += f" -> {ast.unparse(node.returns)}"
            symbol["inferred_callable_signatures"] = [signature]
        reconciled.append(symbol)
    return reconciled


def _normalize_manifest_contract(response: str, prompt: str) -> str:
    """Normalize package paths and keep each public symbol with one owner."""

    try:
        payload = json.loads(response)
    except (TypeError, ValueError):
        return response
    contracts = payload.get("integration_contracts")
    if isinstance(contracts, dict):
        contract_blob = json.dumps(contracts).lower()
        invariants = list(contracts.get("shared_invariants") or [])
        for term in (
            "async",
            "atomic",
            "cancellation",
            "checkpoint",
            "crc",
            "dependency",
            "endianness",
            "journal",
            "observer",
            "pause",
            "resume",
            "rollback",
            "sync",
            "transaction",
        ):
            if (
                re.search(rf"\b{re.escape(term)}\b", prompt.lower())
                and not re.search(rf"\b{re.escape(term)}\b", contract_blob)
            ):
                invariants.append(
                    f"{term.capitalize()} behavior must preserve the corresponding "
                    "observable requirement from the original objective."
                )
        contracts["shared_invariants"] = list(dict.fromkeys(invariants))
    files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(files, list):
        return response

    module_match = re.search(
        r"\b(?:under|in)\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\b",
        prompt,
    )
    module_root = (
        Path(*module_match.group(1).split("."))
        if module_match
        else None
    )
    owners: set[str] = set()
    original_paths: dict[int, str] = {}
    requested_filename_order = list(dict.fromkeys(
        Path(match.group(0)).name
        for match in re.finditer(r"\b[A-Za-z_][A-Za-z0-9_]*\.py\b", prompt)
    ))
    requested_filenames = set(requested_filename_order)
    for item in files:
        if not isinstance(item, dict):
            continue
        raw_path = str(item.get("path") or "").replace("\\", "/")
        original_paths[id(item)] = raw_path
        raw_path_obj = Path(raw_path)
        is_test = bool(item.get("is_test")) or raw_path_obj.name.startswith("test_")
        dotted_filename = raw_path_obj.name
        if (
            module_root is not None
            and not is_test
            and raw_path_obj.name in requested_filenames
        ):
            item["path"] = str(module_root / raw_path_obj.name).replace("\\", "/")
        elif dotted_filename.endswith(".py") and dotted_filename.count(".") > 1:
            dotted_path = Path(
                *dotted_filename[:-3].split(".")
            ).with_suffix(".py")
            generic_generated_parent = (
                "generated" in {part.lower() for part in raw_path_obj.parent.parts}
            )
            normalized_path = (
                dotted_path
                if generic_generated_parent or raw_path_obj.parent == Path(".")
                else raw_path_obj.parent / dotted_path
            )
            item["path"] = str(normalized_path).replace("\\", "/")
        elif (
            module_root is not None
            and not is_test
            and raw_path_obj.suffix.lower() == ".py"
            and (
                raw_path_obj.parent == Path(".")
                or "generated" in {
                    part.lower() for part in raw_path_obj.parent.parts
                }
            )
        ):
            item["path"] = str(module_root / raw_path_obj.name).replace("\\", "/")
        symbols: list[str] = []
        for raw_symbol in item.get("public_symbols") or []:
            symbol = re.sub(
                r"^(?:(?:async\s+)?def|async|class)\s+",
                "",
                str(raw_symbol).strip(),
                flags=re.IGNORECASE,
            )
            leaf = symbol.split("(", 1)[0].rsplit(".", 1)[-1]
            if not leaf:
                continue
            if is_test:
                if leaf.startswith(("Test", "test_")):
                    symbols.append(symbol)
                continue
            if leaf in owners:
                continue
            owners.add(leaf)
            symbols.append(symbol)
        item["public_symbols"] = symbols

    prompt_file_index = {
        filename.lower(): index
        for index, filename in enumerate(requested_filename_order)
    }
    files.sort(
        key=lambda item: (
            1
            if isinstance(item, dict)
            and (
                bool(item.get("is_test"))
                or Path(str(item.get("path") or "")).name.startswith("test_")
            )
            else 0,
            prompt_file_index.get(
                Path(str(item.get("path") or "")).name.lower(),
                len(prompt_file_index),
            )
            if isinstance(item, dict)
            else len(prompt_file_index),
        )
    )
    normalized_paths = [
        str(item.get("path") or "").replace("\\", "/")
        for item in files
        if isinstance(item, dict)
    ]
    path_by_alias: dict[str, str] = {}
    for item in files:
        if not isinstance(item, dict):
            continue
        normalized = str(item.get("path") or "").replace("\\", "/")
        original = original_paths.get(id(item), normalized)
        for alias in (normalized, original, Path(normalized).name, Path(original).name):
            if alias:
                path_by_alias[alias.lower()] = normalized
    index_by_path = {
        path.lower(): index for index, path in enumerate(normalized_paths)
    }
    for index, item in enumerate(item for item in files if isinstance(item, dict)):
        current_path = str(item.get("path") or "").replace("\\", "/")
        dependencies: list[str] = []
        for raw_dependency in item.get("depends_on") or []:
            dependency_text = str(raw_dependency).replace("\\", "/")
            dependency = path_by_alias.get(
                dependency_text.lower(),
                path_by_alias.get(Path(dependency_text).name.lower(), dependency_text),
            )
            dependency_index = index_by_path.get(dependency.lower())
            if (
                dependency
                and dependency != current_path
                and dependency_index is not None
                and dependency_index < index
                and dependency not in dependencies
            ):
                dependencies.append(dependency)
        item["depends_on"] = dependencies
    return json.dumps(payload, ensure_ascii=True)
