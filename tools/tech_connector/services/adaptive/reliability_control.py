"""Provider-neutral context, retry, routing, and trace reliability controls."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Iterable, Mapping


TRACE_SCHEMA = "tech_connector.agent_execution_trace.v1"
RELIABILITY_SCHEMA = "tech_connector.agent_reliability.v1"
_KNOWN_PROVIDERS = {"anthropic", "azure", "codex", "google", "ollama", "openai"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_hash(value: object) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=True,
        default=str,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def model_provider(model: str, *, default: str = "ollama") -> str:
    """Resolve an explicit provider prefix without mistaking model tags for one."""

    value = str(model or "").strip()
    prefix = value.split(":", 1)[0].casefold() if ":" in value else ""
    return prefix if prefix in _KNOWN_PROVIDERS else str(default or "ollama")


def classify_failure(errors: Iterable[object]) -> str:
    """Classify failures into one stable cross-provider category."""

    blob = "\n".join(str(error) for error in errors).casefold()
    if not blob:
        return "none"
    categories = (
        ("permission", ("permission", "approval", "denied", "outside allowed")),
        ("environment", ("connection", "bridge", "timeout", "unavailable", "not found")),
        ("syntax", ("syntax", "parse", "indentation")),
        ("scope", ("out of scope", "unauthorized path", "modify only")),
        ("verification", ("assertion", "validation", "proof", "test failed")),
        (
            "quality",
            ("docstring", "type hint", "line too long", "maintainability", "quality"),
        ),
        (
            "repair_ownership",
            ("repair owner", "repair_analysis", "no executable owner", "unmapped"),
        ),
        ("model_output", ("malformed", "invalid response", "empty response")),
    )
    for category, markers in categories:
        if any(marker in blob for marker in markers):
            return category
    return "execution"


def resolve_repair_ownership(errors: Iterable[object]) -> dict[str, Any]:
    """Extract the narrowest production repair owner supported by diagnostics."""

    blob = "\n".join(str(error) for error in errors)
    scoped = list(dict.fromkeys(re.findall(r"\[owner:([^\]]+)\]", blob)))
    if len(scoped) == 1:
        return {"resolved": True, "owner": scoped[0], "source": "owner_tag"}
    symbol_rows = list(dict.fromkeys(re.findall(
        r"([^\r\n:]+\.py):([A-Za-z_][A-Za-z0-9_.]*):",
        blob,
    )))
    if len(symbol_rows) == 1:
        path, symbol = symbol_rows[0]
        return {
            "resolved": True,
            "owner": symbol,
            "path": path.strip(),
            "source": "static_diagnostic",
        }
    traceback_rows = re.findall(
        r'File "([^"]+\.py)", line \d+, in ([A-Za-z_][A-Za-z0-9_]*)',
        blob,
    )
    production_rows = [
        row
        for row in traceback_rows
        if not re.search(r"(?:^|[\\/])test[^\\/]*\.py$", row[0], re.IGNORECASE)
    ]
    if production_rows:
        path, symbol = production_rows[-1]
        return {
            "resolved": True,
            "owner": symbol,
            "path": path,
            "source": "deepest_production_traceback",
        }
    return {
        "resolved": False,
        "owner": "",
        "source": "ambiguous" if scoped or symbol_rows else "missing",
        "candidates": [*scoped, *[symbol for _path, symbol in symbol_rows]][:8],
    }


def trace_event(
    state: Any,
    stage: str,
    status: str,
    *,
    provider: str = "",
    model: str = "",
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Append one event using the shared local/cloud execution-trace schema."""

    artifacts = getattr(state, "artifacts", None)
    if not isinstance(artifacts, dict):
        raise TypeError("state.artifacts must be a dictionary")
    trace = artifacts.setdefault(
        "execution_trace",
        {"schema": TRACE_SCHEMA, "request_id": str(state.request_id), "events": []},
    )
    event = {
        "sequence": len(trace["events"]) + 1,
        "at": _utc_now(),
        "stage": str(stage),
        "status": str(status),
        "provider": str(provider or getattr(state, "provider", "")),
        "model": str(model),
        "details": dict(details or {}),
    }
    trace["events"].append(event)
    return event


def build_context_capsule(
    state: Any,
    *,
    goal: Mapping[str, Any] | None = None,
    previous_outputs: Mapping[str, Any] | None = None,
    evidence: Iterable[Any] | None = None,
    max_chars: int = 6000,
) -> dict[str, Any]:
    """Build the smallest stable task packet shared by local and cloud models."""

    goal_data = dict(goal or {})
    dependencies = [
        str(item)
        for item in goal_data.get("depends_on") or goal_data.get("dependencies") or []
        if item
    ]
    outputs = dict(previous_outputs or {})
    if dependencies:
        outputs = {key: outputs[key] for key in dependencies if key in outputs}
    evidence_rows: list[dict[str, str]] = []
    for item in evidence or ():
        if hasattr(item, "to_dict"):
            item = item.to_dict()
        if isinstance(item, Mapping):
            evidence_rows.append({
                "source": str(item.get("source") or item.get("kind") or "evidence"),
                "summary": str(
                    item.get("summary") or item.get("text") or item.get("content") or ""
                )[:900],
            })
        else:
            evidence_rows.append({"source": "evidence", "summary": str(item)[:900]})
        if len(evidence_rows) >= 8:
            break
    artifacts = dict(getattr(state, "artifacts", {}) or {})
    reliability = dict(artifacts.get("reliability") or {})
    execution_context = dict(artifacts.get("prompt_execution_context") or {})
    planning_result = dict(execution_context.get("planning_result") or {})
    task_graph = execution_context.get("task_graph")
    if isinstance(task_graph, Mapping):
        task_graph_data = dict(task_graph)
    else:
        task_graph_data = {}
    project_intent = dict(
        planning_result.get("project_intent")
        or task_graph_data.get("project_intent")
        or {}
    )
    capsule = {
        "schema": "tech_connector.context_capsule.v1",
        "request_id": str(getattr(state, "request_id", "")),
        "goal": {
            "id": str(goal_data.get("goal_id") or goal_data.get("id") or "current"),
            "objective": str(
                goal_data.get("objective") or goal_data.get("goal") or "Complete the request."
            ),
            "success": str(
                goal_data.get("success_condition")
                or goal_data.get("success")
                or "Satisfy the approved request and verification."
            ),
        },
        "target": str(
            goal_data.get("target")
            or (getattr(state, "execution_contract", {}) or {}).get("target")
            or getattr(state, "active_file", "")
        ),
        "scope": str(
            (getattr(state, "intent_frame", {}) or {}).get("requested_scope")
            or (getattr(state, "execution_contract", {}) or {}).get("scope")
            or "narrowest resolved scope"
        ),
        "intent": {
            "action": str(project_intent.get("action") or ""),
            "targets": [str(item)[:500] for item in (project_intent.get("targets") or [])[:20]],
            "constraints": [str(item)[:500] for item in (project_intent.get("constraints") or [])[:20]],
            "success_checks": [str(item)[:500] for item in (project_intent.get("success_checks") or [])[:20]],
            "context_references": [str(item)[:80] for item in (project_intent.get("context_references") or [])[:12]],
            "clarification_required": bool(project_intent.get("clarification_required", False)),
        },
        "dependencies": dependencies,
        "dependency_outputs": outputs,
        "evidence": evidence_rows,
        "proven_requirements": list(reliability.get("proven_requirements") or [])[-32:],
        "open_failures": list(reliability.get("open_failures") or [])[-16:],
        "attempts": list(reliability.get("attempts") or [])[-6:],
        "permissions": {
            "mutation_scope": str(getattr(state, "mutation_scope", "")),
            "risk_level": str(getattr(state, "risk_level", "")),
            "requires_confirmation": bool(getattr(state, "requires_confirmation", False)),
        },
    }
    encoded = json.dumps(capsule, sort_keys=True, ensure_ascii=True, default=str)
    if len(encoded) > max_chars:
        capsule["dependency_outputs"] = {
            key: str(value)[:700] for key, value in outputs.items()
        }
        capsule["evidence"] = evidence_rows[:4]
        capsule["attempts"] = capsule["attempts"][-3:]
        encoded = json.dumps(capsule, sort_keys=True, ensure_ascii=True, default=str)
    if len(encoded) > max_chars:
        capsule["dependency_outputs"] = {
            key: str(value)[:300]
            for key, value in list(outputs.items())[:2]
        }
        capsule["evidence"] = evidence_rows[:2]
        capsule["open_failures"] = [
            str(value)[:240] for value in capsule["open_failures"][-6:]
        ]
        capsule["attempts"] = [
            {
                "stage": str(item.get("stage") or ""),
                "strategy": str(item.get("strategy") or ""),
                "failure_category": str(item.get("failure_category") or ""),
                "signature": str(item.get("signature") or ""),
            }
            for item in capsule["attempts"][-3:]
            if isinstance(item, Mapping)
        ]
        capsule["goal"]["objective"] = str(capsule["goal"]["objective"])[:600]
        capsule["goal"]["success"] = str(capsule["goal"]["success"])[:600]
    capsule["fingerprint"] = _stable_hash(capsule)
    if hasattr(state, "artifacts"):
        state.artifacts["context_capsule"] = capsule
    return capsule


def record_attempt(
    state: Any,
    *,
    stage: str,
    provider: str,
    model: str,
    strategy: str,
    candidate_fingerprint: str = "",
    errors: Iterable[object] = (),
    validation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Record one attempt and prevent equivalent retry strategies from looping."""

    artifacts = getattr(state, "artifacts", None)
    if not isinstance(artifacts, dict):
        raise TypeError("state.artifacts must be a dictionary")
    reliability = artifacts.setdefault(
        "reliability",
        {"schema": RELIABILITY_SCHEMA, "attempts": [], "proven_requirements": []},
    )
    failures = [str(error) for error in errors if str(error)]
    category = classify_failure(failures)
    ownership = resolve_repair_ownership(failures)
    signature = _stable_hash({
        "stage": stage,
        "strategy": strategy,
        "candidate": candidate_fingerprint,
        "category": category,
        "failures": failures,
    })
    previous = list(reliability.get("attempts") or [])
    equivalent_count = sum(
        1 for attempt in previous if str(attempt.get("signature") or "") == signature
    )
    record = {
        "attempt": len(previous) + 1,
        "at": _utc_now(),
        "stage": str(stage),
        "provider": str(provider),
        "model": str(model),
        "strategy": str(strategy),
        "candidate_fingerprint": str(candidate_fingerprint),
        "failure_category": category,
        "repair_ownership": ownership,
        "failures": failures[:8],
        "validation": dict(validation or {}),
        "signature": signature,
        "equivalent_attempts_before": equivalent_count,
    }
    reliability.setdefault("attempts", []).append(record)
    reliability["open_failures"] = failures[:16]
    decision = {
        "retry_allowed": equivalent_count == 0 and category not in {"permission", "scope"},
        "must_change_strategy": equivalent_count > 0,
        "should_escalate": (
            equivalent_count > 0
            or sum(1 for attempt in previous if attempt.get("failure_category") == category) >= 1
        ) and category in {"verification", "repair_ownership", "model_output", "execution"},
        "failure_category": category,
        "signature": signature,
    }
    reliability["next_decision"] = decision
    trace_event(
        state,
        stage,
        "passed" if category == "none" else "failed",
        provider=provider,
        model=model,
        details={**decision, "strategy": strategy},
    )
    return decision


def recommend_model_route(
    state: Any,
    *,
    selected_model: str,
    settings: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Recommend a provider route without silently spending cloud resources."""

    settings = dict(settings or {})
    selected = str(selected_model or settings.get("model") or "ollama:qwen3.5:4b")
    provider = model_provider(selected)
    reliability = dict((getattr(state, "artifacts", {}) or {}).get("reliability") or {})
    decision = dict(reliability.get("next_decision") or {})
    if provider != "ollama":
        return {
            "provider": provider,
            "model": selected,
            "reason": "preserve_explicit_cloud_selection",
            "requires_approval": False,
        }
    if decision.get("should_escalate") is True and settings.get("allow_cloud_fallback") is True:
        cloud_model = str(
            settings.get("cloud_code_model")
            or settings.get("manager_model")
            or "openai:gpt-6.1-sol"
        )
        approved = settings.get("cloud_fallback_approved") is True
        return {
            "provider": model_provider(cloud_model, default="openai"),
            "model": cloud_model,
            "reason": "local_convergence_stalled",
            "requires_approval": not approved,
            "approved": approved,
        }
    return {
        "provider": "ollama",
        "model": selected,
        "reason": "continue_selected_local_route",
        "requires_approval": False,
    }


__all__ = [
    "RELIABILITY_SCHEMA",
    "TRACE_SCHEMA",
    "build_context_capsule",
    "classify_failure",
    "model_provider",
    "recommend_model_route",
    "record_attempt",
    "resolve_repair_ownership",
    "trace_event",
]
