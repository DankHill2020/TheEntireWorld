from __future__ import annotations

"""Phrase-aware target entity extraction for project and DCC requests.

Explicit filenames, paths, symbols, quoted names, and scoped conversational
references remain intact instead of being flattened into generic search tokens.
"""

from dataclasses import asdict, dataclass, field
from pathlib import Path
import re
from typing import Any

from reasoning_runtime.reasoning import target_entity_service as _runtime


@dataclass(frozen=True)
class TargetEntity:
    value: str
    kind: str
    confidence: float
    explicit: bool = True
    source: str = "prompt"
    normalized: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Keep legacy imports and pickle identities stable. The runtime owns the grammar.
_FILE_EXTENSIONS = _runtime._FILE_EXTENSIONS
_MEMBER_TYPES = _runtime._MEMBER_TYPES
_BEHAVIOR_VERBS = _runtime._BEHAVIOR_VERBS
_SCOPED_MEMBER_RE = _runtime._SCOPED_MEMBER_RE
_SCOPED_MEMBER_EXISTENCE_RE = _runtime._SCOPED_MEMBER_EXISTENCE_RE
_SCOPED_MEMBER_GUIDANCE_RE = _runtime._SCOPED_MEMBER_GUIDANCE_RE
_DEICTIC_FILE_RE = _runtime._DEICTIC_FILE_RE
_normalize = _runtime._normalize
_infer_container_type = _runtime._infer_container_type
_clean_container_query = _runtime._clean_container_query


def extract_target_entities(prompt: str) -> list[TargetEntity]:
    # This older entry point requires an explicit module qualifier.
    return [
        TargetEntity(**vars(entity))
        for entity in _runtime._extract_target_entities(prompt, direct_modules=False)
    ]


def primary_target_entity(prompt: str) -> TargetEntity | None:
    entities = extract_target_entities(prompt)
    return entities[0] if entities else None


def render_target_entities(entities: list[TargetEntity] | list[dict[str, Any]]) -> str:
    if not entities:
        return "Explicit target entities: none"
    lines = ["Explicit target entities:"]
    for raw in entities:
        item = raw if isinstance(raw, TargetEntity) else TargetEntity(**dict(raw))
        lines.append(f"- {item.kind}: {item.value} confidence={item.confidence:.3f}")
    return "\n".join(lines)


@dataclass(frozen=True)
class ScopedMemberQuery:
    original_text: str
    member_type: str
    container_type: str
    container_query: str
    behavior_verb: str
    behavior_object: str
    behavior_description: str
    reference_kind: str = "explicit_description"
    confidence: float = 0.9

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_scoped_member_query(text: str) -> ScopedMemberQuery | None:
    member = _runtime.parse_scoped_member_query(text)
    return ScopedMemberQuery(**vars(member)) if member is not None else None


def contains_conversation_file_reference(text: str) -> bool:
    return _runtime.contains_conversation_file_reference(text)
