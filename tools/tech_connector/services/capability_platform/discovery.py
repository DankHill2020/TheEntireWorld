from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any

from .registry import CanonicalCapabilityRegistry
from .spec import CapabilitySpec


@dataclass(frozen=True)
class CapabilitySuggestion:
    capability_id: str
    name: str
    description: str
    score: float
    host: str
    mutating: bool
    requires_approval: bool
    trust: str
    creator_id: str
    version: str
    matched: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CapabilityDiscoveryService:
    def __init__(self, registry: CanonicalCapabilityRegistry) -> None:
        self.registry = registry

    def suggest(self, query: str, *, host: str = "", limit: int = 20) -> list[CapabilitySuggestion]:
        tokens = tuple(dict.fromkeys(re.findall(r"[a-z0-9]+", str(query).lower())))
        if not tokens:
            candidates = self.registry.search("", limit=max(50, limit * 5))
        else:
            by_key: dict[tuple[str, str], CapabilitySpec] = {}
            for token in tokens:
                for spec in self.registry.search(token, limit=250):
                    by_key[(spec.id, spec.version)] = spec
            candidates = list(by_key.values())
        ranked: list[CapabilitySuggestion] = []
        normalized_host = str(host).strip().lower()
        for spec in candidates:
            if spec.category == "indexed_symbol":
                from pathlib import Path
                from .registry import is_indexable_source
                source_path = Path(spec.entrypoint)
                # A legacy index may survive a checkout or contain a different project's files.
                if not spec.entrypoint or not is_indexable_source(source_path):
                    continue
                if self.registry.path.parent.parent.name == ".tech_connector":
                    root = self.registry.path.parents[2].resolve()
                    try:
                        resolved = (root / source_path).resolve()
                        if not resolved.is_relative_to(root) or not resolved.is_file():
                            continue
                    except (ValueError, RuntimeError, OSError):
                        continue
            haystack = " ".join((spec.id, spec.name, spec.description, *spec.tags)).lower()
            matched = tuple(token for token in tokens if token in haystack)
            if tokens and not matched:
                continue
            score = len(matched) / max(1, len(tokens))
            if query.lower().strip() in {spec.id.lower(), spec.name.lower()}:
                score += 1.0
            hosts = {item.lower() for item in spec.compatibility.hosts}
            if normalized_host and (normalized_host in hosts or "*" in hosts):
                score += 0.35
            elif normalized_host and hosts != {"*"}:
                score -= 0.25
            source = spec.provenance.source
            trust = (
                "review_required" if spec.category == "indexed_symbol"
                else "verified_internal"
                if source in {"internal", "native_operation_catalog", "dcc_operation_registry"}
                else "signed_external" if spec.provenance.source_digest else "review_required"
            )
            ranked.append(CapabilitySuggestion(
                capability_id=spec.id, name=spec.name, description=spec.description,
                score=round(score, 4), host=next(iter(spec.compatibility.hosts), "*"),
                mutating=spec.mutating, requires_approval=bool(spec.mutating or spec.permissions or spec.category == "indexed_symbol"),
                trust=trust, creator_id=spec.provenance.creator_id, version=spec.version,
                matched=matched,
            ))
        ranked.sort(key=lambda item: (-item.score, item.name.lower(), item.capability_id))
        return ranked[:max(1, min(int(limit), 100))]
