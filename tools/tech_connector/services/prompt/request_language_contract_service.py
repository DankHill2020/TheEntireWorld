"""Shared natural-language contract used before every request route.

This layer interprets wording, not project truth.  It may identify an action,
artifact, host, or explicit reference, but downstream resolvers must still
ground those references against the project index or a connected host.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import json
import re
from typing import Any, Callable, Optional


SemanticResolver = Callable[[str, dict[str, Any]], Optional[dict[str, Any]]]


def explicit_request_constraints(prompt: str) -> tuple[str, ...]:
    """Preserve explicit constraints even when a small model omits them."""
    prose = re.sub(r"```.*?```", "", str(prompt or ""), flags=re.S)
    clauses = re.split(r"(?<=[.!?;])\s+|\n+", prose)
    return tuple(dict.fromkeys(clause.strip() for clause in clauses if re.search(
        r"\b(?:must|never|preserve|keep|without|do\s+not|don't)\b", clause, re.I)))


def grounded_world_transform_preservation(prompt, primary_names, observed_names):
    """Lower unambiguous preservation clauses against actual observed names.

    A world position/location protects translation; world placement/transform
    protects the whole matrix. Unresolved references remain language evidence,
    rather than silently protecting an unrelated object.
    """
    primary = list(dict.fromkeys(str(name) for name in primary_names))
    observed = list(dict.fromkeys(str(name) for name in observed_names))
    result = {}
    for match in re.finditer(r'\b(?:keep|preserve|retain|leave)\b([^.!?;\n]*)', str(prompt or ''), re.I):
        clause = match.group(0)
        if re.search(r'\bworld(?:[ -]space)?\s+(?:placements?|transforms?|matri(?:x|ces))\b', clause, re.I):
            components = [[row, col] for row in range(4) for col in range(4)]
        elif re.search(r'\bworld(?:[ -]space)?\s+(?:positions?|locations?)\b', clause, re.I):
            components = [[row, 3] for row in range(3)]
        else:
            continue
        names = [name for name in observed if re.search(r'(["\x27`])'+re.escape(name)+r'\1', clause, re.I)]
        if not names and len(primary) == 1 and re.search(r'\b(?:original|current|selected|active|this|its)\b', clause, re.I):
            # Explicit secondary relationships cannot be rebound to "this".
            if not re.search(r'\b(?:children|parent|offset|empty|other|unselected|target)\b', clause, re.I):
                names = primary
        for name in names:
            row = result.setdefault(name, {'components':[], 'request_quotes':[]})
            row['components'] = [list(pair) for pair in sorted(set(map(tuple,row['components']+components)))]
            row['request_quotes'].append(clause.strip())
    return result


@dataclass(frozen=True)
class RequestLanguageContract:
    normalized_goal: str = ""
    action: str = "respond"
    route_hint: str = "chat"
    artifact: str = ""
    object_kind: str = ""
    target_references: tuple[str, ...] = ()
    new_source_declarations: tuple[tuple[str, str], ...] = ()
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
    requirement_roles: tuple[tuple[str, str], ...] = ()

    @property
    def needs_semantic_interpretation(self) -> bool:
        return self.confidence < 0.78 or self.action == "respond"

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["needs_semantic_interpretation"] = self.needs_semantic_interpretation
        return result


_ACTION_PATTERNS = (
    ("modify", r"\b(?:fix|change|edit|modify|update|refactor|repair|remove|replace|rename)\b|\b(?:and|then)\s+(?:assign|set)\b"),
    ("generate", r"\b(?:create|make|build|write|implement|add|generate|author|scaffold)\b"),
    ("execute", r"\b(?:run|execute|launch|start|apply|install|import|export|activate)\b"),
    ("validate", r"\b(?:validate|verify|test|check|confirm|audit)\b"),
    ("compare", r"\b(?:compare|contrast|difference|versus|vs\.?|better)\b"),
    ("explain", r"\b(?:explain|describe|teach|walk\s+(?:me\s+)?through|how\s+does|what\s+does)\b"),
    ("locate", r"\b(?:find|locate|search|where\s+is|which\s+file|show\s+me)\b"),
    ("inspect", r"\b(?:inspect|review|analyze|assess|diagnose|investigate|read|query|list)\b"),
    ("plan", r"\b(?:plan|design|propose|recommend|strategy|approach)\b"),
)
_WORKFLOW_RE = re.compile(
    r"\b(?:pipeline|workflow|node\s*graph|action\s*graph|recipe|automation|sequence)\b",
    re.IGNORECASE,
)
# Shared by the general request classifier and the pipeline compiler. Creating
# a workflow is more specific than the DCC fallback "this verb changes state".
WORKFLOW_CREATION_RE = re.compile(
    r"\b(?:build|create|make|compose|construct|generate|author|assemble|set\s*up|"
    r"turn\s+(?:this|that|it)\s+into|wire(?:\s+up)?|put\s+together|give\s+me)\b",
    re.IGNORECASE,
)
_REFERENCE_RE = re.compile(
    r"@(?P<reference>[A-Za-z_][A-Za-z0-9_./\\-]*(?:\.[A-Za-z_][A-Za-z0-9_.]*)?)"
)
_FILE_RE = re.compile(
    r"(?<![\w.:/\\])(?P<path>(?:[A-Za-z]:[\\/]|\.?\.?[\\/])[^\s'\"]+|[A-Za-z0-9_./\\-]+\.(?:py|js|ts|tsx|cpp|h|json|yaml|yml|md))",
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
    "3dsmax": r"\b(?:3ds\s*max|3dsmax)\b",
    "photoshop": r"\b(?:adobe\s+)?photoshop\b",
    "gimp": r"\bgimp\b",
    "godot": r"\bgodot\b",
    "tech_connector": r"\b(?:tech\s+connector(?:\s+engine)?|tc\s+engine|our\s+engine|native\s+engine)\b|"
                      r"(?:(?<=in )|(?<=using )|^)(?:the )?garden(?=\s*[,;:]|\s+(?:editor|engine)\b)",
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


def _affirmative_action_prose(text: str, *, preserve_literals: bool = False) -> str:
    """Exclude quoted/code tokens and explicit prohibitions from verb hints.

    This scopes provisional action labels and API retrieval hints only. The
    complete original request and constraints remain in planning and policy.
    Retrieval can preserve literal identifiers without interpreting quoted
    prohibitions as instructions.
    Contrast words and sentence boundaries resume affirmative instructions.
    Do not swallow inverse goals such as "do not stop until you build it".
    """
    prose=re.sub(r'```.*?```',lambda match:' '*len(match[0]),text,flags=re.S)
    prose=re.sub(r'(?<!\w)([\x27"`])(?:\\.|(?!\1).)*?\1',lambda match:' '*len(match[0]),prose)
    if not re.search(r"\b(?:do\s+not|don[\x27’]?t|dont|never|must\s+not|should\s+not|shouldn[\x27’]?t)\b",prose,re.I):
        return text if preserve_literals else prose  # No registry import for ordinary hints.
    from tech_connector.game_engine.integration.dcc_operation_service import DCC_CHANGE_REQUEST_VERBS
    negative_verbs=set(DCC_CHANGE_REQUEST_VERBS)|{
        'prime','touch','overwrite','materialize','mutate','alter','reorder','reset','place','put',
        'edit','write','run','execute','launch','install','activate','author','scaffold','get','call','use',
        'generate','make','implement','refactor','replace','inspect','read','query','list',
        'arrange','populate','distribute',
        'validate','verify','test','check','confirm','audit','compare','explain','describe','find','search'}
    verbs='|'.join(re.escape(v) for v in sorted(negative_verbs,key=len,reverse=True))
    verbs += r'|(?:lay|block)\s+out'
    pattern=(r'\b(?:do\s+not|don[\x27’]?t|dont|never|must\s+not|should\s+not|shouldn[\x27’]?t)\s+'
        r'(?:(?:\w+ly|ever)\s+){0,2}(?:'+verbs+r')(?:(?-i:[A-Z])[A-Za-z0-9_]*)?\b.*?'
        r'(?=[.!?;](?:\s|$)|\b(?:but|instead|however|yet)\b|$)')
    spans=[match.span() for match in re.finditer(pattern,prose,flags=re.I|re.S)]
    result=text if preserve_literals else prose
    for start,end in reversed(spans):result=result[:start]+' '*(end-start)+result[end:]
    return result


def _route_for(action: str, workflow: bool, host: str, object_kind: str) -> str:
    if workflow:
        return "pipeline_graph"
    if action == "execute" and host:
        return "dcc_execute"
    if action in {"modify", "generate"}:
        return "target_discovery"
    if host and not object_kind and action in {"locate","inspect","explain"}:
        return "dcc_query"
    if action in {"locate", "inspect", "validate", "compare"} and object_kind in {
        "file", "function", "class", "project", "ui", "",
    }:
        return "project_search"
    if host and action in {"locate", "inspect", "explain"}:
        return "dcc_query"
    return "chat"


def requested_source_lookup(text: str) -> str:
    """Identify the subject of a source query before interpreting its behavior verbs."""
    if not re.match(
        r"^\s*(?:what|which|where|do (?:we|i) (?:already )?have|are there|is there)\b",
        text, re.I,
    ):
        return ""
    if re.search(
        r"(?:[.!?;,]\s*|\b(?:then|and|also)\s+)(?:please\s+)?"
        r"(?:create|implement|edit|improve|change|update|write|add|remove|fix|modify|run|execute)\b",
        text, re.I,
    ):
        return ""
    subject = re.split(r"[?!;,]|\.\s+", text, maxsplit=1)[0]
    match = re.search(r"\b(function|method|helper|symbol|callable|class|file)(?:es|s)?\b", subject, re.I)
    if not match or re.search(
        r"\b(?:how|should|would|can|could|does|did|change|improve|fix|create|write|build|make)\b",
        subject[:match.start()], re.I,
    ):
        return ""
    kind = match.group(1).lower()
    if kind == "file" and not re.search(r"\b(?:has|have|contains?|implements?|defines?|source|code)\b", subject, re.I):
        return ""
    return kind


def instruction_hosts(text: str) -> list[str]:
    """A destination format ('for <host>') alone is not a second execution request."""
    mentions = {host: list(re.finditer(pattern, text, re.I)) for host, pattern in _HOSTS.items()}
    hosts = sorted((host for host, matches in mentions.items() if matches),
                   key=lambda host: mentions[host][0].start())
    if len(hosts) < 2:
        return hosts
    primary, role = foreground_instruction(text)
    if not primary or role != "author" or re.search(
            r"\b(?:send|transfer|export|import|sync|handoff|push|connect|bridge|pipeline)\b", text, re.I):
        return hosts
    return [host for host in hosts if host == primary or not all(
        re.search(r"\bfor\s+$", text[:match.start()], re.I) and
        re.match(r"\s*(?:[.!,;?]|$)", text[match.end():]) for match in mentions[host])]


def foreground_instruction(prompt: str) -> tuple[str, str]:
    """Identify a leading host and speech act, without conferring execution authority."""
    from tech_connector.game_engine.integration.dcc_prompt_matching import (
        DCC_CHANGE_REQUEST_VERBS, dcc_request_primary_verb,
    )

    text = " ".join(prompt.split())
    prefix = re.match(r"^(?:please[ ,]+)?(?:in|inside|using|within)\s+", text, re.I)
    if not prefix:
        return "", ""
    for host, pattern in _HOSTS.items():
        match = re.compile(pattern, re.I).match(text, prefix.end())
        if not match:
            continue
        body = re.sub(r"^(?:\s+(?:engine|editor))?[\s,:]+", "", text[match.end():], flags=re.I)
        prose = _affirmative_action_prose(body)
        verb = dcc_request_primary_verb(prose)
        lead = re.sub(r"^(?:please[ ,]+)?(?:(?:could|can|would) you )?", "", body, flags=re.I)
        # Scoping a discussion to an app does not authorize edits in that app.
        # Keep independent, coordinated commands in the normal compound path.
        later = re.split(r"(?:\band\b|\bthen\b|[.;!?])\s+", prose, flags=re.I)[1:]
        has_later_edit = any(dcc_request_primary_verb(part) in DCC_CHANGE_REQUEST_VERBS for part in later)
        if not has_later_edit:
            if re.match(r"^(?:(?:give (?:me|us)|draft|make|create|write|outline|suggest) (?:a |the )?)?"
                        r"(?:plan|recommendations?|advice|instructions|steps)\b", lead, re.I) or re.search(
                    r"\b(?:plan only|only (?:a |the )?plan|just (?:a |the )?plan)\b", prose, re.I):
                return host, "plan"
            if re.match(r"^(?:how (?:do|could|should|would|can|to)|why|what (?:if|would|should|could)|"
                        r"(?:would|can|could|should) (?:i|we|it)|if (?:i|we)|explain|describe|recommend|"
                        r"show (?:me|us) how|teach (?:me|us))\b", lead, re.I):
                return host, "advice"
        # "Inspect ... and repair ..." has two obligations. A later
        # check, on its own, never converts a read into an edit.
        if verb in {"inspect", "identify", "check", "find", "review", "analyze", "analyse", "locate", "list", "query", "report", "describe", "compare"}:
            if has_later_edit:
                return host, "author"
            return host, "inspect"
        if verb in DCC_CHANGE_REQUEST_VERBS or verb in {
            "author", "arrange", "align", "scale", "resize", "transform", "group", "select",
            "deselect", "undo", "redo", "sculpt", "model", "pose", "light", "paint", "shade",
            "populate", "distribute", "furnish", "texture", "organize", "prepare", "rig",
        }:
            return host, "author"
        return host, ""
    return "", ""



@dataclass(frozen=True)
class RequestDestination:
    """The requested output surface, independent of the model or available tools."""

    host: str
    kind: str = ""
    reason: str = ""


def request_destination(text: str, host_hint: str = "") -> RequestDestination:
    """Resolve the governing request before interpreting behavior inside its object.

    A host may be a destination, the runtime for code, or simply the subject
    of a question. Ambiguous or compound work stays with the main planner.
    """
    from tech_connector.services.file_scope_requirement_service import (
        references_live_graph_destination, references_active_editor_context, requests_editor_edit,
    )
    text = " ".join(str(text or "").split())
    hosts = instruction_hosts(text)
    host = hosts[0] if hosts else host_hint
    undecided = RequestDestination(host)
    if not hosts and _FILE_RE.search(text):
        return undecided
    primary, role = foreground_instruction(text)
    body = text
    if primary:
        body = re.sub(
            r"^(?:please[ ,]+)?(?:in|inside|using|within)\s+(?:" + _HOSTS[primary]
            + r")(?:\s+(?:engine|editor))?[\s,:]+", "", text, flags=re.I,
        )
    body = re.sub(r"^(?:please[ ,]+)?(?:(?:can|could|would) you (?:please )?)?", "", body, flags=re.I)
    prose = _affirmative_action_prose(body)
    independent = re.search(
        r"(?:\bthen\b|\band\b|[.;!?])\s*(?:please\s+)?"
        r"(?:apply|run|execute|implement|create|add|change|edit|fix|delete|build|modify|update)\b",
        prose, re.I,
    )
    # A requested form of output restricts action. A request to perform the
    # work as a separate step still needs the original compound planner.
    report = r"(?:plan|outline|advice|approach|strategy|proposal|instructions|walkthrough|steps)\b"
    if not independent and (
        re.match(r"^(?:outline|map out|walk (?:me|us) through|teach (?:me|us)|"
                 r"explain how|what (?:happens|would happen) if|how (?:would|could|can|do|should) (?:i|we))\b", body, re.I)
        or re.match(r"^(?:suggest|draft|propose|give (?:me|us)|recommend|write|provide)\s+"
                    r"(?:(?:an?|the|some)\s+)?" + report, body, re.I)
        or re.search(r"\b(?:only (?:want|need)|just (?:want|need)|only|just)\s+"
                     r"(?:(?:an?|the)\s+)?" + report, body, re.I)
        or re.match(r"^before\b[^.;?!]*,\s*(?:tell|show|explain|outline|describe)\b", body, re.I)
    ):
        return RequestDestination(host, "guidance", "The requested output is guidance or a plan.")
    if not host or role in {"advice", "plan"}:
        return undecided
    if re.match(r"^(?:run|execute|launch|invoke|call)\b", prose, re.I):
        return RequestDestination(host, "run", "The governing action is an explicit execution request.")
    if references_live_graph_destination(text):
        return undecided

    # Restrict source matching to the requested object. The behavior after
    # 'to', 'that', or 'so' can itself mention operations, files and hosts.
    head = re.split(r"\s+(?:to|so|that|which|when|then|for|using|by)\s+|[;!?]|\.\s+", prose, maxsplit=1, flags=re.I)[0]
    explicit_file = re.search(r"\.(?:pyi?|js|ts|tsx|cpp|c|cc|h|hpp|cs|qml|ui)\b", head, re.I)
    source_object = bool(explicit_file or re.search(
        r"\b(?:scripts?|source code|python (?:code|modules?|plugins?|functions?)|"
        r"(?:export|import) utilit(?:y|ies)|add[- ]?ons?|snippets?|helpers?|"
        r"code in (?:the )?editor|editor code)\b", head, re.I))
    if not independent and not explicit_file and not references_active_editor_context(head) and (
        re.match(r"^(?:give (?:me|us)|show (?:me|us)|produce|write|generate|provide|draft|return)\b", head, re.I)
        and re.search(r"\b(?:script|snippet|code|pseudocode)\b", head, re.I)
        and not re.search(r"\b(?:save|install|insert|integrate|into|project|repository)\b", prose, re.I)
    ):
        return RequestDestination(host, "code_reply", "The requested output is code for the host.")
    if (source_object and re.match(
            r"^(?:edit|fix|change|update|refactor|repair|modify|rewrite|patch|improve|extend|document)\b",
            head, re.I) and not re.search(r"\b(?:and|then)\s+(?:run|execute|apply)\b", prose, re.I)):
        return RequestDestination(host, "source_edit", "The requested change targets project source.")
    if primary and role == "author" and not source_object and re.search(
            r"\b(?:in|inside|within)\s+(?:(?:my|our|the)\s+)?(?:current|open|active|this)\s+file\b",
            head, re.I) and not re.search(
                r"\b(?:code|script|function|method|editor|class|import|module|line|variable|comment|test|python)\b",
                head, re.I):
        return RequestDestination(host, "host_document", "The file belongs to the named host.")
    # A class or method may be an asset inside a named host. A reference
    # to one alone does not select the unrelated source buffer.
    if (primary and not source_object and not re.search(
            r"\b(?:file|cursor|source|editor|buffer|module|code|script|tab)\b", prose, re.I)
            and re.search(r"\b(?:to|in|on|inside)\s+(?:this|that|the (?:current|selected|active))\s+"
                          r"(?:class|function|method|graph|asset)\b", prose, re.I)):
        return undecided
    if requests_editor_edit(text):
        return RequestDestination(host, "editor_edit", "The requested change is scoped to the editor.")
    return undecided


def source_and_host_stages(prompt: str, host: str) -> list[dict[str, Any]]:
    """Keep source work and dependent host checks separate until both have evidence."""
    if not host:
        return []
    from .prompt_task_splitter_service import split_prompt_clauses
    from tech_connector.services.file_scope_requirement_service import references_live_graph_destination
    from .prompt_intent_service import has_explicit_no_project_edit_guard

    clauses = split_prompt_clauses(prompt).clauses
    edits = [c.sequence_index for c in clauses if c.action == "modify_code" and not c.read_only
             and not references_live_graph_destination(c.text) and not (
                 host in instruction_hosts(c.text) and request_destination(c.text).kind != "source_edit"
                 and not _FILE_RE.search(c.text))]
    if (not edits or not any(c.action in {"validate", "execute"} and c.sequence_index > min(edits)
                             for c in clauses) or has_explicit_no_project_edit_guard(prompt)):
        return []
    # A validation clause may describe a project unit test. Only attach a
    # live check when it names a host or refers back to the editor/session.
    stages = []
    for clause in clauses:
        hosts = instruction_hosts(clause.text)
        live = clause.action in {"validate", "execute"} and (
            hosts or re.search(r"\b(?:editor|session|runtime|scene|viewport|PIE)\b", clause.text, re.I))
        if clause.action == "modify_code" and (
                clause.condition_kind or clause.conditional_on or clause.read_only):
            return []
        action = "verify_in_host" if live else clause.action
        stages.append({"id": clause.clause_id, "text": clause.text, "action": action,
                       "host": (hosts[0] if hosts else host) if live or hosts else "",
                       "depends_on": list(clause.depends_on), "status": "pending",
                       "condition": clause.conditional_on, "read_only": clause.read_only and not live})
    return stages if any(row["action"] == "verify_in_host" for row in stages) else []


def bind_request_intent(prompt, destination, understanding, contract, stages):
    """Bind the requested scope once. Permissions are ceilings, never approval."""
    source = understanding.get("source")
    kind = destination.kind
    if source in {"guidance", "explicit_guidance", "code_reply", "source_edit", "active_editor"}:
        kind = {"explicit_guidance": "guidance", "active_editor": "source_edit"}.get(source, source)
    if stages:
        kind = "edit_then_verify"
    host = destination.host or understanding.get("host") or contract.get("host_domain") or ""
    constraints = list(dict.fromkeys(str(value) for value in (
        *explicit_request_constraints(prompt), *(understanding.get("constraints") or []),
        *(contract.get("constraints") or [])) if value))
    readonly = bool(understanding.get("read_only_requested") or kind in {"code_reply", "guidance"})
    return {
        "objective": prompt, "kind": kind, "host": host,
        "reason": destination.reason or (understanding.get("reasons") or [""])[0],
        "source": source or contract.get("source"), "confidence": understanding.get("confidence"),
        "route": understanding.get("primary_route"), "constraints": constraints,
        "stages": stages,
        "permissions": {"read": True, "write": not readonly and bool(understanding.get("mutation_requested")),
                        "execute": not readonly and kind != "source_edit" and bool(
                            stages or understanding.get("live_host_execution_requested")
                            or understanding.get("requires_execution"))},
        "ambiguities": list(understanding.get("ambiguity_reasons") or []),
    }



def _deterministic_contract(prompt: str, host_hint: str = "") -> RequestLanguageContract:
    from tech_connector.services.file_scope_requirement_service import (
        references_active_editor_file, requested_new_source_declarations, requests_source_explanation,
    )
    from reasoning_runtime.prompt.text import normalize_prompt_text
    text = normalize_prompt_text(prompt)
    affirmative = re.sub(r"\bmake\s+no\s+(?:edits?|changes?)\b", "", _affirmative_action_prose(text), flags=re.I)
    from .request_evidence import action_prose
    affirmative = action_prose(affirmative) or ("inspect" if affirmative else "")
    action = _first_match(affirmative, _ACTION_PATTERNS) or "respond"
    declarations = requested_new_source_declarations(prompt)
    editor_file = references_active_editor_file(text)
    if declarations and action in {"respond", "locate", "inspect"}:
        action = "generate"
    if requests_source_explanation(text):
        action = "explain"
    workflow = bool(_WORKFLOW_RE.search(affirmative))
    if action == "respond" and workflow and WORKFLOW_CREATION_RE.search(affirmative):
        action = "compose"
    if action == "respond":
        from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_requires_change
        if dcc_request_requires_change(affirmative):
            action = "modify"
    if action == "respond" and re.search(
        r"\b(?:i\s+(?:want|need|would\s+like)|i['’]d\s+like|can\s+you|could\s+you|please)\b",
        text,
        re.IGNORECASE,
    ) and (workflow or _REFERENCE_RE.search(text)):
        action = "generate"
    if workflow and action in {"generate", "plan", "respond"}:
        action = "compose"
    explicit_hosts = instruction_hosts(text)
    host = explicit_hosts[0] if len(explicit_hosts) == 1 else str(host_hint or "")
    foreground, instruction = foreground_instruction(text)
    if foreground and not (editor_file or declarations):
        if instruction == "inspect" and action == "execute":
            action = "inspect"
        if instruction in {"advice", "plan"}:
            action = "explain" if instruction == "advice" else "plan"
        if instruction == "author" and action in {"respond", "validate", "locate", "inspect", "compare"}:
            action = "modify"
    if host and len(explicit_hosts) == 1 and not (editor_file or declarations):
        # An imperative edit can end in a comparison or a test. A later
        # read must not swallow the primary edit. Keep questions, quoted
        # instructions and explicit planning-only requests out of this path.
        from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_requires_change
        if action in {"validate", "locate", "inspect", "compare"} and (
                dcc_request_requires_change(affirmative) or
                re.match(r"^(?:in|using)\s+(?:" + _HOSTS[host] + r")[\s,:]+(?:please\s+)?rig\s+"
                         r"(?:an?|the|this|my|our|these|that)\b", affirmative, re.I)):
            action = "modify"
    if host and action == "respond" and len(explicit_hosts) == 1 and not (editor_file or declarations):
        # Imperative multi-word verbs are scoped to the requested host.
        # Questions, examples and design discussions remain non-executable.
        body = re.sub(r"^(?:in|using)\s+(?:" + _HOSTS[host] + r")[\s,:]*", "",
                      _affirmative_action_prose(text), flags=re.I)
        if re.match(r"^(?:please\s+)?(?:set up|characterize|construct|assemble|instantiate)\b", body, re.I):
            action = "generate"
        elif (re.match(r"^(?:please\s+)?give\s+(?:me|us|the\s+[\w-]+)\s+an?\s+", body, re.I)
              and re.search(r"\b(?:with|that|which|and)\b", body, re.I)
              and not re.search(r"\b(?:examples?|ideas?|plan|guide|script|code|tutorial|overview|advice|"
                                r"explanation|breakdown|summary|report|analysis|check|list|comparison)\b", body, re.I)):
            action = "generate"
    if host and action in {"respond", "modify", "generate", "execute"} and not (editor_file or declarations):
        from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_is_diagnostic
        if dcc_request_is_diagnostic(affirmative):
            action = "inspect"
    lookup = requested_source_lookup(affirmative)
    if lookup:
        action = "locate"
        workflow = False
        declarations = ()
    object_kind = ("function" if lookup in {"helper", "method", "symbol", "callable"} else lookup) or _first_match(text, _OBJECTS)
    references = [match.group("reference").replace("\\", ".").replace("/", ".") for match in _REFERENCE_RE.finditer(text)]
    local_reference_prose=re.sub(r'\bhttps?://[^\s\x27"<>]+',' ',text,flags=re.I)
    file_references=[match.group("path") for match in _FILE_RE.finditer(local_reference_prose)]
    references.extend(file_references)
    # Leading dots are part of ./ and ../ identities, not prose punctuation.
    references = list(dict.fromkeys(value.rstrip(".,;:") for value in references if value))
    if not object_kind and file_references and action in {"locate","inspect","explain"}:
        # An explicit filename without the word "file" must still retain the
        # source/file route, rather than becoming a live host query by default.
        object_kind="file"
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
        new_source_declarations=declarations,
        host=host,
        scope="active_editor_file" if editor_file else (
            "current_selection" if re.search(r"\b(?:this|current|selected)\b", text, re.IGNORECASE) else ""),
        mutation_requested=mutation,
        live_execution_requested=live_execution,
        workflow_requested=workflow,
        read_only_requested=read_only,
        confidence=confidence,
        source="deterministic",
        original_prompt=str(prompt or ""),
    )


def requires_semantic_review(text: str) -> bool:
    """A known route or target alone cannot settle mixed intent or scope."""
    from .request_evidence import mask_literals, request_units

    if len(text) > 1400 or len(tuple(request_units(text))) > 1:
        return True
    prose = _FILE_RE.sub(" ", _REFERENCE_RE.sub(" ", mask_literals(text)))
    if re.search(
        r"\b(?:that|this|those|these|it|them|same|previous|last|again|instead|"
        r"if|unless|otherwise|until|once|before|after|then|finally|except|"
        r"only|without|never|do not|don['’]t|must not|why|how (?:would|can|do))\b",
        prose, re.I,
    ):
        return True
    return sum(len(re.findall(pattern, prose, re.I)) for _, pattern in _ACTION_PATTERNS) > 1


def compile_request_language_contract(
    prompt: str,
    *,
    host_hint: str = "",
    semantic_resolver: SemanticResolver | None = None,
    conversation_context: dict[str, Any] | None = None,
) -> RequestLanguageContract:
    baseline = replace(_deterministic_contract(prompt, host_hint=host_hint), constraints=explicit_request_constraints(prompt))
    from tech_connector.services.dcc_literal_request_service import recognize_registered_literal_request
    literal = recognize_registered_literal_request(prompt, host_hint)
    if literal:
        operation = literal["operation"]
        parameter = getattr(operation, "literal_planning", {}).get("target_parameter")
        entries=literal.get('sequence') or [literal]
        targets=tuple(entry['parsed']['params'].get(getattr(entry['operation'],'literal_planning',{}).get('target_parameter'),entry['operation'].key) for entry in entries)
        mutation=any(entry['operation'].mutates_project for entry in entries)
        baseline = replace(baseline, action="execute", route_hint="action_graph", artifact="action_result",
            object_kind="scene_object", target_references=targets, host=literal["host"], scope="host",
            mutation_requested=mutation, live_execution_requested=True,
            read_only_requested=not mutation,
            confidence=1.0, source="verified_literal_operation")
    if not callable(semantic_resolver):
        return baseline
    # Only an unambiguous single instruction is eligible for the short path.
    explicit_editor_edit = (baseline.new_source_declarations and baseline.scope == "active_editor_file"
                            and baseline.mutation_requested and baseline.route_hint == "target_discovery")
    if (baseline.source == "verified_literal_operation" or (
            baseline.confidence >= 0.90 and baseline.action != "respond"
            and (len(baseline.target_references) == 1 or explicit_editor_edit)
            and not requires_semantic_review(baseline.original_prompt))):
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
    if (action not in evidence["allowed_actions"]
            or baseline.read_only_requested and action in {"modify", "execute"}):
        action = baseline.action
    # Semantic interpretation may bind pronouns, but explicit target text is
    # immutable here; real grounding remains a downstream responsibility.
    targets = baseline.target_references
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
    named_hosts = instruction_hosts(prompt)
    semantic_host = named_hosts[0] if len(named_hosts) == 1 else str(semantic.get("host") or baseline.host)
    semantic_object_kind = str(semantic.get("object_kind") or baseline.object_kind)
    # Routing is deliberately derived only after conversational meaning has
    # been interpreted.  The language model is not asked to select a tool or
    # execution subsystem during this stage.
    route = _route_for(action, workflow_requested, semantic_host, semantic_object_kind)
    # The model identifies the requested result, never a provider or a permission.
    if semantic_host and not workflow_requested and action in {"generate", "modify"}:
        if (mutation_requested and not read_only_requested and semantic_object_kind.lower() in {
                "scene", "scene_object", "asset", "actor", "material", "mesh", "node", "blueprint",
                "level", "component", "animation", "game_object"} and not baseline.new_source_declarations
                and baseline.scope != "active_editor_file"):
            route = "dcc_execute"
            live_execution_requested = True
    return RequestLanguageContract(
        normalized_goal=str(semantic.get("normalized_goal") or baseline.normalized_goal),
        action=action,
        route_hint=route,
        artifact=str(semantic.get("artifact") or baseline.artifact),
        object_kind=semantic_object_kind,
        target_references=targets,
        new_source_declarations=baseline.new_source_declarations,
        host=semantic_host,
        scope=str(semantic.get("scope") or baseline.scope),
        mutation_requested=mutation_requested,
        live_execution_requested=live_execution_requested,
        workflow_requested=workflow_requested,
        read_only_requested=read_only_requested,
        constraints=tuple(dict.fromkeys([*baseline.constraints, *(str(value) for value in semantic.get("constraints") or [])])),
        ambiguity_reasons=tuple(str(value) for value in semantic.get("ambiguity_reasons") or []),
        confidence=confidence,
        source="semantic",
        original_prompt=baseline.original_prompt,
        requirement_roles=tuple((semantic.get("roles") or {}).items()) if isinstance(semantic.get("roles"), dict) else (),
    )


def semantic_response_timeout(route, local_seconds: int = 5) -> int:
    """Allow cloud startup and reasoning within the caller's overall deadline."""
    return 60 if getattr(route, "cloud_active", False) else local_seconds


def resolve_request_language_semantics(prompt: str, evidence: dict[str, Any]) -> dict[str, Any] | None:
    """Interpret wording without requiring the model to re-emit known evidence."""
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
        from .request_evidence import request_evidence
        units = request_evidence(prompt).units
        # Long behavior requests need interpretation, not a copy of every field.
        # The merge retains original constraints and references independently.
        baseline = evidence.get("deterministic_baseline") or {}
        response_format = "json"
        options = build_semantic_understanding_options()
        from tech_connector.services.llm_router_service import current_llm_provider_route
        route = current_llm_provider_route()
        timeout = semantic_response_timeout(route)
        indexed = {}
        if len(units) >= 3 and baseline.get("confidence", 0) >= 0.9 and baseline.get("action") != "respond":
            # Only the interpretations cross back. TC already owns the lossless
            # source, reference binding, permission checks and requirement IDs.
            indexed = {f"c{i}": text for i, text in enumerate(units, 1)}
            roles = {
                "background": "observed problem, motivation or symptoms",
                "requested_action": "the user's primary instruction to the agent",
                "input_format": "data structure, fields, types or argument definitions",
                "initial_state": "facts or effects that already hold before processing",
                "decision_rule": "general eligibility, filtering or calculation",
                "ordering": "sorting, ranking, sequencing or tie breaking",
                "exception": "conditional branch, special case or fallback",
                "invariant": "a prohibition or property that must remain true",
                "state_change": "new effects of a step",
                "result": "required return value or output format",
                "verification": "evidence to collect or checks to run",
                "permission": "authorization boundary or approval requirement",
            }
            labels = {key: {"type": "string", "enum": list(roles)} for key in indexed}
            fields = {"action": {"type": "string", "enum": evidence["allowed_actions"]},
                      "roles": {"type": "object", "properties": labels, "required": list(labels),
                                "additionalProperties": False},
                      "read_only_requested": {"type": "boolean"}}
            response_format = {"type": "object", "required": list(fields),
                               "additionalProperties": False, "properties": fields}
            packet = {"request": prompt, "units": indexed, "actions": evidence["allowed_actions"],
                      "roles": roles, "context": evidence.get("conversation_context", {})}
            system = (
                "Interpret the request as a whole. Choose the governing action and classify the "
                "primary role of every source unit in context. Distinguish prior state from changes, "
                "data format from operations, and output requirements from commands. "
                "read_only_requested means the user wants no edits performed. "
                "Return JSON with action, roles keyed by unit ID, and read_only_requested."
            )
            options["num_predict"] = max(options.get("num_predict", 0), 64 + 16 * len(units))
            timeout = max(60, 20 + options["num_predict"] // 6)
            if route and route.provider == "llamacpp":
                from tech_connector.services.llama_cpp_service import planning_call_timeout
                timeout = planning_call_timeout(route.model, system, json.dumps(packet, default=str),
                                                options["num_predict"], 300)
        raw = generate_llm_response(
            model=semantic_intent_model(),
            prompt=json.dumps(packet, default=str),
            system=system,
            response_format=response_format,
            options=options,
            timeout=timeout,
        ).strip()
        parsed = json.loads(raw)
        if indexed:
            if (not isinstance(parsed, dict) or set(parsed) != set(fields)
                    or parsed["action"] not in evidence["allowed_actions"]
                    or type(parsed["read_only_requested"]) is not bool
                    or not isinstance(parsed["roles"], dict) or set(parsed["roles"]) != set(indexed)
                    or any(role not in roles for role in parsed["roles"].values())):
                return None
            parsed["roles"] = request_evidence(prompt).reconcile_roles(parsed["roles"])
            # Preserve the distinct roles. A description of the prior state
            # or input format is not a command to reproduce it as an effect.
            parsed["constraints"] = [text for key, text in indexed.items()
                                     if parsed["roles"][key] in {"invariant", "permission", "exception"}]
        return dict(parsed) if isinstance(parsed, dict) else None
    except Exception:
        return None
