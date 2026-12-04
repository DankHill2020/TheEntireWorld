from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping

from tech_connector.services.capability_function_loop_service import FunctionCallSpec

from .registry import CanonicalCapabilityRegistry
from .semantic_ir import CapabilityProgram, CapabilityStep
from .spec import CapabilitySpec


_REFERENCE = re.compile(r"^\$steps\.([A-Za-z0-9_.-]+)\.([A-Za-z0-9_.-]+)$")


class CapabilityCompileError(ValueError):
    pass


@dataclass(frozen=True)
class CompiledCapabilityPlan:
    program_id: str
    fingerprint: str
    ordered_steps: tuple[CapabilityStep, ...]
    calls: tuple[FunctionCallSpec, ...]
    specs: tuple[CapabilitySpec, ...]
    metadata: Mapping[str, Any]


class CapabilityProgramCompiler:
    def __init__(self, registry: CanonicalCapabilityRegistry) -> None:
        self.registry = registry

    def compile(self, program: CapabilityProgram | Mapping[str, Any]) -> CompiledCapabilityPlan:
        if not isinstance(program, CapabilityProgram):
            program = CapabilityProgram.from_dict(program)
        ordered = self._topological_order(program.steps)
        specs: list[CapabilitySpec] = []
        calls: list[FunctionCallSpec] = []
        produced: dict[str, set[str]] = {}
        for step in ordered:
            spec = self.registry.get(step.capability_id)
            if spec is None:
                raise CapabilityCompileError(f"Unknown capability: {step.capability_id}")
            missing_dependencies = [
                dependency for dependency in spec.dependencies
                if not dependency.optional and self.registry.get(dependency.capability_id, dependency.version) is None
            ]
            if missing_dependencies:
                formatted = [f"{item.capability_id} {item.version}" for item in missing_dependencies]
                raise CapabilityCompileError(f"Unsatisfied dependencies for {spec.id}: {formatted}")
            self._validate_arguments(step, spec, produced)
            specs.append(spec)
            calls.append(FunctionCallSpec(
                capability_id=spec.id,
                kwargs=dict(step.arguments),
                mutating=spec.mutating,
                requires_approval=bool(spec.permissions or spec.mutating),
                validation=list(spec.validators),
            ))
            produced[step.id] = {port.name for port in spec.outputs}
        return CompiledCapabilityPlan(
            program.id, program.fingerprint, ordered, tuple(calls), tuple(specs), dict(program.metadata)
        )

    @staticmethod
    def _topological_order(steps: tuple[CapabilityStep, ...]) -> tuple[CapabilityStep, ...]:
        by_id = {step.id: step for step in steps}
        if len(by_id) != len(steps):
            raise CapabilityCompileError("Step ids must be unique.")
        pending = {step.id: set(step.depends_on) for step in steps}
        for step_id, dependencies in pending.items():
            missing = dependencies - by_id.keys()
            if missing:
                raise CapabilityCompileError(f"Step {step_id} depends on missing steps: {sorted(missing)}")
        ordered: list[CapabilityStep] = []
        while pending:
            ready = sorted(step_id for step_id, dependencies in pending.items() if not dependencies)
            if not ready:
                raise CapabilityCompileError("Capability program contains a dependency cycle.")
            for step_id in ready:
                ordered.append(by_id[step_id])
                pending.pop(step_id)
                for dependencies in pending.values():
                    dependencies.discard(step_id)
        return tuple(ordered)

    @staticmethod
    def _validate_arguments(step: CapabilityStep, spec: CapabilitySpec, produced: dict[str, set[str]]) -> None:
        allowed = {port.name: port for port in spec.inputs}
        unknown = set(step.arguments) - set(allowed)
        if unknown:
            raise CapabilityCompileError(f"Unknown inputs for {spec.id}: {sorted(unknown)}")
        missing = [port.name for port in spec.inputs if port.required and port.default is None and port.name not in step.arguments]
        if missing:
            raise CapabilityCompileError(f"Missing required inputs for {spec.id}: {missing}")
        for value in step.arguments.values():
            if isinstance(value, str) and (match := _REFERENCE.fullmatch(value)):
                source_step, output = match.groups()
                if source_step not in produced or output not in produced[source_step]:
                    raise CapabilityCompileError(f"Unresolved output reference: {value}")
