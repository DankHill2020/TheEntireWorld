"""Persist approved plans and verify their prompt, project and ownership data."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Iterable, Mapping

from tech_connector.services.implementation_plan_quality_contract import (
    APPROVED_PLAN_SCHEMA,
    APPROVED_PLAN_VALIDATOR_VERSION,
)


def _stable_hash(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _prompt_hash(prompt: str) -> str:
    return _stable_hash(" ".join(str(prompt or "").split()))


def implementation_plan_approval_id(
    implementation_plan: Mapping[str, Any],
) -> str:
    """Hash the approved contract while excluding volatile evidence ranking."""

    def stable_contract(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {
                str(key): stable_contract(item)
                for key, item in value.items()
                if str(key) not in {
                    "evidence",
                    "evidence_queries",
                    "unresolved_host_api_queries",
                    "resolution",
                }
            }
        if isinstance(value, list):
            return [stable_contract(item) for item in value]
        return value

    return _stable_hash(stable_contract(implementation_plan))


def _state_root(project_root: str | Path) -> Path:
    configured = str(os.environ.get("TECH_CONNECTOR_STATE_DIR") or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    if os.name == "nt":
        local_app_data = str(os.environ.get("LOCALAPPDATA") or "").strip()
        if local_app_data:
            return Path(local_app_data) / "tech_connector"
    xdg_state = str(os.environ.get("XDG_STATE_HOME") or "").strip()
    if xdg_state:
        return Path(xdg_state).expanduser() / "tech_connector"
    home = Path.home()
    if str(home):
        return home / ".local" / "state" / "tech_connector"
    return Path(project_root).resolve() / ".tech_connector_state"


def _plan_store(project_root: str | Path) -> Path:
    configured = str(
        os.environ.get("TECH_CONNECTOR_STATE_DIR") or ""
    ).strip()
    preferred = (
        Path(configured).expanduser().resolve() / "implementation_plans"
        if configured
        else (
            Path(tempfile.gettempdir())
            / "tech_connector"
            / "implementation_plans"
        )
    )
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        return preferred
    except OSError:
        fallback = Path(project_root).resolve() / ".tech_connector_state" / (
            "implementation_plans"
        )
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def persist_approved_plan_candidate(
    approval_id: str,
    *,
    prompt: str,
    project_root: str | Path,
    implementation_plan: Mapping[str, Any],
    manifest: Iterable[Mapping[str, Any]],
    requirement_ledger: Iterable[Mapping[str, Any]],
    assignments: Iterable[Mapping[str, Any]],
) -> str:
    """Persist the exact displayed artifact and its generation ownership state."""

    store = _plan_store(project_root)
    destination = store / f"{approval_id}.json"
    manifest_rows = [dict(item) for item in manifest]
    requirement_rows = [dict(item) for item in requirement_ledger]
    assignment_rows = [dict(item) for item in assignments]
    payload = {
        "schema": APPROVED_PLAN_SCHEMA,
        "validator_version": APPROVED_PLAN_VALIDATOR_VERSION,
        "approval_id": approval_id,
        "prompt_hash": _prompt_hash(prompt),
        "project_root": str(Path(project_root).resolve()),
        "implementation_plan": dict(implementation_plan),
        "manifest": manifest_rows,
        "manifest_hash": _stable_hash(manifest_rows),
        "requirement_ledger": requirement_rows,
        "requirement_ledger_hash": _stable_hash(requirement_rows),
        "assignments": assignment_rows,
    }
    serialized = json.dumps(
        payload,
        ensure_ascii=True,
        indent=2,
        default=str,
    )
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=store,
            prefix=f".{approval_id}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            stream.write(serialized)
            temporary = Path(stream.name)
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return str(destination)


def load_approved_plan_candidate(
    approval_id: str,
    *,
    prompt: str,
    project_root: str | Path,
) -> dict[str, Any] | None:
    """Load an exact approved artifact only when prompt and root still match."""

    if not re.fullmatch(r"[a-f0-9]{64}", str(approval_id or "")):
        return None
    source = _plan_store(project_root) / f"{approval_id}.json"
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return None
    if payload.get("approval_id") != approval_id:
        return None
    if payload.get("schema") != APPROVED_PLAN_SCHEMA:
        return None
    if payload.get("validator_version") != APPROVED_PLAN_VALIDATOR_VERSION:
        return None
    if payload.get("prompt_hash") != _prompt_hash(prompt):
        return None
    if str(Path(payload.get("project_root") or "").resolve()) != str(
        Path(project_root).resolve()
    ):
        return None
    plan = payload.get("implementation_plan")
    manifest = payload.get("manifest")
    requirement_ledger = payload.get("requirement_ledger")
    if not isinstance(manifest, list) or not isinstance(
        requirement_ledger,
        list,
    ):
        return None
    manifest_hash = _stable_hash(manifest)
    requirement_ledger_hash = _stable_hash(requirement_ledger)
    if payload.get("manifest_hash") != manifest_hash:
        return None
    if payload.get("requirement_ledger_hash") != requirement_ledger_hash:
        return None
    if (
        not isinstance(plan, dict)
        or implementation_plan_approval_id(plan) != approval_id
    ):
        return None
    return payload
