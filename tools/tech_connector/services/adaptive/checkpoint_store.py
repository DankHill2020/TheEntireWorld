from __future__ import annotations

"""Durable checkpoints for provider-neutral adaptive agent runs."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Iterable

from tech_connector.models.constants import APP_DIR
from tech_connector.services.adaptive.execution_state import AdaptiveExecutionState
from tech_connector.services.adaptive.reliability_control import model_provider


CHECKPOINT_SCHEMA = "tech_connector.adaptive_execution_checkpoint.v1"
TERMINAL_STATUSES = {"completed", "cancelled", "failed", "blocked"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_request_id(value: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "")).strip("._")
    if not safe:
        raise ValueError("A request_id is required for an adaptive execution checkpoint.")
    return safe[:160]


def _normalized_roots(project_roots: Iterable[str]) -> list[str]:
    return sorted({str(Path(root).expanduser().resolve()).casefold() for root in project_roots if root})


def checkpoint_fingerprint(prompt: str, project_roots: Iterable[str] = ()) -> str:
    payload = {
        # Case, spaces inside literals, and source indentation can change the task.
        "prompt": str(prompt or ""),
        "project_roots": _normalized_roots(project_roots),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class AdaptiveExecutionCheckpointStore:
    """Atomically save, resume, and retain adaptive execution state.

    The store is deliberately independent of model/provider selection. A run
    may resume on a local model or a cloud model while preserving the same goal,
    evidence, approval, and verification state.
    """

    def __init__(self, root: str | Path | None = None, *, max_checkpoints: int = 200) -> None:
        self.root = Path(root) if root is not None else APP_DIR / "agent_runs"
        self.max_checkpoints = max(10, int(max_checkpoints))

    def path_for(self, request_id: str) -> Path:
        return self.root / f"{_safe_request_id(request_id)}.json"

    def save(
        self,
        state: AdaptiveExecutionState,
        *,
        status: str = "running",
        reason: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> Path:
        normalized_status = str(status or "running").strip().casefold()
        self.root.mkdir(parents=True, exist_ok=True)
        destination = self.path_for(state.request_id)
        previous_history: list[dict[str, str]] = []
        if destination.is_file():
            try:
                previous_payload = json.loads(destination.read_text(encoding="utf-8"))
                previous_history = [
                    dict(item) for item in previous_payload.get("provider_history") or []
                ]
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                previous_history = []
        checkpoint_model = str(
                (state.artifacts.get("model_budget") or {}).get("model_name")
                or (
                    ""
                    if (state.artifacts.get("model_route_recommendation") or {}).get(
                        "requires_approval"
                    )
                    else (state.artifacts.get("model_route_recommendation") or {}).get(
                        "model"
                    )
                )
                or ""
            )
        provider_record = {
            "provider": model_provider(checkpoint_model, default=str(state.provider)),
            "model": checkpoint_model,
        }
        if not previous_history or previous_history[-1] != provider_record:
            previous_history.append(provider_record)
        payload = {
            "schema": CHECKPOINT_SCHEMA,
            "request_id": state.request_id,
            "status": normalized_status,
            "reason": str(reason or ""),
            "created_at": state.created_at,
            "updated_at": _utc_now(),
            "fingerprint": checkpoint_fingerprint(state.original_prompt, state.project_roots),
            "provider": state.provider,
            "provider_history": previous_history[-16:],
            "route": state.route,
            "metadata": dict(metadata or {}),
            "context_capsule": dict(state.artifacts.get("context_capsule") or {}),
            "reliability": dict(state.artifacts.get("reliability") or {}),
            "execution_trace": dict(state.artifacts.get("execution_trace") or {}),
            "state": state.to_dict(),
        }
        temporary = destination.with_suffix(f".json.tmp.{os.getpid()}")
        temporary.write_text(
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True, default=str),
            encoding="utf-8",
        )
        os.replace(temporary, destination)
        self._prune()
        return destination

    def load(self, request_id: str) -> tuple[AdaptiveExecutionState, dict[str, Any]]:
        payload = json.loads(self.path_for(request_id).read_text(encoding="utf-8"))
        if payload.get("schema") != CHECKPOINT_SCHEMA:
            raise ValueError("Unsupported adaptive execution checkpoint schema.")
        state = AdaptiveExecutionState.from_dict(dict(payload.get("state") or {}))
        if state.request_id != str(payload.get("request_id") or ""):
            raise ValueError("Adaptive execution checkpoint request_id mismatch.")
        return state, payload

    def find_resumable(
        self,
        prompt: str,
        project_roots: Iterable[str] = (),
        *,
        decision: dict[str, Any] | None = None,
        active_file: str = "",
    ) -> tuple[AdaptiveExecutionState, dict[str, Any]] | None:
        if not self.root.exists():
            return None
        expected = checkpoint_fingerprint(prompt, project_roots)
        candidates = sorted(self.root.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in candidates:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                if payload.get("schema") != CHECKPOINT_SCHEMA:
                    continue
                if str(payload.get("status") or "").casefold() in TERMINAL_STATUSES:
                    continue
                if payload.get("fingerprint") != expected:
                    continue
                state = AdaptiveExecutionState.from_dict(dict(payload.get("state") or {}))
                if (state.request_id != str(payload.get("request_id") or "")
                        or checkpoint_fingerprint(state.original_prompt, state.project_roots) != expected):
                    continue
                if decision is not None and not state.reconcile_route(decision, active_file=active_file):
                    continue
                return state, payload
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                continue
        return None

    def _prune(self) -> None:
        paths = sorted(self.root.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in paths[self.max_checkpoints:]:
            try:
                path.unlink()
            except OSError:
                continue


__all__ = [
    "AdaptiveExecutionCheckpointStore",
    "CHECKPOINT_SCHEMA",
    "TERMINAL_STATUSES",
    "checkpoint_fingerprint",
]
