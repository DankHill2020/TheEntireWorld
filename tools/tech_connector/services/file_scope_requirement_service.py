"""Exact file-only directives and conservative plan role normalization."""
from __future__ import annotations
import re
from typing import Any, Mapping


def references_active_editor_file(text: str) -> bool:
    """Return whether the request explicitly locks work to the open editor file."""

    return bool(re.search(
        r"\b(?:this\s+|(?:(?:the|our|my)\s+)?(?:(?:current|active|open|selected|highlighted)\s+){1,3})"
        r"(?:(?:code|source|editor)\s+)?"
        r"(?:file|script|module|buffer|tab)\b|"
        r"\b(?:this\s+|(?:(?:the|our|my)\s+)?(?:(?:current|active|open|selected)\s+){1,3})editor\b|"
        r"\bin\s+(?:this\s+|(?:(?:the|our|my)\s+)?(?:(?:current|active|open|selected)\s+){1,3})"
        r"(?:(?:code|source|editor)\s+)?(?:file|script|module|buffer|tab)\b",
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

    value = " ".join(str(text or "").split())
    if not active_path or not references_active_editor_context(value):
        return False
    mutation = bool(re.search(
        r"\b(?:add|change|clean\s+up|comment|convert|create|createa|delete|extract|fix|guard|"
        r"handle|implement|inline|insert|make|modify|move|optimi[sz]e|patch|"
        r"refactor|remove|rename|repair|replace|rewrite|update|wrap|write)\b|"
        r"\b(?:add|apply)\s+(?:logging|type\s+hints?|annotations?)\b|"
        r"\b(?:i|we)\s+(?:need|want|require|would\s+like)\b"
        r"[^.!?\n]{0,80}\b(?:new\s+)?(?:function|method|class|helper)\b",
        value,
        flags=re.IGNORECASE,
    ))
    code_subject = bool(re.search(
        r"\b(?:async|annotation|bug|call|callable|class|code|docstring|error|"
        r"exception|function|handler|helper|import|line|logging|method|module|none|"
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


def is_file_scope_requirement(text: str) -> bool:
    """Identify a file-target directive with no executable behavior clause."""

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
