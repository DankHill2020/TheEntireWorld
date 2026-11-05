"""Retain only model-authored proof text for a focused test repair."""
from __future__ import annotations
import json


class ProofStageResponse(str):
    """A normal executable-source reply with transient authoring provenance."""

    def __new__(cls, source: str, model_body: str):
        instance = super().__new__(cls, source)
        instance.model_body = model_body
        return instance


def proof_repair_body(response: str) -> str:
    """Return the original authoring reply without scaffold or reference expansion.

    :param response: Query reply, optionally carrying the original model body.
    :return: Verbatim body or legacy reply; never executable expectation rewrites.
    """
    body = getattr(response, "model_body", str(response or ""))
    try:
        decoded = json.loads(body)
    except (ValueError, TypeError):
        return body
    if isinstance(decoded, dict) and set(decoded)=={"body"} and isinstance(decoded.get("body"), str):
        return decoded["body"]
    return body
