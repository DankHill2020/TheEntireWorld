from __future__ import annotations

"""Deterministic execution for compiled capability programs."""

from dataclasses import asdict, dataclass
from functools import partial
from hashlib import sha256
import importlib
import json
import logging
import re
import sys
from threading import RLock
import time
from types import FunctionType, MethodType
from uuid import uuid4
import weakref
from typing import Any, Callable, Mapping

from tech_connector.services.execution_contracts import check_receipt, has_receipt_fields, result_problem

from .bootstrap import _NativeBinding
from .compiler import CompiledCapabilityPlan, _REFERENCE, check_port_value


# Identity is process-local. A weak reference prevents an old address from authorizing a
# replacement, without keeping an editor, plug-in or project database alive.
_identities = {}
_identity_lock = RLock()


def _identity(value):
    if value is None:
        return ""
    key = id(value)

    def discard(reference):
        with _identity_lock:
            if _identities.get(key, (None,))[0] is reference:
                _identities.pop(key)

    with _identity_lock:
        cached = _identities.get(key)
        if cached and cached[0]() is value:
            return cached[1]
        token = uuid4().hex
        _identities[key] = (weakref.ref(value, discard), token)
        return token


def _binding_identity(function):
    if isinstance(function, _NativeBinding):
        # Native adapters are rebuilt on each request, often on a new platform instance.
        try:
            database = _identity(function.database)
        except TypeError:
            database = _identity(function)
        return ("native", str(function.project_root), function.key, database, _binding_identity(function.operation))
    if type(function) is MethodType:
        try:
            return ("method", _identity(function.__self__), _binding_identity(function.__func__))
        except TypeError:
            pass  # An extension instance may not allow weak references.
    return (_identity(function), _identity(function.__code__) if type(function) is FunctionType else "")


def _register(group, key, function):
    """Keep an identity for opaque extension callables only as long as they stay bound."""
    if callable(function):
        try:
            weakref.ref(function)
        except TypeError:
            previous = group.get(key)
            if isinstance(previous, partial) and previous.func is function and not previous.args and not previous.keywords:
                return
            function = partial(function)
    group[key] = function


def _notify(progress, **event):
    if progress is not None:
        try:
            progress(event)
        except Exception:
            # UI observers must not invalidate a completed write or trigger a replay.
            logging.getLogger(__name__).warning("Capability progress observer failed for %s", event["step_id"])


def _validate_result(raw, mapped, spec):
    """Accept explicit receipts or declared results. A transport acknowledgement is not readback."""
    if isinstance(raw, Mapping):
        receipt = dict(raw)
        if has_receipt_fields(receipt) or spec.mutating:
            if spec.mutating:
                required = tuple(port.name for port in spec.outputs if port.required)
                checked = check_receipt(receipt, mutating=True, required_outputs=required)
                if checked["ok"] is not True:
                    return str(checked["error"])
            else:
                issue = result_problem(receipt, mutating=False)
                if issue:
                    return issue
    elif spec.mutating:
        issue = result_problem(raw, mutating=True)
        if issue or (raw is not True and not any(p.required for p in spec.outputs)):
            return issue or "The write returned no successful receipt or declared output."
    for port in spec.outputs:
        if port.required and port.name not in mapped:
            return f"Missing required output: {port.name}."
        if port.name in mapped:
            check_port_value(port, mapped[port.name])
    return ""


@dataclass(frozen=True)
class CapabilityExecutionReceipt:
    program_id: str
    fingerprint: str
    status: str
    results: tuple[dict[str, Any], ...]
    duration_ms: int
    undo: tuple[dict[str, Any], ...] = ()
    timeline_warning: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CapabilityRuntime:
    def __init__(self) -> None:
        self._bindings: dict[str, Callable[..., Any]] = {}
        self._preconditions: dict[str, Callable[[Mapping[str, Any]], Any]] = {}
        self._validators: dict[str, Callable[[Mapping[str, Any]], Any]] = {}

    def bind(self, capability_id: str, function: Callable[..., Any]) -> None:
        previous = self._bindings.get(capability_id)
        if (isinstance(previous, _NativeBinding) and isinstance(function, _NativeBinding)
                and previous.database is function.database and previous.project_root == function.project_root
                and previous.operation is function.operation and previous.key == function.key):
            return
        _register(self._bindings, capability_id, function)

    def bind_precondition(self, name: str, function: Callable[[Mapping[str, Any]], Any]) -> None:
        _register(self._preconditions, name, function)

    def bind_validator(self, name: str, function: Callable[[Mapping[str, Any]], Any]) -> None:
        _register(self._validators, name, function)

    def _snapshot(self, plan):
        operations, guards, validators = {}, {}, {}
        for spec in plan.specs:
            function = self._bindings.get(spec.id)
            if function is None and spec.entrypoint:
                # Never import plug-ins or evaluate dynamic attributes during preview.
                module, _, symbol = spec.entrypoint.partition(":")
                loaded = sys.modules.get(module)
                if loaded is not None and symbol.isidentifier():
                    candidate = vars(loaded).get(symbol)
                    if type(candidate) in (FunctionType, MethodType):
                        function = candidate
            operations[spec.id] = function
            for name in spec.preconditions:
                guards[name] = self._preconditions.get(name)
            for name in spec.validators:
                validators[name] = self._validators.get(name)
        return operations, guards, validators

    @staticmethod
    def _digest(snapshot):
        values = [[(key, _binding_identity(value)) for key, value in group.items()] for group in snapshot]
        return sha256(json.dumps(values).encode("utf-8")).hexdigest()

    def review_bindings(self, plan: CompiledCapabilityPlan) -> str:
        return self._digest(self._snapshot(plan))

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
        if not total or total != len(plan.specs) or total != len(plan.calls):
            raise ValueError("Incomplete compiled capability plan.")
        steps = tuple(zip(plan.ordered_steps, plan.specs))
        for step, spec in steps:
            if spec.id != step.capability_id or not spec.enabled:
                raise ValueError(f"Unavailable or mismatched capability for {step.id}.")
            if (spec.mutating or spec.permissions) and approval_granted is not True:
                return CapabilityExecutionReceipt(plan.program_id, plan.fingerprint, "approval_required", (
                    {"step_id": step.id, "capability_id": spec.id, "ok": False,
                     "error": "Approval is required for this operation."},), 0)
        snapshot = self._snapshot(plan)
        if "reviewed_bindings" in plan.metadata and plan.metadata["reviewed_bindings"] != self._digest(snapshot):
            return CapabilityExecutionReceipt(plan.program_id, plan.fingerprint, "binding_changed", (
                {"ok": False, "error": "A tool or check changed after preview. Review the new plan."},), 0)
        operations, guards, validators = snapshot
        functions = {}
        for step, spec in steps:
            for names, checks, failure in ((spec.preconditions, guards, "precondition_failed"),
                                           (spec.validators, validators, "validation_failed")):
                for name in names:
                    if not callable(checks.get(name)):
                        return CapabilityExecutionReceipt(plan.program_id, plan.fingerprint, failure, (
                            {"step_id": step.id, "capability_id": spec.id, "ok": False,
                             "error": f"Required check is not registered: {name}"},), 0)
            if spec.id in functions:
                continue
            function = operations[spec.id]
            if function is None:
                function = self._load_entrypoint(spec.entrypoint)
            if not callable(function):
                return CapabilityExecutionReceipt(plan.program_id, plan.fingerprint, "missing_binding", (
                    {"step_id": step.id, "capability_id": spec.id, "ok": False,
                     "error": f"No callable binding for {spec.id}."},), 0)
            functions[spec.id] = function
        for index, (step, spec) in enumerate(steps, start=1):
            event = dict(current=index, total=total, step_id=step.id, capability_id=spec.id, label=spec.name)
            _notify(progress, status="starting", **event)
            step_started = time.perf_counter()
            result = {"step_id": step.id, "capability_id": spec.id, "ok": False}
            invoked = False
            try:
                if step.when:
                    condition = step.when.casefold()
                    enabled = condition == "true" if condition in {"true", "false"} else self._resolve(step.when, outputs)
                    if type(enabled) is not bool:
                        raise ValueError("A step condition must resolve to a Boolean.")
                    if not enabled:
                        status = "condition_not_met"
                        result.update(skipped=True, error="The step condition was false.")
                        results.append(result)
                        break
                kwargs = self._resolve(step.arguments, outputs)
                for port in spec.inputs:
                    if port.name not in kwargs and port.default is not None:
                        kwargs[port.name] = port.default
                    if port.name in kwargs:
                        check_port_value(port, kwargs[port.name])
                error = self._evaluate_checks(spec.preconditions, guards, kwargs)
                if error:
                    status = "precondition_failed"
                    result["error"] = error
                else:
                    invoked = True
                    raw = functions[spec.id](**kwargs)
                    mapped = self._map_outputs(raw, spec)
                    result["outputs"] = mapped
                    undo_records.extend(self._undo_records(step.id, spec.id, mapped))
                    error = _validate_result(raw, mapped, spec) or self._evaluate_checks(
                        spec.validators, validators, mapped
                    )
                    if error:
                        status = "validation_failed"
                        result["error"] = error
                    else:
                        outputs[step.id] = mapped
                        result["ok"] = True
            except Exception as exc:
                status = "failed" if invoked else "precondition_failed"
                result["error"] = str(exc)
            result["duration_ms"] = int((time.perf_counter() - step_started) * 1000)
            results.append(result)
            if not result["ok"]:
                if invoked and spec.mutating:
                    result.update(requires_reconciliation=True, retryable=False)
                break
            _notify(progress, status="completed", **event)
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
            if outcome is True:
                continue
            if isinstance(outcome, Mapping) and check_receipt(outcome, mutating=False)["ok"] is True:
                continue
            return outcome if isinstance(outcome, str) and outcome else f"Check {name} failed."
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
        match: re.Match[str] | None = _REFERENCE.fullmatch(value) if isinstance(value, str) else None
        if match:
            try:
                return outputs[match.group(1)][match.group(2)]
            except KeyError as exc:
                raise ValueError(f"Missing output {value}.") from exc
        if isinstance(value, list):
            return [CapabilityRuntime._resolve(item, outputs) for item in value]
        if isinstance(value, tuple):
            return tuple(CapabilityRuntime._resolve(item, outputs) for item in value)
        if isinstance(value, Mapping):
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
