"""Shared incident learning and approval-gated maintenance orchestration.

This service is intentionally process-agnostic. Editor, prompt, DCC, engine,
packaging, indexing, and release workflows can all report failures through the
same incident model and reuse only repairs that have been validated in a
compatible environment.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
import fnmatch
import hashlib
import json
import platform
from pathlib import Path
import re
import shutil
import sys
import threading
from typing import Any, Callable, Mapping, Union
import urllib.parse
import urllib.request
import uuid

from tech_connector.models.constants import APP_DIR
from tech_connector.services.remote_state_service import AppEvent, AppEventBus


STORE_SCHEMA = "tech_connector.maintenance_store.v1"
POLICY_SCHEMA = "tech_connector.maintenance_policy.v1"
INCIDENT_SCHEMA = "tech_connector.maintenance_incident.v1"
RECIPE_SCHEMA = "tech_connector.maintenance_recipe.v1"
RECEIPT_SCHEMA = "tech_connector.maintenance_receipt.v1"


class ApprovalMode(str, Enum):
    """User-selected boundary for maintenance mutations."""

    DIAGNOSE_ONLY = "diagnose_only"
    ASK_BEFORE_CHANGES = "ask_before_changes"
    AUTO_SAFE_PROVEN = "auto_safe_proven"


class RepairRisk(str, Enum):
    READ_ONLY = "read_only"
    SAFE_REVERSIBLE = "safe_reversible"
    ELEVATED = "elevated"
    DESTRUCTIVE = "destructive"


_SECRET_KEYS = (
    "api_key", "apikey", "authorization", "credential", "password", "secret",
    "token", "webhook",
)
_SECRET_TEXT_PATTERNS = (
    re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)\b((?:api[_-]?key|password|secret|token)\s*[:=]\s*)[^\s,;]+"),
    re.compile(r"(?i)([?&](?:access_token|api_key|apikey|auth|password|secret|token)=)[^&#\s]+"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(
        r"-----BEGIN [^-\r\n]*PRIVATE KEY-----[\s\S]*?-----END [^-\r\n]*PRIVATE KEY-----",
        re.IGNORECASE,
    ),
)
_URL_USERINFO_PATTERN = re.compile(r"(?i)(https?://[^\s/:@]+:)[^\s/@]+(@)")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _bounded_text(value: Any, limit: int = 4000) -> str:
    text = str(value or "")
    text = _URL_USERINFO_PATTERN.sub(
        lambda match: f"{match.group(1)}[REDACTED]{match.group(2)}", text,
    )
    for pattern in _SECRET_TEXT_PATTERNS:
        if pattern.groups == 1:
            text = pattern.sub(lambda match: f"{match.group(1)}[REDACTED]", text)
        else:
            text = pattern.sub("[REDACTED]", text)
    return text[: max(1, int(limit))]


def redact_maintenance_context(value: Any, *, depth: int = 0) -> Any:
    """Return JSON-safe, bounded evidence without persisted credentials."""

    if depth > 8:
        return "[TRUNCATED]"
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for raw_key, child in list(value.items())[:200]:
            key = _bounded_text(raw_key, 160)
            if any(marker in key.casefold() for marker in _SECRET_KEYS):
                cleaned[key] = "[REDACTED]"
            else:
                cleaned[key] = redact_maintenance_context(child, depth=depth + 1)
        return cleaned
    if isinstance(value, (list, tuple, set)):
        return [redact_maintenance_context(child, depth=depth + 1) for child in list(value)[:200]]
    if isinstance(value, (str, Path)):
        return _bounded_text(value)
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return _bounded_text(value)


def _normalized_failure_text(value: Any) -> str:
    text = _bounded_text(value, 2000).casefold().replace("\\", "/")
    text = re.sub(r"[a-z]:/(?:[^\s:]+/)+[^\s:]+", "<path>", text)
    text = re.sub(r"\b0x[0-9a-f]+\b", "<hex>", text)
    text = re.sub(r"\b\d+(?:\.\d+)?\b", "<number>", text)
    return re.sub(r"\s+", " ", text).strip()


def incident_fingerprint(
    subsystem: str, error_type: str, message: str, environment: Mapping[str, Any] | None = None,
) -> str:
    """Group equivalent failures while retaining environment compatibility."""

    env = dict(redact_maintenance_context(environment or {}))
    compatibility = {
        key: env.get(key)
        for key in ("application", "application_version", "platform", "python", "renderer")
        if env.get(key) not in (None, "")
    }
    payload = {
        "subsystem": str(subsystem or "unknown").casefold(),
        "error_type": str(error_type or "error").casefold(),
        "message": _normalized_failure_text(message),
        "environment": compatibility,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass
class MaintenancePolicy:
    approval_mode: str = ApprovalMode.ASK_BEFORE_CHANGES.value
    proven_successes_required: int = 3
    minimum_auto_confidence: float = 0.90
    web_research_enabled: bool = True
    web_research_requires_approval: bool = True
    github_candidates_enabled: bool = False
    github_ingestion_requires_approval: bool = True
    github_staging_max_total_bytes: int = 1024 * 1024 * 1024
    github_staging_max_per_incident: int = 2
    github_staging_retention_days: int = 14

    def to_dict(self) -> dict[str, Any]:
        return {"schema": POLICY_SCHEMA, **asdict(self)}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | None) -> "MaintenancePolicy":
        data = dict(value or {})
        mode = str(data.get("approval_mode") or ApprovalMode.ASK_BEFORE_CHANGES.value)
        if mode not in {item.value for item in ApprovalMode}:
            mode = ApprovalMode.ASK_BEFORE_CHANGES.value
        return cls(
            approval_mode=mode,
            proven_successes_required=max(1, int(data.get("proven_successes_required") or 3)),
            minimum_auto_confidence=max(0.5, min(1.0, float(data.get("minimum_auto_confidence") or 0.90))),
            web_research_enabled=bool(data.get("web_research_enabled", True)),
            web_research_requires_approval=bool(data.get("web_research_requires_approval", True)),
            github_candidates_enabled=bool(data.get("github_candidates_enabled", False)),
            github_ingestion_requires_approval=bool(
                data.get("github_ingestion_requires_approval", True)
            ),
            github_staging_max_total_bytes=max(
                64 * 1024 * 1024,
                int(data.get("github_staging_max_total_bytes") or 1024 * 1024 * 1024),
            ),
            github_staging_max_per_incident=max(
                1, min(10, int(data.get("github_staging_max_per_incident") or 2)),
            ),
            github_staging_retention_days=max(
                1, min(90, int(data.get("github_staging_retention_days") or 14)),
            ),
        )


@dataclass
class MaintenanceIncident:
    subsystem: str
    error_type: str
    message: str
    environment: dict[str, Any] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)
    source: str = "runtime"
    incident_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    fingerprint: str = ""
    occurrences: int = 1
    first_seen: str = field(default_factory=_utc_now)
    last_seen: str = field(default_factory=_utc_now)
    status: str = "open"
    research_history: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.subsystem = _bounded_text(self.subsystem or "unknown", 160)
        self.error_type = _bounded_text(self.error_type or "error", 160)
        self.message = _bounded_text(self.message)
        self.environment = dict(redact_maintenance_context(self.environment))
        self.context = dict(redact_maintenance_context(self.context))
        if not self.fingerprint:
            self.fingerprint = incident_fingerprint(
                self.subsystem, self.error_type, self.message, self.environment,
            )

    def to_dict(self) -> dict[str, Any]:
        return {"schema": INCIDENT_SCHEMA, **asdict(self)}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "MaintenanceIncident":
        data = dict(value)
        data.pop("schema", None)
        return cls(**{key: data[key] for key in cls.__dataclass_fields__ if key in data})


@dataclass
class RepairRecipe:
    title: str
    subsystem: str
    executor_id: str
    summary: str = ""
    fingerprint: str = ""
    error_type: str = ""
    risk: str = RepairRisk.SAFE_REVERSIBLE.value
    reversible: bool = True
    checkpoint_required: bool = True
    validation_required: bool = True
    recipe_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    success_count: int = 0
    failure_count: int = 0
    confidence: float = 0.5
    last_validated_environment: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {"schema": RECIPE_SCHEMA, **asdict(self)}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "RepairRecipe":
        data = dict(value)
        data.pop("schema", None)
        return cls(**{key: data[key] for key in cls.__dataclass_fields__ if key in data})

    def record_outcome(self, succeeded: bool, environment: Mapping[str, Any]) -> None:
        if succeeded:
            self.success_count += 1
            self.last_validated_environment = dict(redact_maintenance_context(environment))
        else:
            self.failure_count += 1
        self.confidence = round(
            (self.success_count + 1) / (self.success_count + self.failure_count + 2), 4,
        )
        self.updated_at = _utc_now()


Executor = Callable[
    [MaintenanceIncident, RepairRecipe, Any],
    Union[Mapping[str, Any], bool, None],
]
Checkpoint = Callable[[MaintenanceIncident, RepairRecipe], Any]
Validator = Callable[
    [MaintenanceIncident, RepairRecipe, Mapping[str, Any]],
    Union[Mapping[str, Any], bool],
]
Rollback = Callable[
    [MaintenanceIncident, RepairRecipe, Any],
    Union[Mapping[str, Any], bool, None],
]
ResearchProvider = Callable[
    [str, Mapping[str, Any]],
    Union[Mapping[str, Any], list[Mapping[str, Any]]],
]


@dataclass
class _RegisteredRepair:
    apply: Executor
    checkpoint: Checkpoint | None = None
    validate: Validator | None = None
    rollback: Rollback | None = None


class MaintenanceService:
    """Persistent incident memory with bounded, approval-gated repair execution."""

    def __init__(
        self, state_directory: str | Path | None = None, *, maximum_incidents: int = 1000,
        maximum_receipts: int = 1000,
    ) -> None:
        self.state_directory = Path(state_directory or APP_DIR / "maintenance").expanduser().resolve()
        self.store_path = self.state_directory / "maintenance-store.json"
        self.maximum_incidents = max(10, int(maximum_incidents))
        self.maximum_receipts = max(10, int(maximum_receipts))
        self._lock = threading.RLock()
        self._executors: dict[str, _RegisteredRepair] = {}
        self._research_provider: ResearchProvider | None = None
        self._github_stage_cancel: dict[str, threading.Event] = {}
        self.policy = MaintenancePolicy()
        self.incidents: list[MaintenanceIncident] = []
        self.recipes: list[RepairRecipe] = []
        self.receipts: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not self.store_path.is_file():
            return
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict) or data.get("schema") != STORE_SCHEMA:
            return
        self.policy = MaintenancePolicy.from_dict(data.get("policy"))
        self.incidents = [
            MaintenanceIncident.from_dict(item) for item in data.get("incidents") or ()
            if isinstance(item, dict)
        ][-self.maximum_incidents :]
        self.recipes = [
            RepairRecipe.from_dict(item) for item in data.get("recipes") or ()
            if isinstance(item, dict)
        ]
        self.receipts = [
            dict(item) for item in data.get("receipts") or () if isinstance(item, dict)
        ][-self.maximum_receipts :]

    def _save(self) -> None:
        self.state_directory.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": STORE_SCHEMA,
            "policy": self.policy.to_dict(),
            "incidents": [item.to_dict() for item in self.incidents[-self.maximum_incidents :]],
            "recipes": [item.to_dict() for item in self.recipes],
            "receipts": self.receipts[-self.maximum_receipts :],
        }
        temporary = self.store_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(self.store_path)

    def set_approval_mode(self, mode: str | ApprovalMode) -> dict[str, Any]:
        selected = mode.value if isinstance(mode, ApprovalMode) else str(mode or "")
        if selected not in {item.value for item in ApprovalMode}:
            raise ValueError(f"Unsupported maintenance approval mode: {selected}")
        with self._lock:
            self.policy.approval_mode = selected
            self._save()
        return self.policy.to_dict()

    def set_web_research_policy(
        self, *, enabled: bool, requires_approval: bool = True,
        github_candidates_enabled: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self.policy.web_research_enabled = bool(enabled)
            self.policy.web_research_requires_approval = bool(requires_approval)
            if github_candidates_enabled is not None:
                self.policy.github_candidates_enabled = bool(github_candidates_enabled)
            self._save()
        return self.policy.to_dict()

    def capture_incident(
        self, *, subsystem: str, error_type: str, message: str,
        environment: Mapping[str, Any] | None = None, context: Mapping[str, Any] | None = None,
        source: str = "runtime",
    ) -> dict[str, Any]:
        candidate = MaintenanceIncident(
            subsystem=subsystem, error_type=error_type, message=message,
            environment=dict(environment or {}), context=dict(context or {}), source=source,
        )
        with self._lock:
            existing = next(
                (item for item in reversed(self.incidents) if item.fingerprint == candidate.fingerprint),
                None,
            )
            if existing is not None:
                existing.occurrences += 1
                existing.last_seen = _utc_now()
                existing.message = candidate.message
                existing.context = candidate.context
                # A previously resolved issue that is observed again is a real
                # regression, not historical success.
                existing.status = "open"
                incident = existing
            else:
                self.incidents.append(candidate)
                self.incidents = self.incidents[-self.maximum_incidents :]
                incident = candidate
            self._save()
        return incident.to_dict()

    def capture_capability_gap(
        self, *, gap_id: str, domain: str, capability: str,
        expected: Any, observed: Any, evidence: Mapping[str, Any] | None = None,
        environment: Mapping[str, Any] | None = None, severity: str = "medium",
        code_completable: bool = True, source: str = "gap_evaluation",
        improvement_plan: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record an unmet capability as learnable evidence, not a crash.

        Gap records use stable case IDs so repeated evaluations coalesce and a
        later passing run can close the same finding. They still use the normal
        maintenance approval, research, checkpoint, validation, and rollback
        boundaries before any implementation is attempted.
        """

        stable_id = re.sub(r"[^a-z0-9_.-]+", "-", str(gap_id).casefold()).strip("-.")
        if not stable_id:
            raise ValueError("A capability gap requires a stable gap_id.")
        normalized_domain = re.sub(
            r"[^a-z0-9_.-]+", "_", str(domain or "general").casefold(),
        ).strip("_.") or "general"
        normalized_severity = str(severity or "medium").casefold()
        if normalized_severity not in {"low", "medium", "high", "critical"}:
            raise ValueError(f"Unsupported capability-gap severity: {severity}")
        return self.capture_incident(
            subsystem=f"capability_gap.{normalized_domain}",
            error_type=f"capability_gap.{stable_id}",
            message=f"Capability gap [{stable_id}]: {_bounded_text(capability, 500)}",
            environment=environment,
            context={
                "gap_id": stable_id,
                "domain": normalized_domain,
                "capability": _bounded_text(capability, 1000),
                "expected": redact_maintenance_context(expected),
                "observed": redact_maintenance_context(observed),
                "evidence": redact_maintenance_context(evidence or {}),
                "severity": normalized_severity,
                "code_completable": bool(code_completable),
                "improvement_policy": (
                    "propose_implementation_then_require_approval_and_validation"
                    if code_completable else "collect_external_evidence_or_dependency"
                ),
                "improvement_plan": redact_maintenance_context(improvement_plan or {}),
            },
            source=source,
        )

    def resolve_capability_gap(self, gap_id: str) -> dict[str, Any] | None:
        """Close the current finding for a stable gap ID after reevaluation passes."""

        stable_id = re.sub(r"[^a-z0-9_.-]+", "-", str(gap_id).casefold()).strip("-.")
        with self._lock:
            incident = next(
                (
                    item for item in reversed(self.incidents)
                    if item.source == "gap_evaluation"
                    and str(item.context.get("gap_id") or "") == stable_id
                ),
                None,
            )
            if incident is None:
                return None
            incident.status = "resolved"
            incident.last_seen = _utc_now()
            self._save()
            return incident.to_dict()

    def capture_event(self, event: AppEvent) -> dict[str, Any] | None:
        event_type = str(event.event_type or "").casefold()
        is_failure = event.severity in {"error", "critical"} or any(
            marker in event_type for marker in ("failed", "error", "timeout", "hang", "crash")
        )
        if not is_failure:
            return None
        subsystem = str((event.payload or {}).get("subsystem") or event_type.split("_", 1)[0] or "application")
        payload_environment = dict((event.payload or {}).get("environment") or {})
        payload_environment.setdefault(
            "application", str((event.payload or {}).get("application") or "Tech Connector"),
        )
        payload_environment.setdefault("platform", platform.system().casefold())
        payload_environment.setdefault("python", sys.version.split()[0])
        return self.capture_incident(
            subsystem=subsystem,
            error_type=event.event_type,
            message=event.message,
            environment=payload_environment,
            context={"job_id": event.job_id, "event": event.to_dict()},
            source="event_bus",
        )

    def observe_event_bus(self, event_bus: AppEventBus) -> Callable[[], None]:
        return event_bus.subscribe(self.capture_event)

    def register_recipe(self, recipe: RepairRecipe | Mapping[str, Any]) -> dict[str, Any]:
        candidate = recipe if isinstance(recipe, RepairRecipe) else RepairRecipe.from_dict(recipe)
        if candidate.risk not in {item.value for item in RepairRisk}:
            raise ValueError(f"Unsupported repair risk: {candidate.risk}")
        with self._lock:
            existing = next((item for item in self.recipes if item.recipe_id == candidate.recipe_id), None)
            if existing is None:
                self.recipes.append(candidate)
            else:
                self.recipes[self.recipes.index(existing)] = candidate
            self._save()
        return candidate.to_dict()

    def register_executor(
        self, executor_id: str, apply: Executor, *, checkpoint: Checkpoint | None = None,
        validate: Validator | None = None, rollback: Rollback | None = None,
    ) -> None:
        key = str(executor_id or "").strip()
        if not key or not callable(apply):
            raise ValueError("A maintenance executor requires a non-empty ID and callable apply function.")
        self._executors[key] = _RegisteredRepair(apply, checkpoint, validate, rollback)

    def register_research_provider(self, provider: ResearchProvider) -> None:
        """Register the app-owned web/research adapter without coupling this layer to a vendor."""

        if not callable(provider):
            raise ValueError("A maintenance research provider must be callable.")
        self._research_provider = provider

    def clear_research_provider(self) -> None:
        self._research_provider = None

    def _matching_recipes(self, incident: MaintenanceIncident) -> list[RepairRecipe]:
        candidates = [recipe for recipe in self.recipes if self._matches(incident, recipe)]
        candidates.sort(
            key=lambda item: (
                item.fingerprint == incident.fingerprint,
                item.success_count - item.failure_count,
                item.confidence,
            ),
            reverse=True,
        )
        return candidates

    @staticmethod
    def _gap_recommendation(incident: MaintenanceIncident, local_plan_available: bool) -> str:
        if local_plan_available:
            return "request_approval_for_scoped_implementation"
        if incident.source == "gap_evaluation" and not incident.context.get("code_completable"):
            return "collect_external_evidence_or_dependency"
        return "research_authoritative_sources"

    def diagnose(self, incident_id: str) -> dict[str, Any]:
        incident = self._incident(incident_id)
        candidates = self._matching_recipes(incident)
        proven_recipe_available = any(
            item.confidence >= 0.75 and item.success_count > item.failure_count
            for item in candidates
        )
        gap_plan = dict(incident.context.get("improvement_plan") or {})
        local_gap_plan_available = bool(
            incident.source == "gap_evaluation"
            and incident.context.get("code_completable")
            and (gap_plan.get("owner_candidates") or gap_plan.get("implementation_hint"))
        )
        local_context_sufficient = proven_recipe_available or local_gap_plan_available
        return {
            "incident": incident.to_dict(),
            "approval_mode": self.policy.approval_mode,
            "candidates": [
                {**item.to_dict(), "auto_eligible": self._auto_eligible(item, incident)}
                for item in candidates
            ],
            "requires_user_input": not candidates,
            "local_context_sufficient": local_context_sufficient,
            "capability_gap": {
                "verified": incident.source == "gap_evaluation",
                "code_completable": bool(incident.context.get("code_completable")),
                "local_plan_available": local_gap_plan_available,
                "plan": gap_plan,
                "recommended_next_step": self._gap_recommendation(incident, local_gap_plan_available),
            },
            "web_research": {
                "recommended": not local_context_sufficient,
                "enabled": self.policy.web_research_enabled,
                "provider_available": self._research_provider is not None,
                "requires_approval": self.policy.web_research_requires_approval,
                "github_candidates_enabled": self.policy.github_candidates_enabled,
                "github_ingestion_requires_approval": self.policy.github_ingestion_requires_approval,
            },
        }

    def research_incident(self, incident_id: str, *, approved: bool = False) -> dict[str, Any]:
        """Ask a registered research adapter for ideas after local evidence is insufficient.

        Results are stored as untrusted research evidence. They are never executable
        recipes and must pass the normal preview, approval, checkpoint, and validation
        path before they can change anything.
        """

        incident = self._incident(incident_id)
        diagnosis = self.diagnose(incident_id)
        receipt = {
            "schema": RECEIPT_SCHEMA,
            "receipt_id": uuid.uuid4().hex,
            "incident_id": incident.incident_id,
            "kind": "web_research",
            "status": "",
            "created_at": _utc_now(),
            "query": self._research_query(incident),
            "results": [],
        }
        if not self.policy.web_research_enabled:
            receipt["status"] = "research_disabled"
            return self._record_receipt(receipt)
        if diagnosis["local_context_sufficient"]:
            receipt["status"] = "local_context_sufficient"
            return self._record_receipt(receipt)
        if self.policy.web_research_requires_approval and approved is not True:
            receipt["status"] = "awaiting_research_approval"
            return self._record_receipt(receipt)
        if self._research_provider is None:
            receipt["status"] = "research_provider_unavailable"
            return self._record_receipt(receipt)
        evidence = {
            "subsystem": incident.subsystem,
            "error_type": incident.error_type,
            "environment": {
                key: incident.environment.get(key)
                for key in ("application", "application_version", "platform", "python", "renderer")
                if incident.environment.get(key) not in (None, "")
            },
            "occurrences": incident.occurrences,
        }
        try:
            response = self._research_provider(receipt["query"], evidence)
            results = response if isinstance(response, list) else [response]
            receipt["results"] = [
                dict(redact_maintenance_context(item)) for item in results if isinstance(item, Mapping)
            ][:20]
            explicitly_unavailable = isinstance(response, Mapping) and response.get("available") is False
            receipt["status"] = (
                "web_unavailable" if explicitly_unavailable
                else "research_completed" if receipt["results"]
                else "research_empty"
            )
        except Exception as exc:
            receipt.update(status="research_failed", error=_bounded_text(exc))
        recorded = self._record_receipt(receipt)
        incident.research_history.append({
            "receipt_id": recorded["receipt_id"],
            "status": recorded["status"],
            "created_at": recorded["created_at"],
            "result_count": len(recorded.get("results") or ()),
        })
        incident.research_history = incident.research_history[-20:]
        with self._lock:
            self._save()
        return recorded

    def stage_github_candidate(
        self, incident_id: str, research_receipt_id: str, candidate_url: str, *,
        approved: bool = False,
    ) -> dict[str, Any]:
        """Download a researched GitHub candidate into an inert review directory.

        Staging never imports, executes, registers, or copies repository code into
        the project. Adoption remains a separate, explicitly approved operation.
        """

        incident = self._incident(incident_id)
        self._prune_github_staging()
        receipt = {
            "schema": RECEIPT_SCHEMA,
            "receipt_id": uuid.uuid4().hex,
            "incident_id": incident.incident_id,
            "research_receipt_id": str(research_receipt_id or ""),
            "kind": "github_candidate_staging",
            "status": "",
            "created_at": _utc_now(),
            "candidate_url": _bounded_text(candidate_url, 1000),
            "activation_allowed": False,
        }
        if not self.policy.github_candidates_enabled:
            receipt["status"] = "github_candidates_disabled"
            return self._record_receipt(receipt)
        if self.policy.github_ingestion_requires_approval and approved is not True:
            receipt["status"] = "awaiting_github_staging_approval"
            return self._record_receipt(receipt)
        source_receipt = next(
            (
                item for item in self.receipts
                if item.get("receipt_id") == research_receipt_id
                and item.get("incident_id") == incident.incident_id
                and item.get("kind") == "web_research"
                and item.get("status") == "research_completed"
            ),
            None,
        )
        if source_receipt is None:
            receipt.update(
                status="research_evidence_unavailable",
                error="The GitHub candidate must come from completed research for this incident.",
            )
            return self._record_receipt(receipt)
        matched_candidate = self._find_researched_candidate(source_receipt, candidate_url)
        if matched_candidate is None:
            receipt.update(
                status="candidate_not_in_research",
                error="The requested GitHub URL was not present in the approved research evidence.",
            )
            return self._record_receipt(receipt)
        parsed_candidate = urllib.parse.urlparse(str(candidate_url or ""))
        path_parts = [part for part in parsed_candidate.path.split("/") if part]
        if len(path_parts) > 2 and path_parts[2].casefold() not in {
            "commit", "releases", "tree",
        }:
            receipt.update(
                status="github_candidate_not_repository_source",
                error=(
                    "Only a repository, branch, tag, or commit URL can be staged. "
                    "Issues, pull requests, blobs, and discussions remain research evidence only."
                ),
            )
            return self._record_receipt(receipt)
        try:
            from tech_connector.services.github_ingest_service import parse_github_repo_reference
            repo_ref = parse_github_repo_reference(candidate_url)
            staging_root = (self.state_directory / "github-staging").resolve()
            staging_root.mkdir(parents=True, exist_ok=True)
            recorded, cancel_event = self._reserve_github_staging(
                receipt, incident, repo_ref, matched_candidate, staging_root,
            )
            if cancel_event is None:
                return recorded
            threading.Thread(
                target=self._stage_github_worker,
                args=(recorded["receipt_id"], repo_ref, matched_candidate, cancel_event),
                daemon=True,
                name=f"tc-github-stage-{recorded['receipt_id'][:8]}",
            ).start()
            return recorded
        except Exception as exc:
            receipt.update(status="github_staging_failed", error=_bounded_text(exc))
        return self._record_receipt(receipt)

    def _reserve_github_staging(
        self, receipt: dict[str, Any], incident: MaintenanceIncident, repo_ref: Any,
        matched_candidate: Mapping[str, Any], staging_root: Path,
    ) -> tuple[dict[str, Any], threading.Event | None]:
        """Atomically enforce deduplication and quotas before starting a worker."""

        with self._lock:
            candidate_key = str(receipt.get("candidate_url") or "").rstrip("/").casefold()
            existing = next(
                (
                    item for item in reversed(self.receipts)
                    if item.get("incident_id") == incident.incident_id
                    and item.get("kind") == "github_candidate_staging"
                    and str(item.get("candidate_url") or "").rstrip("/").casefold() == candidate_key
                    and item.get("status") in {
                        "github_staging_queued", "github_staging_running",
                        "staged_review_required", "staged_blocked_review",
                    }
                ),
                None,
            )
            if existing is not None:
                receipt.update(
                    status="github_candidate_already_staged",
                    existing_receipt_id=existing.get("receipt_id") or "",
                    staged_path=existing.get("staged_path") or "",
                )
                return self._record_receipt(receipt), None
            active_statuses = {
                "github_staging_queued", "github_staging_running",
                "staged_review_required", "staged_blocked_review",
            }
            incident_stages = sum(
                item.get("incident_id") == incident.incident_id
                and item.get("kind") == "github_candidate_staging"
                and item.get("status") in active_statuses
                for item in self.receipts
            )
            if incident_stages >= self.policy.github_staging_max_per_incident:
                receipt.update(status="github_incident_stage_limit_reached")
                return self._record_receipt(receipt), None
            if self._github_staging_usage(staging_root) >= self.policy.github_staging_max_total_bytes:
                receipt.update(status="github_staging_quota_reached")
                return self._record_receipt(receipt), None
            receipt.update(
                status="github_staging_queued",
                repository=repo_ref.full_name,
                repository_url=repo_ref.clean_url,
                requested_ref=repo_ref.ref or "",
                requested_ref_kind=repo_ref.ref_kind,
                source_candidate=redact_maintenance_context(matched_candidate),
            )
            recorded = self._record_receipt(receipt)
            cancel_event = threading.Event()
            self._github_stage_cancel[recorded["receipt_id"]] = cancel_event
            return recorded, cancel_event

    def cancel_github_staging(self, receipt_id: str) -> dict[str, Any]:
        event = self._github_stage_cancel.get(str(receipt_id or ""))
        if event is None:
            return {"ok": False, "status": "github_staging_not_active"}
        event.set()
        return {"ok": True, "status": "github_staging_cancel_requested"}

    def _stage_github_worker(
        self, receipt_id: str, repo_ref: Any, matched_candidate: Mapping[str, Any],
        cancel_event: threading.Event,
    ) -> None:
        staged_path: Path | None = None
        try:
            from tech_connector.services.github_ingest_service import _download_and_extract_repo_impl

            self._update_receipt(receipt_id, status="github_staging_running")
            commit_sha = self._resolve_github_commit(repo_ref)
            if cancel_event.is_set():
                raise RuntimeError("GitHub staging cancelled.")

            def progress(_message: str, _current: int = 0, _total: int = 0) -> None:
                if cancel_event.is_set():
                    raise RuntimeError("GitHub staging cancelled.")

            staging_root = (self.state_directory / "github-staging").resolve()
            pinned_url = f"{repo_ref.clean_url}/commit/{commit_sha}"
            staged_path = _download_and_extract_repo_impl(
                f"{repo_ref.owner}__{repo_ref.repo}__{commit_sha[:12]}",
                pinned_url,
                staging_root,
                progress_cb=progress,
            )
            if cancel_event.is_set():
                raise RuntimeError("GitHub staging cancelled.")
            assessment = self._assess_staged_repository(staged_path)
            source_metadata = {
                key: matched_candidate.get(key)
                for key in (
                    "updated_at", "pushed_at", "archived", "stargazers_count", "stars",
                    "forks_count", "language", "description",
                )
                if matched_candidate.get(key) not in (None, "")
            }
            assessment["source_activity"] = redact_maintenance_context(source_metadata)
            assessment["activity_signals_available"] = bool(
                source_metadata.get("updated_at") or source_metadata.get("pushed_at")
            )
            if bool(source_metadata.get("archived")):
                assessment["blocked"] = True
                assessment.setdefault("block_reasons", []).append("repository_is_archived")
            total_usage = self._github_staging_usage(staging_root)
            if total_usage > self.policy.github_staging_max_total_bytes:
                self._remove_staging_path(staged_path, staging_root)
                staged_path = None
                self._update_receipt(
                    receipt_id, status="github_staging_quota_reached",
                    error="The staged repository exceeded the maintenance storage quota.",
                    completed_at=_utc_now(),
                )
                return
            self._update_receipt(
                receipt_id,
                status=(
                    "staged_review_required"
                    if assessment.get("license_verified") and not assessment.get("blocked")
                    else "staged_blocked_review"
                ),
                resolved_commit_sha=commit_sha,
                pinned_repository_url=pinned_url,
                staged_path=str(staged_path),
                assessment=assessment,
                next_step=(
                    "Review the isolated files and assessment, then explicitly approve a "
                    "separate adoption plan. Nothing has been installed or activated."
                ),
                completed_at=_utc_now(),
            )
        except Exception as exc:
            if staged_path is not None:
                self._remove_staging_path(
                    staged_path, (self.state_directory / "github-staging").resolve(),
                )
            self._update_receipt(
                receipt_id,
                status=("github_staging_cancelled" if cancel_event.is_set() else "github_staging_failed"),
                error=_bounded_text(exc), completed_at=_utc_now(),
            )
        finally:
            self._github_stage_cancel.pop(receipt_id, None)

    @staticmethod
    def _resolve_github_commit(repo_ref: Any) -> str:
        from tech_connector.services.version_control_service import github_auth_headers

        requested = str(repo_ref.ref or "")
        if repo_ref.ref_kind == "commit" and re.fullmatch(r"[0-9a-fA-F]{40}", requested):
            return requested.casefold()
        if not requested:
            request = urllib.request.Request(repo_ref.api_url, headers=github_auth_headers())
            with urllib.request.urlopen(request, timeout=15) as response:
                metadata = json.loads(response.read().decode("utf-8"))
            requested = str(metadata.get("default_branch") or "main")
        commit_url = f"{repo_ref.api_url}/commits/{urllib.parse.quote(requested, safe='')}"
        request = urllib.request.Request(commit_url, headers=github_auth_headers())
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
        sha = str(payload.get("sha") or "").casefold()
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise RuntimeError("GitHub did not return a verifiable commit SHA for the candidate.")
        return sha

    def _update_receipt(self, receipt_id: str, **changes: Any) -> dict[str, Any]:
        with self._lock:
            receipt = next(
                (item for item in self.receipts if item.get("receipt_id") == receipt_id), None,
            )
            if receipt is None:
                raise KeyError(f"Unknown maintenance receipt: {receipt_id}")
            receipt.update(dict(redact_maintenance_context(changes)))
            self._save()
            return dict(receipt)

    @staticmethod
    def _github_staging_usage(staging_root: Path) -> int:
        if not staging_root.is_dir():
            return 0
        total = 0
        for path in staging_root.rglob("*"):
            if path.is_file():
                try:
                    total += path.stat().st_size
                except OSError:
                    continue
        return total

    @staticmethod
    def _remove_staging_path(path: Path, staging_root: Path) -> None:
        resolved = path.expanduser().resolve()
        root = staging_root.expanduser().resolve()
        if resolved == root or root not in resolved.parents:
            raise RuntimeError("Refusing to remove a path outside GitHub maintenance staging.")
        if resolved.is_dir():
            shutil.rmtree(resolved)

    def _prune_github_staging(self) -> None:
        staging_root = (self.state_directory / "github-staging").resolve()
        if not staging_root.is_dir():
            return
        cutoff = datetime.now(timezone.utc) - timedelta(
            days=self.policy.github_staging_retention_days,
        )
        removed: set[str] = set()
        for path in list(staging_root.iterdir()):
            if not path.is_dir():
                continue
            try:
                modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
                if modified < cutoff:
                    self._remove_staging_path(path, staging_root)
                    removed.add(str(path.resolve()).casefold())
            except OSError:
                continue
        if removed:
            with self._lock:
                for receipt in self.receipts:
                    staged_path = str(receipt.get("staged_path") or "")
                    if staged_path and str(Path(staged_path).resolve()).casefold() in removed:
                        receipt.update(
                            status="github_staging_expired",
                            staged_path="",
                            expired_at=_utc_now(),
                        )
                self._save()

    @staticmethod
    def _find_researched_candidate(
        research_receipt: Mapping[str, Any], candidate_url: str,
    ) -> dict[str, Any] | None:
        wanted = str(candidate_url or "").strip().rstrip("/").casefold()
        if not wanted:
            return None
        pending: list[Any] = list(research_receipt.get("results") or ())
        while pending:
            item = pending.pop(0)
            if isinstance(item, Mapping):
                url = str(item.get("url") or item.get("html_url") or "").strip().rstrip("/")
                if url.casefold() == wanted:
                    return dict(item)
                for key in ("candidates", "results", "items"):
                    children = item.get(key)
                    if isinstance(children, list):
                        pending.extend(children)
            elif isinstance(item, list):
                pending.extend(item)
        return None

    @staticmethod
    def _assess_staged_repository(staged_path: str | Path) -> dict[str, Any]:
        root = Path(staged_path).expanduser().resolve()
        manifest_path = root / "TECH_CONNECTOR_ATTRIBUTION.json"
        try:
            attribution = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            attribution = {}
        executable_suffixes = {
            ".app", ".bat", ".cmd", ".com", ".dll", ".dylib", ".exe", ".msi",
            ".ps1", ".scr", ".so", ".vbs",
        }
        dependency_files = {
            "cargo.lock", "cargo.toml", "environment.yml", "package-lock.json",
            "package.json", "pipfile", "poetry.lock", "pyproject.toml", "requirements.txt",
        }
        flagged: list[str] = []
        dependencies: list[str] = []
        file_count = 0
        total_bytes = 0
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            file_count += 1
            try:
                total_bytes += path.stat().st_size
            except OSError:
                flagged.append(str(path.relative_to(root)).replace("\\", "/"))
                continue
            relative = str(path.relative_to(root)).replace("\\", "/")
            if path.suffix.casefold() in executable_suffixes:
                flagged.append(relative)
            if path.name.casefold() in dependency_files:
                dependencies.append(relative)
        blocked = bool(flagged) or not bool(attribution.get("license_verified"))
        return {
            "schema": "tech_connector.github_staging_assessment.v1",
            "review_only": True,
            "execution_permitted": False,
            "activation_permitted": False,
            "license": attribution.get("license") or "Unknown - review required",
            "license_verified": bool(attribution.get("license_verified")),
            "attribution_manifest": str(manifest_path) if manifest_path.is_file() else "",
            "file_count": file_count,
            "total_bytes": total_bytes,
            "dependency_manifests": dependencies[:100],
            "flagged_executable_files": flagged[:100],
            "blocked": blocked,
            "block_reasons": [
                reason for condition, reason in (
                    (not bool(attribution.get("license_verified")), "license_review_required"),
                    (bool(flagged), "executable_files_require_security_review"),
                ) if condition
            ],
        }

    def execute_repair(
        self, incident_id: str, recipe_id: str, *, approved: bool = False,
        approval_source: str = "user",
    ) -> dict[str, Any]:
        incident = self._incident(incident_id)
        recipe = self._recipe(recipe_id)
        registration = self._executors.get(recipe.executor_id)
        decision = self._authorization(recipe, incident, approved)
        receipt = {
            "schema": RECEIPT_SCHEMA,
            "receipt_id": uuid.uuid4().hex,
            "incident_id": incident.incident_id,
            "recipe_id": recipe.recipe_id,
            "executor_id": recipe.executor_id,
            "status": decision,
            "approval_mode": self.policy.approval_mode,
            "approval_source": approval_source if approved is True else "policy",
            "started_at": _utc_now(),
            "completed_at": "",
            "checkpoint_created": False,
            "validation": {},
            "rollback": {},
        }
        if decision != "authorized":
            return self._record_receipt(receipt)
        if registration is None:
            receipt.update(status="executor_unavailable", completed_at=_utc_now())
            return self._record_receipt(receipt)
        checkpoint_value: Any = None
        if recipe.checkpoint_required:
            if registration.checkpoint is None:
                receipt.update(status="checkpoint_unavailable", completed_at=_utc_now())
                return self._record_receipt(receipt)
            try:
                checkpoint_value = registration.checkpoint(incident, recipe)
                receipt["checkpoint_created"] = True
            except Exception as exc:
                receipt.update(status="checkpoint_failed", error=_bounded_text(exc), completed_at=_utc_now())
                return self._record_receipt(receipt)
        try:
            applied = registration.apply(incident, recipe, checkpoint_value)
            apply_result = dict(applied) if isinstance(applied, Mapping) else {"ok": applied is not False}
            receipt["apply"] = redact_maintenance_context(apply_result)
            if not apply_result.get("ok", True):
                raise RuntimeError(str(apply_result.get("error") or "Repair executor reported failure."))
            if apply_result.get("pending"):
                receipt.update(
                    status="pending_validation",
                    validation={"ok": False, "pending": True},
                    correlation_id=_bounded_text(
                        apply_result.get("validation_token") or apply_result.get("job_id") or ""
                    ),
                )
                return self._record_receipt(receipt)
            validation: Mapping[str, Any] | bool = {"ok": True, "skipped": True}
            if recipe.validation_required:
                if registration.validate is None:
                    raise RuntimeError("Required repair validation is unavailable.")
                validation = registration.validate(incident, recipe, apply_result)
            validation_result = (
                dict(validation) if isinstance(validation, Mapping) else {"ok": bool(validation)}
            )
            receipt["validation"] = redact_maintenance_context(validation_result)
            if not validation_result.get("ok", False):
                raise RuntimeError(str(validation_result.get("error") or "Repair validation failed."))
            receipt.update(status="completed", completed_at=_utc_now())
            incident.status = "resolved"
            recipe.record_outcome(True, incident.environment)
        except Exception as exc:
            receipt["error"] = _bounded_text(exc)
            rollback_result: dict[str, Any] = {"ok": False, "available": registration.rollback is not None}
            if recipe.reversible and registration.rollback is not None:
                try:
                    rolled_back = registration.rollback(incident, recipe, checkpoint_value)
                    rollback_result = (
                        dict(rolled_back) if isinstance(rolled_back, Mapping)
                        else {"ok": rolled_back is not False}
                    )
                except Exception as rollback_exc:
                    rollback_result = {"ok": False, "error": _bounded_text(rollback_exc)}
            receipt["rollback"] = redact_maintenance_context(rollback_result)
            receipt.update(
                status="failed_rolled_back" if rollback_result.get("ok") else "failed",
                completed_at=_utc_now(),
            )
            recipe.record_outcome(False, incident.environment)
        with self._lock:
            self._save()
        return self._record_receipt(receipt)

    def _finalize_pending_repair(
        self, receipt_id: str, validation: Mapping[str, Any] | bool,
    ) -> dict[str, Any]:
        """Complete an asynchronous repair only after its real worker reports evidence."""

        with self._lock:
            receipt = next(
                (item for item in self.receipts if item.get("receipt_id") == receipt_id), None,
            )
            if receipt is None:
                raise KeyError(f"Unknown maintenance receipt: {receipt_id}")
            if receipt.get("status") != "pending_validation":
                raise ValueError("Only a pending maintenance receipt can be finalized.")
            incident = self._incident(str(receipt.get("incident_id") or ""))
            recipe = self._recipe(str(receipt.get("recipe_id") or ""))
            result = dict(validation) if isinstance(validation, Mapping) else {"ok": bool(validation)}
            receipt["validation"] = dict(redact_maintenance_context(result))
            receipt["completed_at"] = _utc_now()
            if result.get("ok"):
                receipt["status"] = "completed"
                incident.status = "resolved"
                recipe.record_outcome(True, incident.environment)
            else:
                receipt["status"] = "failed"
                receipt["error"] = _bounded_text(
                    result.get("error") or "Asynchronous repair validation failed."
                )
                recipe.record_outcome(False, incident.environment)
            self._save()
            return dict(receipt)

    def status(self) -> dict[str, Any]:
        staging_root = (self.state_directory / "github-staging").resolve()
        staging_bytes = self._github_staging_usage(staging_root)
        with self._lock:
            open_incidents = 0
            open_gaps = 0
            for incident in self.incidents:
                if incident.status == "open":
                    open_incidents += 1
                    if incident.source == "gap_evaluation":
                        open_gaps += 1
            return {
                "schema": STORE_SCHEMA,
                "approval_policy": self.policy.to_dict(),
                "open_incidents": open_incidents,
                "open_capability_gaps": open_gaps,
                "incident_count": len(self.incidents),
                "recipe_count": len(self.recipes),
                "proven_recipe_count": sum(self._recipe_proven(item) for item in self.recipes),
                "recent_incidents": [item.to_dict() for item in self.incidents[-20:]],
                "recent_receipts": list(self.receipts[-20:]),
                "github_staging": {
                    "active_jobs": len(self._github_stage_cancel),
                    "bytes": staging_bytes,
                    "maximum_bytes": self.policy.github_staging_max_total_bytes,
                    "retention_days": self.policy.github_staging_retention_days,
                },
            }

    def _authorization(self, recipe: RepairRecipe, incident: MaintenanceIncident, approved: bool) -> str:
        if self.policy.approval_mode == ApprovalMode.DIAGNOSE_ONLY.value:
            return "diagnose_only"
        if approved is True:
            return "authorized"
        if (
            self.policy.approval_mode == ApprovalMode.AUTO_SAFE_PROVEN.value
            and self._auto_eligible(recipe, incident)
        ):
            return "authorized"
        return "awaiting_approval"

    @staticmethod
    def _research_query(incident: MaintenanceIncident) -> str:
        environment = ", ".join(
            f"{key}={incident.environment[key]}"
            for key in ("application", "application_version", "platform", "python", "renderer")
            if incident.environment.get(key) not in (None, "")
        )
        suffix = f" Environment: {environment}." if environment else ""
        if incident.source == "gap_evaluation":
            return _bounded_text(
                "Find authoritative implementation patterns and comparable production "
                "capabilities for this verified software capability gap. Do not assume a "
                "bug or propose unreviewed code. "
                f"Domain: {incident.context.get('domain') or incident.subsystem}. "
                f"Capability: {incident.context.get('capability') or incident.error_type}. "
                f"Expected: {incident.context.get('expected')}. "
                f"Observed: {incident.context.get('observed')}.{suffix}",
                1800,
            )
        return _bounded_text(
            "Find authoritative troubleshooting ideas for this software failure. "
            f"Subsystem: {incident.subsystem}. Error type: {incident.error_type}. "
            f"Normalized error: {_normalized_failure_text(incident.message)}.{suffix}",
            1800,
        )

    def _auto_eligible(self, recipe: RepairRecipe, incident: MaintenanceIncident) -> bool:
        return (
            recipe.risk in {RepairRisk.READ_ONLY.value, RepairRisk.SAFE_REVERSIBLE.value}
            and recipe.reversible
            and recipe.checkpoint_required
            and recipe.validation_required
            and self._recipe_proven(recipe)
            and self._environment_compatible(recipe.last_validated_environment, incident.environment)
        )

    def _recipe_proven(self, recipe: RepairRecipe) -> bool:
        return (
            recipe.success_count >= self.policy.proven_successes_required
            and recipe.failure_count == 0
            and recipe.confidence >= self.policy.minimum_auto_confidence
        )

    @staticmethod
    def _environment_compatible(learned: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
        keys = ("application", "application_version", "platform", "python", "renderer")
        compared = 0
        for key in keys:
            left, right = learned.get(key), current.get(key)
            if left in (None, "") or right in (None, ""):
                continue
            compared += 1
            if str(left).casefold() != str(right).casefold():
                return False
        return compared > 0

    @staticmethod
    def _matches(incident: MaintenanceIncident, recipe: RepairRecipe) -> bool:
        if recipe.fingerprint:
            return recipe.fingerprint == incident.fingerprint
        return (
            fnmatch.fnmatch(incident.subsystem.casefold(), recipe.subsystem.casefold())
            and (
                not recipe.error_type
                or fnmatch.fnmatch(incident.error_type.casefold(), recipe.error_type.casefold())
            )
        )

    def _incident(self, incident_id: str) -> MaintenanceIncident:
        incident = next((item for item in self.incidents if item.incident_id == incident_id), None)
        if incident is None:
            raise KeyError(f"Unknown maintenance incident: {incident_id}")
        return incident

    def _recipe(self, recipe_id: str) -> RepairRecipe:
        recipe = next((item for item in self.recipes if item.recipe_id == recipe_id), None)
        if recipe is None:
            raise KeyError(f"Unknown maintenance recipe: {recipe_id}")
        return recipe

    def _record_receipt(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        recorded = dict(redact_maintenance_context(receipt))
        if not recorded.get("completed_at") and recorded.get("status") not in {
            "pending_validation", "github_staging_queued", "github_staging_running",
        }:
            recorded["completed_at"] = _utc_now()
        with self._lock:
            self.receipts.append(recorded)
            self.receipts = self.receipts[-self.maximum_receipts :]
            self._save()
        return recorded


_DEFAULT_SERVICES: dict[str, MaintenanceService] = {}
_DEFAULT_SERVICES_LOCK = threading.Lock()


def maintenance_service(state_directory: str | Path | None = None) -> MaintenanceService:
    path = Path(state_directory or APP_DIR / "maintenance").expanduser().resolve()
    key = str(path).casefold()
    with _DEFAULT_SERVICES_LOCK:
        service = _DEFAULT_SERVICES.get(key)
        if service is None:
            service = MaintenanceService(path)
            _DEFAULT_SERVICES[key] = service
        return service


def default_maintenance_research_provider(
    settings: Mapping[str, Any] | None = None,
) -> ResearchProvider:
    """Build the existing source-policy-aware public research adapter."""

    selected = dict(settings or {})

    def research(query: str, evidence: Mapping[str, Any]) -> Mapping[str, Any]:
        from tech_connector.services.knowledge_research_service import search_public_sources

        allow_public_web = bool(
            selected.get("enable_live_sources") and selected.get("research_web_techniques")
        )
        result = search_public_sources(
            query,
            engine_version=str(dict(evidence.get("environment") or {}).get("application_version") or ""),
            limit=8,
            official_only=not allow_public_web,
            timeout=15.0,
        )
        candidates = list(result.get("candidates") or ())
        if not bool(selected.get("research_github_examples", False)):
            candidates = [
                item for item in candidates
                if "github.com" not in str(dict(item or {}).get("url") or "").casefold()
            ]
        candidates = candidates[:8]
        errors = list(result.get("errors") or ())[:8]
        return {
            "status": "source_candidates" if candidates else "web_unavailable_or_no_results",
            "available": bool(candidates),
            "ok": bool(candidates),
            "query": result.get("query") or query,
            "candidates": candidates,
            "errors": errors,
            "official_only": not allow_public_web,
            "mutation_allowed": False,
            "warning": "Research is untrusted evidence until locally reproduced and validated.",
        }

    return research


__all__ = [
    "ApprovalMode", "MaintenanceIncident", "MaintenancePolicy", "MaintenanceService",
    "RepairRecipe", "RepairRisk", "default_maintenance_research_provider",
    "incident_fingerprint", "maintenance_service",
    "redact_maintenance_context",
]
