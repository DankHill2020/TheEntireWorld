"""Share one inference deadline across discovery, planning, review and recovery."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import hashlib
import json
import math
import time


_expiry = ContextVar("tc_planning_expiry", default=None)
_projections = ContextVar("tc_planning_projections", default=None)


def request_proposals():
    """Isolated per outer request. Never reuse a plan across user turns."""
    memo = _projections.get()
    if memo is None or memo["closed"]:
        return {}
    return memo.setdefault("proposals", {})


def project_once(kind, inputs, build):
    """Memoize a pure JSON projection within the outer request, never a host read or verdict.

    Hash the complete inputs each time. A mutable scene or changed request
    must miss even if its source object and asset names stayed the same.
    Serialized values isolate the stored snapshot from downstream pruning.
    """
    memo = _projections.get()
    if memo is None or memo.get("closed"):
        return build()
    try:
        raw = json.dumps(inputs, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError, UnicodeError):
        return build()
    if len(raw) > 2_000_000:
        return build()
    key = (kind, hashlib.sha256(raw).digest())
    saved = memo["rows"].get(key)
    if saved is not None:
        from tech_connector.services.local_model_performance_service import observe_projection_hit
        observe_projection_hit(len(saved))
        return json.loads(saved)
    result = build()
    if len(memo["rows"]) < 96 and not memo["closed"]:
        try:
            encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        except (ValueError, TypeError, RecursionError, UnicodeError):
            return result
        if len(encoded) <= memo["remaining"]:
            memo["rows"][key] = encoded
            memo["remaining"] -= len(encoded)
            return json.loads(encoded)
    return result


@contextmanager
def planning_budget(seconds):
    seconds = float(seconds)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Planning time limit must be finite and positive")
    parent = _expiry.get()
    deadline = time.monotonic() + seconds
    root = _projections.get() is None
    if root:
        state = {"rows": {}, "remaining": 2_000_000, "closed": False}
        scope = _projections.set(state)
    token = _expiry.set(min(parent, deadline) if parent is not None else deadline)
    try:
        yield
    finally:
        _expiry.reset(token)
        if root:
            state["closed"] = True
            state["rows"].clear()
            state.pop("proposals", {}).clear()
            _projections.reset(scope)


def seconds_left():
    expiry = _expiry.get()
    return None if expiry is None else max(0, int(expiry - time.monotonic()))


def local_model_alias(model):
    """Return the worker alias only for an explicit llama.cpp model name."""
    if isinstance(model, str) and model.startswith("llamacpp:"):
        alias = model.split(":", 1)[1].strip()
        return alias or None
    return None


def model_call_timeout(default, *, system, prompt, tokens, model=None, local_alias=None,
                       remaining=None, explicit=None):
    """Resolve a local alias before delegating to the shared planning deadline."""
    if local_alias is None:
        local_alias = local_model_alias(model)
    return proposal_timeout(default, local_alias=local_alias, system=system, prompt=prompt,
                            tokens=tokens, remaining=remaining, explicit=explicit)


def optional_call_fits(*, system, prompt, tokens, model=None, local_alias=None, share=0.6):
    """Skip optional enrichment work rather than spend the shared budget on a timeout.

    Required draft/review calls are never gated here. Without a planning deadline,
    or for non-local providers, callers keep their existing behavior.
    """
    remaining = seconds_left()
    if remaining is None:
        return True
    if remaining <= 0:
        return False
    if local_alias is None:
        local_alias = local_model_alias(model)
    if not local_alias:
        return True
    from tech_connector.services.llama_cpp_service import verification_timeout
    estimate = verification_timeout(local_alias, system, prompt, tokens)
    return estimate <= max(1, int(remaining * float(share)))


def proposal_timeout(default, *, local_alias, system, prompt, tokens, remaining, explicit=None):
    """Budget prompt evaluation as well as decoding, inside the same request deadline.

    A split-device worker can spend most of a nominal call on prompt evaluation.
    The planning and review passes share the same measured rates. Explicit
    caller limits (including a retry's remaining time) are never extended.
    """
    duration = int(default if explicit is None else explicit)
    outer = seconds_left()
    limits = [int(value) for value in (remaining, outer) if value is not None]
    if limits and min(limits) < 1:
        raise TimeoutError("Planning deadline reached before dispatch.")
    if explicit is None and limits and local_alias:
        from tech_connector.services.llama_cpp_service import planning_call_timeout
        duration = max(duration, planning_call_timeout(local_alias, system, prompt, tokens, min(limits)))
    return max(1, min([duration, *limits]))


def bounded_planning(method):
    """For development APIs and the shared prompt-context builder only."""
    from tech_connector.services.local_model_performance_service import measure_planning
    @measure_planning
    @wraps(method)
    def bounded(*args, **kwargs):
        facts = kwargs.get("decision_facts") or {}
        settings = (getattr(args[0], "settings", None) if args else None) or facts.get("settings") or {}
        with planning_budget(settings.get("dcc_planning_total_timeout_seconds") or 240):
            return method(*args, **kwargs)
    return bounded

