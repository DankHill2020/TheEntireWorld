from __future__ import annotations

from pathlib import Path
from dataclasses import replace
from typing import Any, Callable, Mapping

from .compiler import CapabilityProgramCompiler, CompiledCapabilityPlan
from .promotion import CapabilityPromotionLedger
from .registry import CanonicalCapabilityRegistry
from .runtime import CapabilityExecutionReceipt, CapabilityRuntime
from .semantic_ir import CapabilityProgram
from .bootstrap import CatalogBootstrapReport, bootstrap_existing_catalogs
from .experience import CapabilityExperienceCard, build_experience_card, validate_target_lock
from .timeline import CapabilityTimeline
from .discovery import CapabilityDiscoveryService, CapabilitySuggestion
from .health import capability_health


class CapabilityPlatform:
    """Small public facade shared by editor prompts, DCC bridges, engine, and API."""

    def __init__(self, state_directory: str | Path) -> None:
        state_directory = Path(state_directory)
        self.registry = CanonicalCapabilityRegistry(state_directory / "capabilities-v2.sqlite3")
        self.compiler = CapabilityProgramCompiler(self.registry)
        self.runtime = CapabilityRuntime()
        self.promotions = CapabilityPromotionLedger(state_directory / "capability-promotions.json")
        self.timeline = CapabilityTimeline(state_directory / "capability-timeline.json")
        self.discovery = CapabilityDiscoveryService(self.registry)

    def bind(self, capability_id: str, function: Callable[..., Any]) -> None:
        self.runtime.bind(capability_id, function)

    def bind_precondition(self, name: str, function: Callable[[Mapping[str, Any]], Any]) -> None:
        self.runtime.bind_precondition(name, function)

    def bind_validator(self, name: str, function: Callable[[Mapping[str, Any]], Any]) -> None:
        self.runtime.bind_validator(name, function)

    def compile(self, program: CapabilityProgram | Mapping[str, Any]) -> CompiledCapabilityPlan:
        return self.compiler.compile(program)

    def execute(
        self, program: CapabilityProgram | Mapping[str, Any], *, approval_granted: bool = False,
        context: Mapping[str, Any] | None = None, record_timeline: bool = True,
        progress: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> CapabilityExecutionReceipt:
        plan = self.compile(program)
        card = build_experience_card(plan, context=context)
        current_target = dict((context or {}).get("target") or {})
        expected_lock = str(plan.metadata.get("target_lock") or card.target_lock)
        if "reviewed_contract" in plan.metadata and plan.metadata["reviewed_contract"] != plan.contract_digest:
            receipt = CapabilityExecutionReceipt(
                plan.program_id, plan.fingerprint, "contract_changed",
                ({"ok": False, "error": "A tool definition changed after preview. Review the new plan."},), 0,
            )
        elif expected_lock and not validate_target_lock(expected_lock, current_target):
            receipt = CapabilityExecutionReceipt(
                plan.program_id, plan.fingerprint, "target_changed",
                ({"ok": False, "error": "The active target changed after preview; review again before applying."},), 0,
            )
        else:
            receipt = self.runtime.execute(
                plan, approval_granted=approval_granted, progress=progress
            )
        if record_timeline:
            try:
                self.timeline.append({
                    "program_id": plan.program_id, "fingerprint": plan.fingerprint,
                    "status": receipt.status, "experience": card.to_dict(), "receipt": receipt.to_dict(),
                })
            except Exception as exc:
                # An observer error cannot erase the operation or cause a write to be replayed.
                receipt = replace(receipt, timeline_warning=f"Could not record activity ({type(exc).__name__}).")
        return receipt

    def preview(
        self, program: CapabilityProgram | Mapping[str, Any], *, context: Mapping[str, Any] | None = None
    ) -> CapabilityExperienceCard:
        card = build_experience_card(self.compile(program), context=context)
        self.timeline.append({
            "program_id": card.program_id, "fingerprint": card.fingerprint,
            "status": "previewed", "experience": card.to_dict(),
        })
        return card

    def bootstrap_existing_catalogs(self, *, include_native: bool = True, hosts: tuple[str, ...] | None = None) -> CatalogBootstrapReport:
        return bootstrap_existing_catalogs(self.registry, include_native=include_native, hosts=hosts)

    def suggest(self, query: str, *, host: str = "", limit: int = 20) -> list[CapabilitySuggestion]:
        return self.discovery.suggest(query, host=host, limit=limit)

    def health(self, *, sample_limit: int = 500) -> dict[str, Any]:
        return capability_health(self.registry, self.timeline, sample_limit=sample_limit)
