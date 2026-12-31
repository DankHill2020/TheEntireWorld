"""Exact file-only directives and conservative plan role normalization."""
from __future__ import annotations
import re
import keyword
from typing import Any, Mapping


def references_active_editor_file(text: str) -> bool:
    """Return whether the request explicitly locks work to the open editor file."""

    return bool(re.search(
        r"\b(?:this\s+|(?:(?:the|our|my)\s+)?(?:(?:current|active|open|selected|highlighted)\s+){1,3})"
        r"(?:(?:code|source|editor|python|javascript|typescript|c\+\+|c\#|csharp|lua|hlsl)\s+){0,2}"
        r"(?:file|script|module|buffer|tab)\b|"
        r"\b(?:this\s+|(?:(?:the|our|my)\s+)?(?:(?:current|active|open|selected)\s+){1,3})editor\b",
        str(text or ""),
        flags=re.IGNORECASE,
    ))


def references_active_editor_context(text: str) -> bool:
    """Return whether a prompt points at the submitted editor snapshot."""

    value = str(text or "")
    if references_active_editor_file(value):
        return True
    return bool(re.search(
        r"\b(?:this\s+|(?:(?:the|our|my)\s+)?(?:(?:current|active|open|selected|highlighted)\s+){1,3})"
        r"(?:code|selection|text|lines?|block|function|method|callable|class|"
        r"imports?|docstring|statement|expression|handler|helper|call|async)\b|"
        r"\b(?:function|method|class|line|code|statement|call|symbol)\s+"
        r"(?:at|under)\s+the\s+cursor\b|"
        r"\b(?:here|highlighted|selected)\b",
        value,
        flags=re.IGNORECASE,
    ))


def is_context_bound_code_edit_request(text: str, *, active_path: str = "") -> bool:
    """Identify a mutation whose write target is the active editor snapshot."""

    return bool(active_path) and requests_editor_edit(text)


def requests_editor_edit(text: str) -> bool:
    """Recognize the requested destination independently of whether it is available."""
    value = " ".join(str(text or "").split())
    if not references_active_editor_context(value):
        return False
    source_subject = references_active_editor_file(value) or re.search(
        r"\b(?:this|current|selected|highlighted|active)\s+(?:code|function|method|class|"
        r"script|docstring|block|statement|expression)\b|\b(?:function|method|class|code)\s+(?:at|under)\s+the\s+cursor\b",
        value, re.I)
    if not source_subject and references_live_graph_destination(value):
        return False
    if (not source_subject and re.search(
            r"\b(?:this|these|that|current|selected|active)\s+(?:blueprints?|rigs?|scene|level|"
            r"materials?|nodes?|meshes?|actors?|objects?|controls?)\b", value, re.I)):
        return False
    # A verb inside the thing being explained is not an instruction to do it.
    if re.match(r"^(?:in\s+[^,]{1,100},\s*)?(?:please\s+)?(?:explain\b|review\b|inspect\b|"
                r"find\b|locate\b|analy[sz]e\b|show\s+me\s+how|tell\s+me\s+how|"
                r"how\s+(?:do|would|should|can)\s+i|why\b)", value, re.I):
        if not re.search(r"\b(?:then|and)\s+(?:apply|change|edit|fix|implement|modify|write|add|create|remove|rename)\b", value, re.I):
            return False
    from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose

    affirmative = _affirmative_action_prose(value)
    mutation = bool(re.search(
        r"\b(?:add|change|clean\s+up|comment|convert|create|createa|delete|edit|extract|fix|guard|"
        r"handle|implement|inline|insert|make|modify|move|optimi[sz]e|patch|"
        r"refactor|remove|rename|repair|replace|rewrite|update|wrap|write)\b|"
        r"\b(?:add|apply)\s+(?:logging|type\s+hints?|annotations?)\b|"
        r"\b(?:i|we)\s+(?:need|want|require|would\s+like)\b"
        r"[^.!?\n]{0,80}\b(?:new\s+)?(?:function|method|class|helper)\b",
        affirmative,
        flags=re.IGNORECASE,
    ))
    code_subject = bool(re.search(
        r"\b(?:async|annotation|bug|call|callable|class|code|docstring|error|"
        r"exception|file|function|handler|helper|import|line|logging|method|module|none|"
        r"null|parser|script|selection|statement|test|traceback|type\s+hint|"
        r"warning|block)\b",
        value,
        flags=re.IGNORECASE,
    ))
    if not (mutation and code_subject):
        return False
    creative_subject = bool(re.search(
        r"\b(?:actors?|assets?|blueprints?|controls?|materials?|meshes?|nodes?|"
        r"objects?|rigs?|scenes?)\b",
        value,
        flags=re.IGNORECASE,
    ))
    explicit_source_surface = bool(re.search(
        r"\b(?:file|script|module|function|method|class|code|source|imports?|"
        r"docstring|tests?)\b",
        value,
        flags=re.IGNORECASE,
    ))
    return not creative_subject or explicit_source_surface


_DECLARATION = re.compile(
    r"\b(?:add|createa?|define|implement|introduce|write|declare|"
    r"(?:i|we)\s+(?:need|want|require|would\s+like)|i['’]d\s+like)\s+"
    r"(?:(?:a|an|one|the|to|new|public|private|static|async|top-level)\s+){0,7}"
    r"(?P<kind>function|method|class|callable)\s+"
    r"(?:(?P<marker>named|called)\s+)?"
    r"(?P<quote>[`'\"]?)(?P<name>[A-Za-z_]\w*)(?P=quote)(?!\w|\.[A-Za-z_])",
    re.I,
)
_NOT_IDENTIFIER = {"to", "that", "which", "for", "in", "with", "using", "is", "as", "named", "called", "definition", "stub"}


def references_live_graph_destination(text: str) -> bool:
    """Recognize a host graph as the operation's destination, not Python source."""
    return bool(re.search(
        r"\b(?:in|on|to|inside)\s+(?:(?:a|an|the|this|that|my|our|selected|active|current|unreal)\s+){0,4}"
        r"(?:blueprint|control\s+rig|node\s+graph)\b", text, re.I))


def requests_source_explanation(text: str) -> bool:
    """Read the outer request, not hypothetical work mentioned inside it."""
    return bool(re.match(r"\s*(?:in\s+[^,]{1,100},\s*)?(?:please\s+)?(?:explain\b|show\s+me\s+how|"
                         r"tell\s+me\s+how|how\s+(?:do|would|should|can)\s+i|why\b)", text, re.I)
                and not re.search(r"\b(?:then|and)\s+(?:apply|change|edit|fix|implement|modify|write)\b", text, re.I))


def requested_new_source_declarations(text: str) -> tuple[tuple[str, str], ...]:
    """Read output declarations, not dependencies, lookup targets or quoted examples."""
    from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose

    value = re.sub(r"```.*?```", lambda match: " " * len(match[0]), str(text or ""), flags=re.S)
    if requests_source_explanation(value):
        return ()
    if not references_active_editor_file(value) and references_live_graph_destination(value):
        return ()
    # Use the unquoted prose to authenticate the action verb, but retain the
    # literal spelling from the original capture (including camelCase).
    prose = _affirmative_action_prose(value)
    return tuple(dict.fromkeys(
        (match["kind"].lower().replace("callable", "function"), match["name"])
        for match in _DECLARATION.finditer(value)
        if prose[match.start():match.start("kind")].strip()
        and match["name"].casefold() not in _NOT_IDENTIFIER
        and not keyword.iskeyword(match["name"])
    ))


def is_file_scope_requirement(text: str) -> bool:
    """Identify a file-target directive with no executable behavior clause."""

    from .explicit_edit_scope_service import declaration_scope_only
    if declaration_scope_only(text):
        return True
    if references_active_editor_file(text) and not re.search(
        r"[,;.!?]|\b(?:add|create|define|implement|write|fix|change|update)\b",
        text,
        flags=re.IGNORECASE,
    ):
        # Context resolvers may split requests such as
        # "in the current file, write a function ..." at the comma. The first
        # clause constrains the target; it is not executable module behavior.
        return True
    if re.fullmatch(
        r"\s*(?:modify|edit|change|touch)\s+only\s+"
        r"(?:(?:those|these|the\s+(?:named|listed|specified|requested))\s+)?"
        r"(?:files|modules|paths)\s*",
        text,
        flags=re.IGNORECASE,
    ):
        return True
    text = re.sub(r"^\s*[\w -]{3,80}?\s+(?:is|are)\s+(?:busted|broken|wonky)\s+(?:(?:can\s+(?:u|you)|please|pls)\s+)?(?=(?:fix|edit|repair)\s)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+(?:please|pls)\s*$", "", text, flags=re.IGNORECASE)
    # Trailing 'only' limits paths; it does not turn the scope sentence into behavior.
    text = re.sub(r"\s+only\s*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r",\s+and\s+", ", ", text, flags=re.IGNORECASE)
    file_list = r"(?:[\w./\\-]+\.py\s*(?:(?:,|and|&|\+)\s*)?)+"
    if re.fullmatch(
        r"\s*(?:fix|edit|modify|update|repair|clean\s+up|tidy|refactor)\s+(?:only\s+)?"
        + file_list + r"\s*",
        text,
        flags=re.IGNORECASE,
    ):
        return True
    if re.fullmatch(r"\s*(?:do\s+not|never)\s+(?:change|edit|modify|touch)\s+" + file_list.replace("and|&", "and|or|&") + r"\s*", text, flags=re.IGNORECASE):
        return True
    umbrella = re.fullmatch(
        r"\s*(?:fix|edit|modify|update|repair|clean\s+up|tidy|refactor)\s+(?:the\s+)?"
        r"(?P<subject>[\w /-]{3,120}?)\s+(?:across|in)\s+" + file_list + r"\s*",
        text,
        flags=re.IGNORECASE,
    )
    if not umbrella:
        return False
    # An umbrella scope sentence is not a second executable operation. Keep
    # actual behavior clauses on the callable owners instead.
    return not re.search(
        r"\b(?:to|by|that|which|when|while|must|should|return|raise|reject|delete|remove|sort|validate)\b",
        umbrella.group("subject"),
        flags=re.IGNORECASE,
    )



def canonical_requirement_role(row: Mapping[str, Any]) -> str:
    """Normalize a scope synonym only when the original clause is purely file scope."""
    text=str(row.get('text') or '').strip().rstrip('.!?')
    if re.fullmatch(r'(?i)(?:hey[, ]+)?(?:can\s+(?:you|u)\s+)?(?:please\s+)?(?:fix|repair|help\s+with)\s+(?:this|the)\s+(?:(?:game|asset|dev|project)\s+)?(?:pipeline|code|thing|stuff)(?:\s+thing)?',text):
        return 'structure'

    if re.fullmatch(r'(?i)(?:(?:please|pls)\s+)?(?:keep|preserve)\s+(?:the\s+)?(?:other|unrelated|existing)\s+(?:stuff|behavior|behaviour|functionality)\s+(?:working|unchanged|intact)',text):
        return 'quality'
    if re.fullmatch(r'(?i)(?:In\s+[A-Za-z_][A-Za-z0-9_./\\-]*\.py\s+)?(?:keep|retain|preserve)\s+(?:the\s+)?public\s+(?:APIs|signatures|interfaces)',text):return 'quality'
    role=str(row.get('semantic_role') or 'behavior').casefold()
    return 'structure' if is_file_scope_requirement(str(row.get('text') or '')) else role
