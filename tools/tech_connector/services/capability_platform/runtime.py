from __future__ import annotations

"""Deterministic execution for compiled capability programs."""

from dataclasses import asdict, dataclass
import importlib
import re
import time
from typing import Any, Callable, Mapping

from .compiler import CompiledCapabilityPlan


_REFERENCE = re.compile(r"^\$steps\.([A-Za-z0-9_.-]+)\.([A-Za-z0-9_.-]+)$")


@dataclass(frozen=True)
class CapabilityExecutionReceipt:
    program_id: str
    fingerprint: str
    status: str
    results: tuple[dict[str, Any], ...]
    duration_ms: int
    undo: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CapabilityRuntime:
    def __init__(self) -> None:
        self._bindings: dict[str, Callable[..., Any]] = {}
        self._preconditions: dict[str, Callable[[Mapping[str, Any]], Any]] = {}
        self._validators: dict[str, Callable[[Mapping[str, Any]], Any]] = {}

    def bind(self, capability_id: str, function: Callable[..., Any]) -> None:
        self._bindings[capability_id] = function

    def bind_precondition(self, name: str, function: Callable[[Mapping[str, Any]], Any]) -> None:
        self._preconditions[name] = function

    def bind_validator(self, name: str, function: Callable[[Mapping[str, Any]], Any]) -> None:
        self._validators[name] = function

    def execute(
        self,
        plan: CompiledCapabilityPlan,
        *,
        approval_granted: bool = False,
        progress: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> CapabilityExecutionReceipt:
        started = time.perf_counter()
        outputs: dict[str, dict[str, Any]] = {}
        results: list[dict[str, Any]] = []
        undo_records: list[dict[str, Any]] = []
        status = "completed"
        total = len(plan.ordered_steps)
        for index, (step, spec) in enumerate(zip(plan.ordered_steps, plan.specs), start=1):
            if progress:
                progress({"status": "starting", "current": index, "total": total,
                          "step_id": step.id, "capability_id": spec.id, "label": spec.name})
            if (spec.mutating or spec.permissions) and not approval_granted:
                status = "approval_required"
                results.append({"step_id": step.id, "capability_id": spec.id, "ok": False,
                                "error": "Approval is required for this operation."})
                break
            function = self._bindings.get(spec.id) or self._load_entrypoint(spec.entrypoint)
            if function is None:
                status = "missing_binding"
                results.append({"step_id": step.id, "capability_id": spec.id, "ok": False,
                                "error": f"No callable binding for {spec.id}."})
                break
            kwargs = {key: self._resolve(value, outputs) for key, value in step.arguments.items()}
            for port in spec.inputs:
                if port.name not in kwargs and port.default is not None:
                    kwargs[port.name] = port.default
            precondition_error = self._evaluate_checks(spec.preconditions, self._preconditions, kwargs)
            if precondition_error:
                status = "precondition_failed"
                results.append({"step_id": step.id, "capability_id": spec.id, "ok": False,
                                "error": precondition_error})
                break
            step_started = time.perf_counter()
            try:
                raw = function(**kwargs)
                mapped = self._map_outputs(raw, spec)
                validation_error = self._evaluate_checks(spec.validators, self._validators, mapped)
                if validation_error:
                    status = "validation_failed"
                    results.append({"step_id": step.id, "capability_id": spec.id, "ok": False,
                                    "outputs": mapped, "error": validation_error,
                                    "duration_ms": int((time.perf_counter() - step_started) * 1000)})
                    break
                outputs[step.id] = mapped
                undo_records.extend(self._undo_records(step.id, spec.id, mapped))
                results.append({"step_id": step.id, "capability_id": spec.id, "ok": True,
                                "outputs": mapped, "duration_ms": int((time.perf_counter() - step_started) * 1000)})
                if progress:
                    progress({"status": "completed", "current": index, "total": total,
                              "step_id": step.id, "capability_id": spec.id, "label": spec.name})
            except Exception as exc:
                status = "failed"
                results.append({"step_id": step.id, "capability_id": spec.id, "ok": False,
                                "error": str(exc), "duration_ms": int((time.perf_counter() - step_started) * 1000)})
                break
        return CapabilityExecutionReceipt(
            plan.program_id, plan.fingerprint, status, tuple(results),
            int((time.perf_counter() - started) * 1000), tuple(undo_records),
        )

    @staticmethod
    def _evaluate_checks(
        names: tuple[str, ...], bindings: Mapping[str, Callable[[Mapping[str, Any]], Any]], payload: Mapping[str, Any]
    ) -> str:
        for name in names:
            check = bindings.get(name)
            if check is None:
                return f"Required check is not registered: {name}"
            try:
                outcome = check(payload)
            except Exception as exc:
                return f"Check {name} failed: {exc}"
            if outcome is False:
                return f"Check {name} failed."
            if isinstance(outcome, str) and outcome:
                return outcome
        return ""

    @staticmethod
    def _load_entrypoint(entrypoint: str) -> Callable[..., Any] | None:
        if not entrypoint or ":" not in entrypoint:
            return None
        module_name, symbol_name = entrypoint.split(":", 1)
        try:
            value: Any = importlib.import_module(module_name)
            for part in symbol_name.split("."):
                value = getattr(value, part)
            return value if callable(value) else None
        except (ImportError, AttributeError):
            return None

    @staticmethod
    def _resolve(value: Any, outputs: Mapping[str, Mapping[str, Any]]) -> Any:
        if isinstance(value, str) and (match := _REFERENCE.fullmatch(value)):
            return outputs[match.group(1)][match.group(2)]
        if isinstance(value, list):
            return [CapabilityRuntime._resolve(item, outputs) for item in value]
        if isinstance(value, dict):
            return {key: CapabilityRuntime._resolve(item, outputs) for key, item in value.items()}
        return value

    @staticmethod
    def _map_outputs(raw: Any, spec: Any) -> dict[str, Any]:
        names = [port.name for port in spec.outputs]
        if isinstance(raw, Mapping):
            return dict(raw)
        if len(names) == 1:
            return {names[0]: raw}
        if names and isinstance(raw, (tuple, list)) and len(raw) == len(names):
            return dict(zip(names, raw))
        return {"result": raw}

    @staticmethod
    def _undo_records(step_id: str, capability_id: str, payload: Any) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        if isinstance(payload, Mapping):
            token = str(payload.get("undo_token") or payload.get("checkpoint_token") or "")
            if token:
                records.append({"step_id": step_id, "capability_id": capability_id, "token": token})
            rollback = payload.get("rollback")
            if rollback:
                records.append({"step_id": step_id, "capability_id": capability_id, "rollback": rollback})
            for value in payload.values():
                records.extend(CapabilityRuntime._undo_records(step_id, capability_id, value))
        elif isinstance(payload, (list, tuple)):
            for value in payload:
                records.extend(CapabilityRuntime._undo_records(step_id, capability_id, value))
        return records
