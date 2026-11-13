"""Shared natural-language contract used before every request route.

This layer interprets wording, not project truth.  It may identify an action,
artifact, host, or explicit reference, but downstream resolvers must still
ground those references against the project index or a connected host.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import re
from typing import Any, Callable, Optional


SemanticResolver = Callable[[str, dict[str, Any]], Optional[dict[str, Any]]]


@dataclass(frozen=True)
class RequestLanguageContract:
    normalized_goal: str = ""
    action: str = "respond"
    route_hint: str = "chat"
    artifact: str = ""
    object_kind: str = ""
    target_references: tuple[str, ...] = ()
    host: str = ""
    scope: str = ""
    mutation_requested: bool = False
    live_execution_requested: bool = False
    workflow_requested: bool = False
    read_only_requested: bool = False
    constraints: tuple[str, ...] = ()
    ambiguity_reasons: tuple[str, ...] = ()
    confidence: float = 0.0
    source: str = "deterministic"
    original_prompt: str = ""

    @property
    def needs_semantic_interpretation(self) -> bool:
        return self.confidence < 0.78 or self.action == "respond"

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["needs_semantic_interpretation"] = self.needs_semantic_interpretation
        return result


_ACTION_PATTERNS = (
    ("modify", r"\b(?:fix|change|edit|modify|update|refactor|repair|remove|replace|rename)\b"),
    ("generate", r"\b(?:create|make|build|write|implement|add|generate|author|scaffold)\b"),
    ("execute", r"\b(?:run|execute|launch|start|apply|install|import|export|activate)\b"),
    ("validate", r"\b(?:validate|verify|test|check|confirm|audit)\b"),
    ("compare", r"\b(?:compare|contrast|difference|versus|vs\.?|better)\b"),
    ("explain", r"\b(?:explain|describe|teach|walk\s+(?:me\s+)?through|how\s+does|what\s+does)\b"),
    ("locate", r"\b(?:find|locate|search|where\s+is|which\s+file|show\s+me)\b"),
    ("inspect", r"\b(?:inspect|review|analyze|assess|diagnose|investigate)\b"),
    ("plan", r"\b(?:plan|design|propose|recommend|strategy|approach)\b"),
)
_WORKFLOW_RE = re.compile(
    r"\b(?:pipeline|workflow|node\s*graph|action\s*graph|recipe|automation|sequence)\b",
    re.IGNORECASE,
)
_REFERENCE_RE = re.compile(
    r"@(?P<reference>[A-Za-z_][A-Za-z0-9_./\\-]*(?:\.[A-Za-z_][A-Za-z0-9_.]*)?)"
)
_FILE_RE = re.compile(
    r"(?P<path>(?:[A-Za-z]:[\\/]|\.?\.?[\\/])[^\s'\"]+|[A-Za-z0-9_.-]+\.(?:py|js|ts|tsx|cpp|h|json|yaml|yml|md))",
    re.IGNORECASE,
)
_HOSTS = {
    "maya": r"\bmaya\b",
    "unreal": r"\b(?:unreal|ue[45])\b",
    "blender": r"\bblender\b",
    "houdini": r"\bhoudini\b",
    "unity": r"\bunity\b",
    "substance_painter": r"\b(?:substance\s+painter|painter)\b",
    "motionbuilder": r"\b(?:motionbuilder|motion\s+builder|mobu)\b",
}
_OBJECTS = (
    ("function", r"\b(?:function|method|callable|symbol)\b"),
    ("file", r"\b(?:file|script|module)\b"),
    ("class", r"\bclass\b"),
    ("project", r"\b(?:project|repository|repo|codebase)\b"),
    ("selection", r"\b(?:selection|selected|current\s+selection)\b"),
    ("scene", r"\bscene\b"),
    ("asset", r"\basset\b"),
    ("pipeline", r"\b(?:pipeline|workflow|graph)\b"),
    ("ui", r"\b(?:ui|window|dialog|panel|button|tab)\b"),
)


def _first_match(text: str, rows: tuple[tuple[str, str], ...]) -> str:
    for value, pattern in rows:
        if re.search(pattern, text, re.IGNORECASE):
            return value
    return ""


def _route_for(action: str, workflow: bool, host: str, object_kind: str) -> str:
    if workflow:
        return "pipeline_graph"
    if action == "execute" and host:
        return "dcc_execute"
    if action in {"modify", "generate"}:
        return "target_discovery"
    if action in {"locate", "inspect", "validate", "compare"} and object_kind in {
        "file", "function", "class", "project", "ui", "",
    }:
        return "project_search"
    if host and action in {"locate", "inspect", "explain"}:
        return "dcc_query"
    return "chat"


def _deterministic_contract(prompt: str, host_hint: str = "") -> RequestLanguageContract:
    text = " ".join(str(prompt or "").split())
    action = _first_match(text, _ACTION_PATTERNS) or "respond"
    workflow = bool(_WORKFLOW_RE.search(text))
    if action == "respond" and re.search(
        r"\b(?:i\s+(?:want|need|would\s+like)|i['’]d\s+like|can\s+you|could\s+you|please)\b",
        text,
        re.IGNORECASE,
    ) and (workflow or _REFERENCE_RE.search(text)):
        action = "generate"
    if workflow and action in {"generate", "plan", "respond"}:
        action = "compose"
    host = str(host_hint or "")
    if not host:
        host = next((name for name, pattern in _HOSTS.items() if re.search(pattern, text, re.IGNORECASE)), "")
    object_kind = _first_match(text, _OBJECTS)
    references = [match.group("reference").replace("\\", ".").replace("/", ".") for match in _REFERENCE_RE.finditer(text)]
    references.extend(match.group("path") for match in _FILE_RE.finditer(text))
    references = list(dict.fromkeys(value.strip(".,;:") for value in references if value))
    read_only = action in {"locate", "inspect", "explain", "compare", "plan"}
    mutation = action in {"modify", "generate"} and not read_only
    live_execution = action == "execute"
    explicit_action = action != "respond"
    confidence = 0.9 if explicit_action else 0.55
    if explicit_action and (references or object_kind or host or workflow):
        confidence = 0.96
    artifact = {
        "compose": "pipeline_graph",
        "generate": object_kind or "implementation",
        "modify": object_kind or "project_change",
        "locate": object_kind or "search_results",
        "inspect": object_kind or "assessment",
        "explain": "explanation",
        "validate": "validation_report",
        "compare": "comparison",
        "plan": "plan",
        "execute": "execution_result",
    }.get(action, "response")
    return RequestLanguageContract(
        normalized_goal=text,
        action=action,
        route_hint=_route_for(action, workflow, host, object_kind),
        artifact=artifact,
        object_kind=object_kind,
        target_references=tuple(references),
        host=host,
        scope="current_selection" if re.search(r"\b(?:this|current|selected)\b", text, re.IGNORECASE) else "",
        mutation_requested=mutation,
        live_execution_requested=live_execution,
        workflow_requested=workflow,
        read_only_requested=read_only,
        confidence=confidence,
        source="deterministic",
        original_prompt=text,
    )


def compile_request_language_contract(
    prompt: str,
    *,
    host_hint: str = "",
    semantic_resolver: SemanticResolver | None = None,
    conversation_context: dict[str, Any] | None = None,
) -> RequestLanguageContract:
    baseline = _deterministic_contract(prompt, host_hint=host_hint)
    if not callable(semantic_resolver):
        return baseline
    discourse_reference = bool(
        re.search(
            r"\b(?:that|this|those|these|it|same|previous|last|again|"
            r"what happened|why (?:did|does|is|was|won't|wouldn't))\b",
            baseline.original_prompt,
            re.IGNORECASE,
        )
    )
    structurally_complete = bool(
        baseline.confidence >= 0.90
        and baseline.action != "respond"
        and baseline.target_references
        and not discourse_reference
    )
    if structurally_complete:
        return baseline
    evidence = {
        "deterministic_baseline": baseline.to_dict(),
        "allowed_actions": [
            "locate", "inspect", "explain", "generate", "modify", "execute",
            "validate", "compare", "plan", "compose", "respond",
        ],
        "explicit_references": list(baseline.target_references),
        # Patterns are evidence, not semantic authority.  The model receives
        # bounded conversational and application state before routing.
        "conversation_context": dict(conversation_context or {}),
    }
    try:
        semantic = dict(semantic_resolver(baseline.original_prompt, evidence) or {})
    except Exception:
        semantic = {}
    if not semantic:
        return baseline
    action = str(semantic.get("action") or baseline.action).lower()
    if action not in evidence["allowed_actions"]:
        action = baseline.action
    # Semantic interpretation may bind pronouns, but explicit target text is
    # immutable here; real grounding remains a downstream responsibility.
    targets = tuple(
        value for value in semantic.get("target_references") or []
        if value in baseline.target_references
    ) or baseline.target_references
    confidence = max(baseline.confidence, min(0.95, float(semantic.get("confidence") or 0.0)))
    semantic_mutation = bool(semantic.get("mutation_requested", baseline.mutation_requested))
    semantic_execution = bool(
        semantic.get("live_execution_requested", baseline.live_execution_requested)
    )
    mutation_requested = baseline.mutation_requested or (
        baseline.action == "respond" and semantic_mutation
    )
    live_execution_requested = baseline.live_execution_requested or (
        baseline.action == "respond" and semantic_execution
    )
    read_only_requested = baseline.read_only_requested or bool(
        semantic.get("read_only_requested", baseline.read_only_requested)
    )
    if read_only_requested:
        mutation_requested = False
        live_execution_requested = False
    workflow_requested = bool(semantic.get("workflow_requested", baseline.workflow_requested))
    semantic_host = str(semantic.get("host") or baseline.host)
    semantic_object_kind = str(semantic.get("object_kind") or baseline.object_kind)
    # Routing is deliberately derived only after conversational meaning has
    # been interpreted.  The language model is not asked to select a tool or
    # execution subsystem during this stage.
    route = _route_for(action, workflow_requested, semantic_host, semantic_object_kind)
    return RequestLanguageContract(
        normalized_goal=str(semantic.get("normalized_goal") or baseline.normalized_goal),
        action=action,
        route_hint=route,
        artifact=str(semantic.get("artifact") or baseline.artifact),
        object_kind=semantic_object_kind,
        target_references=targets,
        host=semantic_host,
        scope=str(semantic.get("scope") or baseline.scope),
        mutation_requested=mutation_requested,
        live_execution_requested=live_execution_requested,
        workflow_requested=workflow_requested,
        read_only_requested=read_only_requested,
        constraints=tuple(str(value) for value in semantic.get("constraints") or []),
        ambiguity_reasons=tuple(str(value) for value in semantic.get("ambiguity_reasons") or []),
        confidence=confidence,
        source="semantic",
        original_prompt=baseline.original_prompt,
    )


def resolve_request_language_semantics(prompt: str, evidence: dict[str, Any]) -> dict[str, Any] | None:
    """Interpret unclear everyday wording with a small five-second model pass."""
    try:
        from tech_connector.services.llm_router_service import generate_llm_response
        from tech_connector.services.ollama_resource_service import build_semantic_understanding_options
        from tech_connector.services.ollama_service import semantic_intent_model

        system = (
            "Interpret the user's requested outcome before any routing or tool selection. Return JSON only. "
            "People may use casual, incomplete, or indirect wording. Resolve pronouns from the supplied "
            "baseline and context, distinguish asking from doing, and preserve every explicit constraint. "
            "Recognize questions, frustration, corrections, continuations, and action requests without "
            "treating emotional wording as an instruction. Never choose tools or routes, and never invent "
            "files, symbols, hosts, or references."
        )
        packet = {
            "request": str(prompt or ""),
            **dict(evidence or {}),
            "schema": {
                "normalized_goal": "string",
                "action": "allowed action",
                "artifact": "string",
                "object_kind": "string",
                "target_references": ["only exact explicit references"],
                "host": "string",
                "scope": "string",
                "mutation_requested": False,
                "live_execution_requested": False,
                "workflow_requested": False,
                "read_only_requested": False,
                "constraints": [],
                "ambiguity_reasons": [],
                "confidence": 0.0,
            },
        }
        raw = generate_llm_response(
            model=semantic_intent_model(),
            prompt=json.dumps(packet, default=str),
            system=system,
            response_format="json",
            options=build_semantic_understanding_options(),
            timeout=5,
        ).strip()
        parsed = json.loads(raw)
        return dict(parsed) if isinstance(parsed, dict) else None
    except Exception:
        return None
