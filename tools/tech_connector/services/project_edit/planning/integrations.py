"""Plan and check the protocols shared by integrated files."""
from __future__ import annotations

import json
import re

from tech_connector.services.project_edit.models import ProjectEditPlan, ProjectEditPromptStage
from tech_connector.services.project_edit.schemas import PROJECT_EDIT_INTEGRATION_CONTRACT_SCHEMA


def complete_project_edit_integration_contract_response(
    response: str,
    requirement_ledger: list[dict[str, str]],
) -> tuple[str, list[str]]:
    """Complete universally implied coordination contracts before validation."""

    try:
        payload = json.loads(str(response or ""))
    except (TypeError, ValueError):
        return response, []
    contracts = payload.get("integration_contracts") if isinstance(payload, dict) else None
    if not isinstance(contracts, dict):
        return response, []
    required = " ".join(
        str(item.get("text") or "")
        for item in requirement_ledger
        if str(item.get("scope") or "artifact") == "artifact"
    ).lower()
    signatures = [
        str(value) for value in contracts.setdefault("signatures", [])
    ]
    invariants = [
        str(value) for value in contracts.setdefault("shared_invariants", [])
    ]
    data_layout = [
        str(value) for value in contracts.setdefault("data_layout", [])
    ]
    fixes: list[str] = []
    signature_blob = " ".join(signatures).lower()
    if "observer" in required and not re.search(
        r"\b(?:add|register|remove|emit|notify)_[A-Za-z0-9_]*observer"
        r"\s*\([^)]*\)",
        signature_blob,
    ):
        signatures.extend([
            "register_observer(observer: Callable[[str], None]) -> None",
            "remove_observer(observer: Callable[[str], None]) -> None",
            "emit_observer_event(event: str) -> None",
        ])
        invariants.append(
            "Observer callback failures are isolated so one observer cannot block others."
        )
        fixes.append("completed observer registration, removal, and emission contracts")
    contract_blob = " ".join([*signatures, *invariants, *data_layout]).lower()
    if (
        "drain" in required
        and re.search(r"\bin[-_\s]?flight\b", required)
        and not re.search(
            r"\b(?:condition|wait|wake|notify|active[-_\s]?call "
            r"(?:set|registry)|call registry)\b",
            contract_blob,
        )
    ):
        signatures.extend([
            "register_in_flight_call(module_path: str, call_id: str) -> None",
            "unregister_in_flight_call(module_path: str, call_id: str) -> None",
            "async drain_in_flight_calls(module_path: str, timeout: float | None = None) -> None",
        ])
        invariants.append(
            "An asyncio.Condition wakes drain waiters whenever the active call-ID set changes; "
            "drain returns only when that set is empty and preserves timeout/cancellation."
        )
        data_layout.append(
            "active_calls: dict[str, set[str]] guarded by one asyncio.Condition"
        )
        fixes.append("completed in-flight call registry and async wait/wake contracts")
    if (
        re.search(r"\bqueue\b", required)
        and not re.search(r"\b(?:submit|enqueue|put)\s*\([^)]*\)", signature_blob)
    ):
        signatures.append("submit(job: JobSpec) -> None")
        invariants.append(
            "Every accepted job enters through submit(), receives a stable submission "
            "index, and is consumed exactly once."
        )
    if (
        "cancellation" in required
        and not re.search(r"\bcancel\s*\([^)]*\)", signature_blob)
    ):
        signatures.append("cancel(job_id: str) -> bool")
        invariants.append(
            "Cancellation reports whether a queued or running job was found and preserves "
            "a terminal cancelled result at its submission-order position."
        )
    contracts["signatures"] = list(dict.fromkeys(signatures))
    contracts["shared_invariants"] = list(dict.fromkeys(invariants))
    contracts["data_layout"] = list(dict.fromkeys(data_layout))
    return json.dumps(payload), fixes


def _required_project_edit_protocol_terms(text: str) -> list[str]:
    lowered = str(text or "").lower()
    return [
        term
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
        )
        if re.search(rf"\b{re.escape(term)}\b", lowered)
    ]


def build_project_edit_integration_contract_stage(
    plan: ProjectEditPlan,
) -> ProjectEditPromptStage:
    """Build the first compact package-contract decision."""

    required_protocol_terms = _required_project_edit_protocol_terms(plan.prompt)
    protocol_instruction = (
        "The contract must explicitly preserve these exact protocol terms: "
        + ", ".join(required_protocol_terms)
        + "."
        if required_protocol_terms
        else "Preserve every prompt-critical protocol term."
    )
    synchronization_instruction = ""
    prompt_lower = plan.prompt.lower()
    if (
        "drain" in prompt_lower
        and re.search(r"\bin[-_\s]?flight\b", prompt_lower)
    ):
        synchronization_instruction = (
            " Because the objective drains in-flight work, define the concrete async wait/wake "
            "mechanism (for example an asyncio.Condition/Event plus the active-call registry), "
            "the register/unregister state transitions, timeout/cancellation behavior, and the "
            "exact drain signature."
        )
    observer_instruction = ""
    if "observer" in prompt_lower:
        observer_instruction = (
            " Define exact observer registration, removal, and event-emission signatures, "
            "including failure isolation."
        )
    return ProjectEditPromptStage(
        key="artifact_integration_contract",
        label="Defining shared package contract",
        system_prompt=(
            "You are a package integration architect. Return only the compact JSON object "
            "required by the schema. Do not propose files or implementation code."
        ),
        user_prompt=f"""Original objective:
{plan.prompt}

Define only the shared contract needed before independent files can be implemented. Name canonical owners by
concept (the file map comes next), exact public signatures with defaults, cross-file invariants, exact data layout
when relevant, and shared error behavior. Preserve every prompt-critical protocol term. Use one concise statement
per distinct contract fact and no more than five canonical owner concepts.
Every operation must receive caller-selected values through its public signature or an explicitly named record
argument. Never hard-code undeclared endpoint names, versions, asset names, paths, job IDs, or other sentinel domain
values inside reusable methods. If one file stores executable records and another consumes a path, specify whether
that path contains the records or the exact public lookup used to retrieve each record.

If the objective requests detecting, finding, listing, or reporting unresolved, missing, invalid, cyclic, or failed
state, define exactly how that state can be represented through the public mutation/input API before it is queried.
Do not pair a query requirement with an input rule that makes the queried state impossible to construct.
Unless explicitly requested otherwise, read/query/report/find/list/format/order methods must not mutate persistent
object state, and repeated calls with unchanged inputs must return equivalent results.
For every stateful multi-step API, define how canonical record metadata reaches each consuming operation: pass the
record/manifest or the exact identity, offset, length, and digest fields. Never infer declared metadata from payload
length, iteration order, or temporary filenames. If atomic publication is requested, define one stable staging path,
complete validation before publication, atomic replacement, and failure cleanup that cannot expose partial output.
If immutable records are requested, require an actually immutable representation such as a frozen dataclass or named
tuple rather than relying on convention.

{protocol_instruction}{synchronization_instruction}{observer_instruction}
""",
        model_tier="local_code",
        num_ctx=6144,
        num_predict=-1,
        timeout=20,
        no_progress_seconds=5,
        prefer_coder=True,
        coder_preference="standard",
        response_format=PROJECT_EDIT_INTEGRATION_CONTRACT_SCHEMA,
    )


def _project_edit_protocol_term_present(term: str, text: str) -> bool:
    """Match protocol concepts across ordinary identifier and inflection variants."""

    normalized = re.sub(r"[_-]+", " ", str(text or "").lower())
    patterns = {
        "async": r"\b(?:async|asynchronous|await|coroutine)\b",
        "atomic": r"\batomic(?:ally|ity)?\b",
        "cancellation": r"\bcancel(?:lation|led|ing)?\b",
        "dependency": r"\bdependenc(?:y|ies)\b|\bdag\b",
        "observer": r"\b(?:observer|listener|subscriber)s?\b",
        "rollback": (
            r"\brollbacks?\b|\broll\s+back\b|"
            r"\b(?:leave|leaves|remain|remains|preserve|preserves|restore|restores)"
            r".{0,50}\b(?:unchanged|original|prior)\b.{0,30}\b(?:failure|error)\b|"
            r"\ball[-\s]?or[-\s]?nothing\b"
        ),
        "transaction": r"\btransactions?\b",
    }
    return bool(re.search(
        patterns.get(term, rf"\b{re.escape(term)}\b"),
        normalized,
    ))


def validate_project_edit_integration_contract_response(
    response: str,
    requirement_ledger: list[dict[str, str]],
) -> list[str]:
    """Validate the shared contract before spending time on file decomposition."""
    try:
        payload = json.loads(str(response or ""))
    except (TypeError, ValueError) as exc:
        return [f"Integration contract JSON did not parse: {exc}"]
    contracts = payload.get("integration_contracts") if isinstance(payload, dict) else None
    if not isinstance(contracts, dict):
        return ["Integration contract omitted integration_contracts."]
    values = [
        str(value)
        for field in (
            "canonical_owners",
            "signatures",
            "shared_invariants",
            "data_layout",
            "errors",
        )
        for value in contracts.get(field) or []
    ]
    blob = " ".join(values).lower()
    errors: list[str] = []
    if not re.search(r"\b[A-Za-z_][A-Za-z0-9_.]*\s*\([^)]*\)", blob):
        errors.append("Integration contract lacks an exact callable signature.")
    required_blob = " ".join(
        str(item.get("text") or "")
        for item in requirement_ledger
        if str(item.get("scope") or "artifact") == "artifact"
    )
    missing = [
        term
        for term in _required_project_edit_protocol_terms(required_blob)
        if not _project_edit_protocol_term_present(term, blob)
    ]
    if missing:
        errors.append(
            "Integration contract omits prompt-critical protocol terms: "
            + ", ".join(missing)
        )
    if (
        re.search(r"\b(binary|byte|frame)\b", required_blob.lower())
        and not list(contracts.get("data_layout") or [])
    ):
        errors.append("Integration contract does not define shared binary/data layout.")
    required_lower = required_blob.lower()
    if (
        "drain" in required_lower
        and re.search(r"\bin[-_\s]?flight\b", required_lower)
        and not re.search(
            r"\b(?:condition|wait|wake|notify|active[-_\s]?call "
            r"(?:set|registry)|call registry)\b",
            blob,
        )
    ):
        errors.append(
            "Integration contract does not define the wait/wake synchronization mechanism "
            "used to drain in-flight calls."
        )
    if (
        "observer" in required_lower
        and not re.search(
            r"\b(?:add|register|remove|emit|notify)_[A-Za-z0-9_]*observer"
            r"\s*\([^)]*\)",
            blob,
        )
    ):
        errors.append(
            "Integration contract does not define an exact observer registration or emission signature."
        )
    graph_behavior = bool(
        re.search(
            r"\b(?:shortest[-_\s]?path|detect[-_\s]?cycles?|directed[-_\s]?edge|"
            r"dependency[-_\s]?graph|topological)\b",
            required_lower,
        )
    )
    executable_graph_payload = bool(
        re.search(
            r"\b(?:apply|execute|callable|function|handler|migration|transform)\b",
            required_lower,
        )
    )
    if graph_behavior and executable_graph_payload:
        graph_contract_lines = [
            str(value).lower()
            for field in ("signatures", "data_layout")
            for value in contracts.get(field) or []
        ]
        endpoint_payload_line = any(
            re.search(
                r"\b(?:from|source|start)(?:_[a-z0-9]+)?\b",
                line,
            )
            and re.search(
                r"\b(?:to|target|end|destination)(?:_[a-z0-9]+)?\b",
                line,
            )
            and re.search(
                r"\b(?:callable|function|handler|payload|operation|transform)\b",
                line,
            )
            for line in graph_contract_lines
        )
        if not endpoint_payload_line:
            errors.append(
                "Executable graph contract must define both directed endpoints and the "
                "executable payload together in a record layout or mutation signature."
            )
    return errors
