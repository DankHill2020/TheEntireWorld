"""Quality policy for already selected routes. Never selects a model or permits fallback."""
from __future__ import annotations


def uses_shared_reasoning(route) -> bool:
    """Require the same reasoning stages on any resolved, usable model route."""
    provider = str(getattr(route, "provider", "") or "").strip()
    if not provider or not str(getattr(route, "model", "") or "").strip():
        return False
    # A misconfigured remote/local identity must never authorize a new call.
    return not (provider in {"llamacpp", "ollama"} and getattr(route, "cloud_active", False))


def review_options(route, *, limit, output) -> dict:
    """Map one deterministic generation policy to the active transport's option names."""
    if not getattr(route, "model", None) or int(output) < 1:
        raise ValueError("Review requires a selected model and a positive output size")
    options = {"temperature": 0.0, "num_predict": int(output)}
    provider = getattr(route, "provider", None)
    if provider in {"llamacpp", "ollama"}:
        if int(limit) < 1:
            raise ValueError("Local review requires a positive context limit")
        key = "_planning_context_limit" if provider == "llamacpp" else "num_ctx"
        options[key] = int(limit)
    return options
