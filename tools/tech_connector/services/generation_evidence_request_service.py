"""Structured pause/resume protocol for generation-time evidence questions."""

from __future__ import annotations

import json
import contextvars
from contextlib import contextmanager
from time import perf_counter
from pathlib import Path
import re
from typing import Any, Mapping


EVIDENCE_REQUEST_SCHEMA = "tech_connector.generation_evidence_request.v1"
EVIDENCE_RESUME_SCHEMA = "tech_connector.generation_evidence_resume.v1"
MAX_EVIDENCE_QUERIES = 8
EVIDENCE_FIELDS = (
    "qualified_name", "import_statement", "signature", "access_kind", "return_contract", "source",
)
_GENERATION_EVIDENCE_CONTEXT: contextvars.ContextVar[
    dict[str, Any] | None
] = contextvars.ContextVar(
    "tech_connector_generation_evidence_context",
    default=None,
)


_WORKFLOW = contextvars.ContextVar("project_edit_evidence_workflow", default=None)


@contextmanager
def generation_evidence_scope(project_root, timings, *, controller=None):
    """Keep queries isolated by workflow. Only approved owner stages may ask."""
    token = _WORKFLOW.set((project_root, timings, {}, controller))
    try:
        yield
    finally:
        _WORKFLOW.reset(token)


class GenerationEvidenceResolutionRequired(RuntimeError):
    """Signal that generation must pause for evidence or acquisition."""

    def __init__(
        self,
        request: Mapping[str, Any],
        resolution: Mapping[str, Any],
    ) -> None:
        self.request = dict(request)
        self.resolution = dict(resolution)
        super().__init__(
            str(
                self.resolution.get("status")
                or "generation_evidence_resolution_required"
            )
        )


def begin_generation_evidence_context(
    *,
    project_root: str | Path,
) -> contextvars.Token:
    """Start one workflow-scoped evidence resolution context."""

    return _GENERATION_EVIDENCE_CONTEXT.set({
        "project_root": str(Path(project_root).expanduser().resolve()),
        "evidence_ids": [],
        "request_fingerprints": [],
        "events": [],
        "active": True,
    })


def end_generation_evidence_context(
    token: contextvars.Token,
) -> list[dict[str, Any]]:
    """Restore the prior context and return captured resolution events."""

    context = dict(_GENERATION_EVIDENCE_CONTEXT.get() or {})
    events = list(context.get("events") or [])
    _GENERATION_EVIDENCE_CONTEXT.reset(token)
    return events


def current_generation_evidence_context() -> dict[str, Any] | None:
    """Return the current mutable workflow context, when active."""

    context = _GENERATION_EVIDENCE_CONTEXT.get()
    return context if context and context.get("active") else None


def evidence_request_protocol() -> dict[str, Any]:
    """Return the protocol embedded in every owner generation capsule."""

    return {
        "schema": EVIDENCE_REQUEST_SCHEMA,
        "allowed_when": (
            "A concrete API, property-versus-callable, argument-shape, return-"
            "contract, import-owner, or usage uncertainty remains after reading "
            "the supplied owner evidence."
        ),
        "response_shape": {
            "status": "evidence_required",
            "owner": "<exact current owner>",
            "queries": [{
                "symbol_or_capability": "<exact unresolved surface>",
                "question": "<one answerable technical question>",
                "required_fields": ["signature"],
            }],
        },
        "rules": [
            "Return no code in the same response as evidence_required.",
            "Ask only questions that block the current owner.",
            "Request only missing fields from " + ", ".join(EVIDENCE_FIELDS) + ".",
            "Do not ask again for an evidence_id already supplied.",
            f"Use at most {MAX_EVIDENCE_QUERIES} focused queries.",
            "Resume the same owner; never regenerate an already-valid owner.",
        ],
    }


def _json_object(text: str) -> dict[str, Any]:
    source = str(text or "").strip()
    fenced = re.search(
        r"```(?:json)?\s*([\s\S]*?)\s*```",
        source,
        flags=re.IGNORECASE,
    )
    candidates = [fenced.group(1).strip()] if fenced else []
    if source.startswith("{") and source.endswith("}"):
        candidates.append(source)
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict):
            if fenced and fenced.span() != (0, len(source)) and value.get("status") == "evidence_required":
                # Preserve the request marker so the mixed response cannot be used as code.
                return {"status": "evidence_required", "mixed_output": True}
            return value
    return {}


def parse_generation_evidence_request(
    response: str | Mapping[str, Any],
    *,
    expected_owner: str = "",
) -> dict[str, Any]:
    """Validate an evidence request without treating it as generated code."""

    payload = (
        dict(response)
        if isinstance(response, Mapping)
        else _json_object(str(response or ""))
    )
    if str(payload.get("status") or "") != "evidence_required":
        return {"is_request": False, "ok": False, "errors": []}
    errors: list[str] = []
    owner = str(payload.get("owner") or "")
    if not isinstance(payload.get("owner"), str) or not owner.strip():
        errors.append("An evidence request needs its current owner.")
    if set(payload) - {"owner", "queries", "status", "schema", "ok", "errors", "is_request"}:
        errors.append("Return a standalone evidence request without source or other output.")
    if expected_owner and owner != expected_owner:
        errors.append(
            f"Evidence request owner {owner!r} does not match "
            f"current owner {expected_owner!r}."
        )
    raw_queries = payload.get("queries") or []
    if not isinstance(raw_queries, list) or not raw_queries:
        errors.append("Evidence request must contain at least one query.")
        raw_queries = []
    if len(raw_queries) > MAX_EVIDENCE_QUERIES:
        errors.append(
            f"Evidence request exceeds {MAX_EVIDENCE_QUERIES} queries."
        )
    queries: list[dict[str, Any]] = []
    for index, raw_query in enumerate(raw_queries[:MAX_EVIDENCE_QUERIES]):
        if not isinstance(raw_query, Mapping):
            errors.append(f"Evidence query {index + 1} is not an object.")
            continue
        symbol = str(
            raw_query.get("symbol_or_capability")
            or raw_query.get("symbol")
            or raw_query.get("capability")
            or ""
        ).strip()
        question = str(raw_query.get("question") or "").strip()
        fields = raw_query.get("required_fields", [])
        if not isinstance(fields, list) or not all(isinstance(field, str) for field in fields):
            errors.append(f"Evidence query {index + 1} requires a list of field names.")
            fields = []
        elif set(fields).difference(EVIDENCE_FIELDS):
            errors.append(f"Evidence query {index + 1} requests an unsupported field.")
        if not isinstance(raw_query.get("question"), str) or not isinstance(
            raw_query.get("symbol_or_capability", raw_query.get("symbol", raw_query.get("capability"))), str
        ):
            errors.append(f"Evidence query {index + 1} must use text.")
        if not symbol:
            errors.append(
                f"Evidence query {index + 1} has no symbol or capability."
            )
        if not question:
            errors.append(
                f"Evidence query {index + 1} has no focused question."
            )
        queries.append({
            "symbol_or_capability": symbol,
            "question": question,
            "required_fields": fields,
        })
    return {
        "status": "evidence_required",
        "is_request": True,
        "ok": not errors,
        "schema": EVIDENCE_REQUEST_SCHEMA,
        "owner": owner,
        "queries": queries,
        "errors": errors,
    }


def resolve_generation_evidence_request(
    request: Mapping[str, Any],
    *,
    project_root: str | Path,
    prior_evidence_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Resolve a validated request and build a same-owner resume capsule."""

    parsed = parse_generation_evidence_request(request)
    if not parsed.get("ok"):
        return {
            "ok": False,
            "status": "invalid_evidence_request",
            "errors": list(parsed.get("errors") or []),
        }
    return _resolve_queries(parsed, project_root, prior_evidence_ids)


def _match_query(query, records):
    """Require facts about the requested surface from the same authoritative record."""
    symbol = query["symbol_or_capability"].removesuffix("()")
    exact = re.fullmatch(r"[^\W\d]\w*(?:\.[^\W\d]\w*)*", symbol)
    matches = []
    for record in records:
        name = str(record.get("qualified_name") or record.get("name") or record.get("symbol") or "")
        if exact:
            if not ("." + name).endswith("." + symbol):
                continue
        elif not any(symbol.casefold() in str(link).casefold()
                     for link in (*(record.get("query_links") or ()), *(record.get("supports") or ()))):
            continue
        matches.append(record)
    if exact and any(record.get("qualified_name") == symbol for record in matches):
        matches = [record for record in matches if record.get("qualified_name") == symbol]
    return [record for record in matches if all(
        record.get(field) and str(record[field]).strip() for field in query["required_fields"]
    )]


def _resolve_queries(parsed, project_root, prior_evidence_ids):
    query_text = "\n".join(
        f"{item['symbol_or_capability']}: {item['question']}"
        for item in parsed["queries"]
    )
    from tech_connector.services.symbol_evidence_service import (
        build_symbol_evidence_packet,
    )
    packet = build_symbol_evidence_packet(
        query_text,
        project_root=project_root,
        generated_overlay=[],
        limit=max(16, len(parsed["queries"]) * 8),
        allow_official_research=False,
        capability_search=True,
    )
    prior_ids = set(prior_evidence_ids or [])
    authoritative = []
    for raw_record in packet.get("evidence") or []:
        record = dict(raw_record)
        if record.get("authoritative_signature") is not True:
            continue
        evidence_id = str(
            record.get("evidence_id")
            or record.get("id")
            or "|".join((
                str(record.get("qualified_name") or ""),
                str(record.get("signature") or ""),
                str(record.get("path") or ""),
            ))
        )
        if evidence_id in prior_ids:
            continue
        record["evidence_id"] = evidence_id
        if not record.get("return_contract"):
            annotation = record.get("return_annotation") or record.get("return_type")
            if not annotation:
                match = re.search(r"\)\s*->\s*(.+)$", str(record.get("signature") or ""))
                annotation = match.group(1).strip() if match else None
            if annotation:
                record["return_contract"] = annotation
        if not record.get("source") and record.get("source_excerpt"):
            record["source"] = record["source_excerpt"]
        authoritative.append(record)
    unresolved = [
        *list(packet.get("unresolved_host_api_queries") or []),
        *[
            str(item.get("source_clause") or item.get("query") or item)
            for item in packet.get("unresolved_capability_intents") or []
        ],
    ]
    selected = {}
    for query in parsed["queries"]:
        matches = _match_query(query, authoritative)
        if not matches:
            unresolved.append(query["symbol_or_capability"])
        for row in matches:
            selected[row["evidence_id"]] = row
    authoritative = list(selected.values())
    acquisition_requests = list(
        packet.get("capability_acquisition_requests") or []
    )
    return {
        "ok": bool(authoritative) and not unresolved,
        "status": (
            "evidence_resolved"
            if authoritative and not unresolved
            else "capability_acquisition_required"
            if acquisition_requests
            else "evidence_unresolved"
        ),
        "schema": EVIDENCE_RESUME_SCHEMA,
        "owner": parsed["owner"],
        "queries": parsed["queries"],
        "new_evidence": authoritative,
        "unresolved": unresolved,
        "capability_acquisition_requests": acquisition_requests,
        "resume_instruction": (
            "Resume the same owner with the original capsule plus new_evidence. "
            "Preserve all previously valid source and evidence IDs."
        ),
        "evidence_snapshot_id": str(packet.get("snapshot_id") or ""),
        "provider_timings": list(packet.get("provider_timings") or []),
    }


def resolve_and_resume_generation_response(
    response: Any,
    *,
    invoke_model,
    original_prompt: Any,
) -> Any:
    """Resolve evidence requests and repeatedly resume the same model call.

    ``invoke_model`` must accept one replacement prompt and preserve every other
    provider/model option from the original call.
    """

    context = current_generation_evidence_context()
    if context is None:
        return response
    current_response = response
    current_prompt = original_prompt
    while True:
        parsed = parse_generation_evidence_request(
            current_response, expected_owner=context.get("owner", "")
        )
        if not parsed.get("is_request"):
            return current_response
        if not parsed.get("ok"):
            resolution = {
                "ok": False,
                "status": "invalid_evidence_request",
                "errors": list(parsed.get("errors") or []),
            }
            context["events"].append({
                "request": parsed,
                "resolution": resolution,
            })
            raise GenerationEvidenceResolutionRequired(parsed, resolution)

        fingerprint = json.dumps(
            {
                "owner": parsed.get("owner"),
                "queries": sorted(
                    (q["symbol_or_capability"].strip(), sorted(set(q["required_fields"])),
                     " ".join(q["question"].casefold().split()))
                    for q in parsed["queries"]
                ),
            },
            sort_keys=True,
            default=str,
        )
        if fingerprint in context["request_fingerprints"]:
            resolution = {
                "ok": False,
                "status": "repeated_evidence_request",
                "errors": [
                    "The same owner repeated an unchanged evidence request."
                ],
            }
            context["events"].append({
                "request": parsed,
                "resolution": resolution,
            })
            raise GenerationEvidenceResolutionRequired(parsed, resolution)
        context["request_fingerprints"].append(fingerprint)

        started = perf_counter()
        try:
            resolution = _resolve_queries(parsed, context["project_root"], context["evidence_ids"])
        except (OSError, ImportError, ValueError, RuntimeError) as exc:
            resolution = {"ok": False, "status": "evidence_lookup_failed", "errors": [str(exc)]}
        resolution["lookup_ms"] = round((perf_counter() - started) * 1000, 2)
        context["events"].append({
            "request": parsed,
            "resolution": resolution,
        })
        if not resolution.get("ok"):
            raise GenerationEvidenceResolutionRequired(parsed, resolution)

        new_evidence = list(resolution.get("new_evidence") or [])
        context["evidence_ids"].extend(
            str(item.get("evidence_id") or "")
            for item in new_evidence
            if str(item.get("evidence_id") or "")
        )
        evidence_json = json.dumps(
            {
                "schema": EVIDENCE_RESUME_SCHEMA,
                "owner": parsed.get("owner"),
                "new_evidence": new_evidence,
                "instruction": resolution.get("resume_instruction"),
            },
            indent=2,
            sort_keys=True,
            default=str,
        )
        if isinstance(current_prompt, str):
            current_prompt = (
                current_prompt
                + "\n\nAUTHORITATIVE EVIDENCE RESUME PACKET\n"
                + evidence_json
                + "\n\nResume only the same owner. Return implementation code "
                "or another focused evidence_required request."
            )
        elif isinstance(current_prompt, list):
            current_prompt = [
                *current_prompt,
                {
                    "role": "user",
                    "content": (
                        "AUTHORITATIVE EVIDENCE RESUME PACKET\n"
                        + evidence_json
                        + "\nResume only the same owner."
                    ),
                },
            ]
        else:
            resolution = {
                **resolution,
                "ok": False,
                "status": "unsupported_generation_prompt_shape",
            }
            raise GenerationEvidenceResolutionRequired(parsed, resolution)
        # A resolved record is consumed once. A later attempt must not acquire
        # it again merely by rephrasing the question.
        current_response = invoke_model(current_prompt)


def _owner_session(controller, owners, timings):
    """Expose the approved snapshot for lookup only. The edit workflow still owns the patch."""
    from tech_connector.services.development_session import DevelopmentSession
    from tech_connector.services.project_edit_codex_preview_service import approved_development_workspace

    selected = getattr(controller, "approved_plan_id", "")
    approved = selected and selected == getattr(controller, "approval_id", None)
    active = getattr(controller, "active_path", None)
    direct = (not selected and active and getattr(controller, "approval_id", None)
              and getattr(controller, "require_plan_approval", True) is False)
    if (approved or direct) and not getattr(controller, "plan_only", False) and "workspace" not in owners:
        try:
            if approved:
                owners["workspace"], _ = approved_development_workspace(controller)
            else:
                # A single-turn preview grants access only to its confirmed editor
                # target, never to additional paths inferred by a generated plan.
                from pathlib import Path
                from tech_connector.services.development_workspace import DevelopmentWorkspace

                root = Path(controller.root).resolve()
                path = (root / active).relative_to(root)
                manifest = {root / (item.get("absolute_path") or item["path"]) for item in controller.manifest}
                if root / path not in manifest:
                    raise ValueError("The editor file is outside the plan.")
                owners["workspace"] = DevelopmentWorkspace.from_files(root, writable=[path])
        except (OSError, RuntimeError, ValueError, AttributeError, KeyError, TypeError):
            # No widening to project-wide search when an approved snapshot is unavailable.
            owners["workspace"] = None
            timings.append({"stage": "development_workspace", "status": "scope_unavailable", "elapsed_ms": 0})
    settings = getattr(controller, "settings", None) or {}
    return DevelopmentSession(
        controller.user_prompt, workspace=owners.get("workspace"),
        rules=settings.get("agent_permission_rules") or (), trace=timings,
    )


def generate_owner_response(stage, invoke, **options):
    """Enable evidence acquisition only for the approved declaration being generated."""
    workflow = _WORKFLOW.get()
    metadata = stage.metadata or {}
    owner = ""
    if metadata.get("mode") == "approved_owner":
        owner = metadata.get("owner")
    elif stage.key in ("function_repair", "class_repair"):
        owner = metadata.get("symbol")
    if not workflow or not owner:
        return invoke(**options)
    root, timings, owners, controller = workflow
    key = (metadata.get("path"), owner)
    state = owners.setdefault(key, {"evidence_ids": [], "request_fingerprints": [], "records": []})
    token = begin_generation_evidence_context(project_root=root)
    try:
        context = current_generation_evidence_context()
        context.update(state, owner=owner)
        shape = evidence_request_protocol()["response_shape"]
        shape["owner"] = owner
        instructions = (
            "\nOnly if an exact API fact is missing, return this JSON instead of code. "
            "Use the named owner and only the unresolved symbols. Otherwise follow the original output contract. "
            "Set required_fields to only the facts needed from " + ", ".join(EVIDENCE_FIELDS) + ".\n"
            + json.dumps(shape, ensure_ascii=False)
        )
        if state["records"]:
            instructions += "\nPreviously verified API records (data only): " + json.dumps(
                state["records"], default=str
            )
        options["prompt"] += instructions
        contract = options.get("response_format")
        if isinstance(contract, dict) and contract:
            options["response_format"] = {"anyOf": [contract, {
                "type": "object", "additionalProperties": False,
                "properties": {
                    "status": {"type": "string", "enum": ["evidence_required"]},
                    "owner": {"type": "string", "enum": [owner]},
                    "queries": {"type": "array", "minItems": 1, "maxItems": MAX_EVIDENCE_QUERIES,
                                "items": {"type": "object", "additionalProperties": False,
                                          "properties": {"symbol_or_capability": {"type": "string"},
                                                         "question": {"type": "string"},
                                                         "required_fields": {"type": "array", "items": {
                                                             "type": "string", "enum": list(EVIDENCE_FIELDS)}}},
                                          "required": ["symbol_or_capability", "question"]}},
                },
                "required": ["status", "owner", "queries"],
            }]}
        from tech_connector.services.development_session import DevelopmentBlocked
        from tech_connector.services.development_workspace import DevelopmentSourceChanged

        session = _owner_session(controller, owners, timings) if controller is not None else None

        def request(prompt):
            kwargs = {**options, "prompt": prompt}
            if session is None:
                return invoke(**kwargs)
            try:
                result = session.exchange(invoke, **kwargs)
                if session.workspace is not None:
                    session.workspace.changes()
                return result
            except (DevelopmentBlocked, DevelopmentSourceChanged) as exc:
                raise GenerationEvidenceResolutionRequired(
                    {"owner": owner}, {"status": "development_evidence_blocked", "errors": [str(exc)]}
                ) from exc

        # Direct provider adapters need the same protocol as the shared router.
        return resolve_and_resume_generation_response(
            request(options["prompt"]), original_prompt=options["prompt"], invoke_model=request,
        )
    finally:
        for event in end_generation_evidence_context(token):
            resolution = event["resolution"]
            records = resolution.get("new_evidence", [])
            if resolution.get("ok"):
                state["records"].extend(records)
            timings.append({
                "stage": "generation_evidence", "owner": owner, "path": key[0],
                "status": resolution["status"], "elapsed_ms": resolution.get("lookup_ms", 0),
                "evidence_ids": [row["evidence_id"] for row in records],
                "unresolved": resolution.get("unresolved", []),
            })
