"""Normalize natural language pipeline requests into a grounded contract.

Language interpretation is deliberately separate from graph planning.  The
interpreter may decide *what* the user requested, but callable selection still
has to match the loaded symbol catalog exactly.  This keeps loose phrasing from
turning into invented pipeline nodes.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import re
from typing import Any, Callable, Iterable, Optional


SemanticResolver = Callable[[str, dict[str, Any]], Optional[dict[str, Any]]]


@dataclass(frozen=True)
class PipelineLanguageIntent:
    action: str = ""
    target_references: tuple[str, ...] = ()
    grounded_targets: tuple[dict[str, Any], ...] = ()
    context_policy: str = "none"
    requested_name: str = ""
    execution_timing: str = "compose_only"
    confidence: float = 0.0
    source: str = "deterministic"
    ambiguities: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    original_prompt: str = ""

    @property
    def is_pipeline_request(self) -> bool:
        return self.action in {"create", "modify", "open", "run"}

    @property
    def ready_to_compose(self) -> bool:
        return (
            self.action in {"create", "modify"}
            and bool(self.grounded_targets)
            and not self.ambiguities
        )

    def canonical_prompt(self) -> str:
        references = self.target_references
        if self.grounded_targets:
            references = tuple(
                _symbol_reference(symbol) for symbol in self.grounded_targets
            )
        target_text = " and ".join(f"@{value}" for value in references if value)
        name_text = f' named "{self.requested_name}"' if self.requested_name else ""
        context_text = (
            " and Add From Context using indexed project usage"
            if self.context_policy == "indexed_usage"
            else ""
        )
        verb = "Create" if self.action in {"", "create"} else self.action.title()
        return f"{verb} a pipeline{name_text} using {target_text}{context_text}.".strip()

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["is_pipeline_request"] = self.is_pipeline_request
        result["ready_to_compose"] = self.ready_to_compose
        result["canonical_prompt"] = self.canonical_prompt()
        return result


_REFERENCE_RE = re.compile(
    r"@(?P<reference>[A-Za-z_][A-Za-z0-9_./\\-]*\.[A-Za-z_][A-Za-z0-9_.]*)"
)
_PIPELINE_ARTIFACT_RE = re.compile(
    r"\b(?:pipeline|workflow|node\s*graph|graph|recipe|automation|sequence)\b",
    re.IGNORECASE,
)
_CREATE_RE = re.compile(
    r"\b(?:build|create|make|compose|construct|generate|author|assemble|set\s*up|"
    r"turn\s+(?:this|that|it)\s+into|wire(?:\s+up)?|put\s+together|give\s+me)\b",
    re.IGNORECASE,
)
_MODIFY_RE = re.compile(r"\b(?:change|edit|update|extend|add\s+to|modify)\b", re.IGNORECASE)
_OPEN_RE = re.compile(r"\b(?:open|show|load|view)\b", re.IGNORECASE)
_RUN_RE = re.compile(r"\b(?:run|execute|start|launch|test)\b", re.IGNORECASE)
_EXPLICIT_CONTEXT_RE = re.compile(r"\bcontext\b", re.IGNORECASE)
_CONTEXT_RELATION_RE = re.compile(
    r"\b(?:add(?:ed|ing)?|includ(?:e|ed|ing)|use(?:d|ing)?|show(?:n|ing)?|"
    r"select(?:ed|ing)?|bring(?:ing)?\s+in|pull(?:ed|ing)?\s+in|with)\b"
    r".{0,48}?\b(?:usage|use\s*case|setup\s+pattern|dependencies|prerequisites|"
    r"upstream\s+steps?)\b|"
    r"\b(?:usual|normal|typical|existing|project|real|current)\s+"
    r"(?:usage|use\s*case|setup|dependencies|prerequisites|upstream\s+steps?)\b|"
    r"\b(?:its|the)\s+(?:usage|use\s*case|dependencies|prerequisites|upstream\s+steps?)\b|"
    r"\bhow\s+(?:it|this|that)\s+(?:is|gets)\s+used\b|"
    r"\bwhat\s+(?:normally|usually)\s+(?:feeds|precedes|comes\s+before)\b|"
    r"\b(?:same|the)\s+way\s+(?:the\s+)?(?:ui|project|tool)\s+does\b|"
    r"\badd\s+from\s+context\b",
    re.IGNORECASE,
)
_COMPOSE_ONLY_RE = re.compile(
    r"\b(?:do\s+not|don't|dont)\s+(?:run|execute)|\b(?:draft|compose|build)\s+only\b",
    re.IGNORECASE,
)
_IMPLICIT_CONTEXT_RE = re.compile(
    r"\b(?:surrounding\s+(?:pieces|steps|parts)|everything\s+(?:around|before)\s+it|"
    r"the\s+stuff\s+(?:around|before)\s+it)\b",
    re.IGNORECASE,
)


def _bounded_damerau_distance(left: str, right: str, limit: int = 2) -> int:
    """Return a small typo distance, stopping once the limit is exceeded."""
    left = str(left or "").casefold()
    right = str(right or "").casefold()
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    previous_previous: list[int] | None = None
    previous = list(range(len(right) + 1))
    for row_index, left_char in enumerate(left, start=1):
        current = [row_index]
        for column_index, right_char in enumerate(right, start=1):
            value = min(
                current[column_index - 1] + 1,
                previous[column_index] + 1,
                previous[column_index - 1] + (left_char != right_char),
            )
            if (
                previous_previous is not None
                and row_index > 1
                and column_index > 1
                and left_char == right[column_index - 2]
                and left[row_index - 2] == right_char
            ):
                value = min(value, previous_previous[column_index - 2] + 1)
            current.append(value)
        if min(current) > limit:
            return limit + 1
        previous_previous, previous = previous, current
    return previous[-1]


def has_pipeline_artifact_language(text: str) -> bool:
    """Recognize pipeline/workflow language with bounded ordinary typos."""
    value = str(text or "")
    if _PIPELINE_ARTIFACT_RE.search(value):
        return True
    words = re.findall(r"[A-Za-z]+", value.casefold())
    return any(
        len(word) >= 6
        and any(
            _bounded_damerau_distance(word, canonical, 2) <= 2
            for canonical in ("pipeline", "workflow")
        )
        for word in words
    )


def _normalize_reference(value: str) -> str:
    return str(value or "").replace("\\", ".").replace("/", ".").strip(".")


def _context_policy_from_text(text: str) -> str:
    """Return indexed usage intent without depending on one sentence shape.

    Within a pipeline request, an explicit reference to "context" names the
    product's Add From Context behavior regardless of tense or word order.
    Other dependency language must express a relationship to avoid treating an
    arbitrary input/value mention as a request to add prerequisite nodes.
    """
    if _EXPLICIT_CONTEXT_RE.search(text) or _CONTEXT_RELATION_RE.search(text):
        return "indexed_usage"
    return "none"


def _symbol_reference(symbol: dict[str, Any]) -> str:
    return _normalize_reference(
        str(
            symbol.get("function_path")
            or symbol.get("qualified_name")
            or symbol.get("pipeline_operation")
            or symbol.get("name")
            or ""
        )
    )


def _symbol_keys(symbol: dict[str, Any]) -> set[str]:
    values = {
        str(symbol.get("function_path") or ""),
        str(symbol.get("qualified_name") or ""),
        str(symbol.get("pipeline_operation") or ""),
    }
    return {
        _normalize_reference(value).casefold()
        for value in values
        if _normalize_reference(value)
    }


def _extract_name(text: str) -> str:
    patterns = (
        r"\b(?:name|call|title)\s+"
        r"(?:it|this|that|this\s+(?:pipeline|workflow|graph|recipe)|"
        r"that\s+(?:pipeline|workflow|graph|recipe)|the\s+(?:pipeline|workflow|graph|recipe))\s+"
        r"(?:as\s+)?(?P<quote>['\"])(?P<name>.+?)(?P=quote)",
        r"\b(?:the\s+)?(?:pipeline|workflow|graph|recipe)\s+name\s*"
        r"(?:is|should\s+be|will\s+be|=|:)\s*"
        r"(?P<quote>['\"])(?P<name>.+?)(?P=quote)",
        r"\b(?:with|using|under)\s+(?:the\s+)?name\s+"
        r"(?P<quote>['\"])(?P<name>.+?)(?P=quote)",
        r"\b(?:build|create|make|compose|construct|assemble|set\s*up)\b"
        r"[^'\"]{0,200}?@[A-Za-z_][A-Za-z0-9_./\\-]*\.[A-Za-z_][A-Za-z0-9_.]*"
        r"\s+as\s+(?P<quote>['\"])(?P<name>.+?)(?P=quote)",
        r"\b(?:build|create|make|compose|construct|assemble|set\s*up)\s+"
        r"(?P<quote>['\"])(?P<name>.+?)(?P=quote)\s+"
        r"(?:around|for|using|with)\s+@",
        r"\b(?:create|make|build|compose)\s+(?P<quote>['\"])(?P<name>.+?)(?P=quote)"
        r"\s+as\s+(?:a\s+)?(?:pipeline|workflow|graph|recipe)",
        r"\b(?:name|call|title|save)\s+(?:this\s+|the\s+)?(?:pipeline|workflow|graph)?\s*"
        r"(?:as\s+)?(?P<quote>['\"])(?P<name>.+?)(?P=quote)",
        r"\b(?:pipeline|workflow|graph)\b.{0,120}?\b(?:named|called|titled|saved\s+as)\s+"
        r"(?P<quote>['\"])(?P<name>.+?)(?P=quote)",
        r"\b(?:named|called|titled|save\s+as)\s+(?P<quote>['\"])(?P<name>.+?)(?P=quote)",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return str(match.group("name") or "").strip()
    return ""


def looks_like_pipeline_language_candidate(prompt: str) -> bool:
    """Cheap gate used before invoking any semantic fallback."""
    text = str(prompt or "")
    has_reference = bool(_REFERENCE_RE.search(text))
    has_artifact = has_pipeline_artifact_language(text)
    has_graph_language = bool(
        _CREATE_RE.search(text) or _context_policy_from_text(text) == "indexed_usage"
    )
    return has_artifact and (has_reference or has_graph_language)


def _deterministic_action(text: str) -> str:
    if _CREATE_RE.search(text):
        return "create"
    if _MODIFY_RE.search(text):
        return "modify"
    if re.search(
        r"\b(?:name|call|title)\s+(?:it|this|that|this\s+(?:pipeline|workflow|graph|recipe)|"
        r"that\s+(?:pipeline|workflow|graph|recipe)|the\s+(?:pipeline|workflow|graph|recipe))\b",
        text,
        re.IGNORECASE,
    ):
        return "create"
    # Creation phrasing wins before run/open detection because a requested
    # name such as "Test Pipeline" is not an instruction to test it.
    if re.search(
        r"\b(?:i\s+(?:want|need|would\s+like)|i['’]d\s+like|can\s+you|could\s+you|please)\b",
        text,
        re.IGNORECASE,
    ):
        return "create"
    if _RUN_RE.search(text) and has_pipeline_artifact_language(text):
        return "run"
    if _OPEN_RE.search(text) and has_pipeline_artifact_language(text):
        return "open"
    return ""


def _ground_references(
    references: Iterable[str], symbols: Iterable[dict[str, Any]]
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    catalog = [dict(symbol) for symbol in symbols if isinstance(symbol, dict)]
    grounded: list[dict[str, Any]] = []
    ambiguities: list[str] = []
    for reference in references:
        key = _normalize_reference(reference).casefold()
        matches = [symbol for symbol in catalog if key in _symbol_keys(symbol)]
        if len(matches) == 1:
            grounded.append(matches[0])
        elif len(matches) > 1:
            ambiguities.append(f"Multiple indexed callables match @{reference}.")
        else:
            ambiguities.append(f"No indexed callable matches @{reference}.")
    return tuple(grounded), tuple(ambiguities)


def _semantic_fields(
    prompt: str,
    references: tuple[str, ...],
    semantic_resolver: SemanticResolver | None,
) -> dict[str, Any]:
    if not callable(semantic_resolver):
        return {}
    evidence = {
        "explicit_references": list(references),
        "allowed_actions": ["create", "modify", "open", "run", "none"],
        "allowed_context_policies": ["indexed_usage", "none", "unspecified"],
    }
    try:
        result = semantic_resolver(prompt, evidence)
    except Exception:
        return {}
    return dict(result) if isinstance(result, dict) else {}


def compile_pipeline_language_intent(
    prompt: str,
    *,
    symbols: Iterable[dict[str, Any]] = (),
    semantic_resolver: SemanticResolver | None = None,
) -> PipelineLanguageIntent:
    """Compile loose wording and ground every referenced callable exactly."""
    text = " ".join(str(prompt or "").split())
    from tech_connector.services.prompt.request_language_contract_service import (
        compile_request_language_contract,
    )

    shared_contract = compile_request_language_contract(text)
    references = tuple(
        dict.fromkeys(_normalize_reference(match.group("reference")) for match in _REFERENCE_RE.finditer(text))
    )
    action = {
        "compose": "create",
        "generate": "create",
        "modify": "modify",
        "execute": "run",
    }.get(shared_contract.action, _deterministic_action(text))
    context_policy = _context_policy_from_text(text)
    requested_name = _extract_name(text)
    source = shared_contract.source
    confidence = max(shared_contract.confidence, 0.96 if action and references else 0.65)
    reasons = ["Specialized pipeline fields were derived from the shared request-language contract."]

    needs_semantics = looks_like_pipeline_language_candidate(text) and (
        not action
        or (context_policy == "none" and bool(_IMPLICIT_CONTEXT_RE.search(text)))
    )
    semantic = _semantic_fields(text, references, semantic_resolver) if needs_semantics else {}
    if semantic:
        semantic_action = str(semantic.get("action") or "").strip().lower()
        if not action and semantic_action in {"create", "modify", "open", "run"}:
            action = semantic_action
        semantic_context = str(semantic.get("context_policy") or "").strip().lower()
        if context_policy == "none" and semantic_context == "indexed_usage":
            context_policy = semantic_context
        if not requested_name:
            requested_name = str(semantic.get("requested_name") or "").strip()
        # A model may interpret language, but it may not introduce a callable.
        semantic_targets = tuple(
            _normalize_reference(value)
            for value in semantic.get("target_references") or []
            if _normalize_reference(value) in references
        )
        if not references and semantic_targets:
            references = tuple(dict.fromkeys(semantic_targets))
        source = "semantic"
        confidence = max(confidence, min(0.95, float(semantic.get("confidence") or 0.0)))
        reasons.append("A bounded semantic pass resolved nonstandard phrasing.")

    symbol_list = list(symbols or [])
    grounded: tuple[dict[str, Any], ...] = ()
    ambiguities: tuple[str, ...] = ()
    if references and symbol_list:
        grounded, ambiguities = _ground_references(references, symbol_list)
    elif not references and action in {"create", "modify"}:
        ambiguities = ("The pipeline target callable was not identified.",)

    execution_timing = "compose_only"
    if action == "run" and not _COMPOSE_ONLY_RE.search(text):
        execution_timing = "run_now"

    return PipelineLanguageIntent(
        action=action,
        target_references=references,
        grounded_targets=grounded,
        context_policy=context_policy,
        requested_name=requested_name,
        execution_timing=execution_timing,
        confidence=confidence,
        source=source,
        ambiguities=ambiguities,
        reasons=tuple(reasons),
        original_prompt=text,
    )


def resolve_pipeline_language_semantics(
    prompt: str, evidence: dict[str, Any]
) -> dict[str, Any] | None:
    """Use a small, bounded model only when deterministic language is incomplete."""
    try:
        from tech_connector.services.llm_router_service import generate_llm_response
        from tech_connector.services.ollama_resource_service import build_semantic_understanding_options
        from tech_connector.services.ollama_service import semantic_intent_model

        system = (
            "Interpret a natural-language request about a visual pipeline. Return JSON only. "
            "Extract intent; never invent or alter callable references. Use only explicit_references. "
            "context_policy is indexed_usage only when the user asks for dependencies, usual usage, "
            "project context, prerequisites, a use case, or the way an existing UI/project uses it."
        )
        payload = {
            "request": str(prompt or ""),
            **dict(evidence or {}),
            "schema": {
                "action": "create|modify|open|run|none",
                "target_references": ["exact value from explicit_references"],
                "context_policy": "indexed_usage|none|unspecified",
                "requested_name": "string",
                "confidence": 0.0,
            },
        }
        raw = generate_llm_response(
            model=semantic_intent_model(),
            prompt=json.dumps(payload, default=str),
            system=system,
            response_format="json",
            options=build_semantic_understanding_options(),
            timeout=5,
        ).strip()
        parsed = json.loads(raw)
        return dict(parsed) if isinstance(parsed, dict) else None
    except Exception:
        return None
