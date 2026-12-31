from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
import heapq
import math
import re
from typing import Any, Mapping

from tech_connector.services.capability_function_loop_service import FunctionCallSpec

from .registry import CanonicalCapabilityRegistry
from .semantic_ir import CapabilityProgram, CapabilityStep
from .spec import CapabilityPort, CapabilitySpec


_REFERENCE = re.compile(r"^\$steps\.([A-Za-z0-9_.-]+)\.([A-Za-z0-9_.-]+)$")


class CapabilityCompileError(ValueError):
    pass


def _references(value: Any):
    """Follow precisely the same containers and keys that the runtime resolves."""
    if isinstance(value, Mapping):
        for item in value.values():
            yield from _references(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _references(item)
    elif isinstance(value, str) and value.startswith("$steps."):
        match = _REFERENCE.fullmatch(value)
        if not match:
            raise CapabilityCompileError(f"Malformed output reference: {value}")
        yield match.groups()


_PORT_FAMILIES = {
    name: family
    for family, aliases in (
        ("number", ("number", "float", "double", "int", "integer")),
        ("boolean", ("boolean", "bool")),
        ("string", ("string", "str")),
        ("array", ("array", "list")),
        ("object", ("object", "dict", "mapping")),
    )
    for name in aliases
}


def check_port_value(port: CapabilityPort, value: Any) -> None:
    """Check portable primitives. Registered validators handle host-specific objects."""
    kind = _PORT_FAMILIES.get(port.type.lower())
    if value is None and not port.required:
        return
    if port.type.lower() in {"int", "integer"}:
        valid = type(value) is int
    elif kind == "number":
        valid = type(value) is int or (type(value) is float and math.isfinite(value))
    elif kind == "boolean":
        valid = type(value) is bool
    elif kind == "string":
        valid = isinstance(value, str)
    elif kind == "array":
        valid = isinstance(value, (tuple, list))
    elif kind == "object":
        valid = isinstance(value, Mapping)
    else:
        return
    if not valid:
        raise CapabilityCompileError(f"Port {port.name} requires {port.type}, got {type(value).__name__}.")


@dataclass(frozen=True)
class CompiledCapabilityPlan:
    program_id: str
    fingerprint: str
    ordered_steps: tuple[CapabilityStep, ...]
    calls: tuple[FunctionCallSpec, ...]
    specs: tuple[CapabilitySpec, ...]
    metadata: Mapping[str, Any]

    @property
    def contract_digest(self) -> str:
        """Pin the registered definitions in execution order, including effects and validators."""
        return sha256("".join(spec.digest for spec in self.specs).encode("ascii")).hexdigest()


class CapabilityProgramCompiler:
    def __init__(self, registry: CanonicalCapabilityRegistry) -> None:
        self.registry = registry

    def compile(self, program: CapabilityProgram | Mapping[str, Any]) -> CompiledCapabilityPlan:
        if not isinstance(program, CapabilityProgram):
            program = CapabilityProgram.from_dict(program)
        ordered = self._topological_order(program.steps)
        specs: list[CapabilitySpec] = []
        calls: list[FunctionCallSpec] = []
        produced: dict[str, dict[str, CapabilityPort]] = {}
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
            produced[step.id] = {port.name: port for port in spec.outputs}
        return CompiledCapabilityPlan(
            program.id, program.fingerprint, ordered, tuple(calls), tuple(specs), dict(program.metadata)
        )

    @staticmethod
    def _topological_order(steps: tuple[CapabilityStep, ...]) -> tuple[CapabilityStep, ...]:
        by_id = {step.id: step for step in steps}
        if len(by_id) != len(steps):
            raise CapabilityCompileError("Step ids must be unique.")
        if not steps or any(not step.id.strip() for step in steps):
            raise CapabilityCompileError("A program requires named steps.")
        position = {step.id: index for index, step in enumerate(steps)}
        followers = {step.id: [] for step in steps}
        unresolved = {}
        ready = []
        for step in steps:
            condition = str(step.when).strip()
            if condition.casefold() not in {"", "true", "false"} and not _REFERENCE.fullmatch(condition):
                raise CapabilityCompileError(f"Unsupported condition on {step.id}.")
            references = (parent for parent, _ in _references((step.arguments, condition)))
            dependencies = tuple(dict.fromkeys((*step.depends_on, *references)))
            missing = set(dependencies) - by_id.keys()
            if missing:
                raise CapabilityCompileError(f"Step {step.id} depends on missing steps: {sorted(missing)}")
            by_id[step.id] = replace(step, depends_on=dependencies, when=condition)
            unresolved[step.id] = len(dependencies)
            for parent in dependencies:
                followers[parent].append(step.id)
            if not dependencies:
                heapq.heappush(ready, position[step.id])
        # Reconsider newly ready steps immediately, preserving the author's order on ties.
        ordered: list[CapabilityStep] = []
        while ready:
            step_id = steps[heapq.heappop(ready)].id
            ordered.append(by_id[step_id])
            for child in followers[step_id]:
                unresolved[child] -= 1
                if not unresolved[child]:
                    heapq.heappush(ready, position[child])
        if len(ordered) != len(steps):
            raise CapabilityCompileError("Capability program contains a dependency cycle.")
        return tuple(ordered)

    @staticmethod
    def _validate_arguments(step: CapabilityStep, spec: CapabilitySpec, produced: dict[str, dict[str, CapabilityPort]]) -> None:
        allowed = {port.name: port for port in spec.inputs}
        unknown = set(step.arguments) - set(allowed)
        if unknown:
            raise CapabilityCompileError(f"Unknown inputs for {spec.id}: {sorted(unknown)}")
        missing = [port.name for port in spec.inputs if port.required and port.default is None and port.name not in step.arguments]
        if missing:
            raise CapabilityCompileError(f"Missing required inputs for {spec.id}: {missing}")
        for source, output in _references((step.arguments, step.when)):
            if output not in produced.get(source, ()):
                raise CapabilityCompileError(f"Unresolved output reference: $steps.{source}.{output}")
        # Refuse impossible edges before an earlier step can write. Dynamic outputs
        # are checked against their actual values immediately before each use.
        inputs = [(port, step.arguments.get(port.name, port.default)) for port in spec.inputs
                  if port.name in step.arguments or port.default is not None]
        if _REFERENCE.fullmatch(step.when):
            inputs.append((CapabilityPort("when", "boolean"), step.when))
        for port, value in inputs:
            if isinstance(value, str) and (match := _REFERENCE.fullmatch(value)):
                source = produced[match.group(1)][match.group(2)]
                actual = _PORT_FAMILIES.get(source.type.lower())
                expected = _PORT_FAMILIES.get(port.type.lower())
                if actual and expected and actual != expected:
                    raise CapabilityCompileError(f"{value} supplies {actual}, but {step.id}.{port.name} needs {expected}.")
            else:
                check_port_value(port, value)
