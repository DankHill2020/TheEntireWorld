from __future__ import annotations

"""Explainable route diagnostics for logs, tests, and the future Developer Console.

This module does not classify or dispatch requests. It normalizes, renders,
and records the evidence already produced by PromptRouteService.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Iterable

from tech_connector.models.constants import temp_output_path
from tech_connector.services.jsonl_retention_service import append_jsonl_record


@dataclass(frozen=True)
class RouteCandidateDiagnostic:
    route: str
    score: float
    reasons: tuple[str, ...] = ()
    selected: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RouteDiagnosticReport:
    selected_route: str
    execution_route: str
    handler_id: str
    confidence: float
    selected_reason: str
    candidates: tuple[RouteCandidateDiagnostic, ...] = ()
    rejected_routes: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "selected_route": self.selected_route,
            "execution_route": self.execution_route,
            "handler_id": self.handler_id,
            "confidence": self.confidence,
            "selected_reason": self.selected_reason,
            "candidates": [item.to_dict() for item in self.candidates],
            "rejected_routes": list(self.rejected_routes),
            "warnings": list(self.warnings),
        }


def build_route_diagnostic_report(decision: dict[str, Any] | Any) -> RouteDiagnosticReport:
    data = decision.to_dict() if hasattr(decision, "to_dict") else dict(decision or {})
    selected_route = str(data.get("route") or "")
    raw_candidates = list(data.get("route_candidates") or [])
    candidates: list[RouteCandidateDiagnostic] = []
    seen: set[str] = set()
    for raw in raw_candidates:
        if not isinstance(raw, dict):
            continue
        route = str(raw.get("route") or "")
        if not route or route in seen:
            continue
        seen.add(route)
        try:
            score = float(raw.get("score") or 0.0)
        except Exception:
            score = 0.0
        candidates.append(
            RouteCandidateDiagnostic(
                route=route,
                score=score,
                reasons=tuple(str(item) for item in raw.get("reasons") or [] if item),
                selected=route == selected_route,
            )
        )
    if selected_route and selected_route not in seen:
        candidates.append(
            RouteCandidateDiagnostic(
                route=selected_route,
                score=float(data.get("confidence") or 0.0),
                reasons=tuple(str(item) for item in data.get("reasons") or [] if item)[:3],
                selected=True,
            )
        )
    candidates.sort(key=lambda item: (not item.selected, -item.score, item.route))
    warnings: list[str] = []
    if not selected_route:
        warnings.append("No selected route was recorded.")
    if not data.get("execution_route"):
        warnings.append("No execution route was recorded.")
    if candidates and not any(item.selected for item in candidates):
        warnings.append("Selected route was absent from route candidates.")
    return RouteDiagnosticReport(
        selected_route=selected_route,
        execution_route=str(data.get("execution_route") or ""),
        handler_id=str(data.get("handler_id") or ""),
        confidence=float(data.get("confidence") or 0.0),
        selected_reason=str(data.get("selected_route_reason") or ""),
        candidates=tuple(candidates),
        rejected_routes=tuple(str(item) for item in data.get("rejected_routes") or [] if item),
        warnings=tuple(warnings),
    )


def render_route_diagnostics(report: RouteDiagnosticReport | dict[str, Any], *, max_candidates: int = 5) -> str:
    data = report.to_dict() if isinstance(report, RouteDiagnosticReport) else dict(report or {})
    lines = [
        "Route diagnostics:",
        f"Selected: {data.get('selected_route') or '<none>'}",
        f"Execution route: {data.get('execution_route') or '<none>'}",
        f"Handler: {data.get('handler_id') or '<none>'}",
        f"Confidence: {float(data.get('confidence') or 0.0):.3f}",
    ]
    if data.get("selected_reason"):
        lines.append(f"Reason: {data['selected_reason']}")
    candidates = list(data.get("candidates") or [])
    if candidates:
        lines.append("Candidates:")
        for item in candidates[:max_candidates]:
            marker = "*" if item.get("selected") else "-"
            reasons = "; ".join(str(reason) for reason in item.get("reasons") or [])
            suffix = f" — {reasons}" if reasons else ""
            lines.append(f"{marker} {item.get('route')}: {float(item.get('score') or 0.0):.3f}{suffix}")
    for warning in data.get("warnings") or []:
        lines.append(f"Warning: {warning}")
    return "\n".join(lines)



def _plan_review_summary(plan):
    """Report review evidence without copying generated code, arguments or provider errors."""
    review = plan.get("request_plan_verification")
    if not isinstance(review, dict):
        review = {}
    completion = review.get("plan_completion")
    if not isinstance(completion, dict):
        completion = {}
    diagnosis = completion.get("diagnosis")
    status = "blocked" if plan.get("planning_failure") else review.get("status")
    if not status and not completion:
        return {}
    attempts = completion.get("attempts")
    unresolved = completion.get("unresolved_clause_ids")
    return {
        "status": status or completion.get("status"),
        "cause": diagnosis.get("cause") if isinstance(diagnosis, dict) else None,
        "repairs": len(attempts) if isinstance(attempts, list) else 0,
        "outstanding": [key for key in unresolved if isinstance(key, str)] if isinstance(unresolved, list) else [],
        "elapsed_ms": completion.get("elapsed_ms"),
    }


def build_routing_inspector(request: str, decision: dict[str, Any], *, selected: str = "", conflicts=()):
    """Explain the selected handler without logging file contents or tool arguments."""
    execution = decision.get("execution_context") or {}
    contract = execution.get("semantic_execution_contract") or decision.get("semantic_execution_contract") or {}
    understood = execution.get("request_understanding") or decision.get("request_understanding") or {}
    intent = contract.get("request_intent") or {}
    plan = execution.get("planning_result") or {}
    route = decision.get("route", "")
    alternatives = list(decision.get("rejected_routes") or [])
    alternatives += [row.get("route") for row in (
        *(decision.get("route_candidates") or []), *(decision.get("alternatives") or []))
        if isinstance(row, dict)]
    issues = list(conflicts)
    for phase, candidate in (("Understanding", understood.get("primary_route")),
                             ("Planning", plan.get("primary_route")), ("Classification", selected)):
        if candidate and candidate != route:
            alternatives.append(candidate)
            issues.append(f"{phase} suggested {candidate}. Selected {route}.")
    context = []
    for field_name in ("context_candidates", "resolved_references"):
        records = execution.get(field_name) or {}
        if isinstance(records, dict):
            context.extend({"kind": str(k), "source": field_name} for k, v in records.items() if v)
        else:
            context.extend({"kind": row.get("kind") or row.get("type") or "context",
                            "source": row.get("source") or field_name}
                           for row in records if isinstance(row, dict))
    context.extend({"kind": str(k), "source": "required by handler"}
                   for k in decision.get("required_context") or [])
    files = list(dict.fromkeys(str(value) for value in (
        decision.get("resolved_target_file"), understood.get("target_file"),
        decision.get("target_identifier") if decision.get("target_type") == "code" else "",
    ) if value))
    stages = intent.get("stages") or [
        {"id": row.get("task_id") or row.get("goal_id"), "action": row.get("action"),
         "text": row.get("objective"), "depends_on": row.get("depends_on"), "status": "planned"}
        for row in understood.get("tasks") or [] if isinstance(row, dict)]
    return {
        "request": request, "objective": intent.get("objective") or decision.get("primary_goal") or request,
        "deliverable": intent.get("kind") or contract.get("deliverable_type") or decision.get("intent_category"),
        "target": {"host": decision.get("host") or intent.get("host"), "files": files,
                   "project": decision.get("project_root"), "symbols": understood.get("target_symbol"),
                   "objects": contract.get("target_entities") or understood.get("target_references")},
        "permissions": {"read": True,
                        "write": "review required" if decision.get("requires_confirmation") else
                                 "no" if decision.get("mutation_scope") == "read_only" else "unspecified",
                        "execute": decision.get("operation_mode") or "unspecified"},
        "constraints": intent.get("constraints") or contract.get("constraints") or [],
        "ambiguities": intent.get("ambiguities") or [], "verification": contract.get("evidence_required") or [],
        "context": context, "stages": stages, "selected_route": selected or route,
        "plan_review": _plan_review_summary(plan),
        "alternatives": list(dict.fromkeys(a for a in alternatives if a and a != route)),
        "conflicts": issues, "reasons": list(decision.get("reasons") or []),
        "dispatch": decision.get("execution_route", ""),
    }



def _metrics_path(project_root: str | None = None) -> Path:
    if project_root:
        return Path(project_root).resolve() / ".ai_studio" / "routing_metrics.jsonl"
    return temp_output_path("routing_metrics.jsonl", subdir="routing_metrics")


def record_route_metric(metric: dict[str, Any], *, project_root: str | None = None) -> None:
    """Append one route metric event.

    This deliberately avoids prompt text and file contents. It records behavior
    signals only: route, handler, confidence, result type, timing, and LLM use.
    """
    path = _metrics_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **(metric or {}),
    }
    append_jsonl_record(path, payload, sort_keys=True)
