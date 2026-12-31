from __future__ import annotations

"""Configuration-first workflow composition; never generates placeholder source."""

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from .compiler import CapabilityCompileError, CapabilityProgramCompiler, CompiledCapabilityPlan
from .registry import CanonicalCapabilityRegistry
from .semantic_ir import CapabilityProgram, CapabilityStep


class CapabilityConfigurationComposer:
    def __init__(self, registry: CanonicalCapabilityRegistry) -> None:
        self.registry = registry
        self.compiler = CapabilityProgramCompiler(registry)

    def compose(self, workflow_id: str, steps: Iterable[Mapping[str, Any]]) -> CapabilityProgram:
        from ..execution_conditions import has_conditions

        resolved: list[CapabilityStep] = []
        for index, item in enumerate(steps, start=1):
            if has_conditions(dict(item)):
                raise CapabilityCompileError("Conditional steps must retain their reviewed condition.")
            capability_id = str(item.get("capability_id") or "").strip()
            if not capability_id:
                query = str(item.get("capability") or item.get("name") or "").strip()
                matches = self.registry.search(query, limit=10) if query else []
                exact = [match for match in matches if match.id == query or match.name.lower() == query.lower()]
                candidates = exact or matches
                if len(candidates) != 1:
                    raise CapabilityCompileError(
                        f"Capability {query!r} resolved to {len(candidates)} candidates; choose an exact capability id."
                    )
                capability_id = candidates[0].id
            resolved.append(CapabilityStep(
                id=str(item.get("id") or f"step_{index}"), capability_id=capability_id,
                arguments=dict(item.get("arguments") or item.get("inputs") or {}),
                depends_on=tuple(item.get("depends_on") or ()), when=str(item.get("when", "")),
            ))
        return CapabilityProgram(id=workflow_id, steps=tuple(resolved))

    def compile(self, workflow_id: str, steps: Iterable[Mapping[str, Any]]) -> CompiledCapabilityPlan:
        return self.compiler.compile(self.compose(workflow_id, steps))

    @staticmethod
    def save(program: CapabilityProgram, destination: str | Path) -> Path:
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        from dataclasses import asdict
        destination.write_text(json.dumps(asdict(program), indent=2, sort_keys=True), encoding="utf-8")
        return destination
