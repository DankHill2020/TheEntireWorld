from __future__ import annotations

from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from typing import Any, Mapping


@dataclass(frozen=True)
class SemanticSymbolRef:
    language: str
    module: str = ""
    symbol: str = ""
    file: str = ""
    declaration_kind: str = "function"


@dataclass(frozen=True)
class CapabilityStep:
    id: str
    capability_id: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    depends_on: tuple[str, ...] = ()
    when: str = ""


@dataclass(frozen=True)
class CapabilityProgram:
    id: str
    steps: tuple[CapabilityStep, ...]
    inputs: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)
    schema: str = "tech_connector.capability_program.v1"

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CapabilityProgram":
        from ..execution_conditions import has_conditions

        if has_conditions(dict(payload)):
            raise ValueError("Conditional action graphs require a reviewed condition before conversion.")
        return cls(
            id=str(payload.get("id") or "anonymous"),
            steps=tuple(CapabilityStep(
                id=str(item["id"]), capability_id=str(item["capability_id"]),
                arguments=dict(item.get("arguments") or {}),
                depends_on=tuple(item.get("depends_on") or ()), when=str(item.get("when", "")),
            ) for item in payload.get("steps", ())),
            inputs=dict(payload.get("inputs") or {}), metadata=dict(payload.get("metadata") or {}),
        )

    @property
    def fingerprint(self) -> str:
        encoded = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"), default=str)
        return sha256(encoded.encode("utf-8")).hexdigest()
