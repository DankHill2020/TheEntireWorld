from __future__ import annotations

"""Presentation-ready context, preview, safety, and trust contract."""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from typing import Any, Mapping

from .compiler import CompiledCapabilityPlan


@dataclass(frozen=True)
class ContextChip:
    kind: str
    label: str
    value: str
    confidence: float
    locked: bool = False


@dataclass(frozen=True)
class CapabilityExperienceCard:
    program_id: str
    fingerprint: str
    headline: str
    context_chips: tuple[ContextChip, ...]
    steps: tuple[dict[str, Any], ...]
    effects: tuple[str, ...]
    permissions: tuple[str, ...]
    requires_approval: bool
    target_lock: str
    trust: str
    apply_label: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def target_lock_fingerprint(target: Mapping[str, Any]) -> str:
    normalized = {key: target[key] for key in sorted(target) if target[key] not in (None, "", [], {})}
    if not normalized:
        return ""
    encoded = json.dumps(normalized, sort_keys=True, separators=(",", ":"), default=str)
    return sha256(encoded.encode("utf-8")).hexdigest()


def build_experience_card(
    plan: CompiledCapabilityPlan,
    *,
    context: Mapping[str, Any] | None = None,
) -> CapabilityExperienceCard:
    context = dict(context or {})
    chips: list[ContextChip] = []
    chip_fields = (
        ("application", "App"), ("project", "Project"), ("file", "File"),
        ("symbol", "Function"), ("selection", "Selection"), ("scene_object", "Object"),
    )
    confidence = dict(context.get("confidence") or {})
    target = dict(context.get("target") or {})
    for key, label in chip_fields:
        value = str(context.get(key) or target.get(key) or "").strip()
        if value:
            chips.append(ContextChip(
                key, label, value, float(confidence.get(key, context.get("overall_confidence", 1.0))),
                locked=key in target,
            ))
    effects = tuple(sorted({effect for spec in plan.specs for effect in spec.effects}))
    permissions = tuple(sorted({permission for spec in plan.specs for permission in spec.permissions}))
    trust_sources = {spec.provenance.source for spec in plan.specs}
    trust = "verified_internal" if trust_sources <= {"internal", "native_operation_catalog", "dcc_operation_registry"} else "signed_external"
    steps = tuple({
        "id": step.id,
        "capability_id": spec.id,
        "label": spec.name,
        "description": spec.description,
        "mutating": spec.mutating,
        "host": next(iter(spec.compatibility.hosts), "*"),
    } for step, spec in zip(plan.ordered_steps, plan.specs))
    requires_approval = bool(permissions or any(spec.mutating for spec in plan.specs))
    return CapabilityExperienceCard(
        program_id=plan.program_id, fingerprint=plan.fingerprint,
        headline=(steps[0]["label"] if len(steps) == 1 else f"{len(steps)} coordinated actions"),
        context_chips=tuple(chips), steps=steps, effects=effects, permissions=permissions,
        requires_approval=requires_approval, target_lock=target_lock_fingerprint(target),
        trust=trust, apply_label=("Review & Apply" if requires_approval else "Run Now"),
    )


def validate_target_lock(expected: str, current_target: Mapping[str, Any]) -> bool:
    return not expected or expected == target_lock_fingerprint(current_target)
